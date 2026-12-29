#!/bin/sh
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
# Every test in its own process, 16 at a time (they mostly wait on the serial timeouts). PY=python to override.
cd "$(dirname "$0")" && PY=${PY:-python3}
"$PY" - <<'P' | xargs -P 16 -I{} sh -c '"$0" -m unittest -q {} >/dev/null 2>.{}.log && { echo "ok   {}"; rm -f .{}.log; } || { echo "FAIL {}"; cat .{}.log; exit 1; }' "$PY"
import unittest
def walk(s):
    for t in s:
        if isinstance(t, unittest.TestSuite): yield from walk(t)
        else: print(t.id())
list(walk(unittest.defaultTestLoader.loadTestsFromNames(["test_s9kit", "test_menu", "test_real_shell", "test_up", "test_card"])))
P
