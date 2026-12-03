from unittest.mock import Mock
from uuid import uuid4
import asyncio
from collections import namedtuple

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from service_apps import load_service


@pytest.fixture
def cassandra(ledger_app, monkeypatch):
    database = ledger_app.cassandra_db
    monkeypatch.setattr(database, "session", None)
    monkeypatch.setattr(database, "cluster", None)
    monkeypatch.setattr(database, "ASTRA_DB_TOKEN", "")
    monkeypatch.setattr(database, "CASSANDRA_USER", "")
    monkeypatch.setattr(database, "CASSANDRA_PASS", "")
    monkeypatch.setattr(database.time, "sleep", Mock())
    return database


@pytest.mark.parametrize("deployment", ["local", "authenticated", "astra"])
def test_cassandra_opens_the_expected_cluster(cassandra, monkeypatch, tmp_path, deployment):
    cluster = Mock()
    factory = Mock(return_value=cluster)
    monkeypatch.setattr(cassandra, "Cluster", factory)
    if deployment == "authenticated":
        monkeypatch.setattr(cassandra, "CASSANDRA_USER", "fixture-user")
        monkeypatch.setattr(cassandra, "CASSANDRA_PASS", "fixture-pass")
    if deployment == "astra":
        bundle = tmp_path / "bundle.zip"
        bundle.touch()
        monkeypatch.setattr(cassandra, "ASTRA_DB_TOKEN", "fixture-token")
        monkeypatch.setattr(cassandra, "ASTRA_DB_SECURE_BUNDLE_PATH", str(bundle))
    session = cassandra.get_cassandra_session()
    assert cassandra.get_cassandra_session() is session
    factory.assert_called_once()
    session.set_keyspace.assert_called_once_with(cassandra.KEYSPACE)
    if deployment == "astra":
        assert factory.call_args.kwargs["cloud"]["secure_connect_bundle"] == str(bundle)
    else:
        assert factory.call_args.kwargs["protocol_version"] == 4
        assert (factory.call_args.kwargs["auth_provider"] is not None) == (deployment == "authenticated")


def test_cassandra_only_caches_initialized_sessions(cassandra, monkeypatch):
    first, second = Mock(), Mock()
    first.connect.return_value.set_keyspace.side_effect = RuntimeError("fixture schema not ready")

    def execute(query):
        if "CREATE KEYSPACE" in query or "CREATE INDEX" in query:
            raise RuntimeError("fixture role has limited permission")

    second.connect.return_value.execute.side_effect = execute
    factory = Mock(side_effect=[first, second])
    monkeypatch.setattr(cassandra, "Cluster", factory)
    result = cassandra.get_cassandra_session()
    assert result is second.connect.return_value
    first.shutdown.assert_called_once()
    assert factory.call_count == 2


def test_cassandra_exhausts_retries_without_storing_a_broken_session(cassandra, monkeypatch):
    factory = Mock(side_effect=RuntimeError("fixture unavailable"))
    monkeypatch.setattr(cassandra, "Cluster", factory)
    with pytest.raises(Exception, match="30 intentos"):
        cassandra.get_cassandra_session()
    assert factory.call_count == 30
    assert cassandra.session is None


def test_ledger_required_configuration_is_validated(monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.delenv("BALANCE_SERVICE_URL", raising=False)
    with pytest.raises(EnvironmentError, match="BALANCE_SERVICE_URL"):
        load_service("ledger_service")


@pytest.mark.parametrize("value", ["NaN", "-1", "0.001", "text"])
def test_ledger_rejects_invalid_fee_configuration(value):
    with pytest.raises(RuntimeError, match="CENTRAL_TRANSFER_FEE"):
        load_service("ledger_service", env={
            "CENTRAL_TRANSFER_FEE": value, "BALANCE_SERVICE_URL": "http://balance.test",
            "INTERBANK_SERVICE_URL": "http://interbank.test", "INTERBANK_API_KEY": "fixture",
            "CASSANDRA_HOST": "cassandra.test",
        })


def test_ledger_returns_unavailable_when_cassandra_is_disconnected(ledger_app, monkeypatch):
    monkeypatch.setattr(ledger_app, "db_session", None)
    client = TestClient(ledger_app.app)
    assert client.get("/health").status_code == 503
    assert client.get("/transactions/me", headers={"X-User-ID": "7"}).status_code == 503
    ledger_app.shutdown_event()
    assert "ledger_requests_total" in client.get("/metrics").text


def test_ledger_rolls_up_driver_errors_and_handles_legacy_rows(ledger_app):
    tx_id = uuid4()
    database = Mock()
    database.execute.return_value.one.return_value = namedtuple("Row", ["transaction_id"])(tx_id)
    assert ledger_app.check_idempotency(database, str(uuid4())) == tx_id
    assert asyncio.run(ledger_app.get_transaction_by_id(database, tx_id)) == {"transaction_id": tx_id}
    database.execute.side_effect = RuntimeError("fixture database offline")
    with pytest.raises(HTTPException) as failure:
        ledger_app.check_idempotency(database, str(uuid4()))
    assert failure.value.status_code == 500
    assert asyncio.run(ledger_app.get_transaction_by_id(database, tx_id)) is None
    ledger_app.release_idempotency(database, uuid4(), tx_id)
