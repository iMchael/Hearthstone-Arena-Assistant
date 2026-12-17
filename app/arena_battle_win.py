"""Conservative win estimates from the public, live Arena position."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import exp

from arena_battle_threat import threat_profile


_BASIS = '按已知血量、护甲、场面、手牌数量和行动方估算。'
_PARTIAL = '已知血量与场面参与估算，缺少的手牌或回合信息会降低估算幅度。'


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _units(rows):
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return None
    living = []
    for row in rows:
        if not isinstance(row, Mapping):
            return None
        if row.get('dormant') or row.get('health') == 0:
            continue
        if _count(row.get('attack')) is None or _count(row.get('health')) is None:
            return None
        living.append(row)
    return tuple(living)


@dataclass(frozen=True, slots=True)
class _Side:
    health: int
    armor: int
    board: tuple
    hand: int | None
    mana: int | None

    @property
    def effective_health(self):
        return self.health + self.armor


def _side(position, prefix):
    hero = position.get(f'{prefix}_hero')
    board = _units(position.get(f'{prefix}_board'))
    if not isinstance(hero, Mapping) or board is None:
        return None
    health = _count(hero.get('health'))
    armor = _count(hero.get('armor', 0))
    if not health or armor is None:
        return None
    # The reader sets the board total to None when an empty scene is still being
    # assembled. Older position fixtures may omit the equivalent total entirely.
    board_key = f'{prefix}_board_attack'
    if not board and board_key in position and position[board_key] is None:
        return None
    mana_key = 'max_mana' if prefix == 'own' else 'opponent_max_mana'
    return _Side(health, armor, board, _count(position.get(f'{prefix}_hand_count')),
                 _count(position.get(mana_key)))


def _board_value(side, cards):
    value = 0.0
    for minion in side.board:
        attack, health = minion['attack'], minion['health']
        # Cap outliers with unknown bespoke effects. Keep the same evaluation
        # on both sides, including the currently visible buffs and damage.
        value += .85 + .86 * min(attack, 45) + .47 * min(health, 45)
        value += 1.45 * bool(minion.get('divine_shield'))
        value += .40 * bool(minion.get('taunt'))
        value += (.55 + .26 * min(8, attack)) * bool(minion.get('reborn'))
        value += .33 * min(12, attack) * bool(minion.get('windfury'))
        value += .21 * min(8, attack) * bool(minion.get('lifesteal'))
        if card := cards.get(minion.get('card_id')):
            engine = threat_profile(card, minion=minion, board=side.board, catalog=cards,
                                    hand_count=side.hand, mana=side.mana)
            value += .72 * min(7, engine.future_value)
    return value


def _health_value(side):
    # Losing a point in reach of burst is more important than losing a point
    # near full health. Armor counts toward survivability in either case.
    hp = side.effective_health
    return .36 * min(45, hp) + .70 * min(12, hp)


def _pressure_value(attacker, defender, active):
    attack = 0.0
    verified_ready = 0
    for minion in attacker.board:
        if minion.get('frozen'):
            continue
        amount = min(45, minion['attack'])
        attack += amount * (1.45 if minion.get('windfury') else 1)
        if active and minion.get('can_attack') is True and not minion.get('rush_only'):
            verified_ready += amount * min(4, _count(minion.get('attacks_remaining')) or 1)
    blockers = [row for row in defender.board if row.get('taunt') and not row.get('stealth')]
    protection = sum(row['health'] + 2 * bool(row.get('divine_shield')) for row in blockers)
    pressure = 7.8 * min(1.65, max(0.0, attack - .80 * protection) / defender.effective_health)
    # Readiness is only known on live client actions. Unseen responses or
    # secrets mean even an apparently lethal visible attack remains an estimate.
    if active and not blockers and verified_ready >= defender.effective_health:
        pressure += 8
    return pressure


def _hand_value(size):
    return 2.05 * min(5, size) + 1.05 * max(0, min(10, size) - 5)


def estimate_win(position, cards):
    """Estimate our win probability without consulting hidden hands or outcomes.

    The difference between both sides is placed on a logistic scale with fixed,
    inspectable weights. There is no outcome fitting in the live estimator.
    """
    position = position or {}
    own, opponent = _side(position, 'own'), _side(position, 'opponent')
    if own is None or opponent is None:
        return {'probability': None, 'basis': '等待双方血量与场面同步。', 'coverage': 'insufficient'}
    catalog = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards or ()}
    own_turn = position.get('own_turn')
    score = _health_value(own) - _health_value(opponent)
    score += _board_value(own, catalog) - _board_value(opponent, catalog)
    score += _pressure_value(own, opponent, own_turn is True) - _pressure_value(opponent, own, own_turn is False)

    partial = own.hand is None or opponent.hand is None or type(own_turn) is not bool
    if own.hand is not None and opponent.hand is not None:
        score += _hand_value(own.hand) - _hand_value(opponent.hand)
    if own.mana is not None and opponent.mana is not None:
        score += 1.05 * max(-4, min(4, own.mana - opponent.mana))
    if type(own_turn) is bool:
        remaining = _count(position.get('active_mana'))
        if remaining is None and own_turn:
            remaining = _count(position.get('mana'))
        score += (1 if own_turn else -1) * (.85 + .35 * min(10, remaining or 0))

    scale = 16.0 if partial else 12.5
    probability = 1 / (1 + exp(-max(-35, min(35, score / scale))))
    return {'probability': max(.02, min(.98, probability)), 'basis': _PARTIAL if partial else _BASIS,
            'coverage': 'partial' if partial else 'full'}
