import unittest

from arena_live import plan_battle_position


CARDS = {
    'BE_734': {'id': 'BE_734', 'type': 'MINION', 'name': '同化软泥怪', 'cost': 4, 'attack': 3, 'health': 2,
               'text': '战吼：&在本回合结束时，召唤一个本随从的复制。'},
    'CS3_025': {'id': 'CS3_025', 'type': 'MINION', 'name': '伦萨克大王', 'cost': 5, 'attack': 3, 'health': 6,
                'text': '突袭。每当本随从攻击时，&使你手牌中的所有随从牌获得+1/+1。'},
    'BE_701': {'id': 'BE_701', 'type': 'MINION', 'name': 'OC91战车', 'cost': 5, 'attack': 3, 'health': 4,
               'text': '在你使用一张随从牌后，&抽一张牌。'},
    'EGG': {'id': 'EGG', 'type': 'MINION', 'name': '蛛魔之卵'},
}


def context(*, own_board=3, enemy=True, hand=(9, 6, 3, 4), next_mana=4):
    options = [{'choice_index': index, 'entity_id': 100 + index, 'card_id': card_id,
                'side': 'left' if index < 2 else 'right', 'half': 'effect' if index % 2 else 'trigger'}
               for index, card_id in enumerate(('CS3_025', 'CS3_025', 'BE_701', 'BE_701'))]
    return {'turn': 6, 'own_turn': True, 'mana': 0, 'next_mana': next_mana, 'own_hand_count': len(hand),
            'own_hero': {'attack': 0, 'health': 24}, 'opponent_hero': {'attack': 0, 'health': 25},
            'own_board': [{'entity_id': i + 20, 'attack': 2, 'health': 2} for i in range(own_board)],
            'opponent_board': [{'entity_id': 97, 'card_id': 'EGG', 'attack': 0, 'health': 2}] if enemy else [],
            'own_hand': [{'entity_id': i + 3, 'card_type': 'MINION', 'cost': cost} for i, cost in enumerate(hand)],
            'choice': {'kind': 'assemble', 'id': 5,
                       'base': {'card_id': 'BE_734', 'entity_id': 99, 'cost': 4, 'attack': 3, 'health': 2},
                       'options': options}}


class AssembleTests(unittest.TestCase):
    def test_replaces_only_selected_half_and_values_safe_rush_copy(self):
        plan = plan_battle_position(context(), list(CARDS.values()), mode='underground')
        self.assertEqual(plan['status'], 'assemble')
        self.assertEqual([row['entity_id'] for row in plan['choice_rows']], [100, 101, 102, 103])
        self.assertEqual(plan['actions'][0]['choice_index'], 0)
        self.assertIn('蛛魔之卵', plan['actions'][0]['reason'])
        self.assertIn('召唤一个本随从的复制', plan['actions'][0]['effect'])
        self.assertTrue(plan['choice_rows'][1]['trigger'].startswith('战吼'))
        self.assertNotIn('复制', plan['choice_rows'][1]['effect'])
        self.assertIn('没有可同回合接上', plan['choice_rows'][2]['reason'])

    def test_board_space_and_hand_resources_change_preferred_replacement(self):
        full = plan_battle_position(context(own_board=6), CARDS)
        self.assertIn('场位不足', full['choice_rows'][0]['reason'])
        self.assertEqual(full['actions'][0]['choice_index'], 1)
        empty = plan_battle_position(context(own_board=6, enemy=False, hand=()), CARDS)
        self.assertEqual(empty['actions'][0]['choice_index'], 3)
        cheap_followups = plan_battle_position(context(enemy=False, hand=(1, 1, 1), next_mana=7), CARDS)
        self.assertEqual(cheap_followups['actions'][0]['choice_index'], 2)

    def test_enemy_deathrattle_summon_changes_favorable_rush(self):
        cards = {**CARDS, 'EGG': {**CARDS['EGG'], 'mechanics': ['DEATHRATTLE'], 'text': '亡语：召唤一个4/4的蛛魔。'}}
        position = context()
        plan = plan_battle_position(position, cards)
        self.assertEqual(plan['actions'][0]['choice_index'], 1)
        self.assertIn('给对手留下 1 个 4/4 随从', plan['choice_rows'][0]['reason'])
        position['opponent_board'][0]['silenced'] = True
        self.assertEqual(plan_battle_position(position, cards)['actions'][0]['choice_index'], 0)

    def test_missing_wording_avoids_invented_comparison(self):
        incomplete = {key: value for key, value in CARDS.items() if key != 'BE_701'}
        plan = plan_battle_position(context(), incomplete)
        self.assertEqual(plan['actions'], [])
        self.assertEqual([row['score'] for row in plan['choice_rows'][2:]], [None, None])


if __name__ == '__main__':
    unittest.main()
