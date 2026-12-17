"""Click-through battlefield badge. All values are supplied by the match reader."""

from PIL import Image, ImageDraw

from arena_overlay import Overlay, _font, _centered_text


def plague_position(box, size, sidebar=None):
    left, top, right, bottom = box
    width, height = size
    unit = bottom - top
    gap = max(5, round(unit * .011))
    x = right - gap - width
    y = bottom - round(unit * .087) - height
    if sidebar:
        a, b, c, d = sidebar
        if x < c and a < x + width and y < d and b < y + height:
            if a - width - gap > left + (right - left) * .52:
                x = a - width - gap
            elif b - height - gap > top:
                y = b - height - gap
    return max(left, x), max(top, y)


def render_plague_badge(count, scale=1.0):
    """Render at double resolution to keep curves and small text smooth."""
    w, h = round(224 * scale), round(70 * scale)
    px = lambda x: round(x * 2 * scale)
    image = Image.new('RGBA', (w * 2, h * 2))
    draw = ImageDraw.Draw(image)
    bright = '#bbf9ca' if count.endless else '#9ceee0'
    draw.rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), px(13), fill=(15, 31, 36, 242),
                           outline='#56897d', width=max(1, px(1)))
    draw.rounded_rectangle((px(10), px(10), px(59), px(60)), px(10), fill='#244c43')
    def line(x, y, s, size, color, numeric=False, center=False):
        font = _font(px(size), chinese=not numeric)
        offset = font.getlength(s) / 2 if center else 0
        _centered_text(draw, px(x) - offset, px(y), s, font, color)

    number = str(count.outstanding)
    line(34.5, 34, number, 28 if len(number) <= 2 else 20, bright, True, True)
    line(70, 21, '对手牌库 · 疫病', 14, '#f0f7f6')
    if count.endless:
        draw.rounded_rectangle((px(177), px(11), px(213), px(32)), px(6), fill='#31573e')
        line(195, 21, '永久', 11, bright, center=True)
    line(70, 48, f'累计洗入 {count.shuffles}   ·   洗回 {count.returned}', 12, '#b8d6d2')
    return image.resize((w, h), Image.Resampling.LANCZOS)


class PlagueOverlay(Overlay):
    _key = None

    def update(self, battle, box, sidebar=None):
        count = battle.plagues if (box and battle and battle.active and battle.local_player
                                    and battle.phase == 'playing') else None
        if not count or not (count.shuffles or count.endless):
            if self._key is not None:
                self.hide()
                self._key = None
            return
        key = (box, sidebar, count.outstanding, count.shuffles, count.returned, count.endless)
        if key != self._key:
            scale = max(.75, min(2.5, (box[3] - box[1]) / 1080))
            image = render_plague_badge(count, scale)
            self._present((0, 0), (plague_position(box, image.size, sidebar), image))
            self._key = key
