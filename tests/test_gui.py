#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""GUI 全流程自动化测试（虚拟屏 :99，mock 扫描仪，走真实信号路径）。

覆盖：启动布局/设置弹窗/配置持久化/扫描流水线/连续编号/旋转/预览/
删除/撤销/失败分支/窗口缩放/设置弹窗不撑主窗口。
"""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# GUI 路径：EPB_GUI 环境变量 > 工程源码 > 已安装 > 开发态
_GUI_CANDS = ([Path(os.environ["EPB_GUI"])] if os.environ.get("EPB_GUI") else []) + [
    Path(__file__).resolve().parents[1] / "src" / "gui.py",
    Path("/usr/lib/openscansmart-linux/gui.py"),
    Path.home() / ".local/bin/openscansmart-linux-gui"]
GUI = str(next(p for p in _GUI_CANDS if p.exists()))
for _p in (Path(GUI).resolve().parent, Path.home() / ".local/lib"):
    if (_p / "openscansmart_linux").is_dir():
        sys.path.insert(0, str(_p))
        break
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, GLib, Gio
from PIL import Image
import numpy as np
from openscansmart_linux import core

TMP = Path(tempfile.mkdtemp(prefix="epb-gui-test-"))
OUT = TMP / "test-out"
OUT.mkdir(exist_ok=True)
for p in OUT.iterdir():
    p.unlink()
CFG = TMP / "test-config.json"
CFG.unlink(missing_ok=True)

spec = importlib.util.spec_from_loader(
    "epbgui", importlib.machinery.SourceFileLoader("epbgui", GUI))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.CONFIG_PATH = CFG

# ---------- mock 扫描仪 ----------
BED = TMP / "fake-bed.png"
state = {"n": 2, "fail": None}


def fake_scan(dpi, mode="Color", log=None):
    if state["fail"]:
        raise state["fail"]
    im = Image.new("RGB", (2480, 3508), (250, 250, 250))
    rects = [(300, 400, 1150, 1500), (1400, 700, 2300, 1900)][:state["n"]]
    for (x0, y0, x1, y1) in rects:
        a = (np.random.RandomState(3).rand(y1 - y0, x1 - x0, 3) * 120 + 60).astype(np.uint8)
        im.paste(Image.fromarray(a), (x0, y0))
    im.save(BED)
    return str(BED)


core.scan_bed = fake_scan

app = m.App()
app.set_application_id("org.local.OpenScanSmartTest")
app.cfg.update(outdir=str(OUT), prefix="tphoto", dpi=300, format="png",
               orient=False, deskew=True, enhance=False, denoise=False,
               backlight=False, unsharp=False)

R = []


def check(name, cond):
    R.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name, flush=True)


def descendants(w):
    c = w.get_first_child()
    while c:
        yield c
        yield from descendants(c)
        c = c.get_next_sibling()


def alert_button(label):
    for tl in Gtk.Window.list_toplevels():
        if tl in (app.win, app.settings_dialog):
            continue
        for d in descendants(tl):
            if isinstance(d, Gtk.Button) and d.get_label() == label:
                return d
    return None


def toplevel(title):
    for tl in Gtk.Window.list_toplevels():
        if tl.get_title() == title:
            return tl
    return None


def wait(cond, then, timeout=60):
    t0 = time.monotonic()

    def tick():
        if cond():
            then()
            return False
        if time.monotonic() - t0 > timeout:
            check("TIMEOUT " + then.__name__, False)
            finish()
            return False
        return True
    GLib.timeout_add(100, tick)


def finish():
    print(f"\nGUI {sum(R)}/{len(R)} passed", flush=True)
    app.win.destroy()
    GLib.timeout_add(300, lambda: (app.quit(), False)[1])


def cfg_disk():
    return json.loads(CFG.read_text(encoding="utf-8"))


# ---------- S0 启动 + 设置弹窗 ----------
def s0():
    check("window up", app.win.get_allocated_height() > 400)
    mn, _ = app.win.get_preferred_size()
    check("main min-height small", mn.height < 400)
    check("hint numbering", "tphoto_001.png" in app.hint_label.get_text())
    check("empty label visible", app.empty_label.get_visible())
    check("dialog hidden at start", not app.settings_dialog.get_visible())
    h0 = app.win.get_allocated_height()
    app.settings_btn.emit("clicked")
    check("settings dialog opens", app.settings_dialog.get_visible())
    check("dialog does not stretch main", app.win.get_allocated_height() == h0)
    g = app.settings_grid
    g.get_child_at(1, 1).set_active_id("600")
    check("dpi persisted", app.cfg["dpi"] == 600 and cfg_disk()["dpi"] == 600)
    g.get_child_at(1, 6).set_active(False)
    check("switch persisted", cfg_disk()["deskew"] is False)
    g.get_child_at(1, 6).set_active(True)
    g.get_child_at(1, 3).set_active_id("jpeg")
    check("jpeg enables quality", app.quality_spin.get_sensitive())
    g.get_child_at(1, 3).set_active_id("png")
    check("png disables quality", not app.quality_spin.get_sensitive())
    g.get_child_at(1, 1).set_active_id("300")
    check("no outdir row in settings", g.get_child_at(0, 5) is not None
          and "前缀" in g.get_child_at(0, 5).get_label())
    app._apply_outdir(str(OUT))
    check("outdir persisted", cfg_disk()["outdir"] == str(OUT))
    check("hint shows outdir", str(OUT) in app.hint_label.get_text())
    app.prefix_entry.set_text("tphoto")
    app.settings_dialog.response(Gtk.ResponseType.CLOSE)
    check("dialog closes", not app.settings_dialog.get_visible())
    app.settings_btn.emit("clicked")
    check("dialog reopens w/ state", app.settings_dialog.get_visible()
          and g.get_child_at(1, 1).get_active_id() == "300")
    app.settings_dialog.response(Gtk.ResponseType.CLOSE)
    app.about_btn.emit("clicked")
    check("about opens", app.about_dialog.get_visible())
    check("about version", app.about_dialog.get_version() == m.__version__)
    check("about repo", app.about_dialog.get_website()
          == "https://github.com/virtrue/openscansmart-linux")
    check("about copyright", "virtrue" in app.about_dialog.get_copyright())
    app.about_dialog.emit("close-request")
    check("about closes", not app.about_dialog.get_visible())
    check("outdir button explicit", "更改目录" in app.outdir_btn.get_label())
    app.scan_btn.emit("clicked")
    check("busy disables scan", not app.scan_btn.get_sensitive())
    check("busy disables settings", not app.settings_grid.get_sensitive())
    check("busy disables outdir", not app.outdir_btn.get_sensitive())
    wait(lambda: len(app.cards) == 2 and not app.busy, s1)


# ---------- S1 第一批结果 ----------
def s1():
    check("batch1 files", (OUT / "tphoto_001.png").exists() and (OUT / "tphoto_002.png").exists())
    check("hint continues", "tphoto_003.png" in app.hint_label.get_text())
    check("undo enabled", app.undo_btn.get_sensitive())
    check("empty label hidden", not app.empty_label.get_visible())
    check("status 2 photos", "2 张" in app.status_label.get_text())
    check("ready re-enables", app.scan_btn.get_sensitive() and app.settings_grid.get_sensitive())
    check("ready re-enables outdir", app.outdir_btn.get_sensitive())
    check("scan label next", app.scan_btn.get_label() == "扫描下一批")
    path = sorted(app.cards)[0]
    info = app.cards[path]
    s0_size = Image.open(path).size
    p0 = info["pic"].get_paintable()
    info["btns"][1].emit("clicked")
    check("rotate busy guard", info["busy"] and not info["btns"][1].get_sensitive())
    check("thumb instant rotate", info["pic"].get_paintable() is not p0)
    wait(lambda: not info["busy"], lambda: s2(path, s0_size))


def s2(path, size0):
    size1 = Image.open(path).size
    check("rotate persisted swap", size1 == (size0[1], size0[0]))
    check("rotate btns re-enabled", all(b.get_sensitive() for b in app.cards[path]["btns"]))
    thumb = next(d for d in descendants(app.cards[path]["child"]) if isinstance(d, Gtk.Button))
    thumb.emit("clicked")
    wait(lambda: toplevel(path.name) is not None, lambda: s3(path))


def s3(path):
    dlg = toplevel(path.name)
    check("preview has picture", any(isinstance(d, Gtk.Picture) for d in descendants(dlg)))
    dlg.response(Gtk.ResponseType.CLOSE)
    wait(lambda: toplevel(path.name) is None, lambda: s4(path))


def s4(path):
    check("preview closed", toplevel(path.name) is None)
    state["n"] = 1
    app.scan_btn.emit("clicked")
    wait(lambda: len(app.cards) == 3 and not app.busy, lambda: s5(path))


# ---------- S5 第二批 + 删除 ----------
def s5(path):
    check("batch2 numbering", (OUT / "tphoto_003.png").exists())
    app.cards[path]["btns"][2].emit("clicked")
    wait(lambda: alert_button("删除") is not None, lambda: s6(path))


def s6(path):
    alert_button("删除").emit("clicked")
    wait(lambda: not path.exists() and len(app.cards) == 2, s7)


# ---------- S7 撤销 ----------
def s7():
    check("delete removed card", len(app.cards) == 2)
    app.undo_btn.emit("clicked")
    wait(lambda: alert_button("删除") is not None, s8)


def s8():
    alert_button("删除").emit("clicked")
    wait(lambda: len(app.cards) == 1 and not app.undo_btn.get_sensitive(), s9)


# ---------- S9 失败分支 ----------
def s9():
    check("undo removed batch", not (OUT / "tphoto_003.png").exists())
    state["fail"] = core.NoPhotosError("未检测到照片：请确认照片之间留有约 2 cm 白色间隙。")
    app.scan_btn.emit("clicked")
    wait(lambda: alert_button("好") is not None, s10)


def s10():
    check("fail restores ready", app.scan_btn.get_sensitive())
    alert_button("好").emit("clicked")
    wait(lambda: alert_button("好") is None, s10b)


# ---------- S10b 目录选择响应逻辑（stub 对话框；native portal 在虚拟屏外进程） ----------
def s10b():
    class FakeDlg:
        def __init__(self, path):
            self._f = Gio.File.new_for_path(path)
            self.destroyed = False

        def get_file(self):
            return self._f

        def destroy(self):
            self.destroyed = True

    other = TMP / "other-out"
    other.mkdir(exist_ok=True)
    dlg = FakeDlg(str(other))
    app._dir_chosen(dlg, Gtk.ResponseType.CANCEL)
    check("cancel keeps outdir", app.cfg["outdir"] == str(OUT) and dlg.destroyed)
    dlg2 = FakeDlg(str(other))
    app._dir_chosen(dlg2, Gtk.ResponseType.ACCEPT)
    check("accept applies outdir", app.cfg["outdir"] == str(other)
          and cfg_disk()["outdir"] == str(other))
    check("hint follows outdir", str(other) in app.hint_label.get_text())
    app._apply_outdir(str(OUT))
    check("outdir restored", app.cfg["outdir"] == str(OUT))
    s11()


# ---------- S11 窗口缩放 + 小窗下的设置弹窗 ----------
def s11():
    state["fail"] = None
    wid = subprocess.run(["xdotool", "search", "--name", "OpenScanSmart"],
                         capture_output=True, text=True).stdout.split()[0]
    subprocess.run(["xdotool", "windowsize", wid, "900", "500"], check=True)
    wait(lambda: app.win.get_allocated_height() <= 520, s12)


def s12():
    a = app.scan_btn.get_allocation()
    check("bottom bar inside small win", a.y + a.height <= app.win.get_allocated_height())
    subprocess.run(["scrot", "-o", str(TMP / "ui-5.png")], check=True)
    h0 = app.win.get_allocated_height()
    app.settings_btn.emit("clicked")
    check("dialog on small win", app.settings_dialog.get_visible()
          and app.win.get_allocated_height() == h0)
    GLib.timeout_add(400, s13)


def s13():
    subprocess.run(["scrot", "-o", str(TMP / "ui-6.png")], check=True)
    app.settings_dialog.response(Gtk.ResponseType.CLOSE)
    finish()


GLib.timeout_add(800, s0)
app.run(None)
sys.exit(0 if all(R) else 1)
