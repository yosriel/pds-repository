# Contexto del proyecto: Pruebas de Software – Pixel Money (APF2)

Archivo de traspaso entre sesiones de Claude. Actualizado: 25/10/2026 (pruebas de rendimiento con Locust).

## Equipo y curso
- Curso: Pruebas de Software (35371). Docente: Luis Jaimen Samame Palacios. Grupo 2.
- Parte 1 – Jesús Antonio Lluque Quispe (U22228711), usuario de esta sesión: pruebas estructurales, aplicación de ISTQB, ISO 25067 (25010), error-defecto-fallo, pruebas funcionales.
- Parte 2 – Camilo Diego Asencio Bravo (U22235303): pruebas no funcionales, características no funcionales en el proceso, característica de la funcionalidad, pruebas estructurales (tema repetido), pruebas de carga.
- Parte 3 – Elmer Diego Falla Samaniego (U22220027): rendimiento, estrés, técnicas estáticas, dinámicas y basadas en la experiencia.

## Documentos
- Documento final (Google Docs, se edita SIEMPRE aquí): https://docs.google.com/document/d/1Y11hlj6KCxzLp0XnjaOmw5GL2tIorYwZbPwcINhzAvI/edit?tab=t.0
  - Una sola pestaña (t.0). read_doc devuelve ~1,6 MB: guardar el resultado y procesarlo con docs_index.py (skill google-workspace).
  - Encabezados numerados a mano: 1.1–1.8, 1.6.x marco teórico, 1.7.x desarrollo, Anexo A.
  - 1.7.14 = seguimiento interno (tarjetas, gráficos, estado por tema, tabla de tareas T-01..T-15). Se quita o resume antes de entregar.
  - 1.7.15 Parte 1 (Jesús) – terminada, con Figuras 1–8 ya insertadas.
  - 1.7.16 Parte 2 (Camilo) y 1.7.17 Parte 3 (Diego) – tienen notas "Falta:" subrayadas y recuadros grises "[Insertar captura]".
  - 1.7.18 Validación y criterios de salida (tabla de validación APF1 vs v2, 4 criterios evaluados: 2 no cumplen).
  - 1.8 Conclusiones y recomendaciones (actualizadas). Anexo A: 15 evidencias del APF1 con recuadros para capturas.
  - 1.6.15 y 1.6.16 tienen "Aplicación…" con 8 tablas (roles, cerdos/gallinas, reuniones, artefactos, daily, tablón, squads, cuadrantes). Roles (PO Jesús, SM Camilo) y el "ayer" del daily de Camilo/Diego son propuestas a confirmar.
- Avance 1 (APF1, versión 1, 14/09/2026): /home/yumehara/Desktop/Pruebas de Software - APF1 - Grupo2.pdf
- Guía del curso: /home/yumehara/Desktop/Trabajo (1)_ELAUVN.pdf (estructura 1.1–1.8 + lista de temas).
- Ejemplo de formato: /home/yumehara/Downloads/Plan de Pruebas - Caso Practico Extenso UTP.pdf

## Reglas de redacción del documento (pedidas por Jesús)
- Tono de documento de presentación formal: directo al contenido. NO usar "la guía menciona", "este trabajo", "esta sección presenta", "este documento", "lo que sigue", "acordar con el docente".
- Cifras concretas, sin adjetivos vacíos. Figuras numeradas con pie centrado en cursiva 9 pt.
- Tablas con fila de encabezado gris (0.949). Gráficos con quickchart.io (azul #2a78d6 / naranja #eb6834; el rojo-verde no pasa la prueba de daltonismo).
- Formato pedido por el curso (aplicar al final): Arial 18 títulos, 16 subtítulos, 12 cuerpo, interlineado 1.5. Agregar índice.

## Repositorio (versión 2)
- Carpeta: /home/yumehara/Desktop/prueba/billetera-digital (rama main, remoto propio git@github.com:Yumecry/Pruebas-de-Software.git). Jesús hace commit y push manualmente: NO hacer commit ni push.
- Versión 1 (antigua): /home/yumehara/Desktop/Billetera-Digital.
- Levantar: copiar cada .env.example a .env; `sudo docker compose up -d --build` (proyecto `pixel-money-v2`, ya definido en docker-compose.yml); `source venv/bin/activate && ./run_tests.sh`.
- Claude no puede usar docker (pide sudo), pero sí llegar a localhost:8080 (Gateway), 8001 (auth), 8003 (balance), 8004 (group), 8090 (interbank), 3307 (MariaDB).
- .env locales: DB_SSL=false (auth, balance, group); SMTP_HOST=mailhog, SMTP_PORT=1025 (auth); DECOLECTA_TOKEN vacío en balance (el token real rechaza DNI aleatorios); CENTRAL_API_URL vacío recomendado.

## Suite de pruebas (45 pruebas, 25/10/2026: 44 aprobadas + 1 xfail)
- tests/unit/ (6): camino básico de debit_balance con SQLite en memoria; 100 % sentencias (15/15) y ramas (4/4). `./run_tests.sh unit`.
- test_auth (2), test_balance (1), test_ledger (4), test_groups (3), test_concurrent_transfers (1): suite heredada adaptada a v2 (registro con DNI/celular; depósitos por webhook /api/v1/central/deposit con helper central_deposit en conftest.py).
- test_boundaries.py (15): particiones y valores límite (DNI, contraseña, celular, montos, préstamo ≤ 500).
- test_transitions.py (5): estados de juntas (invitación pending→active, retiro pending→completed/rejected, 403/404).
- test_security.py (8 + S9 xfail): S1–S6 del APF1 + S7 sesión única + S8 webhook falso; S9 documenta INS-18.
- Historial: 1.ª ejecución 30/32; 2.ª 37/37 (tras INS-15); 3.ª 44/45 (con seguridad).
- Rendimiento (Locust 2.47, en venv): tests/performance/ (common.py, carga, picos, estres, escalabilidad, resistencia, crear_pool.py, analizar.py, graficos.py) + ./run_performance.sh <tipo> [sufijo]; con POOL=1 usa results/pool.json (400 cuentas). Resultados en tests/performance/results/ (en .gitignore: pool.json tiene tokens).
  - 25/10/2026: CAR-01 20 usuarios 5 min, 0 fallos, p95 negocio ≤ 170 ms; PIC-01 5→100 usuarios: 8,8 % fallos, ~33 s de 503; STR-01 quiebre en 140 usuarios (~56 req/s); ESC-01 10→100 usuarios sin fallos, 4,9→47,9 req/s, p95 120→250 ms; RES-01 30 min, 1 fallo en 17 573, memoria estable.
  - Documentado en el Doc: 1.7.16 Pruebas de carga (tabla de 7 pasos común + CAR-01, Fig. 9), 1.7.17 rendimiento (PIC-01 Fig. 10, ESC-01 Fig. 11, RES-01 Fig. 12) y estrés (STR-01 Fig. 13). Capturas CAR-01/02, REN-02 y STR-02 pendientes (reportes HTML de Locust).
- 16 de 34 rutas de negocio del Gateway tienen prueba (47 %).

## Defectos (23: 9 corregidos, 14 abiertos)
INS-01 registro sin DNI (corr.) · INS-02 /ledger/deposit inexistente (corr.) · INS-03 token del webhook en el log · INS-04 DNI 99999999 salta validación · INS-05 except sin tipo · INS-06 Decimal vs float / currency (corr.) · INS-07 dependencias sin versión · INS-08 /transfer envía al banco externo antes de debitar (alta) · INS-09 estado approved nunca usado · INS-10 SSL forzado a MariaDB local (corr., DB_SSL) · INS-11 30 reintentos de conexión no se ejecutan · INS-12 /health de balance no consulta la BD · INS-13 SMTP_PORT vacío (corr. en .env) · INS-14 volumen MariaDB compartido con v1 (corr., name: pixel-money-v2) · INS-15 idempotencia 500 en reintentos, dict_factory (crítica, corr. en ledger_service/main.py) · INS-16 alertas consultan http_requests_total que no existe · INS-17 get_api_key definido pero sin usar · INS-18 /bank/stats público · INS-19 /auth/register async con bcrypt y BD síncronos en un proceso uvicorn --reload: 20 registros simultáneos tardan 9,5 s (alta) · INS-20 pico 5→100 usuarios o 140 usuarios: ~30 s de 503 en todas las rutas protegidas, el Gateway valida cada token contra auth /verify (alta). · INS-21 n8n de la v2 sin flujos ni credencial SMTP: webhook 404, sin correo de recuperación (media, corr. manual en n8n: importar n8n_workflows/*.json, credencial SMTP host mailhog:1025, publicar) · INS-22 expresiones de n8n sin '=' y alert_notifier leía json.alerts (media, corr. en repo y en n8n) · INS-23 OpenAPI del Gateway sin cuerpos ni seguridad, Swagger 8080 inutilizable (baja); PF-01 se toma por terminal con un token de pool.json o en Swagger 8001 /users/by-phone.

## Pendiente
- Jesús: T-03 confirmar con el docente la norma (25067 o 25010) y ajustar 1.6.5 y 1.7.15; T-05 acordar con Camilo el tema repetido de pruebas estructurales; commit de tests/test_security.py y tests/requirements.txt si aún no lo hizo.
- NF-01 hecha (25/10/2026): reinicio en 28 s y correo del Watchdog en MailHog; capturas pegadas por Jesús.
- Camilo: NF-02 captura de test_security, tabla de criterios no funcionales, matriz de trazabilidad + PF-01 (/p2p/check), capturas CAR-01/02 (carga ya ejecutada).
- Diego: captura REN-01 y corregir INS-16, capturas REN-02 y STR-02 (picos, escalabilidad, resistencia y estrés ya ejecutados), análisis estático (flake8/bandit) STA-01 + lista de verificación, tabla de técnicas dinámicas DIN-01, sesión exploratoria + conjetura de errores EXP-01.
- Todos: capturas del Anexo A (copiar del Word del APF1, páginas indicadas en cada recuadro).
- Antes de entregar: si cambian los totales (45 pruebas, 44/45, 16/34, 23 defectos) actualizarlos en introducción, 1.7.9, 1.7.14, 1.7.15, tabla ISO, 1.7.18 y 1.8; quitar o resumir 1.7.14, 1.7.13 y los "Falta:"; aplicar formato Arial y el índice.
