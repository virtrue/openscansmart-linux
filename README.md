# openscansmart-linux

Epson ScanSmart 在 Linux 上缺失的"多照片批量扫描"能力的开源替代。
非官方项目，与 Epson 无关联；Epson / ScanSmart 商标仅用于描述兼容性。

An open-source fill-in for the multi-photo batch scanning that Epson's official
Linux software lacks (Windows ScanSmart has it). Unofficial; not affiliated with
Epson. Trademarks used only to describe compatibility.

## 为什么做这个

Windows 上的 ScanSmart 可以"玻璃板放多张照片、一次扫描、自动分张"；Epson 官方
Linux 驱动 / Scan 2 却只把整版扫成一张图，没有分张能力。Wine / 虚拟机跑 Windows
版受驱动限制走不通，第三方商业扫描软件付费且闭源。于是有了本项目：在原生 Linux
上把这条链路补齐，让 Linux 用户获得与 ScanSmart 同等的批量扫描体验，把逐张扫描、
手动裁切、手动旋转、手动起名的重复劳动压缩到"放照片、点扫描"两个动作。

## 主要功能与原理

**1. 整版一次扫描，自动分张**
采集走官方 `epsonscan2` SANE 驱动。分张用本地视觉：从四边泛洪标记连通的白底，
剩余连通域即每张照片，靠"白色间隙"区分彼此——因此摆放要求照片间隔 ≥2 cm、
离玻璃边 ≥6 mm、合盖白底。

**2. 逐张纠偏与紧致裁切**
通过 ctypes 直接调用 Epson 官方 Linux 插件引擎 `libesimp2.so`（与 Windows
ScanSmart 同族算法，ABI 来自 epsonscan2 开源部分）：纸边检测 → 倾角估计 →
旋转纠偏 → 紧致裁切。引擎缺失时回退本地直线拟合纠偏，功能不中断。

**3. 傻瓜式流水线与连续编号**
状态机"准备 → 扫描 → 展示 → 保存 → 自动回到准备"，无需学习。编号取输出目录
已有最大编号续排，跨批次、跨重启连续且不覆盖旧文件。输出目录用主界面右下角
「更改目录」按钮调整；分辨率 / 色彩 / 格式 / 质量 / 前缀等配置弹窗设置、永久保存。
顶栏「关于」含版本、仓库地址与许可信息。

**4. 人脸自动转正**
OpenCV Haar 正脸检测，四个方向试测、采用认出人脸的方向，省去逐张手动旋转；
无人脸的照片保持原样，仍可一键左转 / 右转（缩略图即时响应，全分辨率后台写回）。

**5. 老照片修复（可选，与 ScanSmart 同为 OpenCV 路线）**
褪色修复＝逐通道自动对比度＋饱和度恢复；颗粒降噪＝非局部均值；
背光校正＝亮度通道 CLAHE；锐化＝USM。新照片全关即可。

**6. 原生打包与质量保障**
.deb 一键安装、自动装齐开源依赖，软件中心可见、可图形化卸载；核心与 GUI 全流程
自动化测试（虚拟屏 + 真实键鼠冒烟）。Epson 专有驱动不随包分发，缺失时友好提示。

## 安装与使用

前置：Epson 官方 Linux 驱动（专有，另行安装）
<https://support.epson.net/linux/en/epsonscan2.html>

```bash
./build.sh                                   # 生成 .deb
sudo apt install ./build/openscansmart-linux_*.deb
```

菜单「OpenScanSmart」启动：放好照片 → 点「开始扫描」→
检查 / 旋转 / 删除 → 放下一批继续。卸载 `sudo apt remove openscansmart-linux`
（照片与配置保留；旧品牌 epson-photo-batch 的配置自动兼容读取）。

命令行：`openscansmart-linux --dpi 600`（整版扫描分张）或 `--input 整版.png`（离线分张）。

## 测试

```bash
python3 tests/test_core.py        # 核心无头断言（合成图自包含）
Xvfb :99 -screen 0 1280x800x24 &  # GUI 全流程需虚拟屏 + xdotool + scrot
DISPLAY=:99 GDK_BACKEND=x11 python3 tests/test_gui.py
```

可选 `EPB_FACE_PHOTO=正脸照片.jpg` 加测人脸转正像素级还原。

## 第三方与许可

- 人脸模型数据来自 OpenCV（Apache-2.0 / BSD），随包分发；
- Epson 驱动与引擎为专有软件，**不包含在本仓库**，运行时调用系统已安装副本；
- 本项目代码与图标：MIT（见 `LICENSE`）。
