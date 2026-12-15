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

Copyright and other rights in that data, imagery, game names and statistics remain with
Purrwikimania's operator and/or the game's rights holders. They are included here for
interoperability and personal, non-commercial use with attribution. No endorsement or
affiliation is claimed. If you want to redistribute these files (for example in another
public app or commercially), obtain permission from the site operator or replace them
with data/assets you have the right to use. Keep the attribution link to Purrwikimania
when sharing the app.

## Game client material

This repository does not include game client files, process-memory extractors, or
game-derived code/assets. Relic data is collected from public Purrwikimania pages via
`scraper_relics.py`.

## Removing the third-party data

The code can be run with your own data by pointing the pipeline at a compatible
`relics-source.json` snapshot (`python scraper_relics.py --from-source ...`) and replacing
the icons/URLs in the build. If you publish a fork, make sure your data and asset licenses
are compatible with your use.
