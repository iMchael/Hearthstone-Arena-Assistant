"""Exercise opening cache recovery without accessing user files or external services."""
import json
import tempfile
import unittest
from datetime import timedelta
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

import arena_opening_source as source
from arena_live import opening_badges
from arena_opening import hero_recommendations, legendary_recommendations


def hero_row(code):
    return dict(deck_class=code, num_drafts=100 + code, win_rate=50 if code == 1 else 46,
                pick_rate=31.5, pct_7_plus=11.5)


def payload(field):
    if field == 'hero_stats':
        rows = [hero_row(code) for code in source.DECK_CLASS]
        metadata = dict(is_dual_class=False)
    else:
        rows = {'MAGE': [dict(package_key_card_id='A', package_card_ids=['B', 'C', 'D'], win_rate=52)]}
        metadata = dict(meta_period_id=source.HSREPLAY_META_PERIOD)
    return dict(data=rows, metadata=metadata, selected_params=['BGT_UNDERGROUND_ARENA', 'LAST_1_DAY'])


class OpeningCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / 'user'
        self.stamp = source.GLOBAL_PATCH_CUTOFF + timedelta(days=42)
        self.day = self.stamp.date()
        clock = patch.object(source, '_today', return_value=self.day)
        clock.start()
        self.addCleanup(clock.stop)

    def response(self, url, limit):
        field = next(name for name, (endpoint, _) in source.FILES.items() if endpoint == url)
        return json.dumps(payload(field)), {'Last-Modified': format_datetime(self.stamp)}

    def refresh(self):
        with patch.object(source, '_get', side_effect=self.response):
            self.assertEqual(source.refresh_opening(self.cache), [])

    def heroes(self, day, **metadata):
        opening = source.load_opening(self.root, self.cache, day)
        return hero_recommendations(['DEATHKNIGHT', 'MAGE'], {'metadata': metadata}, today=day,
                                    opening_stats=opening)

    def test_network_failure_preserves_ratings_with_an_on_screen_date(self):
        self.refresh()
        initial = self.heroes(self.day)
        with patch.object(source, '_get', side_effect=TimeoutError('offline')):
            self.assertEqual(len(source.refresh_opening(self.cache)), 2)
        failed = self.heroes(self.day, stats_refresh_failed=['hsreplay_hero'])
        self.assertEqual(initial[0]['rating'], failed[0]['rating'])
        self.assertEqual(failed[0]['reference'], '缓存')
        later = self.heroes(self.day + timedelta(days=45))
        self.assertEqual(later[0]['quality'], 'historical')
        self.assertEqual(later[0]['rating'], 'S')
        self.assertEqual(later[0]['observed_date'], self.day.isoformat())
        badge = opening_badges({'stage': 'hero'}, later, True)[0]
        self.assertIn('过期', badge['badge_text'])
        self.assertIn(self.day.strftime('%m/%d'), badge['badge_text'])
        self.assertIn(self.day.isoformat(), badge['metric'])
        self.assertIn('地下竞技场', badge['summary'])
        self.assertIn('估算', badge['stats_band'][3][0])

    def test_unverified_pool_or_older_patch_never_labeled_current(self):
        self.refresh()
        self.assertEqual(self.heroes(self.day, pool_review_due=True)[0]['reference'], '卡池待核')
        self.assertEqual(self.heroes(self.day, patch='next')[0]['reference'], '旧版')
        opening = source.load_opening(self.root, self.cache, self.day)
        one, full = legendary_recommendations(['A', ['A','B','C','D']], {'metadata': {'patch':'next'}},
                                             class_name='MAGE', opening_stats=opening, today=self.day)
        self.assertIsNone(one['win_rate'])
        self.assertEqual(full['reference'], '旧版')
        self.assertEqual(full['win_rate'], .52)

    def test_invalid_or_future_cache_never_shadows_bundled_heroes(self):
        self.refresh()
        cache = self.cache / 'hsreplay_hero-cache.json'
        original = cache.read_bytes()
        (self.root / 'data').mkdir()
        (self.root / 'data/opening-stats.json').write_bytes(original)
        for invalid in (b'null', b'{}', b'not-json'):
            cache.write_bytes(invalid)
            self.assertEqual(self.heroes(self.day)[0]['rating'], 'S')
        cache.write_bytes(original)
        self.assertIsNone(self.heroes(self.day - timedelta(days=1))[0]['rating'])

    def test_new_season_does_not_replace_verified_class_data(self):
        self.refresh()
        good = {p: p.read_bytes() for p in self.cache.iterdir()}
        groups = payload('legendary_group_stats')
        groups['metadata']['meta_period_id'] += 1
        with patch.object(source, '_get', return_value=(json.dumps(groups), {'Last-Modified': format_datetime(self.stamp)})):
            errors = source.refresh_opening(self.cache)
        self.assertTrue(any('hsreplay_hero' in message for message in errors))
        self.assertEqual(good, {p: p.read_bytes() for p in self.cache.iterdir()})

    def test_new_period_requires_package_confirmation_before_untagged_class_data_can_migrate(self):
        self.refresh()
        new = source.HSREPLAY_META_PERIOD + 1
        previous = self.cache / 'hsreplay_hero-cache.json'
        original = json.loads(previous.read_bytes())
        original['metadata']['sources']['hsreplay_hero'].pop('meta_period_id')
        previous.write_text(json.dumps(original), encoding='utf-8')

        def request(url, limit):
            if url == source.FILES['legendary_group_stats'][0]:
                if offline:
                    raise TimeoutError('offline')
                groups = payload('legendary_group_stats')
                groups['metadata']['meta_period_id'] = new
                return json.dumps(groups), {'Last-Modified': format_datetime(self.stamp)}
            return self.response(url, limit)

        for offline in (True, False):
            with self.subTest(offline=offline), patch.object(source, '_get', side_effect=request):
                errors = source.refresh_opening(self.cache, expected_period=new)
                opened = source.load_opening(self.root, self.cache, self.day, expected_period=new)
                self.assertEqual(opened['hero_stats'][0]['previous_season'], offline)
                choices = hero_recommendations(['MAGE'], {}, opening_stats=opened, today=self.day)
                if offline:
                    self.assertEqual(len(errors), 2)
                    self.assertEqual(json.loads(previous.read_bytes()), original)
                    self.assertEqual(choices[0]['reference'], '旧版')
                else:
                    self.assertEqual(errors, [])
                    self.assertFalse(choices[0]['reference'])
                    for info in opened['metadata']['sources'].values():
                        self.assertEqual(info['meta_period_id'], new)

    def test_incomplete_or_invalid_class_snapshots_rejected(self):
        for alternate in ('partial', 'dual', 'future', 'wrong-season', 'invalid'):
            with self.subTest(alternate=alternate):
                p = payload('hero_stats')
                if alternate == 'partial':
                    p['data'].pop()
                elif alternate == 'dual':
                    p['metadata']['is_dual_class'] = True
                elif alternate == 'wrong-season':
                    p['metadata']['meta_period_id'] = source.HSREPLAY_META_PERIOD + 1
                elif alternate == 'invalid':
                    p['data'][0]['win_rate'] = True
                when = self.stamp + timedelta(days=int(alternate == 'future'))
                with self.assertRaises(ValueError):
                    source.normalize(json.dumps(p), format_datetime(when), 'hero_stats')

    def test_estimate_for_fair_games_uses_capped_wins_not_seven_plus_rate(self):
        self.refresh()
        row = self.heroes(self.day)[0]
        # Equally likely sequences of 14 results, at least twelve victories.
        self.assertAlmostEqual(row['twelve_win_rate'], (91 + 14 + 1) / 2**14)
        self.assertAlmostEqual(row['average_wins'], 2.9915771484375)
        self.assertTrue(row['average_wins_estimated'] and row['twelve_win_rate_estimated'])
        row['personal_stats'] = dict(runs=12, average_wins=5, twelve_win_rate=1/12)
        badge = opening_badges({'stage': 'hero'}, [row], False)[0]
        self.assertIn('本机近90天 · 12轮 · 均胜5.00 · 12胜率8.33%', badge['details'])
        self.assertIn('估算', badge['stats_band'][2][0])
        self.assertIn('估算', badge['stats_band'][3][0])
        self.assertIn('12 胜或 3 负', badge['summary'])

    def test_individual_real_outcomes_override_only_matching_estimate(self):
        p = payload('hero_stats')
        p['data'][0].update(twelve_win_rate=2.5, average_wins=3.92)
        p['data'][1].update(twelve_win_rate=0)
        heroes, _ = source.normalize(json.dumps(p), format_datetime(self.stamp), 'hero_stats')
        real, partial = hero_recommendations(['DEATHKNIGHT', 'DRUID'], {'hero_stats':heroes}, today=self.day)
        self.assertEqual((real['average_wins'], real['twelve_win_rate']), (3.92, .025))
        self.assertEqual(partial['twelve_win_rate'], 0)
        self.assertFalse(partial['twelve_win_rate_estimated'])
        badges = opening_badges({'stage': 'hero'}, [real, partial], False)
        self.assertEqual(badges[0]['stats_band'][2:], (('均胜场', '3.92'), ('12胜率', '2.50%')))
        self.assertIn('估算', badges[1]['stats_band'][2][0])

    def test_normal_arena_shows_no_twelve_win_rate(self):
        p = payload('hero_stats')
        p['selected_params'][0] = 'BGT_ARENA'
        p['data'][0].update(win_rate=100)
        p['data'][1].update(win_rate=0)
        heroes, _ = source.normalize(json.dumps(p), format_datetime(self.stamp), 'hero_stats')
        rows = hero_recommendations(['DEATHKNIGHT', 'DRUID'], {'hero_stats':heroes}, today=self.day, mode='arena')
        self.assertEqual([r['average_wins'] for r in rows], [5, 0])
        self.assertTrue(all(r['twelve_win_rate'] is None for r in rows))
        self.assertEqual(opening_badges({'stage': 'hero'}, rows, False)[0]['stats_band'][3][1], '不适用')
