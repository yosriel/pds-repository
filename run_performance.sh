#!/usr/bin/env bash
# run_performance.sh
# Ejecuta un escenario de rendimiento con Locust contra el Gateway (localhost:8080).
# Requiere el sistema levantado y el venv activo (pip install -r tests/requirements.txt).
# Uso: ./run_performance.sh carga|picos|estres|escalabilidad|resistencia [sufijo]
# Con POOL=1 los usuarios salen de results/pool.json (python tests/performance/crear_pool.py 400)
# Resultados: tests/performance/results/<escenario>[_sufijo]_*.csv y .html

set -e
ESCENARIO="$1"
NOMBRE="$ESCENARIO${2:+_$2}"
DIR=tests/performance
if [ ! -f "$DIR/$ESCENARIO.py" ]; then
    echo "Escenario desconocido: $ESCENARIO"
    exit 1
fi
mkdir -p "$DIR/results"
locust -f "$DIR/$ESCENARIO.py" --headless --only-summary \
    --csv "$DIR/results/$NOMBRE" --csv-full-history \
    --html "$DIR/results/$NOMBRE.html"
