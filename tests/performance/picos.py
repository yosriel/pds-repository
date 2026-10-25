"""PIC-01 Prueba de picos: 5 usuarios, salto a 100 en 10 s, 60 s en pico y vuelta a 5."""

from locust import LoadTestShape

from common import PixelUser  # noqa: F401

# (segundo en que termina la etapa, usuarios, usuarios nuevos por segundo)
ETAPAS = [(60, 5, 5), (130, 100, 10), (220, 5, 10)]


class Picos(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        for fin, usuarios, tasa in ETAPAS:
            if t < fin:
                return usuarios, tasa
        return None
