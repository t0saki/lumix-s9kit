#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Run the camera's own selector, size, bracketing and JPEG table functions in unicorn with packs/menu.json.

Switched off, everything must equal stock; switched on, it must equal the matching single pack. Switches are set
through the real menu entry point. A picture still being processed must keep readout and stored size together.
The two video rows must not change any photo result, and stay off until the video part has been loaded.
"""
import json, struct
from pathlib import Path
from unicorn.arm64_const import *
from check_raw14auto import GET, MODE, OUT, RET, SELECT, SETTINGS, SIZE, call, machine
from image import q

PACKS = Path(__file__).resolve().parent.parent / "packs"
PROGRAM = range(0x11C336000, 0x11E5AA2D0)
doc = lambda n: json.loads((PACKS / f"{n}.json").read_text(encoding="utf-8"))
pairs = lambda n: [(int(i["addr"], 16), int(i["new"], 16)) for i in doc(n)["items"]]
M = doc("menu"); S = {k: int(v, 16) for k, v in M["sym"].items()}; STATE, REFS, ROW = S["state"], 0x116832950, 0x116527A22
MENU = [(a, v) for a, v in pairs("menu") if a in PROGRAM]
MODES = [0x000, 0x0FF, 0x100, 0x101, 0x102, 0x103, 0x104, 0x105, 0x106, 0x200, 0x201, 0x202, 0x300, 0x500, 0x501, 0x502, 0x600, 0x700, 0x800, 0x801]


def ram(patch):
    u = machine(patch)
    for a in (0x116520000, 0x116830000): u.mem_map(a, 0x10000)
    return u


def shot(u, mode, rate=0, pic=0x20000):
    u.mem_write(MODE, struct.pack("<5I", mode, rate, 1, 1, 0)); call(u, SELECT, MODE, pic, 0, 0, 0, 0, OUT)
    idx, *rest = struct.unpack("<4I", u.mem_read(OUT, 16))
    return dict({k: call(u, f, idx) for k, f in GET.items()}, idx=idx, out=call(u, SIZE, pic, 0)), rest


def choose(u, row, value):
    """What the stock menu does after a choice, up to the stock function our code continues with."""
    u.mem_write(ROW, struct.pack("<HH", row, value))
    for r, v in ((UC_ARM64_REG_SP, RET + 0x8000), (UC_ARM64_REG_LR, RET + 0x100), (UC_ARM64_REG_X19, 0x77)): u.reg_write(r, v)
    u.emu_start(S["commit"], 0x11C60E3C0, count=500)
    assert [u.reg_read(r) for r in (UC_ARM64_REG_PC, UC_ARM64_REG_LR, UC_ARM64_REG_X19, UC_ARM64_REG_SP)] == [0x11C60E3C0, RET + 0x100, 0x77, RET + 0x8000]


def switches(u): return tuple(u.mem_read(STATE, 3))
def bracketing(u):
    out = q(0x11C645D08); r = []
    for i in range(18):
        for o in range(7): call(u, 0x11C645AF0, i, o); r.append(bytes(u.mem_read(out, 14)))
    return r
def jpeg(u):
    r = []
    for ql in range(256):
        for c in (0, 1): u.mem_write(RET + 0x9000, bytes(64)); call(u, 0x11D33A7C0, RET + 0x9000, ql, c); r.append(bytes(u.mem_read(RET + 0x9000, 64)))
    return r


def raw():
    stock, auto, off, on = ram([]), ram(pairs("raw14auto")), ram(MENU), ram(MENU); choose(on, 0x301, 1); n = 0
    for m in MODES:
        for rate in range(7): assert shot(off, m, rate) == shot(stock, m, rate) and shot(on, m, rate) == shot(auto, m, rate), hex(m); n += 2
    for pic in (0x20000, 0x20504, 0x10100, 0x10513, 0x30509, 0x3050A, 0x10510):
        for m in (0x100, 0x200): assert shot(off, m, 0, pic) == shot(stock, m, 0, pic) and shot(on, m, 0, pic) == shot(auto, m, 0, pic), hex(pic); n += 2
    # while the pack is being written, the switches are off: every state in between must behave like stock
    first = next(k for k, i in enumerate(M["items"]) if i["group"] != "code"); seq = pairs("menu"); want = {m: shot(stock, m) for m in MODES}
    for k in range(first, len(seq) + 1):
        u = ram([p for p in seq[:k] if p[0] in PROGRAM])
        for m in MODES: assert shot(u, m) == want[m], (k, hex(m)); n += 1
    print("RAW: off = stock, on = raw14auto,", n, "comparisons\n  single", shot(on, 0x100)[0], "\n  burst ", shot(on, 0x200)[0])


def pending():
    """A choice is ignored while a picture is processed; even a forced one waits, with readout and size as a pair."""
    u = ram(MENU)
    for i in (0, 1, 0x7F, 0xFF):
        u.mem_write(REFS + i, b"\1")
        for row in (0x301, 0x302, 0x303): choose(u, row, 1)
        assert switches(u) == (0, 0, 0); u.mem_write(REFS + i, b"\0")
    u.mem_write(REFS + 0x100, b"\1"); choose(u, 0x301, 1); assert switches(u) == (1, 0, 0)         # live view records do not count
    for a, b in ((0, 1), (1, 0)):
        u = ram(MENU); pair = lambda: (lambda r: (r["bits"], r["out"]))(shot(u, 0x100)[0]); depth = {0: (12, 12), 1: (14, 14)}
        u.mem_write(STATE, bytes([a])); assert pair() == depth[a]
        u.mem_write(REFS + 5, b"\1"); u.mem_write(STATE, bytes([b])); assert pair() == depth[a]
        u.mem_write(REFS + 5, b"\0"); assert pair() == depth[b]
    print("pictures in progress: choices ignored, depth and size change together")


def tables():
    s, b, j, u = ram([]), ram(pairs("bracket")), ram(pairs("jpegfix")), ram(MENU)
    B, J = [bracketing(s), bracketing(b)], [jpeg(s), jpeg(j)]; assert B[0] != B[1] and J[0] != J[1]
    now = [0, 0]
    for row, value in ((None, 0), (0x302, 1), (0x303, 1), (0x302, 0), (0x301, 1), (0x303, 0), (0x303, 7), (0x306, 1), (0x012, 1)):
        if row: choose(u, row, value)
        if row in (0x302, 0x303) and value < 2: now[row - 0x302] = value
        assert bracketing(u) == B[now[0]] and jpeg(u) == J[now[1]], (row, value)
    print("bracketing and JPEG tables: off = stock, on = bracket / jpegfix; foreign rows and values ignored")


def video():
    want = [ram([]), ram(MENU)]                       # photo rows: all off, all on
    for row in (0x301, 0x302, 0x303): choose(want[1], row, 1)
    see = lambda u: ([shot(u, m) for m in MODES], bracketing(u), jpeg(u)); want = [see(u) for u in want]; assert all(a != b for a, b in zip(*want))
    for photo in (0, 1):
        u = ram(MENU)
        for row in (0x301, 0x302, 0x303): choose(u, row, photo)
        for row in (0x304, 0x305): choose(u, row, 1)
        assert bytes(u.mem_read(STATE, 8)) == bytes([photo] * 3 + [0] * 5)                              # not loaded: refused
        u.mem_write(STATE + 6, b"\1")
        for gyro, k60 in ((1, 0), (1, 1), (0, 1), (0, 0)):
            choose(u, 0x304, gyro); choose(u, 0x305, k60); assert bytes(u.mem_read(STATE, 8)) == bytes([photo] * 3 + [0, gyro, k60, 1, 0]); assert see(u) == want[photo], (photo, gyro, k60)
    print("gyro log and 3K 60p rows: refused without the video part, no effect on photos")


raw(); pending(); tables(); video(); print("OK")
