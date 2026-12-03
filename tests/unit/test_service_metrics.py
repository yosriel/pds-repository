import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException, Request

from balance_app import balance_main
from conftest import sqlite_database
from service_apps import load_service


@pytest.fixture(params=["auth_app", "balance", "group_app", "interbank_app", "ledger_app"])
def monitored_service(request):
    return balance_main if request.param == "balance" else request.getfixturevalue(request.param)


@pytest.mark.parametrize("status", [422, 500])
def test_metrics_middleware_handles_downstream_failures(monitored_service, status):
    request = Request({"type": "http", "method": "GET", "path": "/health", "headers": []})
    error = HTTPException(status) if status == 422 else RuntimeError("fixture downstream failure")
    call = monitored_service.metrics_middleware(request, AsyncMock(side_effect=error))
    if status == 422:
        with pytest.raises(HTTPException) as failure:
            asyncio.run(call)
        assert failure.value.status_code == status
    else:
        assert asyncio.run(call).status_code == status


def test_auth_starts_with_unavailable_database_and_reports_the_failure(monkeypatch, caplog):
    database = sqlite_database()
    monkeypatch.setattr(database.Base.metadata, "create_all", Mock(side_effect=RuntimeError("fixture schema offline")))
    load_service(
        "auth_service", modules={"db": database}, isolated_metrics=True,
        env={"JWT_SECRET_KEY": "fixture-secret-used-only-in-schema-tests"},
    )
    assert "fixture schema offline" in caplog.text
    database.engine.dispose()
