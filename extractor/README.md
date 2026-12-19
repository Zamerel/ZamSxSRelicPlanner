# SxS Relic Extractor

Reads your **Sword x Staff** (`com.zjcs.android.us`) relics **from the running game's
memory only** — no save files, no screenshots, no UI automation, no network. Structures
are located dynamically, so it keeps working after a game or emulator restart (ASLR)
and on different emulators.

For every relic it extracts: `id`, English name, Chinese name, element, rarity,
**stars (0–5)**, **shards (pieces)**, `hitcount`, `active` and quantity. Results are
written to CSV and JSON, plus a small `_app.json` file that the relic planner imports.

Tested with BlueStacks 5 on Windows 11. Linux and macOS launchers are included, but
they need a rooted Android emulator or phone.

---

## What is in this package

| File | Purpose |
|---|---|
| `relic_tool.py` | The extractor itself (one file, standard library only). |
| `relic_data/compass_relics.js` | Relic catalog: English names, rarity, element. |
| `relic_data/treasure_names.txt` | Chinese item names and the relic → shard mapping. |
| `run_windows.bat` | Windows launcher (double-click). |
| `run.sh` | Linux / macOS launcher. |
| `README.md` | This file. |

> **Keep the whole folder together.** `relic_tool.py` alone produces no relics: it needs
> `relic_data/` next to it (or one level above it, or a folder given with `--data-dir`).

Generated at runtime (safe to delete):

- `relics_<PlayerId>.csv`, `relics_<PlayerId>.json` — full results,
- `relics_<PlayerId>_app.json` — the file you import into the planner,
- `relic_cache.json` — cache for the fast re-read (valid only in the same game session),
- `memdump/` — raw memory dump, about 1.3–2 GB (the size follows the game's memory).

---

## What you need

| Requirement | Details |
|---|---|
| **Python 3** | Python **3.9 or newer** (3.11/3.12 recommended). Standard library only — nothing to `pip install`. `numpy` is optional and only speeds up parsing. |
| **Emulator or phone** | BlueStacks 5 (tested), or LDPlayer / MuMu / Nox, or a rooted Android phone. |
| **Root (`su`)** | Reading `/proc/<pid>/mem` requires root. Root is **separate from ADB**: enabling ADB / USB debugging is not enough. BlueStacks up to 5.22.130 (tested: 5.22.71.1006): Settings → Advanced → Root access. Newer BlueStacks builds removed that switch — use LDPlayer 9 (see below). On a phone: the phone must be rooted. |
| **ADB** | Auto-detected in BlueStacks, LDPlayer, MuMu, Nox and `PATH`. Can be set with `--adb`. |
| **Game running** | The emulator/phone must be on with Sword x Staff launched and logged in. |
| **Disk space** | About **2 GB free on the PC** for a slim scan (3 GB to be safe; `--full` needs ~3.5 GB). In the default stream mode nothing is written to the emulator. |
| **Time** | The first run takes a few minutes (2–6 min on a typical PC). |

---

## Setup from scratch on a new Windows PC

Follow the steps in order. Nothing here needs a command line except the two checks
marked "verify".

### Step 1 — Install Python 3

1. Open <https://www.python.org/downloads/> and click **Download Python 3.x** (the
   "Windows installer (64-bit)").
2. Run the installer. On the first screen **tick "Add python.exe to PATH"**, then click
   **Install Now**.
3. Verify: press `Win`, type `cmd`, press Enter, and run:

   ```
   python --version
   ```

   You should see `Python 3.x.x`. If Windows opens the Microsoft Store instead, install
   Python from python.org as described above (the launcher can also fall back to the
   `py` launcher, which the installer sets up).

### Step 2 — Install BlueStacks and the game

1. Install **BlueStacks 5** from <https://www.bluestacks.com/> and finish its first-run
   setup.
2. Open the Play Store inside BlueStacks, sign in with a Google account, and install
   **Sword x Staff**.
3. Launch the game and log in to the account whose relics you want to read.

### Step 3 — Enable root in BlueStacks

**ADB and root are two separate switches.** ADB (Android Debug Bridge) only lets
the PC talk to the emulator; it does **not** give root. You need both enabled.

> **No "Root access" switch in Settings → Advanced?** Newer BlueStacks 5.22 builds
> (5.22.150 and later, e.g. 5.22.232) no longer show root in the UI — only ADB is
> there — and the old config-file trick does not give a working `su` on them.
> Check your version in Settings → About. Two practical choices:
>
> - **Use LDPlayer 9 instead** — the simplest option; it still has an official
>   root switch. See [Another emulator or a rooted phone](#another-emulator-or-a-rooted-phone).
> - **Install an older BlueStacks 5 build that still has the switch**, for example
>   **5.22.71.1006** (tested with this tool; Settings → Advanced shows both ADB
>   and Root access), and turn off auto-update.
>
> BlueStacks X (cloud) never has root.

1. In BlueStacks, click the **gear icon** (Settings) → **Advanced**.
2. Turn on **Root access** (some versions call it "Android root access").
   Leave **Android Debug Bridge** on as well.
3. Accept the restart prompt. **Restart the whole BlueStacks player** (not only the
   game) — the root switch does not apply to an instance that was already running.

Root is off by default. The extractor prints `[+] root = OK` when it can use `su`.
You can check by hand in `cmd` (use your BlueStacks install path):

```bat
"C:\Program Files\BlueStacks_nxt\HD-Adb.exe" shell id
"C:\Program Files\BlueStacks_nxt\HD-Adb.exe" shell su -c id
```

The first command must show `uid=2000(shell)` (this is normal) and the second
must show `uid=0(root)`. If the second prints `su: not found` or `Permission
denied`, root is not active — repeat this step and restart BlueStacks.

### Step 4 — Open the Relics screen in the game

1. Start the game and wait until it is fully loaded (no loading spinner).
2. Open your **Relics** inventory so the relic list and star levels are on screen.
3. Leave the game on that screen. This is what loads the item data into memory.

If the game is on a different screen, the tool may find only part of the inventory.

### Step 5 — Unpack this package

1. Put `SxS_Relic_Extractor.zip` on your **Desktop** or in **Documents**.
2. Right-click it → **Extract All…** → **Extract**.
3. Open the extracted folder `SxS_Relic_Extractor`. It must contain `relic_tool.py`,
   `run_windows.bat` and the `relic_data` folder.

Do not run the tool from inside the zip preview window, and do not put the folder in
`C:\Program Files` — the tool writes its output files next to itself.

### Step 6 — Run the extractor

1. Double-click **`run_windows.bat`**.
2. If Windows shows "Windows protected your PC", click **More info → Run anyway**.
3. A console window opens and prints progress. The first lines look like this:

   ```
   [+] adb  = C:\Program Files\BlueStacks_nxt\HD-Adb.exe
   [+] dev  = 127.0.0.1:5555
   [+] root = OK
   [+] game = com.zjcs.android.us
   [+] pid = 3189
   [+] slim dump: 30/479 regions, 1289.5 of 2925.6 MB
   [+] streaming 1289.5 MB straight to ...\memdump ...
   ```

4. Wait until the window prints the **RESULT** block and `Done.` Do not close it while
   the dump is running (2–6 minutes).

If the window closes immediately, run the batch file from a terminal instead so you can
read the error: open the folder, type `cmd` in the address bar and press Enter, then run
`run_windows.bat`.

### Step 7 — Check the result

The RESULT block looks like this:

```
=== RESULT ===
account: 700340600087  relics: 366
stars : {0: 93, 1: 101, 2: 59, 3: 78, 4: 33, 5: 2}
shards: relics with shards = 339  total pieces = 9765
CSV : ...\relics_700340600087.csv
JSON: ...\relics_700340600087.json
APP : ...\relics_700340600087_app.json (import this file in the relic planner)
```

- `account` is your in-game Player ID; the numbers are per star level.
- Compare `relics` with the owned count in the game (Relics → owned filter). They should
  match; small differences usually mean the Relics screen was not open (see Step 4).
- Three files appear in the folder: `.csv`, `.json` and `_app.json`.

### Step 8 — Import into the relic planner

1. Open <https://zamerel.github.io/ZamSxSRelicPlanner/>.
2. Sign in with Discord if you want the collection saved to your account.
3. Click **Load recognized relics** and choose `relics_<PlayerId>_app.json`.
4. The preview shows the star and shard change for every relic. Untick anything you want
   to keep as it is, then click **Apply changes**.

Relics that are not in the file keep their current state, so importing twice is safe.

---

## Another emulator or a rooted phone

Newer BlueStacks builds have no root switch, so **LDPlayer 9** is the simplest
replacement: its root option is part of the official settings.

### LDPlayer 9

1. Install LDPlayer 9 from <https://www.ldplayer.net/>.
2. Open its menu (☰ at the top right) → **Settings** → **Others** → turn on
   **Root permission**, click **Save settings** and let LDPlayer restart.
3. Make sure **ADB debugging** is on (Settings → Others; it is on by default and
   listens on `127.0.0.1:5555`).
4. Install Sword x Staff from the Play Store inside LDPlayer, log in, open the
   **Relics** screen (Step 4).
5. Run the extractor from the package folder. It finds LDPlayer's adb automatically;
   to be explicit:

   ```bat
   run_windows.bat all --adb "C:\LDPlayer\LDPlayer9\adb.exe" --serial 127.0.0.1:5555
   ```

   When `adb shell su -c id` returns `uid=0(root)`, the tool prints `[+] root = OK`.

### Other emulators and phones

The steps are the same, with two differences:

1. **Root** must be enabled in that emulator's settings (MuMu and Nox also have
   such an option; on a phone you need a rooted device with `su`).
2. **ADB** must be reachable. The tool auto-detects the usual install paths; if it does
   not, pass the path and the serial explicitly:

   ```bat
   python relic_tool.py all --adb "C:\LDPlayer\LDPlayer9\adb.exe" --serial 127.0.0.1:5555
   ```

   For a phone over USB, install the Android **platform-tools** (which contain `adb`),
   enable **USB debugging** in the phone's developer options, accept the RSA prompt, then:

   ```bat
   python relic_tool.py all --adb adb --serial <id from "adb devices">
   ```

On Linux/macOS use `./run.sh` (or `python3 relic_tool.py all`) instead of the `.bat` file.

---

## Reading again later

The first run writes `relic_cache.json`. While the **same game process** is still
running, a second read is much faster:

```bat
run_windows.bat fast
```

This reads only the cached objects (about 1 MB instead of ~2 GB) and typically finishes
in seconds. If the game or emulator restarted, the cache is invalid and `fast` falls back
to a full scan automatically. Use `fast --refresh` after new relics or shards appeared.

| Situation | Mode |
|---|---|
| First run, or after a game/emulator restart | `all` |
| Re-reading in the same session | `fast` |
| New relics/shards and the cache is stale | `fast --refresh` |
| You want maximum certainty | `all` |

---

## Command reference

```bat
rem slim scan (default), streamed to the PC
python relic_tool.py all
rem every rw region (~3.5 GB), if the slim scan fails
python relic_tool.py all --full
rem compress the stream on the device
python relic_tool.py all --gzip
python relic_tool.py all --pid 700340600087
rem dump only, into .\memdump
python relic_tool.py dump
rem parse an existing .\memdump
python relic_tool.py extract
rem fast read from the cache
python relic_tool.py fast
rem ignore the cache, force a full scan
python relic_tool.py fast --refresh
rem old mode: dump on the emulator, then pull
python relic_tool.py all --device-dump
```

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
| `--stream` | on | Stream memory straight to the PC: no device copy, no `adb pull`. |
| `--slim` | on | Dump only il2cpp/metadata/Unity-heap regions (1.3–2 GB). |
| `--full` | off | Dump every rw region (~3.5 GB); use if the slim scan fails. |
| `--device-dump` | off | Old mode: write the dump on the emulator and pull it (needs ~3.5 GB there, can freeze BlueStacks). |
| `--gzip` | off | With the stream: compress it on the device (`gzip -1`). |
| `--data-dir DIR` | script folder | Where `relic_data/` lives. |

Launchers accept a mode as the first argument:

```bat
rem same as "all"
run_windows.bat
rem fast re-read from the cache
run_windows.bat fast
run_windows.bat fast --refresh
```

```bash
./run.sh                   # = all
./run.sh fast
```

---

## How it works (and why ASLR does not break it)

1. Dumps the process's `rw-p` regions (`/proc/<pid>/mem`) through root/adb.
2. Searches the dump for the string `"PlayerItemData"` (it lives in `global-metadata`).
3. Follows the pointer to that string to rebuild the `Il2CppClass` address (`pointer - 0x10`).
4. Finds objects whose first 8 bytes equal that class pointer.
5. Reads the `PlayerItemData` fields and the `ItemParamTreasure` object (stars).

Addresses are **never hardcoded**, so the ASLR shift on start does not matter.

Shards are separate items named `...碎片` (e.g. `63001 零号力源碎片` is the shard of
`61001 Prime Dynamo`). The quantity comes from the item's `Count` field; the relic →
shard association is done by the Chinese name.

### Why the slim scan is enough

The whole process has ~3.5 GB of `rw-p` memory, but the extractor only needs the il2cpp
metadata, the class objects and the Unity GC heap. The default **slim scan** keeps:

- `global-metadata.dat` (the class-name strings),
- unnamed regions of at least 4 MB (Unity heap: classes and item objects),
- `[anon:Mem_*]` regions of at least 4 MB (il2cpp allocator),
- the writable `libil2cpp.so` mapping.

On this game that is about **1.3–2 GB instead of 3–3.5 GB** (and roughly twice as fast);
the exact size grows with game updates.
Dalvik/ashmem regions, graphics buffers and other file mappings are skipped. If the slim
dump ever misses the live inventory (e.g. a game update changes the allocation pattern,
or memory left over from an earlier login is bigger than the current one), the tool
retries automatically with the full dump once; you can also force it with `--full`.

The old `--device-dump` mode writes the whole dump to `/data/local/tmp` first and then
pulls it. That needs ~3.5 GB free on the emulator, doubles the I/O, and has been observed
to freeze BlueStacks — use it only as a fallback.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `python` is not recognized | Reinstall Python and tick "Add python.exe to PATH", or use `run_windows.bat` (it falls back to the `py` launcher). |
| The window opens and closes instantly | Run `run_windows.bat` from `cmd` (see Step 6) so the error stays visible. |
| `adb not found` | Pass `--adb "C:\Program Files\BlueStacks_nxt\HD-Adb.exe"`, or install Android platform-tools and add them to `PATH`. |
| `No ADB device found` | Start BlueStacks first; check `adb devices`; try `adb connect 127.0.0.1:5555`; pass `--serial`. |
| `No root (su)` | ADB works but root is not active. **ADB and root are separate switches**: enable Root access in BlueStacks (Settings → Advanced), restart BlueStacks, and check `adb shell su -c id` → `uid=0(root)`. See Step 3. The error prints what `adb shell id`, `su -c id` and `adb root` replied: `su: not found` means root is off; a non-root `uid=` means root was not granted; with several devices pass `--serial`. |
| There is no Root access switch in BlueStacks (only Android Debug Bridge) | Newer BlueStacks 5.22 builds (5.22.150+, e.g. 5.22.232) removed the root switch, and ADB alone is not root. Use **LDPlayer 9** (Settings → Others → Root permission; see "Another emulator") or install an older BlueStacks build that still has the switch (tested: **5.22.71.1006**) and turn off auto-update. |
| `Game Sword x Staff not found (zjcs)` | Pass `--package com.zjcs.android.us` (or the package for your game region). |
| `PlayerItemData class not found` | The dump is incomplete; run `python relic_tool.py all` again (the tool already retries with `--full` once). |
| `stars were read for only X/Y relics` | The inventory is not loaded: open the **Relics** screen in game, wait for the list and stars, run again. If more than one emulator or phone is connected, pass `--serial <id from "adb devices">` so the tool reads the right device. |
| Empty result / wrong account | Add `--pid <your PlayerId>`. The game can keep item objects from an earlier login in memory; the tool picks the account with the most loaded objects and retries with a full dump if that account has almost no relics. |
| `fast` keeps falling back | The game was restarted or new items appeared — that is expected. Use `--refresh` to rebuild the cache. |
| Not enough space | A slim dump needs ~2 GB on the PC (full: ~3.5 GB). Free space, or point `--dump` to another drive. The emulator needs no space in stream mode. |
| BlueStacks froze or closed during the dump | The old `--device-dump` mode filled the emulator disk. Restart the emulator; the next `all` run cleans the leftover `/data/local/tmp/sxs_memdump` automatically and streams instead. |
| Antivirus blocks `HD-Adb.exe` | Allow it, or use the `adb` from Android platform-tools with `--adb`. |
| New relics after a game update | The catalog in `relic_data/` is a snapshot; newer IDs may lack names or shard mapping. |

---

## Safety and terms of service

- The tool **only reads** memory: it does not modify the game, does not automate the UI
  and sends no data anywhere.
- It requires root; reading another process's memory may violate the game's terms of
  service. Use at your own risk.
- The dump contains a copy of the game's memory. Delete `memdump/` when you are done
  with it.
