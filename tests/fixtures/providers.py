from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from urllib.parse import parse_qs, urlsplit


class FixtureHandler(BaseHTTPRequestHandler):
    def reply(self, status, payload):
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/dni":
            dni = parse_qs(url.query)["numero"][0]
            self.reply(200, {"numero": dni, "full_name": f"Persona de Pruebas {dni}"})
        else:
            self.reply(404, {})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/sendTransfer" and payload["toAppName"] == "PAGO_RECHAZADO":
            self.reply(422, {"success": False})
        else:
            self.reply(200, {"success": True, "data": {}})


ThreadingHTTPServer((os.getenv("FIXTURE_BIND_HOST", "0.0.0.0"), 8099), FixtureHandler).serve_forever()
