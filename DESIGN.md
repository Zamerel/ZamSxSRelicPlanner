# ZamSxSRelicPlanner — Design and Assumptions

This document describes the product and the behaviour implemented in this repository. It is
deliberately split into:

- **implemented behaviour** — what the page, scripts and API actually do;
- **model assumptions** — the assumptions encoded in the pull-advisor model, marked as such in
  `pull_advisor.py`;
- **open questions** — points the repository does not settle.

Nothing below is a claim about the game beyond what the repository encodes. The current data
snapshot is read from `outputs/relics.json`; counts and series lists will change when the data
is refreshed.

## 1. What the product is

ZamSxSRelicPlanner is a companion web app for **Sword x Staff** players. It lets a player:

- browse relics by series or element;
- record which relics they own and at how many stars;
- record how far they have progressed through the game's series unlocks;
- group relic stats and set their weights;
- get a recommendation for which series to spend each pull rarity on;
- add owned relics from a collection screenshot or a JSON file;
- optionally sign in with Discord so the collection is saved on the server.

The relic data and icons come from the unofficial
[Purrwikimania](https://www.purrwikimania.com/relics) site. The app is a companion planner; it
does not perform pulls or automate the game.

The published app is hosted on GitHub Pages and uses a Cloud Run API for Discord login, saved
collections and screenshot recognition. The browser can still browse relics and keep a guest
collection in `localStorage` without signing in. The README explicitly says there is no
local-only mode; a locally built page exists for development, but the optional local development
server is not tracked in this repository. Guest mode is therefore a limited browser-only mode,
not a supported local deployment.

The project is released into the public domain (Unlicense/CC0). Relic data and icons come from
Purrwikimania and are not owned by the project; the attribution link should be kept when the app
is shared.

## 2. Users and jobs to be done

The product serves one main audience: a Sword x Staff player who wants to decide what to do
with the relics they have and which series are worth pulling.

| Job | Product response |
|---|---|
| “What relics exist in this series/element?” | Series and element filters, search, owned/unowned tabs, cards grouped by quality. |
| “What do I already own?” | Add/remove relics, set stars from 0 to 6, collection saved locally and optionally on the account. |
| “How far am I in the game?” | “Unlocked through” selector; later series are visibly locked and excluded from the list and the advisor. |
| “Which stats do I care about?” | User-defined stat groups with a weight from 0 to 10; unassigned stats count as 1.0. |
| “Which series should I pull?” | Pull advisor with the best series for each pull rarity, using the current stat weights. |
| “I do not want to add a whole collection by hand.” | Screenshot import with a review step, or JSON import. |
| “I want my collection on another device.” | Discord login and server-side collection; conflict dialog when browser and account data differ. |

## 3. Product model

### 3.1 Relics and qualities

A relic has an id, name, quality, element, set name, series/pool, map, icon and calculated stats.
The page ships only the fields it needs; the full scraped records and raw source data stay in
`outputs/` for the scraper and advisor.

The game's rarity names are mapped to the internal names used by the data and the importer:

| Internal quality | Displayed name |
|---|---|
| `Gold` | Mythic |
| `Orange` | Legendary |
| `Purple` | Epic |
| `Blue` | Rare |

The order used by the page is Gold, Orange, Purple, Blue. The pull advisor uses the same
internal qualities and exposes the displayed rarity names.

### 3.2 Elements and series

The five elements are **Light, Dark, Wind, Water, Fire**. A relic belongs to exactly one
element and may belong to a series (internally a “pool”). Relics without a pool are grouped as
**Other / No series**; they are always browsable but cannot be pulled or recommended.

By default the build embeds every series and uses a client-side unlock selector. The unlock
order is defined in `build_relics_app.py`:

| Stage | Map | Series |
|---|---|---|
| S1 | Verdantglade | Sylvan Relics |
| S1 | Cinder Ridge | Machina Trove |
| S1 | Aqualis | Ukiyo Tales |
| S2 | Loong Haven | Celestial Crafts |
| S2 | Loong Haven | Ethereal Oracle |
| S3 | Aethyris | Aurora Pact |
| S3 | Aethyris | Starfall Covenant |
| S3 | Aethyris | Gloomlit Tenet |
| S4 | Harpadia | Jocular Feast |
| S4 | Harpadia | Absurd Comedy |
| S4 | Harpadia | Wondrous Musing |
| S5 | Ignis | Frostfire Waltz |
| S5 | Ignis | Frostfire Rhapsody |
| S5 | Ignis | Equilibrium Axiom |
| S6 | Aeperis | Prismatic Radiance |
| S6 | Aeperis | Everlasting Covenant |
| S6 | Aeperis | Hallowed Verses |

The stage ranges are S1 = 11–31, S2 = 41–42, S3 = 51–53, S4 = 61–63, S5 = 71–73 and
S6 = 81–83. The current snapshot contains 17 pullable series.

“Unlocked through” stores a count, not a set of ids. The first N entries of the unlock order are
unlocked; the rest are blocked. The page defaults to all series unlocked when no saved value
exists. The server also defaults a missing or invalid value to all 17 series, with the comment
that older clients had every series unlocked.

Blocked series remain visible in the series strip with a lock. Their relics are excluded from
both the Owned and Unowned lists and from the advisor. Ownership data is not deleted when a
series becomes blocked.

### 3.3 Sets

A relic may belong to a set. The page shows the set name on the card. It does not provide a
separate set browser. The pull advisor uses set bonuses and assumes that a set bonus is earned
by all four relics of the set; it models three thresholds:

- **Collected** — all four relics owned;
- **Three-star** — all four relics at three stars or more;
- **Awakened** — all four relics at six stars.

This “all four relics” rule is a model assumption in `pull_advisor.py`, not a separate set
editor in the UI.

### 3.4 Stars

A relic's star count is an integer from **0 to 6**:

- 0–5 stars are shown with filled/empty star glyphs;
- 6 stars is the awakened state and is shown with a single `✦`.

Adding a relic starts it at 0 stars. The `+` and `−` controls clamp the value to 0–6. The
collection is stored as a sparse map of relic id to star count; a relic that is absent from the
map is unowned.

The card's stat line follows the selected star count: the page uses
`calculated_stats_by_star[stars]` when available, otherwise the base calculated stats.

## 4. User experience

### 4.1 Browsing and filtering

- The default filter mode is **Element**, with **Light** selected.
- Switching to **Series** shows the series strip; switching to **Element** shows the element
  strip.
- Search matches relic name, set name, element and displayed quality name. When a search term
  is present, it ignores the series/element filter but still respects the Owned/Unowned tab and
  the unlock lock.
- The **Owned** and **Unowned** tabs show the corresponding subset. The tab labels show global
  counts; the line above the list shows the count in the current view.
- Results are grouped into quality sections in Gold/Orange/Purple/Blue order, with the displayed
  rarity names.
- A card shows the icon, name, current stats, quality, element, set, series, map, stars, and
  Add/Remove or star controls.

### 4.2 Collection tracking

- **Add** adds the relic at 0 stars.
- **+ / −** changes the star count within 0–6.
- **Remove** deletes the relic from the collection.
- Collection edits are written to `localStorage` immediately and, when server sync is active,
  queued for the server. Server writes are serialized so an older snapshot does not overwrite a
  newer one.
- The page reports save failures in the status line; the local collection remains available.

### 4.3 Unlock progression

- The **Unlocked through** selector lists “None (all series blocked)” followed by every unlock
  entry as `stage — map — series`.
- Changing it updates the visible series and the list immediately.
- The selected count is saved with the collection and is part of the account collection payload.
- The note under the selector names the last unlocked series and the number of unlocked series.

### 4.4 Pull advisor and stat weights

- The **Pull advisor** is a collapsible panel.
- It shows one column per pull rarity: Rare, Epic, Legendary and Mythic.
- Each column shows up to five series, best first. The top series is highlighted.
- Each row shows the series name, an index (best series for that rarity = 100), and
  `owned/total` relics of that rarity in the series.
- If no series has a positive expected value for a rarity, the column shows
  **“Nothing to gain.”**
- A **Destiny Fruit** column shows up to five regions, best first, ranked by the expected
  value of the planned fruit uses: the chances to drop a whole relic assigned to that region
  are Rare 1.6%, Epic 0.5% and Legendary 0.15%, and each whole relic is valued as the
  sequential gain from adding its fragment conversion to that relic's current state
  (crafting or upgrading it and crediting set bonuses only when they complete). With more
  than one use the uses are simulated sequentially on the expected state. The row shows the
  region, its series and the index (best region = 100). Regions of blocked series are
  filtered out. Clicking a region opens a compact row of its relics: image, star count and
  main stat; unowned relics are greyed out.
- Clicking a series switches the page to Series mode and opens that series.
- Blocked series are filtered out of the advisor.
- The ranking updates live when the collection, the stat weights or the planned pull
  counts change.
- **Planned pulls** is a section inside the advisor with one control per pull rarity
  (Rare, Epic, Legendary, Mythic) and one for Destiny Fruit uses. Each has presets **1**,
  **10**, **100** and **Custom**; a custom count is clamped to **1–500** (the payload's
  `pull_count_max`). Counts default to 1 and are stored in `localStorage` under
  `purrwikimania-pull-counts-v1`. Column headings show the selected count, and option
  tooltips show expected power for that many pulls/uses. For a count above 1 the model
  simulates the planned pulls sequentially (section 5.6), so scores are totals over the
  plan and the index is relative to the best allowed series for the same count.
- The advisor computation runs in the page; it does not need a server request after the page
  has loaded. If the build could not find the advisor source data, the panel explains that the
  advisor is unavailable and how to rebuild it.
- **Stat weights** is a section inside the advisor. It lists every non-reward relic/set stat
  that the model knows a line size for. The first run has one group, **All stats**, weight
  **1.0**, containing every stat. The user can rename groups, set each group's weight to a
  number from **0 to 10**, add or delete groups, and assign each stat to one group. Deleting a
  group leaves its stats unassigned, so they count as 1.0 again.
- A stat with no group is neutral and counts as **1.0**. A weight of **0** ignores that group.
  Equal weights (the default) therefore reproduce the quality-only ranking.
- Groups and weights are stored in `localStorage` only; they are not part of the server
  collection payload. The button **Reset** restores the single **All stats** group.

### 4.5 Screenshot import

Screenshot recognition is server-side. It is enabled only when the page has a public API
origin or is running on localhost with the development server. On a Pages build without
`PUBLIC_API_ORIGIN`, the screenshot controls are disabled and the page says that screenshot
recognition is unavailable in that build.

Flow:

1. Choose the screenshot's element. The selector defaults to the currently selected element.
2. Add one or more images with **Choose screenshot**, **Paste screenshot** or Ctrl+V.
3. Each image becomes a queue entry with a thumbnail, element selector, **Recognize** button and
   status.
4. Recognition sends the image and element to `POST /api/import-screenshot`. Several entries
   can be recognized at the same time.
5. A failed request is retried up to three times with a delay that doubles each time
   (1 s, 2 s, 4 s). The UI reports the retry count.
6. The result is shown as a **Proposed collection changes** review, not applied automatically.
7. The review lists each recognized relic, its current/proposed star change, confidence,
   a relic dropdown, a star dropdown and a checkbox.
8. The review also shows a slot map with recognized, unmatched, empty and unreliable slots.
9. If the importer reported a warning, or a slot's star count is unreliable, the Apply button
   stays disabled until the user checks **“I confirm star counts are correct.”**
10. Applying saves only the checked rows, switches the collection to Owned, and reports how
    many changes were saved. Cancelling leaves the collection untouched.

A user can re-run recognition for an entry, change the element before running, remove an entry
that is not busy, or cancel a review.

### 4.6 JSON import

**Load recognized relics** accepts:

- a collection object with an `owned` map of `{relicId: stars}`;
- an array of items with `id` and `stars`;
- an object with a `relics` array of such items.

The import goes through the same review dialog. For JSON files there is no slot map and no
screenshot warning; matches can still be changed or deselected before applying.

### 4.7 Account and sync

- The account bar is visible only when the page is configured with a backend origin or runs on
  localhost.
- **Sign in with Discord** redirects to `/api/auth/login` with the current page as `next`.
- After login, the page calls `/api/auth/me` and `/api/collection`.
- If the account collection exists and the browser has data that differs, the page shows a
  **Choose collection to use** dialog with relic count, total stars, unlocked count and the
  server save date. The user chooses browser data or account data.
  - Browser data: it becomes the active collection and is saved to the account.
  - Account data: it replaces the browser collection.
- If only one side has data, that side is used. If the account has no collection, the page
  creates one.
- **Sign out** clears the session and leaves the collection in the browser.
- If the server cannot be reached, the account bar reports “Server sync unavailable” and the page
  falls back to browser storage.
- Without a backend, the page runs as a guest: browsing and collection editing work, but the
  collection is only in that browser and screenshot import is disabled.

The collection payload includes the owned map and the unlocked count. It does not include stat
groups, stat weights or planned pull counts; those are browser settings.

## 5. Pull advisor model

### 5.1 Question the model answers

Pull plans are treated as free and non-exchangeable, so the model does not ask “what should
I buy?” It asks: **for rarity R, which series gives the most expected power for my planned
pulls (default one pull) right now?**

The advisor ranks series separately for each pull rarity. The ranking is based on the owned
collection and on the set bonuses that are still reachable. It assumes that all pulls of that
rarity go to the top series; this is a ranking assumption, not a claim about how the player will
actually pull.

### 5.2 Inputs

- Normalized relic rows (`outputs/relics.json`).
- The full scraped source snapshot (`outputs/relics-source.json`), used for curves, star tables
  and raw relic definitions.
- Decoded set bonuses (`outputs/set-bonuses.json`).
- The owned map from the page.
- The user's stat groups and weights from `localStorage`.
- The user's planned pull counts per rarity and Destiny Fruit uses from `localStorage`.

`build_relics_app.py` imports `pull_advisor.py`, builds a compact payload and inlines it into the
page. The payload contains the stat catalog, each relic's stat lines at the reference level and
the set-bonus parts; the page applies the current weights. `advisor.js` is a browser port of the
same model. `tests/test_pull_advisor.py` checks that the two implementations agree when Node is
available; otherwise that check is skipped.

### 5.3 Power and costs

The model uses “power” as a relative unit, not as an in-game damage number.

- Every relic of a quality starts from the same base value, its crafting cost in relic fragments:
  - Rare (`Blue`): 20
  - Epic (`Purple`): 30
  - Legendary (`Orange`): 40
  - Mythic (`Gold`): 60
- That base is scaled by the relic's own stats. Each stat line is measured in line-units against
  the size the game gives that stat at level **16** (the model's reference level): one Mythic Crit
  Rate line is **5%**, one Mythic Crit DMG line is **7.5%**, one Mythic ATK% line is **12.5%**,
  and so on. These ratios are taken from the relic data, not invented.
- A stat assigned to a group contributes **group weight × its line-units**. A stat outside every
  group contributes **1.0 × its line-units**. The relic multiplier is
  `sum(weighted line-units) / sum(all line-units)`.
- Reward/HangUp-style stats are never counted in the multiplier. They are not obtainable by
  pulling a relic, so they are excluded from the stat catalog and from the calculation.
- Equal weights (the default) make the multiplier **1.0**, so the model reproduces the
  quality-only base. Changing a group's weight changes how much its stats contribute to the
  relic's power, while the relative sizes inside the group are unchanged (for example, 7.5% Crit
  DMG still counts like 5% Crit Rate).
- Fragments belong to one relic. Crafting a relic costs that quality's conversion value.
- Taking a relic from star `s` to `s + 1` costs `(s + 1) × conversion` for `s < 5`.
- A duplicate relic adds its conversion value in fragments; an outcome that adds several
  fragments at once is valued sequentially (section 5.5).
- The **5 → 6** awaken step is paid with **universal fragments**: `2 × conversion`.
- Universal fragments are assumed to come from converting fragments of relics at five stars or
  more, at **3 relic fragments → 1 universal fragment**. That makes an awaken cost six
  conversion units in relic-fragment equivalents, the same as the normal `(s + 1) × conversion`
  pattern.
- Star power is modeled as a base value plus **20% of the base per star**. The awaken step uses
  a multiplier read from the game's star tables. The model expects the awaken step to be ten
  times a normal step, which makes six stars four times the base power; if the tables do not
  show that ratio, it falls back to one and reports a warning.
- Only **standard combat stats** are used for the star-growth model, because elemental damage
  lines and reward/HangUp-style properties follow different curves there. Elemental lines on a
  relic still count in the stat-line multiplier (unless their group weight is 0); reward lines
  never count.
- Set bonus stats are treated as fixed additions to the character, not as a share of a relic.
  Their worth is derived from the size of a stat line on relics of the same quality, then
  multiplied by the current weight of that stat (or 1.0 when it is unassigned). Set bonuses are
  therefore affected by the same stat groups as relics.

### 5.4 Set bonuses

- A set bonus is spread over the work still needed to earn it. The remaining cost is the sum,
  over the four relics, of the cost to reach the threshold.
- In the marginal value of a single fragment, a relic that has not met the threshold
  receives that bonus rate.
- An outcome that adds several fragments at once (a pity relic, a duplicate or a Destiny
  Fruit drop) credits a set bonus only when the outcome completes the threshold. Partial
  progress is credited as the share of the remaining cost that the outcome removes, so a
  full bonus is never multiplied by every fragment of a whole relic.
- A set containing a relic that is neither owned nor obtainable from pulls in scope is worth
  nothing.
- The three thresholds are the collected, three-star and awakened bonuses described in
  section 3.3.

### 5.5 Fragments, duplicates and universal fragments

- Fragment inventories are not tracked. A single fragment is valued at its marginal rate: the
  power gained by the relic's next step divided by the cost of that step, plus the unmet
  set-bonus rates.
- Outcomes that add several fragments at once (a pity relic, a duplicate or a Destiny Fruit
  drop) are valued sequentially on the relic's current state instead of multiplying the
  marginal rate. Each upgrade consumes its step cost, credits its star power and any set
  bonus that becomes complete, and only the leftover fragments are valued at the following
  step. A shard's value therefore changes after an upgrade is reached, and the final set
  bonus is not spread over every fragment that arrives with a whole relic.
- A relic already at five or more stars has no further normal use for its own fragments in the
  model, so its leftover fragments are valued through universal-fragment conversion.
- The value of one universal fragment is the best awaken efficiency among owned relics below
  six stars. In the sequential outcome model the conversion rate excludes set-bonus rates;
  set bonuses are credited by the outcome itself, so an awaken bonus is not counted twice.

### 5.6 Planned pulls

Each pull rarity has its own planned count, and Destiny Fruit has its own planned use
count. Counts are clamped to `1..PULL_COUNT_MAX` (500); the cap keeps the in-page
simulation responsive and is an approximation, not a game limit.

For a count of 1 the existing single-pull expected value is used. For a count above 1
the pulls (or Destiny Fruit uses) are simulated one at a time on the expected state:

- each step is valued on the current expected relic state using sequential gains;
- every whole-relic or fragment outcome is then added to the expected state, with a
  whole relic distributed evenly over the series relics (or region relics, for Destiny
  Fruit) of its quality;
- outcome caches are cleared after each state update, so later pulls see upgraded relics
  and newly completed set bonuses;
- the reported `ev` is the total expected power over all planned pulls, not an average,
  and the index compares these totals. Diminishing returns can therefore change the
  ranking compared with a single pull.

The pity counter's position is not tracked. Each simulated pull uses the steady-state
distribution: with probability `(1 - p)^(PITY_LIMIT - 1) / E[cycle length]` it is the
guaranteed same-rarity whole relic instead of a natural outcome, where `p` is the
natural same-rarity whole-relic chance. This reproduces the single-pull with-pity value
when the state is constant. `ev_no_pity` tracks the natural expectation on the same
state path.

### 5.7 Pity and pull tables

Pity is modeled per pull rarity and shared by all series:

- the 10th pull of that rarity since the last reset is a guaranteed whole relic of that rarity;
- a same-rarity relic resets the counter;
- a higher-rarity relic does not reset the counter.

The expected value calculation accounts for the pity cycle. The model's pull tables are:

| Pull rarity | Outcomes |
|---|---|
| Rare (`Blue`) | 80% Rare ×3 fragments, 5% Rare relic, 12% Epic ×3, 0.9% Epic relic, 2% Legendary ×3, 0.1% Legendary relic |
| Epic (`Purple`) | 76% Epic ×5, 5% Epic relic, 15% Legendary ×5, 0.9% Legendary relic, 3% Mythic ×5, 0.1% Mythic relic |
| Legendary (`Orange`) | 72% Legendary ×5, 12% Legendary relic, 15% Mythic ×5, 1% Mythic relic |
| Mythic (`Gold`) | 85% Mythic ×5, 15% Mythic relic |

### 5.8 Explicit model assumptions

These are the assumptions the model itself marks or relies on. They should not be read as
independently verified game facts.

1. Pulls have no cost and cannot be exchanged.
2. Fragments are specific to one relic; duplicate relics are worth their fragment conversion.
3. The universal-fragment conversion is 3 relic fragments → 1 universal fragment.
4. All relics of a quality start from the same base value, its crafting cost. The ranking then
   scales that base by the relic's stat lines and the user's stat weights.
5. A stat line's relative size is the size the game gives it at the reference level. Group
   weights change how much a group matters, not the ratios between stats inside the group.
6. Equal weights leave the base power unchanged. A stat outside every group counts as 1.0, and
   a group weight of 0 removes its stats from the calculation.
7. Reward/HangUp stats are excluded because they cannot be obtained by pulling a relic.
8. Each star adds 20% of the base power; the awaken step follows the star tables.
9. Only standard stats drive star growth; elemental damage and reward lines are excluded from
   the star-growth model.
10. A set bonus is worth a fixed amount and requires all four relics at the relevant threshold.
11. Fragment inventories are not tracked. A single fragment is valued at its marginal rate;
    an outcome that adds several fragments is valued sequentially on the current relic state.
12. An outcome of a given quality hits every relic of that quality in the series with equal
    probability.
13. Pity is per rarity and shared across series; the 10th pull since the last same-rarity relic
    is a guaranteed whole relic of that rarity.
14. The ranking assumes all pulls of a rarity go to the series currently ranked first.
15. Only series with relics obtainable by pulls in scope appear in the ranking; relics without a
    series never appear, and a set needing an unobtainable relic is out of reach.
16. A relic with a region can drop whole from Destiny Fruit used in that region with chance
    Rare 1.6%, Epic 0.5% or Legendary 0.15% (by its quality). A whole relic, including a
    duplicate, is valued as the sequential gain from adding `FRAGMENTS[quality]` fragments to
    that relic's current state (crafting, star upgrades and set bonuses completed in order).
    A region's score sums those expected values over the rarities assigned to it; relics
    without a region cannot be targeted.
17. Planned counts above 1 simulate the expected state pull by pull (steady-state pity,
    expected fragment distribution) rather than tracking pity counters or pull history;
    counts are capped at 500 and each rarity/Destiny Fruit count is independent.

## 6. Screenshot recognition

### 6.1 Detection

`import_relics_from_screenshot.py` uses OpenCV. In broad terms it:

- detects relic cards from the screenshot;
- groups cards into rows and columns and infers empty grid slots;
- falls back to a reference grid if automatic card detection finds no tiles;
- classifies card quality from the card's background/border colour;
- estimates the star count from the bottom star strip, including the awakened `6` state;
- matches the card icon against relics of the requested element and detected quality using
  several signals: BGR template matching, edges, interior colour and SIFT features;
- assigns each relic at most once, starting from the highest-confidence match;
- applies a rescue pass for weak slots;
- discards matches below the minimum confidence rather than guessing, leaving the slot
  unmatched;
- records warnings, including a warning when the bottom row is shorter than expected and its
  star counts may be inaccurate.

The returned result is a list of recognized relics, a slot layout, per-slot records, empty slot
numbers and warnings. Each recognized relic includes its id, name, quality, detected quality,
stars, confidence, slot and up to five alternatives.

### 6.2 Review instead of automatic apply

Recognition never writes directly to the collection. The page builds a proposed change list and
shows it in a dialog or in the screenshot queue. The user can:

- select or deselect a row;
- choose a different relic from the same element and detected quality;
- change the proposed star count;
- confirm unreliable star counts;
- apply or cancel.

This makes the importer a suggestion system rather than an authority.

### 6.3 Limits and failure behaviour

- The element is required and must be one of the five supported elements.
- The API accepts a base64 image in a JSON body up to **8 MiB**.
- The recognizer runs in a subprocess so an OpenCV failure cannot take down the HTTP server.
- The import timeout defaults to **300 seconds**; the deployment script configures **600**.
- A timeout returns a gateway-timeout error; a recognizer failure returns a bad-request error;
  missing relic data returns a service-unavailable error.
- The client treats network failures and “busy” responses as
  `API is busy or temporarily unavailable. Try again in a moment.`
- Screenshots are written to a temporary directory for the request and are not intentionally
  persisted by the server code.

## 7. Technical context (appendix)

### 7.1 High-level shape

```text
Purrwikimania
    │  scraper_relics.py
    ▼
outputs/relics.json
outputs/relics-source.json
outputs/set-bonuses.json
    │  build_relics_app.py (+ pull_advisor.py)
    ▼
docs/index.html (GitHub Pages)      outputs/relics-app.html (local development)
    │  browser fetch
    ▼
cloud_server.py (Cloud Run) ──► Firestore
    │  subprocess
    ▼
import_relics_from_screenshot.py (OpenCV)
```

There is no frontend framework and no client-side build step. The page is assembled from
`app/index.template.html`, `app/style.css`, `app/app.js` and `advisor.js`, with data and icon
assets inlined or referenced by the build script.

### 7.2 Components

| Component | Responsibility |
|---|---|
| `scraper_relics.py` | Fetches the Purrwikimania relic data, normalizes it, calculates per-star stats, writes JSON/CSV and the full source snapshot, and writes decoded set bonuses. |
| `build_relics_app.py` | Builds the local page and the Pages page; embeds browser data, element icons, unlock order, advisor payload and API origin. |
| `app/index.template.html` | Page structure, dialogs, advisor panel, stat-weight editor, planned-pull controls and data placeholders. |
| `app/style.css` | Responsive page styling and states. |
| `app/app.js` | Filters, collection, stat groups, unlock logic, screenshot queue, review dialogs, sync and advisor rendering. |
| `pull_advisor.py` | Python pull-advisor model; also produces the compact payload (base power, stat lines, set-bonus parts and stat catalog) used by the page. |
| `advisor.js` | Browser port of the advisor; applies the user's stat weights and computes rankings locally. |
| `cloud_server.py` | HTTP API for health, Discord OAuth, collection storage and screenshot import. |
| `relic_common.py` | Pure helpers for origins, OAuth `next` validation, cookies, timestamps and collection normalization. |
| `import_relics_from_screenshot.py` | OpenCV card/quality/star/icon recognition. |
| `tests/` | Pull-advisor tests and screenshot-importer regression fixtures. |
| `scripts/` | Google Cloud setup and deployment. |
| `.github/workflows/` | Pages deployment and CI tests/lint. |
| `Dockerfile` | Cloud Run image with the server, importer, relic data and icon cache. |

### 7.3 Data pipeline

`scraper_relics.py` reads the relic data reference embedded in the Purrwikimania page, downloads
the current data file and normalizes it. It writes:

- `outputs/relics.json` — the normalized records used by the page and importer;
- `outputs/relics.csv` — a flat export without the raw record and per-star stats;
- `outputs/relics-source.json` — the full source snapshot, including the original curves, star
  tables and other source tables;
- `outputs/set-bonuses.json` — sets with decoded bonus stats and display strings.

The current snapshot (fetched 2026-11-28, according to `relics-source.json`) contains 1,379
relics, 333 sets and 17 pullable series across five elements. These counts are data, not fixed
product constants.

`build_relics_app.py` reads the normalized records, limits them to the browser fields, attaches
an icon URL, embeds element icons, computes the advisor payload from the source and set files,
and writes both pages. If the advisor source file is missing, the advisor is disabled in the
page rather than failing the build. All series are included by default; `--max-pool N` limits
the build to a series pool, and `--all-pools` is the default alias.

The local page uses cached icons and a relative API origin. The Pages page uses remote
Purrwikimania icon URLs and the `PUBLIC_API_ORIGIN` value. The Pages build is generated in CI and
is not committed.

### 7.4 Runtime

1. The browser loads the generated page and parses the embedded relic data and advisor data.
2. It restores the collection, unlock count, stat groups and weights, and planned pull
   counts from `localStorage`.
3. It calls `/api/auth/me` and `/api/collection` only if a backend is available.
4. It renders the filters, cards, stat-weight editor, planned-pull controls and advisor.
   The advisor is recomputed locally whenever the collection, stat weights or planned
   pull counts change.
5. Collection changes are saved to `localStorage` and, when server sync is active, posted to the
   API. Stat groups are never posted.
6. Screenshot recognition posts an image to the API; the API runs the importer in a subprocess
   and returns the recognition result, which is reviewed before being applied.

### 7.5 Backend surface

The server exposes health, Discord OAuth (`login`, `callback`, `me`, `logout`), collection
read/write (`/api/collection`) and screenshot import (`/api/import-screenshot`). The collection
response contains `owned`, `exists`, `updated_at`, `file`, `scope`, `user` and `unlocked`; `file`
is always `collection.json` and the scope is `account` when a user is signed in and `local`
otherwise.

### 7.6 Storage

| Data | Storage | Synced to the account? |
|---|---|---|
| Owned relics and stars | `localStorage` key `purrwikimania-relic-collection-v1`; Firestore `collections/{discord_id}` | Yes |
| Unlocked series count | `localStorage` key `purrwikimania-unlocked-series-v1`; Firestore collection document | Yes |
| Stat groups and weights | `localStorage` key `purrwikimania-stat-groups-v1` | No |
| Session token | `sessionStorage` key `purrwikimania-session-v1` and an HttpOnly session cookie | N/A |
| Discord profile | Firestore `users/{discord_id}` | N/A |
| Sessions | Firestore `sessions/{token}` | N/A |
| Screenshots | Temporary server directory for one request | N/A |
| Relic data | `outputs/relics.json`, embedded in the page and baked into the Docker image | N/A |

The server uses the default Firestore database and Application Default Credentials. The
collections are `users`, `sessions` and `collections`.

### 7.7 Deployment

- **GitHub Pages:** `.github/workflows/deploy-pages.yml` runs `python build_relics_app.py` on
  every push to `main` (and on manual dispatch), uploads `docs/` and deploys it. The optional
  `PUBLIC_API_ORIGIN` secret enables account sync and screenshot recognition in that build.
- **Cloud Run:** `Dockerfile` installs the Python dependencies, copies the server, importer,
  relic data and icon cache, and prefetches any icons missing from the build context. The
  deployment script configures the Discord secrets, public origin, CORS origins, secure cookies,
  session lifetime, import timeout and Cloud Run limits. It then rebuilds the Pages page with the
  deployed API origin.
- **Firestore:** used for users, sessions and collections. The server must be able to reach it
  with the Cloud Run service account.
- **CI tests:** `.github/workflows/tests.yml` runs the pull-advisor tests, the importer
  regression in fast and exact modes, and advisory Ruff/Mypy checks. Ruff and Mypy are marked
  `continue-on-error`, so they report findings without blocking the test jobs.

### 7.8 Security and privacy

- Discord OAuth uses the `identify` scope only. The Discord access token is used for the profile
  request and then discarded; it is not written to Firestore, a cookie or a log.
- The API stores a random session token, keyed by a session document with an expiry. The default
  session lifetime is 30 days.
- Auth cookies are HttpOnly. In HTTPS deployments they are `Secure` with `SameSite=None`; in
  local HTTP they use `SameSite=Lax`.
- Because cross-site cookies are often blocked, the OAuth callback also returns the session token
  in the URL fragment. The page keeps it in `sessionStorage` for the tab and sends it as a Bearer
  header in addition to the cookie.
- OAuth login state is random, stored in a short-lived cookie and compared on callback.
- The post-login `next` target must be a same-origin relative path or an allowlisted origin.
- CORS is restricted to configured origins. POST requests must carry the
  `X-Requested-With: RelicApp` header, and when an `Origin` header is present it must be
  allowlisted.
- The server limits request bodies to 8 MiB and caps the screenshot subprocess with a timeout.
- Screenshot images are processed in a temporary directory and are not intentionally retained.
- The service stores the Discord id, username, display name and collection. There is no
  password storage and no payment data.

## 8. Design choices and consequences

These are observable choices in the repository, with their practical consequences.

- **Static page, optional backend.** The page is a single generated HTML file. Hosting is simple
  and the advisor works without a server call. The trade-off is that account sync and screenshot
  recognition depend on a correctly configured API origin.
- **All series embedded, lock applied in the browser.** The unlock selector can change instantly
  without rebuilding the page. The trade-off is that blocked series' data is still shipped to the
  browser; the lock is a product/UX control, not an access-control boundary.
- **Sparse collection map.** `{relicId: stars}` keeps storage small and makes “unowned” the
  natural default. It also means fragment inventories, duplicate counts and pull history are not
  represented.
- **Guest-first collection.** A visitor can use the tracker without an account. The trade-off is
  that browser data is not a backup and can be lost; the conflict dialog exists because both
  browser and account data can legitimately exist.
- **Two advisor implementations.** Python builds and tests the model; JavaScript runs it in the
  page. This keeps the advisor instant and offline-friendly, at the cost of maintaining parity
  between the two implementations.
- **Stats are valued through line-units, not hard-coded tiers.** The line sizes come from the
  game data, and the user's groups only add weights on top. The trade-off is that the catalog and
  the payload must be rebuilt when the underlying stat data changes, and a user can create groups
  that do not match any in-game build.
- **Review-before-apply import.** Recognition suggests changes instead of writing them. This
  reduces silent collection corruption at the cost of an extra confirmation step.
- **Subprocess isolation for OpenCV.** A recognizer crash or timeout cannot take down the HTTP
  server. The trade-off is process startup overhead per recognition request.
- **Tracked data snapshot.** The build is reproducible from `outputs/`, and the advisor can be
  rebuilt from the same snapshot. The trade-off is that data freshness depends on someone
  rerunning the scraper and committing the new outputs; the repository's workflows do not
  schedule that refresh.

## 9. Product and operational assumptions

1. The Purrwikimania data is the authoritative source for relic names, stats, icons, sets and
   series membership in this project.
2. The internal quality names map to the displayed rarity names as described in section 3.1.
3. A new browser with no saved unlock count starts with all series unlocked; the server treats a
   missing or invalid count the same way for compatibility with older clients.
4. A user who imports a screenshot has selected the correct element; the importer matches only
   within that element.
5. Stat groups, weights and planned pull counts are browser settings local to one browser. The
   server collection is the source of truth only for owned relics, stars and the unlocked count.
6. The default stat grouping is one **All stats** group at weight 1.0, so the ranking starts from
   the quality-only model. Stat weights are a user preference, not a game fact.
7. Reward/HangUp stats are excluded from the stat catalog because they cannot be obtained by
   pulling a relic.
8. Data refresh is a manual maintainer action. There is no scheduled scraper workflow.
9. The hosted product is the supported deployment. The local page and local development server
   are development artifacts; the README states there is no local-only mode.
10. A failed screenshot request may be reported as “busy” even when the underlying cause is a
    network failure, because the browser may not expose the response body.
11. The app does not need a server to browse or to run the advisor after the page has loaded, but
    it does need the server for Discord sync and screenshot recognition.

## 10. Open questions

The repository does not settle the following. They are listed so that future work does not
silently turn an implementation detail into a product decision.

1. **Should stat groups and weights be saved to the Discord account?** They are currently
   browser-only, while the collection and unlock count are synced.
2. **Should the stat weights also change the displayed card stats or only the advisor?** The
   current UI uses them only in the pull-advisor calculation.
3. **Should the model support stat weights per relic instead of per stat key?** The current
   catalog is by stat key and applies the same weight to every relic carrying that stat.
4. **What should a new user's unlock default be?** The code defaults to all series unlocked; the
   README describes later series as locked until the player records progress.
5. **Is a supported local/offline mode intended?** A local page is built and the page can run as
   a guest, but the README says there is no local-only mode and the local development server is
   not tracked.
6. **Who refreshes the data, and how often?** The scraper is manual and the workflows do not
   schedule it. The page does not display the snapshot date.

## 11. Explicitly not implemented

The repository contains no implementation for:

- performing pulls, automating the game client or modifying game data;
- tracking fragment inventories, duplicate counts or pull history;
- a set-bonus browser or set planner outside the advisor model;
- sharing collections between users, leaderboards or public profiles;
- scheduled data refresh or automatic data-version display;
- browser-side screenshot recognition (it is always server-side when available).

## 12. Source files

The design above is derived from:

- `README.md` — product description, user flow and rules;
- `app/index.template.html`, `app/style.css`, `app/app.js` — UI and browser behaviour;
- `build_relics_app.py` — build outputs, embedded data, unlock order and advisor payload;
- `scraper_relics.py` — data source, normalization and output files;
- `pull_advisor.py`, `advisor.js` — advisor model and browser port;
- `import_relics_from_screenshot.py` — recognition pipeline and result contract;
- `cloud_server.py`, `relic_common.py` — API, OAuth, storage and security helpers;
- `Dockerfile`, `.env.example`, `.github/workflows/*`, `scripts/*` — deployment and CI;
- `tests/run_tests.py`, `tests/test_pull_advisor.py` — regression and parity checks;
- `outputs/relics.json`, `outputs/relics-source.json`, `outputs/set-bonuses.json` — current data
  snapshot used for the counts and series list.
