"""Read the visible opening-card rail and draw unobstructive mulligan labels."""

from itertools import product
from statistics import median

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from arena_overlay import Overlay, _centered_text, _compose_pieces, _font, _line_gradient, _rounded_mask, _shade
from arena_vision import MASK_HEIGHT, _gem_candidates


def _opening_group(bands, width, step):
    height = MASK_HEIGHT
    best = None
    for group in product(*bands):
        if min(gem.quality for gem in group) < .27:
            continue
        xs, ys = [gem.x for gem in group], [gem.y for gem in group]
        spans = [b - a for a, b in zip(xs, xs[1:])]
        nominal = median(spans)
        spread_y = max(ys) - min(ys)
        spread_x = max(spans) - min(spans)
        gap = abs(nominal - step * height)
        center_error = abs((xs[0] + xs[-1]) / 2 + .105 * height - width / 2)
        if not .22 * height <= nominal <= .425 * height or spread_x > .035 * height or spread_y > .035 * height:
            continue
        if gap > .043 * height or center_error > .075 * height:
            continue
        score = sum(gem.quality for gem in group) - (spread_x + spread_y + gap + center_error) / 28
        if best is None or score > best[0]:
            best = score, group
    return best


def locate_mulligan_anchors(image, count):
    """Return left-to-right client-local card tops after a visual gem check.

    The caller supplies the count from the local player's active log prompt.
    A missing or inconsistent game frame yields no synthetic placement.
    """
    if type(count) is not int or count not in (3, 4) or image.height < 320 or not 1.14 <= image.width / image.height <= 3.75:
        return None
    scale = MASK_HEIGHT / image.height
    frame = image.convert('RGB').resize((round(image.width * scale), MASK_HEIGHT), Image.Resampling.BILINEAR)
    guesses = (.380, .352, .325, .295) if count == 3 else (.318, .350, .375, .286, .253, .231)
    best = None
    for step in guesses:
        bands = [_gem_candidates(frame, frame.width / 2 + ((index - (count - 1) / 2) * step - .105) * MASK_HEIGHT,
                                 .076, 5, lane=(.267, .443), ideal_y=.354) for index in range(count)]
        if not all(bands):
            continue
        candidate = _opening_group(bands, frame.width, step)
        if candidate and (best is None or candidate[0] > best[0]):
            best = candidate
        if best and best[0] >= 1.5 * count:
            break
    if best is None or best[0] < .74 * count:
        return None
    # Align cards sharing a row even when the spell border is flatter than the minion frame.
    y = round(median(gem.y for gem in best[1]) / scale - image.height * .057)
    anchors = tuple((round(gem.x / scale + image.height * .106), y) for gem in best[1])
    return anchors if all(0 < x < image.width for x, _ in anchors) else None


def _opening_rows(plan):
    if not isinstance(plan, dict) or plan.get('status') != 'mulligan':
        return ()
    rows = plan.get('choice_rows') or ()
    if len(rows) not in (3, 4) or any(not isinstance(row, dict) or type(row.get('choice_index')) is not int for row in rows):
        return ()
    by_index = {row['choice_index']: row for row in rows}
    return tuple(by_index[i] for i in range(len(rows))) if by_index.keys() == set(range(len(rows))) else ()


def _numeric(value, ceiling):
    return type(value) in (int, float) and 0 <= value <= ceiling


def mulligan_labels(row):
    """Keep measured observations separate from model advice in every badge."""
    action = row.get('recommended')
    marker = '留' if action is True else '换' if action is False else '待核对'
    rate = row.get('keep_rate')
    count, samples = row.get('keep_count'), row.get('keep_samples')
    measured = '实测保留率 暂无'
    if _numeric(rate, 1) and type(samples) is int and samples > 0:
        measured = f'实测保留率 {rate:.1%}'
        if type(count) is int and 0 <= count <= samples and abs(count / samples - rate) <= .001:
            measured += f' · {count:,}/{samples:,}'
        else:
            measured += f' · 样本 {samples:,}'
    score = row.get('keep_score')
    model = f'模型建议 {score:.0f} 分' if type(action) is bool and _numeric(score, 100) else '模型建议 待核对'
    return marker, measured, model


def _badge(image, anchor, row, width, height, scale):
    px = lambda value: max(1, round(value * scale))
    x = max(0, min(round(anchor[0] - width / 2), image.width - width))
    y = round(anchor[1] - height - px(6))
    if y < 0:
        return None
    size = width, height
    mask = _rounded_mask(size, (0, 0, width - 1, height - 1), px(12))
    decision = row.get('recommended')
    accent, tint = ((178, 244, 217), (20, 46, 41)) if decision is True else (
        ((255, 217, 167), (44, 37, 31)) if decision is False else ((203, 224, 236), (26, 36, 46)))
    backdrop = image.crop((x, y, x + width, y + height)).convert('RGB').filter(ImageFilter.GaussianBlur(px(5)))
    card = Image.blend(backdrop, Image.new('RGB', size, tint), .86).convert('RGBA')
    card.putalpha(mask.point(lambda value: round(value * .94)))
    _shade(card, (242, 250, 251), ImageChops.multiply(mask, _line_gradient(size, 44, 1)))
    inset = px(1)
    inner = _rounded_mask(size, (inset, inset, width - inset - 1, height - inset - 1), px(11))
    _shade(card, accent, ImageChops.multiply(ImageChops.subtract(mask, inner), _line_gradient(size, 196, 86)))
    draw = ImageDraw.Draw(card)
    marker, measured, model = mulligan_labels(row)
    source = row.get('keep_source')
    source_font = _font(px(10), chinese=True)
    marker_font = _font(px(19), chinese=True)
    show_source = (measured != '实测保留率 暂无' and isinstance(source, str) and bool(source.strip())
                   and source_font.getlength(source) + marker_font.getlength(marker) + px(32) < width)
    for text, midpoint, nominal, color in ((marker, 15, 19, accent), (measured, 35, 12, (244, 249, 251)),
                                           (model, 54, 12, (190, 212, 223))):
        font = _font(px(nominal), chinese=True)
        available = width - px(14)
        if font.getlength(text) > available:
            font = _font(max(px(8), round(px(nominal) * available / font.getlength(text))), chinese=True)
        left = px(12) if show_source and text == marker else (width - font.getlength(text)) / 2
        _centered_text(draw, left, px(midpoint), text, font, (*color, 255))
    if show_source:
        _centered_text(draw, width - px(12) - source_font.getlength(source), px(15), source, source_font, (190, 212, 223, 255))
    return x, y, card


def render_mulligan_overlay(image, anchors, plan):
    """Render one clipped, transparent native-window image across the confirmed row."""
    rows = _opening_rows(plan)
    if not rows or not anchors or len(anchors) != len(rows):
        return None
    if any(not 0 <= x < image.width or not 0 <= y < image.height for x, y in anchors):
        return None
    spacing = min(b[0] - a[0] for a, b in zip(anchors, anchors[1:]))
    scale = max(.54, min(2.3, image.height / 1080))
    width = min(round(236 * scale), spacing - round(12 * scale))
    height = round(66 * scale)
    if width < round(127 * scale):
        return None
    pieces = [_badge(image, anchor, row, width, height, scale) for anchor, row in zip(anchors, rows)]
    return _compose_pieces(pieces) if all(pieces) else None


class MulliganOverlay(Overlay):
    """Use the existing layered, non-activating overlay for a separate local prompt."""

    def show(self, origin, image, plan, anchors=None):
        rows = _opening_rows(plan)
        if rows and anchors is None:
            anchors = locate_mulligan_anchors(image, len(rows))
        rendered = render_mulligan_overlay(image, anchors, plan)
        self._present(origin, rendered)
        return rendered is not None
