"""Hero powers should fill spare mana and keep tactical exceptions."""
import unittest

from arena_battle_strategy import recommend_turn


CARDS = {
    'recruit': dict(type='HERO_POWER', cost=2, text='英雄技能 召唤一个{0}的白银之手新兵。'),
    'ping': dict(type='HERO_POWER', cost=2, text='英雄技能 造成$1点伤害。'),
    'shot': dict(type='HERO_POWER', cost=2, text='英雄技能 对敌方英雄造成$2点伤害。'),
    'tap': dict(type='HERO_POWER', cost=2, text='英雄技能 抽一张牌并受到$2点伤害。'),
    'two': dict(type='MINION', cost=2, attack=2, health=2),
    'three': dict(type='MINION', cost=3, attack=3, health=4),
    'four': dict(type='MINION', cost=4, attack=4, health=5),
    'large': dict(type='MINION', cost=8, attack=8, health=8),
    'bolt': dict(type='SPELL', cost=2, text='造成$3点伤害。'),
    'unknown': dict(type='SPELL', cost=2, text='触发未建模的效果。'),
}
CARDS = {key: dict(id=key, name=key, **card) for key, card in CARDS.items()}


def plan(*keys, mana=5, cap=5, power='recruit', enemy=None, health=30, own_health=30, legal=True):
    board = [dict(entity_id=7, attack=enemy[0], health=enemy[1])] if enemy else []
    hero_power = dict(entity_id=3, card_id=power, ready=True)
    if power == 'ping':
        hero_power['legal_targets'] = [2, 7] if enemy else [2]
    hand = [dict(entity_id=10 + i, card_id=k, legal=legal,
                 legal_targets=[2] if k == 'bolt' else None) for i, k in enumerate(keys)]
    return recommend_turn(dict(own_turn=True, mana=mana, max_mana=cap, own_hand=hand, own_hand_count=len(hand),
                               own_board=[], opponent_board=board, hero_power=hero_power,
                               own_hero=dict(entity_id=1, health=own_health, max_health=30),
                               opponent_hero=dict(entity_id=2, health=health)), CARDS)


def cards(result):
    return [row.get('card_id') for row in result['actions']]


class HeroPowerPriorityTest(unittest.TestCase):
    def test_mana_cap_matters_even_when_only_two_mana_are_left(self):
        self.assertEqual(cards(plan('two', mana=2, cap=4)), ['recruit'])
        for cap in (5, 10):
            for power in ('shot', 'recruit', 'tap'):
                with self.subTest(cap=cap, power=power):
                    self.assertEqual(cards(plan('two', power=power, mana=2, cap=cap)), ['two'])

    def test_routine_power_cannot_replace_a_second_card_or_change_the_curve(self):
        for power in ('recruit', 'tap', 'shot', 'ping'):
            with self.subTest(power=power):
                self.assertCountEqual(cards(plan('three', 'two', power=power)), ['three', 'two'])
                self.assertEqual(cards(plan('three', 'four', power=power)), ['four'])

    def test_use_spare_mana_after_the_card_even_with_expensive_cards_left(self):
        for power in ('recruit', 'tap', 'shot', 'ping'):
            for hand in [('three',), ('three', 'large')]:
                with self.subTest(power=power, hand=hand):
                    result = plan(*hand, power=power)
                    self.assertEqual(cards(result), ['three', power])
                    self.assertEqual(result['remaining_mana'], 0)

    def test_ready_power_without_playable_cards(self):
        self.assertEqual(cards(plan(mana=2)), ['recruit'])
        self.assertEqual(cards(plan('large', mana=2)), ['recruit'])
        self.assertEqual(cards(plan('unknown', mana=2, legal=False)), ['recruit'])

    def test_known_legal_unmodelled_card_leaves_decision_to_player(self):
        self.assertEqual(cards(plan('unknown', mana=2)), [])
        self.assertEqual(cards(plan('three', 'unknown')), ['three'])
        self.assertEqual(cards(plan('unknown', mana=2, cap=4)), ['recruit'])
        result = plan('unknown', mana=2, power='shot', health=2)
        self.assertTrue(result['lethal'])
        self.assertEqual(cards(result), ['shot'])

    def test_expensive_threat_is_a_good_power_target_but_small_token_is_not(self):
        result = plan('three', mana=3, power='ping', enemy=(5, 1))
        self.assertEqual(cards(result), ['ping'])
        self.assertEqual(result['actions'][0]['target_id'], 7)
        self.assertEqual(cards(plan('three', mana=3, power='ping', enemy=(1, 1))), ['three'])
        self.assertEqual(cards(plan('three', mana=3, power='ping', enemy=(5, 2))), ['three'])

    def test_power_stops_a_visible_lethal_attack(self):
        result = plan('two', mana=2, power='ping', enemy=(1, 1), own_health=1)
        self.assertEqual(cards(result), ['ping'])
        self.assertEqual(result['actions'][0]['target_id'], 7)

    def test_spell_and_power_lethal_overrides_four_drop(self):
        result = plan('bolt', 'four', mana=4, power='shot', health=5)
        self.assertTrue(result['lethal'])
        self.assertCountEqual(cards(result), ['bolt', 'shot'])
        self.assertEqual(result['remaining_mana'], 0)
