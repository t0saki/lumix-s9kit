# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Read-only view of an owner's unpacked DC-S9 2.1 partitions. No firmware is distributed with this project.

Set S9_IMAGE_DIR to a folder holding the plaintext partitions 5_program*, 6_compress_pr*, 7_postboot1_r* ... 11_postboot5_r*.
"""
import glob, os, struct

DIR = os.environ.get("S9_IMAGE_DIR", "")


def _file(prefix):
    hits = glob.glob(os.path.join(DIR, prefix + "*")) if DIR else []
    if len(hits) != 1: raise FileNotFoundError(f"S9_IMAGE_DIR must contain exactly one {prefix}* file")
    with open(hits[0], "rb") as f: return f.read()


def _lz4(b, s, csize, usize):
    out, end = bytearray(), s + csize
    def ext(n):
        nonlocal s
        if n == 15:
            while True:
                x = b[s]; s += 1; n += x
                if x != 255: break
        return n
    while s < end:
        tok = b[s]; s += 1; n = ext(tok >> 4); out += b[s:s + n]; s += n
        if s >= end or len(out) >= usize: break
        dist = b[s] | b[s + 1] << 8; s += 2; n = ext(tok & 15) + 4
        chunk = bytes(out[-dist:]); out += (chunk * (n // dist + 1))[:n]
    return bytes(out[:usize])


_main = _file("6_compress_pr"); _u, _c = struct.unpack_from("<II", _main, 0)
IM = [("P05", 0x10F926000, _file("5_program")[0x200:0x200 + 0x1C1000]),
      ("P06", 0x11C336000, _lz4(_main, 0x800, _c, _u)),
      ("P07", 0x11E676000, _file("7_postboot1_r")), ("P08", 0x11ECD6000, _file("8_postboot2_r")),
      ("P09", 0x11ECF6000, _file("9_postboot3_r")), ("P10", 0x11F4D6000, _file("10_postboot4_r")),
      ("P11", 0x11F4F6000, _file("11_postboot5_r"))]


def at(va, n):
    for _, b, d in IM:
        if b <= va and va + n <= b + len(d): return d[va - b:va - b + n]


def w(va): return struct.unpack("<I", at(va, 4))[0]
def q(va): return struct.unpack("<Q", at(va, 8))[0]
