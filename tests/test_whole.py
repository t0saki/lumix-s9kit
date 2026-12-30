# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""The real card files and the owner's image in one emulated CPU: S9AUTO.BIN starts, then menu, 1 Hz hook, settings copy and frame hook are
called on the same memory, at the places where the firmware calls them. File, memory and print functions are played by Python.
Needs unicorn, S9_IMAGE_DIR (see build/image.py) and binutils (CROSS=prefix)."""
import struct, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(ROOT), str(ROOT / "build"), str(ROOT / "tests")]
import s9kit
try:
    import image, unicorn, build_video as bv, video_blob, test_video as tv, test_video_load as tl; from unicorn import arm64_const as A
    SYM = video_blob.blob()[1]; WHY = ""
except Exception as e: image, WHY = None, f"image, unicorn or binutils not available: {e}"

MEM, END, CTL = 0x11E5B6000, 0x11E676000, 0x11E5C0000
READ, WRITE, ALLOC, FREE, DELAY, POST, COPY, MSG, SPRINTF, MENU = 0x11CB246A0, 0x11CB245C0, 0x11CA5EEE0, 0x11CA5EF00, 0x11C337B9C, 0x11CBE9810, 0x11C951820, 0x11C85CCE0, 0x11C337314, 0x11C60E3C0
STATE, SCREEN, REC, VIDEO, UIROW, CROP, AREA = 0x11C339100, 0x10FA3C512, 0x116AEA800, 0x11644B8AE, 0x116527A22, 0x11CBE9F20, 0x116AEE5EF
MOVIE, RECORDING, IDLE = (0x116832AC0, 0x116832AD0), 0x116700000, 0x116700100
STACK, RET, BODY, HEAP = 0x7F0080000, 0x7F0100000, 0x7F0101000, 0x7F0110000
HZ = 24_000_000


class Cam:
    """A camera with these files on its card. t: 24 MHz clock."""
    def __init__(self, files):
        self.f = files; self.jobs = []; self.inside = None; self.wrote = []; self.t = 10 * HZ
        u = self.u = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM); u.mem_map(0x10F800000, 0xFF00000); u.mem_map(0x7F0000000, 0x200000)
        for _, b, d in image.IM: u.mem_write(b, d)
        u.mem_write(MEM, b"\xff" * (END - MEM)); u.reg_write(A.UC_ARM64_REG_CPACR_EL1, 3 << 20); u.mem_write(RECORDING + 8, b"\x0e"); u.mem_write(IDLE + 8, b"\x15"); u.mem_write(MENU, b"\xc0\x03\x5f\xd6")
        for a in MOVIE: u.mem_write(a, struct.pack("<Q", IDLE))
        self.select(0x138, 0)
        for a in (READ, WRITE, ALLOC, FREE, DELAY, POST, COPY, MSG, SPRINTF): u.hook_add(unicorn.UC_HOOK_CODE, self.stock, begin=a, end=a)
        u.hook_add(unicorn.UC_HOOK_MEM_WRITE, self.write, begin=0x10F800000, end=0x11F6FFFFF); u.hook_add(unicorn.UC_HOOK_INSN, lambda uc, r, *_: (uc.reg_write(r, self.t), True)[1], None, 1, 0, A.UC_ARM64_INS_MRS)
    def write(self, _, __, a, n, v, ___): assert not 0x10F810000 <= a < 0x10F916400, hex(a); self.wrote.append(a)      # calibration
    def x(self, n, v=None):
        r = A.UC_ARM64_REG_X0 + n if n < 29 else A.UC_ARM64_REG_X29 + n - 29
        return self.u.reg_read(r) if v is None else self.u.reg_write(r, v)
    def text(self, a): return bytes(self.u.mem_read(a, 700)).split(b"\0")[0]
    def stock(self, u, a, *_):
        r = 0; name = lambda: self.text(self.x(0)).decode()[3:]
        if a == ALLOC: r = HEAP
        elif a == READ: d = self.f.get(name(), b"")[:self.x(2) & 0xFFFFFFFF]; u.mem_write(self.x(1), d); r = len(d) or 0x8000000F
        elif a == WRITE: r = self.x(2) & 0xFFFFFFFF; self.f[name()] = bytes(u.mem_read(self.x(1), r))
        elif a == POST: self.jobs.append(self.x(0))
        elif a == COPY and self.inside: self.inside()
        elif a == SPRINTF: t = tv.c_printf(self.text(self.x(1)), [self.x(i) for i in range(2, 8)], self.text); u.mem_write(self.x(0), t + b"\0"); r = len(t)
        for n in range(18): self.x(n, 0xDEAD0000 + n)          # a stock function may change all of these
        self.x(0, r); u.reg_write(A.UC_ARM64_REG_PC, self.x(30))
    def call(self, pc, *a, end=RET, cut=None):
        """cut: the power goes after so many instructions."""
        for i, v in enumerate(a): self.x(i, v)
        self.x(30, RET); self.u.reg_write(A.UC_ARM64_REG_SP, STACK); self.u.emu_start(pc, end, count=cut or 30_000_000); assert (self.u.reg_read(A.UC_ARM64_REG_PC) == end) is (cut is None); return self.x(0)
    def q(self, a): return struct.unpack("<Q", self.u.mem_read(a, 8))[0]
    def to(self, a): i = self.q(a & ~7) >> 8 * (a & 4) & 0xFFFFFFFF; assert i >> 26 in (5, 37), hex(i); return a + ((i & 0x3FFFFFF ^ 1 << 25) - (1 << 25)) * 4
    # ---- what the camera does
    def power_on(self): self.u.mem_write(BODY, self.f["S9AUTO.BIN"]); self.wrote.clear(); r = self.call(BODY + 16, 2, 1); return r & 0xFFFFFFFF, self.x(1) & 0xFFFFFFFF
    def work(self):
        while self.jobs: self.call(self.jobs.pop(0), 0)
    def row(self, n, v): self.u.mem_write(UIROW, struct.pack("<HH", 0x301 + n, v)); self.call(self.to(0x11C58C58C)); self.work()
    def second(self, n=1):
        for _ in range(n): self.call(self.to(0x11CAABE30), end=0x11CAABE34); self.work(); self.t += HZ
    def select(self, quality=None, video=None):
        if quality is not None: self.u.mem_write(0x116527E42, b"\6"); self.u.mem_write(0x116528928, struct.pack("<H", quality))
        if video is not None: self.u.mem_write(VIDEO, bytes([0xD8 | video]))
    def copy(self, quality=None, video=None, **k): self.inside = lambda: self.select(quality, video); self.call(self.to(0x11C955A1C), 0, 0, **k); self.inside = None
    def frame(self): self.call(self.to(0x11C85CDF0))
    def photo(self, aspect, area):                    # the camera's own function: size of the picture taken from the sensor
        ctx, out = 0x7F0020000, 0x7F0030000; self.u.mem_write(ctx, bytes(0x1000)); self.u.mem_write(AREA, bytes([area])); self.call(CROP, ctx, aspect, 0, 0, 1, 0, out); return struct.unpack("<2I", self.u.mem_read(out, 8))
    def photos(self): return [self.photo(i, area) for area in (0, 1) for i in range(7)]
    def tables(self):
        w = [(self.q(a), o, SYM["k60_rows"] if n == "k60_rows" else n) for a, o, n in bv.v60.WORDS]; return "stock" if all(x == o for x, o, _ in w) else "new" if all(x == n for x, _, n in w) else "mixed"
    @property
    def video(self): return self.q(STATE) >> 32
    @property
    def status(self): return self.f.get("S9KVID.TXT", b"").decode().split("\n")[0]


@unittest.skipIf(image is None, WHY)
class Whole(unittest.TestCase):
    def cam(self, cfg=(1, 1), without=()):
        f = {n: (ROOT / "card" / n).read_bytes() for n in ("S9AUTO.BIN", "S9KIT.DAT", "S9KVID.DAT") if n not in without}
        if cfg: f["S9KIT.CFG"] = tl.cfg(*cfg)
        return Cam(f)
    def mode(self, **k): c = self.cam(**k); self.assertEqual(c.power_on(), (0, 0)); c.copy(0x138, 0); c.second(); c.copy(0xB5, 1); self.assertEqual(c.tables(), "new"); c.second(2); self.assertIn(tv.k60(1, 1, 0) + " mem=ok", c.status); return c

    def test_from_the_menu_to_the_mode_and_back(self):
        c = self.cam(cfg=None); stock = c.photos(); self.assertEqual((c.power_on(), c.video), ((0, 0), 0x10000)); k = s9kit.menu_pack()
        own = {i["addr"] for i in k["items"]} | set(k["vars"]) | {a for a, _ in s9kit.VIDEO_HOOKS + s9kit.VIDEO_HOOKS_60P}; self.assertEqual([hex(a) for a in c.wrote if not MEM <= a < END and a & ~7 not in own and not 0x11C337BC0 <= a < STATE], [])
        c.copy(0xB5, 1); self.assertEqual(c.tables(), "stock"); c.copy(video=0); c.row(3, 1); c.row(4, 1); self.assertEqual((c.video, c.f["S9KIT.CFG"]), (0x10101, tl.cfg(1, 1)))      # off until chosen in the menu, then saved
        for _ in range(3): c.copy(video=1); self.assertEqual(c.tables(), "new"); self.assertNotEqual(c.photos(), stock); c.second(2); c.copy(video=0); self.assertEqual((c.tables(), c.photos()), ("stock", stock)); c.second(2)
        self.assertIn(tv.k60(1) + " mem=ok", c.status); n = Cam(c.f); self.assertEqual((n.power_on(), n.video), ((0, 0), 0x10101)); self.assertEqual(c.power_on(), (5, 2)); self.assertEqual([a for a in c.wrote], [])

    def test_damaged_list_and_the_row_on_again(self):
        """One bit of the 60p list changed in our memory. The row goes to OFF without a message, so the owner may well switch it ON again."""
        for n in (0, 11, 37):
            c = self.cam(); c.power_on(); c.copy(0x138, 0); c.second(); at = SYM["k60_list"] + 24 * n + 16; c.u.mem_write(at, struct.pack("<Q", c.q(at) ^ 1 << 37)); c.second(2); self.assertEqual(c.video, 0x10001); self.assertIn("mem=bad", c.status)
            c.row(4, 1); self.assertEqual(c.video, 0x10101); c.second(3); c.copy(0xB5, 1); self.assertEqual(c.tables(), "stock"); c.second(2); self.assertIn(tv.k60(1, 0, 8) + " mem=bad", c.status)
        c = self.mode(); c.u.mem_write(SYM["t_state"], b"?"); c.second(2); self.assertEqual(c.tables(), "new"); c.copy(video=0); self.assertEqual(c.tables(), "stock")                   # damaged while in place: it still goes back

    def test_without_the_rows_nothing_is_on(self):
        for why in ("the camera's menu is open", "no S9KIT.DAT"):
            c = self.cam(without=("S9KIT.DAT",) if why[0] == "n" else ()); cfg = c.f["S9KIT.CFG"]
            if why[0] == "t": c.u.mem_write(SCREEN, struct.pack("<H", 0x1002))
            self.assertEqual((c.power_on(), c.video), ((4 if why[0] == "n" else 6, 0), 0x10000), why); c.second(); c.copy(0xB5, 1); c.second(2); self.assertEqual(c.tables(), "stock"); self.assertIn("gyro=0" + tv.k60(0, 0, 1), c.status); self.assertEqual(c.f["S9KIT.CFG"], cfg)

    def test_state_bytes_in_use(self): c = self.cam(); c.u.mem_write(STATE, struct.pack("<Q", 0x1122334455667788)); self.assertEqual((c.power_on(), c.q(STATE)), ((6, 5), 0x1122334455667788))

    def test_switched_off_during_a_settings_copy(self):
        """3K 60p in place, the power goes in the middle of the copy, the dial is turned to M meanwhile: photo sizes are the stock ones from the first frame on."""
        stock = self.cam().photos()
        for cut in (60, 90, None):                    # inside the hook; between two copies
            for off in (6, 60, 3600):
                c = self.mode(); self.assertNotEqual(c.photos(), stock)
                if cut: c.copy(cut=cut); self.assertEqual(c.q(CTL + 0xFC8) & 0xFFFFFFFF, 1)
                c.t += off * HZ; c.select(video=0); c.frame(); self.assertEqual((c.tables(), c.photos()), ("stock", stock), (cut, off))
                c.second(3); self.assertIn(tv.k60(1, freed=int(cut is not None)) + " mem=ok", c.status); c.copy(video=1); self.assertEqual(c.tables(), "new"); c.copy(video=0); self.assertEqual(c.photos(), stock)


if __name__ == "__main__": unittest.main()
