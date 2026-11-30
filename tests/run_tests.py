"""Runs the screenshot importer on every fixture and compares with the stored results.

    python tests/run_tests.py           # default (fast) mode  -> tests/test-results.json
    python tests/run_tests.py --exact   # full-resolution pre-screening -> tests/test-results.exact.json
    python tests/run_tests.py --update  # rewrite the stored results of the selected mode

--exact reproduces the original full-resolution shortlist (RELIC_PRESCREEN_SCALE=1); the
default mode pre-screens candidates at half resolution, which is ~35-45% faster.
"""

from __future__ import annotations

import json
import os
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
    # The pale purple epic glow around the first card (screenshot edge) must not
    # outvote the real purple border (Blue misclassification) or shift the star
    # strip of the glow-inflated box.
    "regress_light_epic_glow_first_slot.png": "Light",
}


def main() -> int:
    exact = "--exact" in sys.argv
    update = "--update" in sys.argv
    results_path = ROOT / "tests" / ("test-results.exact.json" if exact else "test-results.json")
    expected = {} if update else json.loads(results_path.read_text(encoding="utf-8"))
    environment = dict(os.environ)
    if exact:
        environment["RELIC_PRESCREEN_SCALE"] = "1"
    else:
        environment.pop("RELIC_PRESCREEN_SCALE", None)
    stored: dict = {}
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
                env=environment,
            )
            if completed.returncode != 0:
                print(f"FAIL {filename}: importer error\n{completed.stderr}")
                failures += 1
                continue
            actual = json.loads(output.read_text(encoding="utf-8"))
            stored[filename] = actual
            if update:
                print(f"UPDATED {filename}: {len(actual['relics'])} relics")
            elif actual != expected[filename]:
                print(f"FAIL {filename}: output differs from test-results.json")
                failures += 1
            else:
                print(f"PASS {filename}: {len(actual['relics'])} relics, {len(actual['empty_slot_numbers'])} empty, warnings={actual['warnings']}")
    if update and not failures:
        results_path.write_text(json.dumps(stored, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {results_path.name}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
