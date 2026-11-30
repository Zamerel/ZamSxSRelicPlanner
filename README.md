# Relics — local Sword x Staff reference

A small local toolkit for browsing Sword x Staff relics, tracking an owned
collection, and importing owned relics from a collection screenshot.

Data comes from [Purrwikimania](https://www.purrwikimania.com/relics). The app
credits the source and links back to it.

## Requirements

- Python 3.11+
- `numpy`, `opencv-python-headless`, and `Pillow` only for the screenshot importer and
  the one-off element-icon helper:

```bash
python -m pip install -r requirements.txt
```

The scraper, build script, and local server use the Python standard library
only. `cloud_server.py` additionally needs `google-cloud-firestore`. Versions
are bounded to the next major (`<3`, `<5`, `<12`) for reproducibility. Lint and
type-check config lives in `pyproject.toml` (`ruff`, `mypy`); install the dev
extras with `python -m pip install -e .[dev]`.

Run every command from the project root; the scripts use paths relative to it.

## What is in git

Only the source scripts, `requirements.txt`, this README, the Pages and test
workflows, the Cloud Run/sync scripts, and the tests with their fixtures are
tracked. `outputs/relics.json`, `outputs/relics-source.json`,
`outputs/set-bonuses.json` and `outputs/element-icons/*.png` are tracked build
inputs (the Cloud Run image and the CI Pages build need them), together with the
empty `outputs/relic-icon-cache/` directory. `docs/index.html` is **not**
committed: the Pages workflow builds it from `app/` plus the tracked inputs on
every push. Other files under `outputs/` (the built local HTML, downloaded icon
files, and your collection) are generated or user data and stay local. `data/`
(local SQLite database used only by `relic_app_server.py`) and `work/` are
local-only as well.

Two **local-only tools** are kept on disk but not tracked (they are not needed
in CI or Cloud Run): `relic_app_server.py` (local SQLite dev server) and
`prepare_element_icons.py` (one-off element-icon generator with local paths).
A fresh clone does not contain them; copy them from a local checkout if needed.

## Pipeline

1. Fetch and normalize the relic data:

```bash
python scraper_relics.py --level 16 --stars 0
```

This writes:

- `outputs/relics.json` — normalized records used by the app and importer;
- `outputs/relics.csv` — flat export;
- `outputs/relics-source.json` — full raw snapshot, including curves and star
  tables.
- `outputs/set-bonuses.json` — all sets with their decoded complete/3-star/
  awakened bonuses and formatted values.

2. Build the single-file app:

```bash
python build_relics_app.py
```

This writes `outputs/relics-app.html` (local version) and `docs/index.html`
(the GitHub Pages copy). By default the app includes every series pool
(1,379 relics, 17 pullable series across eight maps) plus relics without a
series. Use `--max-pool N` to build a smaller page with series pools `<= N`
only; `--all-pools` is an alias for the default.

The local page uses cached icons from `outputs/relic-icon-cache/` and falls
back to the Purrwikimania URL. The Pages copy always uses the remote URL,
so it works without any generated files in `outputs/`.

3. Start the local server (a local-only tool, not tracked in the repo):

```bash
python relic_app_server.py
# or: python relic_app_server.py --port 9000
```

Open <http://127.0.0.1:8765/relics-app.html>.

The collection is stored in `outputs/collection.json` and mirrored in browser
localStorage. `outputs/collection.json` is user data and is ignored by git.

## GitHub Pages

`docs/index.html` stays a self-contained static page: relic data, the pull
advisor, and a browser fallback recognizer are embedded. Guests keep their
collection in `localStorage`. When the page is built with
`PUBLIC_API_ORIGIN=<Cloud Run URL>`, it additionally offers Discord sign-in,
server-side collection sync, and exact Python screenshot recognition.

Publishing:

1. In the GitHub repo, open **Settings → Pages → Build and deployment** and set
   **Source** to **GitHub Actions**. The workflow
   `.github/workflows/deploy-pages.yml` builds `docs/index.html` (via
   `python build_relics_app.py`) and deploys `docs/` on every push to `main`.
2. The site will be at <https://zamerel.github.io/ZamSxSRelicPlanner/>.
3. Optional: add a repository **secret** `PUBLIC_API_ORIGIN` set to the Cloud Run
   URL so the Pages build enables Discord login, server sync and exact screenshot
   recognition. Without it the page is built same-origin (guest/local mode).

`docs/index.html` is a generated artifact and is not committed. After changing
the scraper output or the app, push to `main`; CI rebuilds and redeploys. The
Cloud Run deploy script still rebuilds the page locally with the correct API URL.

## Cloud Run API on Google Cloud free tier

There is one backend now: `cloud_server.py` on Cloud Run. It handles Discord
OAuth, per-user collections in **Firestore**, and the exact Python/SIFT
screenshot importer. GitHub Pages talks to it cross-origin with CORS and a
Bearer token fallback. The old Worker, Render and Fly files and the second
`PUBLIC_PYTHON_API_ORIGIN` variable have been removed.

```text
GitHub Pages  --CORS + Bearer-->  Cloud Run API
  docs/index.html                  ├─ /api/auth/*            -> Discord + Firestore
                                   ├─ /api/collection        -> Firestore
                                   └─ /api/import-screenshot -> import_relics_from_screenshot.py
                                          ↑
                                   Secret Manager -> Discord credentials
```

Google Cloud's Always Free tier still requires a billing account; the Free
Trial also requires a card for verification but has no charge. The deployment
script keeps usage inside the free limits: `min-instances=0`, `max-instances=5`,
request-based billing, startup CPU boost, a 600 s request timeout, and no
keep-alive cron. A cold start is typically a few seconds; there is no paid
always-warm instance. Screenshot imports are serialized in the browser, so one
tab never sends more than one CPU-heavy request at a time; the extra instances
leave room for other tabs/users.

### One-time setup

From PowerShell in the project root, with `gcloud` installed and logged in:

```powershell
$Project = "your-gcp-project-id"
.\scripts\setup-gcp.ps1 -ProjectId $Project
```

The script is idempotent — rerunning it after a partial failure is safe. It
enables the APIs, creates the Firestore database and a dedicated service
account, and grants it Firestore and Secret Manager access. It also grants
`roles/run.builder` to the Compute Engine default service account used by
Cloud Build for source deploys, plus the deployer roles required by
`gcloud run deploy --source`. IAM changes can take a few minutes to propagate.
It then creates these secrets:

- `relic-discord-client-id`
- `relic-discord-client-secret`
- `relic-discord-redirect-uri` (a placeholder is fine; deploy updates it)

Use the **existing Discord application** — no new one is needed. Copy its
Client ID and Client Secret from <https://discord.com/developers/applications>.
Wrangler cannot read back the old Cloudflare secrets, so enter them once here.
You can either export them first:

```powershell
$env:DISCORD_CLIENT_ID = "existing-client-id"
$env:DISCORD_CLIENT_SECRET = "existing-client-secret"
.\scripts\setup-gcp.ps1 -ProjectId $Project
```

or let the script prompt for them. Secrets are written to Secret Manager via a
temporary file and never printed or committed. Existing secrets are left
untouched unless you set the matching environment variable.

Keep the old redirect URI if you want, and later just **add** the new Cloud Run
callback URL to the same Discord application.

### Deploy

```powershell
.\scripts\deploy-gcp.ps1 -ProjectId $Project
```

The script:

1. builds and deploys the container from `Dockerfile`;
2. reads the resulting `https://<service>.a.run.app` URL;
3. writes `<URL>/api/auth/callback` into the redirect secret and redeploys;
4. rebuilds `docs/index.html` with that URL as the single API origin.

Register the printed **Discord redirect URL** in the Discord Developer Portal,
commit the regenerated `docs/index.html`, and push it to `main`. The first
deploy works for screenshots immediately; Discord login starts working once the
redirect URI is registered.

Firestore stores `users/{discord_id}`, `sessions/{token}`, and
`collections/{discord_id}`. No schema file is needed. Guests are not written to
Firestore; only signed-in users get a server collection.

On the page, **Sign in with Discord** starts OAuth. After the redirect the
collection and the unlock selector are loaded from Firestore, and every change
is saved there. Signing out switches back to browser-only storage. Sessions are
HttpOnly cookies; the Discord access token is never stored. Writes additionally
require an allowlisted `Origin` and the `X-Requested-With` header (both sent
automatically by the app).

Browsers increasingly block third-party cookies, so the callback also returns
the session token in the URL fragment (`#relic-session=...`). The page moves it
into `sessionStorage` and sends it as an `Authorization: Bearer` header on every
API call. The Cloud Run API accepts either that header or the cookie, including
on logout. Fragment values are never sent in HTTP requests, and
`history.replaceState` removes them from the address bar.

Screenshot recognition uses the exact Python importer on Cloud Run. The icon
cache is baked into the container image (and prefetched at build time if the
local cache is empty), so a cold start does not download 1200+ icons. If the API
is unreachable, the page falls back to the embedded browser recognizer
(OpenCV.js + ORB). The local `relic_app_server.py` still offers the same APIs
when developing on `localhost`.

CORS accepts the GitHub Pages origin plus localhost by default. Override with
`ALLOWED_ORIGINS` if the Pages URL changes. `PUBLIC_ORIGIN` must be the Cloud Run
URL; it is used as the safe OAuth redirect target and added to the allowlist.

## Series unlock

Series unlock in the game in a fixed order: Verdantglade, Cinder Ridge,
Aqualis, Loong Haven (Celestial Crafts, Ethereal Oracle), Aethyris (Aurora
Pact, Starfall Covenant, Gloomlit Tenet), Harpadia (Jocular Feast, Absurd
Comedy, Wondrous Musing), Ignis (Frostfire Waltz, Frostfire Rhapsody,
Equilibrium Axiom), Aeperis (Prismatic Radiance, Everlasting Covenant,
Hallowed Verses). Within a map the order follows the series pool id.

The **Unlocked through** selector on the page picks the last available
series. There are 17 options — one per series — each prefixed with its unlock
stage: `S1` for Verdantglade, Cinder Ridge and Aqualis, `S2` for Loong Haven,
`S3` for Aethyris, `S4` for Harpadia, `S5` for Ignis and `S6` for Aeperis.
All series are unlocked by default. Later series stay visible but locked, and
are excluded from the relic list and from Pull advisor recommendations. The
choice is saved in browser localStorage and, when signed in, together with the
collection on the server.

## Pull advisor

The page has a **Pull advisor** panel (collapsed by default) that shows, for
each pull rarity (Rare/Epic/Legendary/Mythic), the five best series to spend it
on. It recalculates live from your collection, works offline (also from
`file://`), and clicking a series opens it. The score is the expected power
gained per pull, including the shared per-rarity pity, set bonuses and awaken
with universal fragments.

The page needs `outputs/relics-source.json` and `outputs/set-bonuses.json`
(both written by `scraper_relics.py`) when it is built; power values are
precomputed by `pull_advisor.py` and embedded together with the engine
`advisor.js`. Rebuild with `python build_relics_app.py` after scraping.

Terminal version (reads `outputs/collection.json`):
`python pull_advisor.py [--top 5] [--max-pool N] [--sets]`; `--max-pool`
defaults to all series, and `--sets` prints how much power set bonuses give
compared with the relics of the set.

Power model: every relic of a quality is worth the same,
`power(quality, stars) = RELIC_VALUE[quality] * (1 + 0.2 * stars)` for 0-5
stars (`RELIC_VALUE` defaults to the crafting cost in fragments). Star growth
is read from standard combat stats only: elemental damage lines (+10%/star)
and reward/HangUp properties are ignored. Awaken doubles the 5-star value, so
`power(quality, 6) = 4 * RELIC_VALUE[quality]` (+100% over 5 stars);
`python pull_advisor.py --stars` prints the tables next to the model. A set
bonus stat is not a share of a relic: it is a fixed number added to the
character's own stats (Speed +1.2%, Crit DMG +5%, ...). What a stat is worth is
worked out from the relics: every relic of a quality, and so its variable stat
line, is worth the same, so the size of a stat line on a relic of that quality
(level 16, 0 stars) is what one line is worth (Mythic: DMG Boost 2.5% = Crit
Rate 5% = Crit DMG 7.5% = ATK% 12.5% = ...). Sizes of the qualities differ by
one factor, so stats that a quality does not carry (Rare has only flat stats)
are sized from the others, and a bonus stat that no relic carries (Heal Boost)
takes the size of the stat with the same value in the same bonus. A bonus is
worth `value / line size` lines, one line being `RELIC_VALUE[quality]` (a relic
is worth its one variable stat line; the elemental line is identical on every
relic of a quality). No other constants. `python pull_advisor.py --stats`
prints the sizes. Relics without a series cannot be pulled and are never
recommended. Model details and assumptions are in the `pull_advisor.py`
docstring. Tests: `python tests/test_pull_advisor.py` (includes a check that
`advisor.js` and `pull_advisor.py` agree; needs node).

## Screenshot import

Use **Choose screenshot**, **Paste screenshot**, or Ctrl+V. Select the
screenshot's element in the **Screenshot element** dropdown before importing;
the importer only matches relics of that element.

With a Cloud Run API configured, GitHub Pages sends screenshots to
`POST /api/import-screenshot`; the Python importer detects cards, rarity, and
star counts with SIFT and uses the icon cache baked into the image. There is no
browser-side recognizer: if the API request fails, the page shows the error
instead of running a slower local fallback. The same Python importer is used by
the local server, where missing icons go into `outputs/relic-icon-cache/`.

The page sends only one import request at a time and queues further screenshots
locally (`Waiting…`). If Cloud Run is briefly saturated it answers 429 without
CORS headers; the browser reports a generic network error, which the UI shows as
`API is busy or temporarily unavailable. Try again in a moment.`

## Project layout

| Path | Purpose |
|---|---|
| `scraper_relics.py` | Fetches and normalizes relic data. |
| `build_relics_app.py` | Assembles `app/` + `advisor.js` + data into `outputs/relics-app.html` and `docs/index.html`; `PUBLIC_API_ORIGIN` enables server sync. |
| `app/` | Page source: `index.template.html`, `style.css`, `app.js` (assembled by `build_relics_app.py`). |
| `advisor.js` | In-page pull advisor engine, inlined by `build_relics_app.py`. |
| `docs/index.html` | Generated GitHub Pages app (built in CI, not committed). |
| `cloud_server.py` | Cloud Run API: Discord OAuth, Firestore collections, and screenshot import. |
| `relic_app_server.py` | Local all-in-one server: app, collection/import APIs, Discord OAuth + SQLite (**local-only, not tracked**). |
| `relic_common.py` | Shared, pure helpers (origins, cookies, timestamps, normalisation) used by both servers. |
| `scripts/setup-gcp.ps1` | One-time GCP setup: APIs, Firestore, service account, secret checks. |
| `scripts/deploy-gcp.ps1` | Builds/deploys Cloud Run, updates the OAuth secret, rebuilds Pages. |
| `.github/workflows/deploy-pages.yml` | Builds `docs/index.html` and deploys `docs/` to GitHub Pages on pushes to `main`. |
| `.github/workflows/tests.yml` | Runs the pull-advisor and importer regression tests (plus advisory lint). |
| `pull_advisor.py` | Power model, terminal advisor, and the data embedded in the app. |
| `import_relics_from_screenshot.py` | OpenCV screenshot recognition. |
| `prepare_element_icons.py` | One-off element-icon generator; accepts `--source-dir` and `--output` (**local-only, not tracked**). |
| `pyproject.toml` | Project metadata, dependencies and `ruff`/`mypy` configuration. |
| `.env.example` | Template for Discord OAuth, CORS, cookie, API origin, and server settings. |
| `Dockerfile`, `.dockerignore` | Cloud Run image with the exact importer and pre-fetched icon cache. |
| `data/` | Server-side SQLite user database for local runs (ignored by git). |
| `outputs/` | Generated data and icon cache; `relics.json`, `relics-source.json`, `set-bonuses.json` and `element-icons/*.png` are tracked build inputs, everything else is local-only. |
| `work/` | Local reference material from the source site (saved page, JS, screenshots). Not used at runtime and ignored by git. |
| `tests/` | Regression tests; `test-results.json` (fast mode) and `test-results.exact.json` (original full-resolution mode) are the importer baselines. |
| `tests/fixtures/` | Screenshot fixtures for the importer regression tests. |

Run the regression tests after generating `outputs/relics.json`:

```bash
python tests/run_tests.py            # default (fast) mode, baseline: tests/test-results.json
python tests/run_tests.py --exact    # full-resolution pre-screening, baseline: tests/test-results.exact.json
python tests/run_tests.py --update   # rewrite the baseline of the selected mode
```

Importer speed settings (environment variables, all optional):

| Variable | Default | Effect |
| --- | --- | --- |
| `RELIC_PRESCREEN_SCALE` | `0.5` | Candidates are pre-screened on images shrunk by this factor, then the shortlist gets the full-resolution score. `1` restores the original full-resolution shortlist. |
| `RELIC_PRESCREEN_SHORTLIST` | `32` | Shortlist size when pre-screening below full resolution (the original shortlist is 24). |
| `RELIC_WORKERS` | CPUs available, max 4 | Threads used to score slots in parallel; the output does not depend on it. |

The regression tests need the icons in `outputs/relic-icon-cache/`; the
importer downloads any missing ones on first use (this can take a moment on a
fresh clone).

## Fixtures

- `tests/fixtures/light-collection.png` — 880x644 Light collection screenshot
  with 12 Orange relics (3 at 1 star, 9 at 0 stars).
- `tests/test-results.json` — importer baseline for the default fast mode;
  regenerate it with `python tests/run_tests.py --update` after an intentional
  importer change.
- `tests/test-results.exact.json` — baseline of the original full-resolution
  shortlist (`--exact`); it must keep passing unchanged.

## Attribution

Relic data and icons come from the unofficial fan site
[Purrwikimania](https://www.purrwikimania.com/relics). This is an unofficial
personal tool released into the public domain (see `LICENSE`); it makes no claim
of ownership over that data. Keep the attribution link if you share the app.
