"""Minimal Python backend for exact screenshot recognition on Render.

    python render_server.py

Environment variables:
    HOST
        Bind address. Render supplies 0.0.0.0; default: 0.0.0.0
    PORT
        Bind port. Render supplies it automatically; default: 8765
    ALLOWED_ORIGINS
        Comma-separated origins allowed by CORS. Default: the GitHub Pages
        origin plus the usual localhost origins.
    PUBLIC_ORIGIN
        Optional self origin added to the allowlist.
    IMPORT_TIMEOUT_SECONDS
        Time limit for one screenshot recognition. Default: 300

Endpoints:
    GET  /api/health
    POST /api/import-screenshot  {"image": "data:image/png;base64,...", "element": "Light"}

The recognizer itself lives in import_relics_from_screenshot.py. It is started
in a subprocess so a failed/segfaulting OpenCV call cannot take down the HTTP
server. Render's filesystem is ephemeral, so the icon cache is rebuilt after a
restart; keep the service warm with the Worker cron in wrangler.toml.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MAX_BODY = 8 * 1024 * 1024
ELEMENTS = frozenset(("Light", "Dark", "Wind", "Water", "Fire"))

HOST = os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0"
try:
    PORT = int(os.environ.get("PORT", "8765"))
except ValueError:
    PORT = 8765
try:
    IMPORT_TIMEOUT_SECONDS = max(30, int(os.environ.get("IMPORT_TIMEOUT_SECONDS", "300")))
except ValueError:
    IMPORT_TIMEOUT_SECONDS = 300


def canonical_origin(value: str) -> str | None:
    """Returns a comparable http(s) origin, or None for anything else."""
    try:
        parsed = urllib.parse.urlsplit(value.strip())
        port = parsed.port
    except (ValueError, AttributeError):
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    suffix = f":{port}" if port and port != default_port else ""
    return f"{parsed.scheme.lower()}://{parsed.hostname.lower()}{suffix}"


DEFAULT_ORIGINS = ",".join(
    (
        "https://zamerel.github.io",
        "http://127.0.0.1:8765",
        "http://localhost:8765",
    )
)
ALLOWED_ORIGINS = {
    origin
    for origin in map(
        canonical_origin,
        [
            *os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(","),
            os.environ.get("PUBLIC_ORIGIN", ""),
        ],
    )
    if origin
}


def ensure_relic_data() -> None:
    """Regenerate the importer input if a deploy missed outputs/relics.json."""
    if (ROOT / "outputs" / "relics.json").is_file():
        return
    print("outputs/relics.json missing; generating it now", flush=True)
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scraper_relics.py"),
            "--level", "16",
            "--stars", "0",
            "--output", str(ROOT / "outputs"),
        ],
        cwd=ROOT,
        check=True,
    )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "RelicPythonRecognizer/1.0"

    def log_message(self, format: str, *args: object) -> None:
        try:
            print(f"{self.address_string()} - {format % args}", flush=True)
        except (BrokenPipeError, OSError):
            pass

    def _cors_headers(self) -> dict[str, str]:
        origin = self.headers.get("Origin", "").strip()
        if canonical_origin(origin) not in ALLOWED_ORIGINS:
            return {"Vary": "Origin"}
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type, X-Requested-With",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
        }

    def _send_json(
        self,
        status: HTTPStatus,
        payload: dict,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _reject_bad_origin(self) -> bool:
        origin = self.headers.get("Origin", "").strip()
        if origin and canonical_origin(origin) not in ALLOWED_ORIGINS:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Origin is not allowed"})
            return True
        return False

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": "relic-python",
                    "version": 2,
                    "relic_data": (ROOT / "outputs" / "relics.json").is_file(),
                },
            )
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path != "/api/import-screenshot":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})
            return
        if self._reject_bad_origin():
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return
        if length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Content-Length is required"})
            return
        if length > MAX_BODY:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Upload is too large"})
            return

        try:
            payload = json.loads(self.rfile.read(length))
            element = payload["element"]
            if element not in ELEMENTS:
                raise ValueError("Unsupported element")
            image_data = base64.b64decode(str(payload["image"]).split(",", 1)[-1])
            if not image_data:
                raise ValueError("Empty screenshot")

            with tempfile.TemporaryDirectory() as temporary:
                image_path = Path(temporary) / "screenshot.png"
                result_path = Path(temporary) / "result.json"
                image_path.write_bytes(image_data)
                completed = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "import_relics_from_screenshot.py"),
                        str(image_path),
                        "--element",
                        element,
                        "--output",
                        str(result_path),
                    ],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=IMPORT_TIMEOUT_SECONDS,
                )
                response = json.loads(result_path.read_text(encoding="utf-8"))
                response["message"] = completed.stdout.strip()
            self._send_json(HTTPStatus.OK, response)
        except subprocess.TimeoutExpired:
            self._send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "Screenshot import timed out"})
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or "").strip().splitlines()
            message = detail[-1] if detail else "Recognizer failed"
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": message})
        except Exception as error:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})


if __name__ == "__main__":
    ensure_relic_data()
    print(f"Relic Python backend listening on {HOST}:{PORT}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
