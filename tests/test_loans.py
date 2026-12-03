from decimal import Decimal

import requests

from conftest import GATEWAY_URL, central_deposit


def test_loan_can_be_paid_in_part_and_settled(simulated_providers, new_test_user):
    user = new_test_user()
    headers = {"Authorization": f"Bearer {user['token']}"}
    profile = requests.get(f"{GATEWAY_URL}/auth/me", headers=headers, timeout=10)
    profile.raise_for_status()
    loan = requests.post(
        f"{GATEWAY_URL}/request-loan", headers=headers,
        json={"dni": profile.json()["dni"], "amount": "100.00"}, timeout=15,
    )
    loan.raise_for_status()

    endpoint = f"{GATEWAY_URL}/pay-loan"
    insufficient = requests.post(endpoint, headers=headers, timeout=15)
    assert insufficient.status_code == 400, insufficient.text
    central_deposit(user["user_id"], 10).raise_for_status()

    excessive = requests.post(endpoint, headers=headers, json={"amount": "105.01"}, timeout=15)
    assert excessive.status_code == 400, excessive.text
    partial = requests.post(endpoint, headers=headers, json={"amount": "40.50"}, timeout=15)
    assert partial.status_code == 200, partial.text
    assert partial.json()["status"] == "active"
    assert Decimal(partial.json()["outstanding_balance"]) == Decimal("64.50")

    settlement = requests.post(endpoint, headers=headers, timeout=15)
    assert settlement.status_code == 200, settlement.text
    assert settlement.json()["status"] == "paid"
    assert Decimal(settlement.json()["outstanding_balance"]) == Decimal("0.00")

    balance = requests.get(f"{GATEWAY_URL}/balance/me", headers=headers, timeout=10)
    balance.raise_for_status()
    assert Decimal(balance.json()["balance"]) == Decimal("5.00")
    ledger = requests.get(f"{GATEWAY_URL}/ledger/transactions/me", headers=headers, timeout=10)
    ledger.raise_for_status()
    amounts = [Decimal(str(tx["amount"])) for tx in ledger.json() if tx["type"] == "LOAN_PAYMENT"]
    assert sorted(amounts) == [Decimal("40.50"), Decimal("64.50")]
