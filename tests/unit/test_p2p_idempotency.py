from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize(("state", "expected"), [("pending", 409), ("completed", 201), ("other_user", 409)])
def test_p2p_reserved_key_is_resolved_before_balance(ledger_app, monkeypatch, state, expected):
    key = uuid4()
    transaction_id = uuid4()
    now = datetime.now(timezone.utc)
    transaction = None if state == "pending" else {
        "id": transaction_id,
        "user_id": 8 if state == "other_user" else 7,
        "type": "P2P_SENT",
        "status": "COMPLETED",
        "amount": 12.5,
        "metadata": '{"destination_phone": "900001002"}',
        "created_at": now,
        "updated_at": now,
    }

    def execute(statement, args):
        if isinstance(statement, str):
            assert statement.endswith("IF NOT EXISTS")
            assert args[0] == key
            return SimpleNamespace(was_applied=False, one=lambda: {"transaction_id": transaction_id})
        assert args == (transaction_id,)
        return SimpleNamespace(one=lambda: transaction)

    monkeypatch.setitem(ledger_app.app.dependency_overrides, ledger_app.get_db, lambda: SimpleNamespace(execute=execute))
    def unexpected_http(**kwargs):
        pytest.fail("La resolución de idempotencia debe ocurrir sin llamadas a Balance.")

    monkeypatch.setattr(ledger_app.httpx, "AsyncClient", unexpected_http)
    client = TestClient(ledger_app.app)
    response = client.post(
        "/transfer/p2p",
        headers={"Idempotency-Key": str(key)},
        json={"user_id": 7, "amount": 12.5, "destination_phone_number": "900001002"},
    )
    assert response.status_code == expected
    if expected == 201:
        assert response.json()["id"] == str(transaction_id)
