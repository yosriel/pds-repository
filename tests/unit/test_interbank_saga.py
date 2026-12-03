from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("debit_status", "bank_status", "credit_status", "expected", "state"),
    [
        (400, 200, 200, 400, "FAILED_FUNDS"),
        (200, 200, 200, 201, "COMPLETED"),
        (200, 404, 200, 404, "COMPENSATED"),
        (200, 404, 503, 503, "PENDING_COMPENSATION"),
    ],
)
def test_interbank_saga(ledger_app, monkeypatch, debit_status, bank_status, credit_status, expected, state):
    calls = []
    batches = []
    now = datetime.now(timezone.utc)

    def execute(statement, args=None):
        if isinstance(statement, str):
            return SimpleNamespace(was_applied=True)
        batches.append(statement)

    async def transaction(db, tx_id):
        return {
            "id": tx_id, "user_id": 7, "type": "TRANSFER", "status": "COMPLETED",
            "amount": 12.5, "created_at": now, "updated_at": now,
        }

    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/balance/debit":
            return httpx.Response(debit_status, json={"detail": "Saldo insuficiente."})
        if request.url.path == "/interbank/transfers":
            return httpx.Response(bank_status, json={"remote_transaction_id": "remote-1"})
        assert request.url.path == "/balance/credit"
        return httpx.Response(credit_status, json={})

    async_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client(
        transport=httpx.MockTransport(respond), **kwargs
    ))
    monkeypatch.setattr(ledger_app, "get_transaction_by_id", transaction)
    monkeypatch.setitem(ledger_app.app.dependency_overrides, ledger_app.get_db, lambda: SimpleNamespace(execute=execute))
    response = TestClient(ledger_app.app).post(
        "/transfer", headers={"Idempotency-Key": str(uuid4())},
        json={"user_id": 7, "amount": 12.5, "destination_phone_number": "900001002", "to_bank": "HAPPY_MONEY"},
    )
    assert response.status_code == expected
    assert calls == (
        ["/balance/debit"] if debit_status == 400 else
        ["/balance/debit", "/interbank/transfers"] if bank_status == 200 else
        ["/balance/debit", "/interbank/transfers", "/balance/credit"]
    )
    assert len(batches) == 2
    assert all(state in query for _, query, _ in batches[-1]._statements_and_parameters)
