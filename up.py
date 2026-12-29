#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyserial>=3.5", "pyusb>=1.2"]
# ///
"""Load the camera menu again with one command: `uv run up.py`.

Only strings together the two existing tools; every check stays in them. Any failure stops here.
Runs once and never waits in the background, so a camera plugged in just to copy photos is left alone.
"""
import subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
USB, KIT = HERE / "third_party" / "s9_usb.py", HERE / "s9kit.py"
SERVICE, SERIAL = (0x04DA, 0x2370), (0x04DA, 0xFFFE)
say = lambda t: print(t, flush=True)


def serial_there():
    from serial.tools import list_ports
    return any((p.vid, p.pid) == SERIAL for p in list_ports.comports())


def service_there():
    import usb.core
    sys.path.insert(0, str(USB.parent))
    from s9_usb import _get_libusb_backend
    return usb.core.find(idVendor=SERVICE[0], idProduct=SERVICE[1], backend=_get_libusb_backend()) is not None


def wait(test, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test(): return True
        time.sleep(0.5)
    return False


def tool(*args):
    """Ctrl-C reaches the tool as well and it may need two minutes to undo its work: always wait for it to finish."""
    p = subprocess.Popen([sys.executable, *map(str, args)])
    while True:
        try: return p.wait()
        except KeyboardInterrupt: pass


def main():
    if not serial_there():
        say("[1/3] 相机关机、拔线。按住 回放 + AF-ON + 下键 开机，再插 USB。等待相机……")
        if not wait(lambda: serial_there() or service_there(), 180): say("三分钟内没有等到相机，什么都没做。"); return 2
    if not serial_there():
        time.sleep(1)                                 # let the USB connection settle
        if tool(USB, "enable-console", "--confirm"): say("切换串口模式没有成功，已停止。先不要关机：重插 USB，再运行一次 uv run up.py。"); return 3
        say("\n[2/3] 相机不要关，把 USB 线拔下再插上。等待相机……")
        if not wait(serial_there, 180):
            say("没有等到串口。相机可能还在串口模式：不关机，换个接口或数据线重插，再运行一次本命令。"); return 3
    time.sleep(1)
    say("\n[3/3] 装菜单。")
    return tool(KIT, "load", "menu")                  # prints its own result and advice


if __name__ == "__main__":
    try: sys.exit(main())
    except RuntimeError as e: say(f"已停止，没有改动相机：{e}"); sys.exit(2)   # for example libusb is missing
    except KeyboardInterrupt: say("已取消。如果相机已切到串口模式，关机前先重插 USB，再运行：uv run s9kit.py usb-normal"); sys.exit(130)
