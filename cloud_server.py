"""Cloud Run API for the static relic planner on GitHub Pages.

    python cloud_server.py

Environment variables:
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_REDIRECT_URI
        Discord OAuth2 application settings. If any is empty, Discord login is
        disabled and /api/auth/login returns a 503 JSON error. In Cloud Run these
        come from Secret Manager.
    PUBLIC_ORIGIN
        Public URL of this API. Used as the safe OAuth redirect-back target and
        added to the CORS/redirect allowlist. Required in Cloud Run.
    ALLOWED_ORIGINS
        Comma-separated origins allowed by CORS and as OAuth redirect targets.
        The GitHub Pages origin and localhost are allowed by default.
    COOKIE_SECURE
        Set to 1 for HTTPS deployments: auth cookies get Secure; SameSite=None.
    SESSION_TTL_SECONDS
        Lifetime of a login session. Default: 2592000 (30 days).
    IMPORT_TIMEOUT_SECONDS
        Time limit for one screenshot recognition. Default: 300.
    HOST, PORT
        Bind address and port. Cloud Run supplies PORT=8080.

Endpoints:
    GET  /api/health
    GET  /api/auth/login, /api/auth/callback, /api/auth/me
    POST /api/auth/logout
    GET  /api/collection
    POST /api/collection
    POST /api/import-screenshot

Firestore collections (default database):
    users/{discord_id}, sessions/{token}, collections/{discord_id}

The recognizer itself lives in import_relics_from_screenshot.py. It is started
in a subprocess so a failed/segfaulting OpenCV call cannot take down the HTTP
server. Cloud Run's filesystem is ephemeral, but the icon cache is baked into
the image by the Dockerfile.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "outputs"
MAX_BODY = 8 * 1024 * 1024
ELEMENTS = frozenset(("Light", "Dark", "Wind", "Water", "Fire"))

MAX_UNLOCKED = 17
DEFAULT_UNLOCKED = MAX_UNLOCKED  # Old clients have every series unlocked.

DEFAULT_PAGES_ORIGIN = "https://zamerel.github.io"
DEFAULT_LOCAL_ORIGIN = "http://127.0.0.1:8765"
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
PUBLIC_ORIGIN_RAW = os.environ.get("PUBLIC_ORIGIN", DEFAULT_LOCAL_ORIGIN).strip() or DEFAULT_LOCAL_ORIGIN
DEFAULT_ORIGINS = ",".join(
    (
        DEFAULT_PAGES_ORIGIN,
        "http://127.0.0.1:8765",
        "http://localhost:8765",
    )
)
ALLOWED_ORIGINS_RAW = os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS)
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").strip() == "1"
try:
    SESSION_TTL_SECONDS = max(1, int(os.environ.get("SESSION_TTL_SECONDS", "2592000")))
except ValueError:
    SESSION_TTL_SECONDS = 2592000
try:
    IMPORT_TIMEOUT_SECONDS = max(30, int(os.environ.get("IMPORT_TIMEOUT_SECONDS", "300")))
except ValueError:
    IMPORT_TIMEOUT_SECONDS = 300
HOST = os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0"
try:
    PORT = int(os.environ.get("PORT", "8080"))
except ValueError:
    PORT = 8080


_FIRESTORE = None


def firestore_db():
    """Returns a lazily created Firestore client (uses Application Default Credentials)."""
    global _FIRESTORE
    if _FIRESTORE is None:
        from google.cloud import firestore

        _FIRESTORE = firestore.Client()
    return _FIRESTORE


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


PUBLIC_ORIGIN = canonical_origin(PUBLIC_ORIGIN_RAW) or DEFAULT_LOCAL_ORIGIN
CORS_ORIGINS = {
    origin
    for origin in map(canonical_origin, [*ALLOWED_ORIGINS_RAW.split(","), PUBLIC_ORIGIN])
    if origin
}
CORS_ORIGINS.add(DEFAULT_PAGES_ORIGIN)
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
        "file": "collection.json",
        "scope": "account" if user else "local",
        "user": user,
        "unlocked": unlocked,
    }


def upsert_user(discord_id: str, username: str, display_name: str) -> None:
    timestamp = now_iso()
    firestore_db().collection("users").document(discord_id).set(
        {
            "username": username,
            "display_name": display_name,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
    )


def create_session(token: str, discord_id: str) -> None:
    firestore_db().collection("sessions").document(token).set(
        {
            "discord_id": discord_id,
            "created_at": now_iso(),
            "expires_at": expires_iso(SESSION_TTL_SECONDS),
        }
    )


def delete_session(token: str | None) -> None:
    if token:
        firestore_db().collection("sessions").document(token).delete()


def session_user(token: str | None) -> dict[str, str] | None:
    if not token:
        return None
    db = firestore_db()
    session = db.collection("sessions").document(token).get()
    if not session.exists:
        return None
    data = session.to_dict() or {}
    expiry = parse_timestamp(data.get("expires_at"))
    if expiry is None or expiry <= datetime.now(timezone.utc):
        delete_session(token)
        return None
    discord_id = str(data.get("discord_id") or "")
    if not discord_id:
        delete_session(token)
        return None
    profile = db.collection("users").document(discord_id).get()
    if not profile.exists:
        delete_session(token)
        return None
    user = profile.to_dict() or {}
    return {
        "id": discord_id,
        "username": str(user.get("username") or discord_id),
        "display_name": str(user.get("display_name") or user.get("username") or discord_id),
    }


def read_account_collection(discord_id: str) -> tuple[dict[str, int], bool, str | None, int]:
    document = firestore_db().collection("collections").document(discord_id).get()
    if not document.exists:
        return {}, False, None, DEFAULT_UNLOCKED
    data = document.to_dict() or {}
    return (
        normalize_owned(data.get("owned")),
        True,
        data.get("updated_at"),
        normalize_unlocked(data.get("unlocked")),
    )


def write_account_collection(discord_id: str, raw: object) -> tuple[dict[str, int], str, int]:
    owned = normalize_owned(raw)
    unlocked = normalize_unlocked(raw.get("unlocked")) if isinstance(raw, dict) else DEFAULT_UNLOCKED
    updated_at = now_iso()
    firestore_db().collection("collections").document(discord_id).set(
        {"owned": owned, "unlocked": unlocked, "updated_at": updated_at}
    )
    return owned, updated_at, unlocked


def discord_json(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> dict:
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Accept": "application/json", "User-Agent": "relic-cloud-api/1.0", **(headers or {})},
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


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "RelicCloudApi/1.0"

    def log_message(self, format: str, *args: object) -> None:
        try:
            print(f"{self.address_string()} - {format % args}", flush=True)
        except (BrokenPipeError, OSError):
            pass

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

    @staticmethod
    def send_set_cookies(cookies: list[str]) -> tuple[tuple[str, str], ...]:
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
        # Browsers increasingly block third-party cookies. The OAuth callback
        # also returns the session token in the URL fragment, which the page
        # sends as a Bearer header. Accept both.
        return self.bearer_token() or self.cookie_value(SESSION_COOKIE)

    def current_user(self) -> dict[str, str] | None:
        return session_user(self.session_token())

    def query_params(self) -> dict[str, list[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)

    @staticmethod
    def first_param(params: dict[str, list[str]], name: str) -> str | None:
        values = params.get(name)
        return values[0] if values else None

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

    def do_OPTIONS(self) -> None:
        headers = self.cors_headers()
        if any(name == "Access-Control-Allow-Origin" for name, _ in headers):
            headers.extend(
                [
                    ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
                    ("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Requested-With"),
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
        if path == "/api/health":
            self.send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": "relic-cloud-api",
                    "version": 1,
                    "auth_enabled": auth_configured(),
                    "relic_data": (OUTPUT / "relics.json").is_file(),
                    "allowlisted_origins": sorted(CORS_ORIGINS),
                },
            )
            return
        if path == "/api/collection":
            try:
                user = self.current_user()
                if user:
                    owned, exists, updated_at, unlocked = read_account_collection(user["id"])
                else:
                    owned, exists, updated_at, unlocked = {}, False, None, DEFAULT_UNLOCKED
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
        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

    def handle_login(self) -> None:
        if not auth_configured():
            self.send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "error": "Discord login is disabled: set DISCORD_CLIENT_ID, "
                    "DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI."
                },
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
                {"error": "Discord login is disabled."},
                clear_oauth_cookies,
            )
            return
        try:
            # The Discord access token is only used for this one request; it is
            # never written to Firestore, a cookie, or a log.
            access_token = exchange_code(code)
            discord_user = fetch_discord_user(access_token)
            upsert_user(discord_user["id"], discord_user["username"], discord_user["display_name"])
            session_token = secrets.token_urlsafe(32)
            create_session(session_token, discord_user["id"])
        except Exception:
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
        base_target = urllib.parse.urldefrag(next_target)[0]
        redirect_url = f"{base_target}#relic-session={urllib.parse.quote(session_token, safe='')}"
        headers = clear_oauth_cookies + self.send_set_cookies(
            [make_cookie(SESSION_COOKIE, session_token, SESSION_TTL_SECONDS)]
        )
        self.send_redirect(redirect_url, headers)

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
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return
        if length <= 0:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Content-Length is required"})
            return
        if length > MAX_BODY:
            self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Upload is too large"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (TypeError, ValueError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON"})
            return
        if not isinstance(payload, dict):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON object is required"})
            return

        if path == "/api/collection":
            try:
                user = self.current_user()
                if user:
                    saved, updated_at, unlocked = write_account_collection(user["id"], payload)
                    exists = True
                else:
                    saved, updated_at, unlocked = normalize_owned(payload), now_iso(), normalize_unlocked(payload.get("unlocked"))
                    exists = False
                self.send_json(
                    HTTPStatus.OK,
                    collection_payload(saved, exists, updated_at, unlocked, user),
                )
            except Exception as error:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
            return

        if path == "/api/import-screenshot":
            self.handle_screenshot(payload)
            return

        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

    def handle_screenshot(self, payload: dict) -> None:
        try:
            element = payload["element"]
            if element not in ELEMENTS:
                raise ValueError("Unsupported element")
            image_data = base64.b64decode(str(payload["image"]).split(",", 1)[-1])
            if not image_data:
                raise ValueError("Empty screenshot")
            if not (OUTPUT / "relics.json").is_file():
                self.send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "Relic data is missing from the container image."},
                )
                return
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
            self.send_json(HTTPStatus.OK, response)
        except subprocess.TimeoutExpired:
            self.send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "Screenshot import timed out"})
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or "").strip().splitlines()
            message = detail[-1] if detail else "Recognizer failed"
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": message})
        except Exception as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})


if __name__ == "__main__":
    print(f"Relic Cloud API listening on {HOST}:{PORT}", flush=True)
    print(f"Public origin: {PUBLIC_ORIGIN}", flush=True)
    print(f"Discord login: {'enabled' if auth_configured() else 'disabled'}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
