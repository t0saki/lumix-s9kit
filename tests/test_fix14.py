# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""fix14.py on small made-up RW2 files: only the model name may change, and undo gives the same bytes back."""
import contextlib, io, os, struct, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fix14


def rw2(bits=14, model=b"DC-S9\0", body=4096):
    d = bytearray(fix14.HEAD + body)
    d[:8] = b"IIU\0" + struct.pack("<I", 0x18)
    rows = [(0x0A, 3, 1, bits), (0x10F, 2, 10, 0x484), (0x110, 2, len(model), 0x48E), (0x119, 7, 32, 0x48E + len(model))]
    struct.pack_into("<H", d, 0x18, len(rows))
    for i, r in enumerate(rows):
        struct.pack_into("<HHII", d, 0x1A + 12 * i, *r)
    d[0x484:0x48E + len(model)] = b"Panasonic\0" + model
    d[0x48E + len(model):0x4AE + len(model)] = bytes(range(1, 33))
    d[fix14.HEAD:] = os.urandom(body)
    return bytes(d)


def name(b):
    p, kind, count, at = fix14.tags(b[:fix14.HEAD])[0x110]
    return b[at:at + count]


class Fix14(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.d = Path(self.t.name); self.addCleanup(self.t.cleanup)

    def run_it(self, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return fix14.main([str(x) for x in a]), out.getvalue()

    def test_copy_leaves_the_original_alone(self):
        b = rw2(); f = self.d / "A.RW2"; f.write_bytes(b); os.utime(f, (1000, 2000))
        self.assertEqual(self.run_it(self.d)[0], 0)
        n = (self.d / "lr14/A.RW2").read_bytes()
        self.assertEqual(f.read_bytes(), b); self.assertEqual(name(n), b"DC-S5M2\0")
        diff = [i for i in range(len(b)) if b[i] != n[i]]
        p = fix14.tags(b[:fix14.HEAD])[0x110][0]
        self.assertTrue(diff and all(p + 4 <= i < p + 12 for i in diff)); self.assertEqual(n[len(b):], b"DC-S5M2\0")
        self.assertEqual((self.d / "lr14/A.RW2").stat().st_mtime, 2000)
        code, out = self.run_it(self.d)
        self.assertIn("改了 0 张，跳过 1 张", out); self.assertEqual((self.d / "lr14/A.RW2").read_bytes(), n)
        self.assertEqual([x.name for x in (self.d / "lr14").iterdir()], ["A.RW2"])

    def test_in_place_and_undo(self):
        b = rw2(); f = self.d / "A.RW2"; f.write_bytes(b)
        self.run_it("--in-place", f); n = f.read_bytes(); self.assertEqual(name(n), b"DC-S5M2\0")
        self.assertIn("已经改过", self.run_it("--in-place", f)[1]); self.assertEqual(f.read_bytes(), n)
        self.run_it("--undo", f); self.assertEqual(f.read_bytes(), b)
        self.assertIn("没有被本脚本改过", self.run_it("--undo", f)[1]); self.assertEqual(f.read_bytes(), b)

    def test_others_are_skipped(self):
        for i, b in enumerate((rw2(12), rw2(model=b"DC-S5M2\0"), rw2(model=b"DC-G9\0"), b"\xff\xd8\xff" * 3000, b"", rw2()[:3000])):
            f = self.d / f"{i}.RW2"; f.write_bytes(b)
            for mode in ("--in-place", "--undo"):
                code, out = self.run_it(mode, f)
                self.assertEqual(code, 0, out); self.assertIn("跳过 1 张", out); self.assertEqual(f.read_bytes(), b)

    def test_missing_file_is_a_failure(self):
        self.assertEqual(self.run_it(self.d / "no.RW2")[0], 1)


if __name__ == "__main__":
    unittest.main()
