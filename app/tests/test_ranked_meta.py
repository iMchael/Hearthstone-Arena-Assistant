from base64 import b64encode
from collections import Counter
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from arena_battle import BattleCard
from arena_ranked_meta import CACHE_NAME, PACKAGED, RankedMeta, hero_class_for_ranked
from arena_ranked_meta_source import parse_ranked_page


TODAY = date(2026, 12, 11)


def card(card_id, **properties):
    return {'id': card_id, 'name': card_id, 'type': 'MINION', 'cost': 2, **properties}


def deck(name, ids, slug):
    return {'name': name, 'class_name': 'MAGE', 'archetype': slug,
            'url': f'https://hsmonk.com/decks/{slug}', 'cards': [*ids, *(f'{slug}{i}' for i in range(30 - len(ids)))]}


def reference(mode, variants):
    path = 'decks/wild' if mode == 'wild' else 'decks'
    return {'source_url': f'https://hsmonk.com/{path}', 'observed_date': TODAY.isoformat(), 'decks': variants}


def state(*plays, reveals=(), mode='ranked', format='standard', hero='HERO_08b', local=1):
    return SimpleNamespace(mode=mode, format=format, opponent_hero=hero, local_player=local, plays=plays, reveals=reveals)


def observed(card_id, entity, origin='deck', player=2, original=None):
    return BattleCard(card_id, entity, player, 3, origin, original)


class RankedMetaTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.file = Path(work.name) / 'test.json'
        formats = {'standard': reference('standard', [deck('甲体系', ('A','B','C'), 'first'),
                                                      deck('乙体系', ('A','B','D'), 'second')]),
                   'wild': reference('wild', [deck('狂野甲', ('A','B','D'), 'wild-first'),
                                              deck('狂野乙', ('A','D','C'), 'wild-second')])}
        self.file.write_text(json.dumps({'schema': 1, 'formats': formats}), encoding='utf-8')
        self.reader = RankedMeta([card('A'), card('B'), card('C', name='标志随从'), card('D'),
                                  card('CORE_C', name='标志随从'), card('CORE_B', cost=3)], path=self.file)

    def infer(self, position, **kwargs):
        return self.reader.infer(position, today=kwargs.pop('today', TODAY), **kwargs)

    def test_ranked_format_and_three_native_cards_identify_a_likely_match(self):
        first = self.infer(state(observed('A', 1), observed('B', 2), observed('CORE_C', 3)))
        self.assertEqual(first['status'], 'likely')
        self.assertEqual(first['best']['name'], '甲体系')
        self.assertEqual(first['best']['matched_ids'], ['A', 'B', 'C'])
        self.assertEqual(first['best']['matched_names'][-1], '标志随从')
        wild = self.infer(state(observed('A', 1), observed('D', 2), observed('C', 3), format='wild'))
        self.assertEqual((wild['status'], wild['best']['name']), ('likely', '狂野乙'))

    def test_generated_coin_unknown_other_player_and_replay_do_not_add_evidence(self):
        a = observed('A', 2)
        report = self.infer(state(a, observed('B', 4), observed('C', 6, 'generated'),
                                  observed('C', 7, 'unknown'), observed('C', 8, 'coin'), observed('C', 9, player=1),
                                  observed('C', 10, original='D'), reveals=(a,)))
        self.assertEqual((report['status'], report['observed_count'], report['distinct_count']), ('ambiguous', 2, 2))
        self.assertIsNone(report['best'])
        self.assertEqual([row['name'] for row in report['candidates']], ['甲体系', '乙体系'])

    def test_reprint_requires_same_mechanics_and_conflicting_entity_is_dropped(self):
        report = self.infer(state(observed('A', 2), observed('B', 3), observed('C', 3), observed('CORE_B', 5),
                                  observed('D', 7, 'generated'), observed('C', 6)))
        self.assertEqual(report['observed_count'], 3)
        self.assertIsNone(report['best'])
        self.assertEqual(report['candidates'][0]['matched_ids'], ['A', 'C'])

    def test_unknown_class_stale_and_arena_never_guess(self):
        cards = (observed('A', 1), observed('B', 2), observed('C', 3))
        self.assertEqual(self.infer(state(*cards, hero=None))['status'], 'waiting')
        self.assertEqual(self.infer(state(*cards, mode='underground'))['status'], 'unsupported')
        self.assertEqual(self.infer(state(*cards), today=TODAY + timedelta(days=15))['status'], 'stale')
        self.assertEqual(self.infer(state(*cards, hero='HERO_11bp'))['status'], 'unknown')
        self.assertEqual(hero_class_for_ranked('HERO_08b'), 'MAGE')
        self.assertIsNone(hero_class_for_ranked('HERO_1100'))

    def test_missing_file_and_opponent_gate(self):
        missing = RankedMeta([], path=self.file.with_name('missing.json'))
        self.assertEqual(missing.infer(state(), today=TODAY)['status'], 'unavailable')
        self.assertEqual(self.infer(state(observed('A', 1), observed('B', 2), local=None))['observed_count'], 0)

    def test_newer_source_hour_replaces_only_its_format(self):
        standard = reference('standard', [deck('更新甲', ('A', 'B', 'C'), 'first'), deck('更新乙', ('A', 'B', 'D'), 'second')])
        standard['updated_at'] = '2026-12-11T12:30:00+08:00'
        cached = self.file.parent / CACHE_NAME
        cached.write_text(json.dumps({'schema': 1, 'formats': {'standard': standard}}), encoding='utf-8')
        reader = RankedMeta(self.reader.cards, path=self.file, cache_dir=cached.parent)
        report = reader.infer(state(observed('A', 1), observed('B', 2), observed('C', 3)), today=TODAY)
        self.assertEqual(report['best']['name'], '更新甲')
        self.assertEqual(report['updated_at'], standard['updated_at'])
        self.assertIn('wild', reader.formats)

    def test_current_source_seed_both_modes_with_real_published_templates(self):
        from arena_data import load_data

        reader = RankedMeta(load_data()['cards'])
        self.assertTrue(PACKAGED.is_file())
        for mode, hero, cls, slug in (('standard', 'HERO_06', 'DRUID', 'cthun-druid'),
                                      ('wild', 'HERO_09', 'PRIEST', 'shadow-priest')):
            variants = reader.formats[mode]['samples'][cls]
            known = variants[slug][0]['counts']
            other = set().union(*(candidate['counts'] for name, rows in variants.items() if name != slug
                                  for candidate in rows))
            signature = sorted(known.keys() - other)
            self.assertTrue(signature)
            ids = list(dict.fromkeys([*signature, *known]))[:3]
            report = reader.infer(state(*(observed(key, i + 1) for i, key in enumerate(ids)), format=mode, hero=hero),
                                  today=TODAY)
            self.assertEqual(report['status'], 'likely')
            self.assertEqual(report['best']['archetype'], slug)


class RankedSourceTests(unittest.TestCase):
    def document(self, format_id):
        encoded = b64encode(bytes([0, 1, format_id, 1, 64, 30, *range(1, 31), 0, 0])).decode()
        reference = 'https://hsmonk.com/decks/123456789abc'
        details = ('<details><a href="/decks/123456789abc?rank=all">Deck page</a>'
                   '<a href="/meta/wild/test-mage?rank=all">Archetype guide</a></details>')
        metadata = {'@type': 'ItemList', 'itemListElement': [{'name': 'Test Mage (Mage)', 'url': reference}]}
        copied = f'### Test Mage\n# Class: Mage\n{encoded}\n# Deck from HSMonk: {reference}'
        serialized = json.dumps([1, json.dumps({'code': copied}, separators=(',', ':'))], separators=(',', ':'))
        return (f'<time dateTime="2026-12-10T18:00:00.000Z"></time>{details}'
                f'<script type="application/ld+json">{json.dumps(metadata)}</script>'
                f'<script>self.__next_f.push({serialized})</script>')

    def test_links_copy_and_deck_format_are_verified(self):
        catalog = {i: f'ID_{i}' for i in range(1, 31)}
        stamp, rows = parse_ranked_page(self.document(1), 'wild', catalog)
        self.assertEqual(stamp.date(), TODAY)
        self.assertEqual(rows[0]['archetype'], 'test-mage')
        self.assertEqual(Counter(rows[0]['cards']), Counter(catalog.values()))
        with self.assertRaisesRegex(ValueError, '公开套牌代码'):
            parse_ranked_page(self.document(2), 'wild', catalog)
        with self.assertRaisesRegex(ValueError, '公开套牌代码'):
            parse_ranked_page(self.document(1), 'wild', dict(list(catalog.items())[:-1]))


if __name__ == '__main__':
    unittest.main()
