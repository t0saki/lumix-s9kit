# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
import os, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import up


class Up(unittest.TestCase):
    def go(self, serial, service, codes=()):
        """serial/service: answers over time, the last one repeats. Returns exit code and the tools that ran."""
        ran, codes = [], list(codes); clock = [0.0]
        def seq(xs):
            xs = list(xs); return lambda: xs.pop(0) if len(xs) > 1 else xs[0]
        def tool(*a): ran.append(a[1:]); return codes.pop(0) if codes else 0
        def sleep(s): clock[0] += s
        with mock.patch.multiple(up, serial_there=seq(serial), service_there=seq(service), tool=tool, say=lambda t: None), \
             mock.patch.object(up.time, "sleep", sleep), mock.patch.object(up.time, "monotonic", lambda: clock[0]):
            return up.main(), ran

    ON, LOAD = ("enable-console", "--confirm"), ("load", "menu")

    def test_whole_way(self): self.assertEqual(self.go([False] * 6 + [True], [False, True]), (0, [self.ON, self.LOAD]))
    def test_already_serial(self): self.assertEqual(self.go([True], [False]), (0, [self.LOAD]))
    def test_no_camera(self): self.assertEqual(self.go([False], [False]), (2, []))
    def test_switch_fails(self): self.assertEqual(self.go([False], [True], [1]), (3, [self.ON]))
    def test_never_replugged(self): self.assertEqual(self.go([False], [True]), (3, [self.ON]))
    def test_load_result_is_passed_on(self): self.assertEqual(self.go([True], [False], [4]), (4, [self.LOAD]))

    def test_ctrl_c_waits_for_the_undo(self):
        """Both processes get Ctrl-C, as in a terminal; the tool must be able to finish."""
        with tempfile.TemporaryDirectory() as d:
            slow = Path(d) / "slow.py"
            slow.write_text("import time\nprint('ready', flush=True)\ntry: time.sleep(20)\nexcept KeyboardInterrupt: time.sleep(1.5); print('undone', flush=True); raise SystemExit(3)\n")
            p = subprocess.Popen([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(Path(up.__file__).parent)!r}); import up; sys.exit(up.tool({str(slow)!r}))"],
                                 stdout=subprocess.PIPE, text=True, start_new_session=True)
            self.assertEqual(p.stdout.readline(), "ready\n"); time.sleep(0.2); os.killpg(p.pid, signal.SIGINT)
            self.assertEqual(p.communicate(timeout=10)[0], "undone\n"); self.assertEqual(p.returncode, 3)


if __name__ == "__main__": unittest.main()
