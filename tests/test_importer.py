"""Screenshot importer tests: unit checks plus fixture regression metrics.

The fixture regression suite runs the real recognizer on all 13 screenshots and
compares the recognized slot/id/stars triples, empty slots, slot layout and
warnings with ``tests/fixtures/expected-results.json``. Confidence numbers are
not compared verbatim so algorithm improvements do not require a char-for-char
snapshot update. The 1102 icons for Light/Dark/Fire/Water live in
``tests/fixtures/relic-icons`` so the suite runs offline.

    python -m pytest tests/test_importer.py
    UPDATE_FIXTURES=1 python -m pytest tests/test_importer.py   # rewrite baseline
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from PIL import Image

import import_relics_from_screenshot as importer

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
ICONS = FIXTURES / "relic-icons"
EXPECTED_PATH = FIXTURES / "expected-results.json"

CASES = {
    "light-collection.png": "Light",
    "test_2empty.png": "Light",
    "test_water_mixed.png": "Water",
    "test_cut.png": "Fire",
    "test1.png": "Light",
    # Regressions reported from real screenshots.
    "regress_light_purple_stars_coin.png": "Light",
    "regress_dark_eyepatch.png": "Dark",
    "regress_dark_shackles.png": "Dark",
    "regress_dark_eyepatch_first_slot.png": "Dark",
    "regress_dark_merged_cards.png": "Dark",
    # Background streaks / the "Epic" divider must not become phantom cards.
    "regress_fire_phantom_column.png": "Fire",
    "regress_fire_epic_divider.png": "Fire",
    # Pale epic glow around the first card must not shift its star strip.
    "regress_light_epic_glow_first_slot.png": "Light",
}


def slim_result(result: dict) -> dict:
    return {
        "empty_slot_numbers": result["empty_slot_numbers"],
        "warnings": result["warnings"],
        "bottom_row_slots": result["bottom_row_slots"],
        "relics": [
            {"slot": item["slot"], "id": item["id"], "stars": item["stars"]}
            for item in result["relics"]
        ],
        "slots": [
            {
                "slot": slot["slot"],
                "empty": slot["empty"],
                "id": slot.get("id"),
                "stars": slot.get("stars"),
            }
            for slot in result["slots"]
        ],
    }


def load_expected() -> dict:
    return json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))


def run_importer(filename: str, element: str, *, exact: bool) -> dict:
    env = dict(os.environ)
    env["RELIC_ICON_CACHE_DIR"] = str(ICONS)
    if exact:
        env["RELIC_PRESCREEN_SCALE"] = "1"
    else:
        env.pop("RELIC_PRESCREEN_SCALE", None)
    with tempfile.TemporaryDirectory() as temporary:
        output_path = Path(temporary) / "result.json"
        completed = subprocess.run(
            [
                sys.executable,
                str(ROOT / "import_relics_from_screenshot.py"),
                str(FIXTURES / filename),
                "--element",
                element,
                "--output",
                str(output_path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if completed.returncode != 0:
            pytest.fail(f"importer failed for {filename}:\n{completed.stderr}")
        return json.loads(output_path.read_text(encoding="utf-8"))


def test_asset_paths_are_absolute_and_env_overridable(monkeypatch: pytest.MonkeyPatch) -> None:
    assert importer.ROOT.is_absolute()
    assert importer.DATA_PATH.is_absolute()
    assert importer.CACHE_DIR.is_absolute()
    monkeypatch.setenv("RELIC_DATA_PATH", "custom/data.json")
    assert importer._asset_path("RELIC_DATA_PATH", Path("/default")) == importer.ROOT / "custom/data.json"
    absolute = importer.ROOT / "other.json"
    monkeypatch.setenv("RELIC_DATA_PATH", str(absolute))
    assert importer._asset_path("RELIC_DATA_PATH", Path("/default")) == absolute
    monkeypatch.setenv("RELIC_DATA_PATH", "")
    assert importer._asset_path("RELIC_DATA_PATH", Path("/default")) == Path("/default")


def test_validate_image_dimensions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    valid = tmp_path / "valid.png"
    Image.new("RGB", (20, 10), (1, 2, 3)).save(valid)
    assert importer.validate_image_dimensions(valid) == (20, 10)

    invalid = tmp_path / "invalid.png"
    invalid.write_bytes(b"not an image")
    with pytest.raises(ValueError, match="Unable to read"):
        importer.validate_image_dimensions(invalid)

    wide = tmp_path / "wide.png"
    Image.new("RGB", (importer.MAX_IMAGE_DIMENSION + 1, 1), (0, 0, 0)).save(wide)
    with pytest.raises(ValueError, match="exceed"):
        importer.validate_image_dimensions(wide)

    monkeypatch.setattr(importer, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(ValueError, match="too many pixels"):
        importer.validate_image_dimensions(valid)


def test_safe_download_logs_failure(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def broken(relic_id: int) -> Path:
        raise OSError("network down")

    monkeypatch.setattr(importer, "download_icon", broken)
    assert importer._safe_download(123) is False
    assert "failed to download icon 123" in capsys.readouterr().err


@pytest.mark.parametrize(("filename", "element"), list(CASES.items()))
def test_fixture_recognition(filename: str, element: str) -> None:
    expected = load_expected()
    actual = slim_result(run_importer(filename, element, exact=False))
    if os.environ.get("UPDATE_FIXTURES") == "1":
        expected[filename] = actual
        EXPECTED_PATH.write_text(json.dumps(expected, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    baseline = expected[filename]
    expected_ids = {(r["slot"], r["id"], r["stars"]) for r in baseline["relics"]}
    actual_ids = {(r["slot"], r["id"], r["stars"]) for r in actual["relics"]}
    matched = len(expected_ids & actual_ids)
    assert actual == baseline, (
        f"{filename}: {matched}/{len(expected_ids)} relics matched; "
        f"expected {len(expected_ids)} relics, got {len(actual_ids)}"
    )


def test_exact_prescreen_mode_still_matches() -> None:
    filename = "light-collection.png"
    expected = load_expected()[filename]
    actual = slim_result(run_importer(filename, CASES[filename], exact=True))
    assert actual == expected
