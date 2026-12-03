"""
Pruebas de seguridad (caja negra) definidas en el APF1 como S1 a S6, más los casos
de la versión 2 (sesión única y webhook central).

S1 (login con credenciales inválidas -> 401) está en tests/test_auth.py.
Requiere el sistema levantado (Gateway en localhost:8080, interbank en localhost:8090).
S4 consulta MariaDB en localhost:3307 con la configuración del entorno de pruebas.
"""

import base64
import json
import os

import pytest
import requests
from dotenv import dotenv_values

from conftest import GATEWAY_URL, build_register_payload, register_and_login

INTERBANK_URL = "http://localhost:8090"


def b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def b64url_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


@pytest.fixture(scope="module")
def user():
    payload = build_register_payload()
    u = register_and_login(payload)
    u["password"] = payload["password"]
    return u


def get_balance_status(token: str) -> int:
    return requests.get(f"{GATEWAY_URL}/balance/me", headers={"Authorization": f"Bearer {token}"}, timeout=10).status_code


def test_s2_acceso_sin_jwt_rechazado():
    """S2: una ruta protegida sin cabecera Authorization responde 401."""
    r = requests.get(f"{GATEWAY_URL}/balance/me", timeout=10)

    assert r.status_code == 401, f"Esperado 401, recibido {r.status_code}. {r.text}"


def test_s3_jwt_invalido_rechazado():
    """S3: un token con formato JWT pero sin firma válida responde 401."""
    status = get_balance_status("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.firma-invalida")

    assert status == 401, f"Esperado 401, recibido {status}"


def test_s4_contrasena_almacenada_como_hash_bcrypt(user):
    """S4: la contraseña se guarda como hash bcrypt ($2...), nunca en texto plano."""
    pymysql = pytest.importorskip("pymysql")
    env = {**dotenv_values("./auth_service/.env"), **os.environ}
    if not all(env.get(name) for name in ("DB_USER", "DB_PASS", "DB_NAME")):
        pytest.skip("Configura DB_USER, DB_PASS y DB_NAME para verificar el hash almacenado.")
    conn = pymysql.connect(host="127.0.0.1", port=int(os.getenv("DB_PORT_HOST", 3307)),
                           user=env["DB_USER"], password=env["DB_PASS"], database=env["DB_NAME"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT hashed_password FROM users WHERE email = %s", (user["email"],))
            (hashed,) = cur.fetchone()
    finally:
        conn.close()

    assert hashed != user["password"], "La contraseña está guardada en texto plano"
    assert hashed.startswith("$2"), "El hash no tiene formato bcrypt."


def test_s5_transferencia_interbancaria_sin_api_key_rechazada():
    """
    S5: el banco simulado rechaza la transferencia sin X-API-KEY (422, cabecera obligatoria)
    y con una clave incorrecta (401).
    """
    payload = {"origin_bank": "PIXEL_MONEY", "origin_account_id": "1", "destination_bank": "HAPPY_MONEY",
               "destination_phone_number": "987654321", "amount": 10.0, "currency": "PEN",
               "transaction_id": "00000000-0000-0000-0000-000000000000", "description": "Prueba S5"}

    sin_clave = requests.post(f"{INTERBANK_URL}/interbank/transfers", json=payload, timeout=10)
    clave_falsa = requests.post(f"{INTERBANK_URL}/interbank/transfers", json=payload,
                                headers={"X-API-KEY": "clave-falsa"}, timeout=10)

    assert sin_clave.status_code == 422, f"Sin clave: esperado 422, recibido {sin_clave.status_code}"
    assert clave_falsa.status_code == 401, f"Clave falsa: esperado 401, recibido {clave_falsa.status_code}"


def test_s6_token_manipulado_rechazado(user):
    """S6: cambiar el usuario (sub) dentro de un token válido invalida la firma: 401."""
    header, payload, signature = user["token"].split(".")
    data = json.loads(b64url_decode(payload))
    data["sub"] = str(int(data["sub"]) + 1)
    forged = ".".join([header, b64url_encode(json.dumps(data).encode()), signature])

    status = get_balance_status(forged)

    assert status == 401, f"Esperado 401, recibido {status}"


def test_s7_sesion_unica_invalida_el_token_anterior():
    """S7 (versión 2): un segundo inicio de sesión invalida el token del primero."""
    payload = build_register_payload()
    primero = register_and_login(payload)
    r = requests.post(f"{GATEWAY_URL}/auth/login",
                      data={"username": payload["email"], "password": payload["password"]}, timeout=10)
    r.raise_for_status()
    segundo = r.json()["access_token"]

    assert get_balance_status(primero["token"]) == 401, "El token de la sesión anterior sigue activo"
    assert get_balance_status(segundo) == 200


def test_s8_webhook_central_con_token_falso_rechazado(user):
    """S8 (versión 2): el webhook de depósitos rechaza un token de wallet incorrecto con 401."""
    r = requests.post(f"{GATEWAY_URL}/api/v1/central/deposit",
                      json={"internalWalletId": user["user_id"], "monto": 10.0, "centralTransactionId": "test-falso"},
                      headers={"X-Wallet-Token": "token-falso"}, timeout=10)

    assert r.status_code == 401, f"Esperado 401, recibido {r.status_code}. {r.text}"


def test_s9_estadisticas_del_banco_requieren_autenticacion(user):
    """S9: el Gateway exige una sesión activa para consultar estadísticas."""
    endpoint = f"{GATEWAY_URL}/bank/stats"
    assert requests.get(endpoint, timeout=10).status_code == 401
    authenticated = requests.get(endpoint, headers={"Authorization": f"Bearer {user['token']}"}, timeout=10)
    assert authenticated.status_code == 200
