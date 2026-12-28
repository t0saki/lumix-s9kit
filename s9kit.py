#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyserial>=3.5"]
# ///
"""s9kit - load small, checked feature packs into the RAM of a LUMIX DC-S9 (firmware 2.1 / 0210).

Every write is preceded by: exact model + version, anchors, and ALL old values. One mismatch = nothing is written.
Never writes flash, never touches the calibration mirror. There is deliberately no --force.
"""
import argparse, datetime, json, os, re, signal, sys, time
from pathlib import Path

try: from termios import error as TtyError             # raised by pyserial when the cable is pulled
except ImportError: TtyError = OSError

HERE = Path(__file__).resolve().parent
MODEL, FW = "DC-S9", "0210"
VID, PID = 0x04DA, 0xFFFE
LINE_MAX = 255                                       # camera shell line buffer
NEVER = (0x10F810000, 0x10F916400)                   # calibration / settings mirror
WRITABLE = [(0x11C336000, 0x11E5AA2D0)]              # main program image only
ROW = re.compile(r"^([0-9A-F]{16}):([0-9A-F]{16}) ([0-9A-F]{16})$")
PROMPT = r"\r\n(?:\x1b\[0m)?>"                         # the shell resets the text colour before each prompt
ORDER = {"data": 0, "code": 1}
OFF_HINT = "关机，取下电池静置 1 分钟以上"


class Refuse(Exception): """Precondition failed. Nothing has been written."""
class Link(Exception): """Serial trouble or an unexpected answer."""
class Broken(Exception): """Memory is left half changed."""


def tell(text, err=False):
    """Messages must never be able to stop a rollback (closed terminal, broken pipe, odd encoding)."""
    try: print(text, file=sys.stderr if err else sys.stdout, flush=True)
    except (OSError, ValueError): pass                # ValueError covers encoding errors and closed files


def ignore_signals():
    """Putting memory back takes seconds and must not be cut short."""
    for n in ("SIGINT", "SIGTERM", "SIGHUP"):
        try: signal.signal(getattr(signal, n), signal.SIG_IGN)
        except (AttributeError, ValueError): pass


# ---------------------------------------------------------------- packs
def check_addr(a):
    if a % 8: raise Refuse(f"{a:X} 未按 8 字节对齐")
    if a < NEVER[1] and a + 8 > NEVER[0]: raise Refuse(f"{a:X} 位于校准/设置区，禁止写入")
    if not any(s <= a and a + 8 <= e for s, e in WRITABLE): raise Refuse(f"{a:X} 不在允许写入的范围")


def load_pack(ref):
    p = Path(ref) if str(ref).endswith(".json") else HERE / "packs" / f"{ref}.json"
    if not p.is_file(): raise Refuse(f"找不到功能包 {ref}（可用：{', '.join(all_packs())}）")
    k = json.loads(p.read_text(encoding="utf-8"))
    if k.get("format") != "s9kit-1" or (k["model"], k["fw"]) != (MODEL, FW): raise Refuse(f"{p.name} 不适用于 {MODEL} {FW}")
    k["anchors"] = [(int(a, 16), int(v, 16)) for a, v in k["anchors"]]
    k["items"] = [dict(i, addr=int(i["addr"], 16), old=int(i["old"], 16), new=int(i["new"], 16)) for i in k["items"]]
    seen = set()
    for i in k["items"]:
        check_addr(i["addr"])
        if i["addr"] in seen or i["old"] == i["new"] or i["kind"] not in ORDER: raise Refuse(f"{p.name} 条目有误：{i['name']}")
        seen.add(i["addr"])
    if len(k["anchors"]) < 3 or seen & {a for a, _ in k["anchors"]}: raise Refuse(f"{p.name} 锚点不合格")
    k["items"].sort(key=lambda i: ORDER[i["kind"]])
    return k


def all_packs(): return sorted(p.stem for p in (HERE / "packs").glob("*.json"))


def load_packs(refs):
    ks = [load_pack(r) for r in refs]; addrs = [i["addr"] for k in ks for i in k["items"]]
    if len(set(addrs)) != len(addrs): raise Refuse("所选功能包改动了同一处，不能一起装")
    return ks


# ---------------------------------------------------------------- console
class Console:
    def __init__(self, ser, log=None):
        self.s, self.n, self.logf, self.usb_ok, self.foreign = ser, 0, log, False, False

    def _flush(self):
        try: self.s.reset_input_buffer()
        except TtyError as e: raise Link(f"连接断开：{e}")

    def log(self, d, t):
        try:
            if self.logf: self.logf.write(f"{time.time():.3f} {d} {t!a}\n"); self.logf.flush()
        except (OSError, ValueError): self.logf = None  # a full disk must not get in the way

    def _read(self, done, timeout):
        buf, end = "", time.monotonic() + timeout
        while time.monotonic() < end:
            b = self.s.read(max(1, self.s.in_waiting))
            if b:
                buf += b.decode("latin1")
                if done(buf): break
        self.log("<", buf); return buf

    def _clear_line(self):
        self.s.write(b"\b" * LINE_MAX); self._read(lambda b: False, 0.3); self._flush()

    def sync(self):
        """Erase a half-typed line, then prove an idle shell is answering."""
        self._clear_line(); out, _ = self.run("echo s9kit")
        if out != "s9kit": raise Link(f"控制台没有正常应答：{out[:80]!r}")

    def _type(self, line):
        """Type without Enter; only a letter-perfect echo lets the caller press Enter."""
        if len(line) > LINE_MAX or not (line.isascii() and line.isprintable()): raise ValueError(line)
        for _ in range(3):
            self._flush(); self.log(">", line); self.s.write(line.encode())
            got = self._read(lambda b: len(b) >= len(line), 1.5)
            if got == line: got += self._read(lambda b: True, 0.03)
            if got == line: return
            self._clear_line()
        raise Link(f"回显不一致，命令没有提交：{line[:60]}")

    def run(self, line, timeout=3.0):
        self._type(line); self.s.write(b"\r")
        out = self._read(lambda b: re.search(PROMPT + r"\Z", b), timeout); end = re.search(PROMPT + r"\Z", out)
        if not end: raise Link(f"命令没有结束提示：{line[:60]}")
        self.n += 1; tag = f"Q{self.n:05d}"
        self._type(f"echo {tag}_${{_STAT}}"); self.s.write(b"\r")
        st = self._read(lambda b: re.search(tag + r"_-?\d+" + PROMPT + r"\Z", b), timeout)
        m = re.fullmatch(r"\r\n" + tag + r"_(-?\d+)" + PROMPT, st)
        if not m: raise Link(f"没有读到命令状态：{line[:60]}")
        return out[:end.start()].strip("\r\n"), int(m.group(1))

    def _read_block(self, a, n):
        rows = (n + 1) // 2
        out, st = self.run(f"dq {a:X} {a + 16 * (rows - 1):X}", 5)    # inclusive end, must be 8-aligned too
        lines = [x for x in out.replace("\r", "").split("\n") if x]
        if st or len(lines) != rows: raise Link(f"读取 {a:X} 失败：状态 {st}，{len(lines)}/{rows} 行")
        vals = []
        for i, x in enumerate(lines):
            m = ROW.match(x)
            if not m or int(m[1], 16) != a + 16 * i: raise Link(f"读取 {a:X} 返回了异常内容 {x!r}")
            vals += [int(m[2], 16), int(m[3], 16)]
        return vals[:n]

    def read(self, addr, count=1):
        """Reads are harmless, so a stray log line only costs a retry."""
        res = []
        while len(res) < count:
            a, n = addr + 8 * len(res), min(count - len(res), 64)
            for t in range(3):
                try: res += self._read_block(a, n); break
                except Link:
                    if t == 2: raise
                    self._clear_line()
        return res

    def put(self, addr, val):
        """One write, never repeated blindly: afterwards the memory itself is the judge."""
        check_addr(addr); err = None
        try:
            out, st = self.run(f"eq {addr:X} {val:016X}")
            if st or out: err = f"状态 {st} {out[:60]!r}"
        except Link as e: err = str(e); self._clear_line()
        got = self.read(addr)[0]
        if got != val: raise Link(f"写入 {addr:X} 后读回 {got:016X}，应为 {val:016X}" + (f"（{err}）" if err else ""))


def usb_normal(c):
    """Serial mode (setting 9340) is saved at power-off and would disable normal USB. Clear it, then prove it."""
    for _ in range(3):
        try:
            _, st = c.run("write_ow 9340 0"); r, _ = c.run("read_ow 9340")
            if st == 0 and re.fullmatch(r"(?:0x)?0+", r.strip()): c.usb_ok = True; return
        except Link: c._clear_line()
    raise Link("USB 模式没有恢复")


def check_model(c):
    """Exact model and version, then immediately leave serial mode so no later exit can strand it."""
    out, _ = c.run("version", 5)
    m = re.search(r"^Modelname:\s*(\S+)\s*$", out, re.M); v = re.search(r"^Version:\s*(\S+)\s*$", out, re.M)
    if not m or not v or (m[1], v[1]) != (MODEL, FW): c.foreign = True; raise Refuse(f"不是 {MODEL} 固件 {FW}，相机回答：{out[:200]!r}")
    usb_normal(c)


def identify(c, ks):
    check_model(c)
    for a, want in {a: v for k in ks for a, v in k["anchors"]}.items():
        got = c.read(a)[0]
        if got != want: raise Refuse(f"固件核对点 {a:X} 不符（{got:016X}）")


def survey(c, k):
    """Read all sites of a pack using as few ranged reads as possible."""
    vals, addrs = {}, sorted(i["addr"] for i in k["items"])
    while addrs:
        lo = addrs[0]; run = [a for a in addrs if a < lo + 512]
        block = c.read(lo, (run[-1] - lo) // 8 + 1)
        vals.update({a: block[(a - lo) // 8] for a in run}); addrs = addrs[len(run):]
    return [vals[i["addr"]] for i in k["items"]]


def state(k, vals):
    if all(v == i["old"] for i, v in zip(k["items"], vals)): return "原厂"
    if all(v == i["new"] for i, v in zip(k["items"], vals)): return "已装载"
    if all(v in (i["old"], i["new"]) for i, v in zip(k["items"], vals)): return "只装了一部分"
    return "有未知改动"


# ---------------------------------------------------------------- actions
def save_restore(path, ks):
    path.parent.mkdir(parents=True, exist_ok=True); tmp = path.with_suffix(".tmp")
    doc = dict(format="s9kit-restore-1", packs=[k["id"] for k in ks],
               items=[dict(addr=f"{i['addr']:X}", was=f"{i['old']:016X}", new=f"{i['new']:016X}") for k in ks for i in k["items"]])
    with open(tmp, "x") as f: json.dump(doc, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path); d = os.open(path.parent, os.O_RDONLY); os.fsync(d); os.close(d)


FAULTS = (Link, OSError, TtyError, KeyboardInterrupt)


def undo(c, items):
    """Put stock values back. One stubborn site must not stop the others; only our own value is ever replaced."""
    left = []
    for i in reversed(items):
        for t in range(3):
            try:
                v = c.read(i["addr"])[0]
                if v == i["new"]: c.put(i["addr"], i["old"])
                elif v != i["old"]: left.append(i)
                break
            except (Link, OSError, TtyError):
                if t == 2: left.append(i); break
                try: c.sync()
                except (Link, OSError, TtyError): return left + [x for x in items if x not in left]
    return left


def rollback(c, touched):
    ignore_signals()
    try: c.sync()
    except FAULTS: pass
    try: left = undo(c, touched)
    except KeyboardInterrupt: raise Broken("撤销被打断")
    if left: raise Broken("可能没有还原：" + "、".join(f"{i['addr']:X}" for i in left))


def do_load(c, ks, state_dir, say=tell):
    identify(c, ks); todo = []
    for k in ks:
        s = state(k, survey(c, k))
        if s == "原厂": todo.append(k)
        elif s != "已装载": raise Refuse(f"{k['id']}：{s}。先运行 restore；不行就{OFF_HINT}")
        else: say(f"{k['id']}：已经装过，跳过")
    if not todo: return
    rf = Path(state_dir) / f"{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.restore.json"
    save_restore(rf, todo); touched = []
    try:
        for k in todo:
            for i in k["items"]: touched.append(i); c.put(i["addr"], i["new"])
        for k in todo:
            if state(k, survey(c, k)) != "已装载": raise Link(f"{k['id']} 最终核对不符")
    except BaseException as e:                        # whatever happened: memory first, words later
        rollback(c, touched)
        if isinstance(e, FAULTS): raise Link(f"装载中断（{str(e) or '用户取消'}）。已全部撤销，相机内存恢复原值")
        raise
    for k in todo:
        say(f"{k['id']}：已写入 {len(k['items'])} 处并逐处读回。{k['note']}")
        if any(i["kind"] == "code" for i in k["items"]): say("  这个包改了一条指令，读回正确不等于已生效，请以实拍文件为准；没生效就关机再开试一次。")
    say(f"拔下 USB 再拍。正常关机后功能很可能仍然有效；要恢复原厂，运行 restore，或{OFF_HINT}。")


def do_restore(c, ks, say=tell):
    identify(c, ks); plan = []
    for k in ks:
        vals = survey(c, k)
        if state(k, vals) == "有未知改动": raise Refuse(f"{k['id']}：有未知改动，不覆盖。请{OFF_HINT}")
        plan += [i for i, v in zip(k["items"], vals) if v == i["new"]]
    ignore_signals()
    try:
        left = undo(c, plan)
        if left: raise Broken("可能没有还原：" + "、".join(f"{i['addr']:X}" for i in left))
        for k in ks:
            if state(k, survey(c, k)) != "原厂": raise Broken(f"{k['id']} 还原后核对不符")
    except FAULTS as e: raise Broken(f"还原没有做完（{str(e) or '用户取消'}）")
    for k in ks: say(f"{k['id']}：原厂状态")


def do_status(c, ks, say=tell):
    identify(c, ks); say(f"相机：{MODEL} 固件 {FW}，核对点一致")
    for k in ks: say(f"  {k['id']:<9}{state(k, survey(c, k))}  {k['title']}")


def open_port(name):
    import serial
    from serial.tools import list_ports
    if not name:
        found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (VID, PID)]
        if len(found) != 1: raise Refuse(f"需要恰好一台处于串口模式的相机，找到 {len(found)} 台")
        name = found[0]
    s = serial.Serial(name, 115200, timeout=0.02, write_timeout=2, exclusive=True)
    try: s.dtr = True; s.rts = True
    except OSError: pass                              # pseudo terminals have no modem lines
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description="LUMIX S9（固件 2.1）内存功能包工具")
    ap.add_argument("cmd", choices=["list", "listen", "status", "load", "restore", "usb-normal"])
    ap.add_argument("packs", nargs="*"); ap.add_argument("--port"); ap.add_argument("--state-dir", default=str(HERE / "state"))
    a = ap.parse_args(argv); c = None
    def stop(*_): raise KeyboardInterrupt
    for n in ("SIGTERM", "SIGHUP"):                   # closing the terminal window counts as Ctrl-C
        try: signal.signal(getattr(signal, n), stop)
        except (AttributeError, ValueError): pass
    try:
        if a.cmd == "list":
            for n in all_packs(): k = load_pack(n); print(f"{n:<9}{k['title']}{'（实验）' if k['experimental'] else ''}\n         {k['note']}")
            return 0
        if a.cmd == "load" and not a.packs: raise Refuse("请写明要装哪些功能包")
        ks = load_packs(a.packs or all_packs())
        Path(a.state_dir).mkdir(parents=True, exist_ok=True)
        with open(Path(a.state_dir) / "console.log", "a") as log, open_port(a.port) as ser:
            c = Console(ser, log)
            if a.cmd == "listen":
                t = c._read(lambda b: False, 10); tell(f"10 秒内相机自发输出 {len(t)} 字节\n{t}"); return 0
            c.sync()
            if a.cmd == "status": do_status(c, ks)
            elif a.cmd == "load": do_load(c, ks, a.state_dir)
            elif a.cmd == "restore": do_restore(c, ks)
            else: check_model(c)
        return 0
    except Refuse as e: tell(f"拒绝执行，没有改动任何功能：{e}", True); return 2
    except Broken as e: tell(f"功能可能只剩一半：{e}\n先不要拍照。能连上就再运行一次 restore；连不上就{OFF_HINT}。", True); return 4
    except FAULTS as e: tell(f"通信问题：{str(e) or '用户取消'}", True); return 3
    finally:
        if a.cmd == "list": pass
        elif c and c.usb_ok: tell("USB 模式已恢复正常，可以用电源开关关机。")
        elif c and c.foreign: tell("注意：这台相机的型号或固件不受支持，本工具不会改它的 USB 模式，重复运行也没用。", True)
        else: tell("注意：如果相机已切到串口模式，关机前请先成功运行一次 usb-normal，否则相机会记住它。", True)


if __name__ == "__main__": sys.exit(main())
