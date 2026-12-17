import unittest
from types import SimpleNamespace
from unittest.mock import patch

from arena_battle_win import estimate_win


def position(**changes):
    baseline = {'own_hero': {'health': 20, 'armor': 0}, 'opponent_hero': {'health': 20, 'armor': 0},
                'own_board': (), 'opponent_board': (), 'own_hand_count': 3, 'opponent_hand_count': 3,
                'own_turn': True, 'active_mana': 0, 'max_mana': 5, 'opponent_max_mana': 5}
    return {**baseline, **changes}


def probability(**changes):
    return estimate_win(position(**changes), {})['probability']


class BattleWinTests(unittest.TestCase):
    def test_equal_position_and_mirrored_initiative(self):
        self.assertEqual(probability(own_turn=None), .5)
        first = probability(own_hero={'health': 25}, opponent_hero={'health': 18, 'armor': 3},
                            own_board=[{'attack': 3, 'health': 6}], own_hand_count=4, active_mana=4,
                            max_mana=6, opponent_max_mana=4)
        second = probability(own_hero={'health': 18, 'armor': 3}, opponent_hero={'health': 25},
                             opponent_board=[{'attack': 3, 'health': 6}], opponent_hand_count=4,
                             own_turn=False, active_mana=4, max_mana=4, opponent_max_mana=6)
        self.assertAlmostEqual(first + second, 1.0)

    def test_health_armor_board_cards_and_remaining_mana(self):
        baseline = probability()
        for changes in ({'own_hero': {'health': 20, 'armor': 7}}, {'own_hero': {'health': 26}},
                        {'own_board': [{'attack': 4, 'health': 4}]}, {'own_hand_count': 5},
                        {'active_mana': 4}):
            self.assertGreater(probability(**changes), baseline, changes)
        self.assertLess(probability(opponent_board=[{'attack': 3, 'health': 2, 'divine_shield': True}]), baseline)
        self.assertLess(probability(own_turn=False, active_mana=4), probability(own_turn=False, active_mana=0))

    def test_ongoing_engines_strengthen_their_owner(self):
        board = [{'attack': 2, 'health': 4, 'card_id': 'engine'}]
        card = {'id': 'engine', 'text': '在你的回合结束时，抽一张牌。'}
        with patch('arena_battle_win.threat_profile') as evaluate:
            evaluate.return_value = SimpleNamespace(future_value=5)
            own = estimate_win(position(own_board=board), {'engine': card})['probability']
            opponent = estimate_win(position(opponent_board=board), {'engine': card})['probability']
            self.assertEqual(evaluate.call_args.kwargs['board'], tuple(board))
        self.assertGreater(own, probability(own_board=board))
        self.assertLess(opponent, probability(opponent_board=board))

    def test_reaching_a_low_health_hero_and_visible_taunts(self):
        weak_hero = {'health': 7, 'armor': 0}
        attacker = [{'attack': 7, 'health': 3, 'can_attack': True}]
        ready = probability(own_board=attacker, opponent_hero=weak_hero)
        self.assertGreater(ready, probability(own_board=[{**attacker[0], 'can_attack': False}], opponent_hero=weak_hero))
        self.assertGreater(ready, probability(own_board=attacker, opponent_hero=weak_hero,
                                            opponent_board=[{'attack': 2, 'health': 4, 'taunt': True}]))
        self.assertLess(ready, 1)

    def test_incomplete_values_are_withheld_or_attenuated(self):
        for changes in ({'own_hero': None}, {'opponent_board': None}, {'own_board_attack': None},
                        {'opponent_board': [{'attack': None, 'health': 4}]}):
            result = estimate_win(position(**changes), {})
            self.assertIsNone(result['probability'], changes)
            self.assertEqual(result['coverage'], 'insufficient')
        army = [{'attack': 6, 'health': 5}]
        complete = estimate_win(position(own_board=army), {})
        partial = estimate_win(position(own_board=army, own_hand_count=None), {})
        self.assertEqual(complete['coverage'], 'full')
        self.assertEqual(partial['coverage'], 'partial')
        self.assertGreater(complete['probability'], partial['probability'])
        self.assertGreater(partial['probability'], .5)

    def test_favorable_or_unfavorable_extremes_stay_conservative(self):
        army = [{'attack': 10000, 'health': 10000}] * 7
        self.assertEqual(probability(own_board=army), .98)
        self.assertEqual(probability(opponent_board=army), .02)
        self.assertEqual(probability(own_board=[{'dormant': True}]), probability())

    def test_hand_identities_and_recorded_outcomes_are_not_looked_up(self):
        self.assertEqual(probability(own_hand=[{'card_id': 'some-secret-card'}], outcome='win'),
                         probability(opponent_hand=[{'card_id': 'private'}], outcome='loss'))
