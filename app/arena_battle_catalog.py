"""Offline names for playable cards and tokens outside the draft catalog."""

import gzip
import json
from functools import lru_cache
from pathlib import Path


PACKAGED_LABELS = Path(__file__).resolve().parent / 'data' / 'battle-card-labels.json.gz'
PLAYABLE_TYPES = {'MINION', 'SPELL', 'WEAPON', 'HERO', 'HERO_POWER', 'LOCATION'}


@lru_cache(maxsize=1)
def _supplement():
    try:
        with gzip.open(PACKAGED_LABELS, 'rt', encoding='utf-8') as resource:
            rows = json.load(resource)
        catalog = []
        for identifier, name, kind, cost, dbf_id, *extra in rows:
            details = extra[0] if extra else {}
            catalog.append({'id': identifier, 'name': name, 'type': kind, 'cost': cost, 'dbf_id': dbf_id, **details})
        return tuple(catalog)
    except (OSError, ValueError, TypeError):
        return ()


def complete_battle_catalog(cards):
    # The curated draft catalog remains authoritative for IDs shared by both.
    return (*_supplement(), *cards)


def build_labels(registry, output, draft_ids):
    from arena_data import _text

    cards = json.loads(Path(registry).read_bytes())
    rows = []
    for card in cards:
        if (card.get('type') not in PLAYABLE_TYPES or not card.get('id') or card['id'] in draft_ids
                or not str(card.get('name') or '').strip()):
            continue
        details = {key: card[key] for key in ('attack', 'health', 'durability', 'rarity') if key in card}
        if rules := _text(card.get('collectionText') or card.get('text')):
            details['text'] = rules
        rows.append((card['id'], card['name'].strip(), card['type'], card.get('cost'), card.get('dbfId'), details))
    rows.sort(key=lambda row: row[0])
    Path(output).write_bytes(gzip.compress(json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode('utf-8'),
                                           compresslevel=9, mtime=0))
    return len(rows)
