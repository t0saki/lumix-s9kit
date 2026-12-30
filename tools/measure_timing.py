#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# Copyright (c) 2026 wlxz-v and contributors (the method: every band of rows against the gyro with its own time, from
#   lumix-s9-mod/experimental_gyro_untested/analysis/mode_timing.py)
# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.9"
# dependencies = ["numpy", "imageio-ffmpeg"]
# ///
"""从录好的片段测出一种录像模式的时间参数：首帧提前量、读出时间、画面范围。

拍摄：机身防抖、电子防抖、增强防抖都关，18 mm，1/250 秒或更快，对着远处细节多的静止场景。
整个画面从上到下都要有细节：天空、白墙、水面占了一大块就测不准，请把相机压低一些。
每种模式两段各 30 秒：一段连续左右摇，一段连续上下摇，约每秒一个来回、幅度 15-20 度。
匀速转动测不出时间，一定要来回摇。要测画面范围，再用同一焦段的 6K（哪种帧率都行）拍同样两段，一起给出；
它们只作对照，不改 6K 的配置。

  uv run tools/measure_timing.py P1030001.MOV P1030002.MOV [6K 的两段 ...]
  uv run tools/measure_timing.py --write 同上        两段一致时，把结果写进 build/video_profiles.json

每段旁边要有相机写的同名 .JSONL，或测量版写的 .GCSV 和 .IBS（两个都要）。原片和记录文件都不会改动。
"""
import argparse
import datetime
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")   # many small sums: more threads are slower
import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "build")]
import fix_jsonl
import video_profiles

WIDTH, BANDS, COLS, REACH = 480, 8, 6, 0.060      # picture for the measurement; rows x columns of tiles; largest error of the lead, s
AGREE_US, CROP_LIMIT = 1000, 0.01                 # clips must agree to this; a crop closer than this to the present one stays
AXES = ("左右", "上下")


class Bad(Exception):
    pass


# ---- files ----
def ffmpeg():
    try: import imageio_ffmpeg; return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError): pass
    exe = shutil.which("ffmpeg")
    if not exe: raise Bad("找不到 ffmpeg；请用 uv run 运行本脚本，它会自动准备")
    return exe


def probe(path):
    """-> ((width, height), frames per second, time of the first picture in the file in s)"""
    r = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path), "-map", "0:v:0", "-c", "copy", "-t", "1", "-f", "framecrc", "-"], capture_output=True, text=True, errors="replace")
    m = re.search(r"Stream #.*?Video:.*?\b(\d{3,5})x(\d{3,5})\b.*?([\d.]+) fps", r.stderr); tb = re.search(r"#tb 0: (\d+)/(\d+)", r.stdout); rate = float(m[3]) if m else 0
    at = [int(x) * int(tb[1]) / int(tb[2]) for x in re.findall(r"^0, *-?\d+, *(-?\d+),", r.stdout, re.M)] if tb else []
    at = [x for x in at if x * rate > -.5]                             # before 0: cut away by the file itself
    if not at or not rate: raise Bad("读不出视频信息，文件可能不完整")
    return (int(m[1]), int(m[2])), rate, min(at)


BROKEN = "视频有损坏的画面，不能用来测量：请从存储卡重新拷贝一次；还不行就重拍"


def frames(path, w, h, seconds, first, period):
    """Grey pictures w x h, one by one, as they are in the file: nothing repeated, dropped or turned. The measurement counts them, so one that
    is missing would move everything after it by a whole frame: their times must start at first and be even."""
    p = subprocess.Popen([ffmpeg(), "-hide_banner", "-nostats", "-v", "repeat+level+info", "-noautorotate", "-i", str(path), "-t", str(seconds), "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-vf", f"scale={w}:{h}:flags=area,format=gray,showinfo=checksum=0", "-f", "rawvideo", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    wrong, k = [], 0
    def listen():                                                     # all the time, or ffmpeg stops when the pipe is full
        n = 0
        for l in p.stderr:
            l = l.decode(errors="replace").strip()
            if re.match(r"(\[[^]]*\] )*\[(error|fatal|panic)\]", l): wrong.append(l)
            elif m := re.search(r"showinfo.*\bn: *\d+ .*?pts_time: *([-\d.e]+)", l):
                if abs(float(m[1]) - first - n * period) > period / 4: wrong.append(f"picture {n + 1} at {m[1]} s")
                n += 1
    ear = threading.Thread(target=listen, daemon=True); ear.start()
    try:
        while not wrong and len(b := p.stdout.read(w * h)) == w * h: k += 1; yield np.frombuffer(b, np.uint8).reshape(h, w)
        if not wrong: ear.join(); code = p.wait()
        if wrong or code: raise Bad(f"{BROKEN}（第 {k + 1} 张附近，{(wrong or [f'ffmpeg {code}'])[0][-150:]}）")
    finally: p.kill(); p.wait(); ear.join(); p.stdout.close(); p.stderr.close()


def gyro_from(mov, profile, lead=None):
    """-> (times of the readings in s with 0 = centre of frame 1 as the camera thought, readings in rad/s, lead used in us, name of the file)"""
    def beside(ext): return next((x for x in (mov.with_suffix(ext), mov.with_suffix(ext.lower())) if x.exists()), None)
    moved = "机身防抖在动，这段不能用来测量：请关掉防抖重拍"
    if f := beside(".JSONL"):
        b = f.with_name(f.name + ".orig")
        try:
            c = fix_jsonl.Clip(f.read_bytes(), [profile])
            if b.exists():                                            # what the camera wrote, if it is this clip's
                o = fix_jsonl.Clip(b.read_bytes(), [profile])
                if not fix_jsonl.same_clip(o, c): raise fix_jsonl.Skip(f"{b.name} 不像是它的原件，请先移走")
                c, f = o, b
            s = fix_jsonl.recorded_with(c, lead)
        except fix_jsonl.Skip as e: raise Bad(f"{f.name}：{str(e).replace('--old-lead', '--lead')}") from None
        if max(np.ptp([v[k] for _, v in c.ibis]) for k in (0, 1)) > 5000: raise Bad(moved)
        g = np.array([[int(x) for x in re.findall(rb":(-?\d+)e-6", v)] for _, v in c.gyro]) * 1e-6
        return np.array([t for t, _ in c.gyro]) * 1e-6, np.radians(g), s["lead_us"], f.name
    if not (f := beside(".GCSV")): raise Bad("旁边没有同名的 .JSONL 或 .GCSV")
    lines = f.read_text(encoding="ascii", errors="replace").split("\n"); head = {}
    for i, l in enumerate(lines):
        if l == "t,gx,gy,gz": break
        k, _, v = l.partition(","); head[k] = v
    else: raise Bad(f"{f.name} 不是陀螺仪记录")
    if "t0=FRAME0" not in head.get("note", ""): raise Bad(f"{f.name} 没有测到第一帧，不能用来测量")
    if lines.pop() != "": raise Bad(f"{f.name} 不完整（末行没写完）")
    try: d = np.array([[int(x) for x in l.split(",")] for l in lines[i + 1:]]); gs = float(head["gscale"]); ro = round(1000 * float(head["frame_readout_time"]))
    except (ValueError, KeyError): raise Bad(f"{f.name} 内容不对") from None
    if d.ndim != 2 or d.shape[1] != 4 or len(d) < 2 or (np.diff(d[:, 0]) != 2000).any(): raise Bad(f"{f.name} 内容不对或有缺口")
    try: lead = fix_jsonl.known(profile, ro, None, lead)["lead_us"]
    except fix_jsonl.Skip as e: raise Bad(f"{f.name}：{str(e).replace('--old-lead', '--lead')}") from None
    # line 0 is the sample nearest to the centre of frame 1, up to 1 ms off; how much is only in the .IBS
    if not (b := beside(".IBS")): raise Bad(f"{f.name} 旁边没有同名的 .IBS；没有它时间会差到 1 毫秒，请把测量版写的两个文件都拷来")
    b = b.read_bytes()
    if b[:8] != b"S9IBIS2\0" or len(b) != 128 + 8 * (n := struct.unpack_from("<I", b, 16)[0]) or not n: raise Bad("同名的 .IBS 不完整")
    if (np.ptp(np.frombuffer(b, "<i2", offset=128).reshape(-1, 4)[:, :2].astype(int), 0) * 128 > 5000).any(): raise Bad(moved)
    lag = struct.unpack_from("<I", b, 0x40)[0]; rest = ((lag + 24000) // 48000 * 48000 - lag) / 24e6
    return d[:, 0] * 1e-6 + rest, d[:, 1:] * gs, lead, f.name


# ---- movement of the picture ----
def half(a): return (a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]) / 4


def whole_shift(a, b):
    """Rough movement of the whole picture, whole pixels, by phase correlation."""
    f = np.fft.rfft2(a) * np.conj(np.fft.rfft2(b)); r = np.fft.irfft2(f / (np.abs(f) + 1e-6), a.shape)
    y, x = np.unravel_index(np.argmax(r), r.shape); h, w = a.shape
    return -np.array([x - w * (x > w // 2), y - h * (y > h // 2)], float)


def sample(b, x, y):
    """b at the points x, y, bilinear; outside: the edge."""
    h, w = b.shape; x = np.clip(x, 0, w - 1.001); y = np.clip(y, 0, h - 1.001); i, j = y.astype(np.int32), x.astype(np.int32)
    u, v = (x - j).astype(np.float32), (y - i).astype(np.float32); p = i * w + j; f = b.ravel()
    return (f[p] * (1 - u) + f[p + 1] * u) * (1 - v) + (f[p + w] * (1 - u) + f[p + w + 1] * u) * v


def tiles(a): h, w = a.shape; return a.reshape(BANDS, h // BANDS, COLS, w // COLS).transpose(0, 2, 1, 3).reshape(BANDS * COLS, -1)


def flow(pa, pb):
    """pa, pb: the same picture in three sizes, small last -> (movement of every tile in pixels, is it good?, how far below the middle of the
    tile the rows are that gave the movement, in parts of the picture's height: half a tile of plain sky gives none)"""
    d = np.tile(whole_shift(pa[-1], pb[-1]), (BANDS * COLS, 1)) / 2; good = None
    for a, b in zip(reversed(pa), reversed(pb)):
        d = d * 2; h, w = a.shape; gy, gx = np.gradient(a); y, x = np.mgrid[:h, :w].astype(np.float32); T, X, Y = tiles(a), tiles(x), tiles(y); GX, GY = tiles(gx), tiles(gy)
        for _ in range(5 if a is pa[0] else 3):
            XX, YY = X + d[:, :1].astype(np.float32), Y + d[:, 1:].astype(np.float32); inside = (XX > 0) & (XX < w - 1) & (YY > 0) & (YY < h - 1)
            e = (T - sample(b, XX, YY)) * inside; n = inside.sum(1); e -= (e.sum(1) / np.maximum(n, 1))[:, None] * inside; ix, iy = GX * inside, GY * inside
            q = 1 / np.sqrt(1 + (e / 12) ** 2); xx, yy, xy = (ix * ix * q).sum(1), (iy * iy * q).sum(1), (ix * iy * q).sum(1); det = xx * yy - xy ** 2 + 1e-3
            bx, by = (ix * e * q).sum(1), (iy * e * q).sum(1)
            step = np.column_stack([(yy * bx - xy * by) / det, (xx * by - xy * bx) / det]); d = d + np.clip(step, -3, 3)
        good = (np.abs(step).max(1) < 0.05) & (n > 0.5 * T.shape[1]) & (np.minimum(xx, yy) / T.shape[1] > 0.5)
    rows = Y - Y.mean(1, keepdims=True); return d, good, np.column_stack([(ix * ix * q * rows).sum(1) / (xx + 1e-3), (iy * iy * q * rows).sum(1) / (yy + 1e-3)]) / h


def motion(pictures):
    """-> (pairs of frames, BANDS, 4): movement of each band of rows, in parts of the picture's width and height, nan = not found;
    and for both how far below the middle of the band it was seen"""
    out, prev = [], None
    for f in pictures:
        h, w = f.shape; f = f.astype(np.float32); p = [f, half(f)]; p.append(half(p[1]))
        if prev:
            d, ok, low = flow(prev, p); d, ok, low = d.reshape(BANDS, COLS, 2), ok.reshape(BANDS, COLS), low.reshape(BANDS, COLS, 2); row = np.full((BANDS, 4), np.nan)
            x = (np.arange(COLS) - (COLS - 1) / 2) / COLS; A = np.stack([np.ones(COLS), x, x * x], 1)
            for b in range(BANDS):                                    # tiles away from the middle move more: a parabola over the columns
                k = ok[b].copy()
                while k.sum() >= 4:
                    c = np.linalg.lstsq(A[k], d[b][k], rcond=None)[0]; e = np.abs(A @ c - d[b]).max(1) * k
                    if e.max() < .5: row[b] = *((A @ c).mean(0) / (w, h)), *low[b][k].mean(0); break
                    k[np.argmax(e)] = False
            out.append(row)
        prev = p
    return np.array(out).reshape(-1, BANDS, 4)


# ---- against the gyro ----
def usable(ok): n = ok.sum(0); return n >= max(60, .7 * n.max())        # bands seen often enough: one that comes and goes is the edge of the sky


ROWS = (np.arange(BANDS) + .5) / BANDS - .5


def model(d, axis, period, t, turn, late, scan, keep=None):
    """Fit band by band: movement = gains x turn between the two exposures + constant. late: what has to be added to the lead.
    -> (squared error, residuals, gains of the main axis in 1/rad)"""
    i = np.arange(len(d))[:, None]; row = ROWS + np.nan_to_num(d[:, :, 2 + axis]); a = i * period + row * scan; b = (i + 1) * period + (row + np.nan_to_num(d[:, :, 1])) * scan
    X = np.stack([np.interp(b - late, t, turn[:, k]) - np.interp(a - late, t, turn[:, k]) for k in range(3)] + [np.ones_like(a)], 2)
    y = d[:, :, axis]; X = np.concatenate([X, (X[:, :, axis] * np.nan_to_num(y))[:, :, None]], 2)      # last: the gain changes while a point moves outwards
    ok = np.isfinite(y) & (a - late > t[0]) & (b - late < t[-1]); ok = ok & keep if keep is not None else ok
    ok = ok & usable(ok); y = np.where(ok, y, 0); X = X * ok[:, :, None]; size = np.sqrt((X ** 2).sum(0)) + 1e-12; X = X / size; q, half_way = ok.astype(float), ok.sum(0)[None] // 2
    for _ in range(4):                                                # least squares, outliers count less each time
        c = np.linalg.solve(np.einsum("nbi,nbj,nb->bij", X, X, q) + 1e-9 * np.eye(5), np.einsum("nbi,nb,nb->bi", X, y, q)[:, :, None])[:, :, 0]
        r = y - np.einsum("nbi,bi->nb", X, c); limit = 3.7 * np.take_along_axis(np.sort(np.where(ok, np.abs(r), 9), 0), half_way, 0) + 1e-9; q = ok / (1 + (r / limit) ** 2)
    gain = np.where(ok.any(0), c[:, axis] / size[:, axis], np.nan); res = np.where(ok, r * np.sqrt(q), np.nan)
    return np.nansum(res ** 2) / max(ok.sum(), 1), res, gain


def refine(cost, p, step):
    """Minimum of a smooth function of two values: a parabola through the points around the best one, again with smaller steps."""
    p, step = np.array(p, float), np.array(step, float); G = [(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)]
    for _ in range(12):
        v = np.array([cost(*(p + step * g)) for g in G]); A = np.array([[1, i, j, i * i, i * j, j * j] for i, j in G]); c = np.linalg.lstsq(A, v, rcond=None)[0]
        H = np.array([[2 * c[3], c[4]], [c[4], 2 * c[5]]]); best = np.array(G[int(np.argmin(v))], float)
        m = np.linalg.solve(H, -c[1:3]) if np.all(np.linalg.eigvalsh(H) > 0) else best * 2
        p = p + step * np.clip(m, -2, 2)
        if np.abs(m).max() < 1: step = step / 2.5
        if (step < 2e-5).all(): break
    return p


def measure(d, axis, period, t, w, scan):
    """One direction of one clip -> dict, or None if there is hardly any movement that way."""
    turn = np.vstack([np.zeros(3), np.cumsum(w, 0) * .002]); tt = np.append(t - .001, t[-1] + .001); speed = np.interp(np.arange(len(d)) * period, t, w[:, axis])
    if np.std(speed) < 0.05: return None
    grid = np.arange(-REACH, REACH + 1e-9, .002); c = [model(d, axis, period, tt, turn, o, scan)[0] for o in grid]; o = grid[int(np.argmin(c))]
    if abs(o) > REACH - .003: raise Bad("时间差超出可测范围，或陀螺仪记录不是这一段的")
    keep = np.abs(np.nan_to_num(d[:, :, :2])).max(2) < .06                      # fast jerks blur and lose tiles
    part = np.arange(len(d)) * 6 // len(d); every = np.isfinite(d[:, :, axis]) & keep
    fit = lambda mask, p, s: refine(lambda a, b: model(d, axis, period, tt, turn, a, b, mask)[0], p, s)
    o, ro = fit(every, (o, scan), (.002, .002)); _, res, gain = model(d, axis, period, tt, turn, o, ro, every)
    jack = np.array([fit(every & (part != k)[:, None], (o, ro), (.0005, .001)) for k in range(6)]); se = np.sqrt(5 / 6 * ((jack - jack.mean(0)) ** 2).sum(0))
    left = np.sqrt(np.nanmean(res ** 2)) / np.nanstd(d[:, :, axis][every])
    # Away from the middle a turn moves the picture more: gain = (1 + (r view)^2) / view, r = distance from the middle, view = size / focal length
    g, r2 = np.abs(gain), np.mean(((np.arange(COLS) + .5) / COLS - .5) ** 2) if axis == 0 else (ROWS + np.nanmean(np.where(every, d[:, :, 3], np.nan), 0)) ** 2; view = (g - np.sqrt(np.maximum(g * g - 4 * r2, 0))) / (2 * r2)
    return {"axis": axis, "late": o, "readout": ro, "se": se, "left": left, "view": np.nanmedian(view)}


def clip(mov, profiles, o):
    """-> (profile, [one result per direction])"""
    size, rate, first = probe(mov); p = video_profiles.find(profiles, size, rate)
    if not p: raise Bad(f"没有这种录像模式的参数：{size[0]}x{size[1]} {rate:g}p")
    t, w, lead, name = gyro_from(mov, p, o.lead); period = p["fps"][1] / p["fps"][0]
    h = round(WIDTH * size[1] / size[0] / (4 * BANDS)) * 4 * BANDS; print(f"{mov.name}：{p['name']}，记录 {name}（录制时的提前量 {lead / 1000:g} 毫秒），正在分析画面……", flush=True)
    d = motion(frames(mov, WIDTH, h, o.seconds, first, period))
    if len(d) * period < 8: raise Bad(f"太短或解码不全：只有 {(len(d) + 1) * period:.1f} 秒，至少要 10 秒")
    if t[-1] < min(len(d) * period, o.seconds) * .8: raise Bad(f"{name} 只覆盖视频的前 {t[-1]:.1f} 秒")
    if np.isfinite(d).mean() < .3: raise Bad("画面里能跟踪的细节太少，或晃得太快、太糊")
    use = usable(np.isfinite(d[:, :, 0])); plain = "、".join(str(k + 1) for k in range(BANDS) if not use[k])
    if use.sum() < 5: raise Bad(f"画面从上到下分成 {BANDS} 条，第 {plain} 条没有足够的细节（天空、白墙、水面），测不准：请让整个画面都有细节，再拍一次")
    if plain: print(f"  第 {plain} 条（从上到下共 {BANDS} 条）细节不够，没有用它")
    out = [r for a in (0, 1) if (r := measure(d, a, period, t, w, p["readout_us"] * 1e-6))]
    if not out: raise Bad("几乎没有来回摇动，测不出时间")
    moved = {r["axis"]: np.nanstd(d[:, :, r["axis"]]) for r in out}; good = []
    for r in out:
        r["lead_us"] = lead + r["late"] * 1e6; r["readout_us"] = r["readout"] * 1e6; r["name"] = mov.name
        r["ok"] = r["left"] < .25 and r["se"][0] < 5e-4 and r["se"][1] < 1e-3 and r["readout"] > .001
        if not r["ok"] and moved[r["axis"]] < max(moved.values()) / 3: continue                      # the clip was made for the other direction
        note = "" if r["ok"] else "  ← 不可信，不采用"
        print(f"  {AXES[r['axis']]}：首帧提前量 {r['lead_us'] / 1000:.2f} ± {r['se'][0] * 1e3:.2f}，读出 {r['readout_us'] / 1000:.2f} ± {r['se'][1] * 1e3:.2f} 毫秒，"
              f"未解释的运动 {r['left']:.0%}{note}"); good.append(r)
    good = [r for r in good if r["ok"]]
    if not good: raise Bad("画面运动和陀螺仪对不上：可能防抖没关、记录不是这一段的、场景里有东西在动，或摇得太匀")
    return p, good


def reference(p): return p["name"].startswith("6K")                   # reads the whole width and height of the sensor


def combine(p, rs, ref):
    """All results of one mode -> (may they be used?, new values, lines to print)"""
    say, seen = [], False; lead, ro = (np.array([r[k] for r in rs]) for k in ("lead_us", "readout_us")); names = {r["name"] for r in rs}
    a, b = np.ptp(lead), np.ptp(ro); wl, wr = (np.array([1 / max(r["se"][k], 5e-5) ** 2 for r in rs]) for k in (0, 1))
    new = {"readout_us": int(round((ro * wr).sum() / wr.sum())), "lead_us": int(round((lead * wl).sum() / wl.sum())), "crop": p["crop"]}
    if len(names) < 2: say.append("只有一段可用，无法互相核对，不能写入配置"); ok = False
    else:
        ok = a <= AGREE_US and b <= AGREE_US
        say.append(f"{len(names)} 段之间最多相差：首帧提前量 {a / 1000:.2f}，读出 {b / 1000:.2f} 毫秒 → {'一致' if ok else '不一致（应在 1 毫秒内），请重拍'}")
    if new["lead_us"] < 0: say.append("首帧提前量是负数，不合理"); ok = False
    if ref is not None:
        v = [[np.median([r["view"] for r in s if r["axis"] == k]) if any(r["axis"] == k for r in s) else None for k in (0, 1)] for s in (rs, ref)]
        if None in v[0] + v[1]: say.append("画面范围：两种模式都要有左右和上下各一段可用，这次没有测")
        else:
            size = [video_profiles.SENSOR[k] * v[0][k] / v[1][k] for k in (0, 1)]; off = [size[k] / p["crop"][2 + k] - 1 for k in (0, 1)]
            say.append(f"画面范围（以 6K 为准）：宽 {size[0]:.0f}，高 {size[1]:.0f}，与现值相差 {off[0]:+.1%} / {off[1]:+.1%}")
            seen = True
            if max(map(abs, off)) <= CROP_LIMIT: say.append("相差不到 1%，画面范围不变")
            elif min(map(abs, off)) > CROP_LIMIT and abs(off[0] - off[1]) < CROP_LIMIT or max(size[k] / video_profiles.SENSOR[k] for k in (0, 1)) > 1 + CROP_LIMIT:
                seen = False; say.append("宽高同比例变了，或比传感器还大：多半是两种模式的焦段不同。画面范围不改，时间参数不受影响")
            else: c = [min(int(round(s / 2)) * 2, m) for s, m in zip(size, video_profiles.SENSOR)]; new["crop"] = [(m - s) // 2 for s, m in zip(c, video_profiles.SENSOR)] + c
    elif not reference(p): say.append("画面范围：没有给同焦段的 6K 片段，这次没有测，沿用现值")
    new.update(status="measured", uncertainty_us={"readout": max(int(b), 300), "lead": max(int(a), 300)},
               source=f"tools/measure_timing.py, {datetime.date.today()}, {', '.join(sorted(names))}" + ("" if seen else ". Crop not measured, taken over from before"))
    return ok, new, say


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); a.add_argument("clips", nargs="+", type=Path, help="MOV 文件")
    a.add_argument("--write", action="store_true", help="一致时写进 build/video_profiles.json")
    a.add_argument("--lead", type=fix_jsonl.Given, metavar="毫秒", help="录制时用的首帧提前量，只用于配置里查不到的片段")
    a.add_argument("--seconds", type=float, default=40, help="每段最多分析多少秒，默认 40")
    a.add_argument("--profiles", type=Path, default=video_profiles.FILE, help=argparse.SUPPRESS); o = a.parse_args(argv)
    profiles, found, bad, wrote = video_profiles.load(o.profiles), {}, 0, []
    for mov in o.clips:
        try:
            if not mov.is_file(): raise Bad("没有这个文件")
            p, r = clip(mov, profiles, o); found.setdefault(p["name"], []).extend(r)
        except (Bad, OSError) as e: bad += 1; print(f"不能用  {mov.name}：{e}", file=sys.stderr)
    six = [p["name"] for p in profiles if p["name"] in found and reference(p)]
    only = set(six) if len(six) < len(found) else {"6K 29.97p"} & found.keys() if len(found) > 1 else set()      # clips to compare the crop with
    ref = [r for n in only for r in found[n]] or None
    for p in profiles:
        if p["name"] not in found: continue
        ok, new, say = combine(p, found[p["name"]], None if p["name"] in only else ref); print(f"\n{p['name']}（现值：{p['status']}，提前量 {p['lead_us'] / 1000:g}，读出 {p['readout_us'] / 1000:g} 毫秒）")
        for s in say: print("  " + s)
        if p["name"] in only: print("  这里只作画面范围的对照，不改它的配置" + ("；要改就单独给出这几段" if ok else "")); continue
        if not ok: print("  没有可写入的结果"); bad += 1; continue
        video_profiles.renew(p, new); show = {k: p[k] for k in ("name", "status", "readout_us", "lead_us", "crop", "uncertainty_us", "source")}
        print("  写进 build/video_profiles.json 的数值：\n    " + json.dumps(show, ensure_ascii=False)); wrote.append(p)
    if wrote and o.write:
        video_profiles.save(profiles, o.profiles)
        print("\n已写入。接下来：重新生成 S9KVID.DAT；用 fix_jsonl.py 改正以前录的 JSONL；再开着防抖录一段，在 Gyroflow 里确认同步")
    elif wrote: print("\n还没有写入；确认无误后加 --write 再运行一次")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
