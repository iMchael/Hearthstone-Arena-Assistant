"""Compare confirmed opponent cards with public Standard and Wild deck examples."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


PACKAGED = Path(__file__).resolve().parent / 'data' / 'ranked-meta.json'
CACHE_NAME = 'ranked-meta-cache.json'
MAX_AGE_DAYS = 14
FORMAT_LABELS = {'standard': '标准排位', 'wild': '狂野排位'}
CLASS_ORDER = ('WARRIOR', 'SHAMAN', 'ROGUE', 'PALADIN', 'HUNTER', 'DRUID', 'WARLOCK', 'MAGE', 'PRIEST',
               'DEMONHUNTER', 'DEATHKNIGHT')
_RANKED_MODES = {'standard': 'standard', 'ranked_standard': 'standard',
                 'wild': 'wild', 'ranked_wild': 'wild'}
_HERO_CLASSES = {str(index).zfill(2): name for index, name in enumerate(CLASS_ORDER, 1)}
_PREFIXES = ('CORE_', 'VAN_', 'WON_')
_REPRINT_FIELDS = ('type', 'classes', 'cost', 'attack', 'health', 'durability', 'mechanics', 'races', 'spell_school')
_ALLOWED_HOST = 'hsmonk.com'
_CN_TZ = timezone(timedelta(hours=8))


def _cn_today():
    return datetime.now(_CN_TZ).date()


def _value(event, field, default=None):
    return event.get(field, default) if isinstance(event, Mapping) else getattr(event, field, default)


def hero_class_for_ranked(card_id):
    if match := re.match(r'^HERO_(\d{2})(?!\d)', str(card_id or ''), re.I):
        return _HERO_CLASSES.get(match[1])
    return None


def _same_print(left, right):
    if not left.get('name') or left['name'] != right.get('name') or not left.get('type'):
        return False
    return (str(left.get('text') or '') == str(right.get('text') or '')
            and all(left.get(field) == right.get(field) for field in _REPRINT_FIELDS))


def _canon_table(cards):
    canonical = {key.casefold(): key for key in cards}
    for key, card in cards.items():
        for prefix in _PREFIXES:
            if key.startswith(prefix):
                origin_id = key[len(prefix):]
                if origin_id in cards and _same_print(card, cards[origin_id]):
                    canonical[key.casefold()] = origin_id
                break
    return canonical


def _date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _updated_at(value, day):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            local = parsed.astimezone(_CN_TZ)
            if local.date() == day:
                return local
    except (TypeError, ValueError):
        pass
    return datetime.combine(day, datetime.min.time(), tzinfo=_CN_TZ)


def _site_url(value, prefix):
    if not isinstance(value, str):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme == 'https' and parts.netloc == _ALLOWED_HOST and parts.path.startswith(prefix)


def _read(path):
    try:
        if path.stat().st_size > 3_000_000:
            return {}
        source = json.loads(path.read_text(encoding='utf-8-sig'))
        if isinstance(source, dict) and source.get('schema') == 1 and isinstance(source.get('formats'), dict):
            return source['formats']
    except (OSError, TypeError, ValueError):
        pass
    return {}


class RankedMeta:
    """Load once for a battle watcher. Inference uses only visible log evidence."""

    def __init__(self, cards, *, path=None, cache_dir=None):
        self.cards = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards}
        self.canonical = _canon_table(self.cards)
        seed = _read(Path(path) if path is not None else PACKAGED)
        cached = _read(Path(cache_dir) / CACHE_NAME) if cache_dir is not None else {}
        self.formats = {}
        for mode in FORMAT_LABELS:
            candidates = [record for source in (seed, cached) if (record := self._format(source.get(mode), mode))]
            if candidates:
                self.formats[mode] = max(candidates, key=lambda value: value['updated_at'])

    def _card_key(self, value):
        return self.canonical.get(value.casefold(), value.upper())

    def _format(self, raw, mode):
        if not isinstance(raw, dict) or not _site_url(raw.get('source_url'), '/decks'):
            return None
        source_path = urlsplit(raw['source_url']).path.rstrip('/')
        if source_path != ('/decks/wild' if mode == 'wild' else '/decks'):
            return None
        stamp = _date(raw.get('observed_date'))
        decks = raw.get('decks')
        samples = defaultdict(lambda: defaultdict(list))
        if not stamp or not isinstance(decks, list) or len(decks) > 600:
            return None
        for row in decks:
            if not isinstance(row, dict):
                continue
            archetype, class_name, name, url, cards = (row.get(k) for k in ('archetype', 'class_name', 'name', 'url', 'cards'))
            if (class_name not in CLASS_ORDER or not isinstance(archetype, str) or not re.fullmatch(r'[a-z0-9-]{1,90}', archetype)
                    or not isinstance(name, str) or not 1 <= len(name) <= 90 or not _site_url(url, '/decks/')
                    or not isinstance(cards, list) or not 30 <= len(cards) <= 40
                    or any(not isinstance(card, str) or not card or len(card) > 40 for card in cards)):
                continue
            counts = Counter(self._card_key(card) for card in cards)
            samples[class_name][archetype].append({'name': name, 'url': url, 'counts': counts, 'archetype': archetype})
        if not samples:
            return None
        return {'stamp': stamp, 'updated_at': _updated_at(raw.get('updated_at'), stamp),
                'source': 'HSMonk · Firestone', 'source_url': raw['source_url'],
                'rank': raw.get('rank') or 'all', 'window_days': raw.get('window_days') or 7,
                'samples': {cls: dict(grouped) for cls, grouped in samples.items()}}

    def _observed_cards(self, state):
        local = _value(state, 'local_player')
        if local not in (1, 2):
            return Counter()
        entities = {}
        for event in (*(_value(state, 'plays', ()) or ()), *(_value(state, 'reveals', ()) or ())):
            card, entity = _value(event, 'card_id'), _value(event, 'entity_id')
            if (_value(event, 'player') != 3 - local or _value(event, 'origin') != 'deck'
                    or type(entity) is not int or entity <= 0 or not isinstance(card, str) or not card):
                continue
            original = _value(event, 'original_card_id')
            if isinstance(original, str) and original and self._card_key(original) != self._card_key(card):
                continue
            key = self._card_key(card)
            entities[entity] = key if entity not in entities or entities[entity] == key else None
        return Counter(card_id for card_id in entities.values() if card_id)

    def infer(self, state, *, class_name=None, today=None):
        battle_mode = _value(state, 'mode')
        mode = _RANKED_MODES.get(_value(state, 'format') if battle_mode == 'ranked' else battle_mode)
        class_name = (class_name or _value(state, 'opponent_class') or
                      hero_class_for_ranked(_value(state, 'opponent_hero')))
        model = {'status': 'unsupported', 'mode': mode, 'mode_label': FORMAT_LABELS.get(mode, ''),
                 'class_name': class_name, 'source': '', 'source_url': '', 'observed_date': None,
                 'observed_count': 0, 'distinct_count': 0, 'candidates': [], 'best': None}
        if not mode:
            return model
        confirmed = self._observed_cards(state)
        model.update(observed_count=sum(confirmed.values()), distinct_count=len(confirmed))
        reference = self.formats.get(mode)
        if reference is None:
            return dict(model, status='unavailable')
        stamp = reference['stamp']
        model.update(source=reference['source'], source_url=reference['source_url'], observed_date=stamp.isoformat(),
                     updated_at=reference['updated_at'].isoformat(), rank=reference['rank'],
                     window_days=reference['window_days'])
        if not 0 <= ((today or _cn_today()) - stamp).days <= MAX_AGE_DAYS:
            return dict(model, status='stale')
        if class_name not in CLASS_ORDER or len(confirmed) < 2:
            return dict(model, status='waiting')
        archetypes = reference['samples'].get(class_name, {})
        if not archetypes:
            return dict(model, status='unknown')
        prevalence = Counter(card for variants in archetypes.values() for card in
                             set().union(*(variant['counts'] for variant in variants)))
        candidates = []
        for archetype, variants in archetypes.items():
            compared = []
            for variant in variants:
                hits = confirmed & variant['counts']
                if not hits:
                    continue
                score = sum(1 + 1 / prevalence[k] for k in hits)
                missing_copies = sum((confirmed - variant['counts']).values())
                compared.append((len(hits), round(score, 6), -missing_copies, variant['url'], hits, variant['name']))
            if not compared:
                continue
            count, score, copy_fit, url, hits, name = max(compared, key=lambda row: row[:4])
            specific = sorted(k for k in hits if prevalence[k] == 1)
            candidates.append((count, score, copy_fit, archetype, {
                'name': name, 'url': url, 'archetype': archetype, 'matched_ids': sorted(hits), 'matched_count': count,
                'specific_ids': specific, 'missing_copies': -copy_fit,
                'matched_names': [self.cards.get(card, {}).get('name') or card for card in sorted(hits)],
            }))
        candidates.sort(key=lambda row: (-row[0], -row[1], -row[2], row[3]))
        limit = [row[-1] for row in candidates[:3] if row[0] >= 2]
        if not limit:
            return dict(model, status='unknown')
        count, score, copy_fit, _, result = candidates[0]
        runner = candidates[1] if len(candidates) > 1 else None
        # A plausible match needs a signature card and enough contrasting examples.
        if (len(archetypes) >= 2 and count >= 3 and count * 4 >= len(confirmed) * 3 and -copy_fit <= 1
                and result['specific_ids'] and (runner is None or (count > runner[0] and score - runner[1] >= 1))):
            return dict(model, status='likely', candidates=limit, best=result)
        return dict(model, status='ambiguous', candidates=limit)
