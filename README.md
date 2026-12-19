# 照片批量扫描 epson-photo-batch

Batch-scan multiple photos on an Epson flatbed (Perfection V19II etc.) under Linux —
one whole-bed scan, automatic per-photo split / deskew / tight crop, face auto-orient,
optional old-photo restoration, continuous numbering that never overwrites.
Foolproof GTK4 pipeline UI + CLI. 中文说明见下。

玻璃板一次放多张照片 → 官方 Epson 驱动整版扫描 → 本地自动分张 →
Epson 官方 Linux 插件引擎逐张纸边检测 / 纠偏 / 紧致裁切 → 人脸自动转正 →
可选老照片修复（褪色 / 颗粒降噪 / 背光 / 锐化）→ 编号跨批次连续保存、不覆盖。

GTK4 傻瓜式流水线：准备扫描 → 扫描 → 展示 → 保存 → 自动回到准备。
配置（dpi / 色彩 / 格式 / 质量 / 输出目录 / 前缀 / 各开关）弹窗设置、永久保存。

## 依赖 / Requirements

开源依赖（.deb 的 `Depends` 自动安装）：`python3-gi`、GTK4、Pillow、numpy、OpenCV、`sane-utils`。

**Epson 官方驱动需另行安装**（专有软件，本仓库不分发）：
<https://support.epson.net/linux/en/epsonscan2.html>
安装后提供 `epsonscan2` SANE 后端与 `libesimp2.so` 精裁引擎（ABI 取自 epsonscan2
开源部分的 `ESIMP2Wrapper.h`）。引擎缺失时自动回退本地裁切；无驱动时给出友好提示。

## 构建与安装 / Build & Install

```bash
./build.sh                          # 生成 build/epson-photo-batch_<ver>_amd64.deb
sudo apt install ./build/epson-photo-batch_*.deb
```

菜单「照片批量扫描」启动 GUI（桌面入口文件名与 Wayland app_id 一致：
`org.local.EpsonPhotoBatch.desktop`）；命令行 `epson-photo-batch --help`。
卸载：`sudo apt remove epson-photo-batch`（用户照片与配置保留）。
包带 AppStream 元数据，可在 GNOME"软件"中心看到并图形化卸载。

## 自动化测试 / Tests

```bash
python3 tests/test_core.py                      # 核心无头测试（合成图，自包含）
# 可选：用真实正脸照片加测人脸转正像素级还原
EPB_FACE_PHOTO=/path/to/face.jpg python3 tests/test_core.py

Xvfb :99 -screen 0 1280x800x24 &                # GUI 测试需虚拟屏 + xdotool + scrot
DISPLAY=:99 GDK_BACKEND=x11 python3 tests/test_gui.py   # mock 扫描仪，走真实信号路径
# 回归已安装版本：
EPB_SRC=/usr/lib/epson-photo-batch python3 tests/test_core.py
EPB_GUI=/usr/lib/epson-photo-batch/gui.py DISPLAY=:99 GDK_BACKEND=x11 python3 tests/test_gui.py
```

## 目录 / Layout

- `src/gui.py` / `src/cli.py`：GTK4 界面 / 命令行入口
- `src/epson_photo_batch/core.py`：共用核心（扫描 / 分张 / 引擎 / 修复 / 编号）
- `data/`：桌面入口、AppStream 元数据、图标 SVG（PNG 构建时生成）、人脸模型
- `debian/`：control / postinst；`build.sh`：dpkg-deb 直打，无需 debhelper
- `tests/`：核心 + GUI 全流程自动化断言

## 第三方声明 / Third-party notices

- `data/haarcascade_frontalface_default.xml`：OpenCV 开源人脸模型数据
  （OpenCV 项目，Apache-2.0 / BSD 许可），随包分发用于人脸转正。
- Epson `epsonscan2` 驱动与 `libesimp2.so` / `libesdtr.so` 引擎为 Epson 专有软件，
  **不包含在本仓库**；运行时动态调用系统已安装副本，缺失即回退。
- 图标为本项目原创 SVG（MIT）。

## 许可 / License

MIT（见 `LICENSE`）。
