"""Runs the screenshot importer on every fixture and compares with test-results.json."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "light-collection.png": "Light",
    "test_2empty.png": "Light",
    "test_water_mixed.png": "Water",
    "test_cut.png": "Fire",
    "test1.png": "Light",
    # Regressions reported from real screenshots (Dark cases need the Dark icons in
    # outputs/relic-icon-cache, which the importer downloads on first use).
    "regress_light_purple_stars_coin.png": "Light",
    "regress_dark_eyepatch.png": "Dark",
    "regress_dark_shackles.png": "Dark",
    "regress_dark_eyepatch_first_slot.png": "Dark",
    "regress_dark_merged_cards.png": "Dark",
    # Background streaks / the "Epic" divider must not become phantom cards,
    # columns or rows.
    "regress_fire_phantom_column.png": "Fire",
    "regress_fire_epic_divider.png": "Fire",
}


def main() -> int:
    expected = json.loads((ROOT / "tests" / "test-results.json").read_text(encoding="utf-8"))
    failures = 0
    for filename, element in CASES.items():
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "result.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "import_relics_from_screenshot.py"),
                    str(ROOT / "tests" / "fixtures" / filename),
                    "--element",
                    element,
                    "--output",
                    str(output),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            if completed.returncode != 0:
                print(f"FAIL {filename}: importer error\n{completed.stderr}")
                failures += 1
                continue
            actual = json.loads(output.read_text(encoding="utf-8"))
            if actual != expected[filename]:
                print(f"FAIL {filename}: output differs from test-results.json")
                failures += 1
            else:
                print(f"PASS {filename}: {len(actual['relics'])} relics, {len(actual['empty_slot_numbers'])} empty, warnings={actual['warnings']}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
