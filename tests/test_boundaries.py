"""
Pruebas funcionales (caja negra) por particiones de equivalencia y valores límite.

Los límites salen de los contratos vigentes:
- auth_service/schemas.py (UserCreate): DNI de 8 caracteres, contraseña >= 8, celular de 9 a 15.
- ledger_service/schemas.py (TransferRequest): monto > 0.
- balance_service/main.py (request_loan): monto > 0 y <= 500.00, un solo préstamo activo.

Requiere el sistema levantado (Gateway en localhost:8080), igual que el resto de tests/.
Se recomienda dejar DECOLECTA_TOKEN vacío para que el DNI se valide solo por formato.
"""

import uuid

import pytest
import requests

from conftest import GATEWAY_URL, build_register_payload, register_and_login, central_deposit


# --- Funciones auxiliares ---

def register(payload: dict) -> requests.Response:
    return requests.post(f"{GATEWAY_URL}/auth/register", json=payload, timeout=20)


def get_balance(headers: dict) -> float:
    r = requests.get(f"{GATEWAY_URL}/balance/me", headers=headers, timeout=10)
    r.raise_for_status()
    return float(r.json()["balance"])


def transfer(headers: dict, amount: float) -> requests.Response:
    """Transferencia BDI -> Happy Money (simulado) con una clave de idempotencia nueva."""
    payload = {"amount": amount, "to_bank": "HAPPY_MONEY", "destination_phone_number": "987654321"}
    headers = {**headers, "Idempotency-Key": str(uuid.uuid4())}
    return requests.post(f"{GATEWAY_URL}/ledger/transfer", json=payload, headers=headers, timeout=20)


def request_loan(headers: dict, amount: float, dni: str) -> requests.Response:
    payload = {"amount": amount, "dni": dni}
    headers = {**headers, "Idempotency-Key": str(uuid.uuid4())}
    return requests.post(f"{GATEWAY_URL}/request-loan", json=payload, headers=headers, timeout=20)


@pytest.fixture
def fresh_user():
    """Usuario nuevo con saldo 0 (cada prueba de montos parte de un estado conocido)."""
    payload = build_register_payload()
    user = register_and_login(payload)
    user["dni"] = payload["dni"]
    user["headers"] = {"Authorization": f"Bearer {user['token']}"}
    return user


# --- Registro: particiones de DNI, contraseña y celular ---

@pytest.mark.parametrize(
    "campo, valor, esperado",
    [
        ("dni", "1234567", 422),           # 7 caracteres: límite inferior inválido
        ("dni", "123456789", 422),         # 9 caracteres: límite superior inválido
        ("password", "1234567", 422),      # 7 caracteres: debajo del mínimo
        ("password", "12345678", 201),     # 8 caracteres: mínimo válido
        ("phone_number", "98765432", 422), # 8 caracteres: debajo del mínimo
        ("phone_number", "9" * 16, 422),   # 16 caracteres: encima del máximo
    ],
)
def test_registro_limites(campo, valor, esperado):
    """Cada caso cambia un solo campo de un registro válido (una clase por prueba)."""
    payload = build_register_payload()
    payload[campo] = valor

    r = register(payload)

    assert r.status_code == esperado, \
        f"{campo}={valor!r}: esperado {esperado}, recibido {r.status_code}. Respuesta: {r.text}"


@pytest.mark.parametrize("longitud", [9, 15])
def test_registro_celular_limites_validos(longitud):
    """9 y 15 caracteres son los extremos válidos del celular."""
    payload = build_register_payload()
    payload["phone_number"] = "9" + str(uuid.uuid4().int)[: longitud - 1]

    r = register(payload)

    assert r.status_code == 201, f"Celular de {longitud} caracteres rechazado: {r.status_code} {r.text}"


# --- Transferencias: partición del monto y límite del saldo ---

@pytest.mark.parametrize("monto", [0, -1])
def test_transferencia_monto_no_positivo_rechazada(fresh_user, monto):
    """Monto <= 0 pertenece a la clase inválida (TransferRequest exige gt=0)."""
    r = transfer(fresh_user["headers"], monto)

    assert r.status_code == 422, f"Monto {monto}: esperado 422, recibido {r.status_code}. {r.text}"


def test_transferencia_limites_del_saldo(fresh_user):
    """
    Con saldo 100.00:
    - 100.01 (saldo + 0.01) se rechaza con 400 y el saldo no cambia.
    - 100.00 (saldo exacto) se aprueba y el saldo queda en 0.
    """
    central_deposit(fresh_user["user_id"], 100.00).raise_for_status()
    assert get_balance(fresh_user["headers"]) == pytest.approx(100.00)

    r_excede = transfer(fresh_user["headers"], 100.01)
    assert r_excede.status_code == 400, f"Esperado 400, recibido {r_excede.status_code}. {r_excede.text}"
    assert get_balance(fresh_user["headers"]) == pytest.approx(100.00)

    r_exacto = transfer(fresh_user["headers"], 100.00)
    assert r_exacto.status_code == 201, f"Esperado 201, recibido {r_exacto.status_code}. {r_exacto.text}"
    assert get_balance(fresh_user["headers"]) == pytest.approx(0.00)


# --- Préstamos: límite de S/ 500 y regla de un préstamo activo ---

def test_prestamo_dni_invalido_rechazado(fresh_user):
    """DNI de 7 dígitos con monto válido: validar_dni_reniec responde 400."""
    r = request_loan(fresh_user["headers"], 100.00, "1234567")

    assert r.status_code == 400, f"Esperado 400, recibido {r.status_code}. {r.text}"
    assert get_balance(fresh_user["headers"]) == pytest.approx(0.00)


def test_prestamo_monto_cero_rechazado(fresh_user):
    """Monto 0: clase inválida (DepositRequest exige gt=0)."""
    r = request_loan(fresh_user["headers"], 0, fresh_user["dni"])

    assert r.status_code == 422, f"Esperado 422, recibido {r.status_code}. {r.text}"


def test_prestamo_sobre_el_limite_rechazado(fresh_user):
    """500.01: un centavo sobre MAX_LOAN -> 400 y no se abona nada."""
    r = request_loan(fresh_user["headers"], 500.01, fresh_user["dni"])

    assert r.status_code == 400, f"Esperado 400, recibido {r.status_code}. {r.text}"
    assert get_balance(fresh_user["headers"]) == pytest.approx(0.00)


def test_prestamo_en_el_limite_aprobado_y_segundo_rechazado(fresh_user):
    """
    500.00 (límite exacto) se aprueba y abona el principal.
    Un segundo préstamo con uno activo se rechaza con 400 (regla de negocio).
    """
    r = request_loan(fresh_user["headers"], 500.00, fresh_user["dni"])
    assert r.status_code == 200, f"Esperado 200, recibido {r.status_code}. {r.text}"
    assert get_balance(fresh_user["headers"]) == pytest.approx(500.00)

    r_segundo = request_loan(fresh_user["headers"], 10.00, fresh_user["dni"])
    assert r_segundo.status_code == 400, f"Esperado 400, recibido {r_segundo.status_code}. {r_segundo.text}"
    assert "activo" in r_segundo.text
