import logging
import time
import os
import httpx
from decimal import Decimal
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, status, Request, Header
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.exc import IntegrityError
from sqlalchemy import text
from fastapi.responses import Response
from prometheus_client import Gauge, Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from dotenv import load_dotenv

# Importaciones locales
from db import engine, Base, get_db, SessionLocal
from models import Account, GroupAccount, Loan, LoanStatus
import schemas

# Carga variables de entorno
load_dotenv()

# Configura logger
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# URLs y Claves
LEDGER_SERVICE_URL = os.getenv("LEDGER_SERVICE_URL")
DECOLECTA_API_URL = os.getenv("DECOLECTA_API_URL")
DECOLECTA_TOKEN = os.getenv("DECOLECTA_TOKEN")

# Inicializa BD
try:
    Base.metadata.create_all(bind=engine)
    logger.info("Tablas de base de datos verificadas/creadas.")
except Exception as e:
    logger.error(f"Error al inicializar la base de datos: {e}", exc_info=True)

app = FastAPI(
    title="Balance Service - Pixel Money",
    description="Gestiona saldos, préstamos con interés y validación RENIEC.",
    version="2.0.0"
)

# --- Métricas Prometheus (Resumido para ahorrar espacio) ---
REQUEST_COUNT = Counter("balance_requests_total", "Total requests", ["method", "endpoint", "status_code"])
REQUEST_LATENCY = Histogram("balance_request_latency_seconds", "Request latency", ["endpoint"])


# NUEVAS MÉTRICAS DE NEGOCIO (Para Grafana)
BANK_PROFIT_GAUGE = Gauge('bank_profit_total', 'Ganancia total acumulada del banco (Intereses cobrados)')
BANK_LOANS_GAUGE = Gauge('bank_loans_total', 'Cantidad total de préstamos otorgados')
BANK_LENT_GAUGE = Gauge('bank_lent_total', 'Monto total de dinero prestado por el banco')

def update_metrics_from_db(db: Session):
    """Recalcula las métricas de negocio leyendo la base de datos."""
    try:
        # 1. Ganancias y Monto Prestado (Solo de préstamos PAGADOS o ACTIVOS según tu lógica)
        # Para "Ganancia Real", sumamos solo los PAGADOS.
        paid_loans = db.query(Loan).filter(Loan.status == LoanStatus.PAID).all()
        
        total_profit = Decimal('0.00')
        
        for loan in paid_loans:
            profit = loan.principal_amount * (loan.interest_rate / 100)
            total_profit += profit
            
        # 2. Total Prestado (Histórico de todos los préstamos, pagados o no)
        all_loans = db.query(Loan).all()
        total_lent = sum(l.principal_amount for l in all_loans)
        total_count = len(all_loans)

        # 3. Actualizar Prometheus
        BANK_PROFIT_GAUGE.set(float(total_profit))
        BANK_LENT_GAUGE.set(float(total_lent))
        BANK_LOANS_GAUGE.set(float(total_count))
        
        logger.info(f"Métricas actualizadas: Profit={total_profit}, Loans={total_count}")
    except Exception as e:
        logger.error(f"Error actualizando métricas: {e}")


@app.on_event("startup")
def startup_event():
    # Inicializar métricas con datos reales
    try:
        db = SessionLocal()
        update_metrics_from_db(db)
        db.close()
        logger.info("Métricas de negocio inicializadas en Prometheus.")
    except Exception as e:
        logger.error(f"Error en startup metrics: {e}")




@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start_time = time.time()
    response = None
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
    except HTTPException as http_exc:
        status_code = http_exc.status_code
        raise http_exc
    except Exception as exc:
        logger.error(f"Middleware error: {exc}", exc_info=True)
        return Response("Internal Server Error", status_code=500)
    finally:
        latency = time.time() - start_time
        endpoint = request.url.path
        REQUEST_LATENCY.labels(endpoint=endpoint).observe(latency)
        final_code = getattr(response, 'status_code', status_code)
        REQUEST_COUNT.labels(method=request.method, endpoint=endpoint, status_code=final_code).inc()
    return response

@app.get("/metrics", tags=["Monitoring"])
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

@app.get("/health", tags=["Monitoring"])
def health_check():
    return {"status": "ok", "service": "balance_service"}

async def validar_dni_reniec(dni: str) -> str:
    """Obtiene la identidad confirmada por RENIEC antes de autorizar el préstamo."""
    if not dni or len(dni) != 8 or not dni.isdigit():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "DNI inválido.")

    if not DECOLECTA_API_URL or not DECOLECTA_TOKEN:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Validación de identidad no disponible.")

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                DECOLECTA_API_URL,
                params={"numero": dni},
                headers={"Authorization": f"Bearer {DECOLECTA_TOKEN}"},
                timeout=5.0,
            )
        if response.status_code in (400, 404, 422):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "DNI no encontrado en RENIEC.")
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Validación de identidad no disponible.") from exc
    if not isinstance(data, dict) or data.get("success") is False or str(data.get("numero", dni)) != dni:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "DNI no validado por RENIEC.")
    name = data.get("full_name")
    if not isinstance(name, str) or not name.strip():
        parts = (data.get(field) for field in ("nombres", "apellido_paterno", "apellido_materno"))
        name = " ".join(part.strip() for part in parts if isinstance(part, str) and part.strip())
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "DNI no validado por RENIEC.")
    return name.strip()

# balance_service/main.py - PARTE 2 (Pegar debajo de la Parte 1)

# --- Endpoints: Cuentas Individuales (BDI) ---

@app.post("/accounts", response_model=schemas.AccountResponse, status_code=status.HTTP_201_CREATED, tags=["BDI Accounts"])
def create_account(account_in: schemas.AccountCreate, db: Session = Depends(get_db)):
    new_account = Account(user_id=account_in.user_id, balance=0.0)
    try:
        db.add(new_account)
        db.commit()
        db.refresh(new_account)
        return new_account
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="La cuenta ya existe.")

@app.get("/balance/{user_id}", response_model=schemas.AccountResponse, tags=["BDI Balance"])
def get_balance(user_id: int, db: Session = Depends(get_db)):
    """Obtiene saldo y busca específicamente el préstamo ACTIVO."""
    
    # 1. Buscamos la cuenta base
    account = db.query(Account).filter(Account.user_id == user_id).first()
    
    if not account:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Cuenta no encontrada.")

    # 2. BÚSQUEDA MANUAL: Buscamos si tiene un préstamo ACTIVO
    # (Ignoramos los pagados del historial)
    active_loan = db.query(Loan).filter(
        Loan.user_id == user_id, 
        Loan.status == LoanStatus.ACTIVE
    ).first()

    # 3. "Pegamos" el préstamo activo a la respuesta
    # Si active_loan es None, el front no mostrará nada. Si existe, mostrará la deuda.
    account.loan = active_loan 

    return account

@app.post("/balance/check", tags=["BDI Balance"])
def check_funds(check_in: schemas.BalanceCheck, db: Session = Depends(get_db)):
    amount_check = Decimal(str(check_in.amount))
    account = db.query(Account).filter(Account.user_id == check_in.user_id).first()
    if not account:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Cuenta no encontrada.")
    if account.balance < amount_check:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Fondos insuficientes.")
    return {"message": "Sufficient funds"}

@app.post("/balance/credit", response_model=schemas.AccountResponse, tags=["BDI Balance"])
def credit_balance(update_in: schemas.BalanceUpdate, db: Session = Depends(get_db)):
    # Llamado por el Ledger
    try:
        with db.begin():
            account = db.query(Account).filter(Account.user_id == update_in.user_id).with_for_update().first()
            if not account:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Cuenta no encontrada.")
            account.balance += Decimal(str(update_in.amount))
            db.commit()
        db.refresh(account)
        return account
    except Exception as e:
        db.rollback()
        raise e

@app.post("/balance/debit", response_model=schemas.AccountResponse, tags=["BDI Balance"])
def debit_balance(update_in: schemas.BalanceUpdate, db: Session = Depends(get_db)):
    # Llamado por el Ledger
    try:
        with db.begin():
            account = db.query(Account).filter(Account.user_id == update_in.user_id).with_for_update().first()
            if not account:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Cuenta no encontrada.")
            
            amount = Decimal(str(update_in.amount))
            if account.balance < amount:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Fondos insuficientes.")
            
            account.balance -= amount
            db.commit()
        db.refresh(account)
        return account
    except Exception as e:
        db.rollback()
        raise e


# --- NUEVO: Ver Ganancias del Banco ---
@app.get("/bank/stats", tags=["Bank Admin"])
def get_bank_stats(db: Session = Depends(get_db)):
    """Calcula cuánto dinero ha ganado el banco en intereses (préstamos pagados)."""
    
    # Buscamos préstamos PAGADOS
    paid_loans = db.query(Loan).filter(Loan.status == LoanStatus.PAID).all()
    
    total_profit = Decimal('0.00')
    total_lent = Decimal('0.00')
    
    for loan in paid_loans:
        # Ganancia = Lo que pagó (Principal * (1 + tasa)) - Lo que le dimos (Principal)
        # Simplificado: Principal * Tasa
        interest_decimal = loan.interest_rate / 100
        profit = loan.principal_amount * interest_decimal
        
        total_profit += profit
        total_lent += loan.principal_amount

    return {
        "total_loans_issued": len(paid_loans),
        "total_money_lent": float(total_lent),
        "total_bank_profit": float(total_profit),
        "currency": "PEN"
    }



# --- Endpoints: Cuentas Grupales (BDG) ---

@app.post("/group_accounts", response_model=schemas.GroupAccount, status_code=status.HTTP_201_CREATED, tags=["Balance - Grupal"])
def create_group_account(account_in: schemas.GroupAccountCreate, db: Session = Depends(get_db)):
    try:
        new_account = GroupAccount(group_id=account_in.group_id, balance=0.00)
        db.add(new_account)
        db.commit()
        db.refresh(new_account)
        return new_account
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Cuenta grupal ya existe.")

@app.get("/group_balance/{group_id}", response_model=schemas.GroupAccount, tags=["Balance - Grupal"])
def get_group_balance(group_id: int, db: Session = Depends(get_db)):
    account = db.query(GroupAccount).filter(GroupAccount.group_id == group_id).first()
    if not account:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cuenta grupal no encontrada.")
    return account

@app.post("/group_balance/credit", response_model=schemas.GroupAccount, tags=["Balance - Grupal"])
def credit_group_balance(update_in: schemas.GroupBalanceUpdate, db: Session = Depends(get_db)):
    try:
        with db.begin():
            account = db.query(GroupAccount).filter(GroupAccount.group_id == update_in.group_id).with_for_update().first()
            if not account:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Cuenta grupal no encontrada.")
            account.balance += Decimal(str(update_in.amount))
            db.commit()
        db.refresh(account)
        return account
    except Exception as e:
        db.rollback()
        raise e

@app.post("/group_balance/debit", response_model=schemas.GroupAccount, tags=["Balance - Grupal"])
def debit_group_balance(update_in: schemas.GroupBalanceUpdate, db: Session = Depends(get_db)):
    try:
        with db.begin():
            account = db.query(GroupAccount).filter(GroupAccount.group_id == update_in.group_id).with_for_update().first()
            if not account:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Cuenta grupal no encontrada.")
            
            amount = Decimal(str(update_in.amount))
            if account.balance < amount:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "El grupo no tiene fondos suficientes.")
            
            account.balance -= amount
            db.commit()
        db.refresh(account)
        return account
    except Exception as e:
        db.rollback()
        raise e
    



# --- Endpoints: Préstamos (Loans) con SAGA ---

# --- Endpoint Modificado: Request Loan ---
@app.post("/request-loan", response_model=schemas.AccountResponse, tags=["BDI Préstamos"])
async def request_loan(
    req: schemas.DepositRequest,
    x_user_id: int = Header(..., alias="X-User-ID"),
    db: Session = Depends(get_db)
):
    user_id = x_user_id
    amount_principal = Decimal(str(req.amount))
    
    nombre_real = await validar_dni_reniec(req.dni)
    logger.info(f"Préstamo para {user_id}. DNI: {req.dni} ({nombre_real})")

    MAX_LOAN = Decimal('500.00')
    INTEREST_RATE = Decimal('0.05') 
    total_debt = amount_principal * (1 + INTEREST_RATE)

    if amount_principal > MAX_LOAN:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Monto excede el límite (S/ {MAX_LOAN}).")

    try:
        with db.begin():
            existing_loan = db.query(Loan).filter(Loan.user_id == user_id, Loan.status == LoanStatus.ACTIVE).first()
            if existing_loan:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ya tienes un préstamo activo.")

            new_loan = Loan(
                user_id=user_id,
                dni=req.dni,
                principal_amount=amount_principal,
                outstanding_balance=total_debt,
                interest_rate=INTEREST_RATE * 100,
                status=LoanStatus.ACTIVE
            )
            db.add(new_loan)
            db.commit()
        
        db.refresh(new_loan)

        # SAGA con Ledger
        async with httpx.AsyncClient() as client:
            ledger_res = await client.post(
                f"{LEDGER_SERVICE_URL}/loans/disbursement",
                json={
                    "user_id": user_id,
                    "amount": float(amount_principal),
                    "loan_id": new_loan.id
                }
            )
            ledger_res.raise_for_status()
        update_metrics_from_db(db)
        account = db.query(Account).filter(Account.user_id == user_id).first()
        return account

    except httpx.HTTPStatusError as e:
        logger.error(f"Fallo en Ledger: {e.response.text}")
        # 👇 CORRECCIÓN AQUÍ: Bloque expandido
        try: 
            db.delete(new_loan)
            db.commit()
        except Exception: 
            pass
        # 👆 FIN CORRECCIÓN
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Error en el sistema financiero.")

    except HTTPException as http_exc:
        raise http_exc

    except Exception as e:
        logger.error(f"Error crítico: {e}", exc_info=True)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Error interno al procesar el préstamo.")


@app.post("/pay-loan", response_model=schemas.LoanResponse, tags=["BDI Préstamos"])
def pay_loan(
    x_user_id: int = Header(..., alias="X-User-ID"),
    db: Session = Depends(get_db),
    payment: schemas.LoanPaymentRequest | None = None,
):
    """Abona un monto o liquida el saldo pendiente si se omite."""
    user_id = x_user_id
    
    if not LEDGER_SERVICE_URL:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Falta configuración del Ledger.")

    loan = db.query(Loan).filter(
        Loan.user_id == user_id, Loan.status == LoanStatus.ACTIVE
    ).with_for_update().first()
    if not loan:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No tienes préstamos activos.")

    amount_to_pay = payment.amount if payment and payment.amount is not None else loan.outstanding_balance
    if amount_to_pay > loan.outstanding_balance:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El pago excede el saldo pendiente del préstamo.")

    try:
        # 2. SAGA: Llamar al Ledger para Cobrar
        # El Ledger llamará a /balance/debit. Si no hay saldo, fallará aquí.
        with httpx.Client(timeout=15.0) as client:
            ledger_res = client.post(
                f"{LEDGER_SERVICE_URL}/loans/payment",
                json={
                    "user_id": user_id,
                    "amount": float(amount_to_pay),
                    "loan_id": loan.id
                }
            )
            ledger_res.raise_for_status()

        loan.outstanding_balance -= amount_to_pay
        if loan.outstanding_balance == 0:
            loan.status = LoanStatus.PAID
        db.commit()
        db.refresh(loan)
        update_metrics_from_db(db)
        return loan

    except httpx.HTTPStatusError as e:
        detail = "Error al procesar el pago."
        try: detail = e.response.json().get('detail', detail)
        except: pass
        raise HTTPException(status_code=e.response.status_code, detail=detail)
    except Exception as e:
        logger.error(f"Error pagando préstamo: {e}", exc_info=True)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Error interno al pagar.")
    

# En balance_service/main.py (Al final)

@app.delete("/accounts/{user_id}", tags=["Internal"])
def delete_account_internal(user_id: int, db: Session = Depends(get_db)):
    """Elimina la cuenta financiera cuando el usuario ya liquidó su saldo y sus deudas."""
    logger.info(f"Solicitud de eliminación de cuenta financiera para user_id: {user_id}")
    
    try:
        with db.begin():
            active_loan = db.query(Loan).filter(
                Loan.user_id == user_id, Loan.status == LoanStatus.ACTIVE
            ).first()
            if active_loan:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"No puedes eliminar tu cuenta porque tienes una deuda pendiente de S/ {active_loan.outstanding_balance}.",
                )

            db.query(Loan).filter(Loan.user_id == user_id).delete()
            account = db.query(Account).filter(Account.user_id == user_id).with_for_update().first()
            if account:
                if account.balance != 0:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, "Liquida el saldo de la cuenta antes de cerrarla.")
                db.delete(account)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Error eliminando cuenta financiera de usuario %s", user_id)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Error interno al eliminar datos financieros.") from exc
    logger.info("Datos financieros eliminados para user_id: %s", user_id)
    return {"message": "Datos financieros eliminados"}
