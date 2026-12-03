"""Pruebas automatizadas para los endpoints de autenticación (/auth/*)."""

import requests
import uuid
from time import monotonic, sleep
import pytest # Importar pytest para mensajes de error más claros

# Importar la URL base desde conftest
from conftest import GATEWAY_URL, TEST_PASSWORD, build_register_payload, central_deposit

def test_register_duplicate_email(test_user_token):
    """
    Verifica que el endpoint /auth/register devuelve un error (400 o 409)
    cuando se intenta registrar un email que ya existe.
    Utiliza el email del usuario creado en la fixture 'test_user_token'.
    """
    existing_email = test_user_token['email']
    # Payload completo (DNI y celular nuevos) para que el rechazo se deba solo al email repetido
    register_payload = build_register_payload(email=existing_email, password="some_other_password")
    register_url = f"{GATEWAY_URL}/auth/register"

    print(f"\n[Test] Intentando registrar email duplicado: {existing_email}...")
    r = requests.post(register_url, json=register_payload, timeout=10)

    # El servicio auth_service debería devolver 400 (Bad Request) o 409 (Conflict)
    expected_status_codes = [400, 409]
    assert r.status_code in expected_status_codes, \
        f"Registro duplicado fallido. Esperado status {expected_status_codes}, recibido {r.status_code}. Respuesta: {r.text}"
    print(f"[Test] Registro duplicado correctamente rechazado con status {r.status_code}.")

def test_login_invalid_credentials():
    """
    Verifica que el endpoint /auth/login devuelve un error 401 (Unauthorized)
    cuando se proporcionan credenciales incorrectas (email no existente o contraseña errónea).
    """
    # Usamos un email aleatorio que garantizamos no existe
    non_existent_email = f"nouser_{uuid.uuid4()}@example.com"
    login_payload = {"username": non_existent_email, "password": "wrong_password"} # username=email para form-data
    login_url = f"{GATEWAY_URL}/auth/login"

    print(f"\n[Test] Intentando login con credenciales inválidas: {non_existent_email}...")
    r = requests.post(login_url, data=login_payload, timeout=10)

    # Esperamos un error 401 (Unauthorized)
    assert r.status_code == 401, \
        f"Login inválido fallido. Esperado status 401, recibido {r.status_code}. Respuesta: {r.text}"
    print(f"[Test] Login inválido correctamente rechazado con status 401.")
def test_change_password(new_test_user):
    user = new_test_user()
    headers = {"Authorization": f"Bearer {user['token']}"}
    endpoint = f"{GATEWAY_URL}/auth/change-password"
    new_password = "fixture-nueva-clave"
    payload = {
        "current_password": TEST_PASSWORD,
        "new_password": new_password,
        "confirm_password": "fixture-confirmacion-incorrecta",
    }
    assert requests.post(endpoint, json=payload, timeout=10).status_code == 401
    assert requests.post(endpoint, json=payload, headers=headers, timeout=10).status_code == 400
    payload["confirm_password"] = new_password
    response = requests.post(endpoint, json=payload, headers=headers, timeout=10)
    assert response.status_code == 200, response.text

    login = f"{GATEWAY_URL}/auth/login"
    assert requests.post(login, data={"username": user["email"], "password": TEST_PASSWORD}, timeout=10).status_code == 401
    response = requests.post(login, data={"username": user["email"], "password": new_password}, timeout=10)
    assert response.status_code == 200, response.text
    assert response.json()["user_id"] == user["user_id"]


def test_password_reset_keeps_email_private(simulated_providers, new_test_user):
    user = new_test_user()
    unknown_email = f"unknown-{uuid.uuid4()}@example.com"
    endpoint = f"{GATEWAY_URL}/auth/request-password-reset"
    known = requests.post(endpoint, json={"email": user["email"]}, timeout=10)
    unknown = requests.post(endpoint, json={"email": unknown_email}, timeout=10)
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()

    def messages_for(email):
        response = requests.get(
            "http://localhost:8025/api/v2/search", params={"kind": "to", "query": email}, timeout=5
        )
        response.raise_for_status()
        return response.json()["items"]

    deadline = monotonic() + 6
    messages = messages_for(user["email"])
    while not messages and monotonic() < deadline:
        sleep(0.25)
        messages = messages_for(user["email"])
    assert len(messages) == 1
    body = messages[0]["Content"]["Body"]
    assert "reset-password?token" in body
    assert not messages_for(unknown_email)


@pytest.mark.parametrize(("balance", "expected"), [(0, 200), (25, 400)])
def test_account_closure_preserves_unsettled_wallets(new_test_user, balance, expected):
    user = new_test_user()
    headers = {"Authorization": f"Bearer {user['token']}"}
    if balance:
        central_deposit(user["user_id"], balance).raise_for_status()
    response = requests.delete(f"{GATEWAY_URL}/auth/me", headers=headers, timeout=15)
    assert response.status_code == expected
    profile = requests.get(f"{GATEWAY_URL}/auth/me", headers=headers, timeout=10)
    assert profile.status_code == (401 if balance == 0 else 200)
    if balance:
        wallet = requests.get(f"{GATEWAY_URL}/balance/me", headers=headers, timeout=10)
        wallet.raise_for_status()
        assert float(wallet.json()["balance"]) == balance
