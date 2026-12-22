"""Manual placement for the two non-activating floating panels."""

import ctypes as ct
from ctypes import wintypes as wt
import os
import tkinter as tk


def work_area(box, window=None):
    if os.name == "nt":
        from arena_capture import _MonitorInfo, user32

        rectangle = wt.RECT(*box)
        monitor = user32.MonitorFromRect(ct.byref(rectangle), 2)
        info = _MonitorInfo(size=ct.sizeof(_MonitorInfo))
        if monitor and user32.GetMonitorInfoW(monitor, ct.byref(info)):
            work = info.work
            return work.left, work.top, work.right, work.bottom
    if window is not None:
        left, top = window.winfo_vrootx(), window.winfo_vrooty()
        return left, top, left + window.winfo_vrootwidth(), top + window.winfo_vrootheight()
    return box


def _bounded(value, low, high):
    return max(low, min(value, high))


def fit_box(box, work, minimum):
    left, top, right, bottom = box
    x1, y1, x2, y2 = work
    width = min(max(right - left, minimum[0]), x2 - x1)
    height = min(max(bottom - top, minimum[1]), y2 - y1)
    left = _bounded(left, x1, x2 - width)
    top = _bounded(top, y1, y2 - height)
    return left, top, left + width, top + height


def gesture_box(box, direction, delta, work, minimum):
    left, top, right, bottom = box
    dx, dy = delta
    if direction == "move":
        return fit_box((left + dx, top + dy, right + dx, bottom + dy), work, minimum)
    x1, y1, x2, y2 = work
    min_width = min(minimum[0], x2 - x1)
    min_height = min(minimum[1], y2 - y1)
    if "w" in direction:
        left = _bounded(left + dx, x1, right - min_width)
    if "e" in direction:
        right = _bounded(right + dx, left + min_width, x2)
    if "n" in direction:
        top = _bounded(top + dy, y1, bottom - min_height)
    if "s" in direction:
        bottom = _bounded(bottom + dy, top + min_height, y2)
    return left, top, right, bottom


def apply_box(window, box, *, hwnd, move, visible):
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    if move:
        flags = 0x0010 | 0x0200  # SWP_NOACTIVATE, SWP_NOOWNERZORDER
        if not visible:
            window.geometry(f"{width}x{height}")
            window.update_idletasks()
        if not move(hwnd, wt.HWND(-1), left, top, width, height, flags):
            raise ct.WinError(ct.get_last_error())
        if not visible:
            window.deiconify()
            if not move(hwnd, wt.HWND(-1), left, top, width, height, flags | 0x0040):
                raise ct.WinError(ct.get_last_error())
    else:
        window.geometry(f"{width}x{height}{left:+d}{top:+d}")
        if not visible:
            window.deiconify()
            window.attributes("-topmost", True)


class FloatingPlacement:
    def __init__(self, window, place, hide, *, minimum, custom_box=None, on_close=None, on_geometry=None):
        self.window = window
        self._place, self._hide = place, hide
        self._minimum = minimum
        self._on_close, self._on_geometry = on_close, on_geometry
        self.custom_box = self._valid_box(custom_box)
        self.actual_box = None
        self._gesture = None
        self._grips = []
        window.protocol("WM_DELETE_WINDOW", self.close)

    @staticmethod
    def _valid_box(box):
        if (isinstance(box, (tuple, list)) and len(box) == 4 and all(type(edge) is int for edge in box)
                and box[0] < box[2] and box[1] < box[3]):
            return tuple(box)
        return None

    def resolve(self, automatic):
        if self._gesture is not None:
            return self.actual_box
        if self.custom_box is None:
            return automatic
        return fit_box(self.custom_box, work_area(self.custom_box, self.window), self._minimum)

    def reset(self):
        self.finish()
        if self.custom_box is not None:
            self.custom_box = None
            if self._on_geometry:
                self._on_geometry(None)

    def close(self):
        self.finish()
        self._hide()
        if self._on_close:
            self._on_close()

    def add_header(self, header, *drag_widgets, surface, color, active_color, active_surface, font):
        for widget in (header, *drag_widgets):
            self._bind(widget, "move", "fleur")
        close = tk.Button(header, text="×", command=self.close, takefocus=False, borderwidth=0,
                          relief="flat", bg=surface, fg=color, activeforeground=active_color,
                          activebackground=active_surface, cursor="hand2", font=font, padx=6, pady=0)
        close.pack(side="right")
        return close

    def add_edges(self, surface):
        specs = {
            "n": ("sb_v_double_arrow", {"relwidth": 1, "height": 5}),
            "s": ("sb_v_double_arrow", {"relwidth": 1, "height": 5, "rely": 1, "anchor": "sw"}),
            "w": ("sb_h_double_arrow", {"relheight": 1, "width": 5}),
            "e": ("sb_h_double_arrow", {"relheight": 1, "width": 5, "relx": 1, "anchor": "ne"}),
            "nw": ("top_left_corner", {"width": 8, "height": 8}),
            "ne": ("top_right_corner", {"width": 8, "height": 8, "relx": 1, "anchor": "ne"}),
            "sw": ("bottom_left_corner", {"width": 8, "height": 8, "rely": 1, "anchor": "sw"}),
            "se": ("bottom_right_corner", {"width": 8, "height": 8, "relx": 1, "rely": 1, "anchor": "se"}),
        }
        for direction, (cursor, geometry) in specs.items():
            grip = tk.Frame(self.window, bg=surface, borderwidth=0, highlightthickness=0)
            self._bind(grip, direction, cursor)
            grip.place(**geometry)
            self._grips.append(grip)

    def _bind(self, widget, direction, cursor):
        try:
            widget.configure(cursor=cursor)
        except tk.TclError:
            widget.configure(cursor="arrow")
        widget.bind("<ButtonPress-1>", lambda event: self._begin(event, direction), add="+")
        widget.bind("<B1-Motion>", self._motion, add="+")
        widget.bind("<ButtonRelease-1>", self._release, add="+")

    def _begin(self, event, direction):
        if self.actual_box is not None:
            self._gesture = (direction, (event.x_root, event.y_root), self.actual_box,
                             work_area(self.actual_box, self.window), self.custom_box)
        return "break"

    def _motion(self, event):
        if self._gesture is None:
            return
        direction, (x, y), initial, work, _ = self._gesture
        if direction == "move":
            pointer = (event.x_root, event.y_root, event.x_root + 1, event.y_root + 1)
            work = work_area(pointer, self.window)
        delta = event.x_root - x, event.y_root - y
        if delta == (0, 0) and self.actual_box == initial:
            return "break"
        box = gesture_box(initial, direction, delta, work, self._minimum)
        if box != self.actual_box:
            self._place(box)
            self.custom_box = box
        return "break"

    def _release(self, event):
        self._motion(event)
        self.finish()
        return "break"

    def finish(self):
        if self._gesture is None:
            return
        previous = self._gesture[4]
        self._gesture = None
        if self.custom_box != previous and self._on_geometry:
            self._on_geometry(self.custom_box)
