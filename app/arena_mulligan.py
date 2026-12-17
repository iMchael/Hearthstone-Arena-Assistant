"""Evaluate the whole visible Arena opening hand through turn four."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from math import comb, tanh
import re
from time import perf_counter

from arena_battle_strategy import visible_card_effect
from arena_deck_strategy import _roles


_TURN_VALUE = (0.0, 2.8, 4.2, 3.15, 2.55)
_COINS = frozenset({'GAME_005', 'ETC_COIN2'})
_SWEEP = re.compile(r'(?:消灭|变形|对)(?:所有|全部|每个)[^。；]{0,25}(?:随从|敌人|角色)')


@dataclass(frozen=True, slots=True)
class OpeningCard:
    index: int
    card_id: str
    entity_id: int | None
    name: str
    cost: int | None
    role: str
    quality: float
    attack: int | None = None
    health: int | None = None


def _number(value):
    return value if type(value) is int and value >= 0 else None


def _card(row, index, catalog):
    identifier = row.get('card_id') or row.get('id')
    definition = catalog.get(identifier, {})
    name = definition.get('name') or row.get('name') or '未识别卡牌'
    cost = _number(row.get('cost'))
    if cost is None:
        cost = _number(definition.get('cost'))
    if not definition or cost is None:
        return OpeningCard(index, identifier, row.get('entity_id'), name, cost, 'unknown', 0)
    kind = definition.get('type')
    attack, health = _number(definition.get('attack')), _number(definition.get('health'))
    if kind == 'MINION' and (attack is None or health is None):
        return OpeningCard(index, identifier, row.get('entity_id'), name, cost, 'unknown', 0)
    text = str(definition.get('text') or '').lstrip()
    tags = set(definition.get('tags') or ()) | set(definition.get('mechanics') or ())
    effect = visible_card_effect(definition)
    _, resource, removal, sweep, _, buff = _roles(definition)
    if kind == 'MINION' and attack is not None and health:
        if 'DORMANT' in tags or text.startswith('休眠'):
            role, quality = 'delayed', .40
        else:
            benchmark = 2 * max(1, cost) + 1
            quality = .82 + .32 * ((attack + health) / benchmark - 1) + .09 * (attack - cost)
            quality += .08 * len(tags & {'TAUNT', 'RUSH', 'DIVINE_SHIELD', 'REBORN'})
            quality += .07 if resource or buff or effect.role in {'summon', 'damage', 'destroy'} else 0
            if attack == 0:
                quality *= .68
            role, quality = 'body', max(.35, min(1.35, quality))
    elif kind == 'SPELL' and effect.role == 'summon' and effect.summon_body:
        role, quality = 'body', .81
    elif kind == 'WEAPON' and attack:
        role, quality = 'weapon', min(.70, .45 + .08 * attack)
    elif kind == 'SPELL' and (sweep or _SWEEP.search(text)):
        role, quality = 'sweep', .32
    elif kind == 'SPELL' and effect.role == 'damage' and effect.scope == 'face':
        role, quality = 'burn', 0
    elif kind == 'SPELL' and (effect.role in {'damage', 'destroy', 'transform', 'silence', 'splash'} or removal):
        role, quality = 'answer', .42 if cost <= 2 else .30
    elif kind == 'SPELL' and (effect.role == 'buff' or buff):
        role, quality = 'buff', .43
    elif effect.role == 'resource' or resource:
        role, quality = 'resource', .20
    else:
        role, quality = 'other', 0
    return OpeningCard(index, identifier, row.get('entity_id'), name, cost, role, quality, attack, health)


def _mask_rows(choices, mask):
    return tuple(row for index, row in enumerate(choices) if mask & (1 << index))


def _plan_curves(offered):
    """Return an exact scheduler for each of at most sixteen kept subsets."""
    groups = {mask: _mask_rows(offered, mask) for mask in range(1 << len(offered))}
    groups = {mask: rows for mask, rows in groups.items()
              if all(row.quality > 0 and row.cost is not None and row.cost <= 4 for row in rows)}

    @lru_cache(maxsize=None)
    def sequence(turn, remaining, body_seen, coin):
        if turn == 5:
            return -2.5 * remaining.bit_count(), ()
        best = float('-inf'), ()
        placed = remaining
        while True:
            rows = groups.get(placed)
            if rows is not None:
                cost = sum(row.cost for row in rows)
                use_coin = cost == turn + 1 and coin
                if cost <= turn or use_coin:
                    bodies = tuple(row for row in rows if row.role == 'body')
                    if body_seen or bodies or all(row.role != 'buff' for row in rows):
                        rest, future = sequence(turn + 1, remaining ^ placed, body_seen or bool(bodies), coin and not use_coin)
                        board_cost = sum(row.cost for row in bodies)
                        if bodies:
                            quality = max(row.quality for row in bodies)
                            filled = min(1.0, max(.45, board_cost / turn))
                            value = _TURN_VALUE[turn] * filled * quality + .42 * (len(bodies) - 1)
                        else:
                            value = 0.0
                        for row in rows:
                            if row.role != 'body':
                                useful = turn >= 2 or row.role in {'weapon', 'delayed'}
                                value += _TURN_VALUE[turn] * row.quality * (.68 if useful else .40)
                        if use_coin:
                            next_rows = groups.get(remaining ^ placed, ())
                            consecutive_twos = turn == 1 and any(row.cost == 2 for row in bodies) and any(
                                row.role == 'body' and row.cost == 2 for row in next_rows)
                            value -= .20 if consecutive_twos else .70
                        score = value + rest
                        if score > best[0] + 1e-9:
                            ordered = tuple(sorted(rows, key=lambda row: row.role != 'body'))
                            best = score, ((turn, ordered, bool(use_coin)), *future)
            if not placed:
                return best
            placed = (placed - 1) & remaining

    return sequence


def _deck_pool(deck, offered, catalog):
    if isinstance(deck, Mapping):
        copies = Counter({identifier: count for identifier, count in deck.items() if type(count) is int and 0 < count <= 40})
    else:
        copies = Counter(identifier for identifier in (deck or ()) if isinstance(identifier, str))
    exposed = Counter(row.card_id for row in offered)
    size = copies.total()
    if not len(offered) + 4 <= size <= 45 or not exposed <= copies:
        return None
    outside = copies - exposed
    definitions = {identifier: _card({'card_id': identifier}, 0, catalog) for identifier in outside}
    if any(row.role == 'unknown' for row in definitions.values()):
        return None
    return outside, definitions


def _misses(size, hits, pulls):
    pulls = min(size, pulls)
    return comb(size - hits, pulls) / comb(size, pulls) if size - hits >= pulls else 0.0


def _draw_opportunity(pool, replaced, turn):
    if pool is None:
        return None
    outside, definitions = pool
    hits = sum(outside[identifier] for identifier, row in definitions.items() if row.role == 'body' and row.cost <= turn)
    returned = sum(row.role == 'body' and row.cost <= turn for row in replaced)
    # Replacements are drawn while the initial offers are set aside. Thrown
    # cards return afterwards and can be drawn naturally.
    size = outside.total()
    return 1 - _misses(size, hits, len(replaced)) * _misses(size, hits + returned, turn)


def _rank(offered, pool, coin):
    schedule = _plan_curves(offered)
    scores = []
    for mask in range(1 << len(offered)):
        keep = _mask_rows(offered, mask)
        replace_rows = tuple(row for row in offered if row not in keep)
        score, curve = schedule(1, mask, False, coin is True)
        score -= .66 * len(keep)
        first_bodies = {row.index: turn for turn, rows, _ in curve for row in rows if row.role == 'body'}
        early = min(first_bodies.values(), default=5)
        for cost, copies in Counter(row.cost for row in keep).items():
            if copies < 2:
                continue
            rows = [row for row in keep if row.cost == cost]
            compact = coin and cost == 2 and {first_bodies.get(row.index) for row in rows} >= {1, 2}
            score -= (.20 if compact else 1.55) * (copies - 1)
        for row in keep:
            if row.cost == 4 and early > 2:
                score -= 2.05
            elif row.cost == 3 and early > 2:
                score -= .86
            if row.role in {'resource', 'sweep'}:
                score -= .80
        if pool:
            score += sum(.46 * _TURN_VALUE[turn] * _draw_opportunity(pool, replace_rows, turn)
                         for turn in (1, 2, 3) if turn not in first_bodies.values())
        else:
            score += .27 * len(replace_rows)
        scores.append((score, mask, curve))
    return scores


def _reason(row, keep, planned, chosen, pool):
    if keep:
        turn, coin = planned[row.index]
        timing = '可借幸运币' if coin else '可'
        first = f'第 {turn} 回合{timing}'
        if row.role == 'body':
            stats = f'{row.attack}/{row.health} 随从' if row.attack is not None and row.health else '场面'
            return f'{first}部署{stats}，补上起手曲线。'
        if row.role in {'answer', 'weapon'}:
            return f'{first}用于早期交换。有可处理的目标时再用。'
        if row.role == 'buff':
            return f'{first}强化已铺的随从，先确认场上有目标。'
        if row.role == 'sweep':
            return f'{first}留作清场备用，先确认敌我场面。'
        if row.role == 'delayed':
            return f'{first}安排休眠随从，场面贡献要等到觉醒。'
        return f'{first}补充后续资源，适合接在已有节奏之后。'
    if row.role == 'sweep':
        return f'{row.cost} 费清场牌更适合应对已展开的场面，先找早期可用牌。'
    if row.role == 'burn':
        return '直伤主要用于压血，起手优先找可以争夺场面的牌。'
    if row.role == 'resource':
        return '补牌适合有场面后使用，起手保留会少一个找节奏的机会。'
    if same := next((card for card in chosen if row.cost == card.cost and row.role == card.role == 'body'), None):
        return f'{row.cost} 费位已有{same.name}，换掉这张寻找其他费用的接续。'
    if row.cost is not None and row.cost >= 4:
        return f'{row.cost} 费的出手较晚，换掉以寻找前几回合能用的牌。'
    if row.role == 'delayed':
        return '休眠会推迟场面贡献，起手优先找可以及时参与交换的随从。'
    if row.role == 'buff':
        return '增益需要已有随从作为目标，先保证有随从可出。'
    if row.role in {'answer', 'weapon'}:
        return '这张牌要看对手场面才合算，起手优先找更稳定的节奏。'
    if pool and row.role == 'body':
        return '按当前牌组费用分布，换掉这张来寻找更连贯的前期曲线。'
    return '这张牌难接进当前的前四回合路线，换掉寻找更顺的开局。'


def recommend_mulligan(position, cards, *, deck=(), stats=(), mode='arena', class_name=None):
    """Recommend keeps only for a complete, local 3/4-card opening hand.

    Draft and deck play statistics accepted at the integration boundary are
    distinct from measured mulligan keep rates.
    """
    started = perf_counter()
    incoming = position.get('mulligan')
    alternate = position.get('choice')
    if not isinstance(incoming, Mapping) and isinstance(alternate, Mapping) and alternate.get('kind') == 'mulligan':
        incoming = alternate
    prompt = incoming if isinstance(incoming, Mapping) and incoming.get('kind') in {None, 'mulligan'} else {}
    catalog = cards if isinstance(cards, Mapping) else {row['id']: row for row in cards}
    rows = tuple(row for row in prompt.get('options') or () if isinstance(row, Mapping)
                 and (row.get('card_id') or row.get('id')) not in _COINS)
    offered = tuple(_card(row, index, catalog) for index, row in enumerate(rows))
    coin = prompt.get('coin') if isinstance(prompt.get('coin'), bool) else None
    first = prompt.get('going_first') if isinstance(prompt.get('going_first'), bool) else None
    if coin is not None and first is not None and coin == first:
        coin, first = None, None
    if coin is None and first is not None:
        coin = not first
    if first is None and coin is not None:
        first = not coin
    result = {'status': 'mulligan', 'strategy_cue': None, 'summary': '等待炉石同步完整起手手牌。',
              'coin': coin, 'going_first': first, 'deck_source': None, 'score_label': '模型保留建议分',
              'choice_rows': [], 'curve': [], 'actions': [], 'next_turn': [], 'benefits': {}, 'elapsed_ms': 0.0}
    if len(offered) not in {3, 4} or any(row.role == 'unknown' for row in offered):
        result['choice_rows'] = [{'choice_index': row.index, 'card_id': row.card_id, 'name': row.name, 'cost': row.cost,
                                  'recommended': None, 'keep_score': None, 'reason': '起手手牌待核对。'} for row in offered]
        result['elapsed_ms'] = round((perf_counter() - started) * 1000, 2)
        return result

    pool = _deck_pool(deck, offered, catalog)
    scores = _rank(offered, pool, coin)
    _, kept_mask, curve = max(scores, key=lambda line: (line[0], -line[1].bit_count(), -line[1]))
    kept = _mask_rows(offered, kept_mask)
    replaced = tuple(row for row in offered if row not in kept)
    planned = {row.index: (turn, use_coin) for turn, played, use_coin in curve for row in played}
    for row in offered:
        kept_here = bool(kept_mask & (1 << row.index))
        keep_best = max(score for score, mask, _ in scores if mask & (1 << row.index))
        swap_best = max(score for score, mask, _ in scores if not mask & (1 << row.index))
        keep_score = round(50 + 45 * tanh((keep_best - swap_best) / 4))
        keep_score = max(51, keep_score) if kept_here else min(49, keep_score)
        reason = _reason(row, kept_here, planned, kept, pool)
        result['choice_rows'].append({'choice_index': row.index, 'card_id': row.card_id, 'entity_id': row.entity_id,
                                      'name': row.name, 'cost': row.cost, 'recommended': kept_here,
                                      'keep_score': keep_score, 'reason': reason})
        if not kept_here:
            result['actions'].append({'kind': 'mulligan', 'choice_index': row.index, 'card_id': row.card_id,
                                      'label': f'换掉{row.name}', 'reason': reason})
    for turn, played, used in curve:
        body = any(row.role == 'body' for row in played)
        chance = _draw_opportunity(pool, replaced, turn) if not body else None
        result['curve'].append({'turn': turn, 'mana_available': turn + used, 'mana_spent': sum(row.cost for row in played),
                                'uses_coin': used, 'coverage': 'body' if body else 'conditional' if played else 'open',
                                'cards': [{'card_id': row.card_id, 'name': row.name, 'cost': row.cost, 'role': row.role}
                                          for row in played], 'draw_match_pct': round(100 * chance) if chance is not None else None})
    keep_names = '、'.join(row.name for row in kept)
    replace_names = '、'.join(row.name for row in replaced)
    if kept and replaced:
        summary = f'建议保留{keep_names}，换掉{replace_names}。'
        cue = '保留起手节奏，补齐费用曲线'
    elif kept:
        summary, cue = '这手可以全部保留，按费用依次出牌。', '保留整手，按费用出牌'
    else:
        summary, cue = '建议全部换掉，优先寻找低费站场牌。', '换掉全手，找低费站场牌'
    result.update(summary=summary, strategy_cue=cue, deck_source='verified' if pool else 'opening_only',
                  elapsed_ms=round((perf_counter() - started) * 1000, 2))
    return result
