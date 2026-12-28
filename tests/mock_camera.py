# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Pseudo-terminal stand-in for the camera console, with fault injection. Behaviour follows the 2.1 disassembly."""
import os, pty, random, re, select, threading, tty


class MockCamera:
    def __init__(self, mem, fw="0210", model="DC-S9", drop=0.0, seed=1, dead_after=None, stuck=(), log_every=0,
                 log_on_eq=False, eat_reply=None, usb_stuck=False, hang_up_after=None, lose_enter=()):
        self.mem, self.fw, self.model, self.drop, self.dead_after = dict(mem), fw, model, drop, dead_after
        self.stuck, self.log_every, self.log_on_eq, self.eat_reply = set(stuck), log_every, log_on_eq, eat_reply
        self.usb, self.usb_stuck, self.hang_up_after = 1, usb_stuck, hang_up_after   # hang_up: the tty disappears
        self.lose_enter, self.eq_enters = set(lose_enter), 0                         # n-th Enter of an eq is lost
        self.rnd, self.eqs, self.cmds, self.stat, self.alive = random.Random(seed), [], [], 0, True
        self.ran = []                                                                # routines started through pmu_off
        self.m, self.s = pty.openpty(); tty.setraw(self.m); tty.setraw(self.s); self.port = os.ttyname(self.s)
        self.t = threading.Thread(target=self.loop, daemon=True); self.t.start()

    def close(self):
        self.alive = False; self.t.join(2)
        for f in (self.m, self.s):
            try: os.close(f)
            except OSError: pass

    def out(self, t): os.write(self.m, t.encode())

    def loop(self):
        line = ""; self.out("\r\n>")
        while self.alive:
            if not select.select([self.m], [], [], 0.05)[0]: continue
            for ch in os.read(self.m, 4096).decode("latin1"):
                if self.drop and self.rnd.random() < self.drop: continue
                if ch == "\r" and line.startswith("eq "):
                    self.eq_enters += 1
                    if self.eq_enters in self.lose_enter: continue
                if ch == "\r":
                    self.out("\r\n"); self.execute(line); line = ""
                    if not self.alive: return
                    self.out(">")
                elif ch in "\b\x7f":
                    if line: line = line[:-1]; self.out("\b \b")
                    else: self.out("\a")
                elif " " <= ch <= "~" and len(line) < 255: line += ch; self.out(ch)
                else: self.out("\a")

    def execute(self, line):
        w = line.split(); self.cmds.append(line)
        if not w: return
        if self.hang_up_after is not None and len(self.eqs) >= self.hang_up_after:
            self.alive = False; os.close(self.m); os.close(self.s); return
        known = w[0] in ("echo", "version", "dq", "eq", "write_ow", "read_ow", "pmu_off")
        self.command(w, line)
        if known: self.out("\x1b[0m")                    # 0x11CA58FC0 runs after every recognised command

    def command(self, w, line):
        if self.log_every and self.eqs and len(self.cmds) % self.log_every == 0: self.out("[task] async log line\r\n")
        if w[0] == "echo": self.out(" ".join(w[1:]).replace("${_STAT}", str(self.stat)) + "\r\n"); self.stat = 0; return
        r = 0
        if w[0] == "version":
            self.out(f"Version: {self.fw}\r\nDate:    0825\r\nTime:    0314\r\nName:    138c\r\nModelname:     {self.model}\r\nFirmModelname: S9___\r\n")
        elif w[0] == "dq":
            a, e = int(w[1], 16), int(w[2], 16)
            if a % 8 or e % 8: self.out("invalidate address value.\r\n"); self.stat = 1; return
            while a <= e: self.out(f"{a:016X}:{self.mem.get(a, 0):016X} {self.mem.get(a + 8, 0):016X}\r\n"); a += 16
        elif w[0] == "eq":
            if self.dead_after is not None and len(self.eqs) >= self.dead_after: self.alive = False; return
            a, v = int(w[1], 16), int(w[2], 16); self.eqs.append((a, v))
            if a not in self.stuck: self.mem[a] = v
            if self.log_on_eq: self.out("[task] async log line\r\n")
        elif w[0] == "write_ow":
            assert w[1:] == ["9340", "0"], line
            if not self.usb_stuck: self.usb = 0
        elif w[0] == "pmu_off": self.ran.append(self.mem[0x11F60C2E0])
        elif w[0] == "read_ow": self.out(f"{self.usb:04X}\r\n")
        else: self.out(f"'{w[0]}' is invalid command.\r\n"); return     # _STAT keeps its old value
        self.stat = r
