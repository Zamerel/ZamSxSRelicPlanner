"""Builds the local HTML app and its static GitHub Pages copy.

Run after scraper_relics.py:
    python build_relics_app.py [--max-pool N]

Writes outputs/relics-app.html (local icon cache + local server API) and
docs/index.html (static: remote icons, browser-only guest collection). Set
PUBLIC_API_ORIGIN to the deployed Cloud Run API URL to enable Discord login,
server-side sync, and exact Python screenshot recognition on GitHub Pages.
The local page always uses a relative API origin. All series are included by default;
--max-pool N limits the build to a given series pool, and --all-pools is kept
as an alias for the default.

The page markup, CSS and browser JS live in app/ (index.template.html,
style.css, app.js) and are assembled here into one self-contained file.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path


INPUT = Path("outputs/relics.json")
OUTPUT = Path("outputs/relics-app.html")
PAGES_OUTPUT = Path("docs/index.html")
ICON_CACHE = Path("outputs/relic-icon-cache")
APP_DIR = Path(__file__).with_name("app")
TEMPLATE = APP_DIR / "index.template.html"
STYLE = APP_DIR / "style.css"
APP_JS = APP_DIR / "app.js"
ADVISOR_JS = Path(__file__).with_name("advisor.js")
DEFAULT_MAX_POOL = None  # every series is unlocked in the app by default

# Game unlock order: one entry per pullable series (map + series name from the
# screenshots). Sorted by pool_id, which is the order the game unlocks them.
SERIES_UNLOCK_ORDER = [
    (11, "Verdantglade", "Sylvan Relics"),
    (21, "Cinder Ridge", "Machina Trove"),
    (31, "Aqualis", "Ukiyo Tales"),
    (41, "Loong Haven", "Celestial Crafts"),
    (42, "Loong Haven", "Ethereal Oracle"),
    (51, "Aethyris", "Aurora Pact"),
    (52, "Aethyris", "Starfall Covenant"),
    (53, "Aethyris", "Gloomlit Tenet"),
    (61, "Harpadia", "Jocular Feast"),
    (62, "Harpadia", "Absurd Comedy"),
    (63, "Harpadia", "Wondrous Musing"),
    (71, "Ignis", "Frostfire Waltz"),
    (72, "Ignis", "Frostfire Rhapsody"),
    (73, "Ignis", "Equilibrium Axiom"),
    (81, "Aeperis", "Prismatic Radiance"),
    (82, "Aeperis", "Everlasting Covenant"),
    (83, "Aeperis", "Hallowed Verses"),
]

# Label prefix for each series: S1 covers the three one-series maps, then each
# later map is one stage. Individual series still get their own selector option.
STAGE_RANGES = (
    (11, 31, "S1"),
    (41, 42, "S2"),
    (51, 53, "S3"),
    (61, 63, "S4"),
    (71, 73, "S5"),
    (81, 83, "S6"),
)


def stage_label(pool_id: int) -> str:
    """Unlock stage label (S1-S6) for a series pool."""
    for low, high, label in STAGE_RANGES:
        if low <= pool_id <= high:
            return label
    return f"S{pool_id}"


def load_advisor_payload(all_relics: list[dict], max_pool: int | None) -> dict | None:
    """Power data for the in-page pull advisor; None (advisor disabled) if the source is missing."""
    source = INPUT.parent / "relics-source.json"
    if not source.is_file():
        print(f"Pull advisor disabled: {source} not found (run scraper_relics.py).")
        return None
    import pull_advisor

    data = json.loads(source.read_text(encoding="utf-8"))["data"]
    set_file = INPUT.parent / "set-bonuses.json"
    set_records = json.loads(set_file.read_text(encoding="utf-8")) if set_file.is_file() else []
    return pull_advisor.advisor_payload(all_relics, data, set_records, max_pool=max_pool)


def build_page(
    relics: list[dict],
    all_relics: list[dict],
    max_pool: int | None,
    *,
    use_icon_cache: bool,
    api_origin: str,
) -> str:
    browser_data = [
        {key: relic.get(key, "") for key in (
            "id", "name", "quality", "element", "set_name", "pool_id", "pool_name",
            "map_name", "calculated_stats", "calculated_stats_by_star",
        )}
        for relic in relics
    ]
    for relic in browser_data:
        cached_icon = ICON_CACHE / f"{relic['id']}.webp"
        relic["image_url"] = (
            f"relic-icon-cache/{relic['id']}.webp"
            if use_icon_cache and cached_icon.is_file()
            else f"https://www.purrwikimania.com/assets/relics/{relic['id']}.webp"
        )
    data = json.dumps(browser_data, ensure_ascii=False).replace("<", "\\u003c")
    element_icons = {
        path.stem: f"data:image/png;base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"
        for path in Path("outputs/element-icons").glob("*.png")
        if path.stem.endswith(("-active", "-inactive"))
    }
    advisor_payload = load_advisor_payload(all_relics, max_pool)
    advisor_data = json.dumps(advisor_payload, separators=(",", ":")).replace("<", "\\u003c")
    advisor_js = ADVISOR_JS.read_text(encoding="utf-8")
    app_js = APP_JS.read_text(encoding="utf-8")
    script = advisor_js + "\n" + app_js
    unlock_data = json.dumps(
        [{"id": pool, "stage": stage_label(pool), "map": map_name, "name": series_name}
         for pool, map_name, series_name in SERIES_UNLOCK_ORDER],
        ensure_ascii=False,
    ).replace("<", "\\u003c")
    return (
        TEMPLATE.read_text(encoding="utf-8")
        .replace("{{STYLE}}", STYLE.read_text(encoding="utf-8"))
        .replace("{{SCRIPT}}", script)
        .replace("__DATA__", data)
        .replace("__ELEMENT_ICONS__", json.dumps(element_icons))
        .replace("__ADVISOR_DATA__", advisor_data)
        .replace("__UNLOCK_ORDER__", unlock_data)
        .replace("__API_ORIGIN__", json.dumps(api_origin))
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Builds the local relics HTML app and the Pages copy.")
    parser.add_argument("--max-pool", type=int, default=DEFAULT_MAX_POOL, help="highest relic series pool to include (default: all)")
    parser.add_argument("--all-pools", action="store_true", help="include every relic series (default)")
    args = parser.parse_args()
    max_pool = None if args.all_pools else args.max_pool
    api_origin = os.environ.get("PUBLIC_API_ORIGIN", "").rstrip("/")

    all_relics = json.loads(INPUT.read_text(encoding="utf-8"))
    relics = all_relics if max_pool is None else [
        relic for relic in all_relics
        if not relic.get("pool_id") or int(relic["pool_id"]) <= max_pool
    ]

    local_page = build_page(
        relics, all_relics, max_pool,
        use_icon_cache=True, api_origin="",
    )
    pages_page = build_page(
        relics, all_relics, max_pool,
        use_icon_cache=False, api_origin=api_origin,
    )
    with OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(local_page)
    PAGES_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with PAGES_OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(pages_page)
    pool_scope = "all" if max_pool is None else f"<= {max_pool}"
    print(f"Created: {OUTPUT} ({len(relics)} relics, pools {pool_scope})")
    print(f"Created: {PAGES_OUTPUT} (static GitHub Pages copy)")
    print(f"Pages API origin: {api_origin or 'same origin (local server)'}")
    print("Local page API origin: same origin (local development server, not tracked in this repo)")


if __name__ == "__main__":
    main()