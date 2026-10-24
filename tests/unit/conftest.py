"""Fixtures para pruebas unitarias (caja blanca) de balance_service."""

from decimal import Decimal

import pytest

from balance_app import fake_db, test_engine, TestSessionLocal, Account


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
