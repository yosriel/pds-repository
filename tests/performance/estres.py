"""
STR-01 Prueba de estrés: suma 20 usuarios cada 30 s hasta el punto de quiebre.
Se considera quiebre cuando, en el último escalón, la tasa de error supera el 5 %
o el p95 supera 2000 ms. Luego se mantiene un escalón más y se detiene.
"""

import json
import os

from locust import LoadTestShape

from common import PixelUser  # noqa: F401

PASO_USUARIOS = 20
PASO_SEGUNDOS = 30
MAXIMO = 400
NOMBRE = "estres_pool" if os.getenv("POOL") == "1" else "estres"
SALIDA = os.path.join(os.path.dirname(__file__), "results", f"{NOMBRE}_quiebre.json")


class Estres(LoadTestShape):
    escalon = 0
    prev_req = prev_fail = 0
    quiebre = None
    fin = None

    def tick(self):
        t = self.get_run_time()
        if self.fin is not None and t >= self.fin:
            return None
        escalon = int(t // PASO_SEGUNDOS)
        if escalon != self.escalon:
            self._evaluar_escalon(t)
            self.escalon = escalon
        usuarios = min((self.escalon + 1) * PASO_USUARIOS, MAXIMO)
        if self.quiebre is None and usuarios == MAXIMO and self.fin is None:
            self.fin = t + PASO_SEGUNDOS
        return usuarios, PASO_USUARIOS

    def _evaluar_escalon(self, t):
        total = self.runner.stats.total
        req = total.num_requests - self.prev_req
        fail = total.num_failures - self.prev_fail
        self.prev_req, self.prev_fail = total.num_requests, total.num_failures
        tasa = fail / req if req else 0
        p95 = total.get_current_response_time_percentile(0.95) or 0
        usuarios = (self.escalon + 1) * PASO_USUARIOS
        if self.quiebre is None and (tasa > 0.05 or p95 > 2000):
            self.quiebre = {"usuarios": usuarios, "tasa_error": round(tasa, 4),
                            "p95_ms": p95, "segundo": round(t)}
            with open(SALIDA, "w") as f:
                json.dump(self.quiebre, f)
            self.fin = t + PASO_SEGUNDOS
