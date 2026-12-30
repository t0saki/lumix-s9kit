# Copyright (c) 2026 lumix-s9kit contributors
# Copyright (c) 2026 wlxz-v and contributors (reference(), from lumix-s9-mod/experimental_gyro_untested/gyro_logger.py)
# SPDX-License-Identifier: MIT
"""Runs the logger (build/video.S) on an emulated CPU: the three hooks as the camera calls them, on a simulated clock, and the
writer job. Stock functions are played by Python the way they behave in the 2.1 image; test_stock_code uses the originals."""
import json, math, os, re, struct, sys, unittest
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(ROOT), str(ROOT / "build")]
import video_blob as vb
try: import unicorn; from unicorn import arm64_const as A
except ImportError: unicorn = None
AUTHOR = Path(os.environ.get("GYRO_REF", ROOT.parent / "refs" / "wlxz-v_lumix-s9-mod"))

BLOB, TEXT, CTL, RING, END = vb.BASE, 0x11E5B9000, 0x11E5C0000, 0x11E5C1000, 0x11E676000
SCHED, LIVE, FRAME = 0x11CAABE30, 0x11C43D3F0, 0x11EE2AEF0
STOCK = dict(POST_JOB=0x11CBE9810, WRITE_FILE=0x11CB245C0, READ_FILE=0x11CB246A0, OPEN=0x11CB23F70, SEEK=0x11CB23CB0, WRITE=0x11CB23C50,
             CLOSE=0x11CB23F30, SPRINTF=0x11C337314, QUALITY=0x11C96D630)
NAMES = {a: n for n, a in STOCK.items()}; K60 = 0x11C972D90, 0x11CB9A800          # asked by video60.S: Live Cropping, recording; both say 0 here
REC, PICTURES, NUMBER, DRIVE, BIS_PTR, BIS = 0x116AEA800, 0x116832950, 0x10F825A62, 0x10FA4C333, 0x116347640, 0x1E009300
GYRO, SETTINGS, STACK, RET, JUNK = 0x11C339104, 0x116528000, 0x500000, 0x600000, 0x11C800000
STATUS, FAIL = "A:\\S9KVID.TXT", 0x8000000F
HZ, SAMPLE = 24_000_000, 48_000
PROFILES = vb.video_profiles.load()
MODES = {int(p["quality"], 16): (HZ * p["fps"][1] // p["fps"][0], *p["fps"], p["readout_us"], 24 * p["lead_us"], *p["frame"], f"{p['readout_us'] / 1000:g}") for p in PROFILES}
REASON = {1: "no profile for this recording mode", 2: "no JSONL for this mode: video_profiles.json", 3: "start of the clip not seen, or clip too short", 4: "frame rate does not fit the recording mode",
          5: "no valid stabiliser data", 6: "samples are missing or the sample clock is off", 7: "no MOV with this number: check Folder / File Settings",
          8: "card error, or no SDXC card: only exFAT takes .JSONL names", 9: "file number changed during the clip: split file or a photo", 10: "E-Stabilization, Boost, a video zoom or Live Cropping was on",
          11: "card full, or writing failed", 12: "another card, S9KVID.TXT was changed, or switched off before it was written"}
WHY = {0: "", 1: " (3K 60p is OFF)", 2: " (a photo was in process: wait for the card light, turn the dial to M and back)", 3: " (Live Cropping is ON)",
       4: " (a camera value is unexpected: nothing was changed, 3K 60p was set to OFF)", 5: " (a value was lost, stock again: turn the dial to M and back)",
       6: " (chosen before: turn the dial to M and back once)", 7: " (not on video with MOV 4K 60p 420/10-L)", 8: " (this program was changed in memory: take out card and battery)", 9: " (not checked yet)"}
def k60(on=0, applied=0, why=7, reselect=0, recset=0, freed=0):
    return f" k60={on} applied={applied} why={why % 9}{WHY[why]} reselect={reselect}{' (choose the quality again before recording)' * reselect} recset={recset}" + f" freed={freed} (left over from switching off)" * bool(freed)
START, CHECK = f"S9KVID 1 stage=2 gyro=1{k60()} mem=ok\n", f"S9KVID 1 stage=2 check{k60()}"
X = [getattr(A, f"UC_ARM64_REG_X{i}") for i in range(31)] if unicorn else []
Q = [getattr(A, f"UC_ARM64_REG_V{i}") for i in range(32)] if unicorn else []
blob = lru_cache(None)(vb.blob)


def cname(file, ext="JSONL", folder=103): return "a:\\DCIM\\%03d_PANA\\P%03d%04d.%s" % (folder, folder, file, ext)


@lru_cache(None)
def kinds(fmt): k = re.findall(rb"%0?\d*([duXs])", fmt); assert len(k) == fmt.count(b"%") <= 6, fmt; return k
def c_printf(fmt, args, text):
    k = kinds(fmt); return fmt.replace(b"%u", b"%d") % tuple(text(v) if t == b"s" else (v & 0xFFFFFFFF) - ((t == b"d" and v >> 31 & 1) << 32) for t, v in zip(k, args))


def reference(mode, gyro, ibis, first_ticks):
    """The author's PC version of the JSONL: packed 500 Hz gyro and packed 250 Hz IBIS records, first frame signal after sample 0."""
    _, num, den, ro, lead, w, h, _ = MODES[mode]; lag, step, late = (first_ticks - lead) // 24, 4000, 11000; rate = json.dumps(num / den)
    pre = '{"magicString":"GyroflowProtobuf","protocolVersion":1,"frame":{'
    head = ('{"magicString":"GyroflowProtobuf","protocolVersion":1,"header":{"camera":{"cameraBrand":"Panasonic","cameraModel":"DC-S9",'
            '"pixelPitchXNm":5980,"pixelPitchYNm":5980,"sensorPixelWidth":5952,"sensorPixelHeight":3968,"imuOrientation":"xyZ"},'
            f'"clip":{{"frameWidth":{w},"frameHeight":{h},"recordFrameRate":{rate},"sensorFrameRate":{rate},"fileFrameRate":{rate},'
            f'"imuSampleRate":500,"pixelAspectRatio":1.0,"frameReadoutTimeUs":{ro},"frameReadoutDirection":"TopToBottom"}}}},"frame":{{')
    start = lambda i: (i * den * 1_000_000 + num // 2) // num - ro // 2
    trunc = lambda a, b: int(math.copysign(abs(a) // b, a)); out, i = [], 0
    while (start(i + 1) + lag) // 2000 + 1 < len(gyro) and (start(i + 1) + lag + late) // step + 2 < len(ibis):
        a, b = start(i), start(i + 1); imu, k, pos = [], (a + lag + 1999) // 2000, []
        while k * 2000 - lag < b:
            imu.append('{"sampleTimestampUs":%d,"gyroscopeX":%de-6,"gyroscopeY":%de-6,"gyroscopeZ":%de-6}' % (k * 2000 - lag, *(v << 12 for v in gyro[k]))); k += 1
        for m in range(8):
            t = a + ((b - a) * m >> 3); r, f = divmod(t + lag + late, step)
            v = [(p << 7) + trunc(((n - p) * f) << 7, step) for p, n in zip(ibis[r], ibis[r + 1])]
            pos.append('{"sampleTimestampUs":%d,"shiftXNm":%d,"shiftYNm":%d,"rollAngleDegrees":%de-6}' % (t, v[0], -v[1], v[2]))
        out.append((pre if i else head) + f'"startTimestampUs":{a},"endTimestampUs":{a + ro},"frameNumber":{i + 1},"cropX":0,"cropY":0,"cropWidth":5952,"cropHeight":3968,"imu":['
                   + ",".join(imu) + '],"ibis":[' + ",".join(pos) + "]}}\n"); i += 1
    return "".join(out).encode()


class Cut(Exception): "the camera is switched off here"


class Camera:
    """A camera with the logger loaded. t: 24 MHz clock."""
    def __init__(self, kind="normal", profiles=None, real=(), **small):
        self.code, self.sym = (vb.blob if profiles else blob)(kind, profiles, **small); u = self.u = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM); self.kind = kind
        u.reg_write(A.UC_ARM64_REG_CPACR_EL1, 3 << 20); u.mem_map(BLOB, END - BLOB); u.mem_write(BLOB, b"\xff" * (END - BLOB))
        for p in {a & ~0xFFF for a in (SCHED, LIVE, FRAME, *STOCK.values(), REC, PICTURES, NUMBER, DRIVE, BIS_PTR, BIS, GYRO, SETTINGS, 0x11644B8AE, *K60)}: u.mem_map(p, 0x1000)
        for a in K60: u.mem_write(a, struct.pack("<2I", 0x52800000, 0xD65F03C0))
        u.mem_map(STACK, 0x10000); u.mem_map(RET, 0x1000); u.mem_map(JUNK, 0x1000)
        u.mem_write(JUNK, struct.pack("<42I", *(0xD2BBD5A0 | i for i in range(1, 18)), *(0x6F07E7E0 | i for i in (*range(8), *range(16, 32))), 0xD65F03C0))     # changes every register a function may change
        u.mem_write(BLOB, self.code); u.mem_write(CTL, bytes(0xFF0))
        o = self.sym["k60_list"] - BLOB; self.k60 = list(struct.iter_unpack("<3Q", self.code[o:self.sym["k60_list_end"] - BLOB])); have = [x for x, _, _ in u.mem_regions()]
        for p in {a & ~0xFFF for a, _, _ in self.k60} - set(have): u.mem_map(p, 0x1000)
        if "ctl_init" in self.sym: raise AssertionError("not handled here")
        for n, a in STOCK.items():
            if n not in real: u.mem_write(a, struct.pack("<I", 0x14000000 | (JUNK - a) >> 2 & 0x3FFFFFF) if n != "QUALITY" else b"\xc0\x03\x5f\xd6"); u.hook_add(unicorn.UC_HOOK_CODE, self.stock, begin=a, end=a)
        u.hook_add(unicorn.UC_HOOK_INSN, self.clock, None, 1, 0, A.UC_ARM64_INS_MRS)
        self.t, self.k, self.files, self.calls, self.posts, self.jobs, self.pending = 10 * HZ, 0, {}, [], 0, 0, False
        self.on_io = lambda kind, path, n: None; self.handle, self.exc, self.quality_id, self.cut, self.limit, self.fast = None, None, 0x138, False, 0, False
        u.mem_write(DRIVE, b"a"); u.mem_write(BIS_PTR, struct.pack("<Q", BIS)); u.mem_write(SETTINGS + 0xED1, b"\1"); u.mem_write(GYRO, b"\1\0\1")
        self.number(7703, mov=False); self.set_rec(False)
        if kind != "check": self.live()

    def clock(self, uc, reg, cp, _): uc.reg_write(reg, self.t); return True
    def word(self, off): return struct.unpack("<I", self.u.mem_read(CTL + off, 4))[0]
    def put(self, off, v):
        self.u.mem_write(CTL + off, struct.pack("<I", v))
        if off == 0x44:                               # the 60p tables with it, and the dial on video
            self.u.mem_write(0x11644B8AE, bytes([v])); [self.u.mem_write(a, struct.pack("<Q", n if v else o)) for a, o, n in self.k60]
    def cstr(self, a): return bytes(self.u.mem_read(a, 600)).split(b"\0")[0]
    def set_rec(self, on): self.rec = on; self.u.mem_write(REC, bytes([on]))
    def pictures(self, on): self.u.mem_write(PICTURES + 0xF8, bytes([on]))
    def setting(self, off, v): self.u.mem_write(SETTINGS + off, bytes([v]))
    def number(self, file, folder=103, mov=True):
        self.u.mem_write(NUMBER, struct.pack("<HH", folder, file))
        if mov: self.files[cname(file, "MOV", folder)] = b"\0\0\0\x14ftypqt  " + bytes(500)

    def stock(self, u, a, *_):
        try: self._stock(u, NAMES[a])
        except Cut: self.cut = True; u.emu_stop()
        except Exception as e: self.exc = e; u.emu_stop()

    def _stock(self, u, n):
        x = [u.reg_read(r) for r in X[:8]]; assert u.reg_read(A.UC_ARM64_REG_SP) % 16 == 0
        if n == "QUALITY":                            # the original touches nothing but x0-x2
            assert x[0] == 0; u.reg_write(X[0], self.quality_id); u.reg_write(X[1], 0xBAD); u.reg_write(X[2], 0xBAD); return
        if n == "SPRINTF": s = c_printf(self.cstr(x[1]), x[2:], self.cstr); u.mem_write(x[0], s + b"\0"); r = len(s)
        elif n == "POST_JOB":
            assert (x[0], x[1], x[2]) == (self.sym["writer"], 0, 0) and u.mem_read(x[3], 4) == bytes(4)
            r = self.post_result if hasattr(self, "post_result") else 0
            if not r: self.posts += 1; self.pending = True
        else: r = self.io(n, x)
        u.reg_write(X[0], r & 0xFFFFFFFFFFFFFFFF)

    def io(self, n, x):
        u = self.u; size = x[2] & 0xFFFFFFFF
        if n == "OPEN":                               # 3, 1: the file must exist, for writing. Fills 0x20 of the handle's 0x28 bytes
            path = self.cstr(x[1]).decode(); assert (x[2], x[3]) == (3, 1) and not self.handle; r = self.on_io("open", path, 0)
            if r is None: r = 0 if path in self.files else FAIL
            u.mem_write(x[0], b"\xA5" * 0x20)
            if r == 0: self.handle = [x[0], path, None]
            return r
        if n in ("SEEK", "WRITE", "CLOSE"): assert self.handle and self.handle[0] == x[0]
        if n == "SEEK":
            assert (x[1], x[2]) == (0, 2); r = self.on_io("seek", self.handle[1], 0); self.handle[2] = len(self.files[self.handle[1]]); return self.handle[2] if r is None else r
        if n == "CLOSE": self.on_io("close", self.handle[1], 0); self.handle = None; return 0
        path = self.handle[1] if n == "WRITE" else self.cstr(x[0]).decode()
        if n == "READ_FILE": r = self.on_io("read", path, size); d = self.files.get(path, b"")[:size]; u.mem_write(x[1], d); return r if r is not None else len(d) or FAIL
        d = bytes(u.mem_read(x[1], size)); assert size <= 0x7000; self.calls.append((n, path, size))
        if n == "WRITE_FILE":
            r = self.on_io("create", path, size)
            if r == FAIL: return r                    # not opened: an old file stays as it is
            self.files[path] = b""
        else: assert self.handle[2] == len(self.files[path]); r = self.on_io("write", path, size)
        if isinstance(r, tuple): self.files[path] += d[:r[1]]; self.cut = True; raise Cut       # switched off after r[1] bytes
        if r is None: r = size
        if r < 0x80000000: self.files[path] += d[:r]
        return r

    def run(self, start, end, sp_change=0, free=(), again=lambda: False):
        """The function that is hooked must find every register as its caller left it, but for x9-x17 and the displaced instruction."""
        u = self.u; sp = STACK + 0xF000; put, get = u.reg_write, u.reg_read
        for i in range(31): put(X[i], 0x1111111111 * (i + 1))
        for i in range(32): put(Q[i], i + 1 << 70 | i)
        put(A.UC_ARM64_REG_SP, sp); more = True
        while more:                                   # a change at any call is still there after the last one
            u.emu_start(start, end, count=self.limit)
            if self.exc: raise self.exc
            assert get(A.UC_ARM64_REG_PC) == end; more = again()
        assert get(A.UC_ARM64_REG_SP) == sp - sp_change
        for i in range(31): assert 9 <= i <= 17 or i in free or get(X[i]) == 0x1111111111 * (i + 1), f"x{i}"
        for i in range(32): assert "v" in free and not 8 <= i < 16 or get(Q[i]) == (i + 1 << 70 | i), f"v{i}"
        if sp_change: assert struct.unpack("<QQ", u.mem_read(sp - sp_change, 16)) == (0x1111111111 * 20, 0x1111111111 * 21)      # x19, x20

    def live(self, n=1, valid=True):
        """n samples; gives the packed gyro and IBIS values."""
        gy, ib, w = [], [], self.u.mem_write; pack = lambda v, s: max(-32768, min(32767, v >> s)) if valid else 0; w(BIS + 0x4FC, struct.pack("<I", 343003))
        def feed():
            k = self.k; raw = (4096 * ((k * 7) % 900 - 450), -4096 * ((k * 3) % 500), 1000 * k - 99); pos = (128 * ((k * 5) % 3000 - 1500), -128 * ((k * 11) % 2500) + 700, 256 * (k % 700) - 9000)
            if self.fast: s = 1 - (k >> 1) % 2 * 2; raw = (s * 200_000_000, -s * 200_000_000, s * 134_217_728); pos = (s * 5_000_000, -s * 5_000_000, s * 4_194_304)      # beyond 16 bits
            w(BIS + 0x428, struct.pack("<iii", *raw)); w(BIS + 0x2FC, struct.pack("<iii", *pos)); gy.append(tuple(pack(v, 12) for v in raw)); ib.append(tuple(pack(v, 7) for v in pos))
        def next_one():
            self.k += 1; self.t += SAMPLE
            if len(gy) == n: return False
            feed(); return True
        if not valid: w(BIS_PTR, bytes(8))
        feed(); self.run(self.sym["hook_live"], LIVE + 4, free=(1,), again=next_one); assert self.u.reg_read(X[1]) == LIVE & ~0xFFF
        if not valid: w(BIS_PTR, struct.pack("<Q", BIS))
        return gy, ib

    def choose(self, quality, video=1):
        """A settings copy, as after the dial or Rec Quality was changed."""
        u = self.u; COPY = 0x11C951820
        if not any(a <= COPY <= b for a, b, _ in u.mem_regions()): u.mem_map(COPY & ~0xFFF, 0x1000); u.mem_write(COPY, b"\xc0\x03\x5f\xd6")
        self.quality_id = quality; u.mem_write(0x11644B8AE, bytes([video])); u.reg_write(A.UC_ARM64_REG_SP, STACK + 0xF000); u.reg_write(X[30], RET); u.emu_start(self.sym["hook_copy1"], RET)
        if self.exc: raise self.exc
    def frame(self): self.run(self.sym["hook_frame"], FRAME + 4, 0x40)

    def record(self, n, first=11_412_000, period=None, during=None, stop=True):
        """n samples with frame signals; during: {sample: function}. first: ticks from sample 0 to the first real signal."""
        self.set_rec(True); t0 = self.t; period = period or MODES.get(self.quality_id, (800800,))[0]; signals = [t0 + 100, t0 + 900_000] if first else []; gy, ib = [], []; f = t0 + (first or 0)
        during = during or {}; k = 0
        while k < n:
            if k in during: during[k]()
            due = signals[0] if signals else f if first else math.inf; m = 1
            while k + m < n and k + m not in during and self.t + m * SAMPLE < due: m += 1
            g, i = self.live(m); gy += g; ib += i; k += m; now = self.t
            while signals and signals[0] < now: self.t = signals.pop(0); self.frame()
            while first and f < now: self.t = f; self.frame(); f += period
            self.t = now
        if stop: self.set_rec(False); self.live()
        return gy, ib[::2]

    def tick(self, n=1, job=True):
        """n passes of the once-a-second hook; a posted job runs at once. Gives the number of jobs that ran."""
        ran = 0
        for _ in range(n):
            self.pending = False; self.run(self.sym["hook_sched"], SCHED + 4, 0x50, free=("v",))
            if self.pending and job: self.writer(); ran += 1
            self.t += HZ
            if self.cut: break
        return ran

    def writer(self, stop_at=None, then=None, every=False):
        """stop_at: (address, times): switched off there. then: called there (every time) while the job stands still, then it goes on.
        True if the job came to its end."""
        u = self.u; sp = STACK + 0x8000; self.cut = False; self.jobs += 1
        for i in range(31): u.reg_write(X[i], 0x5000 + i)
        for i in range(8, 16): u.reg_write(Q[i], 77 + i)
        u.reg_write(X[30], RET); u.reg_write(A.UC_ARM64_REG_SP, sp); h = None
        if stop_at:
            left = [stop_at[1]]; again = [False]
            def f(*_):
                if again[0]: again[0] = False; return     # going on after then()
                left[0] -= 1
                if left[0] == 0: self.cut = True; u.emu_stop()
            h = u.hook_add(unicorn.UC_HOOK_CODE, f, begin=stop_at[0], end=stop_at[0]); u.ctl_flush_tb()
        pc = self.sym["writer"]
        while True:
            u.emu_start(pc, RET)
            if self.exc or not (self.cut and then): break
            pc = u.reg_read(A.UC_ARM64_REG_PC); ctx = u.context_save(); hd, self.handle = self.handle, None; self.cut = False
            then(); u.context_restore(ctx); self.handle, self.cut, again[0], left[0] = hd, False, True, int(every)
        if h: u.hook_del(h)
        if self.exc: raise self.exc
        if self.cut: self.handle = None; return False
        assert (u.reg_read(A.UC_ARM64_REG_PC), u.reg_read(A.UC_ARM64_REG_SP), u.reg_read(X[0])) == (RET, sp, 0) and not self.handle
        for i in range(19, 30): assert u.reg_read(X[i]) == 0x5000 + i, f"x{i}"
        for i in range(8, 16): assert u.reg_read(Q[i]) == 77 + i, f"v{i}"
        return True

    def off(self, seconds=20): self.t += int(seconds * HZ)       # memory survived a short power loss, a running job did not
    def save(self): return self.u.context_save(), bytes(self.u.mem_read(CTL, 0x1000)), bytes(self.u.mem_read(TEXT, 0x7000)), dict(self.files), self.t, self.k, self.rec, bytes(self.u.mem_read(NUMBER, 4))
    def load(self, s):
        self.u.context_restore(s[0]); self.u.mem_write(CTL, s[1]); self.u.mem_write(TEXT, s[2]); self.files = dict(s[3]); self.t, self.k = s[4:6]; self.set_rec(s[6]); self.u.mem_write(NUMBER, s[7]); self.pictures(0)
        self.on_io = lambda *a: None; self.handle = None; self.calls = []; self.cut = False

    @property
    def status(self): return self.files.get(STATUS, b"").decode()
    def field(self, n): return re.search(rf"\b{n}=(\S+)", self.status).group(1)
    def outputs(self): return {p for p in self.files if not p.endswith((".MOV", ".TXT"))}


@unittest.skipUnless(unicorn, "needs unicorn")
class Logger(unittest.TestCase):
    def clip(self, c, n=400, file=7704, passes=6, **kw):
        g = c.record(n, **kw); c.number(file); c.live(); c.tick(passes); return g

    def good(self, c, mode, g, file=7704, first=11_412_000):
        want = reference(mode, *g, first); self.assertEqual(c.files.get(cname(file)), want); self.assertGreater(want.count(b"\n"), 3)

    # ---- the file
    def test_jsonl_of_every_mode(self):
        for mode, (ticks, num, den, *_ ) in MODES.items():
            for first in (11_412_000, 12_607_321, 28_800_005):
                with self.subTest(mode=hex(mode), first=first):
                    c = Camera(); c.quality_id = mode; c.put(0x44, 1); g = self.clip(c, 1000, first=first); self.good(c, mode, g, first=first)
                    self.assertEqual(c.outputs(), {cname(7704)}); self.assertEqual((c.field("result"), c.field("clip"), c.field("written")), ("0", "P1037704", "1"))
                    lines = [json.loads(x) for x in c.files[cname(7704)].splitlines()]; self.assertEqual(int(c.field("frames")), len(lines)); self.assertAlmostEqual(lines[0]["header"]["clip"]["recordFrameRate"], num / den)
                    self.assertEqual("timing=estimated" in c.status, next(p["status"] for p in PROFILES if int(p["quality"], 16) == mode) == "estimated", c.status)

    def test_60p_as_it_was_when_the_clip_began(self):
        """The mode is left, or chosen, before the clip is written: what counts is what was in place during the clip."""
        for then, later, code in ((1, 0, 0), (0, 1, 1)):
            c = Camera(); c.quality_id = 0x0B5; c.put(0x44, then); g = c.record(700); c.number(7704); c.live(); c.put(0x44, later); c.quality_id = 0x138; c.tick(6); self.assertEqual(c.field("result"), str(code), c.status)
            self.good(c, 0x0B5, g) if then else self.assertEqual(c.outputs(), set())

    def test_author_reference(self):
        """reference() above is the author's function: compare the two."""
        if not (AUTHOR / "experimental_gyro_untested").is_dir(): self.skipTest("the author's repository is not here: GYRO_REF")
        sys.path.insert(0, str(AUTHOR)); from experimental_gyro_untested import gyro_logger as g
        gy = [((k * 77) % 60000 - 30000, -k, 3 * k % 999) for k in range(900)]; ib = [(k % 500 - 250, k * 7 % 9000 - 4000, -k) for k in range(450)]
        for mode, (_, num, den, ro, lead, w, h, _) in MODES.items():
            fps = next(k for k, v in g.FRAME_RATES.items() if v == (num, den))
            for first in (11_412_000, 12_607_321):
                self.assertEqual(reference(mode, gy, ib, first), g.expected_jsonl(gy, ib, 2, fps=fps, frame=(w, h), crop=(5952, 3968), readout_ms=ro / 1000, lag_ms=(first - lead) / 24000))
        lay = g.layout(250); u = lambda c, n: int(re.search(rf"^\S*{n} = (\w+)", c, re.M).group(1), 16)
        self.assertEqual((lay["capacity"], lay["ibis_capacity"], lay["decim"]), (74131, 37066, 2)); self.assertLessEqual(lay["end"], END)

    def test_memory_goes_round(self):
        c = Camera(CAP=1500)
        for k in range(5): g = self.clip(c, 1100 + 37 * k, 7704 + k); self.good(c, 0x138, g, 7704 + k)

    def test_memory_full(self):
        """The clip is cut where the memory ends, and stays cut although an older clip makes room."""
        c = Camera(CAP=2000); a = c.record(900); c.number(7704); c.live(); s = []
        b = c.record(1300, during={1200: lambda: s.append(c.word(0x14)) or c.put(0x14, 900)}); c.put(0x14, s[0]); c.number(7705); c.live(); c.tick(8)
        self.good(c, 0x138, a); self.good(c, 0x138, (b[0][:1100], b[1][:550]), 7705)
        self.assertRegex(c.status, r"result=0 frames=\d+ .* cut=1 \(memory was full: only the first part of the clip is in the file\) waiting=0"); self.clip(c, 400, 7706); self.assertNotIn("cut=", c.status)
        c = Camera(CAP=1200); c.record(900); c.number(7704); c.live(); c.record(200); c.number(7705); c.live(); c.tick(6)
        self.assertEqual((c.field("missed"), c.field("waiting"), c.field("written")), ("1", "0", "1"))

    def test_queue_of_eight(self):
        c = Camera(); g = []
        for k in range(9): g.append(c.record(330)); c.number(7704 + k); c.live()
        self.assertEqual((c.word(0x4C) - c.word(0x50), c.tick(40)), (8, 9))
        for k in range(8): self.good(c, 0x138, g[k], 7704 + k)
        self.assertNotIn(cname(7712), c.files); self.assertEqual((c.field("missed"), c.field("written"), c.field("waiting")), ("1", "8", "0"))
        self.good(c, 0x138, self.clip(c, 330, 7713), 7713)

    def test_quick_restart(self):
        """The camera closes the first clip only while the next one is being recorded."""
        c = Camera(); a = c.record(400); b = c.record(500, during={60: lambda: c.number(7704)}); c.number(7705); c.live(); c.tick(8); self.good(c, 0x138, a); self.good(c, 0x138, b, 7705)

    def test_number_that_never_comes_is_guessed(self):
        c = Camera(); g = c.record(400); self.assertEqual(c.tick(9), 1); c.files[cname(7704, "MOV")] = bytes(99); c.tick(3); self.good(c, 0x138, g); self.assertIn(" guessed=1 (file number) waiting=0", c.status)
        c = Camera(); a = c.record(400); b = c.record(500); c.number(7704); c.live(); c.files[cname(7705, "MOV")] = bytes(99); c.tick(20); self.good(c, 0x138, a); self.good(c, 0x138, b, 7705); self.assertIn("guessed=1", c.status)      # the number before the second one is 7704

    def test_values_of_the_profile_file(self):
        """Measured values put into video_profiles.json: the camera writes them, and fix_jsonl.py makes the same file of a clip recorded with the estimate."""
        import test_timing as tt; new = {"lead_us": 14300, "readout_us": 12730, "ibis_shift_us": 9000, "crop": [0, 40, 5952, 3888]}; old = next(p for p in PROFILES if p["quality"] == "0x0B5"); files = []
        for p in (old, {**old, **new, "status": "measured"}):
            c = Camera(profiles=[p]); c.quality_id = 0x0B5; c.put(0x44, 1); g = self.clip(c, 1000); b = c.files[cname(7704)]; files.append(b)
            self.assertEqual(b, tt.jsonl(*g, p, (11_412_000 - 24 * p["lead_us"]) // 24)); self.assertEqual("timing=estimated" in c.status, p is old)
        fixed, note = tt.fix_jsonl.Clip(files[0], [old]).write(old, new); a, b = fixed.splitlines(), files[1].splitlines(); self.assertTrue(note["exact"]); self.assertGreater(min(len(a), len(b)), 90); n = min(len(a), len(b)) - 1; self.assertEqual(a[1:n], b[1:n])

    # ---- no file
    def refused(self, code, act, n=400, mode=0x138, profiles=None, **kw):
        c = Camera(profiles=profiles); c.quality_id = mode; g = act(c, n, **kw); c.number(7704); c.live(); c.tick(12); c.before = c.status
        with self.subTest(code=code): self.assertEqual((c.field("result"), c.outputs(), c.field("refused"), c.field("written"), c.field("waiting")), (str(code), set(), "1", "0", "0"), c.status); self.assertIn(f" result={code} ({REASON[code]}) frames=0 ", c.status)
        c.quality_id = 0x138; self.good(c, 0x138, self.clip(c, 400, 7705), 7705); self.assertEqual((c.field("result"), c.field("maxgap"), c.field("drift")), ("0", "2.0", "0")); return c      # the next clip is not affected

    def test_refusals(self):
        rec = lambda c, n, **kw: c.record(n, **kw)
        for q in (0x0B9, 0x0FD, 0, 0xFFFF, 0x0B5): self.refused(1, rec, mode=q)
        off = [{**p, "jsonl": False} if p["status"] == "estimated" else p for p in PROFILES]
        for q in (0x139, 0x13B): self.refused(2, rec, mode=q, profiles=off)
        def applied(c, n): c.put(0x44, 1); return c.record(n)
        self.refused(2, applied, mode=0x0B5, profiles=off)
        self.refused(3, rec, first=None); self.refused(3, rec, first=36_100_000, n=900); self.refused(3, rec, n=90); self.refused(3, rec, n=250)
        def late(c, n): c.put(0x68, 0); return c.record(n)
        self.refused(3, late)
        for p in (400400, 1001000, 960000, 800800 * 1006 // 1000, 800800 * 994 // 1000): self.refused(4, rec, period=p, n=700)
        def bad(c, n): return c.record(n, during={200: lambda: c.live(1, valid=False)})
        self.refused(5, bad)
        def gap(c, n): return c.record(n, during={200: lambda: setattr(c, "t", c.t + 3 * SAMPLE + 48 * 500)})
        self.refused(6, gap)
        def twice(c, n): return c.record(n, during={k: lambda: setattr(c, "t", c.t - SAMPLE + 40) for k in range(200, 204)})
        self.refused(6, twice)

    def test_limits_that_are_allowed(self):
        for kw in (dict(period=800800 * 1004 // 1000, n=700), dict(period=800800 * 996 // 1000, n=700)):
            c = Camera(); g = c.record(**kw); c.number(7704); c.live(); c.tick(5); self.good(c, 0x138, g)
        c = Camera(); g = c.record(700, during={300: lambda: setattr(c, "t", c.t + SAMPLE)}); c.number(7704); c.live(); c.tick(5); self.good(c, 0x138, g); self.assertEqual(c.field("maxgap"), "4.0")

    def test_samples_out_of_step(self):
        """A long clip: what is off by a small part of its length is still too much."""
        def lost(k): return lambda c, n: c.record(n, during={2500: lambda: setattr(c, "t", c.t + k * SAMPLE)})
        self.refused(6, lost(4), n=7500)
        c = Camera(); self.good(c, 0x138, self.clip(c, 7500, during={2500: lambda: setattr(c, "t", c.t + 3 * SAMPLE)})); self.assertEqual((c.field("maxgap"), c.field("drift")), ("8.0", "6000"))
        def slow(c, n): return c.record(n, during={k: lambda: setattr(c, "t", c.t + 4500) for k in range(100, n, 100)})      # 0.094 %, no gap
        self.assertIn("maxgap=2.1", self.refused(6, slow, n=7500).before); c = Camera(); self.good(c, 0x138, self.clip(c, 4000, during={k: lambda: setattr(c, "t", c.t + 4500) for k in range(100, 4000, 100)})); self.assertEqual(c.field("drift"), "7312")
        def burst(c, n): return c.record(n, during={200: lambda: setattr(c, "t", c.t + 20 * SAMPLE), **{k: lambda: setattr(c, "t", c.t - SAMPLE + 2000) for k in range(201, 221)}})      # 40 ms late, then all at once
        self.refused(6, burst, n=600)

    def test_first_frame_signal(self):
        P = 800800
        for first, right in ((4_790_000, 4_790_000 + P), (4_810_000, 4_810_000), (35_990_000, 35_990_000)):      # 0.2 to 1.5 s
            c = Camera(); g = self.clip(c, 1200, first=first); self.good(c, 0x138, g, first=right)
        c = self.refused(4, lambda c, n: c.record(n, during={211: c.frame}), n=4000)       # an early one, 1.6 frames before the first: 0.3 % of this clip
        c = Camera(); g = self.clip(c, 4000, period=P + 1500); self.good(c, 0x138, g)      # 0.4 of a frame at the end

    def test_values_out_of_range(self):
        c = Camera(); g = self.clip(c, 500, during={200: lambda: setattr(c, "fast", True), 300: lambda: setattr(c, "fast", False)}); self.good(c, 0x138, g)
        self.assertEqual({v[i] for v in g[0] for i in range(3)} & {32767, -32768}, {32767, -32768}); self.assertIn(" clamped=375 (faster than 134 deg/s, or stabiliser out of range) waiting", c.status)
        self.clip(c, 400, 7705); self.assertNotIn("clamped", c.status)

    def test_settings_that_move_the_picture(self):
        for off, on, ok in ((0xED1, 0, 1), (0xED1, 2, 1), (0xBA6, 1, 0), (0xFA3, 1, 0), (0xF97, 1, 0), (0xA3A, 1, 0)):
            def act(c, n):                            # on only for one sample in the middle
                return c.record(n, during={200: lambda: c.setting(off, on), 201: lambda: c.setting(off, ok)})
            self.refused(10, act)
        c = Camera(); c.setting(0xBA6, 0xFE); self.good(c, 0x138, self.clip(c))       # only bit 0 counts

    def test_split_clip(self):
        c = self.refused(9, lambda c, n: c.record(n, during={150: lambda: c.number(7703 - 1)}))       # refused() goes on with a normal clip
        c = Camera(); c.record(900, during={300: lambda: c.number(7704), 600: lambda: c.number(7705)}); c.tick(1); self.assertEqual(c.field("waiting"), "1"); b = c.record(400, during={50: lambda: c.number(7706)})
        c.number(7707); c.live(); c.tick(12); self.assertEqual(c.outputs(), {cname(7707)}); self.good(c, 0x138, b, 7707); self.assertEqual((c.field("written"), c.field("refused")), ("1", "1"))
        c = Camera(CAP=1200); c.record(1500, during={1300: lambda: c.number(7704)}); c.number(7705); c.live(); c.tick(5); self.assertEqual((c.field("result"), c.outputs()), ("9", set()))   # after the memory was full

    def test_no_movie_with_that_number(self):
        c = Camera(); c.record(400); c.number(7704, mov=False); c.live(); self.assertEqual(c.tick(20), 4); self.assertEqual((c.field("result"), c.outputs()), ("7", set())); self.assertIn("Folder / File Settings", c.status)
        self.good(c, 0x138, self.clip(c, 400, 7705), 7705)
        c = Camera(); g = c.record(400); c.number(7704); c.live(); busy = iter([FAIL, FAIL]); c.on_io = lambda k, p, n: next(busy, None) if k == "read" else None; c.tick(12); self.good(c, 0x138, g)      # only late
        c = Camera()
        for f in (7704, 7705): busy = iter([FAIL, FAIL]); c.on_io = lambda k, p, n: next(busy, None) if p.endswith("MOV") else None; self.good(c, 0x138, self.clip(c, 400, f, 12), f)      # the tries start again with every clip

    def test_photo_right_after_a_clip(self):
        c = Camera(); c.record(400); c.number(7704, mov=False); c.live(500); c.number(7705); c.live(); c.tick(8); self.assertEqual((c.field("clip"), c.field("result"), c.outputs()), ("P1037704", "7", set()))
        self.good(c, 0x138, self.clip(c, 400, 7706), 7706)

    def test_card_error(self):
        for kind, r, code in (("create", FAIL, 8), ("write", 100, 11), ("open", FAIL, 8), ("seek", 0x80000001, 8), ("write", 0x8000000C, 11), ("create", 0x8000000C, 11), ("create", 5000, 11)):
            c = Camera(); c.record(1500); c.number(7704); c.live(); c.on_io = lambda k, p, n: r if k == kind and p != STATUS else None; tries = [0]; c.tick(45)
            self.assertEqual((c.field("result"), c.field("waiting"), c.files.get(cname(7704), b"")), (str(code), "0", b""), kind); self.assertIn(REASON[code], c.status); self.assertEqual(sum(n == "WRITE_FILE" and p != STATUS and s > 0 for n, p, s in c.calls), 10)
            c.on_io = lambda *a: None; self.good(c, 0x138, self.clip(c, 400, 7705), 7705)

    def test_no_card_for_a_while(self):
        """Not a try: the clips wait until the card works again."""
        c = Camera(); g = []
        for k in range(3): g.append(c.record(400)); c.number(7704 + k); c.live()
        c.tick(1); n = [0]
        def io(*a): n[0] += 1; return FAIL
        c.on_io = io; c.tick(200); self.assertEqual((c.word(0x50), c.word(0x4C)), (0, 3)); self.assertLess(n[0], 60); c.on_io = lambda *a: None; c.tick(30)
        for k in range(3): self.good(c, 0x138, g[k], 7704 + k)
        self.assertEqual((c.field("written"), c.field("refused")), ("3", "0")); self.good(c, 0x138, self.clip(c, 400, 7707), 7707)
        c, s = self.ready()                           # in the middle of a file
        for off in (1, 2, 40): c.load(s); c.tick(2); c.on_io = io; c.tick(off); c.on_io = lambda *a: None; c.tick(40); self.assertEqual((c.files[cname(7704)], c.field("written")), (self.want, "1"))

    def test_another_card(self):
        own = {cname(7704): b"its own", cname(7704, "MOV"): b"another movie" * 9, cname(7705, "MOV"): b"another movie" * 9}
        for how in ("off", "out"):
            for status in (START.encode() + b"clip=P1030001 result=0", None, b"", 40):
                c = Camera(); c.record(400); c.number(7704); c.live(); c.record(400); c.number(7705); c.live(); c.tick(1); part = c.files[STATUS][:40]; c.files = {}
                if how == "off": c.off()
                else: c.on_io = lambda *a: FAIL; c.tick(4); c.on_io = lambda *a: None
                c.files = dict(own) | ({} if status is None else {STATUS: part if status == 40 else status}); c.tick(40)
                self.assertEqual((c.outputs(), c.files[cname(7704)], c.field("refused"), c.field("written")), ({cname(7704)}, b"its own", "2", "0"), (how, status)); self.assertIn(f"P1037705 result=12 ({REASON[12]}) frames=0", c.status)
                self.good(c, 0x138, self.clip(c, 400, 7706), 7706)
        for old in (None, b"S9KVID 1 stage=2 gyro=1 from yesterday\n"):                       # the same card, but switched off before there was a status file of this start: not provable, and the text says so
            c = Camera(); c.files |= {STATUS: old} if old else {}; c.record(600, during={300: lambda: c.tick(1)}); c.number(7704); c.live(); mov = dict(c.files); c.off(); c.live(); c.tick(12)
            self.assertIn("result=12 (another card, S9KVID.TXT was changed, or switched off before it was written)", c.status); self.assertEqual({p: d for p, d in c.files.items() if p != STATUS}, {p: d for p, d in mov.items() if p != STATUS})
        c = Camera(); g = c.record(400); c.number(7704); c.live(); c.tick(1); c.off(); c.tick(5); self.good(c, 0x138, g)       # the same card
        c.off(); c.files = {}; c.tick(1); self.assertIn("written=1", c.status); self.good(c, 0x138, self.clip(c, 400, 7705), 7705)      # nothing was waiting
        c = Camera(); a = c.record(400); c.number(7704); c.live(); b = c.record(400); c.number(7705); c.live()
        while not c.word(0x04): c.tick(1)
        self.good(c, 0x138, a); self.assertEqual(c.field("waiting"), "1"); c.on_io = lambda *a: FAIL; c.u.mem_write(GYRO + 1, b"\1"); c.tick(8); c.on_io = lambda *a: None; c.tick(30); self.good(c, 0x138, b, 7705); self.assertEqual((c.field("result"), c.field("k60")), ("0", "1"))      # the same card, taken out while the text was due to change

    def test_full_card(self):
        for free in (0, 100_000):
            c = Camera(); c.record(2000); c.number(7704); c.live(); c.tick(1)
            c.on_io = lambda k, p, n: min(n, max(0, free - sum(len(d) for q, d in c.files.items() if not q.endswith("MOV")))) if k in ("create", "write") and p != STATUS else None
            c.tick(45); self.assertEqual((c.field("result"), c.files[cname(7704)]), ("11", b"")); self.assertIn(REASON[11], c.status)

    def test_size_after_the_last_piece(self):
        """The stock CLOSE hides errors: the last piece may be missing."""
        c, s = self.ready(720)
        for times in (1, 99):
            c.load(s); n = [times, None]
            def io(k, p, size):
                if k == "write" and len(c.files[p]) + size == len(self.want): n[1] = len(c.files[p])
                if k == "close" and n[1] is not None and n[0]: c.files[p] = c.files[p][:n[1]]; n[0] -= 1; n[1] = None
            c.on_io = io; c.tick(120); self.assertEqual((c.files[cname(7704)], c.field("result")), (self.want, "0") if times == 1 else (b"", "11")); self.assertEqual(n[0], 0 if times == 1 else 89)

    def test_switched_off_and_other_slot(self):
        c = Camera(); c.u.mem_write(GYRO, b"\0"); self.clip(c); self.assertEqual((c.outputs(), c.word(0x4C)), (set(), 0)); self.assertIn("stage=2 gyro=0 k60=0", c.status)
        c.record(50, stop=False); c.u.mem_write(GYRO, b"\1"); c.record(400); self.assertEqual(c.word(0x4C), 0)       # switched on in the middle: not this one
        c.number(7705); c.live(); g = c.record(400); c.u.mem_write(GYRO, b"\0"); c.number(7706); c.live(); c.tick(5); self.good(c, 0x138, g, 7706)      # clips in memory are still written
        c = Camera(); c.u.mem_write(DRIVE, b"b"); self.clip(c); self.assertEqual((c.outputs(), c.field("missed")), (set(), "1"))

    # ---- in portions
    def ready(self, n=700):
        """A clip of about 12 pieces, 4 to a job, with its number and one quiet pass."""
        c = Camera(PIECES=4, PIECE=0x2000); c.quality_id = 0x0B5; c.put(0x44, 1); g = c.record(n); c.number(7704); c.live(); c.tick(1); c.calls = []; self.want = reference(0x0B5, *g, 11_412_000); return c, c.save()

    def test_portions(self):
        c, _ = self.ready(); n = c.tick(12); pieces = [s for f, p, s in c.calls if p == cname(7704)]; self.assertEqual(c.files[cname(7704)], self.want); self.assertGreater(len(pieces), 8)
        self.assertEqual(n, len(pieces) // 4 + 1); self.assertTrue(all(0x2000 <= s < 0x3000 for s in pieces[:-1])); self.assertEqual([f for f, p, s in c.calls if p == cname(7704)], ["WRITE_FILE"] + ["WRITE"] * (len(pieces) - 1))
        c = Camera(); g = c.record(9000); c.number(7704); c.live(); c.tick(1); c.calls = []; c.tick(1); self.assertEqual(sum(p == cname(7704) for _, p, _ in c.calls), 32); c.tick(1); self.good(c, 0x138, g)

    def test_interrupted_by_recordings_and_photos(self):
        c, s = self.ready(); names = ("read", "create", "open", "seek", "write", "close")
        for how in ("clip", "photo"):
            for at in range(0, 60, 1 if how == "photo" else 4):
                c.load(s); n = [0]
                def io(k, p, size):
                    if p == STATUS: return
                    n[0] += 1
                    if n[0] == at + 1: c.set_rec(True) if how == "clip" else c.pictures(1)
                c.on_io = io; c.tick(8)
                if n[0] <= at: break
                before = len(c.calls); c.tick(3); self.assertEqual((len(c.calls), c.status.count("written=1")), (before, 0))
                if how == "clip": c.live(100); c.set_rec(False); c.live(); c.number(7705); c.live()
                else: c.pictures(0)
                b = [p for _, p, _ in c.calls if p != STATUS]; c.tick(1); self.assertEqual([p for _, p, _ in c.calls if p != STATUS], b); c.tick(12)                     # two quiet passes first
                self.assertEqual(c.files[cname(7704)], self.want, (how, at)); self.assertEqual((c.word(0x04), c.word(0x7C)), (1, 0)); self.assertEqual(sum(f == "WRITE_FILE" and p == cname(7704) for f, p, _ in c.calls), 1)
            self.assertGreater(at, 20)

    def test_refused_because_of_a_recording_does_not_count(self):
        c, s = self.ready()
        for kind in ("create", "open", "write"):
            c.load(s)
            for _ in range(15):
                def io(k, p, n):
                    if k == kind and p != STATUS: c.set_rec(True); return FAIL
                c.on_io = io; c.tick(3); self.assertTrue(c.rec); c.set_rec(False)
            c.on_io = lambda *a: None; c.tick(12); self.assertEqual(c.files[cname(7704)], self.want); self.assertEqual(c.word(0x04), 1)

    def test_switched_off_inside_a_write(self):
        c, s = self.ready()
        for at in range(1, 14):
            for part in (0, 1, 5000, 0x7000):
                c.load(s); n = [0]
                def io(k, p, size):
                    if k in ("create", "write") and p != STATUS:
                        n[0] += 1
                        if n[0] == at: return "off", min(part, size)
                c.on_io = io; c.tick(6)
                if n[0] < at: break
                self.assertEqual(c.word(0), 1); c.on_io = lambda *a: None; c.cut = False; c.off(); self.assertEqual(c.tick(28), 0); c.tick(13)
                self.assertEqual(c.files[cname(7704)], self.want, (at, part)); self.assertEqual((c.word(0x04), c.word(0x50)), (1, 1))
        self.assertGreater(at, 8)

    def test_switched_off_at_any_instruction(self):
        """In the function that writes a piece, and while the finished clip is released."""
        c, s = self.ready(420); y = c.sym; points = [(a, 3) for a in range(y["put"], y["p_busy"], 8)] + [(a, 1) for a in range(y["w_finish"], y["w_status"], 4)]; hit = 0
        for p in points:
            c.load(s); c.pending = False; done = True
            for _ in range(8):
                c.tick(1, job=False)
                if c.pending: done = c.writer(p); c.pending = False
                if not done: break
            if done: continue
            hit += 1; c.cut = False; c.off(); c.tick(45); self.assertEqual((c.files[cname(7704)], c.word(0x50), c.word(0x4C)), (self.want, 1, 1), hex(p[0]))
            g = c.record(400); c.number(7705); c.live(); c.tick(6); self.good(c, 0x0B5, g, 7705) if not hit % 16 else None
        self.assertGreater(hit, 60)

    def test_foreign_or_missing_file(self):
        c, s = self.ready()
        for change in (lambda d: d + b"x", lambda d: d[:-1], lambda d: None):
            c.load(s); c.tick(2); d = change(c.files[cname(7704)]); c.files.pop(cname(7704)) if d is None else c.files.update({cname(7704): d}); c.tick(20); self.assertEqual(c.files[cname(7704)], self.want); self.assertEqual(c.word(0x7C), 0)

    def test_stuck_job_and_full_list(self):
        c, s = self.ready(); c.tick(1, job=False); self.assertEqual((c.word(0), c.tick(29)), (1, 0)); self.assertGreater(c.tick(20), 2); self.assertEqual(c.files[cname(7704)], self.want)
        c.load(s); c.tick(1); c.tick(1, job=False); self.assertEqual(c.tick(29), 0); c.tick(20); self.assertEqual((c.files[cname(7704)], sum(f == "WRITE_FILE" and p == cname(7704) for f, p, _ in c.calls)), (self.want, 2))     # nobody knows what the lost job did
        c.load(s); c.tick(2); c.off(3.9); c.tick(12); self.assertEqual((c.files[cname(7704)], sum(f == "WRITE_FILE" and p == cname(7704) for f, p, _ in c.calls)), (self.want, 1)); c.load(s); c.tick(2); c.off(4.1)     # 5 s between two passes
        self.assertEqual(c.tick(1), 0); c.tick(12); self.assertEqual(c.files[cname(7704)], self.want); self.assertEqual(sum(f == "WRITE_FILE" and p == cname(7704) for f, p, _ in c.calls), 2)     # a gap: from the beginning
        c.load(s); c.post_result = 0xFFFFFFFF; self.assertEqual((c.tick(3), c.word(0)), (0, 0)); c.post_result = 0; c.tick(12); self.assertEqual(c.files[cname(7704)], self.want)
        c.load(s); c.tick(2); c.writer(); c.writer(); c.tick(12); self.assertEqual(c.files[cname(7704)], self.want); self.assertEqual(c.word(0x04), 1); c.writer(); self.assertEqual(c.word(0x04), 1)      # a second job in the list

    def test_slow_job(self):
        """One piece a second: longer than BUSY_MAX, but at work."""
        c = Camera(); g = c.record(9000); c.number(7704); c.live(); c.tick(1); c.tick(1, job=False); c.calls = []; n = c.posts; seen = []
        self.assertTrue(c.writer((c.sym["put"], 1), lambda: seen.append(c.tick(1, job=False)), every=True)); self.assertGreater(len(seen), 31); self.assertEqual((c.posts, c.word(0x30)), (n, 0)); c.tick(3)
        self.good(c, 0x138, g); self.assertEqual(sum(f == "WRITE_FILE" and p == cname(7704) for f, p, _ in c.calls), 1)

    def test_job_stands_still_while_the_clip_is_released(self):
        """31 passes at every instruction: the clip is counted off once, and the next clip number does not hang the 500 Hz hook."""
        for clips in (1, 2):
            c = Camera(); g = []
            for k in range(clips): g.append(c.record(330)); c.number(7704 + k); c.live()
            c.tick(1); c.tick(1, job=False); s = c.save(); y = c.sym; self.assertEqual(c.word(0), 1); hit = 0
            for a in range(y["w_finish"], y["w_status"], 4):
                c.load(s); left = []; self.assertTrue(c.writer((a, 1), lambda: left.append(c.tick(31, job=False)))); hit += len(left); self.assertEqual((c.word(0x4C), c.word(0x50)), (clips, 1), hex(a))
                c.limit = 5000; c.number(7704 + clips); c.live(); c.limit = 0; c.writer(); c.tick(12)
                for k in range(clips): self.assertEqual(c.files.get(cname(7704 + k)), reference(0x138, *g[k], 11_412_000), hex(a))
                self.assertEqual(c.word(0x50), clips)
            self.assertGreater(hit, 50)
        for head, tail in ((1, 2), (0, 1 << 31), (9, 0), (0xFFFFFFFF, 3)):      # damaged counters
            c = Camera(); c.put(0x4C, head); c.put(0x50, tail); c.limit = 5000; c.number(7710); c.live()

    def test_switched_off_during_a_clip(self):
        c = Camera(); c.record(300, stop=False); c.off(); c.set_rec(False); c.live(); c.number(7704); c.live(); c.tick(6); self.assertEqual((c.outputs(), c.field("maxgap")), ({cname(7704)}, "2.0"))     # samples up to the end are right
        c = Camera(); c.record(300, stop=False); c.off(); c.record(300, first=None); c.number(7704); c.live(); c.tick(6); self.assertEqual((c.outputs(), c.field("result")), (set(), "6"))

    # ---- status file, own checksum
    def test_status_file(self):
        c = Camera(); c.tick(1); self.assertEqual(c.status, START + "clip=none waiting=0 written=0 refused=0 missed=0\n"); self.assertEqual(c.tick(20), 0)
        g = c.record(400); c.tick(3); n = len(c.files); c.number(7704); c.live(); c.tick(2); frames = reference(0x138, *g, 11_412_000).count(b"\n")
        self.assertEqual(c.status, START + f"clip=P1037704 result=0 frames={frames} maxgap=2.0 ms=4004 drift=0 waiting=0 written=1 refused=0 missed=0\n"); self.assertEqual(c.tick(10), 0)
        c = Camera(); c.set_rec(True); c.tick(4); c.set_rec(False); c.pictures(1); c.tick(4); self.assertEqual(c.status, ""); c.pictures(0); c.tick(1); self.assertNotEqual(c.status, "")
        c = Camera(); c.on_io = lambda *a: FAIL; self.assertEqual(c.tick(20), 6); c.on_io = lambda *a: None; self.clip(c); self.assertEqual(c.field("result"), "0")     # gives up, tries again after a clip
        for f in (7705, 7706): bad = iter([FAIL] * 5); c.on_io = lambda k, p, n: next(bad, None) if k == "create" and p == STATUS else None; self.clip(c, 400, f, 14); self.assertEqual(c.field("clip"), f"P103{f}")      # five bad tries each time

    def test_60p_in_the_status_file(self):
        """Every reason why 3K 60p is not in place, in words, made by the real code of video60.S."""
        for kind in ("normal", "check"):
            c = Camera(kind); u = c.u; setting = lambda v: u.mem_write(GYRO + 1, bytes([v])); word = c.k60[30]; busy = CTL + 0xFC8
            def says(why, on=1, **kw):
                self.assertLessEqual(c.tick(2), 1); self.assertIn(k60(on, int(why == 0), why, **kw) + " mem=ok", c.status); self.assertLessEqual(c.tick(3), int(kind == "check"))       # that one also reports its rounds
            c.put(0x44, 0); setting(1); u.mem_write(CTL + 0xF0, struct.pack("<Q", c.t)); u.mem_write(busy, b"\1"); c.tick(1); self.assertIn(k60(1, 0, 9) + " mem=ok", c.status); u.mem_write(busy, b"\0")
            c.quality_id = 0xB5; u.mem_write(0x11644B8AE, b"\1"); says(6)                             # chosen before the power-on
            setting(0); says(1, 0); setting(1); says(6); c.choose(0xB5); says(6); c.choose(0xB5, 0); says(7); c.choose(0xB5); says(0); c.choose(0xCB); says(7)
            setting(0); says(7, 0); c.choose(0xB5); says(1, 0); setting(1); says(6)                    # chosen while the row was still OFF, as in the start routine
            c.choose(0x138); c.pictures(1); c.choose(0xB5); self.assertEqual(c.tick(3), 0); c.pictures(0); says(2); c.choose(0x138); c.choose(0xB5); says(0)
            u.mem_write(K60[0], struct.pack("<I", 0x52800020)); u.ctl_flush_tb(); c.choose(0xB5); says(3); u.mem_write(K60[0], struct.pack("<I", 0x52800000)); u.ctl_flush_tb(); c.choose(0x138); c.choose(0xB5); says(0)
            u.mem_write(word[0], struct.pack("<Q", word[1])); says(5, reselect=1); c.choose(0x138); says(7); c.choose(0xB5); says(0)
            c.quality_id = 0x138; says(7, reselect=1); c.choose(0x139); says(7)
            u.mem_write(word[0], b"\7"); c.choose(0xB5); says(4, 0); u.mem_write(word[0], struct.pack("<Q", word[1])); c.choose(0x138); c.choose(0xB5); says(1, 0); setting(1); c.choose(0x138); c.choose(0xB5); says(0)
            c.set_rec(True); c.choose(0x138); c.choose(0xB5); self.assertEqual(c.tick(2), 0); c.set_rec(False); says(0, recset=2)
            u.mem_write(CTL + 0xFC4, b"\1"); c.tick(4); says(0, recset=2, freed=1)
            u.mem_write(c.sym["y1"], b"?"); c.tick(3); self.assertIn(k60(0, 1, 0, recset=2, freed=1) + " mem=bad", c.status)        # our own memory was changed: what is in place stays until the mode is left,
            c.choose(0x138); setting(1); c.choose(0xB5); c.tick(3); self.assertIn(k60(1, 0, 8, recset=2, freed=1) + " mem=bad", c.status)      # then it is not applied again

    def test_a_row_of_the_menu_in_the_status_file(self):
        c = Camera(); c.tick(3)
        for g, k in ((0, 0), (0, 1), (1, 1), (1, 0)): c.u.mem_write(GYRO, bytes([g, k, 1])); self.assertEqual(c.tick(4), 1); self.assertTrue(c.status.startswith(f"S9KVID 1 stage=2 gyro={g} k60={k} applied=0 why=7 (not on"), c.status)

    def test_longest_status_text(self):
        """It must end before the 60p state, and same_card compares at most 0x400 bytes."""
        for kind in ("normal", "raw", "check"):
            c = Camera(kind); u = c.u; c.tick(2); n = (CTL + 0xB00 if kind == "check" else CTL + 0x900 + 0x400) - (CTL + 0x900); big = struct.pack("<I", 0x80000000); text = []
            code, y = blob(kind)
            u.mem_write(CTL + 0xFC1, b"\2\1"); u.mem_write(CTL + 0xFD0, big); u.mem_write(CTL + 0xFE6, b"\xff"); u.mem_write(GYRO, b"\xff\xff\1"); u.mem_write(CTL + 0x34, bytes(4)); u.mem_write(CTL + 0x3C, b"\1")
            for o in (0x104, 0x108, 0x10C, 0x110) if kind == "check" else (0x04, 0x08, 0x48, 0x98, 0xA4, 0xD4, 0xDC): u.mem_write(CTL + o, big)
            if kind != "check": u.mem_write(CTL + 0x9C, b"\xff" * 4); u.mem_write(CTL + 0xA8, b"\xff" * 4); u.mem_write(CTL + 0xB0, b"\xff\xff\0\0")
            for r in range(13) if kind != "check" else (0,): u.mem_write(CTL + 0xA0, bytes([r])) if kind != "check" else None; u.mem_write(CTL + 0x34, bytes(4)); c.writer(); text.append(c.status)
            self.assertIn(k60(255, 0, 8, 1, -2 ** 31, 255) + " mem=bad", text[0])
            u.mem_write(CTL + 0x3C, b"\0"); u.mem_write(CTL + 0x34, bytes(4)); c.writer(); text.append(c.status); self.assertIn(k60(255, 0, 2, 1, -2 ** 31, 255) + " mem=", text[-1])      # the longest of the reasons
            self.assertEqual(kind != "check", all(w in text[0] for w in ("clamped=", "cut=1", "guessed=1", "estimated"))); self.assertLess(max(map(len, text)) + 40, n); self.assertEqual(text[-1].encode() + b"\0", bytes(u.mem_read(CTL + 0x900, len(text[-1]) + 1)))

    def test_waits_for_the_start_routine(self):
        c = Camera(); c.u.mem_write(GYRO + 2, b"\0"); self.assertEqual((c.tick(5), c.word(0x58)), (0, 0)); c.u.mem_write(GYRO + 2, b"\1"); self.assertEqual(c.tick(5), 1)

    def test_changed_code_stops_everything(self):
        for off in (blob()[1]["t_pre"] - BLOB, len(blob()[0]) - 0x100, len(blob()[0]) - 8):
            c = Camera(); g = c.record(400); c.number(7704); c.live(); c.tick(1); b = c.u.mem_read(BLOB + off, 1)[0]; c.u.mem_write(BLOB + off, bytes([b ^ 4])); c.tick(6); self.assertIn("mem=bad", c.status)
            c.record(400); c.number(7705); c.live(); c.tick(6); self.assertEqual((c.outputs(), c.word(0x4C)), (set(), 1))

    def test_writes_only_its_own_memory(self):
        for kind in ("normal", "raw"):
            c = Camera(kind); wrote = set(); c.u.hook_add(unicorn.UC_HOOK_MEM_WRITE, lambda _, __, a, n, *___: wrote.update((a & ~7, a + n - 1 & ~7))); c.u.ctl_flush_tb()
            for k in range(2): self.clip(c, 1200, 7704 + k)
            for a in wrote: self.assertTrue(CTL <= a < CTL + 0xFF0 or RING <= a < END or TEXT <= a < CTL or STACK <= a < STACK + 0x10000, hex(a))
            self.assertGreater(len(wrote), 2000)

    # ---- what the hooks cost
    def test_instruction_counts(self):
        c = Camera(); n = [0]; c.u.hook_add(unicorn.UC_HOOK_CODE, lambda *_: n.__setitem__(0, n[0] + 1), begin=BLOB, end=TEXT - 1); c.u.ctl_flush_tb()
        def cost(f): n[0] = 0; f(); return n[0]
        idle = cost(c.live); c.set_rec(True); first = cost(c.live); more = [cost(c.live) for _ in range(150)]; early = cost(c.frame); c.t += FIRST; stamp, later = cost(c.frame), cost(c.frame); c.set_rec(False); end = cost(c.live); c.tick(2); sched = cost(c.tick)
        c.number(7704); named = cost(c.live); got = dict(idle=idle, start=first, sample=max(more), end=end, named=named, frame_idle=cost(c.frame), frame=max(early, stamp, later), pass_=sched)
        if os.environ.get("SHOW"): print(got)
        self.assertLessEqual(max(idle, *more, end, named), 180); self.assertLessEqual(first, 230); self.assertLessEqual(max(early, stamp, later), 35); self.assertLess(sched, 7500)

    # ---- test builds
    def test_raw_build(self):
        c = Camera("raw", PIECES=4); g = self.clip(c, 1600, passes=25); self.good(c, 0x138, g); self.raw_files(c, 0x138, g); self.assertEqual(c.field("result"), "0")
        c = Camera("raw"); c.quality_id = 0x0B5; c.put(0x44, 1); g = self.clip(c, 700); self.raw_files(c, 0x0B5, g); self.good(c, 0x0B5, g); self.assertEqual((c.field("result"), len(c.outputs())), ("0", 3)); self.assertIn("timing=estimated", c.status)
        for q in (0x0B9, 0x0B5): c = Camera("raw"); c.quality_id = q; self.clip(c); self.assertEqual(c.outputs(), set())
        c = Camera("raw", PIECES=3, PIECE=0x2000); g = c.record(800); c.number(7704); c.live(); c.tick(1); s = c.save(); at = 0
        while True:
            c.load(s); n = [0]; at += 1
            def io(k, p, size):
                n[0] += p != STATUS
                if n[0] == at: c.pictures(1)
            c.on_io = io; c.tick(20)
            if n[0] < at: break
            c.pictures(0); c.tick(20); self.good(c, 0x138, g); self.raw_files(c, 0x138, g)
        self.assertGreater(at, 15)

    def test_raw_build_against_the_author(self):
        if not (AUTHOR / "experimental_gyro_untested").is_dir(): self.skipTest("the author's repository is not here: GYRO_REF")
        for mode in (0x138, 0x0B5): c = Camera("raw"); c.quality_id = mode; c.put(0x44, 1); g = self.clip(c, 700); self.raw_files(c, mode, g, author=True)

    def raw_files(self, c, mode, g, first=11_412_000, author=False):
        lag = first - MODES[mode][4]; skip = (lag + 24000) // 48000; t = c.files[cname(7704, "GCSV")]; head, rows = t.split(b"gz\n")
        self.assertEqual(rows, "".join("%u,%d,%d,%d\n" % (2000 * k, *v) for k, v in enumerate(g[0][skip:])).encode()); self.assertIn(f"\nframe_readout_time,{MODES[mode][7]}\n".encode(), head)
        i = c.files[cname(7704, "IBS")]; self.assertEqual((i[:8], len(i)), (b"S9IBIS2\0", 128 + 8 * len(g[1]))); self.assertEqual([struct.unpack_from("<hhh", i, 128 + 8 * k) for k in range(len(g[1]))], g[1])
        if author:
            sys.path.insert(0, str(AUTHOR)); from experimental_gyro_untested import gyro_logger as a, ibis_log
            self.assertEqual(t, a.expected_gcsv(g[0], lag_ms=lag / 24000, readout_ms=MODES[mode][3] / 1000)); m, r = ibis_log.parse(i); self.assertEqual((m["clip"], m["samples"], m["nominal_hz"]), ("P1037704", len(g[1]), 250)); self.assertAlmostEqual(m["lag_ms"], lag / 24000, places=3)

    def test_check_build(self):
        c = Camera("check"); u = c.u; self.assertFalse({"hook_live", "hook_frame"} & set(c.sym)); u.mem_write(TEXT, bytes(range(256)) * 32); wrote = set()
        u.hook_add(unicorn.UC_HOOK_MEM_WRITE, lambda _, __, a, *___: wrote.add(a & ~0xFFF)); c.tick(1); self.assertEqual(c.status, CHECK + " mem=ok rounds=0 changed=0 rec=0\n")
        c.set_rec(True); c.tick(3); c.set_rec(False); c.tick(8); self.assertEqual(c.status, CHECK + " mem=ok rounds=2 changed=0 rec=3\n"); self.assertEqual({a for a in wrote if BLOB <= a < END}, {CTL})
        for k, a in enumerate((CTL + 0x800, CTL + 0x8FF, CTL + 0xB00, CTL + 0xFBF), 1): u.mem_write(a, bytes([u.mem_read(a, 1)[0] ^ 1])); c.tick(8); self.assertEqual((c.field("changed"), c.field("first")), (str(k), f"{CTL:X}"))      # unused parts of the control page
        c = Camera("check"); u = c.u; c.tick(14); page = c.sym["blob_end"] & ~0xFFF           # the first one with memory behind the code
        for k, a in enumerate((c.sym["blob_end"], page + 0xFFF, page + 0x1000, TEXT + 5, CTL - 1, CTL + 0x1000, END - 1), 1):
            u.mem_write(a, bytes([u.mem_read(a, 1)[0] ^ 1])); c.tick(8); self.assertEqual((c.field("changed"), c.field("first"), c.field("mem")), (str(k), f"{page:X}", "bad")); self.assertEqual(c.tick(3), 0)
        c = Camera("check"); c.tick(14); u = c.u; c.u.mem_write(RING + 0x5008, b"\0"); c.tick(8); self.assertEqual(c.field("first"), "11E5C6000"); c = Camera("check"); self.assertEqual(c.tick(125), 1 + 1 + 2)
        c = Camera("check"); c.tick(2); c.u.mem_write(BLOB + 0x100, b"\0\0\0\0"); c.tick(1); self.assertIn("mem=bad", c.status) if c.u.mem_read(BLOB + 0x100, 4) == bytes(4) else None

    # ---- against the owner's own image
    def image(self):
        try: import image; return image
        except Exception as e: self.skipTest(f"needs S9_IMAGE_DIR: {e}")

    def test_stock_code(self):
        """The original file, sprintf and quality functions; only the file system under them is played here."""
        image = self.image(); self.assertEqual([image.w(a) for a in (SCHED, LIVE, FRAME)], [0xA9BB53F3, 0x90000001, 0xA9BC53F3]); code, y = blob()
        w = lambda a: struct.unpack_from("<I", code, a - BLOB)[0]; self.assertEqual((w(y["hook_sched"]), w(y["hook_frame"])), (image.w(SCHED), image.w(FRAME)))
        for i in range(BLOB, END, 0x1000): self.assertIsNone(image.at(i, 8))
        c = Camera(real=("WRITE_FILE", "READ_FILE", "OPEN", "SEEK", "WRITE", "CLOSE", "SPRINTF", "QUALITY")); u = c.u; reg = lambda n: u.reg_read(X[n]); files, handles, log = c.files, {}, []
        def page(_, __, a, *___):
            p = a & ~0xFFF; b = image.at(p, 0x1000); u.mem_map(p, 0x1000); u.mem_write(p, b or bytes(0x1000)); return True
        u.hook_add(unicorn.UC_HOOK_MEM_UNMAPPED, page)
        for a in {p & ~0xFFF for n, p in STOCK.items() if n != "POST_JOB"} - {REC & ~0xFFF}: u.mem_write(a, image.at(a, 0x1000))
        base = 0x116523000; page(0, 0, base + 0x4000); u.mem_write(base + 0x4000 + 0x1924, struct.pack("<H", 0x0B5)); c.put(0x44, 1); c.quality_id = 0x0B5
        DRIVES, FOPEN, FREAD, FWRITE, FSEEK, FTELL, FCLOSE = 0x11C872520, 0x11C870790, 0x11C870A40, 0x11C870C10, 0x11C870DF0, 0x11C870F50, 0x11C870900
        def low(_, a, *__):
            x = [u.reg_read(r) for r in X[:6]]; r = 0
            if a == DRIVES: self.assertEqual(x[0], 0); u.mem_write(x[1], struct.pack("<Q", 0x4444))
            elif a == FOPEN:                          # (drive, &handle, name, access, mode)
                self.assertEqual(x[0], 0x4444); name = c.cstr(x[2]).decode(); name = ("A:" if "TXT" in name else "a:") + name; mode, acc = x[4], x[3]; log.append((name[-4:], mode, acc)); h = 0x7000 + len(log)
                if mode == 1: files[name] = b""
                elif name not in files: r = 0xA406
                handles[h] = [name, 0]; u.mem_write(x[1], struct.pack("<Q", h))
            else:
                h = handles[x[0]]; d = files[h[0]]
                if a == FREAD: b = d[h[1]:h[1] + x[2]]; h[1] += len(b); u.mem_write(x[1], b); u.mem_write(x[3], struct.pack("<I", len(b)))
                elif a == FWRITE: self.assertEqual(h[1], len(d)); files[h[0]] = d + bytes(u.mem_read(x[1], x[2])); h[1] += x[2]; u.mem_write(x[3], struct.pack("<I", x[2]))
                elif a == FSEEK: self.assertEqual((x[1], x[3]), (0, 2)); h[1] = len(d)
                elif a == FTELL: u.mem_write(x[1], struct.pack("<Q", h[1]))
                elif a == FCLOSE: del handles[x[0]]
            for i in range(1, 18): u.reg_write(X[i], 0xDEAD0000 + i)
            u.reg_write(X[0], r)
        for a in (DRIVES, FOPEN, FREAD, FWRITE, FSEEK, FTELL, FCLOSE):
            if not any(b <= a & ~0xFFF <= e for b, e, _ in u.mem_regions()): page(0, 0, a)
            u.mem_write(a, b"\xc0\x03\x5f\xd6"); u.hook_add(unicorn.UC_HOOK_CODE, low, begin=a, end=a)
        g = self.clip(c, 700); self.good(c, 0x0B5, g); self.assertIn("result=0", c.status); self.assertEqual(handles, {}); self.assertEqual({x for x in log if x[0] == "SONL"}, {("SONL", 1, 1), ("SONL", 3, 1)}); self.assertIn((".MOV", 2, 0), log)


FIRST = 11_412_000
if __name__ == "__main__": unittest.main()
