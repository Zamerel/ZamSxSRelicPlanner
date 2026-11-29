# Relics — local Sword x Staff reference

A small local toolkit for browsing Sword x Staff relics, tracking an owned
collection, and importing owned relics from a collection screenshot.

Data comes from [Purrwikimania](https://www.purrwikimania.com/relics). The app
credits the source and links back to it.

## Requirements

- Python 3.11+
- `numpy`, `opencv-python`, and `Pillow` only for the screenshot importer and
  the one-off element-icon helper:

```bash
python -m pip install -r requirements.txt
```

The scraper, build script, and local server use the Python standard library
only.

Run every command from the project root; the scripts use paths relative to it.

## What is in git

Only the source scripts, `requirements.txt`, this README, `docs/index.html`
(the published static page), the Pages workflow, and the tests with their
fixtures are tracked. Everything under `outputs/` (scraped data, built HTML,
element icons, downloaded icon cache, and your collection) is generated or
user data and stays local; a fresh clone contains just `outputs/.gitkeep`.
`work/` (reference material) and `*.current.py` / `*.current.json`
snapshots are local-only as well.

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

3. Start the local server:

```bash
python relic_app_server.py
# or: python relic_app_server.py --port 9000
```

Open <http://127.0.0.1:8765/relics-app.html>.

The collection is stored in `outputs/collection.json` and mirrored in browser
localStorage. `outputs/collection.json` is user data and is ignored by git.

## GitHub Pages

`docs/index.html` is a self-contained static page: relic data and the pull
advisor are embedded, so it works without a backend. Without
`PUBLIC_API_ORIGIN`, the collection is kept in browser localStorage only and
screenshot recognition is disabled; loading an already recognized JSON export
still works. With a configured backend, the page offers Discord sign-in and
server-side sync (see below).

Publishing:

1. Commit and push `docs/index.html` to `main`.
2. In the GitHub repo, open **Settings → Pages → Build and deployment** and set
   **Source** to **GitHub Actions**. The workflow
   `.github/workflows/deploy-pages.yml` deploys `docs/` on every push to `main`.
3. The site will be at <https://zamerel.github.io/ZamSxSRelicPlanner/>.

Alternatively set **Source** to **Deploy from a branch**, then choose `main`
and `/docs`.

After changing scraper output or the app, run `python build_relics_app.py`
again and commit the regenerated `docs/index.html`.

## Terms and privacy

`docs/terms.html` and `docs/privacy.html` are published next to the app and
linked from its footer. They describe browser-only storage, optional Discord
account data, temporary screenshot processing, and the hosting providers.
Those URLs are also entered in the Discord application settings. Update the
pages whenever the data flows change, then commit and push.

## Discord account sync

`relic_app_server.py` can also run as a public OAuth2 backend. It stores one
SQLite row per Discord user (`users`, `sessions`, `collections`); anonymous
visitors keep using localStorage / `outputs/collection.json` as before.

Setup with Fly.io (chosen default):

1. In the Discord Developer Portal create an application, add this OAuth2
   redirect URL and save it:

   ```text
   https://zamsxs-relic-backend.fly.dev/api/auth/callback
   ```

   Copy the Client ID and Client Secret. The app only requests `identify`.
   In the application settings, fill in the policy URLs with:

   ```text
   https://zamerel.github.io/ZamSxSRelicPlanner/terms.html
   https://zamerel.github.io/ZamSxSRelicPlanner/privacy.html
   ```
2. Install [flyctl](https://fly.io/docs/flyctl/install/) and log in with
   `fly auth login` (or `fly login` in newer versions). On Windows the name
   `fly` can resolve to another tool (e.g. Concourse CI); check with
   `Get-Command fly, flyctl` and use `flyctl` or the full path
   `%USERPROFILE%\.fly\bin\flyctl.exe` instead. Then, from the project root:

   ```bash
   fly apps create zamsxs-relic-backend
   fly volumes create relic_data --region fra --size 1
   fly secrets set \
     DISCORD_CLIENT_ID=YOUR_CLIENT_ID \
     DISCORD_CLIENT_SECRET=YOUR_CLIENT_SECRET \
     DISCORD_REDIRECT_URI=https://zamsxs-relic-backend.fly.dev/api/auth/callback
   fly deploy
   ```

   The Docker build needs `outputs/relics.json` (generated by
   `scraper_relics.py`), so deploy from your working copy. `fly.toml` and
   `Dockerfile` mount the `relic_data` volume at `/data`, so
   `/data/relic-users.db` survives deploys and restarts. The
   backend URL is `https://zamsxs-relic-backend.fly.dev`. If you choose a
   different app name, update `app` and `PUBLIC_ORIGIN` in `fly.toml` and the
   redirect URI in both Discord and `fly secrets`, then redeploy.

   Fly requires a card: on a trial account without one the machine is stopped
   after about 5 minutes, and the app shows `Server sync unavailable`. Add a
   card at <https://fly.io/trial> to keep it running. This 256 MB machine plus
   1 GB volume costs about $2.34/month and fits inside the $5 monthly usage
   credit (check current pricing). For a different host, use the variables in
   `.env.example` instead of `fly.toml`.
3. Build the Pages page with that same backend URL:

   ```bash
   PUBLIC_API_ORIGIN=https://zamsxs-relic-backend.fly.dev python build_relics_app.py
   ```

   On Windows PowerShell:

   ```powershell
   $env:PUBLIC_API_ORIGIN = "https://zamsxs-relic-backend.fly.dev"
   python build_relics_app.py
   ```

4. Commit the regenerated `docs/index.html` and push to `main`; the Pages
   workflow publishes it.

On the page, **Sign in with Discord** starts OAuth. After the redirect the
collection and the unlock selector are loaded from the server, and every
change is saved there. Signing out switches back to browser-only storage.
Sessions are HttpOnly cookies; the Discord access token is never stored.
Writes additionally require an allowlisted `Origin` and the `X-Requested-With`
header (both sent automatically by the app), which blocks cross-site requests.

Keep `DISCORD_CLIENT_SECRET` out of git (via `fly secrets` or an ignored `.env`)
and back up the SQLite database from the `relic_data` volume.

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
stars (`RELIC_VALUE` defaults to the crafting cost in fragments), and awaken
adds more than a normal star (calibrated from the game's star tables;
`python pull_advisor.py --stars` prints the tables next to the model). A set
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

The importer detects cards, rarity, and star counts, then matches icons using
template matching, edge/color signals, and SIFT. It downloads missing icons into
`outputs/relic-icon-cache/` on first use.

## Project layout

| Path | Purpose |
|---|---|
| `scraper_relics.py` | Fetches and normalizes relic data. |
| `build_relics_app.py` | Generates `outputs/relics-app.html` and `docs/index.html`; `PUBLIC_API_ORIGIN` enables server sync. |
| `advisor.js` | In-page pull advisor engine, inlined by `build_relics_app.py`. |
| `docs/index.html` | Published static GitHub Pages app (tracked build artifact). |
| `docs/terms.html`, `docs/privacy.html` | Published terms of service and privacy policy, linked from the app footer. |
| `.github/workflows/deploy-pages.yml` | Deploys `docs/` to GitHub Pages on pushes to `main`. |
| `pull_advisor.py` | Power model, terminal advisor, and the data embedded in the app. |
| `relic_app_server.py` | Serves the app, collection/import APIs, and optional Discord OAuth + SQLite accounts. |
| `import_relics_from_screenshot.py` | OpenCV screenshot recognition. |
| `prepare_element_icons.py` | One-off element-icon generator; accepts `--source-dir` and `--output`. |
| `.env.example` | Template for Discord OAuth, CORS, cookie and database settings. |
| `Dockerfile`, `fly.toml`, `.dockerignore` | Fly.io deployment of the OAuth backend with a persistent `/data` volume. |
| `data/` | Server-side SQLite user database for local runs (ignored by git). |
| `outputs/` | Generated data, app, collection, and icon cache (local only; only `.gitkeep` is tracked). |
| `work/` | Local reference material from the source site (saved page, JS, screenshots). Not used at runtime and ignored by git. |
| `tests/` | Regression tests; `test-results.json` is the importer baseline. |
| `tests/fixtures/` | Screenshot fixtures for the importer regression tests. |

Run the regression tests after generating `outputs/relics.json`:

```bash
python tests/run_tests.py
```

The regression tests need the icons in `outputs/relic-icon-cache/`; the
importer downloads any missing ones on first use (this can take a moment on a
fresh clone).

## Fixtures

- `tests/fixtures/light-collection.png` — 880x644 Light collection screenshot
  with 12 Orange relics (3 at 1 star, 9 at 0 stars).
- `tests/test-results.json` — importer baseline for every fixture listed in
  `tests/run_tests.py`; regenerate it after an intentional importer change.

## Attribution

Relic data, icons, and the reference calculator belong to
[Purrwikimania](https://www.purrwikimania.com/relics). This is a personal local
tool; keep the attribution link if you share it.
