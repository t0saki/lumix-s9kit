#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Generate packs/*.json from the owner's own unpacked 2.1 image (see image.py).

Old values are always taken from the image, never typed in. Not needed on the Mac:
the generated packs are self-contained.
"""
import json, os, struct

from image import at, q, w

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "packs")
H = lambda v: f"{v:016X}"
# Code/constant words in regions proven identical between image and running RAM,
# and at least 0x4000 away from every site any known S9 project modifies.
ANCHORS = [0x11C400000, 0x11CE00000, 0x11D300000, 0x11ED00000]
ZZ = [0,1,8,16,9,2,3,10,17,24,32,25,18,11,4,5,12,19,26,33,40,48,41,34,27,20,13,6,7,14,21,28,
      35,42,49,56,57,50,43,36,29,22,15,23,30,37,44,51,58,59,52,45,38,31,39,46,53,60,61,54,47,55,62,63]


def pack(pid, title, note, items, experimental=False):
    out = []
    for name, addr, new, kind in items:
        old = q(addr)
        assert addr % 8 == 0 and old is not None and old != new, (name, hex(addr))
        out.append(dict(name=name, addr=f"{addr:X}", old=H(old), new=H(new), kind=kind))
    doc = dict(format="s9kit-1", id=pid, title=title, model="DC-S9", fw="0210", experimental=experimental,
               note=note, anchors=[[f"{a:X}", H(q(a))] for a in ANCHORS], items=out)
    with open(os.path.join(OUT, pid + ".json"), "w") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False); f.write("\n")
    print(pid, len(out), "sites")


def bracket():
    T = 0x11D848888                       # {u8 id, u8 shots, u16 0, u32 step_row}
    def row(i, shots, old_row, new_row):
        a = T + 8 * i
        assert q(a) == old_row << 32 | shots << 8 | i
        return a, new_row << 32 | shots << 8 | i
    steps = lambda r: [x / 256 for x in struct.unpack("<7h", at(0x11D8487C0 + 14 * r, 14))]
    assert steps(6)[:3] == [0, -2, 2] and steps(9)[:3] == [0, -3, 3] and steps(11)[:5] == [0, -1.5, 1.5, -3, 3]
    pack("bracket", "大步长曝光包围",
         "菜单 [3•1/3]→3张 ±2EV；[3•2/3]→3张 ±3EV；[5•1/3]→5张 0/±1.5/±3EV。菜单文字不变，其余档位保持原厂。",
         [("3shot 1/3EV -> 2EV", *row(1, 3, 1, 6), "data"),
          ("3shot 2/3EV -> 3EV", *row(2, 3, 2, 9), "data"),
          ("5shot 1/3EV -> 1.5EV", *row(4, 5, 1, 11), "data")])


def jpeg():
    items = []
    for name, base in (("luma", 0x11E5772D8), ("chroma", 0x11E5771D8)):
        t = struct.unpack("<64I", at(base, 256)); r = [0] * 64
        for k in range(64): r[ZZ[k]] = t[k]         # the table is already zigzag ordered; the writer zigzags again
        assert sorted(r) == sorted(t)
        raw = struct.pack("<64I", *r)
        for i in range(0, 256, 8):
            new = struct.unpack_from("<Q", raw, i)[0]
            if new != q(base + i): items.append((f"{name}+{i:02X}", base + i, new, "data"))
    pack("jpegfix", "JPEG 量化表顺序修复",
         "把量化表恢复成正确排列，数值一个不增一个不减，只影响 JPG。装载后切换一次照片风格。", items)


def raw14():
    pack("raw14", "14-bit RAW",
         "静态拍照改用 14-bit 慢速读出（约 27→52 ms，果冻效应约翻倍）。连拍、运动题材、LED 灯下不要用。装载后切换一次照片风格。",
         [("still sensor drive", 0x11E3D0E10, 0x0000000000000000, "data"),
          ("still bit depth [1]", 0x11E3D0E20, 0x0000000E0000000E, "data"),
          ("still bit depth [3]", 0x11E3D0E28, 0x0000000E0000000E, "data"),
          ("raw output bit size", 0x11CC29600, 0x528001C152800100, "code")], experimental=True)


def raw14auto():
    """Burst (shot modes 0x200-0x202) keeps stock table entry 1, everything else uses entry 3 (electronic shutter, slow readout).

    Entries 0 and 2 also read out slowly but mean "mechanical shutter", which the S9 does not have.
    The output size stays 14 in every mode: it is looked up while files are written, possibly after the
    drive mode has changed, so it must not depend on the mode.
    """
    T = lambda a: [w(a + 4 * i) for i in range(4)]
    assert T(0x11E3D0DF0) == [0, 2, 0, 2] and T(0x11E3D0E10) == [0, 1, 0, 0] and T(0x11E3D0E20) == [14, 12, 14, 12]
    S = 0x11C84E3C0                       # selector(shot_mode*, ..., out*): out[0] = *0x10F818B11 == 0xFF ? 1 : that byte
    assert [w(S + o) for o in (0x28, 0x2C, 0x34, 0x38, 0x3C, 0x40)] == [0x52800033, 0x2A1703E1, 0x396C46A0, 0x7103FC1F, 0x1A931000, 0xB90000C0]
    two = lambda lo, hi: hi << 32 | lo
    pack("raw14auto", "14-bit RAW（连拍除外）",
         "除连拍外都用 14-bit 慢速读出（约 52 ms），连拍保持原厂 12-bit 快速读出。所有 RAW 都存成 14-bit 文件，会大一些。装载后切换一次照片风格。",
         [("still bit depth [3]", 0x11E3D0E28, 0x0000000E0000000E, "data"),
          ("raw output bit size", 0x11CC29600, 0x528001C152800100, "code"),
          ("selector: w1 = 3", S + 0x28, two(0x52800033, 0x52800061), "code"),                      # mov w1, #3
          ("selector: w0 = mode >> 8 != 2 ? 3 : 1", S + 0x38, two(0x7100081F, 0x1A931020), "code"),  # cmp w0, #2; csel w0, w1, w19, ne
          ("selector: w0 = mode >> 8", S + 0x30, two(0xF9001BFE, 0x39400700), "code")],              # str x30, [sp, #0x30]; ldrb w0, [x24, #1]
         experimental=True)


bracket(); jpeg(); raw14(); raw14auto()
