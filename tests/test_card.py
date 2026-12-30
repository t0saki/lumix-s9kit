# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Runs card/S9AUTO.BIN on an emulated CPU against plain memory; the four stock functions it calls are played by Python."""
import struct, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(ROOT), str(ROOT / "build")]
import build_card, s9kit
try: import unicorn; from unicorn import arm64_const as A
except ImportError: unicorn = None

SCREEN, TABLE, PICTURES = 0x10FA3C510, 0x116527A30, 0x116832950
READ, ALLOC, FREE, DELAY = 0x11CB246A0, 0x11CA5EEE0, 0x11CA5EF00, 0x11C337B9C
WRITE_FILE, POST_JOB, MENU_COMMIT = 0x11CB245C0, 0x11CBE9810, 0x11C60E3C0
UIROW = 0x116527A20
BODY, BUF, STACK, RET = 0x200000, 0x300000, 0x400000, 0x500000
NO_CFG = ["cfg", 100, "cfg", 100, "cfg"]              # no settings file: three looks


class Files(unittest.TestCase):
    def test_files_are_current(self):
        self.assertEqual((ROOT / "card" / "S9KIT.DAT").read_bytes(), build_card.dat())
        b = (ROOT / "card" / "S9AUTO.BIN").read_bytes(); m, n, h, fw = struct.unpack_from("<4sIII", b)
        self.assertEqual((m, n, h, fw), (b"S9C1", len(b) - 16, build_card.fnv(b[16:]), 0x210)); self.assertLessEqual(n, 0x7E0)


@unittest.skipUnless(unicorn, "needs unicorn")
class Card(unittest.TestCase):
    def setUp(self):
        self.cfg = None; self.cfg_fails = []; self.job = False; self.k = s9kit.menu_pack(); self.dat = build_card.dat(); self.mem = {}
        for i in self.k["items"]: self.mem[i["addr"]] = i["old"]
        for a, v in self.k["anchors"]: self.mem[a] = v
        for a, (stock, _) in self.k["vars"].items(): self.mem[a] = stock
        self.mem.update({SCREEN: 0, TABLE: 0, PICTURES: 0, PICTURES + 0xF8: 0})
        y = self.k["sym"]; code = {i["addr"]: i["new"] for i in s9kit.part("code")}      # stock tables: our copies minus the packs
        for to, frm, n in ((0x11D848888, "brk", 144), (0x11E5771D8, "chroma", 256), (0x11E5772D8, "luma", 256)):
            for o in range(0, n, 8): self.mem[to + o] = code.get(y[frm] + o, 0)
        self.single = {n: s9kit.load_pack(n)["items"] for n in ("bracket", "jpegfix")}
        for its in self.single.values():
            for i in its: self.assertEqual(self.mem[i["addr"]], i["new"]); self.mem[i["addr"]] = i["old"]

    def go(self, phase=2, ctx=1, late=None, alloc=BUF, break_at=None, busy=None):
        """late: {address: (looks until it is stock)}. Returns the result code; self.log holds the stock calls."""
        u = self.u = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM); self.log = []; self.writes = []
        for a in (BODY, BUF, STACK, RET): u.mem_map(a, 0x2000)
        pages = {a & ~0xFFF for a in [*self.mem, READ, ALLOC, FREE, DELAY, *(a for a, _ in s9kit.VIDEO_HOOKS)]}   # hooks not stock: the video part stops at once
        for p in pages: u.mem_map(p, 0x1000)
        for a, v in self.mem.items(): u.mem_write(a, struct.pack("<Q", v))
        for a in (READ, ALLOC, FREE, DELAY): u.mem_write(a, b"\xc0\x03\x5f\xd6")
        late = dict(late or {})
        for a in late: u.mem_write(a, bytes(8))
        busy = dict(busy or {})                       # {address: (value, looks until it is 0)}
        for a, (v, _) in busy.items(): u.mem_write(a, struct.pack("<Q", v))
        auto = (ROOT / "card" / "S9AUTO.BIN").read_bytes(); u.mem_write(BODY, auto)
        reg = lambda n: u.reg_read(getattr(A, f"UC_ARM64_REG_{n}")); put = lambda n, v: u.reg_write(getattr(A, f"UC_ARM64_REG_{n}"), v)
        def stock(_, a, *__):
            if self.job: return                       # the menu's own calls after loading: see menu()
            if a == ALLOC: self.log.append("alloc"); self.assertEqual(reg("W0"), 0x1840); put("X0", alloc)      # the pool holds 0x4000
            elif a == FREE: self.log.append("free"); self.assertEqual(reg("X0"), BUF)
            elif a == READ:
                name = bytes(u.mem_read(reg("X0"), 13)); self.log.append({b"A:\\S9KIT.DAT\0": "read", b"A:\\S9KIT.CFG\0": "cfg"}[name])
                d = (self.dat if self.log[-1] == "read" else self.cfg_fails.pop(0) if self.cfg_fails else self.cfg) or b""
                if isinstance(d, int): put("X0", d); return
                d = d[:reg("W2")]; self.assertEqual(reg("X1"), BUF + 0x1800 * (self.log[-1] == "cfg"))
                self.assertLessEqual(reg("X1") + reg("W2"), BUF + 0x1840); u.mem_write(reg("X1"), d); put("X0", len(d) or 0xFFFFFFFF)
            elif a == DELAY:
                self.log.append(reg("W0"))
                if reg("W0") == 100: return           # between two looks at the settings: before the wait for the camera
                for x in list(late):
                    late[x] -= 1
                    if late[x] <= 0: u.mem_write(x, struct.pack("<Q", self.mem[x])); del late[x]
                for x, (v, n) in list(busy.items()):
                    if n <= 1: u.mem_write(x, bytes(8)); del busy[x]
                    else: busy[x] = v, n - 1
        for a in (READ, ALLOC, FREE, DELAY): u.hook_add(unicorn.UC_HOOK_CODE, stock, begin=a, end=a)
        def wrote(_, __, a, n, v, ___):
            if a > 0x100000000: self.writes.append(a)
        u.hook_add(unicorn.UC_HOOK_MEM_WRITE, wrote)
        if break_at: u.hook_add(unicorn.UC_HOOK_MEM_READ, lambda *_: u.mem_write(break_at, bytes(8)) if len(self.writes) >= self.total else None, begin=break_at, end=break_at)
        for n in range(19, 29): put(f"X{n}", n)
        put("SP", STACK + 0x1800); put("X29", 29); put("X30", RET); put("W0", phase); put("X1", ctx); u.emu_start(BODY + 16, RET, count=5_000_000)
        self.assertEqual([reg(f"X{n}") for n in range(19, 29)] + [reg("X29"), reg("SP")], [*range(19, 29), 29, STACK + 0x1800])
        return reg("W0")

    @property
    def total(self):
        """Writes of a complete load: the blob and every record that changes something."""
        n, r = struct.unpack_from("<II", self.dat, 24); recs = list(struct.iter_unpack("<4Q", self.dat[32 + n:])); state = next(w for _, _, w, f in recs if f & 8)
        return n // 8 + sum(o != w and not f & 1 and not (f & 16 and not state >> 8 * (f >> 8) & 1) for _, o, w, f in recs)
    def now(self, a): return struct.unpack("<Q", self.u.mem_read(a, 8))[0]
    def after(self): return {a: self.now(a) for a in self.mem}
    def same(self): self.assertEqual(self.after(), self.mem)

    def loaded(self, on=()):
        for i in self.k["items"]: self.assertEqual(self.now(i["addr"]), i["new"], hex(i["addr"]))
        self.assertEqual(self.now(self.k["state"]), sum(1 << 8 * build_card.FEATURES.index(f) for f in on)); self.assertEqual(self.now(self.k["arm"]), 0x100)
        for a, f in ((0x11C645CF8, "bracket"), (0x11D33A858, "jpegfix"), (0x11D33A860, "jpegfix")):
            stock, ok = self.k["vars"][a]; self.assertEqual(self.now(a) != stock, f in on); self.assertIn(self.now(a), ok)

    def test_loads(self):
        self.assertEqual(self.go(), 0); self.loaded(); self.assertEqual(self.log, ["alloc", "read", *NO_CFG, 1000, "free"])
        first = self.writes.index; order = [i["addr"] for g in ("code", "data", "hook", "rows") for i in s9kit.part(g)]
        self.assertEqual(sorted(order, key=first), order); self.assertEqual(self.writes[-1], self.k["arm"] + 1); self.assertEqual(len(self.writes), self.total + 1)
        for a in set(self.writes): s9kit.check_addr(a & ~7)

    def test_every_choice_at_start(self):
        for n in range(8):
            on = [f for i, f in enumerate(build_card.FEATURES) if n >> i & 1]
            with self.subTest(on=on): self.dat = build_card.dat(on); self.assertEqual(self.go(), 0); self.loaded(on)

    def test_not_our_turn(self):
        for kw in (dict(phase=1), dict(phase=0), dict(ctx=0)): self.assertEqual(self.go(**kw), 1); self.same(); self.assertEqual(self.log, [])

    def test_no_memory(self): self.assertEqual(self.go(alloc=0), 3); self.same(); self.assertEqual(self.log, ["alloc"])

    def test_bad_file(self):
        good = self.dat; flip = lambda i: good[:i] + bytes([good[i] ^ 1]) + good[i + 1:]
        for d in (None, b"", good[:0x20], good[:-1], good + b"\0" * 8, flip(0), flip(4), flip(8), flip(12), flip(24), flip(28), flip(0x20), flip(len(good) - 1), bytes(0x1000)):
            self.dat = d; self.assertEqual(self.go(), 4); self.same(); self.assertEqual(self.log, ["alloc", "read", "free"]); self.assertEqual(self.writes, [])

    def test_already_there(self):
        for i in s9kit.part("code")[:1] + s9kit.part("code")[-1:]:
            self.setUp(); self.mem[i["addr"]] = i["new"]; self.assertEqual(self.go(), 5); self.same(); self.assertEqual(self.writes, [])

    def test_any_foreign_word_stops_it(self):
        for a in [i["addr"] for i in s9kit.part("data", "hook", "rows")] + [a for a, _ in self.k["anchors"]] + list(self.k["vars"]):
            self.setUp(); self.mem[a] ^= 1; self.assertEqual(self.go(), 6, hex(a)); self.same(); self.assertEqual(self.writes, []); self.assertEqual(self.log.count(50), 200)

    def test_late_parts(self):
        late = {i["addr"]: 3 + n for n, i in enumerate(s9kit.part("data", "hook")) if i["addr"] >= 0x11E676000}; self.assertTrue(late)
        self.assertEqual(self.go(late=late), 0); self.loaded(); self.assertEqual(self.log[-2:], [1000, "free"]); self.assertGreater(self.log.count(50), 5)

    def test_single_pack_is_noticed(self):
        for n, its in self.single.items():
            self.setUp()
            for i in its: self.mem[i["addr"]] = i["new"]
            self.assertEqual(self.go(), 6, n); self.same(); self.assertEqual(self.writes, [])

    def test_waits_while_the_camera_is_busy(self):
        for a, v in ((SCREEN, 0x1002 << 16), (SCREEN, 0x1011 << 16), (SCREEN, 0x1012 << 16), (TABLE, 0x10F9F6000), (TABLE, 0x10F9F6010), (PICTURES, 1), (PICTURES + 0xF8, 1 << 56)):
            self.setUp(); self.assertEqual(self.go(busy={a: (v, 7)}), 0); self.loaded(); self.assertEqual(self.log, ["alloc", "read", *NO_CFG] + [50] * 7 + [1000, "free"])
            self.setUp(); self.assertEqual(self.go(busy={a: (v, 999)}), 6); self.assertEqual(self.writes, [])
        for a, v in ((SCREEN, 0x1003 << 16), (SCREEN, 0x1013 << 16), (SCREEN, 0x1010 << 16), (TABLE, 0x10F9F6020), (TABLE, 0x10F9F5FF0)):
            self.setUp(); self.mem[a] = v; self.assertEqual(self.go(), 0)

    def test_saved_settings(self):
        y, v = self.k["sym"], self.k["vars"]; on = {0x11C645CF8: (1, y["brk"]), 0x11D33A858: (2, y["luma"]), 0x11D33A860: (2, y["chroma"])}
        def check(want):
            self.assertEqual(self.go(), 0); m = self.after(); self.assertEqual(m[self.k["state"]], want)
            for a, (n, new) in on.items(): self.assertEqual(m[a], new if want >> 8 * n & 1 else v[a][0])
            self.assertTrue(all(m[a] in ok for a, (_, ok) in v.items()))
        def cfg(s): return struct.pack("<4sIII", b"S9KC", s, s ^ 0xFFFFFFFF, tail)
        for tail in (0, 0xFEFE0101, 0xFFFF0000, 0x12345678): self.cfg = cfg(0x10001); check(0x10001)     # the video part's bytes do not matter here
        tail = 0
        for default in ((), ("raw14",), ("bracket", "jpegfix")):
            self.dat = build_card.dat(default); d = sum(1 << 8 * build_card.FEATURES.index(f) for f in default)
            for n in range(8):
                s = n & 1 | (n >> 1 & 1) << 8 | (n >> 2) << 16; self.cfg = cfg(s); check(s)
            for bad in (None, cfg(1)[:15], cfg(1) + b"x", b"S9KD" + cfg(1)[4:], cfg(1)[:8] + cfg(0)[8:], cfg(2), cfg(0x01000000), cfg(0xFFFFFFFF), bytes(16)):
                self.cfg = bad; check(d)

    def test_a_look_at_the_settings_fails(self):
        """For a moment, or for good: the saved settings are only given up after the third look."""
        self.cfg = struct.pack("<4sIII", b"S9KC", 0x10001, 0xFFFEFFFE, 0xFEFE0101)
        for x in (0x8000000F, 0x80000012, 0xFFFFFFFF, b"\0", self.cfg[:15], self.cfg[:4] + bytes(12), self.cfg[:8] + b"\0" + self.cfg[9:]):
            for n in (0, 1, 2, 3, 9):
                self.cfg_fails = [x] * n; self.assertEqual(self.go(), 0); self.assertEqual(self.now(self.k["state"]), 0x10001 if n < 3 else 0); self.assertEqual(self.log, ["alloc", "read", *NO_CFG[:1 + 2 * min(n, 2)], 1000, "free"])

    def menu(self):
        """The loaded menu at work: choices, its jobs and a card with one file. Every stock call destroys the scratch registers."""
        self.assertEqual(self.go(), 0); u, k = self.u, self.k; self.job = True; y = k["sym"]
        reg = lambda n: u.reg_read(getattr(A, f"UC_ARM64_REG_{n}")); put = lambda n, v: u.reg_write(getattr(A, f"UC_ARM64_REG_{n}"), v)
        for p in {a & ~0xFFF for a in (WRITE_FILE, POST_JOB, MENU_COMMIT, UIROW)}:
            try: u.mem_map(p, 0x1000)
            except unicorn.UcError: pass
        files, jobs, waits, st = [], [], [], dict(post=0, read=[], write=[], during=None, card=self.cfg, reads=0)
        def stock(_, a, *__):
            r = 0
            if a == POST_JOB:
                self.assertEqual((reg("X0"), reg("X1"), reg("X2")), (y["saver"], 0, 0)); self.assertEqual(bytes(u.mem_read(reg("X3"), 4)), bytes(4))
                r = st["post"]
                if not r: jobs.append(1)
            elif a == READ:
                self.assertEqual(bytes(u.mem_read(reg("X0"), 13)), b"A:\\S9KIT.CFG\0"); st["reads"] += 1; self.assertEqual((reg("X1"), reg("W2")), (reg("SP") + 0x30, 0x20))      # the frame ends at + 0x50
                if st["read"] or st["card"] is None: r = st["read"].pop(0) if st["read"] else 0x8000000F                              # no file, or it failed
                else: d = st["card"][:reg("W2")]; u.mem_write(reg("X1"), d); r = len(d)
            elif a == WRITE_FILE:
                self.assertEqual(bytes(u.mem_read(reg("X0"), 13)), b"A:\\S9KIT.CFG\0"); d = bytes(u.mem_read(reg("X1"), reg("W2"))); r = st["write"].pop(0) if st["write"] else 16
                if r == 16: files.append(d); st["card"] = d
                elif r != 0x80000001: st["card"] = d[:r]            # cut off
                if st["during"] is not None: s, st["during"] = st["during"], None; u.mem_write(k["state"], bytes([s])); u.mem_write(k["save"] + 1, b"\1")
            elif a == DELAY: waits.append(reg("W0"))
            for n in range(18): put(f"X{n}", 0xDEAD0000 + n)
            put("X0", r); put("PC", reg("X30"))
        for a in (READ, WRITE_FILE, POST_JOB, DELAY): u.hook_add(unicorn.UC_HOOK_CODE, stock, begin=a, end=a)
        u.mem_write(MENU_COMMIT, b"\xc0\x03\x5f\xd6")
        def run(pc, top=0x1800):
            for n in range(29): put(f"X{n}", 0x1000 + n)
            put("X29", 29); put("SP", STACK + top); put("X30", RET); u.emu_start(pc, RET, count=100000)
            self.assertEqual([reg(f"X{n}") for n in range(19, 29)] + [reg("X29"), reg("SP")], [0x1000 + n for n in range(19, 29)] + [29, STACK + top])
        def run_part(pc): put("SP", STACK + 0x1800); put("X30", RET); u.emu_start(pc, RET, count=100000)
        def choose(row, v, sp=0x1000): u.mem_write(UIROW + 2, struct.pack("<HH", 0x301 + row, v)); run(y["commit"], sp); self.assertEqual([reg(f"X{n}") for n in range(8)], [0x1000 + n for n in range(8)])
        def job(): jobs.pop(); run(y["saver"]); self.assertEqual(reg("X0"), 0)
        return dict(locals())

    def test_menu_saves_changes(self):
        m = self.menu(); u, k, y, reg, put, files, jobs, waits, st, run_part, choose, job = (m[n] for n in "u k y reg put files jobs waits st run_part choose job".split()); saves = k["save"]
        flags = lambda: bytes(u.mem_read(saves, 3)); cfg = lambda s: struct.pack("<4sIII", b"S9KC", s, s ^ 0xFFFFFFFF, 0)
        self.assertEqual(flags(), b"\1\0\0")
        choose(0, 0); self.assertEqual((jobs, flags()), ([], b"\1\0\0"))                         # nothing changed: nothing written
        choose(1, 1); self.assertEqual((jobs, flags()), ([1], b"\1\1\1")); choose(2, 1); self.assertEqual(jobs, [1])   # one job for both
        job(); self.assertEqual((files, flags(), waits), ([cfg(0x10100)], b"\1\0\0", [100, 100])); waits.clear()    # no file: three looks
        choose(1, 0); st["during"] = 1; job(); self.assertEqual(files[1:], [cfg(0x10000), cfg(0x10001)]); self.assertEqual(flags(), b"\1\0\0")
        choose(0, 0); st["write"] = [0x80000001, 5]; job(); self.assertEqual((files[3:], waits), ([cfg(0x10000)], [100, 100]))
        choose(1, 1); st["write"] = [0x80000001] * 6; waits.clear(); job(); self.assertEqual((len(files), len(waits), flags()), (4, 5, b"\1\1\0"))
        choose(1, 1); self.assertEqual(jobs, [1]); job(); self.assertEqual(files[4:], [cfg(0x10100)])   # tried again although unchanged
        st["post"] = 0xFFFFFFFF; choose(1, 0); self.assertEqual((jobs, flags()), ([], b"\1\1\0")); st["post"] = 0; choose(1, 0); job(); self.assertEqual(files[5:], [cfg(0x10000)])
        rows = 0x10F9F6000; mine = u.mem_read(rows, 8); u.mem_write(saves, b"\1\0\1")                # switched off in the middle of a save
        choose(1, 1); self.assertEqual(jobs, []); u.mem_write(saves, b"\1\0\1"); u.mem_write(rows, b"\xff\xff" + bytes(6))
        put("X0", 5); u.emu_start(y["str1"], 0x11E7EB204, count=2000); put("SP", STACK + 0x1800); self.assertEqual(u.mem_read(rows, 8), mine); self.assertEqual(flags(), b"\1\1\0")
        choose(1, 1); job(); self.assertEqual(files.pop(), cfg(0x10100)); choose(1, 0); job(); files.pop()
        for depth in range(1, 200):                                                             # a choice at every point of a running job
            u.mem_write(k["state"], bytes(3)); u.mem_write(saves, b"\1\1\1"); jobs.clear(); files.clear(); hit = []
            def interrupt(_, a, *__):
                if hit or not y["saver"] <= a < y["sel"]: return
                n[0] += 1
                if n[0] == depth: hit.append(a); u.emu_stop()
            n = [0]; h = u.hook_add(unicorn.UC_HOOK_CODE, interrupt); run_part(y["saver"]); u.hook_del(h)
            if not hit: break
            ctx = u.context_save(); choose(0, 1); u.context_restore(ctx); u.emu_start(hit[0], RET, count=100000)
            while jobs: job()
            self.assertEqual((files[-1], flags()), (cfg(1), b"\1\0\0"), hex(hit[0]))
        self.assertGreater(depth, 20); u.mem_write(k["state"], bytes([0, 0, 1])); files[:] = [cfg(0x10000)] * 6
        u.mem_write(saves, b"\0"); choose(1, 1); self.assertEqual((jobs, len(files), flags()), ([], 6, b"\0\0\0"))    # loaded by cable
        self.assertEqual(bytes(u.mem_read(0x11C645CF8, 8)), struct.pack("<Q", y["brk"])); self.cfg = files[-1]
        self.setUp(); self.cfg = files[-1]; self.assertEqual(self.go(), 0); self.assertEqual(self.after()[k["state"]], 0x10000)

    def test_video_rows_and_their_settings(self):
        """Rows 4 and 5 stay off without the video part, and then a changed photo setting leaves their saved values alone."""
        tail = lambda g, h: g | h << 8 | (g ^ 255) << 16 | (h ^ 255) << 24; both = [(g, h) for g in (0, 1) for h in (0, 1)]
        cfg = lambda s, t: struct.pack("<4sIII", b"S9KC", s, s ^ 0xFFFFFFFF, t); old, v11 = cfg(1, 0), cfg(0, tail(1, 1))
        cards = [(cfg(1, tail(*b)), tail(*b)) for b in both] + [(x, 0) for x in (None, b"", old, bytes(16), v11[:15], v11 + b"x", v11 + bytes(48), v11 * 4, b"S9KD" + v11[4:])]
        cards += [(cfg(0, t), 0) for t in (0x0101, 0xFFFFFFFF, 0xFDFE0201 ^ 0x300, tail(2, 0), tail(0, 2), tail(1, 1) ^ 1 << 16, tail(1, 1) ^ 1 << 31, tail(1, 0) ^ 1)]
        m = self.menu(); u, k, y, files, jobs, st, choose, job = (m[n] for n in "u k y files jobs st choose job".split()); state = k["state"]
        get = lambda: struct.unpack("<Q", u.mem_read(state, 8))[0]; base = lambda: struct.unpack("<I", u.mem_read(state, 4))[0]
        for card, want in cards:                      # not loaded: refused or still loading
            for how in ([], [0x80000001], [5, 0, 7], [15] * 6):
                st.update(card=card, write=list(how)); n = len(files); v = get()
                for row in (3, 4): choose(row, 1); choose(row, 0)
                self.assertEqual((get(), jobs), (v, [])); choose(1, base() >> 8 & 1 ^ 1); job()
                if len(how) == 6: self.assertEqual(len(files), n); u.mem_write(k["save"] + 1, b"\0")
                else: self.assertEqual(files[n:], [cfg(base(), want)], (card, how))
        for err in (0x8000000B, 0x8000000F, 0x80000012):                                                            # the file is there, looking at it fails for a moment
            for n, how, want in ((1, [], tail(1, 1)), (2, [], tail(1, 1)), (2, [5, 0, 0x80000001], tail(1, 1)), (3, [], 0)):
                st.update(card=v11, read=[err] * n, write=list(how)); files.clear(); choose(1, base() >> 8 & 1 ^ 1); job(); self.assertEqual((files, st["read"]), ([cfg(base(), want)], []), (err, n, how))
        st["write"] = []; u.mem_write(state, bytes([1, 0, 1, 0, 0, 0, 1])); reads = st["reads"]                     # loaded
        for g, h in [(1, 0), (1, 1), (0, 1), (0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]:
            files.clear(); v = get(); st["card"] = None; choose(3, g); choose(4, h); self.assertEqual(len(jobs), 1); job()
            self.assertEqual(get(), 0x0001000000010001 | g << 32 | h << 40); self.assertEqual(files, [cfg(0x10001, tail(g, h))]); choose(3, g); choose(4, h); self.assertEqual(jobs, [])
        choose(3, 2); choose(4, 0xFFFF); choose(5, 1); self.assertEqual((get(), jobs), (0x0001000000010001, [])); self.assertEqual(st["reads"], reads)
        u.mem_write(PICTURES + 9, b"\1"); choose(3, 1); choose(4, 1); self.assertEqual(get(), 0x0001000000010001); u.mem_write(PICTURES + 9, b"\0")

    def test_video_part_comes_or_goes_during_a_save(self):
        """Its start routine switches on the saved values, or takes itself back, at any point of a running job: what is saved stays right."""
        m = self.menu()
        for before, then in ((bytes(3), b"\1\1\1"), (b"\1\1\1", bytes(3))): self.at_every_point(m, before, then)

    def at_every_point(self, m, before, then):
        tail = 0xFEFE0101; u, k, y, st, run_part = (m[n] for n in "u k y st run_part".split())
        for depth in range(1, 200):
            u.mem_write(k["state"], bytes([1, 0, 0, 0]) + before); u.mem_write(k["save"], b"\1\1\1"); st["card"] = struct.pack("<4sIII", b"S9KC", 0, 0xFFFFFFFF, tail); hit = []; n = [0]
            def interrupt(_, a, *__):
                if y["saver"] <= a < y["sel"]: n[0] += 1
                if n[0] == depth and not hit: hit.append(a); u.mem_write(k["state"] + 4, then)
            h = u.hook_add(unicorn.UC_HOOK_CODE, interrupt); run_part(y["saver"]); u.hook_del(h)
            self.assertEqual(st["card"], struct.pack("<4sIII", b"S9KC", 1, 0xFFFFFFFE, tail), (then, depth))
            if not hit: break
        self.assertGreater(depth, 30)

    def test_old_and_new_settings_file_at_the_next_start(self):
        """Choose, save, take the battery out, start again: the photo settings from the same file."""
        m = self.menu(); u, k, st, choose, job = (m[n] for n in "u k st choose job".split()); u.mem_write(k["state"] + 6, b"\1")
        choose(0, 1); choose(3, 1); choose(2, 1); choose(4, 1); job(); card = st["card"]; self.assertEqual(card, struct.pack("<4sIII", b"S9KC", 0x10001, 0xFFFEFFFE, 0xFEFE0101))
        for d in (card, card[:12] + bytes(4)):        # today's file, and one of the version with three rows
            self.setUp(); self.cfg = d; self.assertEqual(self.go(), 0); self.assertEqual(self.after()[k["state"]], 0x10001)     # the two others start off until the video part is loaded

    def test_values_and_texts(self):
        self.assertEqual(self.go(), 0); u, y = self.u, self.k["sym"]; reg = lambda n: u.reg_read(getattr(A, f"UC_ARM64_REG_{n}")); put = lambda n, v: u.reg_write(getattr(A, f"UC_ARM64_REG_{n}"), v)
        try: u.mem_map(UIROW & ~0xFFF, 0x1000)
        except unicorn.UcError: pass
        u.mem_map(0x120bad000, 0x1000)
        def f(pc, w0=0, w1=0): put("X0", w0); put("X1", w1); put("SP", STACK + 0x1800); put("X30", RET); u.emu_start(pc, RET, count=2000); return reg("X0")
        for bits in range(32):
            b = [bits >> n & 1 for n in range(5)]; u.mem_write(self.k["state"], bytes([*b[:3], 0, *b[3:], 1])); got = []
            for row in range(-1, 6): u.mem_write(UIROW + 2, struct.pack("<H", 0x301 + row)); got.append((f(y["open"]), f(y["value"], 0x300 + row) & 0xFFFF))
            self.assertEqual(got, [(0, 0xFFFF), *((x, x) for x in b), (0, 0xFFFF)])
        half = lambda a: struct.unpack("<H", u.mem_read(a, 2))[0]
        for n in range(5):                            # list entry, then the item: row number, options, title, help
            i = 0x11EA07350 + 64 * n; self.assertEqual((self.now(0x10F9F6000 + 16 * n), self.now(0x10F9F6008 + 16 * n)), (0x01040301 + n, y["opt"]))
            self.assertEqual((half(i), self.now(i + 8), half(i + 0x20), half(i + 0x30)), (0x301 + n, y["onoff" if n else "rawopt"], 0xC58 + n, 0xC5D + n))
        self.assertEqual(half(0x10F9F6050), 0xFFFF); self.assertEqual([half(y[o] + 16 * n + 2) for o in ("rawopt", "onoff") for n in (0, 2)], [0x1A83, 0x1A82, 0x8BD, 0xC7A])
        for lang in (1, 6):
            u.mem_write(0x120bad2e0, bytes([lang])); t = [bytes(u.mem_read(f(y["str1"], i), 256)).decode("utf-16le", "replace").split("\0")[0] for i in range(0xC58, 0xC62)]
            self.assertEqual((t[3], t[4]), ("Gyro Log", "Full-frame 3K 60p") if lang == 1 else ("陀螺仪记录", "全画幅 3K 60p")); self.assertTrue(all(1 <= x.count("\n") <= 3 for x in t[8:])); self.assertEqual(len(set(t)), 10)
            for x, words in zip(t[5:], (("14bit",), ("±2 EV",), ("JPEG",), ("6K 3:2", "15 s", "card light") if lang == 1 else ("6K 3:2", "15秒", "灯灭"), ("4K 60p", "2976x1984"))): self.assertTrue(all(w in x for w in words), x)
            self.assertTrue(all("\n" not in x for x in t[:5]))

    def test_undo(self):
        """A word that does not hold its value: everything goes back."""
        for a in (s9kit.part("code")[5]["addr"], s9kit.part("hook")[2]["addr"]):
            self.setUp(); self.assertEqual(self.go(break_at=a), 7)
            want = dict(self.mem); got = {x: self.now(x) for x in self.mem}; want.pop(a); got.pop(a); self.assertEqual(got, want)


if __name__ == "__main__": unittest.main()
