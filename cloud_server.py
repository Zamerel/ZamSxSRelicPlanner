"""Cloud Run API (and local dev mode) for the static relic planner on GitHub Pages.

    python cloud_server.py [--dev] [--host HOST] [--port PORT]

The server deliberately uses the standard library ``http.server`` instead of a
web framework: the project ships no web dependencies, which keeps the Cloud Run
image small and cold starts fast. Parsing, validation and security checks have
explicit tests in ``tests/test_relic_common.py`` and
``tests/test_cloud_server.py``.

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
        Time limit for one screenshot recognition. Default: 120 (max: 300).
    REQUIRE_SCREENSHOT_AUTH
        Require a signed-in Discord session for /api/import-screenshot. Default: 1.
        Set to 0 only for local development.
    SCREENSHOT_RATE_LIMIT / SCREENSHOT_RATE_WINDOW_SECONDS
        Per-IP sliding-window limit for screenshot imports. Defaults: 10 per 60 s.
    RELIC_DEV_MODE
        Set to 1 (or pass --dev) to serve outputs/ statically and store the guest
        collection in outputs/collection.json instead of Firestore. No cloud
        credentials are needed.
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
    users/{discord_id}, sessions/{sha256(token)}, collections/{discord_id}

Session tokens are never stored in plaintext: only their SHA-256 digest is used
as the document id. Configure a Firestore TTL policy on ``sessions.expires_at``
(see scripts/setup-gcp.ps1) so expired sessions are removed automatically.

The recognizer itself lives in import_relics_from_screenshot.py. It is started
in a subprocess so a failed/segfaulting OpenCV call cannot take down the HTTP
server. Cloud Run's filesystem is ephemeral, but the icon cache is baked into
the image by the Dockerfile.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import io
import json
import logging
import mimetypes
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from relic_common import (
    canonical_origin,
    expires_iso,
    normalize_owned,
    normalize_shards,
    now_iso,
    parse_timestamp,
)
from relic_common import (
    make_cookie as _make_cookie,
)
from relic_common import (
    normalize_unlocked as _normalize_unlocked,
)
from relic_common import (
    validate_next as _validate_next,
)

logger = logging.getLogger("relic_cloud_api")

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "outputs"
MAX_BODY = 8 * 1024 * 1024
MAX_OWNED_ENTRIES = 2000
ELEMENTS = frozenset(("Light", "Dark", "Wind", "Water", "Fire"))

# Guard against decompression bombs: a small PNG can declare gigantic dimensions.
MAX_SCREENSHOT_DIMENSION = 8192
MAX_SCREENSHOT_PIXELS = 16_777_216

MAX_UNLOCKED = 17
DEFAULT_UNLOCKED = MAX_UNLOCKED  # Old clients have every series unlocked.

DEFAULT_PAGES_ORIGIN = "https://zamerel.github.io"
# Local development server origin allowed by default.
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
    IMPORT_TIMEOUT_SECONDS = max(10, min(300, int(os.environ.get("IMPORT_TIMEOUT_SECONDS", "120"))))
except ValueError:
    IMPORT_TIMEOUT_SECONDS = 120
REQUIRE_SCREENSHOT_AUTH = os.environ.get("REQUIRE_SCREENSHOT_AUTH", "1").strip() != "0"
try:
    SCREENSHOT_RATE_LIMIT = max(1, int(os.environ.get("SCREENSHOT_RATE_LIMIT", "10")))
except ValueError:
    SCREENSHOT_RATE_LIMIT = 10
try:
    SCREENSHOT_RATE_WINDOW_SECONDS = max(1, int(os.environ.get("SCREENSHOT_RATE_WINDOW_SECONDS", "60")))
except ValueError:
    SCREENSHOT_RATE_WINDOW_SECONDS = 60
DEV_MODE = os.environ.get("RELIC_DEV_MODE", "").strip() == "1"
DEV_COLLECTION_PATH = OUTPUT / "collection.json"
HOST = os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0"
try:
    PORT = int(os.environ.get("PORT", "8080"))
except ValueError:
    PORT = 8080


_FIRESTORE = None
_KNOWN_RELIC_IDS: frozenset[str] | None = None
_KNOWN_RELIC_IDS_LOCK = threading.Lock()


def firestore_db():
    """Returns a lazily created Firestore client (uses Application Default Credentials)."""
    global _FIRESTORE
    if _FIRESTORE is None:
        from google.cloud import firestore

        _FIRESTORE = firestore.Client()
    return _FIRESTORE


PUBLIC_ORIGIN = canonical_origin(PUBLIC_ORIGIN_RAW) or DEFAULT_LOCAL_ORIGIN
CORS_ORIGINS = {
    origin
    for origin in map(canonical_origin, [*ALLOWED_ORIGINS_RAW.split(","), PUBLIC_ORIGIN])
    if origin
}
CORS_ORIGINS.add(DEFAULT_PAGES_ORIGIN)
CORS_ORIGINS.add(PUBLIC_ORIGIN)
REDIRECT_ORIGINS = set(CORS_ORIGINS)


class SlidingWindowRateLimiter:
    """Small thread-safe per-key sliding-window rate limiter (monotonic clock)."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = max(1, int(limit))
        self.window_seconds = max(0.001, float(window_seconds))
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        moment = time.monotonic() if now is None else now
        cutoff = moment - self.window_seconds
        with self._lock:
            if len(self._hits) > 10_000:
                stale = [name for name, hits in self._hits.items() if not hits or hits[-1] <= cutoff]
                for name in stale:
                    del self._hits[name]
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(moment)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


SCREENSHOT_LIMITER = SlidingWindowRateLimiter(SCREENSHOT_RATE_LIMIT, SCREENSHOT_RATE_WINDOW_SECONDS)


class CollectionConflict(Exception):
    """Raised when a write is based on a stale ``updated_at`` version."""

    def __init__(
        self,
        owned: dict[str, int],
        shards: dict[str, int],
        exists: bool,
        updated_at: str | None,
        unlocked: int,
    ) -> None:
        super().__init__("Collection was modified by another device")
        self.owned = owned
        self.shards = shards
        self.exists = exists
        self.updated_at = updated_at
        self.unlocked = unlocked


# --------------------------------------------------------------------------- dev storage

_DEV_LOCK = threading.RLock()
_DEV_USERS: dict[str, dict[str, str]] = {}
_DEV_SESSIONS: dict[str, dict[str, Any]] = {}
_DEV_ACCOUNT_COLLECTIONS: dict[str, dict[str, Any]] = {}


def dev_read_collection() -> tuple[dict[str, int], dict[str, int], bool, str | None, int]:
    with _DEV_LOCK:
        if not DEV_COLLECTION_PATH.exists():
            return {}, {}, False, None, DEFAULT_UNLOCKED
        data = json.loads(DEV_COLLECTION_PATH.read_text(encoding="utf-8"))
        unlocked = normalize_unlocked(data["unlocked"]) if "unlocked" in data else DEFAULT_UNLOCKED
        return (
            normalize_owned(data),
            normalize_shards(data.get("shards")),
            True,
            data.get("updated_at"),
            unlocked,
        )


def dev_write_collection(
    owned: dict[str, int],
    shards: dict[str, int] | None,
    unlocked: int,
    *,
    expected: str | None = None,
) -> str:
    with _DEV_LOCK:
        current_exists = DEV_COLLECTION_PATH.exists()
        current_data: dict[str, Any] = {}
        if current_exists:
            try:
                current_data = json.loads(DEV_COLLECTION_PATH.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current_data = {}
        raw_updated = current_data.get("updated_at") if current_exists else None
        current_updated = str(raw_updated) if raw_updated is not None else None
        if expected is not None and expected != current_updated:
            current = dev_read_collection()
            raise CollectionConflict(current[0], current[1], current[2], current[3], current[4])
        saved_shards = shards if shards is not None else normalize_shards(current_data.get("shards"))
        updated_at = next_timestamp(current_updated)
        payload = json.dumps(
            {"owned": owned, "shards": saved_shards, "unlocked": unlocked, "updated_at": updated_at},
            ensure_ascii=False,
            indent=2,
        )
        DEV_COLLECTION_PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary = DEV_COLLECTION_PATH.with_suffix(".json.tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(DEV_COLLECTION_PATH)
    return updated_at


def next_timestamp(previous: str | None) -> str:
    """Returns a strictly newer ISO timestamp than ``previous``.

    ``updated_at`` doubles as the optimistic-concurrency version: on Windows
    the system clock can return the same value for two fast consecutive writes,
    so bump by one microsecond if the clock did not advance.
    """
    moment = datetime.now(UTC)
    earlier = parse_timestamp(previous)
    if earlier is not None and moment <= earlier:
        moment = earlier + timedelta(microseconds=1)
    return moment.isoformat()


def hash_session_token(token: str) -> str:
    """Returns the SHA-256 digest used as the Firestore session document id."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def known_relic_ids() -> frozenset[str] | None:
    """Known relic ids from outputs/relics.json (None when the file is absent)."""
    global _KNOWN_RELIC_IDS
    path = OUTPUT / "relics.json"
    if not path.is_file():
        return None
    with _KNOWN_RELIC_IDS_LOCK:
        if _KNOWN_RELIC_IDS is None:
            try:
                records = json.loads(path.read_text(encoding="utf-8"))
                _KNOWN_RELIC_IDS = frozenset(
                    str(item["id"]) for item in records if isinstance(item, dict) and "id" in item
                )
            except (OSError, ValueError, KeyError):
                return None
        return _KNOWN_RELIC_IDS


def validate_screenshot_bytes(image_data: bytes) -> tuple[int, int]:
    """Checks image dimensions from the header before OpenCV decodes the bitmap."""
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as error:  # pragma: no cover - Pillow is a declared dependency
        raise ValueError("Image validation is unavailable") from error
    try:
        with Image.open(io.BytesIO(image_data)) as image:
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("Uploaded file is not a valid image") from error
    if width <= 0 or height <= 0:
        raise ValueError("Uploaded image has invalid dimensions")
    if width > MAX_SCREENSHOT_DIMENSION or height > MAX_SCREENSHOT_DIMENSION:
        raise ValueError(
            f"Image dimensions {width}x{height} exceed the {MAX_SCREENSHOT_DIMENSION}px limit"
        )
    if width * height > MAX_SCREENSHOT_PIXELS:
        raise ValueError(
            f"Image has too many pixels ({width * height:,}; maximum {MAX_SCREENSHOT_PIXELS:,})"
        )
    return width, height


def client_ip_from_headers(forwarded: str, fallback: str) -> str:
    """Returns the client address used as the rate-limit key.

    Cloud Run/Google frontends append the address they observed to any incoming
    ``X-Forwarded-For`` value, so the rightmost entry is the one the edge added
    (the leftmost entries can be spoofed by the caller). Without the header
    (local dev/tests) fall back to the socket peer address.
    """
    entries = [part.strip() for part in forwarded.split(",") if part.strip()]
    return entries[-1] if entries else fallback


def auth_configured() -> bool:
    return bool(DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI)


def validate_next(raw: str | None) -> str:
    return _validate_next(raw, REDIRECT_ORIGINS, PUBLIC_ORIGIN)


def make_cookie(name: str, value: str, max_age: int, *, clear: bool = False) -> str:
    return _make_cookie(name, value, max_age, COOKIE_SECURE, clear=clear)


def normalize_unlocked(raw: object) -> int:
    return _normalize_unlocked(raw, MAX_UNLOCKED, DEFAULT_UNLOCKED)


def validated_collection_payload(
    raw: object,
) -> tuple[dict[str, int], dict[str, int] | None, int]:
    """Validates a collection write.

    Returns ``(owned, shards, unlocked)``. ``shards`` is ``None`` when an older
    client omits the field, so the stored shard inventory can be preserved.
    """
    known = known_relic_ids()
    owned = normalize_owned(raw, valid_ids=known, max_entries=MAX_OWNED_ENTRIES)
    has_shards = isinstance(raw, dict) and "shards" in raw
    shards = (
        normalize_shards(raw, valid_ids=known, max_entries=MAX_OWNED_ENTRIES)
        if has_shards
        else None
    )
    unlocked = normalize_unlocked(raw.get("unlocked")) if isinstance(raw, dict) else DEFAULT_UNLOCKED
    return owned, shards, unlocked


def collection_payload(
    owned: dict[str, int],
    shards: dict[str, int],
    exists: bool,
    updated_at: str | None,
    unlocked: int,
    user: dict[str, str] | None,
) -> dict:
    return {
        "owned": owned,
        "shards": shards,
        "exists": exists,
        "updated_at": updated_at,
        "file": "collection.json",
        "scope": "account" if user else "local",
        "user": user,
        "unlocked": unlocked,
    }


def upsert_user(discord_id: str, username: str, display_name: str) -> None:
    timestamp = now_iso()
    if DEV_MODE:
        with _DEV_LOCK:
            current = _DEV_USERS.get(discord_id)
            _DEV_USERS[discord_id] = {
                "username": username,
                "display_name": display_name,
                "created_at": current["created_at"] if current else timestamp,
                "updated_at": timestamp,
            }
        return
    reference = firestore_db().collection("users").document(discord_id)
    snapshot = reference.get()
    payload = {
        "username": username,
        "display_name": display_name,
        "updated_at": timestamp,
    }
    if not snapshot.exists:
        payload["created_at"] = timestamp
    reference.set(payload, merge=True)


def create_session(token: str, discord_id: str) -> None:
    token_hash = hash_session_token(token)
    if DEV_MODE:
        with _DEV_LOCK:
            _DEV_SESSIONS[token_hash] = {
                "discord_id": discord_id,
                "created_at": now_iso(),
                "expires_at": expires_iso(SESSION_TTL_SECONDS),
            }
        return
    firestore_db().collection("sessions").document(token_hash).set(
        {
            "discord_id": discord_id,
            "created_at": now_iso(),
            "expires_at": expires_iso(SESSION_TTL_SECONDS),
        }
    )


def delete_session(token: str | None) -> None:
    if not token:
        return
    token_hash = hash_session_token(token)
    if DEV_MODE:
        with _DEV_LOCK:
            _DEV_SESSIONS.pop(token_hash, None)
        return
    firestore_db().collection("sessions").document(token_hash).delete()


def session_user(token: str | None) -> dict[str, str] | None:
    if not token:
        return None
    token_hash = hash_session_token(token)
    if DEV_MODE:
        with _DEV_LOCK:
            session_data = dict(_DEV_SESSIONS.get(token_hash) or {})
            discord_id = str(session_data.get("discord_id") or "")
            profile = dict(_DEV_USERS.get(discord_id) or {})
        if not session_data or not profile:
            delete_session(token)
            return None
        expiry = parse_timestamp(session_data.get("expires_at"))
        if expiry is None or expiry <= datetime.now(UTC):
            delete_session(token)
            return None
        return {
            "id": discord_id,
            "username": str(profile.get("username") or discord_id),
            "display_name": str(profile.get("display_name") or profile.get("username") or discord_id),
        }
    db = firestore_db()
    session = db.collection("sessions").document(token_hash).get()
    if not session.exists:
        return None
    data = session.to_dict() or {}
    expiry = parse_timestamp(data.get("expires_at"))
    if expiry is None or expiry <= datetime.now(UTC):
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


def read_account_collection(
    discord_id: str,
) -> tuple[dict[str, int], dict[str, int], bool, str | None, int]:
    if DEV_MODE:
        with _DEV_LOCK:
            record = _DEV_ACCOUNT_COLLECTIONS.get(discord_id)
            if not record:
                return {}, {}, False, None, DEFAULT_UNLOCKED
            return (
                dict(record["owned"]),
                dict(record.get("shards", {})),
                True,
                str(record["updated_at"]),
                int(record["unlocked"]),
            )
    document = firestore_db().collection("collections").document(discord_id).get()
    if not document.exists:
        return {}, {}, False, None, DEFAULT_UNLOCKED
    data = document.to_dict() or {}
    return (
        normalize_owned(data.get("owned")),
        normalize_shards(data.get("shards")),
        True,
        data.get("updated_at"),
        normalize_unlocked(data.get("unlocked")),
    )


def write_account_collection(
    discord_id: str,
    raw: object,
    expected_updated_at: str | None = None,
) -> tuple[dict[str, int], dict[str, int], str, int]:
    owned, shards, unlocked = validated_collection_payload(raw)
    if DEV_MODE:
        with _DEV_LOCK:
            record = _DEV_ACCOUNT_COLLECTIONS.get(discord_id)
            current_updated = str(record["updated_at"]) if record else None
            if expected_updated_at is not None and expected_updated_at != current_updated:
                if record:
                    raise CollectionConflict(
                        dict(record["owned"]),
                        dict(record.get("shards", {})),
                        True,
                        current_updated,
                        int(record["unlocked"]),
                    )
                raise CollectionConflict({}, {}, False, None, DEFAULT_UNLOCKED)
            saved_shards = (
                shards
                if shards is not None
                else normalize_shards(record.get("shards")) if record else {}
            )
            updated_at = next_timestamp(current_updated)
            _DEV_ACCOUNT_COLLECTIONS[discord_id] = {
                "owned": owned,
                "shards": saved_shards,
                "unlocked": unlocked,
                "updated_at": updated_at,
            }
            return owned, saved_shards, updated_at, unlocked

    updated_at = now_iso()
    db = firestore_db()
    reference = db.collection("collections").document(discord_id)
    current_shards: dict[str, int] = shards or {}
    payload: dict[str, Any] = {}

    def _check_and_apply(transaction=None) -> None:
        nonlocal updated_at, current_shards, payload
        snapshot = reference.get(transaction=transaction) if transaction is not None else reference.get()
        current_data = (snapshot.to_dict() or {}) if snapshot.exists else {}
        current_updated = current_data.get("updated_at") if snapshot.exists else None
        current_updated_text = str(current_updated) if current_updated is not None else None
        if expected_updated_at is not None and current_updated_text != expected_updated_at:
            if snapshot.exists:
                raise CollectionConflict(
                    normalize_owned(current_data.get("owned")),
                    normalize_shards(current_data.get("shards")),
                    True,
                    current_updated_text,
                    normalize_unlocked(current_data.get("unlocked")),
                )
            raise CollectionConflict({}, {}, False, None, DEFAULT_UNLOCKED)
        if shards is None:
            # Older clients do not send shards: keep whatever the account already has.
            current_shards = normalize_shards(current_data.get("shards"))
        else:
            current_shards = shards
        updated_at = next_timestamp(current_updated_text)
        payload = {
            "owned": owned,
            "shards": current_shards,
            "unlocked": unlocked,
            "updated_at": updated_at,
        }
        if transaction is not None:
            transaction.set(reference, payload)
        else:
            reference.set(payload)

    if hasattr(db, "transaction"):
        from google.cloud import firestore

        transaction = db.transaction()

        @firestore.transactional
        def _commit(tx) -> None:
            _check_and_apply(tx)

        _commit(transaction)
    else:  # pragma: no cover - fallback for simple fake clients in tests
        _check_and_apply()
    return owned, current_shards, updated_at, unlocked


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

    def origin_allowed(self, origin: str) -> bool:
        """Allows allowlisted origins plus the server's own origin (any local port)."""
        canonical = canonical_origin(origin)
        if canonical in CORS_ORIGINS:
            return True
        host = self.headers.get("Host", "").strip().lower()
        if not canonical or not host:
            return False
        return urllib.parse.urlsplit(canonical).netloc == host

    def cors_headers(self) -> list[tuple[str, str]]:
        headers: list[tuple[str, str]] = [("Vary", "Origin")]
        origin = self.headers.get("Origin", "").strip()
        if origin and self.origin_allowed(origin):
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

    def send_internal_error(self, error: Exception, context: str) -> None:
        logger.exception("%s failed", context, exc_info=error)
        self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal server error"})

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

    def client_ip(self) -> str:
        address = getattr(self, "client_address", None)
        fallback = str(address[0]) if address else "unknown"
        return client_ip_from_headers(self.headers.get("X-Forwarded-For", ""), fallback)

    def query_params(self) -> dict[str, list[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)

    @staticmethod
    def first_param(params: dict[str, list[str]], name: str) -> str | None:
        values = params.get(name)
        return values[0] if values else None

    def reject_unsafe_post(self) -> bool:
        """Blocks cross-site form/no-cors writes; the custom header forces preflight."""
        origin = self.headers.get("Origin", "").strip()
        if origin and not self.origin_allowed(origin):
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
                    ("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Requested-With, If-Match"),
                    ("Access-Control-Max-Age", "600"),
                ]
            )
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()

    def serve_static(self, path: str) -> bool:
        """Serves outputs/ files in dev mode (single-process local demo)."""
        if not DEV_MODE:
            return False
        relative = urllib.parse.unquote(path).lstrip("/")
        if relative in ("", "/"):
            self.send_redirect("/relics-app.html")
            return True
        root = OUTPUT.resolve()
        try:
            candidate = (root / relative).resolve()
        except OSError:
            return False
        if candidate != root and root not in candidate.parents:
            return False
        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            return False
        data = candidate.read_bytes()
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)
        return True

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
                    "dev_mode": DEV_MODE,
                    "relic_data": (OUTPUT / "relics.json").is_file(),
                    "screenshot_auth_required": REQUIRE_SCREENSHOT_AUTH and not DEV_MODE,
                    "allowlisted_origins": sorted(CORS_ORIGINS),
                },
            )
            return
        if path == "/api/collection":
            try:
                user = self.current_user()
                if user:
                    owned, shards, exists, updated_at, unlocked = read_account_collection(user["id"])
                elif DEV_MODE:
                    owned, shards, exists, updated_at, unlocked = dev_read_collection()
                else:
                    owned, shards, exists, updated_at, unlocked = {}, {}, False, None, DEFAULT_UNLOCKED
                self.send_json(
                    HTTPStatus.OK,
                    collection_payload(owned, shards, exists, updated_at, unlocked, user),
                )
            except Exception as error:
                self.send_internal_error(error, "GET /api/collection")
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
                        "user": user,
                    },
                )
            except Exception as error:
                self.send_internal_error(error, "GET /api/auth/me")
            return
        if not path.startswith("/api/") and self.serve_static(path):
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
            logger.exception("Discord login failed")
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
                self.send_internal_error(error, "POST /api/auth/logout")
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
                    expected = self.headers.get("If-Match")
                    if not expected:
                        candidate = payload.get("expected_updated_at", payload.get("updated_at"))
                        expected = str(candidate) if candidate is not None else None
                    if expected is not None:
                        expected = expected.strip().strip('"').strip() or None
                    saved, saved_shards, updated_at, unlocked = write_account_collection(
                        user["id"],
                        payload,
                        expected_updated_at=expected,
                    )
                    exists = True
                elif DEV_MODE:
                    saved, maybe_shards, unlocked = validated_collection_payload(payload)
                    updated_at = dev_write_collection(saved, maybe_shards, unlocked)
                    _, saved_shards, _, _, _ = dev_read_collection()
                    exists = True
                else:
                    saved, maybe_shards, unlocked = validated_collection_payload(payload)
                    saved_shards = maybe_shards or {}
                    updated_at = now_iso()
                    exists = False
                self.send_json(
                    HTTPStatus.OK,
                    collection_payload(saved, saved_shards, exists, updated_at, unlocked, user),
                )
            except CollectionConflict as conflict:
                current = collection_payload(
                    conflict.owned,
                    conflict.shards,
                    conflict.exists,
                    conflict.updated_at,
                    conflict.unlocked,
                    self.current_user(),
                )
                current["error"] = "Collection was changed on another device. Reload before saving."
                self.send_json(HTTPStatus.CONFLICT, current)
            except ValueError as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except Exception as error:
                self.send_internal_error(error, "POST /api/collection")
            return

        if path == "/api/import-screenshot":
            self.handle_screenshot(payload)
            return

        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

    def handle_screenshot(self, payload: dict) -> None:
        try:
            if REQUIRE_SCREENSHOT_AUTH and not DEV_MODE and not self.current_user():
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "Sign in with Discord to import screenshots"})
                return
            if not SCREENSHOT_LIMITER.allow(self.client_ip()):
                self.send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": "Too many screenshot imports. Try again in a minute."},
                    (("Retry-After", str(SCREENSHOT_RATE_WINDOW_SECONDS)),),
                )
                return
            element = payload.get("element")
            if element not in ELEMENTS:
                raise ValueError("Unsupported element")
            raw_image = payload.get("image")
            if not isinstance(raw_image, str) or not raw_image:
                raise ValueError("Screenshot image is required")
            try:
                image_data = base64.b64decode(raw_image.split(",", 1)[-1], validate=True)
            except (binascii.Error, ValueError) as error:
                raise ValueError("Invalid base64 screenshot data") from error
            if not image_data:
                raise ValueError("Empty screenshot")
            if len(image_data) > MAX_BODY:
                raise ValueError("Screenshot is too large")
            validate_screenshot_bytes(image_data)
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
                subprocess.run(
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
            self.send_json(HTTPStatus.OK, response)
        except subprocess.TimeoutExpired:
            self.send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "Screenshot import timed out"})
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or "").strip().splitlines()
            message = detail[-1] if detail else "Recognizer failed"
            logger.warning("Screenshot recognizer failed: %s", message)
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": message})
        except ValueError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except Exception:
            logger.exception("Screenshot import failed")
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Could not process screenshot"})


def main() -> None:
    global DEV_MODE, HOST, PORT
    parser = argparse.ArgumentParser(description="Runs the relic Cloud Run API (or local dev server).")
    parser.add_argument(
        "--host",
        default=None,
        help="bind address (default: HOST env, or 127.0.0.1 in --dev, else 0.0.0.0)",
    )
    parser.add_argument("--port", type=int, default=PORT, help="HTTP port (default: PORT env or 8080)")
    parser.add_argument("--dev", action="store_true", help="serve outputs/ statically and store data in files")
    args = parser.parse_args()
    DEV_MODE = DEV_MODE or args.dev
    if args.host is not None:
        HOST = args.host
    elif os.environ.get("HOST", "").strip():
        HOST = os.environ["HOST"].strip()
    else:
        # Keep the unauthenticated file-backed dev server on loopback unless the
        # user explicitly exposes it (docker-compose passes --host 0.0.0.0).
        HOST = "127.0.0.1" if DEV_MODE else "0.0.0.0"
    PORT = args.port
    print(f"Relic Cloud API listening on {HOST}:{PORT}", flush=True)
    print(f"Public origin: {PUBLIC_ORIGIN}", flush=True)
    print(f"Discord login: {'enabled' if auth_configured() else 'disabled'}", flush=True)
    if DEV_MODE:
        print(f"Dev mode: http://{HOST}:{PORT}/relics-app.html (collection: {DEV_COLLECTION_PATH})", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
