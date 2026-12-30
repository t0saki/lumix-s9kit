#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Pack card/S9KVID.DAT, the optional video part of the SD card pack: gyro + IBIS logger and full-frame 3K 60p.

    python build/build_video.py [--raw | --check] [--out DIR]

--raw: test build that also writes .GCSV and .IBS. --check: only watches the logger's memory for changes, records nothing.
The file goes beside S9AUTO.BIN and S9KIT.DAT; without it the photo menu works as before. Needs GNU binutils for aarch64.
The camera code comes from video_blob.py: blob(kind) -> (bytes, symbols). Its symbols used here: hook_sched, hook_live,
hook_frame ('check' has only the first), blob_end, and optionally ctl_init and ctl_init_end: pairs of 32-bit words
{offset in the control page, value} that the start routine stores after clearing the page.
"""
import argparse, os, struct, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent; sys.path[:0] = [str(HERE.parent), str(HERE)]; CROSS = os.environ.get("CROSS", "")
import s9kit, video60_words as v60
from build_card import fnv

BLOB, FILE, CTL, MARK, LIMIT, CODE_MAX = 0x11E5B6000, 0x11E5B9000, 0x11E5C0000, 0x11E5C0FF0, 0x4000, 0x3000     # LIMIT: file, VSIZE in card.S
KINDS = ("normal", "raw", "check")                    # header flags = position here
# Stock functions the camera code may call, with the first 8 bytes of each: compared at every start.
STOCK = {0x11CB245C0: 0xA9017BF5A9BB53F3,             # write a file: (name, buffer, bytes)
         0x11CB246A0: 0xA9017BF5A9BB53F3,             # read a file: (name, buffer, max)
         0x11CB23F70: 0xA9015BF5A9BA53F3,             # open: (handle, name, mode, create)
         0x11CB23BF0: 0x3400022339402003,             # read: (handle, buffer, bytes)
         0x11CB23C50: 0x3400022339402003,             # write: (handle, buffer, bytes)
         0x11CB23CB0: 0x3400064339402003,             # seek: (handle, offset, from) -> position
         0x11CB23F30: 0x3500006139402001,             # close: (handle)
         0x11C337314: 0x911C4210B0F9B0B0,             # sprintf
         0x11C337B9C: 0x91020210D0F9B070,             # delay: (milliseconds)
         0x11CBE9810: 0xA9BA53F3B4000B20,             # post a job for the worker task
         0x11C96D630: 0xF943640090000000,             # quality id of the movie mode
         **v60.STOCK}


def branch(a, to): return 0x14000000 | (to - a) >> 2 & 0x3FFFFFF


def hooks(sym):
    """[(address, stock, new)] in write order; new = stock: only looked at."""
    out = []
    for name, (a, old) in zip(("hook_sched", "hook_live", "hook_frame"), s9kit.VIDEO_HOOKS):
        to = sym.get(name); assert a % 8 == 0
        if to is None: out.append((a, old, old)); continue
        assert BLOB <= to < BLOB + CODE_MAX and not to % 4, name
        out.append((a, old, old & ~0xFFFFFFFF | branch(a, to)))
    assert out[0][1] != out[0][2], "hook_sched is missing"
    return out + (v60.hooks(sym) if "k60_list" in sym else [])


def pack(kind="normal", made=None):
    """made: (bytes, symbols) instead of video_blob.py's."""
    if made is None: import video_blob; made = video_blob.blob(kind)
    blob, sym = made; blob += bytes(-len(blob) % 8); assert len(blob) <= CODE_MAX and sym["blob_end"] <= BLOB + len(blob)
    hk = hooks(sym); assert kind == "check" or all(o != n for _, o, n in hk), "a hook is missing"
    k60 = sym.get("k60_list", BLOB) - BLOB, sym.get("k60_list_end", BLOB) - BLOB        # {address, stock, new}: all compared at the start
    assert blob[slice(*k60)] == (b"".join(struct.pack("<3Q", *w) for w in v60.words(sym[v60.ROWS])) if k60[1] else b"")
    for (v,) in struct.iter_unpack("<Q", blob[:k60[0]] + blob[k60[1]:]):        # any other address in the program would be a stock function nobody compares
        assert v in STOCK or not 0x11C336000 <= v < 0x11E5AA2D0 or v & ~7 == s9kit.menu_pack()["state"], f"{v:x} is missing in STOCK"
    assert next(i["new"] for i in s9kit.menu_pack()["items"] if i["addr"] == 0x11EA07450) & 0xFFFF == 0x305, "ROW5 in video_start.S"
    looks = [(a, o) for a, o, n in hk if o == n] + list(s9kit.menu_pack()["anchors"]) + sorted(STOCK.items())
    init, end = sym.get("ctl_init", 0), sym.get("ctl_init_end", sym.get("ctl_init", 0))
    assert (end - init) % 8 == 0 and (not init or BLOB <= init <= end <= BLOB + len(blob))
    for o in range(init - BLOB, end - BLOB, 8): a = struct.unpack_from("<I", blob, o)[0]; assert not a % 4 and a < MARK - CTL, hex(a)
    lst = struct.pack("<4Q", *k60, init, (end - init) // 8) + b"".join(struct.pack("<3Q", *h) for h in hk if h[1] != h[2]) + bytes(8)
    lst += b"".join(struct.pack("<2Q", *x) for x in looks) + bytes(8)
    with tempfile.TemporaryDirectory() as d:
        o, b = os.path.join(d, "v.o"), os.path.join(d, "v.bin")
        subprocess.check_call([CROSS + "as", "-o", o, str(HERE / "video_start.S")]); subprocess.check_call([CROSS + "objcopy", "-O", "binary", "-j", ".text", o, b])
        start = Path(b).read_bytes()
    assert len(start) % 8 == 0; body = start + lst + blob
    out = struct.pack("<4sIIIIIII", b"S9KV", len(body), fnv(body), 0x210, 0x20, 0x20 + len(start) + len(lst), len(blob), KINDS.index(kind)) + body
    if len(out) > LIMIT: raise SystemExit(f"S9KVID.DAT would have {len(out)} bytes, the limit is {LIMIT}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); g = ap.add_mutually_exclusive_group()
    for k in KINDS[1:]: g.add_argument("--" + k, dest="kind", action="store_const", const=k)
    ap.add_argument("--out", type=Path, help="default: card/"); a = ap.parse_args(); kind = a.kind or "normal"
    if not a.out and kind != "normal": ap.error("a test build must not replace the one in card/: give --out")
    a.out = a.out or HERE.parent / "card"; d = pack(kind)
    a.out.mkdir(parents=True, exist_ok=True); (a.out / "S9KVID.DAT").write_bytes(d)
    print(f"{a.out}: S9KVID.DAT {len(d)} bytes, {kind} build, camera code {struct.unpack_from('<I', d, 24)[0]} bytes")


if __name__ == "__main__": main()
