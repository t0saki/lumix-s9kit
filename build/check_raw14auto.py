#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Run the camera's own depth selector (0x11C84E3C0) and table lookups in unicorn, stock and with packs/raw14auto.json.

Every prefix of the write sequence is run too, because the camera is live while the pack is being written.
"""
import json, struct
from pathlib import Path
from unicorn import UC_ARCH_ARM64, UC_HOOK_MEM_READ_UNMAPPED, UC_HOOK_MEM_WRITE_UNMAPPED, UC_MODE_ARM, Uc
from unicorn.arm64_const import *
from image import IM

RET, OUT, MODE, SETTINGS = 0x20000000, 0x20001000, 0x10FA4D8D8, 0x10F810000
SELECT, SIZE = 0x11C84E3C0, 0x11CC29500
GET = dict(drive=0x11CBAFCA0, bits=0x11CBAFCC0, shutter=0x11CBAFD60, nr=0x11CBAFCE0)     # shutter: 1 = electronic


def machine(patch):
    u = Uc(UC_ARCH_ARM64, UC_MODE_ARM); _, base, code = IM[1]
    u.mem_map(base, (len(code) + 0xFFFF) & ~0xFFFF); u.mem_write(base, code)
    u.mem_map(RET, 0x10000); u.mem_map(SETTINGS, 0x10000); u.mem_map(MODE & ~0xFFFF, 0x10000)
    def zero_page(u, _kind, addr, _size, _value, _): u.mem_map(addr & ~0xFFFF, 0x10000); return True
    u.hook_add(UC_HOOK_MEM_READ_UNMAPPED | UC_HOOK_MEM_WRITE_UNMAPPED, zero_page)     # RAM that is zero in the image
    u.mem_write(SETTINGS + 0x8B11, b"\xff")                  # stock value of the developer override
    u.reg_write(UC_ARM64_REG_CPACR_EL1, 3 << 20)
    u.mem_write(0x11C84E230, struct.pack("<II", 0x52800180, 0xD65F03C0))    # out[2] helper: needs the running system for SH burst, not changed by the pack
    for a, v in patch: u.mem_write(a, struct.pack("<Q", v))
    return u


def call(u, fn, *args):
    keep = {r: 0x1111 * (n + 1) for n, r in enumerate(range(UC_ARM64_REG_X19, UC_ARM64_REG_X28 + 1))}
    for r, v in keep.items(): u.reg_write(r, v)
    for n, v in enumerate(args): u.reg_write(UC_ARM64_REG_X0 + n, v)
    u.reg_write(UC_ARM64_REG_SP, RET + 0x8000); u.reg_write(UC_ARM64_REG_LR, RET)
    u.emu_start(fn, RET, count=2000)
    assert u.reg_read(UC_ARM64_REG_PC) == RET and u.reg_read(UC_ARM64_REG_SP) == RET + 0x8000
    assert all(u.reg_read(r) == v for r, v in keep.items()), "a callee-saved register changed"
    return u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF


def shot(patch, mode, rate=0, picture=0x20000):
    u = machine(patch); u.mem_write(MODE, struct.pack("<5I", mode, rate, 1, 1, 0))
    call(u, SELECT, MODE, picture, 0, 0, 0, 0, OUT)
    idx, *rest = struct.unpack("<4I", u.mem_read(OUT, 16))
    return dict({k: call(u, f, idx) for k, f in GET.items()}, out=call(u, SIZE, picture, 0)), rest


if __name__ == "__main__":
    load = lambda n: sorted(json.loads((Path(__file__).parent.parent / f"packs/{n}.json").read_text(encoding="utf-8"))["items"],
                            key=lambda i: i["kind"] == "code")          # the order s9kit.py writes them in
    seq = lambda n: [(int(i["addr"], 16), int(i["new"], 16)) for i in load(n)]
    A, OLD = seq("raw14auto"), seq("raw14")
    single, burst = shot(OLD, 0x100)[0], dict(shot([], 0x200)[0], out=14)
    print("others", single, "\nburst ", burst)
    assert single == dict(drive=0, bits=14, shutter=1, nr=3, out=14) and burst == dict(drive=1, bits=12, shutter=1, nr=3, out=14)
    modes = [0x000, 0x0FF, 0x100, 0x101, 0x102, 0x103, 0x104, 0x105, 0x106, 0x200, 0x201, 0x202, 0x300, 0x500, 0x501, 0x502, 0x600, 0x700, 0x800, 0x801]
    for m in modes:
        for rate in range(7): assert shot(A, m, rate)[0] == (burst if m in (0x200, 0x201, 0x202) else single), hex(m)
    for pic in (0x20000, 0x20504, 0x10100, 0x10513, 0x30509): assert shot(A, 0x100, picture=pic)[0] == shot(OLD, 0x100, picture=pic)[0], hex(pic)
    for n in range(len(A) + 1):
        for m in (0x100, 0x200):
            got, rest = shot(A[:n], m); print("after", n, "writes, mode", hex(m), got)
            assert (got["drive"], got["bits"]) in ((1, 12), (0, 14)) and got["shutter"] == 1 and rest[2] == shot([], m)[1][2]
    print("OK")
