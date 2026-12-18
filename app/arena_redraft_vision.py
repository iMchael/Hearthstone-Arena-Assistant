"""Read the Underground deck editor without deriving edits from mouse input."""

from collections import Counter
from difflib import SequenceMatcher
import re
from statistics import median
import time
import unicodedata

from PIL import ImageOps

from arena_vision import (_binary_fill, _crop, _deck_groups, _deck_layout, _deck_rows, _glyph_variant, _quantity,
                          _read_groups, _redraft_deck_rows, _strings, _strip_quantity)


_COUNT = re.compile(r'(?<!\d)([234]\d)\s*/\s*30(?!\d)')
_FAINT_SLASH = re.compile(r"(?<!\d)(3\d)\s*[,.'’/]{0,2}\s*30(?!\d)")
_REMOVE = '从你的套牌中弃掉5张牌'
_TOGGLE = '点击卡牌即可将卡牌加入或移出你的套牌'


def _editor_left(image, estimate):
    # The editor can move the deck column by more than a tenth of the
    # window height relative to the pick screen. Center the footer and name
    # crops on the longest regular column of mana gems in a small preview.
    h = image.height
    preview = image.resize((round(image.width * 400 / h), 400))
    positions = [estimate + i * .012 * h for i in range(-16, 17)]
    samples = [(len(_deck_rows(preview, x * 400 / h)), x) for x in positions
               if image.width / 2 < x < image.width - .22 * h]
    best = max((n for n, _ in samples), default=0)
    if best < 4:
        return estimate
    return median(x for n, x in samples if n == best)


def _editor_labels(image, left):
    w, h = image.size
    ranges = {
        'title': (.5 * w - .38 * h, .005 * h, .5 * w + .20 * h, .095 * h),
        'caption-high': (.5 * w - .54 * h, .075 * h, .5 * w + .19 * h, .156 * h),
        'caption-middle': (.5 * w - .49 * h, .152 * h, .5 * w + .21 * h, .258 * h),
        'caption-low': (.5 * w - .51 * h, .702 * h, .5 * w + .31 * h, .830 * h),
        'count-tight': (left + .012 * h, .927 * h, left + .153 * h, .984 * h),
        'count-wide': (left - .046 * h, .922 * h, left + .227 * h, .995 * h),
        'count-digits': (left + .015 * h, .935 * h, left + .146 * h, .964 * h),
    }
    tiles = {}
    for key, rect in ranges.items():
        original = _crop(image, *rect)
        tiles[f'{key}-raw'] = original
        tiles[f'{key}-contrast'] = (_glyph_variant(original) if key.startswith('count') else
                                    ImageOps.invert(ImageOps.autocontrast(ImageOps.grayscale(original))))
        if key.startswith('count'):
            tiles[f'{key}-white'] = _binary_fill(original, 115, 37)
    return tiles


def _edit_state(readings, pool_size):
    captions = {word.replace('片卑', '牌') for key, values in readings.items()
                if key.startswith('caption') for word in _strings(values)}
    titles = {word.replace('片卑', '牌') for key, values in readings.items()
              if key.startswith('title') for word in _strings(values)}
    is_title = any('编辑套牌' in word or 'edityourdeck' in word for word in titles)
    active = any(re.search('从你的套牌中弃掉[1-5]张牌', word) or _TOGGLE in word
                 or 'clickcardstoaddorremovefromyourdeck' in word or re.search('remove[1-5]cards?fromyourdeck', word)
                 for word in captions)
    if not active and is_title:
        active = any(('套牌' in word and any(token in word for token in ('弃掉', '移出', '加入')) and
                      max(SequenceMatcher(None, word, target, autojunk=False).ratio() for target in (_REMOVE, _TOGGLE)) >= .70)
                     for word in captions)
    limits = min(pool_size or 40, 40)
    counts = Counter(int(match[1]) for key, values in readings.items() if key.startswith('count')
                     for value in values if (match := _COUNT.search(unicodedata.normalize('NFKC', value)))
                     and 20 <= int(match[1]) <= limits)
    if active and not counts:
        # At 720p the slash often becomes a quote or disappears. Require
        # agreement in distinct footer crops, never infer the count from text.
        votes = Counter()
        for key, values in readings.items():
            if key.startswith('count'):
                votes.update({int(match[1]) for value in values
                              if (match := _FAINT_SLASH.search(unicodedata.normalize('NFKC', value)))
                              and int(match[1]) <= limits})
        if len(votes) == 1 and votes.total() >= 2:
            counts = votes
    count = next(iter(counts)) if len(counts) == 1 else None
    if not active and not (is_title and count and count > 30 and counts[count] >= 2):
        return False, None
    return True, count


def _visible_rows(image, reader, left, positions, pool, deadline):
    groups = _read_groups(_deck_groups(image, left, positions[:23]), timeout=2.0, deadline=deadline)
    readings = {key: lines for group in groups.values() for key, lines in group.items()}
    rows = []
    for ix in range(min(len(positions), 23)):
        titles = [readings.get(f'deck{ix}-{style}', ()) for style in range(10)]
        badges = [readings.get(f'quantity{ix}-{style}', ()) for style in range(2)]
        copies = _quantity(titles, badges)
        names = [[_strip_quantity(line) for line in lines] for lines in titles]
        matches = [card for lines in names for label in _strings(lines, card_title=True)
                   for card in reader.index.get(label, ()) if not pool or card['id'] in pool]
        card = reader._prefer(matches)
        rows.append((card, copies) if card and (not pool or copies <= pool[card]) else None)
    return tuple(rows)


def _removed_rows(before, after, delta):
    # Deleting a row shifts the next one up; decrementing a stack leaves
    # the row in place. Require two matching anchors before and after the
    # changes so a scroll, a cropped edge, or a single OCR hole isn't a cut.
    if not 1 <= delta <= 5 or abs(len(before) - len(after)) > delta:
        return None
    retained = {row[0] for row in after if row}
    removed = []
    stable = j = 0
    for old in before:
        if j >= len(after):
            break
        new = after[j]
        if old == new or old is None or new is None:
            stable += bool(old and new)
            j += 1
            continue
        if not removed and stable < 2:
            return None
        card, quantity = old
        if card == new[0]:
            quantity -= new[1]
            j += 1
        elif card in retained:
            return None
        if quantity <= 0 or len(removed) + quantity > delta:
            return None
        removed.extend([card] * quantity)
        stable = 0
    return tuple(removed) if len(removed) == delta and stable >= 2 else None


def _remove_one(before, after):
    removed = _removed_rows(before, after, 1)
    return removed[0] if removed else None


def _observe_rows(reader, pool, count, rows, exact_cut):
    previous = getattr(reader, '_redraft_editor_rows', None)
    pool_key = tuple(sorted(pool.items()))
    if previous is not None and previous[0] != pool_key:
        previous = None
    confirmed, pending = exact_cut, None
    if confirmed is None and previous is not None and pool:
        _, previous_count, old_rows, old_confirmed, old_pending = previous
        if count == previous_count:
            confirmed = old_confirmed
            if _row_support(old_rows, rows):
                confirmed = confirmed if confirmed is not None else old_pending
        elif old_confirmed is not None or old_pending is not None:
            cutting = count < previous_count
            before, after = (old_rows, rows) if cutting else (rows, old_rows)
            changed = _removed_rows(before, after, abs(count - previous_count))
            if changed:
                # Two rapid clicks can arrive before the first confirmation
                # frame. Carry the proposal forward but keep it provisional.
                removed = Counter(old_confirmed if old_confirmed is not None else old_pending)
                if cutting:
                    removed.update(changed)
                else:
                    removed.subtract(changed)
                if Counter() <= removed <= pool and pool.total() - removed.total() == count:
                    pending = tuple(removed.elements())
        visible = Counter()
        for card, copies in filter(None, rows):
            visible[card] += copies
        if not visible <= pool - Counter(confirmed if confirmed is not None else pending):
            confirmed = pending = None
    reader._redraft_editor_rows = (pool_key, count, rows, confirmed, pending)
    return confirmed


def _row_support(left, right):
    return len(left) == len(right) and sum(first is not None and first == second for first, second in zip(left, right)) >= 6 and all(
        first is None or second is None or first == second for first, second in zip(left, right))


def recognize_editor(frame, reader, cut_pool, known_count):
    """Return scene verification and whichever deck evidence is legible."""
    if frame.height < 385 or not 1.35 <= frame.width / frame.height <= 3.75:
        return None
    deadline = time.monotonic() + 3.2
    frame = frame.convert('RGB')
    last = reader.last_draft
    left = last[1] if last and last[0] == frame.size else _deck_layout(frame)[2].x + frame.height * .370
    left = _editor_left(frame, left)
    readings = _read_groups({'editor': _editor_labels(frame, left)}, timeout=1.7, deadline=deadline)
    editing, count = _edit_state(readings.get('editor', {}), len(cut_pool))
    if not editing:
        return None
    report = {'redraft_edit': True}
    if count is None:
        return report
    report['deck_count'] = count
    pool = Counter(cut_pool)
    exact_cut = () if pool and count == pool.total() else None
    rows = _deck_rows(frame, left)
    if len(rows) < 3:
        left, rows = _redraft_deck_rows(frame, left)
    enough_time = time.monotonic() + .60 < deadline
    if rows and (enough_time or count != known_count):
        names = _visible_rows(frame, reader, left, rows, pool, deadline)
        visible = [card for card, copies in filter(None, names) for _ in range(copies)]
        if len(visible) <= count and (not pool or Counter(visible) <= pool):
            if visible:
                report['visible_deck'] = visible
            if len(visible) == count and None not in names:
                report['deck'] = visible
                if pool:
                    exact_cut = tuple((pool - Counter(visible)).elements())
        if any(names):
            exact_cut = _observe_rows(reader, pool, count, names, exact_cut)
    if exact_cut is not None:
        report['removed_deck'] = list(exact_cut)
    return report
