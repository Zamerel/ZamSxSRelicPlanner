# Relics — Sword x Staff reference

A small tool for browsing Sword x Staff relics, tracking the ones you own, and
adding relics from a collection screenshot. Data comes from the unofficial fan
site [Purrwikimania](https://www.purrwikimania.com/relics).

## Requirements

- Python 3.11+
- `numpy`, `opencv-python-headless` and `Pillow` (only for screenshot recognition)

```bash
python -m pip install -r requirements.txt
```

Everything else uses the Python standard library. `cloud_server.py` also needs
`google-cloud-firestore`. Lint and type-check settings are in `pyproject.toml`
(`ruff`, `mypy`); install them with `python -m pip install -e .[dev]`.

Run all commands from the project root.

## Quick start (local)

1. Download the relic data:

   ```bash
   python scraper_relics.py --level 16 --stars 0
   ```

   This writes `outputs/relics.json`, `relics.csv`, `relics-source.json` and
   `set-bonuses.json`.

2. Build the page:

   ```bash
   python build_relics_app.py
   ```

   This writes `outputs/relics-app.html` (local) and `docs/index.html` (for
   GitHub Pages). Use `--max-pool N` to include only series up to `N`.

3. Start the local server (local-only tool, not tracked in the repo):

   ```bash
   python relic_app_server.py
   ```

   Open <http://127.0.0.1:8765/relics-app.html>. Your collection is saved in
   `outputs/collection.json` and in the browser.

## GitHub Pages

`docs/index.html` is a self-contained static page. Guests keep their collection
in the browser. If you build it with `PUBLIC_API_ORIGIN=<Cloud Run URL>`, it also
offers Discord login, server sync and exact screenshot recognition.

To publish:

1. In the GitHub repo, open **Settings → Pages → Build and deployment** and set
   **Source** to **GitHub Actions**.
2. The workflow `.github/workflows/deploy-pages.yml` builds `docs/index.html`
   and deploys `docs/` on every push to `main`.
3. Optional: add a repository **secret** `PUBLIC_API_ORIGIN` with the Cloud Run
   URL to enable login, sync and recognition. Without it the page works in
   guest/local mode.

`docs/index.html` is generated in CI and is not committed.

## Cloud Run API (optional backend)

`cloud_server.py` runs on Google Cloud Run. It handles Discord login, per-user
collections in Firestore, and screenshot recognition.

```text
GitHub Pages  --CORS + Bearer-->  Cloud Run API
  docs/index.html                  ├─ /api/auth/*            -> Discord + Firestore
                                   ├─ /api/collection        -> Firestore
                                   └─ /api/import-screenshot -> import_relics_from_screenshot.py
```

The deploy script stays within the free tier (`min-instances=0`,
`max-instances=5`, `concurrency=4`, 600 s timeout). Cold starts take a few
seconds.

### One-time setup

With `gcloud` installed and logged in, from PowerShell:

```powershell
$Project = "your-gcp-project-id"
.\scripts\setup-gcp.ps1 -ProjectId $Project
```

The script enables the APIs, creates the Firestore database and a service
account, and stores three secrets: `relic-discord-client-id`,
`relic-discord-client-secret`, `relic-discord-redirect-uri`. Use your existing
Discord application; copy the Client ID and Secret from
<https://discord.com/developers/applications>. You can export them first:

```powershell
$env:DISCORD_CLIENT_ID = "existing-client-id"
$env:DISCORD_CLIENT_SECRET = "existing-client-secret"
.\scripts\setup-gcp.ps1 -ProjectId $Project
```

or let the script ask for them. Secrets are never printed or committed.

### Deploy

```powershell
.\scripts\deploy-gcp.ps1 -ProjectId $Project
```

This builds and deploys the container, writes `<URL>/api/auth/callback` into the
redirect secret, and rebuilds the page with that URL. Register the printed
redirect URL in the Discord Developer Portal. Screenshot recognition works
immediately; Discord login starts working once the redirect URI is registered.

CORS allows the GitHub Pages origin and localhost by default. Override with
`ALLOWED_ORIGINS`. `PUBLIC_ORIGIN` must be the Cloud Run URL.

## Screenshot import

Use **Choose screenshot**, **Paste screenshot**, or Ctrl+V. Pick the screenshot's
element first; the importer only matches relics of that element.

Screenshots are recognized in parallel, so several can run at once without
waiting for each other. If a request fails, that screenshot is retried up to 3
times (1 s, 2 s, 4 s); after that the error is shown. If Cloud Run is briefly
busy it returns 429 and the page shows
`API is busy or temporarily unavailable. Try again in a moment.`

## Pull advisor

The **Pull advisor** panel (collapsed by default) shows the five best series for
each pull rarity, based on your collection. It works offline and updates live.
The score is the expected power gained per pull, including pity, set bonuses and
awakening.

The page needs `outputs/relics-source.json` and `outputs/set-bonuses.json` at
build time. Power values are computed by `pull_advisor.py` and embedded with the
engine `advisor.js`.

Terminal version (reads `outputs/collection.json`):

```bash
python pull_advisor.py [--top 5] [--max-pool N] [--sets]
```

Model details are in the `pull_advisor.py` docstring. Tests:
`python tests/test_pull_advisor.py` (also checks that `advisor.js` and
`pull_advisor.py` agree; needs Node).

## Tests

```bash
python tests/run_tests.py            # fast mode, baseline: tests/test-results.json
python tests/run_tests.py --exact    # full-resolution mode, baseline: tests/test-results.exact.json
python tests/run_tests.py --update   # rewrite the baseline of the selected mode
```

The tests need the icons in `outputs/relic-icon-cache/`; the importer downloads
missing ones on first use.

## Project layout

| Path | Purpose |
|---|---|
| `scraper_relics.py` | Downloads and normalizes relic data. |
| `build_relics_app.py` | Builds `outputs/relics-app.html` and `docs/index.html` from `app/` and the data. |
| `app/` | Page source: `index.template.html`, `style.css`, `app.js`. |
| `advisor.js` | Pull advisor engine used in the page. |
| `cloud_server.py` | Cloud Run API: Discord login, Firestore collections, screenshot import. |
| `relic_common.py` | Shared helpers used by both servers. |
| `relic_app_server.py` | Local server with SQLite (**local-only, not tracked**). |
| `pull_advisor.py` | Power model and terminal advisor. |
| `import_relics_from_screenshot.py` | Screenshot recognition with OpenCV. |
| `prepare_element_icons.py` | One-off element-icon generator (**local-only, not tracked**). |
| `scripts/setup-gcp.ps1` | One-time Google Cloud setup. |
| `scripts/deploy-gcp.ps1` | Deploys Cloud Run and rebuilds the page. |
| `.github/workflows/` | Pages deploy and test workflows. |
| `pyproject.toml` | Project metadata and `ruff`/`mypy` settings. |
| `.env.example` | Template for server settings. |
| `Dockerfile`, `.dockerignore` | Cloud Run image. |
| `docs/index.html` | Generated Pages page (built in CI, not committed). |
| `outputs/` | Generated data; `relics.json`, `relics-source.json`, `set-bonuses.json` and `element-icons/*.png` are tracked inputs. |
| `tests/` | Regression tests and screenshot fixtures. |
| `data/`, `work/` | Local-only data and reference material (ignored by git). |

## License

Released into the public domain (Unlicense/CC0); see `LICENSE`. Relic data and
icons come from the unofficial Purrwikimania site and are not owned by this
project. Keep the attribution link if you share the app.