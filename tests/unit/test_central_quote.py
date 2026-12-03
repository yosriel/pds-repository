from fastapi.testclient import TestClient


def test_central_quote_defaults_to_zero_fee(ledger_app):
    client = TestClient(ledger_app.app)
    response = client.post("/transfers/outbound-central/quote", json={"amount": "18.35", "to_bank": "OTRA_BILLETERA"})
    assert response.status_code == 200
    assert response.json() == {"amount": "18.35", "fee": "0.00", "total_debit": "18.35", "currency": "PEN"}
