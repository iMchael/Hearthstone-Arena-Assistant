"""End-to-end checks against the shipped, real 37.2 data snapshot."""

from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import arena_data
from arena_ocr import match_columns
from arena_rules import build_rules
from scoring import rank_offers


class PackagedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cache = TemporaryDirectory()
        cls.addClassCleanup(cls.cache.cleanup)
        entry = Path(__file__).resolve().parents[1]
        # Inspect the bundled 37.2 snapshot on its observation date. The runtime
        # expiry policy is tested separately, including the first stale day.
        with patch.object(arena_data, '_today', return_value=date(2026, 12, 7)):
            cls.snapshot = arena_data.load_data(base_dir=entry, cache_dir=Path(cls.cache.name))
        cls.cards = cls.snapshot['cards']
        cls.card_map = {row['id']: row for row in cls.cards}
        cls.stats = cls.snapshot['stats']
        cls.rules = build_rules(cls.cards)

    def test_current_patch_and_known_removal(self):
        self.assertEqual(self.snapshot['metadata']['patch'], '37.2')
        self.assertGreater(len(self.cards), 500)
        self.assertEqual(len(self.cards), len(self.card_map))
        self.assertEqual(self.card_map['BE_090']['pool_status'], 'removed')
        self.assertGreater(len(self.rules), 12)

    def test_packaged_statistics_expire_after_fourteen_days(self):
        entry = Path(__file__).resolve().parents[1]
        for day, expected in ((21, True), (22, False)):
            with self.subTest(day=day), patch.object(arena_data, '_today', return_value=date(2026, 12, day)):
                snapshot = arena_data.load_data(base_dir=entry, cache_dir=Path(self.cache.name))
                self.assertEqual(any(row.get('win_rate') is not None for row in snapshot['stats']), expected)
                if not expected:
                    self.assertEqual(snapshot['metadata']['sources']['hsreplay']['status'], 'stale')

    def test_verified_chinese_names_resolve_in_order(self):
        columns = [['克 苏 恩，帝 国 之 眼'], ['弗蕾亚，翡翠构筑师'], ['时空领主戴欧斯']]
        self.assertEqual(match_columns(columns, self.cards, 'DRUID'), ['BE_013', 'BE_856', 'TIME_064'])

    def test_stats_belong_to_known_cards_and_rates_are_fractions(self):
        sources = Counter(key for row in self.stats for key in ('tier', 'win_rate', 'pick_rate')
                          if row.get(key) is not None)
        self.assertGreater(sources['tier'], 200)
        self.assertGreater(sources['win_rate'], 200)
        for row in self.stats:
            self.assertIn(row['id'], self.card_map)
            for key in ('win_rate', 'pick_rate', 'deck_rate'):
                if row.get(key) is not None:
                    self.assertTrue(0 <= row[key] <= 1)

    def test_actual_source_metrics_do_not_mix_modes(self):
        row = next(stat for stat in self.stats if stat.get('mode') == 'underground' and
                   stat.get('class_name') not in {'ALL', 'NEUTRAL', ''} and stat.get('win_rate') is not None)
        context = {'class_name': row['class_name']}
        args = ([[row['id']]], [], self.cards, self.stats, self.rules)
        underground = rank_offers(*args, mode='underground', **context)[0]['cards'][0]
        ordinary = rank_offers(*args, mode='arena', **context)[0]['cards'][0]
        self.assertIsNotNone(underground['win_rate'])
        self.assertIsNone(ordinary['win_rate'])
        if row.get('pick_rate') is None:
            self.assertIsNone(underground['pick_rate'])

    def test_real_curated_combo_moves_only_when_partners_exist(self):
        draftable = {'tier_listed', 'rotation_candidate', 'observed'}
        targets = [card['id'] for card in self.cards if card['id'] != 'TIME_064'
                   and card.get('type') == 'MINION' and card.get('pool_status') in draftable
                   and {'BATTLECRY', 'DEATHRATTLE'}.intersection(card.get('tags', ()))
                   and {'NEUTRAL', 'DRUID'}.intersection(card.get('classes', ()))]
        self.assertGreaterEqual(len(targets), 10)
        alternatives = [['TIME_064'], ['BE_856'], ['BE_013']]
        empty_choice = rank_offers(alternatives, [], self.cards, self.stats, self.rules,
                                   class_name='DRUID', mode='underground')
        combo_choice = rank_offers(alternatives, targets[:10], self.cards, self.stats, self.rules,
                                   class_name='DRUID', mode='underground')
        empty = next(option for option in empty_choice if option['ids'] == ['TIME_064'])
        combo = next(option for option in combo_choice if option['ids'] == ['TIME_064'])
        self.assertEqual(empty['synergy_index'], 0)
        self.assertGreater(combo['synergy_index'], 8)
        self.assertTrue(any(link['key'] == 'deios' for link in combo['synergies']))
