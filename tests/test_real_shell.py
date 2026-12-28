# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""s9kit talking to the camera's ORIGINAL console code (task 0x11CA5E3A0 of the 2.1 image) in unicorn.
Needs unicorn and the owner's own unpacked image (S9_IMAGE_DIR, see build/image.py); skipped otherwise."""
import sys, tempfile, time, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "build")]
import s9kit
try: from shell_emu import Shell
except Exception as e: Shell, WHY = None, f"firmware image or unicorn not available: {e}"
else: WHY = ""


class Wire:
    def __init__(self, **kw): self.cam, self.buf, self.lines, self.cur = Shell(**kw), bytearray(), [], ""
    in_waiting = property(lambda self: len(self.buf))
    def write(self, d):
        for ch in d.decode("latin1"):
            if ch == "\r": self.lines.append(self.cur); self.cur = ""
            else: self.cur = self.cur[:-1] if ch == "\b" else self.cur + ch
        self.buf += self.cam.send(d)
    def read(self, n):
        if not self.buf: time.sleep(0.002)
        o = bytes(self.buf[:n]); del self.buf[:n]; return o
    def reset_input_buffer(self): self.buf.clear()
    def q(self, a): return int.from_bytes(self.cam.u.mem_read(a, 8), "little")


@unittest.skipIf(Shell is None, WHY)
class RealShell(unittest.TestCase):
    def session(self, **kw):
        w = Wire(**kw); c = s9kit.Console(w); c.sync(); return w, c

    def cycle(self, name):
        w, c = self.session(); ks = s9kit.load_packs([name]); it = ks[0]["items"]; said = []
        with tempfile.TemporaryDirectory() as d: s9kit.do_load(c, ks, d, say=said.append)
        self.assertEqual([w.q(i["addr"]) for i in it], [i["new"] for i in it])
        self.assertEqual(bytes(w.cam.u.mem_read(0x10F822680, 2)), b"\0\0"); self.assertTrue(c.usb_ok)
        self.assertEqual(sum(x.startswith("eq ") for x in w.lines), len(it))
        s9kit.do_status(c, ks, say=said.append); self.assertIn("已装载", said[-1])
        s9kit.do_restore(c, ks, say=said.append); self.assertEqual([w.q(i["addr"]) for i in it], [i["old"] for i in it])

    def test_bracket(self): self.cycle("bracket")
    def test_jpegfix(self): self.cycle("jpegfix")
    def test_raw14(self): self.cycle("raw14")
    def test_raw14auto(self): self.cycle("raw14auto")

    def test_menu(self):
        """353 writes and four runs of cache code. The emulated console answers at once, so waiting for more output is pointless."""
        w, c = self.session(); k = s9kit.menu_pack(); said = []; before = {i["addr"]: w.q(i["addr"]) for i in k["items"]}
        def read(done, timeout):
            b = ""
            while w.buf and not (b and done(b)): b += w.read(len(w.buf)).decode("latin1")
            return b
        c._read = read
        with tempfile.TemporaryDirectory() as d: s9kit.menu_load(c, d, said.append)
        self.assertEqual({i["addr"]: w.q(i["addr"]) for i in k["items"]}, {i["addr"]: i["new"] for i in k["items"]})
        self.assertEqual((w.q(k["state"]), w.q(k["arm"]), w.q(s9kit.SLOT)), (0, 0x100, s9kit.PMU_OFF)); self.assertEqual(w.lines.count("pmu_off"), 4)
        s9kit.menu_status(c, said.append); self.assertIn("已装载", said[-1]); s9kit.menu_restore(c, said.append)
        self.assertEqual({i["addr"]: w.q(i["addr"]) for i in k["items"]}, before); self.assertEqual((w.q(k["arm"]), w.q(s9kit.SLOT)), (0, s9kit.PMU_OFF))

    def test_other_model_is_refused(self):
        w, c = self.session(model=b"DC-S5M2\0")
        with self.assertRaises(s9kit.Refuse): s9kit.do_load(c, s9kit.load_packs(["bracket"]), "/nonexistent", say=print)
        self.assertFalse(any(x.startswith(("eq ", "write_ow")) for x in w.lines))

    def test_unknown_value_is_refused(self):
        w, c = self.session(poke={0x11D848898: 0x1234})
        with self.assertRaises(s9kit.Refuse): s9kit.do_load(c, s9kit.load_packs(["bracket"]), "/nonexistent", say=print)
        self.assertFalse(any(x.startswith("eq ") for x in w.lines))


if __name__ == "__main__": unittest.main()
