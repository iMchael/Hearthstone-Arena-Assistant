"""Rank visible Discover candidates against the current Arena position."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
import re

import arena_battle_strategy as battle
from scoring import _card_quality, _class_name, _context_stats, _number


_AREA_SCOPES = {'enemy_board', 'all_board', 'all_characters', 'enemy_characters'}
_DEFENSE = re.compile(r'^(获得([#$]?\d+)点护甲|(?:为你的英雄)?恢复([#$]?\d+)点生命值)[。.]?$')
_IMMEDIATE_SELECTION = re.compile(r'发现.{0,32}(?:并|然后)(?:自动)?(?:施放|召唤|打出|装备|变形)')
_SUMMON = re.compile(r'召唤([一二两三四五六七1-7])(?:个|只|条|名)[（(]?(\d+)/(\d+)[）)]?(.+)')
_FILL_SUMMON = re.compile(r'(?:召唤数(?:个|只|条|名)(\d+)/(\d+).+直到你的随从数量达到上限|用(\d+)/(\d+)(.+)填满你的面板)')
_OTHER_AOE = re.compile(r'对所有其[他它]随从造成[#$]?(\d+)点伤害')
_DRAW_DRAGON = re.compile(r'当你抽到(?:该|本)牌时[，,]随机将一张龙牌置入你的手牌')
_WHELP_IMMUNITY = re.compile(r'当你控制着?雏龙时免疫')
_CARDINALS = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7}


@dataclass(frozen=True, slots=True)
class _Gift:
    name: str
    note: str
    attack: int = 0
    health: int = 0
    discount: int = 0
    grants: tuple = ()
    copy: bool = False
    held_in_deck: bool = False
    double_battlecry: bool = False
    extra_quality: float = 0.0


_GIFTS = {
    'EDR_100t1': _Gift('休憩饱足', '+2/+2并带扰魔。', 2, 2, grants=('ELUSIVE',)),
    'EDR_100t2': _Gift('短小利爪', '减 2 费、减 2 攻击。', -2, discount=2),
    'EDR_100t3': _Gift('衣甲厚实', '+4 生命并带嘲讽。', health=4, grants=('TAUNT',)),
    'EDR_100t4': _Gift('心中的恶魔', '这个随从死亡时抽两张牌。', extra_quality=3.1),
    'EDR_100t5': _Gift('活体梦魇', '打出时另召唤一个 2/2 复制。', copy=True),
    'EDR_100t6': _Gift('梦境行者', '获得冲锋，打出后可立即攻击。', grants=('CHARGE',)),
    'EDR_100t7': _Gift('粗暴唤醒', '打出时战吼触发两次。', double_battlecry=True),
    'EDR_100t8': _Gift('甜美梦境', '+4/+5 后置于牌库顶，抽到时才进入手牌。', 4, 5, held_in_deck=True),
    'EDR_100t9': _Gift('回荡恐怖', '复生时保留全部生命与附加效果。', grants=('REBORN',), extra_quality=1.9),
    'EDR_100t10': _Gift('梦魇之鳞', '圣盾可承受三次伤害。', grants=('DIVINE_SHIELD',), extra_quality=2.5),
    'EDR_100t13': _Gift('鹰身人之爪', '获得圣盾和风怒。', grants=('DIVINE_SHIELD', 'WINDFURY')),
}


def _plain(text):
    return re.sub(r'\s+|<[^>]+>|\[x\]', '', text or '').rstrip('。.!')


def discover_quality(position, cards, stats, *, class_name=None, mode='arena'):
    """Reuse local Arena card ratings, retaining only scores backed by data."""
    choice = (position or {}).get('choice') or {}
    if choice.get('kind') != 'discover' or not choice.get('options') or not stats:
        return {}
    catalog = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards}
    relevant, baseline = _context_stats(stats, _class_name(class_name) or 'NEUTRAL', mode)
    scores = {}
    for option in choice['options']:
        card_id = option.get('card_id')
        if card_id in catalog:
            score = _card_quality(card_id, catalog, relevant, baseline)
            if score['has_evidence']:
                scores[card_id] = score['base_score']
    return scores


@dataclass(frozen=True, slots=True)
class _Context:
    own_hero: battle.Unit
    enemy_hero: battle.Unit
    own: tuple
    enemy: tuple
    mana: int | None
    next_mana: int | None
    hand_count: int | None
    early_minion_ready: bool
    occupied: int
    pressure: int
    danger: bool
    ordinary_hand_pick: bool


def _context(position, catalog):
    own = tuple(battle._unit(row, catalog) for row in position.get('own_board') or ())
    enemy = tuple(battle._unit(row, catalog) for row in position.get('opponent_board') or ())
    own_hero = battle._unit(position.get('own_hero') or {}, catalog, '我方英雄')
    enemy_hero = battle._unit(position.get('opponent_hero') or {}, catalog, '敌方英雄')
    mana = battle._nat(position.get('mana')) if position.get('own_turn') is True else None
    next_mana = battle._nat(position.get('next_mana'))
    max_mana = battle._nat(position.get('max_mana'))
    if next_mana is None and max_mana is not None:
        next_mana = min(10, max_mana + 1)
    ready = False
    for row in position.get('own_hand') or ():
        card = catalog.get(row.get('card_id'), {})
        cost = battle._number(row, card, 'cost')
        if card.get('type') == 'MINION' and mana is not None and cost is not None and cost <= mana:
            ready = True
            break
    source = catalog.get((position.get('choice') or {}).get('source_card_id'), {})
    ordinary_hand_pick = not _IMMEDIATE_SELECTION.search(source.get('text') or '')
    return _Context(own_hero, enemy_hero, own, enemy, mana, next_mana, battle._nat(position.get('own_hand_count')),
                    ready, battle._nat(position.get('own_board_slots')) or len(own),
                    battle._field_attack(enemy) or 0, battle._threat(enemy, own, own_hero), ordinary_hand_pick)


def _play_window(cost, context):
    if cost is None:
        return 'unknown', 0.0
    if context.mana is not None and cost <= context.mana:
        return 'now', 2.6
    if context.next_mana is not None and cost <= context.next_mana:
        return 'next', 1.0
    maximum = context.next_mana if context.next_mana is not None else context.mana
    return ('late', -min(12, 1.65 * (cost - maximum))) if maximum is not None else ('unknown', 0.0)


def _damage_face(amount, context):
    if (not amount or not battle._damageable(context.enemy_hero)
            or 'divine_shield' in context.enemy_hero.tags or 'elusive' in context.enemy_hero.tags):
        return 0
    return amount


def _targeted_removal(effects, context, *, is_spell):
    victims = [unit for unit in context.enemy if unit.health and battle._damageable(unit)
               and (not is_spell or 'elusive' not in unit.tags)]
    kills = []
    for unit in victims:
        if 'reborn' in unit.tags:
            continue
        if effects.role == 'destroy' or battle._hurt(unit, effects.amount).health == 0:
            kills.append(unit)
    best = max(kills, key=battle._enemy_value, default=None)
    if best is None:
        return 0.0, ''
    return 3.5 + 1.2 * battle._enemy_value(best), f'可处理{best.name}，减少约 {best.attack or 0} 点场攻。'


@dataclass(frozen=True, slots=True)
class _Summon:
    count: int
    attack: int
    health: int
    traits: frozenset
    whelps: bool = False


def _battlecry_summon(text):
    if match := _SUMMON.fullmatch(text):
        number, attack, health, description = match.groups()
        count = _CARDINALS[number] if number in _CARDINALS else int(number)
    elif match := _FILL_SUMMON.fullmatch(text):
        attack, health = match[1] or match[3], match[2] or match[4]
        description = match[5] or text
        count = battle.BOARD_LIMIT
    else:
        return None
    if re.search(r'随机|对手|敌方|如果|然后|并使|并令|受到|额外|从你的', description):
        return None
    traits = frozenset(trait for word, trait in (('突袭', 'RUSH'), ('冲锋', 'CHARGE'), ('嘲讽', 'TAUNT'))
                       if word in description)
    return _Summon(count, int(attack), int(health), traits, '雏龙' in description)


def _rush_clear(enemy, damage):
    """Estimate attacks against visible minions, skipping untargetable bodies."""
    board = enemy
    kills = []
    for attack in sorted(damage):
        candidates = tuple(unit for unit in board if unit.health and battle._damageable(unit))
        targets = tuple(unit for unit in candidates if 'taunt' in unit.tags) or candidates
        if not targets:
            break
        hits = [(unit, battle._reborn(unit, battle._hurt(unit, attack))) for unit in targets]
        target, updated = max(hits, key=lambda pair: (pair[1].health == 0,
                              battle._enemy_value(pair[0]) if pair[1].health == 0 else
                              min(pair[0].health, attack) - (pair[1].health or 0) * .12))
        if updated.health == 0:
            kills.append(target)
        board = battle._remaining(board, updated)
    return board, kills


def _minion_effect(card, effect, traits, gift, position, catalog, context, *, attack, scale, now):
    if context.occupied >= battle.BOARD_LIMIT:
        return 0.0, '当前场位已满，获得后仍需等到有空位才能打出。', False
    text = _plain(card.get('text'))
    battlecry = _plain(battle._trigger_text(card, 'battlecry')[0])
    copies = bool(gift and gift.copy)
    double = bool(gift and gift.double_battlecry)
    room = battle.BOARD_LIMIT - context.occupied - 1
    summon = _battlecry_summon(battlecry)
    tokens = min(room, summon.count * (2 if double else 1)) if summon else 0
    reasons = []
    value = 0.0
    rushes = []
    if tokens:
        value += tokens * battle._body_value(summon.attack, summon.health) * (.53 + .45 * scale)
        if effect.role == 'summon':
            value -= min(8, 1.45 * effect.amount) * (.38 + .48 * scale)
        immediate = bool(summon.traits.intersection({'RUSH', 'CHARGE'}))
        qualifier = '突袭' if 'RUSH' in summon.traits else '冲锋' if 'CHARGE' in summon.traits else ''
        kind = '雏龙' if summon.whelps else '随从'
        reasons.append(f'按当前场位，战吼最多可召唤 {tokens} 个 {summon.attack}/{summon.health}{qualifier}{kind}。')
        if immediate:
            rushes.extend([summon.attack] * tokens)
    if copies and room > tokens:
        value += battle._body_value(2, 2) * (.5 + .45 * scale)
        if 'TAUNT' in traits:
            value += 1.4 * scale
        if traits.intersection({'RUSH', 'CHARGE'}):
            rushes.append(2)
    elif copies:
        reasons.append('按当前场位，没有空位放额外复制。')
    if _WHELP_IMMUNITY.search(text) and (tokens and summon.whelps or any('雏龙' in unit.name for unit in context.own)):
        value += 2.8 + 2.0 * scale
        reasons.append('控制雏龙时本体免疫，可先用它换掉高攻随从。')
    if _DRAW_DRAGON.search(text):
        if gift and gift.held_in_deck:
            reasons.append('从牌库实际抽到后才会随机获得一张龙牌。')
            value += 1.8 * scale
        else:
            reasons.append('发现获得不触发抽到时的随机龙。')
    remaining = context.enemy
    if other := _OTHER_AOE.fullmatch(battlecry):
        amount = int(other[1])
        wave = battle.Effect('damage', amount, 'all_board')
        impact, damage, _ = _spell_impact(card, wave, position, catalog, context, now=now)
        value += impact * scale
        reasons.append(f'战吼对其他所有随从各造成 {amount} 点伤害。' + damage)
        remaining = battle._sweep(remaining, wave).survivors
    elif not summon:
        impact, reason, lethal = _spell_impact(card, effect, position, catalog, context, now=now)
        value += impact * scale
        if reason:
            reasons.append(reason)
        if lethal:
            return value, ''.join(reasons), True
    if 'RUSH' in traits and 'CHARGE' not in traits and attack:
        rushes.append(attack)
    if rushes and remaining:
        remaining, defeated = _rush_clear(remaining, rushes)
        if defeated:
            reduced = sum(unit.attack or 0 for unit in defeated)
            value += min(20, 1.7 * len(defeated) + .9 * reduced) * scale
            if now:
                reasons.append(f'突袭预计可处理 {len(defeated)} 个敌方随从，减少 {reduced} 点场攻。')
    if 'CHARGE' in traits and attack:
        if any('taunt' in unit.tags and battle._damageable(unit) for unit in remaining):
            _, defeated = _rush_clear(remaining, [attack])
            if defeated:
                value += min(10, 1.7 + .9 * (defeated[0].attack or 0)) * scale
                if now:
                    reasons.append(f'冲锋可先处理挡路的{defeated[0].name}。')
        else:
            damage = _damage_face(attack, context) * (2 if 'WINDFURY' in traits else 1)
            health_to_beat = battle._effective_health(context.enemy_hero)
            if now and health_to_beat and damage >= health_to_beat:
                return value + 70, ''.join(reasons) + f'冲锋可直接打出 {damage} 点伤害，对手只有 {health_to_beat} 点血甲。', True
            value += damage * (.77 if now else .25)
            if now and damage:
                reasons.append(f'冲锋可在打出当回合造成 {damage} 点打脸伤害。')
    return value, ''.join(reasons), False


def _spell_impact(card, effect, position, catalog, context, *, now):
    role, scope = effect.role, effect.scope
    if scope in _AREA_SCOPES:
        impact = battle.aoe_impact(position, catalog, effect)
        if now and impact.get('own_hero_lethal'):
            return -80.0, '当前直接使用会使我方英雄受到致命伤害。', False
        if now and impact.get('enemy_hero_lethal'):
            return 70.0, '群体伤害也会命中敌方英雄，当前费用足以完成斩杀。', True
        removed, attack = impact['enemy_removed'], impact['enemy_attack_removed']
        loss, own_attack = impact['own_removed'], impact['own_attack_removed']
        value = 2.7 * removed + 1.18 * attack + .55 * impact['enemy_shields']
        value -= 3.0 * loss + 1.15 * own_attack + .7 * impact['own_shields']
        value -= min(8, impact.get('own_hero_damage', 0)) * (0.6 if context.danger else .25)
        reason = ''
        if removed:
            reason = f'按当前场面预计清掉 {removed} 个敌方随从，削减 {attack} 点场攻。'
            if loss:
                reason += f'也会失去 {loss} 个我方随从。'
            if now and context.danger and value > 0:
                value += 8.0
        elif impact['enemy_shields']:
            reason = f'可打掉 {impact["enemy_shields"]} 个敌方圣盾。'
        return value, reason, False
    if role in {'damage', 'destroy'}:
        damage = _damage_face(effect.amount, context) if role == 'damage' and scope in {'enemy', 'face'} else 0
        health = battle._effective_health(context.enemy_hero)
        if now and health and damage >= health:
            return 70.0, f'对方生命加护甲为 {health}，本回合可直接造成 {damage} 点伤害。', True
        removal = _targeted_removal(effect, context, is_spell=card.get('type') == 'SPELL') if scope != 'face' else (0.0, '')
        value = damage * (.90 if health is not None and health <= damage + 3 else .45)
        if removal[0] >= value:
            return (*removal, False)
        return value, f'可对敌方英雄造成 {damage} 点伤害。', False
    if role == 'summon' and context.occupied < battle.BOARD_LIMIT:
        size = min(effect.amount, battle.BOARD_LIMIT - context.occupied)
        return 4.0 + size * 2.0, f'可补出最多 {size} 个随从站场。', False
    if role == 'buff' and any(unit.attack is not None and battle._damageable(unit) for unit in context.own):
        return 2.0 + effect.amount * .65 + effect.extra * .48, '有现成的友方随从承接强化。', False
    if role == 'resource' and context.hand_count is not None and context.hand_count < battle.HAND_LIMIT - 1:
        value = 6.0 if context.hand_count <= 2 and not context.danger else 3.0
        return value, '手牌偏少，可补充后续资源。' if context.hand_count <= 2 else '可作为后续资源。', False
    text = re.sub(r'\s+|<[^>]+>', '', card.get('text') or '')
    if match := _DEFENSE.fullmatch(text):
        amount = int((match[2] or match[3]).lstrip('#$'))
        if match[3]:
            hero = position.get('own_hero') or {}
            maximum = battle._nat(hero.get('max_health'))
            if maximum is None or context.own_hero.health is None:
                amount = 0
            else:
                amount = min(amount, max(0, maximum - context.own_hero.health))
        if amount:
            return min(14.0, amount * (2.1 if context.danger else .6)), f'当前可增加最多 {amount} 点有效生命。', False
    return 0.0, '', False


def _evaluate(option, variant, quality, position, catalog, context):
    card = catalog.get(option.get('card_id'))
    order = variant + 1
    if not card:
        return {'kind': 'discover', 'name': '牌面待核对', 'label': f'第 {order} 张 · 牌面待核对',
                'reason': '本地目录暂无该候选的牌面。',
                'card_id': option.get('card_id'), 'choice_index': variant, 'score': None, 'recommended': False}, None
    base_cost = battle._number(option, card, 'cost')
    attack, health = battle._number(option, card, 'attack'), battle._number(option, card, 'health')
    gift_id = option.get('gift_card_id')
    gift = _GIFTS.get(gift_id)
    cost = base_cost
    if gift:
        cost = max(0, cost - gift.discount) if cost is not None else None
        attack = max(0, attack + gift.attack) if attack is not None else None
        health = max(1, health + gift.health) if health is not None else None
    window, play = _play_window(cost, replace(context, mana=None) if gift and gift.held_in_deck else context)
    now = window == 'now'
    scale = 1.0 if now else .55 if window == 'next' else .23 if window == 'late' else .35
    effect = battle.visible_card_effect(card)
    known_score = _number(quality.get(option['card_id']), 0, 100)
    rating = .34 * (known_score - 55) if known_score is not None else 0
    kind = card.get('type')
    reasons, lethal = [], False
    available_slot = context.occupied < battle.BOARD_LIMIT
    could_play_now = now and context.ordinary_hand_pick and (kind != 'MINION' or available_slot)
    if gift:
        note = f'黑暗之赐「{gift.name}」{gift.note}'
        if gift.discount and base_cost is not None and cost is not None and attack is not None and health is not None:
            note += f'牌面 {base_cost} 费，拿到后为 {cost} 费 {attack}/{health}。'
        reasons.append(note)
        rating += gift.extra_quality * (.46 + .38 * scale)
    elif gift_id and (gift_card := catalog.get(gift_id)) and gift_card.get('name'):
        reasons.append(f'附带黑暗之赐「{gift_card["name"]}」，按可确认的牌面评分。')
    if kind == 'MINION':
        traits = battle._traits(card) | (frozenset(gift.grants) if gift else frozenset())
        evaluated_card = {**card, 'attack': attack, 'health': health, 'mechanics': traits}
        size = battle.minion_quality(evaluated_card)
        rating += size * (.38 + .48 * scale) if available_slot else size * .34
        if available_slot and attack is not None and health is not None:
            reasons.append(f'{attack}/{health} 身材可提供后续站场。')
        if could_play_now and not context.own and not context.early_minion_ready:
            rating += 5.5
            reasons.append('当前空场，已知手牌缺少可立即上场的随从。')
        if available_slot and 'TAUNT' in traits and context.pressure:
            rating += min(10, context.pressure * .8) * scale
            reasons.append('嘲讽可缓解场攻压力。')
        impact, reason, lethal = _minion_effect(card, effect, traits, gift, position, catalog, context,
                                                 attack=attack, scale=scale, now=could_play_now)
        rating += impact
        if reason:
            reasons.insert(int(bool(gift)), reason)
    elif kind in {'WEAPON', 'HERO'}:
        rating += 3.0
        if kind == 'WEAPON' and (attack := battle._number({}, card, 'attack')):
            rating += min(8, attack * 1.5) * scale
            reasons.append(f'武器可提供 {attack} 点攻击力。')
    if kind != 'MINION':
        impact, reason, lethal = _spell_impact(card, effect, position, catalog, context, now=could_play_now)
        if impact or reason:
            rating += impact * scale
            if reason:
                reasons.insert(0, reason)
    if lethal and (battle._nat(position.get('opponent_secret_count')) or 0):
        rating -= 34
        lethal = False
        reasons.append('对手有未知奥秘，以上伤害以实际结算为准。')
    if context.danger and not could_play_now:
        rating -= 12
        reasons.append('当前承受致命场攻，无法及时出手会降低优先级。')
    if window == 'next':
        reasons.append('按当前费用预计下回合可使用。')
    elif window == 'late':
        reasons.append('按获得后的费用，这两回合暂时难以使用。' if cost != base_cost else
                       '按牌面费用，这两回合暂时难以使用。')
    elif could_play_now and cost is not None and impact >= 0:
        reasons.append(f'使用需 {cost} 费，当前有 {context.mana} 费。')
    if known_score is not None:
        reasons.append(f'本地竞技场牌质 {known_score:.0f}/100。')
    elif not reasons:
        reasons.append('牌面效果暂无稳定的局面评分。')
    index = rating + play
    score = round(max(0, min(100, 50 + index * 1.45)), 1)
    name = card.get('name') or card.get('name_en') or option['card_id']
    return {'kind': 'discover', 'name': name, 'label': f'第 {order} 张 · {name}',
            'reason': ''.join(reasons), 'card_id': option['card_id'],
            'choice_index': variant, 'score': score, 'quality': known_score, 'lethal': lethal,
            'recommended': False, 'gift_card_id': gift_id, 'effective_cost': cost,
            'effective_attack': attack, 'effective_health': health}, index


def recommend_discover(position, cards, *, quality=None):
    """Describe the visible picks in board context. Scores are decision aids, not win odds."""
    position = position or {}
    choice = position.get('choice') or {}
    options = choice.get('options') if choice.get('kind') == 'discover' else None
    result = {'status': 'discover', 'summary': '等待炉石同步完整的发现候选。', 'actions': [],
              'choice_rows': [], 'next_turn': [], 'lethal': False}
    if not options:
        return result
    catalog = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards}
    context = _context(position, catalog)
    choices = [_evaluate(option, index, quality or {}, position, catalog, context) for index, option in enumerate(options)]
    choices.sort(key=lambda entry: (not entry[0].get('lethal'), entry[1] is None, -(entry[1] or 0), entry[0]['choice_index']))
    rows = result['choice_rows'] = [item for item, _ in choices]
    unknown = sum(row['score'] is None for row in rows)
    best = rows[0]
    if best['score'] is not None and (unknown == 0 or best['lethal']):
        best['recommended'] = True
        result['actions'] = [best]
        result['lethal'] = best['lethal']
        location = ('左边', '中间', '右边')[best['choice_index']] + '的' if len(rows) == 3 else ''
        result['summary'] = f'推荐{location}「{best["name"]}」。'
        if best['lethal']:
            result['summary'] += '本回合可斩杀。'
    if unknown:
        missing = f'有 {unknown} 张候选缺少本地牌面，已评价其余选项。'
        result['summary'] = result['summary'] + missing if result['actions'] else missing
    return result
