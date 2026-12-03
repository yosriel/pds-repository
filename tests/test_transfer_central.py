from decimal import Decimal

import pytest
import requests

from conftest import GATEWAY_URL, TEST_PASSWORD, central_deposit


@pytest.mark.parametrize(
    ("bank", "expected_status", "ledger_status", "remaining"),
    [
        ("PAGO_PRUEBA", 201, "COMPLETED", Decimal("74.65")),
        ("PAGO_RECHAZADO", 502, "COMPENSATED", Decimal("100.00")),
    ],
)
def test_central_transfer_accounting(
    simulated_providers, new_test_user, idempotency_key, bank, expected_status, ledger_status, remaining
):
    sender = new_test_user()
    central_deposit(sender["user_id"], 100).raise_for_status()
    headers = {"Authorization": f"Bearer {sender['token']}", "Idempotency-Key": idempotency_key}
    transfer = requests.post(
        f"{GATEWAY_URL}/ledger/transfer-central",
        json={
            "to_bank": bank, "destination_phone_number": "900001234", "amount": 25.35,
            "confirmationPassword": TEST_PASSWORD,
        },
        headers=headers,
        timeout=15,
    )
    assert transfer.status_code == expected_status, transfer.text

    balance = requests.get(f"{GATEWAY_URL}/balance/me", headers=headers, timeout=10)
    balance.raise_for_status()
    assert Decimal(balance.json()["balance"]) == remaining

    history = requests.get(f"{GATEWAY_URL}/ledger/transactions/me", headers=headers, timeout=10)
    history.raise_for_status()
    entry, = (tx for tx in history.json() if tx["type"] == "TRANSFER_SENT")
    assert entry["status"] == ledger_status
    assert Decimal(str(entry["amount"])) == Decimal("25.35")
    assert entry["destination_wallet_id"] == bank
    if expected_status == 201:
        assert entry["id"] == transfer.json()["transaction_id"]
