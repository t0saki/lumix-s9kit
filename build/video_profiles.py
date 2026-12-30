# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Reads and checks video_profiles.json, the timing of the video modes of the gyro logger. asm() gives the table for video.S.

    python build/video_profiles.py          prints that table
Standard library only: the tools for the computer use it too.
"""
import json
from pathlib import Path

FILE = Path(__file__).resolve().parent / "video_profiles.json"
STATUS = ("measured", "in sync by eye", "estimated")
SENSOR = (5952, 3968)
VALUES = ("readout_us", "lead_us", "ibis_shift_us", "crop")         # what a measurement may change
SET = VALUES + ("status", "uncertainty_us", "source")               # what moves to "earlier" together


def check(profiles):
    seen = set()
    for p in profiles:
        n = p["name"]; num, den = p["fps"]
        assert p["status"] in STATUS and type(p["jsonl"]) is type(p["needs_60p"]) is bool, n
        assert 24_000_000 * den % num == 0, f"{n}: ticks per frame"
        for s in (p, *p["earlier"]):
            x, y, w, h = s["crop"]
            assert all(type(v) is int for v in (s["readout_us"], s["lead_us"], s["ibis_shift_us"], x, y, w, h)), n
            assert 1000 <= s["readout_us"] <= 1_000_000 * den // num and 0 <= s["lead_us"] <= 100_000 and 0 <= s["ibis_shift_us"] <= 50_000, n
            assert x >= 0 and y >= 0 and w > 0 and h > 0 and x + w <= SENSOR[0] and y + h <= SENSOR[1], f"{n}: crop"
        sets = {}
        for s in (p, *p["earlier"]): assert s["readout_us"] % 10 != 9, f"{n}: a readout ending in 9 us marks values given to fix_jsonl.py by hand"
        for s in (p, *p["earlier"]): assert sets.setdefault(s["readout_us"], timing(s)) == timing(s), f"{n}: readout {s['readout_us']} us used twice"
        for k in (p["quality"], (tuple(p["frame"]), num, den)): assert k not in seen, f"{n}: {k} twice"; seen.add(k)
    return profiles


def timing(s): return tuple(map(str, (s[k] for k in VALUES)))


def load(path=FILE): return check(json.loads(Path(path).read_text(encoding="utf-8"))["profiles"])


def save(profiles, path=FILE):
    d = json.loads(Path(path).read_text(encoding="utf-8")); d["profiles"] = check(profiles)
    tmp = Path(path).with_suffix(".part"); tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"); tmp.replace(path)


def find(profiles, size, rate):
    """Profile for a picture size and a frame rate (float). 24.00 and 23.98 differ by 0.1 %."""
    for p in profiles:
        if tuple(p["frame"]) == tuple(size) and abs(rate * p["fps"][1] / p["fps"][0] - 1) < 3e-4: return p


def renew(p, new):
    """Put new values into profile p and keep the old set. The readout moves by a microsecond if an old set has it with other values
    or if it ends in 9 (fix_jsonl.by_hand)."""
    old = {k: p[k] for k in SET}
    if timing({**old, **new}) == timing(old): p.update(new); return
    p["earlier"] = [old] + p["earlier"]; p.update(new)
    while p["readout_us"] % 10 == 9 or any(s["readout_us"] == p["readout_us"] and timing(s) != timing(p) for s in p["earlier"]): p["readout_us"] += 1


def asm(profiles):
    """The table for video.S, 72 bytes each (its P_ offsets) and a zero: id; flags 1 = needs the 3K 60p tables, 2 = gets a JSONL; 1 = estimated;
    ticks per frame; frames per second; readout and IBIS shift in us; lead in ticks; picture; crop; texts of rate and readout."""
    out = []
    for p in profiles:
        num, den = p["fps"]; rate, ro = repr(num / den), f"{p['readout_us'] / 1000:g}"; assert len(rate) < 24 and len(ro) < 8
        out += [f"    .hword {p['quality']}                    // {p['name']}, {p['status']}",
                f"    .byte {p['needs_60p'] + 2 * p['jsonl']}, {int(p['status'] == 'estimated')}",
                f"    .word {24_000_000 * den // num}, {num}, {den}, {p['readout_us']}, {p['ibis_shift_us']}, {24 * p['lead_us']}",
                "    .hword " + ", ".join(map(str, p["frame"] + p["crop"])),
                f'    .ascii "{rate}"\n    .zero {24 - len(rate)}\n    .ascii "{ro}"\n    .zero {8 - len(ro)}']
    return "\n".join(out) + "\n    .word 0\n"


if __name__ == "__main__": print(asm(load()), end="")
