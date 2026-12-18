"""Location decisions with synthetic, public board positions."""
import unittest

from arena_battle_guide import guide_markers
from arena_battle_locations import RULES
from arena_battle_strategy import recommend_turn


def card(key, name, cost, health, attack=None):
    return dict(id=key, name=name, cost=cost, health=health, durability=0,
                attack=attack, type='LOCATION' if attack is None else 'MINION')


CARDS = {c['id']: c for c in (
    card('TIME_044', '过去的诺莫瑞根', 2, 3), card('TIME_044t1', '现在的诺莫瑞根', 2, 3),
    card('TIME_044t2', '未来的诺莫瑞根', 2, 3), card('TIME_810', '过去的银月城', 4, 3),
    card('TIME_810t2', '未来的银月城', 4, 3), card('SC_019', '雷兽窟', 3, 3),
    card('BE_561', '起源熔炉', 3, 2), card('VAC_425', '大地之末号', 4, 5),
    card('VAC_334', '小玩物小屋', 3, 4), card('REV_602', '夜隐者圣所', 3, 3),
    card('CATA_477', '守护巨龙之厅', 2, 2), card('TTN_465', '意志熔炉', 3, 2),
    card('small', '小随从', 2, 3, 2), card('medium', '中型随从', 3, 4, 3),
    card('big', '大随从', 4, 5, 4), card('unknown', '特殊地标', 2, 3),
)}


def loc(key, uses=2, **kw):
    return dict(dict(entity_id=31, zone_position=1, card_id=key, card_type='LOCATION',
                     ready=True, legal=True, durability=uses), **kw)


def body(entity, attack=2, hp=2, **kw):
    return dict(entity_id=entity, card_id='small', attack=attack, health=hp, **kw)


def scene(mana, *cards, own=(), enemy=(), locations=(), armor=0, hp=30, **kw):
    hand = [dict(card_id=key, entity_id=20+i, zone_position=i+1, legal=True) for i, key in enumerate(cards)]
    return dict(dict(own_turn=True, decision_ready=True, mana=mana, max_mana=6, next_mana=7,
                     own_hero=dict(entity_id=1, health=28, armor=armor),
                     opponent_hero=dict(entity_id=2, health=hp), own_hand=hand, own_hand_count=len(hand),
                     own_board=own, own_locations=locations, own_board_slots=len(own)+len(locations),
                     opponent_board=enemy, opponent_board_slots=len(enemy)), **kw)


def plan(*args, **kw):
    return recommend_turn(scene(*args, **kw), CARDS)


class LocationTests(unittest.TestCase):
    def test_stronger_immediate_board_wins_at_equal_cost(self):
        for allies in ([], [body(3)], [body(3), body(4)]):
            for mana, weaker, stronger in ((4, 'TIME_810', 'big'), (3, 'SC_019', 'medium'),
                                           (3, 'VAC_334', 'medium'), (2, 'TIME_044', 'small')):
                with self.subTest(weaker=weaker, board=len(allies)):
                    result = plan(mana, weaker, stronger, own=allies)
                    self.assertEqual(stronger, result['actions'][0]['card_id'])

    def test_plan_spare_mana_but_do_not_invent_a_target(self):
        result = plan(2, 'TIME_044')
        self.assertEqual(['play'], [a['kind'] for a in result['actions']])
        self.assertEqual(3, result['benefits']['location_charges_remaining'])
        self.assertIsNone(result['benefits']['location_damage_remaining'])
        self.assertFalse(plan(1, 'TIME_044')['actions'])
        self.assertFalse(plan(2, 'TIME_044', own_board_slots=7)['actions'])
        self.assertFalse(plan(0, locations=[loc('unknown')])['actions'])

    def test_clear_competes_with_minion_and_accounts_for_shield_and_reborn(self):
        result = plan(3, 'medium', 'SC_019', enemy=[body(i, 3, 1) for i in (4, 5, 6)])
        self.assertEqual(['play', 'location'], [a['kind'] for a in result['actions']])
        self.assertEqual(9, result['benefits']['enemy_attack_reduced'])
        self.assertEqual(1, result['benefits']['enemy_hero_damage'])
        protected = plan(0, locations=[loc('SC_019')], enemy=[body(4, 2, 1, divine_shield=True),
                                                              body(5, 3, 1, reborn=True)])
        self.assertEqual(0, protected['benefits']['enemy_attack_reduced'])
        self.assertEqual(8, plan(0, locations=[loc('SC_019', 1)])['benefits']['own_attack_delta'])

    def test_strong_summons_spend_armor_only_if_available_and_respect_slots(self):
        for armor, attack in ((2, 3), (3, 6)):
            result = plan(3, 'BE_561', armor=armor)
            self.assertEqual(attack, result['benefits']['own_attack_delta'])
            self.assertEqual(1, result['benefits']['location_charges_remaining'])
        self.assertEqual('BE_561', plan(3, 'medium', 'BE_561', armor=3)['actions'][0]['card_id'])
        self.assertFalse(plan(0, locations=[loc('BE_561')], own_board_slots=7)['actions'])
        copy = plan(0, own=[body(7, 7, 7)], locations=[loc('TTN_465', legal_targets=[7])], hp=6)
        self.assertEqual(7, copy['benefits']['own_attack_delta'])
        self.assertFalse(copy['lethal'])

    def test_nomoregan_three_stages_real_targets_and_visual_order(self):
        for key, remaining in (('TIME_044', 2), ('TIME_044t1', 1), ('TIME_044t2', 0)):
            p = scene(0, locations=[loc(key, remaining+1, legal_targets=[5, 7])],
                      own=[body(7, 3, 2, zone_position=2, can_attack=True, legal_targets=[2])],
                      enemy=[body(5, zone_position=1)], hp=5)
            result = recommend_turn(p, CARDS)
            use, swing = result['actions']
            self.assertTrue(result['lethal'])
            self.assertEqual(('location', 31, 7, remaining), (use['kind'], use['source_entity_id'],
                                                              use['target_id'], use['durability_remaining']))
            self.assertEqual(2, swing['target_id'])
            self.assertEqual([0, 1, 2], [m.step for m in guide_markers(p, result)])
            self.assertEqual(5, result['benefits']['enemy_hero_damage'])

    def test_buff_does_not_add_deathrattle_to_immediate_lethal(self):
        result = plan(0, locations=[loc('TIME_044t1', 2, legal_targets=[3])],
                      own=[body(3, 3, 2, can_attack=True, legal_targets=[2])], hp=7)
        self.assertFalse(result['lethal'])
        self.assertEqual(5, result['benefits']['enemy_hero_damage'])
        self.assertIn('未来的诺莫瑞根', result['location_status'][0])
        self.assertIn('冷却', result['location_status'][0])
        self.assertFalse(any(a.get('projected_kind') == 'location' for a in result['next_turn']))

    def test_no_reuse_or_activation_in_cooldown(self):
        for change in (dict(ready=False), dict(legal=False), dict(exhausted=True, location_cooldown=0),
                       dict(location_cooldown=1), dict(play_error='REQ_NOT_EXHAUSTED_LOCATION')):
            self.assertFalse(plan(0, locations=[loc('BE_561', **change)])['actions'])
        self.assertFalse(plan(0, locations=[loc('SC_019', 0)])['actions'])
        result = plan(0, locations=[loc('BE_561', 2)])
        self.assertEqual(1, len(result['actions']))
        self.assertEqual(1, result['benefits']['location_charges_remaining'])
        self.assertIn('冷却中', result['location_status'][0])

    def test_only_legal_friendly_targets_and_no_fatigue(self):
        for targets in (None, [], [7]):
            self.assertFalse(plan(0, locations=[loc('TIME_044', legal_targets=targets)],
                                  own=[body(3)], enemy=[body(7)])['actions'])
        self.assertFalse(plan(0, locations=[loc('VAC_334')], own_deck_count=0)['actions'])
        self.assertFalse(plan(0, locations=[loc('VAC_334')], own_hand_count=10)['actions'])

    def test_buff_in_hand_then_deploy_the_buffed_body(self):
        result = plan(2, 'small', locations=[loc('CATA_477', legal_targets=[20])])
        self.assertEqual(['location', 'play'], [a['kind'] for a in result['actions']])
        self.assertEqual(4, result['benefits']['own_attack_delta'])

    def test_silvermoon_random_target_not_a_guaranteed_clear_or_lethal(self):
        result = plan(0, locations=[loc('TIME_810t1')], enemy=[body(6, 5, 1), body(7, 2, 7)], hp=2)
        self.assertFalse(result['lethal'])
        self.assertTrue(result['benefits']['estimated'])
        self.assertEqual(2.5, result['benefits']['enemy_attack_reduced'])
        self.assertNotIn('target_id', result['actions'][0])
        deterministic = plan(0, locations=[loc('TIME_810t2', 1)], enemy=[body(6, 5, 1), body(7, 2, 7)], hp=2)
        self.assertTrue(deterministic['lethal'])

    def test_mixed_locations_do_not_multiply_non_damage_charges(self):
        result = plan(0, locations=[loc('VAC_425', 3), loc('BE_561', 2, entity_id=32, ready=False)])
        self.assertEqual(4, result['benefits']['location_charges_remaining'])
        self.assertEqual(2, result['benefits']['edge_charges_remaining'])
        self.assertEqual(6, result['benefits']['location_damage_remaining'])

    def test_all_registered_locations_tolerate_partial_boards(self):
        for key, rule in RULES.items():
            with self.subTest(key=key):
                result = plan(0, locations=[loc(key, rule.uses, legal_targets=[2, 3, 4])],
                              own=[body(3)], enemy=[body(4, 5, 3)])
                self.assertLessEqual(sum(a['kind'] == 'location' for a in result['actions']), 1)
