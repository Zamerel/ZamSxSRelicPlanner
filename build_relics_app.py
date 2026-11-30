"""Builds the local HTML app and its static GitHub Pages copy.

Run after scraper_relics.py:
    python build_relics_app.py [--max-pool N]

Writes outputs/relics-app.html (local icon cache + local server API) and
docs/index.html (static: remote icons, browser-only guest collection). Set
PUBLIC_API_ORIGIN to the deployed Cloud Run API URL to enable Discord login,
server-side sync, and exact Python screenshot recognition on GitHub Pages.
The local page always uses a relative API origin. All series are included by default;
--max-pool N limits the build to a given series pool, and --all-pools is kept
as an alias for the default.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path


INPUT = Path("outputs/relics.json")
OUTPUT = Path("outputs/relics-app.html")
PAGES_OUTPUT = Path("docs/index.html")
ICON_CACHE = Path("outputs/relic-icon-cache")
DEFAULT_MAX_POOL = None  # every series is unlocked in the app by default

# Game unlock order: one entry per pullable series (map + series name from the
# screenshots). Sorted by pool_id, which is the order the game unlocks them.
SERIES_UNLOCK_ORDER = [
    (11, "Verdantglade", "Sylvan Relics"),
    (21, "Cinder Ridge", "Machina Trove"),
    (31, "Aqualis", "Ukiyo Tales"),
    (41, "Loong Haven", "Celestial Crafts"),
    (42, "Loong Haven", "Ethereal Oracle"),
    (51, "Aethyris", "Aurora Pact"),
    (52, "Aethyris", "Starfall Covenant"),
    (53, "Aethyris", "Gloomlit Tenet"),
    (61, "Harpadia", "Jocular Feast"),
    (62, "Harpadia", "Absurd Comedy"),
    (63, "Harpadia", "Wondrous Musing"),
    (71, "Ignis", "Frostfire Waltz"),
    (72, "Ignis", "Frostfire Rhapsody"),
    (73, "Ignis", "Equilibrium Axiom"),
    (81, "Aeperis", "Prismatic Radiance"),
    (82, "Aeperis", "Everlasting Covenant"),
    (83, "Aeperis", "Hallowed Verses"),
]

# Label prefix for each series: S1 covers the three one-series maps, then each
# later map is one stage. Individual series still get their own selector option.
STAGE_RANGES = (
    (11, 31, "S1"),
    (41, 42, "S2"),
    (51, 53, "S3"),
    (61, 63, "S4"),
    (71, 73, "S5"),
    (81, 83, "S6"),
)


def stage_label(pool_id: int) -> str:
    """Unlock stage label (S1-S6) for a series pool."""
    for low, high, label in STAGE_RANGES:
        if low <= pool_id <= high:
            return label
    return f"S{pool_id}"


HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Relics — Purrwikimania</title>
  <style>
    :root { color-scheme: light dark; font-family: system-ui, sans-serif; }
    [hidden] { display: none !important; }
    body { max-width: 1160px; margin: 0 auto; padding: 24px; background: Canvas; color: CanvasText; }
    h1 { margin: 0 0 8px; } p { color: color-mix(in srgb, CanvasText 70%, Canvas); }
    .filters { display: flex; flex-wrap: wrap; gap: 12px; margin: 24px 0 12px; }
    label { display: grid; gap: 5px; font-weight: 600; }
    input, select { min-width: 230px; padding: 9px; font: inherit; color: inherit; background: Canvas; border: 1px solid color-mix(in srgb, CanvasText 35%, Canvas); border-radius: 6px; }
    .filter-mode { display: flex; gap: 8px; margin: 20px 0 10px; }
    .filter-mode button { padding: 8px 14px; border: 1px solid #555; border-radius: 20px; color: #ddd; background: #282828; font: inherit; cursor: pointer; }
    .filter-mode button[aria-pressed="true"] { color: #222; background: #d5d85f; border-color: #d5d85f; }
    .series-strip { display: flex; overflow-x: auto; margin: 0 0 12px; border-radius: 30px; background: #202020; scrollbar-width: thin; }
    .series-button { flex: 0 0 170px; min-height: 78px; padding: 10px 16px; border: 0; border-radius: 28px; color: #f1f1f1; background: transparent; font: inherit; text-align: center; cursor: pointer; }
    .series-button:hover, .series-button[aria-pressed="true"] { background: #d5d85f; color: #1e211d; }
    .series-map { display: block; font-weight: 700; font-size: 1.05rem; white-space: nowrap; }
    .series-name { display: block; margin-top: 4px; color: #a6a6a6; font-size: .82rem; white-space: nowrap; }
    .series-button[aria-pressed="true"] .series-name { color: #5e6040; }
    .series-button[data-locked="true"] { opacity: .4; cursor: not-allowed; }
    .series-button[data-locked="true"]:hover { background: transparent; color: #f1f1f1; }
    .series-button[data-locked="true"] .series-name { color: #a6a6a6; }
    .unlock-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin: 0 0 10px; }
    .unlock-bar label { display: inline-flex; align-items: center; gap: 8px; font-weight: 600; }
    .unlock-select { min-width: 260px; padding: 8px 10px; border: 1px solid #555; border-radius: 18px; color: #eee; background: #252525; font: inherit; }
    .unlock-note { margin: 0; font-size: .85rem; opacity: .8; }
    .collection-tabs { display: flex; flex-wrap: wrap; gap: 8px; margin: 16px 0 10px; }
    .collection-tabs button, .card-action, .star-control { border: 0; border-radius: 18px; padding: 8px 13px; font: inherit; cursor: pointer; }
    .collection-tabs button { background: #252525; color: #eee; }
    .collection-tabs button[aria-pressed="true"] { color: #20211a; background: #d5d85f; }
    .import-label, .clipboard-button { display: inline-flex; align-items: center; padding: 8px 13px; border: 0; border-radius: 18px; color: #eee; background: #252525; font: inherit; cursor: pointer; }
    .import-label:has(input:disabled), .clipboard-button:disabled { opacity: .45; cursor: not-allowed; }
    .import-label input { display: none; }
    .element-select-label { display: inline-flex; align-items: center; gap: 6px; color: color-mix(in srgb, CanvasText 72%, Canvas); font-size: .85rem; }
    .element-select { padding: 8px 10px; border: 0; border-radius: 18px; color: #eee; background: #252525; font: inherit; cursor: pointer; }
    .account-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 10px 0 4px; font-size: .85rem; }
    .account-bar button { border: 0; border-radius: 18px; padding: 8px 13px; color: #eee; background: #252525; font: inherit; cursor: pointer; }
    .account-bar button:hover { background: #343434; }
    #account-status { opacity: .85; }
    .advisor { margin: 0 0 14px; }
    .advisor summary { cursor: pointer; font-weight: 700; padding: 6px 0; }
    .advisor-note { margin: 4px 0 0; font-size: .85rem; opacity: .8; }
    .advisor-scroll { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 14px; margin-top: 10px; }
    .advisor-col h3 { margin: 0 0 6px; font-size: .95rem; }
    .advisor-col ol { margin: 0; padding: 0; list-style: none; font-size: .85rem; }
    .advisor-col button { display: flex; width: 100%; align-items: baseline; justify-content: space-between; gap: 10px; padding: 5px 10px; border: 0; border-bottom: 1px solid color-mix(in srgb, CanvasText 18%, Canvas); background: transparent; color: inherit; font: inherit; text-align: left; cursor: pointer; }
    .advisor-col button:hover { background: color-mix(in srgb, CanvasText 10%, Canvas); }
    .advisor-col li.best button { background: #d5d85f; color: #1d211b; font-weight: 700; border-radius: 6px; }
    .advisor-col small { opacity: .7; font-weight: 400; white-space: nowrap; }
    #count { margin: 12px 0 18px; font-weight: 600; }
    #list { display: grid; gap: 22px; }
    .quality-section { --quality: #5b9fdf; }
    .quality-section.q-Gold { --quality: #d8ad24; } .quality-section.q-Orange { --quality: #d87b31; } .quality-section.q-Purple { --quality: #9a61d7; } .quality-section.q-Blue { --quality: #5797d5; }
    .quality-heading { display: flex; align-items: center; gap: 8px; margin: 0 0 10px; padding-left: 10px; border-left: 4px solid var(--quality); font-size: 1.05rem; }
    .quality-heading span { color: color-mix(in srgb, CanvasText 65%, Canvas); font-weight: 500; font-size: .9rem; }
    .quality-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    @media (max-width: 960px) { .quality-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    @media (max-width: 540px) { .quality-grid { grid-template-columns: 1fr; } }
    article { --quality: #5b9fdf; overflow: hidden; border: 2px solid #1a1d22; border-radius: 11px; padding: 0; min-height: 175px; color: #f8f8f6; background: linear-gradient(135deg, color-mix(in srgb, var(--quality) 32%, #15191e), #15191e 58%); box-shadow: 0 3px 0 #08090b, inset 0 0 0 1px color-mix(in srgb, white 22%, transparent); }
    article.q-Gold { --quality: #d8ad24; } article.q-Orange { --quality: #d87b31; } article.q-Purple { --quality: #9a61d7; } article.q-Blue { --quality: #5797d5; }
    .card-banner { position: relative; overflow: hidden; padding: 8px 11px; min-height: 34px; background: linear-gradient(120deg, color-mix(in srgb, var(--quality) 74%, white), var(--quality)); border-bottom: 3px solid color-mix(in srgb, var(--quality) 84%, white); }
    .card-banner::after { content: '✦  ·  ✧  ·  ✦'; position: absolute; right: 7px; top: 4px; color: rgba(255,255,255,.6); font-size: 14px; transform: rotate(-7deg); }
    h2 { position: relative; z-index: 1; font-size: .92rem; margin: 0; max-width: 82%; color: #fff; text-shadow: 0 2px 2px rgba(0,0,0,.55); }
    .card-content { position: relative; min-height: 124px; padding: 9px 11px 34px; background: linear-gradient(135deg, rgba(255,255,255,.05), transparent 45%); }
    .kind { margin: 0 0 6px; font-size: .78rem; font-weight: 700; color: #d8dce3; }
    .relic-image { position: absolute; width: 76px; height: 76px; object-fit: contain; right: 8px; top: 4px; filter: drop-shadow(0 4px 3px rgba(0,0,0,.6)); }
    dl { width: calc(100% - 78px); margin: 0; display: grid; gap: 3px; font-size: .71rem; color: #e6e7e9; }
    dt { font-weight: 700; display: inline; color: #abb3bd; } dd { margin: 0; display: inline; } .row { display: grid; grid-template-columns: 42px 1fr; gap: 4px; }
    .stars { position: absolute; left: 11px; bottom: 8px; letter-spacing: 1px; color: var(--quality); font-size: 1.08rem; text-shadow: 0 2px 2px rgba(0,0,0,.8); }
    .stats { position: relative; z-index: 1; margin-top: 3px; font-size: .69rem; color: #fff; text-shadow: 0 1px 2px rgba(0,0,0,.65); }
    .card-actions { position: absolute; right: 9px; bottom: 7px; display: flex; gap: 4px; align-items: center; z-index: 2; }
    .card-action { padding: 4px 9px; border-radius: 14px; color: #fff; background: rgba(0,0,0,.62); font-size: .71rem; }
    .card-action.add { background: #d5d85f; color: #1d211b; font-weight: 700; }
    .star-control { padding: 2px 7px; border-radius: 14px; color: #fff; background: rgba(0,0,0,.66); font-size: .86rem; }
    .star-number { min-width: 14px; text-align: center; font-size: .78rem; font-weight: 700; }
    .element-strip { display: flex; gap: 4px; overflow-x: auto; margin: 0 0 12px; padding: 5px; border-radius: 44px; background: transparent; }
    .element-button { flex: 0 0 92px; height: 74px; padding: 6px; border: 0; border-radius: 36px; background: transparent; cursor: pointer; }
    .element-button[aria-pressed="true"] { background: #1c1c1d; }
    .element-button img { display: block; width: 62px; height: 62px; margin: 0 auto; object-fit: contain; }
    .import-dialog { width: min(760px, 94vw); max-height: 85vh; border: 1px solid #444; border-radius: 14px; padding: 0; background: #181b20; color: #f3f4f6; box-shadow: 0 20px 50px rgba(0,0,0,.6); }
    .import-dialog::backdrop { background: rgba(0,0,0,.65); }
    .import-dialog form { display: grid; grid-template-rows: auto 1fr auto; max-height: 85vh; }
    .dialog-header { padding: 16px 20px 12px; border-bottom: 1px solid #2b3038; }
    .dialog-header h2 { max-width: none; font-size: 1.1rem; margin: 0 0 4px; }
    .dialog-header p { margin: 0; font-size: .88rem; color: #aeb6c2; }
    .dialog-list { overflow-y: auto; padding: 12px 20px; display: grid; gap: 10px; }
    .preview-row { --quality: #5b9fdf; display: grid; grid-template-columns: auto 48px 1fr auto; gap: 12px; align-items: center; padding: 10px 12px; border: 1px solid #2d333d; border-left: 4px solid var(--quality); border-radius: 10px; background: #20242b; }
    .preview-row.q-Gold { --quality: #d8ad24; } .preview-row.q-Orange { --quality: #d87b31; } .preview-row.q-Purple { --quality: #9a61d7; } .preview-row.q-Blue { --quality: #5797d5; }
    .preview-row img { width: 48px; height: 48px; object-fit: contain; }
    .preview-info { display: grid; gap: 4px; min-width: 0; }
    .preview-meta { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: .78rem; color: #b5bcc8; }
    .preview-badge { padding: 2px 7px; border-radius: 999px; font-weight: 700; font-size: .73rem; background: #2f3642; color: #e5e7eb; }
    .preview-badge.new { background: #364f25; color: #d5f59e; }
    .preview-badge.update { background: #4d3b18; color: #ffd978; }
    .preview-select, .preview-stars { min-width: 0; padding: 5px 8px; font-size: .84rem; background: #14171c; color: #f3f4f6; border: 1px solid #3c4350; border-radius: 6px; }
    .dialog-footer { display: flex; justify-content: flex-end; gap: 10px; padding: 12px 20px 16px; border-top: 1px solid #2b3038; }
    .dialog-button { border: 0; border-radius: 18px; padding: 8px 16px; font: inherit; font-weight: 600; cursor: pointer; }
    .dialog-button.cancel { background: #2b3038; color: #e5e7eb; }
    .dialog-button.confirm { background: #d5d85f; color: #1d211b; }
    .import-slot-map { display: grid; gap: 6px; margin: 0 20px 12px; }
    .slot-map-row { display: flex; gap: 6px; flex-wrap: wrap; }
    .slot-cell { width: 34px; height: 34px; border-radius: 8px; display: grid; place-items: center; font-size: .72rem; font-weight: 700; color: #e5e7eb; background: #2b3038; border: 1px solid #3c4350; }
    .slot-cell.recognized { background: #364f25; border-color: #7cb342; color: #d5f59e; }
    .slot-cell.empty { background: #1f2329; border-color: #3c4350; color: #6b7280; }
    .slot-cell.unmatched { background: #4d3b18; border-color: #d4a017; color: #ffd978; }
    .slot-cell.unreliable { background: #4a1f1f; border-color: #e53935; color: #ffcdd2; }
    .preview-warning { padding: 2px 7px; border-radius: 999px; font-weight: 700; font-size: .73rem; background: #5a1f1f; color: #ffcdd2; }
    .confirm-check { display: inline-flex; align-items: center; gap: 6px; color: #ffcdd2; font-size: .85rem; margin-right: auto; }
    .screenshot-queue { display: grid; gap: 14px; margin: 14px 0 18px; }
    .screenshot-item { border: 1px solid #2d333d; border-radius: 12px; background: #181b20; color: #f3f4f6; overflow: hidden; }
    .screenshot-item-header { display: grid; grid-template-columns: 88px 1fr; gap: 14px; align-items: center; padding: 12px 16px; }
    .screenshot-thumb { width: 88px; height: 88px; object-fit: contain; border-radius: 8px; background: #101216; border: 1px solid #2b3038; }
    .screenshot-item-body { display: grid; gap: 8px; min-width: 0; }
    .screenshot-item-title { font-weight: 700; font-size: .96rem; color: #f3f4f6; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .screenshot-item-controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .screenshot-item-controls .element-select-label { color: #aeb6c2; }
    .screenshot-run-button, .screenshot-remove-button { border: 0; border-radius: 18px; padding: 7px 14px; font: inherit; font-size: .86rem; font-weight: 600; cursor: pointer; }
    .screenshot-run-button { background: #d5d85f; color: #1d211b; }
    .screenshot-run-button:disabled { opacity: .6; cursor: wait; }
    .screenshot-remove-button { background: #2b3038; color: #e5e7eb; }
    .screenshot-item-status { margin: 0; font-size: .84rem; color: #aeb6c2; }
    .screenshot-review { border-top: 1px solid #2b3038; background: #14171c; }
    .screenshot-review-header { padding: 12px 16px 8px; }
    .screenshot-review-header h3 { margin: 0 0 4px; font-size: 1rem; color: #f3f4f6; }
    .screenshot-review-header p { margin: 0; font-size: .85rem; color: #aeb6c2; }
    .screenshot-review .import-slot-map { margin: 0 16px 10px; }
    .screenshot-review-list { max-height: 420px; overflow-y: auto; padding: 8px 16px 12px; display: grid; gap: 10px; }
    .screenshot-review-footer { display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 10px; padding: 12px 16px; border-top: 1px solid #2b3038; }
    @media (max-width: 600px) { .preview-row { grid-template-columns: auto 40px 1fr; } .preview-stars { grid-column: 2 / 4; justify-self: start; } .screenshot-item-header { grid-template-columns: 1fr; } .screenshot-thumb { width: 100%; height: 140px; } }
  </style>
</head>
<body>
  <h1>Relics</h1>
  <p>Source: <a href="https://www.purrwikimania.com/relics" target="_blank" rel="noopener">Purrwikimania</a>. Select a series to view its relics.</p>
  <div id="account-bar" class="account-bar" hidden>
    <span id="account-status"></span>
    <button id="login-button" type="button">Sign in with Discord</button>
    <button id="logout-button" type="button" hidden>Sign out</button>
  </div>
  <div class="filter-mode" role="group" aria-label="Filter mode">
    <button id="series-mode" type="button" aria-pressed="true">Series</button>
    <button id="element-mode" type="button" aria-pressed="false">Element</button>
  </div>
  <div class="unlock-bar">
    <label>Unlocked through
      <select id="unlock-through" class="unlock-select" aria-label="Last unlocked series"></select>
    </label>
    <p id="unlock-note" class="unlock-note" aria-live="polite"></p>
  </div>
  <nav id="series" class="series-strip" aria-label="Select relic series"></nav>
  <nav id="elements" class="element-strip" aria-label="Select element" hidden>
    <button class="element-button" type="button" data-element="Light" aria-label="Light" aria-pressed="true"><img alt=""></button>
    <button class="element-button" type="button" data-element="Dark" aria-label="Dark" aria-pressed="false"><img alt=""></button>
    <button class="element-button" type="button" data-element="Wind" aria-label="Wind" aria-pressed="false"><img alt=""></button>
    <button class="element-button" type="button" data-element="Water" aria-label="Water" aria-pressed="false"><img alt=""></button>
    <button class="element-button" type="button" data-element="Fire" aria-label="Fire" aria-pressed="false"><img alt=""></button>
  </nav>
  <div class="filters">
    <label>Search
      <input id="search" type="search" placeholder="Relic or set name">
    </label>
  </div>
  <div class="collection-tabs" role="group" aria-label="Relic collection">
    <button id="owned-tab" type="button" aria-pressed="false">Owned (0)</button>
    <button id="unowned-tab" type="button" aria-pressed="true">Unowned</button>
    <label class="element-select-label">Screenshot element
      <select id="screenshot-element" class="element-select" aria-label="Element of the screenshot">
        <option value="Light">Light</option>
        <option value="Dark">Dark</option>
        <option value="Wind">Wind</option>
        <option value="Water">Water</option>
        <option value="Fire">Fire</option>
      </select>
    </label>
    <button id="clipboard-button" class="clipboard-button" type="button">Paste screenshot</button>
    <label class="import-label">Load recognized relics<input id="import-file" type="file" accept="application/json"></label>
    <label class="import-label">Choose screenshot<input id="screenshot-file" type="file" accept="image/*" multiple></label>
  </div>
  <p id="import-status" aria-live="polite"></p>
  <details id="advisor" class="advisor">
    <summary>Pull advisor</summary>
    <p id="advisor-note" class="advisor-note"></p>
    <div id="advisor-table" class="advisor-scroll"></div>
  </details>
  <section id="screenshot-queue" class="screenshot-queue" aria-label="Queued screenshots" hidden></section>
  <div id="count" aria-live="polite"></div>
  <main id="list" aria-live="polite"></main>
  <dialog id="import-dialog" class="import-dialog" aria-labelledby="import-dialog-title">
    <form method="dialog" id="import-dialog-form">
      <div class="dialog-header">
        <h2 id="import-dialog-title">Proposed collection changes</h2>
        <p id="import-dialog-summary"></p>
      </div>
      <div id="import-slot-map" class="import-slot-map"></div>
      <div id="import-dialog-list" class="dialog-list"></div>
      <div class="dialog-footer">
        <label class="confirm-check" id="import-confirm-check-wrap" hidden><input type="checkbox" id="import-confirm-check"> I confirm star counts are correct</label>
        <button id="import-cancel" class="dialog-button cancel" type="button">Cancel</button>
        <button id="import-confirm" class="dialog-button confirm" type="submit">Apply changes</button>
      </div>
    </form>
  </dialog>
  <script id="relic-data" type="application/json">__DATA__</script>
  <script id="advisor-data" type="application/json">__ADVISOR_DATA__</script>
  <script>
__SCREENSHOT_RECOGNIZER_JS__
__ADVISOR_JS__
    const elementIcons = __ELEMENT_ICONS__;
    // All series are embedded; the unlock selector below blocks later ones.
    const relics = JSON.parse(document.getElementById('relic-data').textContent);
    const unlockOrder = __UNLOCK_ORDER__;
    const series = document.getElementById('series');
    const unlockThrough = document.getElementById('unlock-through');
    const unlockNote = document.getElementById('unlock-note');
    const elements = document.getElementById('elements');
    const seriesMode = document.getElementById('series-mode');
    const elementMode = document.getElementById('element-mode');
    const search = document.getElementById('search');
    const list = document.getElementById('list');
    const count = document.getElementById('count');
    const ownedTab = document.getElementById('owned-tab');
    const unownedTab = document.getElementById('unowned-tab');
    const importFile = document.getElementById('import-file');
    const screenshotFile = document.getElementById('screenshot-file');
    const screenshotElement = document.getElementById('screenshot-element');
    const clipboardButton = document.getElementById('clipboard-button');
    const importStatus = document.getElementById('import-status');
    const accountBar = document.getElementById('account-bar');
    const accountStatus = document.getElementById('account-status');
    const loginButton = document.getElementById('login-button');
    const logoutButton = document.getElementById('logout-button');
    const apiOrigin = __API_ORIGIN__;
    const apiUrl = path => `${apiOrigin}${path}`;
    // Cross-site cookies are often blocked, so OAuth also returns the session
    // token in the URL fragment. Keep it for this tab only and send it as a
    // Bearer header alongside the cookie.
    const sessionKey = 'purrwikimania-session-v1';
    const getSessionToken = () => { try { return sessionStorage.getItem(sessionKey); } catch { return null; } };
    const setSessionToken = value => { try { sessionStorage.setItem(sessionKey, value); } catch {} };
    const clearSessionToken = () => { try { sessionStorage.removeItem(sessionKey); } catch {} };
    const authHeaders = headers => {
      const token = getSessionToken();
      return token ? { ...headers, Authorization: `Bearer ${token}` } : headers;
    };
    const hashToken = location.hash.match(/(?:^#|&)relic-session=([^&]+)/);
    if (hashToken) {
      setSessionToken(decodeURIComponent(hashToken[1]));
      history.replaceState(null, '', location.pathname + location.search);
    }
    // Same-origin localhost or a configured public backend can save server-side.
    const localApi = location.protocol === 'http:'
      && (location.hostname === '127.0.0.1' || location.hostname === 'localhost');
    const canUseServer = Boolean(apiOrigin) || localApi;
    // The browser recognizer stays embedded as a fallback: on GitHub Pages the
    // exact Python importer runs on the same Cloud Run API as Discord sync, but
    // if that API cannot be reached recognition still works locally in the tab.
    const browserRecognizer = localApi || typeof createScreenshotRecognizer !== 'function'
      ? null : createScreenshotRecognizer({ relics });
    let screenshotImport = localApi || Boolean(apiOrigin) || Boolean(browserRecognizer);
    accountBar.hidden = !canUseServer;
    function updateScreenshotControls() {
      const hint = screenshotImport ? '' : 'Screenshot recognition is unavailable in this build.';
      clipboardButton.disabled = !screenshotImport;
      screenshotFile.disabled = !screenshotImport;
      clipboardButton.title = hint;
      screenshotFile.title = hint;
    }
    updateScreenshotControls();
    const screenshotQueue = document.getElementById('screenshot-queue');
    const importDialog = document.getElementById('import-dialog');
    const importDialogForm = document.getElementById('import-dialog-form');
    const importDialogSummary = document.getElementById('import-dialog-summary');
    const importDialogList = document.getElementById('import-dialog-list');
    const importSlotMap = document.getElementById('import-slot-map');
    const importConfirmCheckWrap = document.getElementById('import-confirm-check-wrap');
    const importConfirmCheck = document.getElementById('import-confirm-check');
    const importConfirmButton = document.getElementById('import-confirm');
    const importCancel = document.getElementById('import-cancel');
    const relicById = new Map(relics.map(r => [String(r.id), r]));
    const esc = value => String(value ?? '').replace(/[&<>'"]/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char]));
    // The browser recognizer emits progress objects ({ phase, current, total, message });
    // older code treated them as strings and displayed "[object Object]".
    const progressText = progress => {
      if (typeof progress === 'string') return progress;
      if (!progress || typeof progress !== 'object') return String(progress ?? '');
      const label = typeof progress.message === 'string' ? progress.message
        : (typeof progress.phase === 'string' ? progress.phase : 'Recognition in progress');
      return Number.isFinite(progress.current) && Number.isFinite(progress.total)
        ? `${label} (${progress.current}/${progress.total})`
        : label;
    };
    const errorText = error => {
      if (error instanceof Error) return error.message;
      if (error && typeof error === 'object') {
        if (typeof error.message === 'string') return error.message;
        if (typeof error.error === 'string') return error.error;
        try { return JSON.stringify(error); } catch { return 'Unknown error'; }
      }
      return String(error || 'Unknown error');
    };
    const collectionKey = 'purrwikimania-relic-collection-v1';
    const unlockKey = 'purrwikimania-unlocked-series-v1';
    let owned = JSON.parse(localStorage.getItem(collectionKey) || '{}');
    const savedUnlock = localStorage.getItem(unlockKey);
    let unlockedCount = savedUnlock === null ? unlockOrder.length
      : Math.max(0, Math.min(unlockOrder.length, Math.trunc(Number(savedUnlock) || 0)));
    let unlockedPools = new Set(unlockOrder.slice(0, unlockedCount).map(s => Number(s.id)));
    const isSeriesUnlocked = id => id === 'other' || !id || unlockedPools.has(Number(id));
    let collectionView = 'unowned';
    let saveQueue = Promise.resolve();

    function normalizeOwned(raw) {
      const normalized = {};
      Object.entries(raw || {}).forEach(([id, stars]) => {
        normalized[String(id)] = Math.max(0, Math.min(6, Number(stars) || 0));
      });
      return normalized;
    }
    let authenticated = false;
    let serverSync = localApi;

    function applyUnlockedCount(value) {
      unlockedCount = Math.max(0, Math.min(unlockOrder.length, Math.trunc(Number(value) || 0)));
      localStorage.setItem(unlockKey, String(unlockedCount));
      updateUnlocked();
    }
    function persistToFile() {
      if (!serverSync) return Promise.resolve(false);
      const snapshot = { ...owned };
      const unlocked = unlockedCount;
      saveQueue = saveQueue
        .catch(() => {})
        .then(async () => {
          const response = await fetch(apiUrl('/api/collection'), {
            method: 'POST',
            credentials: 'include',
            headers: authHeaders({ 'Content-Type': 'application/json', 'X-Requested-With': 'RelicApp' }),
            body: JSON.stringify({ owned: snapshot, unlocked }),
          });
          if (!response.ok) throw new Error('Failed to save collection');
          return true;
        });
      return saveQueue;
    }
    function saveCollection() {
      localStorage.setItem(collectionKey, JSON.stringify(owned));
      persistToFile().catch(error => {
        importStatus.textContent = `Failed to save to server: ${errorText(error)}`;
      });
    }
    function setOwned(id, stars = 0, persist = true) {
      owned[String(id)] = Math.max(0, Math.min(6, Number(stars) || 0));
      if (persist) saveCollection();
    }
    async function loadCollection() {
      if (!serverSync) {
        importStatus.textContent = localApi
          ? 'Local mode: saving in this browser only.'
          : 'Guest mode: collection is stored in this browser only. Sign in with Discord to sync it to the server.';
        return;
      }
      try {
        const response = await fetch(apiUrl('/api/collection'), {
          credentials: 'include',
          cache: 'no-store',
          headers: authHeaders({}),
        });
        if (!response.ok) throw new Error('Failed to read collection');
        const data = await response.json();
        const account = data.scope === 'account';
        if (data.exists) {
          owned = normalizeOwned(data.owned);
          localStorage.setItem(collectionKey, JSON.stringify(owned));
          if (data.unlocked !== undefined && data.unlocked !== null) applyUnlockedCount(data.unlocked);
          render();
          importStatus.textContent = account
            ? `Loaded ${Object.keys(owned).length} relics from your Discord account.`
            : `Loaded collection from outputs/${data.file}.`;
        } else {
          await persistToFile();
          importStatus.textContent = account
            ? 'Created server collection for your Discord account.'
            : `Created collection file outputs/${data.file}.`;
        }
      } catch (error) {
        importStatus.textContent = `Failed to load collection: ${errorText(error)}`;
      }
    }
    async function updateAccountUI() {
      if (!canUseServer) return;
      try {
        const response = await fetch(apiUrl('/api/auth/me'), {
          credentials: 'include',
          cache: 'no-store',
          headers: authHeaders({}),
        });
        if (!response.ok) throw new Error('auth unavailable');
        const data = await response.json();
        authenticated = Boolean(data.authenticated && data.user);
        if (!authenticated && getSessionToken()) clearSessionToken();
        serverSync = localApi || authenticated;
        screenshotImport = localApi || Boolean(apiOrigin) || Boolean(browserRecognizer);
        updateScreenshotControls();
        if (authenticated) {
          accountStatus.textContent = `Signed in as ${data.user.display_name || data.user.username}`;
          loginButton.hidden = true;
          logoutButton.hidden = false;
        } else {
          accountStatus.textContent = localApi ? 'Guest — saving locally' : 'Guest — saving in this browser';
          loginButton.hidden = data.auth_enabled === false;
          logoutButton.hidden = true;
        }
      } catch {
        authenticated = false;
        serverSync = localApi;
        screenshotImport = localApi || Boolean(apiOrigin) || Boolean(browserRecognizer);
        updateScreenshotControls();
        accountStatus.textContent = 'Server sync unavailable';
        loginButton.hidden = true;
        logoutButton.hidden = true;
      }
    }
    loginButton.addEventListener('click', () => {
      window.location.assign(apiUrl('/api/auth/login?next=' + encodeURIComponent(location.href)));
    });
    logoutButton.addEventListener('click', async () => {
      try {
        const response = await fetch(apiUrl('/api/auth/logout'), {
          method: 'POST',
          credentials: 'include',
          headers: authHeaders({ 'X-Requested-With': 'RelicApp' }),
        });
        if (!response.ok) throw new Error('Failed to sign out');
        clearSessionToken();
        authenticated = false;
        serverSync = localApi;
        screenshotImport = localApi || Boolean(apiOrigin) || Boolean(browserRecognizer);
        updateScreenshotControls();
        importStatus.textContent = 'Signed out. Collection stays in this browser.';
        await updateAccountUI();
      } catch (error) {
        importStatus.textContent = `Failed to sign out: ${errorText(error)}`;
      }
    });
    function setCollectionView(view) {
      collectionView = view;
      ownedTab.setAttribute('aria-pressed', String(view === 'owned'));
      unownedTab.setAttribute('aria-pressed', String(view === 'unowned'));
      render();
    }

    const unlockIndex = new Map(unlockOrder.map((s, i) => [String(s.id), i]));
    const seriesItems = [...new Map(relics.filter(r => r.pool_id).map(r => [r.pool_id, r])).values()]
      .sort((a, b) => (unlockIndex.get(String(a.pool_id)) ?? unlockOrder.length)
        - (unlockIndex.get(String(b.pool_id)) ?? unlockOrder.length)
        || Number(a.pool_id) - Number(b.pool_id));
    seriesItems.push({ pool_id: 'other', map_name: 'Other', pool_name: 'No series' });
    let chosenSeries = String(seriesItems[0].pool_id);
    unlockThrough.innerHTML = [
      '<option value="0">None (all series blocked)</option>',
      ...unlockOrder.map((s, i) => `<option value="${i + 1}">${esc(s.stage)} — ${esc(s.map)} — ${esc(s.name)}</option>`),
    ].join('');
    function updateUnlocked() {
      unlockedPools = new Set(unlockOrder.slice(0, unlockedCount).map(s => Number(s.id)));
      unlockThrough.value = String(unlockedCount);
      const last = unlockOrder[unlockedCount - 1];
      unlockNote.textContent = !last ? 'All pullable series are blocked.'
        : `Unlocked through ${last.stage} — ${last.map} — ${last.name} (${unlockedCount} of ${unlockOrder.length} series).`;
      if (!isSeriesUnlocked(chosenSeries)) {
        chosenSeries = String(seriesItems.find(item => isSeriesUnlocked(item.pool_id)).pool_id);
      }
      renderSeries();
    }
    unlockThrough.addEventListener('change', () => {
      applyUnlockedCount(unlockThrough.value);
      saveCollection();
      render();
    });
    updateUnlocked();
    let chosenElement = 'Light';
    let filterMode = 'series';
    screenshotElement.value = chosenElement;
    function renderElementIcons() {
      elements.querySelectorAll('[data-element]').forEach(item => {
        const active = item.getAttribute('aria-pressed') === 'true';
        item.querySelector('img').src = elementIcons[`${item.dataset.element.toLowerCase()}-${active ? 'active' : 'inactive'}`];
      });
    }
    renderElementIcons();
    function renderSeries() {
      series.innerHTML = seriesItems.map(item => {
        const locked = !isSeriesUnlocked(item.pool_id);
        return `
      <button class="series-button" type="button" data-series="${esc(item.pool_id)}" data-locked="${locked}" aria-pressed="${String(item.pool_id) === chosenSeries}"${locked ? ' disabled title="Blocked series"' : ''}>
        <span class="series-map">${locked ? '🔒 ' : ''}${esc(item.map_name)}</span>
        <span class="series-name">${esc(item.pool_name)}</span>
      </button>`;
      }).join('');
    }

    const qualityOrder = ['Gold', 'Orange', 'Purple', 'Blue'];
    const qualityNames = { Gold: 'Mythic', Orange: 'Legendary', Purple: 'Epic', Blue: 'Rare' };
    const qualityLabel = quality => qualityNames[quality] || quality;

    function renderCard(r) {
      const stars = owned[r.id] ?? 0;
      const statsText = r.calculated_stats_by_star?.[String(stars)] ?? r.calculated_stats;
      return `
        <article class="q-${esc(r.quality)}">
          <div class="card-banner"><h2>${esc(r.name)}</h2>${statsText ? `<div class="stats">${esc(statsText)}</div>` : ''}</div>
          <div class="card-content">
            <p class="kind">Relic</p>
            <img class="relic-image" src="${esc(r.image_url)}" alt="${esc(r.name)}" loading="lazy">
            <dl>
            <div class="row"><dt>Quality</dt><dd>${esc(qualityLabel(r.quality))}</dd></div>
            <div class="row"><dt>Element</dt><dd>${esc(r.element)}</dd></div>
            <div class="row"><dt>Set</dt><dd>${esc(r.set_name || '—')}</dd></div>
            <div class="row"><dt>Series</dt><dd>${esc(r.pool_name || '—')}</dd></div>
            <div class="row"><dt>Map</dt><dd>${esc(r.map_name || '—')}</dd></div>
            </dl>
            <div class="stars" aria-label="${owned[r.id] || 0} of 6 stars">${owned[r.id] === 6 ? '✦' : `${'★'.repeat(owned[r.id] || 0)}${'☆'.repeat(5 - (owned[r.id] || 0))}`}</div>
            <div class="card-actions">
              ${Object.hasOwn(owned, r.id)
                ? `<button class="star-control" data-action="decrease" data-id="${r.id}" aria-label="Decrease star">−</button><span class="star-number">${owned[r.id]}</span><button class="star-control" data-action="increase" data-id="${r.id}" aria-label="Increase star">+</button><button class="card-action" data-action="remove" data-id="${r.id}">Remove</button>`
                : `<button class="card-action add" data-action="add" data-id="${r.id}">Add</button>`}
            </div>
          </div>
        </article>`;
    }

    function render() {
      const term = search.value.trim().toLocaleLowerCase();
      const filtered = relics.filter(r =>
        isSeriesUnlocked(r.pool_id) &&
        (term || (filterMode === 'series'
          ? (chosenSeries === 'other' ? !r.pool_id : String(r.pool_id) === chosenSeries)
          : r.element === chosenElement)) &&
        (collectionView === 'owned' ? Object.hasOwn(owned, r.id) : !Object.hasOwn(owned, r.id)) &&
        (!term || `${r.name} ${r.set_name} ${r.element} ${qualityLabel(r.quality)}`.toLocaleLowerCase().includes(term))
      );
      const ownedCount = relics.filter(r => Object.hasOwn(owned, r.id)).length;
      ownedTab.textContent = `Owned (${ownedCount})`;
      unownedTab.textContent = `Unowned (${relics.length - ownedCount})`;
      count.textContent = term
        ? `${filtered.length} relics in this view (search ignores series/element filter)`
        : `${filtered.length} relics in this view`;
      const qualities = [...qualityOrder, ...new Set(filtered.map(r => r.quality).filter(q => !qualityOrder.includes(q)))];
      list.innerHTML = qualities
        .map(quality => ({ quality, items: filtered.filter(r => r.quality === quality) }))
        .filter(section => section.items.length > 0)
        .map(section => `
          <section class="quality-section q-${esc(section.quality)}">
            <h3 class="quality-heading">${esc(qualityLabel(section.quality))} <span>(${section.items.length})</span></h3>
            <div class="quality-grid">${section.items.map(renderCard).join('')}</div>
          </section>`).join('');
      renderAdvisor();
    }
    function selectSeries(id) {
      if (!isSeriesUnlocked(id)) return;
      chosenSeries = String(id);
      let chosen = null;
      series.querySelectorAll('[data-series]').forEach(item => {
        const active = item.dataset.series === chosenSeries;
        if (active) chosen = item;
        item.setAttribute('aria-pressed', String(active));
      });
      chosen?.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' });
      render();
    }
    series.addEventListener('click', event => {
      const button = event.target.closest('[data-series]');
      if (button) selectSeries(button.dataset.series);
    });
    list.addEventListener('click', event => {
      const button = event.target.closest('[data-action]');
      if (!button) return;
      const id = button.dataset.id;
      const action = button.dataset.action;
      if (action === 'add') setOwned(id, 0);
      if (action === 'remove') { delete owned[id]; saveCollection(); }
      if (action === 'increase') setOwned(id, Math.min(6, (owned[id] || 0) + 1));
      if (action === 'decrease') setOwned(id, Math.max(0, (owned[id] || 0) - 1));
      render();
    });
    elements.addEventListener('click', event => {
      const button = event.target.closest('[data-element]');
      if (!button) return;
      chosenElement = button.dataset.element;
      screenshotElement.value = chosenElement;
      elements.querySelectorAll('[data-element]').forEach(item => {
        const active = item === button;
        item.setAttribute('aria-pressed', String(active));
        item.querySelector('img').src = elementIcons[`${item.dataset.element.toLowerCase()}-${active ? 'active' : 'inactive'}`];
      });
      render();
    });
    function setFilterMode(mode) {
      filterMode = mode;
      series.hidden = mode !== 'series';
      elements.hidden = mode !== 'element';
      seriesMode.setAttribute('aria-pressed', String(mode === 'series'));
      elementMode.setAttribute('aria-pressed', String(mode === 'element'));
      render();
    }
    seriesMode.addEventListener('click', () => setFilterMode('series'));
    elementMode.addEventListener('click', () => setFilterMode('element'));
    ownedTab.addEventListener('click', () => setCollectionView('owned'));
    unownedTab.addEventListener('click', () => setCollectionView('unowned'));
    let pendingImport = [];
    let pendingSlotLayout = [];
    let pendingSlotRecords = [];
    let pendingWarnings = [];
    let nextQueueId = 1;
    const queuedScreenshots = [];
    const screenshotElements = ['Light', 'Dark', 'Wind', 'Water', 'Fire'];

    function describeChange(id, proposedStars) {
      if (!Object.hasOwn(owned, id)) {
        return { kind: 'new', text: `New (${proposedStars}★)` };
      }
      const current = owned[id] || 0;
      if (current === proposedStars) {
        return { kind: 'same', text: `Unchanged (${current}★)` };
      }
      return { kind: 'update', text: `Change: ${current}★ → ${proposedStars}★` };
    }

    function buildPendingImport(items, slotRecords) {
      return (items || [])
        .map((item, idx) => {
          const id = String(item.id);
          const relic = relicById.get(id);
          if (!relic) return null;
          const stars = Math.max(0, Math.min(6, Number(item.stars) || 0));
          const change = describeChange(id, stars);
          const quality = item.detected_quality || relic.quality;
          const altMap = new Map();
          (item.alternatives || []).forEach(alt => {
            const altRelic = relicById.get(String(alt.id));
            if (altRelic) altMap.set(String(altRelic.id), { relic: altRelic, confidence: alt.confidence });
          });
          if (!altMap.has(id)) altMap.set(id, { relic, confidence: item.confidence });
          relics
            .filter(r => r.element === relic.element && r.quality === quality && !altMap.has(String(r.id)))
            .forEach(r => altMap.set(String(r.id), { relic: r, confidence: null }));
          const slotRecord = (slotRecords || []).find(row => Number(row.slot) === Number(item.slot));
          return {
            index: idx,
            id,
            slot: item.slot,
            stars,
            confidence: item.confidence,
            quality,
            checked: change.kind !== 'same',
            starReliable: slotRecord ? slotRecord.star_reliable !== false : true,
            options: [...altMap.values()],
          };
        })
        .filter(Boolean);
    }

    function renderSlotMapHtml(slotLayout, slotRecords) {
      if (!slotLayout || !slotLayout.length) return '';
      const recordBySlot = new Map((slotRecords || []).map(row => [Number(row.slot), row]));
      return slotLayout.map(row => `
        <div class="slot-map-row">
          ${row.map(slot => {
            const record = recordBySlot.get(Number(slot));
            const status = record && record.empty
              ? 'empty'
              : (record && record.star_reliable === false ? 'unreliable' : (record && record.recognized === false ? 'unmatched' : 'recognized'));
            const label = record && record.empty ? '∅' : String(slot);
            const title = record
              ? (record.empty ? `Slot ${slot}: empty` : `Slot ${slot}: ${record.name || 'unmatched'}${typeof record.confidence === 'number' ? ` (${record.confidence}%)` : ''}`)
              : `Slot ${slot}`;
            return `<div class="slot-cell ${status}" title="${esc(title)}">${esc(label)}</div>`;
          }).join('')}
        </div>`).join('');
    }

    function renderSlotMap() {
      const html = renderSlotMapHtml(pendingSlotLayout, pendingSlotRecords);
      importSlotMap.innerHTML = html;
      importSlotMap.hidden = !html;
    }

    function renderPreviewRowsHtml(rows) {
      return rows.map((row, idx) => {
        const relic = relicById.get(row.id);
        const change = describeChange(row.id, row.stars);
        const confText = typeof row.confidence === 'number' ? `Confidence: ${row.confidence}%` : (row.confidence ? String(row.confidence) : '');
        const optionsHtml = row.options.map(opt => {
          const optId = String(opt.relic.id);
          const optConf = typeof opt.confidence === 'number' ? ` (${opt.confidence}%)` : '';
          return `<option value="${esc(optId)}" ${optId === row.id ? 'selected' : ''}>${esc(opt.relic.name)}${esc(optConf)}</option>`;
        }).join('');
        const starsHtml = [0, 1, 2, 3, 4, 5, 6].map(value =>
          `<option value="${value}" ${value === row.stars ? 'selected' : ''}>${value === 6 ? '6 (✦)' : `${value} ★`}</option>`
        ).join('');
        return `
          <div class="preview-row q-${esc(relic.quality)}" data-preview-index="${idx}">
            <input type="checkbox" data-preview-check="${idx}" ${row.checked ? 'checked' : ''} aria-label="Apply change for ${esc(relic.name)}">
            <img src="${esc(relic.image_url)}" alt="${esc(relic.name)}">
            <div class="preview-info">
              <select class="preview-select" data-preview-relic="${idx}" aria-label="Select relic">${optionsHtml}</select>
              <div class="preview-meta">
                <span class="preview-badge">${esc(qualityLabel(relic.quality))}</span>
                <span class="preview-badge ${esc(change.kind)}">${esc(change.text)}</span>
                ${row.starReliable === false ? '<span class="preview-warning">Star count may be inaccurate</span>' : ''}
                ${confText ? `<span>${esc(confText)}</span>` : ''}
              </div>
            </div>
            <select class="preview-stars" data-preview-stars="${idx}" aria-label="Star count">${starsHtml}</select>
          </div>`;
      }).join('');
    }

    function applyPreviewChange(rows, target) {
      if (target.dataset.previewCheck !== undefined) {
        rows[Number(target.dataset.previewCheck)].checked = target.checked;
        return false;
      }
      if (target.dataset.previewRelic !== undefined) {
        const idx = Number(target.dataset.previewRelic);
        rows[idx].id = target.value;
        rows[idx].checked = true;
        return true;
      }
      if (target.dataset.previewStars !== undefined) {
        const idx = Number(target.dataset.previewStars);
        rows[idx].stars = Number(target.value);
        rows[idx].checked = describeChange(rows[idx].id, rows[idx].stars).kind !== 'same';
        return true;
      }
      return false;
    }

    function applySelectedImport(rows) {
      const selected = rows.filter(row => row.checked);
      selected.forEach(row => setOwned(row.id, row.stars, false));
      if (selected.length) {
        saveCollection();
        setCollectionView('owned');
      }
      return selected.length;
    }

    function openImportPreview(items, sourceLabel) {
      pendingImport = buildPendingImport(items, pendingSlotRecords);

      if (!pendingImport.length) {
        importStatus.textContent = 'No matching relics found to add.';
        return;
      }

      const changedCount = pendingImport.filter(row => row.checked).length;
      const warningText = pendingWarnings.length ? ` Warning: ${pendingWarnings.join(' ')}` : '';
      importDialogSummary.textContent = `${sourceLabel}: recognized ${pendingImport.length} relics (${changedCount} proposed changes). Review matches before saving.${warningText}`;
      renderImportPreviewRows();
      renderSlotMap();
      const hasWarning = pendingWarnings.length > 0 || pendingImport.some(row => row.starReliable === false);
      importConfirmCheckWrap.hidden = !hasWarning;
      importConfirmCheck.checked = !hasWarning;
      importConfirmButton.disabled = hasWarning;
      if (hasWarning) {
        importConfirmButton.title = 'Confirm the star counts before applying';
      } else {
        importConfirmButton.title = '';
      }
      importDialog.showModal();
    }

    function renderImportPreviewRows() {
      const scrollTop = importDialogList.scrollTop;
      importDialogList.innerHTML = renderPreviewRowsHtml(pendingImport);
      importDialogList.scrollTop = scrollTop;
    }

    importDialogList.addEventListener('change', event => {
      if (applyPreviewChange(pendingImport, event.target)) {
        renderImportPreviewRows();
      }
    });

    importCancel.addEventListener('click', () => {
      importDialog.close();
      importStatus.textContent = 'Changes canceled.';
    });
    importConfirmCheck.addEventListener('change', () => {
      importConfirmButton.disabled = !importConfirmCheck.checked && !importConfirmCheckWrap.hidden;
    });
    importDialog.addEventListener('cancel', () => {
      importStatus.textContent = 'Changes canceled.';
    });

    importDialogForm.addEventListener('submit', event => {
      event.preventDefault();
      const appliedCount = applySelectedImport(pendingImport);
      importDialog.close();
      if (appliedCount) renderQueuedScreenshots();
      importStatus.textContent = appliedCount
        ? `Confirmed and saved ${appliedCount} changes.`
        : 'No changes selected to save.';
    });

    function renderQueuedScreenshots() {
      // Rebuilding the queue must not yank the user back to the top of a review
      // list (or the page) while another recognition is reporting progress.
      const listScroll = new Map([...screenshotQueue.querySelectorAll('[data-review-list]')]
        .map(el => [el.dataset.reviewList, el.scrollTop]));
      const pageScroll = window.scrollY;
      screenshotQueue.hidden = queuedScreenshots.length === 0;
      screenshotQueue.innerHTML = queuedScreenshots.map(entry => {
        const elementOptions = screenshotElements.map(el =>
          `<option value="${esc(el)}" ${el === entry.element ? 'selected' : ''}>${esc(el)}</option>`
        ).join('');
        let reviewHtml = '';
        if (entry.review) {
          const changedCount = entry.review.rows.filter(row => row.checked).length;
          const warningText = entry.review.warnings.length ? ` Warning: ${entry.review.warnings.join(' ')}` : '';
          const summary = `Screenshot (${entry.element}): recognized ${entry.review.rows.length} relics (${changedCount} proposed changes). Review matches before saving.${warningText}`;
          const slotMapHtml = renderSlotMapHtml(entry.review.slotLayout, entry.review.slotRecords);
          const applyDisabled = entry.review.hasWarning && !entry.review.confirmChecked;
          reviewHtml = `
            <div class="screenshot-review" data-review-id="${entry.id}">
              <div class="screenshot-review-header">
                <h3>Proposed collection changes</h3>
                <p>${esc(summary)}</p>
              </div>
              ${slotMapHtml ? `<div class="import-slot-map">${slotMapHtml}</div>` : ''}
              <div class="screenshot-review-list" data-review-list="${entry.id}">
                ${renderPreviewRowsHtml(entry.review.rows)}
              </div>
              <div class="screenshot-review-footer">
                ${entry.review.hasWarning ? `<label class="confirm-check"><input type="checkbox" data-queue-confirm-check="${entry.id}" ${entry.review.confirmChecked ? 'checked' : ''}> I confirm star counts are correct</label>` : ''}
                <button class="dialog-button cancel" type="button" data-queue-cancel="${entry.id}">Cancel</button>
                <button class="dialog-button confirm" type="button" data-queue-apply="${entry.id}" ${applyDisabled ? 'disabled title="Confirm the star counts before applying"' : ''}>Apply changes</button>
              </div>
            </div>`;
        }
        return `
          <section class="screenshot-item" data-queue-id="${entry.id}">
            <div class="screenshot-item-header">
              <img class="screenshot-thumb" src="${esc(entry.image)}" alt="${esc(entry.label)}">
              <div class="screenshot-item-body">
                <div class="screenshot-item-title">${esc(entry.label)}</div>
                <div class="screenshot-item-controls">
                  <label class="element-select-label">Element
                    <select class="element-select" data-queue-element="${entry.id}" ${entry.busy ? 'disabled' : ''}>${elementOptions}</select>
                  </label>
                  <button class="screenshot-run-button" type="button" data-queue-run="${entry.id}" ${entry.busy ? 'disabled' : ''}>${entry.busy ? 'Recognizing…' : (entry.review ? 'Re-run' : 'Recognize')}</button>
                  <button class="screenshot-remove-button" type="button" data-queue-remove="${entry.id}" ${entry.busy ? 'disabled' : ''}>Remove</button>
                </div>
                <p class="screenshot-item-status">${esc(entry.status)}</p>
              </div>
            </div>
            ${reviewHtml}
          </section>`;
      }).join('');
      screenshotQueue.querySelectorAll('[data-review-list]').forEach(el => {
        const saved = listScroll.get(el.dataset.reviewList);
        if (saved !== undefined) el.scrollTop = saved;
      });
      if (window.scrollY !== pageScroll) window.scrollTo(0, pageScroll);
    }

    function setEntryStatus(entry, text) {
      entry.status = text;
      const node = screenshotQueue.querySelector(`[data-queue-id="${entry.id}"] .screenshot-item-status`);
      if (node) node.textContent = text;
    }

    function setEntryBusy(entry, busy) {
      entry.busy = busy;
      const item = screenshotQueue.querySelector(`[data-queue-id="${entry.id}"]`);
      if (!item) return;
      const runBtn = item.querySelector('[data-queue-run]');
      if (runBtn) {
        runBtn.disabled = busy;
        runBtn.textContent = busy ? 'Recognizing…' : (entry.review ? 'Re-run' : 'Recognize');
      }
      const removeBtn = item.querySelector('[data-queue-remove]');
      if (removeBtn) removeBtn.disabled = busy;
      const select = item.querySelector('[data-queue-element]');
      if (select) select.disabled = busy;
    }

    async function queueScreenshot(file, defaultLabel = 'Pasted screenshot') {
      if (!file) return;
      try {
        const image = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        const index = nextQueueId++;
        const name = file.name ? file.name : defaultLabel;
        queuedScreenshots.push({
          id: index,
          label: `#${index} — ${name}`,
          image,
          blob: file,
          element: screenshotElement.value,
          status: 'Ready — choose element and click Recognize.',
          busy: false,
          review: null,
        });
        renderQueuedScreenshots();
        importStatus.textContent = `Added ${name} to queue (${queuedScreenshots.length} queued).`;
      } catch (error) {
        importStatus.textContent = `Failed to read screenshot: ${errorText(error)}`;
      }
    }

    async function recognizeQueuedScreenshot(entryId) {
      const entry = queuedScreenshots.find(item => item.id === entryId);
      if (!entry || entry.busy) return;
      if (!screenshotImport) {
        setEntryStatus(entry, 'Screenshot recognition is unavailable in this build.');
        return;
      }
      setEntryBusy(entry, true);
      setEntryStatus(entry, `Recognizing relics (${entry.element})…`);
      try {
        let result;
        let usedFallback = false;
        if (localApi || apiOrigin) {
          try {
            const response = await fetch(apiUrl('/api/import-screenshot'), {
              method: 'POST',
              credentials: localApi ? 'include' : 'omit',
              headers: localApi
                ? authHeaders({ 'Content-Type': 'application/json', 'X-Requested-With': 'RelicApp' })
                : { 'Content-Type': 'application/json', 'X-Requested-With': 'RelicApp' },
              body: JSON.stringify({ image: entry.image, element: entry.element }),
            });
            const serverResult = await response.json();
            if (!response.ok) throw new Error(errorText(serverResult.error || 'Import error'));
            result = serverResult;
          } catch (apiError) {
            if (!browserRecognizer) throw apiError;
            usedFallback = true;
            setEntryStatus(entry, `Server recognition failed (${errorText(apiError)}); using the browser fallback.`);
            const blob = entry.blob || await (await fetch(entry.image)).blob();
            result = await browserRecognizer.recognize(blob, entry.element, progress => {
              setEntryStatus(entry, progressText(progress));
            });
          }
        } else {
          if (!browserRecognizer) throw new Error('Browser recognizer is not loaded');
          const blob = entry.blob || await (await fetch(entry.image)).blob();
          result = await browserRecognizer.recognize(blob, entry.element, progress => {
            setEntryStatus(entry, progressText(progress));
          });
        }
        const fallbackPrefix = usedFallback ? 'Browser fallback: ' : '';
        const slotLayout = result.slot_layout || [];
        const slotRecords = result.slots || [];
        const warnings = result.warnings || [];
        const rows = buildPendingImport(result.relics || [], slotRecords);
        if (!rows.length) {
          entry.review = null;
          entry.status = `${fallbackPrefix}No matching relics found to add.`;
        } else {
          const hasWarning = warnings.length > 0 || rows.some(row => row.starReliable === false);
          entry.review = {
            slotLayout,
            slotRecords,
            warnings,
            rows,
            hasWarning,
            confirmChecked: !hasWarning,
          };
          entry.status = fallbackPrefix + (warnings.length
            ? `Warning: ${warnings.join(' ')}`
            : `Recognized ${rows.length} relics (${entry.element}).`);
        }
      } catch (error) {
        entry.status = `Failed to recognize screenshot: ${errorText(error)}`;
      } finally {
        setEntryBusy(entry, false);
        renderQueuedScreenshots();
      }
    }

    screenshotQueue.addEventListener('change', event => {
      const target = event.target;
      if (target.dataset.queueElement !== undefined) {
        const entry = queuedScreenshots.find(item => item.id === Number(target.dataset.queueElement));
        if (entry) entry.element = target.value;
        return;
      }
      if (target.dataset.queueConfirmCheck !== undefined) {
        const entry = queuedScreenshots.find(item => item.id === Number(target.dataset.queueConfirmCheck));
        if (entry && entry.review) {
          entry.review.confirmChecked = target.checked;
          const applyBtn = screenshotQueue.querySelector(`[data-queue-apply="${entry.id}"]`);
          if (applyBtn) applyBtn.disabled = entry.review.hasWarning && !entry.review.confirmChecked;
        }
        return;
      }
      const listEl = target.closest('[data-review-list]');
      if (listEl) {
        const entry = queuedScreenshots.find(item => item.id === Number(listEl.dataset.reviewList));
        if (entry && entry.review && applyPreviewChange(entry.review.rows, target)) {
          renderQueuedScreenshots();
        }
      }
    });

    screenshotQueue.addEventListener('click', event => {
      const runBtn = event.target.closest('[data-queue-run]');
      if (runBtn) {
        recognizeQueuedScreenshot(Number(runBtn.dataset.queueRun));
        return;
      }
      const removeBtn = event.target.closest('[data-queue-remove]');
      if (removeBtn) {
        const id = Number(removeBtn.dataset.queueRemove);
        const idx = queuedScreenshots.findIndex(item => item.id === id);
        if (idx !== -1 && !queuedScreenshots[idx].busy) {
          queuedScreenshots.splice(idx, 1);
          renderQueuedScreenshots();
        }
        return;
      }
      const cancelBtn = event.target.closest('[data-queue-cancel]');
      if (cancelBtn) {
        const entry = queuedScreenshots.find(item => item.id === Number(cancelBtn.dataset.queueCancel));
        if (entry) {
          entry.review = null;
          entry.status = 'Changes canceled.';
          renderQueuedScreenshots();
        }
        return;
      }
      const applyBtn = event.target.closest('[data-queue-apply]');
      if (applyBtn) {
        const entry = queuedScreenshots.find(item => item.id === Number(applyBtn.dataset.queueApply));
        if (!entry || !entry.review) return;
        const appliedCount = applySelectedImport(entry.review.rows);
        entry.review = null;
        entry.status = appliedCount
          ? `Confirmed and saved ${appliedCount} changes.`
          : 'No changes selected to save.';
        importStatus.textContent = entry.status;
        renderQueuedScreenshots();
      }
    });

    importFile.addEventListener('change', async event => {
      const file = event.target.files[0];
      if (!file) return;
      try {
        const imported = JSON.parse(await file.text());
        let items = [];
        if (imported && typeof imported === 'object' && !Array.isArray(imported) && imported.owned && typeof imported.owned === 'object') {
          items = Object.entries(imported.owned).map(([id, stars]) => ({ id, stars }));
        } else {
          items = Array.isArray(imported) ? imported : imported.relics;
          if (!Array.isArray(items)) throw new Error('Missing relics list');
        }
        pendingSlotLayout = [];
        pendingSlotRecords = [];
        pendingWarnings = [];
        openImportPreview(items, `File ${file.name}`);
      } catch (error) { alert(`Failed to load file: ${errorText(error)}`); }
      event.target.value = '';
    });
    screenshotFile.addEventListener('change', event => {
      [...(event.target.files || [])].forEach(file => queueScreenshot(file));
      event.target.value = '';
    });
    clipboardButton.addEventListener('click', async () => {
      try {
        const items = await navigator.clipboard.read();
        let added = 0;
        for (const item of items) {
          const type = item.types.find(value => value.startsWith('image/'));
          if (type) {
            await queueScreenshot(await item.getType(type));
            added++;
          }
        }
        if (!added) throw new Error('No image in clipboard');
      } catch (error) { importStatus.textContent = `Paste an image with Ctrl+V or choose a file. (${errorText(error)})`; }
    });
    window.addEventListener('paste', event => {
      const files = [...(event.clipboardData?.files || [])].filter(item => item.type.startsWith('image/'));
      if (files.length) {
        event.preventDefault();
        files.forEach(file => queueScreenshot(file));
      }
    });
    search.addEventListener('input', render);
    const advisorData = JSON.parse(document.getElementById('advisor-data').textContent);
    const advisor = advisorData ? createAdvisor(advisorData) : null;
    const advisorBox = document.getElementById('advisor');
    const advisorNote = document.getElementById('advisor-note');
    const advisorTable = document.getElementById('advisor-table');
    function renderAdvisor() {
      if (!advisor) {
        advisorNote.textContent = 'Pull advisor unavailable: run scraper_relics.py (needs outputs/relics-source.json) and rebuild the page.';
        return;
      }
      if (!advisorBox.open) return;
      const result = advisor.recommend(owned);
      const byRarity = Object.fromEntries(Object.entries(result.by_rarity).map(([rarity, options]) => {
        const allowed = options.filter(o => isSeriesUnlocked(o.series_id));
        const best = allowed.length ? allowed[0].ev : 0;
        return [rarity, allowed.map(o => ({ ...o, index: best ? 100 * o.ev / best : 0 }))];
      }));
      advisorNote.textContent = 'Best series for each pull rarity, updated with your collection (index: best series of that rarity = 100; owned/total relics of that rarity in the series). Click a series to open it. '
        + result.warnings.join(' ')
        + (unlockedCount < unlockOrder.length ? ' Blocked series are excluded.' : '');
      advisorTable.innerHTML = Object.entries(byRarity).map(([rarity, options]) => {
        const items = options.length && options[0].ev > 0
          ? options.slice(0, 5).map((o, i) => `<li${i === 0 ? ' class="best"' : ''}><button type="button" data-advisor-series="${esc(o.series_id)}"><span>${esc(o.series)}</span><span>${o.index.toFixed(1)} <small>${o.owned}/${o.total}</small></span></button></li>`).join('')
          : '<li><button type="button" disabled>Nothing to gain</button></li>';
        return `<div class="advisor-col"><h3>${esc(rarity)} pulls</h3><ol>${items}</ol></div>`;
      }).join('');
    }
    advisorBox.addEventListener('toggle', renderAdvisor);
    advisorTable.addEventListener('click', event => {
      const button = event.target.closest('[data-advisor-series]');
      if (!button) return;
      setFilterMode('series');
      selectSeries(button.dataset.advisorSeries);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
    render();
    (async () => {
      await updateAccountUI();
      await loadCollection();
    })();
  </script>
</body>
</html>"""


def load_advisor_payload(all_relics: list[dict], max_pool: int | None) -> dict | None:
    """Power data for the in-page pull advisor; None (advisor disabled) if the source is missing."""
    source = INPUT.parent / "relics-source.json"
    if not source.is_file():
        print(f"Pull advisor disabled: {source} not found (run scraper_relics.py).")
        return None
    import pull_advisor

    data = json.loads(source.read_text(encoding="utf-8"))["data"]
    set_file = INPUT.parent / "set-bonuses.json"
    set_records = json.loads(set_file.read_text(encoding="utf-8")) if set_file.is_file() else []
    return pull_advisor.advisor_payload(all_relics, data, set_records, max_pool=max_pool)


def build_page(
    relics: list[dict],
    all_relics: list[dict],
    max_pool: int | None,
    *,
    use_icon_cache: bool,
    api_origin: str,
) -> str:
    browser_data = [
        {key: relic.get(key, "") for key in (
            "id", "name", "quality", "element", "set_name", "pool_id", "pool_name",
            "map_name", "calculated_stats", "calculated_stats_by_star",
        )}
        for relic in relics
    ]
    for relic in browser_data:
        cached_icon = ICON_CACHE / f"{relic['id']}.webp"
        relic["image_url"] = (
            f"relic-icon-cache/{relic['id']}.webp"
            if use_icon_cache and cached_icon.is_file()
            else f"https://www.purrwikimania.com/assets/relics/{relic['id']}.webp"
        )
    data = json.dumps(browser_data, ensure_ascii=False).replace("<", "\\u003c")
    element_icons = {
        path.stem: f"data:image/png;base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"
        for path in Path("outputs/element-icons").glob("*.png")
        if path.stem.endswith(("-active", "-inactive"))
    }
    advisor_payload = load_advisor_payload(all_relics, max_pool)
    advisor_data = json.dumps(advisor_payload, separators=(",", ":")).replace("<", "\\u003c")
    advisor_js = Path(__file__).with_name("advisor.js").read_text(encoding="utf-8")
    recognizer_js = Path(__file__).with_name("screenshot_recognizer.js").read_text(encoding="utf-8")
    unlock_data = json.dumps(
        [{"id": pool, "stage": stage_label(pool), "map": map_name, "name": series_name}
         for pool, map_name, series_name in SERIES_UNLOCK_ORDER],
        ensure_ascii=False,
    ).replace("<", "\\u003c")
    return (
        HTML.replace("__DATA__", data)
        .replace("__ELEMENT_ICONS__", json.dumps(element_icons))
        .replace("__ADVISOR_DATA__", advisor_data)
        .replace("__ADVISOR_JS__", advisor_js)
        .replace("__SCREENSHOT_RECOGNIZER_JS__", recognizer_js)
        .replace("__UNLOCK_ORDER__", unlock_data)
        .replace("__API_ORIGIN__", json.dumps(api_origin))
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Builds the local relics HTML app and the Pages copy.")
    parser.add_argument("--max-pool", type=int, default=DEFAULT_MAX_POOL, help="highest relic series pool to include (default: all)")
    parser.add_argument("--all-pools", action="store_true", help="include every relic series (default)")
    args = parser.parse_args()
    max_pool = None if args.all_pools else args.max_pool
    api_origin = os.environ.get("PUBLIC_API_ORIGIN", "").rstrip("/")

    all_relics = json.loads(INPUT.read_text(encoding="utf-8"))
    relics = all_relics if max_pool is None else [
        relic for relic in all_relics
        if not relic.get("pool_id") or int(relic["pool_id"]) <= max_pool
    ]

    local_page = build_page(
        relics, all_relics, max_pool,
        use_icon_cache=True, api_origin="",
    )
    pages_page = build_page(
        relics, all_relics, max_pool,
        use_icon_cache=False, api_origin=api_origin,
    )
    with OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(local_page)
    PAGES_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with PAGES_OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(pages_page)
    pool_scope = "all" if max_pool is None else f"<= {max_pool}"
    print(f"Created: {OUTPUT} ({len(relics)} relics, pools {pool_scope})")
    print(f"Created: {PAGES_OUTPUT} (static GitHub Pages copy)")
    print(f"Pages API origin: {api_origin or 'same origin (browser fallback only)'}")
    print("Local page API origin: same origin (relic_app_server.py)")


if __name__ == "__main__":
    main()
