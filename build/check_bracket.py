# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Run the camera's own bracketing function (0x11C645AF0) in unicorn with and without packs/bracket.json."""
import json, struct
from pathlib import Path
from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, Uc
from unicorn.arm64_const import *
from image import IM


def run(setting, patch):
    u = Uc(UC_ARCH_ARM64, UC_MODE_ARM); _, base, code = IM[1]
    u.mem_map(base, (len(code) + 0xFFFF) & ~0xFFFF); u.mem_write(base, code)
    u.mem_map(0x116220000, 0x10000); u.mem_map(0x20000000, 0x10000)
    for a, v in patch.items(): u.mem_write(a, struct.pack("<Q", v))
    for r, v in ((UC_ARM64_REG_CPACR_EL1, 3 << 20), (UC_ARM64_REG_SP, 0x20008000), (UC_ARM64_REG_LR, 0x20000000),
                 (UC_ARM64_REG_X0, setting), (UC_ARM64_REG_X1, 0)): u.reg_write(r, v)
    u.emu_start(0x11C645AF0, 0x20000000, count=4000)
    assert u.reg_read(UC_ARM64_REG_PC) == 0x20000000
    return [x / 256 for x in struct.unpack("<7h", u.mem_read(0x116227648, 14))]


pack = json.loads((Path(__file__).parent.parent / "packs/bracket.json").read_text(encoding="utf-8"))
P = {int(i["addr"], 16): int(i["new"], 16) for i in pack["items"]}
want = {1: [0, -2, 2], 2: [0, -3, 3], 4: [0, -1.5, 1.5, -3, 3]}
for s in range(1, 10):
    stock, new = run(s, {}), run(s, P)
    print(s, "stock", [round(x, 2) for x in stock], "pack", new if s in want else "unchanged" if new == stock else "DIFFERENT")
    assert new == want[s] + [0] * (7 - len(want[s])) if s in want else new == stock
print("OK")
