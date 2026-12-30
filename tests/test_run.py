# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""run.sh itself: a skipped test is named as such, a failure and an empty list end with an error."""
import os, subprocess, sys, tempfile, unittest
from pathlib import Path

RUN = Path(__file__).resolve().parent / "run.sh"
TESTS = """import unittest
class T(unittest.TestCase):
    def test_good(self): pass
    def test_left_out(self): self.skipTest("nothing here")
    def test_bad(self): self.fail("wrong")
@unittest.skipIf(True, "no image")
class U(unittest.TestCase):
    def test_all(self): pass
"""


class Run(unittest.TestCase):
    def go(self, *words, py=sys.executable):
        with tempfile.TemporaryDirectory() as d:
            s = RUN.read_text(encoding="utf-8"); i = s.index("MODULES = ["); j = s.index("\n", i); Path(d, "run.sh").write_text(s[:i] + 'MODULES = ["test_x"]' + s[j:], encoding="utf-8"); Path(d, "test_x.py").write_text(TESTS)
            r = subprocess.run(["sh", str(Path(d, "run.sh")), *words], env=os.environ | {"PY": py, "JOBS": "2"}, capture_output=True, text=True); return r.returncode, r.stdout.splitlines()

    def test_says_what_happened(self):
        code, out = self.go(); self.assertEqual((code, out[-1]), (1, "1 ok, 2 skipped, 1 failed"))
        for line in ("ok   test_x.T.test_good", "skip test_x.T.test_left_out: 'nothing here'", "skip test_x.U.test_all: 'no image'", "FAIL test_x.T.test_bad"): self.assertIn(line, out)
        self.assertEqual(self.go("good"), (0, ["ok   test_x.T.test_good", "1 ok, 0 skipped, 0 failed"]))

    def test_nothing_run_is_an_error(self):
        self.assertEqual(self.go("no such name"), (1, [])); self.assertNotEqual(self.go(py="/nonexistent/python")[0], 0)
        here = {p.stem for p in RUN.parent.glob("test_*.py")}; s = RUN.read_text(encoding="utf-8"); self.assertFalse([n for n in here if f'"{n}"' not in s])      # every file is in the list


if __name__ == "__main__": unittest.main()
