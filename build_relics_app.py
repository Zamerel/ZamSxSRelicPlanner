"""Builds the local HTML app and its static GitHub Pages copy.

Run after scraper_relics.py:
    python build_relics_app.py [--max-pool N]

Writes outputs/relics-app.html (local icon cache + same-origin API served by
`python cloud_server.py --dev`) and docs/index.html (static: remote icons,
browser-only guest collection). Set PUBLIC_API_ORIGIN to the deployed Cloud Run
API URL to enable Discord login, server-side sync, and exact Python screenshot
recognition on GitHub Pages. The local page always uses a relative API origin.
All series are included by default; --max-pool N limits the build to a given
series pool, and --all-pools is kept as an alias for the default.

The page markup, CSS and browser JS live in app/ (index.template.html,
style.css, app.js) and are assembled here into one self-contained file.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
from string import Template


class JsTemplate(Template):
    """Template for app.js: uses '@' so JS ${...} template literals stay literal."""

    delimiter = "@"


ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "outputs"
INPUT = OUTPUT_DIR / "relics.json"
OUTPUT = OUTPUT_DIR / "relics-app.html"
PAGES_OUTPUT = ROOT / "docs" / "index.html"
ICON_CACHE = OUTPUT_DIR / "relic-icon-cache"
ELEMENT_ICONS = OUTPUT_DIR / "element-icons"
APP_DIR = ROOT / "app"
TEMPLATE = APP_DIR / "index.template.html"
STYLE = APP_DIR / "style.css"
STORAGE_JS = APP_DIR / "storage.js"
APP_JS = APP_DIR / "app.js"
ADVISOR_JS = ROOT / "advisor.js"
UNLOCK_ORDER_PATH = APP_DIR / "series-unlock-order.json"
DEFAULT_MAX_POOL = None  # every series is unlocked in the app by default


def load_unlock_order() -> list[dict]:
    """Loads the game unlock order (one entry per pullable series) from JSON."""
    records = json.loads(UNLOCK_ORDER_PATH.read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise ValueError(f"{UNLOCK_ORDER_PATH} must contain a JSON list")
    return records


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


def snapshot_date() -> str:
    """Date (UTC, YYYY-MM-DD) of the scraped data snapshot, or 'unknown'."""
    source = INPUT.parent / "relics-source.json"
    if not source.is_file():
        return "unknown"
    try:
        fetched = json.loads(source.read_text(encoding="utf-8")).get("fetched_at_utc")
    except (OSError, ValueError):
        return "unknown"
    return str(fetched)[:10] if fetched else "unknown"


def build_page(
    relics: list[dict],
    all_relics: list[dict],
    max_pool: int | None,
    *,
    use_icon_cache: bool,
    api_origin: str,
    snapshot: str,
) -> str:
    browser_data = [
        {key: relic.get(key, "") for key in (
            "id", "name", "quality", "element", "set_name", "pool_id", "pool_name",
            "map_name", "region_name", "calculated_stats", "calculated_stats_by_star",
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
        for path in ELEMENT_ICONS.glob("*.png")
        if path.stem.endswith(("-active", "-inactive"))
    }
    advisor_payload = load_advisor_payload(all_relics, max_pool)
    advisor_data = json.dumps(advisor_payload, separators=(",", ":")).replace("<", "\\u003c")
    advisor_js = ADVISOR_JS.read_text(encoding="utf-8")
    app_js = JsTemplate(APP_JS.read_text(encoding="utf-8")).substitute(
        ELEMENT_ICONS=json.dumps(element_icons),
        UNLOCK_ORDER=json.dumps(load_unlock_order(), ensure_ascii=False).replace("<", "\\u003c"),
        API_ORIGIN=json.dumps(api_origin),
    )
    storage_js = STORAGE_JS.read_text(encoding="utf-8")
    script = storage_js + "\n" + advisor_js + "\n" + app_js
    page = Template(TEMPLATE.read_text(encoding="utf-8"))
    return page.substitute(
        STYLE=STYLE.read_text(encoding="utf-8"),
        SCRIPT=script,
        DATA=data,
        ADVISOR_DATA=advisor_data,
        SNAPSHOT_DATE=snapshot,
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
    snapshot = snapshot_date()

    local_page = build_page(
        relics, all_relics, max_pool,
        use_icon_cache=True, api_origin="", snapshot=snapshot,
    )
    pages_page = build_page(
        relics, all_relics, max_pool,
        use_icon_cache=False, api_origin=api_origin, snapshot=snapshot,
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(local_page)
    PAGES_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with PAGES_OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(pages_page)
    pool_scope = "all" if max_pool is None else f"<= {max_pool}"
    print(f"Created: {OUTPUT} ({len(relics)} relics, pools {pool_scope})")
    print(f"Created: {PAGES_OUTPUT} (static GitHub Pages copy)")
    print(f"Pages API origin: {api_origin or 'same origin (local server)'}")
    print("Local page API origin: same origin (`python cloud_server.py --dev`)")


if __name__ == "__main__":
    main()
