"""Frontend/build tests: safe storage helpers and the assembled page.

Node is used for the JavaScript unit check and syntax validation. When Node is
not installed those checks are skipped (the CI Tests workflow installs Node 20).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

import build_relics_app as build

ROOT = Path(__file__).resolve().parents[1]
STORAGE_JS = ROOT / "app" / "storage.js"


def test_safe_storage_handles_corrupt_and_unavailable_storage() -> None:
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = r"""
const assert = require('node:assert/strict');
const {createSafeStorage} = require(process.argv[1]);

const data = new Map([['good', '{"1": 3}'], ['corrupt', '{oops'], ['array', '[1,2]'], ['null', 'null'], ['text', 'hello']]);
const reads = {
  getItem(key) { return data.has(key) ? data.get(key) : null; },
  setItem(key, value) { data.set(key, value); },
};
const storage = createSafeStorage(() => reads);
assert.deepEqual(storage.readStoredObject('missing', {fallback: true}), {fallback: true});
assert.deepEqual(storage.readStoredObject('good', {}), {'1': 3});
assert.deepEqual(storage.readStoredObject('corrupt', {fallback: true}), {fallback: true});
assert.deepEqual(storage.readStoredObject('array', {fallback: true}), {fallback: true});
assert.deepEqual(storage.readStoredObject('null', {fallback: true}), {fallback: true});
assert.equal(storage.readStored('text'), 'hello');
storage.writeStored('saved', 'value');
assert.equal(reads.getItem('saved'), 'value');

const throwing = createSafeStorage(() => ({
  getItem() { throw new Error('denied'); },
  setItem() { throw new Error('quota'); },
}));
assert.equal(throwing.readStored('x', 'fallback'), 'fallback');
assert.deepEqual(throwing.readStoredObject('x', {fallback: true}), {fallback: true});
assert.doesNotThrow(() => throwing.writeStored('x', 'y'));

const noStorage = createSafeStorage(() => { throw new Error('blocked'); });
assert.equal(noStorage.readStored('x', 'fallback'), 'fallback');
assert.doesNotThrow(() => noStorage.writeStored('x', 'y'));

const nullStorage = createSafeStorage(() => null);
assert.equal(nullStorage.readStored('x', 'fallback'), 'fallback');
assert.doesNotThrow(() => nullStorage.writeStored('x', 'y'));
"""
    completed = subprocess.run(
        ["node", "-e", script, str(STORAGE_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_snapshot_date_reads_scraped_timestamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build, "INPUT", tmp_path / "relics.json")
    assert build.snapshot_date() == "unknown"
    (tmp_path / "relics-source.json").write_text(
        json.dumps({"fetched_at_utc": "2026-02-03T12:00:00Z"}),
        encoding="utf-8",
    )
    assert build.snapshot_date() == "2026-02-03"
    (tmp_path / "relics-source.json").write_text("{broken", encoding="utf-8")
    assert build.snapshot_date() == "unknown"


def test_unlock_order_is_json_single_entry_per_series() -> None:
    records = build.load_unlock_order()
    ids = [int(item["id"]) for item in records]
    assert len(ids) == len(set(ids)) == 17
    assert ids == sorted(ids)
    assert all({"id", "stage", "map", "name"} <= set(item) for item in records)


def test_built_page_substitutes_templates_and_embeds_current_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    icon_cache = tmp_path / "icons"
    icon_cache.mkdir()
    (icon_cache / "1.webp").write_bytes(b"icon")
    monkeypatch.setattr(build, "ICON_CACHE", icon_cache)
    monkeypatch.setattr(build, "load_advisor_payload", lambda all_relics, max_pool: {"ok": True})
    relics = [
        {
            "id": 1,
            "name": "Alpha",
            "quality": "Gold",
            "element": "Light",
            "set_name": "Set",
            "pool_id": 11,
            "pool_name": "Series",
            "map_name": "Map",
            "calculated_stats": {},
            "calculated_stats_by_star": {},
        },
        {"id": 2, "name": "Beta", "quality": "Blue", "element": "Light"},
    ]
    html = build.build_page(
        relics,
        relics,
        None,
        use_icon_cache=True,
        api_origin="",
        snapshot="2026-02-03",
    )
    assert "Relic Planner" in html
    assert "unofficial" in html
    assert "2026-02-03" in html
    assert "relic-icon-cache/1.webp" in html
    assert "https://www.purrwikimania.com/assets/relics/2.webp" in html
    for marker in ("${STYLE}", "${DATA}", "${ADVISOR_DATA}", "${SCRIPT}", "${SNAPSHOT_DATE}",
                   "@{ELEMENT_ICONS}", "@{UNLOCK_ORDER}", "@{API_ORIGIN}"):
        assert marker not in html
    assert "@{" not in html
    assert "alert(" not in html
    assert "createSafeStorage" in html
    assert "aria-disabled" in html
    assert "estimated score" in html
    assert 'id="pull-counts"' in html
    assert "Planned pulls" in html
    if shutil.which("node"):
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
        assert scripts, "expected an inline script block"
        with tempfile.TemporaryDirectory() as temporary:
            script_path = Path(temporary) / "page.js"
            script_path.write_text(scripts[-1], encoding="utf-8")
            completed = subprocess.run(
                ["node", "--check", str(script_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert completed.returncode == 0, completed.stderr
