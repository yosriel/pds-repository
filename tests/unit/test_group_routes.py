from decimal import Decimal
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from conftest import sqlite_database
from service_apps import load_service


LEADER = {"X-User-ID": "7"}
MEMBER = {"X-User-ID": "8"}
INVITED = {"X-User-ID": "9"}
UNKNOWN = {"X-User-ID": "99"}
INVALID = {"X-User-ID": "0"}


@pytest.fixture
def group_client(group_app):
    group_app.Base.metadata.create_all(bind=group_app.engine)
    with group_app.SessionLocal() as session:
        session.add(group_app.Group(id=1, leader_user_id=7, name="Junta de prueba"))
        for user_id in (7, 8, 9):
            session.add(group_app.GroupMember(
                group_id=1, user_id=user_id,
                role=group_app.GroupRole.LEADER if user_id == 7 else group_app.GroupRole.MEMBER,
                status=group_app.GroupMemberStatus.PENDING if user_id == 9 else group_app.GroupMemberStatus.ACTIVE,
            ))
        session.commit()
    with TestClient(group_app.app) as client:
        yield client
    group_app.Base.metadata.drop_all(bind=group_app.engine)


def set_balance(group_app, user_id, amount):
    with group_app.SessionLocal() as session:
        member = session.get(group_app.GroupMember, (1, user_id))
        member.internal_balance = Decimal(amount)
        session.commit()


@pytest.mark.parametrize(("state", "expected"), [
    ("no_actor", 500), ("no_balance", 500), ("offline", 503), ("upstream", 409),
    ("integrity", 409), ("commit", 500), ("success", 201),
])
def test_group_creation_requires_a_financial_account(
    group_app, group_client, upstream_http, monkeypatch, commit_failure, state, expected
):
    if state == "no_balance":
        monkeypatch.setattr(group_app, "BALANCE_SERVICE_URL", "")
    elif state == "integrity":
        commit_failure(group_app.SessionLocal, error=IntegrityError("fixture duplicate", (), ValueError()))
    elif state == "commit":
        commit_failure(group_app.SessionLocal)

    def respond(request):
        assert request.url.path == "/group_accounts"
        if state == "offline":
            raise httpx.ConnectError("fixture offline", request=request)
        return httpx.Response(409 if state == "upstream" else 201, json={})

    upstream_http(respond)
    response = group_client.post("/groups", headers=INVALID if state == "no_actor" else LEADER, json={"name": "Nueva junta"})
    assert response.status_code == expected
    with group_app.SessionLocal() as session:
        exists = session.query(group_app.Group).filter_by(name="Nueva junta").first() is not None
    assert exists == (state == "success")


def test_group_read_routes_handle_visibility_and_missing_directory(
    group_app, group_client, upstream_http, monkeypatch,
):
    assert group_client.get("/groups/me", headers=INVALID).status_code == 500
    assert group_client.get("/groups/me", headers=UNKNOWN).json() == []
    assert group_client.get("/groups/1", headers=INVALID).status_code == 500
    assert group_client.get("/groups/111", headers=LEADER).status_code == 404

    upstream_http(lambda _: httpx.Response(200, json=[{"id": 7, "name": "Líder de Prueba"}]))
    group, = group_client.get("/groups/me", headers=LEADER).json()
    names = {member["user_id"]: member["name"] for member in group["members"]}
    assert names[7] == "Líder de Prueba"
    assert names[8] == "Usuario Desconocido"

    upstream_http(lambda _: httpx.Response(503))
    assert group_client.get("/groups/me", headers=LEADER).status_code == 200
    monkeypatch.setattr(group_app, "AUTH_SERVICE_URL", "")
    assert group_client.get("/groups/1", headers=LEADER).status_code == 200

    session = Mock()
    session.query.side_effect = SQLAlchemyError("fixture query error")
    monkeypatch.setitem(group_app.app.dependency_overrides, group_app.get_db, lambda: session)
    assert group_client.get("/groups/me", headers=LEADER).status_code == 500


@pytest.mark.parametrize(("state", "expected"), [
    ("unknown_actor", 500), ("unconfigured", 500), ("unknown_recipient", 404), ("offline", 503),
    ("empty_id", 500), ("self", 400), ("no_group", 404), ("nonleader", 403),
    ("duplicate", 409), ("commit", 500), ("success", 201),
])
def test_group_invitation_validates_actor_and_recipient(
    group_app, group_client, upstream_http, monkeypatch, commit_failure, state, expected,
):
    if state == "unconfigured":
        monkeypatch.setattr(group_app, "AUTH_SERVICE_URL", "")
    if state == "commit":
        commit_failure(group_app.SessionLocal)

    def respond(request):
        assert request.url.path == "/users/by-phone/900000010"
        if state == "offline":
            raise httpx.ConnectError("fixture offline", request=request)
        uid = {"empty_id": 0, "self": 7, "duplicate": 8}.get(state, 10)
        return httpx.Response(404 if state == "unknown_recipient" else 200, json={"id": uid})

    upstream_http(respond)
    actor = {"unknown_actor": INVALID, "nonleader": MEMBER}.get(state, LEADER)
    group_id = 111 if state == "no_group" else 1
    response = group_client.post(f"/groups/{group_id}/invite", headers=actor, json={"phone_number_to_invite": "900000010"})
    assert response.status_code == expected
    if state == "success":
        assert response.json()["status"] == "pending"


def test_invitation_transitions_and_rollback(group_app, group_client, commit_failure):
    accept = "/groups/me/accept/1"
    reject = "/groups/me/reject/1"
    assert group_client.post("/groups/me/accept/111", headers=INVITED).status_code == 404
    assert group_client.post(accept, headers=UNKNOWN).status_code == 404
    assert group_client.post(accept, headers=MEMBER).status_code == 400
    assert group_client.delete(reject, headers=UNKNOWN).status_code == 404
    assert group_client.delete(reject, headers=MEMBER).status_code == 400

    commit_failure(group_app.SessionLocal, attempt=1)
    assert group_client.post(accept, headers=INVITED).status_code == 500
    assert group_client.delete(reject, headers=INVITED).status_code == 204
    with group_app.SessionLocal() as session:
        assert session.get(group_app.GroupMember, (1, 9)) is None


def test_reject_invitation_rolls_back_on_write_failure(group_app, group_client, commit_failure):
    commit_failure(group_app.SessionLocal)
    assert group_client.delete("/groups/me/reject/1", headers=INVITED).status_code == 500
    with group_app.SessionLocal() as session:
        assert session.get(group_app.GroupMember, (1, 9)).status == group_app.GroupMemberStatus.PENDING


def test_kick_and_leave_protect_turns_and_outstanding_balances(group_app, group_client, commit_failure):
    assert group_client.delete("/groups/111/kick/8", headers=LEADER).status_code == 404
    assert group_client.delete("/groups/1/kick/9", headers=MEMBER).status_code == 403
    assert group_client.delete("/groups/1/kick/7", headers=LEADER).status_code == 400
    assert group_client.delete("/groups/1/kick/99", headers=LEADER).status_code == 404
    assert group_client.delete("/groups/me/leave/111", headers=MEMBER).status_code == 404
    assert group_client.delete("/groups/me/leave/1", headers=UNKNOWN).status_code == 404
    set_balance(group_app, 8, "-5")
    assert group_client.delete("/groups/1/kick/8", headers=LEADER).status_code == 400
    assert group_client.delete("/groups/me/leave/1", headers=MEMBER).status_code == 400
    set_balance(group_app, 8, "0")
    commit_failure(group_app.SessionLocal)
    assert group_client.delete("/groups/1/kick/9", headers=LEADER).status_code == 500
    assert group_client.delete("/groups/1/kick/9", headers=LEADER).status_code == 204
    commit_failure(group_app.SessionLocal)
    assert group_client.delete("/groups/me/leave/1", headers=MEMBER).status_code == 500
    assert group_client.delete("/groups/me/leave/1", headers=MEMBER).status_code == 204


def test_leader_cannot_leave_with_withdrawals_in_progress(group_client):
    response = group_client.post("/groups/1/request-withdrawal", headers=LEADER, json={"amount": 5})
    assert response.status_code == 201
    assert group_client.delete("/groups/me/leave/1", headers=LEADER).status_code == 409


@pytest.mark.parametrize(("state", "expected"), [
    ("unconfigured", 500), ("not_leader", 404), ("debt", 400), ("balance", 400),
    ("offline", 503), ("upstream", 404), ("commit", 500), ("success", 204),
])
def test_group_deletion_requires_balances_to_be_settled(
    group_app, group_client, upstream_http, monkeypatch, commit_failure, state, expected,
):
    if state == "debt":
        set_balance(group_app, 8, "-2")
    if state == "unconfigured":
        monkeypatch.setattr(group_app, "BALANCE_SERVICE_URL", "")
    if state == "commit":
        commit_failure(group_app.SessionLocal)

    def respond(request):
        assert request.url.path == "/group_balance/1"
        if state == "offline":
            raise httpx.ConnectError("fixture balance offline", request=request)
        return httpx.Response(404 if state == "upstream" else 200, json={"balance": "5" if state == "balance" else "0"})

    upstream_http(respond)
    actor = MEMBER if state == "not_leader" else LEADER
    assert group_client.delete("/groups/1", headers=actor).status_code == expected
    with group_app.SessionLocal() as session:
        assert (session.get(group_app.Group, 1) is None) == (state == "success")


@pytest.mark.parametrize(("state", "expected", "resulting"), [
    ("unconfigured", 500, "pending"), ("upstream", 400, "rejected"), ("offline", 500, "pending"),
    ("missing", 404, "pending"), ("success", 200, "completed"),
])
def test_leader_approval_tracks_the_result_of_ledger(
    group_app, group_client, upstream_http, monkeypatch, state, expected, resulting,
):
    withdrawal = group_client.post("/groups/1/request-withdrawal", headers=MEMBER, json={"amount": 5})
    request_id = withdrawal.json()["id"]
    if state == "unconfigured":
        monkeypatch.setattr(group_app, "LEDGER_SERVICE_URL", "")

    def respond(request):
        assert request.url.path == "/group-withdrawal"
        if state == "offline":
            raise httpx.ConnectError("fixture offline", request=request)
        return httpx.Response(400 if state == "upstream" else 201, json={"detail": "Saldo insuficiente"})

    upstream_http(respond)
    request = request_id + 999 if state == "missing" else request_id
    assert group_client.post(f"/groups/1/approve-withdrawal/{request}", headers=LEADER).status_code == expected
    assert group_client.get("/groups/1/withdrawal-requests", headers=MEMBER).status_code == 403
    withdrawals = group_client.get("/groups/1/withdrawal-requests", headers=LEADER).json()
    assert [row["status"] for row in withdrawals] == [resulting]


def test_withdrawal_write_failures_leave_group_state_intact(group_app, group_client, commit_failure):
    assert group_client.post("/groups/1/member_balance", json={"user_id_to_update": 99, "amount": 1}).status_code == 404
    commit_failure(group_app.SessionLocal)
    assert group_client.post("/groups/1/member_balance", json={"user_id_to_update": 8, "amount": 1}).status_code == 500
    commit_failure(group_app.SessionLocal)
    assert group_client.post("/groups/1/request-withdrawal", headers=MEMBER, json={"amount": 5}).status_code == 500
    withdrawal = group_client.post("/groups/1/request-withdrawal", headers=MEMBER, json={"amount": 5})
    request_id = withdrawal.json()["id"]
    assert group_client.post("/groups/1/reject-withdrawal/999", headers=LEADER).status_code == 404
    assert group_client.post(f"/groups/1/reject-withdrawal/{request_id}", headers=MEMBER).status_code == 403
    commit_failure(group_app.SessionLocal)
    assert group_client.post(f"/groups/1/reject-withdrawal/{request_id}", headers=LEADER).status_code == 500
    assert group_client.get("/groups/1/withdrawal-requests", headers=LEADER).json()[0]["status"] == "pending"
    assert group_client.post(f"/groups/1/reject-withdrawal/{request_id}", headers=LEADER).status_code == 200


@pytest.mark.parametrize(("state", "expected"), [("unconfigured", 500), ("upstream", 400), ("network", 500)])
def test_leader_direct_withdrawal_reports_upstream_failures(
    group_app, group_client, upstream_http, monkeypatch, state, expected,
):
    if state == "unconfigured":
        monkeypatch.setattr(group_app, "LEDGER_SERVICE_URL", "")

    def respond(request):
        if state == "network":
            raise httpx.ConnectError("fixture offline", request=request)
        return httpx.Response(400, json={"detail": "Saldo insuficiente"})

    upstream_http(respond)
    response = group_client.post("/groups/1/leader-withdrawal", headers=LEADER, json={"amount": 5})
    assert response.status_code == expected


def test_group_schema_and_readiness_report_database_errors(group_app, group_client, monkeypatch):
    unavailable = SQLAlchemyError("fixture database offline")
    monkeypatch.setattr(group_app, "SessionLocal", Mock(side_effect=unavailable))
    assert group_client.get("/health").status_code == 503
    assert "group_requests_total" in group_client.get("/metrics").text
    database = sqlite_database()
    monkeypatch.setattr(database.Base.metadata, "create_all", Mock(side_effect=unavailable))
    load_service("group_service", modules={"db": database}, env={"BALANCE_SERVICE_URL": ""}, isolated_metrics=True)
    database.engine.dispose()
