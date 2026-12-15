# Relics — Sword x Staff planner

A web app for Sword x Staff players. Browse relics, track the ones you own and
get pull recommendations. All game data is scraped from the site where the game
runs (the unofficial [Purrwikimania](https://www.purrwikimania.com/relics)).

The app is hosted online. The backend is required: it provides Discord login,
saved collections and screenshot recognition. There is no local-only mode.

## Using the app

1. Open the site: <https://zamerel.github.io/ZamSxSRelicPlanner/>.
2. Sign in with Discord to save your collection. Without signing in you can still
   browse, but your collection stays in the browser only.
3. Browse by **series** or **element**, and switch between **Owned** and
   **Unowned** relics.
4. Click **Add** on a relic to mark it owned. Use **+ / −** to change its stars
   (0–6), or **Remove** to drop it. Owned relics also show a **Shards** field with
   the number of shard pieces you have for that relic.
5. Use **Unlocked through** to mark how far you are in the game. Later series stay
   visible but locked and are left out of recommendations.
6. Open **Pull advisor** for the best series to spend each pull rarity on.
7. Add owned relics from a screenshot with **Choose screenshot**, **Paste
   screenshot** or Ctrl+V. Pick the element first; only relics of that element are
   matched. Screenshots are recognized in parallel; a failed one is retried up to
   3 times.
8. Or import a whole snapshot from the memory extractor with **Load recognized
   relics** (see below).

## Pull advisor

The **Pull advisor** shows the five best series for each pull rarity, based on your
collection. It works offline and updates live. Recommendations use **level 16**
relic stats. The score is the expected power gained per pull, including pity, set
bonuses and awakening.

Open **Stat weights** inside the advisor to group relic stats and give each group a
weight from 0 to 10. Unassigned stats count as 1.0, and equal weights keep the
default ranking. A weight of 0 ignores the group. Stat groups are stored in the
browser only.

Owned shards are part of the model: they pay the next crafting/star upgrades of
that relic first, so only the remaining cost counts. Spare shards can be converted
to universal fragments for the awakening step (3 shards = 1 universal fragment).

## Importing a game snapshot

[`extractor/relic_tool.py`](extractor/relic_tool.py) reads your relics from the game
process memory (root/ADB required; no save files, no UI) and writes
`relics_<PlayerId>_app.json` next to its CSV/JSON:

```json
{"player_id": 700340600087, "owned": {"<relic id>": 3}, "shards": {"<relic id>": 15}}
```

Use **Load recognized relics** and pick that file. The preview lists the star and
shard change for every relic; untick rows you want to keep, then **Apply changes**.
Relics that are not in the file keep their current state. The same button still
accepts a screenshot-recognition JSON file.

The extractor is a standalone, standard-library-only tool and doubles as the
`SxS_Relic_Extractor` zip for players who do not clone this repository; see
`extractor/README.md` for setup, options and troubleshooting.

## Screenshot import

Pick the screenshot's element, then add the image. The Python importer detects
cards, rarity and star counts. Several screenshots can be recognized at the same
time. If Cloud Run is briefly busy it returns 429 and the page shows
`API is busy or temporarily unavailable. Try again in a moment.`

## Project layout

| Path | Purpose |
|---|---|
| `app/` | Page source: `index.template.html`, `style.css`, `app.js`. |
| `build_relics_app.py` | Builds `docs/index.html` (published) and `outputs/relics-app.html` (local dev only) from `app/`, `advisor.js` and the data. |
| `scraper_relics.py` | Downloads relic data from Purrwikimania. |
| `cloud_server.py` | Backend API: Discord login, Firestore collections, screenshot import. |
| `relic_common.py` | Shared helpers used by the server. |
| `pull_advisor.py`, `advisor.js` | Pull recommendation model (Python and in-page). |
| `extractor/` | Memory extractor that exports a collection snapshot for **Load recognized relics** (root/ADB; `extractor/README.md`). |
| `import_relics_from_screenshot.py` | Screenshot recognition with OpenCV. |
| `scripts/` | Google Cloud setup and deploy. |
| `.github/workflows/` | Pages deploy and tests. |
| `docs/index.html` | Generated page (built in CI, not committed). |
| `outputs/` | Scraped data and tracked build inputs. |
| `tests/` | Regression tests and screenshot fixtures. |

## License

Released into the public domain (Unlicense/CC0); see `LICENSE`. Relic data and
icons come from the unofficial Purrwikimania site and are not owned by this
project. Keep the attribution link if you share the app.