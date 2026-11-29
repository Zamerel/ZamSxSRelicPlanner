# Importer fixtures

Screenshots used by `tests/run_tests.py`:

- `light-collection.png` — 880x644 Light collection screenshot containing 12
  Orange relics. The first three have one star; the remaining nine have none.
- `test_*.png`, `regress_*.png` — additional Light, Water, Fire and Dark cases
  listed in `tests/run_tests.py`.

`tests/test-results.json` is the baseline output of
`import_relics_from_screenshot.py` for every fixture. Regenerate it after an
intentional importer change.
