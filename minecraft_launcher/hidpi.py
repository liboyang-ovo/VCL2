"""HiDPI 适配：按 Xft.dpi 统一放大 Tk 的像素尺寸。

Tk 8.6 在 X11 下会用 Xft.dpi 渲染字号，但 Canvas 坐标和布局用的还是
96 DPI 的像素值。高分屏上就会出现“字放大了、格子没放大”——文字重叠、
卡片挤在一起。这个模块检测 Xft.dpi，把像素尺寸统一乘上缩放因子，
字号仍然交给 Xft 按 point 渲染，两边就对齐了。
"""

import re
import subprocess

import tkinter as tk

DESIGN_DPI = 96.0


def detect_scale():
    """返回 UI 缩放因子（1.0 = 96 DPI）。仅 X11/Xwayland 需要。"""
    dpi = None
    try:
        out = subprocess.run(
            ["xprop", "-root", "RESOURCE_MANAGER"],
            capture_output=True, text=True, timeout=3,
        ).stdout
        # 形如：RESOURCE_MANAGER(STRING) = "Xft.dpi:\t192\n..."
        m = re.search(r"Xft\.dpi:[^0-9]*([0-9.]+)", out)
        if m:
            dpi = float(m.group(1))
    except Exception:  # noqa: BLE001
        dpi = None
    if not dpi:
        return 1.0
    scale = dpi / DESIGN_DPI
    # 1.0 / 1.25 / 1.5 / 2.0 ...；低于 1.05 视为普通屏
    return scale if scale > 1.05 else 1.0


SCALE = detect_scale()


def s(value):
    """把设计像素换算成当前 DPI 下的像素。"""
    if SCALE == 1.0:
        return value
    return int(round(value * SCALE))


def _scale_kw(kw, keys):
    for key in keys:
        value = kw.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            kw[key] = s(value)
        elif isinstance(value, (tuple, list)):
            kw[key] = type(value)(
                s(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
                for v in value)


def _scale_coords(args):
    """Canvas 坐标既支持 (*coords) 也支持 (list_of_coords)。"""
    if len(args) == 1 and isinstance(args[0], (list, tuple)):
        return ([s(v) for v in args[0]],)
    return tuple(s(v) for v in args)


def install():
    """给 tkinter 打补丁。SCALE == 1 时保持原样。"""
    if SCALE == 1.0:
        return

    # ---------- 控件像素尺寸 ----------
    orig_canvas_init = tk.Canvas.__init__

    def canvas_init(self, master=None, cnf={}, **kw):
        _scale_kw(cnf, ("width", "height"))
        _scale_kw(kw, ("width", "height"))
        orig_canvas_init(self, master, cnf, **kw)

    tk.Canvas.__init__ = canvas_init

    orig_frame_init = tk.Frame.__init__

    def frame_init(self, master=None, cnf={}, **kw):
        _scale_kw(cnf, ("width", "height"))
        _scale_kw(kw, ("width", "height"))
        orig_frame_init(self, master, cnf, **kw)

    tk.Frame.__init__ = frame_init

    orig_label_init = tk.Label.__init__

    def label_init(self, master=None, cnf={}, **kw):
        _scale_kw(cnf, ("wraplength",))
        _scale_kw(kw, ("wraplength",))
        orig_label_init(self, master, cnf, **kw)

    tk.Label.__init__ = label_init

    # ---------- 布局 ----------
    # pack/grid/place 同时有 xxx 和 xxx_configure 两个别名，都要替换
    def wrap_layout(mixin, method, keys):
        orig = getattr(mixin, method)

        def wrapper(self, cnf={}, **kw):
            _scale_kw(cnf, keys)
            _scale_kw(kw, keys)
            return orig(self, cnf, **kw)

        setattr(mixin, method, wrapper)

    for method in ("pack", "pack_configure"):
        wrap_layout(tk.Pack, method, ("padx", "pady", "ipadx", "ipady"))
    for method in ("grid", "grid_configure"):
        wrap_layout(tk.Grid, method, ("padx", "pady", "ipadx", "ipady"))
    for method in ("place", "place_configure"):
        wrap_layout(tk.Place, method, ("x", "y", "width", "height"))

    # ---------- Canvas 绘制 ----------
    def wrap_creator(name, width_is_pixels=True):
        orig = getattr(tk.Canvas, name)

        def wrapper(self, *args, **kw):
            args = _scale_coords(args)
            if width_is_pixels:
                _scale_kw(kw, ("width", "height"))
            return orig(self, *args, **kw)

        setattr(tk.Canvas, name, wrapper)

    for name in ("create_line", "create_text", "create_rectangle",
                 "create_oval", "create_polygon", "create_arc",
                 "create_window", "create_image", "create_bitmap"):
        wrap_creator(name)

    # 渐变是逐像素画 1px 线，放大后默认线宽也要跟着变，否则会有条纹
    orig_line = tk.Canvas.create_line

    def create_line(self, *args, **kw):
        kw.setdefault("width", s(1))
        return orig_line(self, *args, **kw)

    tk.Canvas.create_line = create_line

    orig_coords = tk.Canvas.coords

    def coords(self, tagOrId, *args):
        args = _scale_coords(args)
        return orig_coords(self, tagOrId, *args)

    tk.Canvas.coords = coords
