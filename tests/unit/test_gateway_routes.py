from collections import OrderedDict
from unittest.mock import AsyncMock
import asyncio
import json
import runpy
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient


HEADERS = {"Authorization": "Bearer fixture-session"}


@pytest.fixture
def gateway_client(gateway_app, monkeypatch):
    def create(handler):
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(gateway_app, "client", upstream)
        return TestClient(gateway_app.app)

    return create


def verify(request):
    return httpx.Response(200, json={"sub": "7"})


@pytest.mark.parametrize(("method", "route", "destination"), [
    ("GET", "/ledger/analytics/daily_balance/me", "/analytics/daily_balance/7"),
    ("GET", "/groups/me", "/groups/me"),
    ("DELETE", "/groups/me/reject/4", "/groups/me/reject/4"),
    ("DELETE", "/groups/4/kick/8", "/groups/4/kick/8"),
    ("DELETE", "/groups/4", "/groups/4"),
    ("GET", "/groups/4/withdrawal-requests", "/groups/4/withdrawal-requests"),
    ("DELETE", "/auth/me", "/users/7"),
])
def test_gateway_forwards_authenticated_operations(gateway_client, method, route, destination):
    def respond(request):
        if request.url.path == "/verify":
            return verify(request)
        assert request.url.path == destination
        assert request.method == method
        assert request.headers["X-User-ID"] == "7"
        return httpx.Response(200, json={"forwarded": True})

    with gateway_client(respond) as client:
        assert client.request(method, route, headers=HEADERS).json() == {"forwarded": True}
        assert "gateway_requests_total" in client.get("/metrics").text
        assert client.options(route).status_code == 405


@pytest.mark.parametrize(("auth_outcome", "expected"), [
    ({}, 401), ({"sub": "not-a-number"}, 401), (None, 503),
])
def test_gateway_handles_incomplete_identity_or_auth_unavailability(gateway_client, auth_outcome, expected):
    def respond(request):
        assert request.url.path == "/verify"
        if auth_outcome is None:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(200, json=auth_outcome)

    with gateway_client(respond) as client:
        assert client.get("/balance/me", headers=HEADERS).status_code == expected


def test_gateway_converts_unhandled_route_errors_to_500(gateway_app):
    request = Request({"type": "http", "method": "GET", "path": "/health", "headers": []})
    response = asyncio.run(gateway_app.combined_middleware(
        request, AsyncMock(side_effect=RuntimeError("fixture downstream error"))
    ))
    assert response.status_code == 500


def test_gateway_requires_user_state_when_injecting_identity(gateway_app):
    request = Request({"type": "http", "method": "GET", "path": "/balance/me", "headers": []})
    with pytest.raises(HTTPException) as raised:
        asyncio.run(gateway_app.get_current_user_id(request))
    assert raised.value.status_code == 403

    request = Request(
        {"type": "http", "method": "POST", "path": "/ledger/transfer/p2p",
         "headers": [(b"content-type", b"application/json")]},
        receive=AsyncMock(return_value={"type": "http.request", "body": b"{}"}),
    )
    with pytest.raises(HTTPException) as raised:
        asyncio.run(gateway_app.forward_request(request, "http://ledger.test/transfer/p2p", inject_user_id=True))
    assert raised.value.status_code == 500


@pytest.mark.parametrize(("outcome", "expected"), [("raw", 202), ("connect", 503), ("timeout", 500)])
def test_gateway_forwarding_handles_raw_bodies_and_connection_failures(gateway_client, outcome, expected):
    def respond(request):
        assert request.url.path == "/login"
        if outcome == "connect":
            raise httpx.ConnectError("offline", request=request)
        if outcome == "timeout":
            raise httpx.ReadTimeout("fixture delay", request=request)
        assert request.content == b"example"
        return httpx.Response(202, text="fixture upstream response")

    with gateway_client(respond) as client:
        response = client.post("/auth/login", content=b"example")
        assert response.status_code == expected
        if outcome == "raw":
            assert response.text == "fixture upstream response"


@pytest.mark.parametrize(("local", "external", "expected_options", "name"), [
    (200, [{"appName": "OTHER", "userName": "Central"}, {}], {"PIXEL MONEY", "OTHER"}, "Local"),
    (404, {"appName": "OTHER", "userName": "Central"}, {"OTHER"}, "Central"),
    (404, [], set(), "Usuario Desconocido"),
    (None, None, set(), "Usuario Desconocido"),
    (404, 404, set(), "Usuario Desconocido"),
    (404, "disabled", set(), "Usuario Desconocido"),
])
def test_phone_directory_resolves_available_wallets(
    gateway_client, upstream_http, monkeypatch, local, external, expected_options, name
):
    def respond(request):
        if request.url.path == "/verify":
            return verify(request)
        if request.url.host == "auth.test":
            if local is None:
                raise httpx.ConnectError("fixture auth offline", request=request)
            return httpx.Response(local, json={"name": "Local"})
        if external is None:
            raise httpx.ConnectError("fixture Central offline", request=request)
        if external == 404:
            return httpx.Response(404)
        return httpx.Response(200, json={"data": external})

    monkeypatch.setenv("CENTRAL_API_URL", "" if external == "disabled" else "http://central.test/")
    monkeypatch.setenv("CENTRAL_WALLET_TOKEN", "fixture-central-token")
    with gateway_client(respond) as client:
        upstream_http(respond)
        response = client.get("/p2p/directory/900100200", headers=HEADERS)
        assert response.status_code == 200
        assert set(response.json()["options"]) == expected_options
        assert response.json()["name"] == name
        assert client.get("/p2p/directory/bad", headers=HEADERS).status_code == 400


def test_gateway_password_reset_throttle_expires_and_evicts_old_entries(gateway_client, gateway_app, monkeypatch):
    attempts = OrderedDict((str(index), (0, 1)) for index in range(4096))
    monkeypatch.setattr(gateway_app, "password_reset_attempts", attempts)
    end = "/auth/request-password-reset"
    with gateway_client(lambda _: httpx.Response(200, json={} )) as client:
        assert client.post(end, json={}).status_code == 200
        assert len(attempts) == 4096
        for _ in range(4):
            assert client.post(end, json={}).status_code == 200
        assert client.post(end, json={}).status_code == 429
        attempts["testclient"] = (0, 5)
        assert client.post(end, json={}).status_code == 200


@pytest.mark.parametrize(("outcome", "expected", "calls"), [
    ("invalid_json", 400, []), ("no_password", 400, []), ("password_denied", 401, []),
    ("auth_offline", 503, []), ("wallet", 201, ["/transfer/p2p"]),
    ("retry", 201, ["/transfers/outbound-central"] * 2),
    ("exhaustion", 503, ["/transfers/outbound-central"] * 5),
])
def test_gateway_central_transfer_routing_and_retry(
    gateway_client, gateway_app, monkeypatch, outcome, expected, calls
):
    forwarded = []

    def respond(request):
        if request.url.path == "/verify":
            return verify(request)
        if request.url.path == "/users/7/verify-password":
            if outcome == "auth_offline":
                raise httpx.ConnectError("fixture auth offline", request=request)
            return httpx.Response(401 if outcome == "password_denied" else 200, json={})
        forwarded.append(request.url.path)
        assert json.loads(request.content)["user_id"] == 7
        if outcome == "exhaustion" or (outcome == "retry" and len(forwarded) == 1):
            raise httpx.ConnectTimeout("fixture retry", request=request)
        return httpx.Response(201, json={"processed": True})

    monkeypatch.setattr(gateway_app.asyncio, "sleep", AsyncMock())
    with gateway_client(respond) as client:
        endpoint = "/ledger/transfer-central"
        if outcome == "invalid_json":
            response = client.post(endpoint, content=b"{", headers=HEADERS)
        else:
            transfer = {"to_bank": "PIXEL MONEY" if outcome == "wallet" else "OTHER"}
            if outcome != "no_password":
                transfer["confirmationPassword"] = "fixture-password"
            response = client.post(endpoint, headers=HEADERS, json=transfer)
        assert response.status_code == expected
        assert forwarded == calls


def test_gateway_fails_startup_without_required_urls(monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.delenv("AUTH_SERVICE_URL", raising=False)
    gateway = Path(__file__).resolve().parents[2] / "gateway_service" / "main.py"
    with pytest.raises(EnvironmentError, match="AUTH_SERVICE_URL"):
        runpy.run_path(str(gateway))
