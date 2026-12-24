"""Deterministic offline tests with disposable catalogues and no player data."""

import copy
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import arena_pool_update as pool
from arena_ocr import match_columns, RecognitionError
from arena_store import read_catalog
from arena_vision import Recognizer


TODAY = date(2026, 12, 24)


class PoolUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = read_catalog(Path(__file__).resolve().parents[1] / 'data' / 'catalog.sqlite3')

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.db = self.cache / '.product.db'
        self.db.write_bytes(b'\x00hs\x0037.2.2.260747\x00')
        self.snapshot = {'metadata': copy.deepcopy(self.source['metadata']),
                         'cards': [dict(card) for card in self.source['cards']],
                         'stats': self.source['stats'][:]}
        self.cards = {c['id']: c for c in self.snapshot['cards']}

    def apply(self, today=TODAY):
        with patch.object(pool, 'client_version', return_value=('37.2.2', pool.PATCH_BUILD)):
            pool.apply_pool(self.snapshot, self.cache, today)

    def test_version_discovery_uses_both_build_sources(self):
        self.assertEqual(pool.client_version(self.cache), ('37.2.2', '260747'))
        self.db.write_bytes(b'junk')
        self.assertEqual(pool.client_version(self.cache), ('', ''))
        index = '<a href="/v1/259999/">A</a><a href="/v1/260747/">B</a><a href="/fake/987654/">X</a>'
        with patch.object(pool, '_fetch', return_value=index):
            self.assertEqual(pool._online_build(), '260747')

    def test_official_exceptions_override_older_tier_entries_and_preserve_history(self):
        self.apply()
        self.assertEqual(self.cards['BE_996']['pool_status'], 'removed')
        self.assertEqual(self.cards['TIME_063']['pool_status'], 'removed')
        self.assertEqual(self.cards['CORE_EX1_162']['pool_status'], 'removed')
        self.assertEqual(self.cards['EX1_162']['pool_status'], 'removed')
        self.assertEqual(self.cards['VAC_514']['pool_frequency'], 'reduced')
        self.assertTrue(pool.offer_allowed(self.cards['CORE_LOE_039'], 'HUNTER'))
        self.assertFalse(pool.offer_allowed(self.cards['CORE_LOE_039'], 'WARRIOR'))
        self.assertTrue(pool.offer_allowed(self.cards['TIME_064'], 'DEATHKNIGHT'))
        self.assertFalse(pool.offer_allowed(self.cards['TIME_064'], 'PALADIN'))
        self.assertTrue(pool.offer_allowed(self.cards['WW_025'], 'MAGE'))
        self.assertFalse(pool.offer_allowed(self.cards['WW_025'], 'PRIEST'))
        self.assertFalse(pool.offer_allowed(self.cards['CORE_GIL_534'], 'MAGE'))
        self.assertEqual(self.cards['WW_025']['classes'], ['NEUTRAL'])
        self.assertEqual(self.snapshot['metadata']['pool']['status'], 'stale')
        self.assertEqual(self.snapshot['metadata']['sources']['blizzard']['url'], pool.PATCH_URL)

    def test_historical_snapshot_precedes_removal(self):
        self.apply(date(2026, 12, 8))
        self.assertTrue(pool.offer_allowed(self.cards['TIME_063'], 'MAGE'))
        self.assertTrue(pool.offer_allowed(self.cards['TIME_064'], 'DRUID'))

    def test_new_offers_use_their_own_class_while_decks_can_keep_old_cards(self):
        self.apply()
        cards = [self.cards['WW_025'], self.cards['BE_996']]
        reader = Recognizer(cards)
        title = [['艾泽里特巨人']]
        self.assertEqual(reader._match(title, 'MAGE')[0], 'WW_025')
        self.assertIsNone(reader._match(title, 'PRIEST')[0])
        self.assertEqual(reader._match(title, 'PRIEST', deck=True)[0], 'WW_025')
        self.assertIsNone(reader._match([['锋线铁裔']], 'MAGE')[0])
        self.assertEqual(reader._match([['锋线铁裔']], 'MAGE', deck=True)[0], 'BE_996')
        self.assertEqual(match_columns(title * 3, cards, 'MAGE'), ['WW_025'] * 3)
        with self.assertRaises(RecognitionError):
            match_columns(title * 3, cards, 'PRIEST')

    def test_atomic_delta_updates_cards_once_and_never_promotes_all_collectibles(self):
        changed = dict(self.cards['BE_009'], cost=10)
        new = dict(changed, id='FUTURE_001', dbf_id=1234567, name='尚未进入竞技场')
        with patch.object(pool, '_catalog_delta', return_value=([changed, new], [])) as download:
            self.assertFalse(pool.refresh_pool(self.cache, self.snapshot, TODAY, game_dir=self.cache, base_dir=self.cache))
            pool.load_catalog(self.snapshot, self.cache, TODAY, base_dir=self.cache)
            self.apply()
            self.assertFalse(pool.refresh_pool(self.cache, self.snapshot, TODAY, game_dir=self.cache, base_dir=self.cache))
            download.assert_called_once()
        cards = {c['id']: c for c in self.snapshot['cards']}
        self.assertEqual(cards['BE_009']['cost'], 10)
        self.assertEqual(cards['FUTURE_001']['pool_status'], 'outside_known_sets')
        self.assertEqual(self.snapshot['metadata']['pool']['status'], 'verified')
        self.snapshot['stats'].append(dict(id='FUTURE_001', source='hsreplay', class_name='MAGE',
                                           sample_size=20, package_only=True))
        self.apply()
        self.assertEqual(cards['FUTURE_001']['pool_status'], 'outside_known_sets')
        self.snapshot['stats'][-1]['package_only'] = False
        self.apply()
        self.assertEqual(cards['FUTURE_001']['pool_status'], 'rotation_candidate')
        self.assertEqual(cards['FUTURE_001']['pool_observed_classes'], ['MAGE'])

    def test_two_locales_must_match_and_partial_payload_preserves_previous_cache(self):
        target = self.cache / pool.CACHE
        prior = {'base': pool.data.BUILD, 'build': '259999', 'date': '2026-12-12', 'changes': [], 'inactive': []}
        target.write_text(json.dumps(prior), encoding='utf-8')
        before = target.read_bytes()
        for response in (['[{"id":"x","dbfId":1}]', '[{"id":"y","dbfId":1}]'], ['[]', '[]'],
                         [TimeoutError()], ['truncated']):
            with self.subTest(response=response), patch.object(pool, '_fetch', side_effect=response):
                self.assertTrue(pool.refresh_pool(self.cache, self.snapshot, TODAY, game_dir=self.cache, base_dir=self.cache))
                self.assertEqual(target.read_bytes(), before)

    def test_invalid_or_future_cache_does_not_replace_the_catalogue(self):
        meta = {'base': pool.data.BUILD, 'build': '260747', 'date': TODAY.isoformat(),
                'changes': [dict(self.cards['BE_009'], dbf_id=9)], 'inactive': []}
        file = self.cache / pool.CACHE
        for bad in (meta, dict(meta, changes=[], date='2033-01-10'), dict(meta, inactive=['unknown'])):
            file.write_text(json.dumps(bad), encoding='utf-8')
            pool.load_catalog(self.snapshot, self.cache, TODAY, base_dir=self.cache)
            self.assertNotIn('build', self.snapshot['metadata']['sources']['cards'])

    def test_offline_bundle_and_future_build_precedence(self):
        pool.load_catalog(self.snapshot, self.cache, date(2026, 12, 7))
        self.assertNotIn('build', self.snapshot['metadata']['sources']['cards'])
        (self.cache / pool.CACHE).write_bytes(b'corrupt')
        pool.load_catalog(self.snapshot, self.cache, TODAY)
        self.assertEqual(self.snapshot['metadata']['sources']['cards']['build'], '260747')
        self.assertEqual(next(c['cost'] for c in self.snapshot['cards'] if c['id'] == 'BE_009'), 10)
        with patch.object(pool, '_fetch') as fetch:
            self.assertFalse(pool.refresh_pool(self.cache, self.snapshot, TODAY, game_dir=self.cache))
            fetch.assert_not_called()
        self.db.write_bytes(b'37.4.0.261111')
        updated = [dict(c, cost=3) if c['id'] == 'BE_996' else c for c in self.snapshot['cards']]
        with patch.object(pool, '_fetch', return_value='[]'), patch.object(pool.data, 'normalize_cards', return_value=updated):
            self.assertFalse(pool.refresh_pool(self.cache, self.snapshot, TODAY, game_dir=self.cache))
        pool.load_catalog(self.snapshot, self.cache, TODAY)
        cards = {c['id']: c for c in self.snapshot['cards']}
        self.assertEqual(self.snapshot['metadata']['sources']['cards']['build'], '261111')
        self.assertEqual(cards['BE_009']['cost'], 10)
        self.assertEqual(cards['BE_996']['cost'], 3)

    def test_rotate_only_when_all_classes_covered_without_old_tier_list_carryover(self):
        self.snapshot['metadata']['sources']['hsreplay']['meta_period_id'] = 20
        self.snapshot['stats'] = [s for s in self.snapshot['stats'] if s['source'] != 'hsreplay']
        self.apply()
        self.assertEqual(self.snapshot['metadata']['pool']['status'], 'stale')
        self.assertEqual(self.cards['BE_996']['pool_status'], 'removed')
        names = ['BE_996'] + [c['id'] for c in self.snapshot['cards'] if c['pool_status'] == 'outside_known_sets'][:450]
        self.snapshot['stats'].extend(dict(id=key, source='hsreplay', sample_size=20,
                                            class_name=pool.data.CLASSES[i % len(pool.data.CLASSES)])
                                      for i, key in enumerate(names))
        self.apply()
        self.assertEqual(self.cards['BE_996']['pool_status'], 'rotation_candidate')
        self.assertEqual(self.cards['TIME_064']['pool_status'], 'outside_known_sets')
        self.assertNotIn('pool_classes', self.cards['TIME_064'])

    def test_new_build_can_restore_earlier_removal_using_post_update_class_samples(self):
        self.snapshot['metadata']['sources']['cards'].update(build='261111', date='2026-12-22')
        row = dict(id='BE_996', source='hsreplay', sample_size=51, class_name='HUNTER')
        self.snapshot['stats'].extend([dict(row, observed_date='2026-12-22'),
                                       dict(row, observed_date='2026-12-23', package_key_card_ids=['BE_009'])])
        with patch.object(pool, 'client_version', return_value=('37.2.3', '261111')):
            pool.apply_pool(self.snapshot, self.cache, TODAY)
            self.assertFalse(pool.offer_allowed(self.cards['BE_996'], 'HUNTER'))
            self.snapshot['stats'].append(dict(row, observed_date='2026-12-24'))
            pool.apply_pool(self.snapshot, self.cache, TODAY)
        self.assertTrue(pool.offer_allowed(self.cards['BE_996'], 'HUNTER'))
        self.assertFalse(pool.offer_allowed(self.cards['BE_996'], 'DRUID'))
        self.assertEqual(self.snapshot['metadata']['pool']['status'], 'inferred')
