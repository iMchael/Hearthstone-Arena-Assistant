import unittest

from arena_battle_catalog import complete_battle_catalog
from arena_battle_effects import _HAND_ADDITIONS, effect_choices, effect_for_option, generated_cards, immediate_effect_text
from arena_data import load_data


class BattleEffectCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = {card['id']: card for card in complete_battle_catalog(load_data()['cards'])}

    def test_slitherer_abilities_match_offline_card_texts(self):
        slitherer = self.cards['BE_204']
        self.assertEqual((slitherer['name'], slitherer['cost'], slitherer['attack'], slitherer['health']),
                         ('滑行者巨怪', 6, 6, 7))
        abilities = effect_choices(slitherer['id'])
        self.assertEqual(tuple(effect.card_id for effect in abilities),
                         ('BE_013t1', 'BE_013t2', 'BE_013t3', 'BE_013t4'))
        self.assertTrue(all(effect.cost == 0 and self.cards[effect.card_id]['name'] == effect.name
                            for effect in abilities))
        rage, realm, gaze, servants = abilities
        self.assertEqual((rage.amount, rage.target), (6, 'all_enemies'))
        self.assertEqual((realm.amount, realm.health, realm.count, realm.target), (2, 2, 2, 'other_friendly_minions'))
        self.assertEqual((gaze.amount, gaze.target), (5, 'enemy_minion'))
        self.assertIs(effect_for_option('BE_013t6'), gaze)
        self.assertIn('敌方随从造成5点伤害', self.cards['BE_013t6']['text'])
        token = self.cards[servants.token_id]
        self.assertEqual((servants.count, token['attack'], token['health'], token['text']), (2, 2, 2, '嘲讽'))

    def test_generated_tokens_are_distinct_from_choices_and_draws(self):
        for card_id in ('BE_204', 'BE_013t4', 'DAL_400', 'CS2_023', 'BE_720', 'BE_722', 'BE_726', 'SC_003'):
            with self.subTest(card_id=card_id):
                self.assertEqual(generated_cards(card_id, self.cards), ())
        self.assertEqual(effect_choices('BE_726'), ())
        self.assertIsNone(effect_for_option('BE_013t5'))

    def test_follow_up_templates_include_updated_counts_and_second_stage_cards(self):
        self.assertEqual(generated_cards('CORE_UNG_809', self.cards), ('UNG_809t1',))
        self.assertEqual(generated_cards('BE_802', self.cards), ('BE_802t', 'BE_802t'))
        self.assertEqual(generated_cards('TSC_631', self.cards), ('TSC_638t',) * 3)
        self.assertEqual(generated_cards('AV_282', self.cards), ('AV_282t2',))
        self.assertEqual(generated_cards('AV_282t2', self.cards), ('AV_282t4',))
        self.assertEqual(generated_cards('RLK_222', self.cards), ('RLK_222t1',))
        self.assertEqual(generated_cards('RLK_222t1', self.cards), ('RLK_222t2',))
        self.assertTrue(all(generated_cards(card_id, self.cards) == children
                            for card_id, children in _HAND_ADDITIONS.items()))

    def test_missing_token_details_and_unmatched_reprint_remain_unmodeled(self):
        cards = {key: self.cards[key] for key in ('CORE_UNG_809', 'UNG_809', 'UNG_809t1')}
        cards['CORE_UNG_809'] = {**cards['CORE_UNG_809'], 'text': '随机获取一张元素牌。'}
        self.assertEqual(generated_cards('CORE_UNG_809', cards), ())
        del cards['UNG_809t1']
        self.assertEqual(generated_cards('UNG_809', cards), ())

    def test_primary_damage_is_available_alongside_named_follow_up(self):
        self.assertEqual(immediate_effect_text('CORE_SW_108')[0], '对一个随从造成$2点伤害。')
        self.assertEqual(generated_cards('CORE_SW_108', self.cards), ('SW_108t',))
        self.assertEqual(immediate_effect_text('UNG_018')[0], '造成$2点伤害。')
        self.assertIsNone(immediate_effect_text('BE_802'))
