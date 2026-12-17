from types import SimpleNamespace
import unittest

from arena_battle_threat import threat_profile


def card(card_id, text='', **fields):
    return {'id': card_id, 'type': 'MINION', 'text': text, **fields}


class BattleThreatTests(unittest.TestCase):
    def test_buccaneer_denies_later_deathrattle_reborn(self):
        buccaneer = card('VAC_436', '每当你使用一张亡语随从牌时，使其获得复生。')
        engine = {'card_id': 'VAC_436', 'entity_id': 3, 'attack': 1, 'health': 4}
        full = threat_profile(buccaneer, minion=engine, hand_count=4, mana=5)
        self.assertGreater(full.value, 5)
        self.assertEqual(full.future_value, full.value)
        self.assertEqual(full.kind, 'reborn')
        self.assertIn('后续打出的亡语随从', full.reason)
        empty = threat_profile(buccaneer, minion=engine, hand_count=0, mana=5)
        self.assertGreater(empty.value, 0)
        self.assertLess(empty.value, full.value)
        self.assertEqual(threat_profile(buccaneer, minion={**engine, 'silenced': True}).value, 0)
        self.assertEqual(threat_profile(buccaneer, minion={**engine, 'dormant': True}).value, 0)
        self.assertEqual(threat_profile(buccaneer, minion={**engine, 'health': 0}).value, 0)
        self.assertEqual(threat_profile(buccaneer, minion={**engine, 'frozen': True}, hand_count=4, mana=5), full)

    def test_localized_recurring_effects_and_timing(self):
        draw = threat_profile(card('EX1_095', '每当你施放一个法术，抽一张牌。'))
        self.assertEqual((draw.kind, draw.timing), ('draw', 'cast'))
        self.assertGreater(draw.value, 3)
        start = threat_profile(card('sample_start', '在你的回合开始时，召唤一个1/1的随从。'))
        self.assertEqual((start.kind, start.timing), ('summon', 'turn_start'))
        end = threat_profile(card('sample_end', '在你的回合结束时，使你的其他随从获得+1/+1。'))
        self.assertEqual((end.kind, end.timing), ('buff', 'turn_end'))
        spell_power = threat_profile(card('sample_power', '法术伤害 +3。亡语：抽一张牌。'))
        self.assertEqual((spell_power.kind, spell_power.timing), ('spell_power', 'cast'))
        self.assertGreater(spell_power.value, 3)

    def test_one_shot_effects_and_harmful_triggers_do_not_make_engines(self):
        for rules in ('战吼：在本局对战的剩余时间内，在你使用一张亡语随从牌后，召唤一个它的复制。',
                      '嘲讽。亡语：抽两张牌。',
                      '每当你抽一张牌，消灭本随从。',
                      '每当你召唤一个随从，对本随从造成2点伤害。',
                      '在你的回合结束时，你的对手抽一张牌。'):
            with self.subTest(rules=rules):
                self.assertEqual(threat_profile(card('one_shot', rules)).value, 0)

    def test_attack_aura_does_not_count_live_attack_twice_for_win_model(self):
        aura = card('EX1_507', '你的其他鱼人拥有+2攻击力。')
        engine = SimpleNamespace(entity=1, health=2, tags=frozenset())
        fish = SimpleNamespace(entity=2, card_id='fish', health=1, tags=frozenset({'silenced'}))
        pirate = SimpleNamespace(entity=3, card_id='pirate', health=2, tags=frozenset())
        dormant = SimpleNamespace(entity=4, card_id='fish', health=2, tags=frozenset({'dormant'}))
        catalog = {'fish': card('fish', races=['MURLOC']), 'pirate': card('pirate', races=['PIRATE'])}
        profile = threat_profile(aura, minion=engine, board=(engine, fish, pirate, dormant), catalog=catalog)
        self.assertAlmostEqual(profile.value - profile.future_value, 2)
        self.assertEqual(profile.timing, 'aura')

    def test_adjacent_aura_requires_known_board_positions(self):
        aura = card('EX1_565', '相邻的随从拥有+2攻击力。')
        unit = {'entity_id': 10, 'health': 3}
        left = {'entity_id': 11, 'health': 1, 'zone_position': 2}
        right = {'entity_id': 12, 'health': 1, 'zone_position': 4}
        unknown = threat_profile(aura, minion=unit, board=(left, unit, right))
        self.assertEqual(unknown.value, unknown.future_value)
        positioned = {**unit, 'zone_position': 3}
        definite = threat_profile(aura, minion=positioned, board=(left, right, positioned))
        self.assertAlmostEqual(definite.value - definite.future_value, 4)
