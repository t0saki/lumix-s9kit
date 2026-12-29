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
BODY, BUF, STACK, RET = 0x200000, 0x300000, 0x400000, 0x500000


class Files(unittest.TestCase):
    def test_files_are_current(self):
        self.assertEqual((ROOT / "card" / "S9KIT.DAT").read_bytes(), build_card.dat())
        b = (ROOT / "card" / "S9AUTO.BIN").read_bytes(); m, n, h, fw = struct.unpack_from("<4sIII", b)
        self.assertEqual((m, n, h, fw), (b"S9C1", len(b) - 16, build_card.fnv(b[16:]), 0x210)); self.assertLessEqual(n, 0x7E0)


@unittest.skipUnless(unicorn, "needs unicorn")
class Card(unittest.TestCase):
    def setUp(self):
        self.k = s9kit.menu_pack(); self.dat = build_card.dat(); self.mem = {}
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
        pages = {a & ~0xFFF for a in [*self.mem, READ, ALLOC, FREE, DELAY]}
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
            if a == ALLOC: self.log.append("alloc"); put("X0", alloc)
            elif a == FREE: self.log.append("free"); self.assertEqual(reg("X0"), BUF)
            elif a == READ:
                self.log.append("read"); self.assertEqual(bytes(u.mem_read(reg("X0"), 13)), b"A:\\S9KIT.DAT\0"); self.assertEqual(reg("X1"), BUF)
                d = self.dat[:reg("W2")] if self.dat is not None else b""; u.mem_write(BUF, d); put("X0", len(d) or 0xFFFFFFFF)
            elif a == DELAY:
                self.log.append(reg("W0"))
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
        n, r = struct.unpack_from("<II", self.dat, 24); recs = struct.iter_unpack("<4Q", self.dat[32 + n:]); return n // 8 + sum(o != w and not f & 1 for _, o, w, f in recs)
    def now(self, a): return struct.unpack("<Q", self.u.mem_read(a, 8))[0]
    def same(self): self.assertEqual({a: self.now(a) for a in self.mem}, self.mem)

    def loaded(self, on=()):
        for i in self.k["items"]: self.assertEqual(self.now(i["addr"]), i["new"], hex(i["addr"]))
        self.assertEqual(self.now(self.k["state"]), sum(1 << 8 * build_card.FEATURES.index(f) for f in on)); self.assertEqual(self.now(self.k["arm"]), 0x100)
        for a, f in ((0x11C645CF8, "bracket"), (0x11D33A858, "jpegfix"), (0x11D33A860, "jpegfix")):
            stock, ok = self.k["vars"][a]; self.assertEqual(self.now(a) != stock, f in on); self.assertIn(self.now(a), ok)

    def test_loads(self):
        self.assertEqual(self.go(), 0); self.loaded(); self.assertEqual(self.log, ["alloc", "read", 1000, "free"])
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
            self.setUp(); self.assertEqual(self.go(busy={a: (v, 7)}), 0); self.loaded(); self.assertEqual(self.log, ["alloc", "read"] + [50] * 7 + [1000, "free"])
            self.setUp(); self.assertEqual(self.go(busy={a: (v, 999)}), 6); self.assertEqual(self.writes, [])
        for a, v in ((SCREEN, 0x1003 << 16), (SCREEN, 0x1013 << 16), (SCREEN, 0x1010 << 16), (TABLE, 0x10F9F6020), (TABLE, 0x10F9F5FF0)):
            self.setUp(); self.mem[a] = v; self.assertEqual(self.go(), 0)

    def test_undo(self):
        """A word that does not hold its value: everything goes back."""
        for a in (s9kit.part("code")[5]["addr"], s9kit.part("hook")[2]["addr"]):
            self.setUp(); self.assertEqual(self.go(break_at=a), 7)
            want = dict(self.mem); got = {x: self.now(x) for x in self.mem}; want.pop(a); got.pop(a); self.assertEqual(got, want)


if __name__ == "__main__": unittest.main()
