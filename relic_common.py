"""Shared helpers for the Cloud Run relic server.

Only pure, side-effect-free helpers live here: origin canonicalisation, the
OAuth ``next`` allowlist, cookie building, UTC timestamps and collection
normalisation. ``cloud_server.py`` (Firestore) imports these and keeps thin,
module-specific wrappers so its call sites stay unchanged. The optional local
development server is not tracked in this repository.
"""

from __future__ import annotations

import urllib.parse
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie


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


def validate_next(raw: str | None, allowed_origins: set[str], public_origin: str) -> str:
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
            if relative or canonical_origin(candidate) in allowed_origins:
                return candidate
    return public_origin


def make_cookie(name: str, value: str, max_age: int, secure: bool, *, clear: bool = False) -> str:
    """Builds one HttpOnly Set-Cookie value (quote()d values are cookie-safe)."""
    cookie = SimpleCookie()
    cookie[name] = "" if clear else value
    cookie[name]["path"] = "/"
    cookie[name]["max-age"] = "0" if clear else str(max_age)
    cookie[name]["httponly"] = True
    if secure:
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


def normalize_shards(raw: object) -> dict[str, int]:
    """Normalizes the relic-shard inventory to {id: count} (zero counts dropped)."""
    if isinstance(raw, dict) and "shards" in raw and isinstance(raw["shards"], dict):
        raw = raw["shards"]
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, int] = {}
    for key, value in raw.items():
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count > 0:
            normalized[str(key)] = count
    return normalized


def normalize_unlocked(raw: object, maximum: int = 17, default: int = 17) -> int:
    """Clamps the number of unlocked series; missing/invalid means ``default``."""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(0, min(maximum, value))