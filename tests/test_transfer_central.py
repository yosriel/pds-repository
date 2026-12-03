from decimal import Decimal
import json

import pytest
import requests

from conftest import GATEWAY_URL, TEST_PASSWORD, central_deposit


@pytest.mark.parametrize(
    ("bank", "expected_status", "ledger_status", "remaining"),
    [
        ("PAGO_PRUEBA", 201, "COMPLETED", Decimal("73.40")),
        ("PAGO_RECHAZADO", 502, "COMPENSATED", Decimal("100.00")),
    ],
)
def test_central_transfer_accounting(
    simulated_providers, new_test_user, idempotency_key, bank, expected_status, ledger_status, remaining
):
    sender = new_test_user()
    central_deposit(sender["user_id"], 100).raise_for_status()
    headers = {"Authorization": f"Bearer {sender['token']}", "Idempotency-Key": idempotency_key}
    endpoint = f"{GATEWAY_URL}/ledger/transfer-central"
    quote_request = {"to_bank": bank, "amount": "25.35"}
    quote = requests.post(f"{endpoint}/quote", json=quote_request, headers=headers, timeout=10)
    quote.raise_for_status()
    assert quote.json() == {"amount": "25.35", "fee": "1.25", "total_debit": "26.60", "currency": "PEN"}
    same_wallet = requests.post(
        f"{endpoint}/quote", json={**quote_request, "to_bank": "PIXEL MONEY"}, headers=headers, timeout=10
    )
    same_wallet.raise_for_status()
    assert same_wallet.json()["fee"] == "0.00"

    payload = {
        **quote_request,
        "destination_phone_number": "900001234",
        "confirmationPassword": TEST_PASSWORD,
    }
    unconfirmed = requests.post(endpoint, json=payload, headers=headers, timeout=15)
    assert unconfirmed.status_code == 409, unconfirmed.text
    assert unconfirmed.json()["detail"]["total_debit"] == "26.60"
    payload["expected_fee"] = quote.json()["fee"]
    transfer = requests.post(
        endpoint,
        json=payload,
        headers=headers,
        timeout=15,
    )
    assert transfer.status_code == expected_status, transfer.text
    if expected_status == 201:
        replay = requests.post(endpoint, json=payload, headers=headers, timeout=15)
        assert replay.status_code == 201, replay.text
        assert replay.json() == transfer.json()
        assert transfer.json()["fee"] == "1.25"

    balance = requests.get(f"{GATEWAY_URL}/balance/me", headers=headers, timeout=10)
    balance.raise_for_status()
    assert Decimal(balance.json()["balance"]) == remaining

    history = requests.get(f"{GATEWAY_URL}/ledger/transactions/me", headers=headers, timeout=10)
    history.raise_for_status()
    entries = history.json()
    entry, = (tx for tx in entries if tx["type"] == "TRANSFER_SENT")
    assert entry["status"] == ledger_status
    assert Decimal(str(entry["amount"])) == Decimal("25.35")
    assert entry["destination_wallet_id"] == bank
    fees = [tx for tx in entries if tx["type"] == "TRANSFER_FEE"]
    if expected_status == 201:
        assert entry["id"] == transfer.json()["transaction_id"]
        fee, = fees
        assert Decimal(str(fee["amount"])) == Decimal("1.25")
        assert fee["status"] == "COMPLETED"
        assert json.loads(fee["metadata"])["transfer_id"] == entry["id"]
    else:
        assert not fees
