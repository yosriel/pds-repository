"""
Pruebas estructurales (caja blanca) de debit_balance (balance_service/main.py).

Prueba del camino básico. Grafo de flujo de la función:
    1  Busca la cuenta y bloquea la fila (with_for_update)
    2  ¿La cuenta no existe?            (nodo predicado)
    3  Lanza 404
    4  ¿Saldo menor que el monto?       (nodo predicado)
    5  Lanza 400
    6  Descuenta y confirma
    7  Fin (rollback y re-lanzamiento si hubo error)

V(G) = E - N + 2 = 8 - 7 + 2 = 3  ->  3 caminos independientes:
    C1: 1-2-3-7      cuenta inexistente
    C2: 1-2-4-5-7    fondos insuficientes
    C3: 1-2-4-6-7    débito exitoso (monto igual al saldo: valor límite)

Ejecutar con cobertura de ramas:
    pytest tests/unit --cov=balance_service --cov-branch --cov-report=term-missing
"""

from decimal import Decimal

import pytest
from fastapi import HTTPException

from balance_app import balance_main, schemas, Account


def get_balance(db_session, user_id: int) -> Decimal:
    """Lee el saldo persistido con una consulta nueva (no el objeto en memoria)."""
    db_session.expire_all()
    return db_session.query(Account).filter(Account.user_id == user_id).one().balance


def test_c1_cuenta_inexistente_devuelve_404(db_session):
    """C1 (1-2-3-7): la cuenta no existe -> 404 y la transacción se revierte."""
    update_in = schemas.BalanceUpdate(user_id=999, amount=10.0)

    with pytest.raises(HTTPException) as exc_info:
        balance_main.debit_balance(update_in, db=db_session)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Cuenta no encontrada."


def test_c2_fondos_insuficientes_devuelve_400_y_no_cambia_saldo(db_session, make_account):
    """C2 (1-2-4-5-7): saldo 50, monto 100 -> 400 y el saldo sigue en 50."""
    user_id = make_account(1, "50.00")
    update_in = schemas.BalanceUpdate(user_id=user_id, amount=100.0)

    with pytest.raises(HTTPException) as exc_info:
        balance_main.debit_balance(update_in, db=db_session)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Fondos insuficientes."
    assert get_balance(db_session, user_id) == Decimal("50.00")


def test_c3_debito_exitoso_con_saldo_exacto(db_session, make_account):
    """
    C3 (1-2-4-6-7): saldo 100, monto 100 -> débito aplicado, saldo final 0.
    El monto igual al saldo también valida la expresión 'balance < amount'
    (con '<=' el usuario no podría gastar todo su saldo).
    """
    user_id = make_account(2, "100.00")
    update_in = schemas.BalanceUpdate(user_id=user_id, amount=100.0)

    account = balance_main.debit_balance(update_in, db=db_session)

    assert account.user_id == user_id
    assert get_balance(db_session, user_id) == Decimal("0.00")


@pytest.mark.parametrize(
    "saldo, monto, debe_aprobar",
    [
        ("100.00", 100.01, False), # un centavo más que el saldo -> rama 4 verdadera
        ("100.00", 99.99, True),   # un centavo menos que el saldo -> rama 4 falsa
        ("0.10", 0.10, True),      # precisión: 0.10 como Decimal(str(x)), sin error de float
    ],
)
def test_valores_limite_de_la_decision_de_fondos(db_session, make_account, saldo, monto, debe_aprobar):
    """Valores límite alrededor del nodo predicado 4 (saldo < monto)."""
    user_id = make_account(3, saldo)
    update_in = schemas.BalanceUpdate(user_id=user_id, amount=monto)

    if debe_aprobar:
        balance_main.debit_balance(update_in, db=db_session)
        esperado = Decimal(saldo) - Decimal(str(monto))
        assert get_balance(db_session, user_id) == esperado
    else:
        with pytest.raises(HTTPException) as exc_info:
            balance_main.debit_balance(update_in, db=db_session)
        assert exc_info.value.status_code == 400
        assert get_balance(db_session, user_id) == Decimal(saldo)
