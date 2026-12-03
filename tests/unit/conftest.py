"""Fixtures para pruebas unitarias (caja blanca) de balance_service."""

from decimal import Decimal
from types import ModuleType
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

from balance_app import fake_db, test_engine, TestSessionLocal, Account
from service_apps import load_service


@pytest.fixture
def upstream_http(monkeypatch):
    client_types = (httpx.Client, httpx.AsyncClient)

    def install(handler):
        transport = httpx.MockTransport(handler)
        sync, async_client = client_types
        monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: sync(*args, transport=transport, **kwargs))
        monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs: async_client(*args, transport=transport, **kwargs))

    return install


@pytest.fixture
def commit_failure():
    handlers = []

    def fail(factory, *, attempt=1, error=None):
        commit = Mock()

        def before_commit(session):
            commit()
            if commit.call_count == attempt:
                raise error or SQLAlchemyError("fixture transaction failed")

        event.listen(factory.class_, "before_commit", before_commit)
        handlers.append((factory.class_, before_commit))
        return commit

    yield fail
    for session_type, handler in handlers:
        event.remove(session_type, "before_commit", handler)


@pytest.fixture(scope="session")
def gateway_app():
    return load_service("gateway_service", env={
        "AUTH_SERVICE_URL": "http://auth.test",
        "BALANCE_SERVICE_URL": "http://balance.test",
        "LEDGER_SERVICE_URL": "http://ledger.test",
        "GROUP_SERVICE_URL": "http://group.test",
        "CENTRAL_WALLET_TOKEN": "fixture-central-token",
    })


@pytest.fixture(scope="session")
def ledger_app():
    return load_service("ledger_service", env={
        "AUTH_SERVICE_URL": "http://auth.test",
        "BALANCE_SERVICE_URL": "http://balance.test",
        "GROUP_SERVICE_URL": "http://group.test",
        "INTERBANK_SERVICE_URL": "http://interbank.test",
        "INTERBANK_API_KEY": "fixture-interbank-token",
        "CASSANDRA_HOST": "cassandra.test",
        "CENTRAL_TRANSFER_FEE": "0.00",
    })


def sqlite_database():
    database = ModuleType("db")
    database.engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    database.Base = declarative_base()
    database.SessionLocal = sessionmaker(bind=database.engine)

    def get_db():
        with database.SessionLocal() as session:
            yield session

    database.get_db = get_db
    return database


@pytest.fixture(scope="session")
def group_app():
    database = sqlite_database()
    app = load_service(
        "group_service", modules={"db": database},
        env={
            "AUTH_SERVICE_URL": "http://auth.test",
            "BALANCE_SERVICE_URL": "http://balance.test",
            "LEDGER_SERVICE_URL": "http://ledger.test",
        },
    )
    yield app
    database.engine.dispose()


@pytest.fixture(scope="session")
def interbank_app():
    return load_service(
        "interbank_service", isolated_metrics=True, env={"EXPECTED_API_KEY": "fixture-only"}
    )


@pytest.fixture(scope="session")
def auth_app():
    database = sqlite_database()
    app = load_service(
        "auth_service",
        modules={"db": database},
        env={
            "JWT_SECRET_KEY": "fixture-jwt-secret-for-local-tests-only",
            "DECOLECTA_TOKEN": "fixture-reniec-token",
            "DECOLECTA_API_URL": "http://reniec.test/dni",
            "BALANCE_SERVICE_URL": "http://balance.test",
            "CENTRAL_API_URL": "",
            "CENTRAL_WALLET_TOKEN": "",
        },
    )
    yield app
    database.engine.dispose()


@pytest.fixture
def db_session():
    """Sesión sobre tablas recién creadas; se eliminan al terminar cada prueba."""
    fake_db.Base.metadata.create_all(bind=test_engine)
    session = TestSessionLocal()
    try:
        yield session
    finally:
        session.close()
        fake_db.Base.metadata.drop_all(bind=test_engine)


@pytest.fixture
def make_account(db_session):
    """Crea una cuenta con el saldo indicado y devuelve su user_id."""
    def _make(user_id: int, balance: str) -> int:
        db_session.add(Account(user_id=user_id, balance=Decimal(balance), currency="PEN"))
        db_session.commit()
        return user_id
    return _make
