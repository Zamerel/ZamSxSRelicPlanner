/* Relics page: the client's relic maths (BattleFormulaHandler.CalcTreasureProps) on the relic tables, at whatever level,
   season level, star and slot the controls pick. Data: assets/relics.json (web/build/relic_page.py). */
(function () {
  "use strict";
  var cfg; try { cfg = JSON.parse(document.getElementById("relicdata").textContent); } catch (e) { return; }
  var $ = function (id) { return document.getElementById(id); };
  var G = null;
  var QORD = { Gold: 0, Orange: 1, Purple: 2, Blue: 3 };
  var ELORD = { Light: 0, Dark: 1, Wind: 2, Water: 3, Fire: 4 };
  var S = { lv: 1, fam: 0, sl: 0, star: 0, slot: false, el: "", q: "", map: "", pool: "", kind: "", sort: "quality", find: "", tab: "relics",
            sel: "", sq: "", smap: "", spool: "", sfind: "" };
  try { var st = JSON.parse(localStorage.getItem("pw_relics") || "null"); if (st) Object.assign(S, st); } catch (e) {}
  var OPEN = {}, SETOPEN = {}, RELOPEN = {};   /* per card: levels table open, set panel open; per set card: relic detail open */
  function save() { try { localStorage.setItem("pw_relics", JSON.stringify(S)); } catch (e) {} }
  function esc(s) { return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }

  fetch(cfg.url + "?v=" + (cfg.v || "")).then(function (r) { return r.json(); }).then(function (d) { G = d; main(); })
    .catch(function () { $("rl_grid").innerHTML = '<p class="calcnote">The relic data could not be loaded.</p>'; });

  /* ---- maths ---- */
  function rowAt(tab, id, lv) {
    var rows = tab && tab[id]; if (!rows) return null;
    var r = rows[lv]; if (r) return r;
    var ks = Object.keys(rows).map(Number).sort(function (a, b) { return a - b; });
    if (!ks.length) return null;
    return rows[lv > ks[ks.length - 1] ? ks[ks.length - 1] : ks[0]];
  }
  function maxHits(rel, lv) {
    var t = rel.task; if (!t) return 1;
    if (!t.hits || !t.hits.length) return t.max;
    return t.hits[Math.min(lv, t.hits.length) - 1];
  }
  /* one prop of one relic: {v: value at the triggers given (all of them by default), per: value per trigger or null, hits: limit} */
  function calc(rel, p, o) {
    var row = rowAt(G.curves, rel.cv, o.lv); var v = row ? (row[p] || 0) : 0;
    if (o.sl > 0 && o.fam) { var b = rowAt(G.bless, o.fam, o.sl); if (b && b[p]) v = Math.floor(v * (1 + b[p] / 10000)); }
    var sc = rowAt(G.star, rel.sc, o.star); var f = sc && sc[p] !== undefined ? sc[p] : 10000;
    v = Math.floor(v * f / 10000);
    var per = null, hits = 1;
    if (rel.task && rel.ep.indexOf(p) >= 0) {
      hits = maxHits(rel, o.lv + o.sl);
      per = Math.floor(v / hits); if (per === 0) per = 1;
      v = per * (o.hits == null ? hits : Math.min(o.hits, hits));
    }
    if (o.slot) { v += Math.floor(v * G.slotRate); if (per != null) per += Math.floor(per * G.slotRate); }
    return { v: v, per: per, hits: hits };
  }
  function fmt(p, v) {
    var c = G.props[p] || {};
    if (c.pct) return (v / 100).toFixed(2).replace(/\.?0+$/, "") + "%";
    return Math.round(v).toLocaleString("en-US");
  }
  function pname(p) { var c = G.props[p]; return (c ? c.name : p).replace(/\s+$/, ""); }
  function propText(p, v) { return pname(p) + " " + (v < 0 ? "-" : "+") + fmt(p, Math.abs(v)); }
  function opts() { return { lv: S.lv, sl: S.fam ? S.sl : 0, fam: S.fam, star: S.star, slot: S.slot }; }

  /* ---- text ---- */
  function starsHtml(n) {
    var s = "";
    for (var i = 0; i < 5; i++) s += i < Math.min(n, 5) ? "★" : "☆";
    return '<span class="stars' + (n >= 6 ? " awk" : "") + '">' + s + (n >= 6 ? "<i>Awakened</i>" : "") + "</span>";
  }
  function poolText(rel) { var pl = rel.pool && G.pools[rel.pool]; return pl ? G.maps[pl.map] + " · " + pl.n : ""; }
  function regionText(rel) { return rel.reg ? (G.regions[rel.reg[0] + "_" + rel.reg[1]] || G.maps[rel.reg[0]] || "") : ""; }
  function sourceHtml(rel) {
    var parts = [];
    var pt = poolText(rel); if (pt) parts.push(esc(pt));
    var rt = regionText(rel); if (rt) parts.push("shards drop in " + esc(rt));
    if (rel.npc) parts.push(esc(G.words.npc.replace("{0}", rel.npc).replace("{1}", ((G.npcRate[rel.q] || 0) / 100) + "%")));
    if (!parts.length) parts.push("not in any pool or region");
    if (rel.hide) parts.push("hidden in the Gallery until obtained");
    return parts.join(" · ");
  }
  function effectHtml(rel, o) {
    var out = "";
    var lp = rel.lp[0]; if (!lp) return "";
    var r = calc(rel, lp, o);
    if (rel.task) {
      var t = rel.tpl.replace("{0}", '<b>' + rel.task.per + "</b>").replace("{1}", "<b>" + esc(propText(lp, r.per)) + "</b>").replace(/\{[23]\}/g, "");
      out += '<p class="reff">' + t + '</p><p class="rtot"><span class="hint">' + esc(G.words.hits) + " " + r.hits + "/" + r.hits + " at Lv " + (o.lv + o.sl) + "</span> &rarr; <b>" + esc(propText(lp, r.v)) + "</b></p>";
    } else {
      var t2 = rel.tpl.indexOf("{0}") >= 0 ? rel.tpl.replace("{0}", "<b>" + esc(propText(lp, r.v)) + "</b>") : "<b>" + esc(propText(lp, r.v)) + "</b>";
      out += '<p class="reff">' + t2 + "</p>";
    }
    return out;
  }
  function setName(id) { var s = SETS[id]; return s ? s.n : ""; }
  var SETS = {};

  function card(rel) {
    var o = opts(); var sp = rel.sp[0]; var e = sp ? calc(rel, sp, o) : null;
    var img = rel.img ? '<img src="assets/relics/' + rel.id + '.webp" alt="" loading="lazy" width="64" height="55">' : '<span class="noimg"></span>';
    var h = '<article class="relic ' + (G.qcls[rel.q] || "") + '" id="r' + rel.id + '" data-id="' + rel.id + '">' + img + '<div class="rbody">' +
      '<div class="rhead"><b class="rname">' + esc(rel.n) + '</b><span class="rq">' + esc(G.qualName[rel.q] || rel.q) + '</span><span class="rel el-' + rel.el + '">' + esc(G.elName[rel.el] || rel.el) + "</span></div>" +
      '<div class="rstars">' + starsHtml(S.star) + ' <span class="hint">Lv ' + (o.lv + o.sl) + "</span></div>" +
      (e ? '<div class="vals"><span>' + esc(pname(sp)) + " <b>" + fmt(sp, e.v) + "</b></span></div>" : "") +
      effectHtml(rel, o) +
      '<p class="rsrc hint">' + (rel.set ? '<button type="button" class="lnk setlink" data-id="' + rel.id + '">' + esc(setName(rel.set)) + "</button> · " : "") + sourceHtml(rel) +
      ' · <button type="button" class="lnk lvbtn" data-id="' + rel.id + '">' + (OPEN[rel.id] ? "hide levels" : "all levels") + "</button></p>" +
      "</div>" + (SETOPEN[rel.id] && rel.set ? setPanel(SETS[rel.set], rel.id) : "") + (OPEN[rel.id] ? levelTable(rel) : "") + "</article>";
    return h;
  }
  function levelTable(rel) {
    var sp = rel.sp[0], lp = rel.lp[0]; var rows = "";
    var o = opts();
    for (var lv = 1; lv <= G.maxLv; lv++) {
      var oo = { lv: lv, sl: o.sl, fam: o.fam, star: o.star, slot: o.slot };
      var e = sp ? calc(rel, sp, oo) : null, f = lp ? calc(rel, lp, oo) : null;
      rows += "<tr" + (lv === o.lv ? ' class="now"' : "") + '><td class=num>' + (lv + o.sl) + "</td><td class=num>" + (e ? fmt(sp, e.v) : "") + "</td><td class=num>" + (f ? fmt(lp, f.v) : "") +
        (rel.task && f ? '<br><span class="hint">' + fmt(lp, f.per) + " × " + f.hits + "</span>" : "") + "</td></tr>";
    }
    return '<div class="tablewrap lvtbl"><table class="xp small"><thead><tr><th class=num>Lv</th><th class=num>' + esc(pname(sp)) + "</th><th class=num>" + esc(pname(lp)) + "</th></tr></thead><tbody>" + rows + "</tbody></table>" +
      '<p class="hint">' + (rel.task ? "Total at the trigger limit; underneath, per trigger × limit. " : "") + 'At ' + S.star + (S.star >= 6 ? " stars (awakened)" : " star" + (S.star === 1 ? "" : "s")) + (o.sl ? ", season level " + o.sl : "") + (o.slot ? ", slotted" : "") + ". Levels past your promotion’s cap are season levels.</p></div>";
  }

  function relicRow(r, withDetail, me) {
    var img = r.img ? '<img src="assets/relics/' + r.id + '.webp" alt="" loading="lazy" width="40" height="34">' : '<span class="noimg small"></span>';
    var src = [poolText(r), r.reg ? "shards drop in " + regionText(r) : ""].filter(Boolean).join(" · ");
    return '<li data-id="' + r.id + '"' + (me ? ' class="me"' : "") + ">" + img + '<div><button type="button" class="lnk rellink" data-id="' + r.id + '"><b>' + esc(r.n) + "</b></button><br><span class=hint>" + esc(src || "not in any pool or region") + "</span>" +
      (withDetail ? relicDetail(r) : "") + "</div></li>";
  }
  function relicDetail(r) {
    var o = opts(); var sp = r.sp[0]; var e = sp ? calc(r, sp, o) : null;
    return '<div class="reldetail"><div class="rstars">' + starsHtml(S.star) + ' <span class="hint">Lv ' + (o.lv + o.sl) + "</span></div>" +
      (e ? '<div class="vals"><span>' + esc(pname(sp)) + " <b>" + fmt(sp, e.v) + "</b></span></div>" : "") + effectHtml(r, o) + "</div>";
  }
  function setBonuses(s) {
    return s.b.map(function (b) {
      var vals = (b[2] || []).map(function (p) { var row = G.suit[b[1]] || {}; return propText(p, row[p] || 0); }).join(", ");
      return '<div class="row"><dt>' + esc(G.condName[b[0]] || b[0]) + "</dt><dd>" + esc(vals) + "</dd></div>";
    }).join("");
  }
  function setPanel(s, selfId) {
    if (!s) return "";
    var rows = s.r.map(function (id) { var r = BYID[id]; return r ? relicRow(r, !!RELOPEN[selfId + ":" + id], id === selfId) : ""; }).join("");
    return '<div class="setpanel"><p class="hint">' + esc(G.words.set) + ": <b>" + esc(s.n) + "</b> · " + esc(G.qualName[s.q] || s.q) + " · " + esc(G.elName[s.el] || s.el) + '</p><ul class="setrel">' + rows + '</ul><dl class="sk-stats setbon">' + setBonuses(s) + "</dl></div>";
  }

  /* ---- relic list ---- */
  function mapOf(rel) { var pl = rel.pool && G.pools[rel.pool]; if (pl) return String(pl.map); if (rel.reg) return String(rel.reg[0]); return "other"; }
  /* The Series filter: a map's relic pools ("Aurora Pact", "Starfall Covenant"...) in the order the game opens them
     (the pool table's Order column; the pool id runs the same way and stands in when the data has no order). */
  function poolIds(map) {
    return Object.keys(G.pools).filter(function (k) { return !map || String(G.pools[k].map) === map; }).sort(function (a, b) {
      var x = G.pools[a], y = G.pools[b]; return x.map - y.map || (x.o || 1e9) - (y.o || 1e9) || a - b;
    });
  }
  function poolFits(id, map) { var p = id ? G.pools[id] : null; return !!p && (!map || String(p.map) === map); }
  /* One map chosen: that map's series. No map chosen: every series, grouped under its map. The first option ("All")
     and the map names come from the page itself, so they are in the page's language. */
  function fillPools(selId, mapSelId, map, cur) {
    var sel = $(selId); if (!sel) return;
    while (sel.children.length > 1) sel.removeChild(sel.lastElementChild);
    var names = {}, ms = $(mapSelId), i;
    if (ms) for (i = 0; i < ms.options.length; i++) names[ms.options[i].value] = ms.options[i].textContent;
    var ids = poolIds(map), host = sel, last = null;
    ids.forEach(function (k) {
      var p = G.pools[k];
      if (!map && p.map !== last) { host = document.createElement("optgroup"); host.label = names[p.map] || G.maps[p.map] || ""; sel.appendChild(host); last = p.map; }
      var o = document.createElement("option"); o.value = k; o.textContent = p.n; host.appendChild(o);
    });
    sel.disabled = !ids.length;
    sel.value = poolFits(cur, map) ? cur : "";
  }
  function hay(rel) {
    return (rel.n + " " + setName(rel.set) + " " + poolText(rel) + " " + regionText(rel) + " " + (rel.npc || "") + " " + rel.sp.concat(rel.lp).map(pname).join(" ") + " " + (G.qualName[rel.q] || "") + " " + (G.elName[rel.el] || "")).toLowerCase();
  }
  function filtered() {
    var f = S.find.trim().toLowerCase();
    return G.relics.filter(function (r) {
      if (S.el && r.el !== S.el) return false;
      if (S.q && r.q !== S.q) return false;
      if (S.map && mapOf(r) !== S.map) return false;
      if (S.pool && String(r.pool) !== S.pool) return false;
      if (S.kind === "task" && !r.task) return false;
      if (S.kind === "plain" && r.task) return false;
      if (S.kind === "npc" && !r.npc) return false;
      if (S.kind === "region" && !r.reg) return false;
      if (f && hay(r).indexOf(f) < 0) return false;
      return true;
    });
  }
  function sortList(list) {
    var o = opts();
    var key = {
      quality: function (r) { return [QORD[r.q] || 9, ELORD[r.el] || 9, r.id]; },
      element: function (r) { return [ELORD[r.el] || 9, QORD[r.q] || 9, r.id]; },
      name: function (r) { return [r.n.toLowerCase(), r.id]; },
      set: function (r) { return [r.set ? setName(r.set).toLowerCase() : "￿", r.id]; },
      effect: function (r) { return [pname(r.lp[0] || ""), -(r.lp[0] ? calc(r, r.lp[0], o).v : 0), r.id]; }
    }[S.sort] || function (r) { return [r.id]; };
    return list.map(function (r) { return { k: key(r), r: r }; }).sort(function (a, b) {
      for (var i = 0; i < a.k.length; i++) { if (a.k[i] < b.k[i]) return -1; if (a.k[i] > b.k[i]) return 1; } return 0;
    }).map(function (x) { return x.r; });
  }
  function drawRelics() {
    var list = sortList(filtered());
    $("rl_count").textContent = list.length + " of " + G.relics.length + " relics";
    $("rl_grid").innerHTML = list.map(card).join("");
  }
  function redrawCard(id) {
    var el = document.querySelector('.relic[data-id="' + id + '"]'); if (!el) return;
    var rel = BYID[id]; var tmp = document.createElement("div"); tmp.innerHTML = card(rel); el.replaceWith(tmp.firstChild);
  }
  var BYID = {};

  /* ---- sets ---- */
  function setCard(s) {
    var li = s.r.map(function (id) { var r = BYID[id]; return r ? relicRow(r, !!RELOPEN[s.id + ":" + id], false) : ""; }).join("");
    return '<article class="setcard ' + (G.qcls[s.q] || "") + '" id="set-' + s.id + '" data-id="' + s.id + '"><h3><span class="rname">' + esc(s.n) + '</span><span class="rq">' + esc(G.qualName[s.q] || s.q) + '</span><span class="rel el-' + s.el + '">' + esc(G.elName[s.el] || s.el) + "</span></h3>" +
      '<p class="hint">Click a relic for its stats at the level and stars set on the Relics tab.</p><ul class="setrel">' + li + "</ul>" + '<dl class="sk-stats setbon">' + setBonuses(s) + "</dl></article>";
  }
  function redrawSet(id) {
    var el = document.querySelector('.setcard[data-id="' + id + '"]'); if (!el) return;
    var tmp = document.createElement("div"); tmp.innerHTML = setCard(SETS[id]); el.replaceWith(tmp.firstChild);
  }
  function drawSets() {
    var f = S.sfind.trim().toLowerCase();
    var list = G.sets.filter(function (s) {
      if (S.sel && s.el !== S.sel) return false;
      if (S.sq && s.q !== S.sq) return false;
      if (S.smap && !s.r.some(function (id) { var r = BYID[id]; return r && mapOf(r) === S.smap; })) return false;
      if (S.spool && !s.r.some(function (id) { var r = BYID[id]; return r && String(r.pool) === S.spool; })) return false;
      if (f && (s.n + " " + s.r.map(function (id) { var r = BYID[id]; return r ? r.n : ""; }).join(" ")).toLowerCase().indexOf(f) < 0) return false;
      return true;
    }).sort(function (a, b) { return (QORD[a.q] || 9) - (QORD[b.q] || 9) || (ELORD[a.el] || 9) - (ELORD[b.el] || 9) || a.id - b.id; });
    $("st_count").textContent = list.length + " of " + G.sets.length + " sets";
    $("st_grid").innerHTML = list.map(setCard).join("");
  }

  /* ---- tabs and controls ---- */
  function showTab(t) {
    S.tab = t;
    ["relics", "sets", "costs"].forEach(function (k) { $("tab-" + k).hidden = k !== t; });
    $("rl_tabs").querySelectorAll("button").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-tab") === t)); });
    save();
  }
  function famMax() { var f = G.fams.filter(function (x) { return x.cls === S.fam; })[0]; return f ? f.max : 0; }
  function syncControls() {
    $("rl_lv").value = S.lv; $("rl_fam").value = String(S.fam || 0); $("rl_sl").value = S.fam ? S.sl : 0; $("rl_sl").max = famMax() || 18; $("rl_sl").disabled = !S.fam;
    $("rl_slot").checked = !!S.slot; $("rl_el").value = S.el; $("rl_q").value = S.q; $("rl_map").value = S.map; $("rl_kind").value = S.kind; $("rl_sort").value = S.sort; $("rl_find").value = S.find;
    $("st_el").value = S.sel; $("st_q").value = S.sq; $("st_map").value = S.smap; $("st_find").value = S.sfind;
    $("rl_stars").querySelectorAll("button").forEach(function (b) { b.setAttribute("aria-pressed", String(Number(b.getAttribute("data-star")) === S.star)); });
  }
  function main() {
    G.relics.forEach(function (r) { BYID[r.id] = r; });
    G.sets.forEach(function (s) { SETS[s.id] = s; });
    S.lv = Math.max(1, Math.min(G.maxLv, Number(S.lv) || 1)); S.star = Math.max(0, Math.min(6, Number(S.star) || 0)); S.fam = Number(S.fam) || 0; S.sl = Math.max(0, Number(S.sl) || 0);
    S.map = String(S.map || ""); S.smap = String(S.smap || "");
    S.pool = poolFits(String(S.pool || ""), S.map) ? String(S.pool) : ""; S.spool = poolFits(String(S.spool || ""), S.smap) ? String(S.spool) : "";
    syncControls();
    fillPools("rl_pool", "rl_map", S.map, S.pool); fillPools("st_pool", "st_map", S.smap, S.spool);
    var bind = function (id, ev, fn) { var el = $(id); if (el) el.addEventListener(ev, fn); };
    bind("rl_lv", "input", function () { var n = parseInt(this.value, 10); if (!n || n < 1) return; S.lv = Math.min(G.maxLv, n); save(); drawRelics(); });
    bind("rl_fam", "change", function () { S.fam = Number(this.value) || 0; if (S.sl > famMax()) S.sl = famMax(); syncControls(); save(); drawRelics(); });
    bind("rl_sl", "input", function () { var n = parseInt(this.value, 10); if (isNaN(n) || n < 0) return; S.sl = Math.min(famMax(), n); save(); drawRelics(); });
    bind("rl_slot", "change", function () { S.slot = this.checked; save(); drawRelics(); });
    $("rl_stars").querySelectorAll("button").forEach(function (b) { b.addEventListener("click", function () { S.star = Number(b.getAttribute("data-star")); syncControls(); save(); drawRelics(); }); });
    [["rl_el", "el"], ["rl_q", "q"], ["rl_pool", "pool"], ["rl_kind", "kind"], ["rl_sort", "sort"]].forEach(function (x) { bind(x[0], "change", function () { S[x[1]] = this.value; save(); drawRelics(); }); });
    /* a new map keeps the chosen series only when that series is on it, and the list offers that map's series */
    bind("rl_map", "change", function () { S.map = this.value; if (!poolFits(S.pool, S.map)) S.pool = ""; fillPools("rl_pool", "rl_map", S.map, S.pool); save(); drawRelics(); });
    bind("rl_find", "input", function () { S.find = this.value; save(); drawRelics(); });
    [["st_el", "sel"], ["st_q", "sq"], ["st_pool", "spool"]].forEach(function (x) { bind(x[0], "change", function () { S[x[1]] = this.value; save(); drawSets(); }); });
    bind("st_map", "change", function () { S.smap = this.value; if (!poolFits(S.spool, S.smap)) S.spool = ""; fillPools("st_pool", "st_map", S.smap, S.spool); save(); drawSets(); });
    bind("st_find", "input", function () { S.sfind = this.value; save(); drawSets(); });
    $("rl_tabs").querySelectorAll("button").forEach(function (b) { b.addEventListener("click", function () { showTab(b.getAttribute("data-tab")); }); });
    $("rl_grid").addEventListener("click", function (ev) {
      var b = ev.target.closest(".lvbtn"); if (b) { var id = Number(b.getAttribute("data-id")); OPEN[id] = !OPEN[id]; redrawCard(id); return; }
      var a = ev.target.closest(".setlink"); if (a) { var id2 = Number(a.getAttribute("data-id")); SETOPEN[id2] = !SETOPEN[id2]; redrawCard(id2); return; }
      var c = ev.target.closest(".rellink"); if (c) {           /* a relic named inside a card's set panel: its stats open under that row */
        var card = ev.target.closest(".relic"); if (!card) return;
        var host = Number(card.getAttribute("data-id")), rid = Number(c.getAttribute("data-id")); var k = host + ":" + rid;
        RELOPEN[k] = !RELOPEN[k]; redrawCard(host);
      }
    });
    $("st_grid").addEventListener("click", function (ev) {
      var a = ev.target.closest(".rellink"); if (!a) return;
      var card = ev.target.closest(".setcard"); if (!card) return;
      var sid = Number(card.getAttribute("data-id")), id = Number(a.getAttribute("data-id")); var k = sid + ":" + id;
      RELOPEN[k] = !RELOPEN[k]; redrawSet(sid);
    });
    showTab(S.tab === "sets" || S.tab === "costs" ? S.tab : "relics");
    drawRelics(); drawSets();
    var h = location.hash; if (/^#set-\d+$/.test(h)) { showTab("sets"); var t = $(h.slice(1)); if (t) t.scrollIntoView(); }
    else if (/^#r\d+$/.test(h)) { showTab("relics"); var t2 = $(h.slice(1)); if (t2) t2.scrollIntoView(); }
  }
})();

