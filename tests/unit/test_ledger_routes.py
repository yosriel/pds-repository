from collections import namedtuple
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from uuid import uuid4

from cassandra.query import BatchStatement
import httpx
import pytest
from fastapi.testclient import TestClient


AMOUNT = {"user_id": 7, "amount": 20}
PHONE_TRANSFER = {**AMOUNT, "destination_phone_number": "900100200"}
CENTRAL_AUTH = {"X-User-ID": "7", "Authorization": "Bearer fixture-session"}


def receipt(tx_id, kind, *, metadata=None, account=7, state="COMPLETED"):
    now = datetime.now(timezone.utc)
    return {
        "id": tx_id, "user_id": account, "type": kind, "amount": Decimal("20.00"),
        "status": state, "created_at": now, "updated_at": now, "metadata": metadata,
        "destination_wallet_id": "900100200",
    }


class LedgerStore:
    def __init__(self, event):
        self.event = event
        self.existing = None
        self.record = lambda tx: receipt(tx, self.event)
        self.rows = []
        self.statements = []
        self.batch_count = 0
        self.failing_batch = None
        self.reserve_fails = False
        self.read_fails = False

    def execute(self, statement, args=None):
        if isinstance(statement, BatchStatement):
            self.batch_count += 1
            self.statements.append(statement)
            if self.failing_batch == self.batch_count:
                raise RuntimeError("fixture batch failed")
            return None

        query = getattr(statement, "query_string", statement).strip()
        self.statements.append(query)
        if "IF NOT EXISTS" in query:
            if self.reserve_fails:
                raise RuntimeError("fixture reservation failed")
            return SimpleNamespace(
                was_applied=self.existing is None,
                one=lambda: {"transaction_id": self.existing or None},
            )
        if query.startswith("SELECT"):
            if self.read_fails:
                raise RuntimeError("fixture read failed")
            if ".idempotency_keys" in query:
                return SimpleNamespace(one=lambda: {"transaction_id": self.existing} if self.existing else None)
            if "WHERE id =" in query:
                return SimpleNamespace(one=lambda: self.record(args[0]))
            return self.rows
        return None


@pytest.fixture
def ledger_routes(ledger_app, monkeypatch):
    def create(event):
        database = LedgerStore(event)
        monkeypatch.setitem(ledger_app.app.dependency_overrides, ledger_app.get_db, lambda: database)
        return TestClient(ledger_app.app), database
    return create


def key_header():
    return {"Idempotency-Key": str(uuid4())}


@pytest.mark.parametrize(("state", "expected"), [
    ("no_key", 400), ("bad_key", 400), ("replay", 201), ("conflict", 409), ("initial_write", 500),
    ("balance_unavailable", 503), ("balance_rejects_json", 404), ("balance_rejects_text", 502),
    ("final_write", 201), ("receipt_missing", 500), ("success", 201),
])
def test_direct_deposit_records_the_result(ledger_routes, upstream_http, state, expected):
    client, database = ledger_routes("DEPOSIT")
    headers = key_header()
    if state == "no_key":
        headers = {}
    if state == "bad_key":
        headers["Idempotency-Key"] = ""
    if state in ("replay", "conflict"):
        database.existing = uuid4()
        if state == "conflict":
            database.record = lambda tx: receipt(tx, "DEPOSIT", account=8)
    if state == "receipt_missing":
        database.record = lambda _: None
    if state == "initial_write":
        database.failing_batch = 1
    if state == "final_write":
        database.reserve_fails = True
        database.record = lambda tx: receipt(tx, "DEPOSIT", state="PENDING_CONFIRMATION")
    credits = []

    def respond(request):
        assert request.url.path == "/balance/credit"
        credits.append(json.loads(request.content))
        if state == "balance_unavailable":
            raise httpx.ConnectError("fixture balance offline", request=request)
        if state == "balance_rejects_json":
            return httpx.Response(404, json={"detail": "Cuenta inexistente"})
        if state == "balance_rejects_text":
            return httpx.Response(502, text="offline")
        return httpx.Response(200, json={})

    upstream_http(respond)
    result = client.post("/deposit", headers=headers, json=AMOUNT)
    assert result.status_code == expected
    if state in {"no_key", "bad_key", "replay", "conflict", "initial_write"}:
        assert not credits
    else:
        assert credits == [AMOUNT]
    if state == "final_write":
        assert result.json()["status"] == "PENDING_CONFIRMATION"


@pytest.mark.parametrize(("state", "expected"), [
    ("no_key", 400), ("unsupported_bank", 400), ("bad_key", 400), ("replay", 201), ("conflict", 409),
    ("initial_write", 500), ("balance_non_json", 404), ("network", 503), ("remote_refunded", 503),
    ("final_write", 503), ("missing_receipt", 500),
])
def test_interbank_ledger_handles_errors_and_replays(ledger_routes, upstream_http, state, expected):
    client, database = ledger_routes("TRANSFER")
    headers = {} if state == "no_key" else key_header()
    if state == "bad_key":
        headers["Idempotency-Key"] = "bad-key"
    if state in {"replay", "conflict"}:
        database.existing = uuid4()
        if state == "conflict":
            database.record = lambda tx: receipt(tx, "TRANSFER", account=8)
    if state == "missing_receipt":
        database.record = lambda _: None
    if state in {"initial_write", "final_write"}:
        database.failing_batch = 1 if state == "initial_write" else 2

    def respond(request):
        if state == "balance_non_json":
            return httpx.Response(404, text="missing account")
        if state == "network":
            raise httpx.ReadTimeout("fixture transfer uncertain", request=request)
        if state == "remote_refunded" and request.url.path == "/interbank/transfers":
            raise httpx.ConnectError("fixture simulator offline", request=request)
        return httpx.Response(200, json={"remote_transaction_id": "fixture-bank-record"})

    upstream_http(respond)
    request = {**PHONE_TRANSFER, "to_bank": "OTHER" if state == "unsupported_bank" else "HAPPY_MONEY"}
    response = client.post("/transfer", headers=headers, json=request)
    assert response.status_code == expected


@pytest.mark.parametrize(("state", "expected"), [
    ("no_key", 400), ("replay", 201), ("conflict", 409), ("low_funds", 400),
    ("debit_rejected", 404), ("credit_rejected", 500), ("credit_offline", 500), ("missing_receipt", 500),
])
def test_group_contribution_handles_writes_and_confirmed_credit_failures(ledger_routes, upstream_http, state, expected):
    client, database = ledger_routes("CONTRIBUTION_SENT")
    headers = {} if state == "no_key" else key_header()
    if state in {"replay", "conflict"}:
        database.existing = uuid4()
        if state == "conflict":
            database.record = lambda tx: receipt(tx, "DEPOSIT")
    if state == "missing_receipt":
        database.record = lambda _: None
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if state in ("low_funds", "debit_rejected"):
            return httpx.Response(400 if state == "low_funds" else 404, json={"detail": "Saldo no disponible"})
        if request.url.path == "/group_balance/credit":
            if state == "credit_rejected":
                return httpx.Response(404, json={"detail": "Cuenta grupal inexistente"})
            if state == "credit_offline":
                raise httpx.ConnectError("fixture credit offline", request=request)
        return httpx.Response(200, json={})

    upstream_http(respond)
    response = client.post("/contribute", headers=headers, json={**AMOUNT, "group_id": 1})
    assert response.status_code == expected
    if state in {"credit_rejected", "credit_offline"}:
        assert calls == ["/balance/debit", "/group_balance/credit", "/balance/credit"]


@pytest.mark.parametrize(("state", "expected"), [
    ("no_key", 400), ("invalid_key", 400), ("reservation_error", 503), ("self", 400),
    ("auth_missing", 404), ("debit_rejected", 400), ("credit_rejected", 503),
    ("credit_unconfirmed", 502), ("balance_offline", 503), ("batch_failure", 500),
    ("sender_lookup_unavailable", 201), ("sender_name_not_found", 201),
])
def test_p2p_reservations_follow_financial_outcomes(ledger_routes, upstream_http, state, expected):
    client, database = ledger_routes("P2P_SENT")
    headers = {} if state == "no_key" else key_header()
    if state == "invalid_key":
        headers["Idempotency-Key"] = "bad-key"
    if state == "reservation_error":
        database.reserve_fails = True
    if state == "batch_failure":
        database.failing_batch = 1
    credits = []

    def respond(request):
        if request.url.path == "/users/7":
            if state == "sender_lookup_unavailable":
                raise httpx.ConnectError("fixture auth offline", request=request)
            if state == "sender_name_not_found":
                return httpx.Response(404)
            return httpx.Response(200, json={"name": "Origen"})
        if request.url.path.startswith("/users/by-phone/"):
            if state == "auth_missing":
                return httpx.Response(404, text="unknown")
            return httpx.Response(200, json={"id": 7 if state == "self" else 8})
        if request.url.path == "/balance/debit":
            if state == "debit_rejected":
                return httpx.Response(400, json={"detail": "Fondos insuficientes"})
            if state == "balance_offline":
                raise httpx.ReadTimeout("fixture debit not confirmed", request=request)
        if request.url.path == "/balance/credit":
            credits.append(json.loads(request.content)["user_id"])
            if credits[-1] == 8 and state == "credit_rejected":
                return httpx.Response(404, json={})
            if state == "credit_unconfirmed":
                return httpx.Response(502, text="unconfirmed")
        return httpx.Response(200, json={})

    upstream_http(respond)
    response = client.post("/transfer/p2p", headers=headers, json=PHONE_TRANSFER)
    assert response.status_code == expected
    reservations_released = any(isinstance(query, str) and query.startswith("DELETE") for query in database.statements)
    assert reservations_released == (state in {"self", "auth_missing", "debit_rejected", "credit_rejected"})
    if state == "credit_rejected":
        assert credits == [8, 7]
    if state == "sender_name_not_found":
        assert any(
            "Usuario Pixel" in query
            for batch in database.statements if isinstance(batch, BatchStatement)
            for _, query, _ in batch._statements_and_parameters
        )


@pytest.mark.parametrize(("state", "expected"), [
    ("empty_key", 400), ("invalid_amount", 400), ("unknown_recipient", 404),
    ("upstream_rejected", 503), ("upstream_offline", 503), ("write_failed", 200),
])
def test_inbound_central_distinguishes_rejections_from_recording_failures(ledger_routes, upstream_http, state, expected):
    client, database = ledger_routes("DEPOSIT")
    payload = {"internalWalletId": 7, "monto": 20, "centralTransactionId": "fixture-ref"}
    if state == "empty_key":
        payload["centralTransactionId"] = ""
    if state == "invalid_amount":
        payload["monto"] = 0
    if state == "write_failed":
        database.failing_batch = 1

    def respond(request):
        assert request.url.path == "/balance/credit"
        if state == "upstream_offline":
            raise httpx.ConnectError("fixture balance offline", request=request)
        return httpx.Response({"unknown_recipient": 404, "upstream_rejected": 500}.get(state, 200))

    upstream_http(respond)
    response = client.post("/transfers/inbound-central", json=payload)
    assert response.status_code == expected
    if state == "write_failed":
        assert response.json()["success"] is True


@pytest.mark.parametrize(("state", "expected", "final"), [
    ("unconfigured", 503, None), ("fee_without_key", 400, None), ("bad_key", 400, None),
    ("replay_conflict", 409, None), ("replay_phone_conflict", 409, None), ("fee_changed_without_key", 409, None),
    ("auth_error", 503, None), ("auth_error_without_key", 503, None),
    ("phone_missing", 400, None), ("phone_missing_without_key", 400, None), ("debit_invalid_status", 500, None),
    ("debit_rejected_text", 400, None), ("debit_rejected_json", 404, None), ("debit_unconfirmed", 503, None),
    ("central_uncertain_status", 503, "PENDING_CONFIRMATION"),
    ("central_uncertain_network", 503, "PENDING_CONFIRMATION"),
    ("central_refused_connection", 502, "COMPENSATED"),
    ("central_rejected_and_refund_failed", 503, "PENDING_COMPENSATION"),
    ("paid_record_failed", 503, "COMPLETED"),
    ("no_fee", 201, "COMPLETED"),
    ("new_paid_transfer", 201, "COMPLETED"),
])
def test_central_transfer_persists_confirmed_and_uncertain_outcomes(
    ledger_app, ledger_routes, upstream_http, monkeypatch, state, expected, final
):
    client, database = ledger_routes("TRANSFER_SENT")
    monkeypatch.setenv("CENTRAL_API_URL", "" if state == "unconfigured" else "http://central.test")
    monkeypatch.setenv("CENTRAL_WALLET_TOKEN", "fixture-token")
    fee = Decimal("1.25") if state in {"fee_without_key", "new_paid_transfer"} else Decimal("0.00")
    monkeypatch.setattr(ledger_app, "CENTRAL_TRANSFER_FEE", fee)
    headers = dict(CENTRAL_AUTH)
    no_key = {"fee_without_key", "fee_changed_without_key", "no_fee", "auth_error_without_key", "phone_missing_without_key"}
    if state not in no_key:
        headers.update(key_header())
    if state == "bad_key":
        headers["Idempotency-Key"] = "unknown"
    if state == "replay_conflict":
        database.existing = uuid4()
        database.record = lambda tx: receipt(tx, "TRANSFER_SENT", account=8)
    if state == "replay_phone_conflict":
        database.existing = uuid4()
        database.record = lambda tx: {
            **receipt(tx, "TRANSFER_SENT", metadata='{"destination":"900000100","fee":"0.00"}'),
            "destination_wallet_id": "OTHER",
        }
    if state == "paid_record_failed":
        database.failing_batch = 1

    expected_fee = "1.25" if state == "fee_changed_without_key" else str(fee)
    posted = []

    def respond(request):
        if request.url.host == "auth.test":
            if state in {"auth_error", "auth_error_without_key"}:
                return httpx.Response(503)
            sender = {} if state in {"phone_missing", "phone_missing_without_key"} else {"phone_number": "900000007"}
            return httpx.Response(200, json=sender)
        posted.append((request.url.path, json.loads(request.content)))
        if request.url.path == "/balance/debit":
            if state == "debit_invalid_status":
                return httpx.Response(500, json={})
            if state == "debit_rejected_text":
                return httpx.Response(400, text="missing account")
            if state == "debit_rejected_json":
                return httpx.Response(404, json={"detail": "Cuenta inexistente"})
            if state == "debit_unconfirmed":
                raise httpx.ReadTimeout("fixture debit not confirmed", request=request)
        if request.url.host == "central.test":
            if state == "central_uncertain_status":
                return httpx.Response(503)
            if state == "central_uncertain_network":
                raise httpx.ReadTimeout("fixture central outcome uncertain", request=request)
            if state == "central_refused_connection":
                raise httpx.ConnectError("fixture Central offline", request=request)
            return httpx.Response(200, json={"success": state != "central_rejected_and_refund_failed"})
        if request.url.path == "/balance/credit" and state == "central_rejected_and_refund_failed":
            return httpx.Response(503)
        return httpx.Response(200, json={})

    upstream_http(respond)
    response = client.post(
        "/transfers/outbound-central", headers=headers, json={**PHONE_TRANSFER, "to_bank": "OTHER", "expected_fee": expected_fee}
    )
    assert response.status_code == expected
    if final:
        assert any(
            final in query
            for batch in database.statements if isinstance(batch, BatchStatement)
            for _, query, _ in batch._statements_and_parameters
        )
    else:
        assert database.batch_count == 0
    if state == "new_paid_transfer":
        assert posted[0][1]["amount"] == 21.25
        assert posted[1][1]["amount"] == 20
        assert response.json()["fee"] == "1.25"


@pytest.mark.parametrize("route", ["/transactions/me", "/transactions/group/1"])
def test_ledger_history_supports_old_row_factory_and_db_errors(ledger_routes, route):
    client, database = ledger_routes("DEPOSIT")
    values = receipt(uuid4(), "DEPOSIT")
    database.rows = [namedtuple("LegacyReceipt", values)(**values)]
    response = client.get(route, headers={"X-User-ID": "7"})
    assert response.status_code == 200
    assert response.json()[0]["id"] == str(values["id"])
    database.read_fails = True
    assert client.get(route, headers={"X-User-ID": "7"}).status_code == 500


def test_daily_ledger_analytics_count_only_applicable_events(ledger_routes):
    client, database = ledger_routes("DEPOSIT")
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    now = datetime.now(timezone.utc)
    events = [
        (yesterday, "DEPOSIT", Decimal("50"), "COMPLETED"),
        (now, "P2P_SENT", Decimal("10"), "COMPLETED"),
        (now, "TRANSFER_FEE", Decimal("1.25"), "COMPLETED"),
        (now, "TRANSFER_SENT", Decimal("20"), "COMPENSATED"),
        (now, "OTHER", Decimal("2"), "COMPLETED"),
    ]
    row_class = namedtuple("AnalyticsRow", "created_at type amount status")
    database.rows = [row_class(*event)._asdict() if index % 2 else row_class(*event) for index, event in enumerate(events)]
    response = client.get("/analytics/daily_balance/7")
    assert response.status_code == 200
    assert response.json()[-2]["balance"] == 50
    assert response.json()[-1]["balance"] == 38.75
    database.read_fails = True
    assert client.get("/analytics/daily_balance/7").status_code == 500


@pytest.mark.parametrize(("state", "expected"), [
    ("no_service", 500), ("debit_rejected", 400), ("refund", 503), ("membership_unavailable", 201),
    ("history_unavailable", 500), ("receipt_missing", 500),
])
def test_group_withdrawal_handles_boundaries(ledger_app, ledger_routes, upstream_http, monkeypatch, state, expected):
    client, database = ledger_routes("DEPOSIT")
    if state == "no_service":
        monkeypatch.setattr(ledger_app, "GROUP_SERVICE_URL", "")
    if state == "history_unavailable":
        database.failing_batch = 1
    if state == "receipt_missing":
        database.record = lambda _: None
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if state == "debit_rejected":
            return httpx.Response(400, json={"detail": "Saldo grupal insuficiente"})
        if state == "refund" and request.url.path == "/balance/credit":
            return httpx.Response(404, json={})
        if state == "membership_unavailable" and request.url.path.endswith("/member_balance"):
            raise httpx.ConnectError("fixture group service offline", request=request)
        return httpx.Response(200, json={})

    upstream_http(respond)
    response = client.post("/group-withdrawal", json={
        "group_id": 1, "member_user_id": 7, "request_id": 2, "amount": 20,
    })
    assert response.status_code == expected
    if state == "refund":
        assert calls == ["/group_balance/debit", "/balance/credit", "/group_balance/credit"]


@pytest.mark.parametrize(("route", "state"), [
    ("/loans/disbursement", "upstream"), ("/loans/disbursement", "record"),
    ("/loans/payment", "upstream"), ("/loans/payment", "record"),
])
def test_loan_reports_unfinished_cash_or_ledger_changes(ledger_routes, upstream_http, route, state):
    client, database = ledger_routes("LOAN_PAYMENT")
    if state == "record":
        database.failing_batch = 1

    def respond(request):
        assert request.url.path == ("/balance/debit" if route.endswith("payment") else "/balance/credit")
        if state == "upstream":
            raise httpx.ConnectError("fixture balance offline", request=request)
        return httpx.Response(200, json={})

    upstream_http(respond)
    response = client.post(route, json={**AMOUNT, "loan_id": 1})
    assert response.status_code == 500
