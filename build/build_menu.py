#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Generate packs/menu.json from menu.S and the owner's own unpacked 2.1 image (see image.py).

Needs GNU binutils for aarch64 (CROSS=aarch64-linux-gnu- on other machines). Every old value is checked against
the image. The tables behind "wide bracketing" and "JPEG fix" come from bracket.json and jpegfix.json.
"""
import json, os, struct, subprocess, sys, tempfile
from pathlib import Path

from image import at, q

HERE = Path(__file__).resolve().parent; PACKS = HERE.parent / "packs"; CROSS = os.environ.get("CROSS", "")
CODE, STATE = 0x11C337BC0, 0x11C339100                # both inside a zero-filled gap of the program
TEXT0, ROW0 = 0xC58, 0x301                            # string numbers borrowed from hidden flash items; our row numbers
EN = ["RAW Bit Depth", "Wide Bracketing", "JPEG Table Fix", "Gyro Log", "Full-frame 3K 60p",
      "14bit: slow readout (not\nburst), ~2x rolling shutter\nLocked while saving",
      "3•1/3 = ±2 EV\n3•2/3 = ±3 EV\n5•1/3 = 1.5 EV steps\nStock steps replaced",
      "Corrected order of the\nJPEG quantisation tables",
      "MOV 6K 3:2, 3K 60p only\nE-Stab., Boost I.S.: OFF\nWait 15 s and card light\nout before switching off",
      "Replaces MOV 4K 60p\n420/10-L: 2976x1984\nLive view looks squeezed"]
ZH = ["RAW 位深", "大步长包围", "JPEG 画质修正", "陀螺仪记录", "全画幅 3K 60p",
      "14bit：除连拍外慢速读出\n果冻效应约翻倍\n照片没存完时不能切换",
      "3•1/3 即 ±2 EV\n3•2/3 即 ±3 EV\n5•1/3 即每档 1.5 EV\n原厂这三档暂停使用",
      "修正 JPEG 量化表排列",
      "限 MOV 6K 3:2、3K 60p\n要关闭电子防抖和\n增强图像稳定器\n拍完等15秒、灯灭再关机",
      "替换 MOV 4K 60p 420/10-L\n录成 2976x1984\n取景会变形，属正常"]
ROWS = 5                                              # titles first, then the help texts
NEXT, REFS = 0x10F9F6010, (0x11C577BA8, 0x11C577C80, 0x10FA127B0, 0x10FA127C0)   # the table behind the photo menu, all pointers to it
ITEMS = ((0x11EA07350, 0x43, 0x11EA29038, 0x4A5, 0xC66), (0x11EA07390, 0x3E, 0x11EA29098, 0x4A6, 0xC65),
         (0x11EA073D0, 0x54, 0x11EA3AE38, 0x679, 0xC67), (0x11EA07410, 0x45, 0x11EA3AD38, 0x4A7, 0xC68),
         (0x11EA07450, 0x4F, 0x11EA3ADD8, 0x585, 0xC6A))                          # hidden flash items: address, id, options, title, help
branch = lambda a, to, link: struct.pack("<I", (0x94000000 if link else 0x14000000) | (to - a) >> 2 & 0x3FFFFFF)
HOOKS = [("sel", 0x11C84E408, branch(0x11C84E408, 0x11CC29500, 1), 1), ("size", 0x11CC29610, branch(0x11CC29610, 0x11CC29588, 0), 0),
         ("commit", 0x11C58C58C, branch(0x11C58C58C, 0x11C60E3C0, 1), 1), ("open", 0x11C58E9EC, struct.pack("<I", 0x52800000), 1),
         ("value", 0x11E7E6C30, struct.pack("<I", 0x529FFFE1), 0), ("str1", 0x11E7EB200, struct.pack("<I", 0xA9BE53F3), 0)]


def patched(base, n, pack):
    """A copy of a stock table with the changes of an existing pack."""
    b, k = bytearray(at(base, n)), 0
    for i in json.loads((PACKS / f"{pack}.json").read_text(encoding="utf-8"))["items"]:
        a = int(i["addr"], 16)
        if base <= a < base + n:
            assert struct.unpack_from("<Q", b, a - base)[0] == int(i["old"], 16)
            struct.pack_into("<Q", b, a - base, int(i["new"], 16)); k += 1
    return ".byte " + ",".join(map(str, b)), k


def assemble():
    (brk, n1), (luma, n2), (chroma, n3) = patched(0x11D848888, 144, "bracket"), patched(0x11E5772D8, 256, "jpegfix"), patched(0x11E5771D8, 256, "jpegfix")
    size = lambda p: len(json.loads((PACKS / f"{p}.json").read_text(encoding="utf-8"))["items"])
    assert n1 == size("bracket") and n2 + n3 == size("jpegfix")
    text = lambda n, t: f"    .balign 2\n{n}: .hword " + ",".join(hex(ord(c)) for c in t) + ",0\n"
    heal = [(0x10FA127B0, "reloc"), (0x10FA127C0, "reloc")]            # what the camera reloads at power-on, in write order
    for a in range(0x10F9F6000 + 16 * ROWS, 0x10F9F5FF8, -8):
        k = (a - 0x10F9F6000) // 16; heal.append((a, "opt" if a & 8 else hex(0x01040000 + ROW0 + k) if k < ROWS else "0xffff"))
    src = (HERE / "menu.S").read_text(encoding="utf-8")
    for k, v in dict(THEAL=".quad " + ", ".join(f"{a:#x}, {v}" for a, v in heal) + ", 0, 0",
                     RANGES="\n".join(f"      .quad {a & ~63:#x}, {(a & ~63) + 64:#x}" for _, a, _, _ in HOOKS), TBRK=brk, TLUM=luma, TCHR=chroma,
                     STRINGS="".join(text(f"e{i}", t) for i, t in enumerate(EN)) + "".join(text(f"z{i}", t) for i, t in enumerate(ZH))).items():
        assert src.count("\n" + k + "\n") + src.count(": " + k + "\n") == 1, k
        src = src.replace("\n" + k + "\n", "\n" + v + "\n").replace(": " + k + "\n", ": " + v + "\n")
    outside = dict(state=STATE, latch=STATE + 8, CAVE=CODE, X_c60e3c0=0x11C60E3C0, X_cc29500=0x11CC29500, X_cc29588=0x11CC29588, X_g0=0x11E7EB204)
    with tempfile.TemporaryDirectory() as d:
        f = lambda n: os.path.join(d, n); Path(f("m.S")).write_text(src, encoding="utf-8")
        subprocess.check_call([CROSS + "as", "--defsym", f"SBASE={TEXT0:#x}", "--defsym", f"NSTR={len(EN)}", "-o", f("m.o"), f("m.S")])
        subprocess.check_call([CROSS + "ld", "-Ttext", hex(CODE), "-e", hex(CODE), *(f"--defsym={k}={v:#x}" for k, v in outside.items()), "-o", f("m.elf"), f("m.o")])
        subprocess.check_call([CROSS + "objcopy", "-O", "binary", "-j", ".text", f("m.elf"), f("m.bin")])
        sym = {x[2]: int(x[0], 16) for x in (l.split() for l in subprocess.check_output([CROSS + "nm", f("m.elf")], text=True).splitlines())}
        code = bytearray(Path(f("m.bin")).read_bytes())
    code += bytes(-len(code) % 8); assert CODE + len(code) <= STATE
    table = at(NEXT, 144); assert table[-16:-14] == b"\xff\xff"
    o = sym["reloc"] - CODE; code[o:o + 144] = table
    return bytes(code), sym, heal


def main():
    code, S, heal = assemble(); todo = []
    P = lambda *x: todo.append(x)
    P("code", "code, tables, text", CODE, bytes(len(code)), code)
    P("data", "still bit depth [3]", 0x11E3D0E2C, struct.pack("<I", 12), struct.pack("<I", 14))
    for a in REFS: P("data", "pointer to the table behind the photo menu", a, struct.pack("<Q", NEXT), struct.pack("<Q", S["reloc"]))
    for k, (a, i, opts, title, info) in enumerate(ITEMS):
        P("data", f"item {ROW0 + k:x}", a, struct.pack("<HHIQ", i, 0, 0, opts), struct.pack("<HHIQ", ROW0 + k, 0, 0, S["onoff" if k else "rawopt"]))
        P("data", f"item {ROW0 + k:x} title", a + 0x20, struct.pack("<H", title), struct.pack("<H", TEXT0 + k))
        P("data", f"item {ROW0 + k:x} help", a + 0x30, struct.pack("<H", info), struct.pack("<H", TEXT0 + ROWS + k))
    for n, a, old, link in HOOKS: P("hook", n, a, old, branch(a, S[n], link))
    end = struct.pack("<HHIQ", 0xFFFF, 0, 0, 0)
    P("rows", "five rows", NEXT - 16, end + at(NEXT, 16 * ROWS), b"".join(struct.pack("<HHIQ", ROW0 + k, 0x0104, 0, S["opt"]) for k in range(ROWS)) + end)
    words = {}
    for g, n, a, old, new in todo:                    # merge into aligned 8-byte writes
        assert at(a, len(old)) == old and len(old) == len(new), (n, hex(a))
        for x in range(a & ~7, a + len(new), 8):
            e = words.setdefault(x, [g, n, x, q(x), bytearray(at(x, 8))])
            for i in range(8):
                if 0 <= x + i - a < len(new): e[4][i] = new[x + i - a]
    out = [(g, n, x, o, struct.unpack("<Q", b)[0]) for g, n, x, o, b in words.values()]; out = [e for e in out if e[3] != e[4]]
    # the first row word goes last: the stock end mark stays until everything else is in place
    out = [e for e in out if e[0] != "rows"] + [e for e in out if e[0] == "rows"][::-1]; new = {e[2]: e[4] for e in out}
    for i, (a, _) in enumerate(heal): assert struct.unpack_from("<2Q", code, S["heal"] - CODE + 16 * i) == (a, new[a]), hex(a)
    H = lambda v: f"{v:016X}"
    doc = dict(format="s9kit-menu-1", id="menu", title="机内菜单：RAW 位深 / 大步长包围 / JPEG 画质修正 / 陀螺仪记录 / 全画幅 3K 60p", model="DC-S9", fw="0210",
               note="在相机照片菜单最后一页加五行，随时在机内开关。装好时都是原厂值。最后两行要有 SD 卡上的视频部分才能打开。",
               anchors=json.loads((PACKS / "bracket.json").read_text(encoding="utf-8"))["anchors"],
               sym={k: f"{S[k]:X}" for k in ("state", "sync", "commit", "saver", "sel", "size", "open", "value", "str1", "ranges", "opt", "reloc", "onoff", "rawopt", "heal", "brk", "luma", "chroma")},
               items=[dict(group=g, name=n, addr=f"{x:X}", old=H(o), new=H(v)) for g, n, x, o, v in out])
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else PACKS / "menu.json"
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"menu: {len(code)} bytes of code and tables, {len(out)} writes")


main()
