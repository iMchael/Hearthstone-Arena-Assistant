"""Read the visible Arena offer in a Hearthstone client screenshot."""

from base64 import b64encode
from collections import defaultdict
import ctypes
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import tempfile
import time
import unicodedata

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from arena_ocr import merge_title_glyphs
from arena_pool_update import offer_allowed


HEROES = {
    "死亡骑士": "DEATHKNIGHT", "恶魔猎手": "DEMONHUNTER", "德鲁伊": "DRUID",
    "猎人": "HUNTER", "法师": "MAGE", "圣骑士": "PALADIN", "牧师": "PRIEST",
    "潜行者": "ROGUE", "萨满祭司": "SHAMAN", "术士": "WARLOCK", "战士": "WARRIOR",
}
HEROES.update({value.casefold(): value for value in HEROES.values()})
MASK_HEIGHT = 620
GEM_Y = .236
GEM_X = (-.526, -.260, .006)
OFFER_CASE = frozenset({"rotation_candidate", "tier_listed"})
QUICK_BANNERS = frozenset({"0-flat-fill-105-36", "0-flat-fill-120-32", "0-flat-fill-140-21",
                          "1-flat-fill-105-36", "2-flat-fill-120-32", "3-flat-fill-105-36",
                          "3-flat-dark-70", "3-raw-fill-105-36", "5-flat-dark-89",
                          "5-raw-fill-105-67", "5-raw-fill-120-32"})
QUICK_BODIES = frozenset({"0-raw", "0-dark", "1-raw", "1-dark", "2-contrast", "2-dark"})
FIXED_EFFECT_COST = re.compile(r"法力值消耗(?:为|等于)?([0-9]{1,2})的(随从|法术|武器|卡牌)")
QUICK_HUD = frozenset({"hero0-raw", "hero1-white", "hero2-raw", "hero2-white", "count0-white",
                     "count1-contrast", "count2-white", "prompt-raw", "prompt-white",
                     "prompt-compact-raw", "prompt-compact-white", "count-low-white", "count-low-contrast",
                     "hero-shift-raw", "hero-full-raw", "hero-full-tight", "count-high-white", "count-high-contrast",
                     "prompt-tight-raw", "prompt-tight-white"})


@lru_cache(maxsize=16384)
def _normalized(value):
    if os.name == "nt" and value and any("\u3400" <= char <= "\u9fff" for char in value):
        converted = ctypes.create_unicode_buffer(len(value) + 1)
        length = ctypes.windll.kernel32.LCMapStringEx("zh-CN", 0x02000000, value, -1, converted, len(converted), None, None, 0)
        if length:
            value = converted.value
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


@dataclass(frozen=True)
class Gem:
    x: float
    y: float
    quality: float


def _azure(red, green, blue):
    return blue > 100 and blue - red > 47 and blue - green > 12 and green > red + 10


def _components(points):
    while points:
        cluster = [points.pop()]
        for x, y in cluster:
            for point in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if point in points:
                    points.remove(point)
                    cluster.append(point)
        yield cluster


def _gem_candidates(image, x_center, search_width=.053, limit=4, *, lane=(.184, .286), ideal_y=GEM_Y):
    height = image.height
    left = max(0, round(x_center - search_width * height))
    right = min(image.width, round(x_center + search_width * height))
    top, bottom = (round(height * edge) for edge in lane)
    top, bottom = max(0, top), min(height, bottom)
    if left >= right or top >= bottom:
        return []
    crop = image.crop((left, top, right, bottom))
    blue = {(index % crop.width, index // crop.width)
            for index, color in enumerate(crop.getdata()) if _azure(*color)}
    components = []
    for cluster in _components(blue):
        if len(cluster) < 35:
            continue
        xs, ys = zip(*cluster)
        extent_x = max(xs) - min(xs) + 1
        extent_y = max(ys) - min(ys) + 1
        if not (11 <= extent_x <= 47 and 9 <= extent_y <= 43):
            continue
        cx = left + (min(xs) + max(xs)) / 2
        cy = top + (min(ys) + max(ys)) / 2
        white = image.crop((round(cx - 7), round(cy - 8), round(cx + 8), round(cy + 9)))
        whites = sum(min(pixel) > 152 and max(pixel) - min(pixel) < 85 for pixel in white.getdata())
        if whites < 13:
            continue
        quality = min(1, whites / 38) * 1.5 + min(1, len(cluster) / 95)
        quality -= abs(cx - x_center) / 24 + abs(cy - ideal_y * height) / 22
        components.append(Gem(cx, cy, quality))
    return sorted(components, key=lambda gem: -gem.quality)[:limit]


def _refine_offer_costs(visual, gems):
    """Correct weak blue components only when the full digit row agrees."""
    pixels = visual.load()
    refined = []
    for gem in gems:
        left, right = max(0, round(gem.x) - 25), min(visual.width, round(gem.x) + 26)
        top, bottom = max(0, round(gem.y) - 24), min(visual.height, round(gem.y) + 25)
        white = set()
        for y in range(top, bottom):
            for x in range(left, right):
                color = pixels[x, y]
                if min(color) > 170 and max(color) - min(color) < 65:
                    white.add((x, y))
        digits = []
        for cluster in _components(white):
            if len(cluster) < 82:
                continue
            xs, ys = zip(*cluster)
            if not (8 <= max(xs) - min(xs) <= 39 and 14 <= max(ys) - min(ys) <= 39):
                continue
            x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            if sum(_azure(*pixels[ix, iy]) for ix in range(max(0, round(x) - 15), min(visual.width, round(x) + 16))
                   for iy in range(max(0, round(y) - 18), min(visual.height, round(y) + 19))) >= 72:
                digits.append((len(cluster), x, y))
        if not digits:
            return gems
        _, x, y = max(digits)
        refined.append(Gem(x, y, gem.quality))
    gaps = [b.x - a.x for a, b in zip(refined, refined[1:])]
    if min(gaps) < .20 * MASK_HEIGHT or abs(gaps[0] - gaps[1]) > 11:
        return gems
    return refined if max(gem.y for gem in refined) - min(gem.y for gem in refined) <= 6 else gems


def _locate(image):
    if image.height < 385 or not 1.25 <= image.width / image.height <= 3.75:
        return None
    scale = MASK_HEIGHT / image.height
    visual = image.convert("RGB").resize((round(image.width * scale), MASK_HEIGHT), Image.Resampling.BILINEAR)
    standard = [_gem_candidates(visual, visual.width * .5 + MASK_HEIGHT * offset) for offset in GEM_X]
    best = _choose_gems(standard, .214, .318)
    if best is None:
        wider = [_gem_candidates(visual, visual.width * .5 + MASK_HEIGHT * offset, .110, 8)
                 for offset in (-.576, -.276, .028)]
        best = _choose_gems(wider, .211, .374)
    if best is None or sum(gem.quality for gem in best) < 1.2:
        # A crop can remove the scene title and shift the mana gems just above
        # the usual lane. Scan them intact instead of using clipped lower edges.
        for offsets in ((-.664, -.364, -.064), (-.552, -.264, .024), (-.875, -.535, -.195)):
            compact = [_gem_candidates(visual, visual.width * .5 + MASK_HEIGHT * offset, .107, 7,
                                       lane=(.123, .231), ideal_y=.184) for offset in offsets]
            candidate = _choose_gems(compact, .211, .374)
            if candidate is not None and (best is None or sum(gem.quality for gem in candidate) > sum(gem.quality for gem in best)):
                best = candidate
            if best is not None and sum(gem.quality for gem in best) >= 3.4:
                break
    if best is None:
        shifted = [_gem_candidates(visual, visual.width * .5 + MASK_HEIGHT * offset, .110, 8,
                                   lane=(.242, .331), ideal_y=.274) for offset in (-.576, -.276, .028)]
        candidate = _choose_gems(shifted, .214, .357)
        if candidate is not None and sum(gem.quality for gem in candidate) >= 2.0:
            best = candidate
    if best is None:
        return _locate_tight_crop(image)
    return [Gem(gem.x / scale, gem.y / scale, gem.quality) for gem in best]


def _locate_tight_crop(image):
    if not 1.35 <= image.width / image.height <= 2.25:
        return None
    # A crop of the three-card tray magnifies both the crystals and their
    # horizontal spacing. Require a second check on the white mana digits.
    height = 420
    scale = height / image.height
    visual = image.convert("RGB").resize((round(image.width * scale), height), Image.Resampling.BILINEAR)
    bands = [_gem_candidates(visual, visual.width * center, .185, 10, lane=(.24, .45), ideal_y=.33)
             for center in (.14, .43, .72)]
    found = _choose_gems(bands, .263, .408)
    if found is None or sum(gem.quality for gem in found) < 2.0:
        return None
    refined = _refine_offer_costs(visual, found)
    if refined is found:
        return None
    return [Gem(gem.x / scale, gem.y / scale, gem.quality) for gem in refined]


def _choose_gems(bands, minimum, maximum):
    best = None
    for first in bands[0]:
        for second in bands[1]:
            for third in bands[2]:
                gems = (first, second, third)
                ys = [gem.y for gem in gems]
                spans = (second.x - first.x, third.x - second.x)
                if max(ys) - min(ys) > MASK_HEIGHT * .023:
                    continue
                if any(not minimum * MASK_HEIGHT <= span <= maximum * MASK_HEIGHT for span in spans):
                    continue
                if abs(spans[0] - spans[1]) > MASK_HEIGHT * .036:
                    continue
                score = sum(gem.quality for gem in gems) - (max(ys) - min(ys)) / 11 - abs(spans[0] - spans[1]) / 13
                if best is None or score > best[0]:
                    best = score, gems
    return best[1] if best else None


def _units(gems, height):
    width_unit = (gems[-1].x - gems[0].x) / .540
    row = median(gem.y for gem in gems) / height
    if row >= .235 and width_unit > 1.44 * height:
        return width_unit, width_unit
    if row < .205:
        return width_unit, min(1.28 * height, max(1.085 * height, width_unit))
    if .955 * height <= width_unit <= 1.045 * height:
        return height, height
    return width_unit, min(1.13 * height, max(.91 * height, width_unit))


def _anchors(gems, height):
    width_unit, height_unit = _units(gems, height)
    return [(round(gem.x + width_unit * shift), round(gem.y - height_unit * .037))
            for gem, shift in zip(gems, (.103, .093, .093))]


def _refined_offer_gems(image, gems):
    scale = MASK_HEIGHT / image.height
    vertical_span = max(gem.y for gem in gems) - min(gem.y for gem in gems)
    if min(gem.quality for gem in gems) >= .35 and vertical_span * scale <= 8:
        return gems
    visual = image.convert("RGB").resize((round(image.width * scale), MASK_HEIGHT), Image.Resampling.BILINEAR)
    approximate = [Gem(gem.x * scale, gem.y * scale, gem.quality) for gem in gems]
    refined = _refine_offer_costs(visual, approximate)
    if refined is approximate:
        return gems
    return [Gem(gem.x / scale, gem.y / scale, gem.quality) for gem in refined]


def _offer_anchors(image, gems, *, refined=None):
    corrected = _refined_offer_gems(image, gems) if refined is None else refined
    width, height = _units(corrected, image.height)
    if corrected is gems and height <= 1.44 * image.height:
        return _anchors(gems, image.height)
    return [(round(gem.x + .095 * width), round(gem.y - .037 * height)) for gem in corrected]


def locate_offer(image):
    """Locate three possible card anchors without OCR or a scoring decision."""
    gems = _locate(image)
    return _offer_anchors(image, gems) if gems is not None else None


def _crop(image, left, top, right, bottom):
    return image.crop((round(left), round(top), round(right), round(bottom))).convert("RGB")


def _flat_banner(image):
    # The card-title ribbon curves slightly upward at the middle.
    width, height = image.size
    out = Image.new("RGB", image.size)
    for x in range(0, width, 5):
        shift = round(height * .16 * (2 * (x + 2.5) / width - 1) ** 2)
        end = min(x + 5, width)
        out.paste(image.crop((x, shift, end, height)), (x, 0))
    return out


def _glyph_variant(image):
    grayscale = ImageOps.grayscale(image)
    # Light glyph fill separated from the golden canvas in the card ribbon.
    r, g, b = image.split()
    values = [min(255, max(0, round((grey - 132) * 2.8 - (high - low) * 3.7)))
              for grey, high, low in zip(grayscale.getdata(), r.getdata(), b.getdata())]
    mask = Image.new("L", image.size)
    mask.putdata(values)
    return ImageOps.invert(mask.filter(ImageFilter.MaxFilter(3))).convert("RGB")


def _binary_fill(image, light, tint):
    red, green, blue = image.split()
    lightness = ImageChops.darker(ImageChops.darker(red, green), blue).point(lambda point: 255 if point > light else 0)
    chroma = ImageChops.difference(red, blue).point(lambda point: 255 if point < tint else 0)
    return ImageOps.invert(ImageChops.multiply(lightness, chroma))


def _banner_variants(image, gem, quick=False, units=None):
    width, height = units or (image.height, image.height)
    sizes = ((.122, .159, .018, .173), (.126, .155, .023, .168), (.127, .154, .024, .174),
             (.116, .160, .018, .178), (.135, .155, .026, .170), (.124, .152, .030, .175))
    images = {}
    for case, (yt, yb, xl, xr) in enumerate(sizes):
        if quick and not any(key.startswith(f"{case}-") for key in QUICK_BANNERS):
            continue
        original = _crop(image, gem.x + width * xl, gem.y + height * yt,
                         gem.x + width * xr, gem.y + height * yb)
        flattened = _flat_banner(original)
        for label, grey in (("raw", ImageOps.grayscale(original)), ("flat", ImageOps.grayscale(flattened))):
            key = f"{case}-{label}-invert"
            if not quick or key in QUICK_BANNERS:
                images[key] = ImageOps.invert(ImageOps.autocontrast(grey))
            for black in (70, 89):
                key = f"{case}-{label}-dark-{black}"
                if not quick or key in QUICK_BANNERS:
                    images[key] = grey.point(lambda value: 0 if value < black else 255)
            key = f"{case}-{label}-contrast"
            if label == "flat" and (not quick or key in QUICK_BANNERS):
                images[key] = ImageEnhance.Contrast(grey).enhance(2.7)
        for label, colored in (("flat", flattened), ("raw", original)):
            for light, tint in ((140, 21), (120, 32), (105, 36), (140, 36), (105, 67)):
                key = f"{case}-{label}-fill-{light}-{tint}"
                if not quick or key in QUICK_BANNERS:
                    images[key] = _binary_fill(colored, light, tint)
    if height > 1.44 * image.height:
        slanted = _crop(image, gem.x + .037 * width, gem.y + .113 * height,
                        gem.x + .157 * width, gem.y + .164 * height)
        for angle in (-4, -7):
            straight = slanted.rotate(angle, Image.Resampling.BICUBIC, fillcolor=(39, 34, 29))
            images[f"slanted-{angle}-glyph"] = _glyph_variant(straight)
    return images


def _body_variants(image, gem, quick=False, units=None):
    width, height = units or (image.height, image.height)
    images = {}
    for band, (top, bottom) in enumerate(((.176, .274), (.186, .273), (.182, .262), (.164, .283))):
        if quick and not any(key.startswith(f"{band}-") for key in QUICK_BODIES):
            continue
        original = _crop(image, gem.x + width * .008, gem.y + height * top,
                         gem.x + width * .175, gem.y + height * bottom)
        grey = ImageOps.grayscale(original)
        images[f"{band}-raw"] = original
        images[f"{band}-contrast"] = ImageOps.autocontrast(grey)
        images[f"{band}-dark"] = grey.point(lambda value: 0 if value < 110 else 255)
    images = {key: image for key, image in images.items() if not quick or key in QUICK_BODIES}
    if gem.y < .205 * image.height:
        # Golden and signature frames can put the final glyphs farther to the
        # right. Keep an alternate text read without affecting ordinary ROIs.
        for index, (top, bottom) in enumerate(((.181, .259), (.195, .272))):
            wider = _crop(image, gem.x + .013 * width, gem.y + top * height,
                          gem.x + .201 * width, gem.y + bottom * height)
            images[f"wide-{index}-contrast"] = ImageOps.autocontrast(ImageOps.grayscale(wider))
            if not quick:
                images[f"wide-{index}-raw"] = wider
                images[f"wide-{index}-dark"] = ImageOps.grayscale(wider).point(lambda value: 0 if value < 110 else 255)
    if not quick:
        # A detected mana gem may sit toward the left edge of its frame.
        # Extend the crop to retain the right end of each rules-text line.
        full = _crop(image, gem.x + .018 * width, gem.y + .192 * height,
                     gem.x + .224 * width, gem.y + .269 * height)
        images["full-width-contrast"] = ImageOps.autocontrast(ImageOps.grayscale(full))
    return images


def _frame_variants(image, gems, units):
    """Batch special frames in the first OCR pass, keeping normal atlases intact."""
    width, height = units
    images = {}
    for column, gem in enumerate(gems):
        # Signature cards with text use a wider straight nameplate. With art
        # prioritised the name moves down, just above the attack/health row.
        for band, top, bottom in (("wide", .128, .173), ("lower", .234, .285)):
            banner = _crop(image, gem.x + .009 * width, gem.y + top * height,
                           gem.x + .201 * width, gem.y + bottom * height)
            fill = _binary_fill(banner, 115, 55)
            ink = fill.histogram()[0] / (fill.width * fill.height)
            if .015 <= ink < .55:
                grey = ImageOps.invert(ImageOps.autocontrast(ImageOps.grayscale(banner)))
                images[f"{column}-{band}-light"] = fill
                images[f"{column}-{band}-invert"] = grey
                if band == "lower":
                    images[f"{column}-{band}-sharp"] = grey.filter(ImageFilter.UnsharpMask())
        # Capture the end of long rules lines and the opposite polarity of
        # light lettering on a dark frame without a second OCR invocation.
        body = _crop(image, gem.x + .018 * width, gem.y + .192 * height,
                     gem.x + .224 * width, gem.y + .269 * height)
        images[f"{column}-body-contrast"] = ImageOps.autocontrast(ImageOps.grayscale(body))
        images[f"{column}-body-light"] = _binary_fill(body, 130, 58)
    return images


def _deck_rows(image, left, *, redraft=False, compact=False, viewer=False):
    """Find displayed rows from the vertical rail of blue mana gems."""
    height = image.height
    rail_top = round((.255 if redraft else .105 if viewer else 0 if compact else .070) * height)
    rail = _crop(image, left + height * .005, rail_top, left + height * .040, height * (.970 if redraft else .928))
    scale = rail.width
    levels = [0] * rail.height
    for index, pixel in enumerate(rail.getdata()):
        if _azure(*pixel):
            levels[index // scale] += 1
    hits = [y for y, level in enumerate(levels) if level >= max(2, round(scale * .13))]
    if not hits:
        return []
    blocks = []
    start = end = hits[0]
    for position in hits[1:]:
        if position - end > max(2, round(.007 * height)):
            blocks.append((start, end))
            start = position
        end = position
    blocks.append((start, end))
    ends = [rail_top + end for start, end in blocks
            if .006 * height <= end - start + 1 <= .041 * height
            and max(levels[start:end + 1]) >= max(3, round(scale * .24))]
    if not ends or ends[0] > (.478 if redraft else .175 if viewer else .138) * height:
        return []
    gaps = [second - first for first, second in zip(ends, ends[1:])
            if .013 * height <= second - first <= (.058 if compact else .047) * height]
    pitch = median(gaps) if gaps else .039 * height
    rows = [ends[0]]
    for endpoint in ends[1:]:
        gap = endpoint - rows[-1]
        if .70 * pitch <= gap <= 1.37 * pitch:
            rows.append(endpoint)
        elif 1.70 * pitch <= gap <= 2.32 * pitch:
            # A gem can be unreadable. Recover only a missing slot independently
            # supported by both adjacent gem locations and the row spacing.
            rows.extend((rows[-1] + gap / 2, endpoint))
        elif gap > 1.37 * pitch:
            break
        if len(rows) >= 40:
            break
    if len(rows) > 1:
        pitch = median(second - first for first, second in zip(rows, rows[1:]))
    return [(end - .51 * pitch, pitch) for end in rows[:40]]


def _redraft_deck_rows(image, approximate_left):
    height = image.height
    # The redraft preview pushes the existing list down and slightly to the right.
    offsets = (0, .016, .024, .032, .040, .052, -.016, -.032)
    candidates = []
    for offset in offsets:
        left = approximate_left + offset * height
        if not 0 < left < image.width - .22 * height:
            continue
        rows = _deck_rows(image, left, redraft=True)
        if len(rows) >= 3:
            candidates.append((len(rows), -abs(offset - .024), left, rows))
    if not candidates:
        return approximate_left, []
    _, _, left, rows = max(candidates)
    return left, rows


def _deck_groups(image, left, positions, *, width_unit=None, viewer=False):
    width = width_unit or image.height
    tiles = {}
    for row, (center, pitch) in enumerate(positions):
        top, bottom = center - pitch * .42, center + pitch * .42
        thumbnail = _crop(image, left + width * .039, top, left + width * .225, bottom)
        tighter = _crop(image, left + width * .038, center - pitch * .34,
                        left + width * .229, center + pitch * .36)
        tiles[f"deck{row}-0"] = thumbnail
        tiles[f"deck{row}-1"] = _glyph_variant(thumbnail)
        tiles[f"deck{row}-2"] = _binary_fill(thumbnail, 90, 30)
        tiles[f"deck{row}-3"] = _binary_fill(tighter, 180, 38)
        tiles[f"deck{row}-4"] = _binary_fill(thumbnail, 180, 38)
        tiles[f"deck{row}-5"] = ImageOps.invert(ImageOps.grayscale(tighter))
        if viewer:
            trimmed = _crop(image, left + width * .042, center - pitch * .29,
                            left + width * .202, center + pitch * .39)
            tiles[f"deck{row}-6"] = trimmed
            tiles[f"deck{row}-7"] = _binary_fill(trimmed, 125, 34)
            name_crop = _crop(image, left + width * .040, center - pitch * .27,
                               left + width * .173, center + pitch * .38)
            wide_name = _crop(image, left + width * .043, center - pitch * .29,
                               left + width * .215, center + pitch * .48)
            tiles[f"deck{row}-8"] = name_crop
            tiles[f"deck{row}-9"] = _binary_fill(name_crop, 158, 45)
            tiles[f"deck{row}-10"] = _binary_fill(wide_name, 125, 34)
            tiles[f"deck{row}-11"] = _binary_fill(wide_name, 158, 45)
        else:
            quantity = _crop(image, left + width * .211, top, left + width * .245, bottom)
            tiles[f"quantity{row}-0"] = quantity
            tiles[f"quantity{row}-1"] = _binary_fill(quantity, 140, 32)
            early_name = _crop(image, left + width * .025, center - pitch * .23,
                                left + width * .205, center + pitch * .42)
            wide_name = _crop(image, left + width * .027, center - pitch * .33,
                               left + width * .221, center + pitch * .48)
            tiles[f"deck{row}-6"] = _glyph_variant(early_name)
            tiles[f"deck{row}-7"] = _binary_fill(early_name, 158, 45)
            tiles[f"deck{row}-8"] = _binary_fill(wide_name, 115, 36)
            tiles[f"deck{row}-9"] = ImageOps.autocontrast(ImageOps.grayscale(early_name))
    items = list(tiles.items())
    return {f"deck-{offset}": dict(items[offset:offset + 28]) for offset in range(0, len(items), 28)}


def _deck_view_hud(image, left):
    height = image.height
    title_center = image.width * .5 - height * .26
    title = _crop(image, title_center - height * .125, height * .017,
                  title_center + height * .125, height * .061)
    hero = _crop(image, left + height * .005, height * .066, left + height * .105, height * .107)
    labels = {
        "viewer-title-raw": title, "viewer-title-contrast": ImageOps.autocontrast(ImageOps.grayscale(title)),
        "hero-viewer-raw": hero, "hero-viewer-white": _binary_fill(hero, 115, 35),
    }
    for index, (top, bottom) in enumerate(((.942, .964), (.9425, .9635), (.946, .961))):
        count = _crop(image, left + height * .0433, height * top, left + height * .1128, height * bottom)
        labels[f"count-viewer-{index}-white"] = _binary_fill(count, 125, 38)
        labels[f"count-viewer-{index}-contrast"] = ImageOps.autocontrast(ImageOps.grayscale(count))
    return labels


def _digit_mask(image):
    return tuple(int(value > 128) for value in
                 image.crop(image.getbbox()).resize((18, 24), Image.Resampling.BILINEAR).getdata())


@lru_cache(maxsize=1)
def _digit_models():
    directory = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
    names = ("arialbd.ttf", "verdanab.ttf", "georgiab.ttf", "tahomabd.ttf", "impact.ttf",
             "timesbd.ttf", "comicbd.ttf", "calibrib.ttf")
    if sys.platform == "darwin":
        directory = Path("/System/Library/Fonts")
        names = ("Helvetica.ttc", "HelveticaNeue.ttc", "Supplemental/Arial Bold.ttf",
                 "Supplemental/Verdana Bold.ttf", "Supplemental/Georgia Bold.ttf",
                 "Supplemental/Impact.ttf", "Supplemental/Times New Roman Bold.ttf")
    fonts = []
    for name in names:
        try:
            fonts.append(ImageFont.truetype(str(directory / name), 64))
        except OSError:
            continue
    models = {}
    for value in range(10):
        patterns = []
        for font in fonts:
            tile = Image.new("L", (100, 100))
            ImageDraw.Draw(tile).text((10, 0), str(value), font=font, fill=255)
            signal = _digit_mask(tile)
            patterns.append((signal, sum(signal)))
        if patterns:
            models[value] = tuple(patterns)
    return models


def _digit_ratings(mask, minimum=0):
    signal = _digit_mask(mask)
    area = sum(signal)
    return sorted((max(2 * sum(one & two for one, two in zip(signal, sample)) / (area + samples)
                        for sample, samples in patterns), digit)
                  for digit, patterns in _digit_models().items() if digit >= minimum)


def _deck_mana(image, left, center, pitch):
    height = image.height
    gem = _crop(image, left - height * .003, center - pitch * .27,
                left + height * .024, center + pitch * .51)
    width, _ = gem.size
    colors = tuple(gem.getdata())
    if sum(_azure(*color) for color in colors) < pitch * pitch * .025:
        return None
    votes = []
    for threshold in (155, 185, 210):
        white = {(index % width, index // width) for index, color in enumerate(colors)
                 if min(color) > threshold and max(color) - min(color) < 90}
        parts = sorted(_components(white), key=len, reverse=True)
        if not parts or len(parts[0]) < pitch * pitch * .022:
            continue
        if len(parts) > 1 and len(parts[1]) >= .45 * len(parts[0]):
            # A clipped glyph or a two-digit cost cannot authorize a filter.
            continue
        mask = Image.new("L", gem.size)
        for point in parts[0]:
            mask.putpixel(point, 255)
        x1, y1, x2, y2 = mask.getbbox()
        if not (0 < x1 < x2 < width and .18 * pitch <= y2 - y1 <= .48 * pitch
                and .08 * pitch <= x2 - x1 <= .42 * pitch):
            continue
        ratings = _digit_ratings(mask)
        if len(ratings) >= 2 and ratings[-1][0] >= .80 and ratings[-1][0] - ratings[-2][0] >= .022:
            votes.append(ratings[-1][1])
    return votes[0] if len(votes) >= 2 and len(set(votes)) == 1 else None


def _viewer_quantity(image, left, center, pitch):
    height = image.height
    badge = _crop(image, left + height * .218, center - pitch * .185,
                  left + height * .238, center + pitch * .370)
    width, rows = badge.size
    active = {(index % width, index // width) for index, (red, green, blue) in enumerate(badge.getdata())
              if red >= 140 and green >= 100 and red >= green and green > 1.65 * blue}
    if not active:
        return 1
    mask = Image.new("L", badge.size)
    for point in active:
        mask.putpixel(point, 255)
    x1, y1, x2, y2 = mask.getbbox()
    span_x, span_y = x2 - x1, y2 - y1
    # Copy counts are centered single yellow glyphs. Ignore the legendary
    # star, bright card art and clipped rows before comparing numeral shapes.
    if not (0 < x1 < x2 < width and 0 < y1 < y2 < rows and
            .18 * pitch <= span_y <= .40 * pitch and .48 <= span_x / span_y <= .88 and
            abs((x1 + x2) * .5 - width * .5) <= width * .16 and len(active) >= .24 * span_x * span_y):
        return 1
    ratings = _digit_ratings(mask, minimum=2)
    if len(ratings) >= 2:
        score, value = ratings[-1]
        separation = score - ratings[-2][0]
        if score >= .74 and separation >= .014 or pitch < 55 and score >= .77 and separation >= .004:
            return value
    return 1


def _viewer_names(lines):
    names = list(lines)
    for line in lines:
        normalized = (line.replace("日寸", "时").replace("言木", "言术")
                      .replace("翔茏", "翔龙").replace("安琵祭", "安瑟祭").replace("影升者", "影升腾者"))
        if normalized != line:
            names.append(normalized)
    return names


def _viewer_code_prefix(reading):
    # Bright outlined Latin initials can be fused with the Chinese glyph next
    # to them. Check the printed serial and the next two title characters too.
    normalized = _normalized(reading)
    normalized = re.sub(r"^黑([a-z])一(?=\d)", r"x\1", normalized)
    return match[0] if (match := re.match(r"[a-z]{2}\d{3}[\u3400-\u9fff]{2}", normalized)) else None


def _deck_layout(image):
    # Preserve the same physical-height layout used for the three-card crop
    # when the offer animations temporarily remove the visible mana gems.
    return [Gem(image.width * .5 + image.height * x, image.height * GEM_Y, 0) for x in GEM_X]


def _red_pane(image, left):
    height = image.height
    border = _crop(image, left + .003 * height, .086 * height, left + .012 * height, .915 * height)
    samples = border.resize((5, 100), Image.Resampling.BILINEAR).getdata()
    return sum(red > green * 1.55 and red > blue * 1.50 and red > 24 for red, green, blue in samples) >= 55


def _hud_labels(image, gems, quick=False):
    height = image.height
    first, second, third = gems
    labels = {}
    for ix, (top, bottom) in enumerate(((.859, .932), (.865, .908), (.868, .907), (.859, .9))):
        original = _crop(image, first.x + height * .087, height * top,
                         first.x + height * .18, height * bottom)
        labels[f"hero{ix}-raw"] = original
        labels[f"hero{ix}-contrast"] = ImageOps.invert(ImageOps.autocontrast(ImageOps.grayscale(original)))
        labels[f"hero{ix}-white"] = _binary_fill(original, 125, 32)
    labels["hero-shift-raw"] = _crop(image, first.x + height * .070, height * .891,
                                     first.x + height * .222, height * .932)
    labels["hero-full-raw"] = _crop(image, first.x + height * .094, height * .833,
                                    first.x + height * .236, height * .870)
    labels["hero-full-tight"] = _crop(image, first.x + height * .092, height * .829,
                                      first.x + height * .232, height * .864)
    left = third.x + height * .370
    for ix, (top, bottom) in enumerate(((.933, .976), (.940, .968), (.943, .966))):
        original = _crop(image, left + height * .026, height * top,
                         left + height * .114, height * bottom)
        labels[f"count{ix}-white"] = _glyph_variant(original)
        labels[f"count{ix}-contrast"] = ImageOps.invert(ImageOps.autocontrast(ImageOps.grayscale(original)))
    low_count = _crop(image, left + height * .043, height * .951,
                      left + height * .177, height * .997)
    labels["count-low-white"] = _binary_fill(low_count, 120, 39)
    labels["count-low-contrast"] = _glyph_variant(low_count)
    high_count = _crop(image, left + height * .040, height * .909,
                       left + height * .140, height * .936)
    labels["count-high-white"] = _binary_fill(high_count, 125, 36)
    labels["count-high-contrast"] = _glyph_variant(high_count)
    prompt = _crop(image, second.x - height * .10, height * .107, second.x + height * .295, height * .165)
    labels["prompt-raw"] = prompt
    labels["prompt-inverted"] = ImageOps.invert(ImageOps.autocontrast(ImageOps.grayscale(prompt)))
    labels["prompt-white"] = _binary_fill(prompt, 115, 32)
    if median(gem.y for gem in gems) < height * .205:
        width_unit, height_unit = _units(gems, height)
        prompt = _crop(image, first.x + width_unit * .18, second.y - height_unit * .140,
                       third.x + width_unit * .16, second.y - height_unit * .075)
        labels["prompt-compact-raw"] = prompt
        labels["prompt-compact-white"] = _binary_fill(prompt, 115, 32)
    width_unit, height_unit = _units(gems, height)
    if height_unit > 1.44 * height:
        prompt = _crop(image, second.x - .20 * width_unit, second.y - .132 * height_unit,
                       second.x + .34 * width_unit, second.y - .076 * height_unit)
        labels["prompt-tight-raw"] = prompt
        labels["prompt-tight-white"] = _binary_fill(prompt, 115, 32)
    return {key: label for key, label in labels.items() if not quick or key in QUICK_HUD}


def _redraft_labels(image, gems, units):
    width, height = units
    first, second, third = gems
    center = median(gem.y for gem in gems)
    crops = {
        "left-prompt": (second.x - .155 * width, center - .115 * height,
                        second.x + .005 * width, center - .069 * height),
        "step": (second.x + .195 * width, center - .116 * height,
                 second.x + .330 * width, center - .067 * height),
        "step-tight": (second.x + .217 * width, center - .111 * height,
                       second.x + .289 * width, center - .075 * height),
        "right-title": (third.x + .433 * width, center - .169 * height,
                        third.x + .597 * width, center - .146 * height),
        "right-title-low": (third.x + .433 * width, center - .154 * height,
                            third.x + .597 * width, center - .129 * height),
        "draft-prompt-wide": (second.x - .218 * width, center - .132 * height,
                              second.x + .360 * width, center - .064 * height),
        "hero": (first.x + .075 * width, center + .623 * height,
                 first.x + .200 * width, center + .668 * height),
        "hero-high": (first.x + .075 * width, center + .609 * height,
                      first.x + .200 * width, center + .656 * height),
        "hero-wide": (first.x + .080 * width, center + .610 * height,
                      first.x + .265 * width, center + .675 * height),
    }
    if center < image.height * .205:
        crops.update({
            "step-intact": (second.x + .207 * width, center - .100 * height,
                            second.x + .286 * width, center - .064 * height),
            "step-intact-narrow": (second.x + .226 * width, center - .095 * height,
                                   second.x + .280 * width, center - .065 * height),
            "draft-prompt": (second.x - .230 * width, center - .102 * height,
                             second.x + .330 * width, center - .061 * height),
        })
    labels = {}
    for label, box in crops.items():
        original = _crop(image, *box)
        labels[f"{label}-raw"] = original
        labels[f"{label}-white"] = _binary_fill(original, 113, 42)
        labels[f"{label}-inverted"] = ImageOps.invert(ImageOps.autocontrast(ImageOps.grayscale(original)))
    return labels


def _make_atlas(tiles):
    tile_height, row_pitch, column_pitch = 75, 112, 620
    columns = 2 if len(tiles) > 32 else 1
    rows = (len(tiles) + columns - 1) // columns
    board = Image.new("RGB", (column_pitch * columns, rows * row_pitch), "white")
    for row, (_, crop) in enumerate(tiles.items()):
        scale = min(570 / crop.width, tile_height / crop.height, 3.5)
        width = max(1, round(crop.width * scale))
        height = max(1, round(crop.height * scale))
        x = (row // rows) * column_pitch + 24
        y = (row % rows) * row_pitch + 14
        board.paste(crop.resize((width, height), Image.Resampling.LANCZOS), (x, y))
    return board, (list(tiles), rows, row_pitch, column_pitch)


def _atlas_words(lines, layout):
    slots, rows, row_pitch, column_pitch = layout
    recognized = defaultdict(list)
    for line in lines:
        parts = defaultdict(list)
        for word in line.get("words", ()):
            slot = int(word["x"] // column_pitch) * rows + int(word["y"] // row_pitch)
            if 0 <= slot < len(slots):
                parts[slot].append((word["x"], word["text"]))
        for slot, words in parts.items():
            recognized[slots[slot]].append("".join(text for _, text in sorted(words)))
    return dict(recognized)


def _read_groups(groups, timeout=8, deadline=None):
    if sys.platform == "darwin":
        from arena_apple_capture import read_groups
        return read_groups(groups, timeout=timeout, deadline=deadline)
    if os.name != "nt" or not groups:
        return {}
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = Path(__file__).with_name("vision_winrt.ps1").read_text(encoding="utf-8")
    command = "& {\n" + script + "\n} -ImagePath $env:ARENA_VISION_SOURCE"
    encoded = b64encode(command.encode("utf-16-le")).decode("ascii")
    layouts = {}
    with tempfile.TemporaryDirectory(prefix="arena-vision-") as folder:
        for name, tiles in groups.items():
            if deadline is not None and time.monotonic() >= deadline:
                return {}
            board, layouts[name] = _make_atlas(tiles)
            board.save(Path(folder) / f"{name}.png", compress_level=1)
        environment = dict(os.environ, ARENA_VISION_SOURCE=folder)
        remaining = timeout if deadline is None else min(timeout, deadline - time.monotonic())
        if remaining <= 0:
            return {}
        try:
            result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                    capture_output=True, env=environment, timeout=remaining,
                                    creationflags=subprocess.CREATE_NO_WINDOW, check=True)
            data = json.loads(result.stdout.decode("utf-8-sig"))
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}
    return {name: _atlas_words(data[name], layout) for name, layout in layouts.items() if name in data}


def _read_tiles(tiles):
    return _read_groups({"original": tiles}).get("original", {})


def _strings(lines, *, card_title=False):
    words = [_normalized(line) for line in lines]
    raw = set(words) | {left + right for left, right in zip(words, words[1:])}
    simplified = {word.replace("彳正", "征").replace("巾凡", "帆").replace("讠舌", "话").replace("犭昔", "猎").replace("武鸟", "鹉")
                  for word in raw}
    if card_title:
        simplified |= {merge_title_glyphs(word) for word in raw | simplified}
    return raw | simplified


def _identical(card):
    text = card.get("text_en")
    if text and "&" in text:
        # Hearthstone's data uses & as a forced line break in card text.
        text = " ".join(text.replace("&", " ").split())
    return (card.get("name"), card.get("name_en"), card.get("type"), card.get("cost"),
            card.get("attack"), card.get("health"), text)


def _body_score(reference, observed):
    blocks = SequenceMatcher(None, reference, observed, autojunk=False).get_matching_blocks()
    coverage = sum(block.size for block in blocks) / len(observed)
    run = min(1, max(block.size for block in blocks) / 8)
    length_weight = min(1, len(observed) / max(7, min(20, len(reference))) * 1.2)
    return (.65 * coverage + .35 * run) * length_weight


def _bigrams(value):
    return frozenset(zip(value, value[1:]))


def _observed_profession(readings):
    caption_reads = [_strings(lines) for key, lines in readings.items() if key.startswith("hero")]
    heroes = {HEROES[text] for reading in caption_reads for text in reading if text in HEROES}
    if not heroes:
        # A tooltip can obscure the last glyph of the profession caption.
        heroes = {profession for label, profession in HEROES.items() if not label.isascii() and len(label) >= 4
                  and sum(label[:-1] in reading for reading in caption_reads) >= 2}
    return next(iter(heroes)) if len(heroes) == 1 else None


def _hud_state(readings):
    hero = _observed_profession(readings)
    counts = {int(match[1]) for key, lines in readings.items() if key.startswith("count") for value in lines
              if (match := re.fullmatch(r"\s*([0-3]?\d|40)\s*[/／]\s*30\s*", value))}
    draft_prompt = "为你的套牌选择一张牌"
    prompts = {word.replace("片卑", "牌") for key, lines in readings.items()
               if key.startswith("prompt") for word in _strings(lines)}
    has_prompt = any("套牌" in read and SequenceMatcher(None, draft_prompt, read, autojunk=False).ratio() >= .68
                     for read in prompts)
    return hero, (next(iter(counts)) if len(counts) == 1 else None), has_prompt


def _redraft_state(readings, known_hero=None, *, hud=None):
    hero = _observed_profession(readings) or known_hero
    # In slightly shifted layouts the general heading crop can contain the
    # entire redraft instruction when the narrower dedicated boxes miss it.
    full_prompts = {
        f"draft-prompt-hud-{key}": [corrected for line in lines if "套牌" in (corrected := line.replace("片卑", "牌"))
                                    and "新卡牌" in corrected]
        for key, lines in (hud or {}).items() if key.startswith("prompt")
    }
    readings = {**readings, **full_prompts}
    steps, intact_steps = set(), set()
    for key, lines in readings.items():
        if not key.startswith(("step", "draft-prompt")):
            continue
        for line in lines:
            normalized = unicodedata.normalize("NFKC", line)
            if match := re.search(r"(?<!\d)([1-5])\s*/\s*5(?!\d)", normalized):
                steps.add(int(match[1]))
                trusted_box = key == "step-raw" or key.startswith("step-intact") or (key.startswith("draft-prompt") and "新卡" in normalized)
                if trusted_box and re.search(r"\(\s*[1-5]\s*/\s*5\s*\)", normalized):
                    intact_steps.add(int(match[1]))
    prompts = {word.replace("片卑", "牌") for key, lines in readings.items() if key.startswith(("left-prompt", "draft-prompt"))
               for word in _strings(lines)}
    right_labels = {word for key, lines in readings.items() if key.startswith("right-title") for word in _strings(lines)}
    left_prompt = (any(full_prompts.values())
                   or any(any(fragment in word for fragment in ("为你的", "你的套", "尔的套")) for word in prompts))
    right_title = any("新卡牌" in word for word in right_labels)
    if steps and (left_prompt or right_title) or hero and left_prompt and right_title:
        selected = intact_steps if len(intact_steps) == 1 else steps
        return hero, ({"redraft": True, "redraft_index": next(iter(selected)), "redraft_total": 5}
                      if len(selected) == 1 else {"redraft": True})
    return hero, {}


def _strip_quantity(text):
    return re.sub(r"[xX×]\s*(?:[2-9]|[1-2]\d|30)\s*$", "", text.strip())


def _quantity(title_lines, badge_readings):
    values = {int(match[1]) for lines in (*title_lines, *badge_readings) for text in lines
              if (match := re.search(r"[xX×]\s*([2-9]|[1-2]\d|30)\s*$", text.strip()))}
    if len(values) == 1:
        return next(iter(values))
    if values:
        return 1
    # The in-client quantity can be an unadorned numeral. Read the narrow
    # badge crop in both visual passes before treating it as a duplicate.
    for reading in badge_readings:
        if len(reading) != 1 or not re.fullmatch(r"\s*[2-9]\s*", reading[0]):
            return 1
    plain = {int(reading[0]) for reading in badge_readings}
    return next(iter(plain)) if len(plain) == 1 else 1


class Recognizer:
    def __init__(self, cards):
        index = defaultdict(list)
        for card in cards:
            # An old deck can still contain a card removed from new offers.
            if card.get("pool_status") == "excluded":
                continue
            for value in {card.get("name"), card.get("name_en"), *card.get("aliases", ())} - {None, ""}:
                index[_normalized(value)].append(card)
        self.index = dict(index)
        self.names_by_glyph = defaultdict(list)
        for name in self.index:
            for glyph in set(name):
                self.names_by_glyph[glyph, len(name)].append(name)
        self.restricted = {card["id"]: card for card in cards if card.get("pool_classes")}
        self.body_index = [(card, _normalized(card["name"]), body, _bigrams(body))
                           for card in cards if card.get("pool_status") in OFFER_CASE and card.get("text")
                           for body in (_normalized(card["text"]),)]
        self.last_draft = None
        self.last_offer_failure = None

    @staticmethod
    def _context(card, hero, mana, *, deck=False):
        classes = card.get("classes", ())
        valid_class = not hero or not classes or "NEUTRAL" in classes or hero in classes
        return (deck or offer_allowed(card, hero)) and valid_class and (mana is None or card.get("cost") == mana)

    @staticmethod
    def _prefer(cards):
        unique = list({card["id"]: card for card in cards}.values())
        if len(unique) == 1:
            return unique[0]["id"]
        if not unique or len({_identical(card) for card in unique}) != 1:
            return None
        return max(unique, key=lambda card: (card.get("pool_status") == "tier_listed", card.get("set") == "CORE", card["id"]))["id"]

    def _match(self, readings, hero, mana=None, deck=False, *, pool_only=False):
        variants = [_strings(lines, card_title=True) for lines in readings]
        names = set().union(*variants)
        def eligible(card):
            return self._context(card, hero, mana, deck=deck) and (
                (deck and not pool_only) or card.get("pool_status") in OFFER_CASE)
        exact = {name: [card for card in self.index.get(name, ()) if eligible(card)] for name in names if name}
        if any(exact.values()):
            return self._prefer([card for cards in exact.values() for card in cards]), 1
        votes_by_reading = defaultdict(set)
        for index, observed in enumerate(variants):
            for reading in observed:
                if (3 if deck else 4) <= len(reading) <= 30:
                    votes_by_reading[reading].add(index)
        fuzzy = defaultdict(list)
        for reading, indices in votes_by_reading.items():
            # A matching block can only use positions whose glyph occurs in
            # the candidate. This upper bound preserves every possible .70
            # match even with repeated characters and split OCR words.
            overlap = defaultdict(int)
            for glyph in reading:
                for size in range(len(reading) - 2, len(reading) + 3):
                    for name in self.names_by_glyph.get((glyph, size), ()):
                        overlap[name] += 1
            for name, bound in overlap.items():
                if 20 * bound < 7 * (len(reading) + len(name)) or not any(eligible(card) for card in self.index[name]):
                    continue
                ratio = SequenceMatcher(None, reading, name, autojunk=False).ratio()
                if ratio >= .70:
                    fuzzy[name].extend((ratio, index) for index in indices)
        ranking = sorted(fuzzy.items(), key=lambda row: max(score for score, _ in row[1]), reverse=True)
        if not ranking:
            return None, 0
        name, votes = ranking[0]
        score = max(value for value, _ in votes)
        margin = score - (max(value for value, _ in ranking[1][1]) if len(ranking) > 1 else 0)
        support = len({index for _, index in votes})
        check = score >= .85 if deck else (score >= .88 or (score >= .79 and support >= 2))
        if check and margin >= .09:
            return self._prefer([card for card in self.index[name] if eligible(card)]), score
        return None, 0

    def _match_body(self, title, chunks, hero, *, diagnostic=None):
        short = defaultdict(int)
        for lines in chunks:
            for observed in {word for word in _strings(lines) if 4 <= len(word) <= 5}:
                short[observed] += 1
        if short:
            candidates = []
            title_reads = [_strings(lines, card_title=True) for lines in title]
            for card, name, body, _ in self.body_index:
                if short.get(body, 0) < 2 or not self._context(card, hero, None):
                    continue
                pairs = _bigrams(name)
                support = sum(any(not pairs.isdisjoint(_bigrams(word)) and
                                  SequenceMatcher(None, name, word, autojunk=False).ratio() >= .55
                                  for word in reading) for reading in title_reads)
                if support >= 2:
                    candidates.append(card)
            if matched := self._prefer(candidates):
                return matched, .92
            if candidates and diagnostic is not None:
                diagnostic["state"] = "body_ambiguous"
        title = {word for lines in title for word in _strings(lines, card_title=True) if len(word) > 2}
        text = set()
        fixed_costs = defaultdict(int)
        for lines in chunks:
            pieces = [_normalized(line) for line in lines]
            whole = "".join(pieces)
            text.update(piece for piece in [*pieces, whole] if 6 <= len(piece) <= 120)
            for term in set(FIXED_EFFECT_COST.findall(whole)):
                fixed_costs[term] += 1
        if not text:
            return None, 0
        observed_text = [(observed, _bigrams(observed)) for observed in text]

        verified_costs = {term for term, count in fixed_costs.items() if count >= 2}
        confirmed_cost = next(iter(verified_costs)) if len(verified_costs) == 1 else None
        ranks, cost_matches = {}, []
        for card, name, body, body_grams in self.body_index:
            if not self._context(card, hero, None):
                continue
            best_body = max((_body_score(body, observed) for observed, grams in observed_text
                             if not body_grams.isdisjoint(grams)), default=0)
            if best_body < .40:
                continue
            best_title = max((SequenceMatcher(None, name, observed, autojunk=False).ratio()
                              for observed in title if abs(len(name) - len(observed)) <= 3), default=0)
            if confirmed_cost and best_body >= .75 and best_title >= .4 and confirmed_cost in FIXED_EFFECT_COST.findall(body):
                cost_matches.append(card)
            combined = .68 * best_body + .32 * best_title
            key = _identical(card)
            if key not in ranks:
                ranks[key] = (combined, best_body, best_title, [card])
            else:
                ranks[key][3].append(card)

        if matched := self._prefer(cost_matches):
            return matched, .94
        ranking = sorted(ranks.values(), key=lambda row: -row[0])
        if not ranking:
            return None, 0
        score, body, title_score, cards = ranking[0]
        gap = score - (ranking[1][0] if len(ranking) > 1 else 0)
        body_gap = body - max((row[1] for row in ranking[1:]), default=0)
        if (body >= .72 and title_score >= .4 and gap >= .12 and score >= .65
                or hero and body >= .70 and body_gap >= .22 and gap >= .15):
            return self._prefer(cards), max(body, score)
        if diagnostic is not None and len(ranking) >= 2 and body >= .70 and gap < .12:
            diagnostic["state"] = "body_ambiguous"
        return None, 0

    def _deck_prefix(self, readings, hero, mana=None):
        """Recover a visible lower bound when OCR drops the end of a long name."""
        if not hero:
            return None
        votes = defaultdict(set)
        for variant, lines in enumerate(readings):
            for name in _strings(lines):
                for length in range(3, min(6, len(name)) + 1):
                    votes[name[:length]].add(variant)
        supported = [(len(prefix), prefix) for prefix, variants in votes.items() if len(variants) >= 2]
        matches = set()
        for length, prefix in supported:
            cards = [card for name, options in self.index.items() if name.startswith(prefix) and length * 3 >= len(name)
                     for card in options if card.get("pool_status") in OFFER_CASE and self._context(card, hero, mana, deck=True)]
            candidate = self._prefer(cards)
            if candidate:
                matches.add(candidate)
        return next(iter(matches)) if len(matches) == 1 else None

    def _resolve_deck(self, groups, row_count, count, class_name, *, exact_only=False, mana_costs=()):
        info = {"deck_count": count} if count is not None else {}
        if count == 0:
            return dict(info, deck=[])
        readings = {key: lines for group, rows in groups.items() if group.startswith("deck-") for key, lines in rows.items()}
        visible = []
        limit = count if count is not None else 40
        complete = count is not None and 0 < row_count <= count
        for row in range(min(limit, row_count)):
            titles = [readings.get(f"deck{row}-{style}", ()) for style in range(10)]
            badges = [readings.get(f"quantity{row}-{style}", ()) for style in range(2)]
            copies = _quantity(titles, badges)
            names = [[_strip_quantity(text) for text in lines] for lines in titles]
            mana = mana_costs[row] if row < len(mana_costs) else None
            if mana is not None:
                names = [[line.replace("礻必", "秘") for line in lines] for lines in names]
            card, certainty = self._match(names, class_name, mana=mana, deck=True)
            if mana is None and not card:
                card, certainty = self._match(names[:6], class_name, deck=True)
            if not card and not exact_only:
                card = self._deck_prefix(names, class_name, mana)
            if card and (not exact_only or certainty == 1) and len(visible) + copies <= limit:
                visible.extend([card] * copies)
                complete = complete and certainty == 1
            else:
                complete = False
        if visible:
            info["visible_deck"] = visible
        if complete and len(visible) == count:
            info["deck"] = visible.copy()
        return info

    def recognize_deck(self, image, class_name=None, *, include_cards=True, redraft=False, known_count=None, recover=False):
        """Read the visible local draft deck without relying on the three offers."""
        self.ocr_failed = False
        if image.height < 385 or not 1.35 <= image.width / image.height <= 3.75:
            return None
        if recover and include_cards and (viewer := self._recognize_saved_deck(image, class_name)):
            return viewer
        located = _locate(image)
        gems = located or _deck_layout(image)
        recent = self.last_draft and self.last_draft[0] == image.size and time.monotonic() - self.last_draft[2] < 30
        units = _units(gems, image.height)
        if recent:
            left = self.last_draft[1]
        else:
            rail = _refined_offer_gems(image, gems) if located else gems
            left = rail[2].x + _units(rail, image.height)[0] * .370
        labels = {"hud": _hud_labels(image, gems, quick=True)}
        if redraft:
            labels["redraft"] = _redraft_labels(image, gems, units)
        groups = _read_groups(labels, timeout=3)
        self.ocr_failed = not groups
        if not groups:
            return None
        hero, count, has_prompt = _hud_state(groups.get("hud", {}))
        if redraft:
            draft_hero, step = _redraft_state(groups.get("redraft", {}), hero, hud=groups.get("hud"))
            if step:
                hero = hero or draft_hero
                if count is not None and count < 30:
                    count = None
                inherited = count is None
                count = count if count is not None else known_count
                if count is None:
                    return None
                data = {"deck_count": count, **step}
                if inherited:
                    data["deck_count_source"] = "context"
                if include_cards and count:
                    left, rows = _redraft_deck_rows(image, left)
                    if rows:
                        groups = _read_groups(_deck_groups(image, left, rows), timeout=3)
                        data.update(self._resolve_deck(groups, len(rows), count, class_name or hero, exact_only=True))
                if hero:
                    data["hero"] = hero
                return data
        if count is None and not has_prompt:
            groups.update(_read_groups({"hud-detail": _hud_labels(image, gems)}, timeout=3))
            hero, count, has_prompt = _hud_state({**groups.get("hud", {}), **groups.get("hud-detail", {})})
        compact = median(gem.y for gem in gems) < image.height * .205
        if count is None and has_prompt and include_cards and not (redraft or recover):
            visible = self._read_deck_cards(image, left, None, class_name or hero, exact_only=True,
                                            compact=compact, width_unit=units[0])
            return {**visible, "deck_count_source": "visible", **({"hero": hero} if hero else {})} if visible else None
        if (count is None or (recover and count != 30)
                or not (has_prompt or ((recent or hero is not None) and _red_pane(image, left)))):
            return None
        data = (self._read_deck_cards(image, left, count, class_name or hero, exact_only=recover,
                                      compact=compact, width_unit=units[0])
                if include_cards else {"deck_count": count})
        if hero:
            data["hero"] = hero
        return data

    def _recognize_saved_deck(self, image, class_name):
        left = image.width * .5 + image.height * .280
        readings = _read_groups({"viewer": _deck_view_hud(image, left)}, timeout=3).get("viewer", {})
        titles = {word for key, lines in readings.items() if key.startswith("viewer-title") for word in _strings(lines)}
        readings = {key: [line.strip(" 、。，，．·,.'“”《》") for line in lines] if key.startswith("count") else lines
                    for key, lines in readings.items()}
        hero, total, _ = _hud_state(readings)
        if "查看套牌" not in titles or total != 30:
            return None
        rows = _deck_rows(image, left, viewer=True)
        if not rows:
            return None
        groups = _read_groups(_deck_groups(image, left, rows, viewer=True))
        words = {key: lines for result in groups.values() for key, lines in result.items()}
        amounts = {}
        for row, (center, pitch) in enumerate(rows):
            variants = [_viewer_names(words.get(f"deck{row}-{style}", ())) for style in range(12)]
            card, certainty = self._match(variants, class_name or hero, deck=True)
            if not card or certainty != 1:
                card, certainty = self._match(variants, class_name or hero, deck=True, pool_only=True)
            if not card or certainty != 1:
                card = self._viewer_code_match(variants, class_name or hero)
                certainty = 1 if card else 0
            if card and certainty == 1:
                # The game aggregates repeat copies into one rail row. A
                # second OCR hit for the same name cannot add another badge.
                amount = _viewer_quantity(image, left, center, pitch)
                amounts[card] = max(amounts.get(card, 0), amount)
        visible = [card for card, amount in amounts.items() for _ in range(amount)]
        if not visible or len(visible) > total:
            return None
        result = {"deck_count": total, "deck_count_source": "viewer", "visible_deck": visible}
        if hero:
            result["hero"] = hero
        if len(visible) == total and len(amounts) == len(rows):
            result["deck"] = list(visible)
        return result

    def _viewer_code_match(self, variants, hero):
        support = defaultdict(set)
        for index, readings in enumerate(variants):
            for reading in readings:
                if prefix := _viewer_code_prefix(reading):
                    support[prefix].add(index)
        valid = tuple(prefix for prefix, sources in support.items() if len(sources) >= 2)
        if not valid:
            return None
        compatible = [card for name, entries in self.index.items() if name.startswith(valid)
                      for card in entries if card.get("pool_status") in OFFER_CASE and self._context(card, hero, None, deck=True)]
        return self._prefer(compatible)

    def _read_deck_cards(self, image, left, count, hero, *, exact_only=False, compact=False, width_unit=None):
        if count == 0:
            return {"deck_count": 0, "deck": []}
        positions = _deck_rows(image, left, compact=True) if compact else _deck_rows(image, left)
        groups = _read_groups(_deck_groups(image, left, positions, width_unit=width_unit if compact else None))
        mana_costs = [_deck_mana(image, left, center, pitch) for center, pitch in positions]
        return self._resolve_deck(groups, len(positions), count, hero, exact_only=exact_only, mana_costs=mana_costs)

    def _lower_title(self, readings, hero, body):
        # This area can also contain a tribe or rules text on a normal
        # card. Never fuzzy-match it, stitch lines or count a repeated
        # quick/detail crop as independent confirmation.
        if len(readings) < 2:
            return None
        if sum(sum(len(_normalized(line)) >= 3 for line in lines) >= 2 for lines in body) >= 2:
            # Repeated multi-line rules text may name a different card.
            return None
        matches = []
        for lines in readings.values():
            if len(lines) != 1:
                continue
            cards = [card for word in _strings(lines, card_title=True) if len(word) >= 3
                     for card in self.index.get(word, ()) if card.get("pool_status") in OFFER_CASE
                     and self._context(card, hero, None)]
            if cards:
                matches.append(cards)
        if len(matches) >= 2:
            return self._prefer([card for group in matches for card in group])
        return None

    def _resolve_offer(self, groups, column, hero, *, diagnostic=None):
        if diagnostic is not None:
            diagnostic.clear()
        variants = [lines for name, group in groups.items() if name.startswith(f"card{column}-") for lines in group.values()]
        frames = groups.get("frames", {})
        variants.extend(lines for key, lines in frames.items() if key.startswith(f"{column}-wide-"))
        card, confidence = self._match(variants, hero)
        if card and confidence == 1:
            return card, confidence
        text = [lines for name, group in groups.items() if name.startswith(f"body{column}") for lines in group.values()]
        text.extend(lines for key, lines in frames.items() if key.startswith(f"{column}-body-"))
        confirmed = self._match_body(variants, text, hero, diagnostic=diagnostic)
        result = confirmed if confirmed[0] else (card, confidence)
        lower = {key: lines for key, lines in frames.items() if key.startswith(f"{column}-lower-")}
        if not result[0] and not confidence:
            if matched := self._lower_title(lower, hero, text):
                return matched, .96
        if diagnostic is not None and (not result[0] or result[1] < .84):
            title_reads = sum(map(bool, variants)) + sum(map(bool, lower.values()))
            body_reads = sum(map(bool, text))
            if result[0]:
                state = "low_confidence"
            elif confidence > 0:
                state = "title_ambiguous"
            elif not title_reads and not body_reads:
                state = "no_text"
            else:
                state = diagnostic.get("state", "unconfirmed")
            diagnostic.update(column=column + 1, state=state, title_reads=title_reads, body_reads=body_reads,
                              confidence=round(result[1], 3))
        return result

    def _fail_offer(self, stage, reason, lanes=()):
        self.last_offer_failure = {"stage": stage, "reason": reason}
        if lanes:
            self.last_offer_failure["lanes"] = lanes
        return None

    def recognize(self, image, class_name=None, *, include_deck=True, deadline=None, allow_partial=False):
        self.ocr_failed = False
        self.last_offer_failure = None
        if deadline is not None and time.monotonic() >= deadline:
            return self._fail_offer("layout", "deadline")
        gems = _locate(image)
        if deadline is not None and time.monotonic() >= deadline:
            return self._fail_offer("layout", "deadline")
        if gems is None:
            return self._fail_offer("layout", "layout_absent")
        units = _units(gems, image.height)
        groups = {"hud": _hud_labels(image, gems, quick=True), "redraft": _redraft_labels(image, gems, units)}
        for column, gem in enumerate(gems):
            groups[f"card{column}-0"] = _banner_variants(image, gem, quick=True, units=units)
            groups[f"body{column}"] = _body_variants(image, gem, quick=True, units=units)
        groups["frames"] = _frame_variants(image, gems, units)
        groups = _read_groups(groups, timeout=3, deadline=deadline)
        self.ocr_failed = not groups
        if not groups:
            timed_out = deadline is not None and time.monotonic() >= deadline
            return self._fail_offer("quick_ocr", "deadline" if timed_out else "ocr_empty")
        hero, count, has_prompt = _hud_state(groups.get("hud", {}))
        redraft_hero, redraft = _redraft_state(groups.get("redraft", {}), hero, hud=groups.get("hud"))
        if count is None and not has_prompt and not redraft:
            detail = _read_groups({"hud": _hud_labels(image, gems)}, timeout=3, deadline=deadline)
            hero, count, has_prompt = _hud_state({**groups.get("hud", {}), **detail.get("hud", {})})
            if count is None and not has_prompt:
                if deadline is not None and time.monotonic() >= deadline:
                    return self._fail_offer("draft_context", "deadline")
                reason = "draft_context_absent" if any(groups.values()) or any(detail.values()) else "ocr_empty"
                return self._fail_offer("draft_context", reason)
        # Adjacent OCR bands can read the ordinary portrait caption too.
        hero = hero or redraft_hero
        if redraft and count is not None and count < 30:
            # The main deck is complete during these five extra choices.
            count = None
        refined = _refined_offer_gems(image, gems)
        left = refined[2].x + _units(refined, image.height)[0] * .370
        self.last_draft = (image.size, left, time.monotonic())
        hero_context = (hero or class_name) if redraft else (class_name or hero)

        diagnostics = [{}, {}, {}]
        resolved = [self._resolve_offer(groups, column, hero_context, diagnostic=diagnostics[column])
                    for column in range(3)]
        if hero and hero != hero_context and any(score < 1 for _, score in resolved):
            visual = [self._resolve_offer(groups, column, hero) for column in range(3)]
            if all(card and score == 1 for card, score in visual):
                hero_context, resolved = hero, visual
        if not hero and class_name and (has_prompt or redraft) and any(not card for card, _ in resolved):
            exact = [self._resolve_offer(groups, column, None) for column in range(3)]
            if (all(card and score >= .9 for card, score in exact) and sum(score == 1 for _, score in exact) >= 2
                    and all(offer_allowed(self.restricted.get(key, {}), class_name) for key, _ in exact)
                    and len({card for card, _ in exact}) == 3):
                hero_context, resolved = None, exact
        partial = False
        if not all(card for card, _ in resolved) or sum(score >= .84 for _, score in resolved) < 2:
            fallback = {}
            pending = [column for column, (card, confidence) in enumerate(resolved) if not card or confidence < .84]
            for column in pending:
                if deadline is not None and time.monotonic() >= deadline:
                    break
                gem = gems[column]
                tiles = list(_banner_variants(image, gem, units=units).items())
                for offset in range(0, len(tiles), 29):
                    fallback[f"card{column}-full-{offset}"] = dict(tiles[offset:offset + 29])
                fallback[f"body{column}-full"] = _body_variants(image, gem, units=units)
            detail = _read_groups(fallback, timeout=4, deadline=deadline)
            has_detail = any(detail.values())
            if has_detail:
                groups.update(detail)
                for column in pending:
                    resolved[column] = self._resolve_offer(groups, column, hero_context, diagnostic=diagnostics[column])
            if not all(card for card, _ in resolved) or sum(score >= .84 for _, score in resolved) < 2:
                lanes = [diagnostic for diagnostic, (card, score) in zip(diagnostics, resolved) if not card or score < .84]
                if deadline is not None and time.monotonic() >= deadline:
                    self._fail_offer("detail_ocr", "deadline", lanes)
                elif not has_detail:
                    self._fail_offer("detail_ocr", "ocr_empty", lanes)
                else:
                    self._fail_offer("catalog_match", "unresolved_lanes", lanes)
                if not allow_partial or (redraft and "redraft_index" not in redraft):
                    return None
                resolved = [(card if score >= .84 else None, score) for card, score in resolved]
                if not any(card for card, _ in resolved):
                    return None
                partial = True
        data = {"ids": [card for card, _ in resolved], "anchors": _offer_anchors(image, gems, refined=refined), **redraft}
        if partial:
            data["partial"] = True
        if hero:
            data["hero"] = hero
        if include_deck and not partial and (count is not None or (has_prompt and not redraft)):
            compact = median(gem.y for gem in gems) < image.height * .205
            visible = self._read_deck_cards(image, left, count, hero_context, exact_only=count is None,
                                            compact=compact, width_unit=units[0])
            if count is None and visible.get("visible_deck"):
                visible["deck_count_source"] = "visible"
            data.update(visible)
        elif count is not None:
            data["deck_count"] = count
        return data
