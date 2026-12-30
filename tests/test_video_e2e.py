# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""The three real card files together on an emulated CPU: S9AUTO.BIN loads menu and logger, then the camera "calls" the hooked
functions at their own addresses, through the branches the loader wrote. Clips are made up, files are kept by Python."""
import re, struct, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(ROOT), str(ROOT / "build"), str(ROOT / "tests")]
import build_card, build_video as bv, s9kit, test_card as tc, test_video as tv, test_video_load as tl
unicorn, TOOLS = tl.unicorn, tl.TOOLS
CARD, STATE, SITES = ROOT / "card", tl.STATE, dict(hook_sched=tv.SCHED, hook_live=tv.LIVE, hook_frame=tv.FRAME)
ONES = b"\xff" * (tl.END - tl.MEM)                    # as after a power-up


class Loaded(tv.Camera):
    """The camera of test_video.py with the memory a real load left behind, and the hooks entered where the firmware does."""
    def __init__(self, load, kind="normal"):
        super().__init__(kind); self.sym = self.sym | {n: a for n, a in SITES.items() if n in self.sym}; self.take(load)
    def take(self, load):
        for a, n in ((tl.MEM, tl.END - tl.MEM), (STATE, 8), *((a, 8) for a in SITES.values())): self.u.mem_write(a, bytes(load.u.mem_read(a, n)))
        self.u.ctl_flush_tb()
        if self.kind != "check": self.live()          # a recording that began before the first idle sample is refused (code 3)
    def gyro(self, on): self.u.mem_write(STATE + 4, bytes([on]))


@unittest.skipUnless(unicorn and TOOLS, "needs unicorn and binutils for aarch64")
class EndToEnd(unittest.TestCase):
    clip, good = tv.Logger.clip, tv.Logger.good

    def load(self, file=None, ram=ONES, want=(0, 0), cfg=tl.cfg(1, 1), **kw):
        l = tl.Load("test_loads"); l.setUp(); l.photo = (CARD / "S9KIT.DAT").read_bytes(); l.file = (CARD / "S9KVID.DAT").read_bytes() if file is None else file
        l.ram, l.cfg = ram, cfg
        for k, v in kw.items(): setattr(l, k, v)
        self.assertEqual(l.go(), want); l.menu() if cfg is None or len(cfg) != 16 or not any(cfg[4:8]) else None; return l

    def rows(self, l, *choices):
        """The owner changes rows of the menu after that start: (row, value). The camera's worker saves. -> S9KIT.CFG"""
        c = l.p; c.cfg, c.go, l.done = l.cfg, lambda: 0, True; m = c.menu()
        for x in choices: m["choose"](*x)
        while m["jobs"]: m["job"]()
        return m["st"]["card"]

    def test_saved_values_survive_a_start_without_the_video_part(self):
        """Every start: battery out, the real card files, then the real rows and the real save job."""
        word = lambda l: (l.now(STATE) & 0xFFFFFF, l.now(STATE) >> 32); GONE = (b"", (0, 4))
        l = self.load(cfg=None); self.assertEqual(word(l), (0, 0x10000))                                  # first start with a new card: loaded, both OFF
        for g, k in ((1, 1), (1, 0), (0, 1)):
            f = self.rows(self.load(cfg=None), (3, g), (4, k)); self.assertEqual(f, tl.cfg(g, k)); on = g | k << 8 | 0x10000
            for file, want in (GONE, ((CARD / "S9KVID.DAT").read_bytes()[:-1], (0, 4))):                 # not on the card, or damaged
                l = self.load(file, want=want, cfg=f); self.assertEqual(word(l), (0, 0)); self.assertEqual(self.rows(l, (3, 1), (4, 1)), f)       # the two rows stay OFF, nothing to save
                self.assertEqual(l.now(STATE) >> 32, 0); x = self.rows(self.load(file, want=want, cfg=f), (0, 1), (2, 1)); self.assertEqual(x, tl.cfg(g, k, 0x10001))
                l = self.load(cfg=x); self.assertEqual(word(l), (0x10001, on)); y = self.rows(l, (0, 0), (2, 0)); self.assertEqual(y, f)       # all four are back
            l = self.load(cfg=f, cfg_fails=[0x8000000F] * 2); self.assertEqual(word(l), (0, on))
        l = self.load(cfg=f[:12] + b"\3" + f[13:]); self.assertEqual(word(l), (0, 0x10000)); self.assertEqual(self.rows(l, (1, 1)), tl.cfg(0, 0, 0x100))       # damaged: OFF, and the next save is right again

    def test_saved_60p_needs_a_turn_of_the_dial(self):
        """Switched on by the saved value while the camera already stands on this quality: no table changes until it is chosen anew."""
        for kind in ("normal", "raw", "check"):
            c = Loaded(self.load(bv.pack(kind)), kind); u = c.u; c.put(0x44, 0); c.quality_id = 0xB5; u.mem_write(0x11644B8AE, b"\1"); tables = lambda: {int.from_bytes(u.mem_read(a, 8), "little") == n for a, _, n in c.k60}
            c.tick(3); self.assertIn(f"{tv.k60(1, 0, 6)} mem=ok", c.status); c.choose(0xB5); self.assertEqual(tables(), {False}); c.choose(0xB5, 0); c.choose(0xB5); self.assertEqual(tables(), {True}); c.tick(3); self.assertIn(f"{tv.k60(1, 1, 0)} mem=ok", c.status)
            c.choose(0xB5, 0); self.assertEqual(tables(), {False}); c.tick(3); self.assertIn(f"{tv.k60(1)} mem=ok", c.status)

    def test_files_are_current(self):
        for n, d in (("S9AUTO.BIN", build_card.auto()), ("S9KIT.DAT", build_card.dat()), ("S9KVID.DAT", bv.pack())): self.assertEqual((CARD / n).read_bytes(), d, f"{n}: build it again")

    def test_from_power_on_to_the_clip(self):
        l = self.load(); c = Loaded(l); c.tick(1); self.assertEqual(c.status, f"S9KVID 1 stage=2 gyro=1{tv.k60(1)} mem=ok\nclip=none waiting=0 written=0 refused=0 missed=0\n")
        g = self.clip(c, 1500); self.good(c, 0x138, g); self.assertEqual((c.field("result"), c.field("clip"), c.outputs()), ("0", "P1037704", {tv.cname(7704)}))
        # OFF: no file, and the hooks still give every register back
        c.gyro(0); self.clip(c, 400, 7705); self.assertEqual(c.outputs(), {tv.cname(7704)}); self.assertEqual((c.field("written"), c.field("refused")), ("1", "0"))
        # ON again. Electronic stabilisation, stock 4K 60p, a split file: a reason instead of a file
        c.gyro(1); split = {150: lambda: c.number(7708)}
        for k, (code, set_, back, kw) in enumerate(((10, lambda: c.setting(0xED1, 0), lambda: c.setting(0xED1, 1), {}), (1, lambda: setattr(c, "quality_id", 0x0B5), lambda: setattr(c, "quality_id", 0x138), {}), (9, lambda: None, lambda: None, dict(during=split)))):
            set_(); self.clip(c, 400, 7706 + k + (code == 9), **kw); back(); self.assertEqual((c.field("result"), c.field("refused"), c.outputs()), (str(code), str(k + 1), {tv.cname(7704)}), c.status)
        g = self.clip(c, 700, 7710); self.good(c, 0x138, g, 7710); self.assertEqual((c.field("result"), c.field("written"), c.field("mem")), ("0", "2", "ok"))
        # power switch, program loaded again, memory kept, with a clip that was still waiting: a clean start
        c.record(400); c.number(7711); c.live(); l = self.load(ram=bytes(c.u.mem_read(tl.MEM, tl.END - tl.MEM))); c.take(l); c.files.pop(tv.STATUS); c.tick(5)
        self.assertEqual((c.field("waiting"), c.field("written")), ("0", "0")); self.assertNotIn(tv.cname(7711), c.files); g = self.clip(c, 400, 7712); self.good(c, 0x138, g, 7712)

    def test_without_or_with_a_damaged_file(self):
        """Menu as always, hooks stock."""
        d = (CARD / "S9KVID.DAT").read_bytes()
        for f in (b"", d[:4000], d[:5000] + b"\0\0\0\0" + d[5004:]): l = self.load(f, want=(0, 4)); l.stock()

    def test_the_test_builds(self):
        l = self.load(bv.pack("raw")); c = Loaded(l, "raw"); g = self.clip(c, 700, passes=12); self.good(c, 0x138, g); self.assertEqual(c.outputs(), {tv.cname(7704, e) for e in ("JSONL", "GCSV", "IBS")})
        l = self.load(bv.pack("check")); c = Loaded(l, "check"); c.tick(14); self.assertRegex(c.status, "^" + re.escape(f"S9KVID 1 stage=2 check{tv.k60(1)} mem=ok") + r" rounds=\d changed=0 rec=0\n$")
        self.assertEqual({a: l.now(a) for a in (tv.LIVE, tv.FRAME)}, {a: tl.STOCK[a] for a in (tv.LIVE, tv.FRAME)})
        c.u.mem_write(tv.RING + 0x7000, b"\0"); c.tick(7); self.assertEqual((c.field("mem"), c.field("first")), ("bad", "11E5C8000"))


if __name__ == "__main__": unittest.main()
