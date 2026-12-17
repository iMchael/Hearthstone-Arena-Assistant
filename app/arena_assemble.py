"""Compare the four confirmed text replacements for a created Assemble minion."""

from collections.abc import Mapping
from dataclasses import replace
import re

import arena_battle_strategy as battle
from arena_discover import _context, _play_window, _spell_impact


_MARKERS = ('左上', '左下', '右上', '右下')
_CLEAN = re.compile(r'<[^>]+>|\[x\]|~GAMEPLAY.*$', re.I | re.S)
_ATTACK_TRIGGER = re.compile(r'(?:本随从|该随从|此随从)攻击(?:时|后)')
_PLAY_MINION = re.compile(r'(?:你|你的英雄)(?:使用|打出)一张随从牌')
_COPY = re.compile(r'召唤(?:一个|1个|两个|2个|三个|3个)?本随从的(?:\d+/\d+的)?复制')
_HAND_BUFF = re.compile(r'手牌中的所有随从牌获得\+([0-9]+)(?:/\+([0-9]+)|攻击力)')
_SELF_BUFF = re.compile(r'^(?:本随从)?获得\+([0-9]+)/\+([0-9]+)')
_CONDITION = re.compile(r'如果|消耗|你控制|你的手牌中|你本回合|在本回合中[^，。]*过')


def _halves(card):
    text = _CLEAN.sub('', card.get('text') or '')
    parts = tuple(part.strip() for part in text.split('&'))
    return parts if len(parts) == 2 and all(parts) else None


def _deathrattle_cost(target, context, catalog):
    if 'DEATHRATTLE' not in target.tags:
        return 0., ''
    chinese, english = battle._trigger_text(catalog.get(target.card_id, {}), 'deathrattle')
    effect = battle._effect(chinese.replace('&', ''), english.replace('&', ''))
    if effect.role == 'summon' and effect.summon_body:
        attack, health = effect.summon_body
        count = min(effect.amount, max(1, battle.BOARD_LIMIT - len(context.enemy) + 1))
        return battle._body_value(attack, health) * count * .55, (
            f'打掉{target.name}会触发亡语，给对手留下 {count} 个 {attack}/{health} 随从')
    return 2.4, f'打掉{target.name}会触发尚待估值的敌方亡语'


def _attack_route(body, context, catalog):
    targets = [unit for unit in context.enemy if unit.health and battle._damageable(unit)]
    targets = [unit for unit in targets if 'taunt' in unit.tags] or targets
    best = (0., None, body)
    drawback = ''
    for target in targets:
        if target.attack is None:
            continue
        target_after = battle._reborn(target, battle._hurt(target, body.attack, poison='poisonous' in body.tags))
        injured = battle._hurt(body, target.attack, poison='poisonous' in target.tags)
        if not injured.health:
            continue
        removed = target_after.health == 0
        reward = (1.2 + battle._enemy_value(target) * .48 if removed else
                  min(target.health, body.attack) * (.16 if target_after.health == target.health else .33))
        exposure, note = _deathrattle_cost(target, context, catalog) if removed else (0., '')
        reward -= exposure
        reward -= (body.health - injured.health) * .39
        if reward > best[0]:
            best = (reward, target, injured)
        elif note and reward <= 0:
            drawback = note
    return (*best, drawback if best[1] is None else '')


def _active_value(trigger, traits, body, context, hand, cost, mana, window, target):
    if '战吼' in trigger:
        certainty = .32 if _CONDITION.search(trigger) else 1.0
        label = '满足战吼条件时触发' if certainty < 1 else '打出时触发战吼'
        if '亡语' in trigger:
            return min(2., certainty + .66), label + '，死亡时还有亡语机会'
        return certainty, label
    if _ATTACK_TRIGGER.search(trigger):
        if traits.intersection({'RUSH', 'CHARGE'}) and target:
            return 1.12 if window == 'now' else .89, f'按现有场面可先攻击{target.name}并存活'
        if 'CHARGE' in traits and 'cant_attack_heroes' not in body.tags:
            return .95, '冲锋提供打出当回合的攻击机会'
        return .43 if not context.danger else .30, '需要先找到攻击机会'
    if _PLAY_MINION.search(trigger):
        room = battle.BOARD_LIMIT - context.occupied - 1
        budget = max(0, mana - cost) if mana is not None else 0
        cheap = sorted(cost for cost in hand if cost is not None and cost <= budget)
        spent = 0
        available = 0
        for ally_cost in cheap[:max(0, room)]:
            if spent + ally_cost > budget:
                break
            spent += ally_cost
            available += 1
        future = .30 if hand else .13
        if available:
            return min(2.2, available * .88 + future), '打出拼装随从后还有费用接随从'
        return future, '打出后还要再用一张随从牌，目前没有可同回合接上的已知随从'
    if '回合结束时' in trigger:
        return (1.0 if _CONDITION.search(trigger) else 1.28), '留场至回合结束时触发'
    if '亡语' in trigger:
        return .74, '死亡时触发，收益较晚'
    if '回合开始时' in trigger:
        return .55, '留场至回合开始时触发'
    return .45, '取决于能否满足触发条件'


def _effect_value(effect, body, position, catalog, context, hand):
    text = re.sub(r'\s+', '', effect)
    room = max(0, battle.BOARD_LIMIT - context.occupied - 1)
    modeled = battle._effect(text, '')
    if match := _COPY.search(text):
        count = 3 if match[0].startswith(('召唤三个', '召唤3个')) else 2 if match[0].startswith(('召唤两个', '召唤2个')) else 1
        total = min(room, count)
        return (total * battle._body_value(body.attack, body.printed_health or body.health) * 1.08,
                f'有场位时可获得 {total} 个复制' if total else '当前场位不足以留出复制的位置', total)
    if match := _HAND_BUFF.search(text):
        attack, health = int(match[1]), int(match[2] or 0)
        return min(11., len(hand) * (1.05 * attack + .69 * health) * .77), f'可强化手中 {len(hand)} 张已确认随从牌', 0
    if match := _SELF_BUFF.search(text):
        return 1.05 * int(match[1]) + .72 * int(match[2]), '强化拼装随从的身材', 0
    if modeled.role == 'summon' and modeled.summon_body:
        count = min(room, modeled.amount)
        return count * battle._body_value(*modeled.summon_body), f'有场位时可另外召唤 {count} 个随从', count
    if modeled.role == 'resource' or re.match(r'^(?:抽|发现|随机获取|随机获得)', text):
        capacity = battle.HAND_LIMIT - context.hand_count if context.hand_count is not None else 2
        count = min(max(0, capacity), modeled.amount or battle._resource_count(text, ''))
        scarcity = 1.28 if context.hand_count is not None and context.hand_count <= 2 else 1.
        return 2.65 * count * scarcity, f'可补充约 {count} 张牌的资源' if count else '当前手牌空间不足', 0
    if re.search(r'为你的英雄恢复|获得\d+点护甲|^恢复', text):
        value, reason, _ = _spell_impact({'type': 'MINION', 'text': text}, modeled, position, catalog, context, now=False)
        return value, reason.rstrip('。') or '按当前生命估算恢复', 0
    if text.startswith(('使你的对手', '使对手', '你的对手抽')) and '弃' not in text:
        return -2.1, '这个效果会给对手资源或场面', 0
    value, reason, _ = _spell_impact({'type': 'MINION', 'text': text}, modeled, position, catalog, context, now=False)
    return value, reason.rstrip('。') or '这项效果的收益随局面而变', 0


def recommend_assemble(position, cards):
    """Score the resulting trigger and effect on the original body's stats."""
    choice = position.get('choice') or {}
    plan = {'status': 'assemble', 'summary': '正在核对拼装主体与四个替换词条。', 'actions': [], 'choice_rows': []}
    if choice.get('kind') != 'assemble':
        return plan
    catalog = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards}
    base = choice.get('base') or {}
    printed = catalog.get(base.get('card_id'), {})
    originals = _halves(printed)
    cost, attack, health = (battle._number(base, printed, field) for field in ('cost', 'attack', 'health'))
    if not originals or None in (cost, attack, health) or not health:
        return plan
    options = choice.get('options') or ()
    if len(options) != 4 or {row.get('choice_index') for row in options} != {0, 1, 2, 3}:
        return plan
    context = _context(position, catalog)
    window, _ = _play_window(cost, context)
    mana = context.mana if window == 'now' else context.next_mana
    hand = [battle._number(row, catalog.get(row.get('card_id'), {}), 'cost')
            for row in position.get('own_hand') or ()
            if (base.get('entity_id') is None or row.get('entity_id') != base.get('entity_id')) and (row.get('card_type') == 'MINION' or
               catalog.get(row.get('card_id'), {}).get('type') == 'MINION')]
    for option in sorted(options, key=lambda row: row['choice_index']):
        index = option['choice_index']
        half = index % 2
        if option.get('half') != ('effect' if half else 'trigger'):
            return plan
        donor = catalog.get(option.get('card_id'), {})
        donor_name = donor.get('name') or donor.get('name_en') or '词条待核对'
        prefix = '替换结果' if half else '替换触发'
        row = {**option, 'kind': 'assemble', 'name': f'{donor_name} · {prefix}',
               'label': f'选{_MARKERS[index]} · {prefix}', 'score': None, 'recommended': False}
        parts = _halves(donor)
        if not parts:
            row['reason'] = '这张牌的词条尚未核对。'
            plan['choice_rows'].append(row)
            continue
        trigger, effect = (originals[0], parts[1]) if half else (parts[0], originals[1])
        traits = battle._traits({'text': trigger})
        body = battle._unit({'attack': attack, 'health': health,
                             **{key.lower(): True for key in traits}}, {})
        body = replace(body, printed_health=health)
        clear, target, injured, drawback = (
            _attack_route(body, context, catalog) if attack and traits.intersection({'RUSH', 'CHARGE'})
            and context.occupied < battle.BOARD_LIMIT else (0., None, body, ''))
        if not _ATTACK_TRIGGER.search(trigger):
            injured = body
        rate, setup = _active_value(trigger, traits, body, context, hand, cost, mana, window, target)
        effect_value, detail, summoned = _effect_value(effect, injured, position, catalog, context, hand)
        if summoned and rate > 1:
            rate = min(rate, (battle.BOARD_LIMIT - context.occupied - 1) / summoned)
        if summoned and rate > .95 and _PLAY_MINION.search(trigger):
            rate *= .78  # The triggering allies also take up board slots.
        keywords = sum(battle._MINION_KEYWORD_VALUE[key][0] for key in traits if key in battle._MINION_KEYWORD_VALUE)
        urgency = 1.3 if context.danger else 1.
        immediate = .98 if window == 'now' else .79 if window == 'next' else .55
        score = 44 + 1.35 * battle._body_value(attack, health) + 4.3 * (keywords * .66 + clear * urgency * immediate + effect_value * rate)
        reason = '。'.join(filter(None, (setup, drawback, detail)))
        row.update(score=round(max(1., min(99., score)), 1), trigger=trigger, effect=effect,
                   reason=f'{reason}。拼装后为「{trigger}」＋「{effect}」。')
        plan['choice_rows'].append(row)
    if any(row['score'] is None for row in plan['choice_rows']):
        plan['summary'] = '已有部分组合评分，等四项词条都核对后再给整组推荐。'
        return plan
    best = max(plan['choice_rows'], key=lambda row: row['score'])
    tied = sum(row['score'] == best['score'] for row in plan['choice_rows']) > 1
    base_name = printed.get('name') or printed.get('name_en') or '拼装主体'
    plan['summary'] = f'{base_name} · {cost} 费 {attack}/{health}。' + (
        '评分最高的选项接近，按你需要的效果选择。' if tied else
        f'推荐{_MARKERS[best["choice_index"]]}替换{"效果" if best["choice_index"] % 2 else "触发"}。')
    if not tied:
        best['recommended'] = True
        plan['actions'] = [best]
    return plan
