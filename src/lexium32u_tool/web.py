"""Lokaler Webserver für die Browser-Oberfläche.

Nur an 127.0.0.1 gebunden. POST-Anfragen brauchen den Header
`X-Lexium: 1` und einen localhost-Host-Header, damit fremde Webseiten im
selben Browser den Antrieb nicht ansprechen können.
"""

from __future__ import annotations

import json
import signal
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import urlparse

from lexium32u_tool.connection import LexiumError
from lexium32u_tool.service import DriveService

_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def _list_ports() -> list[dict]:
    from lexium32u_tool.connection import is_lexium_port, is_system_port

    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    ports = []
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        if is_system_port(p):
            continue
        ports.append({
            "device": p.device,
            "label": " ".join(x for x in (p.manufacturer, p.product) if x) or p.description or p.device,
            "lexium": is_lexium_port(p),
        })
    return ports


def make_handler(service: DriveService):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Lexium32UTool"

        def log_message(self, fmt, *args):  # Konsole ruhig halten
            pass

        # --- Hilfen --------------------------------------------------------
        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, status: int = 200):
            self._send(status, json.dumps(data).encode(), "application/json; charset=utf-8")

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in _ALLOWED_HOSTS

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            return json.loads(self.rfile.read(length) or b"{}")

        # --- GET -----------------------------------------------------------
        def do_GET(self):
            if not self._host_ok():
                return self._json({"error": "Ungültiger Host"}, HTTPStatus.FORBIDDEN)
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                html = resources.files("lexium32u_tool").joinpath("static/index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8")
            if path == "/api/state":
                service.touch()                       # Lebenszeichen für den Bewegungswächter
                return self._json(service.state())
            if path == "/api/modes":
                return self._json(service.mode_info())
            if path == "/api/ports":
                return self._json(_list_ports())
            if path == "/api/params":
                return self._json(service.param_list())
            if path == "/api/device_info":
                try:
                    return self._json(service.device_info())
                except LexiumError as exc:
                    return self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if path == "/api/record.csv":
                body = service.recording_csv().encode("utf-8-sig")
                return self._send(200, body, "text/csv; charset=utf-8",
                                  {"Content-Disposition": 'attachment; filename="lexium_aufzeichnung.csv"'})
            self._json({"error": "Nicht gefunden"}, HTTPStatus.NOT_FOUND)

        # --- POST ----------------------------------------------------------
        def do_POST(self):
            if not self._host_ok() or self.headers.get("X-Lexium") != "1":
                return self._json({"error": "Anfrage abgelehnt"}, HTTPStatus.FORBIDDEN)
            path = urlparse(self.path).path
            try:
                data = self._body()
                if path == "/api/connect":
                    service.connect(data)
                elif path == "/api/disconnect":
                    service.disconnect()
                elif path == "/api/read":
                    return self._json({"name": data["name"], "value": service.read(data["name"])})
                elif path == "/api/write":
                    value = service.write(data["name"], float(data["value"]))
                    return self._json({"name": data["name"], "value": value})
                elif path == "/api/read_many":
                    return self._json(service.read_many(list(data["names"])))
                elif path == "/api/error_memory":
                    return self._json(service.error_memory())
                elif path == "/api/watch":
                    service.set_watch(list(data.get("names", [])))
                elif path == "/api/eeprom":
                    service.save_eeprom()
                elif path == "/api/jog":
                    service.jog(int(data.get("direction", 0)), bool(data.get("fast")))
                    return self._json({"ok": True})
                elif path == "/api/motion":
                    service.motion(str(data.get("mode", "")), dict(data))
                elif path == "/api/motion/stop":
                    service.stop_motion()
                elif path == "/api/control":
                    service.control(data.get("action", ""))
                elif path == "/api/exclusive":
                    service.set_exclusive(bool(data.get("on")))
                elif path == "/api/record/start":
                    service.start_recording()
                elif path == "/api/record/stop":
                    service.stop_recording()
                else:
                    return self._json({"error": "Nicht gefunden"}, HTTPStatus.NOT_FOUND)
            except LexiumError as exc:
                return self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except (KeyError, ValueError, json.JSONDecodeError) as exc:
                return self._json({"error": f"Ungültige Anfrage: {exc}"}, HTTPStatus.BAD_REQUEST)
            self._json(service.state())

    return Handler


def create_server(service: DriveService, port: int = 8032) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(service))
    server.daemon_threads = True
    return server


def serve(service: DriveService, port: int = 8032, open_browser: bool = True) -> None:
    server = create_server(service, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Lexium 32U Tool läuft auf {url}")
    print("Steuerung: " + ("FREIGEGEBEN" if service.control_enabled else "gesperrt"))
    print("Beenden mit Strg+C")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()

    def _stop(*_):                    # SIGTERM (z. B. von der Mac-App) wie Strg+C behandeln
        raise KeyboardInterrupt
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        service.disconnect()
        server.server_close()
