"""RES-01 Prueba de resistencia: 20 usuarios constantes durante 30 minutos."""

from locust import LoadTestShape

from common import PixelUser  # noqa: F401


class Resistencia(LoadTestShape):
    def tick(self):
        if self.get_run_time() < 1800:
            return 20, 5
        return None
