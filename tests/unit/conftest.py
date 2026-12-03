"""Fixtures para pruebas unitarias (caja blanca) de balance_service."""

from decimal import Decimal
from types import ModuleType

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

from balance_app import fake_db, test_engine, TestSessionLocal, Account
from service_apps import load_service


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
        "INTERBANK_SERVICE_URL": "http://interbank.test",
        "INTERBANK_API_KEY": "fixture-interbank-token",
        "CASSANDRA_HOST": "cassandra.test",
        "CENTRAL_TRANSFER_FEE": "0.00",
    })


@pytest.fixture(scope="session")
def auth_app():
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
