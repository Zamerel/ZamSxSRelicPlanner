"""Tests for pull_advisor.py (synthetic data, no network):

    python tests/test_pull_advisor.py
"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pull_advisor as pa  # noqa: E402

STAR_MULT = {0: 10000, 1: 11000, 2: 12000, 3: 13500, 4: 15000, 5: 17000, 6: 20000}


def make_data(relics: list[dict]) -> dict:
    return {
        "maxLv": 5,
        "props": {"atk": {"name": "ATK"}},
        "curves": {"1": {"5": {"atk": 1000}}, "2": {"5": {"atk": 2000}}},
        "star": {"1": {str(s): {"atk": m} for s, m in STAR_MULT.items()}},
        "relics": relics,
    }


def make_row(rid: int, quality: str, pool: int, curve: int) -> dict:
    raw = {"id": rid, "cv": curve, "sc": 1, "sp": [], "lp": ["atk"], "ep": []}
    return {
        "id": rid, "name": f"R{rid}", "quality": quality, "pool_id": pool,
        "pool_name": f"Series {pool}", "map_name": f"Map {pool}", "raw": raw,
    }


def simulate(values: dict, pull_quality: str, pulls: int, seed: int = 1) -> float:
    """Plays the actual pity rules pull by pull and returns the average value per pull."""
    rng = random.Random(seed)
    table = pa.PULL_TABLES[pull_quality]
    counter = 0
    total = 0.0
    for _ in range(pulls):
        counter += 1
        if counter == pa.PITY_LIMIT:
            outcome = next(row for row in table if row[2] is None and row[1] == pull_quality)
        else:
            roll = rng.random() * 100
            acc = 0.0
            for outcome in table:
                acc += outcome[0]
                if roll < acc:
                    break
        _, quality, fragments = outcome
        total += (fragments or pa.FRAGMENTS[quality]) * (values.get(quality) or 0.0)
        if fragments is None and quality == pull_quality:
            counter = 0  # only a relic of the SAME rarity resets pity
    return total / pulls


def make_set(set_id: int, relic_ids: list[int], quality: str, collected: int, three: int, awaken: int) -> dict:
    def stat(v: int) -> list[dict]:
        return [{"key": "atk", "name": "ATK", "value": v, "display": ""}]
    return {
        "id": set_id, "name": f"Set {set_id}", "quality": quality, "element": "Light",
        "relic_ids": relic_ids,
        # a value of 0 means the set has no bonus at that condition
        "bonuses": [
            {"condition_key": key, "stats": stat(value)}
            for key, value in (("FullCollected", collected), ("FullThreeStar", three), ("FullMaxStar", awaken))
            if value
        ],
    }


def model(rows: list[dict], sets: list[dict], owned: dict, obtainable: set | None = None,
          shards: dict[str, int] | None = None):
    data = make_data([r["raw"] for r in rows])
    growth, _ = pa.star_growth(data, rows)
    relics = pa.build_relics(rows, growth)
    built, _ = pa.build_sets(sets, pa.stat_scale(data, rows, sets)[0])
    ids = {r.id for r in relics if r.pool_id} if obtainable is None else obtainable
    values, universal = pa.value_model(relics, built, owned, ids, shards=shards)
    return {r.id: r for r in relics}, values, universal


def test_costs() -> None:
    assert pa.craft_cost("Gold") == 60
    assert pa.upgrade_cost(0, "Blue") == 20
    assert pa.upgrade_cost(4, "Purple") == 5 * 30
    assert pa.upgrade_cost(5, "Orange") is None  # awaken uses universal fragments
    assert pa.awaken_cost("Orange") == 80
    assert pa.cost_to_reach("Blue", None, 0) == 20
    assert pa.cost_to_reach("Blue", None, 3) == 20 * (1 + 1 + 2 + 3)
    assert pa.cost_to_reach("Blue", 5, 6) == 20 * 6  # 2*conv universal = 6*conv fragments
    assert pa.cost_to_reach("Blue", None, 6) == 20 * 22
    assert pa.cost_to_reach("Blue", 6, 6) == 0


def test_owned_fragments_reduce_remaining_cost() -> None:
    assert pa.cost_to_reach("Blue", None, 0, 20) == 0            # enough to craft
    assert pa.cost_to_reach("Blue", None, 0, 5) == 15
    assert pa.cost_to_reach("Blue", 2, 3, 20) == 40              # step costs 60
    assert pa.cost_to_reach("Blue", 2, 3, 60) == 0               # step fully funded
    assert pa.cost_to_reach("Blue", 2, 3, 10_000) == 0
    assert pa.cost_to_reach("Blue", 5, 6, 0) == 120


def test_fragments_skip_funded_steps_in_value_model() -> None:
    rows = [make_row(1, "Blue", 1, 1)]
    relics, values, _ = model(rows, [], {"1": 2}, shards={"1": 0})
    relic = relics["1"]
    assert abs(values["1"] - (relic.power[3] - relic.power[2]) / 60) < 1e-12
    # 60 fragments pay the 2 -> 3 step, so the next fragment is valued at 3 -> 4
    _, funded, _ = model(rows, [], {"1": 2}, shards={"1": 60})
    assert abs(funded["1"] - (relic.power[4] - relic.power[3]) / 80) < 1e-12
    # fragments also pay for crafting an unowned relic
    _, crafted, _ = model(rows, [], {}, shards={"1": 20})
    assert abs(crafted["1"] - (relic.power[1] - relic.power[0]) / 20) < 1e-12
    # everything up to five stars is funded: no normal step left
    _, maxed, _ = model(rows, [], {"1": 0}, shards={"1": 20 * (1 + 1 + 2 + 3 + 4 + 5)})
    assert maxed["1"] == 0


def test_fragments_reduce_awaken_cost_for_universal_value() -> None:
    rows = [make_row(1, "Blue", 1, 1)]
    _, _, universal_plain = model(rows, [], {"1": 5})
    # 60 spare fragments = 20 universal fragments, half of the 40 UF awaken cost
    _, _, universal_partial = model(rows, [], {"1": 5}, shards={"1": 60})
    assert universal_partial > universal_plain > 0
    # the full 40 UF = 120 relic fragments: nothing left to gain from universals
    _, _, universal_funded = model(rows, [], {"1": 5}, shards={"1": 120})
    assert universal_funded == 0
    # 3 -> 5 stars costs 80 + 100 = 180 fragments; only the surplus converts
    _, _, universal_three_plain = model(rows, [], {"1": 3})
    _, _, universal_three_no_spare = model(rows, [], {"1": 3}, shards={"1": 179})
    assert universal_three_no_spare == universal_three_plain
    _, _, universal_three_spare = model(rows, [], {"1": 3}, shards={"1": 240})
    assert abs(universal_three_spare - 2 * universal_three_plain) < 1e-9


def test_pity_formula_matches_simulation() -> None:
    values: dict[str, float | None] = {"Blue": 1.0, "Purple": 2.5, "Orange": 0.7, "Gold": 4.0}
    for quality in pa.QUALITIES:
        with_pity, _ = pa.pull_ev(values, quality)
        sim = simulate(values, quality, 600_000)
        assert abs(sim - with_pity) / with_pity < 0.01, (quality, sim, with_pity)


def test_pity_cycle_length() -> None:
    assert abs(pa.pity_cycle_length(0.15) - (1 - 0.85 ** 10) / 0.15) < 1e-12
    assert 1 < pa.pity_cycle_length(0.05) < 10


def test_destiny_fruit_suggests_best_region() -> None:
    rows = []
    for rid, quality in ((1, "Blue"), (2, "Purple"), (3, "Orange")):
        row = make_row(rid, quality, 1, 1)
        row["region_name"] = "Map I"
        rows.append(row)
    other = make_row(4, "Blue", 1, 1)
    other["region_name"] = "Map II"
    rows.append(other)
    rows.append(make_row(5, "Purple", 1, 1))  # no region: cannot be targeted
    out_of_scope = make_row(6, "Blue", 2, 1)
    out_of_scope["region_name"] = "Map III"
    rows.append(out_of_scope)
    data = make_data([r["raw"] for r in rows])

    result = pa.recommend(rows, data, {}, max_pool=1)
    options = result["destiny_fruit"]
    assert [o["region"] for o in options] == ["Map I", "Map II"]
    # unowned relics: one fragment is worth 1, so a whole relic is FRAGMENTS[quality]
    expected = 0.016 * 20 + 0.005 * 30 + 0.0015 * 40
    assert abs(options[0]["ev"] - expected) < 1e-12 and options[0]["index"] == 100.0
    assert abs(options[1]["ev"] - 0.016 * 20) < 1e-12
    assert abs(options[1]["index"] - 100 * 0.016 * 20 / expected) < 1e-9
    assert all(o["series_id"] == "1" for o in options)


def test_destiny_fruit_ignores_series_without_relics() -> None:
    rows = [make_row(1, "Blue", 0, 1)]
    rows[0]["region_name"] = "Map I"
    data = make_data([r["raw"] for r in rows])
    assert pa.recommend(rows, data, {})["destiny_fruit"] == []


def test_outcome_gain_uses_sequential_upgrade_steps() -> None:
    rows = [make_row(1, "Blue", 1, 1)]
    relics, _, _ = model(rows, [], {"1": 2}, shards={"1": 56})
    relic = relics["1"]
    outcomes = pa.OutcomeModel(list(relics.values()), [], {"1": 2}, {"1"}, {"1": 56}, 0.0)
    p = relic.power
    # 20 new fragments finish 2 -> 3 stars (60) and leave 16 toward 3 -> 4 (80)
    expected = (p[3] + 16 / 80 * (p[4] - p[3])) - (p[2] + 56 / 60 * (p[3] - p[2]))
    assert abs(outcomes.gain(relic, pa.FRAGMENTS["Blue"]) - expected) < 1e-12
    # once the upgrade is reached, the next shards are worth the following step
    at_step = pa.OutcomeModel(list(relics.values()), [], {"1": 2}, {"1"}, {"1": 60}, 0.0)
    assert at_step.gain(relic, 10) < outcomes.gain(relic, 10)


def test_outcome_gain_counts_a_set_bonus_only_when_completed() -> None:
    rows = [make_row(i, "Blue", 1, 1) for i in (1, 2, 3, 4)]
    sets = [make_set(9, [1, 2, 3, 4], "Blue", collected=0, three=2000, awaken=0)]
    data = make_data([r["raw"] for r in rows])
    growth, _ = pa.star_growth(data, rows)
    scale, _ = pa.stat_scale(data, rows, sets)
    relics = {r.id: r for r in pa.build_relics(rows, growth, data, scale)}
    built = pa.build_sets(sets, scale)[0]
    owned = {"1": 3, "2": 3, "3": 3, "4": 2}
    shards = {"4": 56}
    outcomes = pa.OutcomeModel(
        list(relics.values()), built, owned, set(relics), shards, 0.0
    )
    relic = relics["4"]
    p = relic.power
    star_gain = (p[3] + 16 / 80 * (p[4] - p[3])) - (p[2] + 56 / 60 * (p[3] - p[2]))
    bonus = built[0].bonus_power["FullThreeStar"]
    # the whole relic completes 3 stars for the last set member: the bonus is earned once
    assert abs(outcomes.gain(relic, pa.FRAGMENTS["Blue"]) - (star_gain + bonus)) < 1e-12


def test_outcome_gain_does_not_double_count_awaken_set_bonus() -> None:
    rows = [make_row(i, "Blue", 1, 1) for i in (1, 2, 3, 4)]
    sets = [make_set(9, [1, 2, 3, 4], "Blue", collected=0, three=0, awaken=2000)]
    data = make_data([r["raw"] for r in rows])
    growth, _ = pa.star_growth(data, rows)
    scale, _ = pa.stat_scale(data, rows, sets)
    relics = {r.id: r for r in pa.build_relics(rows, growth, data, scale)}
    built = pa.build_sets(sets, scale)[0]
    owned = {"1": 5, "2": 5, "3": 5, "4": 5}
    pure = pa.universal_fragment_value(list(relics.values()), owned)
    outcomes = pa.OutcomeModel(list(relics.values()), built, owned, set(relics), {}, pure)
    relic = relics["4"]
    star_gain = pa.FRAGMENTS["Blue"] * pure / pa.RF_PER_UNIVERSAL
    bonus = built[0].bonus_power["FullMaxStar"]
    remaining = sum(
        pa.cost_to_reach(member.quality, owned[member.id], 6, 0) for member in relics.values()
    )
    expected = star_gain + bonus * pa.FRAGMENTS["Blue"] / remaining
    assert abs(outcomes.gain(relic, pa.FRAGMENTS["Blue"]) - expected) < 1e-12
    assert outcomes.gain(relic, pa.FRAGMENTS["Blue"]) < star_gain + bonus


def test_power_and_fragment_values_without_sets() -> None:
    rows = [make_row(1, "Blue", 1, 1), make_row(2, "Gold", 1, 2)]
    relics, values, universal = model(rows, [], {"1": 2})
    blue, gold = relics["1"], relics["2"]
    assert blue.power[0] == pa.RELIC_VALUE["Blue"] and gold.power[0] == pa.RELIC_VALUE["Gold"]
    for stars in range(6):                                          # +20% of the base per star
        assert abs(blue.power[stars] - blue.power[0] * (1 + 0.2 * stars)) < 1e-9
    assert blue.power[6] - blue.power[5] > 0.2 * blue.power[0]      # awaken gives more
    gain = blue.power[3] - blue.power[2]
    assert abs(values["1"] - gain / (3 * 20)) < 1e-12              # owned at 2 stars
    assert abs(values["2"] - 1.0) < 1e-12                          # not owned: crafting = 1 per fragment
    awaken_gain = blue.power[6] - blue.power[5]
    assert abs(universal - awaken_gain / 40) < 1e-12
    for stars in (5, 6):
        _, v, u = model(rows, [], {"1": stars})
        assert abs(v["1"] - u / 3) < 1e-12
    _, v, u = model(rows, [], {"1": 6})
    assert u == 0 and v["1"] == 0                                   # nothing left to awaken


def test_relics_of_one_quality_are_worth_the_same() -> None:
    # same quality, different stat curves: still the same worth
    rows = [make_row(1, "Blue", 1, 1), make_row(2, "Blue", 1, 2), make_row(3, "Gold", 1, 2)]
    data = make_data([r["raw"] for r in rows])
    growth, notes = pa.star_growth(data, rows)
    relics = {r.id: r for r in pa.build_relics(rows, growth)}
    assert notes == []
    assert relics["1"].power == relics["2"].power
    assert relics["3"].power[0] > relics["1"].power[0]              # qualities still differ
    for stars in range(6):
        assert abs(relics["1"].power[stars] - pa.RELIC_VALUE["Blue"] * (1 + 0.2 * stars)) < 1e-9
    # awaken: k = awaken step / average normal step in the game's table (here 0.30 / 0.14)
    k = (STAR_MULT[6] - STAR_MULT[5]) / ((STAR_MULT[5] - STAR_MULT[0]) / 5)
    assert abs(growth["Blue"][6] - (1 + 0.2 * 5 + 0.2 * k)) < 1e-9
    # tables that do not show a bigger awaken step: counted as a normal star, with a warning
    flat = {**data, "star": {"1": {str(s): {"atk": 10000 + 1000 * s} for s in range(7)}}}
    flat_growth, notes = pa.star_growth(flat, rows)
    assert abs(flat_growth["Blue"][6] - (1 + 0.2 * 6)) < 1e-9 and "Rare" in notes[0]
    # awaken bonus that differs between relics of one quality is averaged, with a warning
    data["star"]["2"] = {str(s): {"atk": 10000 + 2 * (m - 10000)} for s, m in STAR_MULT.items()}
    data["star"]["2"]["6"]["atk"] = 40000
    rows[1]["raw"]["sc"] = 2
    _, notes = pa.star_growth(data, rows)
    assert any("different awaken" in n for n in notes)
    report = pa.star_report(data, rows)
    assert len(report["Rare"]["table"]) == 7 and report["Rare"]["model"][0] == 1.0


def test_stat_weights_scale_relic_power() -> None:
    data, rows = stat_world()
    growth, _ = pa.star_growth(data, rows)
    scale, _ = pa.stat_scale(data, rows)
    base = {r.id: r for r in pa.build_relics(rows, growth)}
    weighted = {r.id: r for r in pa.build_relics(rows, growth, data, scale, {"Crit": 2.0})}
    # relic 11 carries Aegis + Crit; relic 10 carries Aegis + Dmg
    assert abs(weighted["11"].power[0] / base["11"].power[0] - 1.5) < 1e-4
    assert weighted["10"].power[0] == base["10"].power[0]
    for stars in range(7):
        assert abs(weighted["11"].power[stars] / base["11"].power[stars] - 1.5) < 1e-4
    disabled = {r.id: r for r in pa.build_relics(rows, growth, data, scale, {"Crit": 0.0})}
    assert abs(disabled["11"].power[0] / base["11"].power[0] - 0.5) < 1e-4
    assert disabled["10"].power[0] == base["10"].power[0]


def test_set_bonus_power_uses_stat_weights() -> None:
    data, rows = stat_world()
    sets = [set_of("Gold", "Crit", 120), set_of("Gold", "AtkPct", 120)]
    scale, _ = pa.stat_scale(data, rows, sets)
    default, _ = pa.build_sets(sets, scale)
    weighted, _ = pa.build_sets(sets, scale, {"Crit": 2.0})
    assert abs(weighted[0].bonus_power["FullCollected"] - 2 * default[0].bonus_power["FullCollected"]) < 1e-9
    assert weighted[1].bonus_power == default[1].bonus_power
    assert weighted[0].bonus_parts["FullCollected"]["Crit"] == default[0].bonus_parts["FullCollected"]["Crit"]


def test_reward_stats_are_ignored() -> None:
    data, rows = stat_world()
    scale, _ = pa.stat_scale(data, rows)
    # a reward line on a relic does not contribute even if the game gives it a size
    data["curves"]["1"]["16"]["HangUpMoneyAddPercent"] = 300
    row = {"id": 99, "quality": "Gold", "raw": {"id": 99, "cv": 1, "sc": 1, "sp": [], "lp": ["Atk", "HangUpMoneyAddPercent"], "ep": []}}
    assert set(pa.relic_stat_lines(data, row, scale)) == {"Atk"}
    # a reward set-bonus stat never contributes and is not reported as unknown
    sets = [set_of("Gold", "HangUpMoneyAddPercent", 300)]
    built, notes = pa.build_sets(sets, scale)
    assert built[0].bonus_power["FullCollected"] == 0
    assert built[0].bonus_parts["FullCollected"] == {}
    assert notes == []


def test_equal_weights_match_default_recommendation() -> None:
    data, rows = stat_world()
    for row in rows:
        row["pool_id"] = 1
        row["pool_name"] = "Series 1"
        row["map_name"] = "Map 1"
    sets = [make_set(1, [10, 11, 12, 13], "Gold", 120, 120, 120)]
    payload = pa.advisor_payload(rows, data, sets)
    weights = {item["key"]: 1.0 for item in payload["stat_catalog"]}
    default = pa.recommend(rows, data, {"10": 2}, sets)
    weighted = pa.recommend(rows, data, {"10": 2}, sets, weights=weights)
    assert abs(default["universal_value"] - weighted["universal_value"]) < 1e-12
    for rarity, options in default["by_rarity"].items():
        for a, b in zip(options, weighted["by_rarity"][rarity], strict=True):
            assert a["series_id"] == b["series_id"]
            assert abs(a["ev"] - b["ev"]) < 1e-12


def test_stat_catalog_lists_non_reward_stats() -> None:
    data, rows = stat_world()
    scale, _ = pa.stat_scale(data, rows)
    catalog = pa.stat_catalog(data, scale)
    keys = {item["key"] for item in catalog}
    assert {"Atk", "Dmg", "Crit", "CritDmg", "AtkPct", "Aegis"} <= keys
    assert not any(key.startswith(pa.REWARD_STAT_PREFIXES) for key in keys)


def test_elemental_and_reward_stats_are_ignored_in_star_growth() -> None:
    # One normal stat (+20%/star, x4 at awaken) plus an elemental damage line
    # (+10%/star, x2) and a reward line (+40%/star). Only the normal stat counts.
    row = make_row(1, "Gold", 1, 1)
    row["raw"]["lp"] = ["atk", "CritRatePercent", "FireDamageAdd", "HangUpMoneyAddPercent"]
    data = make_data([row["raw"]])
    multipliers = {s: 10000 + 2000 * s for s in range(6)}
    multipliers[6] = 40000
    data["star"]["1"] = {
        str(s): {
            "atk": m,
            "CritRatePercent": m,
            "FireDamageAdd": 10000 + 1000 * s,
            "HangUpMoneyAddPercent": 10000 + 4000 * s,
        }
        for s, m in multipliers.items()
    }
    growth, notes = pa.star_growth(data, [row])
    assert notes == []
    assert growth["Gold"] == (1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 4.0)
    report = pa.star_report(data, [row])
    assert report["Mythic"]["table"] == growth["Gold"]


def test_set_bonus_spread_over_remaining_cost() -> None:
    rows = [make_row(i, "Blue", 1, 1) for i in (1, 2, 3, 4)]
    sets = [make_set(9, [1, 2, 3, 4], "Blue", collected=2000, three=0, awaken=0)]
    owned = {"1": 0, "2": 0, "3": 0}
    _, plain, _ = model(rows, [], owned)
    _, with_set, _ = model(rows, sets, owned)
    data = make_data([r["raw"] for r in rows])
    # a line of "atk" is 1000 on these relics (1 line each): 2000 is two lines of a Rare relic
    bonus = 2000 / 1000 * pa.RELIC_VALUE["Blue"]
    built = pa.build_sets(sets, pa.stat_scale(data, rows, sets)[0])[0]
    assert abs(built[0].bonus_power["FullCollected"] - bonus) < 1e-12
    # only relic 4 is missing: cost 20, so each of its fragments carries bonus / 20
    assert abs(with_set["4"] - plain["4"] - bonus / 20) < 1e-12
    # owned members already met "collected" and gain nothing from it
    assert with_set["1"] == plain["1"]


def stat_world() -> tuple[dict, list[dict]]:
    """Relics shaped like the game's: Mythic carries flat and percentage stats of different
    sizes, Rare only flat ones (every quality is 0.2 / 0.4 / 0.6 / 1.0 of the Mythic sizes)."""
    gold = {"Atk": 9751, "Dmg": 250, "Crit": 500, "CritDmg": 750, "AtkPct": 1250, "Aegis": 575}
    blue = {"Atk": 1950, "Aegis": 115}
    data = {
        "maxLv": 28, "props": {}, "star": {"1": {"0": {}}},
        "curves": {"1": {"16": gold}, "2": {"16": blue}},
    }
    rows = []
    for i, key in enumerate(("Dmg", "Crit", "CritDmg", "AtkPct")):
        raw = {"id": 10 + i, "cv": 1, "sc": 1, "sp": ["Aegis"], "lp": [key], "ep": []}
        rows.append({"id": 10 + i, "quality": "Gold", "raw": raw})
    for i in range(3):
        raw = {"id": 20 + i, "cv": 2, "sc": 1, "sp": ["Aegis"], "lp": ["Atk"], "ep": []}
        rows.append({"id": 20 + i, "quality": "Blue", "raw": raw})
    raw = {"id": 30, "cv": 1, "sc": 1, "sp": ["Aegis"], "lp": ["Atk"], "ep": []}
    rows.append({"id": 30, "quality": "Gold", "raw": raw})
    return data, rows


def test_stat_sizes_come_from_the_relics() -> None:
    data, rows = stat_world()
    scale, notes = pa.stat_scale(data, rows)
    assert notes == [] and scale.lines == {"Gold": 1, "Blue": 1}
    # Mythic: DMG 2.5% = Crit Rate 5% = Crit DMG 7.5% = ATK% 12.5%
    assert [scale.size("Gold", k) for k in ("Dmg", "Crit", "CritDmg", "AtkPct")] == [250, 500, 750, 1250]
    assert abs(scale.factor["Blue"] - 0.2) < 1e-3
    # Rare relics carry no percentage stat, its size comes from the other quality
    blue_atk_pct = scale.size("Blue", "AtkPct")
    assert blue_atk_pct is not None and abs(blue_atk_pct - 250) < 0.1   # data is rounded
    assert scale.size("Blue", "Nope") is None


def set_of(quality: str, key: str, value: int) -> dict:
    record = make_set(1, [1], quality, value, 0, 0)
    record["bonuses"][0]["stats"][0]["key"] = key
    return record


def test_set_bonus_value_follows_the_stat() -> None:
    data, rows = stat_world()
    sets = [set_of("Gold", "Crit", 120), set_of("Gold", "AtkPct", 120), set_of("Blue", "AtkPct", 100)]
    scale, _ = pa.stat_scale(data, rows, sets)
    gold_crit, gold_atk, blue_atk = (s.bonus_power["FullCollected"] for s in pa.build_sets(sets, scale)[0])
    line = pa.RELIC_VALUE["Gold"]       # a relic is worth one variable stat line
    assert abs(gold_crit - 120 / 500 * line) < 1e-9
    # the same number of percent is worth 2.5x more as Crit Rate than as ATK% (5% vs 12.5% per line)
    assert abs(gold_crit / gold_atk - 2.5) < 1e-9
    # a Rare set bonus is sized in Rare lines, although Rare relics have no percentage stats
    assert abs(blue_atk - 100 / 250 * pa.RELIC_VALUE["Blue"]) < 1e-3
    # the number counts, the kind of stat does not
    big = pa.build_sets([set_of("Gold", "Crit", 240)], scale)[0][0]
    assert abs(big.bonus_power["FullCollected"] / gold_crit - 2) < 1e-9


def test_set_bonus_stat_no_relic_carries() -> None:
    data, rows = stat_world()
    sets = [set_of("Gold", "Dmg", 70), set_of("Gold", "Heal", 70), set_of("Gold", "Mystery", 33)]
    scale, _ = pa.stat_scale(data, rows, sets)
    built, notes = pa.build_sets(sets, scale)
    # Heal has the same value as Dmg in the same kind of bonus: it is sized like Dmg
    assert built[1].bonus_power == built[0].bonus_power
    # nothing to compare Mystery with: ignored and reported
    assert built[2].bonus_power["FullCollected"] == 0 and "Mystery" in notes[0]


def test_unreachable_set_is_worth_nothing() -> None:
    rows = [make_row(i, "Blue", 1, 1) for i in (1, 2, 3, 4)]
    sets = [make_set(9, [1, 2, 3, 4], "Blue", collected=2000, three=1000, awaken=1000)]
    owned = {"1": 0, "2": 0}
    _, plain, _ = model(rows, [], owned)
    _, blocked, _ = model(rows, sets, owned, obtainable={"1", "2", "3"})  # 4 can never drop
    assert blocked == plain
    _, reachable, _ = model(rows, sets, owned)
    assert reachable["3"] > plain["3"]


def test_set_bonus_makes_a_series_more_valuable() -> None:
    rows = []
    for pool, base in ((1, 1), (2, 5)):
        rows += [make_row(base * 100 + i, "Blue", pool, 1) for i in range(4)]
    owned = {"100": 0, "101": 0, "102": 0, "500": 0, "501": 0, "502": 0}
    sets = [make_set(1, [100, 101, 102, 103], "Blue", 3000, 3000, 3000),
            make_set(2, [500, 501, 502, 503], "Blue", 0, 0, 0)]
    data = make_data([r["raw"] for r in rows])
    result = pa.recommend(rows, data, owned, sets)
    rare = result["by_rarity"]["Rare"]
    assert rare[0]["series_id"] == "1" and rare[0]["index"] == 100.0  # set bonus is on offer there
    plain = pa.recommend(rows, data, owned, [])["by_rarity"]["Rare"]
    assert abs(plain[0]["ev"] - plain[1]["ev"]) < 1e-12 and rare[0]["ev"] > plain[0]["ev"]


def test_set_report() -> None:
    rows = [make_row(i, "Blue", 1, 1) for i in (1, 2, 3, 4)]
    sets = [make_set(9, [1, 2, 3, 4], "Blue", 1000, 1000, 1000)]
    data = make_data([r["raw"] for r in rows])
    report = pa.set_report(rows, data, sets)["Rare"]
    bonus = 1000 / 1000 * pa.RELIC_VALUE["Blue"]
    assert abs(report["collected"] - bonus / (4 * pa.RELIC_VALUE["Blue"])) < 1e-12
    growth, _ = pa.star_growth(data, rows)
    power6 = 4 * pa.RELIC_VALUE["Blue"] * growth["Blue"][6]
    assert abs(report["all_in"] - 3 * bonus / power6) < 1e-12


def test_recommend_structure() -> None:
    rows = []
    rid = 0
    for pool in (1, 2):
        for quality in pa.QUALITIES:
            for _ in range(3):
                rid += 1
                rows.append(make_row(rid, quality, pool, 1))
    for offset, empty_pool in enumerate(("", 0, None)):         # no series, however it is stored
        rows.append({**make_row(990 + offset, "Blue", 0, 1), "pool_id": empty_pool})
    data = make_data([r["raw"] for r in rows])

    result = pa.recommend(rows, data, {})
    assert set(result["by_rarity"]) == {"Rare", "Epic", "Legendary", "Mythic"}
    assert all(len(v) == 2 and v[0]["ev"] > 0 for v in result["by_rarity"].values())
    assert any("set bonuses" in w for w in result["warnings"])

    owned = {str(r["id"]): 6 for r in rows if r["pool_id"] == 1}  # series 1 fully awakened
    result = pa.recommend(rows, data, owned)
    for options in result["by_rarity"].values():
        assert options[0]["series_id"] == "2"
        assert options[1]["ev"] == 0
    assert result["by_rarity"]["Rare"][0]["relics"]["Rare"] == {"total": 3, "owned": 0, "maxed": 0}
    assert {o["series_id"] for o in pa.recommend(rows, data, {}, max_pool=1)["by_rarity"]["Rare"]} == {"1"}
    for options in pa.recommend(rows, data, {})["by_rarity"].values():
        assert {o["series_id"] for o in options} == {"1", "2"}         # no "0", "None" or "" series
    payload = pa.advisor_payload(rows, data, [])
    assert [r["o"] for r in payload["relics"] if r["id"] >= "990"] == [False] * 3


def test_js_engine_matches_python() -> None:
    """advisor.js (runs in the page) must give the same numbers as pull_advisor.py."""
    if not shutil.which("node"):
        print("skip test_js_engine_matches_python (node not installed)")
        return
    rng = random.Random(7)
    rows, sets = [], []
    rid = 0
    for pool in range(1, 5):
        for quality in pa.QUALITIES:
            ids = []
            for slot in range(4):
                rid += 1
                ids.append(rid)
                row = make_row(rid, quality, pool, rng.choice((1, 2)))
                row["region_name"] = f"Pool {pool} Region {slot}"
                rows.append(row)
            sets.append(make_set(rid, ids, quality, rng.randint(50, 400), rng.randint(50, 400), rng.randint(50, 400)))
    rows.append(make_row(900, "Gold", 99, 2))  # a series out of scope (not pullable)
    rows[-1]["region_name"] = "Out of scope region"
    sets.append(make_set(900, [900, 1, 2, 3], "Gold", 300, 300, 300))
    data = make_data([r["raw"] for r in rows])
    payload = pa.advisor_payload(rows, data, sets, max_pool=4)
    script = (
        "const {createAdvisor} = require(process.argv[1]);"
        "const {payload, owned, weights} = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "console.log(JSON.stringify(createAdvisor(payload).recommend(owned, weights)));"
    )
    for trial in range(5):
        owned = {str(r["id"]): rng.randint(0, 6) for r in rows if rng.random() < 0.4 * trial / 4 + 0.1}
        weights = {"atk": 0.5 + trial}
        expected = pa.recommend(rows, data, owned, sets, max_pool=4, weights=weights)
        out = subprocess.run(
            ["node", "-e", script, str(ROOT / "advisor.js")],
            input=json.dumps({"payload": payload, "owned": owned, "weights": weights}),
            capture_output=True, text=True, check=True,
        ).stdout
        got = json.loads(out)
        assert abs(got["universal_value"] - expected["universal_value"]) < 1e-6 * (1 + expected["universal_value"])
        for rarity, options in expected["by_rarity"].items():
            assert len(got["by_rarity"][rarity]) == len(options)
            for mine, theirs in zip(got["by_rarity"][rarity], options, strict=True):
                assert abs(mine["ev"] - theirs["ev"]) <= 1e-6 * (1 + theirs["ev"]), (rarity, mine, theirs)
                assert abs(mine["index"] - theirs["index"]) < 1e-4
                assert mine["owned"] == theirs["relics"][rarity]["owned"]
        assert len(got["destiny_fruit"]) == len(expected["destiny_fruit"])
        for mine, theirs in zip(got["destiny_fruit"], expected["destiny_fruit"], strict=True):
            assert mine["region"] == theirs["region"] and mine["series_id"] == theirs["series_id"]
            assert abs(mine["ev"] - theirs["ev"]) <= 1e-6 * (1 + theirs["ev"])
            assert abs(mine["index"] - theirs["index"]) < 1e-4


def test_js_engine_matches_python_with_fragments() -> None:
    """Fragment-aware advisor.js must agree with pull_advisor.py too."""
    if not shutil.which("node"):
        print("skip test_js_engine_matches_python_with_fragments (node not installed)")
        return
    rng = random.Random(11)
    rows, sets = [], []
    rid = 0
    for pool in range(1, 4):
        for quality in pa.QUALITIES:
            ids = []
            for slot in range(4):
                rid += 1
                ids.append(rid)
                row = make_row(rid, quality, pool, rng.choice((1, 2)))
                row["region_name"] = f"Pool {pool} Region {slot}"
                rows.append(row)
            sets.append(make_set(rid, ids, quality, rng.randint(50, 400), rng.randint(50, 400), rng.randint(50, 400)))
    data = make_data([r["raw"] for r in rows])
    payload = pa.advisor_payload(rows, data, sets)
    script = (
        "const {createAdvisor} = require(process.argv[1]);"
        "const {payload, owned, weights, shards} = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "console.log(JSON.stringify(createAdvisor(payload).recommend(owned, weights, shards)));"
    )
    for _ in range(5):
        owned = {str(r["id"]): rng.randint(0, 6) for r in rows if rng.random() < 0.5}
        shards = {str(r["id"]): rng.choice((0, 10, 40, 120, 400)) for r in rows if rng.random() < 0.6}
        expected = pa.recommend(rows, data, owned, sets, shards=shards)
        out = subprocess.run(
            ["node", "-e", script, str(ROOT / "advisor.js")],
            input=json.dumps({"payload": payload, "owned": owned, "weights": {}, "shards": shards}),
            capture_output=True, text=True, check=True,
        ).stdout
        got = json.loads(out)
        assert abs(got["universal_value"] - expected["universal_value"]) < 1e-6 * (1 + expected["universal_value"])
        for rarity, options in expected["by_rarity"].items():
            assert len(got["by_rarity"][rarity]) == len(options)
            for mine, theirs in zip(got["by_rarity"][rarity], options, strict=True):
                assert abs(mine["ev"] - theirs["ev"]) <= 1e-6 * (1 + theirs["ev"]), (rarity, mine, theirs)
        assert len(got["destiny_fruit"]) == len(expected["destiny_fruit"])
        for mine, theirs in zip(got["destiny_fruit"], expected["destiny_fruit"], strict=True):
            assert mine["region"] == theirs["region"] and mine["series_id"] == theirs["series_id"]
            assert abs(mine["ev"] - theirs["ev"]) <= 1e-6 * (1 + theirs["ev"])
            assert abs(mine["index"] - theirs["index"]) < 1e-4


def test_normalize_pulls_aliases_and_clamp() -> None:
    defaults = pa.normalize_pulls()
    assert defaults == {"Rare": 1, "Epic": 1, "Legendary": 1, "Mythic": 1, "DestinyFruit": 1}
    assert pa.normalize_pulls(10) == {key: 10 for key in defaults}
    assert pa.normalize_pulls({"Blue": 3, "Purple": 4, "Orange": 5, "Gold": 6, "DestinyFruit": 7}) == {
        "Rare": 3, "Epic": 4, "Legendary": 5, "Mythic": 6, "DestinyFruit": 7,
    }
    assert pa.normalize_pulls({"Rare": 0, "Epic": -5, "Legendary": 9999, "Destiny Fruit": 9}) == {
        "Rare": 1, "Epic": 1, "Legendary": pa.PULL_COUNT_MAX, "Mythic": 1, "DestinyFruit": 9,
    }
    bad: dict[str, int | str] = {"Unknown": 50, "Mythic": "bad"}
    assert pa.normalize_pulls(bad)["Rare"] == 1
    assert pa.normalize_pulls(bad)["Mythic"] == 1


def test_planned_pulls_simulate_sequential_diminishing_returns() -> None:
    rows = [make_row(1, "Blue", 1, 1)]
    data = make_data([r["raw"] for r in rows])
    pull = pa.PULL_TABLES["Blue"]
    assert pull  # the rare table also drops shards of other qualities (worth 0 here)
    one = pa.recommend(rows, data, {}, pulls={"Rare": 1})["by_rarity"]["Rare"][0]
    many = pa.recommend(rows, data, {}, pulls={"Rare": 50})["by_rarity"]["Rare"][0]
    assert many["pulls"] == 50 and one["pulls"] == 1
    # relics advance from unowned -> crafted -> upgraded, so later pulls gain less
    assert many["ev"] > one["ev"]
    assert many["ev"] < 50 * one["ev"]
    assert many["ev_no_pity"] != many["ev"]
    # packed options also carry their count
    result = pa.recommend(rows, data, {})
    assert result["pulls"] == {key: 1 for key in result["pulls"]}
    assert result["by_rarity"]["Rare"][0]["pulls"] == 1


def test_planned_pull_counts_are_independent_per_rarity() -> None:
    rows, sets = [], []
    rid = 0
    for pool in (1, 2):
        for quality in pa.QUALITIES:
            ids = []
            for _ in range(3):
                rid += 1
                ids.append(rid)
                row = make_row(rid, quality, pool, 1)
                row["region_name"] = f"Pool {pool} Region {rid}"
                rows.append(row)
            sets.append(make_set(rid, ids, quality, 100, 100, 100))
    data = make_data([r["raw"] for r in rows])
    owned = {str(r["id"]): 1 for r in rows[:8]}
    base = pa.recommend(rows, data, owned, sets)
    mixed = pa.recommend(
        rows, data, owned, sets,
        pulls={"Rare": 12, "Epic": 1, "Legendary": 7, "Mythic": 3, "DestinyFruit": 5},
    )
    assert mixed["pulls"] == {"Rare": 12, "Epic": 1, "Legendary": 7, "Mythic": 3, "DestinyFruit": 5}
    assert [o["ev"] for o in mixed["by_rarity"]["Epic"]] == [o["ev"] for o in base["by_rarity"]["Epic"]]
    assert {o["series_id"]: o["ev"] for o in mixed["by_rarity"]["Rare"]} != {
        o["series_id"]: o["ev"] for o in base["by_rarity"]["Rare"]
    }
    assert {o["region"]: o["ev"] for o in mixed["destiny_fruit"]} != {
        o["region"]: o["ev"] for o in base["destiny_fruit"]
    }
    assert all(o["pulls"] == 5 for o in mixed["destiny_fruit"])


def test_planned_pulls_can_change_ranking() -> None:
    rows = []
    compositions = {
        1: [("Orange", 1), ("Blue", 4), ("Blue", 4), ("Blue", 1)],
        2: [("Purple", 1), ("Blue", 4), ("Blue", 6), ("Orange", 5)],
    }
    shards_by_position = {(1, "Orange", 1): 10, (2, "Orange", 5): 40}
    rid = 0
    owned, shards = {}, {}
    for pool, items in compositions.items():
        for quality, stars in items:
            rid += 1
            rows.append(make_row(rid, quality, pool, 1))
            owned[str(rid)] = stars
            if (pool, quality, stars) in shards_by_position:
                shards[str(rid)] = shards_by_position[(pool, quality, stars)]
    data = make_data([r["raw"] for r in rows])
    single = pa.recommend(rows, data, owned, shards=shards, pulls={"Legendary": 1})
    planned = pa.recommend(rows, data, owned, shards=shards, pulls={"Legendary": 30})
    assert single["by_rarity"]["Legendary"][0]["series_id"] == "1"
    assert planned["by_rarity"]["Legendary"][0]["series_id"] == "2"
    assert planned["pulls"]["Legendary"] == 30


def test_steady_state_pity_rows_match_single_pull_formula() -> None:
    values: dict[str, float | None] = {"Blue": 1.0, "Purple": 2.0, "Orange": 3.0, "Gold": 4.0}
    for quality in pa.QUALITIES:
        effective = pa.effective_pull_rows(quality)
        assert abs(sum(prob for prob, _, _ in effective) - 1.0) < 1e-12
        natural = pa.natural_pull_rows(quality)
        assert abs(sum(prob for prob, _, _ in natural) - 1.0) < 1e-12
        ev_with, ev_without = pa.pull_ev(values, quality)
        expected_natural = sum(
            percent / 100 * (pa.FRAGMENTS[q] if fragments is None else fragments) * (values[q] or 0.0)
            for percent, q, fragments in pa.PULL_TABLES[quality]
        )
        assert abs(ev_without - expected_natural) < 1e-12
        effective_value = sum(
            prob * (pa.FRAGMENTS[q] if fragments is None else fragments) * (values[q] or 0.0)
            for prob, q, fragments in effective
        )
        assert abs(effective_value - ev_with) < 1e-9


def test_planned_destiny_fruit_uses() -> None:
    rows = []
    for rid, quality, region in (
        (1, "Blue", "Map A"), (2, "Blue", "Map A"),
        (3, "Gold", "Map B"), (4, "Blue", "Map B"),
    ):
        row = make_row(rid, quality, 1, 1)
        row["region_name"] = region
        rows.append(row)
    data = make_data([r["raw"] for r in rows])
    one = pa.recommend(rows, data, {}, pulls={"DestinyFruit": 1})["destiny_fruit"]
    many = pa.recommend(rows, data, {}, pulls={"DestinyFruit": 8})["destiny_fruit"]
    by_region_one = {o["region"]: o["ev"] for o in one}
    by_region_many = {o["region"]: o["ev"] for o in many}
    assert set(by_region_one) == {"Map A", "Map B"}
    assert all(o["pulls"] == 1 for o in one) and all(o["pulls"] == 8 for o in many)
    for region in by_region_one:
        assert by_region_many[region] > by_region_one[region]
        assert by_region_many[region] < 8 * by_region_one[region]
        assert by_region_many[region] > 0


def test_js_engine_matches_python_for_planned_pulls() -> None:
    """Planned counts per rarity and Destiny Fruit match between advisor.js and Python."""
    if not shutil.which("node"):
        print("skip test_js_engine_matches_python_for_planned_pulls (node not installed)")
        return
    rng = random.Random(13)
    rows, sets = [], []
    rid = 0
    for pool in range(1, 4):
        for quality in pa.QUALITIES:
            ids = []
            for slot in range(3):
                rid += 1
                ids.append(rid)
                row = make_row(rid, quality, pool, rng.choice((1, 2)))
                row["region_name"] = f"Pool {pool} Region {slot}"
                rows.append(row)
            sets.append(make_set(rid, ids, quality, rng.randint(50, 400), rng.randint(50, 400), rng.randint(50, 400)))
    data = make_data([r["raw"] for r in rows])
    payload = pa.advisor_payload(rows, data, sets)
    script = (
        "const {createAdvisor} = require(process.argv[1]);"
        "const {payload, owned, weights, shards, pulls} = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "console.log(JSON.stringify(createAdvisor(payload).recommend(owned, weights, shards, pulls)));"
    )
    owned = {str(r["id"]): rng.randint(0, 6) for r in rows if rng.random() < 0.5}
    shards = {str(r["id"]): rng.choice((0, 10, 40, 120, 240)) for r in rows if rng.random() < 0.6}
    weights = {"atk": 2.0}
    pulls = {"Rare": 12, "Epic": 1, "Legendary": 5, "Mythic": 9, "DestinyFruit": 6}
    expected = pa.recommend(rows, data, owned, sets, weights=weights, shards=shards, pulls=pulls)
    out = subprocess.run(
        ["node", "-e", script, str(ROOT / "advisor.js")],
        input=json.dumps({"payload": payload, "owned": owned, "weights": weights, "shards": shards, "pulls": pulls}),
        capture_output=True, text=True, check=True,
    ).stdout
    got = json.loads(out)
    assert got["pulls"] == expected["pulls"] == {
        "Rare": 12, "Epic": 1, "Legendary": 5, "Mythic": 9, "DestinyFruit": 6,
    }
    for rarity, options in expected["by_rarity"].items():
        assert len(got["by_rarity"][rarity]) == len(options)
        for mine, theirs in zip(got["by_rarity"][rarity], options, strict=True):
            assert mine["series_id"] == theirs["series_id"]
            assert mine["pulls"] == theirs["pulls"]
            assert abs(mine["ev"] - theirs["ev"]) <= 1e-6 * (1 + theirs["ev"]), (rarity, mine, theirs)
            assert abs(mine["ev_no_pity"] - theirs["ev_no_pity"]) <= 1e-6 * (1 + theirs["ev_no_pity"])
            assert abs(mine["index"] - theirs["index"]) < 1e-4
    assert len(got["destiny_fruit"]) == len(expected["destiny_fruit"])
    for mine, theirs in zip(got["destiny_fruit"], expected["destiny_fruit"], strict=True):
        assert mine["region"] == theirs["region"] and mine["series_id"] == theirs["series_id"]
        assert mine["pulls"] == theirs["pulls"]
        assert abs(mine["ev"] - theirs["ev"]) <= 1e-6 * (1 + theirs["ev"])
        assert abs(mine["index"] - theirs["index"]) < 1e-4


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
