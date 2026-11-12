import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .config import load_config
from .service import TraderService
from .storage import Storage

LOGGER = logging.getLogger("trader.dashboard")


def make_handler(service: TraderService, static_dir: Path):
    class DashboardHandler(BaseHTTPRequestHandler):
        server_version = "TraderDashboard/1.0"

        def log_message(self, format_string: str, *args: object) -> None:
            LOGGER.info("%s - %s", self.client_address[0], format_string % args)

        def _send(self, status: int, content_type: str, content: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/state":
                payload = json.dumps(service.dashboard_state(), allow_nan=False).encode("utf-8")
                self._send(200, "application/json; charset=utf-8", payload)
                return

            assets = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/index.html": ("index.html", "text/html; charset=utf-8"),
                "/styles.css": ("styles.css", "text/css; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            }
            asset = assets.get(path)
            if asset is None:
                self._send(404, "text/plain; charset=utf-8", b"Not found")
                return
            content = (static_dir / asset[0]).read_bytes()
            self._send(200, asset[1], content)

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/api/control/pause":
                self._send(404, "application/json; charset=utf-8", b'{"error":"Not found"}')
                return
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).hostname not in {"127.0.0.1", "localhost"}:
                self._send(403, "application/json; charset=utf-8", b'{"error":"Invalid origin"}')
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 1024:
                    raise ValueError("Request body too large.")
                request = json.loads(self.rfile.read(length))
                paused = request["paused"]
                if not isinstance(paused, bool):
                    raise ValueError("paused must be a boolean.")
                service.set_paused(paused)
            except (ValueError, KeyError, json.JSONDecodeError) as error:
                payload = json.dumps({"error": str(error)}).encode("utf-8")
                self._send(400, "application/json; charset=utf-8", payload)
                return
            payload = json.dumps({"paused": service.storage.is_paused()}).encode("utf-8")
            self._send(200, "application/json; charset=utf-8", payload)

    return DashboardHandler


def main(root: Path) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config(root / "config" / "paper.yaml")
    storage = Storage(root / "state" / "trader.sqlite3", config.starting_quote_balance)
    service = TraderService(config, storage)
    service.start()

    handler = make_handler(service, root / "static")
    server = ThreadingHTTPServer(("127.0.0.1", config.dashboard_port), handler)
    server.daemon_threads = True
    LOGGER.info("Paper-only dashboard listening at http://127.0.0.1:%s", config.dashboard_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Stopping dashboard")
    finally:
        server.server_close()
        service.stop()
