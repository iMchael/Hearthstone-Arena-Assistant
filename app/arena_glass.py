"""Shared palette and small glass details for the desktop windows."""

import ctypes as ct
import sys
from ctypes import wintypes as wt
import tkinter as tk
from tkinter import font as tkfont, ttk


BASE = "#171f27"
PANEL = "#222d37"
RAISED = "#2c3944"
OUTLINE = "#485b66"
HAIRLINE = "#3b4c58"
TEXT = "#f0f6f8"
MUTED = "#b9cbd1"
ACCENT = "#b5efd9"
ACCENT_SURFACE = "#304743"
ACCENT_BORDER = "#5e877d"
ALERT = "#ffda9e"
ALERT_SURFACE = "#4a4135"
FONT = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"
MAIN_OPACITY = 1.0
SIDEBAR_OPACITY = 1.0


def apply_native_opacity(hwnd, opacity, *, include=0, exclude=0):
    if sys.platform != "win32":
        return
    # Screen OCR omits layered windows, including surfaces drawn at full alpha.
    user = ct.WinDLL("user32", use_last_error=True)
    get_style = getattr(user, "GetWindowLongPtrW", user.GetWindowLongW)
    get_style.argtypes = (wt.HWND, ct.c_int)
    get_style.restype = ct.c_ssize_t
    set_style = getattr(user, "SetWindowLongPtrW", user.SetWindowLongW)
    set_style.argtypes = (wt.HWND, ct.c_int, ct.c_ssize_t)
    set_style.restype = ct.c_ssize_t
    style = get_style(hwnd, -20)  # GWL_EXSTYLE
    ct.set_last_error(0)
    previous = set_style(hwnd, -20, (style | 0x00080000 | include) & ~exclude)  # WS_EX_LAYERED
    if not previous and ct.get_last_error():
        raise ct.WinError(ct.get_last_error())
    alpha = user.SetLayeredWindowAttributes
    alpha.argtypes = (wt.HWND, wt.DWORD, ct.c_ubyte, wt.DWORD)
    alpha.restype = wt.BOOL
    if not alpha(hwnd, 0, round(opacity * 255), 2):  # LWA_ALPHA
        raise ct.WinError(ct.get_last_error())


def glass_frame(parent, *, bg=PANEL, edge=OUTLINE, **options):
    return tk.Frame(parent, bg=bg, highlightbackground=edge, highlightcolor=edge,
                    highlightthickness=1, **options)


def style_scrollbar(root):
    style = ttk.Style(root)
    name = "ArenaGlass.Vertical.TScrollbar"
    style.configure(name, background=RAISED, troughcolor=PANEL, bordercolor=PANEL,
                    arrowcolor=MUTED, lightcolor=RAISED, darkcolor=RAISED, gripcount=0, arrowsize=10)
    style.map(name, background=[("active", OUTLINE), ("pressed", ACCENT_BORDER)])
    return name


class GlassChip(tk.Canvas):
    def __init__(self, parent, text="", *, font, surface):
        super().__init__(parent, bg=surface, bd=0, highlightthickness=0, takefocus=False)
        self.chip_font = font if isinstance(font, tkfont.Font) else tkfont.Font(self, font=font)
        self.show(text)

    def show(self, text, *, color=MUTED, fill=RAISED, edge=OUTLINE):
        width = self.chip_font.measure(text) + 19
        height = self.chip_font.metrics("linespace") + 7
        radius = height / 2 - 1
        self.configure(width=width, height=height)
        self.delete("all")
        self.create_polygon(1, radius, 1, 1, radius, 1, width - radius, 1,
                            width - 1, 1, width - 1, radius, width - 1, height - radius,
                            width - 1, height - 1, width - radius, height - 1, radius, height - 1,
                            1, height - 1, 1, height - radius,
                            smooth=True, splinesteps=12, fill=fill, outline=edge)
        self.create_text(width / 2, height / 2, text=text, font=self.chip_font, fill=color)
