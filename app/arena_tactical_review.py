"""Evidence-based counterfactuals at selected, locally observed Arena decisions."""

from collections import defaultdict
from collections.abc import Mapping
import re
from time import perf_counter

from arena_battle_strategy import _effect, recommend_turn
from arena_tactical_log import read_tactical_traces


TACTICAL_REVIEW_VERSION = 1
_MAX_TURNS_SHOWN = 5
_DESTROY_HEAL = re.compile(r'消灭一个(?:敌方)?随从[，,。]为你的英雄恢复[#$]?(\d+)点生命值[。.]?')
_DESTROY_HEAL_EN = re.compile(r'destroy (?:a|an enemy) minion\. restore [#$]?(\d+) health to your hero\.?', re.I)
_PICK_RESOURCE = re.compile(r'^(?:发现|抽(?:取)?|随机获取|获取|获得)[一二两三四五1-5]')
_DEATHRATTLE_SPREAD = re.compile(r'亡语.{0,12}相邻随从|相邻随从.{0,12}亡语|spread.{0,30}deathrattle.{0,30}adjacent', re.I)
_EVIDENCE = '复盘以当时的合法选项和已结算的动作核对。替代路线只评估可见局面，未知奥秘、随机结果和对手应对会改变结局。'


def _nat(value):
    return value if type(value) is int and value >= 0 else None


def _card(catalog, row):
    return catalog.get(row.get('card_id'), {}) if row else {}


def _named(catalog, row):
    return _card(catalog, row).get('name') or '未识别卡牌'


def _health(row):
    return _nat((row or {}).get('health'))


def _effective(row):
    health = _health(row)
    return health + ((row or {}).get('armor') or 0) if health is not None else None


def _mana(row, catalog):
    cost = _nat((row or {}).get('cost'))
    return cost if cost is not None else _nat(_card(catalog, row).get('cost'))


def _rows(position, key):
    return tuple(row for row in (position.get(key) or ()) if row)


def _indexed(position):
    pairs = [(row, _named) for key in ('own_hand', 'own_board', 'opponent_board') for row in _rows(position, key)]
    pairs.extend((position.get(key), name) for key, name in (('own_hero', '我方英雄'), ('opponent_hero', '敌方英雄'),
                                                            ('hero_power', _named)))
    return {row['entity_id']: (row, name) for row, name in pairs if row and row.get('entity_id') is not None}


def _label(index, entity, catalog):
    row, name = index.get(entity, ({}, '目标待核对'))
    return name(catalog, row) if callable(name) else name


def _described(row, catalog, *, board=False):
    data = {'card_id': row.get('card_id'), 'name': _named(catalog, row), 'cost': _mana(row, catalog)}
    if board:
        data.update(attack=row.get('attack'), health=row.get('health'),
                    taunt=row.get('taunt') is True, divine_shield=row.get('divine_shield') is True)
    return data


def _context(position, catalog):
    own, enemy = position.get('own_hero') or {}, position.get('opponent_hero') or {}
    return {'mana': position.get('mana'), 'max_mana': position.get('max_mana'),
            'own_attack': position.get('own_board_attack'), 'opponent_attack': position.get('opponent_board_attack'),
            'own_health': own.get('health'), 'own_armor': own.get('armor'),
            'opponent_health': enemy.get('health'), 'opponent_armor': enemy.get('armor'),
            'own_hand_count': position.get('own_hand_count'), 'opponent_hand_count': position.get('opponent_hand_count'),
            'own_hand': [_described(row, catalog) for row in _rows(position, 'own_hand')],
            'own_board': [_described(row, catalog, board=True) for row in _rows(position, 'own_board')],
            'opponent_board': [_described(row, catalog, board=True) for row in _rows(position, 'opponent_board')]}


def _actual(decision, catalog):
    if decision.kind == 'end_turn':
        mana = decision.position.get('mana')
        suffix = f'，剩余 {mana} 费' if type(mana) is int and mana else ''
        return {'kind': 'end_turn', 'label': f'结束回合{suffix}'}
    entities = _indexed(decision.position)
    source = entities.get(decision.source, ({}, ''))[0]
    target = entities.get(decision.target, ({}, ''))[0]
    name = _label(entities, decision.source, catalog)
    prefix = {'play': '打出', 'hero_power': '使用', 'attack': ''}.get(decision.kind, '')
    label = prefix + name
    if decision.target is not None:
        label += f' → {_label(entities, decision.target, catalog)}'
    return {'kind': decision.kind, 'label': label, 'card_id': source.get('card_id'),
            'target_card_id': target.get('card_id'), 'mana': _mana(source, catalog) if decision.kind != 'attack' else None}


def _alternative(action, position):
    target = _indexed(position).get(action.get('target_id'), ({}, ''))[0]
    return {**action, 'target_card_id': target.get('card_id')}


def _known_first(action, position, catalog):
    source_id, target_id = action.get('source_entity_id'), action.get('target_id')
    if source_id is None:
        return False
    entities = _indexed(position)
    source = entities.get(source_id, ({}, ''))[0]
    if action['kind'] == 'attack':
        return (source.get('can_attack') is True and target_id is not None
                and target_id in (source.get('legal_targets') or ()))
    if action['kind'] not in {'play', 'hero_power'} or source.get('legal') is not True:
        return False
    cost, mana = _mana(source, catalog), _nat(position.get('mana'))
    if cost is None or mana is None or cost > mana:
        return False
    targets = source.get('legal_targets')
    if target_id is None:
        return not targets
    if targets is not None:
        return target_id in targets
    card = _card(catalog, source)
    effect = _effect(card.get('text') or '', card.get('text_en') or '')
    return target_id == (position.get('opponent_hero') or {}).get('entity_id') and effect.scope == 'face'


def _same(action, decision):
    return (action['kind'], action.get('source_entity_id'), action.get('target_id')) == (
        decision.kind, decision.source, decision.target)


def _last_position(remaining):
    if remaining[-1].kind == 'end_turn':
        return remaining[-1].position
    return {}


def _after_budget(position, catalog, amount, used):
    board_space = 7 - (position.get('own_board_slots') or len(_rows(position, 'own_board')))
    options = []
    if board_space > 0:
        for row in _rows(position, 'own_hand'):
            card = _card(catalog, row)
            cost = _mana(row, catalog)
            if (card.get('type') == 'MINION' and row.get('entity_id') != used and row.get('legal') is True
                    and not row.get('legal_targets') and cost is not None and cost <= amount):
                options.append((row, card, cost))
    if not options:
        return None
    row, card, cost = max(options, key=lambda item: ((item[1].get('attack') or 0) + (item[1].get('health') or 0), item[2]))
    return {'kind': 'play', 'source_entity_id': row['entity_id'], 'card_id': card['id'], 'mana': cost,
            'label': f'再考虑打出{card["name"]}', 'reason': '解场后若仍有合适的场位，可用剩余费用站场。'}


def _heal_amount(card):
    text = re.sub(r'\s+', '', card.get('text') or '')
    match = _DESTROY_HEAL.fullmatch(text) or _DESTROY_HEAL_EN.fullmatch(card.get('text_en') or '')
    return int(match[1]) if match else 0


def _defense(decision, remaining, trace, catalog):
    position = decision.position
    hero = position.get('own_hero') or {}
    hp = _health(hero)
    effective, mana = _effective(hero), _nat(position.get('mana'))
    threat = _nat(position.get('opponent_board_attack'))
    final = _last_position(remaining)
    final_health = _health(final.get('own_hero'))
    if (hp is None or effective is None or mana is None or threat is None or final_health is None
            or hp > 10 or threat < 2 or effective > threat + 3 or final_health > hp):
        return None
    initial_enemies = _rows(position, 'opponent_board')
    end_entities = {row.get('entity_id') for row in _rows(final, 'opponent_board')}
    for row in _rows(position, 'own_hand'):
        card = _card(catalog, row)
        heal, cost = _heal_amount(card), _mana(row, catalog)
        source = row.get('entity_id')
        if not heal or cost is None or cost > mana or any(item.source == source for item in remaining):
            continue
        for victim in sorted(initial_enemies, key=lambda unit: -(unit.get('attack') or 0)):
            target = victim.get('entity_id')
            attack, health = _nat(victim.get('attack')), _health(victim)
            if attack is None or health is None or attack < 2 or victim.get('reborn') or victim.get('immune'):
                continue
            needed = {'kind': 'play', 'source_entity_id': source, 'target_id': target, 'mana': cost,
                      'card_id': card['id'], 'label': f'打出{card["name"]} → {_named(catalog, victim)}'}
            if not _known_first(needed, position, catalog):
                continue
            maximum = _nat(hero.get('max_health'))
            if maximum is None or maximum - hp < 2:
                continue
            restored = min(heal, maximum - hp)
            after = hp + restored
            rationale = f'当时有 {mana} 费、{hp} 点生命。用 {cost} 费可清掉 {attack}/{health} 的{_named(catalog, victim)}，同时回 {restored} 点生命。'
            needed['reason'] = rationale
            path = [_alternative(needed, position)]
            if follow_up := _after_budget(position, catalog, mana - cost, source):
                path.append(follow_up)
            comparison = ('实际路线也清掉了该随从。' if target not in end_entities else '实际路线结束时这张随从仍在。')
            comparison += f'实际结束时我方 {final_health} 点生命，替代动作结算时可达 {after} 点。'
            final_effective = _effective(final.get('own_hero'))
            close = trace.terminal_turn == decision.turn + 1
            zero = trace.terminal_effective_health
            if close and type(zero) is int and zero <= 0 and final_effective is not None:
                observed = final_effective - zero
                comparison += f'随后的实际对手回合消耗了 {observed} 点生命与护甲；回血能增加应对余量。'
            return 90 + (15 if close else 0) + attack + restored, 'defense', '低血量时用同一张牌解场并回血', path, rationale, comparison
    return None


def _proof_lethal(decision, plan, remaining, catalog):
    position = decision.position
    actions = plan.get('actions') or ()
    if not plan.get('lethal') or (plan.get('benefits') or {}).get('estimated') or not actions:
        return None
    if not _known_first(actions[0], position, catalog) or (len(actions) == 1 and any(_same(actions[0], a) for a in remaining)):
        return None
    enemy_hero_id = (position.get('opponent_hero') or {}).get('entity_id')
    units = _indexed(position)
    if type(_effective(position.get('opponent_hero'))) is not int:
        return None
    # Only retain transparent lethal routes. Other simulated outcomes can depend
    # on triggers or randomized effects that the historical record cannot prove.
    for action in actions:
        source = units.get(action.get('source_entity_id'), ({}, ''))[0]
        victim = units.get(action.get('target_id'), ({}, ''))[0]
        card = _card(catalog, source)
        target_card = _card(catalog, victim)
        if not source or not victim or victim.get('reborn') or (action.get('target_id') != enemy_hero_id
                and ('DEATHRATTLE' in set(target_card.get('tags') or ()) or '亡语' in (target_card.get('text') or ''))):
            return None
        if action['kind'] == 'attack':
            if _nat(source.get('attack')) is None:
                return None
        elif action['kind'] in {'play', 'hero_power'}:
            effect = _effect(card.get('text') or '', card.get('text_en') or '')
            if effect.role not in {'damage', 'destroy'} or effect.scope not in {'enemy', 'face', 'minion'}:
                return None
        else:
            return None
    damage = (plan.get('benefits') or {}).get('enemy_hero_damage')
    health = _effective(position.get('opponent_hero'))
    rationale = f'对手当时有 {health} 点生命与护甲。已记录的可见伤害可按下面的顺序将其打到零。'
    impact = f'模型累计核算约 {damage:g} 点打脸伤害。' if isinstance(damage, (float, int)) else '这条路线在可见信息下达到斩杀线。'
    return 120, 'lethal', '可见伤害达到斩杀线', [_alternative(action, position) for action in actions], rationale, impact


def _attack_only(position, source):
    def allowed(row):
        return {**row, 'can_attack': row.get('entity_id') == source and row.get('can_attack') is True} if row else row

    return {**position, 'own_hand': (), 'hero_power': None, 'own_hero': allowed(position.get('own_hero')),
            'own_board': [allowed(row) for row in _rows(position, 'own_board')]}


def _redirect(decision, remaining, catalog, available):
    position = decision.position
    entities = _indexed(position)
    source = entities.get(decision.source, ({}, ''))[0]
    if len(source.get('legal_targets') or ()) < 2 or not source.get('can_attack'):
        return None
    plan = recommend_turn(_attack_only(position, decision.source), catalog, budget_seconds=min(.025, available))
    if not (actions := plan['actions']):
        return None
    action = actions[0]
    if not _known_first(action, position, catalog) or any(_same(action, row) for row in remaining):
        return None
    actual = entities.get(decision.target, ({}, ''))[0]
    target = entities.get(action.get('target_id'), ({}, ''))[0]
    enemy_hero = (position.get('opponent_hero') or {}).get('entity_id')
    attack = _nat(source.get('attack'))
    if not (actual and target and attack):
        return None
    current_face = decision.target == enemy_hero
    alternate_face = action.get('target_id') == enemy_hero
    if current_face and not alternate_face:
        pressure = _nat(target.get('attack'))
        if pressure is None or (target.get('divine_shield') or target.get('reborn')):
            return None
        label = f'考虑优先处理{_named(catalog, target)}'
        reason = action['reason']
        impact = f'放弃本次 {attack} 点打脸压力，换掉该随从至多可少承受 {pressure} 点可见场攻。'
        return 51 + pressure, 'attack_trade', label, [_alternative(action, position)], reason, impact
    if alternate_face and not current_face:
        if not _nat(actual.get('health')) or attack < 2:
            return None
        label = '换目标可把伤害留给敌方英雄'
        reason = (f'当时也能攻击敌方英雄。模型认为这次交换的场面收益低于 {attack} 点直接伤害。')
        impact = f'预计打脸 {attack} 点，代价是将{_named(catalog, actual)}留在场上。'
        return 44 + attack / 2, 'attack_face', label, [_alternative(action, position)], reason, impact
    return None


def _afterward_trade(decision, remaining, match, catalog):
    if decision.kind != 'attack':
        return None
    position = decision.position
    hero = position.get('opponent_hero') or {}
    if hero.get('entity_id') != decision.target:
        return None
    response = next((card for event in match.get('plays') or () if event.get('side') == 'opponent'
                     and event.get('turn') == decision.turn + 1 and (card := _card(catalog, event))
                     and _DEATHRATTLE_SPREAD.search((card.get('text') or '') + ' ' + (card.get('text_en') or ''))), None)
    if not response:
        return None
    face_sources = {item.source for item in remaining if item.kind == 'attack' and item.target == decision.target}
    actors = [row for row in _rows(position, 'own_board') if row.get('can_attack') is True
              and row.get('entity_id') in face_sources and (_nat(row.get('attack')) or 0) > 0]
    enemy_health = _effective(hero)
    if len(actors) < 2 or enemy_health is None or sum(row.get('attack') or 0 for row in actors) >= enemy_health:
        return None
    candidates = []
    for target in _rows(position, 'opponent_board'):
        if any(target.get(key) for key in ('divine_shield', 'reborn', 'immune', 'poisonous', 'dormant')):
            continue
        card = _card(catalog, target)
        if not card or '亡语' in (card.get('text') or '') or 'DEATHRATTLE' in set(card.get('tags') or ()):
            continue
        attack, health = _nat(target.get('attack')), _health(target)
        if attack is None or health is None:
            continue
        for actor in actors:
            if (target.get('entity_id') in (actor.get('legal_targets') or ()) and health <= actor['attack']
                    and (_health(actor) or 0) > attack):
                candidates.append((actor, target))
    pair = next(((one, two) for one in candidates for two in candidates
                 if one[0]['entity_id'] != two[0]['entity_id'] and one[1]['entity_id'] != two[1]['entity_id']), None)
    old_attack = _nat(position.get('opponent_board_attack'))
    if pair is None or old_attack is None:
        return None
    alternatives = [{'kind': 'attack', 'label': f'{_named(catalog, actor)} → {_named(catalog, victim)}',
                     'reason': '当时是合法目标，按可见攻防交换后我方攻击者仍存活。',
                     'source_entity_id': actor['entity_id'], 'target_id': victim['entity_id'],
                     'card_id': actor.get('card_id'), 'target_card_id': victim.get('card_id')}
                    for actor, victim in pair]
    victims = '、'.join(_named(catalog, victim) for _, victim in pair)
    cost = sum(actor['attack'] for actor, _ in pair)
    end_attack = max(0, old_attack - sum(victim['attack'] for _, victim in pair))
    rationale = f'两次攻击实际选择打脸。把攻击分给{victims}可清掉两张随从，已核对两名攻击者都能存活。'
    impact = (f'机会成本是 {cost} 点打脸伤害，敌方当时场攻可由 {old_attack} 降到 {end_attack}。'
              f'下一回合对手实际打出了{response["name"]}。这是事后核对到的联动风险，清掉小随从会减少可用传播对象。')
    return 82 + old_attack - end_attack, 'replay_trade', '低损耗交换可减少后续亡语联动目标', alternatives, rationale, impact


def _unused_mana(decision, plan, catalog):
    position = decision.position
    if not (actions := plan.get('actions')):
        return None
    first = actions[0]
    if not _known_first(first, position, catalog):
        return None
    source = _indexed(position).get(first.get('source_entity_id'), ({}, ''))[0]
    card = _card(catalog, source)
    mana, cost = _nat(position.get('mana')), _mana(source, catalog)
    if first['kind'] == 'play' and card.get('type') == 'MINION' and cost and mana:
        attack, health = _nat(card.get('attack')), _nat(card.get('health'))
        if attack is None or health is None or attack + health < 3:
            return None
        rationale = f'实际结束时还有 {mana} 费，{card["name"]}当时合法且只需 {cost} 费。'
        impact = f'用剩余费用建立一个 {attack}/{health} 的随从。若想防清场，也可以保留这张牌。'
        return 64 + cost, 'unused_mana', '结束回合前还有站场动作', [_alternative(first, position)], rationale, impact
    if first['kind'] == 'hero_power' and cost and mana:
        effect = _effect(card.get('text') or '', card.get('text_en') or '')
        if effect.role not in {'damage', 'summon'}:
            return None
        rationale = f'日志记录结束时还剩 {mana} 费，英雄技能可用且消耗 {cost} 费。'
        return 50 + effect.amount, 'unused_power', '可用英雄技能利用余费', [_alternative(first, position)], rationale, first['reason']
    if first['kind'] == 'attack' and (_nat(source.get('attack')) or 0) >= 3:
        rationale = '实际选择结束回合，当时仍有一个可攻击的角色。'
        return 43, 'unused_attack', '结束前还可利用一次攻击', [_alternative(first, position)], rationale, first['reason']
    return None


def _tempo(decision, plan, remaining, catalog):
    position = decision.position
    if decision.kind != 'play' or not (actions := plan.get('actions')):
        return None
    first = actions[0]
    if first['kind'] != 'play' or any(_same(first, row) for row in remaining) or not _known_first(first, position, catalog):
        return None
    indexed = _indexed(position)
    actual = _card(catalog, indexed.get(decision.source, ({}, ''))[0])
    source = indexed.get(first.get('source_entity_id'), ({}, ''))[0]
    alternate = _card(catalog, source)
    if actual.get('type') != 'SPELL' or alternate.get('type') != 'MINION':
        return None
    text = actual.get('text') or ''
    if not (_PICK_RESOURCE.match(text) or _effect(text, actual.get('text_en') or '').role == 'resource'):
        return None
    own_attack, enemy_attack = _nat(position.get('own_board_attack')), _nat(position.get('opponent_board_attack'))
    if own_attack is None or enemy_attack is None or own_attack > enemy_attack + 1:
        return None
    cost = _mana(source, catalog)
    rationale = f'当时我方场攻 {own_attack}，对方场攻 {enemy_attack}。实际先用{actual["name"]}补资源。'
    impact = f'可以先花 {cost} 费打出{alternate["name"]}抢场，再判断剩余费用是否足以补牌。'
    return 53 + (enemy_attack - own_attack), 'tempo', '场面承压时可先站场', [_alternative(first, position)], rationale, impact


def _turn_row(decision, remaining, number, finding, match, catalog):
    score, category, headline, alternatives, rationale, impact = finding
    opponent = []
    for row in match.get('plays') or ():
        if row.get('side') == 'opponent' and row.get('turn') == decision.turn + 1:
            opponent.append({'kind': 'play', 'label': _named(catalog, row), 'card_id': row.get('card_id')})
    return score, {'turn': decision.turn, 'own_turn': (decision.turn + 1) // 2, 'index': number,
                   'category': category, 'headline': headline, 'position': _context(decision.position, catalog),
                   'actual_actions': [_actual(row, catalog) for row in remaining], 'alternative_actions': alternatives,
                   'opponent_actions': opponent, 'rationale': rationale, 'impact': impact}


def _empty(match_id, status, summary, **coverage):
    return {'version': TACTICAL_REVIEW_VERSION, 'match_id': match_id, 'status': status, 'summary': summary,
            'evidence_note': _EVIDENCE, 'turns': [],
            'coverage': {'decision_count': 0, 'reviewed_count': 0, 'turn_count': 0, **coverage}}


def _review_trace(match, trace, catalog, *, deadline):
    match_id = match['match_id']
    if not trace or not trace.decisions:
        return _empty(match_id, 'unavailable', '这场的操作日志尚未补齐。现有出牌时间线仍可查看。')
    groups = defaultdict(list)
    for decision in trace.decisions:
        groups[decision.turn].append(decision)
    found, reviewed = [], 0
    for turn in sorted(groups, reverse=True):
        if perf_counter() >= deadline:
            break
        events = groups[turn]
        best = None
        for number, decision in enumerate(events, 1):
            available = deadline - perf_counter()
            if available <= 0:
                break
            remaining = events[number - 1:]
            reviewed += 1
            candidate = _defense(decision, remaining, trace, catalog)
            if number == 1 or decision.kind in {'end_turn', 'play'}:
                position = decision.position
                plan = recommend_turn(position, catalog, budget_seconds=min(.055, max(0, deadline - perf_counter())))
                lethal = _proof_lethal(decision, plan, remaining, catalog)
                tactic = (_unused_mana(decision, plan, catalog) if decision.kind == 'end_turn'
                          else _tempo(decision, plan, remaining, catalog))
                candidate = max((c for c in (candidate, lethal, tactic) if c), default=None, key=lambda c: c[0])
            elif decision.kind == 'attack':
                target = _redirect(decision, remaining, catalog, min(available, max(0, deadline - perf_counter())))
                candidate = max((c for c in (candidate, target) if c), default=None, key=lambda c: c[0])
            if aftermath := _afterward_trade(decision, remaining, match, catalog):
                candidate = max((c for c in (candidate, aftermath) if c), key=lambda c: c[0])
            if candidate and (best is None or candidate[0] > best[0]):
                best = _turn_row(decision, remaining, number, candidate, match, catalog)
        if best:
            found.append(best)
    limited = not trace.complete or reviewed < len(trace.decisions)
    status = 'limited' if limited else 'reviewed'
    report = _empty(match_id, status, '', decision_count=len(trace.decisions), reviewed_count=reviewed,
                    turn_count=len(groups), skipped_count=trace.skipped, complete_log=trace.complete)
    chosen = sorted(found, key=lambda item: item[0], reverse=True)[:_MAX_TURNS_SHOWN]
    report['turns'] = sorted((row for _, row in chosen), key=lambda row: row['turn'])
    summary = f'核对了 {len(groups)} 个我方回合、{reviewed} 次实际决策。'
    if chosen:
        summary += f'列出 {len(chosen)} 个最值得回看的决策点。'
    else:
        summary += '当前证据里没有足够明确的替代动作。'
    if trace.skipped:
        summary += f'另有 {trace.skipped} 个操作缺少可配对的证据。'
    if limited:
        summary += '部分回合仍待补齐。'
    report['summary'] = summary
    return report


def build_tactical_reviews(game_directory, matches, cards, *, budget_seconds=8.0):
    """Return separately persistable tactical reports for verified defeats."""
    losses = [row for row in matches if row.get('outcome') == 'loss' and row.get('match_id')]
    if not losses:
        return {}
    seconds = max(0.0, min(30.0, float(budget_seconds)))
    start = perf_counter()
    deadline = start + seconds
    traces, timed_out = read_tactical_traces(game_directory, (row['match_id'] for row in losses),
                                            deadline=start + seconds * .55)
    catalog = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards}
    result = {}
    for index, match in enumerate(losses):
        identifier = match['match_id']
        if identifier not in traces and timed_out:
            result[identifier] = _empty(identifier, 'limited', '本次扫描尚未定位到这局的操作日志。')
            continue
        now = perf_counter()
        limit = now + max(0, deadline - now) / (len(losses) - index)
        result[identifier] = _review_trace(match, traces.get(identifier), catalog, deadline=limit)
    return result
