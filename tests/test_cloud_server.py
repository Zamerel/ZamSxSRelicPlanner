"""Tests for cloud_server.py: storage helpers, validation and HTTP endpoints.

Firestore is replaced by a tiny in-memory fake, so no cloud credentials or
network access are required.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from http import HTTPStatus
from pathlib import Path

import pytest
from PIL import Image

import cloud_server as cs


class FakeSnapshot:
    def __init__(self, data: dict | None) -> None:
        self._data = data

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict | None:
        return dict(self._data) if self._data is not None else None


class FakeDocument:
    def __init__(self) -> None:
        self.data: dict | None = None

    @property
    def exists(self) -> bool:
        return self.data is not None

    def get(self, transaction: object = None) -> FakeSnapshot:
        return FakeSnapshot(self.data)

    def set(self, payload: dict, merge: bool = False) -> None:
        if merge and self.data is not None:
            self.data = {**self.data, **payload}
        else:
            self.data = dict(payload)

    def delete(self) -> None:
        self.data = None


class FakeCollection:
    def __init__(self) -> None:
        self.documents: dict[str, FakeDocument] = {}

    def document(self, key: str) -> FakeDocument:
        return self.documents.setdefault(key, FakeDocument())


class FakeDB:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}

    def collection(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection())


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> FakeDB:
    db = FakeDB()
    monkeypatch.setattr(cs, "DEV_MODE", False)
    monkeypatch.setattr(cs, "firestore_db", lambda: db)
    return db


def test_upsert_user_preserves_created_at(fake_db: FakeDB) -> None:
    users = fake_db.collection("users")
    users.document("1").set({"username": "old", "created_at": "2020-01-01T00:00:00+00:00"})
    cs.upsert_user("1", "new", "New Name")
    stored = fake_db.collection("users").document("1").data
    assert stored is not None
    assert stored["username"] == "new"
    assert stored["display_name"] == "New Name"
    assert stored["created_at"] == "2020-01-01T00:00:00+00:00"
    assert stored["updated_at"] != "2020-01-01T00:00:00+00:00"

    cs.upsert_user("2", "fresh", "Fresh")
    created = fake_db.collection("users").document("2").data
    assert created is not None
    assert created["created_at"] == created["updated_at"]


def test_session_tokens_are_stored_hashed_with_expiry(fake_db: FakeDB) -> None:
    token = "super-secret-session-token"
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    cs.upsert_user("42", "alice", "Alice")
    cs.create_session(token, "42")

    sessions = fake_db.collection("sessions")
    assert set(sessions.documents) == {token_hash}
    assert token not in sessions.documents
    record = sessions.document(token_hash).data
    assert record is not None
    assert record["discord_id"] == "42"
    assert cs.parse_timestamp(record["expires_at"]) is not None

    user = cs.session_user(token)
    assert user == {"id": "42", "username": "alice", "display_name": "Alice"}
    assert cs.session_user("wrong-token") is None

    cs.delete_session(token)
    assert cs.session_user(token) is None

    # Expired sessions are rejected and removed on read.
    cs.create_session(token, "42")
    expired = sessions.document(token_hash)
    assert expired.data is not None
    expired.data["expires_at"] = "2000-01-01T00:00:00+00:00"
    assert cs.session_user(token) is None
    assert not expired.exists


def test_session_user_missing_profile_is_rejected(fake_db: FakeDB) -> None:
    token = "token-without-user"
    cs.create_session(token, "99")
    assert cs.session_user(token) is None
    assert not fake_db.collection("sessions").document(cs.hash_session_token(token)).exists


def test_client_ip_uses_rightmost_forwarded_address() -> None:
    assert cs.client_ip_from_headers("203.0.113.9, 198.51.100.4", "127.0.0.1") == "198.51.100.4"
    assert cs.client_ip_from_headers(" 198.51.100.4 , ", "127.0.0.1") == "198.51.100.4"
    assert cs.client_ip_from_headers("", "127.0.0.1") == "127.0.0.1"
    assert cs.client_ip_from_headers(" , ", "127.0.0.1") == "127.0.0.1"


def test_sliding_window_rate_limiter() -> None:
    limiter = cs.SlidingWindowRateLimiter(limit=2, window_seconds=10)
    assert limiter.allow("a", now=0.0)
    assert limiter.allow("a", now=1.0)
    assert not limiter.allow("a", now=2.0)
    assert limiter.allow("b", now=2.0)
    assert limiter.allow("a", now=11.0)
    limiter.reset()
    assert limiter.allow("a", now=11.0)


def png_bytes(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (255, 0, 0)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_validate_screenshot_bytes_accepts_normal_image() -> None:
    assert cs.validate_screenshot_bytes(png_bytes(10, 20)) == (10, 20)


def test_validate_screenshot_bytes_rejects_invalid_and_oversized(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="not a valid image"):
        cs.validate_screenshot_bytes(b"not an image")
    with pytest.raises(ValueError, match="valid image"):
        cs.validate_screenshot_bytes(b"")

    with pytest.raises(ValueError, match="dimensions"):
        cs.validate_screenshot_bytes(png_bytes(cs.MAX_SCREENSHOT_DIMENSION + 1, 1))

    monkeypatch.setattr(cs, "MAX_SCREENSHOT_PIXELS", 50)
    with pytest.raises(ValueError, match="too many pixels"):
        cs.validate_screenshot_bytes(png_bytes(10, 10))


def test_collection_payload_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs, "known_relic_ids", lambda: frozenset({"1", "2"}))
    owned, shards, unlocked = cs.validated_collection_payload(
        {"owned": {"1": 3, "2": "9"}, "shards": {"1": 15, "2": 0}, "unlocked": 5}
    )
    assert owned == {"1": 3, "2": 6}
    assert shards == {"1": 15}
    assert unlocked == 5

    # Older clients omit shards; callers preserve the stored shard inventory.
    owned, shards, unlocked = cs.validated_collection_payload({"owned": {"1": 3}, "unlocked": 4})
    assert owned == {"1": 3}
    assert shards is None
    assert unlocked == 4

    with pytest.raises(ValueError, match="Unknown relic id"):
        cs.validated_collection_payload({"owned": {"1": 3, "999": 0}})
    with pytest.raises(ValueError, match="Unknown relic id"):
        cs.validated_collection_payload({"owned": {"1": 3}, "shards": {"999": 1}})

    monkeypatch.setattr(cs, "MAX_OWNED_ENTRIES", 2)
    with pytest.raises(ValueError, match="too many entries"):
        cs.validated_collection_payload({"owned": {"1": 0, "2": 0, "3": 0}})
    with pytest.raises(ValueError, match="too many entries"):
        cs.validated_collection_payload({"owned": {"1": 0}, "shards": {"1": 1, "2": 1, "3": 1}})


def test_dev_collection_conditional_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs, "DEV_MODE", True)
    monkeypatch.setattr(cs, "DEV_COLLECTION_PATH", tmp_path / "collection.json")
    first = cs.dev_write_collection({"1": 2}, {"1": 7}, 4)
    assert cs.dev_read_collection() == ({"1": 2}, {"1": 7}, True, first, 4)

    # Omitting shards (an older client) keeps the existing shard inventory.
    second = cs.dev_write_collection({"1": 3}, None, 5, expected=first)
    assert cs.dev_read_collection() == ({"1": 3}, {"1": 7}, True, second, 5)

    with pytest.raises(cs.CollectionConflict) as excinfo:
        cs.dev_write_collection({"1": 4}, {"1": 0}, 6, expected=first)
    conflict = excinfo.value
    assert conflict.exists is True
    assert conflict.owned == {"1": 3}
    assert conflict.shards == {"1": 7}
    assert conflict.updated_at == second
    assert conflict.unlocked == 5

    # Collections written before shards existed still load with an empty map.
    (tmp_path / "collection.json").write_text(
        json.dumps({"owned": {"1": 2}, "unlocked": 3, "updated_at": second}),
        encoding="utf-8",
    )
    assert cs.dev_read_collection() == ({"1": 2}, {}, True, second, 3)


def test_account_collection_conditional_write_firestore(
    fake_db: FakeDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cs, "known_relic_ids", lambda: None)
    owned, shards, first, unlocked = cs.write_account_collection(
        "7", {"owned": {"1": 2}, "shards": {"1": 9}, "unlocked": 3}
    )
    assert (owned, shards, unlocked) == ({"1": 2}, {"1": 9}, 3)
    read = cs.read_account_collection("7")
    assert read == ({"1": 2}, {"1": 9}, True, first, 3)

    # An older client without shards updates stars/unlocked but keeps shards.
    _, shards, second, _ = cs.write_account_collection(
        "7", {"owned": {"1": 4}, "unlocked": 4}, expected_updated_at=first
    )
    assert shards == {"1": 9}
    assert cs.read_account_collection("7") == ({"1": 4}, {"1": 9}, True, second, 4)

    with pytest.raises(cs.CollectionConflict) as excinfo:
        cs.write_account_collection(
            "7", {"owned": {"1": 5}, "shards": {"1": 1}, "unlocked": 4}, expected_updated_at=first
        )
    assert excinfo.value.updated_at == second
    assert excinfo.value.owned == {"1": 4}
    assert excinfo.value.shards == {"1": 9}


# --------------------------------------------------------------------- HTTP layer


@contextmanager
def run_server():
    server = cs.ThreadingHTTPServer(("127.0.0.1", 0), cs.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def request_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def test_health_and_collection_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs, "DEV_MODE", True)
    monkeypatch.setattr(cs, "DEV_COLLECTION_PATH", tmp_path / "collection.json")
    monkeypatch.setattr(cs, "known_relic_ids", lambda: None)
    with run_server() as base:
        status, body = request_json(f"{base}/api/health")
        assert status == 200 and body["ok"] is True
        assert body["dev_mode"] is True

        status, body = request_json(f"{base}/api/collection")
        assert status == 200
        assert body["owned"] == {} and body["exists"] is False

        write_headers = {"X-Requested-With": "RelicApp", "Origin": "http://127.0.0.1:8765"}
        status, body = request_json(
            f"{base}/api/collection",
            method="POST",
            payload={"owned": {"10": 2}, "shards": {"10": 5}, "unlocked": 4},
            headers=write_headers,
        )
        assert status == 200
        assert body["owned"] == {"10": 2}
        assert body["shards"] == {"10": 5}
        assert body["unlocked"] == 4
        assert body["updated_at"]

        status, body = request_json(f"{base}/api/collection")
        assert body["owned"] == {"10": 2} and body["unlocked"] == 4
        assert body["shards"] == {"10": 5}


def test_post_requires_custom_header_and_allowed_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cs, "DEV_MODE", True)
    monkeypatch.setattr(cs, "DEV_COLLECTION_PATH", tmp_path / "collection.json")
    with run_server() as base:
        status, body = request_json(f"{base}/api/collection", method="POST", payload={"owned": {}})
        assert status == 403
        assert "X-Requested-With" in body["error"]

        status, body = request_json(
            f"{base}/api/collection",
            method="POST",
            payload={"owned": {}},
            headers={"X-Requested-With": "RelicApp", "Origin": "https://evil.example"},
        )
        assert status == 403
        assert "Origin" in body["error"]

        # Same-origin requests work on any local port (dev server default).
        status, body = request_json(
            f"{base}/api/collection",
            method="POST",
            payload={"owned": {}},
            headers={"X-Requested-With": "RelicApp", "Origin": base},
        )
        assert status == 200


def test_internal_errors_do_not_leak_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(cs, "DEV_MODE", True)
    monkeypatch.setattr(cs, "DEV_COLLECTION_PATH", tmp_path / "collection.json")

    def broken_read() -> tuple[dict[str, int], bool, str | None, int]:
        raise RuntimeError("super secret database details")

    monkeypatch.setattr(cs, "dev_read_collection", broken_read)
    with run_server() as base, caplog.at_level("ERROR", logger="relic_cloud_api"):
        status, body = request_json(f"{base}/api/collection")
    assert status == 500
    assert body == {"error": "Internal server error"}
    assert "super secret database details" in caplog.text


def test_screenshot_endpoint_requires_auth_and_enforces_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = {"X-Requested-With": "RelicApp"}
    monkeypatch.setattr(cs, "REQUIRE_SCREENSHOT_AUTH", True)
    monkeypatch.setattr(cs, "DEV_MODE", False)
    monkeypatch.setattr(cs, "session_user", lambda token: None)
    with run_server() as base:
        status, body = request_json(
            f"{base}/api/import-screenshot",
            method="POST",
            payload={"element": "Light", "image": "data:image/png;base64,AAAA"},
            headers=headers,
        )
        assert status == 401
        assert "Sign in" in body["error"]

    monkeypatch.setattr(cs, "DEV_MODE", True)
    monkeypatch.setattr(cs, "SCREENSHOT_LIMITER", cs.SlidingWindowRateLimiter(limit=2, window_seconds=60))
    with run_server() as base:
        status, body = request_json(
            f"{base}/api/import-screenshot",
            method="POST",
            payload={"element": "Unknown", "image": "AAAA"},
            headers=headers,
        )
        assert status == 400 and "Unsupported element" in body["error"]

        status, body = request_json(
            f"{base}/api/import-screenshot",
            method="POST",
            payload={"element": "Light", "image": "not-base64!!"},
            headers=headers,
        )
        assert status == 400 and "base64" in body["error"]

        # The third request within the window is rate-limited before validation.
        status, body = request_json(
            f"{base}/api/import-screenshot",
            method="POST",
            payload={"element": "Light", "image": "AAAA"},
            headers=headers,
        )
        assert status == 429
        assert "Too many" in body["error"]


def test_screenshot_endpoint_rejects_bad_image_before_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cs, "DEV_MODE", True)
    monkeypatch.setattr(cs, "SCREENSHOT_LIMITER", cs.SlidingWindowRateLimiter(limit=10, window_seconds=60))
    encoded = base64.b64encode(b"definitely not a png").decode("ascii")
    with run_server() as base:
        status, body = request_json(
            f"{base}/api/import-screenshot",
            method="POST",
            payload={"element": "Light", "image": encoded},
            headers={"X-Requested-With": "RelicApp"},
        )
    assert status == 400
    assert "valid image" in body["error"]


def test_serve_static_in_dev_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    html = tmp_path / "relics-app.html"
    html.write_text("<h1>Local app</h1>", encoding="utf-8")
    monkeypatch.setattr(cs, "DEV_MODE", True)
    monkeypatch.setattr(cs, "OUTPUT", tmp_path)
    with run_server() as base:
        with urllib.request.urlopen(f"{base}/relics-app.html", timeout=5) as response:
            assert response.status == HTTPStatus.OK
            assert response.read().decode("utf-8") == "<h1>Local app</h1>"
        request = urllib.request.Request(f"{base}/../secret.txt")
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("path traversal should not be served")
        except urllib.error.HTTPError as error:
            assert error.code == 404
