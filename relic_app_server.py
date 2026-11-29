"""Runs the local relics app along with the screenshot importer.

    python relic_app_server.py [--port 8765]

Then open: http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "outputs"
COLLECTION_PATH = OUTPUT / "collection.json"
COLLECTION_LOCK = threading.Lock()
MAX_BODY = 8 * 1024 * 1024


def normalize_owned(raw: object) -> dict[str, int]:
    """Normalizes the owned relics map to {id: stars (0-6)}."""
    if isinstance(raw, dict) and "owned" in raw and isinstance(raw["owned"], dict):
        raw = raw["owned"]
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, int] = {}
    for key, value in raw.items():
        try:
            stars = max(0, min(6, int(value)))
        except (TypeError, ValueError):
            stars = 0
        normalized[str(key)] = stars
    return normalized


def read_collection() -> tuple[dict[str, int], bool, str | None]:
    with COLLECTION_LOCK:
        if not COLLECTION_PATH.exists():
            return {}, False, None
        data = json.loads(COLLECTION_PATH.read_text(encoding="utf-8"))
        return normalize_owned(data), True, data.get("updated_at")


def write_collection(raw: object) -> tuple[dict[str, int], str]:
    normalized = normalize_owned(raw)
    updated_at = datetime.now(timezone.utc).isoformat()
    payload = json.dumps(
        {"owned": normalized, "updated_at": updated_at},
        ensure_ascii=False,
        indent=2,
    )
    with COLLECTION_LOCK:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        temp_path = COLLECTION_PATH.with_suffix(".json.tmp")
        temp_path.write_text(payload, encoding="utf-8")
        temp_path.replace(COLLECTION_PATH)
    return normalized, updated_at


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=OUTPUT, **kwargs)

    def send_json(self, status: HTTPStatus, payload: dict) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/":
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/relics-app.html")
            self.end_headers()
            return
        if path == "/api/collection":
            try:
                owned, exists, updated_at = read_collection()
                self.send_json(
                    HTTPStatus.OK,
                    {
                        "owned": owned,
                        "exists": exists,
                        "updated_at": updated_at,
                        "file": COLLECTION_PATH.name,
                    },
                )
            except Exception as error:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
            return
        self.path = path
        super().do_GET()

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0:
                self.send_error(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required")
                return
            if length > MAX_BODY:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Upload is too large")
                return
            request = json.loads(self.rfile.read(length))
            if path == "/api/collection":
                saved, updated_at = write_collection(request)
                self.send_json(
                    HTTPStatus.OK,
                    {"owned": saved, "updated_at": updated_at, "file": COLLECTION_PATH.name},
                )
                return
            if path != "/api/import-screenshot":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            element = request["element"]
            image_data = base64.b64decode(request["image"].split(",", 1)[-1])
            with tempfile.TemporaryDirectory() as temporary:
                image_path = Path(temporary) / "screenshot.png"
                result_path = Path(temporary) / "result.json"
                image_path.write_bytes(image_data)
                completed = subprocess.run(
                    [sys.executable, str(ROOT / "import_relics_from_screenshot.py"), str(image_path), "--element", element, "--output", str(result_path)],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                response = json.loads(result_path.read_text(encoding="utf-8"))
                response["message"] = completed.stdout.strip()
            self.send_json(HTTPStatus.OK, response)
        except subprocess.TimeoutExpired:
            self.send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "Screenshot import timed out"})
        except Exception as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Runs the local relics app and screenshot importer.")
    parser.add_argument("--port", type=int, default=8765, help="local HTTP port")
    args = parser.parse_args()

    address = ("127.0.0.1", args.port)
    print(f"Relics app:      http://127.0.0.1:{args.port}/relics-app.html")
    print(f"Collection file: {COLLECTION_PATH}")
    ThreadingHTTPServer(address, Handler).serve_forever()
