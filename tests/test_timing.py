# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""measure_timing.py, fix_jsonl.py and video_profiles.py on made-up clips: a camera with known lead, readout and crop turns in front of a
picture, its rows exposed one after the other; the logger's files are written with the camera's arithmetic and wrong values."""
import contextlib, io, json, math, os, re, shutil, struct, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]; sys.path[:0] = [str(ROOT / "build"), str(ROOT / "tools")]
import fix_jsonl, video_profiles
try: import measure_timing, numpy as np
except ImportError: np = None
FFMPEG = shutil.which("ffmpeg")
US, LATE = 1_000_000, 11_000
HEAD = ('{"magicString":"GyroflowProtobuf","protocolVersion":1,"header":{"camera":{"cameraBrand":"Panasonic","cameraModel":"DC-S9","pixelPitchXNm":5980,"pixelPitchYNm":5980,'
        '"sensorPixelWidth":5952,"sensorPixelHeight":3968,"imuOrientation":"xyZ"},"clip":{"frameWidth":%d,"frameHeight":%d,"recordFrameRate":%r,"sensorFrameRate":%r,'
        '"fileFrameRate":%r,"imuSampleRate":500,"pixelAspectRatio":1.0,"frameReadoutTimeUs":%d,"frameReadoutDirection":"TopToBottom"}},"frame":{')
PRE = '{"magicString":"GyroflowProtobuf","protocolVersion":1,"frame":{'


def jsonl(gyro, recs, p, lag, frames=None):
    """What video.S writes: gyro readings >> 12 every 2 ms, stabiliser records >> 7 every 4 ms, lag = first sample to centre of frame 1 in us."""
    num, den = p["fps"]; ro, late, (w, h) = p["readout_us"], p["ibis_shift_us"], p["frame"]; rate = num / den; out = []
    start = lambda i: (i * den * US + num // 2) // num - ro // 2
    cut = lambda a, b: abs(a) // b * (1 if a >= 0 else -1); i = 0
    while (start(i + 1) + lag) // 2000 + 1 < len(gyro) and (start(i + 1) + lag + late) // 4000 + 2 < len(recs) and i != frames:
        a, b = start(i), start(i + 1); k = (a + lag + 1999) // 2000; imu, pos = [], []
        while k * 2000 - lag < b: imu.append('{"sampleTimestampUs":%d,"gyroscopeX":%de-6,"gyroscopeY":%de-6,"gyroscopeZ":%de-6}' % (k * 2000 - lag, *(int(v) << 12 for v in gyro[k]))); k += 1
        for m in range(8):
            t = a + ((b - a) * m >> 3); r, f = divmod(t + lag + late, 4000)
            v = [(int(x) << 7) + cut((int(y) - int(x)) * f << 7, 4000) for x, y in zip(recs[r], recs[r + 1])]
            pos.append('{"sampleTimestampUs":%d,"shiftXNm":%d,"shiftYNm":%d,"rollAngleDegrees":%de-6}' % (t, v[0], -v[1], v[2]))
        out.append((HEAD % (w, h, rate, rate, rate, ro) if i == 0 else PRE) + '"startTimestampUs":%d,"endTimestampUs":%d,"frameNumber":%d,"cropX":%d,"cropY":%d,"cropWidth":%d,"cropHeight":%d,"imu":['
                   % (a, a + ro, i + 1, *p["crop"]) + ",".join(imu) + '],"ibis":[' + ",".join(pos) + "]}}\n"); i += 1
    return "".join(out).encode()


def made(p, **new): return {**p, **new}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name); self.p = {p["name"]: p for p in video_profiles.load()}

    def run_it(self, tool, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out): code = tool.main([str(x) for x in a])
        return code, out.getvalue()


class Profiles(Base):
    def test_file_and_table(self):
        self.assertEqual({p["quality"] for p in self.p.values()}, {"0x138", "0x13A", "0x139", "0x13B", "0x0B5"})
        for q in ("6K 25p", "6K 24.00p", "3K 59.94p"): self.assertEqual(self.p[q]["status"], "estimated")
        self.assertIs(video_profiles.find(self.p.values(), (5952, 3968), 23.976), self.p["6K 23.98p"]); self.assertIs(video_profiles.find(self.p.values(), (5952, 3968), 24.0), self.p["6K 24.00p"])
        self.assertIsNone(video_profiles.find(self.p.values(), (3840, 2160), 59.94))
        t = video_profiles.asm(self.p.values())
        self.assertIn(".word 400400, 60000, 1001, 12400, 11000, 264000", t); self.assertIn(".word 800800, 30000, 1001, 25000, 11000, 420000", t)
        exe = shutil.which(os.environ.get("CROSS", "aarch64-linux-gnu-") + "as")
        if exe:
            (self.d / "t.S").write_text(t); subprocess.check_call([exe, "-o", self.d / "t.o", self.d / "t.S"])
            subprocess.check_call([exe[:-2] + "objcopy", "-O", "binary", "-j", ".text", self.d / "t.o", self.d / "t.bin"]); b = (self.d / "t.bin").read_bytes()
            self.assertEqual(len(b), 5 * 72 + 4); self.assertEqual(struct.unpack_from("<HBB6I6H", b, 4 * 72), (0x0B5, 3, 1, 400400, 60000, 1001, 12400, 11000, 264000, 2976, 1984, 0, 0, 5952, 3968))
            self.assertEqual((b[4 * 72 + 40:].split(b"\0")[0], b[4 * 72 + 64:].split(b"\0")[0]), (b"59.94005994005994", b"12.4"))

            p = made(self.p["3K 59.94p"], crop=[6, 41, 5940, 3886], ibis_shift_us=8000, status="measured", jsonl=False); (self.d / "t.S").write_text(video_profiles.asm([p]))
            subprocess.check_call([exe, "-o", self.d / "t.o", self.d / "t.S"]); subprocess.check_call([exe[:-2] + "objcopy", "-O", "binary", "-j", ".text", self.d / "t.o", self.d / "t.bin"])
            self.assertEqual(struct.unpack_from("<HBB6I6H", (self.d / "t.bin").read_bytes()), (0x0B5, 1, 0, 400400, 60000, 1001, 12400, 8000, 264000, 2976, 1984, 6, 41, 5940, 3886))

    def test_no_set_of_values_got_lost(self):
        """Cameras may have written clips with these. If this fails the JSON was changed by hand: move the old set to "earlier"."""
        for name, ro, lead in (("6K 29.97p", 25000, 17500), ("6K 23.98p", 25000, 17500), ("6K 25p", 25100, 17700), ("6K 24.00p", 25100, 17700), ("3K 59.94p", 12400, 11000)):
            self.assertEqual(fix_jsonl.known(self.p[name], ro, [0, 0, 5952, 3968])["lead_us"], lead)

    def test_a_readout_that_ends_in_9_is_never_a_profile(self):
        p = self.p["6K 25p"]; video_profiles.renew(p, {"readout_us": 23609}); self.assertEqual(p["readout_us"], 23610); video_profiles.check(self.p.values())
        with self.assertRaises(AssertionError): video_profiles.check([made(p, readout_us=23609)])

    def test_new_values_keep_the_old_ones(self):
        p = self.p["3K 59.94p"]; old = video_profiles.timing(p); video_profiles.renew(p, {"lead_us": 9000, "status": "measured"})
        self.assertEqual((p["readout_us"], p["lead_us"], video_profiles.timing(p["earlier"][0])), (12401, 9000, old))     # the readout tells the sets apart
        f = self.d / "p.json"; shutil.copy(video_profiles.FILE, f); video_profiles.save(list(self.p.values()), f); self.assertEqual(video_profiles.load(f), list(self.p.values()))


class Fix(Base):
    """The corrected file against the one the camera would have written with the right values from the start."""
    def data(self, n=2500, seed=1):
        import random; r = random.Random(seed); g, q = [], []
        for k in range(n): g.append([round(300 * math.sin(k / 40 + a) + r.gauss(0, 20)) for a in range(3)])
        for k in range(n // 2 + 1): q.append([round(900 * math.sin(k / 30 + a) + 200 * math.sin(k / 5 + a) + r.gauss(0, 3)) for a in range(3)])
        return g, q

    def case(self, name, lag=475_123, **new):
        """-> (result, right file, text, clip made from the wrong file)"""
        g, q = self.data(); p = self.p[name]; right = made(p, **new); f = self.d / "P1030001.JSONL"; wrong = jsonl(g, q, p, lag); f.write_bytes(wrong)
        video_profiles.renew(p, {**new, "status": "measured"}); right["readout_us"] = p["readout_us"]; j = self.d / "p.json"; shutil.copy(video_profiles.FILE, j); video_profiles.save(list(self.p.values()), j)
        code, out = self.run_it(fix_jsonl, "--profiles", j, self.d); self.assertEqual(code, 0, out); g, q = g + [[7777, 1, 2]] * 40, q + [[55, 5, 5]] * 40     # the camera went on
        return f.read_bytes(), jsonl(g, q, right, lag - (new.get("lead_us", p["earlier"][0]["lead_us"]) - p["earlier"][0]["lead_us"]), wrong.count(b"\n")), out, wrong, j

    def same(self, a, b, out):
        """Every frame the same, but the first and the last where the tool says that data is missing."""
        a, b = a.splitlines(), b.splitlines(); self.assertEqual(len(a), len(b)); self.assertGreater(len(a), 250); wrong = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        self.assertEqual(wrong, [0] * ("片头缺" in out) + [len(a) - 1] * ("片尾缺" in out))

    def test_60p_is_exact(self):
        for lag in (475_123, 477_000):                                # either of two gyro samples has the record; 477000: on the records themselves
            for new in ({"lead_us": 7300, "readout_us": 12730}, {"lead_us": 17501, "crop": [0, 41, 5952, 3886]}, {"readout_us": 11900}, {"lead_us": 9500, "ibis_shift_us": 8000}):
                self.setUp(); got, want, out, wrong, j = self.case("3K 59.94p", lag, **new)
                self.assertNotIn("内插", out); self.same(got, want, out)
                self.assertIn(("片头缺" in out, "片尾缺" in out), {7300: [(False, True)], 17501: [(True, False)], 9500: [(False, True)]}.get(new.get("lead_us"), [(False, False)]), out)
                self.assertEqual(got.count(b"\n"), wrong.count(b"\n")); self.assertEqual((self.d / "P1030001.JSONL.orig").read_bytes(), wrong)

    def test_other_rates(self):
        for name in ("6K 25p", "6K 24.00p", "6K 29.97p", "6K 23.98p"):
            self.setUp(); got, want, out, _, _ = self.case(name, lead_us=15200, readout_us=25830); g, w = (fix_jsonl.Clip(x, list(self.p.values())) for x in (got, want))
            self.assertEqual(g.gyro[:2200], w.gyro[:2200]); self.assertEqual([t for t, _ in g.ibis[:700]], [t for t, _ in w.ibis[:700]])
            worst = max(abs(a - b) for (_, x), (_, y) in zip(g.ibis[8:700], w.ibis[8:700]) for a, b in zip(x, y)); self.assertLess(worst, 4000 if "内插" in out else 1)    # nm; one pixel is 5980

    def test_crop_only_changes_nothing_else(self):
        for name in ("3K 59.94p", "6K 25p"):
            self.setUp(); g, q = self.data(600); f = self.d / "A.JSONL"; b = jsonl(g, q, self.p[name], 480_000); f.write_bytes(b); self.run_it(fix_jsonl, "--crop", "10,20,5900,3900", f)
            self.assertEqual(f.read_bytes(), b.replace(b'"cropX":0,"cropY":0,"cropWidth":5952,"cropHeight":3968', b'"cropX":10,"cropY":20,"cropWidth":5900,"cropHeight":3900'))

    def test_again_and_back(self):
        got, _, out, wrong, j = self.case("3K 59.94p", lead_us=9000, readout_us=12600); f = self.d / "P1030001.JSONL"; self.assertIn("首帧提前量 11 → 9", out)
        self.assertIn("已经是这些数值", self.run_it(fix_jsonl, "--profiles", j, f)[1])
        self.run_it(fix_jsonl, "--profiles", j, "--lead", "14", f); self.assertNotEqual(f.read_bytes(), got); self.run_it(fix_jsonl, "--profiles", j, f); self.assertEqual(f.read_bytes(), got)
        self.assertIn("会改", self.run_it(fix_jsonl, "--profiles", j, "--dry-run", "--lead", "14", f)[1]); self.assertEqual(f.read_bytes(), got)
        self.assertEqual(f.stat().st_mtime_ns, f.with_name(f.name + ".orig").stat().st_mtime_ns); self.run_it(fix_jsonl, "--undo", f); self.assertEqual(f.read_bytes(), wrong); self.assertEqual([x.name for x in self.d.glob("P1*")], ["P1030001.JSONL"])
        self.assertIn("没有被本脚本改过", self.run_it(fix_jsonl, "--undo", f)[1])

    def test_old_lead_is_for_unknown_clips_only(self):
        g, q = self.data(600); p, six = self.p["3K 59.94p"], self.p["6K 29.97p"]; a, b, c = (self.d / f"{x}.JSONL" for x in "ABC")
        a.write_bytes(jsonl(g, q, made(p, readout_us=12500, lead_us=10900), 480_000)); b.write_bytes(jsonl(g, q, six, 480_000)); c.write_bytes(jsonl(g, q, made(self.p["6K 25p"], readout_us=25400, lead_us=17500), 480_000)); old = b.read_bytes(), c.read_bytes()
        out = self.run_it(fix_jsonl, self.d)[1]; self.assertEqual(out.count("请用 --old-lead"), 2)
        out = self.run_it(fix_jsonl, "--old-lead", "10.9", self.d)[1]; self.assertIn("首帧提前量 10.9 → 11", out); self.assertIn("按 --old-lead", out); self.assertIn("B.JSONL：已经是这些数值", out); self.assertIn("一次只能用于一组", out)
        self.assertEqual((b.read_bytes(), c.read_bytes()), old); self.same60(a.read_bytes(), jsonl(g, q, p, 480_000 - 100))
        self.assertIn("首帧提前量 17.5 → 17.7", self.run_it(fix_jsonl, "--old-lead", "17.5", c)[1])

    def same60(self, a, b): a, b = a.splitlines(), b.splitlines(); n = min(len(a), len(b)) - 1; self.assertGreater(n, 30); self.assertEqual(a[1:n], b[1:n])

    def test_values_given_by_hand_are_not_taken_for_the_profile(self):
        g, q = self.data(600); p = self.p["3K 59.94p"]; f = self.d / "A.JSONL"; f.write_bytes(jsonl(g, q, p, 480_000)); orig = self.d / "A.JSONL.orig"
        self.assertIn("12.399", self.run_it(fix_jsonl, "--lead", "9", f)[1]); orig.unlink(); hand = f.read_bytes()
        self.assertIn("请用 --old-lead", self.run_it(fix_jsonl, f)[1]); self.assertEqual(f.read_bytes(), hand)
        self.run_it(fix_jsonl, "--old-lead", "9", f); self.same60(f.read_bytes(), jsonl(g, q, p, 480_000))
        self.run_it(fix_jsonl, "--undo", f); orig.unlink(missing_ok=True); f.write_bytes(jsonl(g, q, p, 480_000))
        for a in (("--readout", "12.6"), ("--crop", "0,40,5952,3888", "--lead", "9")):                                             # also when nothing in the file has the values today
            self.run_it(fix_jsonl, *a, f); orig.unlink(); self.assertIn("请用 --old-lead", self.run_it(fix_jsonl, f)[1]); f.write_bytes(jsonl(g, q, p, 480_000))
        self.run_it(fix_jsonl, "--readout", "12.6", f); self.assertEqual(json.loads(f.read_bytes().splitlines()[0])["header"]["clip"]["frameReadoutTimeUs"] % 10, 9)

    def test_wrong_input_is_left_alone(self):
        g, q = self.data(600); p = self.p["3K 59.94p"]; b = jsonl(g, q, p, 480_000); f = self.d / "A.JSONL"; l = b.split(b"\n"); other = jsonl(*self.data(600, 2), p, 480_000)
        for bad, why in ((b[:-700], "不是完整"), (b"", "不是完整"), (b"\n".join(l[:9] + l[10:]), "时间和预期不符"), (b.replace(b"DC-S9", b"DC-S1"), "不是 S9"), (b.replace(b'"frameWidth":2976', b'"frameWidth":3840'), "没有这种录像模式"),
                         (jsonl(g, q, made(p, readout_us=13000), 480_000), "--old-lead"), (jsonl(g, q, made(p, crop=[0, 40, 5952, 3888]), 480_000), "--old-lead"),
                         (b"\n".join(l[:9] + [re.sub(rb'"imu":\[\{[^}]*\},', b'"imu":[', l[9])] + l[10:]), "陀螺仪数据有缺口"), (b"\n".join(l[:9] + [l[9].replace(b'"shiftXNm"', b'"shift"')] + l[10:]), "不符"), (b"{}\n", "不是完整")):
            f.write_bytes(bad); code, out = self.run_it(fix_jsonl, "--lead", "9", f) if why != "--old-lead" else self.run_it(fix_jsonl, f)
            self.assertIn(why, out); self.assertIn("跳过 1 个", out); self.assertEqual(f.read_bytes(), bad); self.assertEqual(len(list(self.d.iterdir())), 1)
        f.write_bytes(b); self.run_it(fix_jsonl, "--lead", "9", f); f.write_bytes(other)                                                                 # a new clip with the same name
        for how in ("--undo", "--dry-run"): self.assertIn("不像是它的原件", self.run_it(fix_jsonl, how, f)[1])
        self.assertEqual(f.read_bytes(), other); self.assertEqual(self.run_it(fix_jsonl, self.d / "no.JSONL")[0], 1)


class Rig:
    """A camera that turns in front of a far picture. seconds of a clip; main: 0 = left-right, 1 = up-down."""
    FIRST = 0.5123                                                    # first sample -> first frame signal, s
    def __init__(self, main, seconds, seed=0, steady=False, swing=50.):
        r = np.random.default_rng(seed); self.seconds = seconds; n = int((seconds + 1.5) * 1000); t = np.arange(n) / 1000; w = np.zeros((n, 3))
        for a in range(3): w[:, a] = sum(1.5 * np.sin(2 * np.pi * f * t + r.uniform(0, 6)) for f in (1.7, 3.1, 5.3, 8.9))      # hand, degrees/s
        s = 2 * np.pi * (1.0 * t + .25 * np.sin(2 * np.pi * .23 * t)); w[:, main] += 1.5 if steady else swing * np.sin(s) * (1 + .3 * np.sin(2 * np.pi * .37 * t))
        if steady: w *= .02; w[:, main] += 1.5
        self.w = np.radians(w); R = np.eye(3); self.R = np.empty((n, 3, 3)); self.r = r
        for k in range(n): self.R[k] = R; R = R @ self.small((self.w[k] + self.w[min(k + 1, n - 1)]) / 2000)
    @staticmethod
    def small(v):                                                     # yaw, pitch, roll -> rotation
        y, p, q = np.moveaxis(np.asarray(v), -1, 0); o = np.zeros_like(y); K = np.stack([np.stack([o, -q, y], -1), np.stack([q, o, -p], -1), np.stack([-y, p, o], -1)], -2)
        return np.eye(3) + K + K @ K / 2
    def pictures(self, size, period, lead, readout, view=(1.977, 1.318), noise=1.5, sky=0.):
        """lead, readout in s: the truth. view: width and height of the picture / focal length. sky: part of the picture that is plain at the top."""
        w, h = size; T = 900; r = np.random.default_rng(5); tex = np.zeros((T, T))
        for s in (3, 6, 14, 40, 110): k = np.fft.rfftfreq(T)[None] ** 2 + np.fft.fftfreq(T)[:, None] ** 2; g = np.fft.irfft2(np.fft.rfft2(r.normal(size=(T, T))) * np.exp(-k * (s * 1.5) ** 2), (T, T)); tex += g / g.std()
        tex = (128 + 28 * tex).astype(np.float32); u, v = (np.arange(w) + .5) / w - .5, (np.arange(h) + .5) / h - .5
        if sky: tex[:int(((sky - .5) * view[1] / 3.4 + .5) * T)] = 200
        ray = np.stack([np.broadcast_to(u * view[0], (h, w)), np.broadcast_to((v * view[1])[:, None], (h, w)), np.ones((h, w))], -1)
        for i in range(int(self.seconds / period)):
            c = self.FIRST - lead + i * period + v * readout; k = np.floor(c * 1000).astype(int); R = self.R[k] @ self.small(self.w[k] * (c - k / 1000)[:, None])
            d = np.einsum("hij,hwj->hwi", R, ray); x, y = (d[..., m] / d[..., 2] * T / 3.4 + T / 2 for m in (0, 1))
            yield np.clip(measure_timing.sample(tex, x, y) + self.r.normal(0, noise, (h, w)), 0, 255).astype(np.uint8)
    def readings(self):                                               # the gyro every 2 ms, >> 12
        return np.floor(np.degrees(self.w[::2]) * 1e6 / 4096).astype(int)
    def logged(self, f, p, raw=False, moving=0):
        """The logger's file beside f with the values of profile p: JSONL, or GCSV and IBS."""
        g = self.readings(); q = np.round(moving * np.sin(np.arange(len(g) // 2 + 1)[:, None] / 9 + np.arange(3))).astype(int); lag = round(self.FIRST * 24e6) - 24 * p["lead_us"]
        if not raw: f.with_suffix(".JSONL").write_bytes(jsonl(g, q, p, lag // 24)); return
        rows = g[(lag + 24000) // 48000:]
        f.with_suffix(".GCSV").write_text("GYROFLOW IMU LOG\nversion,1.3\nid,x\norientation,xyZ\nnote,in-camera RAM logger; 500 Hz; source=LIVE; t0=FRAME0  \nvendor,Panasonic\n"
            f"frame_readout_time,{p['readout_us'] / 1000:g}\nframe_readout_direction,0\ntscale,0.000001\ngscale,7.148868616168773e-05\nt,gx,gy,gz\n" + "".join("%d,%d,%d,%d\n" % (k * 2000, *r) for k, r in enumerate(rows)))
        b = bytearray(128); struct.pack_into("<8sHHII", b, 0, b"S9IBIS2\0", 128, 8, 2, len(q)); struct.pack_into("<I", b, 0x40, lag)
        f.with_suffix(".IBS").write_bytes(bytes(b) + np.column_stack([q, q[:, :1] * 0 + 1]).astype("<i2").tobytes())


SMALL = {"6K 29.97p": [192, 128], "6K 25p": [240, 160], "3K 59.94p": [96, 64]}      # made-up picture sizes; the tool works on 192 x 128 here


@unittest.skipUnless(np and FFMPEG, "numpy or ffmpeg is missing")
class Measure(Base):
    def setUp(self):
        super().setUp(); self.ps = [p for p in self.p.values() if p["name"] in SMALL]
        for p in self.ps: p["frame"] = SMALL[p["name"]]
        self.j = self.d / "p.json"; shutil.copy(video_profiles.FILE, self.j); video_profiles.save(self.ps, self.j)
        old = measure_timing.WIDTH; measure_timing.WIDTH = 192; self.addCleanup(setattr, measure_timing, "WIDTH", old)

    def film(self, name, p, pictures, more=()):
        f = self.d / name; w, h = p["frame"]; num, den = p["fps"]
        c = subprocess.Popen([FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", f"{num}/{den}", "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "8", "-pix_fmt", "yuv420p", *more, f], stdin=subprocess.PIPE)
        for x in pictures: c.stdin.write(x.tobytes())
        c.stdin.close(); self.assertEqual(c.wait(), 0); return f

    def test_two_modes_with_crop(self):
        """25p with a scan, a lead and a height that differ from the estimate, against 29.97p with the same lens; JSONL and GCSV mixed."""
        p, ref = self.p["6K 25p"], self.p["6K 29.97p"]; files = []
        for k, (q, main, lead, ro, view, raw) in enumerate(((p, 0, .0212, .0236, (1.977, 1.318 * .97), False), (p, 1, .0212, .0236, (1.977, 1.318 * .97), True),
                                                            (ref, 0, .0175, .0248, (1.977, 1.318), True), (ref, 1, .0175, .0248, (1.977, 1.318), False))):
            r = Rig(main, 8.6, seed=k); f = self.film(f"P103000{k}.MOV", q, r.pictures(q["frame"], q["fps"][1] / q["fps"][0], lead, ro, view)); r.logged(f, q, raw); files.append(f)
        code, out = self.run_it(measure_timing, "--write", "--profiles", self.j, *files); self.assertEqual(code, 0, out)
        n = {x["name"]: x for x in video_profiles.load(self.j)}; got = n["6K 25p"]; self.assertEqual(n["6K 29.97p"], ref)
        if os.environ.get("SHOW"): print(out)
        self.assertLess(abs(got["lead_us"] - 21200), 200, out); self.assertLess(abs(got["readout_us"] - 23600), 500, out); self.assertEqual((got["status"], got["crop"][2]), ("measured", 5952))
        self.assertLess(abs(got["crop"][3] / 3968 - .97), .004, out); self.assertEqual(got["earlier"][0]["lead_us"], 17700)
        code, out = self.run_it(fix_jsonl, "--profiles", self.j, files[0].with_suffix(".JSONL")); self.assertIn("完成", out)      # a clip with the estimate gets the new values

    def test_60p_off_by_more_than_a_frame(self):
        p = self.p["3K 59.94p"]; r = Rig(1, 8.6); lead, ro = .0110 + .0167 + .003, .0127; d = measure_timing.motion(r.pictures((192, 128), 1001 / 60000, lead, ro))
        t = np.arange(len(r.w) // 2) * .002 - (r.FIRST - .011); m = measure_timing.measure(d, 1, 1001 / 60000, t, np.radians(r.readings() * .004096), .0124)
        if os.environ.get("SHOW"): print(m)
        self.assertLess(abs(.011 + m["late"] - lead), 3e-4); self.assertLess(abs(m["readout"] - ro), 6e-4); self.assertAlmostEqual(m["view"] / 1.318, 1, delta=.01)

    def test_what_may_be_written(self):
        p = self.p["3K 59.94p"]; r = lambda n, a, lead=9000, ro=12500, view=1.: {"name": n, "axis": a, "lead_us": lead, "readout_us": ro, "se": (1e-4, 2e-4), "view": view}
        ref = [r("C", 0), r("D", 1)]; go = lambda x, ref=ref: measure_timing.combine(p, x, ref)
        for w, h, crop in ((1, 1.004, [0, 0, 5952, 3968]), (1, .98, [0, 40, 5952, 3888]), (.95, .952, [0, 0, 5952, 3968]), (1.03, 1, [0, 0, 5952, 3968])):
            ok, new, say = go([r("A", 0, view=w), r("B", 1, view=h)]); self.assertTrue(ok); self.assertEqual((new["crop"], new["lead_us"]), (crop, 9000), say)
        self.assertFalse(go([r("A", 0), r("B", 1, lead=10100)])[0]); self.assertFalse(go([r("A", 0), r("B", 1, ro=13600)])[0]); self.assertFalse(go([r("A", 0), r("A", 1)])[0])
        self.assertFalse(go([r("A", 0, lead=-50), r("B", 1, lead=-50)])[0]); self.assertTrue(go([r("A", 0), r("B", 0)], None)[0])

    def test_which_clips_are_only_compared_with(self):
        """3K clips together with 6K clips of any rate: the crop comes from them and their own values stay. clip() is replaced."""
        names = {x.replace(" ", "-"): x for x in self.p}
        def clip(mov, profiles, o):
            a, n = int(mov.name[0]), names[mov.name[2:-4]]; six = n[0] == "6"
            return next(p for p in profiles if p["name"] == n), [{"name": mov.name, "axis": a, "lead_us": 17600 if six else 9000, "readout_us": 25001 if six else 12500, "se": (1e-4, 2e-4), "view": .97 if a and not six else 1.}]
        real = measure_timing.clip; measure_timing.clip = clip; self.addCleanup(setattr, measure_timing, "clip", real)
        def go(*modes):
            shutil.copy(video_profiles.FILE, self.j); f = [self.d / f"{a}_{m}.MOV" for m in modes for a in (0, 1)]
            for x in f: x.write_bytes(b"")
            code, out = self.run_it(measure_timing, "--write", "--profiles", self.j, *f); self.assertEqual(code, 0, out); return {p["name"]: p for p in video_profiles.load(self.j)}, out
        was = {p["name"]: p for p in video_profiles.load()}; k = "3K 59.94p"
        for six in (["6K-29.97p"], ["6K-23.98p"], ["6K-25p"], ["6K-24.00p", "6K-29.97p"]):
            n, out = go("3K-59.94p", *six); self.assertEqual((n[k]["crop"], n[k]["lead_us"], n[k]["status"]), ([0, 60, 5952, 3848], 9000, "measured"), out); self.assertNotIn("not measured", n[k]["source"])
            for x in six: self.assertEqual(n[names[x]], was[names[x]])
        n, out = go("3K-59.94p"); self.assertEqual(n[k]["crop"], was[k]["crop"]); self.assertIn("Crop not measured", n[k]["source"]); self.assertIn("没有给同焦段的 6K", out)
        n, out = go("6K-25p"); self.assertEqual(n["6K 25p"]["lead_us"], 17600); n, out = go("6K-25p", "6K-29.97p"); self.assertEqual((n["6K 25p"]["lead_us"], n["6K 29.97p"]), (17600, was["6K 29.97p"]))

    def test_damaged_films(self):
        p = self.p["6K 29.97p"]; r = np.random.default_rng(1); pics = [np.roll(x, k, 1) for k in range(300) for x in [np.kron(r.integers(0, 255, (16, 24)), np.ones((8, 8))).astype(np.uint8)]]
        f = self.film("A.MOV", p, pics); size, rate, first = measure_timing.probe(f); read = lambda f, first=first: len(list(measure_timing.frames(f, 96, 64, 40, first, 1001 / 30000)))
        self.assertEqual((size, first, read(f)), ((192, 128), 0, 300)); b = bytearray(f.read_bytes()); i = b.find(b"mdat") + 4; n = struct.unpack_from(">I", b, i - 8)[0] - 8
        b[i + n // 2:i + n] = bytes(n - n // 2); f.write_bytes(b)                                                              # as after a bad copy
        with self.assertRaisesRegex(measure_timing.Bad, "损坏"): read(f)
        for k in (1, 2, 150):                                         # one picture is not there, the others keep their times
            f = self.film("B.MOV", p, pics, ("-vf", f"select=not(eq(n\\,{k}))", "-fps_mode", "passthrough"))
            with self.assertRaisesRegex(measure_timing.Bad, f"picture {k + 1} at"): read(f)
        with self.assertRaisesRegex(measure_timing.Bad, "picture 1 at"): read(self.film("C.MOV", p, pics), first - 1001 / 30000)       # the first one

    def test_wrong_inputs(self):
        p = self.p["6K 29.97p"]; r = Rig(0, 8.6); pics = list(r.pictures(p["frame"], 1001 / 30000, .0175, .0248)); f = self.film("A.MOV", p, pics); seen, real = {}, measure_timing.motion
        def once(x): k = f.stat().st_mtime_ns; seen[k] = real(x) if k not in seen else seen[k]; return seen[k]                  # the same film is looked at once
        measure_timing.motion = once; self.addCleanup(setattr, measure_timing, "motion", real)
        def says(text, *a):
            code, out = self.run_it(measure_timing, "--profiles", self.j, "--write", *(a or [f])); self.assertIn(text, out); self.assertEqual(code, 1, out)
            for x in self.d.glob("A.[JGI]*"): x.unlink()
            return out
        before = self.j.read_bytes(); says("旁边没有同名的"); says("没有这个文件", self.d / "B.MOV")
        r.logged(f, p); says("只有一段可用"); r.logged(f, p); says("录制时的提前量 17.5 ", "--lead", "10.9", f)                      # known: the option is not used
        r.logged(f, made(p, readout_us=24000)); says("录制时的提前量 10.9 ", "--lead", "10.9", f)
        Rig(0, 8.6, seed=9, swing=35.).logged(f, p); f.with_suffix(".JSONL").rename(self.d / "A.JSONL.orig"); r.logged(f, p); says("不像是它的原件")
        r.logged(f, p); shutil.copy(f.with_suffix(".JSONL"), self.d / "A.JSONL.orig"); says("记录 A.JSONL.orig"); r.logged(f, p, True); f.with_suffix(".IBS").unlink(); says("没有同名的 .IBS")
        r.logged(f, p, moving=900); says("机身防抖在动"); r.logged(f, p, True, moving=900); says("机身防抖在动")
        Rig(0, 8.6, seed=9, swing=35.).logged(f, p); says("对不上")
        r.logged(f, made(p, readout_us=24000)); says("--lead"); r.logged(f, made(p, readout_us=24000), True); says("--lead")
        for old, new, why in (("FRAME0  ", "ESTIMATE", "没有测到第一帧"), ("\n4000,", "\n4002,", "缺口"), ("t,gx,gy,gz", "x", "不是陀螺仪记录")):
            r.logged(f, p, True); g = f.with_suffix(".GCSV"); g.write_text(g.read_text().replace(old, new)); says(why)
        r.logged(f, p, True); g = f.with_suffix(".GCSV"); g.write_text(g.read_text()[:-3]); says("不完整"); r.logged(f, p, True); g.write_text("".join(g.read_text().splitlines(True)[:2000])); says("只覆盖视频的前")
        r.logged(f, p, True); g = f.with_suffix(".IBS"); g.write_bytes(g.read_bytes()[:-5]); says(".IBS 不完整"); self.film("A.MOV", p, pics[:90]); r.logged(f, p); says("太短")
        def sky(part): return [np.vstack([np.full((round(128 * part), 192), 200, np.uint8), x[round(128 * part):]]) for x in pics]
        self.film("A.MOV", p, sky(.45)); r.logged(f, p); out = says("第 1、2、3 条（"); lead, ro = map(float, re.search(r"提前量 ([\d.]+) ±.*读出 ([\d.]+) ±", out).groups())
        self.assertLess(abs(lead - 17.5), .3, out); self.assertLess(abs(ro - 24.8), .8, out); self.film("A.MOV", p, sky(.6)); r.logged(f, p); says("第 1、2、3、4 条没有足够的细节")
        self.film("A.MOV", p, [pics[0]] * 258); r.logged(f, p); says("对不上"); s = Rig(0, 8.6, steady=True); s.logged(f, p); says("几乎没有来回摇动")
        self.film("A.MOV", made(p, frame=[160, 100]), [np.zeros((100, 160), np.uint8)] * 9); says("没有这种录像模式"); f.write_bytes(b"no film"); says("读不出视频信息"); self.assertEqual(self.j.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
