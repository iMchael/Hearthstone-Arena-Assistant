"""Small, anonymous turn states exercising legal sources and target changes."""
import unittest

from arena_battle_strategy import recommend_turn


def card(key, kind, cost, text='', **kw):
    return dict(id=key, type=kind, name=key, cost=cost, text=text, **kw)


CARDS = {c['id']: c for c in (
    card('WW_044t', 'SPELL', 3, '当本牌被使用，弃掉或摧毁时，对生命值最低的敌人造成$4点伤害。'),
    card('SW_040', 'SPELL', 2, '对生命值最低的敌人造成$2点伤害两次。'),
    card('bolt', 'SPELL', 2, '造成$3点伤害。'),
    card('ping', 'HERO_POWER', 2, '造成1点伤害。'),
    card('coin', 'SPELL', 0, '在本回合中，获得一个法力水晶。'),
    card('VAC_323', 'SPELL', 2), card('VAC_323t', 'SPELL', 2), card('VAC_323t2', 'SPELL', 2),
    card('VAC_425', 'LOCATION', 4, health=5),
    card('WW_001t7', 'MINION', 2, attack=2, health=2),
    card('CS3_022', 'MINION', 2, attack=2, health=1),
    card('body', 'MINION', 3, attack=3, health=3),
    card('wall', 'MINION', 4, '嘲讽。亡语：抽一张牌。', attack=4, health=4),
    card('WW_418', 'MINION', 3, '突袭。50%几率攻击错误的敌人。', attack=4, health=4),
    card('TOY_370', 'MINION', 4, '战吼：随机对一个敌人造成2点伤害，触发三次。', attack=3, health=3),
    card('RLK_505', 'MINION', 6, attack=5, health=5),
    card('dagger', 'WEAPON', 2, attack=2, durability=2),
    card('delayed', 'MINION', 1, '亡语：随机对一个敌人造成4点伤害。', attack=1, health=1),
    card('EX1_277', 'SPELL', 1, '造成$3点伤害，随机分配到所有敌人身上。'),
)}


def hand(*ids):
    return [dict(entity_id=100+i, card_id=c, legal=True, **({'legal_targets': [2]} if c == 'bolt' else {}))
            for i, c in enumerate(ids)]


def ally(attack, entity=4, **kw):
    return dict(dict(entity_id=entity, card_id='body', attack=attack, health=3, can_attack=True,
                     legal_targets=[2, 3]), **kw)


def foe(hp, **kw):
    return dict(dict(entity_id=3, card_id='body', attack=1, health=hp), **kw)


def plan(hp=20, mana=5, armor=0, **changes):
    state = dict(own_turn=True, decision_ready=True, mana=mana, max_mana=mana,
                 own_hand=[], own_board=[], opponent_board=[], own_hero=dict(entity_id=1, health=25),
                 opponent_hero=dict(entity_id=2, health=hp, armor=armor))
    return recommend_turn({**state, **changes}, CARDS)


def reach(result):
    m = result['metrics']
    return m.get('lethal_damage'), m.get('lethal_max')


class LethalTests(unittest.TestCase):
    def test_lower_health_by_attacking_before_sludge_and_recalculate(self):
        inputs = dict(own_hand=hand('WW_044t'), opponent_board=[foe(5)])
        for hero, attacks in ((7, [ally(3)]), (9, [ally(3), ally(2, 5)]), (4, [])):
            p = plan(hero, own_board=attacks, **inputs)
            self.assertTrue(p['lethal'], p)
            self.assertEqual([a['kind'] for a in p['actions']], ['attack'] * len(attacks) + ['play'])
            self.assertEqual(p['spell_damage'], 4)
            self.assertNotIn('target_id', p['actions'][-1])
            self.assertIn('生命值最低', p['actions'][-1]['reason'])
            self.assertEqual(reach(p), (hero, hero))
        self.assertEqual(reach(plan(4, mana=2, **inputs)), (0, 0))

    def test_tie_is_only_a_chance_and_armor_does_not_decide_lowest(self):
        p = plan(7, own_board=[ally(3)], own_hand=hand('WW_044t'), opponent_board=[foe(4)])
        self.assertFalse(p['lethal'])
        self.assertEqual(reach(p), (3, 7))
        self.assertIn('随机', p['summary'])
        self.assertEqual(reach(plan(3, armor=2, own_hand=hand('WW_044t'), opponent_board=[foe(4)])), (4, 4))
        self.assertTrue(plan(3, armor=1, own_hand=hand('WW_044t'), opponent_board=[foe(4)])['lethal'])
        for blocker in (foe(2), foe(2, stealth=True), foe(2, divine_shield=True), foe(None)):
            self.assertEqual(reach(plan(4, own_hand=hand('WW_044t'), opponent_board=[blocker])), (0, 0))

    def test_repeated_lowest_health_retargets_on_each_hit(self):
        p = plan(4, own_hand=hand('SW_040'), opponent_board=[foe(1)])
        self.assertEqual(reach(p), (2, 2))
        self.assertFalse(p['lethal'])
        self.assertEqual(reach(plan(4, own_hand=hand('SW_040'), opponent_board=[foe(1, divine_shield=True)])), (0, 0))

    def test_spell_weapon_minion_and_power_spend_once(self):
        inputs = dict(own_hand=hand('bolt'), own_board=[ally(4)],
                      own_weapon=dict(card_id='dagger', attack=2, durability=1),
                      own_hero=ally(2, 1, attacks_remaining=2, health=21),
                      hero_power=dict(card_id='ping', entity_id=15, ready=True, legal_targets=[2]))
        self.assertEqual(reach(plan(mana=3, **inputs)), (9, 9))
        self.assertEqual(reach(plan(mana=4, **inputs)), (10, 10))
        self.assertTrue(plan(9, mana=4, armor=1, **inputs)['lethal'])
        self.assertFalse(plan(9, mana=3, armor=1, **inputs)['lethal'])
        self.assertEqual(reach(plan(25, mana=0, **inputs)), (6, 6))

    def test_threats_shields_and_illegal_targets(self):
        self.assertEqual(reach(plan(20, own_board=[ally(8)], opponent_board=[foe(9, taunt=True)],
                                    own_hand=hand('bolt'))), (3, 3))
        for fields in (dict(frozen=True), dict(rush_only=True), dict(attacks_remaining=0), dict(legal_targets=[3])):
            self.assertEqual(reach(plan(20, own_board=[ally(8, **fields)])), (0, 0))
        p = plan(20, own_board=[ally(2)], own_hand=hand('bolt'),
                 opponent_hero=dict(entity_id=2, health=20, divine_shield=True))
        self.assertEqual(reach(p), (3, 3))
        self.assertFalse(plan(3, own_board=[ally(3)], opponent_secret_count=1)['lethal'])

    def test_random_location_minion_spell_and_delayed_damage(self):
        edge = dict(entity_id=8, card_id='VAC_425', ready=True, durability=2)
        inputs = dict(own_locations=[edge], own_hand=hand('TOY_370', 'EX1_277'))
        self.assertEqual(reach(plan(20, **inputs)), (12, 12))
        self.assertEqual(reach(plan(20, opponent_board=[foe(9)], **inputs)), (0, 12))
        self.assertTrue(plan(9, **inputs)['lethal'])
        self.assertFalse(plan(9, opponent_board=[foe(9)], **inputs)['lethal'])
        self.assertEqual(reach(plan(20, own_locations=[dict(edge, ready=False)], own_hand=hand('delayed'))), (0, 0))
        board = [ally(1, i, can_attack=False) for i in range(10, 17)]
        self.assertEqual(reach(plan(20, own_board=board, own_hand=hand('TOY_370'))), (0, 0))

    def test_replay_corpse_spender_and_spell_power_drinks(self):
        for count, expected in ((None, 0), (0, 0), (3, 6), (8, 10)):
            p = plan(20, mana=6, own_hand=hand('RLK_505'), own_corpses=count, opponent_board=[foe(12)])
            self.assertEqual(reach(p), (0, expected))
        for name, expected in (('VAC_323', 6), ('VAC_323t', 4), ('VAC_323t2', 2)):
            p = plan(21, mana=6, own_hand=hand(name), own_board=[ally(0, can_attack=False, spell_power=1)])
            self.assertEqual(reach(p), (expected, expected))
        self.assertEqual(reach(plan(21, mana=4, own_hand=hand('VAC_323'))), (2, 2))

    def test_return_taunt_instead_of_relying_on_misdirected_attack(self):
        inputs = dict(own_board=[ally(5, legal_targets=[3])], opponent_board=[foe(4, taunt=True, card_id='wall')])
        self.assertFalse(plan(5, own_hand=hand('WW_418'), **inputs)['lethal'])
        bounce = dict(hand('WW_001t7')[0], legal_targets=[3])
        p = plan(5, own_hand=[bounce, hand('WW_418')[0] | {'entity_id': 111}], **inputs)
        self.assertTrue(p['lethal'])
        self.assertEqual(p['actions'][0]['card_id'], 'WW_001t7')
        self.assertEqual(p['actions'][0]['target_id'], 3)
        self.assertEqual(reach(plan(20, own_board=[ally(4, card_id='WW_418')], opponent_board=[foe(4)])), (0, 4))

    def test_no_stale_window_and_no_double_use(self):
        self.assertEqual(reach(plan(10, mana=3, own_hand=hand('bolt', 'bolt'))), (3, 3))
        for state in ({'own_turn': False}, {'decision_ready': False}, {'finished': True},
                      {'opponent_hero': None}, {'mana': None}):
            self.assertEqual(reach(plan(own_hand=hand('bolt'), **state)), (None, None))
