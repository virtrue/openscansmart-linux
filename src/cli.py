#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""照片批量扫描（命令行版）：官方 Epson 驱动整版扫描 -> 自动分张 / 纠偏 / 裁切 -> 单张 JPEG。

不依赖任何第三方扫描软件：采集走系统已安装的 epsonscan2 (SANE) 驱动，
分张逻辑为本地自研（白底背景泛洪 + 连通域），逐张精裁复用 Epson 官方引擎。
图形界面版见 openscansmart-linux-gui（开始菜单「OpenScanSmart」）。

用法:
  openscansmart-linux                 # 扫描玻璃板并自动分张，结果存入 ~/图片/照片批量扫描/<时间戳>/
  openscansmart-linux --dpi 600       # 指定分辨率
  openscansmart-linux --input a.png   # 不扫描，直接对已有整版图分张
  openscansmart-linux --no-open       # 结束后不打开结果文件夹
"""
import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE, Path.home() / ".local" / "lib"):
    if (_p / "openscansmart_linux").is_dir():
        sys.path.insert(0, str(_p))
        break
from openscansmart_linux import core, __version__  # noqa: E402
from PIL import Image  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Epson 整版扫描自动分张（官方驱动 + 本地分张）")
    ap.add_argument("--version", action="version", version=f"OpenScanSmart {__version__}")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--input", help="已有整版扫描图（跳过扫描）")
    ap.add_argument("--output", help="输出目录（默认 ~/图片/照片批量扫描/<时间戳>）")
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    tmp = None
    try:
        if args.input:
            img = Image.open(args.input).convert("RGB")
            dpi = round(img.info.get("dpi", (300, 300))[0]) or 300
        else:
            tmp = core.scan_bed(args.dpi, log=print)
            img = Image.open(tmp).convert("RGB")
            dpi = args.dpi
        photos = core.split_image(img, dpi, log=print)
    except core.ScanError as exc:
        sys.exit(str(exc))
    finally:
        if tmp:
            os.unlink(tmp)

    out = Path(args.output) if args.output else Path.home() / "图片" / "照片批量扫描" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    for idx, ph in enumerate(photos, 1):
        dest = out / f"photo_{idx:02d}.jpg"
        core.save_photo(ph.crop, dest, "jpeg", 95, dpi)
        tag = "Epson 引擎" if ph.engine else "本地裁切"
        print(f"  照片 {idx}: {ph.crop.width}x{ph.crop.height}px  纠偏 {ph.angle:+.1f}°  [{tag}]  -> {dest.name}")
    print(f"完成：{len(photos)} 张照片 -> {out}")
    if not args.no_open:
        subprocess.run(["xdg-open", str(out)], check=False)


if __name__ == "__main__":
    main()
