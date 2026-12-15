# Relic Planner — Sword x Staff (unofficial)

[![Tests](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/tests.yml/badge.svg)](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/tests.yml)
[![Deploy to GitHub Pages](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-pages.yml)
[![Deploy Cloud Run API](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-cloud-run.yml/badge.svg)](https://github.com/zamerel/ZamSxSRelicPlanner/actions/workflows/deploy-cloud-run.yml)

An **unofficial** companion planner for Sword x Staff players: browse 1,379 relics,
track your collection and stars, plan relic slots and levels, import owned relics
from a screenshot, and get data-driven pull recommendations.

**Live app:** <https://zamerel.github.io/ZamSxSRelicPlanner/>

> Not affiliated with the game's publisher or with the unofficial
> [Purrwikimania](https://www.purrwikimania.com/relics) site, which is the source of
> the relic data and icons.

## Highlights

- **Screenshot importer:** OpenCV card/rarity/star detection with an exact slot/id/stars
  regression suite over **13 screenshots** — currently **161/161 relics matched (100%)**.
- **Pull advisor:** expected-value model of relic fragments, universal fragments, pity,
  set bonuses and star growth. The in-page JS engine is checked against the Python model
  by a **Python/JS parity test**, and the UI labels the result as an **estimated score**.
- **Collection tools:** Owned/unowned filters, star tracking, 4 slots per element with
  normal + seasonal level rules, series unlock order, and optional Discord sync.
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
   **Unlocked through** to lock later series.
3. Click **Add** on a relic, use **+ / −** for stars (0–6), or **Remove**.
4. Open **Relic slots** to assign 4 relics per element and set their levels.
5. Open **Pull advisor** for the best series per pull rarity. Scores are **estimated**
   from the model's assumptions (not an official game calculation).
6. Add relics from a screenshot with **Choose screenshot**, **Paste screenshot** or
   Ctrl+V. Pick the element first; screenshots are recognized in parallel with retries.

### Relic slots and levels

- Each element has **4 slots**; a slotted relic gets **+20% stats**.
- Each slot has a level: **normal** levels up to the season limit, or **seasonal** above it.
- The normal limit is **10** in S1 and grows by **3** per season (S1 = 10, S2 = 13, S3 = 16, ...).
- Slot levels cannot differ by more than **1** across **all** slots (all elements).
- A relic not in a slot uses the **lowest slot level of its element**.

### Pull advisor assumptions

Recommendations are computed for **level 16** relics (the same level as the shipped data)
and are an **estimated score** of expected value per pull. The model assumes +20% base
power per star, a larger awaken step inferred from the game's star tables, 3:1
relic-fragment-to-universal-fragment conversion and the published pull rates with pity.
See `pull_advisor.py` for the full model.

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
| `import_relics_from_screenshot.py` | OpenCV screenshot recognizer (dataclass result, dimension guard). |
| `scripts/` | One-time GCP setup (incl. TTL + WIF) and manual PowerShell deploy. |
| `.github/workflows/` | Tests, Pages deploy (gated on tests), Cloud Run deploy (WIF). |
| `outputs/` | Tracked scraped data + generated local build outputs (ignored). |
| `tests/` | pytest suite, fixtures, vendored icon subset and expected metrics. |

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for diagrams and the security model.

## Data and licensing

- **Code:** released under the Unlicense; see [`LICENSE`](LICENSE).
- **Scraped data and icons:** `outputs/relics*.json`, `outputs/set-bonuses.json`,
  `outputs/element-icons/` and the test fixtures/icons are derived from Purrwikimania
  and remain the property of their respective owners. The Unlicense does **not** apply
  to them; see [`DATA-LICENSE.md`](DATA-LICENSE.md). Keep the attribution link and obtain
  permission before redistributing them.
- **No game client extraction code/assets** (memory extractors, game-derived files or
  extracted game assets) are tracked in this repository. Data comes from public pages on
  Purrwikimania. If you keep a personal extractor script outside version control, it is
  not part of this project's lint/type target (`pyproject.toml` targets Python 3.11);
  older local extractor helpers may still need Python 3.8+.
