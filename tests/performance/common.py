"""
Usuario virtual compartido por los escenarios de rendimiento (Locust).
Cada usuario se registra, inicia sesión una sola vez (la versión 2 invalida el token
anterior en cada login, S7) y recibe 1000 PEN por el webhook de la API Central.
Con POOL=1 usa cuentas creadas antes por crear_pool.py y omite el alta.
Luego repite el flujo de negocio: saldo, historial, búsqueda de destinatario y P2P.
"""

import itertools
import json
import os
import random
import uuid

from locust import HttpUser, between, task

CENTRAL_WALLET_TOKEN = os.getenv("CENTRAL_WALLET_TOKEN", "pixel-token")
PASSWORD = "password123"

# Celulares ya registrados: sirven como destino de las transferencias P2P
PHONES = []

# Con POOL=1 los usuarios virtuales toman una cuenta ya creada por crear_pool.py
POOL = []
if os.getenv("POOL") == "1":
    with open(os.path.join(os.path.dirname(__file__), "results", "pool.json")) as f:
        POOL = json.load(f)
    PHONES.extend(u["phone_number"] for u in POOL)
_siguiente = itertools.count()


class PixelUser(HttpUser):
    host = "http://localhost:8080"
    wait_time = between(1, 3)  # tiempo de reflexión de un usuario real

    def on_start(self):
        if POOL:
            user = POOL[next(_siguiente) % len(POOL)]
            self.phone, self.user_id, self.token = user["phone_number"], user["user_id"], user["token"]
            self.headers = {"Authorization": f"Bearer {self.token}"}
            return
        self.phone = f"9{random.randint(0, 99999999):08d}"
        email = f"perf_{uuid.uuid4()}@example.com"
        payload = {
            # Se evita 99999999 (DNI reservado, INS-04)
            "dni": f"{random.randint(10000000, 99999998)}",
            "email": email,
            "password": PASSWORD,
            "phone_number": self.phone,
        }
        self.client.post("/auth/register", json=payload, name="/auth/register")
        r = self.client.post("/auth/login", data={"username": email, "password": PASSWORD},
                             name="/auth/login")
        if r.status_code != 200:
            self.token = None
            return
        data = r.json()
        self.token = data["access_token"]
        self.user_id = data["user_id"]
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.client.post("/api/v1/central/deposit", name="/api/v1/central/deposit",
                         headers={"X-Wallet-Token": CENTRAL_WALLET_TOKEN},
                         json={"internalWalletId": self.user_id, "monto": 1000,
                               "centralTransactionId": f"perf-{uuid.uuid4()}",
                               "fromAppName": "LOCUST", "fromUserName": "Prueba de rendimiento"})
        PHONES.append(self.phone)

    def _peer(self):
        others = [p for p in PHONES if p != self.phone]
        return random.choice(others) if others else None

    @task(5)
    def saldo(self):
        if self.token:
            self.client.get("/balance/me", headers=self.headers, name="/balance/me")

    @task(3)
    def historial(self):
        if self.token:
            self.client.get("/ledger/transactions/me", headers=self.headers,
                            name="/ledger/transactions/me")

    @task(1)
    def buscar_destinatario(self):
        peer = self._peer()
        if self.token and peer:
            self.client.get(f"/p2p/check/{peer}", headers=self.headers, name="/p2p/check/{phone}")

    @task(2)
    def transferir_p2p(self):
        peer = self._peer()
        if self.token and peer:
            headers = {**self.headers, "Idempotency-Key": str(uuid.uuid4())}
            self.client.post("/ledger/transfer/p2p", headers=headers, name="/ledger/transfer/p2p",
                             json={"amount": 1.0, "destination_phone_number": peer})
