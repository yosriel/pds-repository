"""Mide las pruebas unitarias más las llamadas a los servidores de integración."""

from argparse import ArgumentParser
from os import environ
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]
SERVICE_PORTS = {
    "auth_service": 8001,
    "ledger_service": 8002,
    "balance_service": 8003,
    "group_service": 8004,
    "gateway_service": 8080,
    "interbank_service": 8090,
}


def integration_environment(config):
    return {
        **environ,
        **{key: value for key, value in dotenv_values(config).items() if value is not None},
        "PYTHON_DOTENV_DISABLED": "1",
        "NO_PROXY": "127.0.0.1,localhost",
        "DB_HOST": "127.0.0.1:3307",
        "DB_PORT_HOST": "3307",
        "DB_SSL": "false",
        "CASSANDRA_HOST": "127.0.0.1",
        "CASSANDRA_PORT": "9042",
        "ASTRA_DB_TOKEN": "",
        "AUTH_SERVICE_URL": "http://127.0.0.1:8001",
        "LEDGER_SERVICE_URL": "http://127.0.0.1:8002",
        "BALANCE_SERVICE_URL": "http://127.0.0.1:8003",
        "GROUP_SERVICE_URL": "http://127.0.0.1:8004",
        "GATEWAY_URL": "http://127.0.0.1:8080",
        "INTERBANK_SERVICE_URL": "http://127.0.0.1:8090",
        "DECOLECTA_TOKEN": "fixture-reniec-token",
        "DECOLECTA_API_URL": "http://127.0.0.1:8099/dni",
        "CENTRAL_API_URL": "http://127.0.0.1:8099",
        "CENTRAL_TRANSFER_FEE": "1.25",
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": "1025",
        "PIXEL_MONEY_FIXTURES": "1",
        "FIXTURE_BIND_HOST": "127.0.0.1",
        "COVERAGE_RCFILE": str(ROOT / "tests/coverage-backend.ini"),
    }


def wait_for_services(processes):
    deadline = monotonic() + 60
    for service, port in SERVICE_PORTS.items():
        while processes[service].poll() is None:
            try:
                with urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except (URLError, OSError):
                pass
            if monotonic() >= deadline:
                raise RuntimeError(f"{service} no respondió al chequeo de salud.")
            sleep(0.5)
        else:
            raise RuntimeError(f"{service} terminó durante el arranque.")


def integration_tests(work, environment):
    processes = {}
    try:
        commands = {
            "fixtures": (ROOT, [sys.executable, str(ROOT / "tests/fixtures/providers.py")], environment),
        }
        for service, port in SERVICE_PORTS.items():
            directory = ROOT / service
            commands[service] = (
                directory,
                [sys.executable, "-m", "coverage", "run", f"--source={directory}", "-m", "uvicorn",
                 "main:app", "--host", "127.0.0.1", "--port", str(port)],
                {**environment, "COVERAGE_FILE": str(work / f".coverage.{service}")},
            )
        for name, (directory, command, env) in commands.items():
            with (work / f"{name}.log").open("w", encoding="utf-8") as log:
                processes[name] = subprocess.Popen(
                    command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT,
                )
        wait_for_services(processes)
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests", "--ignore=tests/unit"],
            cwd=ROOT, env=environment, check=True,
        )
    finally:
        for process in processes.values():
            if process.poll() is None:
                process.terminate()
        for process in processes.values():
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def measure(config, output):
    environment = integration_environment(config)
    environment["EXPECTED_API_KEY"] = environment["INTERBANK_API_KEY"]
    output.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(prefix="pixel-coverage-") as temp:
        data = Path(temp)

        def coverage(*arguments, name=".coverage"):
            subprocess.run(
                [sys.executable, "-m", "coverage", *arguments], cwd=ROOT,
                env={**environment, "COVERAGE_FILE": str(data / name)}, check=True,
            )

        coverage("run", "-m", "pytest", "-q", "tests/unit", name=".coverage.unit")
        integration_tests(data, environment)
        required = [data / ".coverage.unit", *(data / f".coverage.{service}" for service in SERVICE_PORTS)]
        if any(not path.is_file() for path in required):
            raise RuntimeError("Faltan registros de cobertura de uno o más procesos.")
        coverage("combine", str(data))
        coverage("html", "-d", str(output))
        coverage("json", "-o", str(output / "metricas.json"))
        coverage("report", "--fail-under=100")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.example")
    parser.add_argument("--output", type=Path, default=ROOT / "htmlcov")
    args = parser.parse_args()
    measure(args.env_file.resolve(), args.output.resolve())
