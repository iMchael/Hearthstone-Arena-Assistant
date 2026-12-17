"""Read the Underground deck editor without deriving edits from mouse input."""

from collections import Counter
from difflib import SequenceMatcher
import re
import time
import unicodedata

from PIL import ImageOps

from arena_vision import (_binary_fill, _crop, _deck_layout, _deck_rows, _glyph_variant, _quantity,
                          _read_groups, _redraft_deck_rows, _strings, _strip_quantity)


_COUNT = re.compile(r'(?<!\d)([234]\d)\s*/\s*30(?!\d)')
_REMOVE = '从你的套牌中弃掉5张牌'
_TOGGLE = '点击卡牌即可将卡牌加入或移出你的套牌'


def _editor_labels(image, left):
    w, h = image.size
    ranges = {
        'title': (.5 * w - .38 * h, .005 * h, .5 * w + .20 * h, .095 * h),
        'caption-high': (.5 * w - .54 * h, .075 * h, .5 * w + .19 * h, .156 * h),
        'caption-middle': (.5 * w - .49 * h, .152 * h, .5 * w + .21 * h, .258 * h),
        'caption-low': (.5 * w - .51 * h, .702 * h, .5 * w + .31 * h, .830 * h),
        'count-tight': (left + .012 * h, .927 * h, left + .153 * h, .984 * h),
        'count-wide': (left - .046 * h, .922 * h, left + .227 * h, .995 * h),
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
    captions = {word for key, values in readings.items() if key.startswith('caption') for word in _strings(values)}
    titles = {word for key, values in readings.items() if key.startswith('title') for word in _strings(values)}
    is_title = any('编辑套牌' in word or 'edityourdeck' in word for word in titles)
    active = any(_REMOVE in word or _TOGGLE in word or 'clickcardstoaddorremovefromyourdeck' in word
                 or 'remove5cardsfromyourdeck' in word for word in captions)
    if not active and is_title:
        active = any(('套牌' in word and any(token in word for token in ('弃掉', '移出', '加入')) and
                      max(SequenceMatcher(None, word, target, autojunk=False).ratio() for target in (_REMOVE, _TOGGLE)) >= .70)
                     for word in captions)
    limits = min(pool_size or 40, 40)
    counts = Counter(int(match[1]) for key, values in readings.items() if key.startswith('count')
                     for value in values if (match := _COUNT.search(unicodedata.normalize('NFKC', value)))
                     and 20 <= int(match[1]) <= limits)
    count = next(iter(counts)) if len(counts) == 1 else None
    if not active and not (is_title and count and count > 30 and counts[count] >= 2):
        return False, None
    return True, count


def _visible_rows(image, reader, left, positions, pool, deadline):
    h = image.height
    targets = {}
    for ix, (center, pitch) in enumerate(positions[:23]):
        top, bottom = center - pitch * .42, center + pitch * .42
        title = _crop(image, left + .037 * h, top, left + .220 * h, bottom)
        badge = _crop(image, left + .211 * h, top, left + .245 * h, bottom)
        targets[f'title{ix}-raw'] = title
        targets[f'title{ix}-glyph'] = _glyph_variant(title)
        targets[f'qty{ix}-raw'] = badge
        targets[f'qty{ix}-glyph'] = _binary_fill(badge, 140, 32)
    items = list(targets.items())
    groups = _read_groups({f'rows{offset}': dict(items[offset:offset + 36]) for offset in range(0, len(items), 36)},
                          timeout=1.65, deadline=deadline)
    readings = {key: lines for group in groups.values() for key, lines in group.items()}
    rows = []
    for ix in range(min(len(positions), 23)):
        titles = [readings.get(f'title{ix}-{style}', ()) for style in ('raw', 'glyph')]
        badges = [readings.get(f'qty{ix}-{style}', ()) for style in ('raw', 'glyph')]
        copies = _quantity(titles, badges)
        names = [[_strip_quantity(line) for line in lines] for lines in titles]
        if pool:
            matches = {card['id'] for lines in names for label in _strings(lines)
                       for card in reader.index.get(label, ()) if card['id'] in pool}
            card = next(iter(matches)) if len(matches) == 1 else None
        else:
            card, score = reader._match(names, None, deck=True)
            if score != 1:
                card = None
        rows.append((card, copies) if card and (not pool or copies <= pool[card]) else None)
    return tuple(rows)


def _remove_one(before, after):
    # Leave two stable rows on each side of the change to exclude scrolling and
    # rows entering/leaving the viewport at its edges.
    found = set()
    for ix in range(2, min(len(before), len(after)) - 2):
        if before[:ix] != after[:ix] or any(row is None for row in before[ix - 2:ix + 1]):
            continue
        card, quantity = before[ix]
        if quantity == 1:
            old_tail, new_tail = before[ix + 1:], after[ix:]
        elif after[ix] == (card, quantity - 1):
            old_tail, new_tail = before[ix + 1:], after[ix + 1:]
        else:
            continue
        shared = min(len(old_tail), len(new_tail))
        if (shared >= 2 and abs(len(old_tail) - len(new_tail)) <= 1 and None not in old_tail[:2]
                and old_tail[:shared] == new_tail[:shared]):
            found.add(card)
    return next(iter(found)) if len(found) == 1 else None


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
        elif old_confirmed is not None and abs(count - previous_count) == 1:
            once = _remove_one(old_rows, rows) if count < previous_count else _remove_one(rows, old_rows)
            if once:
                removed = Counter(old_confirmed)
                removed[once] += 1 if count < previous_count else -1
                if removed[once] >= 0 and removed <= pool and pool.total() - removed.total() == count:
                    pending = tuple(removed.elements())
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
