"""
Resume los CSV de Locust de un escenario: totales por endpoint y serie temporal
(usuarios, peticiones/s, p95 y tasa de error cada 10 s) del flujo agregado.
Uso: python tests/performance/analizar.py carga [picos ...]
Escribe results/<escenario>_resumen.json.
"""

import csv
import json
import os
import sys

RESULTS = os.path.join(os.path.dirname(__file__), "results")
# Endpoints de alta del usuario virtual (on_start); se reportan aparte del flujo de negocio
ALTA = {"/auth/register", "/auth/login", "/api/v1/central/deposit"}


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def resumen(escenario):
    with open(os.path.join(RESULTS, f"{escenario}_stats.csv")) as f:
        filas = list(csv.DictReader(f))
    endpoints = []
    for r in filas:
        endpoints.append({
            "nombre": r["Name"], "metodo": r["Type"],
            "peticiones": int(num(r["Request Count"])), "fallos": int(num(r["Failure Count"])),
            "media_ms": round(num(r["Average Response Time"])),
            "p50_ms": num(r["50%"]), "p95_ms": num(r["95%"]), "p99_ms": num(r["99%"]),
            "max_ms": round(num(r["Max Response Time"])), "rps": round(num(r["Requests/s"]), 2),
        })

    with open(os.path.join(RESULTS, f"{escenario}_stats_history.csv")) as f:
        hist = [r for r in csv.DictReader(f) if r["Name"] == "Aggregated"]
    t0 = num(hist[0]["Timestamp"]) if hist else 0
    serie, ultimo = [], None
    prev_req = prev_fail = 0
    for r in hist:
        t = num(r["Timestamp"]) - t0
        if ultimo is not None and t - ultimo < 10:
            continue
        req, fail = num(r["Total Request Count"]), num(r["Total Failure Count"])
        dreq, dfail = req - prev_req, fail - prev_fail
        prev_req, prev_fail = req, fail
        serie.append({"t": round(t), "usuarios": int(num(r["User Count"])),
                      "rps": round(num(r["Requests/s"]), 2), "p95_ms": num(r["95%"]),
                      "p50_ms": num(r["50%"]),
                      "error_pct": round(100 * dfail / dreq, 2) if dreq else 0.0})
        ultimo = t

    out = {"escenario": escenario, "endpoints": endpoints, "serie": serie,
           "inicio_epoch": t0, "fin_epoch": num(hist[-1]["Timestamp"]) if hist else 0}
    if escenario.startswith("escalabilidad"):
        out["escalones"] = escalones(hist, t0)
    quiebre = os.path.join(RESULTS, f"{escenario}_quiebre.json")
    if os.path.exists(quiebre):
        with open(quiebre) as f:
            out["quiebre"] = json.load(f)
    with open(os.path.join(RESULTS, f"{escenario}_resumen.json"), "w") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    return out


def escalones(hist, t0, duracion=90, estable=30):
    """Promedia cada escalón de escalabilidad.py descartando sus primeros 30 s (rampa)."""
    grupos = {}
    for r in hist:
        t = num(r["Timestamp"]) - t0
        if t % duracion >= estable:
            grupos.setdefault(int(t // duracion), []).append(r)
    salida = []
    for _, filas in sorted(grupos.items()):
        p95 = sorted(num(r["95%"]) for r in filas)
        dreq = num(filas[-1]["Total Request Count"]) - num(filas[0]["Total Request Count"])
        dfail = num(filas[-1]["Total Failure Count"]) - num(filas[0]["Total Failure Count"])
        salida.append({
            "usuarios": int(num(filas[-1]["User Count"])),
            "rps": round(sum(num(r["Requests/s"]) for r in filas) / len(filas), 2),
            "p95_ms": p95[len(p95) // 2],
            "error_pct": round(100 * dfail / dreq, 2) if dreq else 0.0,
        })
    return salida


if __name__ == "__main__":
    for esc in sys.argv[1:]:
        r = resumen(esc)
        agg = next(e for e in r["endpoints"] if e["nombre"] == "Aggregated")
        print(f"{esc}: {agg['peticiones']} peticiones, {agg['fallos']} fallos, "
              f"p95 {agg['p95_ms']} ms, {agg['rps']} req/s, {len(r['serie'])} puntos")
