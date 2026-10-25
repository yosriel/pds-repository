"""
Crea, uno por uno, los usuarios que usan los escenarios con POOL=1 (picos, estrés,
escalabilidad) y guarda su token en results/pool.json. Así la medición se centra en el
flujo de negocio y no en el alta, que satura auth_service (INS-19).
Uso: python tests/performance/crear_pool.py 400
"""

import json
import os
import sys

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import build_register_payload, central_deposit, register_and_login  # noqa: E402

SALIDA = os.path.join(os.path.dirname(__file__), "results", "pool.json")

if __name__ == "__main__":
    total = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    pool = []
    for i in range(total):
        try:
            user = register_and_login(build_register_payload())
            central_deposit(user["user_id"], 1000).raise_for_status()
            pool.append(user)
        except requests.RequestException as e:
            print(f"usuario {i}: {e}")
        if (i + 1) % 50 == 0:
            print(f"{i + 1}/{total}")
    os.makedirs(os.path.dirname(SALIDA), exist_ok=True)
    with open(SALIDA, "w") as f:
        json.dump(pool, f)
    print(f"{len(pool)} usuarios guardados en {SALIDA}")
