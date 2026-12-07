# Documentación integral de Pixel Money

| Referencia | Valor |
| --- | --- |
| Repositorio | `yosriel/pds-repository` |
| Código documentado | `hotfix`, commit `289b1c1` |
| Rama predeterminada | `main`, con la versión del código documentado |
| Rama de desarrollo | `dev`, commit `b8b8681` |
| Proyecto Compose | `pixel-money-v2` |
| Fecha de revisión | 3 de diciembre de 2026 |
| Inventario al momento de la revisión | 6 servicios de API, 101 rutas declaradas, 8 tablas de MariaDB, 4 tablas de Cassandra y 103 archivos versionados |

## Índice

1. [Producto e historia](#producto-e-historia)
2. [Arquitectura](#arquitectura)
3. [Flujos de principio a fin](#flujos-de-principio-a-fin)
4. [API del Gateway](#api-del-gateway)
5. [Modelo de datos y estados](#modelo-de-datos-y-estados)
6. [Configuración y despliegue](#configuración-y-despliegue)
7. [Monitoreo y automatización](#monitoreo-y-automatización)
8. [Pruebas y evidencias](#pruebas-y-evidencias)
9. [Límites operativos](#límites-operativos)
10. [Apéndices de referencia](#apéndices-de-referencia)

## Producto e historia

Pixel Money es el backend de una billetera digital en soles peruanos. Una cuenta personal se denomina BDI y una cuenta grupal se denomina BDG. El sistema registra identidades, mantiene sesiones, consulta y mueve saldos, integra transferencias externas, administra juntas de ahorro y gestiona préstamos. El Ledger conserva los comprobantes y el historial de movimientos.

El código versionado en este repositorio corresponde al backend, sus simuladores, monitoreo, automatización y pruebas. Los clientes consumen el Gateway por HTTP. El código configura orígenes CORS para desarrollo local y clientes previamente desplegados en Railway y Vercel. Las pantallas y recursos del cliente pertenecen a proyectos externos a este checkout.

| Etapa | Evolución |
| --- | --- |
| Inicio, 22 de noviembre de 2025 | El historial Git comienza con la implementación inicial. Le siguen ajustes de bases de datos, despliegue, consulta por celular, CORS y lectura de resultados del Ledger. |
| Integración, noviembre de 2025 | Se incorporaron contratos para conectar con la API Central, notificaciones entrantes, transferencias salientes e identificación de la billetera que envía o recibe. |
| Versión 2 y pruebas de software | El registro pasó a exigir DNI y celular. Se adaptaron las pruebas al webhook Central, se agregaron casos de sesión única y se documentaron particiones, límites, estados, concurrencia y recuperación de servicios. |
| Correcciones de hotfix | Se añadieron reserva P2P atómica en Cassandra, compensación interbancaria, validación de RENIEC, autenticación de estadísticas, escalado de Balance, reglas de Prometheus y versiones fijadas. |
| Funcionalidad e integración final | Se añadieron cotización y confirmación de comisiones, asientos separados, pago parcial de préstamos, recuperación de contraseña por Gateway y sucesión del líder de la junta. |
| Cobertura global y publicación | Se instrumentaron los seis microservicios y se alcanzó el 100 % de líneas y ramas en su código Python. La copia de GitHub se publicó en orden `main`, `dev`, `hotfix`, con historial saneado y el paquete de conexión de Astra fuera de Git y de la imagen. |

[Historial completo](#historial-completo) · [Contexto de pruebas de software](CONTEXTO_PROYECTO.md) · [Avance académico](Avance_Pruebas_Pixel_Money.docx)

## Arquitectura

~~~mermaid
flowchart LR
    Cliente["Cliente HTTP"] --> Gateway["API Gateway"]
    Central["API Central"] -->|Webhook entrante| Gateway
    Gateway --> Auth["Auth"]
    Gateway --> Balance["Balance"]
    Gateway --> Group["Group"]
    Gateway --> Ledger["Ledger"]
    Auth --> Maria[("MariaDB")]
    Balance --> Maria
    Group --> Maria
    Ledger --> Cassandra[("Cassandra o Astra DB")]
    Auth --> RENIEC["RENIEC / Decolecta"]
    Balance --> RENIEC
    Auth -->|Registro de billetera| Central
    Gateway -->|Directorio externo| Central
    Ledger -->|Transferencia externa| Central
    Ledger --> Interbank["Interbank / Happy Money"]
    Ledger --> Balance
    Ledger --> Group
    Ledger --> Auth
    Group --> Balance
    Group --> Ledger
    Group --> Auth
    Balance -->|Préstamos| Ledger
    Auth -->|SMTP| Mail["MailHog"]
    Prometheus -->|Métricas| Gateway
    Prometheus -->|Alertas| Alertmanager
    Alertmanager -->|SMTP| Mail
    Grafana -->|Consultas| Prometheus
    Watchdog -->|Webhook de recuperación| N8N["n8n"]
    N8N -->|SMTP| Mail
~~~

| Componente | Responsabilidad | Persistencia o interfaz |
| --- | --- | --- |
| Gateway | Autenticación por solicitud, CORS, rutas públicas y privadas, proxy, directorio y protección del webhook | HTTP interno y métricas |
| Auth | Identidad, registro, login, sesión única, cambio y recuperación de contraseña, baja de usuario | Tabla `users`, RENIEC y SMTP |
| Balance | Saldos personales y grupales, bloqueos SQL, deuda, estadísticas del banco | Tablas `accounts`, `group_accounts` y `loans` |
| Ledger | Orquestación de movimientos, comprobantes, conciliación, idempotencia y analítica | Cassandra local o Astra DB |
| Group | Creación de juntas, integrantes e invitaciones, saldos internos, retiros, turnos y liderazgo | Tablas `groups`, `group_members`, `group_turns` y `withdrawal_requests` |
| Interbank | Reglas y respuesta del banco simulado Happy Money | HTTP con clave de servicio |
| Prometheus, Grafana y Alertmanager | Recolección de métricas, visualización y envío de alertas | Configuración YAML y volúmenes de Compose |
| Watchdog, n8n y MailHog | Recuperación de contenedores y avisos operativos o de recuperación de contraseña | API de Docker, webhooks y SMTP |

Los seis servicios HTTP usan FastAPI, Uvicorn y Pydantic. HTTPX realiza llamadas entre servicios. SQLAlchemy y PyMySQL acceden a MariaDB. El driver de Cassandra maneja sesiones, CQL, lotes y operaciones condicionales. Los contenedores de aplicación usan Python 3.11. El repositorio distribuye Cassandra como imagen de infraestructura.

## Flujos de principio a fin

### Registro, entrada, sesión y perfil

1. El cliente envía `dni`, `email`, `password` y `phone_number` a `POST /auth/register`. El modelo exige 8 caracteres para DNI, 8 como mínimo para contraseña y de 9 a 15 para celular.
2. Auth comprueba la unicidad de DNI, correo y celular y solicita el nombre a RENIEC mediante Decolecta. Interpreta el nombre completo o sus componentes cuando están presentes. El registro exige un resultado válido del proveedor. Una identidad rechazada se comunica mediante 422 y un proveedor no disponible mediante 503.
3. Auth guarda el usuario y el hash bcrypt. Llama a Balance para crear una BDI con saldo inicial cero. Si falla el alta financiera, intenta retirar el usuario creado.
4. Con la Central configurada, Auth solicita el registro de la billetera en `POST /register-wallet` con el identificador móvil, el ID interno, el nombre y el nombre de la aplicación. El resultado de esa llamada se registra por separado del resultado del alta local.
5. El cliente inicia sesión en `POST /auth/login` mediante formulario `application/x-www-form-urlencoded`. El campo `username` contiene el correo y `password` contiene la contraseña. La respuesta incluye `access_token`, `token_type`, `user_id`, `name` y `email`.
6. Auth almacena un nuevo `session_id` en cada login exitoso y firma un JWT HS256. El JWT contiene `sub`, `name`, `session_id` y `exp`. La duración predeterminada es de 1.440 minutos, configurable con `ACCESS_TOKEN_EXPIRE_MINUTES`.
7. Las rutas privadas esperan `Authorization: Bearer <token>`. El Gateway consulta a Auth en `GET /verify`. Auth comprueba firma, expiración, existencia del usuario e igualdad entre la sesión tokenizada y la sesión vigente. Un login nuevo deja la sesión anterior sin vigencia.
8. `GET /auth/me` devuelve `id`, `dni`, `name`, `email` y `phone_number`. Cuando corresponde, el Gateway incorpora el `X-User-ID` derivado de la sesión al reenviar peticiones internas.

### Cambio de contraseña, recuperación y cierre

- `POST /auth/change-password` requiere una sesión, la contraseña vigente en `current_password`, la nueva en `new_password` y su confirmación en `confirm_password`. La nueva debe tener al menos 8 caracteres. Auth valida la contraseña anterior y la coincidencia y persiste un nuevo hash.
- `POST /auth/request-password-reset` recibe `email`. El Gateway aplica una ventana de 60 segundos con un máximo de cinco solicitudes por IP. La sexta devuelve 429 y `Retry-After`. Auth devuelve el mismo mensaje para cualquier correo y agenda el envío si la cuenta existe.
- El correo contiene un enlace a `PASSWORD_RESET_URL` y un JWT de recuperación con tipo `password_reset`. La expiración predeterminada es 15 minutos. Auth tiene `POST /reset-password` para recibir `token`, `new_password` y `confirm_password`. Esta operación vive en Auth y el Gateway publica la solicitud inicial.
- `DELETE /auth/me` solicita primero el cierre financiero a Balance. Balance verifica deuda activa y saldo cero, protege la cuenta con bloqueo de fila y borra la cuenta y su historial de préstamos en una transacción SQL. Después Auth elimina al usuario. La siguiente consulta con su sesión devuelve 401. Los comprobantes históricos pertenecen al Ledger.

### Saldos, depósitos y directorio

- `GET /balance/me` devuelve el saldo personal, `version` y un objeto `loan` si existe deuda activa. Balance usa `NUMERIC(10,2)` en MariaDB y `Decimal` para sus cálculos monetarios.
- El alta, crédito, débito y consulta previa de fondos se implementan dentro de Balance. Los débitos y créditos usan bloqueo de fila. Los fondos insuficientes devuelven 400 y las cuentas inexistentes, 404.
- La Central envía depósitos a `POST /api/v1/central/deposit` con `X-Wallet-Token` o `X-API-Token`. El cuerpo contiene `internalWalletId`, `monto`, `centralTransactionId` y opcionalmente `fromAppName`, `fromUserName` y `description`.
- Ledger deriva una clave UUID5 a partir del identificador Central y busca un comprobante anterior. Para un depósito nuevo llama a Balance, acredita el saldo y escribe un movimiento `DEPOSIT`. Un éxito devuelve `success` y `localTransactionId`.
- El Ledger conserva también `POST /deposit` como operación de servicio con `Idempotency-Key`. El depósito por el Gateway usa el contrato de webhook Central.
- `GET /p2p/check/{phone_number}` consulta la cuenta local por celular. `GET /p2p/directory/{phone_number}` valida el número y combina opciones locales con `GET /wallets/{phone}` de la Central cuando está configurada. Devuelve `phone`, `name` y `options`.

### Transferencia P2P interna

1. El cliente envía `destination_phone_number` y `amount` a `POST /ledger/transfer/p2p`. Acompaña la solicitud con un UUID en `Idempotency-Key`. El Gateway deriva el remitente de la sesión.
2. Ledger reserva la clave en Cassandra mediante una escritura condicional antes de pedir un débito. Si encuentra un comprobante completado del mismo remitente, importe y destino, devuelve ese comprobante. Una clave pendiente o asociada a otra solicitud devuelve 409.
3. Ledger resuelve el destinatario por celular, rechaza autotransferencias y comprueba fondos. Balance debita al remitente con bloqueo de fila. Luego Ledger pide el crédito al destinatario.
4. Un rechazo confirmado del crédito inicia la devolución al remitente. Si el resultado de una mutación de saldo queda incierto, la reserva sigue vigente y el caso queda para conciliación.
5. El comprobante de salida tiene tipo `P2P_SENT`. El de entrada tiene tipo `P2P_RECEIVED`. Ambos se escriben en el historial general y en la proyección del usuario correspondiente.

### Transferencia al banco simulado Happy Money

`POST /ledger/transfer` recibe `to_bank`, `destination_phone_number`, `amount`, una descripción opcional y un UUID en `Idempotency-Key`. El banco soportado por este flujo es `HAPPY_MONEY`. Ledger registra una operación pendiente, debita la BDI y llama al simulador con `X-API-Key`. Interbank valida banco destino, monto máximo de 10.000 y reglas de cuentas simuladas. Cuando acepta, devuelve una referencia remota. Ledger actualiza el comprobante de tipo `TRANSFER` y su historial.

Si el simulador rechaza de forma confirmada, Ledger solicita el crédito compensatorio. Registra `COMPENSATED` cuando la devolución se confirma, `PENDING_COMPENSATION` cuando falta confirmarla y `PENDING_CONFIRMATION` cuando el desenlace externo es incierto. Las operaciones pendientes requieren conciliación.

### Cotización y transferencia por la Central

1. `POST /ledger/transfer-central/quote` recibe `amount` y `to_bank`. Devuelve `amount`, `fee`, `total_debit` y `currency` como contrato de cotización en PEN. El importe admite hasta dos decimales. La comisión es cero para Pixel Money y la tarifa externa es `CENTRAL_TRANSFER_FEE`, con valor predeterminado 0.00.
2. `POST /ledger/transfer-central` recibe banco, celular destino, importe, `confirmationPassword`, `description` opcional y `expected_fee` cuando corresponda. El Gateway solicita a Auth validar la contraseña y retira ese campo antes del reenvío.
3. Si `to_bank` coincide con `APP_NAME`, el Gateway deriva la petición al flujo P2P. Con otro destino, llama a `POST /transfers/outbound-central` en Ledger. El Gateway reintenta fallos de conexión hasta cinco intentos en ese reenvío.
4. Una comisión positiva exige UUID en `Idempotency-Key` y confirmación del importe cotizado en `expected_fee`. Un importe de comisión distinto al vigente devuelve 409 con la cotización actual. Un reintento de la misma operación completada devuelve el comprobante anterior.
5. Ledger obtiene el teléfono del remitente, debita importe más comisión y llama a `POST /sendTransfer` de la Central con el importe principal. El payload externo contiene `fromIdentifier`, `toIdentifier`, `toAppName`, `amount`, `externalTransactionId` y `description`. El Ledger envía las credenciales de integración desde su entorno y reenvía la autorización del cliente.
6. Un éxito genera `TRANSFER_SENT` y, cuando corresponde, un asiento `TRANSFER_FEE` separado. La respuesta contiene el importe, la comisión, el total, la moneda, el estado, el ID y el mensaje. El rechazo confirmado devuelve el débito completo. La incertidumbre de red o de confirmación pasa a conciliación según el estado registrado.

### Préstamos y estadísticas bancarias

- `POST /request-loan` recibe `dni` y `amount` con un máximo de S/ 500.00. Balance valida el DNI con RENIEC y permite un préstamo activo por usuario según la consulta del servicio. Aplica 5 % de interés y crea la deuda. Ledger desembolsa el principal mediante un crédito y graba `LOAN_DISBURSEMENT`. Si Ledger rechaza el desembolso, Balance intenta retirar el registro del préstamo.
- `POST /pay-loan` acepta un cuerpo opcional. Con `amount` positivo y hasta dos decimales, abona ese importe. Al omitirlo, liquida la deuda restante. Rechaza un abono que supera el saldo pendiente y consulta la fila del préstamo con bloqueo. Ledger debita la BDI y escribe `LOAN_PAYMENT`. Balance actualiza la deuda y cambia el estado a `paid` al llegar a cero.
- `GET /bank/stats` exige JWT en el Gateway. Balance devuelve `total_loans_issued`, `total_money_lent`, `total_bank_profit` y `currency`, calculados a partir de préstamos pagados. Las métricas Prometheus de balance aplican su propio criterio, con el conteo y el monto total de préstamos registrados y la ganancia de los pagados.

### Juntas, invitaciones, aportes, retiros y turnos

1. El usuario crea una junta en `POST /groups` con `name` de 3 a 100 caracteres. Group lo asigna como líder y miembro activo y solicita a Balance la creación de la BDG. Se devuelve el grupo y sus miembros.
2. El líder invita por `phone_number_to_invite`. Auth resuelve el usuario, Group impide la autoinvitación y los duplicados, y crea una membresía `pending`.
3. El invitado acepta o rechaza. Al aceptar, la membresía se vuelve `active` y se inscribe su turno. Al rechazar una invitación pendiente se elimina la membresía. Los grupos y sus integrantes pueden consultarse con `/groups/me` y `/groups/{group_id}`, y los nombres se enriquecen desde Auth.
4. Para aportar, `POST /ledger/contribute` recibe `group_id`, `amount` y `Idempotency-Key`. Ledger debita la BDI, acredita la BDG, aumenta el saldo interno del integrante y registra `CONTRIBUTION_SENT` y `CONTRIBUTION_RECEIVED`. El saldo interno es un atributo de la membresía, distinto del saldo total de la BDG.
5. Un integrante activo solicita retiro indicando `amount` y, opcionalmente, `reason`. La solicitud nace `pending`. El líder consulta las solicitudes y aprueba o rechaza. La aprobación invoca Ledger para debitar la BDG, acreditar la BDI, ajustar el saldo interno y escribir los movimientos asociados. El registro de solicitud termina `completed` o `rejected` según la decisión y el resultado gestionado.
6. El líder ejecuta un retiro directo mediante `/leader-withdrawal`. Ledger registra `GROUP_WITHDRAWAL` en el historial del grupo y un `DEPOSIT` en el del miembro que recibe el saldo. La operación directa lleva una referencia interna de solicitud igual a cero.
7. Un miembro puede salir y el líder puede expulsar a otro miembro. La deuda interna bloquea ambos caminos. El líder que quiere salir debe liquidar su saldo interno, resolver sus retiros pendientes y contar con otro miembro activo. El primer activo restante del orden de turnos toma el cargo en la misma transacción de salida.
8. `turn_order` contiene IDs activos. El orden corresponde a la aceptación y conserva el orden relativo tras una salida. Para membresías anteriores al registro de turnos, el líder figura primero y el resto de los miembros sin turno histórico se ordena por ID. Los integrantes pendientes quedan fuera de la lista activa.
9. El líder puede eliminar el grupo cuando el saldo de la BDG está liquidado y ningún miembro mantiene deuda interna. La lógica elimina el grupo y sus membresías. La cuenta grupal de Balance y su historial contable pertenecen a los servicios respectivos y se administran por separado.

### Historial, analítica y conciliación

- El historial personal consulta hasta 50 movimientos recientes por usuario. El historial grupal consulta hasta 100 movimientos por junta. La representación `Transaction` incluye ID, usuario, billeteras origen y destino, tipo, importe, moneda, estado, fechas y metadatos.
- La analítica calcula una serie de 31 fechas en UTC, desde 30 días atrás hasta hoy inclusive. Parte de cero dentro de la ventana y arrastra el último valor conocido a días sin movimientos. Suma y resta los tipos contabilizados por esa ruta. Para el saldo disponible vigente, se consulta Balance.
- Las compensaciones y estados de alerta existen en Ledger. Los casos marcados para conciliación se revisan con el ID de la operación, el saldo de Balance, los comprobantes y la respuesta del sistema externo. El criterio de conciliación depende del estado real de ambas partes.

## API del Gateway

Esta tabla reúne las 38 rutas declaradas. El código de éxito es el que devuelve el servicio de aplicación en un caso normal. Los proxies suelen propagar el código y cuerpo del servicio interno.

| Método y ruta | Acceso | Destino o efecto | Éxito |
| --- | --- | --- | --- |
| `GET /metrics` | Público | Métricas de Gateway | 200 |
| `GET /health` | Público | Salud de Gateway | 200 |
| `GET /p2p/directory/{phone_number}` | JWT | Directorio Auth y Central | 200 |
| `POST /auth/register` | Público | Auth `/register` | 201 |
| `POST /auth/login` | Público | Auth `/login` | 200 |
| `GET /auth/me` | JWT | Perfil en Auth `/users/{user_id}` | 200 |
| `POST /auth/change-password` | JWT | Auth `/users/{user_id}/change-password` | 200 |
| `POST /auth/request-password-reset` | Público con límite de solicitudes | Auth `/request-password-reset` | 200 |
| `GET /balance/me` | JWT | Balance `/balance/{user_id}` | 200 |
| `POST /request-loan` | JWT | Balance `/request-loan` | 200 |
| `POST /pay-loan` | JWT | Balance `/pay-loan` | 200 |
| `POST /ledger/transfer` | JWT | Ledger `/transfer` hacia Happy Money | 201 |
| `POST /ledger/contribute` | JWT | Ledger `/contribute` | 201 |
| `POST /ledger/transfer/p2p` | JWT | Ledger `/transfer/p2p` | 201 |
| `GET /ledger/transactions/me` | JWT | Ledger `/transactions/me` | 200 |
| `GET /ledger/transactions/group/{group_id}` | JWT | Ledger `/transactions/group/{group_id}` | 200 |
| `GET /ledger/analytics/daily_balance/me` | JWT | Ledger `/analytics/daily_balance/{user_id}` | 200 |
| `POST /groups` | JWT | Group `/groups` | 201 |
| `GET /groups/me` | JWT | Grupos de la cuenta en Group | 200 |
| `POST /groups/me/accept/{group_id}` | JWT | Aceptación de invitación en Group | 200 |
| `DELETE /groups/me/reject/{group_id}` | JWT | Rechazo de invitación en Group | 204 |
| `POST /groups/{group_id}/invite` | JWT, líder | Invitación por celular en Group | 201 |
| `GET /groups/{group_id}` | JWT, miembro | Detalle de grupo en Group | 200 |
| `GET /group_balance/{group_id}` | JWT | Balance `/group_balance/{group_id}` | 200 |
| `DELETE /groups/{group_id}/kick/{user_id_to_kick}` | JWT, líder | Expulsión de un miembro en Group | 204 |
| `DELETE /groups/me/leave/{group_id}` | JWT, miembro | Salida y eventual sucesión en Group | 204 |
| `DELETE /groups/{group_id}` | JWT, líder | Eliminación de la junta en Group | 204 |
| `POST /groups/{group_id}/request-withdrawal` | JWT, miembro activo | Solicitud de retiro en Group | 201 |
| `POST /groups/{group_id}/approve-withdrawal/{request_id}` | JWT, líder | Aprobación y ejecución del retiro | 200 |
| `POST /groups/{group_id}/reject-withdrawal/{request_id}` | JWT, líder | Rechazo de solicitud en Group | 200 |
| `GET /groups/{group_id}/withdrawal-requests` | JWT, líder | Listado de solicitudes | 200 |
| `POST /groups/{group_id}/leader-withdrawal` | JWT, líder | Retiro directo | 200 |
| `POST /api/v1/central/deposit` | Clave de webhook | Ledger `/transfers/inbound-central` | 200 |
| `POST /ledger/transfer-central/quote` | JWT | Ledger `/transfers/outbound-central/quote` | 200 |
| `POST /ledger/transfer-central` | JWT y contraseña | Transferencia Central o P2P según destino | 201 |
| `GET /bank/stats` | JWT | Estadísticas de préstamos en Balance | 200 |
| `GET /p2p/check/{phone_number}` | JWT | Auth `/users/by-phone/{phone_number}` | 200 |
| `DELETE /auth/me` | JWT | Cierre coordinado por Auth y Balance | 200 |

FastAPI genera `/docs`, `/openapi.json`, `/docs/oauth2-redirect` y `/redoc`. El Gateway permite sin JWT las tres primeras. El middleware da paso a `OPTIONS` para CORS. El código permite credenciales y todos los métodos y cabeceras para los orígenes configurados.

- `http://localhost`, `http://localhost:3000`, `http://localhost:3001` y `http://localhost:3002`.
- `http://127.0.0.1:3000` y `http://127.0.0.1:3001`.
- `https://fronbilletera-digital-production.up.railway.app` y `https://front-billetera-digital.vercel.app`.

Los errores de negocio se devuelven normalmente en `detail`. Son relevantes 400 por entradas rechazadas o fondos insuficientes, 401 por sesión, contraseña o credencial de webhook inválida, 403 por permisos de grupo, 404 por recursos ausentes, 409 por duplicados o conflictos, 422 por validación de esquema o identidad, 429 por límite de solicitudes y 503 por indisponibilidad. Los contratos de proxy se especifican en el código y en esta tabla, y OpenAPI describe los modelos de los servicios que los declaran de forma explícita.

[Código del Gateway](gateway_service/main.py)

## Modelo de datos y estados

### MariaDB

Los servicios relacionales usan SQLAlchemy. Crean las tablas de su dominio al arrancar con `Base.metadata.create_all`. El entorno Compose usa por defecto una base compartida para Auth, Balance y Group con propiedad de tablas por servicio.

| Tabla | Servicio | Campos | Claves y comportamiento |
| --- | --- | --- | --- |
| `users` | Auth | `id`, `dni`, `name`, `email`, `phone_number`, `hashed_password`, `session_id` | PK `id`. DNI, correo y celular únicos e indexados. Celular y sesión admiten nulo en el modelo. |
| `accounts` | Balance | `id`, `user_id`, `balance`, `version`, `currency` | PK `id`. Usuario único e indexado. Saldo decimal de dos posiciones y moneda PEN por defecto. |
| `group_accounts` | Balance | `group_id`, `balance`, `version` | PK `group_id`. Saldo decimal y versión declarada para control de versiones del ORM. |
| `loans` | Balance | `id`, `user_id`, `dni`, `principal_amount`, `outstanding_balance`, `interest_rate`, `status`, `created_at` | PK `id`. FK `user_id` a `accounts.user_id`. Estado activo o pagado. Tasa persistida como porcentaje. |
| `groups` | Group | `id`, `name`, `leader_user_id`, `created_at` | PK `id`. Nombre y líder indexados. Relaciones a miembros y turnos. |
| `group_members` | Group | `group_id`, `user_id`, `role`, `status`, `internal_balance` | PK compuesta `(group_id, user_id)`. FK a grupo. Saldo interno decimal. |
| `group_turns` | Group | `id`, `group_id`, `user_id` | PK `id`. Par grupo y usuario único. FK al grupo y a la membresía con eliminación en cascada. |
| `withdrawal_requests` | Group | `id`, `group_id`, `member_user_id`, `amount`, `reason`, `status`, `created_at` | PK `id`. FK a grupo. Importe decimal y motivo opcional. |

Los estados de membresía son `pending` y `active`, y los roles son `leader` y `member`. Los préstamos usan `active` y `paid`. El enum de solicitudes declara `pending`, `approved`, `rejected`, `completed`. En el flujo ordinario, una aprobación exitosa termina en `completed`.

[Modelos de Auth](auth_service/models.py) · [Modelos de Balance](balance_service/models.py) · [Modelos de Group](group_service/models.py)

### Cassandra y Astra

El keyspace predeterminado es `ledger`. En modo local, el código intenta crear el keyspace con factor de replicación 1 y configura el driver sobre los hosts locales. Con `ASTRA_DB_TOKEN` y un paquete existente, usa conexión cloud con el keyspace ya provisionado. El driver devuelve filas como diccionarios y los lectores de Ledger también admiten filas que proveen `_asdict()`.

| Tabla | Clave primaria | Uso |
| --- | --- | --- |
| `transactions` | `id` UUID | Comprobante por identificador. Índice secundario por `user_id` cuando el proveedor permite crearlo. |
| `idempotency_keys` | `key` UUID | Asocia una clave con `transaction_id`. Admite reserva condicional `IF NOT EXISTS` y liberación condicional en flujos que la utilizan. |
| `transactions_by_user` | Partición `user_id`, agrupación `created_at`, `id` | Historial personal con fecha descendente y ID ascendente. |
| `transactions_by_group` | Partición `group_id`, agrupación `created_at`, `id` | Historial de grupo con la misma convención de orden. |

Los comprobantes persistidos incluyen `id`, `user_id`, `group_id` opcional, `source_wallet_type`, `source_wallet_id`, `destination_wallet_type`, `destination_wallet_id`, `type`, `amount` como DECIMAL, `currency`, `status`, `metadata` como texto JSON, `created_at` y `updated_at`. Los lotes escriben el comprobante y sus proyecciones. La forma HTTP `Transaction` serializa el importe como número y conserva `metadata` como texto JSON cuando existe.

| Familia | Tipos de movimiento |
| --- | --- |
| Depósitos y transferencias | `DEPOSIT`, `TRANSFER`, `P2P_SENT`, `P2P_RECEIVED`, `TRANSFER_SENT`, `TRANSFER_FEE` |
| Juntas | `CONTRIBUTION_SENT`, `CONTRIBUTION_RECEIVED`, `GROUP_WITHDRAWAL` y un `DEPOSIT` en la billetera receptora |
| Préstamos | `LOAN_DISBURSEMENT`, `LOAN_PAYMENT` |

Los estados contables incluyen `PENDING`, `COMPLETED`, `COMPENSATED`, `PENDING_CONFIRMATION` y `PENDING_COMPENSATION`. Según el flujo, pueden registrarse `FAILED_FUNDS`, `FAILED_ACCOUNT` o `FAILED_BALANCE_SVC`. Una reserva en Cassandra y el saldo SQL pertenecen a servicios distintos. Las operaciones coordinadas usan compensación y conciliación para resolver fallos parciales.

[CQL del Ledger](ledger_service/cassandra_db.py) · [Operaciones contables](ledger_service/main.py)

## Configuración y despliegue

### Requisitos y versiones

- Docker Engine con Docker Compose v2.24 o superior. Los servicios y su red se definen en un solo archivo. Python 3.11 se usa tanto en las imágenes como en el entorno de pruebas.
- FastAPI 0.165.1, Uvicorn 0.55.0, Pydantic 2.14.4 y HTTPX 0.29.0. Los servicios relacionales usan SQLAlchemy 2.1.9 y PyMySQL 1.2.4.
- Ledger usa cassandra-driver 3.30.1. Auth usa PyJWT 2.15.1, passlib 1.9.6 y bcrypt 3.2.0. El cliente Prometheus está fijado en 0.26.0.
- Para verificación se usan Pytest 9.2.0, pytest-cov 7.1.0, Coverage.py 7.18.0 y Locust 2.48.0. Cada archivo `requirements.txt` declara versiones exactas. Las imágenes especificadas con `latest` se resuelven a la versión disponible al descargar.

[Versiones completas de dependencias](#versiones-completas-de-dependencias)

### Componentes, puertos y almacenamiento

La red bridge se llama `wallet_net`. Los servicios usan sus nombres de Compose para llamadas internas. El puerto publicado es el de la máquina anfitriona.

| Servicio | Imagen o fuente | Puerto interno | Puerto publicado | Dependencias de arranque declaradas |
| --- | --- | --- | --- | --- |
| `mariadb` | `mariadb:10.11` | 3306 | 3307 | Arranque directo |
| `cassandra1` | `cassandra:4.1` | 9042 | 9042 | Arranque directo |
| `auth_service` | `auth_service/Dockerfile` | 8000 | 8001 en 127.0.0.1 | MariaDB saludable |
| `balance_service` | `balance_service/Dockerfile` | 8000 | Red interna | MariaDB saludable |
| `ledger_service` | `ledger_service/Dockerfile` | 8000 | Red interna | Cassandra y Balance saludables |
| `group_service` | `group_service/Dockerfile` | 8000 | Red interna | MariaDB saludable |
| `interbank_service` | `interbank_service/Dockerfile` | 8000 | 8090 en 127.0.0.1 | Arranque directo |
| `gateway_service` | `gateway_service/Dockerfile` | 8080 | 8080 | Auth, Balance, Ledger, Group e Interbank saludables |
| `n8n` | `n8nio/n8n:latest` | 5678 | 5678 | MailHog |
| `mailhog` | `mailhog/mailhog` | SMTP 1025, UI 8025 | 1025 y 8025 | Arranque directo |
| `prometheus` | `prom/prometheus:latest` | 9090 | 9090 | Gateway |
| `grafana` | `grafana/grafana-oss:latest` | 3000 | 3000 | Prometheus |
| `alertmanager` | `prom/alertmanager:latest` | 9093 | 9093 | MailHog |
| `watchdog` | `monitoring/Dockerfile` | Proceso de fondo | Red interna y socket Docker | n8n y Gateway |

`mariadb_data`, `cassandra1_data`, `n8n_data` y `grafana_data` son volúmenes nombrados. Compose monta las reglas y la configuración de Prometheus, la configuración de Alertmanager y los archivos de flujo de n8n. El Watchdog monta el socket Docker indicado por `WATCHDOG_DOCKER_SOCKET`.

[Configuración de Compose](docker-compose.yml)

### Variables de entorno

Las claves privadas se suministran en configuración local o en un gestor de secretos. Los archivos `.env.example` documentan nombres y valores de demostración. Compose toma las variables principales de la raíz y admite archivos opcionales por servicio. Los valores declarados expresamente bajo `environment` tienen prioridad en el contenedor.

| Ámbito | Variables | Función |
| --- | --- | --- |
| MariaDB | `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASS`, `DB_ROOT_PASSWORD`, `DB_SSL` | Host, base, credenciales y TLS. El modo local de Compose configura `DB_SSL=false`. |
| Cassandra local | `CASSANDRA_HOST`, `CASSANDRA_HOSTS`, `CASSANDRA_PORT`, `CASSANDRA_KEYSPACE`, `CASSANDRA_USER`, `CASSANDRA_PASS` | Host único o lista separada por comas, puerto 9042 y keyspace `ledger` por defecto. Permite autenticación local si se declaran usuario y contraseña. |
| Memoria de Cassandra | `CASSANDRA_MAX_HEAP_SIZE`, `CASSANDRA_HEAP_NEWSIZE` | Compose usa 1G y 256M por defecto. |
| Astra DB | `ASTRA_DB_TOKEN`, `ASTRA_DB_SECURE_BUNDLE_PATH` | Activa la conexión establecida por el proveedor. El paquete se monta desde fuera del repositorio en modo de solo lectura. |
| Sesiones y correo | `JWT_SECRET_KEY`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `RESET_TOKEN_EXPIRE_MINUTES`, `PASSWORD_RESET_URL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Firma y caducidad de tokens y entrega de correo. El envío SMTP implementado usa conexión directa a MailHog, por defecto en el puerto 1025. `SMTP_USER` y `SMTP_PASSWORD` se leen en Auth. |
| RENIEC | `DECOLECTA_API_URL`, `DECOLECTA_TOKEN` | Validación de identidad de registro y préstamos. |
| Servicio interno | `AUTH_SERVICE_URL`, `BALANCE_SERVICE_URL`, `LEDGER_SERVICE_URL`, `GROUP_SERVICE_URL`, `INTERBANK_SERVICE_URL` | Descubrimiento de servicios. Gateway y Ledger comprueban sus variables críticas al iniciar. |
| Central | `CENTRAL_API_URL`, `CENTRAL_WALLET_TOKEN`, `CENTRAL_TRANSFER_FEE`, `APP_NAME` | Registro, directorio, depósitos y transferencias. El nombre predeterminado es `PIXEL MONEY`. Para el directorio del Gateway, `CENTRAL_API_URL` se suministra a ese servicio, por ejemplo en `gateway_service/.env`. |
| Happy Money simulado | `INTERBANK_API_KEY`, `EXPECTED_API_KEY` | Compose pasa el mismo valor a Ledger como emisor y a Interbank como receptor. |
| Watchdog | `N8N_ALERT_WEBHOOK`, `CHECK_INTERVAL`, `WATCHDOG_COMPOSE_PROJECT`, `WATCHDOG_DOCKER_SOCKET` | Destino de recuperación, cadencia de 60 s, filtro de proyecto y socket Docker. |
| Interfaces de observabilidad | `N8N_BASIC_AUTH_ACTIVE`, `N8N_BASIC_AUTH_USER`, `N8N_BASIC_AUTH_PASSWORD`, `N8N_HOST`, `WEBHOOK_URL`, `N8N_EMAIL_MODE`, `N8N_SMTP_HOST`, `N8N_SMTP_PORT`, `N8N_SMTP_SENDER`, `N8N_SMTP_SSL`, `GF_SECURITY_ADMIN_USER`, `GF_SECURITY_ADMIN_PASSWORD` | Parámetros que Compose entrega a n8n y Grafana. Los datos de administración se cambian según el entorno. |
| Pruebas | `PIXEL_MONEY_FIXTURES`, `GATEWAY_URL`, `DB_PORT_HOST`, `FIXTURE_BIND_HOST`, `POOL` | Activa escenarios simulados, fija las rutas locales de pruebas y permite reutilizar cuentas de carga. |

Algunos ejemplos de servicio conservan `PARTNER_API_KEY` como configuración histórica. El Gateway vigente protege el webhook con `CENTRAL_WALLET_TOKEN` y el simulador Happy Money con su clave de servicio propia.

[Ejemplo de entorno raíz](.env.example) · [Configuración de Auth](auth_service/utils.py) · [Configuración de Ledger](ledger_service/utils.py)

### Arranque desde una copia limpia

La rama predeterminada `main` contiene la versión aquí documentada.

~~~bash
git clone https://github.com/yosriel/pds-repository.git
cd pds-repository
cp .env.example .env
docker compose config --quiet
docker compose build
docker compose up -d --wait
curl --fail http://localhost:8080/health
docker compose ps
~~~

Configura los valores privados de `.env` antes de iniciar. Para probar el flujo real de identidad y la Central se requieren las credenciales correspondientes. Para pruebas locales reproducibles, usa la composición de proveedores simulados descrita más adelante.

`deploy.sh` comprueba Docker y Compose, construye con `--pull`, inicia los servicios, espera y lista estado y puertos. `teardown.sh` detiene y elimina los servicios con `docker compose down -v --remove-orphans`. Su operación incluye borrar los volúmenes del proyecto y buscar volúmenes con el nombre histórico `billetera-digital_*`. Se usa para retirar un entorno cuyos datos pueden descartarse. Para detener una instalación y conservar sus datos, ejecuta `docker compose down`.

Los chequeos de Auth, Balance, Gateway e Interbank indican disponibilidad HTTP. Group consulta MariaDB. Ledger consulta Cassandra y devuelve 503 cuando la sesión o el servidor no están disponibles. MariaDB y Cassandra tienen sus propios chequeos de salud en Compose.

| Interfaz local | Dirección |
| --- | --- |
| Swagger del Gateway | `http://localhost:8080/docs` |
| OpenAPI del Gateway | `http://localhost:8080/openapi.json` |
| Bandeja MailHog | `http://localhost:8025` |
| Flujos n8n | `http://localhost:5678` |
| Targets de Prometheus | `http://localhost:9090/targets` |
| Alertmanager | `http://localhost:9093` |
| Grafana | `http://localhost:3000` |

### Escalar, inspeccionar y operar

~~~bash
docker compose up -d --scale balance_service=3
docker compose ps balance_service
docker compose logs --tail=100 gateway_service ledger_service
~~~

Balance, Ledger y Group usan puertos internos de Compose. Balance y Ledger pueden resolver múltiples réplicas mediante DNS interno. Prometheus descubre sus registros A y Watchdog revisa cada contenedor del proyecto mediante etiquetas de Compose. Para Docker rootless, configura el socket del daemon en `WATCHDOG_DOCKER_SOCKET`.

Para instalar Astra en lugar de la conexión local del Ledger, suministra `ASTRA_DB_TOKEN` y monta el paquete indicado por `ASTRA_DB_SECURE_BUNDLE_PATH` como archivo de solo lectura. El paquete y las credenciales del proveedor se administran fuera de la imagen. El modo actual de Compose mantiene Cassandra local en su árbol de dependencias. Un entorno cloud puede ajustar esa topología en un archivo de Compose adicional.

[Scripts de ciclo de vida](deploy.sh) · [Limpieza de entorno](teardown.sh) · [Red y bases](docker-compose.yml)

## Monitoreo y automatización

### Observabilidad

- Los seis servicios exponen `/metrics` en formato Prometheus. Contabilizan solicitudes por método, endpoint y código, y registran latencia por endpoint. Group agrupa los segmentos de ID en las etiquetas de rutas de grupo.
- Balance publica `bank_profit_total`, `bank_loans_total` y `bank_lent_total`. Ledger publica contadores para depósitos, transferencias, aportes y métricas específicas de P2P y retiros. Group publica grupos creados e integrantes invitados.
- Prometheus consulta cada 15 s y evalúa reglas cada 15 s. Combina targets estáticos para Gateway, Auth, Group e Interbank con descubrimiento DNS para Balance y Ledger. Envía alertas a Alertmanager.
- Grafana se inicia en el puerto 3000 y puede usar Prometheus como origen de datos. El volumen `grafana_data` conserva su configuración.

| Alerta | Señal | Condición sostenida |
| --- | --- | --- |
| `ServicioCaido` | `up` | Valor cero durante 1 minuto |
| `TasaErrores5xxAlta` | `gateway_requests_total` | Proporción superior a 5 % en ventana de 2 minutos, sostenida 2 minutos |
| `LatenciaPeticionAltaP95` | `gateway_request_latency_seconds_bucket` | P95 superior a 1 segundo en ventana de 5 minutos, sostenido 5 minutos |
| `DepositosNoProcesados` | `ledger_deposits_total` | Incremento cero en ventana de 10 minutos, sostenido 10 minutos |

Alertmanager agrupa por `alertname` y `job`, espera 30 s para el primer envío, agrupa novedades en intervalos de 5 minutos y reenvía cada hora si sigue activa. Envía avisos de resolución. El receptor suministrado usa SMTP hacia MailHog.

### Watchdog, n8n y correo

Watchdog consulta las etiquetas del proyecto cada 60 s y supervisa Gateway, Auth, Balance, Ledger, Group, Interbank y n8n. Para cada servicio localiza sus contenedores. Si falta un contenedor, lo informa. Si se detecta fuera de ejecución o marcado `unhealthy`, intenta reiniciarlo con un timeout de 30 s y notifica el resultado. Envía a n8n `container`, `action`, `detail` y `timestamp`.

| Flujo | Disparador | Procesamiento |
| --- | --- | --- |
| `recovery_notifier.json` | Webhook `POST recovery` | Formatea el evento de Watchdog y envía un correo. |
| `alert_notifier.json` | Webhook `POST alert` | Lee los datos de alertas, formatea la notificación y envía un correo. |

Los archivos versionados se importan y publican en n8n con su credencial SMTP local. La configuración suministrada de Alertmanager dirige sus avisos por SMTP. El flujo de alertas de n8n puede recibir eventos si se configura la llamada a su webhook. MailHog expone la bandeja web en 8025 y sirve SMTP en 1025. Auth también usa SMTP para enviar enlaces de recuperación.

[Prometheus](monitoring/prometheus.yml) · [Alertas](monitoring/alert_rules.yml) · [Alertmanager](monitoring/alertmanager.yml) · [Watchdog](monitoring/watchdog.py) · [Flujos de n8n](n8n_workflows/)

## Pruebas y evidencias

### Pruebas unitarias e integración

En las unitarias se aíslan servicios con SQLite, dobles de Cassandra, simulación de respuestas HTTP, sesiones simuladas y pruebas ASGI. Las de integración pasan por Gateway y los servicios reales de la composición aislada, con MariaDB, Cassandra y MailHog, más un servidor de prueba para RENIEC y la Central. Los datos, registros de cuentas y webhooks son de prueba.

~~~bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r tests/requirements.txt
python -m pytest tests/unit

docker compose -p pixel-money-tests -f docker-compose.yml -f tests/fixtures/compose.yml up -d --build --wait
PIXEL_MONEY_FIXTURES=1 python -m pytest tests --ignore=tests/unit
docker compose -p pixel-money-tests -f docker-compose.yml -f tests/fixtures/compose.yml down
~~~

`run_tests.sh unit` ejecuta la suite unitaria y genera el informe de Balance. Sin argumento ejecuta también la suite de integración contra el Gateway local. `pytest.ini` controla los avisos de deprecación en la salida.

| Archivo | Casos de integración |
| --- | --- |
| `tests/test_auth.py` | Correo duplicado, login inválido, cambio de contraseña, correo de recuperación y cierre de cuenta con y sin saldo. |
| `tests/test_balance.py` | Saldo inicial de la BDI. |
| `tests/test_boundaries.py` | Límites de DNI, contraseña, celular, importes, saldo y préstamo. |
| `tests/test_concurrent_transfers.py` | Transferencias concurrentes y prevención de sobregiro. |
| `tests/test_groups.py` | Creación, invitación, aportes, permisos de retiro y salida del líder con redistribución. |
| `tests/test_ledger.py` | Depósitos, idempotencia de depósito, transferencia a Happy Money y fondos insuficientes. |
| `tests/test_loans.py` | Abono parcial, rechazo por falta de fondos o abono excesivo, liquidación y comprobantes. |
| `tests/test_p2p.py` | Consulta por celular, débito, crédito, comprobantes e idempotencia. |
| `tests/test_security.py` | Protección de rutas, integridad del JWT, hash bcrypt, sesión única, credenciales de integración y estadísticas con sesión. |
| `tests/test_transfer_central.py` | Cotización, confirmación de comisión, apuntes contables, reintento y compensación. |
| `tests/test_transitions.py` | Estados de membresía y retiro, autorización de líder y ejecución única. |

### Cobertura de los seis servicios Python

El medidor inicia un proceso Uvicorn instrumentado por servicio, ejecuta ambas suites, combina los registros con Coverage.py y aplica un umbral de 100 %. Los resultados se guardan en `htmlcov/index.html` y `htmlcov/metricas.json`. `tests/coverage-backend.ini` acota la medición a los seis microservicios del backend.

~~~bash
python -m pip install -r tests/requirements.txt \
  -r auth_service/requirements.txt -r balance_service/requirements.txt \
  -r gateway_service/requirements.txt -r group_service/requirements.txt \
  -r interbank_service/requirements.txt -r ledger_service/requirements.txt
docker compose --env-file .env.example -p pixel-coverage up -d --wait mariadb cassandra1 mailhog
./run_tests.sh coverage
docker compose --env-file .env.example -p pixel-coverage down
~~~

| Evidencia | Resultado verificado |
| --- | --- |
| Suite final con proveedores simulados | 318 aprobadas, con 269 unitarias y 49 de integración |
| Cobertura de líneas | 2.948 de 2.948, 100 % |
| Cobertura de ramas | 480 de 480, 100 % |
| Alcance de medición | 20 archivos Python de los seis servicios HTTP y 0 líneas excluidas |
| Concurrencia de Cassandra | Una de dos reservas concurrentes pudo reservar la misma clave |
| Escalado | Tres réplicas de Balance saludables y descubiertas por Prometheus |
| Reglas y configuración Prometheus | Validación con promtool de la configuración y de las cuatro reglas |
| Publicación de la copia GitHub | Compilación de la imagen Ledger y nueva ejecución de las 269 unitarias |
| Correspondencia de la copia | Los 20 archivos Python de servicio coinciden byte por byte con el código de la medición final. |

La medición final es de código ejecutado en pruebas. El alcance temporal, los proveedores simulados y la topología están definidos en los fixtures de la suite.

### Pruebas de rendimiento y artefactos

Locust reproduce un usuario de billetera con autenticación, consulta de saldo, historial, búsqueda de destinatario y transferencia P2P. El usuario virtual espera entre 1 y 3 segundos entre tareas. El escenario usa el Gateway local en el puerto 8080. `POOL=1` reutiliza cuentas creadas por `crear_pool.py` para separar el alta de usuarios de la carga de negocio.

| Escenario | Configuración versionada |
| --- | --- |
| Carga `carga` | 20 usuarios durante 300 s. Alta de hasta cinco usuarios por segundo. |
| Picos `picos` | Etapas hasta los segundos 60, 130 y 220 con 5, 100 y 5 usuarios respectivamente. |
| Estrés `estres` | Incrementos de 20 usuarios cada 30 s hasta 400. El reporte de quiebre registra un escalón con más de 5 % de errores o P95 superior a 2.000 ms. |
| Escalabilidad `escalabilidad` | 10, 25, 50 y 100 usuarios en etapas de 90 s. |
| Resistencia `resistencia` | 20 usuarios durante 1.800 s. |

~~~bash
./run_performance.sh carga
python tests/performance/crear_pool.py 400
POOL=1 ./run_performance.sh escalabilidad revision
~~~

El script escribe CSV con historial, HTML de resumen y archivos secundarios en `tests/performance/results/`. `analizar.py` procesa resultados y `graficos.py` construye visualizaciones a partir de ellos. El pool incluye datos de autenticación de prueba y su carpeta está excluida de Git. Los resultados históricos reportados el 25 de octubre de 2026 corresponden a la versión y el entorno de esa ejecución.

| Caso histórico | Resultado consignado |
| --- | --- |
| Carga | 20 usuarios, 5 min, 0 fallos y P95 de negocio de hasta 170 ms |
| Picos | Salto de 5 a 100 usuarios, 8,8 % de fallos y aproximadamente 33 s con respuestas 503 |
| Estrés | Quiebre en 140 usuarios y aproximadamente 56 solicitudes por segundo |
| Escalabilidad | De 10 a 100 usuarios sin fallos, de 4,9 a 47,9 solicitudes por segundo y P95 de 120 a 250 ms |
| Resistencia | 30 min, un fallo en 17.573 solicitudes, memoria estable |

El avance académico reúne problemas, objetivos, casos funcionales y no funcionales, evidencias, técnicas de ISTQB, ISO/IEC 25010, STLC y Scrum. El archivo histórico de contexto conserva cifras anteriores como 44 aprobadas de 45 y 16 de 34 rutas de negocio ejercitadas en esa etapa.

[Avance académico](Avance_Pruebas_Pixel_Money.docx) · [Contexto histórico y cifras](CONTEXTO_PROYECTO.md) · [Pruebas de rendimiento](tests/performance/)

## Límites operativos

- El Compose incorpora credenciales de demostración en componentes de observabilidad. Las instalaciones que se expongan a redes reales necesitan credenciales propias, protección del socket de Docker y límites de acceso a servicios internos y tableros.
- Las operaciones entre MariaDB, Cassandra y sistemas externos cruzan límites transaccionales. Los estados de conciliación y las compensaciones son parte del contrato operativo. Los casos con una respuesta externa incierta se revisan antes de tramitar un movimiento nuevo.
- Las rutas de saldo e historial grupal pasan por autenticación del Gateway. Las decisiones de membresía y liderazgo se implementan en las operaciones de Group. El uso compartido de saldos e historiales requiere revisar las políticas de autorización de la instalación.
- La configuración SMTP local, el supuesto de una sola sesión, las caducidades de tokens y el límite de recuperación se aplican según la configuración del proceso. La cuota por IP de recuperación vive en memoria del Gateway.
- Los chequeos HTTP tienen alcances distintos. Gateway, Auth, Balance e Interbank informan salud básica, y Group y Ledger consultan su persistencia. Usa los logs y métricas del servicio para distinguir indisponibilidad de aplicación y de datos.
- La analítica de Ledger y las métricas bancarias agregan conjuntos específicos de movimientos. El saldo disponible y la deuda vigente se verifican con Balance.
- El entorno de pruebas usa proveedores simulados y el simulador Happy Money modela reglas de aceptación. Las integraciones reales dependen de los contratos y credenciales entregados por cada proveedor.
- La bitácora histórica señala mensajes operativos que incluyen datos de solicitudes. La operación debe revisar redacción de logs, acceso a registros y configuración de secretos.
- El historial publicado se saneó para retirar el paquete de Astra y sustituir valores históricos detectados en ejemplos. La rotación de credenciales externas corresponde a los administradores de esos proveedores.

## Apéndices de referencia

Los siguientes catálogos se extraen de los archivos versionados del commit documentado. Las rutas apuntan a sus handlers, las dependencias conservan sus pines y el historial conserva los asuntos registrados por Git.

### Rutas de los servicios internos

Códigos de éxito declarados por cada operación directa. Los detalles de permisos y payloads de los proxies se encuentran en los flujos y en la tabla del Gateway.

#### auth_service

| Método y ruta | Código | Modelo de respuesta | Handler |
| --- | --- | --- | --- |
| `GET /metrics` | 200 | Respuesta directa | [metrics](auth_service/main.py#L104) |
| `GET /health` | 200 | Respuesta directa | [health_check](auth_service/main.py#L109) |
| `POST /register` | 201 | `schemas.UserResponse` | [register](auth_service/main.py#L117) |
| `POST /login` | 200 | `schemas.Token` | [login](auth_service/main.py#L201) |
| `GET /users/{user_id}` | 200 | `schemas.UserResponse` | [get_user_by_id](auth_service/main.py#L246) |
| `GET /verify` | 200 | `schemas.TokenPayload` | [verify](auth_service/main.py#L268) |
| `POST /users/{user_id}/change-password` | 200 | Respuesta directa | [change_user_password](auth_service/main.py#L307) |
| `POST /users/{user_id}/verify-password` | 200 | Respuesta directa | [verify_password_endpoint](auth_service/main.py#L340) |
| `DELETE /users/{user_id}` | 200 | Respuesta directa | [delete_user](auth_service/main.py#L367) |
| `GET /users/by-phone/{phone_number}` | 200 | `schemas.UserResponse` | [get_user_by_phone](auth_service/main.py#L408) |
| `POST /users/bulk` | 200 | `List[schemas.UserResponse]` | [get_users_bulk](auth_service/main.py#L422) |
| `POST /request-password-reset` | 200 | Respuesta directa | [request_password_reset](auth_service/main.py#L435) |
| `POST /reset-password` | 200 | Respuesta directa | [reset_password](auth_service/main.py#L456) |

#### balance_service

| Método y ruta | Código | Modelo de respuesta | Handler |
| --- | --- | --- | --- |
| `GET /metrics` | 200 | Respuesta directa | [metrics](balance_service/main.py#L121) |
| `GET /health` | 200 | Respuesta directa | [health_check](balance_service/main.py#L125) |
| `POST /accounts` | 201 | `schemas.AccountResponse` | [create_account](balance_service/main.py#L165) |
| `GET /balance/{user_id}` | 200 | `schemas.AccountResponse` | [get_balance](balance_service/main.py#L177) |
| `POST /balance/check` | 200 | Respuesta directa | [check_funds](balance_service/main.py#L200) |
| `POST /balance/credit` | 200 | `schemas.AccountResponse` | [credit_balance](balance_service/main.py#L210) |
| `POST /balance/debit` | 200 | `schemas.AccountResponse` | [debit_balance](balance_service/main.py#L226) |
| `GET /bank/stats` | 200 | Respuesta directa | [get_bank_stats](balance_service/main.py#L249) |
| `POST /group_accounts` | 201 | `schemas.GroupAccount` | [create_group_account](balance_service/main.py#L279) |
| `GET /group_balance/{group_id}` | 200 | `schemas.GroupAccount` | [get_group_balance](balance_service/main.py#L291) |
| `POST /group_balance/credit` | 200 | `schemas.GroupAccount` | [credit_group_balance](balance_service/main.py#L298) |
| `POST /group_balance/debit` | 200 | `schemas.GroupAccount` | [debit_group_balance](balance_service/main.py#L313) |
| `POST /request-loan` | 200 | `schemas.AccountResponse` | [request_loan](balance_service/main.py#L339) |
| `POST /pay-loan` | 200 | `schemas.LoanResponse` | [pay_loan](balance_service/main.py#L411) |
| `DELETE /accounts/{user_id}` | 200 | Respuesta directa | [delete_account_internal](balance_service/main.py#L467) |

#### ledger_service

| Método y ruta | Código | Modelo de respuesta | Handler |
| --- | --- | --- | --- |
| `POST /deposit` | 201 | `schemas.Transaction` | [deposit](ledger_service/main.py#L204) |
| `POST /transfer` | 201 | `schemas.Transaction` | [transfer](ledger_service/main.py#L283) |
| `POST /contribute` | 201 | `schemas.Transaction` | [contribute_to_group](ledger_service/main.py#L439) |
| `GET /transactions/me` | 200 | `List[schemas.Transaction]` | [get_my_transactions](ledger_service/main.py#L556) |
| `GET /transactions/group/{group_id}` | 200 | `List[schemas.Transaction]` | [get_group_transactions](ledger_service/main.py#L582) |
| `GET /analytics/daily_balance/{user_id}` | 200 | Respuesta directa | [get_daily_balance](ledger_service/main.py#L606) |
| `POST /transfer/p2p` | 201 | `schemas.Transaction` | [transfer_p2p](ledger_service/main.py#L663) |
| `POST /transfers/inbound-central` | 200 | Respuesta directa | [process_central_deposit](ledger_service/main.py#L809) |
| `POST /transfers/outbound-central/quote` | 200 | Respuesta directa | [quote_central_transfer](ledger_service/main.py#L946) |
| `POST /transfers/outbound-central` | 201 | Respuesta directa | [send_money_central](ledger_service/main.py#L952) |
| `POST /group-withdrawal` | 201 | `schemas.Transaction` | [execute_group_withdrawal](ledger_service/main.py#L1127) |
| `POST /loans/disbursement` | 201 | `schemas.Transaction` | [process_loan_disbursement](ledger_service/main.py#L1246) |
| `POST /loans/payment` | 201 | `schemas.Transaction` | [process_loan_payment](ledger_service/main.py#L1303) |
| `GET /health` | 200 | Respuesta directa | [health_check](ledger_service/main.py#L1366) |
| `GET /metrics` | 200 | Respuesta directa | [metrics](ledger_service/main.py#L1385) |

#### group_service

| Método y ruta | Código | Modelo de respuesta | Handler |
| --- | --- | --- | --- |
| `GET /metrics` | 200 | Respuesta directa | [metrics](group_service/main.py#L108) |
| `GET /health` | 200 | Respuesta directa | [health_check](group_service/main.py#L112) |
| `POST /groups` | 201 | `schemas.GroupResponse` | [create_group](group_service/main.py#L128) |
| `GET /groups/me` | 200 | `List[schemas.GroupResponse]` | [get_my_groups](group_service/main.py#L198) |
| `POST /groups/me/accept/{group_id}` | 200 | `schemas.GroupMemberResponse` | [accept_group_invitation](group_service/main.py#L256) |
| `DELETE /groups/me/reject/{group_id}` | 204 | Respuesta directa | [reject_group_invitation](group_service/main.py#L302) |
| `POST /groups/{group_id}/member_balance` | 200 | `schemas.GroupMemberResponse` | [update_member_internal_balance](group_service/main.py#L344) |
| `DELETE /groups/{group_id}/kick/{user_id_to_kick}` | 204 | Respuesta directa | [kick_member](group_service/main.py#L383) |
| `DELETE /groups/me/leave/{group_id}` | 204 | Respuesta directa | [leave_group](group_service/main.py#L434) |
| `DELETE /groups/{group_id}` | 204 | Respuesta directa | [delete_group](group_service/main.py#L485) |
| `POST /groups/{group_id}/invite` | 201 | `schemas.GroupMemberResponse` | [invite_member](group_service/main.py#L554) |
| `GET /groups/{group_id}` | 200 | `schemas.GroupResponse` | [get_group_details](group_service/main.py#L638) |
| `POST /groups/{group_id}/request-withdrawal` | 201 | `schemas.WithdrawalRequestResponse` | [create_withdrawal_request](group_service/main.py#L687) |
| `POST /groups/{group_id}/approve-withdrawal/{request_id}` | 200 | `schemas.WithdrawalRequestResponse` | [approve_withdrawal_request](group_service/main.py#L736) |
| `POST /groups/{group_id}/reject-withdrawal/{request_id}` | 200 | `schemas.WithdrawalRequestResponse` | [reject_withdrawal_request](group_service/main.py#L808) |
| `GET /groups/{group_id}/withdrawal-requests` | 200 | `List[schemas.WithdrawalRequestResponse]` | [get_withdrawal_requests](group_service/main.py#L852) |
| `POST /groups/{group_id}/leader-withdrawal` | 200 | Respuesta directa | [leader_execute_withdrawal](group_service/main.py#L882) |

#### interbank_service

| Método y ruta | Código | Modelo de respuesta | Handler |
| --- | --- | --- | --- |
| `POST /interbank/transfers` | 200 | Respuesta directa | [receive_interbank_transfer](interbank_service/main.py#L94) |
| `GET /health` | 200 | Respuesta directa | [health_check](interbank_service/main.py#L162) |
| `GET /metrics` | 200 | Respuesta directa | [metrics](interbank_service/main.py#L167) |

### Esquemas HTTP declarados

Los tipos reflejan las anotaciones de Pydantic. Las clases heredadas incorporan los campos de su clase base. Los filtros de negocio y los contratos de los proxies se detallan en las secciones anteriores.

#### auth_service

| Esquema | Campo | Tipo | Requisito o restricción |
| --- | --- | --- | --- |
| [UserCreate](auth_service/schemas.py#L8) | `dni` | `str` | Requerido, `min_length=8`, `max_length=8` |
| [UserCreate](auth_service/schemas.py#L8) | `email` | `EmailStr` | Requerido |
| [UserCreate](auth_service/schemas.py#L8) | `password` | `str` | Requerido, `min_length=8` |
| [UserCreate](auth_service/schemas.py#L8) | `phone_number` | `str` | Requerido, `min_length=9`, `max_length=15` |
| [UserResponse](auth_service/schemas.py#L17) | `id` | `int` | Requerido |
| [UserResponse](auth_service/schemas.py#L17) | `dni` | `str` | Requerido |
| [UserResponse](auth_service/schemas.py#L17) | `name` | `str` | Requerido |
| [UserResponse](auth_service/schemas.py#L17) | `email` | `EmailStr` | Requerido |
| [UserResponse](auth_service/schemas.py#L17) | `phone_number` | `str \| None` | Predeterminado `None` |
| [Token](auth_service/schemas.py#L31) | `access_token` | `str` | Requerido |
| [Token](auth_service/schemas.py#L31) | `token_type` | `str` | Predeterminado `'bearer'` |
| [Token](auth_service/schemas.py#L31) | `user_id` | `int` | Requerido |
| [Token](auth_service/schemas.py#L31) | `name` | `str` | Requerido |
| [Token](auth_service/schemas.py#L31) | `email` | `EmailStr` | Requerido |
| [TokenPayload](auth_service/schemas.py#L39) | `sub` | `Optional[str]` | Predeterminado `None` |
| [TokenPayload](auth_service/schemas.py#L39) | `exp` | `Optional[int]` | Predeterminado `None` |
| [TokenPayload](auth_service/schemas.py#L39) | `name` | `Optional[str]` | Predeterminado `None` |
| [TokenPayload](auth_service/schemas.py#L39) | `session_id` | `Optional[str]` | Predeterminado `None` |
| [UserBulkRequest](auth_service/schemas.py#L46) | `user_ids` | `List[int]` | Requerido |
| [PasswordChangeRequest](auth_service/schemas.py#L49) | `current_password` | `str` | Requerido |
| [PasswordChangeRequest](auth_service/schemas.py#L49) | `new_password` | `str` | Requerido, `min_length=8` |
| [PasswordChangeRequest](auth_service/schemas.py#L49) | `confirm_password` | `str` | Requerido |
| [PasswordCheck](auth_service/schemas.py#L55) | `password` | `str` | Requerido |
| [PasswordResetRequest](auth_service/schemas.py#L59) | `email` | `EmailStr` | Requerido |
| [PasswordResetConfirm](auth_service/schemas.py#L62) | `token` | `str` | Requerido |
| [PasswordResetConfirm](auth_service/schemas.py#L62) | `new_password` | `str` | Requerido |
| [PasswordResetConfirm](auth_service/schemas.py#L62) | `confirm_password` | `str` | Requerido |

#### balance_service

| Esquema | Campo | Tipo | Requisito o restricción |
| --- | --- | --- | --- |
| [AccountCreate](balance_service/schemas.py#L13) | `user_id` | `int` | Requerido |
| [BalanceUpdate](balance_service/schemas.py#L16) | `user_id` | `int` | Requerido |
| [BalanceUpdate](balance_service/schemas.py#L16) | `amount` | `float` | Requerido |
| [BalanceCheck](balance_service/schemas.py#L20) | `user_id` | `int` | Requerido |
| [BalanceCheck](balance_service/schemas.py#L20) | `amount` | `float` | Requerido |
| [DepositRequest](balance_service/schemas.py#L24) | `amount` | `float` | Requerido, `gt=0` |
| [DepositRequest](balance_service/schemas.py#L24) | `dni` | `Optional[str]` | Predeterminado `None` |
| [LoanResponse](balance_service/schemas.py#L30) | `id` | `int` | Requerido |
| [LoanResponse](balance_service/schemas.py#L30) | `outstanding_balance` | `Decimal` | Requerido |
| [LoanResponse](balance_service/schemas.py#L30) | `status` | `LoanStatus` | Requerido |
| [LoanResponse](balance_service/schemas.py#L30) | `created_at` | `datetime` | Requerido |
| [LoanPaymentRequest](balance_service/schemas.py#L40) | `amount` | `Decimal \| None` | Con valor predeterminado, `gt=0`, `max_digits=10`, `decimal_places=2` |
| [AccountResponse](balance_service/schemas.py#L44) | `user_id` | `int` | Requerido |
| [AccountResponse](balance_service/schemas.py#L44) | `balance` | `Decimal` | Requerido |
| [AccountResponse](balance_service/schemas.py#L44) | `version` | `int` | Requerido |
| [AccountResponse](balance_service/schemas.py#L44) | `loan` | `Optional[LoanResponse]` | Predeterminado `None` |
| [GroupAccountCreate](balance_service/schemas.py#L55) | `group_id` | `int` | Requerido |
| [GroupBalanceUpdate](balance_service/schemas.py#L58) | `group_id` | `int` | Requerido |
| [GroupBalanceUpdate](balance_service/schemas.py#L58) | `amount` | `float` | Requerido |
| [GroupAccount](balance_service/schemas.py#L62) | `group_id` | `int` | Requerido |
| [GroupAccount](balance_service/schemas.py#L62) | `balance` | `Decimal` | Requerido |
| [GroupAccount](balance_service/schemas.py#L62) | `version` | `int` | Requerido |

#### ledger_service

| Esquema | Campo | Tipo | Requisito o restricción |
| --- | --- | --- | --- |
| [DepositRequest](ledger_service/schemas.py#L10) | `user_id` | `int` | Requerido |
| [DepositRequest](ledger_service/schemas.py#L10) | `amount` | `float` | Requerido, `gt=0` |
| [TransferRequest](ledger_service/schemas.py#L16) | `user_id` | `int` | Requerido |
| [TransferRequest](ledger_service/schemas.py#L16) | `amount` | `float` | Requerido, `gt=0` |
| [TransferRequest](ledger_service/schemas.py#L16) | `to_bank` | `str` | Requerido |
| [TransferRequest](ledger_service/schemas.py#L16) | `destination_phone_number` | `str` | Requerido, `min_length=9`, `max_length=15` |
| [TransferRequest](ledger_service/schemas.py#L16) | `description` | `Optional[str]` | Predeterminado `None` |
| [CentralTransferRequest](ledger_service/schemas.py#L30) hereda `TransferRequest` | `amount` | `CentralAmount` | Requerido |
| [CentralTransferRequest](ledger_service/schemas.py#L30) hereda `TransferRequest` | `expected_fee` | `Decimal \| None` | Con valor predeterminado, `ge=0`, `max_digits=10`, `decimal_places=2` |
| [CentralTransferQuote](ledger_service/schemas.py#L35) | `amount` | `CentralAmount` | Requerido |
| [CentralTransferQuote](ledger_service/schemas.py#L35) | `to_bank` | `str` | Requerido, `min_length=1`, `max_length=100` |
| [ContributionRequest](ledger_service/schemas.py#L39) | `user_id` | `int` | Requerido |
| [ContributionRequest](ledger_service/schemas.py#L39) | `group_id` | `int` | Requerido |
| [ContributionRequest](ledger_service/schemas.py#L39) | `amount` | `float` | Requerido, `gt=0` |
| [P2PTransferRequest](ledger_service/schemas.py#L50) | `user_id` | `int` | Requerido |
| [P2PTransferRequest](ledger_service/schemas.py#L50) | `amount` | `float` | Requerido, `gt=0` |
| [P2PTransferRequest](ledger_service/schemas.py#L50) | `destination_phone_number` | `str` | Requerido, `min_length=9`, `max_length=15` |
| [Transaction](ledger_service/schemas.py#L57) | `id` | `UUID4` | Requerido |
| [Transaction](ledger_service/schemas.py#L57) | `user_id` | `int` | Requerido |
| [Transaction](ledger_service/schemas.py#L57) | `source_wallet_type` | `Optional[str]` | Predeterminado `None` |
| [Transaction](ledger_service/schemas.py#L57) | `source_wallet_id` | `Optional[str]` | Predeterminado `None` |
| [Transaction](ledger_service/schemas.py#L57) | `destination_wallet_type` | `Optional[str]` | Predeterminado `None` |
| [Transaction](ledger_service/schemas.py#L57) | `destination_wallet_id` | `Optional[str]` | Predeterminado `None` |
| [Transaction](ledger_service/schemas.py#L57) | `type` | `str` | Requerido |
| [Transaction](ledger_service/schemas.py#L57) | `amount` | `float` | Requerido |
| [Transaction](ledger_service/schemas.py#L57) | `currency` | `Optional[str]` | Predeterminado `None` |
| [Transaction](ledger_service/schemas.py#L57) | `status` | `str` | Requerido |
| [Transaction](ledger_service/schemas.py#L57) | `created_at` | `datetime` | Requerido |
| [Transaction](ledger_service/schemas.py#L57) | `updated_at` | `datetime` | Requerido |
| [Transaction](ledger_service/schemas.py#L57) | `metadata` | `Optional[str]` | Predeterminado `None` |
| [InboundTransferRequest](ledger_service/schemas.py#L82) | `destination_phone_number` | `str` | Requerido, `min_length=9`, `max_length=15` |
| [InboundTransferRequest](ledger_service/schemas.py#L82) | `amount` | `float` | Requerido, `gt=0` |
| [InboundTransferRequest](ledger_service/schemas.py#L82) | `external_transaction_id` | `str` | Requerido |
| [GroupWithdrawalRequest](ledger_service/schemas.py#L90) | `group_id` | `int` | Requerido |
| [GroupWithdrawalRequest](ledger_service/schemas.py#L90) | `member_user_id` | `int` | Requerido |
| [GroupWithdrawalRequest](ledger_service/schemas.py#L90) | `amount` | `float` | Requerido |
| [GroupWithdrawalRequest](ledger_service/schemas.py#L90) | `request_id` | `int` | Requerido |
| [LoanEventRequest](ledger_service/schemas.py#L99) | `user_id` | `int` | Requerido |
| [LoanEventRequest](ledger_service/schemas.py#L99) | `amount` | `float` | Requerido, `gt=0` |
| [LoanEventRequest](ledger_service/schemas.py#L99) | `loan_id` | `int` | Requerido |

#### group_service

| Esquema | Campo | Tipo | Requisito o restricción |
| --- | --- | --- | --- |
| [GroupCreate](group_service/schemas.py#L13) | `name` | `str` | Requerido, `min_length=3`, `max_length=100` |
| [GroupInviteRequest](group_service/schemas.py#L18) | `phone_number_to_invite` | `str` | Requerido |
| [GroupMemberResponse](group_service/schemas.py#L26) | `user_id` | `int` | Requerido |
| [GroupMemberResponse](group_service/schemas.py#L26) | `name` | `str` | Predeterminado `'Nombre no encontrado'` |
| [GroupMemberResponse](group_service/schemas.py#L26) | `role` | `GroupRole` | Requerido |
| [GroupMemberResponse](group_service/schemas.py#L26) | `group_id` | `int` | Requerido |
| [GroupMemberResponse](group_service/schemas.py#L26) | `status` | `GroupMemberStatus` | Requerido |
| [GroupMemberResponse](group_service/schemas.py#L26) | `internal_balance` | `Decimal` | Requerido |
| [GroupResponse](group_service/schemas.py#L42) | `id` | `int` | Requerido |
| [GroupResponse](group_service/schemas.py#L42) | `name` | `str` | Requerido |
| [GroupResponse](group_service/schemas.py#L42) | `leader_user_id` | `int` | Requerido |
| [GroupResponse](group_service/schemas.py#L42) | `created_at` | `datetime` | Requerido |
| [GroupResponse](group_service/schemas.py#L42) | `members` | `List[GroupMemberResponse]` | Predeterminado `[]` |
| [GroupResponse](group_service/schemas.py#L42) | `turn_order` | `list[int]` | Con valor predeterminado |
| [InternalBalanceUpdate](group_service/schemas.py#L53) | `user_id_to_update` | `int` | Requerido |
| [InternalBalanceUpdate](group_service/schemas.py#L53) | `amount` | `float` | Requerido |
| [WithdrawalRequestCreate](group_service/schemas.py#L59) | `amount` | `float` | Requerido, `gt=0` |
| [WithdrawalRequestCreate](group_service/schemas.py#L59) | `reason` | `Optional[str]` | Con valor predeterminado, `max_length=255` |
| [WithdrawalRequestResponse](group_service/schemas.py#L64) | `id` | `int` | Requerido |
| [WithdrawalRequestResponse](group_service/schemas.py#L64) | `group_id` | `int` | Requerido |
| [WithdrawalRequestResponse](group_service/schemas.py#L64) | `member_user_id` | `int` | Requerido |
| [WithdrawalRequestResponse](group_service/schemas.py#L64) | `amount` | `Decimal` | Requerido |
| [WithdrawalRequestResponse](group_service/schemas.py#L64) | `reason` | `Optional[str]` | Predeterminado `None` |
| [WithdrawalRequestResponse](group_service/schemas.py#L64) | `status` | `WithdrawalRequestStatus` | Requerido |
| [WithdrawalRequestResponse](group_service/schemas.py#L64) | `created_at` | `datetime` | Requerido |
| [LeaderWithdrawalRequest](group_service/schemas.py#L76) | `amount` | `float` | Requerido, `gt=0` |
| [LeaderWithdrawalRequest](group_service/schemas.py#L76) | `reason` | `Optional[str]` | Con valor predeterminado, `max_length=255` |

#### interbank_service

| Esquema | Campo | Tipo | Requisito o restricción |
| --- | --- | --- | --- |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `origin_bank` | `str` | Requerido |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `origin_account_id` | `Optional[str]` | Con valor predeterminado |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `destination_bank` | `str` | Requerido |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `destination_phone_number` | `str` | Requerido, `min_length=9`, `max_length=15` |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `amount` | `float` | Requerido, `gt=0` |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `currency` | `str` | Requerido |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `transaction_id` | `str` | Requerido |
| [InterbankTransferRequest](interbank_service/schemas.py#L6) | `description` | `Optional[str]` | Con valor predeterminado, `max_length=255` |

### Métricas declaradas en Python

| Servicio | Métrica | Instrumento | Fuente |
| --- | --- | --- | --- |
| `auth_service` | `auth_request_latency_seconds` | Histogram | [main.py](auth_service/main.py#L62) |
| `auth_service` | `auth_requests_total` | Counter | [main.py](auth_service/main.py#L57) |
| `balance_service` | `balance_request_latency_seconds` | Histogram | [main.py](balance_service/main.py#L48) |
| `balance_service` | `balance_requests_total` | Counter | [main.py](balance_service/main.py#L47) |
| `balance_service` | `bank_lent_total` | Gauge | [main.py](balance_service/main.py#L54) |
| `balance_service` | `bank_loans_total` | Gauge | [main.py](balance_service/main.py#L53) |
| `balance_service` | `bank_profit_total` | Gauge | [main.py](balance_service/main.py#L52) |
| `gateway_service` | `gateway_request_latency_seconds` | Histogram | [main.py](gateway_service/main.py#L102) |
| `gateway_service` | `gateway_requests_total` | Counter | [main.py](gateway_service/main.py#L97) |
| `group_service` | `group_groups_created_total` | Counter | [main.py](group_service/main.py#L43) |
| `group_service` | `group_members_invited_total` | Counter | [main.py](group_service/main.py#L44) |
| `group_service` | `group_request_latency_seconds` | Histogram | [main.py](group_service/main.py#L42) |
| `group_service` | `group_requests_total` | Counter | [main.py](group_service/main.py#L41) |
| `interbank_service` | `interbank_request_latency_seconds` | Histogram | [main.py](interbank_service/main.py#L42) |
| `interbank_service` | `interbank_requests_total` | Counter | [main.py](interbank_service/main.py#L37) |
| `ledger_service` | `ledger_contributions_total` | Counter | [main.py](ledger_service/main.py#L104) |
| `ledger_service` | `ledger_deposits_total` | Counter | [main.py](ledger_service/main.py#L96) |
| `ledger_service` | `ledger_p2p_transfers_total` | Counter | [main.py](ledger_service/main.py#L108) |
| `ledger_service` | `ledger_request_latency_seconds` | Histogram | [main.py](ledger_service/main.py#L90) |
| `ledger_service` | `ledger_requests_total` | Counter | [main.py](ledger_service/main.py#L85) |
| `ledger_service` | `ledger_transfers_total` | Counter | [main.py](ledger_service/main.py#L100) |
| `ledger_service` | `ledger_withdrawals_total` | Counter | [main.py](ledger_service/main.py#L113) |

### Versiones completas de dependencias

Cada paquete y versión se agrupa por los entornos que lo fijan. Los Dockerfiles instalan los pines de su directorio.

| Paquete | Versión exacta | Archivos de requisitos |
| --- | --- | --- |
| `annotated-doc` | `0.0.7` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `annotated-types` | `0.8.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `anyio` | `4.16.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `bcrypt` | `3.2.0` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `bidict` | `0.24.1` | [tests](tests/requirements.txt) |
| `blinker` | `1.9.0` | [tests](tests/requirements.txt) |
| `brotli` | `1.2.1` | [tests](tests/requirements.txt) |
| `cassandra-driver` | `3.30.1` | [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `certifi` | `2026.11.20` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [monitoring](monitoring/requirements.txt), [tests](tests/requirements.txt) |
| `cffi` | `2.1.1` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `charset-normalizer` | `3.5.3` | [monitoring](monitoring/requirements.txt), [tests](tests/requirements.txt) |
| `click` | `8.5.1` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `configargparse` | `1.10.2` | [tests](tests/requirements.txt) |
| `coverage` | `7.18.0` | [tests](tests/requirements.txt) |
| `deprecated` | `1.3.1` | [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `dnspython` | `2.9.2` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `docker` | `7.2.0` | [monitoring](monitoring/requirements.txt) |
| `email-validator` | `2.4.0` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `fastapi` | `0.165.1` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `flask` | `3.1.3` | [tests](tests/requirements.txt) |
| `flask-cors` | `6.0.5` | [tests](tests/requirements.txt) |
| `flask-login` | `0.6.3` | [tests](tests/requirements.txt) |
| `geomet` | `1.1.0` | [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `gevent` | `26.9.0` | [tests](tests/requirements.txt) |
| `geventhttpclient` | `2.6.2` | [tests](tests/requirements.txt) |
| `greenlet` | `3.5.6` | [tests](tests/requirements.txt) |
| `h11` | `0.16.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `httpcore` | `1.0.9` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `httptools` | `0.9.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt) |
| `httpx` | `0.29.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `idna` | `3.20` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [monitoring](monitoring/requirements.txt), [tests](tests/requirements.txt) |
| `iniconfig` | `2.3.1` | [tests](tests/requirements.txt) |
| `itsdangerous` | `2.2.0` | [tests](tests/requirements.txt) |
| `jinja2` | `3.1.6` | [tests](tests/requirements.txt) |
| `locust` | `2.48.0` | [tests](tests/requirements.txt) |
| `markupsafe` | `3.0.4` | [tests](tests/requirements.txt) |
| `msgpack` | `1.2.4` | [tests](tests/requirements.txt) |
| `opentelemetry-api` | `1.45.3` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `packaging` | `26.4` | [tests](tests/requirements.txt) |
| `passlib` | `1.9.6` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `pluggy` | `1.7.0` | [tests](tests/requirements.txt) |
| `prometheus-client` | `0.26.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `psutil` | `7.2.2` | [tests](tests/requirements.txt) |
| `pycparser` | `3.12` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `pydantic` | `2.14.4` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `pydantic-core` | `2.50.5` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `pygments` | `2.21.0` | [tests](tests/requirements.txt) |
| `pyjwt` | `2.15.1` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `pymysql` | `1.2.4` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [group_service](group_service/requirements.txt), [tests](tests/requirements.txt) |
| `pytest` | `9.2.0` | [tests](tests/requirements.txt) |
| `pytest-cov` | `7.1.0` | [tests](tests/requirements.txt) |
| `python-dotenv` | `1.2.4` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [monitoring](monitoring/requirements.txt), [tests](tests/requirements.txt) |
| `python-engineio` | `4.15.2` | [tests](tests/requirements.txt) |
| `python-multipart` | `0.0.34` | [auth_service](auth_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [tests](tests/requirements.txt) |
| `python-socketio` | `5.19.0` | [tests](tests/requirements.txt) |
| `pyyaml` | `6.0.4` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt) |
| `pyzmq` | `27.3.0` | [tests](tests/requirements.txt) |
| `requests` | `2.34.2` | [monitoring](monitoring/requirements.txt), [tests](tests/requirements.txt) |
| `simple-websocket` | `1.1.0` | [tests](tests/requirements.txt) |
| `six` | `1.17.0` | [auth_service](auth_service/requirements.txt), [tests](tests/requirements.txt) |
| `sqlalchemy` | `2.1.9` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [group_service](group_service/requirements.txt), [tests](tests/requirements.txt) |
| `starlette` | `1.10.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `typing-extensions` | `4.16.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `typing-inspection` | `0.4.5` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `urllib3` | `2.8.0` | [monitoring](monitoring/requirements.txt), [tests](tests/requirements.txt) |
| `uvicorn` | `0.55.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt) |
| `uvloop` | `0.23.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt) |
| `watchfiles` | `1.3.0` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt) |
| `websocket-client` | `1.9.2` | [tests](tests/requirements.txt) |
| `websockets` | `17.4` | [auth_service](auth_service/requirements.txt), [balance_service](balance_service/requirements.txt), [gateway_service](gateway_service/requirements.txt), [group_service](group_service/requirements.txt), [interbank_service](interbank_service/requirements.txt), [ledger_service](ledger_service/requirements.txt) |
| `werkzeug` | `3.1.9` | [tests](tests/requirements.txt) |
| `wrapt` | `2.5.2` | [ledger_service](ledger_service/requirements.txt), [tests](tests/requirements.txt) |
| `wsproto` | `1.3.2` | [tests](tests/requirements.txt) |
| `zope-event` | `6.2` | [tests](tests/requirements.txt) |
| `zope-interface` | `8.7` | [tests](tests/requirements.txt) |

### Inventario de archivos versionados

El commit documentado registra 103 archivos.

| Archivo | Función |
| --- | --- |
| [.env.example](.env.example) | Variables de entorno raíz con valores de demostración. |
| [.gitignore](.gitignore) | Excluye secretos locales, informes, cachés y datos generados. |
| [Avance_Pruebas_Pixel_Money.docx](Avance_Pruebas_Pixel_Money.docx) | Informe académico de avance y evidencias. |
| [CONTEXTO_PROYECTO.md](CONTEXTO_PROYECTO.md) | Bitácora histórica de pruebas, defectos y rendimiento. |
| [README.md](README.md) | Guía breve de instalación, operaciones y pruebas. |
| [auth_service/.env.example](auth_service/.env.example) | Ejemplo de variables del componente. |
| [auth_service/Dockerfile](auth_service/Dockerfile) | Construcción y comando de arranque de la imagen. |
| [auth_service/db.py](auth_service/db.py) | Conexión SQL, creación de sesiones y manejo de errores. |
| [auth_service/main.py](auth_service/main.py) | Aplicación FastAPI y rutas del servicio. |
| [auth_service/models.py](auth_service/models.py) | Tablas relacionales y relaciones SQLAlchemy. |
| [auth_service/requirements.txt](auth_service/requirements.txt) | Dependencias fijadas del componente. |
| [auth_service/schemas.py](auth_service/schemas.py) | Modelos de solicitud y respuesta Pydantic. |
| [auth_service/utils.py](auth_service/utils.py) | RENIEC, bcrypt, JWT, correo y registro en Central. |
| [balance_service/.env.example](balance_service/.env.example) | Ejemplo de variables del componente. |
| [balance_service/Dockerfile](balance_service/Dockerfile) | Construcción y comando de arranque de la imagen. |
| [balance_service/db.py](balance_service/db.py) | Conexión SQL, creación de sesiones y manejo de errores. |
| [balance_service/main.py](balance_service/main.py) | Aplicación FastAPI y rutas del servicio. |
| [balance_service/models.py](balance_service/models.py) | Tablas relacionales y relaciones SQLAlchemy. |
| [balance_service/requirements.txt](balance_service/requirements.txt) | Dependencias fijadas del componente. |
| [balance_service/schemas.py](balance_service/schemas.py) | Modelos de solicitud y respuesta Pydantic. |
| [deploy.sh](deploy.sh) | Construcción y arranque de la composición. |
| [docker-compose.yml](docker-compose.yml) | Topología, red, puertos, imágenes, chequeos y volúmenes. |
| [gateway_service/.env.example](gateway_service/.env.example) | Ejemplo de variables del componente. |
| [gateway_service/Dockerfile](gateway_service/Dockerfile) | Construcción y comando de arranque de la imagen. |
| [gateway_service/main.py](gateway_service/main.py) | Aplicación FastAPI y rutas del servicio. |
| [gateway_service/requirements.txt](gateway_service/requirements.txt) | Dependencias fijadas del componente. |
| [get-pip.py](get-pip.py) | Script versionado de instalación de pip. |
| [group_service/.env.example](group_service/.env.example) | Ejemplo de variables del componente. |
| [group_service/Dockerfile](group_service/Dockerfile) | Construcción y comando de arranque de la imagen. |
| [group_service/db.py](group_service/db.py) | Conexión SQL, creación de sesiones y manejo de errores. |
| [group_service/main.py](group_service/main.py) | Aplicación FastAPI y rutas del servicio. |
| [group_service/models.py](group_service/models.py) | Tablas relacionales y relaciones SQLAlchemy. |
| [group_service/requirements.txt](group_service/requirements.txt) | Dependencias fijadas del componente. |
| [group_service/schemas.py](group_service/schemas.py) | Modelos de solicitud y respuesta Pydantic. |
| [interbank_service/.env.example](interbank_service/.env.example) | Ejemplo de variables del componente. |
| [interbank_service/Dockerfile](interbank_service/Dockerfile) | Construcción y comando de arranque de la imagen. |
| [interbank_service/main.py](interbank_service/main.py) | Aplicación FastAPI y rutas del servicio. |
| [interbank_service/requirements.txt](interbank_service/requirements.txt) | Dependencias fijadas del componente. |
| [interbank_service/schemas.py](interbank_service/schemas.py) | Modelos de solicitud y respuesta Pydantic. |
| [ledger_service/.dockerignore](ledger_service/.dockerignore) | Excluye archivos de entorno y credenciales de la imagen Ledger. |
| [ledger_service/.env.example](ledger_service/.env.example) | Ejemplo de variables del componente. |
| [ledger_service/Dockerfile](ledger_service/Dockerfile) | Construcción y comando de arranque de la imagen. |
| [ledger_service/cassandra_db.py](ledger_service/cassandra_db.py) | Sesión Cassandra o Astra y creación del esquema CQL. |
| [ledger_service/main.py](ledger_service/main.py) | Aplicación FastAPI y rutas del servicio. |
| [ledger_service/requirements.txt](ledger_service/requirements.txt) | Dependencias fijadas del componente. |
| [ledger_service/schemas.py](ledger_service/schemas.py) | Modelos de solicitud y respuesta Pydantic. |
| [ledger_service/utils.py](ledger_service/utils.py) | Validación de variables requeridas por Ledger. |
| [monitoring/Dockerfile](monitoring/Dockerfile) | Construcción y comando de arranque de la imagen. |
| [monitoring/alert_rules.yml](monitoring/alert_rules.yml) | Cuatro alertas de disponibilidad, errores, latencia y depósitos. |
| [monitoring/alertmanager.yml](monitoring/alertmanager.yml) | Agrupamiento de alertas y receptor SMTP. |
| [monitoring/prometheus.yml](monitoring/prometheus.yml) | Configuración de scraping, DNS y Alertmanager. |
| [monitoring/requirements.txt](monitoring/requirements.txt) | Dependencias fijadas del componente. |
| [monitoring/watchdog.py](monitoring/watchdog.py) | Inspección y recuperación de réplicas por etiquetas Docker. |
| [n8n_workflows/alert_notifier.json](n8n_workflows/alert_notifier.json) | Flujo para recibir, formatear y enviar alertas. |
| [n8n_workflows/recovery_notifier.json](n8n_workflows/recovery_notifier.json) | Flujo para enviar avisos de recuperación. |
| [pytest.ini](pytest.ini) | Configuración de Pytest. |
| [run_performance.sh](run_performance.sh) | Ejecutor de escenarios Locust con informes. |
| [run_tests.sh](run_tests.sh) | Entrada a pruebas unitarias, integración y cobertura total. |
| [teardown.sh](teardown.sh) | Detención y eliminación de datos del entorno. |
| [tests/conftest.py](tests/conftest.py) | Fixtures de usuario, autenticación, depósito y simuladores. |
| [tests/coverage-backend.ini](tests/coverage-backend.ini) | Alcance de cobertura, ramas y consolidación. |
| [tests/fixtures/compose.yml](tests/fixtures/compose.yml) | Incorpora proveedores de identidad y Central simulados. |
| [tests/fixtures/providers.py](tests/fixtures/providers.py) | Servidor HTTP de RENIEC y Central de prueba. |
| [tests/measure_backend_coverage.py](tests/measure_backend_coverage.py) | Ejecuta servidores instrumentados y exige cobertura total. |
| [tests/performance/analizar.py](tests/performance/analizar.py) | Analiza estadísticas producidas por Locust. |
| [tests/performance/carga.py](tests/performance/carga.py) | Prueba de carga constante. |
| [tests/performance/common.py](tests/performance/common.py) | Usuario virtual, autenticación y operaciones ponderadas. |
| [tests/performance/crear_pool.py](tests/performance/crear_pool.py) | Crea cuentas de prueba y saldo inicial para reutilizar. |
| [tests/performance/escalabilidad.py](tests/performance/escalabilidad.py) | Prueba con escalones de carga crecientes. |
| [tests/performance/estres.py](tests/performance/estres.py) | Prueba de estrés y detección de quiebre. |
| [tests/performance/graficos.py](tests/performance/graficos.py) | Construye gráficos a partir de resultados de rendimiento. |
| [tests/performance/picos.py](tests/performance/picos.py) | Prueba de ascenso y caída rápida de usuarios. |
| [tests/performance/resistencia.py](tests/performance/resistencia.py) | Prueba de carga constante de 30 minutos. |
| [tests/requirements.txt](tests/requirements.txt) | Dependencias fijadas del componente. |
| [tests/test_auth.py](tests/test_auth.py) | Integración de registro, login, contraseña y cierre. |
| [tests/test_balance.py](tests/test_balance.py) | Estado inicial de la cuenta individual. |
| [tests/test_boundaries.py](tests/test_boundaries.py) | Entradas límite de identidad, movimientos y préstamo. |
| [tests/test_concurrent_transfers.py](tests/test_concurrent_transfers.py) | Verifica el saldo bajo transferencias concurrentes. |
| [tests/test_groups.py](tests/test_groups.py) | Integración de juntas, aportes, turnos y liderazgo. |
| [tests/test_ledger.py](tests/test_ledger.py) | Comprobantes, abono Central, reintentos y transferencia externa. |
| [tests/test_loans.py](tests/test_loans.py) | Desembolso, abono y liquidación de préstamo. |
| [tests/test_p2p.py](tests/test_p2p.py) | Flujo P2P de extremo a extremo. |
| [tests/test_security.py](tests/test_security.py) | Autenticación, permisos, sesión, hashes y credenciales de servicio. |
| [tests/test_transfer_central.py](tests/test_transfer_central.py) | Cotización, confirmación, comprobante y compensación Central. |
| [tests/test_transitions.py](tests/test_transitions.py) | Transiciones permitidas y rechazadas de juntas. |
| [tests/unit/balance_app.py](tests/unit/balance_app.py) | Cargador de Balance con SQLite en memoria. |
| [tests/unit/conftest.py](tests/unit/conftest.py) | Fixtures unitarias y dobles de servicios. |
| [tests/unit/service_apps.py](tests/unit/service_apps.py) | Cargador de apps con importaciones y métricas aisladas. |
| [tests/unit/test_auth_routes.py](tests/unit/test_auth_routes.py) | Ramas de credenciales, registros y fallos de Auth. |
| [tests/unit/test_balance_routes.py](tests/unit/test_balance_routes.py) | Cuentas, créditos, débitos, préstamos y cierre. |
| [tests/unit/test_central_quote.py](tests/unit/test_central_quote.py) | Comisión predeterminada en la cotización. |
| [tests/unit/test_debit_balance_paths.py](tests/unit/test_debit_balance_paths.py) | Caminos estructurales del débito. |
| [tests/unit/test_gateway_routes.py](tests/unit/test_gateway_routes.py) | Proxy, directorio, autenticación y reintentos. |
| [tests/unit/test_group_routes.py](tests/unit/test_group_routes.py) | Roles, invitaciones, turnos, retiros y errores SQL. |
| [tests/unit/test_interbank_routes.py](tests/unit/test_interbank_routes.py) | Reglas de validación del banco simulado. |
| [tests/unit/test_interbank_saga.py](tests/unit/test_interbank_saga.py) | Orden de débito, llamada externa y compensación. |
| [tests/unit/test_jwt_configuration.py](tests/unit/test_jwt_configuration.py) | Arranque con secreto JWT y estadísticas autenticadas. |
| [tests/unit/test_ledger_routes.py](tests/unit/test_ledger_routes.py) | Fallos, estados y comprobantes de operaciones de Ledger. |
| [tests/unit/test_ledger_state.py](tests/unit/test_ledger_state.py) | Conexiones, configuración y estado de Cassandra. |
| [tests/unit/test_p2p_idempotency.py](tests/unit/test_p2p_idempotency.py) | Reserva, reintento y conflictos P2P. |
| [tests/unit/test_reniec_registration.py](tests/unit/test_reniec_registration.py) | Registro condicionado al resultado de identidad. |
| [tests/unit/test_service_metrics.py](tests/unit/test_service_metrics.py) | Métricas ante fallos en el middleware. |
| [tests/unit/test_sql_sessions.py](tests/unit/test_sql_sessions.py) | Conexión, reintento, rollback y cierre de sesiones. |

### Historial completo

La rama `hotfix` contiene 92 commits alcanzables, incluidos los merges. Se muestran en orden de ascendencia, desde el primer commit hasta la publicación actual.

| Commit | Fecha de autor | Asunto registrado en Git |
| --- | --- | --- |
| `141cf8e` | 2025-11-22 | Initial commit |
| `a6f9311` | 2025-11-22 | Actualización para despliegues de base de datos adecuados |
| `04ecf54` | 2025-11-22 | Configuración para confirmar la confiabilidad de la base de datos |
| `8912c41` | 2025-11-22 | Correción para leer adecuadamente las url en las variables de entorno |
| `b8e2fbd` | 2025-11-22 | gaaaaa busqueda por telefono publica |
| `1afd19f` | 2025-11-22 | una coma |
| `17b1f8d` | 2025-11-22 | Se recibira el encabezado x-wallet-b2b-key |
| `28716f0` | 2025-11-22 | Permiso cors |
| `b7ed4a2` | 2025-11-22 | cors |
| `849a5c2` | 2025-11-22 | Cambio en get_transaction_by_id |
| `7db926f` | 2025-11-22 | Importe asyncio y cambio a get_transaction_by_id |
| `d1d04cc` | 2025-11-22 | Cors |
| `c6cbe55` | 2025-11-23 | Cambios del stress-test |
| `8a4db65` | 2025-11-23 | Configuración para despliegue |
| `5b9f8bd` | 2025-11-23 | Merge pull request #1 from CBElmer28/develop |
| `061348e` | 2025-11-23 | despliegue |
| `810d7bf` | 2025-11-23 | Cors para el front de pixelmoney |
| `761230b` | 2025-11-23 | fallo de escritura |
| `f21b681` | 2025-11-23 | get_transaction_by_id cambio para intentar arreglar el error |
| `3a25c17` | 2025-11-23 | correción de usos y errores con _asdict debido a como astra enviaba los datos |
| `58cca69` | 2025-11-23 | APIs para conectar al centralizado |
| `e75dc36` | 2025-11-23 | Fix de inbound de ledger_service correción en el schemas a v2 de auth |
| `f52696f` | 2025-11-23 | Cambios para deploy local |
| `0616e1c` | 2025-11-23 | Cambios en el schemas del ledgerservice, y tambien cambio en los metodos inbound y outbound para transferencia en el api centralizado |
| `87588a4` | 2025-11-23 | payload.get internalWalletId |
| `0e6a924` | 2025-11-23 | Cambio a la recepción del tipo de dato del json por parte del api centralizada |
| `62082aa` | 2025-11-24 | seguridad |
| `9cc833f` | 2025-11-24 | xd |
| `d0af642` | 2025-11-23 | Quitar campo que no sirve |
| `1b9066e` | 2025-11-23 | Se retiro el campo uuid al mandar el json a central (que hacia eso ahí) |
| `316d0c4` | 2025-11-23 | correción de cors |
| `31231b4` | 2025-11-24 | Recuperar externalTransactionId al enviar al api central |
| `dc7695d` | 2025-11-24 | Merge branch 'jorge' into jorge-main |
| `eaa1dc3` | 2025-11-24 | Merge pull request #3 from CBElmer28/jorge-main |
| `6813a1c` | 2025-11-24 | Merge branch 'jorge' of https://github.com/CBElmer28/billetera-digital into jorge |
| `6be6a89` | 2025-11-24 | Merge pull request #4 from CBElmer28/jorge |
| `affa861` | 2025-11-24 | Error en tempo_token linea 182 main de auth_service |
| `2e9abac` | 2025-11-24 | timeout aumentado |
| `a853af8` | 2025-11-24 | Menor timeout |
| `c33fb22` | 2025-11-24 | Comentarios innecesarios y log para metodo directory |
| `f06b4b5` | 2025-11-24 | typo fix |
| `7c424e7` | 2025-11-24 | espacio clean_phone |
| `a281118` | 2025-11-24 | import asyncio proxy retries |
| `faa62f8` | 2025-11-24 | Cuando eres un API inteligente |
| `65f5122` | 2025-11-24 | Sesión unica activa, cambio en los campos de models, campo añadido en el schemas, y cambios en los metodos verify y login en main.py |
| `889a87b` | 2025-11-24 | Comentarios innecesario y prueba de deploy |
| `1cbe0fe` | 2025-11-24 | Cambio en /transfer/p2p |
| `94778c1` | 2025-11-24 | Recuperar contraseña por gmail |
| `0111bba` | 2025-11-24 | ga |
| `bfde056` | 2026-10-24 | feat: se crea suit de pruebas y correcciones |
| `15c5e28` | 2026-10-24 | feat: correccion de pruebas |
| `b035a1a` | 2026-10-25 | feat: Pruebas de transicion de estados en juntas |
| `c5b14e8` | 2026-10-25 | feat: pruebas de seguridad s1-s9 del APFf1 |
| `36d59f1` | 2026-10-25 | feat: se agregan pruebas |
| `3acb433` | 2026-10-25 | feat: workflow n8n |
| `d0ba8ad` | 2026-12-03 | fix: use Gateway metrics in Prometheus alerts |
| `5f6e4a4` | 2026-12-03 | Merge branch 'hotfix-ins-16-prometheus' into hotfix |
| `3e8179e` | 2026-12-03 | fix: require RENIEC validation for account registration |
| `abd82c3` | 2026-12-03 | Merge branch 'hotfix-ins-04-reniec' into hotfix |
| `131e1ec` | 2026-12-03 | fix: require configured JWT secrets and authenticate bank stats |
| `3d859d2` | 2026-12-03 | Merge branch 'hotfix-ins-18-25-jwt' into hotfix |
| `d502c3f` | 2026-12-03 | fix: reserve P2P idempotency keys before balance mutations |
| `d5e4c6c` | 2026-12-03 | Merge branch 'hotfix-ins-24-idempotencia' into hotfix |
| `ae66851` | 2026-12-03 | fix: debit before interbank transfers and verify compensation |
| `b659b8c` | 2026-12-03 | Merge branch 'hotfix-ins-08-saga' into hotfix |
| `4edec9a` | 2026-12-03 | fix: support replicas and discover them for monitoring |
| `5c1680f` | 2026-12-03 | Merge branch 'hotfix-esc-01-escalado' into hotfix |
| `5e0e868` | 2026-12-03 | fix: pin and audit Python service dependencies |
| `32255ea` | 2026-12-03 | Merge branch 'hotfix-ins-07-dependencias' into hotfix |
| `c014d7b` | 2026-12-03 | test: verify Central transfer balances and ledger entries |
| `16b2653` | 2026-12-03 | Merge branch 'hotfix-pruebas-01-transferencia-central' into hotfix |
| `c2f5fbb` | 2026-12-03 | test: cover phone-based P2P and idempotent receipts |
| `14982ed` | 2026-12-03 | Merge branch 'hotfix-pruebas-02-p2p' into hotfix |
| `a6b8bbc` | 2026-12-03 | fix: expose and test credential management through the Gateway |
| `ceac5c6` | 2026-12-03 | Merge branch 'hotfix-pruebas-03-credenciales' into hotfix |
| `8f31dc8` | 2026-12-03 | fix: support and test partial and full loan payments |
| `b30ee27` | 2026-12-03 | Merge branch 'hotfix-pruebas-04-prestamos' into hotfix |
| `68fe7be` | 2026-12-03 | test: cover authorized savings group withdrawals |
| `7be2061` | 2026-12-03 | Merge branch 'hotfix-pruebas-05-juntas' into hotfix |
| `9894ec8` | 2026-12-03 | feat: transfer leadership and preserve savings group turn order |
| `1c6ffea` | 2026-12-03 | Merge branch 'hotfix-juntas-redistribucion' into hotfix |
| `97aa504` | 2026-12-03 | feat: quote and account for confirmed Central transfer fees |
| `a8d9155` | 2026-12-03 | Merge branch 'hotfix-central-comisiones' into hotfix |
| `c5b0285` | 2026-12-03 | test: enforce bank stats authentication in integration tests |
| `83950cc` | 2026-12-03 | Merge branch 'hotfix-verificacion-integracion' into hotfix |
| `3be44d4` | 2026-12-03 | test: cover backend lines and branches across all services |
| `ece3302` | 2026-12-03 | fix: require settled balances before closing accounts |
| `23eec21` | 2026-12-03 | test: verify wallet closures through the Gateway |
| `2162dee` | 2026-12-03 | Merge branch 'hotfix-cobertura-backend' into hotfix |
| `b8b8681` | 2026-12-03 | chore: keep Cassandra bundles out of source and images |
| `4543828` | 2026-12-03 | Merge branch 'dev' into hotfix |
| `289b1c1` | 2026-12-03 | docs: configure Astra with an external secure bundle |
