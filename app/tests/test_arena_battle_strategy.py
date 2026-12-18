from time import perf_counter
import unittest

from arena_battle_strategy import CARD_VALUE, _strategy_cue, _unit, aoe_impact, minion_quality, recommend_turn, visible_card_effect


def card(identifier, name, kind, cost, attack=0, health=0, text='', mechanics=()):
    return dict(id=identifier, name=name, type=kind, cost=cost, attack=attack, health=health,
                text=text, mechanics=mechanics)


CARDS = {row['id']: row for row in (
    card('TIME_060', '量子反稳定机', 'MINION', 3, 4, 9, '本随从受到的所有伤害翻倍。'),
    card('RLK_024', '灵界打击', 'SPELL', 4, text='吸血 对一个随从造成$6点伤害。', mechanics=('LIFESTEAL',)),
    card('DEEP_018', '魔菇采掘', 'SPELL', 2, text='使一个随从获得圣盾。发掘一个宝藏。'),
    card('HERO_04aphp', '援军', 'HERO_POWER', 2, text='英雄技能 召唤一个{0}的白银之手新兵。'),
    card('CS2_101t2', '白银之手新兵', 'MINION', 1, 1, 1),
    card('BE_153t', '最终清算', 'SPELL', 2, text='吸血。对所有敌方随从造成$3点伤害。'),
    card('DEEP_999t3', '世界之柱碎片', 'SPELL', 3, text='发现一个元素并召唤，并将其余的置入你的手牌。'),
    card('VAC_445', '食尸鬼之夜', 'SPELL', 4, text='召唤五个1/1的食尸鬼并使其攻击随机敌人。'),
    card('VAC_425', '大地之末号', 'LOCATION', 4, health=5,
         text='造成3点伤害，随机分配到所有敌人身上。在一个友方随从死亡后，重新开启本地标。'),
    card('HERO_11bp2', '食尸鬼狂暴', 'HERO_POWER', 2, text='英雄技能 召唤一个2/1并具有冲锋的食尸鬼。它会在回合结束时死亡。'),
    card('VAC_438', '旅行社职员', 'MINION', 2, 2, 2, '战吼：发现一张任意职业的地标牌。'),
    card('body', '战地步兵', 'MINION', 3, 3, 4),
    card('cheap', '轻装斥候', 'MINION', 1, 1, 1),
    card('porter', '笨拙的搬运工', 'MINION', 3, 3, 3, '嘲讽。战吼：如果你的手牌中有法力值消耗大于或等于（5）点的法术牌，召唤一个本随从的复制。', ('TAUNT',)),
    card('END_004', '愤怒残魂', 'MINION', 7, 5, 4, '在本回合中每有一个随从死亡，本牌的法力值消耗便减少（1）点。战吼：&抽两张牌。'),
    card('large', '后援巨人', 'MINION', 7, 7, 8),
    card('premium', '战场巨龙', 'MINION', 8, 8, 9, '圣盾。扰魔。亡语：抽一张牌。'),
    card('weak_large', '迟钝巨人', 'MINION', 8, 4, 4),
    card('small', '见习卫兵', 'MINION', 2, 2, 2),
    card('combo', '连击刺客', 'MINION', 3, 3, 3, '连击：抽一张牌。', ('COMBO',)),
    card('engine', '资源引擎', 'MINION', 1, 0, 1, '每当你施放一个法术，抽一张牌。'),
    card('death', '亡语资源', 'MINION', 1, 0, 1, '亡语：抽一张牌。', ('DEATHRATTLE',)),
    card('removal', '精准法术', 'SPELL', 2, text='对一个敌方随从造成3点伤害。'),
    card('CORE_EX1_309', '灵魂虹吸', 'SPELL', 4, text='消灭一个随从，为你的英雄恢复#3点生命值。'),
    card('bolt', '火焰法术', 'SPELL', 2, text='造成3点伤害。'),
    card('WW_001t', '石头', 'SPELL', 1, text='造成$3点伤害。'),
    card('WW_352', '自埋自收', 'SPELL', 3, text='造成$3点 伤害。发掘一个 宝藏。'),
    card('VAC_427', '甜筒殡淇淋', 'SPELL', 2, text='造成$3点伤害。消耗3份残骸，在你的回合结束时将本牌移回你的手牌。'),
    card('CS2_024', '寒冰箭', 'SPELL', 2, text='对一个角色造成$3点伤害，并使其冻结。'),
    card('RLK_067', '堕落的灰烬使者', 'WEAPON', 6, 6, 3),
    card('CS2_029', '火球术', 'SPELL', 4, text='造成$6点伤害。'),
    card('EX1_066', '酸性沼泽软泥怪', 'MINION', 2, 3, 2),
    card('EX1_045', '上古看守者', 'MINION', 2, 4, 5, '无法攻击。'),
    card('discover', '发现法术', 'SPELL', 1, text='发现一张法术牌。'),
    card('CS2_032', '烈焰风暴', 'SPELL', 6, text='对所有敌方随从造成$5点伤害。'),
    card('CS2_062', '地狱烈焰', 'SPELL', 4, text='对所有角色造成$3点伤害。'),
    card('CS2_093', '奉献', 'SPELL', 4, text='对所有敌人造成$2点伤害。'),
    card('EX1_259', '闪电风暴', 'SPELL', 3, text='对所有敌方随从造成$3点伤害，过载：（1）'),
    card('area_body', '火焰统帅', 'MINION', 6, 5, 6, '战吼：对所有敌方随从造成$2点伤害。'),
    card('coin', '幸运币', 'SPELL', 0, text='在本回合中，获得一个 法力水晶。'),
    card('power', '英雄技能', 'HERO_POWER', 2),
    card('HERO_07bp', '生命分流', 'HERO_POWER', 2, text='英雄技能 抽一张牌并受到$2点伤害。'),
    card('HERO_07aqhp', '生命分流', 'HERO_POWER', 2, text='英雄技能 抽一张牌并受到$2点伤害。'),
    card('HERO_05bp', '稳固射击', 'HERO_POWER', 2, text='英雄技能 对敌方英雄造成$2点伤害。'),
    card('BE_204', '滑行者巨怪', 'MINION', 6, 6, 7, '嘲讽。战吼：选择并触发一项克苏恩的技能。'),
    card('UNG_809', '火羽精灵', 'MINION', 1, 1, 2, '战吼：将一张1/2的元素牌置入你的手牌。'),
    card('UNG_809t1', '烈焰元素', 'MINION', 1, 1, 2),
    card('CS2_189', '精灵弓箭手', 'MINION', 1, 1, 1, '战吼：造成$1点伤害。'),
    card('draw_two', '深入补给', 'MINION', 3, 1, 1, '战吼：抽$2张牌。'),
    card('VAC_436', '脆骨海盗', 'MINION', 2, 1, 4, '每当你使用一张亡语随从牌时，使其获得复生。'),
    card('deepbolt', '精准射击', 'SPELL', 2, text='对一个敌方随从造成4点伤害。'),
    card('CS2_012', '横扫', 'SPELL', 4, text='对一个敌人造成$4点伤害，并对所有其他敌人 造成$1点伤害。'),
    card('CS2_022', '变形术', 'SPELL', 4, text='使一个随从变形成为1/1的绵羊。'),
    card('EX1_245', '大地震击', 'SPELL', 1, text='沉默一个随从，并对其造成$1点伤害。'),
    card('CS2_009', '野性印记', 'SPELL', 2, text='使一个随从获得嘲讽和+2/+3。（+2攻击力/+3生命值）'),
    card('troops', '双卫突围', 'SPELL', 2, text='召唤两个2/2并具有嘲讽的随从。'),
    card('rally', '全体动员', 'SPELL', 2, text='使你的所有随从获得+1/+1。'),
    card('damage_draw', '作战情报', 'SPELL', 3, text='对一个敌方随从造成3点伤害。抽两张牌。'),
    card('CORE_EX1_567', '毁灭之锤', 'WEAPON', 5, 2, 8, '风怒，过载：（2）', ('WINDFURY', 'OVERLOAD')),
    card('CORE_CS2_045', '石化武器', 'SPELL', 2, text='在本回合中，使一个友方角色获得+3攻击力。'),
    card('CORE_EX1_116', '火车王里诺艾', 'MINION', 5, 6, 2, '冲锋，战吼：为你的对手召唤两条1/1的雏龙。', ('CHARGE',)),
    card('CS2_106', '炽炎战斧', 'WEAPON', 2, 3, 2),
    card('CORE_CS2_097', '真银圣剑', 'WEAPON', 4, 4, 2, '每当你的英雄进攻，便为其恢复#3点生命值。'),
    card('VAN_CS2_097', '真银圣剑', 'WEAPON', 4, 4, 2, '每当你的英雄进攻，便为其恢复#2点生命值。'),
    card('TTN_467', '匠人之锤', 'WEAPON', 4, 3, 3, '每当你的英雄攻击时，便获得4点 护甲值。'),
    card('weapon_upgrade', '武器改装', 'SPELL', 1, text='使你的武器获得+1/+1。'),
    card('HERO_03bp', '匕首精通', 'HERO_POWER', 2, text='英雄技能 装备一把1/2的 匕首。'),
    card('HERO_06bp', '变形', 'HERO_POWER', 2, text='英雄技能 本回合+$a1攻击力。+$d1护甲值。'),
    card('CORE_CFM_790', '卑劣的脏鼠', 'MINION', 2, 2, 6, '嘲讽。', ('TAUNT',)),
    card('BE_228', '祖拉玛特的仆从', 'MINION', 1, 1, 2, '战吼： 沉默一个随从。'),
    card('BE_222t', '虚翼龙鹰', 'MINION', 3, 3, 4, '吸血'),
    card('CORE_BAR_313', '安瑟祭司', 'MINION', 5, 5, 5, '嘲讽。战吼：如果你在本回合中恢复过生命值，&获得+3/+3。'),
    card('HERO_09bp', '次级治疗术', 'HERO_POWER', 2, text='英雄技能 恢复$2点生命值。'),
    card('BE_183', '起源大厅', 'SPELL', 8,
         text='吸血。造成$8点伤害，随机分配到所有敌人身上。召唤一个法力值消耗为（8）的随从。'),
    card('END_010', '暮光时空撕裂者', 'MINION', 6, 7, 7,
         '抉择：将所有其他随从的攻击力变为1；或者生命值变为1。'),
    card('CORE_BT_292', '阿达尔之手', 'SPELL', 2, text='使一个随从获得+2/+1。 抽一张牌。'),
    card('steady_weapon', '实战长刃', 'WEAPON', 4, 4, 2),
    card('four_drop', '坚守卫兵', 'MINION', 4, 4, 5),
    card('matching_summon', '呼叫援兵', 'SPELL', 3, text='召唤一个3/4的随从。'),
    card('strong_summon', '重装援兵', 'SPELL', 3, text='召唤一个4/6的随从。'),
    card('pure_draw', '整补军需', 'SPELL', 4, text='抽3张牌。'),
    card('big_removal', '精确清除', 'SPELL', 4, text='消灭一个敌方随从。'),
)}


def hand(*identifiers):
    return [{'entity_id': 20 + index, 'card_id': identifier} for index, identifier in enumerate(identifiers)]


def minion(identifier, attack, health, at, **state):
    return dict(entity_id=identifier, card_id=at, attack=attack, health=health, **state)


def position(**overrides):
    base = {'own_turn': True, 'decision_ready': True, 'turn_started_at': 1800000000,
            'own_hand': [], 'own_board': [], 'opponent_board': [], 'mana': 6, 'max_mana': 6,
            'next_mana': 7, 'own_hero': {'entity_id': 1, 'health': 25, 'armor': 0},
            'opponent_hero': {'entity_id': 2, 'health': 22, 'armor': 0},
            'own_hand_count': 3, 'opponent_hand_count': 4}
    return {**base, **overrides}


def strategy(**overrides):
    return recommend_turn(position(**overrides), CARDS)


def edge(entity=55, *, durability=5, ready=True, error=None):
    return {'entity_id': entity, 'card_id': 'VAC_425', 'card_type': 'LOCATION', 'durability': durability,
            'ready': ready, 'exhausted': not ready if ready is not None else None, 'play_error': error}


def effect_menu():
    return {'kind': 'effect', 'source_entity_id': 3, 'source_card_id': 'BE_204',
            'options': [{'card_id': f'BE_013t{i}'} for i in range(1, 5)]}


def weapon_position(*, hp=15, hero=None, board=None, opponent=None, hand_rows=None):
    own = [minion(i, 3, 2, 'body', can_attack=True, legal_targets=[2]) for i in (10, 11)]
    rows = [{'entity_id': 20, 'card_id': 'CORE_EX1_567', 'legal': True},
            {'entity_id': 21, 'card_id': 'CORE_CS2_045', 'legal': True, 'legal_targets': [1, 10, 11]}]
    return position(mana=9, max_mana=9, next_mana=10, own_board=own if board is None else board,
                    own_hand=rows if hand_rows is None else hand_rows,
                    own_hero={'entity_id': 1, 'attack': 0, 'health': 28, 'armor': 0, 'can_attack': False,
                              'attacks_used': 0, 'attack_permitted': True, **(hero or {})},
                    opponent_hero={'entity_id': 2, 'health': hp, 'armor': 0, **(opponent or {})})


class BattleStrategyTests(unittest.TestCase):
    def test_direct_spells_beat_weapon_and_recalculate_after_each_action(self):
        spells = [dict(row, legal=True, legal_targets=(2, 10), play_error='NONE')
                  for row in hand('WW_001t', 'WW_352', 'VAC_427')]
        spells[2]['origin'] = 'generated'
        for n, (mana, hp, total, cost) in enumerate(((7, 7, 9, 6), (6, 4, 6, 5), (3, 1, 3, 2))):
            plan = strategy(mana=mana, own_hand=[*spells[n:], dict(entity_id=33, card_id='RLK_067')],
                            opponent_hero={'entity_id': 2, 'health': hp, 'armor': 0})
            self.assertTrue(plan['lethal'])
            self.assertEqual(plan['spell_damage'], total)
            self.assertEqual(plan['benefits']['enemy_hero_damage'], total)
            self.assertEqual(plan['remaining_mana'], mana - cost)
            self.assertIn('法术斩杀', plan['strategy_cue'])
            self.assertEqual([a['target_id'] for a in plan['actions']], [2] * (3 - n))
            self.assertFalse(plan['next_turn'])

    def test_burn_uses_live_cost_duplicate_copies_and_armor_even_at_zero_search_budget(self):
        rows = [dict(r, cost=1, legal_targets=[2]) for r in hand(*(['bolt'] * 8 + ['CS2_029', 'CS2_029']))]
        view = position(mana=2, own_hand=rows, opponent_hero=dict(entity_id=2, health=10, armor=2),
                        opponent_board=[minion(13, 4, 9, 'body', taunt=True)])
        plan = recommend_turn(view, CARDS, budget_seconds=0)
        self.assertTrue(plan['lethal'])
        self.assertEqual([a['source_entity_id'] for a in plan['actions']], [28, 29])
        view['opponent_hero']['armor'] = 3
        short = recommend_turn(view, CARDS)
        self.assertFalse(short['lethal'])
        self.assertEqual(short['spell_max'], 12)

    def test_no_false_burn_from_illegal_targets_shields_random_damage_or_unsettled_turns(self):
        row = dict(hand('CS2_024')[0], legal_targets=[2])
        view = position(own_hand=[row], opponent_hero=dict(entity_id=2, health=3))
        self.assertTrue(strategy(**view)['lethal'])
        for change in ({'mana': 1}, {'opponent_secret_count': 1}, {'own_turn': False}, {'decision_ready': False},
                       {'own_hand': [dict(row, legal=False)]}, {'own_hand': [dict(row, legal_targets=[1, 3])]},
                       {'own_hand': hand('bolt')}, {'own_hand': [dict(row, card_id='removal')]},
                       *({'opponent_hero': dict(view['opponent_hero'], **{tag: True})}
                         for tag in ('immune', 'elusive', 'divine_shield'))):
            self.assertFalse(strategy(**{**view, **change})['lethal'], change)
        for text in ('造成$3点伤害，随机分配到所有敌人身上。', '如果你有武器，造成$3点伤害。',
                     '造成$3点伤害。如果没有随从，则改为造成1点伤害。'):
            self.assertFalse(visible_card_effect(dict(type='SPELL', text=text)).role)

    def test_spell_shield_break_and_mixed_damage(self):
        spells = [dict(row, legal_targets=[2]) for row in hand('CS2_029', 'WW_001t')]
        plan = strategy(own_hand=spells, opponent_hero=dict(entity_id=2, health=6, divine_shield=True))
        self.assertTrue(plan['lethal'])
        self.assertEqual([a['spell_damage'] for a in plan['actions']], [0, 6])
        mixed = strategy(own_hand=spells[1:], own_board=[minion(10, 3, 3, 'body', can_attack=True, legal_targets=[2])],
                         opponent_hero=dict(entity_id=2, health=6))
        self.assertTrue(mixed['lethal'])
        self.assertEqual(mixed['spell_damage'], 3)
        self.assertEqual(mixed['benefits']['enemy_hero_damage'], 6)

    def test_next_turn_selects_real_target_and_then_fills_mana(self):
        plan = strategy(own_turn=False, mana=2, max_mana=5, next_mana=6,
                        own_hand=hand('CS2_029', 'EX1_066'), opponent_board=[minion(12, 6, 5, 'engine')])
        self.assertEqual([], plan['actions'])
        self.assertEqual([('CS2_029', 4, 12), ('EX1_066', 2, None)],
                         [(a['card_id'], a['mana'], a.get('target_id')) for a in plan['next_turn']])
        self.assertTrue(all(a['kind'] == 'plan' and a['projected_kind'] == 'play' and a['conditional']
                            for a in plan['next_turn']))
        self.assertEqual('先解场，再站场', plan['next_strategy_cue'])
        self.assertIn('对手行动和抽牌后将重新计算', plan['next_summary'])

    def test_next_turn_can_plan_target_after_creating_a_friendly_minion(self):
        buff = {'entity_id': 21, 'card_id': 'CORE_BT_292', 'legal': False,
                'play_error': 'REQ_MINION_TARGET', 'legal_targets': []}
        plan = strategy(own_turn=False, next_mana=5, own_hand=[*hand('body'), buff])
        self.assertEqual(['body', 'CORE_BT_292'], [a['card_id'] for a in plan['next_turn']])
        self.assertEqual(20, plan['next_turn'][1]['target_id'])
        no_target = strategy(own_turn=False, next_mana=5, own_hand=[buff, *hand('removal')])
        self.assertFalse(no_target['next_turn'])

    def test_next_turn_uses_coin_when_needed_and_never_replays_a_consumed_card(self):
        plan = strategy(own_turn=False, mana=1, next_mana=2, own_hand=hand('coin', 'body'))
        self.assertEqual(['coin', 'body'], [a['card_id'] for a in plan['next_turn']])
        self.assertEqual([0, 3], [a['mana'] for a in plan['next_turn']])
        spent = strategy(mana=2, next_mana=3, own_hand=hand('small'))
        self.assertEqual(['small'], [a['card_id'] for a in spent['actions']])
        self.assertEqual(['attack'], [a['projected_kind'] for a in spent['next_turn']])

    def test_next_turn_does_not_reuse_spent_or_unobserved_weapon_durability(self):
        hero = {'entity_id': 1, 'health': 25, 'attack': 3, 'can_attack': True, 'legal_targets': [2]}
        axe = {'card_id': 'CS2_106', 'attack': 3, 'durability': 1}
        spent = strategy(mana=0, own_hero=hero, own_weapon=axe)
        self.assertEqual(['attack'], [a['kind'] for a in spent['actions']])
        self.assertFalse(spent['next_turn'])
        unknown = strategy(own_turn=False, own_hero=hero, own_weapon={**axe, 'durability': None})
        self.assertFalse(unknown['next_turn'])
        block = minion(12, None, 2, 'small', taunt=True)
        unsafe = strategy(own_turn=False, own_hero={**hero, 'health': 2}, own_weapon=axe, opponent_board=[block])
        self.assertFalse(unsafe['next_turn'])

    def test_next_turn_gains_slot_after_ghoul_expires_and_respects_occupied_locations(self):
        stalled = [minion(i, 1, 1, 'cheap', cant_attack=True) for i in range(3, 9)]
        ghoul = minion(29, 1, 1, 'HERO_11bpt')
        expired = strategy(mana=0, next_mana=2, own_hand=hand('small'), own_board=stalled + [ghoul], own_board_slots=7)
        self.assertEqual('small', expired['next_turn'][0]['card_id'])
        occupied = strategy(mana=0, next_mana=2, own_hand=hand('small'), own_board=stalled,
                            own_locations=[edge(ready=False)], own_board_slots=7)
        self.assertFalse(occupied['next_turn'])

    def test_next_turn_preserves_permanent_attack_restrictions_and_removes_temporary_attack(self):
        blocked = strategy(own_turn=False, own_board=[minion(11, 4, 5, 'EX1_045'),
                           minion(12, 4, 5, 'body', frozen=True), minion(13, 4, 5, 'body', titan=True)])
        self.assertFalse(blocked['next_turn'])
        body = minion(11, 2, 2, 'small', can_attack=True, legal_targets=[2])
        buff = {'entity_id': 21, 'card_id': 'CORE_CS2_045', 'legal': True, 'legal_targets': [11]}
        boosted = strategy(mana=2, next_mana=1, own_board=[body], own_hand=[buff])
        self.assertEqual(['play', 'attack'], [a['kind'] for a in boosted['actions']])
        self.assertIn('2 点英雄伤害', boosted['next_turn'][0]['reason'])

    def test_next_turn_waits_for_deathrattle_and_location_cooldown(self):
        uncertain = strategy(mana=2, next_mana=3, own_hand=hand('removal', 'body'),
                             opponent_board=[minion(12, 3, 2, 'death')])
        self.assertIn('亡语待结算', uncertain['next_summary'])
        self.assertFalse(uncertain['next_turn'])
        cooling = strategy(mana=0, next_mana=3, own_locations=[edge()])
        self.assertEqual(['location'], [a['kind'] for a in cooling['actions']])
        self.assertFalse(cooling['next_turn'])
    def test_horizon_edge_can_activate_right_after_playing(self):
        plan = strategy(mana=4, own_hand=hand('VAC_425'), opponent_hero={'entity_id': 2, 'health': 3})
        self.assertTrue(plan['lethal'])
        self.assertEqual([('play', 4), ('location', 0)], [(a['kind'], a['mana']) for a in plan['actions']])
        use = plan['actions'][-1]
        self.assertEqual(use['source_entity_id'], 20)
        self.assertEqual(use['durability_remaining'], 4)
        self.assertEqual(plan['benefits']['location_damage_now'], 3)
        self.assertEqual(plan['benefits']['location_damage_remaining'], 12)

    def test_horizon_edge_reopens_only_after_confirmed_friendly_death(self):
        closed = edge(durability=3, ready=False, error='REQ_NOT_EXHAUSTED_LOCATION')
        base = {'mana': 0, 'own_locations': [closed], 'opponent_hero': {'entity_id': 2, 'health': 3},
                'opponent_board': [minion(12, 1, 1, 'cheap')]}
        ally = minion(11, 1, 1, 'cheap', can_attack=True, legal_targets=[12, 2])
        mutual = strategy(**base, own_board=[ally])
        self.assertTrue(mutual['lethal'])
        self.assertEqual([('attack', 12), ('location', None)],
                         [(a['kind'], a.get('target_id')) for a in mutual['actions']])
        self.assertIn('友方随从死亡', mutual['actions'][0]['reason'])
        self.assertEqual(mutual['benefits']['location_charges_remaining'], 2)
        enemy_only = strategy(**base, own_board=[{**ally, 'health': 2}])
        self.assertFalse(any(a['kind'] == 'location' for a in enemy_only['actions']))
        shielded = strategy(**base, own_board=[{**ally, 'divine_shield': True}])
        self.assertFalse(any(a['kind'] == 'location' for a in shielded['actions']))

    def test_horizon_edge_waits_for_random_results_instead_of_promising_lethal(self):
        base = {'mana': 0, 'own_locations': [edge(durability=2)], 'opponent_hero': {'entity_id': 2, 'health': 2}}
        with_enemy = strategy(**base, opponent_board=[minion(12, 1, 2, 'small')])
        with_secret = strategy(**base, opponent_secret_count=1)
        for plan in (with_enemy, with_secret):
            self.assertFalse(plan['lethal'])
            self.assertEqual([a['kind'] for a in plan['actions']], ['location'])
            self.assertIn('重新规划', plan['actions'][0]['reason'])
            self.assertTrue(plan['benefits']['estimated'])
            self.assertEqual(1, plan['benefits']['location_charges_remaining'])
            self.assertEqual([], plan['next_turn'])
        unknown = strategy(**{**base, 'own_locations': [edge(ready=None)]})
        self.assertFalse(unknown['actions'])

    def test_horizon_edge_last_activation_frees_a_board_slot(self):
        plan = strategy(mana=1, own_hand=[{'entity_id': 20, 'card_id': 'cheap', 'legal': False,
                                            'play_error': 'REQ_NUM_MINION_SLOTS'}],
                        own_locations=[edge(durability=1)], own_board_slots=7,
                        opponent_hero={'entity_id': 2, 'health': 24})
        self.assertEqual([a['kind'] for a in plan['actions']], ['location', 'play'])
        self.assertEqual(0, plan['benefits']['location_charges_remaining'])
        self.assertEqual(0, plan['benefits']['location_damage_remaining'])
        still_full = strategy(mana=4, own_hand=hand('VAC_425'), own_board_slots=7)
        self.assertFalse(still_full['actions'])

    def test_horizon_edge_counts_friendly_reborn_only_after_confirmed_trade(self):
        options = [edge(durability=2, ready=False, error='REQ_NOT_EXHAUSTED_LOCATION')]
        ally = minion(11, 1, 1, 'small', can_attack=True, reborn=True)
        enemy = minion(12, 1, 1, 'cheap')
        frozen_read = strategy(mana=0, own_locations=options, own_board=[ally], opponent_board=[enemy],
                               opponent_hero={'entity_id': 2, 'health': 3})
        self.assertFalse(any(a['kind'] == 'location' for a in frozen_read['actions']))
        verified = strategy(mana=0, own_locations=options, own_board=[{**ally, 'legal_targets': [12]}],
                            opponent_board=[enemy], opponent_hero={'entity_id': 2, 'health': 3})
        self.assertTrue(verified['lethal'])
        self.assertEqual([a['kind'] for a in verified['actions']], ['attack', 'location'])

    def test_horizon_edge_investment_can_be_alternative_to_urgent_board_value(self):
        enemy = minion(12, 4, 8, 'large', reborn=True, taunt=True)
        ally = minion(11, 4, 1, 'body', divine_shield=True, can_attack=True, legal_targets=[12])
        context = {'mana': 4, 'max_mana': 4, 'own_hand': hand('VAC_425', 'four_drop'),
                   'own_board': [ally], 'opponent_board': [enemy]}
        plan = strategy(**context)
        self.assertEqual('four_drop', plan['actions'][0]['card_id'])
        alternative = plan['location_alternative']
        self.assertEqual(['play', 'location'], [a['kind'] for a in alternative['actions']])
        self.assertIn('无法消灭', alternative['summary'])
        self.assertTrue(alternative['estimated'])
        danger = strategy(**context, own_hero={'entity_id': 1, 'health': 6})
        self.assertNotIn('location_alternative', danger)

    def test_horizon_edge_reopens_after_own_minion_dies_in_a_board_clear(self):
        closed = edge(durability=2, ready=False, error='REQ_NOT_EXHAUSTED_LOCATION')
        plan = strategy(mana=4, own_hand=hand('CS2_062'), own_locations=[closed],
                        own_board=[minion(11, 1, 1, 'cheap')], opponent_board=[minion(12, 1, 2, 'small')],
                        opponent_hero={'entity_id': 2, 'health': 6})
        self.assertTrue(plan['lethal'])
        self.assertEqual(['CS2_062', 'VAC_425'], [a['card_id'] for a in plan['actions']])
        self.assertEqual(3, plan['benefits']['location_damage_now'])
    def test_death_strike_can_heal_twelve_from_friendly_quantum_body(self):
        hero = {'entity_id': 1, 'health': 6, 'max_health': 30, 'frozen': True, 'can_attack': False}
        enemy = minion(30, 10, 9, 'large')
        planned = strategy(mana=10, own_hero=hero, opponent_board=[enemy], own_hand=[
            {'entity_id': 20, 'card_id': 'TIME_060', 'legal': True},
            {'entity_id': 21, 'card_id': 'RLK_024', 'legal': True, 'legal_targets': [30]},
        ])
        self.assertEqual([row['card_id'] for row in planned['actions']], ['TIME_060', 'RLK_024'])
        self.assertEqual(planned['actions'][-1]['target_id'], 20)
        self.assertIn('牺牲该随从', planned['actions'][-1]['reason'])
        self.assertEqual(planned['benefits']['healed'], 12)
        self.assertEqual(planned['benefits']['own_attack_delta'], 0)
        self.assertEqual(planned['remaining_mana'], 3)
        existing = minion(20, 4, 9, 'TIME_060')
        confirmed = [{'entity_id': 21, 'card_id': 'RLK_024', 'legal': True, 'legal_targets': [20]}]
        allowed = strategy(mana=4, own_hero=hero, own_board=[existing], opponent_board=[enemy], own_hand=confirmed)
        self.assertEqual(allowed['benefits']['healed'], 12)
        self.assertEqual(allowed['actions'][0]['target_id'], 20)
        for change in ({'divine_shield': True}, {'silenced': True}):
            with self.subTest(target=change):
                blocked = strategy(mana=4, own_hero=hero, own_board=[{**existing, **change}],
                                   opponent_board=[enemy], own_hand=confirmed)
                self.assertFalse(blocked['actions'])
        missing = strategy(mana=4, own_hero=hero, own_board=[existing], opponent_board=[enemy],
                           own_hand=[{**confirmed[0], 'legal_targets': []}])
        self.assertFalse(missing['actions'])

    def test_death_strike_prefers_enemy_removal_over_unneeded_friendly_sacrifice(self):
        hero = {'entity_id': 1, 'health': 6, 'max_health': 30, 'frozen': True, 'can_attack': False}
        advice = strategy(mana=4, own_hero=hero, own_board=[minion(20, 4, 9, 'TIME_060')],
                          opponent_board=[minion(30, 4, 4, 'body')], own_hand=[
                              {'entity_id': 21, 'card_id': 'RLK_024', 'legal': True, 'legal_targets': [20, 30]},
                          ])
        self.assertEqual(advice['actions'][0]['target_id'], 30)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 4)
        self.assertEqual(advice['benefits']['healed'], 6)
        self.assertEqual(advice['benefits']['own_attack_delta'], 0)

    def test_pending_fissures_preserve_a_followup_without_changing_normal_development(self):
        pending = {'card_id': 'DEEP_013', 'caster': 'opponent', 'base_damage': 2, 'source_turn': 7}
        parameters = {'own_hand': hand('small', 'small'), 'own_hand_count': 2,
                      'mana': 4, 'max_mana': 4, 'next_mana': 5}
        baseline = strategy(**parameters)
        self.assertEqual([action['card_id'] for action in baseline['actions']], ['small', 'small'])
        prepared = strategy(**parameters, pending_aoe=(pending, pending))
        self.assertLess(len(prepared['actions']), len(baseline['actions']))
        self.assertTrue(any(action['card_id'] == 'small' for action in prepared['next_turn']))
        self.assertIn('2 次群伤', prepared['summary'])
        own_effect = strategy(**parameters, pending_aoe=({**pending, 'caster': 'own'},))
        self.assertEqual(own_effect['actions'], baseline['actions'])

    def test_pending_fissure_preserves_verified_lethal_and_necessary_defense(self):
        pending = ({'card_id': 'DEEP_013', 'caster': 'opponent', 'base_damage': 2, 'source_turn': 7},)
        short_lived = minion(10, 3, 2, 'small', can_attack=True, legal_targets=[2])
        lethal = strategy(own_board=[short_lived], own_hand=hand('small'), pending_aoe=pending,
                          opponent_hero={'entity_id': 2, 'health': 3, 'armor': 0})
        self.assertTrue(lethal['lethal'])
        self.assertEqual(lethal['actions'][0]['target_id'], 2)
        defensive = strategy(own_hand=hand('removal', 'small'), mana=2, max_mana=2, next_mana=3,
                             pending_aoe=pending, own_hero={'entity_id': 1, 'health': 4, 'armor': 0},
                             opponent_board=[minion(5, 5, 3, 'body')])
        self.assertEqual(defensive['actions'][0]['card_id'], 'removal')
        self.assertEqual(defensive['actions'][0]['target_id'], 5)

    def test_ghoul_night_clears_only_blocker_with_charged_power_and_then_hits_face(self):
        plan = strategy(mana=8, max_mana=8, next_mana=9, own_hand_count=2,
                        own_hand=[{'entity_id': 20, 'card_id': 'VAC_438', 'attack': 4, 'health': 3, 'legal': True},
                                  {'entity_id': 21, 'card_id': 'VAC_445', 'legal': True}],
                        hero_power={'entity_id': 4, 'card_id': 'HERO_11bp2', 'ready': True},
                        own_board=[minion(10, 6, 4, 'body', can_attack=True, legal_targets=[2, 11])],
                        opponent_board=[minion(11, 1, 2, 'small')],
                        opponent_hero={'entity_id': 2, 'health': 30, 'armor': 0})
        sequence = [action.get('card_id') for action in plan['actions']]
        self.assertLess(sequence.index('HERO_11bp2'), sequence.index('HERO_11bp2t'))
        self.assertLess(sequence.index('HERO_11bp2t'), sequence.index('VAC_445'))
        trade = next(action for action in plan['actions'] if action.get('card_id') == 'HERO_11bp2t')
        self.assertEqual(trade['target_id'], 11)
        self.assertEqual(11, plan['benefits']['enemy_hero_damage'])
        self.assertEqual(0, plan['remaining_mana'])

    def test_ghoul_night_counts_locations_and_each_divine_shield_hit(self):
        kwargs = {'mana': 4, 'max_mana': 4, 'own_hand': hand('VAC_445'), 'own_board_slots': 5}
        lethal = strategy(**kwargs, opponent_hero={'entity_id': 2, 'health': 2})
        self.assertTrue(lethal['lethal'])
        self.assertEqual(2, lethal['benefits']['enemy_hero_damage'])
        blocked = strategy(**kwargs, opponent_hero={'entity_id': 2, 'health': 2, 'divine_shield': True})
        self.assertFalse(blocked['lethal'])
        self.assertEqual(1, blocked['benefits']['enemy_hero_damage'])
        full = strategy(**{**kwargs, 'own_board_slots': 7}, opponent_hero={'entity_id': 2, 'health': 1})
        self.assertFalse(full['lethal'])
        self.assertFalse(full['actions'])

    def test_ghoul_night_never_claims_lethal_through_random_targets_secrets_or_deaths(self):
        kwargs = {'mana': 6, 'max_mana': 6, 'own_hand': hand('VAC_445'),
                  'opponent_hero': {'entity_id': 2, 'health': 5}}
        random_board = strategy(**kwargs, opponent_board=[minion(11, 2, 2, 'small')])
        missing_board = strategy(**kwargs, opponent_board=None)
        secret = strategy(**kwargs, opponent_secret_count=1)
        deathrattle = strategy(**{**kwargs, 'own_hand': [{'card_id': 'removal', 'legal_targets': [11]},
                                                       {'card_id': 'VAC_445'}]},
                               opponent_board=[minion(11, 2, 2, 'death')])
        for plan in (random_board, missing_board, secret, deathrattle):
            self.assertFalse(plan['lethal'])
            night = next(action for action in plan['actions'] if action.get('card_id') == 'VAC_445')
            self.assertIn('结算后重新规划', night['reason'])
            self.assertTrue(plan['benefits']['estimated'])
            self.assertEqual(0, plan['benefits']['enemy_hero_damage'])

    def test_excavate_after_reinforce_uses_only_friendly_target_and_waits_for_treasure(self):
        enemies = [minion(108, 3, 5, 'body'), minion(342, 1, 4, 'body'), minion(354, 2, 8, 'large')]
        candidates = (108, 342, 354)
        spell = {'entity_id': 44, 'card_id': 'DEEP_018', 'cost': 2, 'legal': True, 'legal_targets': candidates}
        clearing = {'entity_id': 279, 'card_id': 'BE_153t', 'cost': 0, 'legal': True}
        power = {'entity_id': 75, 'card_id': 'HERO_04aphp', 'cost': 2, 'ready': True}
        view = {'own_hand': [spell, clearing], 'opponent_board': enemies, 'own_excavate_tier': 2, 'own_excavate_max_tier': 3,
                'own_hero': {'entity_id': 1, 'health': 19, 'max_health': 30}, 'max_mana': 10}
        before = strategy(**view, mana=10, hero_power=power)
        self.assertEqual([action['card_id'] for action in before['actions']], ['HERO_04aphp', 'DEEP_018'])
        self.assertIn('白银之手新兵', before['actions'][1]['label'])
        self.assertNotIn('target_id', before['actions'][1])
        self.assertIn('实际可选目标', before['actions'][1]['reason'])
        self.assertIn('第 3 阶宝藏', before['actions'][1]['reason'])
        self.assertEqual(before['benefits']['own_attack_delta'], 1)
        self.assertEqual(before['benefits']['cards_gained'], 1)
        self.assertEqual(before['next_turn'], [])
        spell_after = {**spell, 'legal_targets': (*candidates, 370)}
        for shield in (False, True):
            recruit = minion(370, 1, 1, 'CS2_101t2', can_attack=False, divine_shield=shield)
            after = strategy(**{**view, 'own_hand': [spell_after, clearing]}, mana=8,
                             hero_power={**power, 'ready': False}, own_board=[recruit])
            self.assertEqual([action['card_id'] for action in after['actions']], ['DEEP_018'])
            self.assertEqual(after['actions'][0]['target_id'], 370)
            self.assertEqual('已有圣盾' in after['actions'][0]['reason'], shield)
            self.assertEqual(after['next_turn'], [])
        exhausted = strategy(**view, mana=8, hero_power={**power, 'ready': False})
        self.assertFalse(exhausted['actions'])

    def test_excavate_never_invents_next_tier_or_previews_a_specific_unrevealed_treasure(self):
        spell = {'entity_id': 44, 'card_id': 'DEEP_018', 'cost': 2, 'legal': True, 'legal_targets': (370,)}
        recruit = minion(370, 1, 1, 'CS2_101t2', can_attack=False)
        unknown = strategy(mana=8, own_hand=[spell], own_board=[recruit],
                           own_excavate_tier=3, own_excavate_max_tier=3)
        self.assertIn('层级以炉石结算为准', unknown['actions'][0]['reason'])
        self.assertNotIn('世界之柱碎片', unknown['actions'][0]['reason'])
        self.assertEqual(unknown['next_turn'], [])
        revealed = strategy(mana=6, own_hand=hand('DEEP_999t3'), own_board=[recruit])
        self.assertEqual([action['card_id'] for action in revealed['actions']], ['DEEP_999t3'])
        self.assertIn('显示元素候选', revealed['actions'][0]['reason'])
        self.assertEqual(revealed['benefits']['own_attack_delta'], 0)
        self.assertTrue(revealed['benefits']['estimated'])
        self.assertEqual(revealed['next_turn'], [])

    def test_free_lifesteal_area_is_saved_or_spent_for_actual_healthy_gain(self):
        clear = {'entity_id': 279, 'card_id': 'BE_153t', 'cost': 0, 'legal': True}
        enemies = [minion(10, 5, 5, 'large'), minion(11, 2, 5, 'body', divine_shield=True)]
        rested = strategy(mana=6, own_hero={'entity_id': 1, 'health': 19, 'max_health': 30},
                          own_hand=[clear], opponent_board=enemies)
        self.assertFalse(rested['actions'])
        injured = strategy(mana=6, own_hero={'entity_id': 1, 'health': 6, 'max_health': 30},
                           own_hand=[clear], opponent_board=enemies)
        self.assertEqual([action['card_id'] for action in injured['actions']], ['BE_153t'])
        self.assertEqual(injured['benefits']['healed'], 3)
        self.assertEqual(injured['benefits']['enemy_attack_reduced'], 0)
    def test_new_weapon_competes_with_a_good_minion_when_four_damage_removes_a_threat(self):
        hero = {'entity_id': 1, 'attack': 0, 'health': 24, 'attack_permitted': True,
                'attacks_used': 0, 'can_attack': False}
        advice = strategy(mana=4, own_hand=hand('four_drop', 'steady_weapon'), own_hero=hero,
                          opponent_board=[minion(30, 4, 4, 'VAC_436')])
        self.assertEqual([a['kind'] for a in advice['actions']], ['play', 'attack'])
        self.assertEqual(advice['actions'][0]['card_id'], 'steady_weapon')
        self.assertEqual(advice['actions'][1]['target_id'], 30)
        self.assertEqual(advice['benefits']['weapon_damage_now'], 4)
        self.assertEqual(advice['benefits']['weapon_damage_next'], 4)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 4)

    def test_weapon_display_accounts_for_consumed_durability_and_temporary_hero_attack(self):
        hero = {'entity_id': 1, 'attack': 6, 'health': 25, 'attack_permitted': True,
                'attacks_used': 0, 'can_attack': True, 'legal_targets': [2]}
        for durability in (1, 2):
            with self.subTest(durability=durability):
                advice = strategy(mana=0, own_hero=hero,
                                  own_weapon={'card_id': 'steady_weapon', 'attack': 4, 'durability': durability})
                self.assertEqual(advice['benefits']['weapon_damage_now'], 4)
                self.assertEqual(advice['benefits']['weapon_damage_next'], 4 * (durability - 1))
                self.assertEqual(advice['benefits']['enemy_hero_damage'], 6)

    def test_replacing_an_equivalent_weapon_does_not_inflate_its_value(self):
        hero = {'entity_id': 1, 'attack': 4, 'health': 25, 'attack_permitted': True,
                'attacks_used': 0, 'can_attack': True, 'legal_targets': [2]}
        advice = strategy(mana=4, own_hero=hero, own_hand=hand('steady_weapon', 'four_drop'),
                          own_weapon={'card_id': 'steady_weapon', 'attack': 4, 'durability': 2})
        self.assertEqual([a['kind'] for a in advice['actions']], ['play', 'attack'])
        self.assertEqual(advice['actions'][0]['card_id'], 'four_drop')
        self.assertEqual((advice['benefits']['weapon_damage_now'], advice['benefits']['weapon_damage_next']), (4, 4))

    def test_weapon_windows_account_for_windfury_and_frozen_hero(self):
        hero = {'entity_id': 1, 'attack': 2, 'health': 25, 'attack_permitted': True,
                'attacks_used': 0, 'can_attack': True, 'windfury': True,
                'attacks_remaining': 2, 'legal_targets': [2]}
        weapon = {'card_id': 'CORE_EX1_567', 'attack': 2, 'durability': 3}
        ready = strategy(mana=0, own_hero=hero, own_weapon=weapon)
        frozen = strategy(mana=0, own_hero={**hero, 'frozen': True}, own_weapon=weapon)
        self.assertEqual((ready['benefits']['weapon_damage_now'], ready['benefits']['weapon_damage_next']), (4, 2))
        self.assertEqual((frozen['benefits']['weapon_damage_now'], frozen['benefits']['weapon_damage_next']), (0, 4))
        self.assertFalse(frozen['actions'])

    def test_summoning_spell_competes_using_the_bodies_it_can_put_on_board(self):
        matching = strategy(mana=3, own_hand=hand('matching_summon', 'body'))
        strong = strategy(mana=3, own_hand=hand('strong_summon', 'body'))
        self.assertEqual(matching['actions'][0]['card_id'], 'body')
        self.assertEqual(strong['actions'][0]['card_id'], 'strong_summon')
        self.assertEqual(strong['benefits']['own_attack_delta'], 4)
        almost_full = [minion(i, 1, 2, 'cheap') for i in range(3, 9)]
        partial = strategy(mana=2, own_board=almost_full, own_hand=hand('troops'))
        self.assertEqual(partial['benefits']['own_attack_delta'], 2)

    def test_removing_a_big_threat_beats_standing_and_draw_is_a_safe_fallback(self):
        options = hand('pure_draw', 'four_drop', 'big_removal')
        pressure = strategy(mana=4, own_hand=options, opponent_board=[minion(30, 6, 7, 'VAC_436')],
                            own_hero={'entity_id': 1, 'health': 10})
        self.assertEqual(pressure['actions'][0]['card_id'], 'big_removal')
        self.assertEqual(pressure['benefits']['enemy_attack_reduced'], 6)
        stable = strategy(mana=4, own_hand=options, own_deck_count=18)
        self.assertEqual(stable['actions'][0]['card_id'], 'four_drop')
        stock = strategy(mana=4, own_hand=hand('pure_draw'), own_hand_count=1, own_deck_count=18)
        self.assertEqual(stock['actions'][0]['card_id'], 'pure_draw')
        self.assertEqual(stock['benefits']['cards_gained'], 3)

    def test_pre_combat_weapon_triggers_make_equipped_and_new_equip_trades_safe(self):
        for card_id, attack, health, after_armor, line in (
                ('CORE_CS2_097', 4, 3, 0, '攻击前恢复 3 点生命'),
                ('TTN_467', 3, 2, 1, '攻击前获得 4 点护甲')):
            for equipped in (False, True):
                with self.subTest(card=card_id, equipped=equipped):
                    hero = {'entity_id': 1, 'health': health, 'max_health': 30, 'attack': attack if equipped else 0,
                            'attack_permitted': True, 'attacks_used': 0, 'can_attack': equipped}
                    if equipped:
                        hero['legal_targets'] = [30]
                    advice = strategy(mana=4, own_hero=hero, own_hand=[] if equipped else hand(card_id),
                                      own_weapon={'card_id': card_id, 'attack': attack, 'durability': 1} if equipped else None,
                                      opponent_board=[minion(30, attack, attack, 'body', taunt=True)])
                    self.assertEqual([row['kind'] for row in advice['actions']], ['attack'] if equipped else ['play', 'attack'])
                    hit = advice['actions'][-1]
                    self.assertEqual(hit['target_id'], 30)
                    self.assertIn(line, hit['reason'])
                    self.assertIn(f'剩余 2 点生命、{after_armor} 点护甲', hit['reason'])
                    self.assertEqual(advice['benefits']['enemy_attack_reduced'], attack)

    def test_weapon_recovery_is_capped_and_single_durability_removes_second_swing(self):
        advice = strategy(own_hero={'entity_id': 1, 'health': 29, 'max_health': 30, 'attack': 4,
                                   'can_attack': True, 'attack_permitted': True, 'attacks_used': 0,
                                   'windfury': True, 'attacks_remaining': 2, 'legal_targets': [2]},
                          own_weapon={'card_id': 'CORE_CS2_097', 'attack': 4, 'durability': 1},
                          opponent_hero={'entity_id': 2, 'health': 8})
        self.assertFalse(advice['lethal'])
        self.assertEqual(len(advice['actions']), 1)
        self.assertEqual(advice['benefits']['healed'], 1.0)
        self.assertEqual(advice['benefits']['enemy_hero_damage'], 4)

    def test_truly_fatal_plain_weapon_or_old_sword_trade_is_skipped(self):
        for card_id, attack in (('CS2_106', 3), ('VAN_CS2_097', 4)):
            with self.subTest(card=card_id):
                advice = strategy(own_hero={'entity_id': 1, 'health': 2, 'max_health': 30, 'attack': attack,
                                           'can_attack': True, 'legal_targets': [30]},
                                  own_weapon={'card_id': card_id, 'attack': attack, 'durability': 1},
                                  opponent_board=[minion(30, attack, attack, 'body', taunt=True)])
                self.assertEqual(advice['actions'], [])

    def test_halls_compound_effect_beats_stand_and_draw_in_recorded_shape(self):
        board = [minion(31, 2, 2, 'small'), *[minion(i, 1, 1, 'cheap') for i in range(32, 35)]]
        advice = strategy(mana=8, max_mana=8, next_mana=9, own_hand=hand('BE_183', 'END_010', 'CORE_BT_292'),
                          own_hero={'entity_id': 1, 'health': 20, 'max_health': 30},
                          opponent_hero={'entity_id': 2, 'health': 27}, opponent_board=board)
        self.assertEqual([row['card_id'] for row in advice['actions']], ['BE_183'])
        self.assertIn('清空敌场约 72%', advice['actions'][0]['reason'])
        self.assertIn('随机召唤一名 8 费随从', advice['actions'][0]['reason'])
        self.assertTrue(advice['benefits']['estimated'])
        self.assertEqual(advice['benefits']['healed'], 8.0)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 4.5)
        self.assertEqual(advice['benefits']['enemy_hero_damage'], 3.3)
        self.assertEqual(advice['benefits']['own_attack_delta'], 6)
        self.assertFalse(advice['next_turn'])
        self.assertFalse(advice['lethal'])

    def test_halls_values_full_board_and_absorption_separately(self):
        board = [minion(31, 2, 2, 'small', divine_shield=True)]
        occupied = [minion(i, 2, 2, 'small') for i in range(3, 10)]
        advice = strategy(mana=9, own_hand=hand('BE_183', 'cheap'), own_board=occupied,
                          own_hero={'entity_id': 1, 'health': 20, 'max_health': 30}, opponent_board=board)
        self.assertEqual([row['card_id'] for row in advice['actions']], ['BE_183'])
        self.assertIn('场位已满', advice['actions'][0]['reason'])
        self.assertEqual(advice['benefits']['own_attack_delta'], 0)
        self.assertGreater(advice['benefits']['healed'], 0)
        self.assertLess(advice['benefits']['healed'], 8)
        capped = strategy(mana=8, own_hand=hand('BE_183'), own_hero={'entity_id': 1, 'health': 29, 'max_health': 30},
                          opponent_board=board)
        self.assertEqual(capped['benefits']['healed'], 1.0)

    def test_halls_does_not_treat_random_or_secret_damage_as_confirmed_lethal(self):
        context = {'mana': 8, 'own_hand': hand('BE_183'), 'own_hero': {'entity_id': 1, 'health': 24, 'max_health': 30},
                   'opponent_hero': {'entity_id': 2, 'health': 3, 'divine_shield': True}}
        unavoidable = strategy(**context)
        self.assertTrue(unavoidable['lethal'])
        self.assertFalse(unavoidable['benefits']['estimated'])
        self.assertEqual(unavoidable['benefits']['healed'], 3.0)
        uncertain = strategy(**context, opponent_secret_count=1)
        self.assertFalse(uncertain['lethal'])
        self.assertTrue(uncertain['benefits']['estimated'])
        divided = strategy(**context, opponent_board=[minion(31, 3, 9, 'large', divine_shield=True)])
        self.assertFalse(divided['lethal'])
        self.assertTrue(divided['benefits']['estimated'])
    def test_holds_small_minions_and_forecasts_silencing_frozen_unbreakable_taunt(self):
        guards = [minion(10, 1, 1, 'cheap', can_attack=True, legal_targets=[30]),
                  minion(11, 2, 2, 'small', can_attack=True, legal_targets=[30])]
        rat = minion(30, 5, 7, 'CORE_CFM_790', taunt=True, frozen=True, max_health=7)
        advice = strategy(mana=0, next_mana=4, own_board=guards, opponent_board=[rat], own_hand=hand('BE_228'))
        self.assertEqual(advice['actions'], [])
        self.assertIn('先保留随从', advice['summary'])
        silence = advice['next_turn'][0]
        self.assertEqual(silence['card_id'], 'BE_228')
        self.assertIn('卑劣的脏鼠', silence['label'])
        self.assertIn('也会解冻', silence['reason'])
        self.assertIn('2 点场攻', silence['reason'])
        lethal = strategy(mana=1, own_board=guards, opponent_board=[rat],
                          own_hand=[{'entity_id': 20, 'card_id': 'BE_228', 'legal': True, 'legal_targets': [30]}],
                          opponent_hero={'entity_id': 2, 'health': 3, 'armor': 0})
        self.assertTrue(lethal['lethal'])
        self.assertEqual([row.get('target_id') for row in lethal['actions']], [30, 2, 2])

    def test_lifesteal_preserves_attacker_then_activates_8_8_priest(self):
        dragon = minion(10, 3, 2, 'BE_222t', can_attack=True, lifesteal=True, legal_targets=[2, 30])
        rat = minion(30, 2, 2, 'CORE_CFM_790', silenced=True)
        setup = {'own_hero': {'entity_id': 1, 'health': 27, 'max_health': 30}, 'own_board': [dragon],
                 'opponent_board': [rat], 'own_hand': hand('CORE_BAR_313')}
        advice = strategy(**setup)
        self.assertEqual([row['kind'] for row in advice['actions']], ['attack', 'play'])
        self.assertEqual(advice['actions'][0]['target_id'], 2)
        self.assertEqual(advice['actions'][0]['healing'], 3)
        self.assertEqual(advice['benefits']['own_attack_delta'], 8)
        self.assertIn('8/8', advice['actions'][1]['reason'])
        self.assertEqual(advice['benefits']['healed'], 3)
        conditional = strategy(**setup, opponent_secret_count=1)
        self.assertEqual([row['kind'] for row in conditional['actions']], ['attack', 'play'])
        self.assertFalse(conditional['lethal'])
        self.assertTrue(conditional['benefits']['estimated'])
        self.assertIsNone(conditional['benefits']['healed'])
        self.assertNotIn('healing', conditional['actions'][0])
        self.assertIn('确认吸血实际恢复生命', conditional['actions'][1]['reason'])

    def test_health_restoration_requires_actual_amount_or_verified_turn_history(self):
        ready = [minion(10, 3, 2, 'BE_222t', can_attack=True, lifesteal=True, legal_targets=[2])]
        for hp, shield, healed in ((30, False, False), (27, True, False), (30, False, True)):
            with self.subTest(hp=hp, shield=shield, healed=healed):
                advice = strategy(own_hero={'entity_id': 1, 'health': hp, 'max_health': 30}, own_board=ready,
                                  opponent_hero={'entity_id': 2, 'health': 22, 'divine_shield': shield},
                                  own_hand=hand('CORE_BAR_313'), healed_this_turn=healed)
                play = next(row for row in advice['actions'] if row['kind'] == 'play')
                self.assertEqual('8/8' in play['reason'], healed)
        healing = strategy(mana=7, own_hero={'entity_id': 1, 'health': 28, 'max_health': 30},
                           own_hand=hand('CORE_BAR_313'),
                           hero_power={'card_id': 'HERO_09bp', 'entity_id': 31, 'ready': True, 'legal_targets': [1]})
        self.assertEqual([row['kind'] for row in healing['actions']], ['hero_power', 'play'])
        self.assertIn('8/8', healing['actions'][1]['reason'])

    def test_real_weapon_lethal_prefers_higher_verified_damage_among_equal_cost_routes(self):
        view = weapon_position()
        view['own_hand'].append({'entity_id': 22, 'card_id': 'CORE_EX1_116', 'legal': True})
        plan = recommend_turn(view, CARDS)
        self.assertTrue(plan['lethal'])
        equip, buff, *attacks = plan['actions']
        self.assertEqual([equip['card_id'], buff['card_id']], ['CORE_EX1_567', 'CORE_CS2_045'])
        self.assertEqual(buff['target_id'], 1)
        self.assertEqual([(a['source_entity_id'], a['face_damage']) for a in attacks], [(1, 5), (1, 5), (10, 3), (11, 3)])
        self.assertEqual(plan['benefits']['enemy_hero_damage'], 16)
        self.assertEqual(plan['remaining_mana'], 2)
        self.assertEqual(plan['next_mana'], 8)

    def test_actual_damage_and_armor_gate_weapon_lethal(self):
        insufficient = recommend_turn({**weapon_position(opponent={'armor': 2}), 'next_mana': 0}, CARDS)
        self.assertFalse(insufficient['lethal'])
        self.assertEqual(insufficient['benefits']['enemy_hero_damage'], 16)
        exact = recommend_turn(weapon_position(opponent={'armor': 1}), CARDS)
        self.assertTrue(exact['lethal'])
        board = [minion(i, 2, 2, 'small', can_attack=True, legal_targets=[2]) for i in (10, 11)]
        fourteen = recommend_turn({**weapon_position(board=board), 'next_mana': 0}, CARDS)
        self.assertFalse(fourteen['lethal'])
        self.assertEqual(fourteen['benefits']['enemy_hero_damage'], 14)

    def test_weapon_skips_extra_attack_without_live_permission_or_durability(self):
        for hero, weapon_override, allowed in (({'frozen': True}, {}, 0), ({'attacks_used': 2}, {}, 0),
                                                ({'attack_permitted': False}, {}, 0), ({'attacks_used': None}, {}, 0),
                                                ({'attacks_used': 1}, {}, 1), ({}, {'durability': 1}, 1)):
            with self.subTest(hero=hero, weapon=weapon_override):
                view = weapon_position(hero=hero)
                view['own_hand'][0].update(weapon_override)
                plan = recommend_turn(view, CARDS)
                self.assertFalse(plan['lethal'])
                self.assertEqual(sum(a['kind'] == 'attack' and a['source_entity_id'] == 1 for a in plan['actions']), allowed)

    def test_weapon_projection_respects_taunt_and_target_whitelist(self):
        guarding = [minion(10, 3, 2, 'body', can_attack=True, legal_targets=[30]),
                    minion(11, 3, 2, 'body', can_attack=True, legal_targets=[30])]
        view = weapon_position(hp=13, board=guarding)
        view['opponent_board'] = [minion(30, 1, 1, 'cheap', taunt=True)]
        plan = recommend_turn(view, CARDS)
        self.assertTrue(plan['lethal'])
        hits = [a for a in plan['actions'] if a['kind'] == 'attack']
        self.assertEqual([a['target_id'] for a in hits], [30, 2, 2, 2])
        self.assertEqual(sum(a.get('face_damage', 0) for a in hits), 13)
        view['own_hero'].update(attack=1, can_attack=True, attacks_remaining=1, legal_targets=[31])
        view['opponent_board'] = [minion(31, 0, 20, 'large')]
        self.assertFalse(recommend_turn(view, CARDS)['lethal'])

    def test_equipped_weapon_replacement_and_known_power_attack(self):
        view = weapon_position(hp=15, hero={'attack': 3, 'can_attack': True, 'attacks_remaining': 1, 'legal_targets': [2]})
        view['own_weapon'] = {'card_id': 'CS2_106', 'attack': 3, 'durability': 2}
        plan = recommend_turn(view, CARDS)
        self.assertTrue(plan['lethal'])
        self.assertEqual(plan['benefits']['enemy_hero_damage'], 16)
        for power in ('HERO_03bp', 'HERO_06bp'):
            with self.subTest(power=power):
                small = weapon_position(hp=1, board=[], hand_rows=[])
                small['hero_power'] = {'entity_id': 40, 'card_id': power, 'cost': 2, 'ready': True}
                hit = recommend_turn(small, CARDS)
                self.assertTrue(hit['lethal'])
                self.assertEqual([a['kind'] for a in hit['actions']], ['hero_power', 'attack'])

    def test_coin_can_complete_verified_weapon_and_buff_route(self):
        view = {**weapon_position(), 'mana': 6, 'max_mana': 6}
        view['own_hand'].append({'entity_id': 22, 'card_id': 'coin', 'legal': True})
        plan = recommend_turn(view, CARDS)
        self.assertTrue(plan['lethal'])
        self.assertEqual({a['card_id'] for a in plan['actions'] if a['kind'] == 'play'},
                         {'CORE_EX1_567', 'CORE_CS2_045', 'coin'})
        self.assertEqual(plan['benefits']['enemy_hero_damage'], 16)

    def test_weapon_only_buff_and_enemy_shield_order(self):
        rows = [{'entity_id': 20, 'card_id': 'CORE_EX1_567', 'legal': True},
                {'entity_id': 21, 'card_id': 'weapon_upgrade', 'legal': False, 'play_error': 'REQ_WEAPON_EQUIPPED'}]
        boosted = recommend_turn(weapon_position(hp=12, hand_rows=rows), CARDS)
        self.assertTrue(boosted['lethal'])
        self.assertEqual([a['card_id'] for a in boosted['actions'][:2]], ['CORE_EX1_567', 'weapon_upgrade'])
        shielded = recommend_turn(weapon_position(hp=13, opponent={'divine_shield': True}), CARDS)
        self.assertTrue(shielded['lethal'])
        hits = [a for a in shielded['actions'] if a['kind'] == 'attack']
        self.assertEqual([a['face_damage'] for a in hits], [0, 5, 5, 3])

    def test_buccaneer_is_urgent_for_combat_and_targeted_removal(self):
        plain = minion(11, 4, 4, 'body')
        pirate = minion(10, 1, 4, 'VAC_436')
        attacker = minion(3, 4, 6, 'body', can_attack=True, legal_targets=[2, 10])
        melee = strategy(own_board=[attacker], opponent_board=[pirate])
        self.assertEqual(melee['actions'][0]['target_id'], 10)
        self.assertIn('亡语随从获得复生', melee['actions'][0]['reason'])
        silenced = strategy(own_board=[attacker], opponent_board=[{**pirate, 'silenced': True}])
        self.assertEqual(silenced['actions'][0]['target_id'], 2)
        spell = strategy(mana=2, own_hand=hand('deepbolt'), opponent_board=[plain, pirate])
        self.assertEqual(spell['actions'][0]['target_id'], 10)
        self.assertIn('关键随从', spell['actions'][0]['reason'])

    def test_transform_and_silence_disable_public_engine(self):
        pirate = minion(10, 1, 4, 'VAC_436', max_health=4)
        for spell in ('CS2_022', 'EX1_245'):
            with self.subTest(spell=spell):
                advice = strategy(own_hand=hand(spell), opponent_board=[pirate])
                self.assertEqual(advice['actions'][0]['target_id'], 10)
                self.assertIn('阻止对手后续打出的亡语随从获得复生', advice['actions'][0]['reason'])

    def test_play_a_minion_before_a_targeted_buff_when_no_target_exists_yet(self):
        advice = strategy(mana=3, own_hand=[
            {'card_id': 'CS2_009', 'entity_id': 20, 'legal': False, 'play_error': 'REQ_MINION_TARGET', 'legal_targets': []},
            {'card_id': 'cheap', 'entity_id': 21, 'legal': True},
        ])
        self.assertEqual([step['card_id'] for step in advice['actions']], ['cheap', 'CS2_009'])
        self.assertEqual(advice['actions'][1]['target_id'], 21)
        self.assertEqual(advice['benefits']['own_attack_delta'], 3)

    def test_summoning_spell_then_group_buff_values_actual_bodies(self):
        advice = strategy(mana=4, own_hand=hand('rally', 'troops'))
        self.assertEqual([step['card_id'] for step in advice['actions']], ['troops', 'rally'])
        self.assertEqual(advice['benefits']['own_attack_delta'], 6)

    def test_splash_prioritizes_engine_and_counts_side_targets(self):
        enemy = [minion(10, 1, 4, 'VAC_436'), minion(11, 3, 1, 'body'), minion(12, 2, 1, 'cheap')]
        advice = strategy(mana=4, own_hand=hand('CS2_012'), opponent_board=enemy)
        self.assertEqual(advice['actions'][0]['target_id'], 10)
        self.assertIn('关键随从', advice['actions'][0]['reason'])
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 6)

    def test_damage_and_draw_counts_both_outcomes(self):
        advice = strategy(mana=3, own_hand=hand('damage_draw'), opponent_board=[minion(10, 4, 3, 'body')],
                          own_deck_count=1)
        self.assertEqual(advice['benefits']['cards_gained'], 1)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 4)

    def test_attack_removes_shield_before_firing_at_the_engine(self):
        ready = [minion(3, 1, 3, 'cheap', can_attack=True, legal_targets=[2, 10])]
        advice = strategy(mana=2, own_hand=hand('deepbolt'), own_board=ready,
                          opponent_board=[minion(10, 1, 4, 'VAC_436', divine_shield=True)])
        self.assertEqual([step['kind'] for step in advice['actions']], ['attack', 'play'])
        self.assertEqual([step['target_id'] for step in advice['actions']], [10, 10])

    def test_trade_can_open_a_slot_before_minion_that_wasnt_playable(self):
        advice = strategy(mana=3, own_board_slots=7,
                          own_hand=[{'entity_id': 20, 'card_id': 'body', 'legal': False,
                                     'play_error': 'REQ_NUM_MINION_SLOTS'}],
                          own_board=[minion(3, 1, 1, 'cheap', can_attack=True, legal_targets=[2, 10])],
                          opponent_board=[minion(10, 1, 1, 'cheap')])
        self.assertEqual([step['kind'] for step in advice['actions']], ['attack', 'play'])
        self.assertIn('腾出一个场位', advice['actions'][0]['reason'])

    def test_play_order_tempo_then_removal_then_discover_and_fill_mana(self):
        advice = strategy(own_hand=hand('discover', 'removal', 'body', 'large'),
                          opponent_board=[minion(10, 3, 3, 'body')])
        self.assertEqual([row['card_id'] for row in advice['actions']], ['body', 'removal', 'discover'])
        self.assertEqual(advice['actions'][1]['target_id'], 10)
        self.assertEqual(advice['remaining_mana'], 0)
        self.assertEqual([row['card_id'] for row in advice['next_turn']], ['large'])
        self.assertEqual(advice['metrics']['opponent_attack'], 3)
        self.assertEqual(advice['metrics']['opponent_hand_count'], 4)
        self.assertEqual(advice['metrics']['turn_started_at'], 1800000000)

    def test_do_not_spend_last_playable_card_on_a_fuller_board_without_pressure(self):
        advice = strategy(mana=4, max_mana=4, next_mana=5, own_hand=hand('cheap', 'body'),
                          own_board=[minion(3, 3, 4, 'body'), minion(4, 3, 4, 'body')])
        self.assertEqual([row['card_id'] for row in advice['actions']], ['body'])
        self.assertEqual([row['card_id'] for row in advice['next_turn']], ['cheap'])
        self.assertEqual(advice['remaining_mana'], 1)

    def test_spend_on_a_taunt_when_outmatched_with_two_fragile_minions(self):
        advice = strategy(mana=4, max_mana=10, next_mana=10, own_hand=hand('porter'), own_hand_count=1,
                          own_board=[minion(3, 2, 1, 'small'), minion(4, 2, 1, 'small')],
                          opponent_board=[minion(10, 6, 4, 'large')])
        self.assertEqual([row['card_id'] for row in advice['actions']], ['porter'])
        self.assertIn('当前场面承压', advice['actions'][0]['reason'])
        self.assertEqual(advice['benefits']['own_attack_delta'], 3)
        self.assertEqual(advice['remaining_mana'], 1)

    def test_anger_soul_uses_observed_cost_and_counts_reborn_death_before_play(self):
        soul = {'entity_id': 20, 'card_id': 'END_004', 'cost': 5, 'legal': False, 'play_error': 'REQ_ENOUGH_MANA'}
        fighter = minion(3, 3, 4, 'body', can_attack=True, legal_targets=(2, 10))
        foe = minion(10, 1, 1, 'small', reborn=True)
        advice = strategy(mana=4, next_mana=5, own_hand=[soul], own_board=[fighter], opponent_board=[foe])
        self.assertEqual([action['kind'] for action in advice['actions']], ['attack', 'play'])
        self.assertEqual(advice['actions'][0]['target_id'], 10)
        self.assertEqual(advice['actions'][1]['mana'], 4)
        self.assertEqual(advice['benefits']['cards_gained'], 2)
        self.assertEqual(advice['strategy_cue'], '先交换降低费用，再站场并补牌')
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 0)
        shield = strategy(mana=4, next_mana=5, own_hand=[soul], own_board=[fighter],
                          opponent_board=[{**foe, 'reborn': False, 'divine_shield': True}])
        self.assertNotIn('END_004', [action.get('card_id') for action in shield['actions']])
        self.assertNotIn('END_004', [action.get('card_id') for action in shield['next_turn']])

    def test_anger_soul_counts_both_deaths_and_preserves_uncertain_triggers(self):
        soul = {'entity_id': 20, 'card_id': 'END_004', 'cost': 7, 'legal': False, 'play_error': 'REQ_ENOUGH_MANA'}
        fighter = minion(3, 3, 1, 'body', can_attack=True, legal_targets=(2, 10))
        foe = minion(10, 1, 2, 'small')
        view = {'mana': 5, 'own_hand': [soul], 'own_board': [fighter], 'opponent_board': [foe]}
        advice = strategy(**view)
        self.assertEqual(advice['actions'][1]['mana'], 5)
        self.assertIn('2 个随从死亡', advice['actions'][0]['reason'])
        uncertain = strategy(**{**view, 'opponent_board': [{**foe, 'card_id': 'death'}]})
        self.assertNotIn('END_004', [action.get('card_id') for action in uncertain['actions']])

    def test_compound_destroy_heal_prioritizes_survival_and_valid_target(self):
        offered = {'entity_id': 20, 'card_id': 'CORE_EX1_309', 'cost': 4, 'legal': True, 'legal_targets': (10,)}
        context = {'mana': 9, 'own_hand': [offered, *hand('body')],
                   'opponent_board': [minion(10, 5, 3, 'body'), minion(11, 6, 8, 'large')],
                   'own_hero': {'entity_id': 1, 'health': 6, 'max_health': 30}}
        advice = strategy(**context)
        first = advice['actions'][0]
        self.assertEqual((first['card_id'], first['target_id']), ('CORE_EX1_309', 10))
        self.assertIn('恢复 3 点生命', first['reason'])
        self.assertIn('优先解场并回血', first['reason'])
        self.assertEqual(advice['strategy_cue'], '先解场并回血，再站场')
        self.assertEqual(advice['benefits']['healed'], 3)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 5)
        near_full = strategy(**{**context, 'own_hero': {'entity_id': 1, 'health': 29, 'max_health': 30}})
        self.assertEqual(near_full['benefits']['healed'], 1)

    def test_use_known_hero_power_when_nothing_else_can_be_played(self):
        advice = strategy(mana=2, max_mana=2, next_mana=3, own_hand=hand('large'),
                          hero_power={'card_id': 'power', 'cost': 2, 'ready': True})
        self.assertEqual(advice['actions'][0]['kind'], 'hero_power')
        self.assertEqual(advice['next_turn'][0]['card_id'], 'power')
        self.assertEqual(advice['remaining_mana'], 0)
        unavailable = strategy(mana=2, next_mana=3, hero_power={'card_id': 'power', 'cost': 2, 'ready': False})
        self.assertEqual(unavailable['actions'], [])

    def test_deadly_life_tap_never_recommended(self):
        advice = strategy(mana=2, own_hero={'entity_id': 1, 'health': 2, 'armor': 0},
                          hero_power={'card_id': 'HERO_07bp', 'cost': 2, 'ready': True})
        self.assertEqual(advice['actions'], [])

    def test_portrait_hero_power_charges_health_and_preserves_a_narrow_margin(self):
        power = {'card_id': 'HERO_07aqhp', 'cost': 2, 'ready': True}
        stable = strategy(mana=2, own_hand_count=0, hero_power=power)
        self.assertEqual(stable['actions'][0]['card_id'], 'HERO_07aqhp')
        self.assertIn('造成 2 点伤害', stable['actions'][0]['reason'])
        exposed = strategy(mana=2, own_hand_count=0, hero_power=power,
                           own_hero={'entity_id': 1, 'health': 6}, opponent_board=[minion(10, 5, 3, 'body')])
        self.assertEqual(exposed['actions'], [])

    def test_real_hero_power_and_coin_text(self):
        exact = strategy(mana=2, own_hand=hand('body'),
                         opponent_hero={'entity_id': 2, 'health': 2, 'armor': 0},
                         hero_power={'card_id': 'HERO_05bp', 'cost': 2, 'ready': True})
        self.assertTrue(exact['lethal'])
        self.assertEqual(exact['actions'][0]['kind'], 'hero_power')
        coin = strategy(mana=2, own_hand=[{'card_id': 'coin', 'legal': True},
                                        {'card_id': 'body', 'legal': False, 'play_error': 'REQ_ENOUGH_MANA'}])
        self.assertEqual([action['card_id'] for action in coin['actions']], ['coin', 'body'])

    def test_combo_after_a_cheap_card_and_tempo_when_combo_is_alone(self):
        together = strategy(mana=4, own_hand=hand('combo', 'cheap', 'large'))
        self.assertEqual([row['card_id'] for row in together['actions']], ['cheap', 'combo'])
        self.assertIn('连击', together['actions'][1]['reason'])
        alone = strategy(mana=3, max_mana=3, next_mana=4, own_hand=hand('combo'))
        self.assertEqual([row['card_id'] for row in alone['actions']], ['combo'])
        self.assertIn('放弃本次连击', alone['actions'][0]['reason'])

    def test_face_by_default_and_remove_repeating_draw_above_three_damage(self):
        ready = [minion(3, 3, 4, 'body', can_attack=True, legal_targets=[2, 10])]
        negligible = strategy(own_board=ready, opponent_board=[minion(10, 0, 1, 'death')])
        self.assertEqual(negligible['actions'][0]['target_id'], 2)
        engine = strategy(own_board=ready, opponent_board=[minion(10, 0, 1, 'engine')])
        self.assertEqual(engine['actions'][0]['target_id'], 10)
        self.assertIn(f'{CARD_VALUE:g}', engine['actions'][0]['reason'])

    def test_outmatched_board_trades_safely_before_direct_damage(self):
        targets = (2, 10, 11, 12)
        own = [minion(3, 5, 4, 'body', can_attack=True, legal_targets=targets),
               minion(4, 1, 1, 'cheap', can_attack=True, legal_targets=targets)]
        enemies = [minion(10, 4, 3, 'body'), minion(11, 2, 3, 'body'), minion(12, 2, 3, 'body')]
        state = {'mana': 0, 'own_board': own, 'opponent_board': enemies,
                 'opponent_hero': {'entity_id': 2, 'health': 20}}
        advice = strategy(**state)
        self.assertEqual([row['target_id'] for row in advice['actions']], [11, 2])
        self.assertIn('我方随从仍可存活', advice['actions'][0]['reason'])
        self.assertEqual(advice['strategy_cue'], '先交换稳场，再打脸')
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 2)
        self.assertEqual(advice['benefits']['enemy_hero_damage'], 1)
        hidden_target = [{**own[0], 'legal_targets': None}, own[1]]
        self.assertEqual(strategy(**{**state, 'own_board': hidden_target})['actions'][0]['target_id'], 2)
        swap_only = strategy(**{**state, 'own_board': own[:1]})
        self.assertEqual(swap_only['strategy_cue'], '先交换稳场')

    def test_safe_trade_modifier_respects_current_lethal_next_reach_and_deathrattle(self):
        targets = (2, 10, 11)
        own = [minion(3, 5, 4, 'body', can_attack=True, legal_targets=targets),
               minion(4, 1, 1, 'cheap', can_attack=True, legal_targets=targets)]
        enemies = [minion(10, 6, 4, 'body'), minion(11, 2, 3, 'death')]
        state = {'mana': 0, 'own_board': own, 'opponent_board': enemies}
        self.assertEqual(strategy(**state)['actions'][0]['target_id'], 2)
        clean = [enemies[0], {**enemies[1], 'card_id': 'body'}]
        alive = strategy(**{**state, 'opponent_board': clean}, opponent_hero={'entity_id': 2, 'health': 6})
        self.assertTrue(alive['lethal'])
        self.assertEqual([row['target_id'] for row in alive['actions']], [2, 2])
        burn = strategy(**{**state, 'opponent_board': clean}, opponent_hero={'entity_id': 2, 'health': 15},
                        own_hand=[{'entity_id': 22, 'card_id': 'bolt', 'cost': 2,
                                   'legal': False, 'play_error': 'REQ_ENOUGH_MANA'}])
        self.assertEqual([row['target_id'] for row in burn['actions']], [2, 2])

    def test_strategy_cue_skips_a_repeated_part_of_the_first_compound_step(self):
        stocked = {'kind': 'play', 'card_id': 'END_004', 'cards_gained': 2}
        body = {'kind': 'play', 'card_id': 'body'}
        weapon = {'kind': 'play', 'equipment': True}
        self.assertEqual(_strategy_cue([stocked, body, weapon], CARDS, 2, (), (), False),
                         '先站场并补牌，再装备武器')
        self.assertEqual(_strategy_cue([body, stocked], CARDS, 2, (), (), False), '先站场，再补牌')

    def test_strategy_cue_names_the_split_only_when_both_ordered_attacks_are_verified(self):
        weak = minion(3, 2, 4, 'small', can_attack=True, legal_targets=(2, 10))
        strong = minion(4, 5, 4, 'body', can_attack=True, legal_targets=(2, 10))
        enemy = minion(10, 2, 2, 'small')
        trade = {'kind': 'attack', 'source_entity_id': 3, 'target_id': 10}
        face = {'kind': 'attack', 'source_entity_id': 4, 'target_id': 2}

        def cue(actions, observed_strong=strong, observed_enemy=enemy, *, lethal=False):
            own = (_unit(weak, CARDS), _unit(observed_strong, CARDS))
            return _strategy_cue(actions, CARDS, 2, own, (_unit(observed_enemy, CARDS),), lethal)

        self.assertEqual(cue([trade, face]), '低攻随从先交换，高攻随从再打脸')
        self.assertEqual(cue([face, trade]), '先打脸，再交换稳场')
        self.assertEqual(cue([trade, face], {**strong, 'attack': 2}), '先交换稳场，再打脸')
        self.assertEqual(cue([trade, face], {**strong, 'legal_targets': ()}), '先交换稳场，再打脸')
        self.assertEqual(cue([trade, face], observed_enemy={**enemy, 'divine_shield': True}), '先交换稳场，再打脸')
        self.assertEqual(cue([trade, face], lethal=True), '优先完成可见斩杀')

    def test_equivalent_exchange_preserves_the_larger_face_attack(self):
        large = minion(3, 5, 5, 'body', can_attack=True, legal_targets=[2, 10])
        small = minion(4, 3, 5, 'body', can_attack=True, legal_targets=[2, 10])
        threat = minion(10, 2, 3, 'VAC_436')
        for board in ([large, small], [small, large]):
            with self.subTest(board=board):
                advice = strategy(mana=0, own_board=board, opponent_board=[threat])
                self.assertEqual([(row['source_entity_id'], row['target_id']) for row in advice['actions']],
                                 [(4, 10), (3, 2)])
                self.assertEqual(advice['benefits']['enemy_hero_damage'], 5)
        weaker = {**small, 'health': 2}
        advice = strategy(mana=0, own_board=[large, weaker], opponent_board=[threat])
        self.assertEqual([(row['source_entity_id'], row['target_id']) for row in advice['actions']], [(3, 10), (4, 2)])

    def test_taunt_before_face_with_attacks_in_order(self):
        ready = [minion(3, 2, 4, 'body', can_attack=True, legal_targets=[10]),
                 minion(4, 4, 4, 'body', can_attack=True, legal_targets=[10])]
        advice = strategy(own_board=ready, opponent_board=[minion(10, 1, 2, 'cheap', taunt=True)])
        self.assertEqual([row['target_id'] for row in advice['actions']], [10, 2])
        self.assertEqual([row['source_entity_id'] for row in advice['actions']], [3, 4])

    def test_taunt_clearing_spell_enables_verified_lethal_before_other_plays(self):
        ready = [minion(3, 4, 4, 'body', can_attack=True, legal_targets=[10])]
        advice = strategy(own_board=ready, own_hand=hand('body', 'removal'),
                          opponent_hero={'entity_id': 2, 'health': 3, 'armor': 1},
                          opponent_board=[minion(10, 1, 3, 'cheap', taunt=True)])
        self.assertTrue(advice['lethal'])
        self.assertEqual([row['kind'] for row in advice['actions']], ['play', 'attack'])
        self.assertEqual([row['target_id'] for row in advice['actions']], [10, 2])
        self.assertEqual(advice['strategy_cue'], '先处理嘲讽，再完成斩杀')

    def test_reborn_taunt_requires_an_extra_action(self):
        ready = [minion(3, 4, 4, 'body', can_attack=True, legal_targets=[10])]
        advice = strategy(own_board=ready, own_hand=hand('removal'),
                          opponent_hero={'entity_id': 2, 'health': 3, 'armor': 1},
                          opponent_board=[minion(10, 1, 3, 'cheap', taunt=True, reborn=True)])
        self.assertFalse(advice['lethal'])
        self.assertTrue(advice['actions'])
        self.assertEqual({row['target_id'] for row in advice['actions']}, {10})

    def test_attack_guard_uses_rush_legality_and_freeze(self):
        ready = [minion(3, 6, 4, 'body', can_attack=True, rush_only=True, legal_targets=[10]),
                 minion(4, 6, 4, 'body', can_attack=True, frozen=True)]
        blocked = strategy(own_board=ready, opponent_board=[minion(10, 0, 10, 'large')])
        self.assertEqual(blocked['actions'], [])
        self.assertEqual(blocked['metrics']['own_attack'], 12)

    def test_waits_for_legal_options_and_does_next_turn_forecast_during_opponent_turn(self):
        waiting = strategy(decision_ready=False, own_hand=hand('body'))
        self.assertEqual(waiting['status'], 'waiting')
        self.assertEqual(waiting['actions'], [])
        self.assertIsNone(waiting['strategy_cue'])
        foe = strategy(own_turn=False, own_hand=hand('body'))
        self.assertEqual(foe['status'], 'opponent_turn')
        self.assertEqual(foe['actions'], [])
        self.assertIsNone(foe['strategy_cue'])
        self.assertEqual(foe['next_turn'][0]['card_id'], 'body')

    def test_no_unverified_cast_and_location_slots_are_counted(self):
        no_slot = strategy(own_hand=hand('body'), own_board_slots=7)
        self.assertEqual(no_slot['actions'], [])
        illegal = strategy(own_hand=[{'entity_id': 20, 'card_id': 'body', 'legal': False,
                                      'play_error': 'REQ_MINION_TARGET'}])
        self.assertEqual(illegal['actions'], [])
        unknown_cost = strategy(mana=None, own_hand=hand('coin', 'cheap'))
        self.assertEqual(unknown_cost['actions'], [])
        self.assertIsNone(unknown_cost['remaining_mana'])

    def test_bounded_search_with_board_and_hand_at_capacity(self):
        crowded = position(mana=10, max_mana=10, own_hand=hand(*(('body', 'cheap', 'removal', 'discover', 'bolt') * 2)),
                           own_board=[minion(index, 3, 3, 'body', can_attack=True) for index in range(3, 8)],
                           opponent_board=[minion(index, 2, 3, 'body') for index in range(10, 17)])
        started = perf_counter()
        result = recommend_turn(crowded, CARDS, budget_seconds=.025)
        self.assertLess(perf_counter() - started, .35)
        self.assertTrue(result['actions'])
        self.assertLess(result['elapsed_ms'], 300)

    def test_late_game_prefers_durable_quality_and_effects_over_small_bodies(self):
        options = hand('small', 'small', 'small', 'small', 'premium')
        plan = strategy(mana=8, max_mana=8, next_mana=9, own_hand=options, own_hand_count=len(options))
        self.assertEqual([row['card_id'] for row in plan['actions']], ['premium'])
        self.assertIn('圣盾', plan['actions'][0]['reason'])
        self.assertTrue(any(row['card_id'] == 'small' for row in plan['next_turn']))
        weak = strategy(mana=8, max_mana=8, next_mana=9,
                        own_hand=hand('small', 'small', 'small', 'small', 'weak_large'))
        self.assertTrue(weak['actions'])
        self.assertTrue(all(row['card_id'] == 'small' for row in weak['actions']))
        self.assertGreater(minion_quality(CARDS['premium']), minion_quality({**CARDS['premium'], 'text': ''}))

    def test_wide_enemy_board_prioritizes_spell_or_minion_clear_before_small_bodies(self):
        swarm = [minion(index, 2, 2, 'small') for index in range(10, 15)]
        for clear in ('CS2_032', 'area_body'):
            with self.subTest(clear=clear):
                advice = strategy(mana=8, next_mana=9, own_hand=hand('small', 'small', 'small', clear),
                                  opponent_board=swarm)
                self.assertEqual(advice['actions'][0]['card_id'], clear)
                self.assertIn('5 个敌方随从', advice['actions'][0]['reason'])
                self.assertIn('10 点场攻', advice['actions'][0]['reason'])
                self.assertEqual(advice['actions'][1]['card_id'], 'small')

    def test_symmetric_effect_counts_reborn_shield_and_collateral(self):
        own = [minion(5, 7, 2, 'large'), minion(6, 3, 2, 'body', divine_shield=True)]
        enemy = [minion(11, 2, 2, 'small', divine_shield=True), minion(12, 2, 1, 'small', reborn=True),
                 minion(13, 2, 1, 'small'), minion(14, 4, 1, 'large', dormant=True)]
        view = position(own_board=own, opponent_board=enemy)
        report = aoe_impact(view, CARDS, visible_card_effect(CARDS['CS2_062']))
        self.assertEqual((report['enemy_removed'], report['enemy_attack_removed'], report['enemy_shields']), (1, 2, 1))
        self.assertEqual((report['own_removed'], report['own_attack_removed'], report['own_shields']), (1, 7, 1))
        self.assertEqual((report['own_hero_damage'], report['enemy_hero_damage']), (3, 3))
        advice = strategy(mana=4, own_hand=hand('CS2_062', 'body'), own_board=own, opponent_board=enemy)
        self.assertNotIn('CS2_062', [row['card_id'] for row in advice['actions']])

    def test_enemy_area_uses_health_and_armor_and_symmetric_never_recommends_self_lethal(self):
        lethal = strategy(mana=4, own_hand=hand('CS2_093'),
                          opponent_hero={'entity_id': 2, 'health': 1, 'armor': 1})
        self.assertTrue(lethal['lethal'])
        self.assertEqual(lethal['actions'][0]['card_id'], 'CS2_093')
        suicidal = strategy(mana=4, own_hand=hand('CS2_062', 'body'),
                            own_hero={'entity_id': 1, 'health': 2, 'armor': 1},
                            opponent_hero={'entity_id': 2, 'health': 2, 'armor': 0},
                            opponent_board=[minion(index, 2, 2, 'small') for index in range(10, 15)])
        self.assertFalse(suicidal['lethal'])
        self.assertNotIn('CS2_062', [row['card_id'] for row in suicidal['actions']])

    def test_area_overload_is_reported_and_respected_in_next_turn_plan(self):
        advice = strategy(mana=3, max_mana=3, next_mana=4, own_hand=hand('EX1_259', 'body'),
                          opponent_board=[minion(index, 2, 2, 'small') for index in range(10, 15)])
        self.assertEqual(advice['actions'][0]['card_id'], 'EX1_259')
        self.assertIn('锁定 1 点法力', advice['actions'][0]['reason'])
        self.assertEqual(advice['next_mana'], 3)
        self.assertEqual(advice['next_turn'][0]['card_id'], 'body')

    def test_symmetric_clear_is_ordered_before_standing_minions(self):
        advice = strategy(mana=7, next_mana=8, own_hand=hand('small', 'CS2_062', 'body'),
                          opponent_board=[minion(index, 3, 2, 'small') for index in range(10, 15)])
        self.assertEqual([row['card_id'] for row in advice['actions']], ['CS2_062', 'body'])

    def test_slitherer_can_choose_guaranteed_lethal_before_the_modal(self):
        advice = strategy(own_hand=hand('BE_204'), opponent_hero={'entity_id': 2, 'health': 6})
        self.assertTrue(advice['lethal'])
        self.assertEqual(advice['actions'][0]['effect_card_id'], 'BE_013t1')
        self.assertEqual(advice['benefits']['enemy_hero_damage'], 6)
        self.assertEqual(advice['benefits']['own_attack_delta'], 6)

    def test_effect_choice_prefers_lifesteal_with_verified_continuation_target(self):
        desired = minion(10, 6, 5, 'large')
        secondary = minion(11, 1, 2, 'small')
        view = {'own_hero': {'entity_id': 1, 'health': 6, 'max_health': 30},
                'own_board': [minion(3, 6, 7, 'BE_204', taunt=True)], 'opponent_board': [desired, secondary],
                'decision_ready': False, 'mana': 0}
        advice = strategy(**view, choice=effect_menu())
        self.assertEqual(len(advice['choice_rows']), 4)
        self.assertEqual(advice['actions'][0]['effect_card_id'], 'BE_013t3')
        self.assertEqual(advice['actions'][0]['target_id'], 10)
        self.assertEqual(advice['strategy_cue'], '先选择技能效果')
        self.assertEqual(advice['benefits']['healed'], 5)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 6)
        target_prompt = {'kind': 'effect_target', 'effect_card_id': 'BE_013t3', 'source_entity_id': 3,
                         'targets': [{'entity_id': 10}, {'entity_id': 11}], 'legal_targets': [11]}
        advice = strategy(**view, choice=target_prompt)
        self.assertEqual(advice['actions'][0]['target_id'], 11)
        self.assertEqual(advice['strategy_cue'], '先指定技能目标')
        self.assertIsNone(advice['choice_rows'][0]['score'])

    def test_slitherer_accounts_for_remaining_slots_and_excludes_itself_from_buff(self):
        actual_body = minion(3, 6, 7, 'BE_204', taunt=True)
        advice = strategy(mana=0, own_board=[actual_body], own_board_slots=6, decision_ready=False,
                          opponent_board=[minion(10, 7, 12, 'large')], choice=effect_menu())
        self.assertEqual(advice['actions'][0]['effect_card_id'], 'BE_013t4')
        self.assertEqual(advice['benefits']['own_attack_delta'], 2)
        self.assertIn('没有其他友方随从', advice['choice_rows'][1]['reason'])

    def test_random_damage_only_credits_expected_values_and_waits_to_replan(self):
        advice = strategy(mana=3, decision_ready=False, own_hand=hand('body'),
                          own_board=[minion(3, 6, 7, 'BE_204')],
                          opponent_hero={'entity_id': 2, 'health': 4},
                          opponent_board=[minion(i, 3, 1, 'small') for i in range(10, 15)], choice=effect_menu())
        self.assertEqual([row['effect_card_id'] for row in advice['actions']], ['BE_013t1'])
        self.assertFalse(advice['lethal'])
        self.assertTrue(advice['benefits']['estimated'])
        self.assertGreater(advice['benefits']['enemy_attack_reduced'], 0)
        self.assertLess(advice['benefits']['enemy_attack_reduced'], 15)

    def test_deterministic_generated_cards_can_continue_the_turn(self):
        advice = strategy(mana=2, own_hand=hand('UNG_809'))
        self.assertEqual([row['card_id'] for row in advice['actions']], ['UNG_809', 'UNG_809t1'])
        self.assertTrue(advice['actions'][1]['generated'])
        self.assertNotIn('source_entity_id', advice['actions'][1])
        self.assertEqual(advice['benefits']['cards_gained'], 1)
        self.assertEqual(advice['benefits']['own_attack_delta'], 2)

    def test_small_targeted_battlecry_and_gross_draw_have_concrete_metrics(self):
        threat = minion(10, 6, 1, 'large')
        advice = strategy(mana=1, own_hand=hand('CS2_189'), opponent_board=[threat])
        self.assertEqual(advice['actions'][0]['target_id'], 10)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 6)
        self.assertEqual(advice['benefits']['own_attack_delta'], 1)
        full_draw = strategy(mana=3, own_hand=hand('draw_two'), own_hand_count=2, own_deck_count=10)
        self.assertEqual(full_draw['benefits']['cards_gained'], 2)
        limited_draw = strategy(mana=3, own_hand=hand('draw_two'), own_hand_count=10, own_deck_count=1)
        self.assertEqual(limited_draw['benefits']['cards_gained'], 1)

    def test_strategy_benefits_are_net_of_friendly_combat_losses(self):
        ready = minion(3, 1, 1, 'cheap', can_attack=True, legal_targets=[10])
        must_clear = minion(10, 7, 1, 'large', taunt=True)
        advice = strategy(own_board=[ready], opponent_board=[must_clear])
        self.assertEqual(advice['benefits']['own_attack_delta'], -1)
        self.assertEqual(advice['benefits']['enemy_attack_reduced'], 7)


if __name__ == '__main__':
    unittest.main()
