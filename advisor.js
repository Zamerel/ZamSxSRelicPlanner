// Pull advisor engine, runs in the page (inlined by build_relics_app.py) and in node.
// It is a port of pull_advisor.py; tests/test_pull_advisor.py checks that both agree.
// Model and assumptions: see the docstring of pull_advisor.py.
function createAdvisor(payload) {
  const cfg = payload.config;
  const byId = new Map(payload.relics.map(r => [r.id, r]));
  const conv = quality => cfg.fragments[quality];
  const upgradeCost = (stars, quality) => (stars < cfg.awaken_from ? (stars + 1) * conv(quality) : null);
  const awakenCost = quality => cfg.awaken_cost_mult * conv(quality);
  const meets = (stars, required) => stars !== undefined && stars >= required;
  const statWeight = (weights, key) => {
    const value = weights && weights[key];
    return value === undefined || value === null ? 1 : Number(value);
  };

  // Base power multiplied by the relic's own stat lines at the user's weights.
  function relicPower(relic, stars, weights) {
    const lines = relic.s || {};
    const keys = Object.keys(lines);
    let total = 0;
    let weighted = 0;
    for (const key of keys) {
      const line = lines[key];
      total += line;
      weighted += line * statWeight(weights, key);
    }
    return relic.p[stars] * (total > 0 ? weighted / total : 1);
  }

  // Set-bonus power at the user's weights (parts are stored at weight 1).
  function setPower(parts, weights) {
    let total = 0;
    for (const [key, value] of Object.entries(parts || {})) {
      total += value * statWeight(weights, key);
    }
    return total;
  }

  // Remaining cost in relic-fragment equivalents to bring a relic to `required` stars.
  // Owned shards of that relic pay the earliest steps first.
  function costToReach(quality, stars, required, shards) {
    let cost = 0;
    if (stars === undefined) { cost = conv(quality); stars = 0; }
    while (stars < required) {
      const step = upgradeCost(stars, quality);
      cost += step !== null ? step : awakenCost(quality) * cfg.rf_per_universal;
      stars += 1;
    }
    return Math.max(0, cost - Math.max(0, Number(shards) || 0));
  }

  // Power gained and fragments paid by the next step not already funded by `shards`.
  function fragmentStep(relic, stars, shards, weights) {
    let remaining = Math.max(0, Number(shards) || 0);
    let s = stars;
    if (s === undefined) {
      const cost = conv(relic.q);
      if (remaining >= cost) { remaining -= cost; s = 0; }
      else return { gain: relicPower(relic, 0, weights), cost };
    }
    while (s < cfg.awaken_from) {
      const cost = upgradeCost(s, relic.q);
      const gain = Math.max(0, relicPower(relic, s + 1, weights) - relicPower(relic, s, weights));
      if (remaining >= cost) { remaining -= cost; s += 1; continue; }
      return { gain, cost };
    }
    return { gain: 0, cost: 1 };
  }

  // owned: { relicId: stars }, shards: { relicId: fragments }.
  // Returns power per fragment of every relic + per universal fragment.
  function valueModel(owned, weights, shards) {
    const setRate = new Map();
    const maxRate = new Map();
    for (const set of payload.sets) {
      const members = set.ids.map(id => byId.get(id));
      if (!members.length || members.includes(undefined)) continue;
      if (!members.every(m => owned[m.id] !== undefined || m.o)) continue; // can never be completed
      for (const [key, required] of Object.entries(cfg.thresholds)) {
        const power = setPower(set.b[key], weights);
        const remaining = members.reduce(
          (sum, m) => sum + costToReach(m.q, owned[m.id], required, shards[m.id] || 0), 0);
        if (power <= 0 || remaining <= 0) continue;
        for (const m of members) {
          if (meets(owned[m.id], required)) continue;
          setRate.set(m.id, (setRate.get(m.id) || 0) + power / remaining);
          if (key === 'FullMaxStar') maxRate.set(m.id, power / remaining);
        }
      }
    }
    let universal = 0;
    for (const r of payload.relics) {
      const stars = owned[r.id];
      if (stars === undefined || stars >= cfg.max_stars) continue;
      const gain = Math.max(0, relicPower(r, cfg.max_stars, weights) - relicPower(r, cfg.awaken_from, weights));
      // Fragments left after five stars convert to universal fragments (3:1).
      const spare = Math.max(0, (shards[r.id] || 0) - costToReach(r.q, stars, cfg.awaken_from, 0));
      const ufRemaining = awakenCost(r.q) - spare / cfg.rf_per_universal;
      if (ufRemaining <= 0) continue; // awaken already paid for by fragments
      universal = Math.max(universal, gain / ufRemaining + cfg.rf_per_universal * (maxRate.get(r.id) || 0));
    }
    const values = new Map();
    for (const r of payload.relics) {
      const stars = owned[r.id];
      if (stars !== undefined && stars >= cfg.awaken_from) {
        values.set(r.id, universal / cfg.rf_per_universal); // only good for conversion
        continue;
      }
      const { gain, cost } = fragmentStep(r, stars, shards[r.id] || 0, weights);
      values.set(r.id, gain / cost + (setRate.get(r.id) || 0));
    }
    return { values, universal };
  }

  // Expected power per pull of `pullQuality`: [with pity, without pity].
  function pullEv(perQuality, pullQuality) {
    let pRelic = 0, vRelic = 0, vOther = 0;
    for (const [percent, quality, fragments] of cfg.pull_tables[pullQuality]) {
      const prob = percent / 100;
      const perFragment = perQuality[quality] || 0;
      if (fragments === null && quality === pullQuality) {
        pRelic = prob;
        vRelic = conv(quality) * perFragment;
      } else {
        vOther += prob * (fragments === null ? conv(quality) : fragments) * perFragment;
      }
    }
    const noPity = vOther + pRelic * vRelic;
    const length = (1 - Math.pow(1 - pRelic, cfg.pity_limit)) / pRelic;
    return [((length - 1) * vOther / (1 - pRelic) + vRelic) / length, noPity];
  }

  // Regions ranked by expected power of one Destiny Fruit use (best first).
  // A use in a relic's region can drop that whole relic with the chance for its rarity.
  // A whole relic is worth FRAGMENTS[quality] * its fragment value; duplicates are fragments
  // of that same relic. Relics without a region cannot be targeted.
  function destinyFruitOptions(values) {
    const groups = new Map();
    for (const r of payload.relics) {
      if (!r.o || !r.region) continue;
      const key = `${r.pool}\u0000${r.region}`;
      if (!groups.has(key)) groups.set(key, { region: r.region, pool: r.pool, members: [] });
      groups.get(key).members.push(r);
    }
    const options = [];
    for (const entry of groups.values()) {
      let ev = 0;
      for (const [quality, chance] of Object.entries(cfg.destiny_chances || {})) {
        const same = entry.members.filter(r => r.q === quality);
        if (!same.length) continue;
        const perFragment = same.reduce((sum, r) => sum + (values.get(r.id) || 0), 0) / same.length;
        ev += chance * conv(quality) * perFragment;
      }
      options.push({ region: entry.region, series_id: entry.pool, series: entry.members[0].series, ev });
    }
    options.sort((a, b) => b.ev - a.ev);
    const best = options.length ? options[0].ev : 0;
    for (const option of options) option.index = best ? 100 * option.ev / best : 0;
    return options;
  }

  // Best series for each pull rarity: { Rare: [option, ...best first], ... }
  function recommend(owned, weights, shards) {
    shards = shards || {};
    const { values, universal } = valueModel(owned, weights, shards);
    const series = new Map();
    for (const r of payload.relics) {
      if (!r.o) continue;
      if (!series.has(r.pool)) series.set(r.pool, []);
      series.get(r.pool).push(r);
    }
    const byRarity = Object.fromEntries(cfg.qualities.map(q => [cfg.quality_names[q], []]));
    for (const [pool, group] of series) {
      const byQuality = {};
      const perQuality = {};
      for (const q of cfg.qualities) {
        const items = group.filter(r => r.q === q);
        byQuality[q] = items;
        perQuality[q] = items.length ? items.reduce((sum, r) => sum + values.get(r.id), 0) / items.length : null;
      }
      for (const q of cfg.qualities) {
        const [ev, evNoPity] = pullEv(perQuality, q);
        const same = byQuality[q];
        byRarity[cfg.quality_names[q]].push({
          series_id: pool,
          series: group[0].series,
          quality: q,
          rarity: cfg.quality_names[q],
          ev,
          ev_no_pity: evNoPity,
          total: same.length,
          owned: same.filter(r => owned[r.id] !== undefined).length,
          maxed: same.filter(r => owned[r.id] >= cfg.max_stars).length,
        });
      }
    }
    for (const options of Object.values(byRarity)) {
      options.sort((a, b) => b.ev - a.ev);
      const best = options.length ? options[0].ev : 0;
      for (const option of options) option.index = best ? 100 * option.ev / best : 0;
    }
    return {
      by_rarity: byRarity,
      destiny_fruit: destinyFruitOptions(values),
      universal_value: universal,
      warnings: payload.warnings,
    };
  }

  return { recommend };
}

if (typeof module !== 'undefined') module.exports = { createAdvisor };
