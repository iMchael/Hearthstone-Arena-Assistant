"""Record public minion deaths from the client's authoritative game stream."""

from collections import Counter
from dataclasses import dataclass
import re


_BLOCK = re.compile(r'^BLOCK_START\s+BlockType=([A-Z_]+)\b')


@dataclass(frozen=True)
class MinionDeath:
    card_id: str
    entity_id: int
    player: int
    turn: int
    origin: str = 'unknown'
    occurrence: int = 1


class GraveyardTracker:
    def __init__(self):
        self._blocks = []
        self._death_depth = 0
        self._events = []
        self._pending = {}
        self._occurrences = Counter()

    @property
    def deaths(self):
        return tuple(self._events)

    def consume_block(self, body):
        if body.startswith('BLOCK_START '):
            match = _BLOCK.match(body)
            death_block = bool(match and match[1] == 'DEATHS')
            self._blocks.append(death_block)
            self._death_depth += death_block
        elif body == 'BLOCK_END' and self._blocks:
            self._death_depth -= self._blocks.pop()

    def transition(self, entity_id, entity, to_zone, turn, *, from_zone=None):
        """Observe a zone mutation once, before the parser updates its entity."""
        before = entity.zone or from_zone
        if before == to_zone:
            return
        self._pending.pop(entity_id, None)
        if (not self._death_depth or before != 'PLAY' or to_zone != 'GRAVEYARD'
                or entity.owner not in {1, 2} or entity.card_type not in {'', 'INVALID', 'MINION'}):
            return
        self._occurrences[entity_id, turn] += 1
        occurrence = self._occurrences[entity_id, turn]
        if entity.card_type == 'MINION' and entity.card_id:
            self._append(entity_id, entity, entity.owner, turn, occurrence)
        else:
            # In a partial/reconnected stream, identity or type can follow
            # the transition. Resolve only while the same entity is still dead.
            self._pending[entity_id] = entity.owner, turn, occurrence

    def details(self, entity_id, entity):
        pending = self._pending.get(entity_id)
        if not pending or entity.zone != 'GRAVEYARD':
            return
        if entity.card_type == 'MINION' and entity.card_id:
            player, turn, occurrence = self._pending.pop(entity_id)
            self._append(entity_id, entity, player, turn, occurrence)
        elif entity.card_type not in {'', 'INVALID', 'MINION'}:
            del self._pending[entity_id]

    def _append(self, entity_id, entity, player, turn, occurrence):
        if entity.creator or (entity.transformed and entity.card_id != entity.original):
            origin = 'generated'
        else:
            origin = 'deck' if entity.initial_deck else 'unknown'
        self._events.append(MinionDeath(entity.card_id, entity_id, player, turn, origin, occurrence))


def merge_deaths(previous, current):
    """Merge historical and replayed deaths by match-scoped entity occurrence."""
    events = {}
    for event in (*previous, *current):
        key = (event.entity_id, event.turn, event.occurrence)
        old = events.setdefault(key, event)
        if (old.origin == 'unknown' and event.origin != 'unknown'
                and (old.card_id, old.player) == (event.card_id, event.player)):
            events[key] = event
    return tuple(sorted(events.values(), key=lambda event: event.turn))


def graveyard_model(deaths, local_player, cards):
    """Return death totals by card on each side, with localized public names."""
    if local_player not in {1, 2}:
        return {'own_graveyard': None, 'opponent_graveyard': None}
    catalog = cards if isinstance(cards, dict) else {card['id']: card for card in cards}
    by_player = {1: {}, 2: {}}
    for item in deaths:
        if item.player not in by_player:
            continue
        rows = by_player[item.player]
        card = catalog.get(item.card_id, {})
        row = rows.setdefault(item.card_id, {
            'id': item.card_id, 'card_id': item.card_id,
            'name': card.get('name') or card.get('name_en'),
            'name_en': card.get('name_en'), 'cost': card.get('cost'),
            'count': 0, 'generated_count': 0, 'origin': item.origin, 'turn': item.turn,
        })
        row['count'] += 1
        row['generated_count'] += item.origin == 'generated'
        row['turn'] = max(row['turn'], item.turn)
        if row['origin'] != item.origin:
            row['origin'] = 'mixed'
    sides = {player: sorted(rows.values(), key=lambda row: -row['turn']) for player, rows in by_player.items()}
    for row in (*sides[1], *sides[2]):
        if not row['name']:
            row['name'] = '未识别生成牌' if row['origin'] == 'generated' else '未辨认随从'
    return {'own_graveyard': sides[local_player], 'opponent_graveyard': sides[3 - local_player]}
