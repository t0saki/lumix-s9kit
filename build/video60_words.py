#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# Copyright (c) 2026 wlxz-v and contributors (values of 37 words, from lumix-s9-mod, S7_3kog_2976 by @Roadless)
# SPDX-License-Identifier: MIT
"""The words video60.S changes for full-frame 3K 59.94p, its hooks, and the stock functions it calls.

    python build/video60_words.py [--check]

Writes video60_words.S, the list video60.S includes. --check compares the stock values with the image in S9_IMAGE_DIR instead.
Taken from the 105 words of S7 (2976x1984): the ones that count for encoder code 0x10AB, i.e. quality 0x0B5. Order = writing order.
"""
import os, struct, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent; CROSS = os.environ.get("CROSS", "")
ROWS = "k60_rows"                                     # the block list in the blob
WORDS = (                                             # (address, stock, new)
    # encoder record: 3840x2160 -> 2976x1984, slice heights
    (0x11D560DA0, 0x00000F0000000190, 0x00000BA000000190), (0x11D560DA8, 0x0000000E00000870, 0x0000000E000007C0),
    (0x11D560DE0, 0x0000000000000043, 0x000000000000003E), (0x11D560DE8, 0x00003ED000000044, 0x00002D0C0000003E),
    # tiles
    (0x11D62FB40, 0x0000044000000F00, 0x0000040000000BA0), (0x11D62FB48, 0x0000087000000F00, 0x000007C000000BA0),
    (0x11D62FB60, 0x0000044000000000, 0x0000040000000000), (0x11D62FB68, 0x0000043000000F00, 0x000003C000000BA0),
    (0x11D62FB70, 0x0000087000000F00, 0x000007C000000BA0), (0x11D632F60, 0x0000087000000F00, 0x000007C000000BA0),
    (0x11D627F60, 0x000000011D62F044, ROWS),
    # sizes inside instructions, main program
    (0x11C784418, 0x5281E000D65F03C0, 0x52817400D65F03C0), (0x11C784420, 0x52810E00B9000020, 0x5280F800B9000020),
    (0x11CA8E120, 0x5281E00017FFFFCE, 0x5281740017FFFFCE), (0x11CA8E128, 0x52810E00B9000020, 0x5280F800B9000020),
    (0x11CA8E130, 0x5280F000B9000420, 0x5280CA80B9000420), (0x11CA919E8, 0x52810E0017FFFDCD, 0x5280F80017FFFDCD),
    (0x11CA919F0, 0x17FFFD785281E001, 0x17FFFD7852817401), (0x11CA95A60, 0x52810E0017FFFCF1, 0x5280F80017FFFCF1),
    (0x11CA95A68, 0x17FFFD6A5281E001, 0x17FFFD6A52817401), (0x11CBEA788, 0x52810E1854000620, 0x5280F81854000620),
    (0x11CBEA790, 0x17FFFFCD5281E017, 0x17FFFFCD52817417), (0x11CBEA838, 0xB90002805281E000, 0xB900028052817400),
    (0x11CBEA840, 0xB900068052810E00, 0xB90006805280F800),
    # the same in the part that is loaded late (P09)
    (0x11EE172A8, 0x5281E00654000061, 0x5281740654000061), (0x11EE172D0, 0x52810E051A891042, 0x5280F8051A891042),
    (0x11EE17410, 0x528000035281E006, 0x5280000352817406), (0x11EE17418, 0x52810E0552800007, 0x5280F80552800007),
    # crop on the sensor -> 5952x3968
    *((a, s, 0x00000F8000001740) for a, s in (
        (0x11E3D78F0, 0x00000D2800001770), (0x11E3D7958, 0x00000A6000000F90), (0x11E3D7960, 0x000008C000000F90),
        (0x11E3D7998, 0x00000D2800001770), (0x11E3D79D0, 0x00000D2800001770), (0x11E3D7A00, 0x00000A6000000F90),
        (0x11E3D7A08, 0x000008C000000F90), (0x11E3D7A78, 0x00000D2800001770))),
    # sensor slots 33 and 85: full width, 2x2 binned
    (0x11E3CD9E0, 0x0000000E00000008, 0x0000000800000008), (0x11E3CDAB0, 0x0000000E0000FFFF, 0x000000080000FFFF))
CALLS = {"hook_copy1": (0x11C955A1C, 0x11C951820), "hook_copy2": (0x11C95D9FC, 0x11C951820),
         "hook_restore": (0x11C85CDF0, 0x11C85CCE0)}  # `bl` that is replaced: (where, stock target)
BESIDE = {0x11C955A1C: 0x910173E0, 0x11C95D9FC: 0xAA1303E0, 0x11C85CDF0: 0xF9431700}   # the other instruction in the same 8 bytes
STOCK = {0x11C951820: 0xA9015BF5A9B353F3, 0x11C85CCE0: 0x97EB6B0EF81F0FFE, 0x11C96D630: 0xF943640090000000,
         0x11C972D90: 0x90000000A9BF7BF3, 0x11CB9A800: 0xF944280090000000}    # functions called: first 8 bytes


def bl(a, to): return 0x94000000 | (to - a) >> 2 & 0x3FFFFFF


def hooks(sym):
    """[(aligned address, stock, new)] in writing order; sym: {name: address} of the assembled code."""
    def pair(a, x): return x << 32 | BESIDE[a] if a & 4 else BESIDE[a] << 32 | x
    return [(a & ~7, pair(a, bl(a, old)), pair(a, bl(a, sym[n]))) for n, (a, old) in CALLS.items()]


def words(rows):
    """The list with the address of the block list filled in."""
    return [(a, o, rows if n == ROWS else n) for a, o, n in WORDS]


def text():
    head = "// Written by video60_words.py. Values: Copyright (c) 2026 wlxz-v and contributors, MIT (lumix-s9-mod, S7_3kog_2976).\n"
    return head + "".join(f"    .quad {a:#x}, {o:#018x}, {n if n == ROWS else format(n, '#018x')}\n" for a, o, n in WORDS)


def assemble(base=0x11E5B6000, **define):
    """video60.S alone, for the tests: (bytes, {symbol: address})."""
    with tempfile.TemporaryDirectory() as d:
        o, e, b = (os.path.join(d, n) for n in ("v.o", "v.elf", "v.bin")); opt = [x for k, v in define.items() for x in ("--defsym", f"{k}={v}")]
        subprocess.check_call([CROSS + "as", *opt, "-I", str(HERE), "-o", o, str(HERE / "video60.S")])
        subprocess.check_call([CROSS + "ld", "-Ttext", hex(base), "-e", hex(base), "-o", e, o])
        subprocess.check_call([CROSS + "objcopy", "-O", "binary", "-j", ".text", e, b])
        names = subprocess.check_output([CROSS + "nm", e], text=True)
        return Path(b).read_bytes(), {n: int(a, 16) for a, t, n in map(str.split, names.splitlines()) if t == "t"}


def check():
    """What does not fit the image, as text."""
    import image
    want = [(a, o) for a, o, _ in WORDS] + [(a & ~7, o) for a, o, _ in hooks(dict.fromkeys(CALLS, 0x11E5B6000))] + list(STOCK.items())
    return [f"{a:#x}: {image.q(a):#018x}, not {o:#018x}" for a, o in want if image.q(a) != o]


if __name__ == "__main__":
    if "--check" in sys.argv: bad = check(); print("\n".join(bad) or f"{len(WORDS)} words, {len(CALLS)} hooks and {len(STOCK)} functions are as in the image"); sys.exit(bool(bad))
    (HERE / "video60_words.S").write_text(text())
