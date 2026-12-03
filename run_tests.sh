#!/usr/bin/env bash
# run_tests.sh
# Este script ejecuta la suite completa de pruebas automatizadas usando pytest.
#   Fase 1: pruebas unitarias / estructurales (no requieren Docker) con cobertura de ramas.
#   Fase 2: pruebas funcionales, de integración y concurrencia contra el Gateway (localhost:8080).
# Uso: ./run_tests.sh          -> ambas fases
#      ./run_tests.sh unit     -> solo la fase 1
#      ./run_tests.sh coverage -> cobertura de los seis microservicios

if [ "${1:-}" = "coverage" ]; then
    shift
    exec python tests/measure_backend_coverage.py "$@"
fi

echo "Ejecutando la suite de pruebas de Pixel Money..."

# Activa la detención del script si cualquier comando falla
set -e

# Fase 1: caja blanca sobre balance_service (camino básico de debit_balance)
# --cov-branch mide cobertura de ramas además de sentencias
echo "== Fase 1: pruebas estructurales (unitarias) =="
pytest -v tests/unit --cov=balance_service --cov-branch --cov-report=term-missing --cov-report=html:htmlcov

if [ "$1" = "unit" ]; then
    echo "¡Pruebas unitarias completadas! Reporte HTML de cobertura en htmlcov/index.html"
    exit 0
fi

# Fase 2: requiere el sistema levantado (sudo docker compose up -d --build)
# -v (verbose): Muestra el nombre de cada prueba que se ejecuta (más útil que -q)
echo "== Fase 2: pruebas funcionales y de integración =="
pytest -v tests/ --ignore=tests/unit

echo "¡Todas las pruebas pasaron exitosamente!"
