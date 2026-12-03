"""
Configuraciones y fixtures compartidos para las pruebas automatizadas con pytest.
Define la URL base del Gateway y crea un usuario de prueba con token al inicio de la sesión.
"""

import pytest
import requests
import uuid
import random
import os # Para leer CENTRAL_WALLET_TOKEN del entorno (o default)
from dotenv import load_dotenv

# Cargar variables de entorno (para CENTRAL_WALLET_TOKEN)
# Asume que hay un .env en gateway_service/ o que la variable está en el entorno
load_dotenv(dotenv_path='.env')
load_dotenv(dotenv_path='./gateway_service/.env')

# URL base del API Gateway
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8080")
# Token que el Gateway exige en el webhook de la API Central (ver gateway_service/.env.example)
CENTRAL_WALLET_TOKEN = os.getenv("CENTRAL_WALLET_TOKEN", "pixel-token")
TEST_PASSWORD = "password123" # El esquema UserCreate exige mínimo 8 caracteres


def build_register_payload(email: str = None, password: str = TEST_PASSWORD) -> dict:
    """
    Construye un payload válido para /auth/register según el esquema UserCreate actual:
    DNI de 8 dígitos, email, contraseña (>= 8) y celular (9 a 15 caracteres).
    DNI y celular son únicos en auth_service, por eso se generan aleatorios.
    """
    dni = f"{random.randint(10000000, 99999999)}"
    phone = f"9{random.randint(0, 99999999):08d}"
    return {
        "dni": dni,
        "email": email or f"testuser_{uuid.uuid4()}@example.com",
        "password": password,
        "phone_number": phone,
    }


def register_and_login(register_payload: dict) -> dict:
    """
    Registra un usuario y luego inicia sesión.
    Devuelve un diccionario con email, phone_number, user_id y token.
    """
    register_url = f"{GATEWAY_URL}/auth/register"
    r_register = requests.post(register_url, json=register_payload, timeout=20)
    r_register.raise_for_status()

    login_url = f"{GATEWAY_URL}/auth/login"
    login_payload = {"username": register_payload["email"], "password": register_payload["password"]} # username = email para login form
    r_login = requests.post(login_url, data=login_payload, timeout=10)
    r_login.raise_for_status()
    token_data = r_login.json()

    return {
        "email": register_payload["email"],
        "phone_number": register_payload["phone_number"],
        "user_id": token_data["user_id"], # /auth/login devuelve user_id junto al token
        "token": token_data["access_token"],
    }


def central_deposit(user_id: int, amount: float, central_tx_id: str = None) -> requests.Response:
    """
    Abona saldo a un usuario mediante el webhook de la API Central (/api/v1/central/deposit),
    que es el único flujo de depósito expuesto por el Gateway en esta versión.
    La idempotencia se basa en 'centralTransactionId': reenviar el mismo ID no duplica el abono.
    """
    deposit_url = f"{GATEWAY_URL}/api/v1/central/deposit"
    payload = {
        "internalWalletId": user_id,
        "monto": amount,
        "centralTransactionId": central_tx_id or f"test-{uuid.uuid4()}",
        "fromAppName": "PYTEST",
        "fromUserName": "Suite de pruebas",
    }
    headers = {"X-Wallet-Token": CENTRAL_WALLET_TOKEN}
    return requests.post(deposit_url, json=payload, headers=headers, timeout=15)


@pytest.fixture(scope="session")
def test_user_token():
    """
    Fixture de sesión: Se ejecuta una vez al inicio de todas las pruebas.
    1. Registra un usuario único para la sesión de pruebas (con DNI y celular).
    2. Inicia sesión con ese usuario para obtener un token JWT y su user_id.
    3. Devuelve un diccionario con email, phone_number, user_id y token.
    """
    register_payload = build_register_payload()
    print(f"\n[Fixture] Registrando usuario de prueba: {register_payload['email']}...")
    try:
        user = register_and_login(register_payload)
        print(f"[Fixture] Registro y login OK, user_id obtenido: {user['user_id']}")
        return user
    except requests.exceptions.RequestException as e:
        pytest.fail(f"Fallo CRÍTICO en fixture: No se pudo registrar o iniciar sesión. Error: {e}\nRespuesta: {e.response.text if e.response is not None else 'N/A'}")
    except (KeyError, ValueError) as e:
        pytest.fail(f"Fallo CRÍTICO en fixture: Respuesta de login sin user_id o access_token. Error: {e}")


@pytest.fixture(scope="session")
def auth_headers(test_user_token):
    """Fixture simple para obtener las cabeceras de autorización Bearer."""
    return {"Authorization": f"Bearer {test_user_token['token']}"}


@pytest.fixture
def idempotency_key() -> str:
    """Fixture para generar una clave de idempotencia UUID única para cada prueba."""
    return str(uuid.uuid4())


@pytest.fixture
def new_test_user():
    def create():
        return register_and_login(build_register_payload())

    return create


@pytest.fixture
def simulated_providers():
    if os.getenv("PIXEL_MONEY_FIXTURES") != "1":
        pytest.skip("Requiere el entorno aislado tests/fixtures/compose.yml.")
