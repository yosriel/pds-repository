# Pixel Money

Backend de billetera con FastAPI, MariaDB, Cassandra y un Gateway HTTP.

## Requisitos y arranque

- Docker Engine y Compose v2.24 o superior. La composición usa MariaDB 10.11 y Cassandra 4.1.
- Python 3.11 para ejecutar Pytest en Linux. Cada servicio tiene sus dependencias fijadas en `requirements.txt`.

```bash
cp .env.example .env
docker compose config --quiet
docker compose build
docker compose up -d
curl --fail http://localhost:8080/health
```

Configura las credenciales en `.env` y genera una clave JWT aleatoria de al menos 32 bytes. El registro requiere una configuración válida de RENIEC. Para transferencias reales a la Central, configura también `CENTRAL_API_URL` y `CENTRAL_WALLET_TOKEN`. Compose toma las variables comunes del archivo raíz. Las opciones adicionales de cada servicio pueden ir en su propio `.env`.

Para usar Astra DB, monta el paquete de conexión desde fuera del repositorio en modo de solo lectura. Configura `ASTRA_DB_SECURE_BUNDLE_PATH` con la ruta dentro del contenedor y suministra `ASTRA_DB_TOKEN` mediante la configuración privada del servicio Ledger.

## Pruebas

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r tests/requirements.txt
python -m pytest tests/unit
python -m pytest tests --ignore=tests/unit
```

La segunda ejecución usa el Gateway local, MariaDB, Cassandra y el simulador interbancario. Para aislar las cuentas y simular RENIEC y la Central, usa una instancia de pruebas separada. Detén primero cualquier instancia que esté usando los mismos puertos.

```bash
docker compose -p pixel-money-tests -f docker-compose.yml -f tests/fixtures/compose.yml up -d --build
PIXEL_MONEY_FIXTURES=1 python -m pytest tests --ignore=tests/unit
docker compose -p pixel-money-tests -f docker-compose.yml -f tests/fixtures/compose.yml down
```

### Cobertura de todo el backend

En una instancia de pruebas con los puertos locales disponibles, instala las dependencias de los seis servicios y levanta solo las bases y MailHog. El medidor inicia los servicios con instrumentación, ejecuta ambas suites y exige el 100 % de líneas y ramas. Genera el desglose en `htmlcov/index.html` y `htmlcov/metricas.json`.

```bash
python -m pip install -r tests/requirements.txt \
  -r auth_service/requirements.txt -r balance_service/requirements.txt \
  -r gateway_service/requirements.txt -r group_service/requirements.txt \
  -r interbank_service/requirements.txt -r ledger_service/requirements.txt
docker compose --env-file .env.example -p pixel-coverage up -d --wait mariadb cassandra1 mailhog
./run_tests.sh coverage
docker compose --env-file .env.example -p pixel-coverage down
```

`POST /ledger/transfer-central/quote` recibe el monto y el banco de destino, y devuelve la comisión y el débito total en soles. La comisión es S/ 0.00 por defecto y las transferencias entre usuarios de Pixel Money son gratuitas. Cuando `CENTRAL_TRANSFER_FEE` configura una comisión externa, la solicitud debe incluir la comisión cotizada en `expected_fee` y un UUID en `Idempotency-Key`. El Ledger registra por separado el importe enviado y la comisión. Si la Central rechaza la operación, se devuelve el débito completo.

`POST /auth/change-password` requiere una sesión válida, la contraseña actual y una nueva contraseña de al menos ocho caracteres con su confirmación. `POST /auth/request-password-reset` recibe un correo, devuelve el mismo mensaje para cualquier dirección y limita las solicitudes por IP. En pruebas, MailHog recibe el enlace de recuperación en el puerto 8025.

`POST /request-loan` valida el DNI con RENIEC. `POST /pay-loan` admite un abono parcial con `{"amount":"40.50"}` y liquida el saldo pendiente si se omite el monto. La respuesta indica el saldo pendiente y el estado del préstamo.

`DELETE /auth/me` requiere que la billetera tenga saldo cero y ningún préstamo activo.

`POST /groups/{group_id}/leader-withdrawal` permite al líder retirar fondos de la junta. Las respuestas de grupo incluyen `turn_order` con los IDs de los miembros activos en orden de aceptación. Para grupos existentes, el líder y los demás miembros activos figuran primero, ordenados por ID cuando falta el historial de aceptación.

Cuando el líder usa `DELETE /groups/me/leave/{group_id}`, debe tener su saldo liquidado, no tener retiros pendientes y contar con al menos otro miembro activo. El primer miembro restante del turno asume el liderazgo en la misma transacción que retira al líder saliente de la lista. Los demás conservan su orden.

## Escalado y monitoreo

```bash
docker compose up -d --scale balance_service=3
docker compose ps balance_service
```

Balance, Ledger y Group se alcanzan por el Gateway o por su nombre de servicio en la red interna. Prometheus descubre las réplicas de Balance y Ledger. El watchdog las identifica por las etiquetas de Compose. Si Docker es rootless, apunta `WATCHDOG_DOCKER_SOCKET` a su socket.

Las transferencias P2P requieren una cabecera `Idempotency-Key` con un UUID. La misma solicitud completada devuelve el comprobante previo. Una clave en procesamiento o asociada a otra solicitud devuelve HTTP 409. Los débitos o compensaciones sin confirmación requieren conciliar los registros antes de volver a tramitar la transferencia.
