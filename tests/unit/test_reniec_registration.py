import httpx
import pytest
from fastapi.testclient import TestClient

@pytest.mark.parametrize(("provider_status", "registration_status"), [(200, 201), (404, 422), (503, 503)])
def test_registration_requires_reniec(auth_app, monkeypatch, provider_status, registration_status):
    payload = {
        "dni": f"12345{provider_status}",
        "email": f"reniec-{provider_status}@example.com",
        "phone_number": f"900000{provider_status}",
        "password": "fixture-password",
    }
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.host == "reniec.test":
            assert request.url.params["numero"] == payload["dni"]
            return httpx.Response(provider_status, json={"full_name": "Persona de Prueba"})
        assert request.url.host == "balance.test"
        assert request.url.path == "/accounts"
        return httpx.Response(201, json={})

    async_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client(
        transport=httpx.MockTransport(respond), **kwargs
    ))
    with TestClient(auth_app.app) as client:
        response = client.post("/register", json=payload)

    assert response.status_code == registration_status
    with auth_app.db.SessionLocal() as session:
        user = session.query(auth_app.User).filter_by(email=payload["email"]).one_or_none()
    if registration_status == 201:
        assert user.name == "Persona de Prueba"
        assert calls == ["/dni", "/accounts"]
    else:
        assert user is None
        assert calls == ["/dni"]
