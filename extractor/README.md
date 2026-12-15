# SxS Relic Extractor

Reads your **Sword x Staff** (`com.zjcs.android.us`) relics **from the game process memory only**.
No save files, no UI, no network. Structures are located dynamically, so it keeps working
after every game restart (ASLR) and on different emulators.

For every relic it extracts:
`id`, English name, Chinese name, element, rarity, **stars (0–5)**, **shards (pieces)**,
`hitcount`, `active`, quantity. Results are written to CSV and JSON, plus a small
`_app.json` file that the relic planner imports.

---

## Requirements

| Requirement | Details |
|---|---|
| **Python 3** | Plain Python 3.8+. Standard library only; `numpy` is optional and only makes parsing faster. |
| **Root (`su`)** | Reading `/proc/<pid>/mem` requires root. **BlueStacks:** Settings → Advanced → Root. **Phone:** must be rooted. |
| **ADB** | Auto-detected (BlueStacks, LDPlayer, MuMu, Nox, PATH). Can be set with `--adb`. |
| **Game running** | BlueStacks/emulator with Sword x Staff launched. |
| **Disk space** | A slim dump is about **1.3 GB on the PC**; `--full` is about **2.5–3 GB**. With the default stream mode nothing is written to the emulator. |

---

## Quick start

### Windows (easiest)
1. Start BlueStacks with the game and enable **Root** in BlueStacks settings.
2. **Open the Relics inventory in game** and wait until the relic list and star levels are visible — this loads the item data into memory.
3. Double-click **`run_windows.bat`** (or run `python relic_tool.py all` in a terminal).
4. Wait — the tool streams memory (a couple of minutes) and prints the result.
5. Output files: **`relics_<PlayerId>.csv`**, **`.json`** and **`_app.json`** in this folder.
   `relics_<PlayerId>_app.json` is the file the relic planner imports.

### Linux / macOS
```bash
./run.sh
# or
python3 relic_tool.py all
```

### Manual / advanced
```bash
python relic_tool.py all                  # slim scan (default); streamed straight to the PC
python relic_tool.py all --full           # every rw region (~2.5-3 GB, use if slim fails)
python relic_tool.py all --gzip           # same, compressed on the device (less USB traffic)
python relic_tool.py dump                 # dump only, into ./memdump
python relic_tool.py extract              # parse an existing ./memdump
python relic_tool.py extract --pid 700340600087
python relic_tool.py fast                 # quick live read from cache
python relic_tool.py fast --refresh       # ignore cache, force a full scan
python relic_tool.py all --device-dump    # old mode: whole dump on the emulator, then adb pull
```

---

## Performance notes

The pipeline has three separate costs:

1. **Dumping** `rw-p` regions from `/proc/<pid>/mem` (device-side I/O),
2. **Pulling** the dump over ADB (transfer),
3. **Parsing** the dump (CPU).

Steps 1–2 are I/O-bound and are done by `dd`/`adb`, so the language of this script
does not change them. For step 3 the parser was optimised algorithmically:

- class lookup used to do one full pass over the dump per candidate string pointer
  (25 passes); it now does a single pass and verifies candidates in place,
- with `numpy` installed, pointer scans are vectorised (optional fast path).

Measured on a 3.2 GB dump (this machine):

| Parse implementation | Time |
|---|---|
| original (one pass per pointer) | ~326 s |
| single-pass candidate scan (no numpy) | ~194 s |
| with optional `numpy` | ~108 s |

`fast` mode avoids steps 1–3 entirely on later reads: it fetches only the cached
objects (~1 MB) and finishes in seconds.

After a game/emulator restart the cache is invalid, so the tool must read memory
again. Streamed mode is the default for `all`: it reads `/proc/<pid>/mem` through
one `adb exec-out` pipe and writes the regions straight to the PC, so the dump is
**not copied to device storage and not pulled a second time**. `--gzip` compresses
the stream with `gzip -1` on the device, which trades a little device CPU for less
USB traffic.

The whole process has ~3 GB of `rw-p` memory, but the extractor only needs the
il2cpp metadata, the class objects and the Unity GC heap. The default **slim
scan** keeps:

- `global-metadata.dat` (the class-name strings),
- unnamed regions of at least 4 MB (Unity heap: classes and item objects),
- `[anon:Mem_*]` regions of at least 4 MB (il2cpp allocator),
- the writable `libil2cpp.so` mapping.

On this game that is about **1.3 GB instead of 2.9 GB** (and ~2x faster).
Dalvik/ashmem regions, graphics buffers and other file mappings are skipped.
If the slim dump ever misses the live inventory (e.g. a game update changes the
allocation pattern, or memory left over from an earlier login is bigger than the
current one), the tool retries automatically with the full dump once; you can
also force it with `--full`.

The old `--device-dump` mode writes the whole dump to `/data/local/tmp` first and
then pulls it. That needs ~3 GB free on the emulator, doubles the I/O, and has
been observed to freeze BlueStacks — use it only as a fallback.

If parsing still feels slow, install numpy with `pip install numpy` (optional).

## Two reading modes

### Full scan (`all` / `dump` + `extract`)
Reads the memory regions that matter (slim mode, default) or every `rw-p` region
(`--full`) and scans it. This is the source of truth and survives restarts.
A slim scan is ~1.3 GB and takes a couple of minutes; `--full` is ~2.9 GB.

### Fast read (`fast`) — cache
Addresses are stable **within one game session** (same process). After a successful full
extract the tool stores a cache (`relic_cache.json`):

- process `pid`, `PlayerId`,
- class addresses (`PlayerItemData`, `ItemParamTreasure`),
- addresses of item objects.

A later `fast` run then:
1. checks the cache is still valid (same game process, class still named `PlayerItemData`,
   objects still carry the right class pointer),
2. reads only the small needed memory pages (~1 MB instead of ~1 GB),
3. writes the same CSV/JSON.

If anything does not match (game restarted, new items, wrong account, `--refresh`),
it **automatically falls back to a full scan**. The fast mode is therefore a convenience,
not a different data source.

When to use which:

| Situation | Mode |
|---|---|
| First run, or after a game/emulator restart | `all` (automatic fallback handles it anyway) |
| Re-reading after an upgrade, same session | `fast` |
| New relics/shards appeared and are missing | `fast --refresh` |
| You want maximum certainty | `all` |

---

## Importing into the relic planner

Every run also writes **`relics_<PlayerId>_app.json`**:

```json
{"player_id": 700340600087, "owned": {"<relic id>": 3}, "shards": {"<relic id>": 15}}
```

- `owned` maps every relic found on the account to its star count,
- `shards` maps relic ids to owned shard pieces (only non-zero entries).

Open the planner → **Load recognized relics** → pick that file. The preview shows
the star and shard change for every relic; untick anything you want to keep, then
**Apply changes**. Untouched relics keep their current state.

---

## Options

| Option | Default | Description |
|---|---|---|
| `--adb PATH` | auto | Path to `adb` / `HD-Adb.exe`. |
| `--serial ID` | auto | Device serial, e.g. `127.0.0.1:5555`. |
| `--package NAME` | auto | Game package, e.g. `com.zjcs.android.us`. |
| `--pid N` | auto | Force the account (when several are cached in memory). |
| `--out DIR` | script folder | Where CSV/JSON are written. |
| `--cache FILE` | `relic_cache.json` | Fast-read cache location. |
| `--refresh` | off | Ignore the cache and do a full scan (`fast` only). |
| `--dump DIR` | `./memdump` | Folder for the memory dump. |
| `--min-mb N` | `1` | Minimum size of a dumped region (MB). |
| `--stream` | on | Stream memory straight to the PC: no device copy and no `adb pull`. |
| `--slim` | on | Dump only il2cpp/metadata/Unity-heap regions (~1.3 GB). |
| `--full` | off | Dump every rw region (~2.5–3 GB); use if the slim scan fails. |
| `--device-dump` | off | Old mode: write the dump on the emulator and pull it (needs ~3 GB there, can freeze BlueStacks). |
| `--gzip` | off | With the stream: compress it on the device (`gzip -1`). |

Examples:
```bat
:: another emulator / custom adb
python relic_tool.py all --adb "C:\LDPlayer\LDPlayer9\adb.exe" --serial 127.0.0.1:5555

:: phone over USB
python relic_tool.py all --adb adb --serial <ID_from_adb_devices>

:: another game region
python relic_tool.py all --package com.zjcs.android.xxx
```

Launchers accept a mode as the first argument:
```bat
run_windows.bat            :: = all
run_windows.bat fast       :: = fast
run_windows.bat fast --refresh
```
```bash
./run.sh                   # = all
./run.sh fast
```

---

## How it works (and why ASLR does not break it)

1. Dumps `rw-p` regions of the process (`/proc/<pid>/mem`) through root/adb.
2. Searches the dump for the string `"PlayerItemData"` (it lives in `global-metadata`).
3. Follows the pointer to that string to rebuild the `Il2CppClass` address (`pointer - 0x10`).
4. Finds objects whose first 8 bytes equal that class pointer.
5. Reads `PlayerItemData` fields and the `ItemParamTreasure` object (stars).

Addresses are **never hardcoded**, so the ASLR shift on start does not matter.

Shard mapping: shards are separate items named `...碎片` (e.g. `63001 零号力源碎片`
is the shard of `61001 Prime Dynamo`). The quantity comes from the item's `Count` field;
relic → shard association is done by the Chinese name.

---

## Troubleshooting

- **"No root (su)"** → enable Root in BlueStacks (Settings → Advanced) and restart the emulator.
- **"No ADB device found"** → make sure BlueStacks is running and ADB is enabled; or pass `--serial 127.0.0.1:5555`.
- **"adb not found"** → pass `--adb "C:\Program Files\BlueStacks_nxt\HD-Adb.exe"` or add adb to PATH.
- **"Game Sword x Staff not found (zjcs)"** → pass `--package com.zjcs.android.us` (or the one for your region).
- **"PlayerItemData class not found"** → the dump is incomplete; run `python relic_tool.py all` again.
- **Empty result / wrong account** → add `--pid <your PlayerId>`. The game can keep item objects from an earlier login in memory; the tool picks the account with the most loaded objects and retries with a full dump if that account has almost no relics.
- **Fast read keeps falling back** → the game was restarted or new items appeared; that is expected. Use `--refresh` to rebuild the cache.
- **Not enough space** → a slim dump needs ~1.3 GB on the PC (full: ~3 GB); the emulator needs none in the default stream mode. Free space on the PC (or use `--dump` on another drive).
- **"stars were read for only X/Y relics" / "only N PlayerItemData objects"** → the inventory is not loaded. Open the **Relics** screen in game, wait for the list and star levels, then run again.
- **"PlayerItemData class not found" with slim mode** → the tool retries with `--full` automatically; you can also run `python relic_tool.py all --full`.
- **BlueStacks froze / closed during the dump** → the old `--device-dump` mode filled the emulator disk. Restart the emulator; the next `all` run cleans the leftover `/data/local/tmp/sxs_memdump` automatically and streams instead.
- **New relics after a game update** → the catalog in `relic_data/` is a snapshot; newer IDs may lack names/shards.

---

## Package contents

```
SxS_Relic_Extractor/
├─ relic_tool.py          # main script
├─ relic_data/
│  ├─ compass_relics.js   # relic catalog (EN names, rarity, element)
│  └─ treasure_names.txt  # Chinese names + shard mapping
├─ run_windows.bat        # Windows launcher
├─ run.sh                 # Linux/macOS launcher
└─ README.md
```

> **Important:** share the **whole folder** (including `relic_data/`). The `.py` file alone
> is not enough — without the catalog no relics are produced.

In the [planner repository](https://github.com/Zamerel/ZamSxSRelicPlanner) the script
lives in `extractor/` with its own `relic_data/` copy, the same layout as the zip.
A catalog kept one level up is found too, and `--data-dir` overrides both.

Generated at runtime (safe to delete):
- `relics_<PlayerId>.csv` / `.json` — results,
- `relic_cache.json` — fast-read cache (only valid for the session that created it),
- `memdump/` — raw memory dump (~1.5 GB).

---

## Safety / terms of service

- The tool **only reads** memory — it does not modify the game and sends no data anywhere.
- It requires root; reading another process's memory may violate the game's terms of service. Use at your own risk.
