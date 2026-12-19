#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""核心逻辑无头自动化测试：编号/保存/分张/纠偏/错误分支/转正/四修复算法。"""
import os
import sys
import tempfile
from pathlib import Path

# 默认测工程源码；EPB_SRC 可指向已安装位置（如 /usr/lib/openscansmart-linux）
for _p in ([Path(os.environ["EPB_SRC"])] if os.environ.get("EPB_SRC") else []) + [
        Path(__file__).resolve().parents[1] / "src",
        Path("/usr/lib/openscansmart-linux"),
        Path.home() / ".local/lib"]:
    if (_p / "openscansmart_linux").is_dir():
        sys.path.insert(0, str(_p))
        break
import numpy as np
from PIL import Image
from openscansmart_linux import core

R = []


def check(name, cond):
    R.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name, flush=True)


TMP = Path(tempfile.mkdtemp(prefix="coretest-"))

# ---------- 连续编号 ----------
d = TMP / "num"
d.mkdir()
check("next empty=1", core.next_number(d, "photo") == 1)
for n in ("photo_001.png", "photo_002.jpg", "photo_007.tif", "photo_010.jpeg",
          "other_005.png", "photo_x.png"):
    (d / n).write_bytes(b"x")
check("next mixed ext=11", core.next_number(d, "photo") == 11)
check("prefix isolation", core.next_number(d, "other") == 6)
(d / "photo_012.PNG").write_bytes(b"x")
check("case-insensitive ext", core.next_number(d, "photo") == 13)
check("missing dir=1", core.next_number(TMP / "nope", "photo") == 1)

# ---------- 保存格式 ----------
img = Image.new("RGB", (300, 200), (120, 80, 60))
for fmt, ext in (("jpeg", "jpg"), ("png", "png"), ("tiff", "tif")):
    p = d / f"s.{ext}"
    core.save_photo(img, p, fmt, 90, 300)
    back = Image.open(p)
    check(f"save {fmt} dpi", abs(back.info.get("dpi", (0, 0))[0] - 300) < 2)
g = d / "g.png"
core.save_photo(img, g, "png", 90, 300, grayscale=True)
check("grayscale L", Image.open(g).mode == "L")
f1, f6 = d / "f1.png", d / "f6.png"
core.save_photo(img, f1, "png", 90, 300, fast=True)
core.save_photo(img, f6, "png", 90, 300, fast=False)
check("fast png valid", Image.open(f1).size == (300, 200))
try:
    core.save_photo(img, d / "bad.xyz", "xyz", 90, 300)
    check("bad fmt raises", False)
except core.ScanError:
    check("bad fmt raises", True)


# ---------- 合成整版 ----------
def bed(rects, size=(2480, 3508), bg=(250, 250, 250)):
    im = Image.new("RGB", size, bg)
    for (x0, y0, x1, y1) in rects:
        a = (np.random.RandomState(3).rand(y1 - y0, x1 - x0, 3) * 120 + 60).astype(np.uint8)
        im.paste(Image.fromarray(a), (x0, y0))
    return im


two = bed([(300, 400, 1150, 1500), (1400, 700, 2300, 1900)])
ph = core.split_image(two, 300, deskew=True, orient=False)
check("split count=2", len(ph) == 2)
check("split order top-first", ph[0].crop.width < ph[1].crop.width)
check("split crops sane", all(p.crop.width > 500 and p.crop.height > 500 for p in ph))
check("epson engine used", any(p.engine for p in ph))
check("angle small", all(abs(p.angle) <= 5 for p in ph))

try:
    core.split_image(Image.new("RGB", (2480, 3508), (252, 252, 252)), 300)
    check("blank -> NoPhotosError", False)
except core.NoPhotosError:
    check("blank -> NoPhotosError", True)
try:
    core.split_image(Image.new("RGB", (2480, 3508), (60, 60, 60)), 300)
    check("dark -> DarkBedError", False)
except core.DarkBedError:
    check("dark -> DarkBedError", True)

# ---------- 纠偏 ----------
one = bed([(700, 900, 1700, 2200)])
rot3 = one.rotate(3, resample=Image.BICUBIC, expand=True, fillcolor=(250, 250, 250))
scale = min(1.0, core.MASK_MAX_SIDE / max(rot3.size))
small = rot3.convert("L").resize((max(1, round(rot3.width * scale)), max(1, round(rot3.height * scale))))
w, h = small.size
fg = core.background_mask(small)
boxes = [(ar, bx) for ar, bx in core.components(fg, w, h) if ar >= w * h * core.MIN_AREA_RATIO]
check("skew ~3deg detected", len(boxes) == 1
      and abs(abs(core.skew_angle(fg, w, boxes[0][1])) - 3) < 1.0)
p3e = core.split_image(rot3, 300, deskew=True, orient=False)
check("engine deskew ok", len(p3e) == 1 and p3e[0].crop.width > 500)

# ---------- 人脸转正（可选：EPB_FACE_PHOTO 指向含正脸的照片） ----------
T = {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180,
     270: Image.Transpose.ROTATE_270}
_face = os.environ.get("EPB_FACE_PHOTO")
if _face and Path(_face).exists():
    src = Image.open(_face).convert("RGB")
    src.thumbnail((800, 800))
    upright, deg0 = core.auto_orient(src)
    if deg0 == 0:  # 原图可能本就侧着：找一个能认出人脸的方向当基准
        for rot in (90, 180, 270):
            u, dg = core.auto_orient(src.transpose(T[rot]))
            if dg:
                upright = u
                break
    base = np.asarray(upright)
    ok = True
    for rot in (90, 180, 270):
        out, dg = core.auto_orient(upright.transpose(T[rot]))
        ok &= (dg == (360 - rot) % 360) and np.array_equal(np.asarray(out), base)
    check("orient 90/180/270 pixel-exact", ok)
else:
    print("SKIP orient 90/180/270 (set EPB_FACE_PHOTO to a frontal-face photo)", flush=True)
nf = bed([(300, 400, 1150, 1500)], size=(1200, 1600))
out, dg = core.auto_orient(nf)
check("no-face untouched", dg == 0 and out is nf)

# ---------- 修复算法 ----------
real = bed([(200, 200, 1000, 1200)], size=(1200, 1600))
faded = real.point(lambda v: int(95 + v * 0.35))


def sat(a):
    a = a.astype(float)
    return (a.max(-1) - a.min(-1)).mean()


e = core.enhance(faded)
check("enhance sat x2", sat(np.asarray(e)) > 2 * sat(np.asarray(faded)))
dark = real.point(lambda v: int(v * 0.4))
b = core.backlight(dark)
check("backlight lifts dark", np.asarray(b).mean() > np.asarray(dark).mean() + 10)
noisy = (np.random.RandomState(1).rand(300, 300, 3) * 40 + 100).astype(np.uint8)
dn = core.denoise(Image.fromarray(noisy))
check("denoise reduces noise", np.asarray(dn).astype(float).std() < noisy.astype(float).std() * 0.6)
edge = np.zeros((300, 300, 3), np.uint8)
edge[:, 150:] = 200
us = core.unsharp(Image.fromarray(edge))
check("unsharp boosts contrast", np.asarray(us).astype(float).std() > edge.astype(float).std())

print(f"\nCORE {sum(R)}/{len(R)} passed", flush=True)
sys.exit(0 if all(R) else 1)
