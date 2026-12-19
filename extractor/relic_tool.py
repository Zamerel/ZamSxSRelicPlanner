#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sword x Staff (com.zjcs.android.us) - relic extractor, memory only (root).

All data comes EXCLUSIVELY from the game process memory (/proc/<pid>/mem).
No save files, no UI, no network.

ASLR-safe: addresses are NOT hardcoded. The tool:
  1. dumps rw-p regions of the process,
  2. finds the string "PlayerItemData" in the dump (it lives in global-metadata),
  3. follows the pointer to that string to rebuild Il2CppClass (pointer - 0x10),
  4. finds objects whose first 8 bytes equal the class pointer,
  5. reads PlayerItemData fields (Id, PlayerId, ItemIndex, Count, ParamDict)
     and ItemParamTreasure (star / hitcount / active).

This makes it work after every game restart and on different emulators.

Modes:
  all      slim scan + extract (source of truth); streams memory straight to the PC
           (use --full to dump every rw region, --device-dump to copy on the emulator)
  dump     memory dump only (streamed and slim by default)
  extract  parse an existing dump; also writes the fast-read cache
  fast     quick live read using the cache; falls back to a full scan
           automatically when the cache is missing/changed/invalid

Open the Relics inventory in game before a full/slim scan: the item and star
data is only guaranteed to be loaded then.

Options: --adb, --serial, --package, --pid, --out, --cache, --refresh,
         --min-mb, --dump, --data-dir, --stream / --device-dump,
         --slim / --full, --gzip
"""
import argparse
import os
import re
import struct
import json
import sys
import subprocess
import time
import bisect
import gzip as _gzip
import secrets
import shutil
import tempfile
from collections import Counter

try:                      # optional speed-up for pointer scans
    import numpy as _np
except Exception:         # numpy is not required
    _np = None

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_data_dir():
    """Locate relic_data next to the script, or one level up.

    The standalone package keeps `relic_data/` beside `relic_tool.py`. In the
    planner repository the script lives in `extractor/` and shares the catalog
    at the repository root.
    """
    local = os.path.join(HERE, "relic_data")
    if os.path.isdir(local):
        return local
    parent = os.path.join(os.path.dirname(HERE), "relic_data")
    if os.path.isdir(parent):
        return parent
    return local


DATA_DIR = _find_data_dir()

DEFAULT_PACKAGE = "com.zjcs.android.us"
DEV_DIR = "/data/local/tmp/sxs_memdump"
COM_PORTS = ("5555", "5556", "7555", "62001", "21503")

BYVAL_CLASS = 0x12
CHUNK = 8 * 1024 * 1024
PAGE = 4096
MAX_ADDRS_PER_ITEM = 3      # how many memory copies to remember per item
FAST_MIN_VALID_RATIO = 0.5  # below this the fast read is discarded -> full scan


# ============================================================================
# adb / device / root / package (auto-detection)
# ============================================================================
def which_adb(explicit):
    if explicit:
        if os.path.isfile(explicit) or shutil.which(explicit):
            return explicit
        sys.exit("[!] adb not found: %s" % explicit)
    cands = []
    env = os.environ.get("ADB")
    if env:
        cands.append(env)
    w = shutil.which("adb")
    if w:
        cands.append(w)
    cands += [
        r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe",
        r"C:\Program Files\BlueStacks\HD-Adb.exe",
        r"C:\Program Files (x86)\BlueStacks_nxt\HD-Adb.exe",
        r"C:\Program Files (x86)\BlueStacks\HD-Adb.exe",
        r"C:\LDPlayer\LDPlayer9\adb.exe",
        r"C:\LDPlayer\LDPlayer4\adb.exe",
        r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
        r"C:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\adb.exe",
        r"C:\Program Files\Nox\bin\adb.exe",
        r"C:\Program Files (x86)\Nox\bin\adb.exe",
        "/usr/bin/adb",
        "/usr/local/bin/adb",
        os.path.expanduser("~/Library/Android/sdk/platform-tools/adb"),
        os.path.expanduser("~/Android/Sdk/platform-tools/adb"),
    ]
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return c
        except OSError:
            pass
    sys.exit("[!] adb not found.\n"
             "    Pass it manually:  --adb \"C:\\Program Files\\BlueStacks_nxt\\HD-Adb.exe\"\n"
             "    or add adb to PATH.")


def find_serial(adb, explicit):
    if explicit:
        if ":" in explicit:
            subprocess.run([adb, "connect", explicit], capture_output=True, timeout=30)
        return explicit
    for port in COM_PORTS:
        subprocess.run([adb, "connect", "127.0.0.1:" + port],
                       capture_output=True, timeout=10)
    out = subprocess.run([adb, "devices"], capture_output=True, timeout=30) \
        .stdout.decode("utf-8", "replace")
    devs = []
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) >= 2 and p[1] == "device":
            devs.append(p[0])
    if not devs:
        sys.exit("[!] No ADB device found.\n"
                 "    1) start BlueStacks/emulator with the game running,\n"
                 "    2) enable ADB (BlueStacks: Settings > Advanced),\n"
                 "    3) or pass --serial 127.0.0.1:5555")
    if len(devs) > 1:
        print("[i] Multiple devices:", devs, "-> using", devs[0], "(override with --serial)")
    return devs[0]


def run(adb, serial, *args, timeout=120):
    cmd = [adb]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    return subprocess.run(cmd, capture_output=True, timeout=timeout)


# How to run a command as root on the device; chosen by check_root().
# ["su", "-c"] on BlueStacks / LDPlayer / MuMu / rooted phones. Empty when
# adb shell is already root (adbd started as root, e.g. via "adb root").
ROOT_CMD = ["su", "-c"]


def _shell(adb, serial, *cmd):
    r = run(adb, serial, "shell", *cmd, timeout=30)
    return (r.stdout + r.stderr).decode("utf-8", "replace").strip()


def _is_root_id(out):
    return re.search(r"\buid=0\b", out) is not None


def check_root(adb, serial):
    """Make sure device commands can run as root and pick the working method.

    ADB access alone is not root: emulators have a separate root setting and
    most of them expose root through `su`. A few start adbd as root instead
    (plain shell is root, or `adb root` switches it).
    """
    global ROOT_CMD

    shell_id = _shell(adb, serial, "id")
    if _is_root_id(shell_id):
        ROOT_CMD = []
        return

    attempts = (["su", "-c"], ["/system/xbin/su", "-c"],
                ["/system/bin/su", "-c"], ["su", "0"])
    first_reply = "no output"
    for prefix in attempts:
        out = _shell(adb, serial, *prefix, "id")
        if _is_root_id(out):
            ROOT_CMD = prefix
            if prefix != ["su", "-c"]:
                print("[i] using root command: %s" % " ".join(prefix))
            return
        if first_reply == "no output" and out:
            first_reply = out

    r = run(adb, serial, "root", timeout=30)
    adb_root_reply = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    time.sleep(1.0)
    reconnect(adb, serial)
    if _is_root_id(_shell(adb, serial, "id")):
        ROOT_CMD = []
        print("[i] adb shell is running as root (adb root)")
        return

    sys.exit(
        "[!] No root (su).\n"
        "    ADB works, but commands cannot be run as root on the device.\n"
        "    'adb shell id' replied: %s\n"
        "    'su -c id' replied: %s\n"
        "    'adb root' replied: %s\n"
        "\n"
        "    Root is a separate setting from ADB / USB debugging:\n"
        "      BlueStacks 5: Settings > Advanced > Root access -> ON, then\n"
        "                    Restart BlueStacks when asked (ADB alone is not root).\n"
        "      LDPlayer:     Settings > Other settings > ROOT permission -> ON, reboot.\n"
        "      MuMu / Nox:   enable root in the emulator settings, then restart it.\n"
        "      Phone:        the phone must be rooted (su/Magisk); a stock phone\n"
        "                    cannot read another app's memory.\n"
        "\n"
        "    After enabling root, check in a terminal:\n"
        "      adb shell su -c id    should print: uid=0(root) ..."
        % (shell_id[:200] or "(no output)", first_reply[:200],
           adb_root_reply[:200] or "(no output)"))


def detect_package(adb, serial, explicit):
    if explicit:
        return explicit
    r = run(adb, serial, "shell", "pm", "list", "packages", timeout=60)
    pkgs = []
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if line.startswith("package:"):
            pkgs.append(line.split("package:", 1)[1].strip())
    cand = [p for p in pkgs if "zjcs" in p.lower()]
    if DEFAULT_PACKAGE in cand:
        return DEFAULT_PACKAGE
    if cand:
        print("[i] Found game packages:", cand, "-> using", cand[0])
        return cand[0]
    sys.exit("[!] Game Sword x Staff not found (package containing 'zjcs').\n"
             "    Pass it manually: --package com.zjcs.android.us")


def resolve_connection(args):
    args.adb = which_adb(getattr(args, "adb", None))
    args.serial = find_serial(args.adb, getattr(args, "serial", None))
    print("[+] adb  =", args.adb)
    print("[+] dev  =", args.serial)
    check_root(args.adb, args.serial)
    print("[+] root = OK")
    args.package = detect_package(args.adb, args.serial, getattr(args, "package", None))
    print("[+] game =", args.package)


def get_pid(args):
    out = run(args.adb, args.serial, "shell", *ROOT_CMD,
              "pidof %s" % args.package, timeout=30).stdout.decode().strip()
    if not out:
        sys.exit("[!] Game is not running (pidof %s empty). Start it first."
                 % args.package)
    return int(out.split()[0])


# ============================================================================
# Memory dump
# ============================================================================
def _stream_parse(stream, out_dir, marker, chunk=1 << 20, timeout=0, on_region=None):
    """Unpacks the device stream into per-region files; returns index lines.

    The device script prints a random ``marker`` before every region; the bytes
    between two markers are that region's memory. Short regions (unreadable
    pages) are fine because sizes are measured, not assumed.
    """
    token = marker.encode()
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    marker_file = os.path.join(out_dir, "index.txt")
    buf = b""
    entries = []
    current = None  # [i, start_hex, declared, perms, fh, written]
    done = False
    started = time.time()

    def write_current(part):
        if current and part:
            current[4].write(part)
            current[5] += len(part)

    def close_current():
        nonlocal current
        if current:
            entries.append("%d %s %d %d %s" % (current[0], current[1], current[2],
                                               current[5], current[3]))
            current[4].close()
            current = None

    while not done:
        if timeout and time.time() - started > timeout:
            raise SystemExit("[!] stream timed out after %d s" % timeout)
        data = stream.read(chunk)
        if not data:
            break
        buf += data
        while True:
            idx = buf.find(token)
            if idx < 0:
                keep = len(token) - 1
                if current and len(buf) > keep:
                    write_current(buf[:-keep])
                    buf = buf[-keep:]
                break
            write_current(buf[:idx])
            close_current()
            nl = buf.find(b"\n", idx)
            if nl < 0:
                buf = buf[idx:]
                break
            header = buf[idx + len(token):nl].decode("ascii", "replace").strip()
            buf = buf[nl + 1:]
            if header == "DONE":
                done = True
                break
            fields = header.split()
            if len(fields) != 4:
                raise SystemExit("[!] bad stream header: %r" % header)
            try:
                i = int(fields[0]); start_hex = fields[1]
                declared = int(fields[2]); perms = fields[3]
            except ValueError:
                raise SystemExit("[!] bad stream header: %r" % header)
            fh = open(os.path.join(out_dir, "%05d.bin" % i), "wb")
            current = [i, start_hex, declared, perms, fh, 0]
            if on_region:
                on_region(len(entries) + 1, i, start_hex, declared)
    write_current(buf)
    close_current()
    if not entries:
        raise SystemExit("[!] the device stream produced no regions")
    with open(marker_file, "w", encoding="utf-8") as fh:
        fh.write("\n".join(entries) + "\n")
    return entries


def _stream_dump(adb, serial, pid, regs, local, use_gzip, timeout):
    nonce = secrets.token_hex(8)
    marker = "@SXS-%s" % nonce
    lines = ["#!/system/bin/sh", "PID=%d" % pid]
    for i, (s, sz, perms, _name) in enumerate(regs):
        lines.append("echo '%s %d %x %d %s'" % (marker, i, s, sz, perms))
        lines.append("dd if=/proc/$PID/mem bs=4096 skip=%d count=%d 2>/dev/null"
                     % (s // 4096, sz // 4096))
    lines.append("echo '%s DONE'" % marker)
    script = "\n".join(lines) + "\n"

    tmp = os.path.join(tempfile.gettempdir(), "sxs_stream_%d.sh" % os.getpid())
    with open(tmp, "w", newline="\n", encoding="utf-8") as f:
        f.write(script)
    run(adb, serial, "push", tmp, "/data/local/tmp/sxs_stream.sh", timeout=30)
    os.remove(tmp)

    if os.path.isdir(local):
        shutil.rmtree(local)
    os.makedirs(local, exist_ok=True)

    remote = "sh /data/local/tmp/sxs_stream.sh"
    if use_gzip:
        remote += " | gzip -1"
    cmd = [adb] + (["-s", serial] if serial else []) + ["exec-out", *ROOT_CMD, remote]
    total_mb = sum(r[1] for r in regs) / 1048576.0
    print("[+] streaming %.1f MB straight to %s%s ..."
          % (total_mb, local, " (gzip -1 on device)" if use_gzip else ""))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    src = proc.stdout
    if use_gzip:
        src = _gzip.GzipFile(fileobj=src)

    def progress(done, i, start_hex, declared):
        if done % 50 == 0:
            print("    region %d/%d  started 0x%s (%.1f MB)"
                  % (done, len(regs), start_hex, declared / 1048576.0), flush=True)

    try:
        entries = _stream_parse(src, local, marker, timeout=timeout, on_region=progress)
    except BaseException:
        proc.kill()
        raise
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        try:
            code = proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait()
    if code != 0:
        raise SystemExit("[!] device stream failed (exit %s)" % code)
    run(adb, serial, "shell", *ROOT_CMD, "rm -f /data/local/tmp/sxs_stream.sh", timeout=30)
    print("[+] streamed %d regions" % len(entries))
    return local


def reconnect(adb, serial):
    """Best-effort reconnect for network adb targets (BlueStacks drops idle links)."""
    if serial and ":" in serial:
        subprocess.run([adb, "connect", serial], capture_output=True, timeout=60)


class ExtractFailed(Exception):
    """Recoverable extraction failure.

    retry_full=False means a full dump cannot help (the game simply has not
    loaded the inventory yet); True means a missing memory region is likely.
    """

    def __init__(self, msg, retry_full=True):
        super().__init__(msg)
        self.retry_full = retry_full


# A slim dump keeps only regions that can hold the il2cpp metadata, class objects
# and the Unity GC heap. Everything else (dalvik/ashmem, graphics buffers, file
# mappings) is skipped. The GC chunk with the live inventory can be as small as
# ~16 MB, while stale chunks left by earlier logins are often bigger, so keep a
# low threshold: a few extra MB are much cheaper than reading an old account.
# Sizes are a safety margin; --full readdumps everything.
SLIM_MIN_BLANK = 4 * 1024 * 1024
SLIM_MIN_MEM = 4 * 1024 * 1024


def slim_keep(name, size):
    if "global-metadata.dat" in name:
        return True
    if name.startswith("[anon:Mem_") and size >= SLIM_MIN_MEM:
        return True
    if "libil2cpp.so" in name:
        return True
    return not name and size >= SLIM_MIN_BLANK


def _free_mb(path):
    try:
        return shutil.disk_usage(path).free / 1048576.0
    except OSError:
        return None


def do_dump(args):
    resolve_connection(args)
    adb, serial = args.adb, args.serial
    local = os.path.abspath(args.dump)
    minsz = int(args.min_mb * 1024 * 1024)

    # Drop files from a previous dump. The new index only lists the new regions,
    # but stale .bin files would keep occupying disk (and can fill it up).
    if os.path.isdir(local):
        for name in os.listdir(local):
            if name == "index.txt" or (name.endswith(".bin") and name[:-4].isdigit()):
                try:
                    os.remove(os.path.join(local, name))
                except OSError:
                    pass

    # A crashed/frozen run can leave a multi-GB dump on the emulator and fill
    # its disk. Clear leftovers before doing anything else.
    run(adb, serial, "shell", *ROOT_CMD,
        "rm -rf %s /data/local/tmp/sxs_dump.sh /data/local/tmp/sxs_stream.sh" % DEV_DIR,
        timeout=120)

    pid = get_pid(args)
    args._process_pid = pid
    print("[+] pid =", pid)

    maps = run(adb, serial, "exec-out", *ROOT_CMD,
               "cat /proc/%d/maps" % pid, timeout=60).stdout.decode("utf-8", "replace")
    regs = []
    for line in maps.splitlines():
        parts = line.split(None, 5)
        m = re.match(r"([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+", line)
        if not m:
            continue
        s, e, perms = int(m.group(1), 16), int(m.group(2), 16), m.group(3)
        if not perms.startswith("rw"):
            continue
        sz = e - s
        if sz >= minsz:
            name = parts[5].strip() if len(parts) > 5 else ""
            regs.append((s, sz, perms, name))
    regs.sort()
    total_all = sum(r[1] for r in regs) / 1048576.0
    if getattr(args, "slim", True):
        kept = [r for r in regs if slim_keep(r[3], r[1])]
        if kept and len(kept) < len(regs):
            kept_mb = sum(r[1] for r in kept) / 1048576.0
            print("[+] slim dump: %d/%d regions, %.1f of %.1f MB (use --full to dump everything)"
                  % (len(kept), len(regs), kept_mb, total_all))
            regs = kept
            args._slim_used = True
    regs.sort()
    total = sum(r[1] for r in regs) / 1048576.0
    print("[+] rw-p regions >= %.0f MB: %d, total %.1f MB (dump ~%.1f GB)"
          % (args.min_mb, len(regs), total, total / 1024.0))

    need_mb = total + 256
    free_mb = _free_mb(os.path.dirname(local) or ".")
    if free_mb is not None and free_mb < need_mb:
        sys.exit("[!] Not enough free disk space for the dump: need ~%.0f MB in %s, free %.0f MB.\n"
                 "    Free some space or pass --dump <other folder>."
                 % (need_mb, os.path.dirname(local) or ".", free_mb))

    if getattr(args, "stream", True):
        local = _stream_dump(adb, serial, pid, regs, local,
                             getattr(args, "gzip", False), args.dump_timeout)
        if not os.path.exists(os.path.join(local, "index.txt")):
            sys.exit("[!] stream produced no index.txt in %s" % local)
        print("[+] dump ready:", local)
        return local

    print("[i] Classic device dump writes ~%.0f MB to %s on the emulator." % (total, DEV_DIR))
    lines = ["#!/system/bin/sh", 'DIR="%s"' % DEV_DIR, 'rm -rf "$DIR"',
             'mkdir -p "$DIR"', ': > "$DIR/index.txt"', "PID=%d" % pid]
    for i, (s, sz, perms, _name) in enumerate(regs):
        lines.append('f="$DIR/%05d.bin"' % i)
        # sh has 32-bit arithmetic -> precomputed decimal literals
        lines.append('dd if=/proc/$PID/mem of="$f" bs=4096 skip=%d count=%d 2>/dev/null'
                     % (s // 4096, sz // 4096))
        lines.append('echo "%d %x %d $(stat -c %%s "$f" 2>/dev/null) %s" >> "$DIR/index.txt"'
                     % (i, s, sz, perms))
    lines += ["sync", "echo DONE %d" % len(regs)]
    script = "\n".join(lines) + "\n"

    tmp = os.path.join(tempfile.gettempdir(), "sxs_dump_%d.sh" % os.getpid())
    with open(tmp, "w", newline="\n", encoding="utf-8") as f:
        f.write(script)
    run(adb, serial, "push", tmp, "/data/local/tmp/sxs_dump.sh", timeout=30)
    os.remove(tmp)

    print("[+] dumping memory on device (this may take a while)...")
    r = run(adb, serial, "shell", *ROOT_CMD, "sh /data/local/tmp/sxs_dump.sh",
            timeout=args.dump_timeout)
    print("   ", r.stdout.decode("utf-8", "replace").strip()[-200:])

    if os.path.isdir(local):
        shutil.rmtree(local)
    os.makedirs(local, exist_ok=True)
    # BlueStacks often drops the adb TCP link during a long dump; reconnect
    # before touching the device again and retry the pull if it was cut off.
    reconnect(adb, serial)
    # dd can leave the dump readable by root only; make sure the adb shell user can pull it.
    run(adb, serial, "shell", *ROOT_CMD, "chmod -R a+rX %s" % DEV_DIR, timeout=120)
    print("[+] pulling dump to", local)
    found = None
    for attempt in range(1, 4):
        if attempt > 1:
            print("[i] retrying adb pull (%d/3)..." % attempt)
            reconnect(adb, serial)
        pull = run(adb, serial, "pull", DEV_DIR, local, timeout=args.pull_timeout)
        if pull.returncode != 0:
            print("    adb pull:", (pull.stdout + pull.stderr).decode("utf-8", "replace").strip()[-400:])
        sub = os.path.join(local, os.path.basename(DEV_DIR))
        for cand in (local, sub):
            if os.path.exists(os.path.join(cand, "index.txt")):
                found = cand
                break
        if found:
            break
    if not found:
        sys.exit("[!] adb pull did not copy the dump into %s.\n"
                 "    The dump is still on the device at %s.\n"
                 "    Retry it manually: adb pull %s \"%s\"\n"
                 "    Then extract without dumping: python relic_tool.py extract --dump \"%s\"\n"
                 "    Next time use --stream (default) so nothing is written to the emulator."
                 % (local, DEV_DIR, DEV_DIR, local, local))
    local = found
    print("[+] dump ready:", local)
    run(adb, serial, "shell", *ROOT_CMD, "rm -rf %s" % DEV_DIR, timeout=30)
    return local


# ============================================================================
# Backends: dump file reader and live adb reader
# ============================================================================
class Dump:
    def __init__(self, root):
        self.root = root
        self.regs = []
        idx = os.path.join(root, "index.txt")
        if not os.path.exists(idx):
            sys.exit("[!] Missing %s (wrong --dump?)." % idx)
        for line in open(idx, encoding="utf-8", errors="replace"):
            f = line.split()
            if len(f) < 4:
                continue
            try:
                i = int(f[0]); s = int(f[1], 16); sz = int(f[2])
                real = int(f[3]) if f[3] else 0
            except ValueError:
                continue
            p = os.path.join(root, "%05d.bin" % i)
            if real > 0 and os.path.exists(p):
                self.regs.append((s, sz, real, p))
        self.regs.sort()
        self.starts = [r[0] for r in self.regs]
        self._fh = {}

    def _fh_for(self, p):
        fh = self._fh.get(p)
        if fh is None:
            fh = open(p, "rb")
            self._fh[p] = fh
        return fh

    def read(self, va, size):
        out = bytearray()
        cur, end = va, va + size
        while cur < end:
            i = bisect.bisect_right(self.starts, cur) - 1
            if i < 0:
                break
            s, sz, real, p = self.regs[i]
            if cur >= s + real:
                break
            off = cur - s
            n = min(end - cur, real - off)
            fh = self._fh_for(p)
            fh.seek(off)
            chunk = fh.read(n)
            if not chunk:
                break
            out += chunk
            cur += len(chunk)
        return bytes(out)

    def i32(self, va):
        d = self.read(va, 4)
        return struct.unpack("<i", d)[0] if len(d) == 4 else None

    def i64(self, va):
        d = self.read(va, 8)
        return struct.unpack("<q", d)[0] if len(d) == 8 else None

    def u64(self, va):
        d = self.read(va, 8)
        return struct.unpack("<Q", d)[0] if len(d) == 8 else None

    def cstr(self, va, limit=128):
        b = self.read(va, limit)
        z = b.find(b"\x00")
        return (b[:z] if z >= 0 else b).decode("utf-8", "replace")

    def scan(self, needles, align=1):
        """Find all occurrences of any needle."""
        if not needles:
            return []
        needles = list(needles)
        if len(needles) == 1:
            return self._scan_single(needles[0], align)
        return self._scan_loop(needles, align)

    def _regions_data(self, maxlen):
        for s, sz, real, p in self.regs:
            with open(p, "rb") as fh:
                base = 0
                tail = b""
                while True:
                    data = fh.read(CHUNK)
                    if not data:
                        break
                    buf = tail + data
                    buf_start = base - len(tail)
                    yield s, buf, buf_start, len(tail)
                    tail = buf[-(maxlen - 1):] if maxlen > 1 else b""
                    base += len(data)

    def _scan_single(self, needle, align):
        res = []
        for s, buf, buf_start, _ in self._regions_data(len(needle)):
            pos = buf.find(needle)
            while pos >= 0:
                va = s + buf_start + pos
                if align <= 1 or va % align == 0:
                    res.append((va, needle))
                pos = buf.find(needle, pos + 1)
        return res

    def _scan_loop(self, needles, align):
        res = []
        maxlen = max(len(n) for n in needles)
        for s, buf, buf_start, _ in self._regions_data(maxlen):
            for nd in needles:
                pos = buf.find(nd)
                while pos >= 0:
                    va = s + buf_start + pos
                    if align <= 1 or va % align == 0:
                        res.append((va, nd))
                    pos = buf.find(nd, pos + 1)
        return res

    def _scan_words_np(self, targets, align=8):
        """Vectorised search for aligned 8-byte words (optional, needs numpy).

        One sequential pass over the dump; regions are page aligned, so every
        word at a multiple of 8 is already aligned in the virtual address too.
        """
        vals = _np.array(sorted(set(targets)), dtype="<u8")
        res = []
        for s, sz, real, p in self.regs:
            if s % align:
                continue
            with open(p, "rb") as fh:
                base = 0
                while True:
                    data = fh.read(CHUNK)
                    if not data:
                        break
                    n = len(data) // 8
                    if n:
                        arr = _np.frombuffer(data, dtype="<u8", count=n)
                        pos = _np.searchsorted(vals, arr)
                        _np.clip(pos, 0, len(vals) - 1, out=pos)
                        idx = _np.nonzero(vals[pos] == arr)[0]
                        for i in idx:
                            res.append(s + base + int(i) * 8)
                    base += len(data)
        return res

    def scan_ptr(self, target, align=8):
        if _np is not None and align == 8:
            return self._scan_words_np([target], align)
        return [va for va, _ in self.scan([struct.pack("<Q", target)], align)]

    def scan_ptr_any(self, targets, align=8):
        """Addresses of aligned 8-byte words equal to any of `targets`.

        With numpy: one vectorised pass. Without numpy: targets normally come
        from one region (metadata) and share high bytes, so we scan for that
        shared suffix once and verify candidates in place, instead of one full
        pass per target.
        """
        if not targets:
            return []
        if _np is not None and align == 8:
            return self._scan_words_np(targets, align)
        vals = set(targets)
        ptrs = [struct.pack("<Q", t) for t in targets]
        anchor = off = None
        for w in (4, 3, 2):
            tail = ptrs[0][8 - w:]
            if all(p[8 - w:] == tail for p in ptrs):
                anchor, off = tail, 8 - w
                break
        if anchor is None:
            return [va for va, _ in self.scan(ptrs, align)]
        res = []
        for s, buf, buf_start, _ in self._regions_data(len(anchor)):
            pos = buf.find(anchor)
            while pos >= 0:
                poff = pos - off
                if poff >= 0:
                    va = s + buf_start + poff
                    if va % align == 0 and int.from_bytes(buf[poff:poff + 8], "little") in vals:
                        res.append(va)
                pos = buf.find(anchor, pos + 1)
        return res

    def find_class(self, name):
        nameb = name.encode() + b"\x00"
        str_hits = [va for va, _ in self.scan([nameb], align=1)]
        if not str_hits:
            return []
        out, seen = [], set()
        for p in self.scan_ptr_any(str_hits, align=8):
            a = struct.unpack("<Q", self.read(p, 8))[0]
            klass = p - 0x10
            if klass in seen:
                continue
            if self.u64(klass + 0x10) != a:
                continue
            t = self.read(klass + 0x2A, 1)
            if not t or t[0] != BYVAL_CLASS:
                continue
            ns = self.cstr(self.u64(klass + 0x18) or 0, 64)
            seen.add(klass)
            out.append((klass, ns))
        return out

    def find_instances(self, klass):
        return self.scan_ptr(klass, align=8)


class AdbBackend:
    """Live process memory reader with a page cache.

    `device_read(page_addr, npages)` must return raw bytes for that page range.
    It is injectable so the exact same logic can be tested against a dump.
    """
    def __init__(self, device_read):
        self.device_read = device_read
        self.pages = {}
        self.fetched_pages = 0

    def _fetch_pages(self, pages):
        pages = sorted(set(pages))
        runs = []
        for p in pages:
            if runs and p == runs[-1][1] + PAGE:
                runs[-1][1] = p
            else:
                runs.append([p, p])
        for a, b in runs:
            n = (b - a) // PAGE + 1
            data = self.device_read(a, n) or b""
            self.fetched_pages += n
            for k in range(n):
                self.pages[a + k * PAGE] = data[k * PAGE:(k + 1) * PAGE].ljust(PAGE, b"\x00")

    def prefetch(self, ranges):
        if not ranges:
            return
        pgs = []
        for va, size in ranges:
            if size <= 0:
                continue
            s = va // PAGE * PAGE
            e = (va + size + PAGE - 1) // PAGE * PAGE
            pgs.extend(range(s, e, PAGE))
        miss = [p for p in pgs if p not in self.pages]
        if miss:
            self._fetch_pages(miss)

    def read(self, va, size):
        if size <= 0:
            return b""
        s = va // PAGE * PAGE
        e = (va + size + PAGE - 1) // PAGE * PAGE
        miss = [p for p in range(s, e, PAGE) if p not in self.pages]
        if miss:
            self._fetch_pages(miss)
        buf = b"".join(self.pages.get(p, b"") for p in range(s, e, PAGE))
        off = va - s
        return buf[off:off + size]

    def i32(self, va):
        d = self.read(va, 4)
        return struct.unpack("<i", d)[0] if len(d) == 4 else None

    def i64(self, va):
        d = self.read(va, 8)
        return struct.unpack("<q", d)[0] if len(d) == 8 else None

    def u64(self, va):
        d = self.read(va, 8)
        return struct.unpack("<Q", d)[0] if len(d) == 8 else None

    def cstr(self, va, limit=128):
        b = self.read(va, limit)
        z = b.find(b"\x00")
        return (b[:z] if z >= 0 else b).decode("utf-8", "replace")


def make_adb_device_read(adb, serial, pid):
    def f(page_addr, npages):
        cmd = [adb]
        if serial:
            cmd += ["-s", serial]
        cmd += ["exec-out", *ROOT_CMD,
                "dd if=/proc/%d/mem bs=4096 skip=%d count=%d 2>/dev/null"
                % (pid, page_addr // PAGE, npages)]
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        return r.stdout
    return f


# ============================================================================
# Helpers
# ============================================================================
def pick_class(dump, name, namespace=None):
    cands = dump.find_class(name)
    if namespace is not None:
        cands = [(k, ns) for k, ns in cands if ns == namespace]
    if not cands:
        return None
    best = None
    for k, ns in cands:
        n = len(dump.find_instances(k))
        if best is None or n > best[1]:
            best = (k, n, ns)
    return best[0] if best else None


def dict_values(dump, d):
    if not d:
        return []
    arr = dump.u64(d + 0x18)
    if not arr:
        return []
    n = dump.i32(arr + 0x18)
    if n is None or n < 0 or n > 20000:
        return []
    data = dump.read(arr + 0x20, n * 0x18)
    out = []
    for i in range(len(data) // 0x18):
        h, nxt, k, pad, v = struct.unpack_from("<iiiiQ", data, i * 0x18)
        if h >= 0 and v:
            out.append(v)
    return out


def load_static(data_dir):
    BT = chr(96)
    js_path = os.path.join(data_dir, "compass_relics.js")
    names_path = os.path.join(data_dir, "treasure_names.txt")
    catalog = {}
    if os.path.exists(js_path):
        js = open(js_path, encoding="utf-8").read()
        pat = re.compile(
            r"\{id:" + BT + r"treasure_(\d+)" + BT +
            r",name:" + BT + r"([^" + BT + r"]*)" + BT +
            r",rarity:" + BT + r"([^" + BT + r"]*)" + BT +
            r",element:" + BT + r"([^" + BT + r"]*)" + BT +
            r"(?:,region:" + BT + r"([^" + BT + r"]*)" + BT + r")?"
        )
        for m in pat.finditer(js):
            catalog[int(m.group(1))] = (
                m.group(2), m.group(3), m.group(4), m.group(5) or "")
    cn = {}
    if os.path.exists(names_path):
        for line in open(names_path, encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if len(p) >= 2 and p[0].isdigit():
                cn[int(p[0])] = p[1]
    name_to_shard = {}
    for i, nm in cn.items():
        if nm.endswith("碎片"):
            name_to_shard.setdefault(nm[:-2], i)
    relic_to_shard = {}
    for rid in catalog:
        base = cn.get(rid)
        if base and base in name_to_shard:
            relic_to_shard[rid] = name_to_shard[base]
    return catalog, cn, relic_to_shard


def build_rows(items, catalog, cn, relic_to_shard, my_pid):
    qty = Counter()
    for it in items.values():
        qty[it["id"]] += it.get("count") or 0
    rows = []
    for it in items.values():
        iid = it["id"]
        if iid not in catalog:
            continue
        name, rarity, element, region = catalog[iid]
        sid = relic_to_shard.get(iid)
        rows.append(dict(
            id=iid, name=name, name_cn=cn.get(iid, ""),
            element=element, rarity=rarity, region=region,
            star=it.get("star"), shards=(qty.get(sid, 0) if sid else 0),
            shard_id=sid or "",
            hitcount=it.get("hit"), active=it.get("active"),
            count=it.get("count"),
        ))
    order_e = {"Wind": 0, "Water": 1, "Fire": 2, "Light": 3, "Dark": 4}
    order_r = {"Rainbow": 0, "SSR": 1, "SR": 2, "R": 3}
    rows.sort(key=lambda r: (order_e.get(r["element"], 9),
                             order_r.get(r["rarity"], 9),
                             -(r["star"] or 0), r["name"]))
    return rows


def write_output(rows, my_pid, out_dir):
    if not rows:
        raise ExtractFailed(
            "No relics in the result for account %d (wrong --pid, or its inventory is "
            "not loaded)." % my_pid, retry_full=True)
    os.makedirs(out_dir, exist_ok=True)
    base = "relics_%d" % my_pid
    csv_path = os.path.join(out_dir, base + ".csv")
    import csv as _csv
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = _csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    stars = Counter(r["star"] for r in rows)
    summary = dict(
        player_id=my_pid, relics=len(rows),
        star_distribution=dict(sorted(stars.items(), key=lambda x: (x[0] is None, x[0]))),
        total_shards=sum(r["shards"] for r in rows),
        relics_with_shards=sum(1 for r in rows if r["shards"] > 0),
        by_rarity={k: sum(1 for r in rows if r["rarity"] == k)
                   for k in ["Rainbow", "SSR", "SR", "R"]},
        by_element={k: sum(1 for r in rows if r["element"] == k)
                    for k in ["Wind", "Water", "Fire", "Light", "Dark"]},
    )
    json_path = os.path.join(out_dir, base + ".json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(dict(summary=summary, relics=rows), f, ensure_ascii=False, indent=1)
    app_path = os.path.join(out_dir, base + "_app.json")
    with open(app_path, "w", encoding="utf-8") as f:
        json.dump(dict(
            player_id=my_pid,
            owned={str(r["id"]): (r["star"] or 0) for r in rows},
            shards={str(r["id"]): r["shards"] for r in rows if r["shards"]},
        ), f, ensure_ascii=False, indent=1)
    print("\n=== RESULT ===")
    print("account:", my_pid, " relics:", len(rows))
    print("stars :", summary["star_distribution"])
    print("shards: relics with shards =", summary["relics_with_shards"],
          " total pieces =", summary["total_shards"])
    print("CSV :", csv_path)
    print("JSON:", json_path)
    print("APP :", app_path, "(import this file in the relic planner)")
    return summary


# ============================================================================
# Fast-read cache
# ============================================================================
def load_cache(path):
    if not os.path.exists(path):
        return None
    try:
        c = json.load(open(path, encoding="utf-8"))
        if c.get("version") != 2:
            return None
        return c
    except Exception:
        return None


def save_cache(path, package, process_pid, player_id, klass_pc, klass_ipt, items):
    cache = dict(
        version=2, saved_at=int(time.time()),
        package=package or "", process_pid=process_pid or 0,
        player_id=player_id,
        klass_playeritem=klass_pc,
        klass_paramtreasure=klass_ipt,
        items={str(k): {"id": v["id"], "addrs": v.get("addrs", [])}
               for k, v in items.items()},
    )
    json.dump(cache, open(path, "w", encoding="utf-8"), indent=0)
    print("[+] fast-read cache saved:", path)


class FastInvalid(Exception):
    pass


# ============================================================================
# Extraction - full (from a dump)
# ============================================================================
def run_extract_full(args, process_pid=0, package=""):
    catalog, cn, relic_to_shard = load_static(args.data_dir)
    if not catalog:
        sys.exit("[!] Relic catalog missing: %s\n"
                 "    Make sure 'relic_data' sits next to the script."
                 % os.path.join(args.data_dir, "compass_relics.js"))

    dump = Dump(args.dump)
    print("[+] regions in dump:", len(dump.regs))

    pc = pick_class(dump, "PlayerItemData", "Common")
    if not pc:
        raise ExtractFailed(
            "PlayerItemData class not found (the dump is incomplete or the game was not running).")
    print("[+] PlayerItemData class = %#x" % pc)

    ipt = pick_class(dump, "ItemParamTreasure", "Common")
    print("[+] ItemParamTreasure class =", ("%#x" % ipt) if ipt else "not found")

    objs = dump.find_instances(pc)
    print("[+] PlayerItemData instances:", len(objs))
    if len(objs) < 200:
        hint = " Open the Relics inventory in game, wait until the relics are visible, then run again."
        if getattr(args, "_slim_used", False):
            hint += " If the inventory is already open, retry with --full."
        raise ExtractFailed("only %d PlayerItemData objects found.%s" % (len(objs), hint),
                            retry_full=False)

    pid_counts = Counter()
    relic_counts = Counter()
    for va in objs:
        pid = dump.i64(va + 0x18)
        iid = dump.i32(va + 0x28)
        if pid is not None and iid is not None and iid > 0:
            pid_counts[pid] += 1
            if iid in catalog:
                relic_counts[pid] += 1
    print("[+] accounts in memory (PlayerId: objects / relics / other):")
    for pid, c in pid_counts.most_common(6):
        r = relic_counts.get(pid, 0)
        print("      %-16d %d / %d / %d" % (pid, c, r, c - r))

    sane = [(p, c) for p, c in pid_counts.items() if 10**11 <= p <= 9 * 10**13]
    # A live account has the whole bag loaded (relics *and* equipment/materials),
    # while memory left from another login is usually relic-heavy. Score on the
    # smaller of the two counts so a pure relic cache cannot win.
    sane.sort(key=lambda x: (min(relic_counts.get(x[0], 0), x[1] - relic_counts.get(x[0], 0)),
                             x[1]), reverse=True)
    if args.pid:
        my_pid = args.pid
    else:
        my_pid = sane[0][0] if sane else pid_counts.most_common(1)[0][0]
    print("[+] selected account (override with --pid):", my_pid)
    if not args.pid and len(sane) > 1:
        print("[i] %d accounts in memory; using %d. Others: %s"
              % (len(sane), my_pid, ", ".join(str(p) for p, _ in sane[1:4])))
        if sane[0][1] < 1.5 * sane[1][1]:
            raise ExtractFailed(
                "multiple accounts have a similar amount of data (%d: %d objects, "
                "%d: %d objects), so the tool cannot tell which one is yours. "
                "Pass --pid <your PlayerId> (the one shown in the relic planner)."
                % (sane[0][0], sane[0][1], sane[1][0], sane[1][1]),
                retry_full=False)

    mine = relic_counts.get(my_pid, 0)
    best_other = max((c for p, c in relic_counts.items() if p != my_pid), default=0)
    if mine < 50 and best_other >= 200:
        raise ExtractFailed(
            "account %d has almost no relic objects (%d) while another account has %d; "
            "the dump is missing the live inventory region (stale memory from an earlier "
            "session)." % (my_pid, mine, best_other), retry_full=True)

    items = {}
    for va in objs:
        if dump.i64(va + 0x18) != my_pid:
            continue
        iid = dump.i32(va + 0x28)
        if iid is None or iid <= 0:
            continue
        iidx = dump.u64(va + 0x20)
        if iidx is None:
            continue
        it = items.get(iidx)
        if it is None:
            it = items[iidx] = dict(id=iid, count=dump.i64(va + 0x30) or 0,
                                    star=None, hit=None, active=None, addrs=[])
            if iid in catalog:
                for v in dict_values(dump, dump.u64(va + 0x38)):
                    if ipt and dump.u64(v) == ipt:
                        it["star"] = dump.i32(v + 0x10)
                        it["hit"] = dump.i32(v + 0x14)
                        b = dump.read(v + 0x18, 1)
                        it["active"] = b[0] if b else None
        if len(it["addrs"]) < MAX_ADDRS_PER_ITEM:
            it["addrs"].append(va)

    print("[+] unique account items:", len(items))
    rows = build_rows(items, catalog, cn, relic_to_shard, my_pid)
    known = sum(r["star"] is not None for r in rows)
    if rows and known < len(rows) * 0.5:
        raise ExtractFailed(
            "stars were read for only %d/%d relics. Open the Relics inventory in game, "
            "wait until the relic list and star levels are visible, then run again."
            % (known, len(rows)), retry_full=True)
    if rows and not any(r["shards"] for r in rows):
        print("[!] no shard items were found for this account. If you expect shards, the "
              "dump may be missing part of the inventory (retry with --full).")
    write_output(rows, my_pid, args.out)

    if getattr(args, "cache", None):
        save_cache(args.cache, package, process_pid, my_pid, pc, ipt, items)
    return rows


# ============================================================================
# Extraction - fast (live, from cache)
# ============================================================================
def extract_fast(backend, args, cache):
    catalog, cn, relic_to_shard = load_static(args.data_dir)
    if not catalog:
        sys.exit("[!] Relic catalog missing in %s" % args.data_dir)

    klass_pc = cache["klass_playeritem"]
    klass_ipt = cache.get("klass_paramtreasure")
    player_id = cache["player_id"]
    items_cache = cache["items"]

    # --- validate the cached class ---
    name_ptr = backend.u64(klass_pc + 0x10)
    if not name_ptr or backend.cstr(name_ptr) != "PlayerItemData":
        raise FastInvalid("class pointer changed")
    t = backend.read(klass_pc + 0x2A, 1)
    if not t or t[0] != BYVAL_CLASS:
        raise FastInvalid("class layout changed")

    # --- wave 1: read all cached item structs ---
    ranges = [(a, 0x58) for info in items_cache.values() for a in info.get("addrs", [])]
    backend.prefetch(ranges)

    valid = {}
    for iidx_s, info in items_cache.items():
        iidx = int(iidx_s)
        for a in info.get("addrs", []):
            if backend.u64(a) != klass_pc:
                continue
            if backend.u64(a + 0x20) != iidx:
                continue
            if backend.i32(a + 0x28) != info["id"]:
                continue
            if backend.i64(a + 0x18) != player_id:
                continue
            valid[iidx] = dict(id=info["id"], count=backend.i64(a + 0x30) or 0,
                               dictptr=backend.u64(a + 0x38),
                               star=None, hit=None, active=None)
            break

    total = len(items_cache)
    if total and len(valid) < max(1, int(FAST_MIN_VALID_RATIO * total)):
        raise FastInvalid("only %d/%d known items still valid" % (len(valid), total))
    print("[+] fast: %d/%d known items validated" % (len(valid), total))

    # --- waves 2-4: read star from ItemParamTreasure for relics ---
    relic_keys = [k for k, v in valid.items() if v["id"] in catalog]
    if klass_ipt and relic_keys:
        backend.prefetch([(valid[k]["dictptr"], 0x20)
                          for k in relic_keys if valid[k]["dictptr"]])
        arrs = []
        for k in relic_keys:
            d = valid[k]["dictptr"]
            if not d:
                continue
            arr = backend.u64(d + 0x18)
            if not arr:
                continue
            arrs.append([k, arr, None])
        backend.prefetch([(a, 0x20) for k, a, _ in arrs])
        arrs = [[k, a, backend.i32(a + 0x18)] for k, a, _ in arrs]
        arrs = [x for x in arrs if x[2] and 0 < x[2] < 2000]
        backend.prefetch([(a + 0x20, n * 0x18) for k, a, n in arrs])
        vals = []
        for k, a, n in arrs:
            for i in range(n):
                v = backend.u64(a + 0x20 + i * 0x18 + 0x10)
                if v and backend.u64(v) == klass_ipt:
                    vals.append((k, v))
                    break
        backend.prefetch([(v, 0x20) for k, v in vals])
        for k, v in vals:
            valid[k]["star"] = backend.i32(v + 0x10)
            valid[k]["hit"] = backend.i32(v + 0x14)
            b = backend.read(v + 0x18, 1)
            valid[k]["active"] = b[0] if b else None

    rows = build_rows(valid, catalog, cn, relic_to_shard, player_id)
    write_output(rows, player_id, args.out)
    return rows


# ============================================================================
# CLI
# ============================================================================
def cmd_all(args):
    args.dump = do_dump(args)
    try:
        run_extract_full(args, process_pid=getattr(args, "_process_pid", 0),
                         package=getattr(args, "package", ""))
    except ExtractFailed as e:
        if not getattr(args, "_slim_used", False) or not getattr(e, "retry_full", True):
            sys.exit("[!] %s" % e)
        print("[i] slim dump incomplete (%s)." % e)
        print("[i] Falling back to a full memory dump...")
        args.slim = False
        args._slim_used = False
        args.dump = do_dump(args)
        try:
            run_extract_full(args, process_pid=getattr(args, "_process_pid", 0),
                             package=getattr(args, "package", ""))
        except ExtractFailed as e:
            sys.exit("[!] %s" % e)


def cmd_extract(args):
    try:
        run_extract_full(args, process_pid=0, package=getattr(args, "package", "") or "")
    except ExtractFailed as e:
        sys.exit("[!] %s" % e)


def cmd_fast(args):
    resolve_connection(args)
    pid = get_pid(args)
    print("[+] pid =", pid)

    cache = load_cache(args.cache)
    reason = None
    if args.refresh:
        reason = "--refresh requested"
    elif not cache:
        reason = "no cache"
    elif cache.get("package") and cache["package"] != args.package:
        reason = "package changed"
    elif cache.get("process_pid") and cache["process_pid"] != pid:
        reason = "game process changed (restart / new session)"

    if reason:
        print("[i] Full scan needed (%s)." % reason)
        cmd_all(args)
        return

    print("[+] trying fast live read (cached addresses)...")
    backend = AdbBackend(make_adb_device_read(args.adb, args.serial, pid))
    try:
        extract_fast(backend, args, cache)
        print("[+] fast read OK, fetched pages:", backend.fetched_pages)
    except FastInvalid as e:
        print("[i] Fast read invalid (%s) -> falling back to full scan." % e)
        cmd_all(args)
    except ExtractFailed as e:
        if not getattr(e, "retry_full", True):
            sys.exit("[!] %s" % e)
        print("[i] Fast read failed (%s) -> falling back to full scan." % e)
        cmd_all(args)


def add_dump_args(p):
    p.add_argument("--dump", default=os.path.join(HERE, "memdump"))
    p.add_argument("--adb", default=None, help="path to adb (auto if empty)")
    p.add_argument("--serial", default=None, help="device serial (auto if empty)")
    p.add_argument("--package", default=None, help="game package (auto if empty)")
    p.add_argument("--min-mb", type=float, default=1.0)
    p.add_argument("--dump-timeout", type=int, default=1800)
    p.add_argument("--pull-timeout", type=int, default=1800)
    p.add_argument("--stream", action="store_true", default=True,
                   help="stream memory straight to local files (default: no device copy, no adb pull)")
    p.add_argument("--device-dump", dest="stream", action="store_false",
                   help="old mode: write the whole dump to /data/local/tmp and adb pull it "
                        "(needs ~3 GB free on the emulator, can freeze BlueStacks)")
    p.add_argument("--slim", action="store_true", default=True,
                   help="dump only il2cpp/metadata/Unity-heap regions (default)")
    p.add_argument("--full", dest="slim", action="store_false",
                   help="dump every rw region (slow, ~2.5-3 GB; use if slim extraction fails)")
    p.add_argument("--gzip", action="store_true",
                   help="with --stream: gzip -1 the stream on the device (less USB traffic)")


def main():
    ap = argparse.ArgumentParser(description="Sword x Staff relic memory extractor")
    sub = ap.add_subparsers(dest="cmd")

    p_dump = sub.add_parser("dump", help="dump process memory via adb")
    add_dump_args(p_dump)

    p_ex = sub.add_parser("extract", help="parse a dump -> CSV/JSON (+ cache)")
    p_ex.add_argument("--dump", default=os.path.join(HERE, "memdump"))
    p_ex.add_argument("--pid", type=int, default=0)
    p_ex.add_argument("--out", default=HERE)
    p_ex.add_argument("--data-dir", default=DATA_DIR)
    p_ex.add_argument("--cache", default=os.path.join(HERE, "relic_cache.json"))

    p_all = sub.add_parser("all", help="full dump + extract")
    add_dump_args(p_all)
    p_all.add_argument("--pid", type=int, default=0)
    p_all.add_argument("--out", default=HERE)
    p_all.add_argument("--data-dir", default=DATA_DIR)
    p_all.add_argument("--cache", default=os.path.join(HERE, "relic_cache.json"))

    p_fast = sub.add_parser("fast", help="quick live read from cache (falls back to full)")
    add_dump_args(p_fast)
    p_fast.add_argument("--pid", type=int, default=0)
    p_fast.add_argument("--out", default=HERE)
    p_fast.add_argument("--data-dir", default=DATA_DIR)
    p_fast.add_argument("--cache", default=os.path.join(HERE, "relic_cache.json"))
    p_fast.add_argument("--refresh", action="store_true",
                        help="ignore cache and do a full scan")

    args = ap.parse_args()
    if args.cmd == "dump":
        do_dump(args)
    elif args.cmd == "extract":
        cmd_extract(args)
    elif args.cmd == "all":
        cmd_all(args)
    elif args.cmd == "fast":
        cmd_fast(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
