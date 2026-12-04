# Relics — Sword x Staff planner

A web app for Sword x Staff players. Browse relics, track the ones you own, plan
relic slots and levels, and get pull recommendations. All game data is scraped
from the site where the game runs (the unofficial
[Purrwikimania](https://www.purrwikimania.com/relics)).

The app is hosted online. The backend is required: it provides Discord login,
saved collections and screenshot recognition. There is no local-only mode.

## Using the app

1. Open the site: <https://zamerel.github.io/ZamSxSRelicPlanner/>.
2. Sign in with Discord to save your collection. Without signing in you can still
   browse, but your collection stays in the browser only.
3. Browse by **series** or **element**, and switch between **Owned** and
   **Unowned** relics.
4. Click **Add** on a relic to mark it owned. Use **+ / −** to change its stars
   (0–6), or **Remove** to drop it.
5. Use **Unlocked through** to mark how far you are in the game. Later series stay
   visible but locked and are left out of recommendations.
6. Open **Relic slots** to assign relics to slots and set their levels (see below).
7. Use **Pull advisor** for the best series to spend each pull rarity on.
8. Add owned relics from a screenshot with **Choose screenshot**, **Paste
   screenshot** or Ctrl+V. Pick the element first; only relics of that element are
   matched. Screenshots are recognized in parallel; a failed one is retried up to
   3 times.

## Relic slots and levels

- Each element has **4 slots**. Assign 4 relics to them.
- A relic in a slot gets **+20% stats**.
- Each slot has a **level**. There are two kinds:
  - **Normal** levels, up to the season limit.
  - **Seasonal** levels, above the normal limit.
- The normal limit is **10** in season S1 and grows by **3** each season
  (S2 = 13, S3 = 16, ...).
- Slot levels cannot differ by more than **1** across **all** slots (all elements,
  not just one element).
- A relic that is not in a slot has the level of the **lowest slot of its
  element**.

Levels are set in the browser and update instantly.

## Pull advisor

The **Pull advisor** shows the five best series for each pull rarity, based on your
collection. It works offline and updates live. Recommendations are computed for
**level 10** relics. The score is the expected power gained per pull, including
pity, set bonuses and awakening.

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