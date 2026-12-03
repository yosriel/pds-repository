# tests/test_groups.py (Versión 2.0)
"""Pruebas automatizadas para el flujo de Billeteras Grupales (BDG)."""

import requests
import pytest
import uuid
import time

from conftest import GATEWAY_URL, test_user_token, auth_headers, build_register_payload, register_and_login, central_deposit

# --- Fixture para un SEGUNDO usuario ---
@pytest.fixture(scope="module")
def second_user_token():
    """
    Fixture de módulo: Crea un SEGUNDO usuario (el invitado) para las pruebas.
    """
    register_payload = build_register_payload(email=f"test_guest_user_{uuid.uuid4()}@example.com")
    print(f"\n[Fixture BDG] Registrando SEGUNDO usuario (invitado): {register_payload['email']}...")
    try:
        user = register_and_login(register_payload)
        print(f"[Fixture BDG] SEGUNDO usuario (invitado) creado. ID: {user['user_id']}")
        return user
    except Exception as e:
        pytest.fail(f"Fallo CRÍTICO en fixture 'second_user_token': {e}")


# --- Función Auxiliar (la misma de test_ledger.py) ---
def get_current_balance(headers: dict) -> float:
    """Obtiene el saldo BDI actual del usuario autenticado."""
    balance_url = f"{GATEWAY_URL}/balance/me"
    try:
        r = requests.get(balance_url, headers=headers, timeout=10)
        r.raise_for_status()
        return float(r.json()["balance"])
    except Exception as e:
        pytest.fail(f"Fallo al obtener saldo BDI actual: {e}")
        return 0.0

def get_group_balance(group_id: int, headers: dict) -> float:
    """Obtiene el saldo BDG actual del grupo a través del Gateway (/group_balance/{id})."""
    group_balance_url = f"{GATEWAY_URL}/group_balance/{group_id}"
    try:
        r = requests.get(group_balance_url, headers=headers, timeout=10)
        r.raise_for_status()
        return float(r.json()["balance"])
    except Exception as e:
        pytest.fail(f"Fallo al obtener saldo BDG: {e}")
        return 0.0

# --- Pruebas del Flujo Grupal ---

@pytest.fixture(scope="module")
def setup_funds(test_user_token, auth_headers):
    """
    Fixture de módulo: Deposita fondos una vez para todas las pruebas en este archivo.
    """
    print("\n[Fixture BDG] Depositando fondos para pruebas de grupos...")
    deposit_amount = 500.0
    
    try:
        # Depósito por el webhook de la API Central (único flujo de depósito del Gateway)
        r = central_deposit(test_user_token["user_id"], deposit_amount)
        r.raise_for_status()
        initial_balance = get_current_balance(auth_headers)
        assert initial_balance >= deposit_amount
        print(f"[Fixture BDG] Fondos depositados. Saldo BDI actual: {initial_balance}")
        return initial_balance
    except Exception as e:
        pytest.fail(f"Fallo en fixture BDG: No se pudo depositar fondos. Error: {e}")

@pytest.fixture(scope="module")
def created_group(auth_headers) -> int:
    """
    Fixture de módulo: Crea un grupo una vez para todas las pruebas en este archivo.
    Devuelve el ID del grupo creado.
    """
    print("\n[Fixture BDG] Creando grupo de prueba...")
    group_url = f"{GATEWAY_URL}/groups"
    group_name = f"Grupo de Prueba {uuid.uuid4()}"
    payload = {"name": group_name}
    
    try:
        r = requests.post(group_url, json=payload, headers=auth_headers, timeout=15)
        r.raise_for_status()
        group_data = r.json()
        group_id = group_data.get("id")
        assert group_id is not None
        print(f"[Fixture BDG] Grupo '{group_name}' (ID: {group_id}) creado.")
        return group_id
    except Exception as e:
        pytest.fail(f"Fallo en fixture BDG: No se pudo crear el grupo. Error: {e}")

def test_group_creation(created_group, auth_headers, test_user_token):
    """
    Verifica que el grupo se creó correctamente y el líder es miembro.
    """
    print(f"\n[Test] Verificando creación del grupo ID: {created_group}...")
    group_url = f"{GATEWAY_URL}/groups/{created_group}"
    
    r = requests.get(group_url, headers=auth_headers, timeout=10)
    r.raise_for_status()
    group_data = r.json()
    
    assert group_data["id"] == created_group
    assert group_data["leader_user_id"] == test_user_token["user_id"]
    assert len(group_data["members"]) == 1, "El grupo debe tener 1 miembro (el líder) al crearse"
    assert group_data["members"][0]["user_id"] == test_user_token["user_id"]
    assert group_data["members"][0]["role"] == "leader", "El creador debe tener rol 'leader'"
    print(f"[Test] Creación de grupo verificada.")


def test_invite_member(created_group, auth_headers, second_user_token):
    """
    Verifica que el líder del grupo puede invitar a un nuevo miembro.
    """
    group_id = created_group
    guest_user_id = second_user_token["user_id"]
    invite_url = f"{GATEWAY_URL}/groups/{group_id}/invite"
    
    print(f"\n[Test] Invitación BDG: Líder (dueño de auth_headers) invitando a user {guest_user_id} al grupo {group_id}...")
    
    # La invitación se hace por número de celular (GroupInviteRequest)
    payload = {"phone_number_to_invite": second_user_token["phone_number"]}
    
    try:
        # 1. Enviar la invitación
        r_invite = requests.post(invite_url, json=payload, headers=auth_headers, timeout=15)
        r_invite.raise_for_status()
        member_data = r_invite.json()
        
        assert member_data["group_id"] == group_id
        assert member_data["user_id"] == guest_user_id
        assert member_data["role"] == "member"
        assert member_data["status"] == "pending", "La invitación debe quedar pendiente de aceptación"
        print(f"[Test] Invitación BDG: Invitación exitosa.")
        
        # 2. Verificar que el miembro está en la lista del grupo
        group_url = f"{GATEWAY_URL}/groups/{group_id}"
        r_group = requests.get(group_url, headers=auth_headers, timeout=10)
        r_group.raise_for_status()
        group_data = r_group.json()
        
        assert len(group_data["members"]) == 2, "El grupo debe tener 2 miembros (líder + invitado pendiente) después de la invitación"
        
        member_ids = {m["user_id"] for m in group_data["members"]}
        assert guest_user_id in member_ids, "El ID del invitado no se encontró en la lista de miembros"
        print(f"[Test] Invitación BDG: Verificado, el grupo ahora tiene 2 miembros.")

    except requests.exceptions.RequestException as e:
        error_text = e.response.text if e.response is not None else "Sin respuesta"
        pytest.fail(f"Fallo en prueba de invitación: Error en {invite_url}. Status: {e.response.status_code if e.response is not None else 'N/A'}. Error: {e}\nRespuesta: {error_text}")
    except Exception as e:
        pytest.fail(f"Fallo inesperado en prueba de invitación: {e}")


def test_group_contribution(setup_funds, created_group, auth_headers, idempotency_key):
    """
    Verifica el flujo de aporte BDI -> BDG.
    (Esta prueba no cambia)
    """
    contribute_url = f"{GATEWAY_URL}/ledger/contribute"
    contribution_amount = 75.50
    group_id = created_group
    
    headers = {**auth_headers, "Idempotency-Key": idempotency_key}
    payload = {
        "group_id": group_id,
        "amount": contribution_amount
    }
    
    print(f"\n[Test] Aporte BDG: Probando aporte de {contribution_amount} al grupo {group_id}...")
    
    try:
        # 1. Obtener saldos iniciales
        initial_bdi_balance = get_current_balance(auth_headers)
        initial_bdg_balance = get_group_balance(group_id, auth_headers)
        print(f"[Test] Aporte BDG: Saldo BDI inicial = {initial_bdi_balance}")
        print(f"[Test] Aporte BDG: Saldo BDG inicial = {initial_bdg_balance}")
        
        assert initial_bdi_balance >= contribution_amount, "Fondos BDI insuficientes para iniciar la prueba"
        
        # 2. Realizar el aporte
        r_contribute = requests.post(contribute_url, json=payload, headers=headers, timeout=15)
        r_contribute.raise_for_status()
        tx_data = r_contribute.json()
        print(f"[Test] Aporte BDG: Respuesta recibida -> {tx_data}")
        
        # 3. Verificar transacción
        assert tx_data.get("status") == "COMPLETED", "El estado del aporte debe ser 'COMPLETED'"
        # El ledger devuelve la transacción del aportante (tipo CONTRIBUTION_SENT)
        assert tx_data.get("type") == "CONTRIBUTION_SENT", "El tipo de tx debe ser 'CONTRIBUTION_SENT'"
        assert tx_data.get("amount") == contribution_amount
        
        # 4. Verificar saldo BDI final (reducción)
        final_bdi_balance = get_current_balance(auth_headers)
        expected_bdi_balance = initial_bdi_balance - contribution_amount
        print(f"[Test] Aporte BDG: Saldo BDI final = {final_bdi_balance} (Esperado: {expected_bdi_balance})")
        assert final_bdi_balance == pytest.approx(expected_bdi_balance), "El saldo BDI no se redujo correctamente."
        
        # 5. Verificar saldo BDG final (aumento)
        time.sleep(1) 
        final_bdg_balance = get_group_balance(group_id, auth_headers)
        expected_bdg_balance = initial_bdg_balance + contribution_amount
        print(f"[Test] Aporte BDG: Saldo BDG final = {final_bdg_balance} (Esperado: {expected_bdg_balance})")
        assert final_bdg_balance == pytest.approx(expected_bdg_balance), "El saldo BDG no aumentó correctamente."
        
        print(f"[Test] Aporte BDG: ¡Flujo completado y verificado exitosamente!")
        
    except requests.exceptions.Timeout:
        pytest.fail(f"Fallo en prueba de aporte BDG: Timeout al llamar a {contribute_url}.")
    except requests.exceptions.RequestException as e:
        error_text = e.response.text if e.response is not None else "Sin respuesta"
        pytest.fail(f"Fallo en prueba de aporte BDG: Error en {contribute_url}. Status: {e.response.status_code if e.response is not None else 'N/A'}. Error: {e}\nRespuesta: {error_text}")
    except AssertionError as e:
        pytest.fail(f"Fallo en prueba de aporte BDG: Verificación fallida - {e}")
    except Exception as e:
        pytest.fail(f"Fallo inesperado en prueba de aporte BDG: {e}")
def test_only_leader_can_withdraw_from_group(new_test_user, idempotency_key):
    leader = new_test_user()
    outsider = new_test_user()
    headers = {"Authorization": f"Bearer {leader['token']}"}
    outsider_headers = {"Authorization": f"Bearer {outsider['token']}"}
    central_deposit(leader["user_id"], 100).raise_for_status()
    group = requests.post(
        f"{GATEWAY_URL}/groups", headers=headers, json={"name": "Junta de pruebas"}, timeout=15
    )
    group.raise_for_status()
    group_id = group.json()["id"]
    contribution = requests.post(
        f"{GATEWAY_URL}/ledger/contribute",
        headers={**headers, "Idempotency-Key": idempotency_key},
        json={"group_id": group_id, "amount": 70},
        timeout=15,
    )
    contribution.raise_for_status()

    endpoint = f"{GATEWAY_URL}/groups/{group_id}/leader-withdrawal"
    forbidden = requests.post(endpoint, headers=outsider_headers, json={"amount": 25}, timeout=15)
    assert forbidden.status_code == 403, forbidden.text
    assert get_group_balance(group_id, headers) == pytest.approx(70)

    withdrawal = requests.post(endpoint, headers=headers, json={"amount": 25}, timeout=15)
    assert withdrawal.status_code == 200, withdrawal.text
    assert withdrawal.json()["status"] == "COMPLETED"
    assert get_group_balance(group_id, headers) == pytest.approx(45)
    assert get_current_balance(headers) == pytest.approx(55)

    group_history = requests.get(
        f"{GATEWAY_URL}/ledger/transactions/group/{group_id}", headers=headers, timeout=10
    )
    group_history.raise_for_status()
    movement, = (entry for entry in group_history.json() if entry["type"] == "GROUP_WITHDRAWAL")
    assert movement["amount"] == pytest.approx(25)
    assert movement["destination_wallet_id"] == str(leader["user_id"])


def test_leader_departure_promotes_next_active_turn(new_test_user, idempotency_key):
    leader = new_test_user()
    last_to_accept = new_test_user()
    next_in_turn = new_test_user()
    pending_user = new_test_user()
    leader_headers = {"Authorization": f"Bearer {leader['token']}"}

    response = requests.post(
        f"{GATEWAY_URL}/groups", headers=leader_headers, json={"name": "Junta con turnos"}, timeout=15
    )
    response.raise_for_status()
    group_url = f"{GATEWAY_URL}/groups/{response.json()['id']}"
    group_id = response.json()["id"]
    leave_url = f"{GATEWAY_URL}/groups/me/leave/{group_id}"

    for member in (last_to_accept, next_in_turn, pending_user):
        invitation = requests.post(
            f"{group_url}/invite", headers=leader_headers,
            json={"phone_number_to_invite": member["phone_number"]}, timeout=10,
        )
        invitation.raise_for_status()
    assert requests.delete(leave_url, headers=leader_headers, timeout=10).status_code == 409

    for member in (next_in_turn, last_to_accept):
        acceptance = requests.post(
            f"{GATEWAY_URL}/groups/me/accept/{group_id}",
            headers={"Authorization": f"Bearer {member['token']}"}, timeout=10,
        )
        acceptance.raise_for_status()
    current = requests.get(group_url, headers=leader_headers, timeout=10)
    current.raise_for_status()
    assert current.json()["turn_order"] == [leader["user_id"], next_in_turn["user_id"], last_to_accept["user_id"]]

    central_deposit(leader["user_id"], 25).raise_for_status()
    contribution = requests.post(
        f"{GATEWAY_URL}/ledger/contribute",
        headers={**leader_headers, "Idempotency-Key": idempotency_key},
        json={"group_id": group_id, "amount": 25}, timeout=10,
    )
    contribution.raise_for_status()
    assert requests.delete(leave_url, headers=leader_headers, timeout=10).status_code == 409
    settlement = requests.post(
        f"{group_url}/leader-withdrawal", headers=leader_headers, json={"amount": 25}, timeout=15
    )
    settlement.raise_for_status()

    departure = requests.delete(leave_url, headers=leader_headers, timeout=10)
    assert departure.status_code == 204, departure.text
    assert requests.get(group_url, headers=leader_headers, timeout=10).status_code == 403
    successor_headers = {"Authorization": f"Bearer {next_in_turn['token']}"}
    current = requests.get(group_url, headers=successor_headers, timeout=10)
    current.raise_for_status()
    group = current.json()
    assert group["leader_user_id"] == next_in_turn["user_id"]
    assert group["turn_order"] == [next_in_turn["user_id"], last_to_accept["user_id"]]
    assert {member["user_id"]: member["role"] for member in group["members"]}[next_in_turn["user_id"]] == "leader"
