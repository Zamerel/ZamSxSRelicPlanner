# Data, assets and third-party rights

The Unlicense in [`LICENSE`](LICENSE) applies to the **source code** of this project only.

## Purrwikimania data and icons

The following tracked files are derived from or fetched from the unofficial
[Purrwikimania](https://www.purrwikimania.com/relics) site and are **not** released into
the public domain by this project:

- `outputs/relics.json`, `outputs/relics-source.json`, `outputs/set-bonuses.json`
- `outputs/element-icons/*.png`
- `tests/fixtures/*.png` (game screenshots supplied for regression testing)
- `tests/fixtures/relic-icons/*.webp` (icon subset used by the offline test suite)
- icon images fetched at runtime from `https://www.purrwikimania.com/assets/relics/`
- `extractor/relic_data/` (game-derived relic catalog and shard-name mappings; see below)

Copyright and other rights in that data, imagery, game names and statistics remain with
Purrwikimania's operator and/or the game's rights holders. They are included here for
interoperability and personal, non-commercial use with attribution. No endorsement or
affiliation is claimed. If you want to redistribute these files (for example in another
public app or commercially), obtain permission from the site operator or replace them
with data/assets you have the right to use. Keep the attribution link to Purrwikimania
when sharing the app.

## Extractor and game-derived catalog

`extractor/relic_tool.py` is an optional, standalone tool that reads relic data from a
running game process (root/ADB required) and exports a collection snapshot for the
planner's **Load recognized relics** import. It does not include game client binaries,
save files or extracted art assets, and it only reads process memory—use of such a tool
may be subject to the game's terms of service (see `extractor/README.md`).

`extractor/relic_data/compass_relics.js` and `extractor/relic_data/treasure_names.txt`
contain relic names, ids, rarity/element metadata and Chinese-name/shard mappings used
by the extractor. They are included for interoperability with the game and are not
relicensed into the public domain by this project; rights in that catalog and in game
names remain with their respective owners.

## Removing the third-party data

The code can be run with your own data by pointing the pipeline at a compatible
`relics-source.json` snapshot (`python scraper_relics.py --from-source ...`) and replacing
the icons/URLs in the build. If you publish a fork, make sure your data and asset licenses
are compatible with your use.
