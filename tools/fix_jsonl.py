#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# Copyright (c) 2026 wlxz-v and contributors (arithmetic of the JSONL, from lumix-s9-mod/experimental_gyro_untested/gyro_logger.py)
# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.9"
# ///
"""把改正后的时间参数写进已经录好的 JSONL，用估算值录的片段不用重拍。

首帧提前量、读出时间、画面范围取自 build/video_profiles.json 里的当前数值。
陀螺仪读数一个字都不改，只改时间；防抖位置按新的时间重新取值。
原文件改名为 名字.JSONL.orig 留在旁边，再次运行总是从它重新计算。拷贝或移动 JSONL 时请把它一起带上。

  uv run tools/fix_jsonl.py 文件或文件夹 ...         改成当前数值
  uv run tools/fix_jsonl.py --dry-run 文件 ...       只看会改什么
  uv run tools/fix_jsonl.py --undo 文件或文件夹 ...  还原
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import video_profiles

SAMPLE, RECORD = 2000, 4000             # us between two gyro samples and two stabiliser records in the camera
FRAME = re.compile(rb'"startTimestampUs":(-?\d+),"endTimestampUs":(-?\d+),"frameNumber":(\d+),'
                   rb'"cropX":(\d+),"cropY":(\d+),"cropWidth":(\d+),"cropHeight":(\d+),"imu":\[(.*)\],"ibis":\[(.*)\]\}\}')
GYRO = re.compile(rb'\{"sampleTimestampUs":(-?\d+),("gyroscopeX":-?\d+e-6,"gyroscopeY":-?\d+e-6,"gyroscopeZ":-?\d+e-6)\}')
IBIS = re.compile(rb'\{"sampleTimestampUs":(-?\d+),"shiftXNm":(-?\d+),"shiftYNm":(-?\d+),"rollAngleDegrees":(-?\d+)e-6\}')
READOUT = re.compile(rb'("frameReadoutTimeUs":)(\d+)')
MARK = b'"frame":{'


class Skip(Exception):
    pass


def div(a, b): return abs(a) // b * (1 if a >= 0 else -1)       # like sdiv


def items(rx, b, n=None):
    """Matches of rx in b, which must be a list of nothing else."""
    out = list(rx.finditer(b))
    if b",".join(m.group(0) for m in out) != b or n not in (None, len(out)): raise Skip("内容和预期不符")
    return [m.groups() for m in out]


class Clip:
    """gyro: [(time, text)], ibis: [(time, (x, y down, roll))], times in us with 0 = centre of frame 1."""
    def __init__(self, data, profiles):
        lines = data.split(b"\n")
        if not data.startswith(b'{"magicString":"GyroflowProtobuf"') or lines.pop() != b"" or not lines: raise Skip("不是完整的 S9 JSONL")
        try: head = json.loads(lines[0])["header"]
        except (ValueError, KeyError): raise Skip("不是完整的 S9 JSONL") from None
        if head.get("camera", {}).get("cameraModel") != "DC-S9": raise Skip("不是 S9 的文件")
        c = head["clip"]; self.size = c["frameWidth"], c["frameHeight"]; self.readout = c["frameReadoutTimeUs"]
        self.profile = p = video_profiles.find(profiles, self.size, c["recordFrameRate"])
        if not p: raise Skip(f"没有这种录像模式的参数：{self.size[0]}x{self.size[1]} {c['recordFrameRate']:.2f}p")
        self.head, self.gyro, self.ibis, self.n = lines[0].split(MARK)[0], [], [], len(lines)
        self.pre = lines[1].split(MARK)[0] if self.n > 1 else b""
        for i, line in enumerate(lines):
            pre, _, rest = line.partition(MARK); m = FRAME.fullmatch(rest)
            if not m or pre != (self.pre if i else self.head): raise Skip(f"第 {i + 1} 行和预期不符")
            a, b, k, *crop = map(int, m.groups()[:7])
            if (a, b, k) != (self.start(i, self.readout), self.start(i, self.readout) + self.readout, i + 1) or i and crop != self.crop:
                raise Skip(f"第 {i + 1} 行的时间和预期不符")
            self.crop = crop
            self.gyro += [(int(t), v) for t, v in items(GYRO, m.group(8))]
            self.ibis += [(int(t), (int(x), int(y), int(r))) for t, x, y, r in items(IBIS, m.group(9), 8)]
        if any(b[0] - a[0] != SAMPLE for a, b in zip(self.gyro, self.gyro[1:])): raise Skip("陀螺仪数据有缺口")
        self.records = None

    def start(self, i, readout): num, den = self.profile["fps"]; return (i * den * 1_000_000 + num // 2) // num - readout // 2

    def rebuild(self, late):
        """The stabiliser records as the camera had them: whole numbers every 4 ms, of which the file has values in between.
        -> True if they follow from the file without doubt, checked by making the file's values again from them."""
        for phase in (0, SAMPLE):                                     # which of two gyro samples has a record
            zero = self.gyro[0][0] + phase; seen, rec = {}, {}
            for t, v in self.ibis: r, f = divmod(t + late - zero, RECORD); seen.setdefault(r, []).append((f, (v[0], -v[1], v[2])))
            for r, s in seen.items():                                 # two values between the same two records give both
                if len(s) > 1:
                    (f, a), (g, b) = s[0], s[-1]; d = [(y - x) / (g - f) for x, y in zip(a, b)]
                    rec[r] = tuple(round((x - k * f) / 128) for x, k in zip(a, d))
                    rec[r + 1] = tuple(round((x + k * (RECORD - f)) / 128) for x, k in zip(a, d))
                elif s[0][0] == 0: rec[r] = tuple(round(x / 128) for x in s[0][1])
            for order in (sorted(seen), sorted(seen, reverse=True)):  # one value and one of the records give the other
                for r in order:
                    f, a = seen[r][0]
                    if r in rec and r + 1 not in rec and f: rec[r + 1] = tuple(round((x * RECORD / 128 - p * (RECORD - f)) / f) for x, p in zip(a, rec[r]))
                    if r + 1 in rec and r not in rec: rec[r] = tuple(round((x * RECORD / 128 - p * f) / (RECORD - f)) for x, p in zip(a, rec[r + 1]))
            self.records = zero, rec
            try:
                if all(self.at(t + late) == v for t, v in self.ibis): return True
            except KeyError: pass
        self.records = None; return False

    def at(self, t):
        """Position at the camera's time t, in the clock of the old file. From the records with the camera's arithmetic, else between two values."""
        zero, rec = self.records; r, f = divmod(t - zero, RECORD); a = rec[r]; b = rec[r + 1] if f else a
        x, y, z = (p * 128 + div((q - p) * f * 128, RECORD) for p, q in zip(a, b)); return x, -y, z

    def between(self, t, late):
        ib = self.ibis; t -= late; lo, hi = 0, len(ib) - 1
        if t <= ib[0][0]: return ib[0][1]
        if t >= ib[hi][0]: return ib[hi][1]
        while hi - lo > 1: mid = (lo + hi) // 2; lo, hi = (mid, hi) if ib[mid][0] <= t else (lo, mid)
        (a, p), (b, q) = ib[lo], ib[hi]; return tuple(round(x + (y - x) * (t - a) / (b - a)) for x, y in zip(p, q))

    def write(self, old, new):
        """The file with the values new instead of old -> (bytes, notes)."""
        shift = new["lead_us"] - old["lead_us"]                       # every time moves by this
        ro, late, olate = new["readout_us"], new["ibis_shift_us"], old["ibis_shift_us"]; moved = shift or ro != self.readout or late != olate
        exact = not moved or self.rebuild(olate); g0, g1 = self.gyro[0][0] + shift, self.gyro[-1][0] + shift
        lo, hi = (self.records[0] + RECORD * k(self.records[1]) for k in (min, max)) if exact and moved else (self.ibis[0][0] + olate, self.ibis[-1][0] + olate)
        crop = b'"cropX":%d,"cropY":%d,"cropWidth":%d,"cropHeight":%d' % tuple(new["crop"]); out, k, j = [], 0, 0
        k = -((g0 - self.start(0, ro)) // SAMPLE)                     # first sample at or after the start; may be missing in the file
        missing = max(-k * SAMPLE, lo - (self.start(0, ro) - shift + late), 0)
        for i in range(self.n):
            a, b = self.start(i, ro), self.start(i + 1, ro); imu, pos = [], []
            while g0 + k * SAMPLE < b:
                imu.append(b'{"sampleTimestampUs":%d,%s}' % (g0 + k * SAMPLE, self.gyro[min(max(k, 0), len(self.gyro) - 1)][1])); k += 1
            for m in range(8):
                t = a + ((b - a) * m >> 3)
                v = self.ibis[8 * i + m][1] if not moved else self.at(min(max(t - shift + late, lo), hi)) if exact else self.between(t - shift + late, olate)
                pos.append(b'{"sampleTimestampUs":%d,"shiftXNm":%d,"shiftYNm":%d,"rollAngleDegrees":%de-6}' % (t, *v))
            out.append((self.pre if i else READOUT.sub(rb"\g<1>%d" % ro, self.head)) + MARK + b'"startTimestampUs":%d,"endTimestampUs":%d,"frameNumber":%d,' % (a, a + ro, i + 1)
                       + crop + b',"imu":[' + b",".join(imu) + b'],"ibis":[' + b",".join(pos) + b"]}}\n")
        end = max((k - len(self.gyro)) * SAMPLE, t - shift + late - hi, 0)
        return b"".join(out), {"exact": exact, "missing_us": missing if moved else 0, "missing_end_us": end if moved else 0}


class Given:
    """A lead given by hand. It belongs to one set of values of one mode: in a folder of clips the others must not get it."""
    def __init__(self, s): self.us, self.used = ms(s), None


def known(p, readout, crop, lead=None):
    """The set of values of profile p a clip was recorded with. The file has readout and crop (None: it does not have it), the history has the
    lead. lead: a Given, only for a set that is not there."""
    for s in (p, *p["earlier"]):
        if s["readout_us"] == readout and crop in (None, s["crop"]): return s
    if not lead: raise Skip(f"不知道录制时用的首帧提前量（{p['name']} 读出 {readout / 1000:g} 毫秒的一组不在 video_profiles.json 里），请用 --old-lead 给出")
    if lead.used not in (None, (p["name"], readout)): raise Skip(f"--old-lead 一次只能用于一组数值，已经用于 {lead.used[0]} 读出 {lead.used[1] / 1000:g} 毫秒的片段；这一段（{p['name']}）请单独运行")
    lead.used = p["name"], readout
    return {"readout_us": readout, "lead_us": lead.us, "crop": crop or p["crop"], "ibis_shift_us": p["ibis_shift_us"], "status": "?"}


def recorded_with(clip, lead=None): return known(clip.profile, clip.readout, clip.crop, lead)


def by_hand(p, new):
    """Values from the command line must not look like a set of the profile file: the lead is not in the JSONL, so without its .orig the clip
    would later pass for one with the profile's lead. A readout that ends in 9 us marks them; no set in the file has one."""
    sets = p, *p["earlier"]; same = [s for s in sets if s["readout_us"] == new["readout_us"]]; timing = video_profiles.timing
    if any(timing(s) == timing(new) for s in same) or same and all(s["crop"] != new["crop"] for s in same): return new      # the crop tells as well
    return {**new, "readout_us": max((new["readout_us"] + 5) // 10 * 10 - 1, 1009)}


def same_clip(a, b):
    """Is b made from a? The gyro readings in the middle must be there, at most 100 ms away."""
    g, h = [v for _, v in a.gyro], [v for _, v in b.gyro]; m = len(g) // 2; part = g[m:m + 20]
    return a.size == b.size and a.n == b.n and any(h[i:i + len(part)] == part for i in range(max(m - 50, 0), m + 51))


def find(paths):
    for p in map(Path, paths):
        if p.is_dir(): yield from sorted(x for x in p.rglob("*") if x.suffix.lower() == ".jsonl" and x.is_file() and not x.name.startswith("._"))
        else: yield p


def replace(path, data):
    tmp = path.with_name(path.name + ".part"); st = path.stat()
    try:
        with open(tmp, "wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns)); os.replace(tmp, path)
    finally: tmp.unlink(missing_ok=True)


def one(path, profiles, o):
    orig = path.with_name(path.name + ".orig"); now = path.read_bytes()
    if o.undo:
        if not orig.exists(): raise Skip("没有被本脚本改过")
        try: same = same_clip(Clip(orig.read_bytes(), profiles), Clip(now, profiles))
        except Skip: same = False
        if not same: raise Skip(f"{orig.name} 不像是它的原件，没有动")
        os.replace(orig, path); return "已还原"
    src = orig.read_bytes() if orig.exists() else now; clip = Clip(src, profiles)
    if orig.exists() and not same_clip(clip, Clip(now, profiles)): raise Skip(f"{orig.name} 不像是它的原件，请先移走")
    old = recorded_with(clip, o.old_lead); p = clip.profile
    new = {k: p[k] for k in video_profiles.VALUES}; status = p["status"]
    for k, v in (("lead_us", o.lead), ("readout_us", o.readout), ("crop", o.crop)):
        if v is not None: new[k] = v; status = "手动给出"
    if status == "手动给出": new = by_hand(p, new); status += "；读出末位的 9 是手动数值的记号" if new["readout_us"] % 10 == 9 else ""
    data, note = clip.write(old, new)
    if data == now: raise Skip("已经是这些数值")
    text = (f"首帧提前量 {old['lead_us'] / 1000:g} → {new['lead_us'] / 1000:g}，读出 {old['readout_us'] / 1000:g} → {new['readout_us'] / 1000:g} 毫秒，"
            f"画面 {old['crop'][2]}x{old['crop'][3]} → {new['crop'][2]}x{new['crop'][3]}（{status}）")
    if not note["exact"]: text += "；防抖位置由相邻数值内插"
    if note["missing_us"]: text += f"；片头缺 {note['missing_us'] / 1000:g} 毫秒数据，用最早的样本补上"
    if note["missing_end_us"]: text += f"；片尾缺 {note['missing_end_us'] / 1000:g} 毫秒数据，用最后的样本补上"
    if old["status"] == "?": text += "；录制时的提前量按 --old-lead"
    if o.dry_run: return "会改  " + text
    if not orig.exists():
        tmp = orig.with_name(orig.name + ".part"); tmp.write_bytes(now); os.replace(tmp, orig)
        st = path.stat(); os.utime(orig, ns=(st.st_atime_ns, st.st_mtime_ns))
    replace(path, data); return text


def ms(s):
    v = round(float(s) * 1000)
    if not 0 <= v <= 100_000: raise ValueError
    return v


def scan(s):
    if ms(s) < 1000: raise ValueError
    return ms(s)


def crop(s):
    v = [int(x) for x in s.split(",")]
    if len(v) != 4 or min(v) < 0 or 0 in v[2:] or v[0] + v[2] > 5952 or v[1] + v[3] > 3968: raise ValueError
    return v


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("paths", nargs="+", help="JSONL 文件或文件夹"); g = a.add_mutually_exclusive_group()
    g.add_argument("--undo", action="store_true", help="还原"); g.add_argument("--dry-run", action="store_true", help="只看不改")
    a.add_argument("--lead", type=ms, metavar="毫秒", help="改用这个首帧提前量，不用配置里的")
    a.add_argument("--readout", type=scan, metavar="毫秒", help="改用这个读出时间")
    a.add_argument("--crop", type=crop, metavar="X,Y,宽,高", help="改用这个画面范围")
    a.add_argument("--old-lead", type=Given, metavar="毫秒", help="录制时用的首帧提前量，只用于配置里查不到的片段；一次只能用于一组数值")
    a.add_argument("--profiles", type=Path, default=video_profiles.FILE, help=argparse.SUPPRESS); o = a.parse_args(argv)
    profiles = video_profiles.load(o.profiles); n = {"done": 0, "skip": 0, "fail": 0}
    for path in find(o.paths):
        try: print(f"完成  {path}：{one(path, profiles, o)}"); n["done"] += 1
        except Skip as e: print(f"跳过  {path}：{e}"); n["skip"] += 1
        except OSError as e: print(f"失败  {path}：{e}", file=sys.stderr); n["fail"] += 1
    print(f"处理了 {n['done']} 个，跳过 {n['skip']} 个" + (f"，失败 {n['fail']} 个" if n["fail"] else ""))
    return 1 if n["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
