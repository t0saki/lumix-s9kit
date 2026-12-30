# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""The 60p switch (build/video60.S) on an emulated CPU with the owner's image: the stock tests for quality, video position, Live
Cropping and recording are the real ones; the settings copy and the message counter are played by Python.
Needs unicorn, S9_IMAGE_DIR (see build/image.py) and binutils (CROSS=prefix). K60_STEPS=n: length of the random run, and the others cut in after
every instruction instead of every 11th."""
import os, random, struct, subprocess, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(ROOT), str(ROOT / "build")]
import s9kit, video60_words as v60
try:
    import image, unicorn; from unicorn import arm64_const as A
    CODE, SYM = v60.assemble()
except Exception as e: image, WHY = None, f"image, unicorn or binutils not available: {e}"
else: WHY = ""
try: import build_video as bv, video_blob; JOINED = image is not None and hasattr(bv, "v60")
except ImportError: JOINED = False                                    # video60.S is not yet part of video.S

BASE, ST, ON, SAVED = 0x11E5B6000, 0x11E5C0FC0, 0x11E5C0044, 0x11E5C0034
SETTING, REC, PICTURES, VIDEO, LC, FAN = 0x11C339105, 0x116AEA800, 0x116832950, 0x11644B8AE, 0x116528A3A, 0x116528CD9
COPY, MSG = 0x11C951820, 0x11C85CCE0
FORMAT, IDS = 0x116527E42, {6: 0x116528928, 9: 0x11652892A}           # MOV and MP4
MOVIE, RECORDING, IDLE = (0x116832AC0, 0x116832AD0), 0x116700000, 0x116700100
STACK, RET, REGS = 0x7F0080000, 0x7F0100000, range(31)
STEP = 1 if "K60_STEPS" in os.environ else 11                         # cutting in after every instruction or every 11th
PREV, WHY_, RESELECT, SEEN, LOCK, AGAIN = range(6)
ALIVE, MEM, HZ = 0x11E5C00F0, 0x11E5C003C, 24_000_000                  # time of the last sign of life, our code was changed
COPIES, CALLS, RECSET, APPLIED, RESTORED, LATE, OLDLOCK, OLDCOPY, FREED = 8, 12, 16, 20, 24, 28, 36, 37, 38


class Table(unittest.TestCase):
    def test_list_is_current(self): self.assertEqual((ROOT / "build" / "video60_words.S").read_text(), v60.text())

    def test_addresses(self):
        a = [x for x, _, _ in v60.WORDS] + [x & ~7 for x, _ in v60.CALLS.values()] + [x for x, _ in getattr(s9kit, "VIDEO_HOOKS", ((0x11CAABE30, 0), (0x11C43D3F0, 0), (0x11EE2AEF0, 0)))]
        self.assertEqual((len(v60.WORDS), len(set(a))), (38, 38 + 3 + 3)); self.assertFalse([x for x in a if x % 8])
        self.assertFalse(set(a) & {i["addr"] for n in s9kit.all_packs() for i in s9kit.load_pack(n)["items"]} | set(a) & {i["addr"] for i in s9kit.menu_pack()["items"]})
        self.assertFalse([x for x in a if not (0x11C336000 <= x < 0x11E5AA2D0 or 0x11ECF6000 <= x < 0x11F4D6000)])      # main program and P09
        self.assertTrue(all(o != n for _, o, n in v60.WORDS))


@unittest.skipIf(image is None, WHY)
class Switch(unittest.TestCase):
    code = lambda: (CODE, SYM)
    @classmethod
    def setUpClass(cls):
        code, cls.sym = cls.code()
        u = cls.u = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM); u.mem_map(0x10F800000, 0xFF00000); u.mem_map(0x7F0000000, 0x200000)
        for _, b, d in image.IM: u.mem_write(b, d)
        u.reg_write(A.UC_ARM64_REG_CPACR_EL1, 3 << 20); u.mem_write(BASE, code); u.mem_write(RECORDING + 8, b"\x0e"); u.mem_write(IDLE + 8, b"\x15")
        for a in (COPY, MSG): u.mem_write(a, struct.pack("<I", 0xD65F03C0))
        def clock(uc, reg, *_): uc.reg_write(reg, cls.me.t); return True
        u.hook_add(unicorn.UC_HOOK_INSN, clock, None, 1, 0, A.UC_ARM64_INS_MRS)
        cls.words = v60.words(cls.sym[v60.ROWS]); cls.me = None
        u.hook_add(unicorn.UC_HOOK_CODE, lambda *_: cls.me.copied(), begin=COPY, end=COPY); u.hook_add(unicorn.UC_HOOK_CODE, lambda *_: cls.me.message(), begin=MSG, end=MSG)
        cls.mine = {a for a, _, _ in cls.words}
        for o in range(0, len(code), 4):
            if code[o:o + 4] == b"\x1f\x71\x08\xd5": u.hook_add(unicorn.UC_HOOK_CODE, lambda *_: cls.me.synced.append(len(cls.me.order)), begin=BASE + o, end=BASE + o)      # ic ialluis
        u.hook_add(unicorn.UC_HOOK_MEM_WRITE, lambda _, __, a, n, v, ___: cls.me.wrote(a, n, v), begin=0x10F800000, end=0x11F6FFFFF)     # everything but the stack

    def setUp(self):
        type(self).me = self; u = self.u; self.t = 100 * HZ; u.mem_write(0x11E5C0000, bytes(0x1000)); u.mem_write(ALIVE, struct.pack("<Q", self.t)); u.mem_write(PICTURES, bytes(256)); u.mem_write(SETTING, b"\1"); u.mem_write(LC, b"\0")
        for a, o, _ in self.words: u.mem_write(a, struct.pack("<Q", o))
        self.inside = self.after_copy = None; self.args = []; self.msgs = 0; self.order = []; self.synced = []; self.late_rec = None; self.free = (); self.rec(0); u.mem_write(REC, b"\0"); self.select(0x138, 0)

    # ---- the camera
    def select(self, quality=None, video=None, fmt=6):
        if quality is not None: self.u.mem_write(FORMAT, bytes([fmt])); self.u.mem_write(IDS[fmt], struct.pack("<H", quality))
        if video is not None: self.u.mem_write(VIDEO, bytes([0xD8 | video]))
    def rec(self, on):                                # the byte follows with the next frame
        for a in MOVIE: self.u.mem_write(a, struct.pack("<Q", RECORDING if on else IDLE))
        self.now = bool(on)
    def copied(self):
        self.args.append((self.x(0), self.x(1)))
        if self.inside: self.inside()
        self.setx(0, 0x1234)
    def message(self): self.msgs += 1; self.u.mem_write(REC, bytes([self.now]))
    def wrote(self, a, n, v):
        if a in self.free or ST <= a < ST + 0x30 or (a, n) in ((ON, 4), (SAVED, 4), (ALIVE, 8)) or (a, n, v) == (SETTING, 1, 0): return
        self.assertIn(a, self.mine, hex(a)); self.assertEqual(self.st(LOCK), 1, "written without the lock")
        if self.late_rec is not None and self.now: self.late_rec += 1; return
        self.assertFalse(self.now or self.u.mem_read(REC, 1)[0], f"{a:#x} written during a recording"); self.assertEqual(n, 8); self.order.append(a)
    # ---- the code
    def x(self, n): return self.u.reg_read(A.UC_ARM64_REG_X0 + n if n < 29 else A.UC_ARM64_REG_X29 + n - 29)
    def setx(self, n, v): self.u.reg_write(A.UC_ARM64_REG_X0 + n if n < 29 else A.UC_ARM64_REG_X29 + n - 29, v)
    def run_(self, name, cut=None, cutin=None):
        """One call; after `cut` instructions another one cuts in. False if it was over before that."""
        u = self.u; sp0 = u.reg_read(A.UC_ARM64_REG_SP) if cutin == "in" else STACK
        for n in REGS: self.setx(n, 0x100 + n)
        u.reg_write(A.UC_ARM64_REG_SP, sp0); self.setx(30, RET); hit = False
        u.emu_start(self.sym[name], RET, count=cut or 60000)
        if callable(cutin) and u.reg_read(A.UC_ARM64_REG_PC) != RET:
            pc = u.reg_read(A.UC_ARM64_REG_PC); keep = [self.x(n) for n in REGS]; sp, fl = u.reg_read(A.UC_ARM64_REG_SP), u.reg_read(A.UC_ARM64_REG_NZCV)
            u.reg_write(A.UC_ARM64_REG_SP, sp - 0x400); cutin(); hit = True      # an interruption also takes the exclusive mark
            for n in REGS: self.setx(n, keep[n])
            u.reg_write(A.UC_ARM64_REG_SP, sp); u.reg_write(A.UC_ARM64_REG_NZCV, fl); u.emu_start(pc, RET, count=60000)
        self.assertEqual(u.reg_read(A.UC_ARM64_REG_PC), RET); self.assertEqual(u.reg_read(A.UC_ARM64_REG_SP), sp0)
        self.assertEqual([self.x(n) for n in range(19, 30)], [0x100 + n for n in range(19, 30)])
        if name == "k60_check": self.assertEqual([self.x(n) for n in range(9)], [0x100 + n for n in range(9)])
        return hit
    def nested(self, *names, **sel):
        """To cut in: these calls one after the other, a settings copy with the choice in sel."""
        def f():
            keep = self.inside; self.inside = lambda: self.select(**sel)
            for n in names: self.run_(n, cutin="in")
            self.inside = keep
        return f
    def everywhere(self, name, setup, cutin, after, inside=None, step=1):
        """after(n) with `cutin` coming after every instruction n of one call; their number."""
        for n in range(1, 3000, step):
            self.setUp(); setup(); self.inside = inside; hit = self.run_(name, n, cutin); self.inside = None
            if not hit: return n
            after(n)
        self.fail("never ends")
    def cut_off(self, name, n):
        """The power goes after n instructions, the memory stays."""
        self.setx(30, RET); self.u.reg_write(A.UC_ARM64_REG_SP, STACK); self.u.emu_start(self.sym[name], RET, count=n); return self.u.reg_read(A.UC_ARM64_REG_PC) != RET
    def copy(self, *a, **k): self.inside = lambda: self.select(*a, **k); self.run_("hook_copy1"); self.inside = None
    def frame(self): self.run_("hook_restore")
    def second(self): self.run_("k60_check")
    def st(self, o, n=1): return int.from_bytes(self.u.mem_read(ST + o, n), "little")
    def tables(self):
        m = [int.from_bytes(self.u.mem_read(a, 8), "little") for a, _, _ in self.words]; new, old = (sum(x == w[i] for x, w in zip(m, self.words)) for i in (2, 1))
        return {(38, 0): "new", (0, 38): "stock"}.get((new, old), (new, old))
    def be(self, tables, why, **k):
        self.assertEqual((self.tables(), self.st(WHY_), int.from_bytes(self.u.mem_read(ON, 4), "little")), (tables, why, int(tables == "new"))); self.assertEqual((self.st(LOCK), self.st(AGAIN), self.st(COPIES, 4)), (0, 0, 0))

    def test_image(self): self.assertEqual(v60.check(), [])

    def test_enter_and_leave(self):
        self.copy(0x138, 1); self.be("stock", 7); self.assertEqual(self.args, [(0x100, 0x101)]); self.assertEqual(self.x(0), 0x1234)
        self.order.clear(); self.copy(0xB5); self.be("new", 0); self.assertEqual((self.order, self.synced), ([a for a, _, _ in self.words], [38]))
        for f in (self.frame, self.second): f(); self.be("new", 0)
        self.copy(); self.be("new", 0); self.order.clear(); self.copy(0xCB); self.be("stock", 7); self.assertEqual((self.order, self.synced), ([a for a, _, _ in self.words][::-1], [38, 38]))     # 4:2:2, the entry above
        self.copy(0xB5); self.be("new", 0); self.copy(video=0); self.be("stock", 7); self.copy(video=1); self.be("new", 0); self.copy(0x184, fmt=9); self.be("stock", 7)
        self.select(0xB5, 1); self.assertEqual(self.tables(), "stock"); self.copy(); self.be("new", 0); self.copy(0x138); self.assertEqual(self.st(CALLS, 4), 10)     # settings that change just before the copy
        self.assertEqual((self.st(APPLIED, 4), self.st(RESTORED, 4), self.st(LATE, 4)), (4, 4, 0)); self.assertEqual(self.msgs, 1)

    def test_refusals(self):
        self.select(0xB5, 1); self.copy(); self.be("stock", 6); self.copy(video=0); self.copy(video=1); self.be("new", 0)            # already selected at the first look
        self.copy(video=0); self.u.mem_write(SETTING, b"\0"); self.copy(video=1); self.be("stock", 1); self.second(); self.be("stock", 1)     # and the reason stays
        self.u.mem_write(SETTING, b"\1"); self.copy(); self.be("stock", 6)                                                           # switched on under the running mode
        self.copy(video=0)
        for o in (0, 7, 255):
            self.u.mem_write(PICTURES + o, b"\1"); self.copy(video=1); self.be("stock", 2); self.second(); self.be("stock", 2); self.u.mem_write(PICTURES + o, b"\0"); self.copy(); self.be("stock", 6); self.copy(video=0)
        self.u.mem_write(LC, b"\1"); self.copy(video=1); self.be("stock", 3); self.second(); self.be("stock", 3); self.u.mem_write(LC, b"\0"); self.copy(); self.be("new", 0)
        self.u.mem_write(LC, b"\1"); self.copy(); self.be("stock", 3); self.u.mem_write(LC, b"\0")
        self.u.mem_write(LC, b"\1"); self.copy(0x138); self.be("stock", 7); self.u.mem_write(LC, b"\0"); self.copy(0xB5); self.copy()
        for a, o, n in self.words:
            for bad in (n, o ^ 1 << 40):
                self.copy(video=0); self.u.mem_write(SETTING, b"\1"); self.u.mem_write(a, struct.pack("<Q", bad)); self.order.clear(); self.copy(video=1)
                self.second(); self.assertEqual((self.order, self.st(WHY_), self.u.mem_read(SETTING, 1)[0], self.u.mem_read(ON, 1)[0]), ([], 4, 0, 0)); self.u.mem_write(a, struct.pack("<Q", o))

    def test_change_during_recording(self):
        """The second restore point: with the first message after the recording, before the frame is set up."""
        self.copy(0x138, 1)
        for leave in ({"quality": 0xCB}, {"video": 0}, {"quality": 0x184, "fmt": 9}):
            self.select(0xB5, 1); self.u.mem_write(ST + PREV, b"\0"); self.copy(); self.be("new", 0); n = self.st(LATE, 4), self.st(RECSET, 4)
            self.rec(1); self.copy(); self.frame(); self.copy(); self.assertEqual(self.st(RECSET, 4), n[1]); self.copy(**leave); self.frame(); self.copy(); self.second(); self.be("new", 0)
            self.assertEqual(self.st(RECSET, 4), n[1] + 1); self.rec(0); self.frame(); self.be("new", 0)                               # the byte is still 1
            self.frame(); self.be("stock", 7); self.second(); self.assertEqual((self.st(LATE, 4), self.st(RESELECT)), (n[0] + 1, 0)); self.copy(0xB5, 1); self.be("new", 0)
            self.rec(1); self.frame(); self.copy(**leave); self.rec(0); self.frame(); self.copy(); self.be("stock", 7)                 # or with the first settings copy
            self.copy(0xB5, 1); self.be("new", 0); self.rec(1); self.frame(); self.copy(**leave); self.copy(0xB5, 1); self.rec(0); self.frame(); self.frame(); self.copy(); self.be("new", 0)     # there and back
        self.copy(0x138); self.rec(1); self.copy(0xB5); self.rec(0); self.frame(); self.frame(); self.copy(); self.be("stock", 6)     # chosen during a recording: stays stock
        self.u.mem_write(SETTING, b"\0"); self.copy(0x138); n = self.st(RECSET, 4); self.rec(1); self.copy(0xB5); self.assertEqual(self.st(RECSET, 4), n + 1)   # counted with the row OFF too

    def test_left_during_recording_with_stock_tables(self):
        """Turning the dial counts as turning the dial, also during a recording."""
        for back in (0, 1):
            self.setUp(); self.select(0xB5, 1); self.copy(); self.be("stock", 6); self.rec(1); self.frame(); self.copy(video=0); self.be("stock", 7)
            if back: self.copy(video=1); self.be("stock", 6)                                                                       # there and back: the same picture goes on
            self.rec(0); self.frame(); self.frame()
            if back: self.copy(); self.second(); self.be("stock", 6); self.copy(video=0)
            self.copy(video=1); self.be("new", 0)
        self.setUp(); self.select(0xB5, 1); self.copy(); self.select(video=0); self.second(); self.be("stock", 7); self.copy(video=1); self.be("new", 0)      # left without a settings copy

    def test_choice_cutting_into_a_look(self):
        """A choice while the 1 Hz check or the frame hook is interrupted anywhere: right before the next frame is set up, not when they go on."""
        video = lambda: self.copy(0x138, 1); mode = lambda: (video(), self.copy(0xB5))
        for name, setup, sel, want in (("k60_check", mode, 0xCB, ("stock", 7)), ("k60_check", video, 0xB5, ("new", 0)), ("hook_restore", mode, 0xCB, ("stock", 7)), ("hook_restore", video, 0xB5, ("new", 0))):
            do = self.nested("hook_copy2", "hook_restore", quality=sel); n = self.everywhere(name, setup, lambda: (do(), self.be(*want)), lambda n: self.be(*want)); self.assertGreater(n, 4)

    def test_choice_cutting_into_a_restore(self):
        """The same while they really restore: the choice is turned away and looked at afterwards."""
        away = [0]
        def cutin(f): return lambda: (f(), away.__setitem__(0, away[0] + self.st(AGAIN)))
        def gone(): self.copy(0x138, 1); self.copy(0xB5); self.select(0x138)
        def lost(): self.copy(0x138, 1); self.copy(0xB5); self.u.mem_write(self.words[30][0], struct.pack("<Q", self.words[30][1]))
        for name in ("k60_check", "hook_restore"): self.everywhere(name, gone, cutin(self.nested("hook_copy2", quality=0xB5)), lambda n: self.be("new", 0), step=STEP)
        self.everywhere("k60_check", lost, cutin(self.nested("hook_copy2", quality=0xCB)), lambda n: self.be("stock", 7), step=STEP); self.assertGreater(away[0], 300 // STEP)

    def test_the_holder_leaves_meanwhile(self):
        """The lock is let go anywhere in a settings copy that finds it taken: one of the two decides."""
        def leaves():
            self.u.mem_write(ST + LOCK, b"\0"); again = self.st(AGAIN); self.u.mem_write(ST + AGAIN, b"\0")
            if again: self.run_("hook_copy2", cutin="in")
        def taken(): self.copy(0x138, 1); self.copy(0xB5); self.u.mem_write(ST + LOCK, b"\1")
        both = self.nested("hook_copy2", quality=0xB5)                       # two settings copies at once, then another choice: nobody writes without the lock
        self.everywhere("hook_copy1", lambda: (self.copy(0x138, 1), self.copy(0xB5)), lambda: (both(), self.select(0xCB)), lambda n: (self.frame(), self.be("stock", 7)))
        n = self.everywhere("hook_copy1", taken, leaves, lambda n: self.be("stock", 7), inside=lambda: self.select(0xCB)); self.assertGreater(n, 40)

    def test_lock_taken(self):
        """Somebody else is at it: nothing is written, the lock stays his, only a settings copy leaves a mark."""
        self.copy(0x138, 1); self.copy(0xB5); self.u.mem_write(ST + LOCK, b"\1"); self.select(0xCB); self.order.clear()
        for f in (self.frame, self.second, self.frame, self.second): f(); self.assertEqual((self.order, self.st(LOCK), self.st(AGAIN), self.st(WHY_)), ([], 1, 0, 0))
        self.copy(); self.assertEqual((self.order, self.st(LOCK), self.st(AGAIN)), ([], 1, 1)); self.u.mem_write(ST + LOCK, b"\0"); self.frame(); self.be("stock", 7)
        for _ in range(9):                                                                                                            # taken at every look, but let go in between
            self.copy(0xB5); self.u.mem_write(ST + LOCK, b"\1"); self.second(); self.u.mem_write(ST + LOCK, b"\0"); self.copy(0xCB); self.assertEqual(self.st(FREED), 0)
            self.u.mem_write(ST + COPIES, b"\1"); self.second(); self.u.mem_write(ST + COPIES, b"\0"); self.copy()
        self.assertEqual(self.st(FREED), 0)

    def test_power_cut(self):
        """The power goes after any instruction and the memory stays. Afterwards: never a mixed set, stock on a photo position within one frame
        and 3 checks, the count and the lock free, and the mode works again."""
        video = lambda: self.copy(0x138, 1); mode = lambda: (video(), self.copy(0xB5)); gone = lambda: (mode(), self.select(0x138)); freed = 0
        for name, setup, sel in (("hook_copy1", video, 0xB5), ("hook_copy1", mode, 0xCB), ("hook_restore", gone, 0x138), ("k60_check", gone, 0x138)):
            for stay in (0, 1):
                for n in range(1, 3000, STEP):
                    self.setUp(); setup(); self.inside = lambda: self.select(sel); cut = self.cut_off(name, n); self.inside = None
                    if not cut: break
                    if stay: self.select(0xB5, 1)                                                                                     # the camera starts on this quality
                    else: self.copy(video=0)
                    self.frame(); [self.second() for _ in range(3)]; freed += self.st(FREED); self.assertIn(self.tables(), ("new", "stock") if stay else ("stock",), (name, n))
                    self.be(self.tables(), self.st(WHY_)); self.assertIn(self.st(WHY_), (0,) if self.tables() == "new" else (5, 6) if stay else (7,), (name, n))
                    self.copy(0x138, 1); self.copy(0xB5); self.be("new", 0); self.copy(video=0); self.be("stock", 7); self.assertEqual(self.st(COPIES, 4), 0)
        self.assertGreater(freed, 100 // STEP)
        for o in (LOCK, COPIES):                                                                                                     # the exact time, and it is reported
            self.setUp(); mode(); self.second(); self.u.mem_write(ST + o, b"\1"); self.copy(video=0); self.second(); self.second(); self.assertEqual(self.st(o), 1); self.u.mem_write(SAVED, b"\1"); self.second(); self.be("stock", 7); self.assertEqual((self.st(FREED), self.st(RESELECT), self.u.mem_read(SAVED, 1)[0]), (1, int(o == LOCK), 0))
        self.setUp(); mode(); self.u.mem_write(ST + COPIES, b"\1"); [(self.copy(), self.second()) for _ in range(3)]; self.assertEqual((self.st(COPIES, 4), self.st(FREED)), (0, 1))     # also with choices going on
        self.u.mem_write(ST + COPIES, b"\1"); self.second(); self.assertEqual(self.st(COPIES, 4), 1)                                     # and counts from the start again
        def stuck(): mode(); self.u.mem_write(ST + COPIES, b"\1"); self.second(); self.second()
        def begins(): self.u.mem_write(ST + COPIES, struct.pack("<I", self.st(COPIES, 4) + 1))                                       # another core, just when it is cleared
        self.everywhere("k60_check", stuck, begins, lambda n: self.assertIn((self.st(COPIES, 4), self.st(FREED)), ((2, 0), (1, 1), (0, 1)), n))
        self.setUp(); mode(); self.inside = lambda: self.u.mem_write(ST + COPIES, bytes(4)); self.run_("hook_copy1"); self.inside = None; self.be("new", 0)     # cleared under a running copy: never below 0
        self.setUp(); video(); self.u.mem_write(ST + LOCK, b"\1"); self.copy(0xB5); [self.second() for _ in range(3)]; self.be("stock", 6)     # freed under the running mode: not applied

    def test_power_cut_for_longer(self):
        """The same, off for more than 5 s: whatever comes first afterwards clears what was held, so the first frame on a photo position has the
        stock tables and no frame a mixed set. One second later everything is as after a start."""
        video = lambda: self.copy(0x138, 1); mode = lambda: (video(), self.copy(0xB5)); gone = lambda: (mode(), self.select(0x138)); held = 0
        for name, setup, sel in (("hook_copy1", video, 0xB5), ("hook_copy1", mode, 0xCB), ("hook_restore", gone, 0x138), ("k60_check", gone, 0x138)):
            for first in ("frame", "second", "copy"):
                for stay in (0, 1):
                    for n in range(1, 3000, STEP):
                        self.setUp(); setup(); self.inside = lambda: self.select(sel); cut = self.cut_off(name, n); self.inside = None
                        if not cut: break
                        was = self.st(LOCK) or self.st(COPIES, 4); again = self.st(RESELECT); held += bool(was); self.t += 6 * HZ; self.select(0xB5, stay); getattr(self, first)(); at = (name, first, stay, n)
                        self.assertIn(self.tables(), ("new", "stock") if stay else ("stock",), at)
                        if first != "frame": self.assertEqual((self.st(FREED), self.st(LOCK), self.st(COPIES, 4)), (int(bool(was)), 0, 0), at)      # the frame hook does nothing while the tables are stock
                        t = self.tables(); self.frame(); self.second(); self.be(t, self.st(WHY_)); self.assertEqual(self.st(FREED), bool(was), at); self.assertLessEqual(self.st(RESELECT), again, at); self.assertIn(self.st(WHY_), (0,) if t == "new" else (5, 6) if stay else (7,), at)
                        self.copy(0x138, 1); self.copy(0xB5); self.be("new", 0); self.copy(video=0); self.be("stock", 7)
        self.assertGreater(held, 1000 // STEP)

    def test_time_of_the_break(self):
        """Only a break of more than 5 s counts, also when the clock begins again; in a running camera a lock or a copy is never cleared by it."""
        for dt, want in ((5 * HZ, 0), (5 * HZ + 1, 1), (-90 * HZ, 1), (3600 * HZ, 1)):
            for f in (self.frame, self.second, self.copy):
                self.setUp(); self.copy(0x138, 1); self.copy(0xB5); self.u.mem_write(ST + LOCK, b"\1"); self.u.mem_write(ST + COPIES, b"\1"); self.t += dt; f(); self.assertEqual((self.st(FREED), self.st(LOCK), self.st(COPIES, 4)), (want, 1 - want, 1 - want), (dt, f))
        self.setUp(); self.copy(0x138, 1); self.copy(0xB5); self.u.mem_write(ST + COPIES, b"\1")
        for _ in range(2): self.t += 4 * HZ; self.second(); self.assertEqual(self.st(COPIES, 4), 1)                                 # the check renews the time
        self.setUp(); self.copy(0x138, 1); self.copy(0xB5); a, o, _ = self.words[25]; self.u.mem_write(a, struct.pack("<Q", o)); self.frame(); self.assertEqual(self.tables(), (37, 1))
        self.t += 9 * HZ; self.frame(); self.be("stock", 5); self.assertEqual(self.st(RESELECT), 0)                                 # P09 loaded again while it was off: before the first frame
        # another one comes in while the first is still at it, anywhere, and takes the lock itself: never two at once, never a mixed set
        def left(): self.copy(0x138, 1); self.copy(0xB5); self.u.mem_write(ST + LOCK, b"\1"); self.u.mem_write(ST + COPIES, b"\1"); self.select(0xCB); self.t += 9 * HZ
        for name in ("hook_restore", "k60_check", "hook_copy1"):
            for cutin in (self.nested("hook_copy2", "hook_restore", quality=0xCB), self.nested("k60_check"), self.nested("hook_restore")):
                n = self.everywhere(name, left, cutin, lambda n: self.be("stock", 7), inside=(lambda: self.select(0xCB)) if name == "hook_copy1" else None, step=STEP); self.assertGreater(n, 100)
        def holds():                                  # the second one is itself interrupted while it holds the lock: the first must not take it away
            self.run_("k60_check", cutin="in"); self.u.mem_write(ST + LOCK, b"\1"); self.u.mem_write(ST + COPIES, b"\2")
        for n in range(1, 40):
            self.setUp(); left(); self.run_("k60_check", n, holds)
            if self.st(COPIES, 4) == 2: self.assertEqual(self.st(LOCK), 1, n)
            self.setUp(); left(); self.u.mem_write(ST + LOCK, b"\0"); self.u.mem_write(ON, b"\0"); [self.u.mem_write(a, struct.pack("<Q", o)) for a, o, _ in self.words]      # only a copy was left over, the lock is free for the second one
            if self.run_("k60_check", n, holds): self.assertEqual(self.st(LOCK), 1, n)

    def test_our_code_was_changed(self):
        """mem=bad: the tables are not applied again, even if the row is switched ON once more; going back stays possible."""
        self.copy(0x138, 1); self.copy(0xB5); self.be("new", 0); self.u.mem_write(MEM, b"\1"); self.copy(); self.be("new", 0); self.copy(0xCB); self.be("stock", 7); self.order.clear()
        for on in (1, 0): self.u.mem_write(SETTING, bytes([on])); self.copy(0xB5); self.be("stock", 8); self.copy(); self.be("stock", 8); self.second(); self.copy(video=0); self.copy(video=1); self.be("stock", 8); self.copy(0xCB)
        self.assertEqual(self.order, []); self.u.mem_write(MEM, b"\0"); self.u.mem_write(SETTING, b"\1"); self.copy(0xB5); self.be("new", 0)

    def test_recording_starts_anywhere(self):
        """Looked at again right before the first word: only a recording that starts within these few instructions meets a change, and then a whole one."""
        for sel, before, names in ((0xB5, 0x138, ("hook_copy1",)), (0xCB, 0xB5, ("hook_copy1", "hook_restore", "k60_check"))):
            for name in names:
                met = []
                def setup():
                    self.copy(0x138, 1); self.copy(before) if before != 0x138 else None; self.late_rec = 0
                    if name != "hook_copy1": self.select(sel)
                def after(n):
                    self.assertIn(self.tables(), ("new", "stock"), n); self.assertEqual(self.tables() == "new", self.st(WHY_) == 0, n); self.assertEqual(self.st(LATE, 4), int(name == "hook_restore" and self.tables() == "stock"), n); self.late_rec == 38 and met.append(n); self.rec(0); self.frame(); self.frame(); self.second(); self.be("stock", 6 if sel == 0xB5 and self.st(PREV) and self.tables() == "stock" else 7) if self.tables() == "stock" else self.be("new", 0)
                    if sel == 0xCB: self.assertEqual(self.tables(), "stock")
                self.everywhere(name, setup, lambda: (self.rec(1), self.u.mem_write(REC, b"\1")), after, inside=(lambda: self.select(sel)) if name == "hook_copy1" else None, step=STEP)
                self.assertLess(len(met), 25 // STEP + 2, (name, met)); STEP == 1 and self.assertTrue(met)

    def test_foreign_word(self):
        """A word somebody else has changed since is left alone, the other 37 go back."""
        self.copy(0x138, 1); self.copy(0xB5); a = self.words[5][0]; self.u.mem_write(a, struct.pack("<Q", 0x1234)); self.copy(0xCB)
        self.assertEqual([int.from_bytes(self.u.mem_read(x, 8), "little") for x, _, _ in self.words], [0x1234 if x == a else o for x, o, _ in self.words]); self.assertEqual(self.u.mem_read(ON, 1)[0], 0)

    def test_once_a_second(self):
        self.second(); self.be("stock", 7); self.assertEqual(self.st(SEEN), 1)
        def told(): r = self.u.mem_read(SAVED, 1)[0] == 0; self.u.mem_write(SAVED, b"\1"); return r
        self.assertTrue(told()); self.second(); self.assertFalse(told()); self.copy(0xB5, 1); self.second(); self.assertTrue(told())
        self.rec(1); self.copy(0x138); self.copy(0xB5); self.second(); self.assertTrue(told()); self.second(); self.assertFalse(told()); self.rec(0); self.frame()        # there and back during a recording
        self.select(0x138); self.second(); self.be("stock", 7); self.assertEqual(self.st(RESELECT), 1); self.assertTrue(told())       # without a settings copy: too late, say so
        self.copy(); self.assertEqual(self.st(RESELECT), 1); self.copy(0x139); self.assertEqual(self.st(RESELECT), 0); self.copy(0xB5); self.be("new", 0)
        self.select(0x138); self.frame(); self.be("stock", 7); self.assertEqual(self.st(RESELECT), 0)                                 # the next frame is quicker
        self.select(0xB5); self.second(); self.be("stock", 6); self.copy(); self.be("stock", 6)
        self.copy(0x138); self.copy(0xB5); a = self.words[25][0]; self.u.mem_write(a, struct.pack("<Q", self.words[25][1])); self.frame(); self.second(); self.be("stock", 5)   # P09 loaded again
        self.assertEqual(self.st(RESELECT), 1); self.copy(); self.be("stock", 6); self.copy(0x138); self.assertEqual(self.st(RESELECT), 0); self.copy(0xB5); self.be("new", 0)

    def test_half_written_settings(self):
        """During a settings copy the other two do nothing, whatever they read."""
        self.copy(0xB5, 1)
        def inside():
            self.select(0, 0); keep = [self.x(n) for n in REGS]; sp = self.u.reg_read(A.UC_ARM64_REG_SP)
            for n in ("hook_restore", "k60_check"):
                s = self.fork(); s(n); self.assertEqual(self.tables(), "new")
            self.select(0xB5, 1)
        self.inside = inside; self.run_("hook_copy2"); self.be("new", 0)

    def fork(self):
        """Another CPU: the same memory, own registers. Unicorn does not run inside its own hook on the same instance."""
        u = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM); parent = self.u
        def page(_, __, a, n, *___): u.mem_map(a & ~0xFFF, 0x1000); u.mem_write(a & ~0xFFF, bytes(parent.mem_read(a & ~0xFFF, 0x1000))); return True
        u.hook_add(unicorn.UC_HOOK_MEM_UNMAPPED, page); wrote = []
        u.hook_add(unicorn.UC_HOOK_INSN, lambda uc, reg, *_: (uc.reg_write(reg, self.t), True)[1], None, 1, 0, A.UC_ARM64_INS_MRS)
        u.hook_add(unicorn.UC_HOOK_MEM_WRITE, lambda _, __, a, n, v, ___: wrote.append((a, n, v)))
        def run(name):
            u.reg_write(A.UC_ARM64_REG_SP, STACK - 0x4000); u.reg_write(A.UC_ARM64_REG_X30, RET); u.emu_start(self.sym[name], RET, count=60000)
            for a, n, v in wrote: parent.mem_write(a, (v & (1 << 8 * n) - 1).to_bytes(n, "little"))
        return run

    def test_random(self):
        """Any order of choices, recordings, photos, frames and passes, one cutting into another after any instruction."""
        R = random.Random(5); steps = int(os.environ.get("K60_STEPS", 3000)); c = dict.fromkeys(("new", "cut", "lost"), 0); want = lambda: self.q == 0xB5 and self.v and not self.lc
        self.q, self.v, self.lc, self.set, running = 0x138, 0, 0, 1, False
        def change(copy=True):
            if copy or R.random() < .3:
                self.q = R.choice([0xB5, 0xB5, 0xB5, 0xCB, 0x138, 0xB9]); self.v = int(R.random() < .75); self.lc = int(R.random() < .15)
            self.select(self.q, self.v); self.u.mem_write(LC, bytes([self.lc])); self.u.mem_write(FAN, bytes([R.randrange(7)]))
        def frame(call):
            nonlocal running; call(); running = want() and self.tables() == "stock"        # this frame was set up with stock tables
        def copy(call): self.inside = change; call(); self.inside = None
        for i in range(steps):
            k = R.choice(("copy", "copy", "copy", "frame", "frame", "second", "rec", "rec", "photo", "row", "quiet", "lose")); before = self.tables(); was = running and want(); byte = self.u.mem_read(REC, 1)[0]
            if k == "rec": self.rec(R.random() < .3)
            elif k == "photo": self.u.mem_write(PICTURES, bytes(256)); R.random() < .15 and self.u.mem_write(PICTURES + R.randrange(256), b"\2")
            elif k == "row": self.u.mem_write(SETTING, bytes([R.random() < .85]))
            elif k == "quiet": R.random() < .2 and change(False)
            elif k == "lose":
                if before == "new" and not self.now and not self.u.mem_read(REC, 1)[0]:
                    for a, o, _ in self.words[24:28]: self.u.mem_write(a, struct.pack("<Q", o))
                    self.second(); c["lost"] += 1; self.assertEqual(self.tables(), "stock"); continue
            else:
                other = R.choice(("hook_copy2", "hook_restore", "k60_check")); name = {"copy": "hook_copy1", "frame": "hook_restore", "second": "k60_check"}[k]; cutin = None
                if R.random() < .5:
                    def cutin():
                        c["cut"] += 1; keep = self.inside; self.inside = change if other == "hook_copy2" else None; self.run_(other, cutin="in"); self.inside = keep
                call = lambda: self.run_(name, R.randrange(1, 1400) if cutin else None, cutin)
                {"copy": copy, "frame": frame, "second": lambda f: f()}[k](call)
                if self.tables() == "new" and not self.now and not byte: self.assertTrue(want(), i)
            t = self.tables(); self.assertIn(t, ("new", "stock"), i); self.assertEqual(int.from_bytes(self.u.mem_read(ON, 4), "little"), t == "new"); self.assertEqual((self.st(LOCK), self.st(AGAIN), self.st(COPIES, 4)), (0, 0, 0))
            if t == "new" and before == "stock": c["new"] += 1; self.assertTrue(want() and self.set); self.assertFalse(was and k != "copy", i)
        self.assertGreater(min(*c.values(), 10 * self.st(LATE, 4)), 5, c)
        if "K60_STEPS" in os.environ: print(steps, "steps", c, "restored", self.st(RESTORED, 4), "at the second point", self.st(LATE, 4), "changes during a recording", self.st(RECSET, 4))


@unittest.skipUnless(JOINED, "video60.S is not part of video.S here")
class Joined(Switch):
    """All of the above with the code as it is in S9KVID.DAT, then its way in: the 1 Hz hook and the start routine."""
    code = lambda: video_blob.blob("normal")

    def test_through_the_1_hz_hook(self):
        u, on = self.u, 0x11CAABE34; page = 0x11E5C0000; self.free = range(page, page + 0x1000)
        def pass_():
            for n in REGS: self.setx(n, 0x100 + n)
            u.mem_write(page, struct.pack("<I", 1)); u.reg_write(A.UC_ARM64_REG_SP, STACK); u.emu_start(self.sym["hook_sched"], on, count=100000)      # a job is busy: nothing else to do
            self.assertEqual((u.reg_read(A.UC_ARM64_REG_PC), u.reg_read(A.UC_ARM64_REG_SP)), (on, STACK - 0x50)); self.assertEqual([self.x(n) for n in REGS if not 9 <= n <= 17], [0x100 + n for n in REGS if not 9 <= n <= 17])
        a, o, _ = self.words[25]; self.copy(0x138, 1); self.copy(0xB5); u.mem_write(a, struct.pack("<Q", o)); pass_(); self.assertEqual(self.st(WHY_), 0)     # video part not marked as loaded: nothing
        u.mem_write(0x11C339106, b"\1"); pass_(); self.be("stock", 5); self.copy(0x138); self.copy(0xB5); self.be("new", 0); pass_(); self.be("new", 0); self.assertEqual(u.mem_read(page + 0x3C, 1)[0], 0)
        x = self.sym["t_state"]; b = u.mem_read(x, 1); u.mem_write(x, bytes([b[0] ^ 1])); pass_(); self.assertEqual((u.mem_read(page + 0x3C, 1)[0], u.mem_read(SETTING, 1)[0]), (1, 0)); u.mem_write(x, bytes(b))      # code damaged: OFF,
        self.be("new", 0); self.select(0x138); pass_(); self.be("stock", 7); self.copy(0xB5); self.be("stock", 8)                      # what is in place still goes back, nothing is applied again
        self.copy(0x138); u.mem_write(SETTING, b"\1"); pass_(); self.copy(0xB5); self.be("stock", 8); pass_(); self.be("stock", 8)     # not even with the row ON again

    def test_start_routine(self):
        """Looks at all 38 words, writes none; the three hooks go in with the others."""
        import test_video_load as tl
        c = tl.Load("test_loads"); c.setUp(); c.file = bv.pack(); hk = v60.hooks(self.sym); c.mem |= {a: o for a, o, _ in (*v60.WORDS, *hk)}
        self.assertEqual(c.go(), (0, 0)); self.assertEqual([c.now(a) for a, _, _ in hk], [n for _, _, n in hk]); self.assertEqual([c.now(a) for a, _, _ in v60.WORDS], [o for _, o, _ in v60.WORDS]); self.assertEqual(c.now(SETTING & ~7) >> 32, 0x10101)       # saved as ON: the byte is set, no table is written
        self.assertEqual([a for a, _ in c.writes if a in {a for a, _, _ in v60.WORDS}], [])
        for a, o, _ in v60.WORDS[::4 if STEP > 1 else 1] + (v60.WORDS[-1],) + tuple(hk):
            c.mem[a] = o ^ 1 << 40; self.assertEqual(c.go(), (0, 5), hex(a)); c.mem[a] = o; self.assertEqual([c.now(x) for x, y, _ in hk if x != a], [y for x, y, _ in hk if x != a]); self.assertNotIn(0x11CAABE30, [x for x, _ in c.writes])


if __name__ == "__main__": unittest.main()
