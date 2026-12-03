from decimal import Decimal
import json

import requests

from conftest import GATEWAY_URL, central_deposit


def test_p2p_by_phone_debits_and_credits_once(new_test_user, idempotency_key):
    sender = new_test_user()
    recipient = new_test_user()
    sender_headers = {"Authorization": f"Bearer {sender['token']}"}
    recipient_headers = {"Authorization": f"Bearer {recipient['token']}"}
    central_deposit(sender["user_id"], 60).raise_for_status()

    directory = requests.get(
        f"{GATEWAY_URL}/p2p/check/{recipient['phone_number']}", headers=sender_headers, timeout=10
    )
    directory.raise_for_status()
    assert directory.json()["id"] == recipient["user_id"]

    transfer = {"destination_phone_number": recipient["phone_number"], "amount": 23.45}
    transfer_headers = {**sender_headers, "Idempotency-Key": idempotency_key}
    original = requests.post(
        f"{GATEWAY_URL}/ledger/transfer/p2p", headers=transfer_headers, json=transfer, timeout=15
    )
    assert original.status_code == 201, original.text
    replay = requests.post(
        f"{GATEWAY_URL}/ledger/transfer/p2p", headers=transfer_headers, json=transfer, timeout=15
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == original.json()["id"]

    for headers, expected_balance, event in [
        (sender_headers, "36.55", "P2P_SENT"),
        (recipient_headers, "23.45", "P2P_RECEIVED"),
    ]:
        balance = requests.get(f"{GATEWAY_URL}/balance/me", headers=headers, timeout=10)
        balance.raise_for_status()
        assert Decimal(balance.json()["balance"]) == Decimal(expected_balance)
        history = requests.get(f"{GATEWAY_URL}/ledger/transactions/me", headers=headers, timeout=10)
        history.raise_for_status()
        entry, = (item for item in history.json() if item["type"] == event)
        assert Decimal(str(entry["amount"])) == Decimal("23.45")
        assert entry["status"] == "COMPLETED"
        assert entry["source_wallet_id"] == str(sender["user_id"])
        assert entry["destination_wallet_id"] == str(recipient["user_id"])
    assert json.loads(original.json()["metadata"])["destination_phone"] == recipient["phone_number"]
