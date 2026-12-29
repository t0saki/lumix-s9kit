#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Generate card/S9AUTO.BIN and card/S9KIT.DAT from packs/menu.json and card.S.

    python build/build_card.py [--on raw14,bracket,jpegfix] [--out DIR]

--on: features that are on at a cold start as long as the menu has not saved other settings to S9KIT.CFG on the card.
Without it all three start at stock values.
The files are for an SD autostart base (LUMIX S9 firmware 2.1) that the owner installs separately; none is included here.
Assembling needs GNU binutils for aarch64; `--dat` rewrites only S9KIT.DAT and needs nothing but Python.
"""
import argparse, os, struct, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parent)); CROSS = os.environ.get("CROSS", "")
import s9kit

FEATURES = ("raw14", "bracket", "jpegfix")            # order of the state bytes
LOOK, SYNC, HASH, STATE, IF_ON = 1, 2, 4, 8, 16                            # record flags, see card.S


def fnv(b):
    h = 0x811C9DC5
    for x in b: h = (h ^ x) * 0x01000193 & 0xFFFFFFFF
    return h


def stock_tables(blob, base, y):
    """The menu points at these tables when a feature is off, so no single pack may have changed them. Found by taking
    the changes of the single packs out of the menu's own copies."""
    out = []
    for pack, a, n, parts in (("bracket", 0x11D848888, 144, ["brk"]), ("jpegfix", 0x11E5771D8, 512, ["chroma", "luma"])):
        b = bytearray(b"".join(blob[y[p] - base:y[p] - base + n // len(parts)] for p in parts))
        for i in s9kit.load_pack(pack)["items"]:
            o = i["addr"] - a; assert 0 <= o <= n - 8 and struct.unpack_from("<Q", b, o)[0] == i["new"]; struct.pack_into("<Q", b, o, i["old"])
        out.append((a, n, fnv(b), LOOK | HASH))
    return out


def dat(on=()):
    k = s9kit.menu_pack(); y = k["sym"]; bad = set(on) - set(FEATURES)
    if bad: raise SystemExit("unknown feature: " + ", ".join(sorted(bad)))
    code = {i["addr"]: i["new"] for i in s9kit.part("code")}; base = min(code); n = (max(code) - base) // 8 + 1
    assert all(i["old"] == 0 for i in s9kit.part("code"))
    blob = b"".join(struct.pack("<Q", code.get(base + 8 * i, 0)) for i in range(n))
    rec = [(a, v, v, LOOK) for a, v in k["anchors"]]  # firmware check points: compared, never changed
    group = lambda g: [(i["addr"], i["old"], i["new"], 0) for i in s9kit.part(g)]
    rec += stock_tables(blob, base, y) + [(k["arm"], 0, 0, LOOK)]
    rec += group("data")
    rec += [(k["state"], 0, sum(1 << 8 * FEATURES.index(f) for f in on), STATE), (k["save"], 0, 1, 0)]
    for a, (stock, ok) in k["vars"].items():          # the same pointers the menu itself switches
        if a not in (k["state"], k["arm"], k["save"]):
            f = "bracket" if a == 0x11C645CF8 else "jpegfix"
            rec.append((a, stock, next(v for v in ok if v != stock), IF_ON | FEATURES.index(f) << 8))
    rec += group("hook")
    rows = group("rows"); rec += [(*rows[0][:3], SYNC)] + rows[1:]   # last; then card.S sets the byte that lets the menu put them back
    for a, old, new, f in rec:
        if old != new and not f & LOOK: s9kit.check_addr(a)
    assert len({r[0] for r in rec}) == len(rec) and k["arm"] == 0x11C339108   # fixed in card.S
    body = blob + b"".join(struct.pack("<4Q", *r) for r in rec); out = struct.pack("<4sIIIQII", b"S9KT", len(body), fnv(body), 0x210, base, len(blob), len(rec)) + body
    assert len(out) <= 0x1800, len(out)
    return out


def auto():
    with tempfile.TemporaryDirectory() as d:
        o, b = os.path.join(d, "c.o"), os.path.join(d, "c.bin")
        subprocess.check_call([CROSS + "as", "-o", o, str(HERE / "card.S")]); subprocess.check_call([CROSS + "objcopy", "-O", "binary", "-j", ".text", o, b])
        body = Path(b).read_bytes()
    body += bytes(-len(body) % 16); assert len(body) <= 0x7E0, len(body)
    return struct.pack("<4sIII", b"S9C1", len(body), fnv(body), 0x210) + body


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--on", default="", type=lambda s: [x for x in s.split(",") if x]); ap.add_argument("--out", type=Path, default=HERE.parent / "card")
    ap.add_argument("--dat", action="store_true"); a = ap.parse_args(); d = dat(a.on); a.out.mkdir(parents=True, exist_ok=True)
    if not a.dat: (a.out / "S9AUTO.BIN").write_bytes(auto())
    (a.out / "S9KIT.DAT").write_bytes(d)
    print(f"{a.out}: S9KIT.DAT {len(d)} bytes" + ("" if a.dat else f", S9AUTO.BIN {(a.out / 'S9AUTO.BIN').stat().st_size} bytes") + f"; on at start: {', '.join(a.on) or 'nothing'}")


if __name__ == "__main__": main()
