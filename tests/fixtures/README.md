# Importer fixtures

Screenshots used by `tests/test_importer.py`:

- `light-collection.png` — 880x644 Light collection screenshot containing 12
  Orange relics. The first three have one star; the remaining nine have none.
- `test_*.png`, `regress_*.png` — additional Light, Water, Fire and Dark cases
  listed in `CASES` in `tests/test_importer.py`.

`tests/fixtures/relic-icons/` contains the 1,102 relic icons (about 4.8 MiB) for
the Light, Dark, Fire and Water relics in `outputs/relics.json`. `tests/test_importer.py`
points `RELIC_ICON_CACHE_DIR` at this folder so the regression suite runs offline
without downloading the full icon cache from the third-party site. The icons remain
the property of the Purrwikimania site (see `DATA-LICENSE.md`); Wind icons are not
needed because no Wind screenshot is part of the fixtures.

`tests/fixtures/expected-results.json` is the semantic baseline for the 13
screenshots (161 relics in total): slot/id/stars triples, empty slots, slot layout
and warnings. Confidence numbers are intentionally not compared verbatim. Regenerate
it after an intentional importer change with:

```bash
UPDATE_FIXTURES=1 python -m pytest tests/test_importer.py
```

The fixtures are kept in Git because the PNGs total about 12 MB and the icon subset
about 4.8 MB. If more screenshots or the full icon cache are added later, move them
to Git LFS or a CI artifact instead.
