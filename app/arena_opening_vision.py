"""Read the visible profession and Legendary Group choices before drafting."""

from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import combinations
from statistics import median
import time

from PIL import Image, ImageEnhance, ImageOps

from arena_vision import (
    Gem, HEROES, Recognizer, _anchors, _banner_variants, _bigrams, _binary_fill, _body_score, _body_variants,
    _crop, _frame_variants, _hud_labels, _hud_state, _locate, _normalized, _read_groups, _strings, _units,
)


@dataclass(frozen=True)
class HeroFrames:
    centers: tuple[float, float, float]
    edges: tuple[tuple[float, float], ...]
    bottom: float
    unit: float


def _gold(color):
    red, green, blue = color
    return red >= 103 and red >= green + 6 and green >= blue + 20 and green >= 65


def _portrait_trim(color):
    red, green, blue = color
    return _gold(color) or (red >= 96 and green >= 118 and blue >= red + 5 and green >= red - 4)


def _horizontal_trims(pixels, width, row, *, offset=0, limit=193, color_test=_gold):
    positions = [x for x in range(offset, width) if color_test(pixels[x, row])]
    if not positions:
        return []
    runs = []
    first = last = positions[0]
    count = 1
    for position in positions[1:]:
        if position - last > 8:
            runs.append((first, last, count))
            first, count = position, 0
        last = position
        count += 1
    runs.append((first, last, count))
    return [(left, right, count) for left, right, count in runs
            if 102 <= right - left <= limit and count / (right - left + 1) >= .57]


def _gold_nameplate(pixels, width, centers, bottom, unit):
    rows = range(round(bottom + .019 * unit), min(620, round(bottom + .059 * unit)), 3)
    if len(rows) < 5:
        return False

    def rail(center):
        left, right = max(0, round(center - .013 * unit)), min(width, round(center + .013 * unit))
        return sum(any(_gold(pixels[x, y]) for x in range(left, right, 2)) for y in rows) >= .55 * len(rows)

    return sum(rail(x - .096 * unit) and rail(x + .096 * unit) for x in centers) >= 2


def _compact_trims(pixels, width, rows):
    # Animated and normal portraits have slightly different bottom heights.
    # Demand repeated rails on each portrait before aligning them across rows.
    by_row = {y: [(left, right, count, y) for left, right, count in
                  _horizontal_trims(pixels, width, y, limit=332, color_test=_portrait_trim)] for y in rows}
    for y in rows:
        tracks = []
        for line in range(y - 7, y + 8):
            for run in by_row.get(line, ()):
                left, right, _, _ = run
                track = next((group for group in tracks if abs(left + right - group[0][0] - group[0][1]) <= 18), None)
                if track is None:
                    tracks.append([run])
                else:
                    track.append(run)
        stable = [max(group, key=lambda run: run[2] / (run[1] - run[0] + 1) + (run[1] - run[0]) / 1200)
                  for group in tracks if len({run[3] for run in group}) >= 2]
        yield sorted(stable, key=lambda run: run[0])


def _aligned_portraits(pixels, width, scale, *, compact=False):
    rows = range(195, 467) if compact else range(167, 328)
    tracks = (_compact_trims(pixels, width, rows) if compact else
              ([(left, right, count, y) for left, right, count in _horizontal_trims(pixels, width, y)] for y in rows))
    trios = []
    for trims in tracks:
        for segment in combinations(trims, 3):
            centers = tuple((left + right) / 2 for left, right, _, _ in segment)
            first_gap, second_gap = (b - a for a, b in zip(centers, centers[1:]))
            min_gap, max_gap = (150, 440) if compact else (172, 280)
            if not (min_gap <= first_gap <= max_gap and min_gap <= second_gap <= max_gap
                    and abs(first_gap - second_gap) <= .13 * min(first_gap, second_gap)):
                continue
            widths = [right - left for left, right, _, _ in segment]
            gap = (first_gap + second_gap) / 2
            if max(widths) - min(widths) > .16 * gap or not all(.53 * gap <= size <= .91 * gap for size in widths):
                continue
            row = median(line for _, _, _, line in segment)
            density = sum(count / (right - left + 1) for left, right, count, _ in segment)
            quality = density - abs(first_gap - second_gap) / 105 - (0 if compact else abs(row - 254) / 190)
            trios.append((quality, row, centers, segment))
    for _, row, centers, segment in sorted(trios, key=lambda item: -item[0]):
        if compact:
            bottom = row
        else:
            supporting = {other for _, other, xs, _ in trios if abs(other - row) <= 4
                          and max(abs(x - y) for x, y in zip(centers, xs)) <= 9}
            if len(supporting) < 2:
                continue
            bottom = median(supporting)
        unit = (centers[-1] - centers[0]) / .714
        if compact and not _gold_nameplate(pixels, width, centers, bottom, unit):
            continue
        edges = tuple((left / scale, right / scale) for left, right, _, _ in segment)
        return HeroFrames(tuple(center / scale for center in centers), edges, bottom / scale, unit / scale)
    return None


def _hero_frames(image):
    if image.height < 340 or not 1.16 <= image.width / image.height <= 3.75:
        return None
    scale = 620 / image.height
    reduced = image.convert("RGB").resize((round(image.width * scale), 620), Image.Resampling.BILINEAR)
    pixels = reduced.load()
    return (_aligned_portraits(pixels, reduced.width, scale)
            or _aligned_portraits(pixels, reduced.width, scale, compact=True))


def _variants(image):
    return [image, _binary_fill(image, 120, 42), ImageOps.invert(ImageOps.autocontrast(ImageOps.grayscale(image)))]


def _hero_tiles(image, frames):
    unit, y = frames.unit, frames.bottom
    tiles = {}
    middle = frames.centers[1]
    boxes = {"prompt": (middle - .165 * unit, y - .394 * unit, middle + .165 * unit, y - .285 * unit)}
    for column, center in enumerate(frames.centers):
        boxes[f"class{column}"] = (center - .104 * unit, y + .004 * unit, center + .104 * unit, y + .076 * unit)
        boxes[f"skin{column}"] = (center - .141 * unit, y + .086 * unit, center + .141 * unit, y + .161 * unit)
    for kind, box in boxes.items():
        for index, variant in enumerate(_variants(_crop(image, *box))):
            tiles[f"{kind}-{index}"] = variant
    for column, center in enumerate(frames.centers):
        caption = _crop(image, center - .078 * unit, y + .020 * unit,
                        center + .078 * unit, y + .066 * unit)
        tiles[f"class{column}-close"] = caption
        tiles[f"class{column}-bright"] = _binary_fill(caption, 183, 59)
        skin = _crop(image, center - .109 * unit, y + .109 * unit,
                     center + .109 * unit, y + .155 * unit)
        tiles[f"skin{column}-close"] = skin
    return tiles


def _hero_prompt(readings):
    return any(any(phrase in text for phrase in ("选择英雄", "英雄选择", "选英雄", "选择一个英雄", "选择一位英雄",
                                                  "选择你的英雄", "选择一名英雄", "远搽英雄", "远英雄",
                                                  "chooseahero", "selectahero", "chooseyourhero"))
               for key, lines in readings.items() if key.startswith("prompt-") for text in _strings(lines))


def _names_in(readings, prefix):
    return {text for key, lines in readings.items() if key.startswith(prefix) for text in _strings(lines) if text}


def _class_from(texts, *, split_glyphs=False):
    candidates = {HEROES[text] for text in texts if text in HEROES}
    if candidates:
        return next(iter(candidates)) if len(candidates) == 1 else None
    if split_glyphs:
        # WinRT can separate the left and right strokes of 牧 or 师 in
        # the game's outlined type. Apply only on a confirmed hero screen.
        fixed = {text.replace("丬攵", "牧").replace("牜攵", "牧").replace("牛攵", "牧") for text in texts}
        if any(text in {"牧师", "牧罗币", "牧丿币"} for text in fixed):
            return "PRIEST"
    fuzzy = defaultdict(float)
    for text in texts:
        if not 3 <= len(text) <= 15:
            continue
        for label, hero in HEROES.items():
            if min(len(text), len(label)) < 3 or abs(len(text) - len(label)) > 1:
                continue
            fuzzy[hero] = max(fuzzy[hero], SequenceMatcher(None, text, label, autojunk=False).ratio())
    ranking = sorted(fuzzy, key=lambda hero: -fuzzy[hero])
    if ranking and fuzzy[ranking[0]] >= .83 and (len(ranking) == 1 or fuzzy[ranking[0]] - fuzzy[ranking[1]] >= .14):
        return ranking[0]
    return None


def _clipped(box, image):
    left, top, right, bottom = box
    return max(0, round(left)), max(0, round(top)), min(image.width, round(right)), min(image.height, round(bottom))


def _group_prompt(readings):
    texts = {word for lines in readings.values() for word in _strings(lines)}
    return any(("传说" in text and any(hint in text for hint in ("选择", "卡牌", "卡组", "套牌", "组合", "团队")))
               or ("legendary" in text and any(hint in text for hint in ("choose", "select", "group", "draft")))
               for text in texts)


def _group_tiles(image, gems, units):
    wide, high = units
    middle = gems[1]
    center = median(gem.y for gem in gems)
    boxes = {"headline": (middle.x - .18 * wide, center - .254 * high, middle.x + .38 * wide, center - .150 * high),
             "prompt": (middle.x - .31 * wide, center - .154 * high, middle.x + .55 * wide, center - .073 * high)}
    return {f"{kind}-{index}": variant for kind, box in boxes.items()
            for index, variant in enumerate(_variants(_crop(image, *box)))}


def _legendary_layout(image):
    gems = _locate(image)
    if gems is not None:
        return gems, _units(gems, image.height)
    if not 385 <= image.height <= 2500 or not 1.20 <= image.width / image.height <= 1.78:
        return None
    # A tightly cropped chooser can omit the class portrait and deck panel.
    # Add blank margins to express that board area in the usual mana-gem coordinates.
    for expansion in (1.57, 1.47, 1.65):
        height = round(image.height * expansion)
        width = round(2 * (image.width * .385 + height * .26))
        top = max(0, round(.242 * height - .370 * image.height))
        padded = Image.new("RGB", (max(width, image.width), height))
        padded.paste(image, (0, top))
        found = _locate(padded) or _locate(ImageEnhance.Brightness(padded).enhance(1.85))
        if found is None or not all(0 <= gem.x < image.width and top <= gem.y < image.height + top for gem in found):
            continue
        gems = [Gem(gem.x, gem.y - top, gem.quality) for gem in found]
        unit = (gems[-1].x - gems[0].x) / .540
        return gems, (unit, unit)
    return None


def _opening_mark(image, box, kind):
    left, top, right, bottom = _clipped(box, image)
    pixels = image.load()
    marks = set()
    for y in range(top, bottom):
        for x in range(left, right):
            red, green, blue = pixels[x, y]
            if kind == "digit":
                match = min(red, green, blue) > 170 and max(red, green, blue) - min(red, green, blue) < 65
            else:
                match = red >= 180 and 66 <= green <= red - 25 and blue <= green - 30 and blue < 100
            if match:
                marks.add((x, y))
    best = None
    while marks:
        part = [marks.pop()]
        for x, y in part:
            for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if neighbor in marks:
                    marks.remove(neighbor)
                    part.append(neighbor)
        if len(part) < (100 if kind == "digit" else 22):
            continue
        xs, ys = zip(*part)
        width, height = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        if kind == "digit":
            fits = 8 <= width <= 44 and 14 <= height <= 42
        else:
            fits = 3 <= width <= 19 and 7 <= height <= 26 and height >= width * 1.15
        if fits and (best is None or len(part) > best[0]):
            best = (len(part), (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    return best[1:] if best else None


def _refine_legendary_marks(image, gems, units):
    # The digit can split the blue mana gem into unequal components. Recover
    # the digit itself and use the amber jewel under the title as the card axis.
    scale = 620 / image.height
    visual = image.resize((round(image.width * scale), 620), Image.Resampling.BILINEAR).convert("RGB")
    refined, centers = [], []
    wide, high = (value * scale for value in units)
    for gem in gems:
        x, y = gem.x * scale, gem.y * scale
        digit = _opening_mark(visual, (x - .045 * wide, y - .041 * high,
                                      x + .045 * wide, y + .041 * high), "digit")
        if digit is None:
            return gems, None
        digit_x, digit_y = digit
        jewel = _opening_mark(visual, (digit_x + .065 * wide, digit_y + .161 * high,
                                       digit_x + .147 * wide, digit_y + .207 * high), "jewel")
        if jewel is None:
            return gems, None
        refined.append(Gem(digit_x / scale, digit_y / scale, gem.quality))
        centers.append(jewel)
    gaps = [right[0] - left[0] for left, right in zip(centers, centers[1:])]
    if (abs(gaps[0] - gaps[1]) > .035 * wide or not all(.19 * wide <= gap <= .39 * wide for gap in gaps)
            or max(y for _, y in centers) - min(y for _, y in centers) > .023 * high):
        return gems, None
    return refined, [x / scale for x, _ in centers]


def _legendary_hud(image, gems, units):
    labels = _hud_labels(image, gems, quick=True)
    width, _ = units
    for column, (top, bottom) in enumerate(((.918, .963), (.929, .955))):
        face = _crop(image, gems[0].x + .085 * width, image.height * top,
                     gems[0].x + .245 * width, image.height * bottom)
        for variant, tile in enumerate(_variants(face)):
            labels[f"hero-low{column}-{variant}"] = tile
    return labels


def _dimmed_body_tiles(image, gem, units):
    width, height = units
    tiles = {}
    for index, (top, bottom, left, right) in enumerate(((.179, .264, .006, .201), (.184, .254, .011, .191),
                                                       (.182, .274, .014, .200), (.193, .265, .016, .209))):
        source = _crop(image, gem.x + left * width, gem.y + top * height,
                       gem.x + right * width, gem.y + bottom * height)
        gray = ImageOps.grayscale(source)
        tiles[f"{index}-light"] = ImageEnhance.Contrast(ImageEnhance.Brightness(gray).enhance(2.1)).enhance(1.5)
        tiles[f"{index}-contrast"] = ImageOps.autocontrast(gray, cutoff=6)
        tiles[f"{index}-bright"] = ImageEnhance.Brightness(source).enhance(2.2)
    return tiles


class OpeningRecognizer:
    def __init__(self, cards):
        cards = list(cards)
        self.skin_classes = defaultdict(set)
        for card in cards:
            if card.get("set") == "HERO_SKINS" or card.get("id", "").startswith("HERO_"):
                for name in (card.get("name"), card.get("name_en")):
                    if name:
                        self.skin_classes[_normalized(name)].update(card.get("classes", ()))
        legendaries = [dict(card, pool_status="tier_listed") for card in cards if card.get("rarity") == "LEGENDARY"
                       and card.get("pool_status") not in {"removed", "excluded"}]
        self.legendary_ids = {card["id"] for card in legendaries}
        self.legendary_classes = {card["id"]: set(card.get("classes", ())) for card in legendaries}
        self.legendaries = Recognizer(legendaries)
        self._hero_layout = None, None
        self._group_layout = None, None

    def _portrait_layout(self, image):
        if self._hero_layout[0] is not image:
            self._hero_layout = image, _hero_frames(image)
        return self._hero_layout[1]

    def _group_geometry(self, image):
        if self._group_layout[0] is not image:
            self._group_layout = image, _legendary_layout(image)
        return self._group_layout[1]

    def may_detect(self, image, stage="hero"):
        if stage == "hero":
            return self._portrait_layout(image) is not None
        if stage == "legendary":
            return self._group_geometry(image) is not None
        return False

    def from_card_offer(self, detection, image_size):
        """Promote an exact empty-deck draft result when all options are Legendary."""
        if not detection or detection.get("deck_count") != 0 or detection.get("redraft"):
            return None
        ids, anchors = detection.get("ids", ()), detection.get("anchors", ())
        if len(ids) != 3 or len(set(ids)) != 3 or not set(ids) <= self.legendary_ids or len(anchors) != 3:
            return None
        width, height = image_size
        span = (anchors[-1][0] - anchors[0][0]) / 2
        if not .19 * height <= span <= .38 * height:
            return None
        hitboxes = [(max(0, round(x - span * .46)), max(0, round(y)),
                     min(width, round(x + span * .45)), min(height, round(y + height * .366)))
                    for x, y in anchors]
        return {**detection, "stage": "legendary", "hitboxes": hitboxes}

    def _hero(self, image, frames, deadline):
        readings = _read_groups({"hero": _hero_tiles(image, frames)}, timeout=2, deadline=deadline).get("hero", {})
        has_prompt = _hero_prompt(readings)
        heroes = []
        for column in range(3):
            class_names = _names_in(readings, f"class{column}-")
            hero = _class_from(class_names, split_glyphs=has_prompt)
            skins = {hero_class for skin in _names_in(readings, f"skin{column}-")
                     for hero_class in self.skin_classes.get(skin, ()) if hero_class in HEROES.values()}
            if len(skins) == 1:
                if hero and hero not in skins:
                    return None
                hero = next(iter(skins))
            if not hero or not (has_prompt or len(skins) == 1 or any(HEROES.get(text) == hero for text in class_names)):
                return None
            heroes.append(hero)
        if len(set(heroes)) != 3:
            return None
        top = frames.bottom - .299 * frames.unit
        bottom = frames.bottom + .073 * frames.unit
        anchors = [(round(center), max(0, round(top))) for center in frames.centers]
        hitboxes = [_clipped((left, top, right, bottom), image) for left, right in frames.edges]
        return {"stage": "hero", "ids": heroes, "anchors": anchors, "hitboxes": hitboxes}

    def _infer_hero(self, resolved):
        classes = [self.legendary_classes[card_id] for card_id, score in resolved if card_id and score >= .90
                   and self.legendary_classes[card_id] and "NEUTRAL" not in self.legendary_classes[card_id]]
        shared = set.intersection(*classes) if classes else set()
        return shared.pop() if len(shared) == 1 else None

    def _match_dimmed_body(self, variants, hero):
        if not hero:
            return None, 0
        observed = {_normalized("".join(lines)) for lines in variants}
        observed = [(text, _bigrams(text)) for text in observed if 15 <= len(text) <= 120]
        ranking = []
        for card, _, body, grams in self.legendaries.body_index:
            if not self.legendaries._context(card, hero, None):
                continue
            votes = sorted((_body_score(body, text) for text, fragment in observed if not grams.isdisjoint(fragment)), reverse=True)
            if votes:
                ranking.append((votes[0], votes[1] if len(votes) > 1 else 0, card["id"]))
        ranking.sort(reverse=True)
        if ranking:
            best, second, card_id = ranking[0]
            competitor = ranking[1][0] if len(ranking) > 1 else 0
            if best >= .90 and second >= .84 and best - competitor >= .16:
                return card_id, best
        return None, 0

    def _legendary(self, image, gems, units, class_name, explicit, deadline):
        original = image
        gems, centers = _refine_legendary_marks(image, gems, units)
        if centers and units[1] <= 1.20 * image.height:
            units = _units(gems, image.height)
        if units[1] > image.height * 1.20:
            image = ImageEnhance.Brightness(image).enhance(1.45)
        labels = {"group": _group_tiles(image, gems, units), "hud": _legendary_hud(image, gems, units)}
        for column, gem in enumerate(gems):
            labels[f"card{column}-0"] = _banner_variants(image, gem, quick=True, units=units)
            labels[f"body{column}"] = _body_variants(image, gem, quick=True, units=units)
        labels["frames"] = _frame_variants(image, gems, units)
        groups = _read_groups(labels, timeout=3, deadline=deadline)
        hero, count, standard_prompt = _hud_state(groups.get("hud", {}))
        if not _group_prompt(groups.get("group", {})) and not (explicit and class_name and count == 0 and standard_prompt):
            return None
        hero_context = hero or class_name
        resolved = [self.legendaries._resolve_offer(groups, column, hero_context) for column in range(3)]
        seeded_hero = hero_context or self._infer_hero(resolved)
        if hero_context is None and seeded_hero:
            hero_context = seeded_hero
            resolved = [self.legendaries._resolve_offer(groups, column, hero_context) for column in range(3)]
        pending = [column for column, (card, score) in enumerate(resolved) if not card or score < .84]
        if pending and hero_context:
            extra_bodies = {f"dimmed{column}": _dimmed_body_tiles(original, gems[column], units) for column in pending}
            evidence = _read_groups(extra_bodies, timeout=2, deadline=deadline)
            for column in pending:
                confirmed = self._match_dimmed_body(evidence.get(f"dimmed{column}", {}).values(), hero_context)
                if confirmed[0]:
                    resolved[column] = confirmed
        for column, (card_id, score) in enumerate(resolved):
            if card_id and score >= .84:
                continue
            if deadline is not None and time.monotonic() >= deadline:
                return None
            gem = gems[column]
            tiles = list(_banner_variants(image, gem, units=units).items())
            extra = {f"card{column}-full-{offset}": dict(tiles[offset:offset + 29])
                     for offset in range(0, len(tiles), 29)}
            extra[f"body{column}-detail"] = _body_variants(image, gem, units=units)
            groups.update(_read_groups(extra, timeout=3, deadline=deadline))
            resolved[column] = self.legendaries._resolve_offer(groups, column, hero_context)
        ids = [card for card, _ in resolved]
        if None in ids or len(set(ids)) != 3 or sum(score >= .84 for _, score in resolved) < 2:
            return None
        if hero_context is None:
            hero_context = self._infer_hero(resolved)
        width, height = units
        if centers:
            anchors = [(round(center), round(gem.y - .057 * height)) for center, gem in zip(centers, gems)]
            half_card = (centers[-1] - centers[0]) * .235
            hitboxes = [_clipped((center - half_card, top, center + half_card, gem.y + .322 * height), image)
                        for (center, top), gem in zip(anchors, gems)]
        else:
            anchors = _anchors(gems, image.height)
            hitboxes = [_clipped((gem.x - .030 * width, gem.y - .032 * height,
                                  gem.x + .208 * width, gem.y + .322 * height), image) for gem in gems]
        result = {"stage": "legendary", "ids": ids, "anchors": anchors, "hitboxes": hitboxes}
        if hero_context:
            result["hero"] = hero_context
        return result

    def recognize(self, image, class_name=None, *, stage=None, deadline=None):
        if deadline is not None and time.monotonic() >= deadline:
            return None
        if stage in (None, "hero"):
            frames = self._portrait_layout(image)
            if frames is not None:
                hero = self._hero(image, frames, deadline)
                if hero is not None:
                    return hero
        if stage in (None, "legendary"):
            layout = self._group_geometry(image)
            if layout is not None:
                gems, units = layout
                return self._legendary(image, gems, units, class_name, stage == "legendary", deadline)
        return None
