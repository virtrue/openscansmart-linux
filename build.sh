#!/bin/bash
# 构建 .deb（无需 debhelper，dpkg-deb 直打）
# 版本号唯一来源：src/openscansmart_linux/__init__.py 的 __version__
set -e
cd "$(dirname "$0")"
VER=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/openscansmart_linux/__init__.py)
R=build/root
rm -rf build
mkdir -p "$R/DEBIAN" "$R/usr/bin" "$R/usr/lib/openscansmart-linux/openscansmart_linux" \
    "$R/usr/share/applications" "$R/usr/share/openscansmart-linux" \
    "$R/usr/share/doc/openscansmart-linux"
for s in 16 32 48 64 128 256; do
    mkdir -p "$R/usr/share/icons/hicolor/${s}x${s}/apps"
done
cp debian/control debian/postinst "$R/DEBIAN/"
sed -i "s/^Version: .*/Version: ${VER}/" "$R/DEBIAN/control"
chmod 755 "$R/DEBIAN/postinst"
install -m 755 src/gui.py "$R/usr/lib/openscansmart-linux/gui.py"
install -m 755 src/cli.py "$R/usr/lib/openscansmart-linux/cli.py"
install -m 644 src/openscansmart_linux/core.py src/openscansmart_linux/__init__.py \
    "$R/usr/lib/openscansmart-linux/openscansmart_linux/"
printf '#!/bin/sh\nexec /usr/bin/python3 /usr/lib/openscansmart-linux/gui.py "$@"\n' \
    > "$R/usr/bin/openscansmart-linux-gui"
printf '#!/bin/sh\nexec /usr/bin/python3 /usr/lib/openscansmart-linux/cli.py "$@"\n' \
    > "$R/usr/bin/openscansmart-linux"
chmod 755 "$R/usr/bin/openscansmart-linux" "$R/usr/bin/openscansmart-linux-gui"
install -m 644 data/org.local.OpenScanSmart.desktop "$R/usr/share/applications/"
mkdir -p "$R/usr/share/icons/hicolor/scalable/apps"
install -m 644 data/openscansmart-linux.svg "$R/usr/share/icons/hicolor/scalable/apps/"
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
    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(P / "openscansmart-linux.svg"), s, s, True)
    pb.savev(str(P / "icons" / f"{s}.png"), "png", [], [])
PY
fi
for s in 16 32 48 64 128 256; do
    install -m 644 "data/icons/${s}.png" \
        "$R/usr/share/icons/hicolor/${s}x${s}/apps/openscansmart-linux.png"
done
mkdir -p "$R/usr/share/metainfo"
install -m 644 data/org.local.OpenScanSmart.metainfo.xml "$R/usr/share/metainfo/"
install -m 644 data/haarcascade_frontalface_default.xml "$R/usr/share/openscansmart-linux/"
install -m 644 README.md "$R/usr/share/doc/openscansmart-linux/"
dpkg-deb --build --root-owner-group "$R" "build/openscansmart-linux_${VER}_amd64.deb"
echo "OK: $(realpath "build/openscansmart-linux_${VER}_amd64.deb")"
