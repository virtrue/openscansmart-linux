#!/bin/bash
# 构建 scansmart-linux_1.0.0_amd64.deb（无需 debhelper，dpkg-deb 直打）
set -e
cd "$(dirname "$0")"
R=build/root
rm -rf build
mkdir -p "$R/DEBIAN" "$R/usr/bin" "$R/usr/lib/scansmart-linux/scansmart_linux" \
    "$R/usr/share/applications" "$R/usr/share/scansmart-linux" \
    "$R/usr/share/doc/scansmart-linux"
for s in 16 32 48 64 128 256; do
    mkdir -p "$R/usr/share/icons/hicolor/${s}x${s}/apps"
done
cp debian/control debian/postinst "$R/DEBIAN/"
chmod 755 "$R/DEBIAN/postinst"
install -m 755 src/gui.py "$R/usr/lib/scansmart-linux/gui.py"
install -m 755 src/cli.py "$R/usr/lib/scansmart-linux/cli.py"
install -m 644 src/scansmart_linux/core.py src/scansmart_linux/__init__.py \
    "$R/usr/lib/scansmart-linux/scansmart_linux/"
printf '#!/bin/sh\nexec /usr/bin/python3 /usr/lib/scansmart-linux/gui.py "$@"\n' \
    > "$R/usr/bin/scansmart-linux-gui"
printf '#!/bin/sh\nexec /usr/bin/python3 /usr/lib/scansmart-linux/cli.py "$@"\n' \
    > "$R/usr/bin/scansmart-linux"
chmod 755 "$R/usr/bin/scansmart-linux" "$R/usr/bin/scansmart-linux-gui"
install -m 644 data/org.local.ScanSmartLinux.desktop "$R/usr/share/applications/"
mkdir -p "$R/usr/share/icons/hicolor/scalable/apps"
install -m 644 data/scansmart-linux.svg "$R/usr/share/icons/hicolor/scalable/apps/"
# 图标 PNG 为生成物：缺失时从 SVG 渲染（需 librsvg / gdk-pixbuf）
if [ ! -f data/icons/256.png ]; then
    /usr/bin/python3 - <<'PY'
from pathlib import Path
import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf
P = Path("data")
(P / "icons").mkdir(exist_ok=True)
for s in (16, 32, 48, 64, 128, 256):
    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(P / "scansmart-linux.svg"), s, s, True)
    pb.savev(str(P / "icons" / f"{s}.png"), "png", [], [])
PY
fi
for s in 16 32 48 64 128 256; do
    install -m 644 "data/icons/${s}.png" \
        "$R/usr/share/icons/hicolor/${s}x${s}/apps/scansmart-linux.png"
done
mkdir -p "$R/usr/share/metainfo"
install -m 644 data/org.local.ScanSmartLinux.metainfo.xml "$R/usr/share/metainfo/"
install -m 644 data/haarcascade_frontalface_default.xml "$R/usr/share/scansmart-linux/"
install -m 644 README.md "$R/usr/share/doc/scansmart-linux/"
dpkg-deb --build --root-owner-group "$R" build/scansmart-linux_1.0.0_amd64.deb
echo "OK: $(realpath build/scansmart-linux_1.0.0_amd64.deb)"
