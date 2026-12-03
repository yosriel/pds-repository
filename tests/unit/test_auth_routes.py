from itertools import count
import asyncio
from pathlib import Path
import runpy
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient


user_ids = count(8000)
PASSWORD = "fixture-original-password"
NEW_PASSWORD = "fixture-updated-password"


def registration():
    number = next(user_ids)
    return {
        "dni": f"{number:08}",
        "email": f"fixture-{number}@example.com",
        "phone_number": f"9{number:08}",
        "password": PASSWORD,
    }


@pytest.fixture
def auth_user(auth_app):
    raw = registration()
    with auth_app.db.SessionLocal() as session:
        user = auth_app.User(
            **{key: value for key, value in raw.items() if key != "password"},
            name="Persona de Prueba", hashed_password=auth_app.get_password_hash(PASSWORD),
        )
        session.add(user)
        session.commit()
        return {**raw, "id": user.id}


@pytest.mark.parametrize("field", ["phone_number", "dni"])
def test_registration_rejects_duplicate_identity_fields(auth_app, auth_user, field):
    response = TestClient(auth_app.app).post("/register", json={**registration(), field: auth_user[field]})
    assert response.status_code == 400


@pytest.mark.parametrize(("failure", "expected", "user_stored"), [
    ("initial_commit", 500, False),
    ("balance_timeout", 503, False),
    ("json_rejection", 409, False),
    ("text_rejection", 503, False),
    ("compensation_commit", 409, True),
])
def test_registration_partial_failures(auth_app, upstream_http, commit_failure, failure, expected, user_stored):
    payload = registration()
    if failure in {"initial_commit", "compensation_commit"}:
        commit_failure(auth_app.db.SessionLocal, attempt=1 if failure == "initial_commit" else 2)

    def respond(request):
        if request.url.host == "reniec.test":
            return httpx.Response(200, json={"nombres": "Ada", "apellido_paterno": "Lagos"})
        assert request.url.path == "/accounts"
        if failure == "balance_timeout":
            raise httpx.ConnectError("fixture offline", request=request)
        if failure == "text_rejection":
            return httpx.Response(503, text="offline")
        return httpx.Response(409, json={"detail": "Conflicto de prueba"})

    upstream_http(respond)
    response = TestClient(auth_app.app).post("/register", json=payload)
    assert response.status_code == expected
    with auth_app.db.SessionLocal() as session:
        user = session.query(auth_app.User).filter_by(email=payload["email"]).one_or_none()
    assert (user is not None) == user_stored


@pytest.mark.parametrize("provider_data", [[], {"success": False}, {"numero": "00000000"}, {}])
def test_registration_rejects_unconfirmed_reniec_data(auth_app, upstream_http, provider_data):
    upstream_http(lambda _: httpx.Response(200, json=provider_data))
    response = TestClient(auth_app.app).post("/register", json=registration())
    assert response.status_code == 422


def test_missing_reniec_configuration_rejects_registration(auth_app, monkeypatch):
    monkeypatch.setitem(auth_app.get_name_from_reniec.__globals__, "DECOLECTA_TOKEN", "")
    assert TestClient(auth_app.app).post("/register", json=registration()).status_code == 503


def test_lookup_and_password_validation_for_unknown_users(auth_app, auth_user):
    client = TestClient(auth_app.app)
    assert client.get("/users/99999999").status_code == 404
    assert client.get("/users/by-phone/900000100").status_code == 404
    jwt = auth_app.create_access_token({"sub": "99999999"})
    assert client.get("/verify", params={"token": jwt}).status_code == 401
    assert client.post("/users/99999999/verify-password", json={"password": PASSWORD}).status_code == 404
    assert client.post(f"/users/{auth_user['id']}/verify-password", json={"password": NEW_PASSWORD}).status_code == 401
    assert "auth_requests_total" in client.get("/metrics").text


@pytest.mark.parametrize(("state", "expected"), [("unknown", 404), ("wrong_password", 400), ("commit", 500)])
def test_password_change_rejects_failed_updates(auth_app, auth_user, commit_failure, state, expected):
    user_id = 99999999 if state == "unknown" else auth_user["id"]
    if state == "commit":
        commit_failure(auth_app.db.SessionLocal)
    client = TestClient(auth_app.app)
    response = client.post(f"/users/{user_id}/change-password", json={
        "current_password": NEW_PASSWORD if state == "wrong_password" else PASSWORD,
        "new_password": NEW_PASSWORD,
        "confirm_password": NEW_PASSWORD,
    })
    assert response.status_code == expected
    assert client.post(f"/users/{auth_user['id']}/verify-password", json={"password": PASSWORD}).status_code == 200


@pytest.mark.parametrize(("state", "expected"), [
    ("unknown", 404), ("unconfigured", 500), ("debt", 400), ("upstream", 503),
    ("network", 503), ("commit", 500), ("success", 200),
])
def test_account_deletion_preserves_user_when_unfinished(
    auth_app, auth_user, upstream_http, monkeypatch, commit_failure, state, expected
):
    if state == "unconfigured":
        monkeypatch.setattr(auth_app, "BALANCE_SERVICE_URL", "")
    if state == "commit":
        commit_failure(auth_app.db.SessionLocal)

    def respond(request):
        assert request.method == "DELETE"
        assert request.url.path == f"/accounts/{auth_user['id']}"
        if state == "network":
            raise httpx.ConnectError("fixture offline", request=request)
        return httpx.Response({"debt": 400, "upstream": 500}.get(state, 200), json={})

    upstream_http(respond)
    user_id = 99999999 if state == "unknown" else auth_user["id"]
    client = TestClient(auth_app.app)
    assert client.delete(f"/users/{user_id}").status_code == expected
    assert client.get(f"/users/{auth_user['id']}").status_code == (404 if state == "success" else 200)


@pytest.mark.parametrize(("state", "expected"), [
    ("mismatch", 400), ("unknown", 404), ("invalid", 400), ("login_token", 400), ("valid", 200),
])
def test_password_reset_requires_a_matching_reset_token(auth_app, auth_user, state, expected):
    if state == "invalid":
        token = "invalid-fixture-token"
    elif state == "login_token":
        token = auth_app.create_access_token({"sub": str(auth_user["id"])})
    else:
        email = "absent-user@example.com" if state == "unknown" else auth_user["email"]
        token = auth_app.create_password_reset_token(email)

    client = TestClient(auth_app.app)
    response = client.post("/reset-password", json={
        "token": token,
        "new_password": NEW_PASSWORD,
        "confirm_password": PASSWORD if state == "mismatch" else NEW_PASSWORD,
    })
    assert response.status_code == expected
    password = NEW_PASSWORD if state == "valid" else PASSWORD
    assert client.post(f"/users/{auth_user['id']}/verify-password", json={"password": password}).status_code == 200


@pytest.mark.parametrize("response_status", [200, 503, None])
def test_central_registration_is_nonblocking_when_upstream_fails(auth_app, upstream_http, monkeypatch, response_status):
    register = auth_app.register_user_in_central
    monkeypatch.setitem(register.__globals__, "CENTRAL_API_URL", "http://central.test")
    monkeypatch.setitem(register.__globals__, "CENTRAL_WALLET_TOKEN", "fixture-token")
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if response_status is None:
            raise httpx.ReadTimeout("fixture delay", request=request)
        return httpx.Response(response_status)

    upstream_http(respond)
    assert asyncio.run(register(7, "900000007", "Fixture", "fixture-access")) is None
    assert calls == ["/register-wallet"]


def test_auth_checks_required_configuration(monkeypatch):
    utils = Path(__file__).resolve().parents[2] / "auth_service" / "utils.py"
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        runpy.run_path(str(utils))
    monkeypatch.setenv("JWT_SECRET_KEY", "fixture-only-jwt-key-for-auth-tests")
    monkeypatch.delenv("BALANCE_SERVICE_URL", raising=False)
    assert runpy.run_path(str(utils))["BALANCE_SERVICE_URL"] is None


def test_auth_rejects_missing_expiry_and_tolerates_decoding_or_delivery_failure(auth_app, monkeypatch, capsys):
    values = auth_app.decode_token.__globals__
    jwt = values["jwt"]
    no_expiry = jwt.encode({"sub": "7"}, values["SECRET_KEY"], algorithm="HS256")
    assert auth_app.decode_token(no_expiry) is None
    monkeypatch.setattr(jwt, "decode", Mock(side_effect=RuntimeError("fixture decoder error")))
    assert auth_app.decode_token("fixture-token") is None
    monkeypatch.setattr(values["smtplib"], "SMTP", Mock(side_effect=OSError("fixture SMTP offline")))
    auth_app.send_reset_email("fixture@example.com", "fixture-token")
    assert "fixture SMTP offline" in capsys.readouterr().out
