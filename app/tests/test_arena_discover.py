import unittest

from arena_discover import discover_quality, recommend_discover


CARDS = {
    'burn': {'id': 'burn', 'name': '直伤', 'type': 'SPELL', 'cost': 4, 'text': '造成6点伤害。'},
    'small': {'id': 'small', 'name': '早期随从', 'type': 'MINION', 'cost': 2, 'attack': 2, 'health': 3},
    'peer': {'id': 'peer', 'name': '同身材随从', 'type': 'MINION', 'cost': 2, 'attack': 2, 'health': 3},
    'large': {'id': 'large', 'name': '高质量随从', 'type': 'MINION', 'cost': 8, 'attack': 8, 'health': 8,
              'text': '嘲讽。圣盾。', 'mechanics': ['TAUNT', 'DIVINE_SHIELD']},
    'enemy_aoe': {'id': 'enemy_aoe', 'name': '只打敌方', 'type': 'SPELL', 'cost': 4, 'text': '对所有敌方随从造成2点伤害。'},
    'both_aoe': {'id': 'both_aoe', 'name': '双方清场', 'type': 'SPELL', 'cost': 3, 'text': '对所有随从造成2点伤害。'},
    'auto_cast': {'id': 'auto_cast', 'type': 'SPELL', 'text': '发现一张法术，然后施放。'},
    'ONY_004': {'id': 'ONY_004', 'name': '团本首领奥妮克希亚', 'type': 'MINION', 'cost': 10, 'attack': 8, 'health': 8,
                'text': '突袭。当你控制着雏龙时免疫。战吼：召唤六条2/1并具有突袭的雏龙。'},
    'TTN_715': {'id': 'TTN_715', 'name': '迷时始祖幼龙', 'type': 'MINION', 'cost': 4, 'attack': 4, 'health': 5,
                'text': '嘲讽。当你抽到该牌时，随机将一张龙牌置入你的手牌。'},
    'TRL_526': {'id': 'TRL_526', 'name': '龙喉喷火者', 'type': 'MINION', 'cost': 5, 'attack': 3, 'health': 6,
                'text': '战吼：对所有其他随从造成1点伤害。'},
}


def choose(*ids, mana=4, **board):
    return {'own_turn': True, 'decision_ready': False, 'mana': mana, 'next_mana': mana + 1,
            'own_board': [], 'opponent_board': [], 'own_hero': {'health': 25, 'armor': 0},
            'opponent_hero': {'health': 25, 'armor': 0}, 'own_hand_count': 3,
            'choice': {'kind': 'discover', 'options': [{'card_id': key, 'entity_id': i + 20} for i, key in enumerate(ids)]},
            **board}


class DiscoverTests(unittest.TestCase):
    def test_dark_gift_screenshot_prefers_full_onyxia_effect_with_or_without_gift(self):
        position = choose('TTN_715', 'TRL_526', 'ONY_004', mana=0, next_mana=2, max_mana=1)
        quality = {'TTN_715': 76}
        base = recommend_discover(position, CARDS, quality=quality)
        self.assertEqual(base['actions'][0]['card_id'], 'ONY_004')
        self.assertIn('6 个 2/1突袭雏龙', base['actions'][0]['reason'])
        for option, gift in zip(position['choice']['options'], ('EDR_100t5', 'EDR_100t6', 'EDR_100t2')):
            option['gift_card_id'] = gift
        plan = recommend_discover(position, CARDS, quality=quality)
        onyxia, time_lost, scorcher = plan['choice_rows']
        self.assertEqual([row['choice_index'] for row in plan['choice_rows']], [2, 0, 1])
        self.assertEqual((onyxia['effective_cost'], onyxia['effective_attack'], onyxia['effective_health']), (8, 6, 8))
        self.assertIn('按获得后的费用', onyxia['reason'])
        self.assertIn('控制雏龙时本体免疫', onyxia['reason'])
        self.assertIn('打出时另召唤一个 2/2 复制', time_lost['reason'])
        self.assertIn('发现获得不触发抽到时的随机龙', time_lost['reason'])
        self.assertIn('冲锋', scorcher['reason'])
        self.assertIn('对其他所有随从各造成 1 点伤害', scorcher['reason'])

    def test_token_and_copy_scores_respect_slots_and_urgent_defense(self):
        limited = choose('TTN_715', 'ONY_004', own_board_slots=6, mana=10)
        limited['choice']['options'][0]['gift_card_id'] = 'EDR_100t5'
        result = recommend_discover(limited, CARDS)
        rows = {row['card_id']: row for row in result['choice_rows']}
        self.assertIn('没有空位放额外复制', rows['TTN_715']['reason'])
        self.assertNotIn('6 个 2/1', rows['ONY_004']['reason'])
        danger = choose('ONY_004', 'small', 'enemy_aoe', mana=4, own_hero={'health': 8},
                        opponent_board=[{'entity_id': i + 30, 'attack': 3, 'health': 2} for i in range(4)])
        danger['choice']['options'][0]['gift_card_id'] = 'EDR_100t2'
        result = recommend_discover(danger, CARDS)
        self.assertEqual(result['actions'][0]['card_id'], 'enemy_aoe')
        self.assertIn('承受致命场攻', next(row['reason'] for row in result['choice_rows'] if row['card_id'] == 'ONY_004'))

    def test_charge_gift_can_finish_after_battlecry_removes_taunt(self):
        position = choose('ONY_004', 'TRL_526', 'small', mana=5, opponent_hero={'health': 3},
                          opponent_board=[{'entity_id': 30, 'attack': 5, 'health': 1, 'taunt': True}])
        self.assertFalse(recommend_discover(position, CARDS)['lethal'])
        position['choice']['options'][1]['gift_card_id'] = 'EDR_100t6'
        advisory = recommend_discover(position, CARDS)
        self.assertEqual(advisory['actions'][0]['card_id'], 'TRL_526')
        self.assertTrue(advisory['lethal'])
        position['opponent_secret_count'] = 1
        conditional = recommend_discover(position, CARDS)
        self.assertFalse(conditional['lethal'])
        self.assertIn('未知奥秘', conditional['actions'][0]['reason'])

    def test_deck_top_gift_waits_for_actual_draw_before_charging(self):
        cards = {**CARDS, 'charge': {'id': 'charge', 'name': '冲锋随从', 'type': 'MINION', 'cost': 2,
                                    'attack': 2, 'health': 1, 'text': '冲锋。'}}
        position = choose('small', 'charge', mana=2, opponent_hero={'health': 2})
        self.assertTrue(recommend_discover(position, cards)['lethal'])
        position['choice']['options'][1]['gift_card_id'] = 'EDR_100t8'
        plan = recommend_discover(position, cards)
        self.assertFalse(plan['lethal'])
        row = next(row for row in plan['choice_rows'] if row['card_id'] == 'charge')
        self.assertIn('抽到时才进入手牌', row['reason'])

    def test_affordable_face_damage_wins_with_confirmed_armor_and_taunt(self):
        position = choose('small', 'burn', 'large', opponent_hero={'health': 4, 'armor': 2},
                          opponent_board=[{'entity_id': 8, 'attack': 4, 'health': 8, 'taunt': True}])
        plan = recommend_discover(position, CARDS, quality={'large': 100})
        self.assertTrue(plan['lethal'])
        self.assertEqual(plan['actions'][0]['card_id'], 'burn')
        self.assertEqual(plan['actions'][0]['name'], '直伤')
        self.assertEqual(plan['actions'][0]['choice_index'], 1)
        self.assertIn('生命加护甲为 6', plan['actions'][0]['reason'])

    def test_too_expensive_or_immune_face_is_not_a_lethal(self):
        too_little_mana = choose('large', 'burn', 'small', mana=2, opponent_hero={'health': 5, 'armor': 0})
        result = recommend_discover(too_little_mana, CARDS)
        self.assertFalse(result['lethal'])
        self.assertEqual(result['actions'][0]['card_id'], 'small')
        immune = choose('burn', 'small', 'large', opponent_hero={'health': 2, 'immune': True})
        self.assertFalse(recommend_discover(immune, CARDS)['lethal'])

    def test_area_removal_beats_small_board_development_when_behind(self):
        enemy = [{'entity_id': 20 + i, 'attack': 2, 'health': 2} for i in range(5)]
        position = choose('small', 'burn', 'enemy_aoe', opponent_board=enemy, own_hero={'health': 8})
        plan = recommend_discover(position, CARDS)
        self.assertEqual(plan['actions'][0]['card_id'], 'enemy_aoe')
        self.assertIn('5 个敌方随从', plan['actions'][0]['reason'])
        self.assertIn('10 点场攻', plan['actions'][0]['reason'])

    def test_symmetric_damage_penalizes_destroying_our_own_board(self):
        enemy = [{'entity_id': 3, 'attack': 1, 'health': 1}, {'entity_id': 4, 'attack': 2, 'health': 2}]
        ours = [{'entity_id': 10 + i, 'attack': 4, 'health': 2} for i in range(3)]
        plan = recommend_discover(choose('both_aoe', 'enemy_aoe', 'small', opponent_board=enemy, own_board=ours), CARDS)
        self.assertEqual(plan['actions'][0]['card_id'], 'enemy_aoe')
        symmetric = next(row for row in plan['choice_rows'] if row['card_id'] == 'both_aoe')
        self.assertIn('失去 3 个我方随从', symmetric['reason'])

    def test_actual_class_quality_breaks_comparable_card_tie(self):
        position = choose('small', 'peer')
        stats = [dict(id='small', class_name='MAGE', tier=50), dict(id='peer', class_name='MAGE', tier=80),
                 dict(id='peer', class_name='ROGUE', tier=20)]
        quality = discover_quality(position, CARDS, stats, class_name='Mage', mode='underground')
        plan = recommend_discover(position, CARDS.values(), quality=quality)
        self.assertEqual(quality, {'small': 50, 'peer': 80})
        self.assertEqual(plan['actions'][0]['card_id'], 'peer')
        self.assertIn('牌质 80/100', plan['actions'][0]['reason'])

    def test_wait_state_and_unknown_candidates_do_not_get_confident_advice(self):
        plan = recommend_discover(choose('small', 'unknown', 'burn'), CARDS)
        self.assertFalse(plan['actions'])
        self.assertEqual([(row['choice_index'], row['score']) for row in plan['choice_rows'] if row['score'] is None], [(1, None)])
        self.assertFalse(recommend_discover({'choice': {'kind': 'discover'}}, CARDS)['actions'])
        self.assertEqual(discover_quality(choose('small'), CARDS, [{'id': 'small', 'class_name': 'ROGUE', 'tier': 80}],
                                          class_name='Mage'), {})

    def test_local_choice_on_opponent_turn_ignores_stale_mana(self):
        position = choose('large', 'small', 'burn', own_turn=False, mana=10, next_mana=3,
                          opponent_hero={'health': 5, 'armor': 0})
        result = recommend_discover(position, CARDS)
        self.assertEqual(result['actions'][0]['card_id'], 'small')
        self.assertFalse(result['lethal'])

    def test_special_discover_source_does_not_assume_playing_the_selected_card(self):
        position = choose('large', 'small', 'burn', opponent_hero={'health': 5, 'armor': 0})
        position['choice']['source_card_id'] = 'auto_cast'
        self.assertFalse(recommend_discover(position, CARDS)['lethal'])

    def test_runtime_discount_allows_immediate_use(self):
        position = choose('large', 'small', 'burn', mana=2, opponent_hero={'health': 5, 'armor': 0})
        position['choice']['options'][2]['cost'] = 2
        result = recommend_discover(position, CARDS)
        self.assertEqual(result['actions'][0]['card_id'], 'burn')
        self.assertTrue(result['lethal'])
