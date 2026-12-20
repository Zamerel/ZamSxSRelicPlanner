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
    let pureUniversal = 0;
    for (const r of payload.relics) {
      const stars = owned[r.id];
      if (stars === undefined || stars >= cfg.max_stars) continue;
      const gain = Math.max(0, relicPower(r, cfg.max_stars, weights) - relicPower(r, cfg.awaken_from, weights));
      // Fragments left after five stars convert to universal fragments (3:1).
      const spare = Math.max(0, (shards[r.id] || 0) - costToReach(r.q, stars, cfg.awaken_from, 0));
      const ufRemaining = awakenCost(r.q) - spare / cfg.rf_per_universal;
      if (ufRemaining <= 0) continue; // awaken already paid for by fragments
      pureUniversal = Math.max(pureUniversal, gain / ufRemaining);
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
    return { values, universal, pureUniversal };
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

  // Relic (stars, leftover shards) after adding `fragments` and paying craft/star steps.
  // Stars stop at awaken_from: the 5 -> 6 step uses universal fragments instead.
  function advanceState(quality, stars, shards, fragments) {
    let remaining = Math.max(0, Number(shards) || 0) + Math.max(0, Number(fragments) || 0);
    const cost = conv(quality);
    let s = stars;
    if (s === undefined) {
      if (remaining >= cost) { remaining -= cost; s = 0; }
      else return { stars: undefined, shards: remaining };
    }
    while (s < cfg.awaken_from) {
      const step = upgradeCost(s, quality);
      if (remaining < step) break;
      remaining -= step;
      s += 1;
    }
    return { stars: s, shards: remaining };
  }

  // Sequential value of adding fragments (FRAGMENTS[q] = a whole relic) to one relic.
  // A shard is worth the next step's gain / its cost; after the step it switches to the
  // following step. Set bonuses are credited only when their thresholds complete.
  // `universal` excludes set-bonus rates because those are credited separately here.
  function createOutcomeModel(owned, weights, shards, universal) {
    const links = new Map();
    for (const set of payload.sets) {
      const members = set.ids.map(id => byId.get(id));
      if (!members.length || members.includes(undefined)) continue;
      if (!members.every(m => owned[m.id] !== undefined || m.o)) continue;
      const conditions = [];
      for (const [key, required] of Object.entries(cfg.thresholds)) {
        const power = setPower(set.b[key], weights);
        if (power <= 0 || members.every(m => meets(owned[m.id], required))) continue;
        const before = new Map();
        let total = 0;
        for (const m of members) {
          const cost = costToReach(m.q, owned[m.id], required, shards[m.id] || 0);
          before.set(m.id, cost);
          total += cost;
        }
        conditions.push({ required, power, total, before });
      }
      if (!conditions.length) continue;
      for (const m of members) {
        if (!links.has(m.id)) links.set(m.id, []);
        links.get(m.id).push({ members, conditions });
      }
    }
    const powerCache = new Map();
    function powerAt(r, stars) {
      let arr = powerCache.get(r.id);
      if (!arr) { arr = []; powerCache.set(r.id, arr); }
      if (arr[stars] === undefined) arr[stars] = relicPower(r, stars, weights);
      return arr[stars];
    }
    function potential(r, stars, shards) {
      const c = conv(r.q);
      let total = Math.max(0, Number(shards) || 0);
      let s = stars;
      if (s === undefined) {
        if (total < c) return powerAt(r, 0) * total / c;
        total -= c; s = 0;
      }
      let value = powerAt(r, s);
      while (s < cfg.awaken_from) {
        const cost = upgradeCost(s, r.q);
        const gain = Math.max(0, powerAt(r, s + 1) - powerAt(r, s));
        if (total >= cost) { value += gain; total -= cost; s += 1; }
        else return value + gain * total / cost;
      }
      return value + total * universal / cfg.rf_per_universal;
    }
    const cache = new Map();
    function gain(r, fragments) {
      const key = `${r.id}\u0000${fragments}`;
      if (cache.has(key)) return cache.get(key);
      const s0 = owned[r.id];
      const f0 = shards[r.id] || 0;
      const after = advanceState(r.q, s0, f0, fragments);
      let value = potential(r, after.stars, after.shards) - potential(r, s0, f0);
      for (const link of links.get(r.id) || []) {
        for (const cond of link.conditions) {
          const afterCost = costToReach(r.q, after.stars, cond.required, after.shards);
          const afterTotal = cond.total - (cond.before.get(r.id) || 0) + afterCost;
          const allAfter = meets(after.stars, cond.required) && link.members.every(m =>
            m.id === r.id ? true : meets(owned[m.id], cond.required));
          if (allAfter) value += cond.power;
          else if (cond.total > 0 && afterTotal < cond.total)
            value += cond.power * (cond.total - afterTotal) / cond.total;
        }
      }
      cache.set(key, value);
      return value;
    }
    return { gain };
  }

  // Expected power per pull of `pullQuality`: [with pity, without pity], using
  // sequential gains for each outcome chunk.
  function pullEvOutcomes(byQuality, pullQuality, outcomes) {
    let pRelic = 0, vRelic = 0, vOther = 0;
    for (const [percent, quality, fragments] of cfg.pull_tables[pullQuality]) {
      const prob = percent / 100;
      const add = fragments === null ? conv(quality) : fragments;
      const items = byQuality[quality] || [];
      const value = items.length
        ? items.reduce((sum, r) => sum + outcomes.gain(r, add), 0) / items.length
        : 0;
      if (fragments === null && quality === pullQuality) {
        pRelic = prob;
        vRelic = value;
      } else {
        vOther += prob * value;
      }
    }
    const noPity = vOther + pRelic * vRelic;
    const length = (1 - Math.pow(1 - pRelic, cfg.pity_limit)) / pRelic;
    return [((length - 1) * vOther / (1 - pRelic) + vRelic) / length, noPity];
  }

  // Regions ranked by expected power of one Destiny Fruit use (best first).
  // A use in a relic's region can drop that whole relic with the chance for its rarity.
  // A whole relic is valued by applying FRAGMENTS[quality] to its current state
  // (crafting, upgrades and set bonuses unlocked sequentially). Relics without a region
  // cannot be targeted.
  function destinyFruitOptions(outcomes) {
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
        const whole = same.reduce((sum, r) => sum + outcomes.gain(r, conv(quality)), 0) / same.length;
        ev += chance * whole;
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
    const { universal, pureUniversal } = valueModel(owned, weights, shards);
    const outcomes = createOutcomeModel(owned, weights, shards, pureUniversal);
    const series = new Map();
    for (const r of payload.relics) {
      if (!r.o) continue;
      if (!series.has(r.pool)) series.set(r.pool, []);
      series.get(r.pool).push(r);
    }
    const byRarity = Object.fromEntries(cfg.qualities.map(q => [cfg.quality_names[q], []]));
    for (const [pool, group] of series) {
      const byQuality = {};
      for (const q of cfg.qualities) byQuality[q] = group.filter(r => r.q === q);
      for (const q of cfg.qualities) {
        const [ev, evNoPity] = pullEvOutcomes(byQuality, q, outcomes);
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
      destiny_fruit: destinyFruitOptions(outcomes),
      universal_value: universal,
      warnings: payload.warnings,
    };
  }

  return { recommend };
}

if (typeof module !== 'undefined') module.exports = { createAdvisor };
