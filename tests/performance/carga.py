"""CAR-01 Prueba de carga: 20 usuarios constantes durante 5 minutos (carga esperada)."""

from locust import LoadTestShape

from common import PixelUser  # noqa: F401


class Carga(LoadTestShape):
    def tick(self):
        if self.get_run_time() < 300:
            return 20, 5
        return None
