from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from service_apps import load_service


@pytest.mark.parametrize(("changes", "expected", "reason"), [
    ({}, 200, None),
    ({"destination_bank": "OTHER_BANK"}, 400, "INVALID_DESTINATION_BANK"),
    ({"amount": 10000.01}, 400, "AMOUNT_LIMIT_EXCEEDED"),
    ({"destination_phone_number": "999100200"}, 404, "ACCOUNT_NOT_FOUND"),
    ({"destination_phone_number": "988100200"}, 403, "ACCOUNT_BLOCKED"),
])
def test_interbank_decisions(interbank_app, changes, expected, reason):
    with TestClient(interbank_app.app) as client:
        response = client.post("/interbank/transfers", headers={"X-API-Key": "fixture-only"}, json={
            "origin_bank": "PIXEL_MONEY", "origin_account_id": "7", "destination_bank": "HAPPY_MONEY",
            "destination_phone_number": "900100200", "amount": 25, "currency": "PEN",
            "transaction_id": str(uuid4()), **changes,
        })
        assert response.status_code == expected
        if reason:
            assert response.json()["detail"]["error_code"] == reason
        else:
            assert response.json()["status"] == "ACCEPTED"
        assert "interbank_requests_total" in client.get("/metrics").text


def test_interbank_development_configuration_is_explicitly_loaded():
    service = load_service("interbank_service", env={"EXPECTED_API_KEY": ""}, isolated_metrics=True)
    assert service.EXPECTED_API_KEY
