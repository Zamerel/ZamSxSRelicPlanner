"""Unit tests for scraper_relics.py (synthetic data, no network)."""

from __future__ import annotations

import io
from email.message import Message

import pytest

import scraper_relics as sr


def sample_data() -> dict:
    return {
        "maxLv": 28,
        "props": {
            "atk": {"name": "ATK "},
            "CritRatePercent": {"name": "Crit Rate", "pct": True},
            "Burn": {"name": "Burn", "pct": True},
        },
        "curves": {
            "1": {
                "1": {"atk": 100, "CritRatePercent": 500, "Burn": 500},
                "2": {"atk": 200, "CritRatePercent": 1000, "Burn": 5000},
                "16": {"atk": 1000, "CritRatePercent": 5000, "Burn": 5000},
            },
            "2": {
                "1": {"atk": 10},
                "16": {"atk": 100},
            },
        },
        "star": {
            "1": {
                "0": {"atk": 10_000, "CritRatePercent": 10_000, "Burn": 10_000},
                "3": {"atk": 15_000, "CritRatePercent": 15_000, "Burn": 15_000},
                "6": {"atk": 40_000, "CritRatePercent": 40_000, "Burn": 40_000},
            },
        },
        "pools": {"11": {"n": "Sylvan Relics", "map": 1}},
        "maps": {"1": {"n": "Verdantglade"}},
        "regions": {"1": "Region One", "1_2": "Verdantglade II"},
        "sets": [{"id": 9, "n": "Set Nine"}],
        "relics": [
            {
                "id": 1,
                "n": "Relic One",
                "q": "Rare",
                "el": "Light",
                "set": 9,
                "pool": 11,
                "reg": [1, 2],
                "cv": 1,
                "sc": 1,
                "sp": ["atk"],
                "lp": ["CritRatePercent"],
                "ep": ["Burn"],
                "task": {"max": 3, "hits": [1, 2, 3]},
            }
        ],
    }


def test_row_at_exact_and_boundary_rows() -> None:
    table = {"1": {"1": {"atk": 1}, "10": {"atk": 10}}}
    assert sr.row_at(table, 1, 1) == {"atk": 1}
    assert sr.row_at(table, 1, 5) == {"atk": 1}      # clamps to first row below
    assert sr.row_at(table, 1, 50) == {"atk": 10}    # clamps to last row
    assert sr.row_at(table, 999, 1) == {}


def test_format_stat() -> None:
    props = {"atk": {"name": "ATK"}, "pct": {"name": "Pct", "pct": True}}
    assert sr.format_stat(props, "atk", 1234) == "1,234"
    assert sr.format_stat(props, "pct", 1250) == "12.5%"


def test_calculated_stats_scaling_and_formatting() -> None:
    data = sample_data()
    relic = data["relics"][0]
    stats = sr.calculated_stats(data, relic, 16, 3)
    by_key = {item["key"]: item for item in stats}
    # order follows sp + lp + ep order and deduplicates keys
    assert [item["key"] for item in stats] == ["atk", "CritRatePercent", "Burn"]
    # 1000 * 1.5 = 1500; 5000 * 1.5 = 7500 -> 75%
    assert by_key["atk"]["value"] == 1500
    assert by_key["atk"]["name"] == "ATK"
    assert by_key["atk"]["display"] == "1,500"
    assert by_key["CritRatePercent"]["value"] == 7500
    assert by_key["CritRatePercent"]["display"] == "75%"


def test_calculated_stats_trigger_limit_rounds_down() -> None:
    data = sample_data()
    relic = data["relics"][0]
    # 5000 * 1.5 = 7500; 3 hits -> 2500 per trigger, 7500 total
    stats = {item["key"]: item for item in sr.calculated_stats(data, relic, 16, 3)}
    burn = stats["Burn"]
    assert burn["value"] == 7500
    assert burn["per_trigger"] == 2500
    assert burn["per_trigger_display"] == "25%"
    assert burn["trigger_limit"] == 3
    # level 2 selects hits[1] = 2: 5000 / 1.5 = 7500; 7500 // 2 = 3750 -> 7500 total
    relic_lvl2 = sr.calculated_stats(data, relic, 2, 3)
    burn_lvl2 = next(item for item in relic_lvl2 if item["key"] == "Burn")
    assert burn_lvl2["trigger_limit"] == 2
    assert burn_lvl2["per_trigger"] == 3750

    # Rounding down is visible when the value is not divisible by the hit count:
    data["relics"][0]["ep"] = ["atk"]
    data["relics"][0]["lp"] = []
    data["relics"][0]["sp"] = []
    data["curves"]["1"]["16"] = {"atk": 1001}
    stats_list = sr.calculated_stats(data, data["relics"][0], 16, 0)
    atk = stats_list[0]
    assert atk["trigger_limit"] == 3
    assert atk["per_trigger"] == 333
    assert atk["value"] == 999


def test_maximum_hits_falls_back_to_task_max() -> None:
    assert sr.maximum_hits({}, 1) == 1
    assert sr.maximum_hits({"task": {"max": 5, "hits": []}}, 3) == 5
    assert sr.maximum_hits({"task": {"max": 5, "hits": [1, 2]}}, 3) == 2


def test_normalise_builds_rows_and_stats_by_star() -> None:
    data = sample_data()
    rows = sr.normalise(data, 16, 0)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == 1
    assert row["set_name"] == "Set Nine"
    assert row["pool_name"] == "Sylvan Relics"
    assert row["map_name"] == "Verdantglade"
    assert row["region_id"] == "1, 2"
    assert row["region_name"] == "Verdantglade II"
    # Burn has 3 triggers at level 16: 5000 // 3 = 1666 per trigger -> 4998 shown
    assert row["calculated_stats"] == "ATK +1,000; Crit Rate +50%; Burn +49.98%"
    assert set(row["calculated_stats_by_star"]) == {str(s) for s in range(7)}
    assert row["calculated_stats_by_star"]["3"].startswith("ATK +1,500")
    assert row["raw"] is data["relics"][0]


def test_region_name_for_handles_missing_and_legacy_shapes() -> None:
    regions = {"11_38": "Verdantglade XII", "7": {"n": "Legacy Region"}}
    assert sr.region_name_for(regions, None) == ""
    assert sr.region_name_for(regions, [11, 38]) == "Verdantglade XII"
    assert sr.region_name_for(regions, 7) == "Legacy Region"
    assert sr.region_name_for(regions, [7]) == "Legacy Region"
    assert sr.region_name_for(regions, [11, 999]) == ""


def test_set_bonus_records() -> None:
    data = {
        "props": {"atk": {"name": "ATK"}, "pct": {"name": "Pct", "pct": True}},
        "condName": {"FullCollected": "Full set"},
        "suit": {"3": {"atk": 120, "pct": -250}},
        "sets": [
            {
                "id": 9,
                "n": "Set Nine",
                "q": "Epic",
                "el": "Light",
                "r": [1, 2],
                "b": [["FullCollected", 3, ["atk", "pct", "missing"]]],
            }
        ],
    }
    records = sr.set_bonus_records(data)
    assert records[0]["relic_ids"] == [1, 2]
    stats = records[0]["bonuses"][0]["stats"]
    assert [s["display"] for s in stats] == ["+120", "-2.5%"]
    assert records[0]["bonuses"][0]["condition"] == "Full set"


def test_find_data_url_resolves_relative_url_and_version() -> None:
    html = '<script id="relicdata" type="application/json">{"url": "/data/relics.json", "v": 42}</script>'
    assert sr.find_data_url(html) == "https://www.purrwikimania.com/data/relics.json?v=42"
    html_no_version = '<script id="relicdata" type="application/json">{"url": "/data/relics.json"}</script>'
    assert sr.find_data_url(html_no_version) == "https://www.purrwikimania.com/data/relics.json"
    with pytest.raises(ValueError):
        sr.find_data_url("<html></html>")


class FakeResponse:
    def __init__(self, body: str, status: int = 200) -> None:
        self.status = status
        self._body = io.BytesIO(body.encode("utf-8"))
        self.headers = Message()

    def read(self) -> bytes:
        return self._body.read()

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_fetch_retries_transient_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}
    sleeps: list[float] = []

    def fake_urlopen(request, timeout=30):
        calls["count"] += 1
        if calls["count"] < 3:
            raise sr.HTTPError(request.full_url, 503, "Service Unavailable", Message(), None)
        return FakeResponse("ok")

    monkeypatch.setattr(sr, "urlopen", fake_urlopen)
    monkeypatch.setattr(sr.time, "sleep", sleeps.append)
    assert sr.fetch("https://example.test/data") == "ok"
    assert calls["count"] == 3
    assert sleeps == [1.0, 2.0]


def test_fetch_does_not_retry_client_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_urlopen(request, timeout=30):
        calls["count"] += 1
        raise sr.HTTPError(request.full_url, 404, "Not Found", Message(), None)

    monkeypatch.setattr(sr, "urlopen", fake_urlopen)
    with pytest.raises(sr.HTTPError):
        sr.fetch("https://example.test/missing")
    assert calls["count"] == 1


def test_fetch_retries_network_errors_and_checks_status(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = [sr.URLError("temporary"), FakeResponse("ok", status=200)]
    sleeps: list[float] = []

    def fake_urlopen(request, timeout=30):
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(sr, "urlopen", fake_urlopen)
    monkeypatch.setattr(sr.time, "sleep", sleeps.append)
    assert sr.fetch("https://example.test/data") == "ok"
    assert sleeps == [1.0]

    bad = FakeResponse("nope", status=201)

    def fake_bad(request, timeout=30):
        return bad

    monkeypatch.setattr(sr, "urlopen", fake_bad)
    with pytest.raises(sr.HTTPError) as excinfo:
        sr.fetch("https://example.test/data", attempts=1)
    assert excinfo.value.code == 201
