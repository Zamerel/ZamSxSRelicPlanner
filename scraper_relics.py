"""Downloads relic data from Purrwikimania and writes the JSON files used by the app.

No third-party libraries are required. The script also writes a CSV export and
the full source snapshot used by the pull advisor.

Run: python scraper_relics.py --level 16 --stars 0
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

PAGE_URL = "https://www.purrwikimania.com/relics"
USER_AGENT = "Mozilla/5.0 (compatible; SimpleRelicsScraper/1.0)"
DEFAULT_LEVEL = 16  # level used for the relic data shipped with the app
FETCH_ATTEMPTS = 3
FETCH_BACKOFF_SECONDS = 1.0
FETCH_TIMEOUT_SECONDS = 30


def fetch(
    url: str,
    *,
    attempts: int = FETCH_ATTEMPTS,
    backoff: float = FETCH_BACKOFF_SECONDS,
) -> str:
    """Returns the content of a public HTTP resource as UTF-8 text.

    Transient failures (network errors, timeouts and 5xx responses) are retried
    with exponential backoff; 4xx responses fail immediately.
    """
    attempts = max(1, attempts)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT})
            with urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise HTTPError(url, status, f"Unexpected HTTP status {status}", response.headers, None)
                return response.read().decode("utf-8")
        except HTTPError as error:
            last_error = error
            if error.code < 500 or attempt == attempts:
                raise
        except (URLError, TimeoutError, OSError) as error:
            last_error = error
            if attempt == attempts:
                raise
        if attempt < attempts and backoff > 0:
            time.sleep(backoff * 2 ** (attempt - 1))
    raise RuntimeError(f"Failed to fetch {url}") from last_error


def find_data_url(page_html: str) -> str:
    """Reads the current data file URL referenced by the page."""
    match = re.search(
        r'<script\s+id=["\']relicdata["\']\s+type=["\']application/json["\']>(.*?)</script>',
        page_html,
        flags=re.DOTALL,
    )
    if not match:
        raise ValueError("Could not find relic data reference on the page.")

    metadata = json.loads(match.group(1))
    data_url = metadata["url"]
    version = metadata.get("v")
    return urljoin(PAGE_URL, data_url) + (f"?v={version}" if version else "")


def name_for(mapping: dict, key: object) -> str:
    """Safely looks up a name in maps with numeric keys stored as strings."""
    if key is None:
        return ""
    if isinstance(key, list):
        return ", ".join(name_for(mapping, item) for item in key)
    value = mapping.get(str(key), mapping.get(key, ""))
    return value if isinstance(value, str) else value.get("n", "")


def region_name_for(regions: dict, reg: object) -> str:
    """Resolves a relic's ``reg`` ([map_id, region_id] or legacy id) to a name."""
    if not reg or not isinstance(regions, dict):
        return ""
    if isinstance(reg, list):
        if len(reg) == 2:
            composite = regions.get(f"{reg[0]}_{reg[1]}")
            if composite is not None:
                return name_for(regions, f"{reg[0]}_{reg[1]}")
        return ", ".join(name for name in (region_name_for(regions, part) for part in reg) if name)
    value = regions.get(str(reg), regions.get(reg, ""))
    if isinstance(value, str):
        return value
    return value.get("n", "") if isinstance(value, dict) else ""


def row_at(table: dict, identifier: int, level: int) -> dict:
    """Returns the row for the level or the nearest boundary row."""
    rows = table.get(str(identifier), table.get(identifier, {}))
    if not rows:
        return {}
    row = rows.get(str(level), rows.get(level))
    if row is not None:
        return row
    available = sorted(map(int, rows))
    return rows[str(available[-1] if level > available[-1] else available[0])]


def format_stat(props: dict, key: str, value: int) -> str:
    """Formats a stat value the exact same way the website does."""
    if props.get(key, {}).get("pct"):
        percentage = value / 100
        return f"{percentage:g}%"
    return f"{value:,}"


def set_bonus_records(data: dict) -> list[dict]:
    """Turns the source set/suit tables into readable set bonuses."""
    props = data.get("props", {})
    suits = data.get("suit", {})
    conditions = data.get("condName", {})
    records: list[dict] = []

    for item in data.get("sets", []):
        bonuses: list[dict] = []
        for condition_key, suit_id, stat_keys in item.get("b", []):
            values = suits.get(str(suit_id), suits.get(suit_id, {}))
            stats: list[dict] = []
            for key in stat_keys:
                value = values.get(key)
                if value is None:
                    continue
                prop = props.get(key, {})
                sign = "-" if value < 0 else "+"
                stats.append({
                    "key": key,
                    "name": prop.get("name", key),
                    "value": value,
                    "display": f"{sign}{format_stat(props, key, abs(value))}",
                })
            bonuses.append({
                "condition_key": condition_key,
                "condition": conditions.get(condition_key, condition_key),
                "suit_id": suit_id,
                "stats": stats,
            })
        records.append({
            "id": item.get("id"),
            "name": item.get("n", ""),
            "quality": item.get("q", ""),
            "element": item.get("el", ""),
            "relic_ids": item.get("r", []),
            "bonuses": bonuses,
        })
    return records


def save_set_bonuses(data: dict, output_dir: Path) -> Path:
    """Writes every set with its decoded bonuses to set-bonuses.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "set-bonuses.json"
    path.write_text(
        json.dumps(set_bonus_records(data), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def maximum_hits(relic: dict, level: int) -> int:
    task = relic.get("task")
    if not task:
        return 1
    hits = task.get("hits", [])
    return hits[min(level, len(hits)) - 1] if hits else task["max"]


def calculated_stats(data: dict, relic: dict, level: int, stars: int) -> list[dict]:
    """Calculates stats for the given level and stars, matching the website logic."""
    curve = row_at(data["curves"], relic["cv"], level)
    star = row_at(data["star"], relic["sc"], stars)
    properties = []
    keys = list(dict.fromkeys(relic.get("sp", []) + relic.get("lp", []) + relic.get("ep", [])))

    for key in keys:
        value = curve.get(key, 0)
        value = value * star.get(key, 10_000) // 10_000
        stat = {
            "key": key,
            "name": data["props"].get(key, {}).get("name", key).rstrip(),
            "value": value,
            "display": format_stat(data["props"], key, value),
        }
        if relic.get("task") and key in relic.get("ep", []):
            hits = maximum_hits(relic, level)
            per_trigger = max(1, value // hits)
            value = per_trigger * hits
            stat.update(
                value=value,
                display=format_stat(data["props"], key, value),
                per_trigger=per_trigger,
                per_trigger_display=format_stat(data["props"], key, per_trigger),
                trigger_limit=hits,
            )
        properties.append(stat)
    return properties


def display_stats(stats: list[dict]) -> str:
    """Formats a stat list as the compact text shown on relic cards."""
    return "; ".join(f"{stat['name']} +{stat['display']}" for stat in stats)


def normalise(data: dict, level: int, stars: int) -> list[dict]:
    """Transforms abbreviated source fields into readable records."""
    sets = {item["id"]: item for item in data.get("sets", [])}
    pools = data.get("pools", {})
    maps = data.get("maps", {})
    regions = data.get("regions", {})
    rows: list[dict] = []

    for relic in data.get("relics", []):
        pool = pools.get(str(relic.get("pool")), pools.get(relic.get("pool"), {}))
        set_data = sets.get(relic.get("set"), {})
        stats_by_star = {
            str(star): calculated_stats(data, relic, level, star)
            for star in range(7)
        }
        stats = stats_by_star[str(stars)]
        rows.append(
            {
                "id": relic.get("id"),
                "name": relic.get("n", ""),
                "quality": relic.get("q", ""),
                "element": relic.get("el", ""),
                "set_name": set_data.get("n", ""),
                "pool_id": relic.get("pool", ""),
                "pool_name": pool.get("n", ""),
                "map_name": name_for(maps, pool.get("map")),
                "region_id": ", ".join(map(str, relic["reg"])) if isinstance(relic.get("reg"), list) else relic.get("reg", ""),
                "region_name": region_name_for(regions, relic.get("reg")),
                "calculated_stats": display_stats(stats),
                "calculated_stats_by_star": {
                    star: display_stats(star_stats)
                    for star, star_stats in stats_by_star.items()
                },
                "raw": relic,
            }
        )
    return rows


def save(
    rows: list[dict],
    source_data: dict,
    output_dir: Path,
    fetched_at: str | None = None,
) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "relics.json"
    csv_path = output_dir / "relics.csv"
    source_path = output_dir / "relics-source.json"

    with json_path.open("w", encoding="utf-8") as file:
        json.dump(rows, file, ensure_ascii=False, indent=2)

    # Full, untransformed snapshot — includes curves, star, fams, and bless.
    snapshot = {
        "source_page": PAGE_URL,
        "fetched_at_utc": fetched_at or datetime.now(UTC).isoformat(),
        "data": source_data,
    }
    with source_path.open("w", encoding="utf-8") as file:
        json.dump(snapshot, file, ensure_ascii=False, indent=2)

    columns = [
        key for key in rows[0]
        if key not in {"raw", "calculated_stats_by_star"}
    ] if rows else []
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows({key: row[key] for key in columns} for row in rows)
    return json_path, csv_path, source_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetches relics from Purrwikimania.")
    parser.add_argument("--output", type=Path, default=Path("outputs"), help="output directory")
    parser.add_argument("--level", type=int, default=DEFAULT_LEVEL, help="relic level (1-28; default: 16)")
    parser.add_argument("--stars", type=int, default=0, help="star count (0-6)")
    parser.add_argument(
        "--from-source",
        type=Path,
        help="read a saved relics-source.json snapshot instead of fetching the website",
    )
    args = parser.parse_args()

    if args.from_source:
        snapshot = json.loads(args.from_source.read_text(encoding="utf-8"))
        data = snapshot.get("data")
        if not isinstance(data, dict):
            parser.error("--from-source must point to a relics-source.json snapshot")
        fetched_at = snapshot.get("fetched_at_utc")
    else:
        page_html = fetch(PAGE_URL)
        data_url = find_data_url(page_html)
        data = json.loads(fetch(data_url))
        fetched_at = None
    if not 1 <= args.level <= data["maxLv"]:
        parser.error(f"--level must be between 1 and {data['maxLv']}")
    if not 0 <= args.stars <= 6:
        parser.error("--stars must be between 0 and 6")
    rows = normalise(data, args.level, args.stars)
    json_path, csv_path, source_path = save(rows, data, args.output, fetched_at)
    bonuses_path = save_set_bonuses(data, args.output)
    print(f"Processed {len(rows)} relics (level {args.level}, stars: {args.stars}).")
    print(f"JSON: {json_path}")
    print(f"CSV:  {csv_path}")
    print(f"Full snapshot: {source_path}")
    print(f"Set bonuses: {bonuses_path}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
