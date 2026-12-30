# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Loading of the video part: the real card/S9AUTO.BIN and start routine on an emulated CPU, with a small stand-in for the
camera code (video_blob.py is not needed). Whatever goes wrong, the hooks must be stock and the photo menu loaded.
The last class checks how s9kit.py treats a camera with the video part loaded. Assembling needs binutils (CROSS)."""
import random, shutil, struct, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(ROOT), str(ROOT / "build"), str(ROOT / "tests")]
import build_video as bv, s9kit, test_card as tc, test_menu as tm
unicorn, A = tc.unicorn, getattr(tc, "A", None)

(SCHED, S0), (LIVE, S1), (FRAME, S2) = s9kit.VIDEO_HOOKS; STOCK = dict(s9kit.VIDEO_HOOKS); CALLS = dict(s9kit.VIDEO_HOOKS_60P)
K60 = {a: o for a, o, _ in (*bv.v60.WORDS, *bv.v60.hooks(dict.fromkeys(bv.v60.CALLS, bv.BLOB)))}       # only the file on the card looks at these
MEM, END, STATE, RECORDING = bv.BLOB, 0x11E676000, 0x11C339100, 0x116AEA800
LOADED = 1 << 48; ROW5 = 0x11EA07450                # the last menu item: our row number there = the owner can see the two rows
def cfg(g, h, photo=0): return struct.pack("<4sII4B", b"S9KC", photo, photo ^ 0xFFFFFFFF, g, h, g ^ 255, h ^ 255)
INIT = [(0x30, 0x16AEA800), (0x34, 1), (0xFE8, 0xFFFFFFFF)]
TOOLS = shutil.which(bv.CROSS + "as")


def stand_in(kind="normal"):
    code = random.Random(1).randbytes(0x1C0); init = b"".join(struct.pack("<2I", *x) for x in INIT); b = code + init + b"end!"
    sym = dict(hook_sched=MEM, hook_live=MEM + 0x44, hook_frame=MEM + 0x88, blob_end=MEM + len(b), ctl_init=MEM + 0x1C0, ctl_init_end=MEM + 0x1C0 + len(init))
    if kind == "check": del sym["hook_live"], sym["hook_frame"]
    return b, sym


def noise():
    """Power-up noise: ones, some words with up to 15 zeros."""
    r = random.Random(2); b = bytearray(b"\xff" * (END - MEM))
    for o in [0, len(b) - 8, *(8 * r.randrange(len(b) // 8) for _ in range(500))]: struct.pack_into("<Q", b, o, (1 << 64) - 1 & ~sum(1 << i for i in r.sample(range(64), 15)))
    return bytes(b)


NOISE = noise(); OURS = b"\xa5" * (bv.MARK - MEM) + b"S9KV\1\0\0\0" + b"\xa5" * (END - bv.MARK - 8)   # left over from an earlier load
FILES = {k: bv.pack(k, stand_in(k)) for k in bv.KINDS} if TOOLS else {}


@unittest.skipUnless(unicorn and TOOLS, "needs unicorn and binutils for aarch64")
class Load(unittest.TestCase):
    def setUp(self):
        self.p = tc.Card("test_loads"); self.p.setUp(); self.file = FILES["normal"]; self.photo = self.p.dat; self.ram = OURS
        self.mem = {**self.p.mem, **STOCK, **bv.STOCK, **K60, RECORDING: 0}; self.while_waiting = lambda: None
        self.cfg = cfg(1, 1); self.cfg_fails = []     # results of the start routine's first looks at S9KIT.CFG
        self.on_read = lambda name: None; self.done = False

    def go(self, late=None, fail=None, stuck=False, keep=None, phase=2, ctx=1, alloc=tc.BUF):
        """late: {address: looks until it is stock}. fail: number of the write that has no effect (stuck: nor any later one there).
        keep: memory of an earlier run. Returns (photo result, video result)."""
        u = self.u = self.p.u = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM); self.log = []; self.writes = []; self.switched = []; mem = dict(self.mem); ram = self.ram
        if keep: ram = bytes(keep.mem_read(MEM, END - MEM)); mem = {a: struct.unpack("<Q", keep.mem_read(a, 8))[0] for a in mem}
        fns = tc.READ, tc.ALLOC, tc.FREE, tc.DELAY
        for a in (tc.BODY, tc.BUF, tc.STACK, tc.RET): u.mem_map(a, 0x2000)
        u.mem_map(MEM, END - MEM); u.mem_write(MEM, ram)
        for p in {a & ~0xFFF for a in [*mem, *(a + 7 for a in mem), *fns]}: u.mem_map(p, 0x1000)
        for a, v in mem.items(): u.mem_write(a, struct.pack("<Q", v))
        late = {a: list(v) if isinstance(v, tuple) else [v, 0] for a, v in (late or {}).items()}
        for a, (_, v) in late.items(): u.mem_write(a, struct.pack("<Q", v))
        u.mem_write(tc.BODY, (ROOT / "card" / "S9AUTO.BIN").read_bytes())
        reg = lambda n: u.reg_read(getattr(A, f"UC_ARM64_REG_{n}")); put = lambda n, v: u.reg_write(getattr(A, f"UC_ARM64_REG_{n}"), v)
        def stock(_, a, *__):
            if self.done: return                      # the menu at work afterwards: Card.menu() plays them
            r = 0
            if a == tc.ALLOC: self.log.append("alloc"); r = alloc
            elif a == tc.FREE: self.log.append("free")
            elif a == tc.READ:
                name = bytes(u.mem_read(reg("X0"), 14)).split(b"\0")[0].decode()[3:]; self.log.append(name)
                if name == "S9KVID.DAT": self.assertEqual((reg("X1"), reg("W2")), (bv.FILE, bv.LIMIT))
                mine = name == "S9KIT.CFG" and "S9KVID.DAT" in self.log; self.assertLessEqual(reg("X1") + reg("W2"), tc.STACK + 0x1800 if mine else END)
                if mine: self.assertEqual((reg("X1"), reg("W2")), (reg("SP") + 0x60, 0x20))      # the frame ends at + 0x80
                self.on_read(name); d = ({"S9KIT.DAT": self.photo, "S9KVID.DAT": self.file, "S9KIT.CFG": self.cfg}.get(name) or b"")[:reg("W2")]
                if mine and self.cfg_fails: d = self.cfg_fails.pop(0)
                if isinstance(d, int): r = d
                else: u.mem_write(reg("X1"), d); r = len(d) or 0x8000000F
            else:
                self.log.append(reg("W0")); self.while_waiting()
                for x in list(late):
                    late[x][0] -= 1
                    if late[x][0] <= 0: u.mem_write(x, struct.pack("<Q", self.mem[x])); del late[x]
            for n in range(18): put(f"X{n}", 0xDEAD0000 + n)          # a stock function may change all of these
            put("X0", r); put("PC", reg("X30"))
        for a in fns: u.hook_add(unicorn.UC_HOOK_CODE, stock, begin=a, end=a)
        lost = {}
        def wrote(_, __, a, n, v, ___):
            if a < 0x100000000: return
            self.writes.append((a, n)); a == STATE + 4 and self.switched.append(v)
            if len(self.writes) - 1 == fail or stuck and a in lost: lost[a] = u.mem_read(a, n)
            else: lost.pop(a, None)
        def read(_, __, a, n, *___):                                  # the store had no effect: every later look sees the old value
            for x, b in lost.items(): u.mem_write(x, bytes(b))
        u.hook_add(unicorn.UC_HOOK_MEM_WRITE, wrote)
        if fail is not None: a, n = self.good[fail]; u.hook_add(unicorn.UC_HOOK_MEM_READ, read, begin=a & ~7, end=a | 7)
        for o in range(0, len(self.file or b"") - 3, 4):              # ic ialluis in the start routine
            if self.file[o:o + 4] == b"\x1f\x71\x08\xd5": u.hook_add(unicorn.UC_HOOK_CODE, lambda *_: self.writes.append(("sync", 0)), begin=bv.FILE + o, end=bv.FILE + o)
        for n in range(19, 29): put(f"X{n}", n)
        put("SP", tc.STACK + 0x1800); put("X29", 29); put("X30", tc.RET); put("W0", phase); put("X1", ctx); u.emu_start(tc.BODY + 16, tc.RET, count=20_000_000)
        for x, b in lost.items(): u.mem_write(x, bytes(b))
        self.assertEqual([reg(f"X{n}") for n in range(19, 29)] + [reg("X29"), reg("SP"), reg("PC")], [*range(19, 29), 29, tc.STACK + 0x1800, tc.RET])
        return reg("W0"), reg("W1")

    def now(self, a): return struct.unpack("<Q", self.u.mem_read(a, 8))[0]
    def menu(self):
        """The photo menu is complete; the three bytes of the video part are looked at elsewhere."""
        if not self.photo: self.assertEqual(self.now(STATE) & 0xFFFFFF, 0); return
        v = self.now(STATE); self.u.mem_write(STATE, struct.pack("<Q", v & ~s9kit.VIDEO_BITS)); self.p.loaded(); self.u.mem_write(STATE, struct.pack("<Q", v))

    def loaded(self, kind="normal", on=(1, 1)):
        b, sym = stand_in(kind); self.menu(); self.assertEqual(self.now(STATE) >> 32, 1 << 16 | on[0] | on[1] << 8)
        self.assertEqual(bytes(self.u.mem_read(MEM, len(b))), b)
        want = {n: MEM + o for n, o in ((SCHED, 0), (LIVE, 0x44), (FRAME, 0x88))}
        for a, old in STOCK.items():
            v = self.now(a)
            if a != SCHED and kind == "check": self.assertEqual(v, old); continue
            self.assertEqual(v >> 32, old >> 32); w = v & 0xFFFFFFFF; self.assertEqual(w >> 26, 5); self.assertEqual(a + ((w & 0x3FFFFFF ^ 1 << 25) - (1 << 25)) * 4, want[a])
        page = bytearray(0xFF0)
        for o, v in INIT: struct.pack_into("<I", page, o, v)
        self.assertEqual(bytes(self.u.mem_read(bv.CTL, 0x1000)), bytes(page) + b"S9KV\1\0\0\0" + bytes(self.u.mem_read(bv.MARK + 8, 8)))

    def stock(self, but=()):
        """Hooks and video bytes at stock, menu loaded."""
        self.menu(); self.assertEqual(self.now(STATE), 0)
        for a, v in STOCK.items():
            if a not in but: self.assertEqual(self.now(a), v, hex(a))

    def test_loads(self):
        menu = self.photo
        for ram in (NOISE, OURS):
            for photo, r in ((menu, 0), (None, 4)):
                self.setUp(); self.ram, self.photo = ram, photo; self.assertEqual(self.go(), (r, 0)); self.loaded(on=(int(r == 0),) * 2); self.assertEqual(self.log[self.log.index("S9KVID.DAT") + 1:], ["S9KIT.CFG"] * (r == 0) + [1000])
        w = [a for a, _ in self.writes]; i = [w.index(a) for a in (SCHED, LIVE, FRAME)]; self.assertEqual(i, [i[0], i[0] + 1, i[0] + 2])
        self.assertEqual(w[i[0] - 1], "sync"); self.assertEqual(w[i[2] + 1:], ["sync", STATE + 4])      # synced before and after, switched on last, with one store
        self.setUp(); self.ram = NOISE; self.go(); mine = [x for x in self.writes if x[0] != "sync"][self.p.total + 1:]      # nothing outside the allowed places
        for a, n in mine:
            self.assertTrue(MEM <= a < END or (a, n) in [(x, 8) for x in STOCK] + [(STATE + 4, 4)], hex(a)); self.assertFalse(bv.FILE <= a < bv.CTL)

    def test_saved_settings(self):
        """Gyro log and 3K 60p as the menu saved them; without a valid file both OFF."""
        good = cfg(1, 1); looks = lambda n: ["S9KVID.DAT", *["S9KIT.CFG", 100] * (n - 1), "S9KIT.CFG", 1000]; flip = lambda i, x: good[:i] + bytes([good[i] ^ x]) + good[i + 1:]
        def go(want, n): self.assertEqual(self.go(), (0, 0)); self.loaded(on=want); i = self.log.index("S9KVID.DAT"); self.assertEqual(self.log[i:], looks(n))
        for k in FILES:
            self.file = FILES[k]
            for on in ((0, 0), (0, 1), (1, 0), (1, 1)): self.cfg = cfg(*on); self.assertEqual(self.go(), (0, 0)); self.loaded(k, on)
        self.setUp(); self.cfg = good[:8] + b"\0" + good[9:]; self.assertEqual(self.go(), (0, 0)); self.assertEqual(self.now(STATE) >> 32, 0x10101); self.setUp()       # photo part damaged: these two are still right
        for bad in (None, b"", good[:15], good + b"x", good * 2, bytes(16), b"\xff" * 16, good[:12] + bytes(4), good[:12] + b"\xff" * 4, *(flip(i, x) for i in (0, 3) for x in (1, 32)), *(flip(i, x) for i in range(12, 16) for x in (1, 2, 128)),
                    good[:12] + bytes((2, 1, 253, 254)), good[:12] + bytes((1, 2, 254, 253)), good[:12] + bytes((255, 255, 0, 0))): self.cfg = bad; go((0, 0), 3)
        self.cfg = good
        for x in (0x8000000F, 0x80000012, 0xFFFFFFFF, b"\0" * 9, good[:15], bytes(16)):
            for n in range(5): self.cfg_fails = [x] * n; go((1, 1) if n < 3 else (0, 0), min(n + 1, 3))

    def test_no_rows_no_settings(self):
        """Without the five menu rows the owner could neither see nor change the two settings: both OFF, and the file stays as it is."""
        off = lambda r: (self.assertEqual(self.go(), r), self.loaded(on=(0, 0)), self.assertNotIn("S9KIT.CFG", self.log[self.log.index("S9KVID.DAT"):]))
        good = self.photo; self.photo = None; off((4, 0))                                                                # no S9KIT.DAT
        self.photo = good; self.mem[tc.SCREEN] = 0x1002 << 16; r = self.go(); self.assertEqual((r, self.now(STATE) >> 32, self.now(ROW5) & 0xFFFF), ((6, 0), 0x10000, 0x4F)); self.mem[tc.SCREEN] = 0      # the camera's menu is open all the time
        self.photo = None
        for v, on in ((0x305, 1), (0x304, 0), (0x10305, 1), (0xFFFF, 0)): self.mem[ROW5] = v; self.assertEqual(self.go(), (4, 0)); self.assertEqual(self.now(STATE) >> 32, 0x10000 | on * 0x101)      # menu of an earlier start, or of a version with three rows

    def test_state_bytes_in_use(self):
        """The four bytes of the video part are written only if they were empty."""
        for v in (1, 1 << 8, 1 << 16, 1 << 24, 0x11223344):
            self.setUp(); self.photo = None; self.mem[STATE] = v << 32; self.assertEqual(self.go(), (4, 5)); self.assertEqual({a: self.now(a) for a in STOCK} | {STATE: self.now(STATE)}, STOCK | {STATE: v << 32}); self.assertFalse({*STOCK, STATE + 4} & {a for a, _ in self.writes})
            self.setUp(); self.mem[STATE] = v << 32; self.assertEqual(self.go(), (6, 5)); self.assertEqual(self.now(STATE), v << 32)

    def test_waits_for_a_save(self):
        """The menu is saving a photo setting: the file is not read while it may be half there. Not for ever: a save that failed leaves its mark."""
        for o in (1, 2):                              # state bytes + 17, + 18
            for n, first in ((1, 1), (7, 1), (60, 1), (61, 1), (9999, 1), (5, 0)):      # first 0: the save begins right after a look that failed
                self.setUp(); good = self.cfg; left = [n]; flag = lambda v: self.u.mem_write(STATE + 16 + o, bytes([v]))
                def begins(): flag(1); self.cfg = good if n > 60 else good[:5]
                def on_read(name):
                    if name == "S9KVID.DAT" and first: begins()
                    if name == "S9KIT.CFG" and "S9KVID.DAT" in self.log: self.log.append(self.cfg == good)
                def waiting():
                    if self.log[-1] == 100 and not first: begins()
                    if self.log[-1] == 50: left[0] -= 1
                    if left[0] == 0 and self.log[-1] == 50: flag(0); self.cfg = good
                self.on_read, self.while_waiting = on_read, waiting
                if not first: self.cfg_fails = [0x8000000F]
                self.assertEqual(self.go(), (0, 0)); flag(0); self.loaded(); self.assertEqual(self.log[self.log.index("S9KVID.DAT") + 1:], ([] if first else ["S9KIT.CFG", True, 100]) + [50] * min(n, 60) + ["S9KIT.CFG", True, 1000])

    def test_check_build(self): self.file = FILES["check"]; self.assertEqual(self.go(), (0, 0)); self.loaded("check"); self.assertFalse({LIVE, FRAME} & {a for a, _ in self.writes})
    def test_no_memory_for_the_menu(self): self.p.dat = self.photo = None; self.assertEqual(self.go(alloc=0), (3, 0)); self.loaded(on=(0, 0))
    def test_not_our_turn(self):
        for kw in (dict(phase=1), dict(phase=0), dict(ctx=0)): self.assertEqual(self.go(**kw), (1, 1)); self.assertEqual((self.log, self.writes), ([], []))

    def test_bad_file(self):
        good = self.file; flip = lambda i: good[:i] + bytes([good[i] ^ 1]) + good[i + 1:]
        for d in (None, b"\0", good[:0x20], good[:0x21], good[:-1], good[:-8], good + bytes(8), good + bytes(bv.LIMIT), *map(flip, range(0x10)), flip(0x20), flip(len(good) // 2), flip(len(good) - 1), bytes(0x3000), self.photo):
            self.file = d; self.assertEqual(self.go(), (0, 4)); self.stock()
        self.assertEqual(self.log[-1], "S9KVID.DAT")

    def test_any_foreign_word_stops_it(self):
        words = [SCHED, LIVE, FRAME, *(a for a, _ in s9kit.menu_pack()["anchors"]), *bv.STOCK]
        for photo in (self.photo, None):
            for a in words if photo else words[:3]:
                self.setUp(); self.photo = photo; self.mem[a] ^= 1 << 40; r = self.go(); early = a in (SCHED, LIVE)
                if a in dict(s9kit.menu_pack()["anchors"]): self.assertEqual(r, (6, 5)); self.assertEqual({x: self.now(x) for x in STOCK}, STOCK); self.assertEqual(self.now(STATE), 0); continue
                self.assertEqual(r, (0 if photo else 4, 2 if early else 5), hex(a)); self.stock(but=(a,)); self.assertEqual("S9KVID.DAT" in self.log, not early)
                if not early: self.assertEqual(self.log[self.log.index("S9KVID.DAT") + 1:], ["S9KIT.CFG"] * bool(photo) + [50] * 200)

    def test_late_and_never(self):
        for photo, r in ((self.photo, 0), (None, 4)):
            self.setUp(); self.photo = photo
            self.assertEqual(self.go(late={FRAME: 60}), (r, 0)); self.loaded(on=(int(r == 0),) * 2); self.assertEqual(self.log[-1], 1000); self.assertGreater(self.log.count(50), 50)
            self.assertEqual(self.go(late={FRAME: 9999}), (r, 5)); self.stock(but=(FRAME,)); self.assertEqual(self.now(FRAME), 0)
        for a in (0x11CBE9810, 0x11C96D630, 0x11C400000): self.assertEqual(self.go(late={a: (5, 1)}), (4, 0)); self.loaded(on=(0, 0))      # wrong for a while

    def test_waits_for_the_end_of_a_recording(self):
        self.assertEqual(self.go(late={RECORDING: (7, 1)}), (0, 0)); self.loaded(); self.assertEqual(self.log[-7:], [50] * 6 + [1000])
        self.assertEqual(self.go(late={RECORDING: (9999, 1)}), (0, 5)); self.stock()

    def test_memory_in_use(self):
        for o in (0, bv.FILE - MEM, bv.MARK - MEM, (END - MEM) // 2 & ~7, END - MEM - 8):
            for v in (0, 0xFFFF << 48 ^ (1 << 64) - 1, 0xFFFFFFFFFFFF0000, 0xF0F0F0F0FFFFFFFF, 0x5555FFFF5555FFFF):
                self.ram = NOISE[:o] + struct.pack("<Q", v) + NOISE[o + 8:]; self.assertEqual(self.go(), (0, 3)); self.stock(); self.assertNotIn("S9KVID.DAT", self.log)
                self.assertEqual(bytes(self.u.mem_read(MEM, END - MEM)), self.ram)
        self.ram = bytes(END - MEM); self.assertEqual(self.go(), (0, 3))

    def test_again(self):
        """Called a second time, after the power switch, and with only a part of the program loaded again."""
        self.go(); first = self.u; self.assertEqual(self.go(keep=first), (5, 2)); self.assertEqual([self.now(a) & 0xFC000000 for a in STOCK], [0x14000000] * 3); self.assertEqual(self.writes, [])
        stale = struct.unpack("<Q", first.mem_read(FRAME, 8))[0]; self.ram = bytes(first.mem_read(MEM, END - MEM)); self.mem[FRAME] = stale      # P06 is stock, P09 still has our hook
        self.assertEqual(self.go(), (0, 2)); self.stock(but=(FRAME,)); self.assertEqual(self.now(FRAME), stale)
        self.mem[FRAME] = S2; self.assertEqual(self.go(), (0, 0)); self.loaded()                                                   # all stock again, memory kept
        self.setUp(); self.ram = NOISE; good, self.file = self.file, None; self.go(); self.ram = bytes(self.u.mem_read(MEM, END - MEM)); self.file = good; self.assertEqual(self.go(), (0, 0)); self.loaded()

    def fails(self, picks, stuck=False):
        """Writes counted over the whole run; picks selects from those of the video part."""
        self.good = []; self.go(); self.good = self.writes; self.loaded(on=(int(self.photo is not None),) * 2); first = self.p.total + 1 if self.photo else 0
        for n in picks(range(first, len(self.good))):
            if self.good[n][0] == "sync": continue
            a = self.good[n][0]; r = self.go(fail=n, stuck=stuck); hooked = a in STOCK or a >> 12 == STATE >> 12
            self.assertEqual(r, (0 if self.photo else 4, 7 if hooked else 6), f"write {n} at {a:x}"); self.stock()
            if hooked: self.assertEqual(self.switched, ([0x10101 if self.photo else 0x10000] if a == STATE + 4 else []) + [0])         # never on before every hook was read back, then all three off
            if not hooked: self.assertFalse({x for x, _ in self.writes} & set(STOCK))

    def test_every_write_fails_once(self): self.photo = None; self.fails(lambda r: r)
    def test_last_writes_fail_with_the_menu_loaded(self): self.fails(lambda r: [*r][:1] + [*r][-9:])
    def test_words_that_never_change(self): self.photo = None; self.fails(lambda r: [*r][-9:], stuck=True)

    def test_file_damaged_in_memory_while_waiting(self):
        """The start routine checks its file again after the wait."""
        for o in (8, len(self.file) - 8):                             # its checksum, its last word
            self.while_waiting = lambda: self.log[-2] == "S9KIT.CFG" and self.u.mem_write(bv.FILE + o, b"bad")
            self.assertEqual(self.go(), (0, 6)); self.stock(); self.assertFalse(set(STOCK) & {a for a, _ in self.writes})

    def test_the_file_on_the_card(self):
        f = ROOT / "card" / "S9KVID.DAT"
        if not f.exists(): self.skipTest("card/S9KVID.DAT not built")
        self.file = f.read_bytes(); self.assertLessEqual(len(self.file), bv.LIMIT); self.assertEqual(struct.unpack_from("<I", self.file, 28)[0], 0, "a test build")
        self.assertEqual(self.go(), (0, 0)); self.menu(); off, n = struct.unpack_from("<2I", self.file, 0x14); self.assertEqual(bytes(self.u.mem_read(MEM, n)), self.file[off:off + n])


@unittest.skipUnless(TOOLS, "needs binutils for aarch64")
class File(unittest.TestCase):
    def test_layout(self):
        for k, d in FILES.items():
            m, n, h, fw, start, off, size, flags = struct.unpack_from("<4s7I", d); self.assertEqual((m, n, h, fw, start, flags), (b"S9KV", len(d) - 32, bv.fnv(d[32:]), 0x210, 32, bv.KINDS.index(k)))
            b = stand_in(k)[0]; self.assertEqual(d[off:off + len(b)], b); self.assertEqual(off % 8, 0); self.assertLess(off, 0x800)
        with self.assertRaises(AssertionError): bv.pack("normal", (bytes(0x3008), dict(stand_in()[1], blob_end=MEM + 0x3008)))
        with self.assertRaises(AssertionError): bv.pack("normal", stand_in("check"))
        b, sym = stand_in(); b = b[:-4] + struct.pack("<Q", 0x11CB23F34)                                        # calls something that is not compared
        with self.assertRaises(AssertionError): bv.pack("normal", (b, dict(sym, blob_end=MEM + len(b))))

    def test_words_and_ranges(self):
        words = [a for a in STOCK] + [a for a, _ in s9kit.menu_pack()["anchors"]] + list(bv.STOCK); self.assertEqual(len(set(words)), len(words))
        menu = {i["addr"] for i in s9kit.menu_pack()["items"]} | set(s9kit.menu_pack()["vars"]); self.assertFalse({a & ~7 for a in words} & menu)
        for n in s9kit.all_packs(): self.assertFalse({a & ~7 for a in words} & {i["addr"] for i in s9kit.load_pack(n)["items"]})
        for a in (SCHED, LIVE, MEM, END - 8): s9kit.check_addr(a)
        for a in (FRAME, MEM - 8, END, 0x11E5AA400, 0x10F825A60, 0x10F810000, 0x10F9163F8):
            with self.assertRaises(s9kit.Refuse): s9kit.check_addr(a)

    def test_stock_words_in_the_image(self):
        try: from image import q
        except Exception as e: self.skipTest(f"no firmware image: {e}")
        for a, v in {**STOCK, **bv.STOCK, **dict(s9kit.menu_pack()["anchors"])}.items(): self.assertEqual(q(a), v, hex(a))
        for a in STOCK: self.assertEqual(a % 8, 0)


class Cable(unittest.TestCase):
    """s9kit.py with the video part in the camera: it is reported, and nothing is written."""
    ON = {a: v & ~0xFFFFFFFF | bv.branch(a, MEM + 0x100 * n) for n, (a, v) in enumerate(STOCK.items())}
    ON60 = {a: n for a, _, n in bv.v60.hooks(dict.fromkeys(bv.v60.CALLS, MEM + 0x1000))}; ON |= ON60
    def cam(self, base, *more):
        m = dict(base) | STOCK | CALLS
        for x in more: m |= x
        return tm.Direct(m)
    def said(self, c): t = []; s9kit.video_status(c, t.append); s9kit.menu_status(c, t.append); s9kit.do_status(c, tm.SINGLES, t.append); return "\n".join(t)

    def test_status(self):
        S = tm.K["state"]
        for base, v, menu in ((tm.NEW, 0, "已装载。RAW 位深 12bit"), (tm.ALL_ON, 0x10101, "RAW 位深 14bit"), (tm.STOCK, 0, "menu      原厂")):
            for bits, word in ((0x10001, "陀螺仪记录 ON，全画幅 3K 60p OFF"), (0x10000, "陀螺仪记录 OFF，全画幅 3K 60p OFF"), (0x10101, "陀螺仪记录 ON，全画幅 3K 60p ON"), (0x10100, "陀螺仪记录 OFF，全画幅 3K 60p ON")):
                t = self.said(self.cam(base, self.ON, {S: v | bits << 32})); self.assertIn("video     已装载，" + word + "  ", t); self.assertEqual((t.count("陀螺仪记录"), t.count("60p")), (1, 1)); self.assertIn(menu, t); self.assertNotIn("混装", t)
            self.assertIn("video     已装载（内存检查版，不记录陀螺仪），全画幅 3K 60p ON", self.said(self.cam(base, self.ON60, {SCHED: self.ON[SCHED], S: v | 0x10101 << 32})))
            self.assertIn("video     未装", self.said(self.cam(base)))
            for x in ({SCHED: self.ON[SCHED]}, {FRAME: self.ON[FRAME]}, self.ON, {S: v | 1 << 48}, {S: v | 1 << 40}, *({**self.ON, a: CALLS[a], S: v | LOADED} for a in CALLS), *({a: self.ON[a]} for a in CALLS), {**self.ON, SCHED: S0, S: v | 0x10001 << 32}, {**self.ON, S: v | 1 << 32}): self.assertIn("video     只装了一部分", self.said(self.cam(base, x)))
            self.assertIn("video     有未知改动", self.said(self.cam(base, {LIVE: 5})))
            for a in CALLS:                           # another target, another instruction, the word beside it
                for x in (CALLS[a] ^ 1, CALLS[a] ^ 1 << 33, self.ON[a] ^ 1 << (0 if CALLS[a] >> 58 == 37 else 32), self.ON[a] ^ 1 << (63 if CALLS[a] >> 58 == 37 else 31)): self.assertIn("video     有未知改动", self.said(self.cam(base, {**self.ON, a: x, S: v | LOADED})))
        for bits in (0x20001, 0x100, 0x1000000, 0x2): self.assertIn("menu      有未知改动", self.said(self.cam(tm.NEW, self.ON, {S: bits << 32})))

    def test_nothing_is_restored_or_loaded(self):
        for base, v in ((tm.NEW, 0), (tm.ALL_ON, 0x10101), (tm.STOCK, 0)):
            for x in ({**self.ON, tm.K["state"]: v | 0x10001 << 32}, {SCHED: self.ON[SCHED]}, {FRAME: self.ON[FRAME]}, *({a: self.ON[a]} for a in CALLS), {tm.K["state"]: v | 1 << 40}, {tm.K["state"]: v | 1 << 48}):
                calls = [lambda c: s9kit.menu_restore(c, tm.quiet), lambda c: s9kit.do_restore(c, tm.SINGLES[:1], tm.quiet), lambda c: s9kit.do_load(c, tm.SINGLES[:1], "/nonexistent", tm.quiet)]
                for f in calls + ([lambda c: s9kit.menu_load(c, "/nonexistent", tm.quiet)] if base is tm.STOCK else []):
                    c = self.cam(base, x)
                    with self.assertRaises(s9kit.Refuse) as e: f(c)
                    self.assertIn("取出 SD 卡", str(e.exception)); self.assertEqual(c.ev, [])
        c = self.cam(tm.ALL_ON); s9kit.menu_restore(c, tm.quiet); self.assertEqual(c.mem, tm.STOCK | STOCK | CALLS)

    def test_hooks_are_the_ones_of_the_loader(self): self.assertEqual([(a, o) for a, o, _ in bv.v60.hooks(dict.fromkeys(bv.v60.CALLS, MEM))], list(s9kit.VIDEO_HOOKS_60P))


if __name__ == "__main__": unittest.main()
