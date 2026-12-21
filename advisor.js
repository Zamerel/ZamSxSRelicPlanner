// Pull advisor engine, runs in the page (inlined by build_relics_app.py) and in node.
// It is a port of pull_advisor.py; tests/test_pull_advisor.py checks that both agree.
// Model and assumptions: see the docstring of pull_advisor.py.
function createAdvisor(payload) {
  const cfg = payload.config;
  const relics = payload.relics;
  relics.forEach((r, index) => { r.i = index; });
  const byId = new Map(relics.map(r => [r.id, r]));
  const conv = quality => cfg.fragments[quality];
  const pullCountMax = Number(cfg.pull_count_max) || 500;
  const pullCountKeys = cfg.qualities.map(q => cfg.quality_names[q]).concat('DestinyFruit');
  function clampPullCount(value) {
    const number = Math.trunc(Number(value));
    if (!Number.isFinite(number)) return 1;
    return Math.max(1, Math.min(pullCountMax, number));
  }
  // Planned counts per pull rarity and DestinyFruit (default 1); accepts an int, rarity
  // names, quality names or "DestinyFruit". Mirrors normalize_pulls in pull_advisor.py.
  function normalizePulls(pulls) {
    const counts = {};
    for (const key of pullCountKeys) counts[key] = 1;
    if (pulls === null || pulls === undefined) return counts;
    if (typeof pulls === 'number') {
      const value = clampPullCount(pulls);
      for (const key of pullCountKeys) counts[key] = value;
      return counts;
    }
    if (typeof pulls !== 'object' || Array.isArray(pulls)) return counts;
    const aliases = {};
    for (const q of cfg.qualities) {
      aliases[cfg.quality_names[q]] = cfg.quality_names[q];
      aliases[q] = cfg.quality_names[q];
    }
    aliases.DestinyFruit = 'DestinyFruit';
    aliases['Destiny Fruit'] = 'DestinyFruit';
    aliases.Destiny = 'DestinyFruit';
    for (const [key, value] of Object.entries(pulls)) {
      const canonical = aliases[key];
      if (canonical) counts[canonical] = clampPullCount(value);
    }
    return counts;
  }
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

  // Shared per-recommend power lookup (relic power at each star at the user's weights).
  function powerLookup(weights) {
    const cache = new Array(relics.length);
    return (r, stars) => {
      let arr = cache[r.i];
      if (!arr) { arr = []; cache[r.i] = arr; }
      let value = arr[stars];
      if (value === undefined) { value = relicPower(r, stars, weights); arr[stars] = value; }
      return value;
    };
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
  // Step costs are (s + 1) * conv (awaken 5 -> 6 is 2 * conv universal * rf_per_universal
  // = 6 * conv), so 0 -> s costs conv * s * (s + 1) / 2 and crafting adds conv.
  function costToReach(quality, stars, required, shards) {
    const convSize = conv(quality);
    let cost = 0;
    if (stars === undefined || stars < required) {
      const target = required * (required + 1) / 2;
      const current = stars === undefined ? 0 : stars * (stars + 1) / 2;
      cost = convSize * (target - current + (stars === undefined ? 1 : 0));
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
  // `ownedStars` is indexed by r.i; `shards` is a mutable Float64Array of the same shape.
  function createOutcomeModel(ownedStars, weights, baseShards, universal, powerAt) {
    const shards = new Float64Array(baseShards);
    const links = new Array(relics.length);
    const thresholdEntries = Object.entries(cfg.thresholds);
    for (const set of payload.sets) {
      const members = set.ids.map(id => byId.get(id));
      if (!members.length || members.includes(undefined)) continue;
      if (!members.every(m => ownedStars[m.i] !== undefined || m.o)) continue;
      const conditions = [];
      for (let s = 0; s < thresholdEntries.length; s++) {
        const [key, required] = thresholdEntries[s];
        const power = setPower(set.b[key], weights);
        if (power <= 0 || members.every(m => meets(ownedStars[m.i], required))) continue;
        conditions.push({ required, slot: s, power, total: 0, totalVersion: 0 });
      }
      if (!conditions.length) continue;
      for (const m of members) {
        if (!links[m.i]) links[m.i] = [];
        links[m.i].push({ members, conditions });
      }
    }
    function potential(r, stars, shardCount) {
      const c = conv(r.q);
      let total = Math.max(0, Number(shardCount) || 0);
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
    let stateVersion = 1;
    const costCache = new Array(relics.length);
    const beforePotential = new Array(relics.length);
    function costTo(r, required, slotIndex) {
      const i = r.i;
      let entry = costCache[i];
      if (entry === undefined || entry[0] !== stateVersion) {
        entry = [stateVersion, undefined, undefined, undefined];
        costCache[i] = entry;
      }
      let value = entry[slotIndex + 1];
      if (value === undefined) {
        value = costToReach(r.q, ownedStars[i], required, shards[i]);
        entry[slotIndex + 1] = value;
      }
      return value;
    }
    function potentialBefore(r) {
      const i = r.i;
      let entry = beforePotential[i];
      if (entry === undefined || entry[0] !== stateVersion) {
        entry = [stateVersion, potential(r, ownedStars[i], shards[i])];
        beforePotential[i] = entry;
      }
      return entry[1];
    }
    function resetCache() {
      stateVersion += 1;
    }
    function gain(r, fragments) {
      const i = r.i;
      const after = advanceState(r.q, ownedStars[i], shards[i], fragments);
      let value = potential(r, after.stars, after.shards) - potentialBefore(r);
      const rLinks = links[i];
      if (rLinks) {
        for (const link of rLinks) {
          const members = link.members;
          for (const cond of link.conditions) {
            if (members.every(m => meets(ownedStars[m.i], cond.required))) continue; // completed by an earlier simulated pull
            if (cond.totalVersion !== stateVersion) {
              let total = 0;
              for (const m of members) total += costTo(m, cond.required, cond.slot);
              cond.total = total;
              cond.totalVersion = stateVersion;
            }
            const baseTotal = cond.total;
            const beforeCost = costTo(r, cond.required, cond.slot);
            const afterCost = costToReach(r.q, after.stars, cond.required, after.shards);
            const afterTotal = baseTotal - beforeCost + afterCost;
            const allAfter = meets(after.stars, cond.required) && members.every(m =>
              meets(m === r ? after.stars : ownedStars[m.i], cond.required));
            if (allAfter) value += cond.power;
            else if (baseTotal > 0 && afterTotal < baseTotal)
              value += cond.power * (baseTotal - afterTotal) / baseTotal;
          }
        }
      }
      return value;
    }
    return { gain, resetCache, shards };
  }

  // Expected power per pull of `pullQuality`: [with pity, without pity], using
  // sequential gains for each outcome chunk.
  function pullEvOutcomes(byQuality, pullQuality, outcomes) {
    let pRelic = 0, vRelic = 0, vOther = 0;
    for (const [percent, quality, fragments] of cfg.pull_tables[pullQuality]) {
      const prob = percent / 100;
      const add = fragments === null ? conv(quality) : fragments;
      const items = byQuality[quality] || [];
      let sum = 0;
      for (let i = 0; i < items.length; i++) sum += outcomes.gain(items[i], add);
      const value = items.length ? sum / items.length : 0;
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

  // One pull's effective [probability, quality, fragments] with steady-state pity.
  // Mirrors effective_pull_rows in pull_advisor.py.
  function effectivePullRows(pullQuality) {
    const table = cfg.pull_tables[pullQuality];
    let pRelic = 0;
    for (const [percent, quality, fragments] of table) {
      if (fragments === null && quality === pullQuality) pRelic += percent / 100;
    }
    let guarantee = 0;
    if (pRelic > 0) {
      const cycle = (1 - Math.pow(1 - pRelic, cfg.pity_limit)) / pRelic;
      guarantee = Math.pow(1 - pRelic, cfg.pity_limit - 1) / cycle;
    }
    const natural = 1 - guarantee;
    return table.map(([percent, quality, fragments]) => {
      let prob = natural * percent / 100;
      if (fragments === null && quality === pullQuality) prob += guarantee;
      return [prob, quality, fragments === null ? conv(quality) : fragments];
    });
  }

  // Natural pull outcomes without pity: [probability, quality, fragments].
  function naturalPullRows(pullQuality) {
    return cfg.pull_tables[pullQuality].map(([percent, quality, fragments]) => [
      percent / 100, quality, fragments === null ? conv(quality) : fragments,
    ]);
  }

  // Expected power over `pulls` pulls of `pullQuality` in one series, sequentially
  // simulating the expected state. Mirrors simulate_pull_total in pull_advisor.py.
  function simulatePullTotal(byQuality, pullQuality, pulls, outcomes) {
    if (pulls <= 1) return pullEvOutcomes(byQuality, pullQuality, outcomes);
    const effective = effectivePullRows(pullQuality);
    const natural = naturalPullRows(pullQuality);
    const rows = effective.length;
    const values = new Array(rows);
    let total = 0;
    let totalNatural = 0;
    for (let t = 0; t < pulls; t++) {
      for (let k = 0; k < rows; k++) {
        const quality = effective[k][1];
        const add = effective[k][2];
        const items = byQuality[quality] || [];
        let sum = 0;
        for (let j = 0; j < items.length; j++) sum += outcomes.gain(items[j], add);
        values[k] = items.length ? sum / items.length : 0;
      }
      for (let k = 0; k < rows; k++) {
        total += effective[k][0] * values[k];
        totalNatural += natural[k][0] * values[k];
      }
      // All gains for this pull are computed; now advance the expected state.
      for (let k = 0; k < rows; k++) {
        const prob = effective[k][0];
        const quality = effective[k][1];
        const add = effective[k][2];
        const items = byQuality[quality] || [];
        if (!items.length || prob <= 0) continue;
        const per = prob * add / items.length;
        for (let j = 0; j < items.length; j++) outcomes.shards[items[j].i] += per;
      }
      outcomes.resetCache();
    }
    return [total, totalNatural];
  }

  function destinyOneUse(members, outcomes) {
    const byQuality = {};
    for (const q of cfg.qualities) byQuality[q] = members.filter(r => r.q === q);
    let ev = 0;
    for (const [quality, chance] of Object.entries(cfg.destiny_chances || {})) {
      const same = byQuality[quality] || [];
      if (!same.length) continue;
      let sum = 0;
      for (let i = 0; i < same.length; i++) sum += outcomes.gain(same[i], conv(quality));
      ev += chance * (sum / same.length);
    }
    return ev;
  }

  // Expected power over `uses` Destiny Fruit uses in one region, sequentially simulating
  // the expected state. Mirrors simulate_destiny_total in pull_advisor.py.
  function simulateDestinyTotal(members, uses, outcomes) {
    if (uses <= 1) return destinyOneUse(members, outcomes);
    const byQuality = {};
    for (const q of cfg.qualities) byQuality[q] = members.filter(r => r.q === q);
    const chances = Object.entries(cfg.destiny_chances || {});
    let total = 0;
    for (let t = 0; t < uses; t++) {
      for (const [quality, chance] of chances) {
        const same = byQuality[quality] || [];
        if (!same.length) continue;
        let sum = 0;
        for (let i = 0; i < same.length; i++) sum += outcomes.gain(same[i], conv(quality));
        total += chance * (sum / same.length);
      }
      for (const [quality, chance] of chances) {
        const same = byQuality[quality] || [];
        if (!same.length || !(chance > 0)) continue;
        const per = chance * conv(quality) / same.length;
        for (let i = 0; i < same.length; i++) outcomes.shards[same[i].i] += per;
      }
      outcomes.resetCache();
    }
    return total;
  }

  // Regions ranked by expected power of Destiny Fruit uses (best first).
  // A use in a relic's region can drop that whole relic with the chance for its rarity.
  // A whole relic is valued by applying FRAGMENTS[quality] to its current state
  // (crafting, upgrades and set bonuses unlocked sequentially). Relics without a region
  // cannot be targeted. With multiple uses each region is simulated sequentially with a
  // fresh outcome model from outcomeFactory (its `shards` are mutated).
  function destinyFruitOptions(outcomes, uses = 1, outcomeFactory = null) {
    const groups = new Map();
    for (const r of payload.relics) {
      if (!r.o || !r.region) continue;
      const key = `${r.pool}\u0000${r.region}`;
      if (!groups.has(key)) groups.set(key, { region: r.region, pool: r.pool, members: [] });
      groups.get(key).members.push(r);
    }
    const options = [];
    for (const entry of groups.values()) {
      let ev;
      if (uses <= 1) {
        ev = destinyOneUse(entry.members, outcomes);
      } else {
        if (!outcomeFactory) throw new Error('outcomeFactory is required for multiple Destiny Fruit uses');
        ev = simulateDestinyTotal(entry.members, uses, outcomeFactory());
      }
      options.push({
        region: entry.region, series_id: entry.pool, series: entry.members[0].series, ev, pulls: uses,
      });
    }
    options.sort((a, b) => b.ev - a.ev);
    const best = options.length ? options[0].ev : 0;
    for (const option of options) option.index = best ? 100 * option.ev / best : 0;
    return options;
  }

  // Best series for each pull rarity: { Rare: [option, ...best first], ... }
  // `pulls` sets planned counts per rarity and/or DestinyFruit (default 1).
  function recommend(owned, weights, shards, pulls) {
    shards = shards || {};
    const counts = normalizePulls(pulls);
    const ownedStars = relics.map(r => owned[r.id]);
    const baseShards = new Float64Array(relics.length);
    for (let i = 0; i < relics.length; i++) baseShards[i] = Number(shards[relics[i].id]) || 0;
    const { universal, pureUniversal } = valueModel(owned, weights, shards);
    const powerAt = powerLookup(weights);
    const outcomes = createOutcomeModel(ownedStars, weights, baseShards, pureUniversal, powerAt);
    const freshOutcomes = () => createOutcomeModel(ownedStars, weights, baseShards, pureUniversal, powerAt);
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
        const rarity = cfg.quality_names[q];
        const count = counts[rarity];
        const [ev, evNoPity] = count <= 1
          ? pullEvOutcomes(byQuality, q, outcomes)
          : simulatePullTotal(byQuality, q, count, freshOutcomes());
        const same = byQuality[q];
        byRarity[rarity].push({
          series_id: pool,
          series: group[0].series,
          quality: q,
          rarity,
          ev,
          ev_no_pity: evNoPity,
          pulls: count,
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
      destiny_fruit: destinyFruitOptions(outcomes, counts.DestinyFruit, freshOutcomes),
      universal_value: universal,
      pulls: counts,
      warnings: payload.warnings,
    };
  }

  return { recommend };
}

if (typeof module !== 'undefined') module.exports = { createAdvisor };
