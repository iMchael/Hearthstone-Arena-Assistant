"""Conservative, public-board estimates of persistent minion effects."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
import re


@dataclass(frozen=True, slots=True)
class ThreatProfile:
    value: float = 0.0
    reason: str = ''
    kind: str = ''
    timing: str = ''
    future_value: float = 0.0


@dataclass(frozen=True, slots=True)
class _Rule:
    kind: str
    timing: str
    weight: float
    reason: str
    aura_attack: int = 0
    race: str = ''


_EMPTY = ThreatProfile()
_KNOWN = {
    'VAC_436': _Rule('reborn', 'play', 5.2, '阻止对手后续打出的亡语随从获得复生。'),
    'TIME_064': _Rule('repeat', 'aura', 5.8, '阻止后续战吼、亡语、英雄技能和回合结束效果额外触发。'),
    'VAC_503': _Rule('repeat', 'aura', 4.7, '阻止后续亡语重复触发。'),
    'VAC_507': _Rule('repeat', 'cast', 5.1, '阻止对手低费法术重复施放。'),
    'UNG_900': _Rule('repeat', 'play', 4.8, '阻止对手新召唤的随从立即触发亡语。'),
    'SCH_142': _Rule('refill', 'turn_end', 3.1, '阻止对手回合结束时把手牌补至 3 张。'),
}
_STRIP = re.compile(r'<[^>]+>|\[x\]|&', re.I)
_SENTENCES = re.compile(r'[。！；\n]|(?<!\d)[.!;](?!\d)')
_ONESHOT = re.compile(r'^(?:战吼|亡语|连击|法术迸发|战斗开始时|battlecry|deathrattle|combo|spellburst)\s*[:：]', re.I)
_TURN = re.compile(r'^(?:在)?(?:你(?:的)?|每个?|双方的)?回合(开始|结束)时|^at the (start|end) of (?:your|each|the) turn', re.I)
_TRIGGER = re.compile(r'^(?:每当|在.{1,48}(?:后|时)[，,、 ]|whenever\b|after\b)', re.I)
_DISCOUNT = re.compile(r'^(?:你的).{1,36}法力值消耗(?:减少|降低)|^your .{1,56} costs? \(\d+\) less', re.I)
_POSITIVE_RESOURCE = re.compile(r'抽(?:取)?[一两二三四五数若几\d]|发现|将.{1,38}置入你的手牌|获取.{0,18}张|draws?\b|discover\b|to your hand', re.I)
_GRANT_REBORN = re.compile(r'(?:获得|赋予|具有)复生|give .*reborn', re.I)
_BUFF = re.compile(r'\+\s*\d+\s*(?:/\s*\+?\s*\d+|攻击力|生命值|attack|health)', re.I)
_DEALS_DAMAGE = re.compile(r'造成\s*[$#]?\d+\s*点伤害|deal\s+\d+\s+damage', re.I)
_SUMMON = re.compile(r'召唤|\bsummon\b', re.I)
_REPEAT = re.compile(r'(?:触发|施放|使用)两次|trigger twice|cast twice', re.I)
_SPELL_POWER = re.compile(r'^(?:法术伤害|spell damage)\s*\+\s*(\d+)$', re.I)


def _is_minion(card):
    return not card.get('type') or card['type'] == 'MINION'


def _get(row, key, default=None):
    if isinstance(row, Mapping):
        return row.get(key, default)
    return getattr(row, 'entity' if key == 'entity_id' else key, default)


def _tag(row, key):
    return bool(_get(row, key) or key in (_get(row, 'tags') or ()))


def _active(row):
    return _get(row, 'health') != 0 and not any(_tag(row, key) for key in ('dormant', 'silenced'))


# Raw client stats already include an aura. Keep that portion available for
# removal planning but separate it from the future-only value used for win odds.
_AURAS = {
    'CS2_122': _Rule('aura_buff', 'aura', .8, '移除该随从会撤掉其他随从的攻击力光环。', 1),
    'CS2_222': _Rule('aura_buff', 'aura', 1.1, '移除该随从会撤掉其他随从的身材光环。', 1),
    'EX1_162': _Rule('aura_buff', 'aura', .8, '移除该随从会撤掉相邻随从的攻击力光环。', 1, 'adjacent'),
    'EX1_565': _Rule('aura_buff', 'aura', 1.1, '移除该图腾会撤掉相邻随从的攻击力光环。', 2, 'adjacent'),
    'EX1_507': _Rule('aura_buff', 'aura', .9, '移除该随从会撤掉其他鱼人的攻击力光环。', 2, 'MURLOC'),
    'NEW1_027': _Rule('aura_buff', 'aura', 1.1, '移除该随从会撤掉其他海盗的身材光环。', 1, 'PIRATE'),
}


def _timing(line):
    if turn := _TURN.match(line):
        return 'turn_start' if {'开始', 'start'} & set(turn.groups()) else 'turn_end'
    if not _TRIGGER.match(line):
        return 'aura'
    trigger = re.split(r'[，,]', line, maxsplit=1)[0].lower()
    if any(term in trigger for term in ('施放', 'cast')):
        return 'cast'
    if any(term in trigger for term in ('抽', 'draw')):
        return 'draw'
    if any(term in trigger for term in ('受到伤害', 'takes damage', 'is damaged')):
        return 'damaged'
    if any(term in trigger for term in ('死亡', 'dies', 'die')):
        return 'death'
    if any(term in trigger for term in ('本随从攻击', '该随从攻击', 'this attacks')):
        return 'self_attack'
    if any(term in trigger for term in ('攻击', 'attack')):
        return 'attack'
    return 'play'


def _generic_rule(line):
    if _ONESHOT.match(line):
        return None
    if spell_power := _SPELL_POWER.fullmatch(line):
        return _Rule('spell_power', 'cast', min(6.1, 1.15 * int(spell_power[1])), '阻止后续法术享受额外法术伤害。')
    if _DISCOUNT.search(line):
        return _Rule('discount', 'aura', 3.6, '阻止对手通过持续减费提前展开。')
    turn = _TURN.match(line)
    timed = _TRIGGER.match(line) or turn
    if not timed:
        if _REPEAT.search(line) and re.match(r'^(?:你的|your )', line, re.I):
            return _Rule('repeat', 'aura', 4.2, '阻止后续牌面效果重复触发。')
        return None
    event = _timing(line)
    effect = line[turn.end():].lstrip('，, ') if turn else re.split(r'[，,]', line, maxsplit=1)[-1]
    if effect == line:
        return None
    if _GRANT_REBORN.search(effect):
        return _Rule('reborn', event, 4.4, '阻止对手把复生持续赋予后续随从。')
    if _POSITIVE_RESOURCE.search(effect) and not re.search(r'对手抽|使敌方抽|opponent draws', effect, re.I):
        return _Rule('draw', event, 1.9 if event == 'damaged' else 3.3, '阻止对手持续补牌。')
    if _BUFF.search(effect):
        return _Rule('buff', event, 3.4, '阻止后续强化随从。')
    if _SUMMON.search(effect):
        return _Rule('summon', event, 3.55, '阻止对手持续召唤随从。')
    if _DEALS_DAMAGE.search(effect) and re.search(r'敌|enemy|enemies|all minions|所有随从', effect, re.I):
        return _Rule('damage', event, 2.8, '阻止后续触发伤害。')
    return None


@lru_cache(maxsize=4096)
def _rules(card_id, chinese, english):
    base = card_id.removeprefix('CORE_')
    if base in _KNOWN:
        return _KNOWN[base]
    if base in _AURAS:
        return _AURAS[base]
    # Prefer the localized line. Whole, explicitly triggered clauses only.
    for text in (chinese, english):
        for line in _SENTENCES.split(_STRIP.sub('', text)):
            if rule := _generic_rule(line.strip()):
                return rule
    return None


def _aura_recipients(rule, minion, board, catalog):
    source = _get(minion, 'entity_id')
    others = [ally for ally in board if ally is not minion and (source is None or _get(ally, 'entity_id') != source)
              and _get(ally, 'health') != 0 and not _tag(ally, 'dormant')
              and _get(ally, 'card_type') not in {'LOCATION', 'WEAPON', 'HERO'}]
    if rule.race == 'adjacent':
        origin = _get(minion, 'zone_position')
        if type(origin) is not int or origin < 1:
            return 0
        positions = (_get(ally, 'zone_position') for ally in others)
        return sum(abs(pos - origin) == 1 for pos in positions if type(pos) is int and pos > 0)
    if rule.race:
        return sum(rule.race in races or 'ALL' in races for ally in others
                   if (races := (catalog or {}).get(_get(ally, 'card_id'), {}).get('races') or ()))
    return len(others)


def _weight(rule, minion, board, hand_count, mana):
    value = rule.weight
    if rule.kind == 'refill':
        # Opponent's next normal draw may fill a slot before the end trigger.
        if type(hand_count) is int:
            value = min(5.2, max(.4, 1.75 * (3 - hand_count)))
    elif rule.timing in {'play', 'cast'} or rule.kind == 'discount':
        if type(hand_count) is int:
            value *= (.46, .77, .93, 1.0)[max(0, min(3, hand_count))]
        if type(mana) is int and 0 <= mana <= 2:
            value *= .78 if mana == 2 else .62
    elif rule.timing == 'death' and len(board) <= 1:
        value *= .65
    elif rule.timing == 'self_attack' and (_tag(minion, 'frozen') or _tag(minion, 'cant_attack')):
        value *= .35
    return value


def threat_profile(card, *, minion=None, board=(), catalog=None, hand_count=None, mana=None):
    """Return a damage-equivalent estimate of the value denied by removing this minion.

    ``board`` is its own side's public board. Hand size is only
    used as a conservative interaction proxy. Future value excludes buffs
    already present in the live unit stats.
    """
    if not card or not _is_minion(card) or not _active(minion):
        return _EMPTY
    rule = _rules(str(card.get('id') or ''), str(card.get('text') or ''), str(card.get('text_en') or ''))
    if not rule:
        return _EMPTY
    future = _weight(rule, minion, board, hand_count, mana)
    visible = rule.aura_attack * _aura_recipients(rule, minion, board, catalog) if rule.aura_attack else 0
    return ThreatProfile(round(min(8.75, future + visible), 2), rule.reason, rule.kind, rule.timing, round(future, 2))
