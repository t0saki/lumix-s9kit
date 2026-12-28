# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
import contextlib, io, json, os, signal, subprocess, sys, time, tempfile, unittest, unittest.mock
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import s9kit
from mock_camera import MockCamera

PACKS = s9kit.load_packs(["bracket", "jpegfix", "raw14"])
AUTO = s9kit.load_pack("raw14auto")["items"]
STOCK = {a: v for k in PACKS for a, v in k["anchors"]} | {i["addr"]: i["old"] for k in PACKS for i in k["items"]} | {i["addr"]: i["old"] for i in AUTO}
STOCK |= {i["addr"]: i["old"] for i in s9kit.menu_pack()["items"]} | {a: v[0] for a, v in s9kit.menu_pack()["vars"].items()} | {s9kit.SLOT: s9kit.PMU_OFF}
RAW = s9kit.load_pack("raw14")["items"]


class Base(unittest.TestCase):
    def cam(self, poke=None, **kw):
        c = MockCamera(STOCK | (poke or {}), **kw); self.addCleanup(c.close); return c

    def go(self, cam, *args):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as o, contextlib.redirect_stderr(io.StringIO()) as e:
            rc = s9kit.main([*args, "--port", cam.port, "--state-dir", d])
            self.files = [json.loads(p.read_text()) for p in Path(d).glob("*.restore.json")]
        self.text = o.getvalue() + e.getvalue(); return rc

    def assertStock(self, cam): self.assertEqual({a: cam.mem[a] for a in STOCK}, STOCK)


class Normal(Base):
    def test_full_cycle(self):
        c = self.cam()
        self.assertEqual(self.go(c, "status"), 0); self.assertEqual(c.eqs, []); self.assertEqual(c.usb, 0)
        self.assertEqual(self.go(c, "load", "bracket", "jpegfix", "raw14"), 0, self.text)
        self.assertEqual(c.usb, 0); self.assertEqual(len(self.files[0]["items"]), sum(len(k["items"]) for k in PACKS))
        for k in PACKS:
            for i in k["items"]: self.assertEqual(c.mem[i["addr"]], i["new"])
        n = len(c.eqs); self.assertEqual(self.go(c, "load", "bracket"), 0); self.assertEqual(len(c.eqs), n)
        self.assertEqual(self.go(c, "restore"), 0, self.text); self.assertStock(c)

    def test_usb_cleared_before_first_write(self):
        c = self.cam(); self.go(c, "load", "bracket")
        first = next(i for i, x in enumerate(c.cmds) if x.startswith("eq ")); self.assertIn("write_ow 9340 0", c.cmds[:first])

    def test_packs_independent(self):
        c = self.cam(); self.go(c, "load", "bracket", "raw14"); self.assertEqual(self.go(c, "restore", "raw14"), 0)
        self.assertEqual(c.mem[RAW[0]["addr"]], RAW[0]["old"]); self.assertEqual(c.mem[0x11D848890], 0x0000000600000301)


class SharedSites(Base):
    """raw14 and raw14auto change two of the same addresses."""
    def test_only_one_at_a_time(self):
        for on, other in (("raw14", "raw14auto"), ("raw14auto", "raw14")):
            c = self.cam(); self.assertEqual(self.go(c, "load", on), 0, self.text); n = len(c.eqs)
            self.assertEqual(self.go(c, "load", other), 2); self.assertIn(f"restore {on}", self.text); self.assertEqual(len(c.eqs), n)
            self.assertEqual(self.go(c, "status"), 0, self.text); self.assertIn(f"与 {on} 二选一", self.text)
            self.assertEqual(self.go(c, "restore", on), 0, self.text); self.assertStock(c)
            self.assertEqual(self.go(c, "load", other), 0, self.text)
    def test_restoring_the_other_one_leaves_no_half_pack(self):
        for on, other in (("raw14", "raw14auto"), ("raw14auto", "raw14")):
            c = self.cam(); self.go(c, "load", on, "bracket"); self.assertEqual(self.go(c, "restore", other), 0, self.text)
            self.assertEqual({i["addr"]: c.mem[i["addr"]] for i in RAW + AUTO}, {i["addr"]: i["old"] for i in RAW + AUTO})
            self.assertEqual(c.mem[0x11D848890], 0x0000000600000301)
    def test_remains_of_the_other_one_block_loading(self):
        for on, other in ((RAW, "raw14auto"), (AUTO, "raw14")):
            shared = {i["addr"] for i in RAW} & {i["addr"] for i in AUTO}
            for site in [i for i in on if i["addr"] not in shared]:
                c = self.cam({site["addr"]: site["new"]}); self.assertEqual(self.go(c, "load", other), 2); self.assertEqual(c.eqs, [])
                self.assertIn("有残留", self.text); self.assertEqual(self.go(c, "restore"), 0, self.text); self.assertStock(c)
    def test_status_reports_remains(self):
        c = self.cam(); self.go(c, "load", "raw14auto"); c.mem[RAW[0]["addr"]] = RAW[0]["new"]
        self.go(c, "status"); self.assertIn("raw14 有残留", self.text)
    def test_status_of_a_single_pack_knows_its_rival(self):
        c = self.cam(); self.go(c, "load", "raw14"); self.go(c, "status", "raw14auto"); self.assertIn("与 raw14 二选一", self.text)
    def test_not_together(self): c = self.cam(); self.assertEqual(self.go(c, "load", "raw14", "raw14auto"), 2); self.assertEqual(c.eqs, [])


class Refusals(Base):
    def refuse(self, c, *args, usb=0):
        self.assertEqual(self.go(c, *args), 2, self.text); self.assertEqual(c.eqs, []); self.assertEqual(c.usb, usb)
        self.assertIn("不受支持" if usb else "USB 模式已恢复", self.text)
    def test_wrong_version(self): self.refuse(self.cam(fw="0209"), "load", "bracket", usb=1)
    def test_wrong_model(self): self.refuse(self.cam(model="DC-S5M2"), "load", "bracket", usb=1)
    def test_longer_version_is_not_a_match(self): self.refuse(self.cam(fw="02101"), "load", "bracket", usb=1)
    def test_anchor(self): self.refuse(self.cam({0x11C400000: 1}), "load", "bracket")
    def test_unknown_value(self):
        c = self.cam({RAW[1]["addr"]: 0x1234}); self.refuse(c, "load", "raw14"); self.refuse(c, "restore", "raw14")
    def test_one_bad_pack_blocks_all(self): self.refuse(self.cam({RAW[1]["addr"]: 0x1234}), "load", "bracket", "raw14")
    def test_partial_then_restore(self):
        c = self.cam({RAW[0]["addr"]: RAW[0]["new"]}); self.refuse(c, "load", "raw14")
        self.assertEqual(self.go(c, "restore", "raw14"), 0); self.assertStock(c)


class Faults(Base):
    def test_write_does_not_stick(self):
        c = self.cam(stuck=[RAW[-1]["addr"]]); self.assertEqual(self.go(c, "load", "raw14"), 3); self.assertStock(c); self.assertIn("全部撤销", self.text)
    def test_usb_stuck_means_no_write(self):
        c = self.cam(usb_stuck=True); self.assertEqual(self.go(c, "load", "bracket"), 3); self.assertEqual(c.eqs, [])
    def test_cable_dies(self):
        c = self.cam(dead_after=2); self.assertEqual(self.go(c, "load", "raw14"), 4, self.text); self.assertEqual(len(self.files), 1); self.assertIn("取下电池", self.text)
    def drops(self, seed):
        good = {(i["addr"], v) for k in PACKS for i in k["items"] for v in (i["old"], i["new"])}
        c = self.cam(drop=0.003 + 0.002 * seed, seed=seed); rc = self.go(c, "load", "bracket", "raw14")
        self.assertTrue(set(c.eqs) <= good)                # a lost character may never reach a wrong address
        if rc == 0:
            for i in RAW: self.assertEqual(c.mem[i["addr"]], i["new"])
        elif rc in (2, 3): self.assertStock(c)
        else: self.assertEqual(rc, 4); self.assertIn("取下电池", self.text)
    def test_log_line_during_writes_is_tolerated(self):
        c = self.cam(log_on_eq=True); self.assertEqual(self.go(c, "load", "bracket"), 0, self.text)
    def test_occasional_log_lines_do_not_corrupt(self):
        for n in (3, 7):
            c = self.cam(log_every=n); self.assertEqual(self.go(c, "load", "bracket"), 0, self.text); self.assertTrue(c.eqs)
    def test_lost_enter_on_write(self):
        c = self.cam(lose_enter=[2]); self.assertEqual(self.go(c, "load", "raw14"), 3, self.text); self.assertStock(c)
    def test_lost_enter_during_rollback(self):
        c = self.cam(stuck=[RAW[-1]["addr"]], lose_enter=[5]); self.assertEqual(self.go(c, "load", "raw14"), 3, self.text); self.assertStock(c)
    def test_tty_disappears_during_load(self):
        c = self.cam(hang_up_after=2); self.assertEqual(self.go(c, "load", "raw14"), 4, self.text); self.assertIn("取下电池", self.text)
    def test_tty_disappears_during_restore(self):
        c = self.cam({i["addr"]: i["new"] for i in RAW}, hang_up_after=2)
        self.assertEqual(self.go(c, "restore", "raw14"), 4, self.text); self.assertIn("只剩一半", self.text)
    def test_ctrl_c_during_load_and_restore(self):
        real, n = s9kit.Console.put, [0]
        def put(con, a, v):
            n[0] += 1
            if n[0] == 3: raise KeyboardInterrupt
            real(con, a, v)
        with unittest.mock.patch.object(s9kit.Console, "put", put):
            c = self.cam(); self.assertEqual(self.go(c, "load", "raw14"), 3, self.text); self.assertStock(c)
            n[0] = 0; c = self.cam({i["addr"]: i["new"] for i in RAW}); self.assertEqual(self.go(c, "restore", "raw14"), 4, self.text)
        self.assertEqual(self.go(c, "restore", "raw14"), 0); self.assertStock(c)
    def test_closing_the_terminal_undoes_the_load(self):
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            c = self.cam()
            with tempfile.TemporaryDirectory() as d:
                p = subprocess.Popen([sys.executable, "-B", s9kit.__file__, "load", "jpegfix", "--port", c.port, "--state-dir", d],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                end = time.time() + 30
                while len(c.eqs) < 3 and time.time() < end: time.sleep(0.01)
                p.stdout.close(); p.send_signal(sig); p.wait(40)       # output is gone as well
            self.assertGreaterEqual(len(c.eqs), 3); self.assertStock(c)
    def test_output_failure_does_not_stop_undo(self):
        c = self.cam(stuck=[RAW[-1]["addr"]])
        with unittest.mock.patch("builtins.print", side_effect=BrokenPipeError): self.assertEqual(self.go(c, "load", "raw14"), 3)
        self.assertStock(c)
    def test_full_disk_log_does_not_matter(self):
        c = self.cam()
        class Full:
            def write(self, t): raise OSError(28, "No space left on device")
        with s9kit.open_port(c.port) as ser, tempfile.TemporaryDirectory() as d:
            con = s9kit.Console(ser, Full()); con.sync(); s9kit.do_load(con, s9kit.load_packs(["bracket"]), d, say=lambda t: None)
        self.assertEqual(c.mem[0x11D848890], 0x0000000600000301)
    def test_no_port_warns(self):
        with contextlib.redirect_stderr(io.StringIO()) as e, tempfile.TemporaryDirectory() as d:
            self.assertEqual(s9kit.main(["status", "--port", "/dev/does-not-exist", "--state-dir", d]), 3)
        self.assertIn("usb-normal", e.getvalue())
    def test_anchor_mismatch_still_allows_usb_normal(self):
        c = self.cam({0x11C400000: 1}); self.assertEqual(self.go(c, "usb-normal"), 0); self.assertEqual(c.usb, 0)


for _n in range(6): setattr(Faults, f"test_dropped_characters_seed{_n}", lambda self, n=_n: self.drops(n))


class PackRules(unittest.TestCase):
    def test_forbidden_regions(self):
        for a in (0x10F822680, 0x10F9163F8, 0x10F926000, 0x11E5AA2D0, 0x11C336004):
            with self.assertRaises(s9kit.Refuse): s9kit.check_addr(a)
    def test_overlap(self):
        with self.assertRaises(s9kit.Refuse): s9kit.load_packs(["raw14", "raw14"])


if __name__ == "__main__": unittest.main()
