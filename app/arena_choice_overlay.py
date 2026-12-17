"""Read-only score and hover detail rendering for heroes and legendary groups."""

from __future__ import annotations

import math
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from arena_overlay import _compose_pieces, _font, _line_gradient, _pill, _rounded_mask, _shade


INK = (247, 252, 254, 255)
MUTED = (192, 213, 219, 255)
MINT = (178, 239, 218, 255)
AMBER = (251, 221, 176, 255)
NO_LINE_START = frozenset("、，。！？：；）》】」』…,.:;!?)]}")
NO_LINE_END = frozenset("（《【「『([{")
TEXT_TOKENS = re.compile(r"[a-zA-Z0-9_.%+-]+|[\u0300-\u036f]|\s+|.")


def _wrap(text, font, width):
    """Wrap text by pixel width, keeping Latin words and Chinese punctuation legible."""
    result = []
    for paragraph in str(text).splitlines():
        line = ""
        for token in TEXT_TOKENS.findall(paragraph.strip()):
            candidate = line + token
            if font.getlength(candidate) <= width:
                line = candidate
                continue
            if line:
                if token and token[0] in NO_LINE_START and len(line) > 1:
                    result.append(line[:-1].rstrip())
                    line = line[-1] + token
                    continue
                if line[-1] in NO_LINE_END and len(line) > 1:
                    result.append(line[:-1].rstrip())
                    line = line[-1] + token.lstrip()
                    continue
                result.append(line.rstrip())
            line = token.lstrip()
            if font.getlength(line) > width:
                remainder = ""
                for char in line:
                    if remainder and font.getlength(remainder + char) > width:
                        result.append(remainder)
                        remainder = ""
                    remainder += char
                line = remainder
        if line.strip():
            result.append(line.rstrip())
    return result


def _strings(values):
    if isinstance(values, str):
        return [values] if values else []
    return [str(value) for value in (values or ()) if value]


def _sections(row):
    kind = row.get("kind", "hero")
    result = []
    if summary := row.get("summary"):
        result.append((None, [str(summary)], MUTED))
    if kind == "package":
        if details := _strings(row.get("details")):
            result.append(("同组选牌", details, MINT))
        return result
    for label, field, color in (("优势", "strengths", MINT), ("短板", "weaknesses", AMBER)):
        if lines := _strings(row.get(field)):
            result.append((label, [" · ".join(lines)], color))
    top_cards = []
    for item in (row.get("top_cards") or ())[:3]:
        if isinstance(item, dict):
            if item.get("name"):
                score = item.get("score")
                top_cards.append(f"{item['name']}  {score}" if score is not None else str(item["name"]))
        elif item:
            top_cards.append(str(item))
    if top_cards:
        result.append((str(row.get("top_label") or "Top 3"),
                       [f"{index}. {entry}" for index, entry in enumerate(top_cards, 1)], MINT))
    if details := _strings(row.get("details")):
        result.append((None, details, MUTED))
    return result


def _display_score(row):
    value = row.get("score")
    if isinstance(value, bool) or value is None:
        return "—"
    if isinstance(value, (int, float)):
        return f"{value:.1f}" if math.isfinite(value) and 0 <= value <= 100 else "—"
    return str(value).strip() or "—"


def _detail_layout(row, width, scale):
    def px(value):
        return max(1, round(scale * value))

    title = _font(px(22), chinese=True)
    body = _font(px(15), chinese=True)
    small = _font(px(12), chinese=True)
    padding = px(16)
    inner_width = width - 2 * padding
    line_y = padding
    lines = []

    def write(text, font, fill, spacing=3):
        nonlocal line_y
        ascent, descent = font.getmetrics()
        for line in _wrap(text, font, inner_width):
            lines.append((padding, line_y + ascent, line, font, fill))
            line_y += ascent + descent + px(spacing)

    write(row.get("name") or ("传说套牌" if row.get("kind") == "package" else "职业"), title, INK, 2)
    if metric := row.get("metric"):
        score = _display_score(row)
        write(f"{metric} · {score}" if score != "—" else str(metric), small, MINT, 2)
    for label, values, color in _sections(row):
        line_y += px(7)
        if label:
            write(label, small, color, 1)
        for value in values:
            write(value, body, INK if label else color, 2)
    return lines, line_y + padding


def _boundary(image, bounds):
    if bounds is None:
        return 0, 0, image.width, image.height
    left, top, right, bottom = map(int, bounds)
    return max(0, left), max(0, top), min(image.width, right), min(image.height, bottom)


def _tooltip_position(bounds, detail_anchor, pills, height, width, scale):
    left, top, right, bottom = bounds
    gap = max(3, round(10 * scale))
    center, wanted = detail_anchor
    x = min(max(left + gap, round(center - width / 2)), right - width - gap)
    before = min(y for _, y, _ in pills) - gap
    after = max(y + art.height for _, y, art in pills) + gap
    available_above = before - (top + gap)
    available_below = bottom - gap - after
    if height > available_below and available_above > available_below:
        return x, max(top + gap, before - height), available_above
    return x, max(after, top + gap, min(round(wanted) + gap, bottom - gap - height)), available_below


def _tooltip(image, row, anchor, detail_anchor, pills, bounds, scale):
    usable = _boundary(image, bounds)
    width = min(round(408 * scale), usable[2] - usable[0] - round(28 * scale))
    if width < 132 or usable[3] - usable[1] < 100:
        return None
    if detail_anchor is None:
        portrait_height = .44 if row.get("kind") == "hero" else .36
        detail_anchor = anchor[0], anchor[1] + image.height * portrait_height
    lines, height = _detail_layout(row, width, scale)
    x, y, available_height = _tooltip_position(usable, detail_anchor, pills, height, width, scale)
    if available_height < height:
        tighter = max(scale * .65, .52)
        if tighter < scale:
            lines, height = _detail_layout(row, width, tighter)
            x, y, available_height = _tooltip_position(usable, detail_anchor, pills, height, width, scale)
    height = min(height, available_height, usable[3] - y)
    if height < 42:
        return None

    size = width, height
    radius = max(7, round(17 * scale))
    mask = _rounded_mask(size, (0, 0, width - 1, height - 1), radius)
    sample = image.crop((x, y, x + width, y + height)).convert("RGB")
    sample = sample.filter(ImageFilter.GaussianBlur(max(1, round(11 * scale))))
    tint = (21, 35, 37) if row.get("recommended") else (24, 32, 43)
    panel = Image.blend(sample, Image.new("RGB", size, tint), .84).convert("RGBA")
    panel.putalpha(mask.point(lambda value: round(value * .94)))
    _shade(panel, INK[:3], ImageChops.multiply(mask, _line_gradient(size, 31, 1)))
    inset = max(1, round(scale))
    inner = _rounded_mask(size, (inset, inset, width - inset - 1, height - inset - 1), radius - inset)
    rim = ImageChops.multiply(ImageChops.subtract(mask, inner), _line_gradient(size, 186, 58))
    _shade(panel, MINT[:3] if row.get("recommended") else MUTED[:3], rim)

    draw = ImageDraw.Draw(panel)
    for px, py, value, font, color in lines:
        if py + font.getmetrics()[1] + inset * 4 > height:
            draw.text((width - inset * 9, height - inset * 6), "…", font=font, fill=MUTED, anchor="rs")
            break
        draw.text((px, py), value, font=font, fill=color, anchor="ls")
    return x, y, panel


def _hero_metrics(image, center, y, stats, max_width, scale):
    if not stats or y is None:
        return None
    px = lambda value: max(1, round(value * scale))
    width = min(px(330), max_width, image.width - 2)
    height, radius = px(49), px(11)
    if width < px(190):
        return None
    left = min(max(1, round(center - width / 2)), image.width - width - 1)
    top = min(max(1, round(y)), image.height - height - 1)
    if top < y - px(15):
        return None
    size = (width, height)
    mask = _rounded_mask(size, (0, 0, width - 1, height - 1), radius)
    sample = image.crop((left, top, left + width, top + height)).convert('RGB').filter(ImageFilter.GaussianBlur(px(5)))
    art = Image.blend(sample, Image.new('RGB', size, (21, 37, 41)), .83).convert('RGBA')
    art.putalpha(mask.point(lambda value: round(value * .94)))
    line = _rounded_mask(size, (px(1), px(1), width - px(1) - 1, height - px(1) - 1), radius - px(1))
    _shade(art, MINT[:3], ImageChops.multiply(ImageChops.subtract(mask, line), _line_gradient(size, 141, 50)))
    draw = ImageDraw.Draw(art)
    heading, number = _font(px(10), chinese=True), _font(px(15), chinese=True)
    for i, (label, value) in enumerate(stats):
        x = round((i + .5) * width / len(stats))
        draw.text((x, px(14)), label, fill=MUTED, font=heading, anchor='mm')
        draw.text((x, px(32)), value, fill=INK if value != '—' else MUTED, font=number, anchor='mm')
        if i:
            rule = round(i * width / len(stats))
            draw.line((rule, px(8), rule, height - px(8)), fill=(104, 141, 143, 126))
    return left, top, art


def render_choice_overlay(image, anchors, rows, hovered=None, *, bounds=None, detail_anchor=None):
    """Return score pills and the optional detail panel in one alpha-composited surface."""
    if len(anchors) != len(rows):
        raise ValueError("评分数量与选项位置数量不同。")
    if not rows or image.width < 240 or image.height < 180:
        return None
    scale = max(.68, min(2.3, image.height / 1080))
    # On the hero screen the prompt sits between the portrait tops and the upper edge.
    heading_gap = round(image.height * .077) if all(row.get("kind") == "hero" for row in rows) else 0
    pills, metrics = [], []
    recommended_seen = False
    for anchor, row in zip(anchors, rows):
        if not 0 <= anchor[0] < image.width or not 0 <= anchor[1] < image.height:
            raise ValueError("选项位置超出了游戏画面。")
        score = _display_score(row)
        recommended = score != "—" and bool(row.get("recommended")) and not recommended_seen
        recommended_seen |= recommended
        spacing = min((abs(anchor[0] - other[0]) for other in anchors if other[0] != anchor[0]),
                      default=image.width)
        width_limit = spacing - round(8 * scale)
        badge = str(row.get("badge_text") or "").strip()[:12] or None
        if row.get('hero_layout'):
            rating = row.get('rating')
            score = f'{rating} 级' if rating in {'S', 'A', 'B', 'C'} else '评级 —'
            if band := _hero_metrics(image, anchor[0], row.get('metrics_y'), row.get('stats_band'), width_limit, scale):
                metrics.append(band)
        elif package_metrics := row.get('package_metrics'):
            score = '  '.join(f'{label} {value}' for label, value in package_metrics)
        pills.append(_pill(image, (anchor[0], anchor[1] - heading_gap), score, recommended, scale,
                           badge_text=badge, max_width=width_limit))
    pieces = pills + metrics
    if isinstance(hovered, int) and 0 <= hovered < len(rows):
        if panel := _tooltip(image, rows[hovered], anchors[hovered], detail_anchor, pills, bounds, scale):
            pieces.append(panel)
    return _compose_pieces(pieces)
