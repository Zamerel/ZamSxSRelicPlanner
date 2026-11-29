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

Only the source scripts, `requirements.txt`, this README, and the tests with
their fixtures are tracked. Everything under `outputs/` (scraped data, built
HTML, element icons, downloaded icon cache, and your collection) is generated
or user data and stays local; a fresh clone contains just `outputs/.gitkeep`.
`work/` (reference material), `dark-icons.zip` (a generated icon package), and
`*.current.py` / `*.current.json` snapshots are local-only as well.

## Pipeline

1. Fetch and normalize the relic data:

```bash
python scraper_relics.py --level 1 --stars 0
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

By default the app includes series pools `<= 53` (Verdantglade through
Aethyris) plus relics without a series: 659 of the 1,379 relics. Use
`--all-pools` to include everything, or `--max-pool N` to change the cutoff.

Cached icons in `outputs/relic-icon-cache/` are referenced locally; missing
icons fall back to the Purrwikimania URL.

3. Start the local server:

```bash
python relic_app_server.py
# or: python relic_app_server.py --port 9000
```

Open <http://127.0.0.1:8765/relics-app.html>.

The collection is stored in `outputs/collection.json` and mirrored in browser
localStorage. `outputs/collection.json` is user data and is ignored by git.

## Pull advisor

The page has a **Pull advisor** panel (collapsed by default) that shows, for each pull rarity (Rare/Epic/Legendary/Mythic), the five best series to spend it on. It recalculates live from your collection, works offline (also from `file://`), and clicking a series opens it. The score is the expected power gained per pull, including the shared per-rarity pity, set bonuses and awaken with universal fragments.

The page needs `outputs/relics-source.json` and `outputs/set-bonuses.json` (both written by `scraper_relics.py`) when it is built; power values are precomputed by `pull_advisor.py` and embedded together with the engine `advisor.js`. Rebuild with `python build_relics_app.py` after scraping.

Terminal version (reads `outputs/collection.json`): `python pull_advisor.py [--top 5] [--max-pool 53] [--sets]`; `--sets` prints how much power set bonuses give compared with the relics of the set.

Power model: every relic of a quality is worth the same, `power(quality, stars) = RELIC_VALUE[quality] * (1 + 0.2 * stars)` for 0-5 stars (`RELIC_VALUE` defaults to the crafting cost in fragments), and awaken adds more than a normal star (calibrated from the game's star tables; `python pull_advisor.py --stars` prints the tables next to the model). A set bonus is a percentage of the power of a relic of the set's quality: `bonus = stat value / 10000 * RELIC_VALUE[quality]`. Relics without a series cannot be pulled and are never recommended. Model details and assumptions are in the `pull_advisor.py` docstring. Tests: `python tests/test_pull_advisor.py` (includes a check that `advisor.js` and `pull_advisor.py` agree; needs node).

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
| `build_relics_app.py` | Generates `outputs/relics-app.html`. |
| `relic_app_server.py` | Serves the app and collection/import APIs on localhost. |
| `import_relics_from_screenshot.py` | OpenCV screenshot recognition. |
| `prepare_element_icons.py` | One-off element-icon generator; accepts `--source-dir` and `--output`. |
| `outputs/` | Generated data, app, collection, and icon cache (local only; only `.gitkeep` is tracked). |
| `work/` | Local reference material from the source site (saved page, JS, screenshots). Not used at runtime and ignored by git. |
| `tests/fixtures/` | Screenshot fixtures and expected importer output for regression tests. |

Run the regression tests after generating `outputs/relics.json`:

```bash
python tests/run_tests.py
```

Dark-element cases need the Dark icons in `outputs/relic-icon-cache/`; the
importer downloads them on first use.

## Fixtures

- `tests/fixtures/light-collection.png` — 880x644 Light collection screenshot
  with 12 Orange relics (3 at 1 star, 9 at 0 stars).
- `tests/fixtures/expected-light.json` — debug output for that screenshot.

## Attribution

Relic data, icons, and the reference calculator belong to
[Purrwikimania](https://www.purrwikimania.com/relics). This is a personal local
tool; keep the attribution link if you share it.
