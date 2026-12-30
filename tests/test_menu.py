# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Loading, undoing and mixing rules of the camera menu. An in-memory console makes it possible to fail at every single write."""
import contextlib, io, sys, tempfile, unittest
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import s9kit as s9
from mock_camera import MockCamera

K = s9.menu_pack(); Y = K["sym"]; SINGLES = [s9.load_pack(n) for n in s9.all_packs()]
STOCK = {i["addr"]: i["old"] for k in (*SINGLES, K) for i in k["items"]} | dict(K["anchors"]) | {a: v[0] for a, v in K["vars"].items()} | {s9.SLOT: s9.PMU_OFF}
NEW = STOCK | {i["addr"]: i["new"] for i in K["items"]} | {K["arm"]: 0x100}
VIDEO = {f"{g}{k}": 1 << 48 | g << 32 | k << 40 for g in (0, 1) for k in (0, 1)}     # state bytes while the video part is loaded: gyro log, 3K 60p
ALL_ON = NEW | {K["state"]: 0x010101, K["arm"]: 0x101, K["save"]: 1} | {a: next(v for v in ok if v != stock) for a, (stock, ok) in list(K["vars"].items())[3:]}
CODE, HOOKS, ROWS = ({i["addr"]: i for i in s9.part(g)} for g in ("code", "hook", "rows")); quiet = lambda *_: None


class Direct(s9.Console):
    """Answers like the camera, straight from a dict. The n-th change can fail, before or after it took effect."""
    def __init__(self, mem, cut=None, late=False, once=False, sync_fails=False):
        super().__init__(None); self.mem, self.cut, self.late, self.once, self.sync_fails = dict(mem), cut, late, once, sync_fails
        self.k, self.dead, self.ev = 0, False, []
    def _clear_line(self): pass
    def sync(self):
        if self.dead: raise s9.Link("cable")
    def run(self, line, timeout=3.0):
        if self.dead: raise s9.Link("cable")
        w = line.split()
        if w[0] == "version": return "Version: 0210\r\nModelname:     DC-S9", 0
        if w[0] == "write_ow": return "", 0
        if w[0] == "read_ow": return "0000", 0
        if w[0] == "dq":
            a, e = int(w[1], 16), int(w[2], 16); g = self.mem.get
            return "\r\n".join(f"{x:016X}:{g(x, 0):016X} {g(x + 8, 0):016X}" for x in range(a, e + 1, 16)), 0
        self.k += 1; hit = self.k == self.cut; out = ("", 0)
        if hit and not self.once: self.dead = True
        if not hit or self.late:
            if w[0] == "eq": self.mem[int(w[1], 16)] = int(w[2], 16); self.ev.append((int(w[1], 16), int(w[2], 16)))
            else:
                assert w == ["pmu_off"]; fn = self.mem[s9.SLOT]; self.ev.append(fn)
                if fn == Y["sync"]:
                    assert all(self.mem[a] == i["new"] for a, i in CODE.items() if a < Y["commit"] or Y["ranges"] <= a < Y["opt"]), "incomplete code was run"
                    if self.sync_fails: out = ("", 1)
                else: assert fn in (s9.CLEAN_D, s9.DROP_I), hex(fn)
        if hit: raise s9.Link("cable")
        return out


def rules(t, ev, allowed=frozenset(STOCK)):
    """Order of events: no live jump or row without synced code, and no code cleared while an old jump may be cached."""
    dirty, armed, code_ready = False, False, False
    for e in ev:
        if e == Y["sync"]: dirty, code_ready = False, True
        if isinstance(e, int): continue
        a, v = e; t.assertIn(a, allowed)
        if a == K["arm"]: armed = bool(v >> 8)
        if a in HOOKS:
            dirty = True
            if v == HOOKS[a]["new"]: t.assertTrue(code_ready)
        if a in ROWS and v != ROWS[a]["new"]: t.assertFalse(armed)
        if a in CODE and v == 0: t.assertFalse(dirty)


class Menu(unittest.TestCase):
    def load(self, c):
        with tempfile.TemporaryDirectory() as d: s9.menu_load(c, d, quiet)
    def said(self, f, *a): t = []; f(*a, t.append); return "\n".join(t)
    def refused(self, c, f, *a):
        with self.assertRaises(s9.Refuse) as e: f(*a)
        self.assertEqual(c.ev, []); return str(e.exception)

    def test_cycle(self):
        c = Direct(STOCK); self.load(c); self.assertEqual(c.mem, NEW); rules(self, c.ev)
        self.assertIn("已装载。RAW 位深 12bit，大步长包围 OFF，JPEG 画质修正 OFF", self.said(s9.menu_status, c))
        n = len(c.ev); self.load(c); self.assertEqual(len(c.ev), n)
        c = Direct(ALL_ON); self.assertIn("RAW 位深 14bit，大步长包围 ON，JPEG 画质修正 ON", self.said(s9.menu_status, c))
        self.assertIn("功能在菜单里", self.said(s9.do_status, c, SINGLES)); self.assertNotIn("混装", self.said(s9.do_status, c, SINGLES))
        s9.menu_restore(c, quiet); self.assertEqual(c.mem, STOCK); rules(self, c.ev)
        n = len(c.ev); s9.menu_restore(c, quiet); self.assertEqual(len(c.ev), n); self.assertIn("原厂", self.said(s9.menu_status, c))

    def test_load_fails_at_every_point(self):
        c = Direct(STOCK); self.load(c)
        for n in range(1, c.k + 1):
            for late in (False, True):
                with self.subTest(n=n, late=late):
                    d = Direct(STOCK, n, late)
                    with self.assertRaises(s9.Broken): self.load(d)
                    d.dead = False; s9.menu_restore(d, quiet); self.assertEqual(d.mem, STOCK); rules(self, d.ev)

    def test_one_failure_is_undone_at_once(self):
        c = Direct(STOCK); self.load(c)
        for n in range(1, c.k + 1):
            with self.subTest(n=n):
                d = Direct(STOCK, n, once=True)
                try: self.load(d); self.assertEqual(d.mem, NEW)      # a lost answer after a good write is not a failure
                except s9.Link: self.assertEqual(d.mem, STOCK)
                rules(self, d.ev)

    def test_restore_fails_at_every_point(self):
        c = Direct(ALL_ON); s9.menu_restore(c, quiet)
        for n in range(1, c.k + 1):
            for late in (False, True):
                with self.subTest(n=n, late=late):
                    d = Direct(ALL_ON, n, late)
                    with self.assertRaises(s9.Broken): s9.menu_restore(d, quiet)
                    d.dead = False; d.cut = None; s9.menu_restore(d, quiet); self.assertEqual(d.mem, STOCK); rules(self, d.ev)

    def test_cache_sync_failure_never_reaches_the_jumps(self):
        c = Direct(STOCK, sync_fails=True)
        with self.assertRaises(s9.Broken): self.load(c)
        self.assertFalse([e for e in c.ev if isinstance(e, tuple) and e[0] in HOOKS | ROWS])
        c.sync_fails = False; s9.menu_restore(c, quiet); self.assertEqual(c.mem, STOCK)
        c = Direct(ALL_ON, sync_fails=True)
        with self.assertRaises(s9.Broken): s9.menu_restore(c, quiet)
        self.assertTrue(all(c.mem[a] == i["new"] for a, i in CODE.items()))       # code stays while a jump may be cached

    def test_after_power_on(self):
        """The camera reloads 13 words at power-on; until its menu is opened they are stock again."""
        m = ALL_ON | {i["addr"]: i["old"] for i in K["items"] if s9.reloaded(i)}; self.assertEqual(sum(map(s9.reloaded, K["items"])), 13)
        c = Direct(m); self.assertIn("RAW 位深 14bit", self.said(s9.menu_status, c)); self.load(c); self.assertEqual(c.ev, [])
        s9.menu_restore(c, quiet); self.assertEqual(c.mem, STOCK)

    def test_not_together_with_single_packs(self):
        for k in SINGLES:
            with self.subTest(k["id"]), tempfile.TemporaryDirectory() as d:
                for m in (NEW, ALL_ON):
                    c = Direct(m); self.assertIn("菜单", self.refused(c, s9.do_load, c, [k], d, quiet)); self.refused(c, s9.do_restore, c, [k], quiet)
                c = Direct(STOCK | {i["addr"]: i["new"] for i in k["items"]}); self.assertIn("restore", self.refused(c, self.load, c))
                for i in k["items"]:                  # half of a pack
                    c = Direct(STOCK | {i["addr"]: i["new"]}); self.refused(c, self.load, c)
                own = [i for i in k["items"] if i["addr"] not in NEW or NEW[i["addr"]] == i["old"]]
                c = Direct(NEW | {own[0]["addr"]: own[0]["new"]}); self.assertIn("混装", self.said(s9.do_status, c, [k]))

    def test_restoring_an_absent_menu_leaves_single_packs_alone(self):
        for k in SINGLES:
            m = STOCK | {i["addr"]: i["new"] for i in k["items"]}; c = Direct(m); s9.menu_restore(c, quiet); self.assertEqual(c.ev, []); self.assertEqual(c.mem, m)

    def test_refusals(self):
        for name, poke in dict(code={Y["commit"] & ~7: 1}, gap={0x11C339160: 1}, state={K["state"]: 7}, video_on_but_not_loaded={K["state"]: 1 << 32}, pointer={0x11D33A858: 0x11E500000}, slot={s9.SLOT: 1},
                               menu_open={s9.SCREEN: 0x10020025}, table={s9.OPEN_TABLE: 0x10F9F6010}, picture={s9.PICTURES + 8: 0x100}, anchor={0x11C400000: 1}).items():
            with self.subTest(name): c = Direct(STOCK | poke); self.refused(c, self.load, c)
        for i in s9.part("data", "hook", "rows"): c = Direct(STOCK | {i["addr"]: 0x1234}); self.refused(c, self.load, c)
        for poke in ({s9.SCREEN: 0x10020025}, {s9.PICTURES: 1}, {next(iter(HOOKS)): 0x1234}, {K["state"]: 7}, {s9.SLOT: 1}, {Y["commit"] & ~7: 0}):
            c = Direct(ALL_ON | poke); self.refused(c, s9.menu_restore, c, quiet)

    def test_video_part(self):
        """Loaded from the card only: the menu cannot be taken out under it. Its two settings are in the line of video_status, once."""
        for n, v in VIDEO.items():
            c = Direct(ALL_ON | {K["state"]: 0x010001 | v}); t = self.said(s9.menu_status, c)
            self.assertIn("RAW 位深 14bit，大步长包围 OFF，JPEG 画质修正 ON", t); self.assertNotIn("陀螺仪", t); self.assertNotIn("60p", t)
            self.assertIn("SD 卡", self.refused(c, s9.menu_restore, c, quiet)); self.refused(c, s9.do_load, c, SINGLES[:1], "", quiet)
        for v in (1 << 32, 1 << 40, 3 << 48, 1 << 24, 1 << 48 | 2 << 32, 1 << 48 | 2 << 40, 1 << 56):
            c = Direct(ALL_ON | {K["state"]: v}); self.assertIn("未知改动", self.said(s9.menu_status, c)); self.refused(c, s9.menu_restore, c, quiet)

    def test_restore_waits_for_a_save_to_the_card(self):
        c = Direct(ALL_ON | {K["save"]: 0x10101}); n = []; read = c.read
        def finishes(a, *k):
            if a == K["save"]: n.append(a)
            if len(n) == 3: c.mem[K["save"]] = 1
            return read(a, *k)
        c.read = finishes; s9.menu_restore(c, quiet); self.assertEqual(c.mem, STOCK)
        c = Direct(ALL_ON | {K["save"]: 0x10101}); self.refused(c, s9.menu_restore, c, quiet)

    def test_log_line_or_lost_answer_during_cache_sync(self):
        for mem, f, end in ((STOCK, self.load, NEW), (ALL_ON, lambda c: s9.menu_restore(c, quiet), STOCK)):
            for n in range(1, 5):
                for lost in (False, True):
                    c = Direct(mem); real, k = c.run, [0]
                    def run(line, *a):
                        r = real(line, *a)
                        if line == "pmu_off":
                            k[0] += 1
                            if k[0] == n:
                                if lost: raise s9.Link("no answer")
                                return "[task] async log line", 0
                        return r
                    c.run = run; f(c); self.assertEqual(c.mem, end)

    def test_unknown_value_in_a_single_pack_stops_restore_before_the_first_write(self):
        own = next(i for i in s9.load_pack("jpegfix")["items"] if i["addr"] not in NEW or NEW[i["addr"]] == i["old"])
        c = Direct(ALL_ON | {own["addr"]: 0x1234}); self.refused(c, s9.menu_restore, c, quiet, SINGLES)

    def test_status_names_what_is_not_in_effect_yet(self):
        c = Direct(ALL_ON | {K["state"]: 0}); t = self.said(s9.menu_status, c); self.assertIn("RAW 位深 12bit", t); self.assertIn("下一张普通照片", t)
        c = Direct(ALL_ON | {s9.PICTURES: 0x100}); t = self.said(s9.menu_status, c); self.assertIn("暂时不能切换（0=100）", t); self.assertNotIn("下一张", t)

    def test_ctrl_c(self):
        c = Direct(STOCK); real, n = c.put, [0]
        def put(a, v):
            n[0] += 1
            if n[0] == 340: raise KeyboardInterrupt
            real(a, v)
        c.put = put
        with self.assertRaises(s9.Link): self.load(c)
        self.assertEqual(c.mem, STOCK)


class CommandLine(unittest.TestCase):
    """The same through a pseudo terminal and main()."""
    def go(self, cam, *args):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as o, contextlib.redirect_stderr(io.StringIO()) as e:
            rc = s9.main([*args, "--port", cam.port, "--state-dir", d])
        self.text = o.getvalue() + e.getvalue(); return rc
    def cam(self, mem, **kw): c = MockCamera(mem, **kw); self.addCleanup(c.close); return c

    def test_load(self):
        c = self.cam(STOCK); self.assertEqual(self.go(c, "load", "menu"), 0, self.text); self.assertEqual({a: c.mem[a] for a in NEW}, NEW)
        self.assertEqual(c.usb, 0); self.assertIn("USB 模式已恢复正常", self.text); self.assertEqual(c.ran, [s9.CLEAN_D, s9.DROP_I, Y["sync"], Y["sync"]])
    def test_restore_everything(self):
        c = self.cam(ALL_ON); self.assertEqual(self.go(c, "restore"), 0, self.text); self.assertEqual({a: c.mem[a] for a in STOCK}, STOCK)
    def test_status_and_mixing(self):
        c = self.cam(ALL_ON); self.assertEqual(self.go(c, "status"), 0, self.text); self.assertIn("RAW 位深 14bit", self.text); self.assertEqual(c.eqs, [])
        self.assertEqual(self.go(c, "load", "bracket"), 2); self.assertEqual(self.go(c, "load", "menu", "bracket"), 2); self.assertEqual(c.eqs, [])
    def test_dropped_characters(self):
        good = {(i["addr"], v) for i in K["items"] for v in (i["old"], i["new"])} | {(s9.SLOT, v) for v in (s9.PMU_OFF, s9.CLEAN_D, s9.DROP_I, Y["sync"])} | {(K["arm"], v) for v in (0, 0x100)}
        c = self.cam(STOCK, drop=0.001, seed=3); rc = self.go(c, "load", "menu"); self.assertTrue(set(c.eqs) <= good); mem = {a: c.mem[a] for a in STOCK}
        self.assertEqual(mem, NEW if rc == 0 else STOCK) if rc != 4 else self.assertIn("取下电池", self.text)


if __name__ == "__main__": unittest.main()
