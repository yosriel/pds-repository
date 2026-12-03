from contextlib import nullcontext
from pathlib import Path
import runpy
import time
from unittest.mock import Mock

import pytest
import sqlalchemy
from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError


@pytest.fixture(params=["auth_service", "balance_service", "group_service"])
def db_module(request, monkeypatch):
    settings = ("DB_USER", "DB_PASS", "DB_HOST", "DB_NAME")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    for name in settings:
        monkeypatch.delenv(name, raising=False)
    module = Path(__file__).resolve().parents[2] / request.param / "db.py"

    def load(connect_results, *, ssl="false"):
        monkeypatch.setenv("DB_SSL", ssl)
        engines = []
        for outcome in connect_results:
            engine = Mock()
            if outcome:
                engine.connect.side_effect = outcome
            else:
                engine.connect.return_value = nullcontext()
            engines.append(engine)
        connect = Mock(side_effect=engines)
        delay = Mock()
        monkeypatch.setattr(sqlalchemy, "create_engine", connect)
        monkeypatch.setattr(time, "sleep", delay)
        return runpy.run_path(str(module)), connect, delay

    return load


def test_database_recovers_after_connection_failure(db_module):
    module, connect, delay = db_module([sqlalchemy.exc.SQLAlchemyError("connection unavailable"), None], ssl="true")
    assert connect.call_count == 2
    assert connect.call_args.kwargs["connect_args"]["ssl"]["ca"].endswith(".crt")
    delay.assert_called_once_with(10)
    assert module["engine"] is not None


def test_unavailable_database_retries_then_returns_service_unavailable(db_module):
    module, connect, delay = db_module([sqlalchemy.exc.SQLAlchemyError("offline")] * 30)
    assert connect.call_count == 30
    assert delay.call_count == 29
    with pytest.raises(HTTPException) as raised:
        next(module["get_db"]())
    assert raised.value.status_code == 503


@pytest.mark.parametrize(("error", "status"), [
    (RequestValidationError([]), None),
    (HTTPException(409), 409),
    (sqlalchemy.exc.SQLAlchemyError("operation failed"), 500),
    (RuntimeError("operation interrupted"), 500),
])
def test_failed_db_operations_rollback_and_close(db_module, error, status):
    module, _, _ = db_module([None])
    session = Mock()
    db = module["get_db"]
    db.__globals__["SessionLocal"] = lambda: session
    connection = db()
    assert next(connection) is session
    expected = RequestValidationError if status is None else HTTPException
    with pytest.raises(expected) as raised:
        connection.throw(error)
    if status is not None:
        assert raised.value.status_code == status
    session.rollback.assert_called_once()
    session.close.assert_called_once()
