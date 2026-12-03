"""
Script Watchdog que monitorea el estado de contenedores Docker clave
y intenta reiniciarlos automáticamente si no están saludables o corriendo.
Notifica los eventos (reinicio exitoso/fallido, error) a un webhook de n8n.
"""

import docker
import requests
import time
import os
import logging
from datetime import datetime # Importar datetime
from dotenv import load_dotenv

# Carga variables de .env si existen (útil para pruebas locales fuera de Docker)
load_dotenv()

# Configuración del logger
logging.basicConfig(level=logging.INFO, format='[%(asctime)s] [%(levelname)s] %(message)s')
logger = logging.getLogger("Watchdog")

# --- Configuración Leída del Entorno ---
# URL del webhook en n8n para recibir notificaciones de recuperación/fallo.
N8N_ALERT_WEBHOOK = os.getenv("N8N_ALERT_WEBHOOK", "http://n8n:5678/webhook/recovery")
# Intervalo entre chequeos, en segundos.
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", 60))
# Servicios de Compose a monitorear, incluidas todas sus réplicas.
COMPOSE_PROJECT = os.getenv("WATCHDOG_COMPOSE_PROJECT", "pixel-money-v2")
MONITORED_SERVICES = [
    "gateway_service",
    "auth_service",
    "balance_service",
    "ledger_service",
    "group_service", 
    "interbank_service", 
    "n8n" 
]

# --- Conexión Inicial a Docker ---
docker_client = None
try:
    # Intenta conectarse al daemon de Docker usando el socket montado.
    docker_client = docker.from_env()
    # Verifica la conexión pidiendo la versión del servidor Docker.
    docker_version = docker_client.version()
    logger.info(f"Conectado exitosamente al Docker Engine (API versión: {docker_version.get('ApiVersion', 'N/A')}).")
except Exception as e:
    logger.critical(f"FATAL: No se pudo conectar al daemon de Docker via socket. Error: {e}", exc_info=True)
    # Sin conexión a Docker, el watchdog no puede operar.
    exit(1)

def check_containers():
    """Comprueba y reinicia las réplicas no disponibles del proyecto Compose."""
    for service in MONITORED_SERVICES:
        try:
            containers = docker_client.containers.list(all=True, filters={"label": [
                f"com.docker.compose.project={COMPOSE_PROJECT}",
                f"com.docker.compose.service={service}",
                "com.docker.compose.oneoff=False",
            ]})
            if not containers:
                send_alert(service, "no_encontrado_por_watchdog", "El servicio no tiene contenedores.")
            for container in containers:
                check_container(container)
        except docker.errors.DockerException as exc:
            logger.exception("No se pudo listar el servicio %s", service)
            send_alert(service, "error_verificacion_watchdog", str(exc))


def check_container(container):
    try:
        container.reload()
        health = container.attrs.get("State", {}).get("Health", {}).get("Status", "N/A")
        if container.status == "running" and health != "unhealthy":
            return
        previous_status = f"Estado anterior: {container.status}. Salud anterior: {health}."
        container.restart(timeout=30)
        send_alert(container.name, "reiniciado_por_watchdog", previous_status)
    except docker.errors.DockerException as exc:
        logger.exception("No se pudo recuperar el contenedor %s", container.name)
        send_alert(container.name, "fallo_reinicio_watchdog", str(exc))


def send_alert(container_name: str, action: str, detail: str = "N/A"):
    """
    Envía una notificación (payload JSON) al webhook configurado en n8n.

    Args:
        container_name: Nombre del contenedor afectado.
        action: Acción realizada o estado detectado (ej. 'reiniciado', 'fallo_reinicio', 'no_encontrado').
        detail: Información adicional sobre el evento.
    """
    payload = {
        "container": container_name,
        "action": action,
        "detail": detail,
        "timestamp": datetime.now().isoformat() # Marca de tiempo del evento
    }
    try:
        response = requests.post(N8N_ALERT_WEBHOOK, json=payload, timeout=10) # Timeout de 10s
        response.raise_for_status() # Lanza error si n8n devuelve 4xx o 5xx
        logger.info(f"Notificación enviada a n8n para '{container_name}' (Acción: {action})")
    except requests.exceptions.Timeout:
        logger.error(f"Timeout al enviar notificación a n8n para '{container_name}'.")
    except requests.exceptions.RequestException as e:
        logger.error(f"Error al enviar notificación a n8n para '{container_name}': {e}", exc_info=True)

# --- Bucle Principal del Watchdog ---
if __name__ == "__main__":
    logger.info("--- [Watchdog Pixel Money] Iniciado ---")
    logger.info(f"Monitoreando servicios de {COMPOSE_PROJECT}: {', '.join(MONITORED_SERVICES)}")
    logger.info(f"Intervalo de chequeo: {CHECK_INTERVAL} segundos")
    logger.info(f"Notificando eventos a: {N8N_ALERT_WEBHOOK}")

    while True:
        try:
            check_containers()
            logger.info(f"Ciclo de verificación completado. Durmiendo por {CHECK_INTERVAL} segundos...")
            time.sleep(CHECK_INTERVAL)
        except KeyboardInterrupt:
            logger.info("Interrupción recibida. Deteniendo Watchdog...")
            break
        except Exception as loop_error:
            # Captura errores inesperados en el bucle principal para evitar que el watchdog muera.
            logger.error(f"Error inesperado en el bucle principal del Watchdog: {loop_error}", exc_info=True)
            # Espera antes de reintentar para no saturar en caso de errores persistentes.
            time.sleep(CHECK_INTERVAL)

    logger.info("--- [Watchdog Pixel Money] Detenido ---")