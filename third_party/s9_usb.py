#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""s9_usb.py - Panasonic LUMIX DC-S9 (FW 0210) macOS-native USB & Console Bridge.

Protocol reference: wlxz-v/lumix-s9-mod (mlservice.py / mlconsole.py) & latent-venus.
Safety contract:
  - `probe`, `ports`, `console-probe`, `dq` are 100% READ-ONLY (zero memory writes).
  - `enable-console` / `disable-console` require `--confirm`, verify DSCD641 + stock
    EEPROM banks, and modify ONLY volatile RAM word 0x9340 (zero Flash/EEPROM writes).
  - Pulling the battery for 5-10 seconds completely restores stock state.
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import struct
import sys
import time
from typing import Optional

import serial
import usb.backend.libusb1
import usb.core
import usb.util

VID = 0x04DA
PID = 0x2370
EP_OUT = 0x01
EP_IN = 0x81

# Safe memory boundaries (DC-S9 MC8259 FW 0210)
RAM_MIN = 0x10F926000
RAM_MAX = 0x120000000
EEPROM_FORBIDDEN_START = 0x10F810000
EEPROM_FORBIDDEN_END = 0x10F9163FF

# Known read-only stock anchors for FW 0210 verification
STOCK_ANCHORS_0210 = [
    ("StillBitDepth_gate (v3 14-bit RAW site)", 0x11C84E24C, 0x12000C21),
    ("RawBit_def_main", 0x11C83A588, 0x52800181),
]

LIBUSB_SPEED_NAMES = {
    0: "Unknown",
    1: "Low (USB 1.0)",
    2: "Full (USB 1.1)",
    3: "High (USB 2.0)",
    4: "SuperSpeed (USB 3.0)",
    5: "SuperSpeed+ (USB 3.1+)",
}

DUMP_RE = re.compile(
    r"([0-9A-Fa-f]{16}):\s*([0-9A-Fa-f]{16})\s+([0-9A-Fa-f]{16})"
)


# ---- libusb backend discovery (Apple Silicon / Intel macOS) ----

def _get_libusb_backend():
    candidates = [
        "/opt/homebrew/lib/libusb-1.0.dylib",
        "/usr/local/lib/libusb-1.0.dylib",
    ]

    def find_library(name: str) -> Optional[str]:
        for path in candidates:
            if os.path.exists(path):
                return path
        return None

    backend = usb.backend.libusb1.get_backend(find_library=find_library)
    if backend is None:
        backend = usb.backend.libusb1.get_backend()
    if backend is None:
        raise RuntimeError(
            "libusb-1.0 not found. Install it on macOS via: brew install libusb"
        )
    return backend


# ---- Service-mode packet builders & validators ----

def pkt_short(cmd: int) -> bytearray:
    buf = bytearray(16)
    buf[0] = 0x08
    buf[1] = 0x00
    buf[2] = 0xFF
    buf[3] = cmd & 0xFF
    buf[14] = sum(buf[1:14]) & 0xFF
    buf[15] = 0x00
    return buf


def decode_short(resp: bytes, expected_cmd: int) -> bytes:
    if len(resp) != 16:
        raise RuntimeError(f"short reply len={len(resp)} (expected 16): {resp.hex(' ')}")
    if resp[0] != 0x08 or resp[1] != 0x00 or resp[2] != 0xFF or resp[3] != (expected_cmd & 0xFF):
        raise RuntimeError(
            f"short reply header mismatch (expected 08 00 ff {expected_cmd:02x}): {resp.hex(' ')}"
        )
    if resp[15] != 0x00:
        raise RuntimeError(f"short reply tail byte != 0x00: {resp.hex(' ')}")
    ck = sum(resp[1:14]) & 0xFF
    if resp[14] != ck:
        raise RuntimeError(
            f"short reply checksum 0x{resp[14]:02x} != calc 0x{ck:02x}: {resp.hex(' ')}"
        )
    return resp[4:14]


def pkt_selector(value: int) -> bytes:
    if value not in (0, 1):
        raise ValueError("selector value must be 0 or 1")
    buf = pkt_short(0x34)
    struct.pack_into("<H", buf, 4, 0x9340)
    struct.pack_into("<H", buf, 6, value)
    buf[8] = 0x10
    buf[14] = sum(buf[1:14]) & 0xFF
    return bytes(buf)


def pkt_cbw(length: int) -> bytearray:
    buf = bytearray(31)
    buf[0:8] = b"USBC\x00\x01\x02\x03"
    struct.pack_into("<I", buf, 8, length)
    buf[12] = 0x80
    buf[14] = 0x0C
    buf[15] = 0xE5
    return buf


def pkt_config(bank: int, live: bool) -> bytes:
    if not ((bank == 0x10) or (bank == 0x11 and not live)):
        raise ValueError(f"unsupported config bank=0x{bank:02x} live={live}")
    buf = pkt_cbw(0x2000)
    buf[17] = 0x3E
    buf[18] = bank
    struct.pack_into("<H", buf, 19, 0x9000)
    struct.pack_into("<H", buf, 21, 0x2000)
    buf[23] = 0x02 if live else 0x00
    return bytes(buf)


def pkt_fw_block() -> bytes:
    buf = pkt_cbw(0x18)
    buf[17] = 0xA3
    return bytes(buf)


def validate_csw(csw: bytes, expected_len: int) -> None:
    if len(csw) != 13:
        raise RuntimeError(f"CSW len={len(csw)} (expected 13): {csw.hex(' ')}")
    if csw[0:8] != b"USBS\x00\x01\x02\x03":
        raise RuntimeError(f"CSW signature mismatch: {csw.hex(' ')}")
    if csw[12] != 0x00:
        raise RuntimeError(f"CSW status=0x{csw[12]:02x} (non-zero): {csw.hex(' ')}")
    residue = struct.unpack_from("<I", csw, 8)[0]
    if residue not in (0, expected_len):
        raise RuntimeError(f"CSW unexpected residue={residue} (expected 0 or {expected_len})")


# ---- Service-mode USB transport (pyusb / libusb) ----

class S9ServiceUSB:
    def __init__(self, dev: usb.core.Device):
        self.dev = dev
        self.intf = None
        self.intf_num = 0

    def open(self):
        cfg = self.dev.get_active_configuration()
        target = None
        for intf in cfg:
            if (
                intf.bInterfaceClass == 0xFF
                and intf.bInterfaceSubClass == 0xA0
                and intf.bInterfaceProtocol == 0xB0
            ):
                target = intf
                break
        if target is None:
            target = cfg[(0, 0)]
        self.intf = target
        self.intf_num = target.bInterfaceNumber
        try:
            if self.dev.is_kernel_driver_active(self.intf_num):
                self.dev.detach_kernel_driver(self.intf_num)
        except (NotImplementedError, usb.core.USBError):
            pass
        usb.util.claim_interface(self.dev, self.intf_num)

    def close(self):
        try:
            usb.util.release_interface(self.dev, self.intf_num)
        except usb.core.USBError:
            pass
        usb.util.dispose_resources(self.dev)

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def info(self) -> dict:
        speed = getattr(self.dev, "speed", 0) or 0
        eps = [
            (ep.bEndpointAddress, ep.bmAttributes & 0x03, ep.wMaxPacketSize)
            for ep in self.intf
        ]
        return {
            "interface_num": self.intf.bInterfaceNumber,
            "class": self.intf.bInterfaceClass,
            "subclass": self.intf.bInterfaceSubClass,
            "protocol": self.intf.bInterfaceProtocol,
            "endpoints": eps,
            "speed_code": speed,
            "speed_name": LIBUSB_SPEED_NAMES.get(speed, f"Unknown({speed})"),
        }

    def control(self, w_index: int):
        if w_index not in (0, 1):
            raise ValueError("control wIndex must be 0 or 1")
        self.dev.ctrl_transfer(0x40, 0x00, 0x0000, w_index, None, timeout=1500)

    def bulk_out(self, data: bytes):
        if len(data) not in (16, 31):
            raise ValueError(f"bulk_out length {len(data)} not in (16, 31)")
        written = self.dev.write(EP_OUT, data, timeout=2000)
        if written != len(data):
            raise RuntimeError(f"short write: {written} != {len(data)}")

    def bulk_in(self, max_len: int) -> bytes:
        return bytes(self.dev.read(EP_IN, max_len, timeout=2000))

    def exchange(self, pkt: bytes, expected_cmd: int) -> bytes:
        self.control(0)
        self.bulk_out(pkt)
        time.sleep(0.1)
        self.control(1)
        resp = self.bulk_in(0x400)
        if resp == b"\x08":
            self.control(1)
            resp = self.bulk_in(0x400)
        return decode_short(resp, expected_cmd)

    def read_cbw(self, cbw: bytes) -> bytes:
        expected_len = struct.unpack_from("<I", cbw, 8)[0]
        self.bulk_out(cbw)
        time.sleep(0.1)
        data = self.bulk_in(max(expected_len, 0x400))
        if len(data) != expected_len:
            raise RuntimeError(f"CBW data len={len(data)} != expected {expected_len}")
        csw = self.bulk_in(0x400)
        if len(csw) == 0:
            csw = self.bulk_in(0x400)
        validate_csw(csw, expected_len)
        return data


def open_single_s9() -> S9ServiceUSB:
    backend = _get_libusb_backend()
    devs = list(usb.core.find(find_all=True, idVendor=VID, idProduct=PID, backend=backend))
    if len(devs) != 1:
        raise RuntimeError(
            f"Expected exactly 1 Lumix S9 (04DA:2370) in temporary service mode, found {len(devs)}.\n"
            "Enter service mode: hold Playback + AF-ON + Down, flick power ON, then connect USB-C (USB 3.x cable)."
        )
    return S9ServiceUSB(devs[0])


def read_probe_state(dev: S9ServiceUSB) -> dict:
    info = dev.info()
    print(
        f"Interface : #{info['interface_num']} class=0x{info['class']:02X} "
        f"subclass=0x{info['subclass']:02X} prot=0x{info['protocol']:02X}"
    )
    print(f"Endpoints : {[(hex(e[0]), e[1], e[2]) for e in info['endpoints']]}")
    print(f"USB Speed : {info['speed_name']}")
    if info["speed_code"] in (1, 2, 3):
        print("WARNING   : USB 2.0 or slower detected! Use a USB 3.x data cable/port.")

    p02 = dev.exchange(bytes(pkt_short(0x02)), 0x03)
    model_id = p02[:7].decode("ascii", "replace")
    print(f"CMD 0x02  : {p02.hex(' ')}  (model_id={model_id!r})")

    p73 = dev.exchange(bytes(pkt_short(0x73)), 0x74)
    print(f"CMD 0x73  : {p73.hex(' ')}  (ascii={p73.decode('ascii', 'replace')!r})")

    a3 = dev.read_cbw(pkt_fw_block())
    print(f"CBW 0xA3  : {a3.hex(' ')}  (ascii={a3.decode('ascii', 'replace')!r})")

    cfg_live = dev.read_cbw(pkt_config(0x10, True))
    cfg_10 = dev.read_cbw(pkt_config(0x10, False))
    cfg_11 = dev.read_cbw(pkt_config(0x11, False))

    w_live = struct.unpack_from("<H", cfg_live, 0x680)[0]
    w_10 = struct.unpack_from("<H", cfg_10, 0x680)[0]
    w_11 = struct.unpack_from("<H", cfg_11, 0x680)[0]
    print(f"Word 9340 : live_RAM=0x{w_live:04X}, saved_0x10=0x{w_10:04X}, saved_0x11=0x{w_11:04X}")

    return {
        "info": info,
        "model_id": model_id,
        "p73": p73,
        "a3": a3,
        "cfg_live": cfg_live,
        "cfg_10": cfg_10,
        "cfg_11": cfg_11,
        "w_live": w_live,
        "w_10": w_10,
        "w_11": w_11,
    }


# ---- Serial Console (CDC-ACM /dev/cu.usbmodem*) ----

def list_serial_ports() -> list[str]:
    return sorted(glob.glob("/dev/cu.usbmodem*"))


class S9Console:
    def __init__(self, port: Optional[str] = None, baud: int = 115200):
        if port is None:
            ports = list_serial_ports()
            if len(ports) != 1:
                raise RuntimeError(
                    f"Expected 1 /dev/cu.usbmodem* port, found {ports}. "
                    "Pass --port explicitly or run `enable-console --confirm` and replug USB."
                )
            port = ports[0]
        self.port = port
        self.ser = serial.Serial(port, baudrate=baud, timeout=0.1, write_timeout=1.0)
        self.ser.dtr = True
        self.ser.rts = True
        self.ser.reset_input_buffer()

    def close(self):
        if self.ser and self.ser.is_open:
            self.ser.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def command(self, text: str, timeout: float = 2.0, idle: float = 0.25) -> str:
        self.ser.write((text + "\r").encode("ascii", "replace"))
        self.ser.flush()
        end = time.time() + timeout
        last = time.time()
        chunks: list[bytes] = []
        while time.time() < end:
            n = self.ser.in_waiting
            data = self.ser.read(n if n > 0 else 1)
            if data:
                chunks.append(data)
                last = time.time()
            elif chunks and (time.time() - last) > idle:
                break
        return b"".join(chunks).decode("utf-8", "replace")

    def dq16(self, addr: int) -> tuple[int, int]:
        """Read 16 bytes (two 64-bit words) at 16-byte aligned address (READ-ONLY)."""
        aligned = addr & ~0xF
        out = self.command(f"dq {aligned:x} ", timeout=1.5)
        m = DUMP_RE.search(out)
        if not m:
            raise RuntimeError(f"dq 0x{aligned:x} failed to parse output:\n{out}")
        return int(m.group(2), 16), int(m.group(3), 16)

    def read_u32(self, addr: int) -> int:
        """Read a 4-byte aligned little-endian u32 (READ-ONLY)."""
        if addr & 3:
            raise ValueError(f"Address 0x{addr:x} must be 4-byte aligned")
        lo64, hi64 = self.dq16(addr)
        raw = struct.pack("<QQ", lo64, hi64)
        off = addr & 0xF
        return struct.unpack_from("<I", raw, off)[0]


# ---- CLI subcommands ----

def cmd_probe(_args):
    with open_single_s9() as dev:
        read_probe_state(dev)
    print("PROBE OK (100% read-only, zero memory modified).")


def cmd_set_selector(value: int, confirm: bool):
    if not confirm:
        print("Refusing to write RAM selector without --confirm.", file=sys.stderr)
        sys.exit(2)
    with open_single_s9() as dev:
        st = read_probe_state(dev)
        if st["model_id"] != "DSCD641":
            raise RuntimeError(f"Model ID {st['model_id']!r} != 'DSCD641'. Aborting.")
        if st["w_10"] != 0 or st["w_11"] != 0:
            raise RuntimeError(
                f"Saved EEPROM selector differs from stock (0x{st['w_10']:04X}/0x{st['w_11']:04X}). Aborting."
            )
        if value == 1 and st["w_live"] == 1:
            print("RAM word 9340 is ALREADY 0x0001. Keep camera ON, unplug & replug USB cable.")
            return
        if value == 1 and st["w_live"] != 0:
            raise RuntimeError(f"Live RAM word 9340 is 0x{st['w_live']:04X} (expected 0x0000). Aborting.")

        print(f"Sending RAM-only selector(0x9340 <- 0x{value:04X}, bank=0x10)...")
        ack = dev.exchange(pkt_selector(value), 0x01)
        if ack != b"\x00" * 10:
            raise RuntimeError(f"Unexpected non-zero selector ACK: {ack.hex(' ')}")

        after_live = dev.read_cbw(pkt_config(0x10, True))
        expected_live = bytearray(st["cfg_live"])
        expected_live[0x680] = value & 0xFF
        expected_live[0x681] = 0x00
        if after_live != bytes(expected_live):
            diffs = [i for i in range(len(after_live)) if after_live[i] != expected_live[i]]
            raise RuntimeError(f"Live RAM diff mismatch at offsets: {diffs[:16]}")

        after_10 = dev.read_cbw(pkt_config(0x10, False))
        after_11 = dev.read_cbw(pkt_config(0x11, False))
        if after_10 != st["cfg_10"] or after_11 != st["cfg_11"]:
            raise RuntimeError("Saved config bank changed unexpectedly!")

        print(
            f"VERIFIED: ONLY RAM byte 0x680 (word 9340) = 0x{value:04X}; "
            "saved EEPROM banks 0x10 & 0x11 UNCHANGED."
        )
        if value == 1:
            print("\nNEXT STEP: Keep camera ON. Unplug & replug USB-C cable, then run:")
            print("  .venv/bin/python tools/s9_usb.py console-probe")


def cmd_ports(_args):
    ports = list_serial_ports()
    if not ports:
        print("No /dev/cu.usbmodem* ports found.")
        return
    for p in ports:
        print(f"  {p}")


def cmd_console_probe(args):
    with S9Console(args.port) as c:
        print(f"Connected to {c.port}")
        c.command("", timeout=0.6)
        ver = c.command("version", timeout=1.5).strip()
        print("--- version ---")
        print(ver)
        if "DC-S9" not in ver or "0210" not in ver:
            raise RuntimeError("Camera identity check failed (expected DC-S9 / 0210)!")

        print("--- stock FW 0210 anchors (read-only) ---")
        all_ok = True
        for name, va, expected in STOCK_ANCHORS_0210:
            live = c.read_u32(va)
            status = "MATCH" if live == expected else f"DIFF (expected 0x{expected:08x})"
            if live != expected:
                all_ok = False
            print(f"  0x{va:010x} = 0x{live:08x}  [{status}]  {name}")

        if all_ok:
            print("\nCONSOLE PREFLIGHT PASS (100% read-only, DC-S9 FW 0210 verified).")
        else:
            print("\nCONSOLE PREFLIGHT WARNING: some anchor words differ from stock 0210.")


def cmd_dq(args):
    addr = int(args.address, 0) & ~0xF
    with S9Console(args.port) as c:
        for i in range(args.count):
            cur = addr + 16 * i
            lo64, hi64 = c.dq16(cur)
            print(f"{cur:016x}  {lo64:016x} {hi64:016x}")


def cmd_shell(args):
    text = args.text.strip()
    first = text.split()[0].lower() if text else ""
    if first in ("eq", "eb", "eh", "ew", "write_ow", "sx") and not args.allow_write:
        raise SystemExit(f"Refusing potentially mutating command {first!r} without --allow-write.")
    with S9Console(args.port) as c:
        out = c.command(text, timeout=args.timeout, idle=args.idle)
        print(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Panasonic LUMIX DC-S9 (FW 0210) macOS USB & Console Bridge")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("probe", help="[READ-ONLY] Service-mode USB handshake & config check")

    p_en = sub.add_parser("enable-console", help="[RAM-ONLY] Set RAM word 9340=1 to expose USB serial console")
    p_en.add_argument("--confirm", action="store_true", help="Required safety flag")

    p_dis = sub.add_parser("disable-console", help="[RAM-ONLY] Reset RAM word 9340=0")
    p_dis.add_argument("--confirm", action="store_true", help="Required safety flag")

    sub.add_parser("ports", help="List macOS /dev/cu.usbmodem* serial ports")

    p_cp = sub.add_parser("console-probe", help="[READ-ONLY] Verify DC-S9 FW 0210 identity & stock anchors over serial")
    p_cp.add_argument("--port", default=None, help="Serial port (auto-detects /dev/cu.usbmodem* if omitted)")

    p_dq = sub.add_parser("dq", help="[READ-ONLY] Dump 16-byte RAM lines via serial console")
    p_dq.add_argument("address", help="Hex address, e.g. 0x11C84E240")
    p_dq.add_argument("--count", type=int, default=1, help="Number of 16-byte lines to dump")
    p_dq.add_argument("--port", default=None)

    p_sh = sub.add_parser("cmd", help="[READ-ONLY by default] Send a command to the S9 serial console")
    p_sh.add_argument("text", help="Command string, e.g. 'help'")
    p_sh.add_argument("--timeout", type=float, default=3.0)
    p_sh.add_argument("--idle", type=float, default=0.4)
    p_sh.add_argument("--allow-write", action="store_true")
    p_sh.add_argument("--port", default=None)

    args = ap.parse_args()
    if args.cmd == "probe":
        cmd_probe(args)
    elif args.cmd == "enable-console":
        cmd_set_selector(1, args.confirm)
    elif args.cmd == "disable-console":
        cmd_set_selector(0, args.confirm)
    elif args.cmd == "ports":
        cmd_ports(args)
    elif args.cmd == "console-probe":
        cmd_console_probe(args)
    elif args.cmd == "dq":
        cmd_dq(args)
    elif args.cmd == "cmd":
        cmd_shell(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
