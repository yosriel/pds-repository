"""
Carga aislada de balance_service para pruebas unitarias (caja blanca).

balance_service/db.py intenta conectarse a MariaDB al importarse (hasta 30 intentos).
Para probar la lógica de forma aislada se registra un módulo 'db' sustituto con una
base SQLite en memoria ANTES de importar balance_service/main.py. Así se ejecuta el
código real de las funciones, sin levantar Docker ni bases de datos.
"""

import os
import sys
import types

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

BALANCE_SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "balance_service"))

# --- Módulo 'db' sustituto (misma interfaz que balance_service/db.py) ---
test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool, # Una sola conexión: la base en memoria se comparte entre sesiones
)
TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

fake_db = types.ModuleType("db")
fake_db.engine = test_engine
fake_db.Base = declarative_base()
fake_db.SessionLocal = TestSessionLocal
fake_db.get_db = lambda: iter(()) # No se usa: las pruebas pasan la sesión directamente
sys.modules["db"] = fake_db

sys.path.insert(0, BALANCE_SERVICE_DIR)
import main as balance_main # noqa: E402  (importa después de registrar el 'db' sustituto)
from models import Account # noqa: E402
import schemas # noqa: E402
