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
  function costToReach(quality, stars, required) {
    let cost = 0;
    if (stars === undefined) { cost = conv(quality); stars = 0; }
    while (stars < required) {
      const step = upgradeCost(stars, quality);
      cost += step !== null ? step : awakenCost(quality) * cfg.rf_per_universal;
      stars += 1;
    }
    return cost;
  }

  // owned: { relicId: stars }. Returns power per fragment of every relic + per universal fragment.
  function valueModel(owned, weights) {
    const setRate = new Map();
    const maxRate = new Map();
    for (const set of payload.sets) {
      const members = set.ids.map(id => byId.get(id));
      if (!members.length || members.includes(undefined)) continue;
      if (!members.every(m => owned[m.id] !== undefined || m.o)) continue; // can never be completed
      for (const [key, required] of Object.entries(cfg.thresholds)) {
        const power = setPower(set.b[key], weights);
        const remaining = members.reduce((sum, m) => sum + costToReach(m.q, owned[m.id], required), 0);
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
      universal = Math.max(universal, gain / awakenCost(r.q) + cfg.rf_per_universal * (maxRate.get(r.id) || 0));
    }
    const values = new Map();
    for (const r of payload.relics) {
      const stars = owned[r.id];
      if (stars !== undefined && stars >= cfg.awaken_from) {
        values.set(r.id, universal / cfg.rf_per_universal); // only good for conversion
        continue;
      }
      const gain = stars === undefined
        ? relicPower(r, 0, weights)
        : Math.max(0, relicPower(r, stars + 1, weights) - relicPower(r, stars, weights));
      const cost = stars === undefined ? conv(r.q) : upgradeCost(stars, r.q);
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

  // Best series for each pull rarity: { Rare: [option, ...best first], ... }
  function recommend(owned, weights) {
    const { values, universal } = valueModel(owned, weights);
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
    return { by_rarity: byRarity, universal_value: universal, warnings: payload.warnings };
  }

  return { recommend };
}

if (typeof module !== 'undefined') module.exports = { createAdvisor };
