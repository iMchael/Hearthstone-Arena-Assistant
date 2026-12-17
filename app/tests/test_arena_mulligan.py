import unittest

from arena_mulligan import recommend_mulligan


def card(identifier, name, cost, kind='MINION', attack=None, health=None, text='', tags=()):
    return {'id': identifier, 'name': name, 'cost': cost, 'type': kind, 'attack': attack,
            'health': health, 'text': text, 'tags': tags}


CARDS = {row['id']: row for row in (
    card('CORE_ICC_210', '暗影升腾者', 2, attack=2, health=3,
         text='在你的回合结束时，随机使另一个友方随从获得+1/+1。'),
    card('TIME_431', '琥珀女祭司', 2, attack=1, health=4, tags=('TAUNT',)),
    card('END_028', '力敌万世', 4, 'SPELL', text='消灭所有攻击力小于或等于4的随从。过载：（2）。'),
    card('one', '一费随从', 1, attack=1, health=3),
    card('two', '二费随从', 2, attack=3, health=2),
    card('three', '三费随从', 3, attack=3, health=4),
    card('four', '四费随从', 4, attack=4, health=5),
    card('six', '六费随从', 6, attack=6, health=6),
    card('burn', '纯直伤', 1, 'SPELL', text='对敌方英雄造成$3点伤害。'),
    card('value', '补牌法术', 2, 'SPELL', text='抽两张牌。'),
)}


def prompt(*identifiers, coin=False):
    return {'mulligan': {'kind': 'mulligan', 'coin': coin,
                        'options': [{'card_id': identifier, 'entity_id': index + 10}
                                    for index, identifier in enumerate(identifiers)]}}


class ArenaMulliganTests(unittest.TestCase):
    def test_real_first_player_positions_keep_only_one_two_and_swap_four_cost_clear(self):
        opening = prompt('CORE_ICC_210', 'END_028', 'TIME_431')
        plan = recommend_mulligan(opening, CARDS)
        self.assertEqual(plan['status'], 'mulligan')
        self.assertTrue(plan['going_first'])
        self.assertEqual([row['choice_index'] for row in plan['choice_rows']], [0, 1, 2])
        self.assertEqual([row['recommended'] for row in plan['choice_rows']], [True, False, False])
        self.assertIn('清场', plan['choice_rows'][1]['reason'])
        self.assertIn('已有暗影升腾者', plan['choice_rows'][2]['reason'])
        self.assertEqual([row['turn'] for row in plan['curve']], [1, 2, 3, 4])
        self.assertEqual((plan['curve'][1]['mana_spent'], plan['curve'][1]['mana_available']), (2, 2))
        self.assertNotIn('keep_rate', plan['choice_rows'][0])
        self.assertTrue(all(row['recommended'] == (row['keep_score'] > 50) for row in plan['choice_rows']))

    def test_two_twos_fit_second_seat_if_coin_connects_first_and_second_turns(self):
        opening = prompt('CORE_ICC_210', 'END_028', 'TIME_431', 'four', coin=True)
        plan = recommend_mulligan(opening, CARDS)
        self.assertFalse(plan['going_first'])
        self.assertEqual([row['recommended'] for row in plan['choice_rows']], [True, False, True, True])
        self.assertEqual([row['uses_coin'] for row in plan['curve']], [True, False, False, False])
        self.assertTrue(all(row['mana_spent'] <= row['mana_available'] for row in plan['curve']))
        self.assertEqual([row['mana_spent'] for row in plan['curve'][:2]], [2, 2])
        unknown = recommend_mulligan(prompt('CORE_ICC_210', 'END_028', 'TIME_431', 'four', coin=None), CARDS)
        self.assertIsNone(unknown['going_first'])
        self.assertFalse(any(row['uses_coin'] for row in unknown['curve']))

    def test_curve_is_a_combination_and_burn_is_not_a_filler(self):
        plan = recommend_mulligan(prompt('one', 'two', 'three', 'burn', coin=True), CARDS)
        self.assertEqual([row['recommended'] for row in plan['choice_rows']], [True, True, True, False])
        self.assertEqual([row['mana_spent'] for row in plan['curve']], [1, 2, 3, 0])
        self.assertIn('直伤', plan['choice_rows'][-1]['reason'])
        no_board = recommend_mulligan(prompt('six', 'burn', 'value'), CARDS)
        self.assertFalse(any(row['recommended'] for row in no_board['choice_rows']))

    def test_known_roster_affects_open_slots_without_claiming_actual_draws(self):
        ids = ('CORE_ICC_210', 'END_028', 'TIME_431')
        opening = prompt(*ids)
        low = recommend_mulligan(opening, CARDS, deck=[*ids, *(['one'] * 12), *(['six'] * 15)])
        heavy = recommend_mulligan(opening, CARDS, deck=[*ids, *(['six'] * 27)])
        unverified = recommend_mulligan(opening, CARDS, deck=['one'] * 30)
        self.assertEqual(low['deck_source'], 'verified')
        self.assertEqual(heavy['curve'][0]['draw_match_pct'], 0)
        self.assertGreaterEqual(low['curve'][0]['draw_match_pct'], 70)
        self.assertEqual(unverified['deck_source'], 'opening_only')
        self.assertTrue(all(row['draw_match_pct'] is None for row in unverified['curve']))

    def test_unknown_or_partial_prompt_does_not_recommend_unidentified_cards(self):
        for ids in (('two', 'three'), ('one', 'UNKNOWN_CARD', 'two')):
            with self.subTest(ids=ids):
                plan = recommend_mulligan(prompt(*ids), CARDS)
                self.assertEqual(plan['actions'], [])
                self.assertEqual(plan['curve'], [])
                self.assertIsNone(plan['strategy_cue'])
                self.assertTrue(all(row['recommended'] is None and row['keep_score'] is None for row in plan['choice_rows']))
        discover = {'choice': {'kind': 'discover', 'options': prompt('one', 'two', 'three')['mulligan']['options']}}
        self.assertEqual(recommend_mulligan(discover, CARDS)['choice_rows'], [])

    def test_duplicate_copies_are_distinct_and_one_swap_is_tied_to_its_entity(self):
        plan = recommend_mulligan(prompt('two', 'two', 'three'), CARDS)
        twins = plan['choice_rows'][:2]
        self.assertEqual([row['entity_id'] for row in twins], [10, 11])
        self.assertEqual(sum(row['recommended'] for row in twins), 1)
        self.assertEqual(plan['actions'][0]['choice_index'], next(row['choice_index'] for row in twins if not row['recommended']))


if __name__ == '__main__':
    unittest.main()
