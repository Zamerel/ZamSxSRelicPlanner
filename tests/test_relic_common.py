"""Unit tests for the pure backend helpers (auth, redirects, normalisation)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from relic_common import (
    canonical_origin,
    expires_iso,
    make_cookie,
    normalize_owned,
    normalize_shards,
    normalize_unlocked,
    parse_timestamp,
    validate_next,
)

ALLOWED = {"https://zamerel.github.io", "http://127.0.0.1:8765"}
PUBLIC = "https://api.example.com"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://Zamerel.GitHub.io/", "https://zamerel.github.io"),
        ("https://zamerel.github.io:443/path?q=1", "https://zamerel.github.io"),
        ("http://127.0.0.1:8765/", "http://127.0.0.1:8765"),
        ("HTTP://Example.COM:80", "http://example.com"),
        ("http://example.com:8080", "http://example.com:8080"),
        ("ftp://example.com", None),
        ("javascript:alert(1)", None),
        ("https://user:pass@example.com", None),
        ("https://", None),
        ("", None),
        ("not a url", None),
    ],
)
def test_canonical_origin(value: str, expected: str | None) -> None:
    assert canonical_origin(value) == expected


def test_canonical_origin_ignores_non_strings() -> None:
    assert canonical_origin(None) is None  # type: ignore[arg-type]
    assert canonical_origin(123) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/relics-app.html", "/relics-app.html"),
        ("/a?b=1#frag", "/a?b=1#frag"),
        ("https://zamerel.github.io/planner/", "https://zamerel.github.io/planner/"),
        ("http://127.0.0.1:8765/", "http://127.0.0.1:8765/"),
        ("  /trimmed  ", "/trimmed"),
    ],
)
def test_validate_next_allows_safe_targets(raw: str, expected: str) -> None:
    assert validate_next(raw, ALLOWED, PUBLIC) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "   ",
        "//evil.example/path",
        "https://evil.example/path",
        "https://zamerel.github.io.evil.example/",
        "https://zamerel.github.io@evil.example/",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "\\\\evil.example\\path",
        "/path\\with\\backslash",
        "/line\nbreak",
        "/null\x00byte",
        "http://127.0.0.1:9999/",
    ],
)
def test_validate_next_rejects_unsafe_targets(raw: str | None) -> None:
    assert validate_next(raw, ALLOWED, PUBLIC) == PUBLIC


def test_make_cookie_flags() -> None:
    secure = make_cookie("relic_session", "abc123", 60, True)
    assert "relic_session=abc123" in secure
    assert "HttpOnly" in secure
    assert "Secure" in secure
    assert "SameSite=None" in secure
    assert "Max-Age=60" in secure

    insecure = make_cookie("relic_session", "abc123", 60, False)
    assert "HttpOnly" in insecure
    assert "Secure" not in insecure
    assert "SameSite=Lax" in insecure

    cleared = make_cookie("relic_session", "", 0, True, clear=True)
    assert "Max-Age=0" in cleared


def test_timestamps_round_trip() -> None:
    now = parse_timestamp("2026-01-02T03:04:05Z")
    assert now == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert parse_timestamp("2026-01-02T03:04:05") == now
    assert parse_timestamp("garbage") is None
    assert parse_timestamp(None) is None

    expiry = parse_timestamp(expires_iso(120))
    assert expiry is not None
    assert timedelta(seconds=100) < expiry - datetime.now(UTC) <= timedelta(seconds=125)


def test_normalize_owned_shape_and_clamping() -> None:
    assert normalize_owned(None) == {}
    assert normalize_owned([]) == {}
    assert normalize_owned({"1": 3, "2": "5"}) == {"1": 3, "2": 5}
    assert normalize_owned({"owned": {"1": 99, "2": -4, "3": "bad"}}) == {"1": 6, "2": 0, "3": 0}
    assert normalize_owned({1: 2}) == {"1": 2}
    assert normalize_owned({"1": True}) == {"1": 1}


def test_normalize_owned_validation() -> None:
    assert normalize_owned({"1": 2}, valid_ids={"1", "2"}, max_entries=2) == {"1": 2}
    with pytest.raises(ValueError, match="Unknown relic id"):
        normalize_owned({"1": 2, "999": 0}, valid_ids={"1", "2"})
    with pytest.raises(ValueError, match="too many entries"):
        normalize_owned({"1": 0, "2": 0, "3": 0}, max_entries=2)


def test_normalize_shards_shape_and_validation() -> None:
    assert normalize_shards(None) == {}
    assert normalize_shards([]) == {}
    assert normalize_shards({"1": 15, "2": "3", "3": 0, "4": "bad"}) == {"1": 15, "2": 3}
    assert normalize_shards({"shards": {"1": 4}}) == {"1": 4}
    assert normalize_shards({"shards": {"1": 4}}, valid_ids={"1"}, max_entries=1) == {"1": 4}
    with pytest.raises(ValueError, match="Unknown relic id"):
        normalize_shards({"999": 1}, valid_ids={"1"})
    with pytest.raises(ValueError, match="too many entries"):
        normalize_shards({"1": 1, "2": 1}, max_entries=1)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("5", 5),
        (3, 3),
        (17.0, 17),
        (-10, 0),
        (999, 17),
        ("bad", 17),
        (None, 17),
        ({"x": 1}, 17),
    ],
)
def test_normalize_unlocked(raw: object, expected: int) -> None:
    assert normalize_unlocked(raw) == expected


def test_normalize_unlocked_custom_bounds() -> None:
    assert normalize_unlocked(30, maximum=10, default=5) == 10
    assert normalize_unlocked("bad", maximum=10, default=5) == 5
    assert normalize_unlocked(-1, maximum=10, default=5) == 0
