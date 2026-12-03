from decimal import Decimal
from types import ModuleType
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base

from balance_app import TestSessionLocal, balance_main as balance
from service_apps import load_service


@pytest.fixture
def client(db_session, monkeypatch):
    def get_db():
        with TestSessionLocal() as session:
            yield session

    monkeypatch.setitem(balance.app.dependency_overrides, balance.get_db, get_db)
    with TestClient(balance.app) as test_client:
        yield test_client


@pytest.fixture
def loan_user(client, make_account, monkeypatch):
    monkeypatch.setattr(balance, "LEDGER_SERVICE_URL", "http://ledger.test")
    monkeypatch.setattr(balance, "DECOLECTA_API_URL", "http://reniec.test/dni")
    monkeypatch.setattr(balance, "DECOLECTA_TOKEN", "fixture-reniec-token")
    make_account(7, "25.00")
    return {"X-User-ID": "7"}


def create_loan(amount="20.00"):
    with TestSessionLocal() as session:
        session.add(balance.Loan(
            user_id=7, principal_amount=Decimal(amount), outstanding_balance=Decimal("21.00")
        ))
        session.commit()


def test_personal_and_group_account_commands(client):
    account = {"user_id": 7}
    change = {**account, "amount": 10}
    assert client.get("/balance/7").status_code == 404
    assert client.post("/balance/check", json=change).status_code == 404
    assert client.post("/balance/credit", json=change).status_code == 404
    assert client.post("/accounts", json=account).status_code == 201
    assert client.post("/accounts", json=account).status_code == 409
    assert client.post("/balance/check", json=change).status_code == 400
    assert client.post("/balance/credit", json=change).status_code == 200
    assert client.post("/balance/check", json=change).status_code == 200

    group = {"group_id": 9}
    change = {**group, "amount": 10}
    assert client.get("/group_balance/9").status_code == 404
    assert client.post("/group_balance/credit", json=change).status_code == 404
    assert client.post("/group_balance/debit", json=change).status_code == 404
    assert client.post("/group_accounts", json=group).status_code == 201
    assert client.post("/group_accounts", json=group).status_code == 409
    assert client.post("/group_balance/debit", json=change).status_code == 400
    assert client.post("/group_balance/credit", json=change).status_code == 200
    assert Decimal(client.post("/group_balance/debit", json=change).json()["balance"]) == 0
    assert "balance_requests_total" in client.get("/metrics").text


@pytest.mark.parametrize(("sent", "status", "payload", "expected"), [
    ("not-dni", 200, {}, 400),
    ("12345678", 404, {}, 400),
    ("12345678", 503, {}, 503),
    ("12345678", None, {}, 503),
    ("12345678", 200, {"success": False}, 400),
    ("12345678", 200, {}, 400),
    ("12345678", 200, {"full_name": "Persona de Prueba"}, 200),
    ("12345678", 200, {"nombres": "Persona", "apellido_paterno": "Prueba"}, 200),
])
def test_loan_requires_reniec_identity(client, loan_user, upstream_http, sent, status, payload, expected):
    def respond(request):
        if request.url.host == "ledger.test":
            assert request.url.path == "/loans/disbursement"
            return httpx.Response(201)
        assert request.url.params["numero"] == sent
        if status is None:
            raise httpx.ReadTimeout("fixture offline", request=request)
        return httpx.Response(status, json=payload)

    upstream_http(respond)
    response = client.post("/request-loan", json={"dni": sent, "amount": 20}, headers=loan_user)
    assert response.status_code == expected


@pytest.mark.parametrize(("state", "expected", "stored"), [
    ("no_provider", 503, False), ("first_commit", 500, False),
    ("rejected", 503, False), ("rollback_failed", 503, True), ("active_loan", 400, True),
])
def test_failed_disbursement_tracks_current_loan(client, loan_user, upstream_http, monkeypatch, commit_failure, state, expected, stored):
    if state == "no_provider":
        monkeypatch.setattr(balance, "DECOLECTA_TOKEN", "")
    elif state == "first_commit":
        commit_failure(TestSessionLocal)
    elif state == "rollback_failed":
        commit_failure(TestSessionLocal, attempt=2)
    elif state == "active_loan":
        create_loan()

    def respond(request):
        if request.url.host == "reniec.test":
            return httpx.Response(200, json={"full_name": "Persona de Prueba"})
        return httpx.Response(503)

    upstream_http(respond)
    assert client.post("/request-loan", json={"dni": "12345678", "amount": 20}, headers=loan_user).status_code == expected
    with TestSessionLocal() as session:
        assert (session.query(balance.Loan).first() is not None) == stored


def test_payment_reports_missing_loan_and_internal_failures(client, loan_user, upstream_http, monkeypatch):
    assert client.post("/pay-loan", headers=loan_user).status_code == 404
    create_loan()
    upstream_http(lambda _: httpx.Response(502, text="maintenance"))
    assert client.post("/pay-loan", headers=loan_user).status_code == 502

    def failed_connection(request):
        raise httpx.ConnectError("fixture offline", request=request)

    upstream_http(failed_connection)
    assert client.post("/pay-loan", headers=loan_user).status_code == 500
    monkeypatch.setattr(balance, "LEDGER_SERVICE_URL", "")
    assert client.post("/pay-loan", headers=loan_user).status_code == 500
    with TestSessionLocal() as session:
        assert session.query(balance.Loan).one().outstanding_balance == Decimal("21.00")


def test_account_deletion_is_transactional(client, loan_user, commit_failure):
    assert client.delete("/accounts/8").status_code == 200
    create_loan()
    assert client.delete("/accounts/7").status_code == 400
    with TestSessionLocal() as session:
        loan = session.query(balance.Loan).one()
        loan.status = balance.LoanStatus.PAID
        session.commit()
    assert client.delete("/accounts/7").status_code == 400
    assert Decimal(client.get("/balance/7").json()["balance"]) == Decimal("25.00")
    assert client.post("/balance/debit", json={"user_id": 7, "amount": 25}).status_code == 200
    commit_failure(TestSessionLocal)
    assert client.delete("/accounts/7").status_code == 500
    assert client.get("/balance/7").status_code == 200
    assert client.delete("/accounts/7").status_code == 200
    assert client.get("/balance/7").status_code == 404


def test_balance_reports_metrics_and_schema_failures(monkeypatch, caplog):
    error = SQLAlchemyError("fixture database error")
    balance.update_metrics_from_db(Mock(query=Mock(side_effect=error)))
    monkeypatch.setattr(balance, "SessionLocal", Mock(side_effect=error))
    balance.startup_event()
    assert "Error en startup metrics" in caplog.text

    from balance_app import fake_db

    database = ModuleType("db")
    database.__dict__.update(fake_db.__dict__)
    database.Base = declarative_base()
    monkeypatch.setattr(database.Base.metadata, "create_all", Mock(side_effect=error))
    load_service("balance_service", modules={"db": database}, isolated_metrics=True)
    assert "Error al inicializar la base de datos" in caplog.text
