# Relic Planner — Sword x Staff (unofficial)

[![Tests](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/tests.yml/badge.svg)](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/tests.yml)
[![Deploy to GitHub Pages](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-pages.yml)
[![Deploy Cloud Run API](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-cloud-run.yml/badge.svg)](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-cloud-run.yml)

An **unofficial** companion planner for Sword x Staff players: browse 1,393 relics,
track your collection, stars and shards, import owned relics from a screenshot or a
game snapshot, and get data-driven pull recommendations.

**Live app:** <https://zamerel.github.io/ZamSxSRelicPlanner/>

> Not affiliated with the game's publisher or with the unofficial
> [Purrwikimania](https://www.purrwikimania.com/relics) site, which is the source of
> the relic data and icons.

## Highlights

- **Screenshot importer:** OpenCV card/rarity/star detection with an exact slot/id/stars
  regression suite over **13 screenshots** — currently **161/161 relics matched (100%)**.
- **Pull advisor:** expected-value model of relic fragments, universal fragments, owned
  shards, stat weights, pity, set bonuses and star growth. The in-page JS engine is
  checked against the Python model by a **Python/JS parity test**, and the UI labels the
  result as an **estimated score**.
- **Collection tools:** Owned/unowned filters, star and shard tracking, series unlock
  order, JSON/snapshot import, and optional Discord sync.
- **Tested backend:** pytest coverage for auth/redirect helpers, session hashing and
  expiry, rate limiting, image-size validation, collection optimistic concurrency,
  scraper stat calculations and generic error responses.
- **Runs locally without cloud credentials:** `cloud_server.py --dev` serves the static
  page and stores the local collection in `outputs/collection.json`.

## Quick start (local)

Requires Python 3.11+.

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1   |   Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt

python build_relics_app.py
python cloud_server.py --dev --port 8765
# open http://127.0.0.1:8765/relics-app.html
```

`outputs/relics.json`, `outputs/relics-source.json` and `outputs/set-bonuses.json` are
tracked, so the local app works straight after cloning. Screenshot recognition downloads
any missing relic icons on first use (point `RELIC_ICON_CACHE_DIR` at an existing cache
or let `Dockerfile` bake the full cache). No `.env`, Discord app or Google Cloud account
is needed in dev mode.

Alternative with Docker:

```bash
python build_relics_app.py
docker compose up --build
# open http://127.0.0.1:8080/relics-app.html
```

## Using the app

1. Open the live site (or the local URL above). Sign in with Discord on the hosted site
   to sync your collection; without signing in it stays in your browser.
2. Browse by **series** or **element**, switch between **Owned** and **Unowned**, and use
   **Unlocked through** to lock later series. Each relic card lists its series, map and
   (when it has one) the **Region** whose Destiny Exploration drops its shards; search
   also matches map and region names.
3. Click **Add** on a relic, use **+ / −** for stars (0–6), or **Remove**. Owned relics
   also show a **Shards** field with the number of shard pieces you have for that relic.
4. Open **Pull advisor** for the five best series per pull rarity, plus the best regions
   for **Destiny Fruit** (click a region to see its relics). Use **Planned pulls** to
   compare 1, 10, 100 or a custom number of pulls/uses for each rarity. Scores are
   **estimated** from the model's assumptions (not an official game calculation).
5. Add relics from a screenshot with **Choose screenshot**, **Paste screenshot** or
   Ctrl+V. Pick the element first; screenshots are recognized in parallel with retries.
6. Or import a whole snapshot from the memory extractor with **Load recognized relics**
   (see below).

## Pull advisor

The **Pull advisor** shows the five best series for each pull rarity based on your
collection. It works offline and updates live. Recommendations use **level 16** relic
stats and are an **estimated score** of expected power for the planned pulls (not an
official game calculation).

Open **Planned pulls** inside the advisor to choose a separate pull count for Rare, Epic,
Legendary and Mythic, plus a number of **Destiny Fruit** uses. Each selector offers
**1**, **10**, **100** and **Custom** (clamped to 1–500); the default is 1. Counts above 1
simulate every pull sequentially on the changing expected relic state, so later pulls
can be worth less and the ranking can shift. Scores show the total expected power over
all planned pulls or uses (the index is relative to the best allowed series for that
count). Planned counts are stored in the browser only.

Open **Stat weights** inside the advisor to group relic stats and give each group a
weight from 0 to 10. Unassigned stats count as 1.0, and equal weights keep the default
ranking. A weight of 0 ignores the group. Stat groups are stored in the browser only.

Owned shards are part of the model: they pay the next crafting/star upgrades of that
relic first, so only the remaining cost counts. When an outcome adds several fragments
at once (a pity relic, a duplicate or a Destiny Fruit drop), they are applied in
sequence: each upgrade is paid and credited, and set bonuses count only when their
threshold completes. Spare shards can be converted to universal fragments for the
awakening step (3 shards = 1 universal fragment).

### Advisor assumptions

The model assumes +20% base power per star, a larger awaken step inferred from the
game's star tables, 3:1 relic-fragment-to-universal-fragment conversion and the
published pull rates with pity. In a multi-pull plan, each pull uses the steady-state
pity distribution (guaranteed same-rarity relic when the 10-pull cycle would reset) and
advances the expected state, so it is an approximation that tracks expected fragments
rather than individual pull history. Destiny Fruit chances are Rare 1.6%, Epic 0.5% and
Legendary 0.15% per use for the whole relic assigned to that region; a whole relic is
valued as the sequential gain from adding its fragments to the relic's current state,
so its value changes after each upgrade. See
`pull_advisor.py` for the full model and the `MODEL (assumptions marked A)` notes at
the top of that file.

## Importing a game snapshot

[`extractor/relic_tool.py`](extractor/relic_tool.py) reads your relics from the game
process memory (root/ADB required; no save files, no UI) and writes
`relics_<PlayerId>_app.json` next to its CSV/JSON:

```json
{"player_id": 700340600087, "owned": {"<relic id>": 3}, "shards": {"<relic id>": 15}}
```

Use **Load recognized relics** and pick that file. The preview lists the star and shard
change for every relic; untick rows you want to keep, then **Apply changes**. Relics that
are not in the file keep their current state. The same button still accepts a
screenshot-recognition JSON file.

The extractor is a standalone, standard-library-only tool and doubles as the
`SxS_Relic_Extractor` zip for players who do not clone this repository; see
[`extractor/README.md`](extractor/README.md) for setup, options, safety notes and
troubleshooting.

## Development

```bash
python -m ruff check .
python -m mypy .
python -m pytest -q
python build_relics_app.py
```

- **Tests:** `pytest` covers backend helpers/server, scraper stats, importer units and
  fixture recognition metrics, and the pull advisor (including Python↔JS parity). The
  importer suite uses 1,102 vendored icons in `tests/fixtures/relic-icons/` (Light, Dark,
  Fire, Water) so it runs offline. `tests/fixtures/expected-results.json` stores semantic
  expectations (slot/id/stars, empty slots, layout, warnings) instead of char-for-char
  JSON, with `UPDATE_FIXTURES=1 python -m pytest tests/test_importer.py` to refresh it.
- **CI:** `.github/workflows/tests.yml` runs ruff, mypy and pytest with no
  `continue-on-error`; Pages deployment only runs after a successful Tests run on `main`.
- **Cloud Run deployment:** `.github/workflows/deploy-cloud-run.yml` deploys with
  Workload Identity Federation. Run `scripts/setup-gcp.ps1 -ProjectId <id> -GitHubRepo
  <owner/repo>` once to create the service accounts, secrets, Firestore TTL policy and WIF
  provider, then set the repository variables/secrets printed by the script.
- **Dependency pins:** `requirements.txt` and `requirements-dev.txt` are the single source
  of truth (loaded by `pyproject.toml`); Dependabot watches pip, Actions and Docker.
- **Container:** `Dockerfile` runs as unprivileged user `appuser` and defines a
  `HEALTHCHECK` against `/api/health`.

## Project layout

| Path | Purpose |
|---|---|
| `app/` | Page template, CSS, browser JS (incl. safe-storage helpers) and `series-unlock-order.json`. |
| `advisor.js` | In-page pull advisor engine (mirrors `pull_advisor.py`). |
| `build_relics_app.py` | Builds `outputs/relics-app.html` and `docs/index.html` via `string.Template`. |
| `scraper_relics.py` | Fetches Purrwikimania data with retries/backoff; computes stats. |
| `cloud_server.py` | API + `--dev` local server: OAuth, Firestore/file collections, screenshot import. |
| `relic_common.py` | Pure helpers: origin canonicalisation, `next` validation, cookies, normalisation. |
| `pull_advisor.py` | Pull recommendation model and CLI. |
| `extractor/` | Memory extractor that exports a collection snapshot for **Load recognized relics** (root/ADB; see `extractor/README.md`). |
| `import_relics_from_screenshot.py` | OpenCV screenshot recognizer (dataclass result, dimension guard). |
| `scripts/` | One-time GCP setup (incl. TTL + WIF) and manual PowerShell deploy. |
| `.github/workflows/` | Tests, Pages deploy (gated on tests), Cloud Run deploy (WIF). |
| `outputs/` | Tracked scraped data + generated local build outputs (ignored). |
| `tests/` | pytest suite, fixtures, vendored icon subset and expected metrics. |

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for diagrams and the security model.

## Data and licensing

- **Code:** released under the Unlicense; see [`LICENSE`](LICENSE). This includes the
  scripts and the extractor code in `extractor/`.
- **Scraped data and icons:** `outputs/relics*.json`, `outputs/set-bonuses.json`,
  `outputs/element-icons/`, the test fixtures/icons and icon images fetched at runtime
  are derived from Purrwikimania and remain the property of their respective owners. The
  Unlicense does **not** apply to them; see [`DATA-LICENSE.md`](DATA-LICENSE.md). Keep the
  attribution link and obtain permission before redistributing them.
- **Extractor catalog and usage:** `extractor/relic_data/` bundles relic names/ids and
  shard-name mappings needed by the extractor. Reading game process memory requires root
  or ADB and may be subject to the game's terms of service; see
  [`extractor/README.md`](extractor/README.md). No game client binaries or save files are
  included in this repository.
