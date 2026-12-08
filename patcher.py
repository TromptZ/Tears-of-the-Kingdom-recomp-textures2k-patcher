#!/usr/bin/env python3
"""
Textures2K Patcher 2.0.0
========================
Created by Trompt.

Downscales a 4K Tears of the Kingdom texture pack (HDPacks and similar) to a
2048 px maximum side, so it fits in 6-8 GB of VRAM, and rewrites the pack's
HeapDef table for the chosen preset.

Credits:
  * original 4K texture pack: HDPacks - not included, not modified, not
    redistributed by this tool; you must already own it;
  * texconv.exe: Microsoft DirectXTex (MIT);
  * txtg-cli.exe: TxtgSharp by Bladesaw Studios (AGPL-3.0);
  * Python 3.14 runtime and zstd, as listed in THIRD_PARTY_NOTICES.txt.

Design rules:
  * single-threaded, one texture at a time (8 threads froze a 6 GB machine);
  * the input pack is never modified - everything is written to a new folder;
  * the output folder is marked with _patcher_state.json; the tool refuses to
    write into a folder it did not create, so an existing pack can never be
    mixed with a new one by accident;
  * every converted texture is re-opened and validated before it is accepted;
    a texture that fails is replaced by the original file, so the output pack
    is always complete;
  * the HeapDef BYML is patched in place (4 bytes) and re-parsed to prove that
    nothing else changed, then compressed as plain zstd (no dictionary).
"""

import argparse
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time

import compression.zstd as zstd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import byml_v7
import txtg
import vram

TARGET = 2048
PRESETS = {6: 1800000, 8: 2600000}          # KiB of TextureHeap
VERSION = "2.0.0"
STATE_NAME = "_patcher_state.json"
STATE_FORMAT = 1
HEAPDEF_REL = os.path.join("System", "HeapSize", "Product.Nin_NX_NVN.HeapDef.byml.zs")
TEXCONV = os.path.join(HERE, "bin", "texconv.exe")
TXTGCLI = os.path.join(HERE, "bin", "txtg-cli.exe")
SKIP_SUFFIX = (".rsizetable.zs",)
# Textures kept out of the generated pack on purpose. The old list was a
# workaround for the GOB truncation fixed in 2.0.0; only this pair remains
# until its in-game defect is explained.
SKIP_DEFECTIVE_BC1 = frozenset({
    "rock_largecliffwide_a_alb.txtg",
    "rock_largecliffwide_a_nrm.txtg",
})

BANNER = r"""
 _____            _                           ____   _  __
|_   _|___ __  __| |_  _   _  _ __  ___  ___ |___ \ | |/ /
  | | / _ \\ \/ /| __|| | | || '__|/ _ \/ __|  __) || ' /
  | ||  __/ >  < | |_ | |_| || |  |  __/\__ \ / __/ | . \
  |_| \___|/_/\_\ \__| \__,_||_|   \___||___/|_____||_|\_\


 ____         _         _
|  _ \  __ _ | |_  ___ | |__    ___  _ __
| |_) |/ _` || __|/ __|| '_ \  / _ \| '__|
|  __/| (_| || |_| (__ | | | ||  __/| |
|_|    \__,_| \__|\___||_| |_| \___||_|
"""


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0


def ask(text, default=""):
    suffix = " [%s]" % default if default else ""
    try:
        got = input("%s%s: " % (text, suffix)).strip()
    except EOFError:
        got = ""
    return got or default


def browse_folder():
    """Open Windows' native modern folder picker via ctypes; return path or None."""
    try:
        import ctypes
        import ctypes.wintypes as wt

        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32

        ole32.CoInitialize(None)
        try:
            hwnd = kernel32.GetConsoleWindow()

            class BROWSEINFOW(ctypes.Structure):
                _fields_ = [
                    ("hwndOwner", wt.HWND),
                    ("pidlRoot", ctypes.c_void_p),
                    ("pszDisplayName", wt.LPWSTR),
                    ("lpszTitle", wt.LPCWSTR),
                    ("ulFlags", wt.UINT),
                    ("lpfn", ctypes.c_void_p),
                    ("lParam", wt.LPARAM),
                    ("iImage", ctypes.c_int),
                ]

            shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
            shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
            shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wt.LPWSTR]
            shell32.SHGetPathFromIDListW.restype = wt.BOOL
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

            display_buf = ctypes.create_unicode_buffer(260)
            bi = BROWSEINFOW(
                hwndOwner=hwnd,
                pidlRoot=None,
                pszDisplayName=ctypes.cast(display_buf, wt.LPWSTR),
                lpszTitle="Select the 4K texture pack folder (the one with romfs inside)",
                ulFlags=0x0040 | 0x0001,
                lpfn=None,
                lParam=0,
                iImage=0,
            )
            pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
            if not pidl:
                return None
            try:
                path_buf = ctypes.create_unicode_buffer(32768)
                if shell32.SHGetPathFromIDListW(pidl, path_buf) and os.path.isdir(path_buf.value):
                    return os.path.normpath(path_buf.value)
            finally:
                ole32.CoTaskMemFree(pidl)
        finally:
            ole32.CoUninitialize()
    except Exception as e:
        print("  (the folder picker could not be opened: %s)" % e)
    return None


def norm(path):
    return os.path.normcase(os.path.abspath(path)).rstrip("\\/")


def inside(child, parent):
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p + os.sep)


def free_space(path):
    cur = os.path.abspath(path)
    while cur and not os.path.isdir(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent
    try:
        return shutil.disk_usage(cur).free
    except OSError:
        return None


def has_files(path):
    """True when `path` exists and holds at least one file, at any depth."""
    if not os.path.isdir(path):
        return False
    for _, _, files in os.walk(path):
        if files:
            return True
    return False


def load_state(out_path):
    """Return the marker written by a previous run, or None."""
    path = os.path.join(out_path, STATE_NAME)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_state(out_path, **fields):
    """Atomically write the marker so an interrupted run is still recognisable."""
    path = os.path.join(out_path, STATE_NAME)
    tmp = path + ".tmp"
    fields.setdefault("tool", "Textures2K Patcher")
    fields.setdefault("tool_version", VERSION)
    fields.setdefault("state_format", STATE_FORMAT)
    fields.setdefault("last_run", time.strftime("%Y-%m-%d %H:%M:%S"))
    try:
        os.makedirs(out_path, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(fields, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except OSError as e:
        print("  (warning: could not write %s: %s)" % (STATE_NAME, e))


def version_lt(a, b):
    """True when version string a is older than b (numeric, dot separated)."""
    def parts(v):
        out = []
        for chunk in str(v).split("."):
            try:
                out.append(int(chunk))
            except ValueError:
                out.append(0)
        return out
    pa, pb = parts(a), parts(b)
    n = max(len(pa), len(pb))
    return tuple(pa + [0] * (n - len(pa))) < tuple(pb + [0] * (n - len(pb)))


def find_romfs(path):
    """Accept either the mod folder (with romfs/) or the romfs folder itself."""
    path = os.path.abspath(path)
    if os.path.isdir(os.path.join(path, "romfs")):
        return os.path.join(path, "romfs")
    if os.path.isdir(os.path.join(path, "TexToGo")) or os.path.isdir(os.path.join(path, "System")):
        return path
    for root, dirs, _ in os.walk(path):
        if "romfs" in dirs:
            return os.path.join(root, "romfs")
        if root.count(os.sep) - path.count(os.sep) >= 2:
            dirs[:] = []
    return None


def walk_files(romfs):
    out = []
    for root, dirs, files in os.walk(romfs):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            out.append((os.path.relpath(full, romfs), full))
    return out


# --------------------------------------------------------------------------- #
# zstd / HeapDef
# --------------------------------------------------------------------------- #
def _unpack_sarc(b):
    import struct
    if b[:4] != b"SARC" or b[6:8] != b"\xff\xfe":
        raise ValueError("not a SARC archive")
    header, size, start = struct.unpack_from("<HxxII", b, 4)
    if b[header:header + 4] != b"SFAT":
        raise ValueError("no SFAT")
    count = struct.unpack_from("<H", b, header + 6)[0]
    names = header + 12 + count * 16
    if b[names:names + 4] != b"SFNT":
        raise ValueError("no SFNT")
    names += 8
    out = {}
    for i in range(count):
        node = header + 12 + i * 16
        _, attr, lo, hi = struct.unpack_from("<4I", b, node)
        off = names + (attr & 0xFFFFFF) * 4
        end = b.index(0, off, start)
        out[b[off:end].decode()] = b[start + lo:start + hi]
    return out


def find_game_root(start):
    """Walk up from the pack folder looking for the recomp's romfs.bin."""
    cur = os.path.abspath(start)
    for _ in range(6):
        if (os.path.isfile(os.path.join(cur, "romfs", "romfs.bin"))
                and os.path.isfile(os.path.join(cur, "romfs", "index.json"))):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def extract_zsdict(game_root):
    """Pull Pack/ZsDic.pack.zs out of the game's romfs (never shipped with us)."""
    import json
    cache = os.path.join(HERE, "zs.zsdic")
    if os.path.isfile(cache):
        return open(cache, "rb").read()
    if not game_root:
        return None
    idx = os.path.join(game_root, "romfs", "index.json")
    with open(idx, "r", encoding="utf-8") as f:
        entries = json.load(f)["files"]
    ent = next((e for e in entries if e["path"] == "Pack/ZsDic.pack.zs"), None)
    if ent is None:
        return None
    with open(os.path.join(game_root, "romfs", "romfs.bin"), "rb") as f:
        f.seek(ent["offset"])
        raw = f.read(ent["size"])
    files = _unpack_sarc(zstd.decompress(raw))
    dic = files.get("zs.zsdic")
    if dic:
        try:
            with open(cache, "wb") as f:
                f.write(dic)
        except OSError:
            pass        # read-only tool folder: keep it in memory only
    return dic


def decompress_zstd(raw, game_hint=None, note=print):
    try:
        return zstd.decompress(raw)
    except zstd.ZstdError:
        pass
    dic = extract_zsdict(find_game_root(game_hint) if game_hint else None)
    if not dic:
        raise RuntimeError(
            "this .zs file needs the game's zstd dictionary (ZsDic) and it "
            "could not be found; run the tool from inside your game folder or "
            "pass --game <folder that contains romfs\\romfs.bin>")
    note("  (the HeapDef needs the game's zstd dictionary - extracted it from your game files)")
    return zstd.ZstdDecompressor(zstd.ZstdDict(dic)).decompress(raw)


def patch_heapdef(src, dst, value, game_hint, note=print):
    """Patch TextureHeap in a HeapDef table and write plain zstd."""
    raw = open(src, "rb").read()
    data = decompress_zstd(raw, game_hint, note)
    old, off = byml_v7.BymlV7(data).get_int("TextureHeap")
    if old == value:
        note("  HeapDef already at %d KiB" % value)

    before = byml_v7.snapshot(data)
    buf = bytearray(data)
    byml_v7.BymlV7(buf).set_u32(off, value)
    after = byml_v7.snapshot(bytes(buf))

    if len(before) != len(after):
        raise byml_v7.BymlError("HeapDef patch changed the number of nodes")
    diff = [(a, b) for a, b in zip(before, after) if a != b]
    if (len(diff) != 1 or diff[0][1][2] != value
            or not diff[0][0][0].endswith("TextureHeap/Size")):
        raise byml_v7.BymlError("HeapDef patch touched unexpected nodes: %r"
                                % [d[0][0] for d in diff[:5]])

    packed = zstd.compress(bytes(buf), 19)
    back = zstd.decompress(packed)
    if back != bytes(buf) or byml_v7.BymlV7(back).get_int("TextureHeap")[0] != value:
        raise byml_v7.BymlError("HeapDef zstd round-trip failed")

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(packed)
    note("  HeapDef: TextureHeap %d -> %d KiB (%d values verified, %d -> %d bytes, plain zstd)"
         % (old, value, len(before), len(raw), len(packed)))
    return old, value


# --------------------------------------------------------------------------- #
# textures
# --------------------------------------------------------------------------- #
def convert_texture(src, dst, meta, workdir):
    t = txtg.Txtg(src)
    scale = TARGET / float(max(t.w, t.h))
    nw = max(1, int(round(t.w * scale)))
    nh = max(1, int(round(t.h * scale)))
    full = int(math.floor(math.log2(max(nw, nh)))) + 1
    nmips = max(1, min(t.mips, full))

    tmp = tempfile.mkdtemp(dir=workdir, prefix="t")
    try:
        dds = os.path.join(tmp, "in.dds")
        txtg.export_mip0(t, dds)
        resdir = os.path.join(tmp, "res")
        os.makedirs(resdir)
        r = subprocess.run(
            [TEXCONV, "-nologo", "-w", str(nw), "-h", str(nh), "-m", str(nmips),
             "-f", _dxgi_name(t.dxgi), "-if", "CUBIC", "-sepalpha", "--keep-coverage", "0.5",
             "-o", resdir, dds],
            capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("texconv: " + (r.stdout + r.stderr).strip()[-300:])
        out_dds = os.path.join(resdir, "in.dds")
        if not os.path.exists(out_dds):
            raise RuntimeError("texconv produced no DDS")

        os.makedirs(os.path.dirname(dst), exist_ok=True)
        r = subprocess.run(
            [TXTGCLI, "convert", out_dds, dst, "--template", src,
             "--mips", str(nmips), "--force"],
            capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("txtg-cli: " + (r.stdout + r.stderr).strip()[-300:])

        txtg.validate(dst, nw, nh, nmips)
        return nw, nh, nmips
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_DXGI_NAMES = {
    71: "BC1_UNORM", 72: "BC1_UNORM_SRGB", 78: "BC3_UNORM_SRGB",
    80: "BC4_UNORM", 83: "BC5_UNORM", 98: "BC7_UNORM",
    28: "R8G8B8A8_UNORM", 49: "R8G8_UNORM", 61: "R8_UNORM",
}


def _dxgi_name(dxgi):
    return _DXGI_NAMES[dxgi]


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(
        description="Downscale a 4K Tears of the Kingdom texture pack to 2048 px.")
    ap.add_argument("--input", help="4K pack folder (contains romfs)")
    ap.add_argument("--output", help="folder for the new 2K pack")
    ap.add_argument("--preset", type=int, choices=(6, 8), help="VRAM preset")
    ap.add_argument("--game", help="game folder (for the zstd dictionary fallback)")
    ap.add_argument("--yes", action="store_true", help="no questions")
    ap.add_argument("--dry-run", action="store_true", help="scan and report only")
    args = ap.parse_args()

    print(BANNER)
    print("  Original 4K pack: HDPacks (not included, not redistributed).")
    print("  Your original files are never modified;"
          " safe to use your PC while converting.\n")

    for exe in (TEXCONV, TXTGCLI):
        if not os.path.isfile(exe):
            sys.exit("missing %s - the tool folder is incomplete" % exe)

    # ---- 1. input ---------------------------------------------------------
    print("[1/4] Texture pack")
    print("  Drag the 4K pack folder into this window and press Enter,")
    print("  or type its path, or type B to open the folder browser.")
    if args.input:
        src_path = args.input
    else:
        while True:
            got = ask("  Path or [B] Browse", "").strip()
            if got.lower() in ("b", "browse"):
                got = browse_folder()
                if not got:
                    print("  No folder selected (or the picker was cancelled).")
                    continue
                print("  selected: %s" % got)
            src_path = got
            break
    if not src_path:
        sys.exit("no input folder")
    romfs = find_romfs(src_path)
    if not romfs:
        sys.exit("could not find a romfs folder in %r" % src_path)
    pack_root = os.path.dirname(romfs)
    print("  pack: %s" % pack_root)

    entries = walk_files(romfs)
    if not entries:
        sys.exit("the pack has no files")
    total_bytes = sum(os.path.getsize(p) for _, p in entries)
    print("  %d files, %s" % (len(entries), human(total_bytes)))

    # ---- 2. GPU / preset --------------------------------------------------
    print("\n[2/4] Graphics card")
    mem, source = vram.detect()
    suggested = 6
    if mem:
        gb = mem / 1024.0 ** 3
        print("  detected: %.1f GB of dedicated VRAM (%s)" % (gb, source))
        suggested = 8 if gb >= 7 else 6
    else:
        print("  could not detect the video card")
    if args.preset:
        preset = args.preset
        print("  preset: %d GB (from the command line)" % preset)
    elif args.yes:
        preset = suggested
        print("  preset: %d GB (suggested)" % preset)
    else:
        print("  suggested preset: %d GB  (6 GB = safest, 8 GB = more textures in VRAM)"
              % suggested)
        got = ask("  Press Enter for %d GB, or type 6 or 8" % suggested, str(suggested))
        preset = 8 if got.strip() == "8" else 6
    heap_value = PRESETS[preset]
    budget_gb = "1.71" if heap_value == PRESETS[6] else "2.48"
    print("  VRAM texture budget: ~%s GB (%d KiB)" % (budget_gb, heap_value))

    # ---- 3. output --------------------------------------------------------
    print("\n[3/4] Output folder")
    default_out = pack_root.rstrip("\\/") + "_2K"
    out_path = args.output or ask("  New pack folder", default_out)
    out_path = os.path.abspath(out_path)
    if inside(out_path, pack_root) or inside(pack_root, out_path):
        sys.exit("the output folder must be outside the input pack")
    romfs_out = os.path.join(out_path, "romfs")
    state = load_state(out_path)
    resume = False
    if has_files(romfs_out):
        if state is None:
            print("\n  This folder already contains files and they were NOT")
            print("  written by this tool:")
            print("    %s" % out_path)
            print("  Writing here would mix two different packs and leave stale")
            print("  files behind, so the tool stops instead of risking that.")
            sys.exit("  pick an empty folder, or delete that one first")
        if norm(state.get("input", "")) != norm(pack_root):
            print("\n  This folder was created from a different pack:")
            print("    %s" % state.get("input"))
            sys.exit("  use a different output folder for this pack")
        resume = True
        print("  resuming the run started on %s (finished files are skipped)"
              % state.get("started", "?"))
        if state.get("preset") and state["preset"] != preset:
            print("  preset changed from %s GB to %d GB - the HeapDef will be rewritten"
                  % (state["preset"], preset))
    else:
        print("  will be created: %s" % out_path)

    gob_fix_done = bool((state or {}).get("gob_fix"))
    state_version = (state or {}).get("tool_version", "0")
    reconvert_gob = resume and (version_lt(state_version, VERSION) or not gob_fix_done)

    free = free_space(out_path)
    if free is not None and free < total_bytes * 1.1:
        print("  WARNING: only %s free on that drive; the new pack needs about %s"
              % (human(free), human(total_bytes)))
        if free < total_bytes * 0.5:
            sys.exit("  not enough free space - free some and run again")

    # ---- plan -------------------------------------------------------------
    heap_src = os.path.join(romfs, HEAPDEF_REL)
    has_heap = os.path.isfile(heap_src)
    plan_conv, plan_copy, plan_skip = [], [], []
    gob_fix_files = set()
    for rel, full in entries:
        low = rel.lower()
        if low.endswith(SKIP_SUFFIX):
            plan_skip.append(rel)
        elif os.path.normcase(rel) == os.path.normcase(HEAPDEF_REL):
            plan_skip.append(rel)
        elif os.path.basename(rel).lower() in SKIP_DEFECTIVE_BC1:
            plan_skip.append(rel)
        elif low.endswith(".txtg"):
            try:
                t = txtg.Txtg(full, header_only=True)
            except Exception:
                plan_copy.append((rel, full, "unreadable header"))
                continue
            if max(t.w, t.h) <= TARGET:
                plan_copy.append((rel, full, "already <= 2048"))
            elif t.layers != 1:
                plan_copy.append((rel, full, "layers=%d" % t.layers))
            elif t.dxgi is None:
                plan_copy.append((rel, full, t.label + " (not convertible)"))
            else:
                g = t.geom(t.w, t.h)
                if g["Gob"] > g["Linear"]:
                    gob_fix_files.add(rel)
                plan_conv.append((rel, full, (t.w, t.h, t.layers, t.mips, t.label, t.dxgi)))
        else:
            plan_copy.append((rel, full, ""))

    conv_bytes = sum(os.path.getsize(f) for _, f, _ in plan_conv)
    print("\n  %d textures to downscale (%s)" % (len(plan_conv), human(conv_bytes)))
    print("  %d files copied as they are" % len(plan_copy))
    if plan_skip:
        print("  %d system/memory files handled separately" % len(plan_skip))
    print("  VRAM memory config: %s" % ("found, will be adjusted" if has_heap else "NOT found (see notes at the end)"))

    if args.dry_run:
        print("\nDry run: nothing was written.")
        return 0

    if not args.yes:
        print("")
        ok = ask("  Start? This can take 20-40 minutes. [y/N]", "n").lower()
        if ok not in ("y", "yes", "s", "sim"):
            print("  cancelled.")
            return 1

    # ---- 4. work ----------------------------------------------------------
    print("\n[4/4] Working")
    write_state(out_path,
                input=pack_root,
                output=out_path,
                preset=preset,
                heap_texture_kb=heap_value,
                target_px=TARGET,
                gob_fix=gob_fix_done,
                started=(state or {}).get("started")
                or time.strftime("%Y-%m-%d %H:%M:%S"),
                status="running")
    os.makedirs(romfs_out, exist_ok=True)
    workdir = os.path.join(out_path, "_work")
    os.makedirs(workdir, exist_ok=True)

    log_path = os.path.join(out_path, "_patcher_log.csv")
    log_file = open(log_path, "a" if resume else "w", newline="", encoding="utf-8")
    log = csv.writer(log_file)
    if not resume:
        log.writerow(["file", "action", "note", "src_bytes", "dst_bytes"])

    stats = dict(converted=0, copied=0, skipped=0, failed=0, resumed=0,
                 gob_reconverted=0)
    saved = 0
    t_start = time.time()
    todo = len(plan_conv) + len(plan_copy)
    done = 0
    last_print = [0.0]

    def progress(force=False):
        now = time.time()
        if not force and done % 25 and now - last_print[0] < 10:
            return
        last_print[0] = now
        el = now - t_start
        rate = done / el if el > 0 else 0
        eta = (todo - done) / rate if rate > 0 else 0
        print("  %d/%d  %4.1f%%  elapsed %s  left ~%s  (downscaled %d, copied %d, failed %d)"
              % (done, todo, 100.0 * done / max(1, todo), _clock(el), _clock(eta),
                 stats["converted"], stats["copied"], stats["failed"]), flush=True)

    def copy_one(rel, full, note=""):
        nonlocal done, saved
        dst = os.path.join(romfs_out, rel)
        size = os.path.getsize(full)
        if os.path.isfile(dst) and os.path.getsize(dst) == size:
            stats["resumed"] += 1
            log.writerow([rel, "resumed", note, size, size])
        else:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(full, dst)
            stats["copied"] += 1
            log.writerow([rel, "copy", note, size, size])
        done += 1
        progress()

    for rel, full, meta in plan_conv:
        dst = os.path.join(romfs_out, rel)
        src_size = os.path.getsize(full)
        dst_existed = os.path.isfile(dst)
        if dst_existed:
            try:
                txtg.validate(dst)
                if not (reconvert_gob and rel in gob_fix_files):
                    stats["resumed"] += 1
                    log.writerow([rel, "resumed", "", src_size, os.path.getsize(dst)])
                    done += 1
                    progress()
                    continue
            except Exception:
                pass
        redo_gob = dst_existed and reconvert_gob and rel in gob_fix_files
        try:
            nw, nh, nmips = convert_texture(full, dst, meta, workdir)
            dst_size = os.path.getsize(dst)
            stats["converted"] += 1
            if redo_gob:
                stats["gob_reconverted"] += 1
            saved += src_size - dst_size
            log.writerow([rel, "reconverted-gob" if redo_gob else "downscaled",
                          "%dx%d->%dx%d %s %d mips" % (meta[0], meta[1], nw, nh, meta[4], nmips),
                          src_size, dst_size])
        except Exception as e:
            # never leave a hole: keep the original texture
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(full, dst)
                stats["failed"] += 1
                log.writerow([rel, "kept-original", str(e)[:200], src_size, src_size])
            except Exception as e2:
                stats["failed"] += 1
                log.writerow([rel, "FAILED", str(e2)[:200], src_size, 0])
        done += 1
        progress()

    for rel, full, note in plan_copy:
        copy_one(rel, full, note)

    # stale files from an older run
    for rel in plan_skip:
        stale = os.path.join(romfs_out, rel)
        if os.path.isfile(stale):
            os.remove(stale)

    # HeapDef last, so a resume never sees a patched table without its textures
    heap_error = None
    if has_heap:
        try:
            patch_heapdef(heap_src, os.path.join(romfs_out, HEAPDEF_REL),
                          heap_value, args.game or pack_root)
        except Exception as e:
            heap_error = str(e)
            print("\n  ERROR: could not patch the HeapDef: %s" % e)
            print("  The textures were written, but the pack still grows the heap")
            print("  by the 4K amount. Do not use this output until it is fixed.")
            log.writerow([HEAPDEF_REL, "FAILED", heap_error[:200], 0, 0])

    log_file.close()
    shutil.rmtree(workdir, ignore_errors=True)

    # ---- summary ----------------------------------------------------------
    el = time.time() - t_start
    print("\n  done in %s" % _clock(el))
    print("  downscaled: %d   copied: %d   resumed: %d   failed: %d"
          % (stats["converted"], stats["copied"], stats["resumed"], stats["failed"]))
    if stats["gob_reconverted"]:
        print("  rebuilt from the 4K source (old truncated copy): %d"
              % stats["gob_reconverted"])
    print("  saved by downscaling: %s" % human(max(0, saved)))
    print("  output: %s" % out_path)
    print("  log:    %s" % log_path)

    report = os.path.join(out_path, "_patcher_report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("Textures2K Patcher %s - created by Trompt\n" % VERSION)
        f.write("4K pack:   HDPacks (not included, not redistributed)\n")
        f.write("date:      %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        f.write("input:     %s\n" % pack_root)
        f.write("output:    %s\n" % out_path)
        f.write("preset:    %d GB (TextureHeap = %d KiB)\n" % (preset, heap_value))
        f.write("downscaled: %d\ncopied: %d\nresumed: %d\nfailed: %d\n"
                % (stats["converted"], stats["copied"], stats["resumed"], stats["failed"]))
        if stats["gob_reconverted"]:
            f.write("rebuilt:   %d (old truncated GOB copy replaced)\n"
                    % stats["gob_reconverted"])
        f.write("saved:     %s\n" % human(max(0, saved)))
        f.write("elapsed:   %s\n" % _clock(el))
        if has_heap:
            f.write("heapdef:   %s\n" % ("patched" if heap_error is None else "FAILED - " + heap_error))
        if not has_heap:
            f.write("\nNOTE: this pack had no HeapDef table. Add to totk.ini:\n")
            f.write("  tex_heap_extra_mb = %d\n" % int(math.ceil((heap_value - 506880) / 1024.0)))

    write_state(out_path,
                input=pack_root,
                output=out_path,
                preset=preset,
                heap_texture_kb=heap_value,
                target_px=TARGET,
                started=(state or {}).get("started")
                or time.strftime("%Y-%m-%d %H:%M:%S"),
                finished=time.strftime("%Y-%m-%d %H:%M:%S"),
                status="incomplete" if heap_error else "complete",
                gob_fix=True,
                downscaled=stats["converted"],
                copied=stats["copied"],
                gob_reconverted=stats["gob_reconverted"],
                failed=stats["failed"],
                heapdef="failed" if heap_error else ("patched" if has_heap else "none"))

    print("\n  How to install:")
    print("   1. put the new folder in %s" % os.path.join(os.path.dirname(pack_root), ""))
    print("   2. in the game's Mods menu, switch this one on")
    print("   3. switch the original 4K pack OFF (do not keep both on)")
    print("      (if you already had another 2K pack, switch that one off too)")
    if not has_heap:
        print("\n  This pack ships no HeapDef. Add this line to totk.ini [mods]:")
        print("     tex_heap_extra_mb = %d"
              % int(math.ceil((heap_value - 506880) / 1024.0)))
    if stats["failed"]:
        print("\n  %d texture(s) could not be downscaled and were kept at their"
              " original size - the pack is still complete. See the log."
              % stats["failed"])
    if heap_error:
        print("\n  The HeapDef was NOT patched, so this output is not ready to use.")
        print("  Run again with the same output folder (textures are skipped):")
        print("     run.bat --input \"%s\" --output \"%s\" --preset %d --game <game folder>"
              % (pack_root, out_path, preset))
        return 2
    return 0


def _clock(sec):
    sec = int(max(0, sec))
    if sec >= 3600:
        return "%dh%02dm" % (sec // 3600, (sec % 3600) // 60)
    if sec >= 60:
        return "%dm%02ds" % (sec // 60, sec % 60)
    return "%ds" % sec


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n  interrupted - run again with the same output folder to resume")
        sys.exit(130)
