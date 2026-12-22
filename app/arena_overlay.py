"""Render Arena score pills in a transparent, click-through Windows window."""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from functools import lru_cache
import math
import os
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


@lru_cache(maxsize=32)
def _font(size, chinese=False):
    if os.name != "nt":
        for filename in ("PingFang.ttc", "STHeiti Medium.ttc") if chinese else ("Helvetica.ttc", "HelveticaNeue.ttc"):
            try:
                return ImageFont.truetype("/System/Library/Fonts/" + filename, size)
            except OSError:
                continue
        return ImageFont.load_default(size=size)
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("msyh.ttc", "simhei.ttf") if chinese else ("seguisb.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(str(fonts / name), size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _rounded_mask(size, box, radius):
    samples = 3
    mask = Image.new("L", (size[0] * samples, size[1] * samples))
    ImageDraw.Draw(mask).rounded_rectangle(tuple(p * samples for p in box), radius * samples, fill=255)
    return mask.resize(size, Image.Resampling.LANCZOS)


def _shade(image, color, opacity):
    layer = Image.new("RGBA", image.size, color)
    layer.putalpha(opacity)
    image.alpha_composite(layer)


def _line_gradient(size, top, bottom):
    column = Image.new("L", (1, size[1]))
    column.putdata([round(top + (bottom - top) * y / max(1, size[1] - 1)) for y in range(size[1])])
    return column.resize(size)


def _centered_text(draw, x, cy, text, font, color):
    left, top, _, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text((x - left, cy - (top + bottom) / 2), text, font=font, fill=color)


def _pill(image, anchor, score, recommended, scale, *, badge_text=None, max_width=None):
    def px(length):
        return max(1, round(length * scale))

    use_chinese = any(ord(char) > 127 for char in score)
    score_font = _font(px(22), chinese=use_chinese)
    label_font = _font(px(12), chinese=True)
    score_width = math.ceil(score_font.getlength(score))
    label = badge_text or "推荐"
    label_width = math.ceil(label_font.getlength(label)) + px(12)
    height = px(38)
    width_limit = image.width - 2
    if max_width is not None:
        width_limit = max(px(42), min(width_limit, max_width))
        if score_width + px(22) > width_limit:
            target_size = round(px(22) * (width_limit - px(18)) / max(1, score_width))
            score_font = _font(max(px(12), target_size), chinese=use_chinese)
            score_width = math.ceil(score_font.getlength(score))
    width = max(px(80), score_width + px(28))
    with_badge = (recommended or badge_text is not None) and width + label_width + px(4) <= width_limit
    if with_badge:
        width += label_width + px(4)
    width = min(width, width_limit)
    height = min(height, image.height - 2)
    x = min(max(1, round(anchor[0] - width / 2)), image.width - width - 1)
    y = min(max(1, round(anchor[1] - px(6) - height)), image.height - height - 1)

    margin = px(8)
    left, top = max(0, x - margin), max(0, y - margin)
    right, bottom = min(image.width, x + width + margin), min(image.height, y + height + px(4))
    size = (right - left, bottom - top)
    box = (x - left, y - top, x - left + width - 1, y - top + height - 1)
    radius = height / 2
    mask = _rounded_mask(size, box, radius)
    pill = Image.new("RGBA", size)
    shadow_box = (box[0], box[1] + px(2), box[2], box[3] + px(2))
    shadow = _rounded_mask(size, shadow_box, radius).filter(ImageFilter.GaussianBlur(px(3)))
    _shade(pill, (6, 10, 13), shadow.point(lambda value: value * 0.44))

    sample = image.crop((left, top, right, bottom)).convert("RGB").filter(ImageFilter.GaussianBlur(px(5)))
    tint = Image.new("RGB", size, (19, 34, 32) if recommended else (23, 28, 37))
    body = Image.blend(sample, tint, 0.66).convert("RGBA")
    body.putalpha(mask.point(lambda value: value * 0.88))
    pill.alpha_composite(body)

    glare = ImageChops.multiply(mask, _line_gradient(size, 53, 1))
    _shade(pill, (244, 250, 249), glare)
    inset = px(1)
    inner = _rounded_mask(size, (box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset), radius - inset)
    rim = ImageChops.multiply(ImageChops.subtract(mask, inner), _line_gradient(size, 207, 67))
    _shade(pill, (214, 251, 235) if recommended else (242, 249, 255), rim)

    draw = ImageDraw.Draw(pill)
    center_y = box[1] + height / 2
    text_x = box[0] + max(px(10), (width - score_width) // 2)
    if with_badge:
        text_x = box[0] + px(13)
        badge_left = box[2] - px(9) - label_width
        badge_height = px(22)
        badge = Image.new("RGBA", size)
        ImageDraw.Draw(badge).rounded_rectangle(
            (badge_left, center_y - badge_height / 2, badge_left + label_width, center_y + badge_height / 2),
            radius=badge_height / 2, fill=(192, 249, 221, 35),
        )
        pill.alpha_composite(badge)
        _centered_text(draw, badge_left + (label_width - label_font.getlength(label)) / 2, center_y,
                       label, label_font, (227, 253, 241, 255))
    _centered_text(draw, text_x, center_y - px(1) / 2, score, score_font, (251, 252, 254, 255))
    return left, top, pill


def render_overlay(image, anchors, scores):
    """Return the (client-relative origin, RGBA image) of the visible score band."""
    if len(anchors) != len(scores):
        raise ValueError("评分数量与卡牌位置数量不同。")
    if not scores or image.width < 240 or image.height < 180:
        return None
    scale = max(0.68, min(2.3, image.height / 1080))
    complete = all(row['score'] is not None for row in scores)
    pills = []
    recommended_seen = False
    for anchor, row in zip(anchors, scores):
        if not 0 <= anchor[0] < image.width or not 0 <= anchor[1] < image.height:
            raise ValueError("卡牌位置超出了游戏画面。")
        if row['score'] is None:
            pills.append(_pill(image, anchor, "—", False, scale))
            continue
        score = float(row["score"])
        if not math.isfinite(score) or not 0 <= score <= 100:
            raise ValueError("卡牌评分应在 0 至 100 分之间。")
        recommended = complete and bool(row.get("recommended")) and not recommended_seen
        recommended_seen |= recommended
        pills.append(_pill(image, anchor, f"{score:.1f}", recommended, scale, badge_text=row.get("badge_text")))
    return _compose_pieces(pills)


def _compose_pieces(pieces):
    left = min(x for x, _, _ in pieces)
    top = min(y for _, y, _ in pieces)
    right = max(x + art.width for x, _, art in pieces)
    bottom = max(y + art.height for _, y, art in pieces)
    band = Image.new("RGBA", (right - left, bottom - top))
    for x, y, art in pieces:
        band.alpha_composite(art, (x - left, y - top))
    return (left, top), band


def render_pending(image, anchors, elapsed, *, retrying=False, label=None, exhausted=False):
    """Draw indeterminate progress above the middle offer using elapsed time."""
    if image.width < 240 or image.height < 180:
        return None
    scale = max(.68, min(2.3, image.height / 1080))

    def px(value):
        return max(1, round(value * scale))

    # Leave the center draft prompt visible even if the capture source cannot
    # exclude layered windows.
    center, card_top = anchors[0] if anchors and len(anchors) == 3 else (
        image.width / 2 - image.height * .428, image.height * .209)
    width, height = min(px(223), image.width - 2), min(px(48), image.height - 2)
    left = min(max(0, round(center - width / 2)), image.width - width)
    top = min(max(0, round(card_top - height - px(7))), image.height - height)
    size = width, height
    box = (0, 0, width - 1, height - 1)
    radius = px(16)
    mask = _rounded_mask(size, box, radius)
    sample = image.crop((left, top, left + width, top + height)).convert('RGB')
    sample = sample.filter(ImageFilter.GaussianBlur(px(6)))
    body = Image.blend(sample, Image.new('RGB', size, (21, 29, 39)), .76).convert('RGBA')
    body.putalpha(mask.point(lambda value: round(value * .93)))
    _shade(body, (228, 243, 251), ImageChops.multiply(mask, _line_gradient(size, 43, 2)))
    inset = px(1)
    rim = ImageChops.subtract(mask, _rounded_mask(size, (inset, inset, width - inset - 1, height - inset - 1), radius - inset))
    _shade(body, (221, 238, 248), ImageChops.multiply(rim, _line_gradient(size, 205, 65)))

    draw = ImageDraw.Draw(body)
    title_font, time_font = _font(px(13), chinese=True), _font(px(11), chinese=True)
    title = label or ('牌名未确认 · 重试中' if exhausted else '重新核对牌名' if retrying else '正在识别卡牌')
    waiting = '托盘可指定' if exhausted and label == '职业待确认' else f'已等待 {int(max(0, elapsed))} 秒'
    _centered_text(draw, px(13), px(17), title, title_font, (246, 251, 255, 255))
    _centered_text(draw, width - px(13) - time_font.getlength(waiting), px(17), waiting, time_font,
                   (182, 211, 222, 255))
    track_left, track_right = px(14), width - px(14)
    track_y, track_height = px(32), px(4)
    draw.rounded_rectangle((track_left, track_y, track_right, track_y + track_height),
                           radius=track_height, fill=(70, 95, 110, 255))
    segment = max(2, round((track_right - track_left) * .27))
    if not exhausted:
        phase = (1 - math.cos(max(0, elapsed) * 4.3)) * .5
        start = track_left + round((track_right - track_left - segment) * phase)
        draw.rounded_rectangle((start, track_y, start + segment, track_y + track_height),
                               radius=track_height, fill=(162, 235, 221, 255))
    return (left, top), body


class _BitmapHeader(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
        ("planes", wt.WORD), ("bit_depth", wt.WORD), ("compression", wt.DWORD),
        ("image_size", wt.DWORD), ("x_pixels_per_meter", wt.LONG), ("y_pixels_per_meter", wt.LONG),
        ("colors_used", wt.DWORD), ("colors_important", wt.DWORD),
    ]


class _Blend(ct.Structure):
    _fields_ = [("operation", wt.BYTE), ("flags", wt.BYTE), ("constant_alpha", wt.BYTE), ("alpha_format", wt.BYTE)]


class _Size(ct.Structure):
    _fields_ = [("width", wt.LONG), ("height", wt.LONG)]


def _signature(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


class Overlay:
    """A native overlay owned by the calling Windows UI thread."""

    def __init__(self):
        if os.name != "nt":
            raise RuntimeError("实时评分浮层需要 Windows。")
        self.hwnd = None
        self.user = ct.WinDLL("user32", use_last_error=True)
        self.gdi = ct.WinDLL("gdi32", use_last_error=True)
        handle = wt.HANDLE
        self._set_dpi = _signature(self.user, "SetThreadDpiAwarenessContext", handle, handle)
        create_window = _signature(self.user, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR,
                                   wt.DWORD, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.HWND, handle, handle, handle)
        self._window_pos = _signature(self.user, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, ct.c_int, ct.c_int,
                                      ct.c_int, ct.c_int, wt.UINT)
        self._show_window = _signature(self.user, "ShowWindow", wt.BOOL, wt.HWND, ct.c_int)
        self._destroy_window = _signature(self.user, "DestroyWindow", wt.BOOL, wt.HWND)
        self._update_layer = _signature(self.user, "UpdateLayeredWindow", wt.BOOL, wt.HWND, wt.HDC,
                                        ct.POINTER(wt.POINT), ct.POINTER(_Size), wt.HDC, ct.POINTER(wt.POINT),
                                        wt.DWORD, ct.POINTER(_Blend), wt.DWORD)
        self._create_dc = _signature(self.gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)
        self._delete_dc = _signature(self.gdi, "DeleteDC", wt.BOOL, wt.HDC)
        self._create_bitmap = _signature(self.gdi, "CreateDIBSection", handle, wt.HDC, ct.POINTER(_BitmapHeader),
                                         wt.UINT, ct.POINTER(ct.c_void_p), handle, wt.DWORD)
        self._select_object = _signature(self.gdi, "SelectObject", handle, wt.HDC, handle)
        self._delete_object = _signature(self.gdi, "DeleteObject", wt.BOOL, handle)

        # Layered windows marked WS_EX_TRANSPARENT pass input through their entire surface.
        # WS_EX_NOACTIVATE and WS_EX_TOOLWINDOW keep the game focused and the taskbar clear.
        styles = 0x80000 | 0x20 | 0x08000000 | 0x80
        previous_dpi = self._set_dpi(ct.c_void_p(-4))
        try:
            self.hwnd = create_window(styles, "STATIC", "竞技场评分浮层", 0x80000000,
                                      0, 0, 1, 1, None, None, None, None)
            if not self.hwnd:
                raise ct.WinError(ct.get_last_error())
        finally:
            if previous_dpi:
                self._set_dpi(previous_dpi)
        set_affinity = _signature(self.user, "SetWindowDisplayAffinity", wt.BOOL, wt.HWND, wt.DWORD)
        self.capture_excluded = bool(set_affinity(self.hwnd, 0x11))

    def show(self, origin, image, anchors, scores):
        self._present(origin, render_overlay(image, anchors, scores))

    def show_choices(self, origin, image, anchors, rows, hovered=None, *, bounds=None, detail_anchor=None):
        from arena_choice_overlay import render_choice_overlay

        self._present(origin, render_choice_overlay(image, anchors, rows, hovered, bounds=bounds,
                                                    detail_anchor=detail_anchor))

    def show_pending(self, origin, image, anchors, elapsed, *, retrying=False, label=None, exhausted=False):
        self._present(origin, render_pending(image, anchors, elapsed, retrying=retrying, label=label,
                                              exhausted=exhausted))

    def _present(self, origin, rendered):
        if not self.hwnd:
            raise RuntimeError("评分浮层已关闭。")
        if rendered is None:
            self.hide()
            return
        (left, top), band = rendered
        color_r, color_g, color_b, alpha = band.convert("RGBa").split()
        premultiplied = Image.merge("RGBA", (color_b, color_g, color_r, alpha)).tobytes()
        width, height = band.size
        destination = wt.POINT(origin[0] + left, origin[1] + top)
        source = wt.POINT(0, 0)
        dimensions = _Size(width, height)
        blend = _Blend(0, 0, 255, 1)
        header = _BitmapHeader(ct.sizeof(_BitmapHeader), width, -height, 1, 32, 0, len(premultiplied), 0, 0, 0, 0)
        pixels = ct.c_void_p()
        memory = self._create_dc(None)
        if not memory:
            raise ct.WinError(ct.get_last_error())
        bitmap = previous_bitmap = None
        previous_dpi = self._set_dpi(ct.c_void_p(-4))
        try:
            bitmap = self._create_bitmap(memory, ct.byref(header), 0, ct.byref(pixels), None, 0)
            if not bitmap or not pixels:
                raise ct.WinError(ct.get_last_error())
            previous_bitmap = self._select_object(memory, bitmap)
            if not previous_bitmap:
                raise ct.WinError(ct.get_last_error())
            ct.memmove(pixels, premultiplied, len(premultiplied))
            if not self._update_layer(self.hwnd, None, ct.byref(destination), ct.byref(dimensions),
                                      memory, ct.byref(source), 0, ct.byref(blend), 0x02):
                raise ct.WinError(ct.get_last_error())
            # Raise without moving, resizing, or activating the window.
            if not self._window_pos(self.hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040):
                raise ct.WinError(ct.get_last_error())
        finally:
            if previous_bitmap:
                self._select_object(memory, previous_bitmap)
            if bitmap:
                self._delete_object(bitmap)
            self._delete_dc(memory)
            if previous_dpi:
                self._set_dpi(previous_dpi)

    def hide(self):
        if self.hwnd:
            self._show_window(self.hwnd, 0)

    def close(self):
        if self.hwnd:
            self._destroy_window(self.hwnd)
            self.hwnd = None
