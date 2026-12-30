# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Assembles video.S, the camera code of the gyro + IBIS logger, for 0x11E5B6000. Needs GNU binutils for aarch64 (CROSS=prefix).

    blob(kind) -> (bytes, {symbol: address}), kind: 'normal', 'raw' (also .GCSV and .IBS), 'check' (memory check, no logging)
The timing of the video modes comes from video_profiles.json. profiles: other values, for the tests.
small: other values for CAP (gyro samples that fit in memory) PIECE (bytes) and PIECES (per job), for the tests.
"""
import os, struct, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE)); CROSS = os.environ.get("CROSS", "")
BASE, LIMIT, KINDS = 0x11E5B6000, 0x3000, ("normal", "raw", "check")
import video_profiles


def checksum(b):
    """As in hook_sched: FNV-1a with 8 bytes at a time."""
    h = 0xCBF29CE484222325
    for (x,) in struct.iter_unpack("<Q", b): h = (h ^ x) * 0x100000001B3 & 0xFFFFFFFFFFFFFFFF
    return h


def blob(kind="normal", profiles=None, **small):
    assert kind in KINDS; define = {}
    if kind != "normal": define[kind.upper()] = 1
    define.update(small)
    with tempfile.TemporaryDirectory() as d:
        o, e, b = (os.path.join(d, n) for n in ("v.o", "v.elf", "v.bin"))
        Path(d, "profiles.inc").write_text(video_profiles.asm(profiles or video_profiles.load()))
        subprocess.check_call([CROSS + "as", "-I", d, "-I", str(HERE), *(x for k, v in define.items() for x in ("--defsym", f"{k}={v}")), "-o", o, str(HERE / "video.S")])
        subprocess.check_call([CROSS + "ld", "-Ttext", hex(BASE), "-e", hex(BASE), "-o", e, o])
        subprocess.check_call([CROSS + "objcopy", "-O", "binary", "-j", ".text", e, b])
        out = bytearray(Path(b).read_bytes()); names = subprocess.check_output([CROSS + "nm", e], text=True)
    sym = {n: int(a, 16) for a, t, n in map(str.split, names.splitlines()) if t.lower() == "t"}
    assert sym["blob_end"] == BASE + len(out) and sym["sum"] == BASE + len(out) - 8 and len(out) <= LIMIT, len(out)
    struct.pack_into("<Q", out, len(out) - 8, checksum(out[:-8]))
    return bytes(out), sym
