"""Pull advisor: which series to spend each rarity of pull on, given the owned collection.

    python pull_advisor.py [--top 5] [--max-pool N] [--sets] [--stars] [--stats]

Needs outputs/relics.json + relics-source.json + set-bonuses.json (scraper_relics.py)
and, optionally, outputs/collection.json. Standard library only.

Pulls have no cost and cannot be exchanged, so the question is only "for rarity R,
which series is best right now". The ranking is by expected POWER gained per pull.

MODEL (assumptions marked A):

* Fragments work for ONE relic. RF = fragments of a relic, conv = FRAGMENTS[quality].
  Crafting costs conv, star s -> s+1 costs (s + 1) * conv for s < 5, a duplicate relic
  = conv fragments. Fragment inventories ARE tracked when the caller passes them:
  owned fragments pay for crafting/upgrades first, so only the remaining cost counts.
* Awaken (5 -> 6 stars) is paid with UNIVERSAL fragments (UF): 2 * conv UF.
  UF come from converting fragments of relics with >= 5 stars.
  A: the conversion is 3 relic fragments -> 1 UF ("1:3"); that makes an awaken cost
     6 * conv relic-fragment-equivalents, the same as the (s + 1) * conv formula.
     RF_PER_UNIVERSAL is the only constant to change if it is the other way round.
  Fragments of a relic at >= 5 stars have no use except conversion: value = u / 3,
  where u = value of one UF = best awaken efficiency among owned relics below 6 stars.
* Power: every relic of a quality starts from the same base (RELIC_VALUE[quality], by
  default its crafting cost in fragments); stars add to it:
      power(quality, stars) = RELIC_VALUE[quality] * (1 + STAR_STEP * stars)   stars 0-5
      awaken (6 stars)      = RELIC_VALUE[quality] * (1 + 5 * STAR_STEP + STAR_STEP * k)
  STAR_STEP = 20% of the base power per star. Only standard stats (Crit Rate, ATK, ...)
  are read from the game's star tables; elemental damage lines and reward/HangUp
  properties follow different curves and are ignored. For standard stats k = 10, so
  awaken is exactly 4x the base power: 5 stars = 2x, 6 stars = 4x (+100% over 5 stars).
  k is how many times larger the awaken step is than a normal star step in the tables
  (k = 1 with a warning if the tables do not show it).
  The base is then scaled by the relic's own stats. Every stat line has the size the
  game gives it at STAT_LEVEL, so one Crit Rate line is 5% and one Crit DMG line is
  7.5%. A stat at weight w contributes w line-units; lines outside any weighted group
  contribute 1. The multiplier is (weighted line-units) / (all line-units), so equal
  weights leave the base power unchanged. Reward/HangUp stats are never counted.
  The same stat weights are applied to set-bonus stats.
  A set bonus stat is NOT a share of a relic: it is a fixed number added to the character's
  own stats (Speed +1.2%, Crit DMG +5%, ...). Flat, percentage and special stats are all
  worth what the data says, which is worked out from the relics themselves:
  - every relic of a quality is worth the same and so is every stat line on it, so the size
    of a stat line on a relic of that quality (level 16, 0 stars) is what one line is worth.
    Mythic: DMG Boost 2.5% = Crit Rate 5% = Crit DMG 7.5% = ATK% 12.5% = ATK 9751 ...
  - the sizes of all qualities differ by one factor (Rare 0.2, Epic 0.4, Legendary 0.6 of
    Mythic), so a stat that a quality's relics do not carry (Rare has only flat stats) is
    sized from the other qualities. A set bonus stat that no relic carries (Heal Boost)
    takes the size of the stat that has the same value in the same bonus.
  - a set bonus stat is worth  value / size of that stat line on the set's quality  lines,
    and one line is worth  RELIC_VALUE[quality] / lines  where lines = the variable stat lines
    of a relic (1: ATK, Crit Rate, ... The elemental line is the same on every relic of a
    quality, so it tells relics apart no more than it tells stats apart).
  No other constants: a +1.2% Crit Rate is worth more than +1% Speed because Crit Rate
  has a smaller line (5% against 12.5%).
  Relics without a series cannot be pulled: they are never recommended, and a set that
  needs one you do not own is out of reach.
* Set bonuses (all 4 relics): collected (own all), 3 stars (all >= 3), awakened (all 6).
  A bonus is lumpy, so it is spread over the work needed to earn it: every
  fragment-equivalent still missing for the bonus is worth  bonus_power / remaining_cost
  (remaining_cost = sum over the 4 relics of the cost to reach the threshold).
  A fragment of a relic that has not yet met the threshold gets that rate; a set with a
  relic that is neither owned nor obtainable from pulls in scope is worth nothing.
* Value of one fragment of relic r (not yet >= 5 stars):
      v_r = power gained by the next step not already paid for by owned fragments
            / cost of that step  +  sum of unmet set rates
  A: a single fragment is valued at this marginal rate; fragments already owned make
     the next steps cheaper (or skip them) but are not valued as an asset.
  Outcomes that can add several fragments at once (pity relics, duplicates, Destiny
  Fruit) are valued sequentially on the relic's current state instead of multiplying
  the current rate: each upgrade consumes its step cost, credits its star power and
  any set bonus that becomes complete, and only the leftover fragments are valued at
  the following step. A shard's value therefore changes after reaching an upgrade.
  Shards at 5+ stars convert to universal fragments (u / RF_PER_UNIVERSAL each, without
  set-bonus rates because those are credited separately when a set advances).
* A: an outcome "relic/fragments of quality q" hits every relic of that quality in the
     series with equal probability.
* Pity is per rarity, shared by all series: the 10th pull of that rarity since the last
  reset is a guaranteed whole relic of that rarity (a same-rarity relic resets earlier, a
  higher rarity does not). With p = chance of a same-rarity relic, per pull
      E[cycle]   = (1 - (1 - p)^10) / p
      E[value]   = ((E[cycle] - 1) * V_other / (1 - p) + V_relic) / E[cycle]
  (V_other = sum of prob * value over every outcome except the same-rarity relic). The
  ranking assumes all pulls of that rarity go to the series on top.
* Planned pull count (default 1, presets 10/100, custom up to PULL_COUNT_MAX): for N > 1
  the series is simulated pull by pull on its expected state. Each pull is valued with the
  sequential gain above at the current state, then the state advances by that pull's
  expected fragments (each outcome distributed evenly over the series relics of its
  quality). The pity counter is not tracked, so every pull uses its steady-state mixture:
  with probability (1 - p)^(PITY_LIMIT - 1) / E[cycle] it is the guaranteed same-rarity
  relic instead of a natural outcome. `ev` for N pulls is the sum of the per-pull
  expected power (not N x the first pull), so marginal value can drop as relics upgrade
  and set bonuses complete; `ev_no_pity` is the natural (no guarantee) expectation on the
  same state path. Approximation: fragments/shard state is tracked in expectation, not as
  a distribution, and the universal-fragment value stays fixed during the simulation.
* Destiny Fruit: using one in a relic's region can drop that whole relic, with a chance
  by rarity: Rare 1.6%, Epic 0.5%, Legendary 0.15% per use. A whole relic is valued
  as the sequential gain from adding FRAGMENTS[quality] fragments to that relic in its
  current state (crafting it if unowned, upgrading stars if owned, and crediting set
  bonuses only when their thresholds become complete), so duplicate value and set
  progress can change after each upgrade. The suggested region is the one with the
  highest expected value for one fruit, summed over the three rarities present there.
  With multiple planned uses the region's expected state is simulated use by use with the
  same whole-relic chance per use. Relics without a region cannot be targeted.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

from scraper_relics import DEFAULT_LEVEL, calculated_stats, row_at

# App quality names -> game rarity (see qualityNames in build_relics_app.py).
QUALITIES = ("Blue", "Purple", "Orange", "Gold")
QUALITY_NAMES = {"Blue": "Rare", "Purple": "Epic", "Orange": "Legendary", "Gold": "Mythic"}
FRAGMENTS = {"Blue": 20, "Purple": 30, "Orange": 40, "Gold": 60}
MAX_STARS = 6
PITY_LIMIT = 10
PULL_COUNT_MAX = 500     # cap for planned pulls/uses (keeps the in-page simulation responsive)
AWAKEN_FROM = 5          # 5 -> 6 stars is the awaken step (paid with universal fragments)
AWAKEN_COST_MULT = 2     # awaken costs 2 * conv universal fragments
RF_PER_UNIVERSAL = 3     # A: 3 relic fragments (of a >= 5 star relic) -> 1 universal fragment
# Destiny Fruit drop chance of a whole relic per use, by relic quality (Rare/Epic/Legendary).
DESTINY_CHANCES = {"Blue": 0.016, "Purple": 0.005, "Orange": 0.0015}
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
    _total = sum(row[0] for row in _table)
    if abs(_total - 100) >= 1e-9:
        raise ValueError(f"Pull table for {_quality} sums to {_total}, expected 100")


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


def cost_to_reach(quality: str, stars: int | None, required: int, shards: int = 0) -> int:
    """Remaining cost, in relic-fragment equivalents, to bring a relic to `required` stars
    (stars=None = not owned: crafting is included). Awaken counts at RF_PER_UNIVERSAL.
    Owned `shards` of that relic pay the earliest steps first."""
    conv = FRAGMENTS[quality]
    cost = 0
    if stars is None:
        cost, stars = conv, 0
    while stars < required:
        step = upgrade_cost(stars, quality)
        cost += step if step is not None else awaken_cost(quality) * RF_PER_UNIVERSAL
        stars += 1
    return max(0, cost - max(0, int(shards or 0)))


def cost_to_reach_float(
    quality: str, stars: int | None, required: int, shards: int | float = 0
) -> float:
    """Like `cost_to_reach`, but keeps fractional simulated shards."""
    conv = FRAGMENTS[quality]
    if stars is not None and stars >= required:
        cost = 0.0
    else:
        target = required * (required + 1) / 2
        current = 0.0 if stars is None else stars * (stars + 1) / 2
        cost = conv * (target - current + (1 if stars is None else 0))
    return max(0.0, cost - max(0.0, float(shards or 0)))


def meets(stars: int | None, required: int) -> bool:
    return stars is not None and stars >= required


# --------------------------------------------------------------------------- power

# Power of a relic of each quality at 0 stars. A: all relics of a quality are worth the
# same and a quality is worth what it costs to craft, so one fragment of any relic is
# worth 1 at the start. Change these numbers to value the qualities differently.
RELIC_VALUE: dict[str, float] = dict(FRAGMENTS)

# Relic level at which the sizes of stat lines are compared (the level the app shows).
STAT_LEVEL = DEFAULT_LEVEL


def clean_pool(pool) -> str:
    """Series id as text; "" for relics without a series (pool missing, null, 0 or empty)."""
    return str(pool) if pool else ""


STAR_STEP = 0.20  # every star 1-5 adds 20% of the base power; awaken adds more (see star_growth)

# Elemental damage lines grow +10% per star (awaken 2x) and special reward lines
# grow +40% per star. Neither is a normal stat, so both are left out of the
# star-growth model: power follows Crit Rate, ATK, DEF, Speed and similar stats.
ELEMENTAL_STATS = frozenset(
    f"{element}{kind}"
    for element in ("Fire", "Water", "Wind", "Light", "Dark")
    for kind in ("DamageAdd", "DamageReduce")
)
REWARD_STAT_PREFIXES = ("HangUp", "DailyDungeon", "AddFinally", "GemAward", "TravelTreasure")

# Display names for stats that the source labels only by key.
STAT_NAME_OVERRIDES = {"CureAddPercent": "Healing Bonus"}

# A stat the user has not put in any group counts like today.
DEFAULT_STAT_WEIGHT = 1.0


def is_reward_stat(key: str) -> bool:
    """True for reward/HangUp lines, which cannot be obtained by pulling a relic."""
    return key.startswith(REWARD_STAT_PREFIXES)


def is_standard_stat(key: str) -> bool:
    """True for ordinary combat stats; False for elemental damage and reward lines."""
    return key not in ELEMENTAL_STATS and not is_reward_stat(key)


def stat_weight(key: str, weights: dict[str, float] | None) -> float:
    """Weight of one stat line; unassigned stats keep the neutral weight of 1."""
    return DEFAULT_STAT_WEIGHT if not weights else float(weights.get(key, DEFAULT_STAT_WEIGHT))


def table_growth(data: dict, rows: list[dict]) -> dict[str, tuple[tuple[float, ...], float | None, bool]]:
    """What the game's star tables say, per quality: (growth curve, awaken ratio, curves differ).

    growth curve = mean of star_k(stars) / 10000 over the standard stats of a relic,
    1.0 at 0 stars. Elemental damage and reward stats are excluded.
    awaken ratio = (6-star step) / (average step over stars 0-5), None if it cannot be told."""
    level = data["maxLv"]
    table = data.get("star", {})
    curves: dict[str, list[list[float]]] = defaultdict(list)
    for row in rows:
        quality = row.get("quality")
        keys = [
            stat["key"]
            for stat in calculated_stats(data, row["raw"], level, 0)
            if is_standard_stat(stat["key"])
        ]
        if quality not in FRAGMENTS or not keys:
            continue
        raw_curve = []
        for stars in range(MAX_STARS + 1):
            multipliers = row_at(table, row["raw"].get("sc"), stars)
            raw_curve.append(sum(multipliers.get(key, 10000) for key in keys) / len(keys))
        curves[quality].append([value / (raw_curve[0] or 10000) for value in raw_curve])

    def ratio(curve: list[float]) -> float | None:
        normal = (curve[AWAKEN_FROM] - curve[0]) / AWAKEN_FROM
        return (curve[MAX_STARS] - curve[AWAKEN_FROM]) / normal if normal > 1e-9 else None

    result = {}
    for quality, group in curves.items():
        mean = tuple(sum(c[i] for c in group) / len(group) for i in range(MAX_STARS + 1))
        ratios = [ratio(c) for c in group]
        known = [r for r in ratios if r is not None]
        differ = bool(known) and max(known) - min(known) > 1e-6
        result[quality] = (mean, sum(known) / len(known) if known else None, differ)
    return result


def star_growth(data: dict, rows: list[dict]) -> tuple[dict[str, tuple[float, ...]], list[str]]:
    """Power multiplier per star level: growth[quality][stars] (1.0 at 0 stars).

        stars 0-5:  1 + STAR_STEP * stars
        awaken:     1 + 5 * STAR_STEP + STAR_STEP * k
    k = how much bigger the awaken step is than a normal star step in the game's tables.
    Returns (growth, warnings)."""
    tables = table_growth(data, rows)
    growth: dict[str, tuple[float, ...]] = {}
    warnings = []
    for quality in QUALITIES:
        k = 1.0
        if quality in tables:
            _, ratio, differ = tables[quality]
            name = QUALITY_NAMES[quality]
            if ratio is None or ratio <= 1.0 + 1e-6:
                warnings.append(f"{name}: the star tables do not show awaken giving more than a star; counted as a normal star.")
            else:
                k = ratio
            if differ:
                warnings.append(f"{name} relics have different awaken bonuses in the star tables: averaged.")
        growth[quality] = tuple(1 + STAR_STEP * s for s in range(AWAKEN_FROM + 1)) + (
            1 + STAR_STEP * AWAKEN_FROM + STAR_STEP * k,
        )
    return growth, warnings


def star_report(data: dict, rows: list[dict]) -> dict[str, dict[str, tuple[float, ...]]]:
    """Per quality: the game's star table next to the model (to check the +20% assumption)."""
    growth, _ = star_growth(data, rows)
    tables = table_growth(data, rows)
    return {
        QUALITY_NAMES[q]: {"table": tables[q][0] if q in tables else (), "model": growth[q]}
        for q in QUALITIES
    }


def relic_power(quality: str, stars: int, growth: dict[str, tuple[float, ...]]) -> float:
    """Power of ANY relic of `quality` at `stars` (0-6): RELIC_VALUE[quality] * growth[quality][stars]."""
    return RELIC_VALUE[quality] * growth[quality][stars]


@dataclass(frozen=True)
class Relic:
    id: str
    name: str
    quality: str
    pool_id: str  # "" = no series (cannot be pulled)
    series: str
    power: tuple[float, ...]  # index = stars 0..6
    stat_lines: dict[str, float] = field(default_factory=dict)  # stat key -> line-units at 0 stars
    region: str = ""  # region whose Destiny Fruit can drop this relic ("" = cannot be targeted)


@dataclass(frozen=True)
class RelicSet:
    id: str
    name: str
    quality: str
    relic_ids: tuple[str, ...]
    bonus_power: dict[str, float]  # condition_key -> weighted power
    bonus_parts: dict[str, dict[str, float]] = field(default_factory=dict)  # condition -> stat -> power at weight 1


def build_relics(
    rows: list[dict],
    growth: dict[str, tuple[float, ...]],
    data: dict | None = None,
    scale: StatScale | None = None,
    weights: dict[str, float] | None = None,
) -> list[Relic]:
    """Relics with base power and, when `scale` is given, a stat-weighted multiplier."""
    relics = []
    for row in rows:
        if row.get("quality") not in FRAGMENTS:
            continue
        lines = relic_stat_lines(data, row, scale) if data is not None and scale is not None else {}
        factor = 1.0
        total = sum(lines.values())
        if total > 0:
            factor = sum(value * stat_weight(key, weights) for key, value in lines.items()) / total
        base = tuple(relic_power(row["quality"], stars, growth) for stars in range(MAX_STARS + 1))
        relics.append(
            Relic(
                id=str(row["id"]),
                name=row.get("name", ""),
                quality=row["quality"],
                pool_id=clean_pool(row.get("pool_id")),
                series=" — ".join(x for x in (row.get("map_name"), row.get("pool_name")) if x),
                power=tuple(value * factor for value in base),
                stat_lines=lines,
                region=str(row.get("region_name") or ""),
            )
        )
    return relics


@dataclass(frozen=True)
class StatScale:
    """How big one stat line is, worked out from the relics (see the module docstring)."""

    lines: dict[str, int]        # quality -> variable stat lines on one relic (what it is worth)
    reference: str               # quality the sizes below are given for
    base: dict[str, float]       # stat key -> size of one line on the reference quality
    factor: dict[str, float]     # quality -> size of a line relative to the reference quality

    def size(self, quality: str, key: str) -> float | None:
        """Size of one line of stat `key` on a relic of `quality` (None = unknown)."""
        if key not in self.base or quality not in self.factor:
            return None
        return self.base[key] * self.factor[quality]

    def line_value(self, quality: str) -> float:
        """Power of one stat line of a relic of `quality`."""
        return RELIC_VALUE[quality] / self.lines[quality]


def stat_scale(data: dict, rows: list[dict], set_records: list[dict] | None = None) -> tuple[StatScale, list[str]]:
    """Sizes of stat lines per quality and stat, from the relics at STAT_LEVEL and 0 stars."""
    sizes: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    counts: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        quality = row.get("quality")
        if quality not in FRAGMENTS:
            continue
        stats = calculated_stats(data, row["raw"], STAT_LEVEL, 0)
        raw = row["raw"]
        variable = set(raw.get("lp", [])) | set(raw.get("ep", []))
        counts[quality].append(sum(stat["key"] in variable for stat in stats))
        for stat in stats:
            if stat["value"] > 0:
                sizes[quality][stat["key"]].append(stat["value"])
    typical = {q: {k: median(v) for k, v in by_key.items()} for q, by_key in sizes.items()}
    warnings: list[str] = []
    if not typical:
        return StatScale({}, "", {}, {}), warnings

    reference = max(typical, key=lambda q: (len(typical[q]), RELIC_VALUE[q]))
    factor = {reference: 1.0}
    for quality, table in typical.items():
        ratios = [table[k] / typical[reference][k] for k in table if k in typical[reference]]
        if quality != reference:
            if ratios:
                factor[quality] = median(ratios)
            else:
                warnings.append(f"{QUALITY_NAMES[quality]}: no stat in common with {QUALITY_NAMES[reference]}; its sets are ignored.")
    base: dict[str, float] = {}
    for key in {k for table in typical.values() for k in table}:
        base[key] = median(typical[q][key] / factor[q] for q in typical if key in typical[q] and q in factor)
    lines = {q: Counter(c).most_common(1)[0][0] for q, c in counts.items()}

    # a set bonus stat that no relic carries takes the size of the stat that has the same value
    # in the same kind of bonus (same quality and condition): Heal Boost 0.4% next to DMG Boost 0.4%
    known: dict[tuple[str, str, float], set[float]] = defaultdict(set)
    unknown: list[tuple[str, tuple[str, str, float]]] = []
    for record in set_records or []:
        for bonus in record.get("bonuses", []):
            for stat in bonus.get("stats", []):
                slot = (record.get("quality", ""), bonus["condition_key"], stat["value"])
                if stat["key"] in base:
                    known[slot].add(base[stat["key"]])
                else:
                    unknown.append((stat["key"], slot))
    guessed: dict[str, set[float]] = defaultdict(set)
    for key, slot in unknown:
        guessed[key] |= known.get(slot) or {-1.0}
    for key, found in guessed.items():
        if len(found) == 1 and -1.0 not in found:
            base[key] = next(iter(found))
    return StatScale(lines, reference, base, factor), warnings


def relic_stat_lines(data: dict, row: dict, scale: StatScale) -> dict[str, float]:
    """Stat key -> line-units at STAT_LEVEL, 0 stars (reward/HangUp lines excluded)."""
    quality = row.get("quality", "")
    if quality not in scale.factor:
        return {}
    lines: dict[str, float] = {}
    for stat in calculated_stats(data, row["raw"], STAT_LEVEL, 0):
        key = stat["key"]
        if is_reward_stat(key) or stat["value"] <= 0:
            continue
        size = scale.size(quality, key)
        if size:
            lines[key] = stat["value"] / size
    return lines


def stat_catalog(data: dict, scale: StatScale, set_records: list[dict] | None = None) -> list[dict]:
    """Every non-reward stat the weights can apply to, with a human-readable name."""
    names: dict[str, str] = {}
    for record in set_records or []:
        for bonus in record.get("bonuses", []):
            for stat in bonus.get("stats", []):
                if stat.get("name"):
                    names[stat["key"]] = stat["name"]
    entries: list[tuple[str, str, int | None]] = []
    for key in scale.base:
        if is_reward_stat(key):
            continue
        props = data.get("props", {}).get(key, {})
        name = (props.get("name") or names.get(key) or key).rstrip()
        entries.append((key, STAT_NAME_OVERRIDES.get(key, name), props.get("pct")))
    # flat and percentage lines often share a name ("ATK"); keep them distinguishable
    counts = Counter(name for _, name, _ in entries)
    catalog = []
    for key, name, pct in entries:
        if counts[name] > 1:
            name += " (%)" if pct == 1 else " (flat)" if pct == 0 else ""
        catalog.append({"key": key, "name": name})
    return sorted(catalog, key=lambda item: (item["name"].casefold(), item["key"]))


def build_sets(
    records: list[dict],
    scale: StatScale,
    weights: dict[str, float] | None = None,
) -> tuple[list[RelicSet], list[str]]:
    """Set bonus power: each stat is worth  value / size of a line  lines of the set's quality.

    A stat of the bonus has the same size scale as the stats on relics (the game stores 1% as
    100), is added to the character and so is not a share of a relic; flat, percentage and
    special stats are all compared through the size of their relic line. A stat in a weighted
    group is multiplied by that group's weight; an unassigned stat keeps weight 1."""
    ignored: set[str] = set()
    sets = []
    for record in records:
        quality = record.get("quality", "")
        power: dict[str, float] = {}
        parts: dict[str, dict[str, float]] = {}
        for bonus in record.get("bonuses", []):
            condition = bonus["condition_key"]
            contribution: dict[str, float] = {}
            for stat in bonus.get("stats", []):
                if is_reward_stat(stat["key"]):
                    continue
                size = scale.size(quality, stat["key"])
                if size is None or quality not in scale.lines:
                    ignored.add(stat["key"])
                else:
                    value = stat["value"] / size * scale.line_value(quality)
                    contribution[stat["key"]] = contribution.get(stat["key"], 0.0) + value
            parts[condition] = contribution
            power[condition] = sum(value * stat_weight(key, weights) for key, value in contribution.items())
        sets.append(
            RelicSet(
                id=str(record["id"]),
                name=record.get("name", ""),
                quality=quality,
                relic_ids=tuple(str(i) for i in record.get("relic_ids", [])),
                bonus_power=power,
                bonus_parts=parts,
            )
        )
    warnings = ["Set bonus stats with no known size were ignored: " + ", ".join(sorted(ignored))] if ignored else []
    return sets, warnings


# --------------------------------------------------------------------------- values

def next_fragment_step(
    relic: Relic, stars: int | None, shards: int = 0
) -> tuple[float, float]:
    """Power gained and fragments paid by the next step not already funded by `shards`.

    Skips crafting/star steps that the owned fragments already cover, so the returned
    rate is the marginal value of the next fragment. (0, 1) when nothing is left
    before the awaken step."""
    remaining = max(0, int(shards or 0))
    if stars is None:
        cost = craft_cost(relic.quality)
        if remaining >= cost:
            remaining -= cost
            stars = 0
        else:
            return relic.power[0], cost
    while stars < AWAKEN_FROM:
        step_cost = upgrade_cost(stars, relic.quality)
        if step_cost is None:  # pragma: no cover - stars < AWAKEN_FROM guarantees a cost
            break
        gain = max(0.0, relic.power[stars + 1] - relic.power[stars])
        if remaining >= step_cost:
            remaining -= step_cost
            stars += 1
            continue
        return gain, step_cost
    return 0.0, 1.0


def value_model(
    relics: list[Relic],
    sets: list[RelicSet],
    owned: dict[str, int],
    obtainable: set[str],
    *,
    shards: dict[str, int] | None = None,
) -> tuple[dict[str, float], float]:
    """Returns (power per relic fragment for every relic, power per universal fragment).

    `owned` maps relic id -> stars; `obtainable` = ids that pulls in scope can give;
    `shards` optionally maps relic id -> owned fragments of that relic."""
    shards = shards or {}
    by_id = {relic.id: relic for relic in relics}
    set_rate: dict[str, float] = defaultdict(float)  # per fragment-equivalent, unmet bonuses
    max_rate: dict[str, float] = {}                  # same, awakened bonus only
    for relic_set in sets:
        resolved = [by_id.get(i) for i in relic_set.relic_ids]
        if not resolved or any(member is None for member in resolved):
            continue
        members = [member for member in resolved if member is not None]
        if not all(m.id in owned or m.id in obtainable for m in members):
            continue  # a relic that can never be had: the bonus is out of reach
        for key, required in SET_THRESHOLDS.items():
            power = relic_set.bonus_power.get(key, 0.0)
            remaining = sum(
                cost_to_reach(m.quality, owned.get(m.id), required, shards.get(m.id, 0))
                for m in members
            )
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
        # Fragments left after reaching five stars can be converted to universal
        # fragments (RF_PER_UNIVERSAL of them per one), reducing the awaken cost.
        spare = max(0, shards.get(relic.id, 0) - cost_to_reach(relic.quality, stars, AWAKEN_FROM, 0))
        uf_remaining = awaken_cost(relic.quality) - spare / RF_PER_UNIVERSAL
        if uf_remaining <= 0:
            continue  # the awaken is already paid for by fragments
        efficiency = gain / uf_remaining + RF_PER_UNIVERSAL * max_rate.get(relic.id, 0.0)
        universal = max(universal, efficiency)

    values: dict[str, float] = {}
    for relic in relics:
        stars = owned.get(relic.id)
        if stars is not None and stars >= AWAKEN_FROM:
            values[relic.id] = universal / RF_PER_UNIVERSAL  # can only be converted
            continue
        gain, cost = next_fragment_step(relic, stars, shards.get(relic.id, 0))
        values[relic.id] = gain / cost + set_rate.get(relic.id, 0.0)
    return values, universal


def advance_relic(
    quality: str, stars: int | None, shards: int | float, fragments: int | float = 0
) -> tuple[int | None, float]:
    """Relic (stars, leftover shards) after adding `fragments` and paying craft/star steps.

    Stars stop at AWAKEN_FROM: the 5 -> 6 step uses universal fragments, not the relic's
    own shards, so any leftover just remains convertible to universal fragments."""
    remaining = max(0.0, float(shards or 0)) + max(0.0, float(fragments or 0))
    conv = FRAGMENTS[quality]
    star = stars
    if star is None:
        if remaining >= conv:
            remaining -= conv
            star = 0
        else:
            return None, remaining
    while star < AWAKEN_FROM:
        step = upgrade_cost(star, quality)
        if step is None:  # pragma: no cover - stars < AWAKEN_FROM guarantees a cost
            break
        if remaining < step:
            break
        remaining -= step
        star += 1
    return star, remaining


def relic_potential(
    relic: Relic, stars: int | None, shards: int | float, universal: float
) -> float:
    """Progress value of one relic state (stars, shards) at the current weights.

    A shard is worth the next step's gain / its cost; after the step it switches to the
    following step. Partial craft progress counts toward the 0-star relic. Shards at 5+
    stars are valued through universal-fragment conversion."""
    quality = relic.quality
    conv = FRAGMENTS[quality]
    remaining = max(0.0, float(shards or 0))
    star = stars
    if star is None:
        if remaining < conv:
            return relic.power[0] * remaining / conv
        remaining -= conv
        star = 0
    value = relic.power[star]
    while star < AWAKEN_FROM:
        step = upgrade_cost(star, quality)
        if step is None:  # pragma: no cover - stars < AWAKEN_FROM guarantees a cost
            break
        gain = max(0.0, relic.power[star + 1] - relic.power[star])
        if remaining >= step:
            value += gain
            remaining -= step
            star += 1
        else:
            return value + gain * remaining / step
    return value + remaining * universal / RF_PER_UNIVERSAL


def universal_fragment_value(
    relics: list[Relic], owned: dict[str, int], shards: dict[str, int] | None = None
) -> float:
    """Best power per universal fragment from awakening owned relics, without set bonuses.

    The sequential outcome model credits set bonuses itself when an outcome advances a set,
    so using the full universal value (which includes the awaken set rate) would count that
    bonus twice."""
    shards = shards or {}
    best = 0.0
    for relic in relics:
        stars = owned.get(relic.id)
        if stars is None or stars >= MAX_STARS:
            continue
        gain = max(0.0, relic.power[MAX_STARS] - relic.power[AWAKEN_FROM])
        spare = max(0, shards.get(relic.id, 0) - cost_to_reach(relic.quality, stars, AWAKEN_FROM, 0))
        uf_remaining = awaken_cost(relic.quality) - spare / RF_PER_UNIVERSAL
        if uf_remaining <= 0:
            continue
        best = max(best, gain / uf_remaining)
    return best


class OutcomeModel:
    """Sequential gain from adding fragments (or a whole relic) to a relic right now.

    `universal` is the power of one universal fragment without set-bonus rates; set bonuses
    are credited by `gain` when the outcome advances a threshold."""

    def __init__(
        self,
        relics: list[Relic],
        sets: list[RelicSet],
        owned: dict[str, int],
        obtainable: set[str],
        shards: dict[str, Any],
        universal: float,
    ):
        self.owned = owned
        self.shards = shards
        self.universal = universal
        self.by_id = {relic.id: relic for relic in relics}
        self.links: dict[
            str, list[tuple[list[Relic], list[tuple[int, float]]]]
        ] = defaultdict(list)
        self.cache: dict[tuple[str, int | float], float] = {}
        self.cost_cache: dict[tuple[str, int], float] = {}
        self.potential_cache: dict[str, float] = {}
        for relic_set in sets:
            resolved = [self.by_id.get(i) for i in relic_set.relic_ids]
            if not resolved or any(member is None for member in resolved):
                continue
            members = [member for member in resolved if member is not None]
            if not all(m.id in owned or m.id in obtainable for m in members):
                continue
            conditions: list[tuple[int, float]] = []
            for key, required in SET_THRESHOLDS.items():
                power = relic_set.bonus_power.get(key, 0.0)
                if power <= 0 or all(meets(owned.get(m.id), required) for m in members):
                    continue
                conditions.append((required, power))
            if conditions:
                for member in members:
                    self.links[member.id].append((members, conditions))

    def reset_cache(self) -> None:
        """Forget cached gains after the mutable owned/shards state changes."""
        self.cache.clear()
        self.cost_cache.clear()
        self.potential_cache.clear()

    def cost(self, member: Relic, required: int) -> float:
        """Remaining cost of a set member at the current state (cached until reset)."""
        key = (member.id, required)
        cached = self.cost_cache.get(key)
        if cached is not None:
            return cached
        value = cost_to_reach_float(
            member.quality, self.owned.get(member.id), required, self.shards.get(member.id, 0)
        )
        self.cost_cache[key] = value
        return value

    def potential_before(self, relic: Relic) -> float:
        """Current progress value of a relic (cached until reset)."""
        cached = self.potential_cache.get(relic.id)
        if cached is None:
            cached = relic_potential(
                relic,
                self.owned.get(relic.id),
                self.shards.get(relic.id, 0),
                self.universal,
            )
            self.potential_cache[relic.id] = cached
        return cached

    def gain(self, relic: Relic, fragments: int | float) -> float:
        """Power gained by adding `fragments` (FRAGMENTS[q] = a whole relic) to this relic."""
        key = (relic.id, fragments)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        stars = self.owned.get(relic.id)
        shards = self.shards.get(relic.id, 0)
        after_stars, after_shards = advance_relic(relic.quality, stars, shards, fragments)
        gain = relic_potential(relic, after_stars, after_shards, self.universal) - self.potential_before(
            relic
        )
        for members, conditions in self.links.get(relic.id, []):
            for required, power in conditions:
                if all(meets(self.owned.get(member.id), required) for member in members):
                    continue  # completed by an earlier simulated pull
                base_total = sum(self.cost(member, required) for member in members)
                before_cost = self.cost(relic, required)
                after_cost = cost_to_reach_float(
                    relic.quality, after_stars, required, after_shards
                )
                after_total = base_total - before_cost + after_cost
                all_after = meets(after_stars, required) and all(
                    meets(
                        after_stars if member.id == relic.id else self.owned.get(member.id),
                        required,
                    )
                    for member in members
                )
                if all_after:
                    gain += power
                elif base_total > 0 and after_total < base_total:
                    gain += power * (base_total - after_total) / base_total
        self.cache[key] = gain
        return gain


def pull_ev_outcomes(
    by_quality: dict[str, list[Relic]], pull_quality: str, outcomes: OutcomeModel
) -> tuple[float, float]:
    """Expected power per pull using sequential gains for each outcome chunk."""
    p_relic = 0.0
    v_relic = 0.0
    v_other = 0.0
    for percent, quality, fragments in PULL_TABLES[pull_quality]:
        prob = percent / 100
        items = by_quality.get(quality, [])
        add = FRAGMENTS[quality] if fragments is None else fragments
        value = sum(outcomes.gain(r, add) for r in items) / len(items) if items else 0.0
        if fragments is None and quality == pull_quality:
            p_relic = prob
            v_relic = value
        else:
            v_other += prob * value
    no_pity = v_other + p_relic * v_relic
    length = pity_cycle_length(p_relic)
    with_pity = ((length - 1) * v_other / (1 - p_relic) + v_relic) / length
    return with_pity, no_pity


def _clamp_pull_count(value: int | float | str | None) -> int:
    try:
        number = int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1
    return max(1, min(PULL_COUNT_MAX, number))


def normalize_pulls(pulls: int | float | str | Mapping[str, Any] | None = None) -> dict[str, int]:
    """Planned counts per pull rarity (Rare..Mythic) and DestinyFruit, default 1.

    Accepts an int (same count everywhere), rarity names, quality names (Blue..Gold)
    or "DestinyFruit"; counts are clamped to 1..PULL_COUNT_MAX.
    """
    counts = {QUALITY_NAMES[q]: 1 for q in QUALITIES}
    counts["DestinyFruit"] = 1
    if pulls is None:
        return counts
    if isinstance(pulls, (int, float)) and not isinstance(pulls, bool):
        value = _clamp_pull_count(pulls)
        return {key: value for key in counts}
    if not isinstance(pulls, dict):
        return counts
    aliases: dict[str, str] = {QUALITY_NAMES[q]: QUALITY_NAMES[q] for q in QUALITIES}
    aliases.update({q: QUALITY_NAMES[q] for q in QUALITIES})
    aliases.update(
        {"DestinyFruit": "DestinyFruit", "Destiny Fruit": "DestinyFruit", "Destiny": "DestinyFruit"}
    )
    for key, value in pulls.items():
        canonical = aliases.get(str(key))
        if canonical is not None:
            counts[canonical] = _clamp_pull_count(value)
    return counts


def effective_pull_rows(pull_quality: str) -> list[tuple[float, str, int]]:
    """One pull's effective (probability, quality, fragments) with steady-state pity.

    The pity counter's starting position is not tracked, so every pull uses its
    steady-state distribution: with probability g = (1 - p)^(PITY_LIMIT - 1) / E[cycle]
    it is the guaranteed same-rarity relic instead of a natural outcome. This matches the
    single-pull pity formula exactly when the state does not change.
    """
    table = PULL_TABLES[pull_quality]
    p_relic = sum(
        percent / 100
        for percent, quality, fragments in table
        if fragments is None and quality == pull_quality
    )
    if p_relic > 0:
        guarantee = (1 - p_relic) ** (PITY_LIMIT - 1) / pity_cycle_length(p_relic)
    else:
        guarantee = 0.0
    natural = 1.0 - guarantee
    rows: list[tuple[float, str, int]] = []
    for percent, quality, fragments in table:
        prob = natural * percent / 100
        if fragments is None and quality == pull_quality:
            prob += guarantee
        add = FRAGMENTS[quality] if fragments is None else fragments
        rows.append((prob, quality, add))
    return rows


def natural_pull_rows(pull_quality: str) -> list[tuple[float, str, int]]:
    """Natural pull outcomes without pity: (probability, quality, fragments)."""
    return [
        (percent / 100, quality, FRAGMENTS[quality] if fragments is None else fragments)
        for percent, quality, fragments in PULL_TABLES[pull_quality]
    ]


def simulate_pull_total(
    by_quality: dict[str, list[Relic]],
    pull_quality: str,
    pulls: int,
    outcomes: OutcomeModel,
) -> tuple[float, float]:
    """Expected power from `pulls` pulls of `pull_quality` in one series.

    The pull outcomes and the relic/shard state are simulated sequentially: every pull
    is valued on the current expected state, then the state advances by that pull's
    expected fragments (whole relics and fragment bundles distributed evenly over the
    series relics of their quality). `outcomes.shards` is mutated. The second value is
    the natural expectation (no pity guarantee) on the same state path.
    """
    if pulls <= 1:
        return pull_ev_outcomes(by_quality, pull_quality, outcomes)
    effective = effective_pull_rows(pull_quality)
    natural = natural_pull_rows(pull_quality)
    items_by_quality = {quality: by_quality.get(quality, []) for quality in QUALITIES}
    total = 0.0
    total_natural = 0.0
    for _ in range(pulls):
        values: dict[tuple[str, int], float] = {}
        for _, quality, add in effective:
            key = (quality, add)
            if key in values:
                continue
            items = items_by_quality[quality]
            values[key] = (
                sum(outcomes.gain(relic, add) for relic in items) / len(items) if items else 0.0
            )
        for prob, quality, add in effective:
            total += prob * values[(quality, add)]
        for prob, quality, add in natural:
            total_natural += prob * values[(quality, add)]
        additions: dict[str, float] = defaultdict(float)
        for prob, quality, add in effective:
            items = items_by_quality[quality]
            if not items or prob <= 0:
                continue
            per_relic = prob * add / len(items)
            for relic in items:
                additions[relic.id] += per_relic
        for relic_id, delta in additions.items():
            outcomes.shards[relic_id] = float(outcomes.shards.get(relic_id, 0) or 0) + delta
        outcomes.reset_cache()
    return total, total_natural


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


def destiny_one_use(members: list[Relic], outcomes: OutcomeModel) -> float:
    """Expected power from one Destiny Fruit use in a region."""
    by_quality = {
        quality: [relic for relic in members if relic.quality == quality] for quality in QUALITIES
    }
    ev = 0.0
    for quality, chance in DESTINY_CHANCES.items():
        same = by_quality[quality]
        if not same:
            continue
        whole = sum(outcomes.gain(relic, FRAGMENTS[quality]) for relic in same) / len(same)
        ev += chance * whole
    return ev


def simulate_destiny_total(members: list[Relic], uses: int, outcomes: OutcomeModel) -> float:
    """Expected power from `uses` Destiny Fruit uses in one region, sequentially simulated.

    Every use is valued on the current expected state, then the state advances by that
    use's expected fragments (a whole relic distributed evenly over the region's relics
    of its quality). `outcomes.shards` is mutated."""
    if uses <= 1:
        return destiny_one_use(members, outcomes)
    by_quality = {
        quality: [relic for relic in members if relic.quality == quality] for quality in QUALITIES
    }
    total = 0.0
    for _ in range(uses):
        for quality, chance in DESTINY_CHANCES.items():
            same = by_quality[quality]
            if not same:
                continue
            whole = sum(outcomes.gain(relic, FRAGMENTS[quality]) for relic in same) / len(same)
            total += chance * whole
        additions: dict[str, float] = defaultdict(float)
        for quality, chance in DESTINY_CHANCES.items():
            same = by_quality[quality]
            if not same or chance <= 0:
                continue
            per_relic = chance * FRAGMENTS[quality] / len(same)
            for relic in same:
                additions[relic.id] += per_relic
        for relic_id, delta in additions.items():
            outcomes.shards[relic_id] = float(outcomes.shards.get(relic_id, 0) or 0) + delta
        outcomes.reset_cache()
    return total


def destiny_fruit_options(
    series_relics: dict[str, list[Relic]],
    outcomes: OutcomeModel,
    *,
    uses: int = 1,
    outcome_factory: Callable[[], OutcomeModel] | None = None,
) -> list[dict]:
    """Regions ranked by expected power from Destiny Fruit uses (best first).

    A use in a relic's region can drop that whole relic with the chance for its rarity
    (DESTINY_CHANCES). A whole relic is valued by applying FRAGMENTS[quality] to the
    relic's current state (crafting, upgrades and set bonuses unlocked in sequence).
    Each region's value sums the chances of the rarities it has. Relics without a
    region cannot be targeted. With `uses` > 1 each region is simulated sequentially
    with a fresh state from `outcome_factory` (its `shards` are mutated)."""
    groups: dict[tuple[str, str], list[Relic]] = defaultdict(list)
    for pool_id, group in series_relics.items():
        for relic in group:
            if relic.region:
                groups[(relic.region, pool_id)].append(relic)
    options: list[dict] = []
    for (region, pool_id), members in groups.items():
        if uses <= 1:
            ev = destiny_one_use(members, outcomes)
        else:
            if outcome_factory is None:
                raise ValueError("outcome_factory is required for multiple Destiny Fruit uses")
            ev = simulate_destiny_total(members, uses, outcome_factory())
        options.append(
            {
                "region": region,
                "series_id": pool_id,
                "series": members[0].series,
                "ev": ev,
                "pulls": uses,
            }
        )
    options.sort(key=lambda option: option["ev"], reverse=True)
    best = options[0]["ev"] if options else 0.0
    for option in options:
        option["index"] = 100 * option["ev"] / best if best else 0.0
    return options


# --------------------------------------------------------------------------- recommend

def _setup(
    rows: list[dict],
    data: dict,
    set_records: list[dict] | None,
    weights: dict[str, float] | None = None,
):
    growth, notes = star_growth(data, rows)
    scale, scale_notes = stat_scale(data, rows, set_records)
    relics = build_relics(rows, growth, data, scale, weights)
    sets, set_notes = build_sets(set_records or [], scale, weights)
    warnings = notes + scale_notes + set_notes
    if not set_records:
        warnings.append("No set bonuses loaded (outputs/set-bonuses.json): ranking ignores sets.")
    return relics, sets, scale, warnings


def recommend(
    rows: list[dict],
    data: dict,
    owned: dict[str, int],
    set_records: list[dict] | None = None,
    *,
    max_pool: int | None = None,
    weights: dict[str, float] | None = None,
    shards: dict[str, int] | None = None,
    pulls: int | Mapping[str, Any] | None = None,
) -> dict:
    """Best series per pull rarity (relics without a series are not part of any series).

    `weights` maps a stat key to its weight; missing keys count as 1.0.
    `shards` optionally maps relic id -> owned fragments of that relic.
    `pulls` optionally sets the planned pull count per rarity and/or Destiny Fruit uses
    (int or dict keyed by rarity name / quality / "DestinyFruit"; default 1, max
    PULL_COUNT_MAX). Counts > 1 simulate the pulls sequentially on the expected state, so
    `ev` is the expected power over all planned pulls and the ranking can change.

    {"by_rarity": {"Rare": [option, ...best first], ...},
     "destiny_fruit": [region option, ...best first], "universal_value": float,
     "pulls": {"Rare": int, ..., "DestinyFruit": int}, "warnings": [...]};
    option["index"] = 100 * ev / best ev of that group, option["pulls"] = count."""
    relics, sets, _, warnings = _setup(rows, data, set_records, weights)
    counts = normalize_pulls(pulls)

    series_relics: dict[str, list[Relic]] = defaultdict(list)
    for relic in relics:
        if relic.pool_id and (max_pool is None or int(relic.pool_id) <= max_pool):
            series_relics[relic.pool_id].append(relic)
    obtainable = {relic.id for group in series_relics.values() for relic in group}
    _, universal = value_model(relics, sets, owned, obtainable, shards=shards)
    pure_universal = universal_fragment_value(relics, owned, shards)
    outcomes = OutcomeModel(relics, sets, owned, obtainable, shards or {}, pure_universal)

    def fresh_outcomes() -> OutcomeModel:
        return OutcomeModel(
            relics, sets, owned, obtainable, dict(shards or {}), pure_universal
        )

    by_rarity: dict[str, list[dict]] = {QUALITY_NAMES[q]: [] for q in QUALITIES}
    for pool_id, group in series_relics.items():
        by_quality = {
            quality: [relic for relic in group if relic.quality == quality] for quality in QUALITIES
        }
        for quality in QUALITIES:
            rarity = QUALITY_NAMES[quality]
            count = counts[rarity]
            if count <= 1:
                ev, ev_no_pity = pull_ev_outcomes(by_quality, quality, outcomes)
            else:
                ev, ev_no_pity = simulate_pull_total(
                    by_quality, quality, count, fresh_outcomes()
                )
            by_rarity[rarity].append(
                {
                    "series_id": pool_id,
                    "series": group[0].series,
                    "quality": quality,
                    "rarity": rarity,
                    "ev": ev,
                    "ev_no_pity": ev_no_pity,
                    "pulls": count,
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
    return {
        "by_rarity": by_rarity,
        "destiny_fruit": destiny_fruit_options(
            series_relics,
            outcomes,
            uses=counts["DestinyFruit"],
            outcome_factory=fresh_outcomes,
        ),
        "universal_value": universal,
        "pulls": counts,
        "warnings": warnings,
    }


def _round(value: float) -> float:
    return float(f"{value:.9g}")


def advisor_payload(
    rows: list[dict],
    data: dict,
    set_records: list[dict],
    *,
    max_pool: int | None = None,
) -> dict:
    """Everything the in-page advisor (advisor.js) needs: game constants, the base power of
    every relic at 0-6 stars, its stat lines, the set-bonus parts and the stat catalog.
    Built once at page build; the page applies the user's current stat weights."""
    relics, sets, scale, warnings = _setup(rows, data, set_records)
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
            "pull_count_max": PULL_COUNT_MAX,
            "destiny_chances": DESTINY_CHANCES,
        },
        "relics": [
            {
                "id": relic.id,
                "q": relic.quality,
                "pool": relic.pool_id,
                "series": relic.series,
                # obtainable from pulls in the configured scope (never without a series)
                "o": bool(relic.pool_id) and (max_pool is None or int(relic.pool_id) <= max_pool),
                "p": [_round(x) for x in relic.power],
                "s": {key: _round(value) for key, value in relic.stat_lines.items()},
                "region": relic.region,
            }
            for relic in relics
        ],
        "sets": [
            {
                "ids": list(item.relic_ids),
                "b": {
                    condition: {key: _round(value) for key, value in parts.items()}
                    for condition, parts in item.bonus_parts.items()
                },
            }
            for item in sets
        ],
        "stat_catalog": stat_catalog(data, scale, set_records),
        "warnings": warnings,
    }


def set_report(rows: list[dict], data: dict, set_records: list[dict]) -> dict[str, dict[str, float]]:
    """How much power set bonuses give compared with the relics of the set, per rarity.

    collected = bonus / power of the 4 relics at 0 stars
    three     = bonus / power gained by taking the 4 relics from 0 to 3 stars
    awaken    = bonus / power gained by taking them from 3 to 6 stars
    all_in    = all three bonuses / power of the 4 relics at 6 stars
    (averages over the sets of that rarity)"""
    relics, sets, _, _ = _setup(rows, data, set_records)
    by_id = {r.id: r for r in relics}
    ratios: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for relic_set in sets:
        members = [by_id[i] for i in relic_set.relic_ids if i in by_id]
        if len(members) != len(relic_set.relic_ids) or not members:
            continue

        def total(stars: int, members: list[Relic] = members) -> float:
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


def stat_report(data: dict, rows: list[dict], set_records: list[dict]) -> list[tuple[str, dict[str, float | None], float]]:
    """Per stat that a set bonus uses: (name, size of one relic line per quality, value of 1 unit
    relative to the cheapest stat). Sorted from the most to the least valuable per unit."""
    scale, _ = stat_scale(data, rows, set_records)
    used = sorted({s["key"]: s.get("name", s["key"]) for r in set_records for b in r.get("bonuses", []) for s in b.get("stats", [])}.items())
    items = []
    for key, name in used:
        sizes = {q: scale.size(q, key) for q in QUALITIES}
        ref = scale.base.get(key)
        items.append((f"{name} ({key})", sizes, ref))
    best = max((r for _, _, r in items if r), default=1.0)
    return [(name, sizes, best / ref if ref else 0.0) for name, sizes, ref in sorted(items, key=lambda x: x[2] or 1e18)]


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
    parser.add_argument("--max-pool", type=int, default=None, help="highest series to consider (default: all)")
    parser.add_argument("--sets", action="store_true", help="print set bonus power vs relic power")
    parser.add_argument("--stats", action="store_true", help="print the size of a stat line per quality (what a stat is worth)")
    parser.add_argument("--stars", action="store_true", help="print the game's star growth next to the model")
    parser.add_argument(
        "--stat-weight",
        action="append",
        default=[],
        metavar="KEY=WEIGHT",
        help="stat weight, e.g. CritRatePercent=2 (repeatable; unassigned stats count as 1)",
    )
    parser.add_argument(
        "--pulls",
        action="append",
        default=[],
        metavar="RARITY=N",
        help="planned pulls for one rarity (Rare/Epic/Legendary/Mythic/Blue..Gold) "
        "or DestinyFruit=N (repeatable; default 1, max 500)",
    )
    args = parser.parse_args()
    weights = {}
    for item in args.stat_weight:
        key, _, value = item.partition("=")
        if not key or not value:
            parser.error(f"invalid --stat-weight {item!r}; expected KEY=WEIGHT")
        weights[key] = float(value)
    pulls: dict[str, int] = {}
    for item in args.pulls:
        key, _, value = item.partition("=")
        try:
            pulls[key.strip()] = int(value)
        except ValueError:
            parser.error(f"invalid --pulls {item!r}; expected RARITY=N")
        if not key.strip():
            parser.error(f"invalid --pulls {item!r}; expected RARITY=N")

    rows, data, owned, set_records = load_inputs(args.output)
    if args.stars:
        print("Star growth, game table vs model (x base power at 0..6 stars):")
        for rarity, item in star_report(data, rows).items():
            for name, values in item.items():
                print(f"  {rarity:<10}{name:<7}" + " ".join(f"{v:>6.2f}" for v in values))
        print()
    if args.stats:
        print(
            f"Stat sizes: one stat line of a relic (level {STAT_LEVEL}, 0 stars) per quality; "
            "value = worth of one unit vs the weakest stat."
        )
        print(f"{'stat':<34}{'Rare':>8}{'Epic':>8}{'Legendary':>11}{'Mythic':>8}{'value':>8}")
        for name, sizes, value in stat_report(data, rows, set_records):
            cells = "".join(
                f"{(sizes[q] or 0) / 100:>{w}.2f}" for q, w in zip(QUALITIES, (8, 8, 11, 8), strict=True)
            )
            print(f"{name[:33]:<34}{cells}{value:>8.2f}")
        print("(percent stats in %, flat stats in game units)\n")
    if args.sets:
        print("Set bonus power relative to the relics of the set (average per rarity):")
        print(f"{'':<10}{'collected':>11}{'to 3 stars':>12}{'3 -> 6':>10}{'all bonuses vs 6-star relics':>31}")
        for rarity, r in set_report(rows, data, set_records).items():
            print(f"{rarity:<10}{r['collected']:>11.1%}{r['three']:>12.1%}{r['awaken']:>10.1%}{r['all_in']:>31.1%}")
        print()
    result = recommend(
        rows, data, owned, set_records, max_pool=args.max_pool, weights=weights, pulls=pulls or None
    )
    print(f"Owned relics: {len(owned)}. Index: best series for that rarity = 100.")
    for rarity, options in result["by_rarity"].items():
        count = result["pulls"][rarity]
        planned = f" (planned: {count})" if count > 1 else ""
        print(f"\n{rarity} pulls{planned}")
        if not options or options[0]["ev"] == 0:
            print("  nothing to gain in this rarity")
            continue
        for rank, option in enumerate(options[: args.top], 1):
            print(f"  {rank}. {option['series'][:44]:<44} {option['index']:>6.1f}")
    destiny = result.get("destiny_fruit", [])
    if destiny:
        uses = result["pulls"]["DestinyFruit"]
        planned = f" (planned: {uses} uses)" if uses > 1 else ""
        print(f"\nDestiny Fruit (suggested region){planned}")
        for rank, option in enumerate(destiny[: args.top], 1):
            label = f"{option['region']} — {option['series']}"
            print(f"  {rank}. {label[:48]:<48} {option['index']:>6.1f}")
    for warning in result["warnings"]:
        print(f"\nNote: {warning}")


if __name__ == "__main__":
    main()
