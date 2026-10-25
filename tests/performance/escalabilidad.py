"""ESC-01 Prueba de escalabilidad: escalones de 10, 25, 50 y 100 usuarios de 90 s cada uno."""

from locust import LoadTestShape

from common import PixelUser  # noqa: F401

ESCALONES = [10, 25, 50, 100]
DURACION = 90


class Escalabilidad(LoadTestShape):
    def tick(self):
        paso = int(self.get_run_time() // DURACION)
        if paso < len(ESCALONES):
            return ESCALONES[paso], 10
        return None
