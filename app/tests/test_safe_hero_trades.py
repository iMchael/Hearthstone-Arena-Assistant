"""Regressions for the turn-13 Primus staff trade and useful exceptions."""
import unittest

from test_arena_battle_strategy import hand, minion, strategy


def plan(*, attack=1, hp=20, armor=0, enemy_hp=25, wall=(6, 7), own=(), immune=False, **changes):
    state = dict(
        mana=0, max_mana=7, next_mana=8,
        own_hero=dict(entity_id=1, attack=attack, health=hp, armor=armor, immune=immune,
                      can_attack=True, legal_targets=[10]),
        own_weapon=dict(entity_id=64, card_id='TTN_736', name='兵主之杖', attack=attack, durability=2),
        opponent_hero=dict(entity_id=2, health=enemy_hp, armor=0),
        opponent_board=[minion(10, *wall, 'BE_204', taunt=True)],
        own_board=[minion(7, *own, 'body', can_attack=True, legal_targets=[10])] if own else [],
    )
    return strategy(**{**state, **changes})


def targets(result):
    return [(a.get('source_entity_id'), a.get('target_id')) for a in result['actions']]


class SafeHeroTrades(unittest.TestCase):
    def test_turn_13_primus_staff_does_not_damage_hero_against_unfinishable_wall(self):
        result = plan(own_board=[minion(3, 1, 2, 'UNG_809t1', can_attack=False),
                                 minion(4, 4, 6, 'body', taunt=True, can_attack=False)],
                      opponent_board=[minion(10, 6, 7, 'BE_204', taunt=True),
                                      minion(11, 4, 4, 'body'), minion(12, 4, 3, 'small')])
        self.assertEqual(result['actions'], [])
        self.assertEqual(result['strategy_cue'], '保留武器，结束回合')
        for text in ('损失 6 点生命', '20 → 14', '滑行者巨怪仍有 6 点生命', '本回合无法补刀'):
            self.assertIn(text, result['summary'])
        self.assertEqual(result['benefits']['weapon_damage_now'], 0)
        self.assertEqual(result['benefits']['weapon_damage_next'], 1)
        self.assertEqual(result['benefits']['enemy_attack_reduced'], 0)
        self.assertFalse(result['lethal'])

    def test_surviving_minion_kills_instead_of_paying_life(self):
        result = plan(attack=2, wall=(1, 2), own=(6, 5))
        self.assertEqual(targets(result), [(7, 10), (1, 2)])
        self.assertIn('剩余 4 点生命', result['actions'][0]['reason'])

    def test_visible_lethal_preserves_larger_attack_for_face(self):
        result = plan(attack=2, wall=(1, 2), own=(6, 5), enemy_hp=6)
        self.assertTrue(result['lethal'])
        self.assertEqual(targets(result), [(1, 10), (7, 2)])
        self.assertIn('剩余 19 点生命', result['actions'][0]['reason'])

    def test_ready_attacker_and_hero_can_finish_together(self):
        result = plan(attack=2, wall=(2, 6), own=(4, 5))
        self.assertEqual(targets(result), [(7, 10), (1, 10)])
        self.assertIn('剩余 18 点生命', result['actions'][1]['reason'])
        self.assertEqual(result['benefits']['enemy_attack_reduced'], 2)

    def test_spell_completion_must_be_available(self):
        result = plan(mana=2, wall=(3, 4), own_hand=hand('removal'))
        self.assertEqual(targets(result), [(1, 10), (20, 10)])
        self.assertIn('剩余 17 点生命', result['actions'][0]['reason'])
        self.assertEqual(plan(mana=1, wall=(3, 4), own_hand=hand('removal'))['actions'], [])

    def test_ineligible_followups_do_not_license_a_chip_attack(self):
        for restriction in (dict(can_attack=False), dict(can_attack=True, frozen=True),
                            dict(can_attack=True, legal_targets=[11])):
            with self.subTest(restriction=restriction):
                result = plan(own_board=[minion(7, 6, 8, 'large', **restriction)])
                self.assertEqual(targets(result), [])

    def test_shield_absorbs_a_hit_even_if_raw_attack_totals_match(self):
        wall = minion(10, 3, 4, 'BE_204', taunt=True, divine_shield=True)
        result = plan(own=(3, 4), opponent_board=[wall])
        self.assertNotIn((1, 10), targets(result))

    def test_fatal_counterattack_is_never_a_finisher(self):
        result = plan(hp=6, wall=(6, 1))
        self.assertEqual(result['actions'], [])
        self.assertIn('英雄生命降至 0', result['summary'])

    def test_armor_is_a_resource_but_immunity_prevents_loss(self):
        result = plan(armor=8)
        self.assertEqual(targets(result), [])
        self.assertIn('28 → 22', result['summary'])
        self.assertEqual(targets(plan(immune=True)), [(1, 10)])

    def test_unknown_retaliation_is_not_free_damage(self):
        self.assertEqual(targets(plan(wall=(None, 1))), [])
