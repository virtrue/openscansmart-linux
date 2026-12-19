#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""照片批量扫描核心逻辑：官方 Epson 驱动整版扫描 -> 自动分张 / 纠偏 / 裁切。

CLI（openscansmart-linux）与 GUI（openscansmart-linux-gui）共用本模块。
采集走系统已安装的 epsonscan2 (SANE) 驱动；“把多张分开”为本地自研
（白底背景泛洪 + 连通域）；逐张纸边检测/纠偏/裁切复用 Epson 官方 Linux
插件引擎 libesimp2.so（ABI 来自 epsonscan2 开源部分 ESIMP2Wrapper.h，
与 Windows ScanSmart 的 esimp2/rcrop2 同族算法）。
"""
import ctypes as C
import math
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps

BG_THRESHOLD = 235          # 灰度 >= 该值视为“白底”候选
MIN_AREA_RATIO = 0.004      # 小于整版面积 0.4% 的连通域视为噪点
MASK_MAX_SIDE = 1200        # 检测用缩略图最长边
MARGIN_MM = 1.0             # 裁切时四周保留的余量（毫米）

FORMAT_EXTS = {"jpeg": "jpg", "png": "png", "tiff": "tif"}
EXT_FORMATS = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".tif": "tiff", ".tiff": "tiff"}

# --- Epson 官方 Linux 插件引擎（自动搜索安装位置；缺失时上层回退本地裁切） ---
import glob as _glob

_libs = (sorted(_glob.glob("/usr/lib/*/epsonscan2/non-free-exec/libesimp2.so"))
         or sorted(_glob.glob("/usr/lib/epsonscan2/non-free-exec/libesimp2.so")))
if _libs:
    _root = Path(_libs[0]).parents[1]
    IMP2_LIB = str(_root / "non-free-exec" / "libesimp2.so")
    DTR_LIB = str(_root / "non-free-exec" / "libesdtr.so")
    _dtis = sorted(_glob.glob(str(_root / "Resources" / "Models" / "*" / "ES0282.dti")))
    DTI_PARAM = _dtis[0] if _dtis else str(_root / "Resources" / "Models" / "ES0282" / "ES0282.dti")
else:
    IMP2_LIB = DTR_LIB = DTI_PARAM = ""
_MAX_PATH = 512


class ScanError(Exception):
    """面向用户的友好错误（中文消息）。"""


class NoPhotosError(ScanError):
    pass


class DarkBedError(ScanError):
    pass


@dataclass
class Photo:
    crop: Image.Image
    angle: float        # 纠偏角度（度）
    engine: bool        # True=Epson 引擎裁切，False=本地裁切
    orient: int = 0     # 人脸自动转正角度（0/90/180/270）


class _CropParam(C.Structure):
    _fields_ = [("modelID", C.c_uint32),
                ("dtiParam", C.c_char * _MAX_PATH),
                ("esimp2Param", C.c_char * _MAX_PATH),
                ("dtrPath", C.c_char * _MAX_PATH),
                ("esimp2Path", C.c_char * _MAX_PATH),
                ("isCarrierSheet", C.c_char)]


class _ImageData(C.Structure):
    _fields_ = [("width", C.c_uint32), ("height", C.c_uint32),
                ("samplesPerPixel", C.c_uint32), ("bitsPerSample", C.c_uint32),
                ("resolutionX", C.c_uint32), ("resolutionY", C.c_uint32),
                ("dataBuffer", C.POINTER(C.c_uint8)), ("dataLength", C.c_uint32)]


class _LocationData(C.Structure):
    _fields_ = [("theta", C.c_double), ("topPoint", C.c_int32), ("leftPoint", C.c_int32),
                ("locateW", C.c_int32), ("locateH", C.c_int32),
                ("actImgW", C.c_int32), ("actImgH", C.c_int32),
                ("xTangent", C.c_int32), ("yTangent", C.c_int32),
                ("analysisResolutionX", C.c_int32), ("analysisResolutionY", C.c_int32)]


class EpsonEngine:
    """ctypes 调用 libesimp2.so 的 IESIMP2Wrapper：Detect(纸边+倾角) / Crop(纠偏裁切)。"""

    def __init__(self):
        self.lib = C.CDLL(IMP2_LIB)
        create = self.lib.IESIMP2WrapperCreate
        create.argtypes = [C.POINTER(C.c_void_p)]
        create.restype = C.c_int32
        self.obj = C.c_void_p()
        if create(C.byref(self.obj)) != 0 or not self.obj.value:
            raise OSError("IESIMP2WrapperCreate failed")
        vt = C.cast(self.obj, C.POINTER(C.c_void_p))[0]
        fp = C.cast(vt, C.POINTER(C.c_void_p))
        self.detect = C.CFUNCTYPE(C.c_int32, C.c_void_p, C.POINTER(_CropParam),
                                  C.POINTER(_ImageData), C.POINTER(_LocationData))(fp[0])
        self.crop = C.CFUNCTYPE(C.c_int32, C.c_void_p, C.POINTER(_CropParam),
                                C.POINTER(_LocationData), C.POINTER(_ImageData),
                                C.POINTER(_ImageData))(fp[1])
        self.param = _CropParam()
        self.param.modelID = 0x282
        self.param.dtiParam = DTI_PARAM.encode()
        self.param.dtrPath = DTR_LIB.encode()
        self.param.esimp2Path = IMP2_LIB.encode()
        self.param.isCarrierSheet = b"\0"

    def close(self):
        if self.obj.value:
            self.lib.IESIMP2WrapperFree.argtypes = [C.c_void_p]
            self.lib.IESIMP2WrapperFree(self.obj)
            self.obj = C.c_void_p()

    @staticmethod
    def _image(img, dpi):
        buf = img.tobytes()
        arr = (C.c_uint8 * len(buf)).from_buffer_copy(buf)
        return _ImageData(img.width, img.height, 3, 8, int(dpi), int(dpi), arr, len(buf)), arr

    def refine(self, img, dpi):
        """对单张照片子图做 Epson 纸边检测+纠偏裁切；失败返回 None。"""
        pad = max(24, round(dpi / 6))
        canvas = Image.new("RGB", (img.width + 2 * pad, img.height + 2 * pad), (255, 255, 255))
        canvas.paste(img, (pad, pad))
        inimg, _keep = self._image(canvas, dpi)
        loc = _LocationData()
        if self.detect(self.obj, C.byref(self.param), C.byref(inimg), C.byref(loc)) != 0:
            return None
        if not (0 < loc.actImgW <= canvas.width and 0 < loc.actImgH <= canvas.height):
            return None
        sx = inimg.resolutionX / (loc.analysisResolutionX or inimg.resolutionX)
        sy = inimg.resolutionY / (loc.analysisResolutionY or inimg.resolutionY)
        for f in ("topPoint", "leftPoint", "locateW", "locateH", "actImgW", "actImgH", "xTangent", "yTangent"):
            v = getattr(loc, f)
            setattr(loc, f, int(round(v * (sy if f in ("topPoint", "locateH", "actImgH", "yTangent") else sx))))
        outbuf = (C.c_uint8 * (loc.actImgW * loc.actImgH * 3))()
        outimg = _ImageData(loc.actImgW, loc.actImgH, 3, 8, int(dpi), int(dpi), outbuf, len(outbuf))
        if self.crop(self.obj, C.byref(self.param), C.byref(loc), C.byref(inimg), C.byref(outimg)) != 0:
            return None
        out = Image.frombytes("RGB", (loc.actImgW, loc.actImgH), bytes(outbuf))
        return out, loc.theta


def find_device():
    try:
        out = subprocess.run(["scanimage", "-f", "%d%n"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ScanError(f"无法调用 scanimage（{exc}）。请确认已安装 sane-utils / epsonscan2。")
    for line in out.splitlines():
        if line.startswith("epsonscan2:"):
            return line.strip()
    raise ScanError("未找到 Epson 扫描仪。请确认扫描仪已开机、USB 已连接，然后重试。")


def scan_bed(dpi, mode="Color", log=None):
    """整版玻璃板扫描，返回临时 PNG 路径。mode: Color|Grayscale。"""
    dev = find_device()
    fd, path = tempfile.mkstemp(suffix=".png", prefix="epson-bed-")
    os.close(fd)
    if log:
        log(f"正在以 {dpi} dpi 扫描整版玻璃板（{'彩色' if mode == 'Color' else '灰度'}）…")
    try:
        subprocess.run(
            ["scanimage", "-d", dev, "--mode", mode, "--source", "Flatbed",
             "--scan-area", "Maximum", "--resolution", str(dpi),
             "--format=png", "--output-file", path],
            check=True, capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        os.unlink(path)
        tail = (exc.stderr or b"").decode(errors="replace").strip().splitlines()
        raise ScanError("扫描失败：" + (tail[-1] if tail else "扫描仪返回错误。请确认扫描仪就绪后重试。"))
    return path


def background_mask(gray):
    """从四边泛洪标记连通的白底；返回 foreground 布尔列表（True=照片）。"""
    w, h = gray.size
    px = gray.load()
    bright = bytearray(1 if px[x, y] >= BG_THRESHOLD else 0 for y in range(h) for x in range(w))
    seen = bytearray(w * h)
    stack = [i for i in range(w) if bright[i]]
    stack += [i for i in range((h - 1) * w, h * w) if bright[i]]
    stack += [y * w for y in range(h) if bright[y * w]]
    stack += [y * w + w - 1 for y in range(h) if bright[y * w + w - 1]]
    for i in stack:
        seen[i] = 1
    while stack:
        i = stack.pop()
        x, y = i % w, i // w
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                j = ny * w + nx
                if bright[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
    return bytearray(0 if seen[i] else 1 for i in range(w * h))


def components(fg, w, h):
    seen = bytearray(w * h)
    boxes = []
    for start in range(w * h):
        if not fg[start] or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        x0 = x1 = start % w
        y0 = y1 = start // w
        area = 0
        while stack:
            i = stack.pop()
            x, y = i % w, i // w
            area += 1
            x0, x1 = min(x0, x), max(x1, x)
            y0, y1 = min(y0, y), max(y1, y)
            for nx, ny in ((x - 1, y), (x + 1, y), (x - 1, y - 1), (x + 1, y - 1),
                           (x - 1, y + 1), (x + 1, y + 1), (x, y - 1), (x, y + 1)):
                if 0 <= nx < w and 0 <= ny < h:
                    j = ny * w + nx
                    if fg[j] and not seen[j]:
                        seen[j] = 1
                        stack.append(j)
        boxes.append((area, (x0, y0, x1 + 1, y1 + 1)))
    return boxes


def _fit(points):
    """Theil-Sen 中位数斜率抗角点污染，再最小二乘精修；返回 (斜率, 归一化残差)。"""
    pts = sorted(points)
    n = len(pts)
    if n < 12:
        return None, 1e9
    step = max(1, n // 40)
    lag = max(4, n // 3)
    slopes = []
    for i in range(0, n - lag, step):
        dx = pts[i + lag][0] - pts[i][0]
        if dx:
            slopes.append((pts[i + lag][1] - pts[i][1]) / dx)
    if not slopes:
        return None, 1e9
    slopes.sort()
    b = slopes[len(slopes) // 2]
    intercepts = sorted(p[1] - b * p[0] for p in pts)
    a = intercepts[n // 2]
    res = [abs(p[1] - (a + b * p[0])) for p in pts]
    mad = sorted(res)[n // 2] or 1e-9
    kept = [p for p, r in zip(pts, res) if r <= max(2.0, 4 * mad)]
    if len(kept) < 12:
        return None, 1e9
    n2 = len(kept)
    mx = sum(p[0] for p in kept) / n2
    my = sum(p[1] for p in kept) / n2
    sxx = sum((p[0] - mx) ** 2 for p in kept)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in kept)
    if sxx <= 0:
        return None, 1e9
    b = sxy / sxx
    a = my - b * mx
    sd = math.sqrt(sum((p[1] - (a + b * p[0])) ** 2 for p in kept) / n2)
    span = max(p[0] for p in kept) - min(p[0] for p in kept) or 1
    return b, sd / span


def skew_angle(fg, w, box):
    """纸边（阴影轮廓）顶边/左边直线拟合估计倾斜角，取残差更小者。"""
    x0, y0, x1, y1 = box
    mx = (x1 - x0) // 20
    my = (y1 - y0) // 20
    top = []
    for x in range(x0 + mx, x1 - mx):
        for y in range(y0, y1):
            if fg[y * w + x]:
                top.append((x, y))
                break
    left = []
    for y in range(y0 + my, y1 - my):
        for x in range(x0, x1):
            if fg[y * w + x]:
                left.append((y, x))
                break
    b1, r1 = _fit(top)
    b2, r2 = _fit(left)
    cands = []
    if b1 is not None and r1 < 0.01:
        cands.append((r1, math.degrees(math.atan(b1))))
    if b2 is not None and r2 < 0.01:
        cands.append((r2, -math.degrees(math.atan(b2))))
    if not cands:
        return 0.0
    ang = min(cands)[1]
    return ang if abs(ang) <= 15 else 0.0


def _border_mean(gray):
    w, h = gray.size
    px = gray.load()
    vals = [px[x, 0] for x in range(w)] + [px[x, h - 1] for x in range(w)]
    vals += [px[0, y] for y in range(h)] + [px[w - 1, y] for y in range(h)]
    return sum(vals) / len(vals)


def split_image(img, dpi, deskew=True, orient=False, log=None):
    """整版图 -> 逐张裁切结果列表。img 须为 RGB。失败抛 ScanError 子类。"""
    scale = min(1.0, MASK_MAX_SIDE / max(img.size))
    small = img.convert("L").resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))))
    w, h = small.size
    fg = background_mask(small)
    boxes = [(a, b) for a, b in components(fg, w, h) if a >= w * h * MIN_AREA_RATIO]
    boxes.sort(key=lambda t: (t[1][1] // (h // 6), t[1][0]))  # 先上后下、先左后右
    border = _border_mean(small)
    if not boxes:
        if border < 200:
            raise DarkBedError("扫描背景不是白色（可能没合盖或用了深色底）。请合上盖子 / 用白色背景后重试。")
        raise NoPhotosError("未检测到照片：请确认照片之间留有约 2 cm 白色间隙、且未贴到玻璃边缘。")
    if len(boxes) == 1 and boxes[0][0] >= 0.9 * w * h and border < 200:
        raise DarkBedError("扫描背景不是白色（可能没合盖或用了深色底）。请合上盖子 / 用白色背景后重试。")
    margin = max(2, round(MARGIN_MM / 25.4 * dpi))
    ctx = max(margin, round(3.0 / 25.4 * dpi))   # 送给 Epson 引擎的子图上下文余量
    engine = None
    if deskew:
        try:
            engine = EpsonEngine()
        except Exception as exc:
            if log:
                log(f"提示：Epson 插件引擎不可用（{exc}），改用本地裁切。")
    photos = []
    for _, (x0, y0, x1, y1) in boxes:
        inv = 1 / scale
        fx0, fy0, fx1, fy1 = (round(v * inv) for v in (x0, y0, x1, y1))
        sub = img.crop((max(0, fx0 - ctx), max(0, fy0 - ctx),
                        min(img.width, fx1 + ctx), min(img.height, fy1 + ctx)))
        refined = engine.refine(sub, dpi) if engine else None
        if refined:
            crop, ang = refined
            used_engine = True
        else:
            ang = skew_angle(fg, w, (x0, y0, x1, y1)) if deskew else 0.0
            crop = img.crop((max(0, fx0 - margin), max(0, fy0 - margin),
                             min(img.width, fx1 + margin), min(img.height, fy1 + margin)))
            if abs(ang) > 0.3:
                crop = crop.rotate(ang, resample=Image.BICUBIC, expand=True, fillcolor=(255, 255, 255))
                g = crop.convert("L")
                gp = g.load()
                top, bottom, left, right = 0, g.height, 0, g.width
                while top < bottom and all(gp[x, top] >= 255 for x in range(g.width)):
                    top += 1
                while bottom > top and all(gp[x, bottom - 1] >= 255 for x in range(g.width)):
                    bottom -= 1
                while left < right and all(gp[left, y] >= 255 for y in range(top, bottom)):
                    left += 1
                while right > left and all(gp[right - 1, y] >= 255 for y in range(top, bottom)):
                    right -= 1
                crop = crop.crop((left, top, right, bottom))
            used_engine = False
        odeg = 0
        if orient:
            crop, odeg = auto_orient(crop)
        photos.append(Photo(crop, ang, used_engine, odeg))
    if engine:
        engine.close()
    return photos


def _face_cascade(cv2):
    """按 pip 包 / 系统 opencv-data / 本地数据目录 顺序找人脸模型。"""
    candidates = []
    data = getattr(cv2, "data", None)
    if data is not None:
        candidates.append(os.path.join(data.haarcascades, "haarcascade_frontalface_default.xml"))
    candidates += [
        "/usr/share/opencv4/haarcascades/haarcascade_frontalface_default.xml",
        "/usr/share/openscansmart-linux/haarcascade_frontalface_default.xml",
        str(Path.home() / ".local" / "share" / "openscansmart-linux" / "haarcascade_frontalface_default.xml"),
    ]
    for p in candidates:
        if os.path.exists(p):
            clf = cv2.CascadeClassifier(p)
            if not clf.empty():
                return clf
    return None


def auto_orient(img):
    """人脸自动转正：四个方向试人脸检测，转到认出人脸的方向；认不出保持原样。

    返回 (图像, 转正角度)。依赖 python3-opencv（缺失时静默不处理）。
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        return img, 0
    clf = _face_cascade(cv2)
    if clf is None:
        return img, 0
    gray = img.convert("L")
    scale = min(1.0, 800 / max(gray.size))
    if scale < 1:
        gray = gray.resize((max(1, round(gray.width * scale)), max(1, round(gray.height * scale))))
    trans = {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180,
             270: Image.Transpose.ROTATE_270}
    best_rot, best_score = 0, 0
    for rot in (0, 90, 180, 270):
        im = gray.transpose(trans[rot]) if rot else gray
        arr = np.asarray(im)
        minside = max(24, round(im.width * 0.06))
        faces = clf.detectMultiScale(arr, scaleFactor=1.1, minNeighbors=5,
                                     minSize=(minside, minside))
        score = sum(int(w) * int(h) for (_, _, w, h) in faces)
        if score > best_score:
            best_score, best_rot = score, rot
    if best_rot == 0 or best_score == 0:
        return img, 0
    return img.transpose(trans[best_rot]), best_rot


def enhance(img):
    """褪色修复：逐通道自动对比度 + 饱和度恢复（改善褪色/发灰的老照片）。"""
    rgb = img.convert("RGB")
    out = Image.merge("RGB", [ImageOps.autocontrast(b, cutoff=1) for b in rgb.split()])
    return ImageEnhance.Color(out).enhance(1.25)


def backlight(img):
    """背光校正：LAB 亮度通道 CLAHE，提亮暗部、压制过曝背景。"""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return img
    lab = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
    return Image.fromarray(cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2RGB))


def denoise(img):
    """颗粒降噪：OpenCV 非局部均值降噪（老照片颗粒/扫描噪点）。"""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return img
    arr = np.asarray(img.convert("RGB"))
    return Image.fromarray(cv2.fastNlMeansDenoisingColored(arr, None, 4, 4, 7, 21))


def unsharp(img):
    """锐化：USM 反锐化掩模（ScanSmart/Epson Scan 2 同款思路）。"""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return img
    arr = np.asarray(img.convert("RGB")).astype(np.float32)
    blur = cv2.GaussianBlur(arr, (0, 0), 2.0)
    return Image.fromarray(np.clip(arr * 1.6 - blur * 0.6, 0, 255).astype(np.uint8))


def save_photo(img, dest, fmt, quality, dpi, grayscale=False, fast=False):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if grayscale and img.mode != "L":
        img = img.convert("L")
    if fmt == "jpeg":
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.save(dest, quality=int(quality), dpi=(dpi, dpi))
    elif fmt == "png":
        # fast=1 级压缩：旋转等交互操作秒存；默认 6 级体积更小
        img.save(dest, dpi=(dpi, dpi), compress_level=1 if fast else 6)
    elif fmt == "tiff":
        img.save(dest, dpi=(dpi, dpi))
    else:
        raise ScanError(f"不支持的格式：{fmt}")


def next_number(out_dir, prefix):
    """目录中已有 前缀_编号.* 的最大编号 + 1（跨批次/跨重启连续，不覆盖）。"""
    out_dir = Path(out_dir)
    pat = re.compile(re.escape(prefix) + r"_(\d+)\.(?:jpg|jpeg|png|tif|tiff)$", re.IGNORECASE)
    best = 0
    if out_dir.is_dir():
        for p in out_dir.iterdir():
            m = pat.match(p.name)
            if m:
                best = max(best, int(m.group(1)))
    return best + 1
