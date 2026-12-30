#!/bin/sh
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
# Every test in its own process, 16 at a time (they mostly wait on the serial timeouts). PY=python and JOBS=4 to override.
# Words after run.sh: only tests with one of them in their name. Skipped tests are listed with the reason: they were not run.
cd "$(dirname "$0")" && exec "${PY:-python3}" - "${JOBS:-16}" "$@" <<'P'
import re, subprocess, sys, unittest
from concurrent.futures import ThreadPoolExecutor
MODULES = ["test_s9kit", "test_menu", "test_real_shell", "test_up", "test_card", "test_video60", "test_fix14", "test_video_load", "test_video", "test_video_e2e", "test_whole", "test_timing", "test_run"]
sys.path.insert(0, ".")
def walk(s):
    for t in s:
        if isinstance(t, unittest.TestSuite): yield from walk(t)
        else: yield t.id()
def one(t):
    r = subprocess.run([sys.executable, "-m", "unittest", "-v", t], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    skip = re.search(r"\.\.\. skipped (.*)$", r.stderr, re.M)
    if r.returncode and "NO TESTS RAN" not in r.stderr or not re.search(r"^Ran [1-9]", r.stderr, re.M) and not skip: print(f"FAIL {t}\n{r.stderr}", flush=True); return "failed"
    print(f"skip {t}: {skip[1]}" if skip else f"ok   {t}", flush=True); return "skipped" if skip else "ok"
tests = [t for t in walk(unittest.defaultTestLoader.loadTestsFromNames(MODULES)) if not sys.argv[2:] or any(w in t for w in sys.argv[2:])]
if not tests: sys.exit("no tests found")
with ThreadPoolExecutor(int(sys.argv[1])) as p: got = list(p.map(one, tests))
n = {k: got.count(k) for k in ("ok", "skipped", "failed")}; print(", ".join(f"{v} {k}" for k, v in n.items())); sys.exit(n["failed"] > 0)
P
