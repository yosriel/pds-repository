"""
Genera los gráficos de cada escenario con quickchart.io a partir de results/<escenario>_resumen.json
(ver analizar.py). Usuarios en azul (#2a78d6) y p95 en naranja (#eb6834).
Uso: python tests/performance/graficos.py carga picos ...  -> imprime la URL de cada gráfico
y la guarda en results/graficos.json.
"""

import json
import os
import sys
import urllib.parse

RESULTS = os.path.join(os.path.dirname(__file__), "results")
AZUL, NARANJA = "#2a78d6", "#eb6834"
# Mismo estilo que los gráficos de 1.7.14 y 1.7.15 del documento
LEYENDA = {"position": "bottom", "labels": {"fontColor": "#52514e", "boxWidth": 12}}


def crear(chart):
    """URL GET de quickchart.io; Google Docs exige que no pase de 2 kB (insertInlineImage)."""
    c = json.dumps(chart, separators=(",", ":"), ensure_ascii=False)
    url = "https://quickchart.io/chart?w=640&h=280&bkg=white&devicePixelRatio=2&c=" + urllib.parse.quote(c, safe="")
    if len(url) > 2000:
        raise ValueError(f"URL de {len(url)} caracteres: reducir puntos de la serie")
    return url


def muestrear(serie, maximo=20):
    paso = max(1, -(-len(serie) // maximo))
    return serie[::paso]


def serie_temporal(res, titulo):
    s = muestrear(res["serie"])
    return {
        "type": "line",
        "data": {
            "labels": [p["t"] for p in s],
            "datasets": [
                {"label": "Usuarios virtuales", "data": [p["usuarios"] for p in s],
                 "borderColor": AZUL, "backgroundColor": AZUL, "fill": False,
                 "pointRadius": 0, "yAxisID": "u"},
                {"label": "p95 (ms)", "spanGaps": True,
                 # Ventana sin peticiones terminadas: Locust informa 0, se deja como hueco
                 "data": [round(p["p95_ms"]) if p["p95_ms"] or p["t"] == 0 else None for p in s],
                 "borderColor": NARANJA, "backgroundColor": NARANJA, "fill": False,
                 "pointRadius": 0, "yAxisID": "ms"},
            ],
        },
        "options": {
            "title": {"display": True, "text": titulo, "fontColor": "#0b0b0b", "fontSize": 15},
            "legend": LEYENDA,
            "scales": {
                "xAxes": [{"scaleLabel": {"display": True, "labelString": "Segundos de prueba"},
                           "ticks": {"maxTicksLimit": 12}}],
                "yAxes": [
                    {"id": "u", "position": "left", "ticks": {"beginAtZero": True},
                     "scaleLabel": {"display": True, "labelString": "Usuarios"}},
                    {"id": "ms", "position": "right", "ticks": {"beginAtZero": True},
                     "gridLines": {"drawOnChartArea": False},
                     "scaleLabel": {"display": True, "labelString": "p95 (ms)"}},
                ],
            },
        },
    }


def barras_escalones(escalones, titulo):
    return {
        "type": "bar",
        "data": {
            "labels": [f"{e['usuarios']} usuarios" for e in escalones],
            "datasets": [
                {"label": "Peticiones por segundo", "data": [round(e["rps"], 1) for e in escalones],
                 "backgroundColor": AZUL, "yAxisID": "rps"},
                {"label": "p95 (ms)", "data": [round(e["p95_ms"]) for e in escalones],
                 "backgroundColor": NARANJA, "yAxisID": "ms"},
            ],
        },
        "options": {
            "title": {"display": True, "text": titulo, "fontColor": "#0b0b0b", "fontSize": 15},
            "legend": LEYENDA,
            "scales": {"yAxes": [
                {"id": "rps", "position": "left", "ticks": {"beginAtZero": True},
                 "scaleLabel": {"display": True, "labelString": "Peticiones/s"}},
                {"id": "ms", "position": "right", "ticks": {"beginAtZero": True},
                 "gridLines": {"drawOnChartArea": False},
                 "scaleLabel": {"display": True, "labelString": "p95 (ms)"}},
            ]},
        },
    }


TITULOS = {
    "carga": "Prueba de carga: 20 usuarios durante 5 minutos",
    "picos": "Prueba de picos: de 5 a 100 usuarios en 10 s",
    "estres": "Prueba de estrés: +20 usuarios cada 30 s",
    "escalabilidad": "Prueba de escalabilidad: escalones de 10, 25, 50 y 100 usuarios",
    "resistencia": "Prueba de resistencia: 20 usuarios durante 30 minutos",
}

if __name__ == "__main__":
    ruta = os.path.join(RESULTS, "graficos.json")
    urls = json.load(open(ruta)) if os.path.exists(ruta) else {}
    for esc in sys.argv[1:]:
        with open(os.path.join(RESULTS, f"{esc}_resumen.json")) as f:
            res = json.load(f)
        titulo = TITULOS[esc.split("_")[0]]
        urls[esc] = crear(serie_temporal(res, titulo))
        if "escalones" in res:
            urls[f"{esc}_barras"] = crear(barras_escalones(res["escalones"], titulo))
        print(esc, urls[esc])
    with open(ruta, "w") as f:
        json.dump(urls, f, indent=1)
