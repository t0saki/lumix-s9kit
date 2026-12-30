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
import argparse, datetime, functools, json, os, re, signal, sys, time
from pathlib import Path

try: from termios import error as TtyError             # raised by pyserial when the cable is pulled
except ImportError: TtyError = OSError

HERE = Path(__file__).resolve().parent
MODEL, FW = "DC-S9", "0210"
VID, PID = 0x04DA, 0xFFFE
LINE_MAX = 255                                       # camera shell line buffer
NEVER = (0x10F810000, 0x10F916400)                   # calibration / settings mirror
WRITABLE = [(0x11C336000, 0x11E5AA2D0),              # main program image
            (0x11E5B6000, 0x11E676000),              # unused memory behind it: the video part from the SD card; no pack uses it
            # exact spots the camera menu needs: rows, page pointers, two jumps, five menu items, one console table entry
            (0x10F9F6000, 0x10F9F6058), (0x10FA127B0, 0x10FA127B8), (0x10FA127C0, 0x10FA127C8), (0x11E7E6C30, 0x11E7E6C38),
            (0x11E7EB200, 0x11E7EB208), (0x11EA07350, 0x11EA07490), (0x11F60C2E0, 0x11F60C2E8)]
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


def all_packs(): return sorted(p.stem for p in (HERE / "packs").glob("*.json") if p.stem != "menu")


def load_packs(refs, together=True):
    ks = [load_pack(r) for r in refs]; addrs = [i["addr"] for k in ks for i in k["items"]]
    if together and len(set(addrs)) != len(addrs): raise Refuse("所选功能包改动了同一处，不能一起装")
    return ks


def rivals(k):
    """Installed packs that change some of the same addresses, so only one of them can be loaded."""
    mine = {i["addr"] for i in k["items"]}
    return [r for r in map(load_pack, all_packs()) if r["id"] != k["id"] and mine & {i["addr"] for i in r["items"]}]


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


def leftovers(c, k, r):
    """True if sites that only r (a rival of k) changes are not at stock."""
    own = [i for i in r["items"] if i["addr"] not in {x["addr"] for x in k["items"]}]
    return any(v != i["old"] for i, v in zip(own, survey(c, dict(items=own))))


def describe(c, k):
    s = state(k, survey(c, k))
    for r in rivals(k):
        if s == "只装了一部分" and state(r, survey(c, r)) == "已装载" and not leftovers(c, r, k): return f"未装（与 {r['id']} 二选一）"
        if s == "已装载" and leftovers(c, k, r): return f"已装载，但 {r['id']} 有残留，先运行 restore"
    return s


# ---------------------------------------------------------------- actions
def save_restore(path, ks):
    path.parent.mkdir(parents=True, exist_ok=True); tmp = path.with_suffix(".tmp")
    doc = dict(format="s9kit-restore-1", packs=[k["id"] for k in ks],
               items=[dict(addr=f"{i['addr']:X}", was=f"{i['old']:016X}", new=f"{i['new']:016X}") for k in ks for i in k["items"]])
    with open(tmp, "x") as f: json.dump(doc, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path); d = os.open(path.parent, os.O_RDONLY); os.fsync(d); os.close(d)


FAULTS = (Link, OSError, TtyError, KeyboardInterrupt)


def undo(c, items, say=None):
    """Put stock values back. One stubborn site must not stop the others; only our own value is ever replaced."""
    left = []
    for n, i in enumerate(reversed(items), 1):
        if say and n % 60 == 0: say(f"  {n}/{len(items)}")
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
    identify(c, ks); video_absent(c); todo = []
    if menu_present(c): raise Refuse("相机里已装上菜单（或有残留），单独的功能包不能同时装。请直接在菜单里切换，或先运行 restore menu")
    for k in ks:
        s = state(k, survey(c, k))
        for r in rivals(k):
            if leftovers(c, k, r): raise Refuse(f"{k['id']} 和 {r['id']} 只能二选一，而 {r['id']} 已装上或有残留。先运行 restore {r['id']}")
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
        if any(i["kind"] == "code" for i in k["items"]): say("  这个包改了程序指令，读回正确不等于已生效，请以实拍文件为准；没生效就关机再开试一次。")
    say(f"拔下 USB 再拍。正常关机后功能很可能仍然有效；要恢复原厂，运行 restore，或{OFF_HINT}。")


def do_restore(c, ks, say=tell):
    for r in [r for k in ks for r in rivals(k)]:      # they share sites, so they go back to stock together
        if r["id"] not in [k["id"] for k in ks]: ks = ks + [r]
    identify(c, ks); video_absent(c, "还原"); plan = []
    if menu_present(c): raise Refuse("相机里装的是菜单，请运行 restore menu")
    for k in ks:
        vals = survey(c, k)
        if state(k, vals) == "有未知改动": raise Refuse(f"{k['id']}：有未知改动，不覆盖。请{OFF_HINT}")
        done = {i["addr"] for i in plan}
        plan += [i for i, v in zip(k["items"], vals) if v == i["new"] and i["addr"] not in done]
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
    menu = menu_present(c)
    for k in ks:
        s = describe(c, k) if not menu else "和菜单混装了，请运行 restore" if leftovers(c, menu_pack(), k) else "未装（功能在菜单里）"
        say(f"  {k['id']:<10}{s}  {k['title']}")


# ---------------------------------------------------------------- the menu inside the camera
SLOT, PMU_OFF = 0x11F60C2E0, 0x11CB1F260             # console table entry of the unused command pmu_off, and its stock target
CLEAN_D, DROP_I = 0x11CEF5AF0, 0x11CEF5C10           # firmware's own cache routines: clean L1/L2 data, drop this core's instructions
SCREEN, OPEN_TABLE = 0x10FA3C510, 0x116527A30        # screen number in bits 16-31; the table the camera menu used last
PICTURES = 0x116832950                               # use counts of still picture records 0-0xFF, one byte each
HOLE = (0x11C337BA8, 0x11C339168)                    # zero-filled gap in the program that receives our code
MENU_SCREENS, MOVED_TABLE = (0x1002, 0x1011, 0x1012), 0x10F9F6010


# the video part comes from the SD card only. Bytes in the menu's state word: +4 gyro logging on, +5 3K 60p on, +6 loaded
VIDEO_HOOKS = ((0x11CAABE30, 0xB0000014A9BB53F3), (0x11C43D3F0, 0xF942642890000001), (0x11EE2AEF0, 0xAA0003F3A9BC53F3))   # address, stock: once a second, 500 times a second, every frame
VIDEO_HOOKS_60P = ((0x11C955A18, 0x97FFEF81910173E0), (0x11C95D9F8, 0x97FFCF89AA1303E0), (0x11C85CDF0, 0xF943170097FFFFBC))   # the settings copy (2), every frame
VIDEO_BITS, VIDEO_STATES, VIDEO_CODE = 0xFFFFFF << 32, (0, *(1 << 48 | g << 32 | k << 40 for g in (0, 1) for k in (0, 1))), (0x11E5B6000, 0x11E5B9000)


def video_state(c):
    """(anything there, text). Hooks: a branch into the video part's memory instead of the first stock instruction, or of the stock `bl` in the word."""
    def ours(a, stock, v):
        s = next((s for s in (0, 32) if stock >> s + 26 & 63 == 37), None); op, s = (5, 0) if s is None else (37, s); i = v >> s & 0xFFFFFFFF
        return not (v ^ stock) & ~(0xFFFFFFFF << s) and i >> 26 == op and VIDEO_CODE[0] <= a + s // 8 + ((i & 0x3FFFFFF ^ 1 << 25) - (1 << 25)) * 4 < VIDEO_CODE[1]
    hooks = VIDEO_HOOKS + VIDEO_HOOKS_60P; vals = [c.read(a)[0] for a, _ in hooks]; got = [ours(a, o, v) for (a, o), v in zip(hooks, vals)]
    bits = c.read(menu_pack()["state"])[0] & VIDEO_BITS
    if any(v != o and not g for (_, o), v, g in zip(hooks, vals, got)): return any(got) or bool(bits), "有未知改动"
    if not any(got) and not bits: return False, "未装"
    if bits not in VIDEO_STATES[1:] or not (got[0] and all(got[3:])) or got[1] != got[2]: return True, "只装了一部分"
    on = lambda n: "ON" if bits >> n & 1 else "OFF"
    return True, "已装载" + (f"，陀螺仪记录 {on(32)}" if got[1] else "（内存检查版，不记录陀螺仪）") + f"，全画幅 3K 60p {on(40)}"


def video_absent(c, what="装载"):
    if video_state(c)[0]: raise Refuse(f"相机里装着视频部分（陀螺仪记录和全画幅 3K 60p），不能用数据线{what}。请先关机，取出 SD 卡，再取下电池静置 1 分钟以上")


def video_status(c, say=tell): say(f"  {'video':<10}{video_state(c)[1]}  视频部分（只能从 SD 卡装载）")


@functools.lru_cache(None)
def menu_pack():
    k = json.loads((HERE / "packs" / "menu.json").read_text(encoding="utf-8"))
    if k["format"] != "s9kit-menu-1" or (k["model"], k["fw"]) != (MODEL, FW): raise Refuse("menu.json 不适用")
    k["anchors"] = [(int(a, 16), int(v, 16)) for a, v in k["anchors"]]
    k["items"] = [dict(i, addr=int(i["addr"], 16), old=int(i["old"], 16), new=int(i["new"], 16)) for i in k["items"]]
    k["sym"] = {n: int(v, 16) for n, v in k["sym"].items()}; y = k["sym"]
    for i in k["items"]: check_addr(i["addr"])
    bits = (0, 1); k["state"], k["arm"], k["save"] = y["state"], y["state"] + 8, y["state"] + 16
    # words that change while the menu is in use: address -> (stock, allowed values)
    k["vars"] = {k["state"]: (0, {a | b << 8 | c << 16 | v for a in bits for b in bits for c in bits for v in VIDEO_STATES}),
                 k["arm"]: (0, {0, 1, 0x100, 0x101}),  # byte 0: RAW depth in use, byte 1: rows may be put back after a power-on
                 # menu loaded from the SD card: byte 0: settings are saved to the card, 1: not saved yet, 2: a job is queued
                 k["save"]: (0, {a | b << 8 | c << 16 for a in bits for b in bits for c in bits}),
                 0x11C645CF8: (0x11D848888, {0x11D848888, y["brk"]}), 0x11D33A858: (0x11E5772D8, {0x11E5772D8, y["luma"]}),
                 0x11D33A860: (0x11E5771D8, {0x11E5771D8, y["chroma"]})}
    return k


def part(*groups): return [i for i in menu_pack()["items"] if i["group"] in groups]
def reloaded(i): return i["group"] == "rows" or i["addr"] in (0x10FA127B0, 0x10FA127C0)   # the camera reloads these at power-on
def peek(c, items): return survey(c, dict(items=items))
def vars_off(c):
    """The three bytes of the video part are no trace of the menu."""
    k = menu_pack(); return [a for a, (stock, _) in k["vars"].items() if c.read(a)[0] & ~(VIDEO_BITS if a == k["state"] else 0) != stock]


def menu_present(c):
    """Any trace of the menu. The first code word is written first and cleared last, so this also sees interrupted work."""
    probe = part("code")[:1] + part("hook", "rows")
    return c.read(SLOT)[0] != PMU_OFF or any(v != i["old"] for i, v in zip(probe, peek(c, probe))) or bool(vars_off(c))


def pictures(c): return " ".join(f"{n:X}={v:X}" for n, v in enumerate(c.read(PICTURES, 32)) if v)


def menu_quiet(c):
    """The camera must not be showing a table that moves, nor be working on a picture."""
    if c.read(SCREEN)[0] >> 16 & 0xFFFF in MENU_SCREENS: raise Refuse("相机正开着菜单，请先退出菜单")
    if c.read(OPEN_TABLE)[0] in (MOVED_TABLE - 16, MOVED_TABLE, menu_pack()["sym"]["reloc"]): raise Refuse("请在相机菜单里随便打开另一页，再退出菜单，然后重试")
    if pictures(c): raise Refuse(f"相机还在处理照片，等存储灯灭了再试。灯灭一分钟后还是这样，就{OFF_HINT}（{pictures(c)}）")


def run_in_camera(c, fn):
    """Run one argument-free routine through the unused console command."""
    c.put(SLOT, fn)
    for last in (False, True):                        # the routines may be repeated; a stray log line is no failure, the status decides
        try: out, st = c.run("pmu_off", 10)
        except Link:
            if last: raise
            c._clear_line(); continue
        if st == 0: return
    raise Link(f"缓存同步没有成功：状态 {st} {out[:60]!r}")


def menu_take_out(c, say=tell):
    """Works from what is in memory, not from what this session did, so it can be repeated from any point."""
    k, y = menu_pack(), menu_pack()["sym"]; code = part("code")
    dirty = c.read(SLOT)[0] != PMU_OFF or any(v == i["new"] for i, v in zip(code, peek(c, code)))
    need = [i for i in code if i["addr"] < y["commit"] or y["ranges"] <= i["addr"] < y["opt"]]
    can_sync = all(v == i["new"] for i, v in zip(need, peek(c, need)))
    def stop(left):
        if left: raise Broken("可能没有还原：" + "、".join(f"{i['addr']:X}" for i in left))
    v = c.read(k["arm"])[0]
    if v not in k["vars"][k["arm"]][1]: raise Broken(f"{k['arm']:X} 是未知值")
    for n in range(20):                               # a queued job runs our code: let it finish
        if not c.read(k["save"])[0] >> 16 & 1: break
        time.sleep(0.5)
    else: raise Refuse(f"相机还在把设置存到 SD 卡，请稍后再试。一直这样就正常开机、进一次照片菜单再退出，然后重试；或者{OFF_HINT}")
    if v >> 8: c.put(k["arm"], v & 1)                 # first of all: our code must not put the rows back
    stop(undo(c, part("rows"))); stop(undo(c, part("hook")))
    if dirty:                                         # old jumps may still sit in an instruction cache: never clear the code before this
        run_in_camera(c, CLEAN_D); run_in_camera(c, DROP_I)
        if can_sync: run_in_camera(c, y["sync"])      # incomplete sync code means no jump was live
    for a, (stock, ok) in k["vars"].items():
        v = c.read(a)[0]
        if v not in ok: raise Broken(f"{a:X} 是未知值")
        if v != stock: c.put(a, stock)
    stop(undo(c, part("data"))); stop(undo(c, code, say))
    if dirty: run_in_camera(c, CLEAN_D); c.put(SLOT, PMU_OFF)


def menu_state(c):
    k = menu_pack(); vals = peek(c, k["items"])
    if not menu_present(c):
        shared = {i["addr"] for n in all_packs() for i in load_pack(n)["items"]}
        return "原厂" if all(v == i["old"] or i["addr"] in shared for i, v in zip(k["items"], vals)) else "有未知改动"
    if any(v not in (i["old"], i["new"]) for i, v in zip(k["items"], vals)): return "有未知改动"
    if any(c.read(a)[0] not in ok for a, (_, ok) in k["vars"].items()): return "有未知改动"
    if any(v != i["new"] and not reloaded(i) for i, v in zip(k["items"], vals)) or not c.read(k["arm"])[0] >> 8 or c.read(SLOT)[0] != PMU_OFF: return "只装了一部分"
    return "已装载"


def menu_load(c, state_dir, say=tell):
    k, y = menu_pack(), menu_pack()["sym"]; identify(c, [k]); s = menu_state(c)
    if s == "已装载": say("菜单：已经装过，跳过"); return
    video_absent(c)
    for n in all_packs() if s != "只装了一部分" else ():
        if state(load_pack(n), survey(c, load_pack(n))) != "原厂": raise Refuse(f"{n} 已装上或有残留，不能和菜单同时装。先运行 restore")
    if s != "原厂": raise Refuse(f"菜单：{s}。先运行 restore；不行就{OFF_HINT}")
    if any(c.read(HOLE[0], (HOLE[1] - HOLE[0]) // 8)): raise Refuse("相机里留给菜单的空位已有内容，可能装过别的改动")
    menu_quiet(c); save_restore(Path(state_dir) / f"{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.restore.json", [k]); n = 0
    say(f"正在写入菜单，共 {len(k['items'])} 处，需要一两分钟。不要拔线，不要操作相机。")
    def put(*groups):
        nonlocal n
        for i in part(*groups):
            c.put(i["addr"], i["new"]); n += 1
            if n % 60 == 0: say(f"  {n}/{len(k['items'])}")
    try:
        put("code"); run_in_camera(c, CLEAN_D); run_in_camera(c, DROP_I); run_in_camera(c, y["sync"])
        put("data"); put("hook"); run_in_camera(c, y["sync"]); put("rows"); c.put(k["arm"], 0x100); c.put(SLOT, PMU_OFF)
        if menu_state(c) != "已装载" or any(v != i["new"] for i, v in zip(k["items"], peek(c, k["items"]))): raise Link("菜单最终核对不符")
    except BaseException as e:                        # whatever happened: memory first, words later
        ignore_signals()
        try: c.sync()
        except FAULTS: pass
        try:
            say("装载没有完成，正在撤销，最多两分钟。不要拔线。"); menu_take_out(c, say)
            if menu_state(c) != "原厂": raise Broken("撤销后核对不符")
        except FAULTS as f: raise Broken(f"装载中断（{str(e) or '用户取消'}），也没能撤销（{f}）")
        if isinstance(e, FAULTS): raise Link(f"装载中断（{str(e) or '用户取消'}）。已全部撤销，相机内存恢复原值")
        raise
    say("菜单：已装载并逐处读回，各项都是原厂值。“陀螺仪记录”和“全画幅 3K 60p”要有 SD 卡上的视频部分才能打开。\n  位置：MENU → 照片 → 其他（照片）→ 最后一页，“自拍定时器”下面。")
    say(f"拔下 USB 再用。要恢复原厂，运行 restore，或{OFF_HINT}。")


def menu_restore(c, say=tell, ks=()):
    """ks: single packs that will be restored next; an unknown value there must stop everything before the first write."""
    identify(c, [menu_pack()]); video_absent(c, "还原")
    for x in ks:
        if state(x, survey(c, x)) == "有未知改动": raise Refuse(f"{x['id']}：有未知改动，不覆盖。请{OFF_HINT}")
    k = menu_pack(); y = k["sym"]; s = menu_state(c)
    if s == "有未知改动" or c.read(SLOT)[0] not in (PMU_OFF, CLEAN_D, DROP_I, y["sync"]): raise Refuse(f"菜单：有未知改动，不覆盖。请{OFF_HINT}")
    if s == "原厂": say("菜单：原厂状态"); return
    vals = dict(zip((i["addr"] for i in k["items"]), peek(c, k["items"])))
    if any(vals[i["addr"]] != i["new"] for i in part("code")) and any(vals[i["addr"]] == i["new"] for i in part("hook", "rows")):
        raise Refuse(f"菜单代码不完整但入口还在，不能安全还原。请{OFF_HINT}")
    menu_quiet(c); ignore_signals()
    say("正在还原菜单，最多两分钟。不要拔线，不要操作相机，此时按 Ctrl-C 无效。")
    try: menu_take_out(c, say)
    except FAULTS as e: raise Broken(f"还原没有做完（{str(e) or '用户取消'}）")
    if menu_state(c) != "原厂": raise Broken("菜单还原后核对不符")
    say("菜单：原厂状态")


def menu_status(c, say=tell):
    """The rows of the photo part. The two others are in video_status, also when only the video part is there."""
    identify(c, [menu_pack()]); s = menu_state(c)
    if s == "已装载":
        v = c.read(menu_pack()["state"])[0]; on = lambda n: "ON" if v >> n & 1 else "OFF"
        s += f"。RAW 位深 {14 if v & 1 else 12}bit，大步长包围 {on(8)}，JPEG 画质修正 {on(16)}"
        if (v ^ c.read(menu_pack()["arm"])[0]) & 1: s += "。RAW 位深的改动从下一张普通照片起生效"
        if pictures(c): s += f"。还有照片在处理，暂时不能切换（{pictures(c)}）"
    say(f"  {'menu':<10}{s}  机内菜单")


def open_port(name):
    import serial
    from serial.tools import list_ports
    if not name:
        found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (VID, PID)]
        if len(found) != 1: raise Refuse(f"需要恰好一台处于串口模式的相机，找到 {len(found)} 台。每次重新连接都要先进串口模式：重做 README“首次使用”的第 1–3 步")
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
            print(f"{'menu':<10}{menu_pack()['title']}（推荐）\n          {menu_pack()['note']}\n\n以下是单独的功能包，不能和 menu 同时装：")
            for n in all_packs(): k = load_pack(n); print(f"{n:<10}{k['title']}{'（实验）' if k['experimental'] else ''}\n          {k['note']}")
            return 0
        if a.cmd == "load" and not a.packs: raise Refuse("请写明要装哪些功能包")
        menu = "menu" in a.packs or not a.packs; singles = [p for p in a.packs if p != "menu"]
        if a.cmd == "load" and menu and singles: raise Refuse("menu 已包含这些功能，单独装 menu 即可")
        ks = load_packs(singles if a.packs else all_packs(), together=a.cmd == "load")
        Path(a.state_dir).mkdir(parents=True, exist_ok=True)
        with open(Path(a.state_dir) / "console.log", "a") as log, open_port(a.port) as ser:
            c = Console(ser, log)
            if a.cmd == "listen":
                t = c._read(lambda b: False, 10); tell(f"10 秒内相机自发输出 {len(t)} 字节\n{t}"); return 0
            c.sync()
            if a.cmd == "status":
                do_status(c, ks)
                if menu: menu_status(c)
                video_status(c)
            elif a.cmd == "load": menu_load(c, a.state_dir) if menu else do_load(c, ks, a.state_dir)
            elif a.cmd == "restore":
                if menu: menu_restore(c, ks=ks)
                if ks: do_restore(c, ks)
            else: check_model(c)
        return 0
    except Refuse as e: tell(f"拒绝执行，没有改动任何功能：{e}", True); return 2
    except Broken as e: tell(f"功能可能只剩一半：{e}\n先不要拍照。能连上就再运行一次 restore；还不行或连不上，就{OFF_HINT}。", True); return 4
    except FAULTS as e: tell(f"通信问题：{str(e) or '用户取消'}", True); return 3
    finally:
        if a.cmd == "list": pass
        elif c and c.usb_ok: tell("USB 模式已恢复正常，可以用电源开关关机。")
        elif c and c.foreign: tell("注意：这台相机的型号或固件不受支持，本工具不会改它的 USB 模式，重复运行也没用。", True)
        else: tell("注意：如果相机已切到串口模式，关机前请先成功运行一次 usb-normal，否则相机会记住它。", True)


if __name__ == "__main__": sys.exit(main())
