"""
Pruebas funcionales de transición de estados (caja negra) para juntas.

Estados cubiertos:
- Membresía:  (invitación) pending --aceptar--> active
- Retiro:     pending --aprobar--> completed
              pending --rechazar--> rejected
Transiciones inválidas: un miembro pending no puede pedir retiros (403), un retiro
ya procesado no puede aprobarse otra vez (404) y solo el líder aprueba (403).

Requiere el sistema levantado (Gateway en localhost:8080), igual que el resto de tests/.
"""

import uuid

import pytest
import requests

from conftest import GATEWAY_URL, build_register_payload, register_and_login, central_deposit


# --- Funciones auxiliares ---

def headers_of(user: dict) -> dict:
    return {"Authorization": f"Bearer {user['token']}"}


def new_user() -> dict:
    return register_and_login(build_register_payload())


def get_balance(user: dict) -> float:
    r = requests.get(f"{GATEWAY_URL}/balance/me", headers=headers_of(user), timeout=10)
    r.raise_for_status()
    return float(r.json()["balance"])


def get_group_balance(group_id: int, user: dict) -> float:
    r = requests.get(f"{GATEWAY_URL}/group_balance/{group_id}", headers=headers_of(user), timeout=10)
    r.raise_for_status()
    return float(r.json()["balance"])


def request_withdrawal(group_id: int, user: dict, amount: float) -> requests.Response:
    return requests.post(f"{GATEWAY_URL}/groups/{group_id}/request-withdrawal",
                         json={"amount": amount, "reason": "Prueba de transición"},
                         headers=headers_of(user), timeout=15)


def approve(group_id: int, request_id: int, user: dict) -> requests.Response:
    return requests.post(f"{GATEWAY_URL}/groups/{group_id}/approve-withdrawal/{request_id}",
                         headers=headers_of(user), timeout=20)


def reject(group_id: int, request_id: int, user: dict) -> requests.Response:
    return requests.post(f"{GATEWAY_URL}/groups/{group_id}/reject-withdrawal/{request_id}",
                         headers=headers_of(user), timeout=15)


@pytest.fixture(scope="module")
def junta():
    """
    Junta con fondos: el líder deposita 100 y aporta 60 al grupo.
    El invitado queda con la invitación pendiente (estado pending).
    """
    leader, guest = new_user(), new_user()
    r = requests.post(f"{GATEWAY_URL}/groups", json={"name": f"Junta transiciones {uuid.uuid4()}"},
                      headers=headers_of(leader), timeout=15)
    r.raise_for_status()
    group_id = r.json()["id"]

    r = requests.post(f"{GATEWAY_URL}/groups/{group_id}/invite",
                      json={"phone_number_to_invite": guest["phone_number"]},
                      headers=headers_of(leader), timeout=15)
    r.raise_for_status()
    assert r.json()["status"] == "pending"

    central_deposit(leader["user_id"], 100.00).raise_for_status()
    r = requests.post(f"{GATEWAY_URL}/ledger/contribute", json={"group_id": group_id, "amount": 60.00},
                      headers={**headers_of(leader), "Idempotency-Key": str(uuid.uuid4())}, timeout=15)
    r.raise_for_status()
    return {"group_id": group_id, "leader": leader, "guest": guest}


# --- Membresía ---

def test_miembro_pending_no_puede_pedir_retiro(junta):
    """Transición inválida: con la invitación pendiente, el retiro se rechaza con 403."""
    r = request_withdrawal(junta["group_id"], junta["guest"], 10.00)

    assert r.status_code == 403, f"Esperado 403, recibido {r.status_code}. {r.text}"


def test_invitacion_pending_pasa_a_active_al_aceptar(junta):
    """Transición válida: al aceptar, la membresía pasa de pending a active."""
    r = requests.post(f"{GATEWAY_URL}/groups/me/accept/{junta['group_id']}",
                      headers=headers_of(junta["guest"]), timeout=15)

    assert r.status_code == 200, f"Esperado 200, recibido {r.status_code}. {r.text}"
    assert r.json()["status"] == "active"


# --- Retiros ---

def test_retiro_pending_a_rejected_y_no_se_puede_aprobar_despues(junta):
    """
    pending --rechazar--> rejected. Aprobar después es una transición inválida (404)
    y el saldo del grupo no cambia.
    """
    group_id, leader = junta["group_id"], junta["leader"]
    saldo_grupo = get_group_balance(group_id, leader)

    r = request_withdrawal(group_id, leader, 10.00)
    assert r.status_code == 201, f"Esperado 201, recibido {r.status_code}. {r.text}"
    assert r.json()["status"] == "pending"
    request_id = r.json()["id"]

    r = reject(group_id, request_id, leader)
    assert r.status_code == 200, f"Esperado 200, recibido {r.status_code}. {r.text}"
    assert r.json()["status"] == "rejected"

    r = approve(group_id, request_id, leader)
    assert r.status_code == 404, f"Esperado 404, recibido {r.status_code}. {r.text}"
    assert get_group_balance(group_id, leader) == pytest.approx(saldo_grupo)


def test_retiro_pending_a_completed_mueve_el_dinero_una_sola_vez(junta):
    """
    pending --aprobar--> completed: el grupo baja 20 y el miembro sube 20.
    Aprobar el mismo retiro otra vez es inválido (404) y no mueve dinero.
    """
    group_id, leader = junta["group_id"], junta["leader"]
    saldo_grupo, saldo_lider = get_group_balance(group_id, leader), get_balance(leader)

    r = request_withdrawal(group_id, leader, 20.00)
    assert r.status_code == 201, f"Esperado 201, recibido {r.status_code}. {r.text}"
    request_id = r.json()["id"]

    r = approve(group_id, request_id, leader)
    assert r.status_code == 200, f"Esperado 200, recibido {r.status_code}. {r.text}"
    assert r.json()["status"] == "completed"
    assert get_group_balance(group_id, leader) == pytest.approx(saldo_grupo - 20.00)
    assert get_balance(leader) == pytest.approx(saldo_lider + 20.00)

    r = approve(group_id, request_id, leader)
    assert r.status_code == 404, f"Esperado 404, recibido {r.status_code}. {r.text}"
    assert get_group_balance(group_id, leader) == pytest.approx(saldo_grupo - 20.00)


def test_solo_el_lider_aprueba(junta):
    """Transición inválida por rol: un miembro activo que no es líder recibe 403."""
    group_id = junta["group_id"]
    r = request_withdrawal(group_id, junta["guest"], 5.00)
    assert r.status_code == 201, f"Esperado 201, recibido {r.status_code}. {r.text}"

    r = approve(group_id, r.json()["id"], junta["guest"])

    assert r.status_code == 403, f"Esperado 403, recibido {r.status_code}. {r.text}"
