"""Shared helpers for the Cloud Run relic server.

Only pure, side-effect-free helpers live here: origin canonicalisation, the
OAuth ``next`` allowlist, cookie building, UTC timestamps and collection
normalisation. ``cloud_server.py`` (Cloud Run/Firestore and its ``--dev``
file-backed mode) imports these and keeps thin, module-specific wrappers so its
call sites stay unchanged.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie


def canonical_origin(value: str) -> str | None:
    """Returns a comparable http(s) origin, or None for anything else."""
    if not isinstance(value, str):
        return None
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
    if not isinstance(raw, str):
        return public_origin
    candidate = raw.strip()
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
    return datetime.now(UTC).isoformat()


def expires_iso(seconds: int) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def parse_timestamp(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _coerce_int(value: object) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float, str)):
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def normalize_owned(
    raw: object,
    *,
    valid_ids: Collection[str] | None = None,
    max_entries: int | None = None,
) -> dict[str, int]:
    """Normalizes the owned relics map to {id: stars (0-6)}.

    ``valid_ids`` optionally rejects unknown relic ids and ``max_entries`` caps
    the number of stored entries. Both raise ``ValueError`` instead of silently
    dropping data so callers can return a 4xx response.
    """
    if isinstance(raw, dict) and "owned" in raw and isinstance(raw["owned"], dict):
        raw = raw["owned"]
    if not isinstance(raw, dict):
        return {}
    if max_entries is not None and len(raw) > max_entries:
        raise ValueError(f"Collection has too many entries (maximum {max_entries})")
    normalized: dict[str, int] = {}
    for key, value in raw.items():
        text_key = str(key)
        if valid_ids is not None and text_key not in valid_ids:
            raise ValueError(f"Unknown relic id: {text_key}")
        raw_stars = _coerce_int(value)
        stars = max(0, min(6, raw_stars)) if raw_stars is not None else 0
        normalized[text_key] = stars
    return normalized


def normalize_shards(
    raw: object,
    *,
    valid_ids: Collection[str] | None = None,
    max_entries: int | None = None,
) -> dict[str, int]:
    """Normalizes the relic-shard inventory to {id: count} (zero counts dropped).

    ``valid_ids`` optionally rejects unknown relic ids and ``max_entries`` caps
    the number of stored entries, mirroring ``normalize_owned``.
    """
    if isinstance(raw, dict) and "shards" in raw and isinstance(raw["shards"], dict):
        raw = raw["shards"]
    if not isinstance(raw, dict):
        return {}
    if max_entries is not None and len(raw) > max_entries:
        raise ValueError(f"Shard inventory has too many entries (maximum {max_entries})")
    normalized: dict[str, int] = {}
    for key, value in raw.items():
        text_key = str(key)
        if valid_ids is not None and text_key not in valid_ids:
            raise ValueError(f"Unknown relic id: {text_key}")
        try:
            count = _coerce_int(value)
        except (TypeError, ValueError, OverflowError):
            count = None
        if count is not None and count > 0:
            normalized[text_key] = count
    return normalized


def normalize_unlocked(raw: object, maximum: int = 17, default: int = 17) -> int:
    """Clamps the number of unlocked series; missing/invalid means ``default``."""
    value = _coerce_int(raw)
    if value is None:
        return default
    return max(0, min(maximum, value))
