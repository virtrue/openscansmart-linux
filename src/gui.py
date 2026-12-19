#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""照片批量扫描（图形界面版，GTK4）。

傻瓜式流水线：准备扫描 -> 扫描 -> 展示 -> 自动保存 -> 自动回到准备扫描。
配置（分辨率/色彩/格式/质量/输出目录/前缀/纠偏/增强）一次调好、永久保存；
编号跨批次、跨重启自动连续，不覆盖旧照片。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE, Path.home() / ".local" / "lib"):
    if (_p / "openscansmart_linux").is_dir():
        sys.path.insert(0, str(_p))
        break
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Gdk, GLib, Gio, Pango, GdkPixbuf  # noqa: E402
from PIL import Image  # noqa: E402
from openscansmart_linux import core, __version__  # noqa: E402

CONFIG_PATH = Path.home() / ".config" / "openscansmart-linux" / "config.json"
DEFAULT_OUTDIR = str(Path.home() / "图片" / "照片批量扫描")
DEFAULTS = {
    "dpi": 300,
    "mode": "Color",          # Color | Grayscale
    "format": "jpeg",         # jpeg | png | tiff
    "quality": 95,
    "outdir": DEFAULT_OUTDIR,
    "prefix": "photo",
    "deskew": True,
    "enhance": False,
    "orient": True,
    "denoise": False,
    "backlight": False,
    "unsharp": False,
}

CSS = """
.status { font-size: 15px; font-weight: 600; }
.big-scan { font-size: 17px; font-weight: 700; padding: 10px 30px; }
.card { background: alpha(currentColor, 0.05); border-radius: 12px; padding: 8px; }
.card button { font-size: 12px; padding: 2px 6px; }
.thumb { padding: 0; border-radius: 8px; }
.dim { font-size: 12px; opacity: 0.75; }
.hint { font-size: 12px; opacity: 0.7; }
.settings-title { font-weight: 700; }
"""


def load_config():
    cfg = dict(DEFAULTS)
    path = CONFIG_PATH
    if not path.exists():  # 兼容旧品牌 epson-photo-batch 的配置
        old = Path.home() / ".config" / "epson-photo-batch" / "config.json"
        if old.exists():
            path = old
    try:
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def clean_prefix(text):
    text = re.sub(r"[^\w\-]", "_", text.strip(), flags=re.UNICODE).strip("_")
    return text or "photo"


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.local.OpenScanSmart")
        self.cfg = load_config()
        self.cards = {}          # Path -> {"child", "pic", "label"}
        self.last_batch = []
        self.busy = False
        self.alive = True

    # ---------- UI 构建 ----------
    def do_activate(self):
        if getattr(self, "win", None):
            self.win.unminimize()
            self.win.present()
            return
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        win = Gtk.ApplicationWindow(application=self, title="OpenScanSmart")
        win.set_default_size(1020, 700)
        win.set_icon_name("openscansmart-linux")
        win.connect("destroy", lambda *_: setattr(self, "alive", False))
        self.win = win

        header = Gtk.HeaderBar()
        self.settings_btn = Gtk.Button(label="⚙ 设置")
        self.settings_btn.connect("clicked", lambda *_: self.settings_dialog.present())
        header.pack_start(self.settings_btn)
        self.about_btn = Gtk.Button(label="ⓘ 关于")
        self.about_btn.connect("clicked", lambda *_: self.about_dialog.present())
        header.pack_start(self.about_btn)
        open_btn = Gtk.Button(label="📂 打开文件夹")
        open_btn.connect("clicked", lambda *_: subprocess.run(
            ["xdg-open", str(Path(self.cfg["outdir"]).expanduser())], check=False))
        header.pack_end(open_btn)
        win.set_titlebar(header)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        root.set_margin_top(16)
        root.set_margin_bottom(16)
        root.set_margin_start(18)
        root.set_margin_end(18)
        win.set_child(root)

        self._build_settings_dialog()
        self._build_about_dialog()

        status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.spinner = Gtk.Spinner()
        self.status_label = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self.status_label.add_css_class("status")
        status_box.append(self.spinner)
        status_box.append(self.status_label)
        root.append(status_box)

        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        gal_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.empty_label = Gtk.Label(xalign=0,
                                     label="扫描出的照片会显示在这里：点击图片放大，可左转 / 右转 / 删除。")
        self.empty_label.add_css_class("dim")
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                column_spacing=12, row_spacing=12,
                                min_children_per_line=2, max_children_per_line=6)
        gal_box.append(self.empty_label)
        gal_box.append(self.flow)
        scroll.set_child(gal_box)
        root.append(scroll)

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.scan_btn = Gtk.Button(label="开始扫描")
        self.scan_btn.add_css_class("suggested-action")
        self.scan_btn.add_css_class("big-scan")
        self.scan_btn.connect("clicked", lambda *_: self.start_scan())
        self.undo_btn = Gtk.Button(label="撤销上一批")
        self.undo_btn.set_sensitive(False)
        self.undo_btn.connect("clicked", lambda *_: self.undo_last_batch())
        self.hint_label = Gtk.Label(xalign=1, hexpand=True, wrap=True)
        self.hint_label.add_css_class("hint")
        # 输出目录入口：右下角独立按钮，一眼可见可点，无需进设置
        self.outdir_btn = Gtk.Button(label="📁 更改目录")
        self.outdir_btn.set_tooltip_text("选择照片保存到的文件夹，编号自动连续、不覆盖")
        self.outdir_btn.connect("clicked", self._choose_dir)
        bottom.append(self.scan_btn)
        bottom.append(self.undo_btn)
        bottom.append(self.hint_label)
        bottom.append(self.outdir_btn)
        root.append(bottom)

        self.refresh_hint()
        self.set_ready()
        win.present()

    def _build_settings_dialog(self):
        # 设置独立弹窗：主窗口布局不再被设置撑高，小屏幕 / dock 遮挡问题根治
        dlg = Gtk.Dialog(title="扫描设置", transient_for=self.win, modal=True)
        dlg.set_default_size(640, 640)
        settings_scroll = Gtk.ScrolledWindow()
        settings_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        settings_scroll.set_vexpand(True)
        grid = Gtk.Grid(row_spacing=10, column_spacing=14)
        grid.set_margin_top(12)
        grid.set_margin_bottom(12)
        grid.set_margin_start(14)
        grid.set_margin_end(14)
        self.settings_grid = grid

        def row(r, text, widget, tip=None):
            lab = Gtk.Label(label=text, xalign=0)
            if tip:
                lab.set_tooltip_text(tip)
                widget.set_tooltip_text(tip)
            grid.attach(lab, 0, r, 1, 1)
            grid.attach(widget, 1, r, 1, 1)
            return widget

        title = Gtk.Label(label="扫描配置（自动保存，下次扫描生效）", xalign=0)
        title.add_css_class("settings-title")
        grid.attach(title, 0, 0, 2, 1)

        dpi = Gtk.ComboBoxText()
        for v, t in ((150, "150 dpi（快速）"), (300, "300 dpi（推荐）"),
                     (600, "600 dpi（高清）"), (1200, "1200 dpi（极清·慢）")):
            dpi.append(str(v), t)
        dpi.set_active_id(str(self.cfg["dpi"]))
        dpi.connect("changed", lambda c: self._set("dpi", int(c.get_active_id())))
        row(1, "分辨率", dpi)

        mode = Gtk.ComboBoxText()
        mode.append("Color", "彩色")
        mode.append("Grayscale", "灰度")
        mode.set_active_id(self.cfg["mode"])
        mode.connect("changed", lambda c: self._set("mode", c.get_active_id()))
        row(2, "色彩模式", mode)

        fmt = Gtk.ComboBoxText()
        fmt.append("jpeg", "JPEG（体积小，推荐）")
        fmt.append("png", "PNG（无损）")
        fmt.append("tiff", "TIFF（无损·体积大）")
        fmt.set_active_id(self.cfg["format"])
        fmt.connect("changed", lambda c: self._set("format", c.get_active_id()))
        row(3, "保存格式", fmt)

        self.quality_spin = Gtk.SpinButton.new_with_range(50, 100, 1)
        self.quality_spin.set_value(self.cfg["quality"])
        self.quality_spin.connect("value-changed", lambda s: self._set("quality", int(s.get_value())))
        row(4, "JPEG 质量", self.quality_spin)

        self.prefix_entry = Gtk.Entry(text=self.cfg["prefix"])
        self.prefix_entry.connect("changed", lambda e: self._set("prefix", clean_prefix(e.get_text())))
        row(5, "文件名前缀", self.prefix_entry, "例如 photo → photo_001.jpg、photo_002.jpg …")

        deskew = Gtk.Switch(active=self.cfg["deskew"])
        deskew.set_halign(Gtk.Align.START)
        deskew.connect("notify::active", lambda s, *_: self._set("deskew", s.get_active()))
        row(6, "自动纠偏", deskew, "用 Epson 官方引擎检测纸边并摆正、紧致裁切。")

        enh = Gtk.Switch(active=self.cfg["enhance"])
        enh.set_halign(Gtk.Align.START)
        enh.connect("notify::active", lambda s, *_: self._set("enhance", s.get_active()))
        row(7, "褪色修复", enh, "自动对比度 + 饱和度恢复，改善褪色 / 发灰的老照片；新照片建议关闭。")

        ori = Gtk.Switch(active=self.cfg.get("orient", True))
        ori.set_halign(Gtk.Align.START)
        ori.connect("notify::active", lambda s, *_: self._set("orient", s.get_active()))
        row(8, "自动转正", ori, "人脸识别：四个方向试检测，转到认出人脸的方向；"
                               "无人脸的照片保持原样，仍可手动左转 / 右转。")

        dn = Gtk.Switch(active=self.cfg.get("denoise", False))
        dn.set_halign(Gtk.Align.START)
        dn.connect("notify::active", lambda s, *_: self._set("denoise", s.get_active()))
        row(9, "颗粒降噪", dn, "OpenCV 非局部均值降噪，去老照片颗粒 / 扫描噪点；稍慢。")

        bl = Gtk.Switch(active=self.cfg.get("backlight", False))
        bl.set_halign(Gtk.Align.START)
        bl.connect("notify::active", lambda s, *_: self._set("backlight", s.get_active()))
        row(10, "背光校正", bl, "提亮暗部（CLAHE），适合逆光 / 脸部偏暗的照片。")

        us = Gtk.Switch(active=self.cfg.get("unsharp", False))
        us.set_halign(Gtk.Align.START)
        us.connect("notify::active", lambda s, *_: self._set("unsharp", s.get_active()))
        row(11, "锐化", us, "USM 锐化让细节更清晰；建议与降噪同开。")

        note = Gtk.Label(xalign=0, wrap=True,
                         label="输出目录用主界面右下角「📁 更改目录」按钮调整，所有批次编号自动连续、不覆盖旧照片。"
                               "摆放要点：照片之间 ≥2 cm 间隙、离玻璃边 ≥6 mm、合盖白底。"
                               "含人脸的照片会自动转正；无人脸时可在结果里一键左转 / 右转。")
        note.add_css_class("dim")
        grid.attach(note, 0, 12, 2, 1)
        settings_scroll.set_child(grid)
        dlg.get_content_area().append(settings_scroll)
        dlg.add_button("完成", Gtk.ResponseType.CLOSE)
        dlg.connect("response", lambda d, *_: d.hide())
        dlg.connect("close-request", lambda d: (d.hide(), True)[1])
        self.settings_dialog = dlg

    def _build_about_dialog(self):
        dlg = Gtk.AboutDialog(transient_for=self.win, modal=True)
        dlg.set_program_name("OpenScanSmart")
        dlg.set_version(__version__)
        dlg.set_comments("Epson ScanSmart 缺失的 Linux 多照片批量扫描开源替代"
                         "（非官方，与 Epson 无关联）。")
        dlg.set_website("https://github.com/virtrue/openscansmart-linux")
        dlg.set_website_label("GitHub 仓库")
        dlg.set_copyright("© 2026 virtrue")
        dlg.set_license_type(Gtk.License.MIT_X11)
        dlg.set_logo_icon_name("openscansmart-linux")
        dlg.connect("close-request", lambda d: (d.hide(), True)[1])
        self.about_dialog = dlg

    # ---------- 配置 ----------
    def _set(self, key, value):
        self.cfg[key] = value
        save_config(self.cfg)
        self.quality_spin.set_sensitive(self.cfg["format"] == "jpeg")
        self.refresh_hint()

    def _choose_dir(self, *_):
        dlg = Gtk.FileChooserNative.new("选择输出目录", self.win,
                                        Gtk.FileChooserAction.SELECT_FOLDER, "_选择", "_取消")
        cur = Path(self.cfg["outdir"]).expanduser()
        if cur.is_dir():
            dlg.set_current_folder(Gio.File.new_for_path(str(cur)))
        dlg.connect("response", self._dir_chosen)
        dlg.show()

    def _dir_chosen(self, dlg, response):
        if response == Gtk.ResponseType.ACCEPT and dlg.get_file():
            self._apply_outdir(dlg.get_file().get_path())
        dlg.destroy()

    def _apply_outdir(self, path):
        self._set("outdir", path)

    def refresh_hint(self):
        out = Path(self.cfg["outdir"]).expanduser()
        prefix = clean_prefix(self.cfg["prefix"])
        nxt = core.next_number(out, prefix)
        ext = core.FORMAT_EXTS[self.cfg["format"]]
        self.hint_label.set_text(
            f"输出 {out} · 已有 {nxt - 1} 张 · 下一张 {prefix}_{nxt:03d}.{ext}")
        self.quality_spin.set_sensitive(self.cfg["format"] == "jpeg")

    # ---------- 状态机 ----------
    def _ui(self, fn):
        if self.alive:
            GLib.idle_add(lambda: (fn(), False)[1])

    def set_ready(self):
        self.busy = False
        self.spinner.stop()
        self.scan_btn.set_sensitive(True)
        self.scan_btn.set_label("扫描下一批" if self.cards else "开始扫描")
        self.settings_grid.set_sensitive(True)
        self.outdir_btn.set_sensitive(True)
        self.undo_btn.set_sensitive(bool(self.last_batch))
        n = len(self.cards)
        if n:
            self.status_label.set_text(
                f"准备就绪：本次已保存 {n} 张。放好下一批照片，点「扫描下一批」。")
        else:
            existing = core.next_number(Path(self.cfg["outdir"]).expanduser(),
                                        clean_prefix(self.cfg["prefix"])) - 1
            extra = f"（目录里已有 {existing} 张，编号自动接着排。）" if existing else ""
            self.status_label.set_text(
                "准备就绪：照片放上玻璃（间隔 ≥2 cm、合盖），点「开始扫描」。" + extra)

    def start_scan(self):
        if self.busy:
            return
        self.busy = True
        self.scan_btn.set_sensitive(False)
        self.scan_btn.set_label("扫描中…")
        self.undo_btn.set_sensitive(False)
        self.settings_grid.set_sensitive(False)
        self.outdir_btn.set_sensitive(False)
        self.spinner.start()
        self.status_label.set_text("正在扫描整版玻璃板，请稍候（约十几秒）…")
        cfg = dict(self.cfg)
        threading.Thread(target=self._worker, args=(cfg,), daemon=True).start()

    def _worker(self, cfg):
        try:
            path = core.scan_bed(cfg["dpi"], cfg["mode"],
                                 log=lambda m: self._ui(lambda: self.status_label.set_text(m)))
            img = Image.open(path).convert("RGB")
            os.unlink(path)
            self._ui(lambda: self.status_label.set_text("正在识别照片、纠偏、裁切…"))
            photos = core.split_image(img, cfg["dpi"], deskew=cfg["deskew"],
                                      orient=cfg.get("orient", True))
            self._ui(lambda: self.status_label.set_text("正在保存…"))
            out = Path(cfg["outdir"]).expanduser()
            prefix = clean_prefix(cfg["prefix"])
            start = core.next_number(out, prefix)
            ext = core.FORMAT_EXTS[cfg["format"]]
            saved = []
            for i, ph in enumerate(photos):
                im = ph.crop
                if cfg.get("backlight"):
                    im = core.backlight(im)
                if cfg.get("enhance"):
                    im = core.enhance(im)
                if cfg.get("denoise"):
                    im = core.denoise(im)
                if cfg.get("unsharp"):
                    im = core.unsharp(im)
                dest = out / f"{prefix}_{start + i:03d}.{ext}"
                core.save_photo(im, dest, cfg["format"], cfg["quality"], cfg["dpi"],
                                grayscale=(cfg["mode"] == "Grayscale"))
                saved.append((dest, ph))
            self._ui(lambda: self._batch_done(saved))
        except core.ScanError as exc:
            msg = str(exc)  # 先绑定：except 变量在块结束即被删除，lambda 不能晚引用
            self._ui(lambda: self._scan_failed(msg))
        except Exception as exc:  # noqa: BLE001
            msg = f"意外错误：{exc}"
            self._ui(lambda: self._scan_failed(msg))

    def _batch_done(self, saved):
        for dest, ph in saved:
            self._add_card(dest, ph.angle, ph.orient)
        self.last_batch = [d for d, _ in saved]
        names = " – ".join([saved[0][0].name, saved[-1][0].name]) if len(saved) > 1 else saved[0][0].name
        self.empty_label.set_visible(False)
        self.refresh_hint()
        self.set_ready()
        self.status_label.set_text(
            f"本批保存 {len(saved)} 张（{names}）。放下一批照片，直接点「扫描下一批」。")
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "-a", "OpenScanSmart", "-i", "openscansmart-linux",
                            "扫描完成", f"已保存 {len(saved)} 张照片，可放下一批继续扫描。"],
                           check=False)

    def _scan_failed(self, msg):
        self.set_ready()
        self._alert("扫描未完成", msg)

    def _alert(self, title, detail, buttons=None, on_confirm=None):
        dlg = Gtk.AlertDialog()
        dlg.set_message(title)
        if detail:
            dlg.set_detail(detail)
        dlg.set_buttons(buttons or ["好"])
        if buttons and len(buttons) > 1:
            dlg.set_cancel_button(0)
            dlg.set_default_button(1)
        dlg.choose(self.win, None, self._alert_done, (dlg, on_confirm))

    def _alert_done(self, dlg, result, user_data):
        dlg2, on_confirm = user_data
        try:
            idx = dlg.choose_finish(result)
        except Exception:  # noqa: BLE001
            idx = 0
        # Gtk.AlertDialog 非 widget，无 destroy；choose_finish 后自动关闭
        if on_confirm and idx == 1:
            on_confirm()

    # ---------- 结果卡片 ----------
    def _add_card(self, path, angle=None, orient=0):
        path = Path(path)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("card")
        pic = Gtk.Picture()
        pic.set_paintable(Gdk.Texture.new_for_pixbuf(
            GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 360, 360, True)))
        pic.set_can_shrink(True)
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_size_request(176, 132)
        thumb = Gtk.Button(child=pic)
        thumb.add_css_class("flat")
        thumb.add_css_class("thumb")
        thumb.set_tooltip_text("点击放大查看")
        thumb.connect("clicked", lambda *_: self._preview(path))
        sub = f"{path.name}" + (f" · 纠偏 {angle:+.1f}°" if angle else "")
        if orient:
            sub += f" · 转正 {orient}°"
        label = Gtk.Label(label=sub, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        label.add_css_class("dim")
        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, homogeneous=True)
        buttons = []
        for text, cb in (("左转", lambda *_: self._rotate(path, False)),
                         ("右转", lambda *_: self._rotate(path, True)),
                         ("删除", lambda *_: self._delete(path))):
            b = Gtk.Button(label=text)
            b.connect("clicked", cb)
            btns.append(b)
            buttons.append(b)
        card.append(thumb)
        card.append(label)
        card.append(btns)
        self.flow.append(card)
        self.cards[path] = {"child": card.get_parent(), "pic": pic, "label": label,
                            "btns": buttons, "busy": False}
        self.empty_label.set_visible(False)

    def _remove_card(self, path):
        info = self.cards.pop(path, None)
        if info:
            self.flow.remove(info["child"])
        if not self.cards:
            self.empty_label.set_visible(True)

    def _preview(self, path):
        dlg = Gtk.Dialog(title=path.name, transient_for=self.win, modal=True)
        dlg.set_default_size(920, 720)
        pic = Gtk.Picture()
        pic.set_paintable(Gdk.Texture.new_for_pixbuf(GdkPixbuf.Pixbuf.new_from_file(str(path))))
        pic.set_can_shrink(True)
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_vexpand(True)
        pic.set_hexpand(True)
        dlg.get_content_area().append(pic)
        dlg.add_button("关闭", Gtk.ResponseType.CLOSE)
        dlg.connect("response", lambda d, *_: d.destroy())
        dlg.present()

    def _rotate(self, path, clockwise):
        """后台线程旋转+重存，UI 只换缩略图，不卡界面。"""
        info = self.cards.get(path)
        if not info or info["busy"]:
            return
        info["busy"] = True
        for b in info["btns"]:
            b.set_sensitive(False)
        # 缩略图立即旋转（毫秒级），全分辨率重存在后台慢慢做
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 360, 360, True)
            pb = pb.rotate_simple(GdkPixbuf.PixbufRotation.CLOCKWISE if clockwise
                                  else GdkPixbuf.PixbufRotation.COUNTERCLOCKWISE)
            info["pic"].set_paintable(Gdk.Texture.new_for_pixbuf(pb))
        except Exception:  # noqa: BLE001
            pass

        def work():
            try:
                img = Image.open(path)
                fmt = core.EXT_FORMATS.get(path.suffix.lower(), "jpeg")
                dpi = round(img.info.get("dpi", (self.cfg["dpi"], self.cfg["dpi"]))[0]) or self.cfg["dpi"]
                img = img.transpose(Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90)
                core.save_photo(img, path, fmt, self.cfg["quality"], dpi,
                                grayscale=(img.mode == "L"), fast=True)
                paintable = self._thumb_from_img(img)
                self._ui(lambda: self._rotate_done(path, paintable))
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                self._ui(lambda: self._rotate_failed(path, msg))

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _thumb_from_img(img):
        im = img.copy()
        im.thumbnail((360, 360))
        if im.mode != "RGB":
            im = im.convert("RGB")
        pb = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(im.tobytes()), GdkPixbuf.Colorspace.RGB, False, 8,
            im.width, im.height, im.width * 3)
        return Gdk.Texture.new_for_pixbuf(pb)

    def _rotate_done(self, path, paintable):
        info = self.cards.get(path)
        if info:
            info["pic"].set_paintable(paintable)
            info["busy"] = False
            for b in info["btns"]:
                b.set_sensitive(True)

    def _rotate_failed(self, path, msg):
        info = self.cards.get(path)
        if info:
            info["busy"] = False
            for b in info["btns"]:
                b.set_sensitive(True)
        self._alert("旋转失败", msg)

    def _delete(self, path):
        self._alert("删除照片", f"确定删除 {path.name} 吗？", ["取消", "删除"],
                    lambda: self._do_delete(path))

    def _do_delete(self, path):
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            self._alert("删除失败", str(exc))
            return
        self._remove_card(path)
        if path in self.last_batch:
            self.last_batch.remove(path)
        self.undo_btn.set_sensitive(bool(self.last_batch))
        self.refresh_hint()
        self.set_ready()

    def undo_last_batch(self):
        n = len(self.last_batch)
        self._alert("撤销上一批", f"删除上一批保存的 {n} 张照片？", ["取消", "删除"],
                    self._do_undo)

    def _do_undo(self):
        for path in list(self.last_batch):
            path.unlink(missing_ok=True)
            self._remove_card(path)
        self.last_batch = []
        self.undo_btn.set_sensitive(False)
        self.refresh_hint()
        self.set_ready()
        self.status_label.set_text("已撤销上一批。放好照片后继续扫描即可。")


def main():
    App().run(None)


if __name__ == "__main__":
    main()
