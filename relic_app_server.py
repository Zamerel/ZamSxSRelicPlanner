"""Runs the relics app, the screenshot importer, and optional Discord accounts.

    python relic_app_server.py [--host HOST] [--port 8765]

Then open PUBLIC_ORIGIN (default: http://127.0.0.1:8765/relics-app.html).

Environment variables:
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_REDIRECT_URI
        Discord OAuth2 application settings. If any is empty, Discord login is
        disabled and /api/auth/login returns a 503 JSON error.
    PUBLIC_ORIGIN
        Public base URL used as the safe redirect-back target when `next` is
        absent or invalid. Default: http://127.0.0.1:8765
    ALLOWED_ORIGINS
        Comma-separated origins allowed by CORS and as OAuth redirect targets.
        Paths and relative URLs are always treated as same-origin. Default:
        PUBLIC_ORIGIN.
    COOKIE_SECURE
        Set to 1 for HTTPS deployments: auth cookies get Secure; SameSite=None.
        Otherwise cookies use SameSite=Lax.
    SESSION_TTL_SECONDS
        Lifetime of a login session. Default: 2592000 (30 days).
    RELIC_DB_PATH
        SQLite file holding users, sessions, and per-user collections.
        Default: data/relic-users.db (relative to this file).
    HOST
        Bind address, overridden by --host. Default: 127.0.0.1
    PORT
        HTTP port, overridden by --port. Default: 8765

For public deployment, serve this API over HTTPS, set PUBLIC_ORIGIN to the
backend URL, include the GitHub Pages origin in ALLOWED_ORIGINS, set
DISCORD_REDIRECT_URI to <PUBLIC_ORIGIN>/api/auth/callback, set COOKIE_SECURE=1,
and use --host 0.0.0.0 (or HOST=0.0.0.0). Guests keep using
outputs/collection.json. State-changing APIs require an allowed Origin and the
X-Requested-With header, so cross-site form posts cannot modify an account.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "outputs"
COLLECTION_PATH = OUTPUT / "collection.json"
COLLECTION_LOCK = threading.Lock()
MAX_BODY = 8 * 1024 * 1024

MAX_UNLOCKED = 17
DEFAULT_UNLOCKED = MAX_UNLOCKED  # Old clients have every series unlocked.

DEFAULT_PUBLIC_ORIGIN = "http://127.0.0.1:8765"
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
TOKEN_URL = "https://discord.com/api/oauth2/token"
USER_URL = "https://discord.com/api/users/@me"

STATE_COOKIE = "relic_oauth_state"
NEXT_COOKIE = "relic_oauth_next"
SESSION_COOKIE = "relic_session"
OAUTH_STATE_TTL_SECONDS = 600
HTTP_TIMEOUT_SECONDS = 15

DISCORD_CLIENT_ID = os.environ.get("DISCORD_CLIENT_ID", "").strip()
DISCORD_CLIENT_SECRET = os.environ.get("DISCORD_CLIENT_SECRET", "").strip()
DISCORD_REDIRECT_URI = os.environ.get("DISCORD_REDIRECT_URI", "").strip()
PUBLIC_ORIGIN = os.environ.get("PUBLIC_ORIGIN", DEFAULT_PUBLIC_ORIGIN).strip() or DEFAULT_PUBLIC_ORIGIN
ALLOWED_ORIGINS = os.environ.get("ALLOWED_ORIGINS", PUBLIC_ORIGIN)
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").strip() == "1"
try:
    SESSION_TTL_SECONDS = max(1, int(os.environ.get("SESSION_TTL_SECONDS", "2592000")))
except ValueError:
    SESSION_TTL_SECONDS = 2592000
RELIC_DB_PATH = os.environ.get("RELIC_DB_PATH", "data/relic-users.db")
HOST = os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1"
try:
    PORT = int(os.environ.get("PORT", "8765"))
except ValueError:
    PORT = 8765

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    discord_id TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    display_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    discord_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS collections (
    discord_id TEXT PRIMARY KEY,
    owned TEXT NOT NULL,
    unlocked INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
"""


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


CORS_ORIGINS = {
    origin
    for origin in map(canonical_origin, [*ALLOWED_ORIGINS.split(","), PUBLIC_ORIGIN])
    if origin
}
PUBLIC_ORIGIN = canonical_origin(PUBLIC_ORIGIN) or DEFAULT_PUBLIC_ORIGIN
CORS_ORIGINS.add(PUBLIC_ORIGIN)
REDIRECT_ORIGINS = set(CORS_ORIGINS)


def auth_configured() -> bool:
    return bool(DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI)


def validate_next(raw: str | None) -> str:
    """Returns a same-origin relative path or an allowlisted absolute URL."""
    candidate = (raw or "").strip()
    if candidate:
        safe_chars = all(ord(char) >= 0x20 and ord(char) != 0x7F for char in candidate)
        if safe_chars:
            parsed = urllib.parse.urlsplit(candidate)
            relative = (
                candidate.startswith("/")
                and not candidate.startswith("//")
                and "\\" not in candidate
                and not parsed.scheme
                and not parsed.netloc
            )
            if relative or canonical_origin(candidate) in REDIRECT_ORIGINS:
                return candidate
    return PUBLIC_ORIGIN


def make_cookie(name: str, value: str, max_age: int, *, clear: bool = False) -> str:
    """Builds one HttpOnly Set-Cookie value (quote()d values are cookie-safe)."""
    cookie = SimpleCookie()
    cookie[name] = "" if clear else value
    cookie[name]["path"] = "/"
    cookie[name]["max-age"] = "0" if clear else str(max_age)
    cookie[name]["httponly"] = True
    if COOKIE_SECURE:
        cookie[name]["secure"] = True
        cookie[name]["samesite"] = "None"
    else:
        cookie[name]["samesite"] = "Lax"
    return cookie[name].OutputString()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def expires_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def parse_timestamp(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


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


def normalize_unlocked(raw: object) -> int:
    """Clamps the number of unlocked series; missing/invalid means all 17."""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_UNLOCKED
    return max(0, min(MAX_UNLOCKED, value))


def read_collection() -> tuple[dict[str, int], bool, str | None, int]:
    with COLLECTION_LOCK:
        if not COLLECTION_PATH.exists():
            return {}, False, None, DEFAULT_UNLOCKED
        data = json.loads(COLLECTION_PATH.read_text(encoding="utf-8"))
        unlocked = normalize_unlocked(data["unlocked"]) if "unlocked" in data else DEFAULT_UNLOCKED
        return normalize_owned(data), True, data.get("updated_at"), unlocked


def write_collection(raw: object) -> tuple[dict[str, int], str, int]:
    normalized = normalize_owned(raw)
    unlocked = normalize_unlocked(raw.get("unlocked")) if isinstance(raw, dict) else DEFAULT_UNLOCKED
    updated_at = now_iso()
    payload = json.dumps(
        {"owned": normalized, "unlocked": unlocked, "updated_at": updated_at},
        ensure_ascii=False,
        indent=2,
    )
    with COLLECTION_LOCK:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        temp_path = COLLECTION_PATH.with_suffix(".json.tmp")
        temp_path.write_text(payload, encoding="utf-8")
        temp_path.replace(COLLECTION_PATH)
    return normalized, updated_at, unlocked


def db_path() -> Path:
    path = Path(RELIC_DB_PATH)
    return path if path.is_absolute() else ROOT / path


@contextmanager
def db_connection():
    """Opens a fresh connection for every DB operation (schema is idempotent)."""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript(SCHEMA)
        yield connection
        connection.commit()
    finally:
        connection.close()


def init_db() -> None:
    with db_connection():
        pass


def upsert_user(discord_id: str, username: str, display_name: str) -> None:
    timestamp = now_iso()
    with db_connection() as connection:
        connection.execute(
            """INSERT INTO users (discord_id, username, display_name, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(discord_id) DO UPDATE SET
                   username = excluded.username,
                   display_name = excluded.display_name,
                   updated_at = excluded.updated_at""",
            (discord_id, username, display_name, timestamp, timestamp),
        )


def create_session(token: str, discord_id: str) -> None:
    with db_connection() as connection:
        connection.execute(
            "INSERT INTO sessions (token, discord_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, discord_id, now_iso(), expires_iso(SESSION_TTL_SECONDS)),
        )


def delete_session(token: str | None) -> None:
    if not token:
        return
    with db_connection() as connection:
        connection.execute("DELETE FROM sessions WHERE token = ?", (token,))


def session_user(token: str | None) -> dict[str, str] | None:
    if not token:
        return None
    with db_connection() as connection:
        row = connection.execute(
            """SELECT s.expires_at, u.discord_id, u.username, u.display_name
               FROM sessions s JOIN users u ON u.discord_id = s.discord_id
               WHERE s.token = ?""",
            (token,),
        ).fetchone()
    if row is None:
        return None
    expiry = parse_timestamp(row["expires_at"])
    if expiry is None or expiry <= datetime.now(timezone.utc):
        delete_session(token)
        return None
    return {
        "id": row["discord_id"],
        "username": row["username"],
        "display_name": row["display_name"],
    }


def read_account_collection(discord_id: str) -> tuple[dict[str, int], bool, str | None, int]:
    with db_connection() as connection:
        row = connection.execute(
            "SELECT owned, unlocked, updated_at FROM collections WHERE discord_id = ?",
            (discord_id,),
        ).fetchone()
    if row is None:
        return {}, False, None, DEFAULT_UNLOCKED
    try:
        owned = normalize_owned(json.loads(row["owned"]))
    except (TypeError, ValueError):
        owned = {}
    return owned, True, row["updated_at"], normalize_unlocked(row["unlocked"])


def write_account_collection(discord_id: str, raw: object) -> tuple[dict[str, int], str, int]:
    owned = normalize_owned(raw)
    unlocked = normalize_unlocked(raw.get("unlocked")) if isinstance(raw, dict) else DEFAULT_UNLOCKED
    updated_at = now_iso()
    with db_connection() as connection:
        connection.execute(
            """INSERT INTO collections (discord_id, owned, unlocked, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(discord_id) DO UPDATE SET
                   owned = excluded.owned,
                   unlocked = excluded.unlocked,
                   updated_at = excluded.updated_at""",
            (
                discord_id,
                json.dumps(owned, ensure_ascii=False),
                unlocked,
                updated_at,
            ),
        )
    return owned, updated_at, unlocked


def discord_json(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> dict:
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Accept": "application/json", "User-Agent": "relic-app-server/1.0", **(headers or {})},
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Unexpected Discord response")
    return payload


def exchange_code(code: str) -> str:
    """Exchanges an authorization code; the access token is used then discarded."""
    body = urllib.parse.urlencode(
        {
            "client_id": DISCORD_CLIENT_ID,
            "client_secret": DISCORD_CLIENT_SECRET,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": DISCORD_REDIRECT_URI,
        }
    ).encode("utf-8")
    token = discord_json(
        TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    ).get("access_token")
    if not isinstance(token, str) or not token:
        raise ValueError("Discord did not return an access token")
    return token


def fetch_discord_user(access_token: str) -> dict[str, str]:
    profile = discord_json(USER_URL, headers={"Authorization": f"Bearer {access_token}"})
    discord_id = str(profile.get("id") or "").strip()
    if not discord_id:
        raise ValueError("Discord did not return a user id")
    username = str(profile.get("username") or discord_id)
    display_name = str(profile.get("global_name") or username)
    return {"id": discord_id, "username": username, "display_name": display_name}


def collection_payload(
    owned: dict[str, int],
    exists: bool,
    updated_at: str | None,
    unlocked: int,
    user: dict[str, str] | None,
) -> dict:
    return {
        "owned": owned,
        "exists": exists,
        "updated_at": updated_at,
        "file": COLLECTION_PATH.name,
        "scope": "account" if user else "local",
        "user": user,
        "unlocked": unlocked,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=OUTPUT, **kwargs)

    def cors_headers(self) -> list[tuple[str, str]]:
        headers: list[tuple[str, str]] = [("Vary", "Origin")]
        origin = self.headers.get("Origin", "").strip()
        if origin and canonical_origin(origin) in CORS_ORIGINS:
            headers.extend(
                [
                    ("Access-Control-Allow-Origin", origin),
                    ("Access-Control-Allow-Credentials", "true"),
                ]
            )
        return headers

    def send_json(
        self,
        status: HTTPStatus,
        payload: dict,
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (*self.cors_headers(), *extra_headers):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(encoded)

    def send_redirect(self, location: str, extra_headers: tuple[tuple[str, str], ...] = ()) -> None:
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for name, value in (*self.cors_headers(), *extra_headers):
            self.send_header(name, value)
        self.end_headers()

    def send_set_cookies(self, cookies: list[str]) -> tuple[tuple[str, str], ...]:
        return tuple(("Set-Cookie", cookie) for cookie in cookies)

    def cookies(self) -> SimpleCookie:
        jar = SimpleCookie()
        raw = self.headers.get("Cookie", "")
        if raw:
            try:
                jar.load(raw)
            except CookieError:
                pass
        return jar

    def cookie_value(self, name: str) -> str | None:
        morsel = self.cookies().get(name)
        return morsel.value if morsel is not None else None

    def bearer_token(self) -> str | None:
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            return header[7:].strip() or None
        return None

    def session_token(self) -> str | None:
        # Bearer first: the public page may send it when cross-site cookies are
        # blocked. Same-origin local usage keeps working with the cookie.
        return self.bearer_token() or self.cookie_value(SESSION_COOKIE)

    def current_user(self) -> dict[str, str] | None:
        return session_user(self.session_token())

    def query_params(self) -> dict[str, list[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)

    @staticmethod
    def first_param(params: dict[str, list[str]], name: str) -> str | None:
        values = params.get(name)
        return values[0] if values else None

    def do_OPTIONS(self) -> None:
        headers = self.cors_headers()
        if any(name == "Access-Control-Allow-Origin" for name, _ in headers):
            requested = self.headers.get("Access-Control-Request-Headers", "").strip()
            headers.extend(
                [
                    ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
                    ("Access-Control-Allow-Headers", requested or "Content-Type"),
                    ("Access-Control-Max-Age", "600"),
                ]
            )
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            self.send_redirect("/relics-app.html")
            return
        if path == "/api/collection":
            try:
                user = self.current_user()
                if user:
                    owned, exists, updated_at, unlocked = read_account_collection(user["id"])
                else:
                    owned, exists, updated_at, unlocked = read_collection()
                self.send_json(
                    HTTPStatus.OK,
                    collection_payload(owned, exists, updated_at, unlocked, user),
                )
            except Exception as error:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
            return
        if path == "/api/auth/login":
            self.handle_login()
            return
        if path == "/api/auth/callback":
            self.handle_callback()
            return
        if path == "/api/auth/me":
            try:
                user = self.current_user()
                self.send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": user is not None,
                        "auth_enabled": auth_configured(),
                        "screenshot_import": True,
                        "user": user,
                    },
                )
            except Exception as error:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
            return
        if path.startswith("/api/"):
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
            return
        self.path = path
        super().do_GET()

    def handle_login(self) -> None:
        if not auth_configured():
            self.send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Discord login is disabled: set DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI."},
            )
            return
        next_target = validate_next(self.first_param(self.query_params(), "next"))
        state = secrets.token_urlsafe(32)
        query = urllib.parse.urlencode(
            {
                "client_id": DISCORD_CLIENT_ID,
                "redirect_uri": DISCORD_REDIRECT_URI,
                "response_type": "code",
                "scope": "identify",
                "state": state,
            }
        )
        cookies = self.send_set_cookies(
            [
                make_cookie(STATE_COOKIE, state, OAUTH_STATE_TTL_SECONDS),
                make_cookie(NEXT_COOKIE, urllib.parse.quote(next_target, safe=""), OAUTH_STATE_TTL_SECONDS),
            ]
        )
        self.send_redirect(f"{AUTHORIZE_URL}?{query}", cookies)

    def handle_callback(self) -> None:
        params = self.query_params()
        code = self.first_param(params, "code")
        state = self.first_param(params, "state")
        jar = self.cookies()
        state_morsel = jar.get(STATE_COOKIE)
        expected_state = state_morsel.value if state_morsel is not None else None
        clear_oauth_cookies = self.send_set_cookies(
            [
                make_cookie(STATE_COOKIE, "", 0, clear=True),
                make_cookie(NEXT_COOKIE, "", 0, clear=True),
            ]
        )
        if not code or not state or not expected_state:
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Missing authorization code or expired login state."},
                clear_oauth_cookies,
            )
            return
        if not secrets.compare_digest(state.encode("utf-8"), expected_state.encode("utf-8")):
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Invalid or expired login state."},
                clear_oauth_cookies,
            )
            return
        if not auth_configured():
            self.send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Discord login is disabled: set DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI."},
                clear_oauth_cookies,
            )
            return
        try:
            # The Discord access token is only used for this one request; it is
            # never written to the database, a cookie, or a log.
            access_token = exchange_code(code)
            discord_user = fetch_discord_user(access_token)
            upsert_user(discord_user["id"], discord_user["username"], discord_user["display_name"])
            session_token = secrets.token_urlsafe(32)
            create_session(session_token, discord_user["id"])
        except (urllib.error.URLError, sqlite3.Error, ValueError, KeyError):
            self.send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "Discord login failed. Please try again."},
                clear_oauth_cookies,
            )
            return
        next_morsel = jar.get(NEXT_COOKIE)
        next_target = validate_next(
            urllib.parse.unquote(next_morsel.value) if next_morsel is not None else None
        )
        headers = clear_oauth_cookies + self.send_set_cookies(
            [make_cookie(SESSION_COOKIE, session_token, SESSION_TTL_SECONDS)]
        )
        self.send_redirect(next_target, headers)

    def reject_unsafe_post(self) -> bool:
        """Blocks cross-site form/no-cors writes; the custom header forces preflight."""
        origin = self.headers.get("Origin", "").strip()
        if origin and canonical_origin(origin) not in CORS_ORIGINS:
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "Origin is not allowed"})
            return True
        if self.headers.get("X-Requested-With", "") != "RelicApp":
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "Missing X-Requested-With header"})
            return True
        return False

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if self.reject_unsafe_post():
            return
        if path == "/api/auth/logout":
            try:
                delete_session(self.session_token())
                headers = self.send_set_cookies([make_cookie(SESSION_COOKIE, "", 0, clear=True)])
                self.send_json(HTTPStatus.OK, {"ok": True}, headers)
            except Exception as error:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Content-Length is required"})
                return
            if length > MAX_BODY:
                self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Upload is too large"})
                return
            request = json.loads(self.rfile.read(length))
            if path == "/api/collection":
                user = self.current_user()
                if user:
                    saved, updated_at, unlocked = write_account_collection(user["id"], request)
                else:
                    saved, updated_at, unlocked = write_collection(request)
                self.send_json(
                    HTTPStatus.OK,
                    collection_payload(saved, True, updated_at, unlocked, user),
                )
                return
            if path != "/api/import-screenshot":
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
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
    parser = argparse.ArgumentParser(description="Runs the relics app, screenshot importer, and Discord login.")
    parser.add_argument("--host", default=HOST, help="bind address (default: HOST env or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=PORT, help="HTTP port (default: PORT env or 8765)")
    args = parser.parse_args()

    init_db()
    address = (args.host, args.port)
    print(f"Relics app:      http://{args.host}:{args.port}/relics-app.html")
    print(f"Collection file: {COLLECTION_PATH}")
    print(f"User database:   {db_path()}")
    print(f"Discord login:   {'enabled' if auth_configured() else 'disabled'}")
    ThreadingHTTPServer(address, Handler).serve_forever()
