#!/usr/bin/env python3
# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.9"
# ///
"""让 Lightroom 正确打开 S9 的 14-bit RAW。

Lightroom 把 S9 当成只有 12-bit 的机型，14-bit 文件会亮约 2 档并偏色。
本脚本只把 RW2 里的机型名改成原生支持 14-bit 的 DC-S5M2（S5II），
图像数据、拍摄信息和镜头校正参数都不动。12-bit 文件会跳过。

  uv run fix14.py 文件或文件夹 ...             改好的副本放进同级的 lr14 文件夹，原片不动
  uv run fix14.py --in-place 文件或文件夹 ...  直接改原片
  uv run fix14.py --undo 文件或文件夹 ...      把直接改过的原片还原
"""
import argparse
import os
import shutil
import struct
import sys
from pathlib import Path

OLD, NEW = b"DC-S9\0", b"DC-S5M2\0"
HEAD = 0x1800
OUT = "lr14"


class Skip(Exception):
    pass


def tags(d):
    if d[:4] != b"IIU\0" or len(d) < HEAD:
        raise Skip("不是 RW2 文件")
    ifd = struct.unpack_from("<I", d, 4)[0]
    if ifd + 2 > HEAD:
        raise Skip("文件结构和预期不符")
    n = struct.unpack_from("<H", d, ifd)[0]
    if ifd + 2 + 12 * n > HEAD:
        raise Skip("文件结构和预期不符")
    return {struct.unpack_from("<H", d, p)[0]: (p,) + struct.unpack_from("<HII", d, p + 2)
            for p in range(ifd + 2, ifd + 2 + 12 * n, 12)}


def plan(d, size, tail, undo=False):
    """返回 (要写的 [(位置, 新内容)], 改完的文件长度)。d 是文件开头，tail 是最后 8 字节。

    新机型名多两个字节，放不进原来的位置，所以接在文件末尾，原有内容不挪动。
    """
    t = tags(d)
    p, kind, count, at = t.get(0x110, (0, 0, 0, 0))
    maker = t.get(0x10F, (0, 0, 0, 0))
    home = maker[3] + maker[2]          # 原厂机型名紧跟在厂商名后面
    if kind != 2 or home + len(OLD) > HEAD:
        raise Skip("文件结构和预期不符")
    name = d[at:at + count] if at + count <= HEAD else tail if at == size - len(NEW) else b""
    if undo:
        if name != NEW or at != size - len(NEW) or count != len(NEW) or d[home:home + len(OLD)] != OLD:
            raise Skip("没有被本脚本改过")
        return [(p + 4, struct.pack("<II", len(OLD), home))], size - len(NEW)
    if name == NEW:
        raise Skip("已经改过，或本来就是 S5II 的照片")
    if name != OLD:
        raise Skip("不是 S9 的照片")
    if t.get(0x0A, (0, 0, 0, 0))[3] & 0xFFFF != 14:
        raise Skip("12-bit，不用改")
    if at != home or size % 2:
        raise Skip("文件结构和预期不符")
    return [(size, NEW), (p + 4, struct.pack("<II", len(NEW), size))], size + len(NEW)


def ends(path):
    with open(path, "rb") as f:
        d = f.read(HEAD)
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - len(NEW)))
        return d, size, f.read()


def write(path, edits, size):
    st = os.stat(path)
    with open(path, "r+b") as f:
        for at, data in edits:
            f.seek(at)
            f.write(data)
        f.truncate(size)
        f.flush()
        os.fsync(f.fileno())
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def find(items):
    for item in map(Path, items):
        if item.is_dir():
            yield from sorted(x for x in item.rglob("*") if x.suffix.lower() == ".rw2" and x.is_file()
                              and not x.name.startswith("._") and OUT not in x.relative_to(item).parts[:-1])
        else:
            yield item


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("paths", nargs="+")
    g = a.add_mutually_exclusive_group()
    g.add_argument("--in-place", action="store_true", help="直接改原片")
    g.add_argument("--undo", action="store_true", help="还原直接改过的原片")
    o = a.parse_args(argv)
    done = skipped = failed = 0
    for src in find(o.paths):
        tmp = None
        try:
            change = plan(*ends(src), undo=o.undo)
            if o.in_place or o.undo:
                write(src, *change)
                print(f"完成  {src}")
            else:
                dst = src.parent / OUT / src.name
                if dst.exists():
                    raise Skip(f"{dst} 已存在")
                dst.parent.mkdir(exist_ok=True)
                tmp = dst.with_name(dst.name + ".part")
                shutil.copy2(src, tmp)
                write(tmp, *change)
                os.replace(tmp, dst)
                print(f"完成  {dst}")
            done += 1
        except Skip as e:
            skipped += 1
            print(f"跳过  {src}：{e}")
        except OSError as e:
            failed += 1
            print(f"失败  {src}：{e}", file=sys.stderr)
            if tmp:
                tmp.unlink(missing_ok=True)
    print(f"改了 {done} 张，跳过 {skipped} 张" + (f"，失败 {failed} 张" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
