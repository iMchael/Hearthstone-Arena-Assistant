"""Non-activating card inspector for the live deck and battle ledger."""

import os
import tkinter as tk

from PIL import Image, ImageOps, ImageTk

from arena_floating import apply_box, work_area
from arena_glass import ACCENT_BORDER, PANEL, apply_native_opacity, glass_frame
from arena_history_ui import CardHover, _portrait_content


def preview_box(sidebar, row_center, size, work):
    left, _, right, _ = sidebar
    work_left, top, work_right, bottom = work
    width, height = min(size[0], work_right - work_left), min(size[1], bottom - top)
    gap = 10
    x = left - gap - width
    if x < work_left and right + gap + width <= work_right:
        x = right + gap
    x = min(max(x, work_left), work_right - width)
    y = min(max(round(row_center - height / 2), top), bottom - height)
    return (x, y, x + width, y + height)


class SidebarCardPreview:
    def __init__(self, parent, *, card_for, load_art, load_render, native_setup):
        self.parent = parent
        self.card_for, self.load_art, self.load_render = card_for, load_art, load_render
        self.native_setup = native_setup
        self.window = self.hwnd = self._move = self._photo = None
        self._row = self._sidebar = self._row_center = self._box = None
        self._pending = None
        self.visible = False
        self.card_id = None
        self.full_render = False

    def request(self, row, sidebar, row_center):
        card_id = row and (row.get('id') or row.get('card_id'))
        if not card_id or not sidebar:
            self.hide()
            return
        moved = (sidebar, row_center) != (self._sidebar, self._row_center)
        self._sidebar, self._row_center = sidebar, row_center
        if card_id == self.card_id:
            if moved and self.visible and self._box:
                self._place(self._box[2] - self._box[0], self._box[3] - self._box[1])
            return
        self.hide()
        self._row, self.card_id = row, card_id
        self._pending = self.parent.after(160, self._show)

    def _show(self):
        self._pending = None
        card_id = self.card_id
        if not card_id:
            return
        self._draw(self.load_render(card_id))

    def _prepare_window(self):
        window = tk.Toplevel(self.parent)
        window.withdraw()
        window.overrideredirect(True)
        window.configure(bg=PANEL)
        window.title('竞技场卡牌详情')
        if os.name == 'nt':
            window.attributes('-toolwindow', True)
            window.update_idletasks()
            self.hwnd = int(window.wm_frame(), 0)
            self._move, self._native_hook, _, _, _ = self.native_setup(self.hwnd, lambda *_: False)
            apply_native_opacity(self.hwnd, .99, include=0x080000a0, exclude=0x00040000)
        self.window = window

    def _draw(self, rendered):
        if not self.window:
            self._prepare_window()
        for child in self.window.winfo_children():
            child.destroy()
        self._photo = None
        panel = glass_frame(self.window, edge=ACCENT_BORDER, padx=6, pady=6)
        panel.pack(fill='both', expand=True)
        board = work_area(self._sidebar, self.window)
        width = min(max(202, round((self._sidebar[2] - self._sidebar[0]) * .82)), 304,
                    board[2] - board[0] - 20)
        height = min(round(width * 1.48), board[3] - board[1] - 20)
        self.full_render = isinstance(rendered, Image.Image)
        if self.full_render:
            rgba = rendered.convert('RGBA')
            crop = rgba.getchannel('A').getbbox()
            content = rgba.crop(crop) if crop else rgba
            image = ImageOps.contain(content, (width - 14, height - 14), Image.Resampling.LANCZOS)
            self._show_image(panel, image)
        else:
            card = dict(self.card_for(self.card_id) or {})
            body = self._row.get('body') or {}
            for field in ('name', 'cost', 'attack', 'health'):
                if card.get(field) is None:
                    card[field] = self._row.get(field, body.get(field))
            if isinstance((art := self.load_art(self.card_id)), Image.Image):
                image = ImageOps.contain(_portrait_content(art), (145, 126), Image.Resampling.LANCZOS)
                self._show_image(panel, image)
            CardHover._describe(panel, card, card.get('name') or '卡牌名称待核对', width - 18)
        panel.update_idletasks()
        self._place(min(width, panel.winfo_reqwidth()) if self.full_render else width,
                    min(panel.winfo_reqheight(), board[3] - board[1]))

    def _show_image(self, panel, image):
        self._photo = ImageTk.PhotoImage(image, master=self.window)
        tk.Label(panel, image=self._photo, bg=PANEL, borderwidth=0, takefocus=False).pack()

    def _place(self, width, height):
        area = work_area(self._sidebar, self.window)
        box = preview_box(self._sidebar, self._row_center, (width, height), area)
        if not self.visible or self._box != box:
            apply_box(self.window, box, hwnd=self.hwnd, move=self._move, visible=self.visible)
            self._box = box
            self.visible = True

    def hide(self):
        if self._pending is not None:
            self.parent.after_cancel(self._pending)
        self._pending = self.card_id = self._row = self._box = None
        self.full_render = False
        if self.visible and self.window:
            self.window.withdraw()
        self.visible = False

    def close(self):
        self.hide()
        if self.window:
            self.window.destroy()
            self.window = self._photo = None
