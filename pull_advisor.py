"""Pull advisor: which series to spend each rarity of pull on, given the owned collection.

    python pull_advisor.py [--top 5] [--max-pool 53] [--level N] [--sets]

Needs outputs/relics.json + relics-source.json + set-bonuses.json (scraper_relics.py)
and, optionally, outputs/collection.json. Standard library only.

Pulls have no cost and cannot be exchanged, so the question is only "for rarity R,
which series is best right now". The ranking is by expected POWER gained per pull.

MODEL (assumptions marked A):

* Fragments work for ONE relic. RF = fragments of a relic, conv = FRAGMENTS[quality].
  Crafting costs conv, star s -> s+1 costs (s + 1) * conv for s < 5, a duplicate relic
  = conv fragments.
* Awaken (5 -> 6 stars) is paid with UNIVERSAL fragments (UF): 2 * conv UF.
  UF come from converting fragments of relics with >= 5 stars.
  A: the conversion is 3 relic fragments -> 1 UF ("1:3"); that makes an awaken cost
     6 * conv relic-fragment-equivalents, the same as the (s + 1) * conv formula.
     RF_PER_UNIVERSAL is the only constant to change if it is the other way round.
  Fragments of a relic at >= 5 stars have no use except conversion: value = u / 3,
  where u = value of one UF = best awaken efficiency among owned relics below 6 stars.
* Power: see relic_power. Set bonuses use the same scale (value / median 0-star value
  of that stat over all relics), so they are directly comparable to relic power.
* Set bonuses (all 4 relics): collected (own all), 3 stars (all >= 3), awakened (all 6).
  A bonus is lumpy, so it is spread over the work needed to earn it: every
  fragment-equivalent still missing for the bonus is worth  bonus_power / remaining_cost
  (remaining_cost = sum over the 4 relics of the cost to reach the threshold).
  A fragment of a relic that has not yet met the threshold gets that rate; a set with a
  relic that is neither owned nor obtainable from pulls in scope is worth nothing.
* Value of one fragment of relic r (not yet >= 5 stars):
      v_r = power gained by its next step / cost of that step  +  sum of unmet set rates
  A: fragments are not tracked, so they are valued at this marginal rate.
* A: an outcome "relic/fragments of quality q" hits every relic of that quality in the
     series with equal probability.
* Pity is per rarity, shared by all series: the 10th pull of that rarity since the last
  reset is a guaranteed whole relic of that rarity (a same-rarity relic resets earlier, a
  higher rarity does not). With p = chance of a same-rarity relic, per pull
      E[cycle]   = (1 - (1 - p)^10) / p
      E[value]   = ((E[cycle] - 1) * V_other / (1 - p) + V_relic) / E[cycle]
  (V_other = sum of prob * value over every outcome except the same-rarity relic). The
  ranking assumes all pulls of that rarity go to the series on top.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from scraper_relics import calculated_stats

# App quality names -> game rarity (see qualityNames in build_relics_app.py).
QUALITIES = ("Blue", "Purple", "Orange", "Gold")
QUALITY_NAMES = {"Blue": "Rare", "Purple": "Epic", "Orange": "Legendary", "Gold": "Mythic"}
FRAGMENTS = {"Blue": 20, "Purple": 30, "Orange": 40, "Gold": 60}
MAX_STARS = 6
PITY_LIMIT = 10
AWAKEN_FROM = 5          # 5 -> 6 stars is the awaken step (paid with universal fragments)
AWAKEN_COST_MULT = 2     # awaken costs 2 * conv universal fragments
RF_PER_UNIVERSAL = 3     # A: 3 relic fragments (of a >= 5 star relic) -> 1 universal fragment
# set bonus condition -> stars every relic of the set needs (0 = merely owned)
SET_THRESHOLDS = {"FullCollected": 0, "FullThreeStar": 3, "FullMaxStar": 6}

# (probability %, quality of the relic, fragments or None = whole relic)
PULL_TABLES: dict[str, tuple[tuple[float, str, int | None], ...]] = {
    "Blue": (
        (80, "Blue", 3), (5, "Blue", None),
        (12, "Purple", 3), (0.9, "Purple", None),
        (2, "Orange", 3), (0.1, "Orange", None),
    ),
    "Purple": (
        (76, "Purple", 5), (5, "Purple", None),
        (15, "Orange", 5), (0.9, "Orange", None),
        (3, "Gold", 5), (0.1, "Gold", None),
    ),
    "Orange": (
        (72, "Orange", 5), (12, "Orange", None),
        (15, "Gold", 5), (1, "Gold", None),
    ),
    "Gold": ((85, "Gold", 5), (15, "Gold", None)),
}
for _quality, _table in PULL_TABLES.items():
    assert abs(sum(row[0] for row in _table) - 100) < 1e-9, _quality


# --------------------------------------------------------------------------- costs

def craft_cost(quality: str) -> int:
    """Relic fragments needed to create a relic."""
    return FRAGMENTS[quality]


def upgrade_cost(stars: int, quality: str) -> int | None:
    """Relic fragments for star `stars` -> `stars + 1`: (current stars + 1) * conversion.
    None for the awaken step (5 -> 6) and beyond: that one needs universal fragments."""
    return (stars + 1) * FRAGMENTS[quality] if stars < AWAKEN_FROM else None


def awaken_cost(quality: str) -> int:
    """Universal fragments needed for 5 -> 6 stars."""
    return AWAKEN_COST_MULT * FRAGMENTS[quality]


def cost_to_reach(quality: str, stars: int | None, required: int) -> int:
    """Remaining cost, in relic-fragment equivalents, to bring a relic to `required` stars
    (stars=None = not owned: crafting is included). Awaken counts at RF_PER_UNIVERSAL."""
    conv = FRAGMENTS[quality]
    cost = 0
    if stars is None:
        cost, stars = conv, 0
    while stars < required:
        step = upgrade_cost(stars, quality)
        cost += step if step is not None else awaken_cost(quality) * RF_PER_UNIVERSAL
        stars += 1
    return cost


def meets(stars: int | None, required: int) -> bool:
    return stars is not None and stars >= required


# --------------------------------------------------------------------------- power

def stat_reference(data: dict, rows: list[dict], level: int) -> dict[str, float]:
    """Median 0-star value of every stat over all relics (makes different stats comparable)."""
    values: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        for stat in calculated_stats(data, row["raw"], level, 0):
            if stat["value"] > 0:
                values[stat["key"]].append(stat["value"])
    return {key: float(median(items)) for key, items in values.items()}


def relic_power(
    data: dict,
    raw: dict,
    stars: int,
    level: int,
    reference: dict[str, float],
    weights: dict[str, float] | None = None,
) -> float:
    """Power of a relic at `stars` (0-6).

        power = sum_k  w_k * floor(curve_k(level) * star_k(stars) / 10000) / ref_k

    curve_k / star_k are the game's own tables (same integer math as the website,
    taken from scraper_relics.calculated_stats); ref_k is the median 0-star value
    of stat k over all relics, w_k defaults to 1 (override via `weights`).
    """
    total = 0.0
    for stat in calculated_stats(data, raw, level, stars):
        ref = reference.get(stat["key"])
        if ref:
            total += (weights or {}).get(stat["key"], 1.0) * stat["value"] / ref
    return total


@dataclass(frozen=True)
class Relic:
    id: str
    name: str
    quality: str
    pool_id: str
    series: str
    power: tuple[float, ...]  # index = stars 0..6


@dataclass(frozen=True)
class RelicSet:
    id: str
    name: str
    quality: str
    relic_ids: tuple[str, ...]
    bonus_power: dict[str, float]  # condition_key -> power


def build_relics(
    rows: list[dict],
    data: dict,
    level: int,
    reference: dict[str, float] | None = None,
    weights: dict[str, float] | None = None,
) -> list[Relic]:
    reference = reference or stat_reference(data, rows, level)
    return [
        Relic(
            id=str(row["id"]),
            name=row.get("name", ""),
            quality=row["quality"],
            pool_id=str(row.get("pool_id", "")),
            series=" — ".join(x for x in (row.get("map_name"), row.get("pool_name")) if x),
            power=tuple(
                relic_power(data, row["raw"], stars, level, reference, weights)
                for stars in range(MAX_STARS + 1)
            ),
        )
        for row in rows
        if row.get("quality") in FRAGMENTS
    ]


def build_sets(
    records: list[dict],
    reference: dict[str, float],
    weights: dict[str, float] | None = None,
) -> tuple[list[RelicSet], list[str]]:
    """Set bonus power on the relic scale: sum_k w_k * value_k / ref_k.
    Returns (sets, bonus stat keys that no relic has - those use the median reference)."""
    fallback = float(median(reference.values())) if reference else 1.0
    unknown: set[str] = set()
    sets = []
    for record in records:
        power: dict[str, float] = {}
        for bonus in record.get("bonuses", []):
            total = 0.0
            for stat in bonus.get("stats", []):
                ref = reference.get(stat["key"])
                if not ref:
                    unknown.add(stat["key"])
                total += (weights or {}).get(stat["key"], 1.0) * stat["value"] / (ref or fallback)
            power[bonus["condition_key"]] = total
        sets.append(
            RelicSet(
                id=str(record["id"]),
                name=record.get("name", ""),
                quality=record.get("quality", ""),
                relic_ids=tuple(str(i) for i in record.get("relic_ids", [])),
                bonus_power=power,
            )
        )
    return sets, sorted(unknown)


# --------------------------------------------------------------------------- values

def value_model(
    relics: list[Relic],
    sets: list[RelicSet],
    owned: dict[str, int],
    obtainable: set[str],
) -> tuple[dict[str, float], float]:
    """Returns (power per relic fragment for every relic, power per universal fragment).

    `owned` maps relic id -> stars; `obtainable` = ids that pulls in scope can give."""
    by_id = {relic.id: relic for relic in relics}
    set_rate: dict[str, float] = defaultdict(float)  # per fragment-equivalent, unmet bonuses
    max_rate: dict[str, float] = {}                  # same, awakened bonus only
    for relic_set in sets:
        members = [by_id.get(i) for i in relic_set.relic_ids]
        if not members or None in members:
            continue
        if not all(m.id in owned or m.id in obtainable for m in members):
            continue  # a relic that can never be had: the bonus is out of reach
        for key, required in SET_THRESHOLDS.items():
            power = relic_set.bonus_power.get(key, 0.0)
            remaining = sum(cost_to_reach(m.quality, owned.get(m.id), required) for m in members)
            if power <= 0 or remaining <= 0:
                continue
            for member in members:
                if not meets(owned.get(member.id), required):
                    set_rate[member.id] += power / remaining
                    if key == "FullMaxStar":
                        max_rate[member.id] = power / remaining

    # value of a universal fragment: best awaken target among owned relics below 6 stars
    universal = 0.0
    for relic in relics:
        stars = owned.get(relic.id)
        if stars is None or stars >= MAX_STARS:
            continue
        gain = max(0.0, relic.power[MAX_STARS] - relic.power[AWAKEN_FROM])
        efficiency = gain / awaken_cost(relic.quality) + RF_PER_UNIVERSAL * max_rate.get(relic.id, 0.0)
        universal = max(universal, efficiency)

    values: dict[str, float] = {}
    for relic in relics:
        stars = owned.get(relic.id)
        if stars is not None and stars >= AWAKEN_FROM:
            values[relic.id] = universal / RF_PER_UNIVERSAL  # can only be converted
            continue
        if stars is None:
            gain, cost = relic.power[0], craft_cost(relic.quality)
        else:
            gain = max(0.0, relic.power[stars + 1] - relic.power[stars])
            cost = upgrade_cost(stars, relic.quality)
        values[relic.id] = gain / cost + set_rate.get(relic.id, 0.0)
    return values, universal


def quality_values(relics: list[Relic], values: dict[str, float]) -> dict[str, float | None]:
    """Average value of one fragment per quality inside one series (None = no such relics)."""
    grouped: dict[str, list[float]] = defaultdict(list)
    for relic in relics:
        grouped[relic.quality].append(values[relic.id])
    return {q: (sum(grouped[q]) / len(grouped[q]) if grouped[q] else None) for q in QUALITIES}


def pity_cycle_length(p: float) -> float:
    """Expected pulls between two same-rarity relics (reset or guaranteed)."""
    return (1 - (1 - p) ** PITY_LIMIT) / p


def pull_ev(values: dict[str, float | None], pull_quality: str) -> tuple[float, float]:
    """Expected power per pull: (with pity, without pity)."""
    p_relic = 0.0
    v_relic = 0.0
    v_other = 0.0
    for percent, quality, fragments in PULL_TABLES[pull_quality]:
        prob = percent / 100
        per_fragment = values.get(quality) or 0.0
        if fragments is None and quality == pull_quality:
            p_relic = prob
            v_relic = FRAGMENTS[quality] * per_fragment
        else:
            v_other += prob * (fragments or FRAGMENTS[quality]) * per_fragment
    no_pity = v_other + p_relic * v_relic
    length = pity_cycle_length(p_relic)
    with_pity = ((length - 1) * v_other / (1 - p_relic) + v_relic) / length
    return with_pity, no_pity


# --------------------------------------------------------------------------- recommend

def recommend(
    rows: list[dict],
    data: dict,
    owned: dict[str, int],
    set_records: list[dict] | None = None,
    *,
    level: int | None = None,
    max_pool: int | None = None,
    weights: dict[str, float] | None = None,
) -> dict:
    """Best series per pull rarity.

    {"by_rarity": {"Rare": [option, ...best first], ...}, "universal_value": float,
     "warnings": [...]}; option["index"] = 100 * ev / best ev of that rarity."""
    level = level or data["maxLv"]
    reference = stat_reference(data, rows, level)
    relics = build_relics(rows, data, level, reference, weights)
    sets, unknown = build_sets(set_records or [], reference, weights)

    series_relics: dict[str, list[Relic]] = defaultdict(list)
    for relic in relics:
        if relic.pool_id and (max_pool is None or int(relic.pool_id) <= max_pool):
            series_relics[relic.pool_id].append(relic)
    obtainable = {relic.id for group in series_relics.values() for relic in group}
    values, universal = value_model(relics, sets, owned, obtainable)

    by_rarity: dict[str, list[dict]] = {QUALITY_NAMES[q]: [] for q in QUALITIES}
    for pool_id, group in series_relics.items():
        per_quality = quality_values(group, values)
        for quality in QUALITIES:
            ev, ev_no_pity = pull_ev(per_quality, quality)
            by_rarity[QUALITY_NAMES[quality]].append(
                {
                    "series_id": pool_id,
                    "series": group[0].series,
                    "quality": quality,
                    "rarity": QUALITY_NAMES[quality],
                    "ev": ev,
                    "ev_no_pity": ev_no_pity,
                    "relics": {
                        QUALITY_NAMES[q]: {
                            "total": sum(r.quality == q for r in group),
                            "owned": sum(r.quality == q and r.id in owned for r in group),
                            "maxed": sum(r.quality == q and owned.get(r.id, -1) >= MAX_STARS for r in group),
                        }
                        for q in QUALITIES
                    },
                }
            )
    for options in by_rarity.values():
        options.sort(key=lambda option: option["ev"], reverse=True)
        best = options[0]["ev"] if options else 0.0
        for option in options:
            option["index"] = 100 * option["ev"] / best if best else 0.0

    warnings = []
    if not set_records:
        warnings.append("No set bonuses loaded (outputs/set-bonuses.json): ranking ignores sets.")
    if unknown:
        warnings.append(
            "Set bonus stats no relic has (scaled with the median stat): " + ", ".join(unknown)
        )
    return {"by_rarity": by_rarity, "universal_value": universal, "warnings": warnings}


def _round(value: float) -> float:
    return float(f"{value:.9g}")


def advisor_payload(
    rows: list[dict],
    data: dict,
    set_records: list[dict],
    *,
    level: int | None = None,
    max_pool: int | None = None,
    weights: dict[str, float] | None = None,
) -> dict:
    """Everything the in-page advisor (advisor.js) needs: game constants, the power of
    every relic at 0-6 stars and the power of every set bonus. Built once at page build."""
    level = level or data["maxLv"]
    reference = stat_reference(data, rows, level)
    relics = build_relics(rows, data, level, reference, weights)
    sets, unknown = build_sets(set_records, reference, weights)
    warnings = []
    if not set_records:
        warnings.append("No set bonuses loaded (outputs/set-bonuses.json): ranking ignores sets.")
    if unknown:
        warnings.append("Set bonus stats no relic has (scaled with the median stat): " + ", ".join(unknown))
    return {
        "config": {
            "fragments": FRAGMENTS,
            "qualities": list(QUALITIES),
            "quality_names": QUALITY_NAMES,
            "pull_tables": {q: [list(row) for row in table] for q, table in PULL_TABLES.items()},
            "thresholds": SET_THRESHOLDS,
            "max_stars": MAX_STARS,
            "awaken_from": AWAKEN_FROM,
            "awaken_cost_mult": AWAKEN_COST_MULT,
            "rf_per_universal": RF_PER_UNIVERSAL,
            "pity_limit": PITY_LIMIT,
        },
        "relics": [
            {
                "id": relic.id,
                "q": relic.quality,
                "pool": relic.pool_id,
                "series": relic.series,
                # obtainable from pulls in the configured scope
                "o": bool(relic.pool_id) and (max_pool is None or int(relic.pool_id) <= max_pool),
                "p": [_round(x) for x in relic.power],
            }
            for relic in relics
        ],
        "sets": [
            {"ids": list(item.relic_ids), "b": {k: _round(v) for k, v in item.bonus_power.items()}}
            for item in sets
        ],
        "warnings": warnings,
    }


def set_report(
    rows: list[dict], data: dict, set_records: list[dict], level: int | None = None,
    weights: dict[str, float] | None = None,
) -> dict[str, dict[str, float]]:
    """How much power set bonuses give compared with the relics of the set, per rarity.

    collected = bonus / power of the 4 relics at 0 stars
    three     = bonus / power gained by taking the 4 relics from 0 to 3 stars
    awaken    = bonus / power gained by taking them from 3 to 6 stars
    all_in    = all three bonuses / power of the 4 relics at 6 stars
    (averages over the sets of that rarity)"""
    level = level or data["maxLv"]
    reference = stat_reference(data, rows, level)
    by_id = {r.id: r for r in build_relics(rows, data, level, reference, weights)}
    sets, _ = build_sets(set_records, reference, weights)
    ratios: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for relic_set in sets:
        members = [by_id[i] for i in relic_set.relic_ids if i in by_id]
        if len(members) != len(relic_set.relic_ids) or not members:
            continue
        def total(stars: int) -> float:
            return sum(m.power[stars] for m in members)
        bonus = relic_set.bonus_power
        pairs = {
            "collected": (bonus.get("FullCollected", 0), total(0)),
            "three": (bonus.get("FullThreeStar", 0), total(3) - total(0)),
            "awaken": (bonus.get("FullMaxStar", 0), total(6) - total(3)),
            "all_in": (sum(bonus.values()), total(6)),
        }
        for name, (value, base) in pairs.items():
            if base > 0:
                ratios[QUALITY_NAMES.get(relic_set.quality, relic_set.quality)][name].append(value / base)
    return {
        rarity: {name: sum(v) / len(v) for name, v in group.items()}
        for rarity, group in ratios.items()
    }


# --------------------------------------------------------------------------- CLI

def load_inputs(output_dir: Path) -> tuple[list[dict], dict, dict[str, int], list[dict]]:
    rows = json.loads((output_dir / "relics.json").read_text(encoding="utf-8"))
    data = json.loads((output_dir / "relics-source.json").read_text(encoding="utf-8"))["data"]
    owned: dict[str, int] = {}
    collection = output_dir / "collection.json"
    if collection.is_file():
        raw = json.loads(collection.read_text(encoding="utf-8")).get("owned", {})
        owned = {str(k): max(0, min(MAX_STARS, int(v))) for k, v in raw.items()}
    sets: list[dict] = []
    set_file = output_dir / "set-bonuses.json"
    if set_file.is_file():
        sets = json.loads(set_file.read_text(encoding="utf-8"))
    return rows, data, owned, sets


def main() -> None:
    parser = argparse.ArgumentParser(description="Recommends the best series for each pull rarity.")
    parser.add_argument("--output", type=Path, default=Path("outputs"))
    parser.add_argument("--top", type=int, default=5, help="series to list per rarity")
    parser.add_argument("--max-pool", type=int, default=53, help="highest series to consider")
    parser.add_argument("--level", type=int, help="relic level used for power (default: max)")
    parser.add_argument("--sets", action="store_true", help="print set bonus power vs relic power")
    args = parser.parse_args()

    rows, data, owned, set_records = load_inputs(args.output)
    if args.sets:
        print("Set bonus power relative to the relics of the set (average per rarity):")
        print(f"{'':<10}{'collected':>11}{'to 3 stars':>12}{'3 -> 6':>10}{'all bonuses vs 6-star relics':>31}")
        for rarity, r in set_report(rows, data, set_records, args.level).items():
            print(f"{rarity:<10}{r['collected']:>11.1%}{r['three']:>12.1%}{r['awaken']:>10.1%}{r['all_in']:>31.1%}")
        print()
    result = recommend(rows, data, owned, set_records, level=args.level, max_pool=args.max_pool)
    print(f"Owned relics: {len(owned)}. Index: best series for that rarity = 100.")
    for rarity, options in result["by_rarity"].items():
        print(f"\n{rarity} pulls")
        if not options or options[0]["ev"] == 0:
            print("  nothing to gain in this rarity")
            continue
        for rank, option in enumerate(options[: args.top], 1):
            print(f"  {rank}. {option['series'][:44]:<44} {option['index']:>6.1f}")
    for warning in result["warnings"]:
        print(f"\nNote: {warning}")


if __name__ == "__main__":
    main()
