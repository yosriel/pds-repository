from pathlib import Path
import os
import subprocess
import sys

import httpx
from fastapi.testclient import TestClient


def test_auth_requires_jwt_secret():
    auth_directory = Path(__file__).resolve().parents[2] / "auth_service"
    env = {**os.environ, "JWT_SECRET_KEY": "", "PYTHON_DOTENV_DISABLED": "1"}
    result = subprocess.run(
        [sys.executable, "-c", "import main"],
        cwd=auth_directory,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert "RuntimeError: JWT_SECRET_KEY" in result.stderr


def test_bank_stats_require_authentication(gateway_app, auth_app, monkeypatch):
    token = auth_app.create_access_token({"sub": "7"})
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.host == "auth.test":
            payload = auth_app.decode_token(request.url.params["token"])
            return httpx.Response(200, json=payload)
        assert request.url.host == "balance.test"
        assert request.headers["X-User-Id"] == "7"
        return httpx.Response(200, json={"total_loans": 3})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(gateway_app, "client", upstream)
    with TestClient(gateway_app.app) as client:
        assert client.get("/bank/stats").status_code == 401
        assert not calls
        response = client.get("/bank/stats", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json() == {"total_loans": 3}
    assert calls == ["/verify", "/bank/stats"]
