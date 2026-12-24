"""Exercise the shipped opening, offline refresh and the real timer without a wall-clock delay."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import arena_data as data
from arena_live import opening_badges, opening_rows
from arena_stats_refresh import RefreshTimer, personal_totals


class StatisticsScheduleTests(unittest.TestCase):
    def test_boot_then_six_hour_interval_without_overlap(self):
        clock, requests, deliveries = [100], [], []
        def fetch():
            requests.append(clock[0])
            return {'n': len(requests)}

        timer = RefreshTimer(fetch, deliveries.append, clock=lambda: clock[0])
        def finish():
            for _ in range(100):
                timer.tick()
                if not timer.running:
                    break
                time.sleep(.01)
            self.assertFalse(timer.running)

        timer.tick()
        finish()
        self.assertEqual(deliveries, [{'n': 1}])
        clock[0] += 21599
        timer.tick()
        self.assertEqual(requests, [100])
        clock[0] += 1
        timer.busy = lambda: True
        timer.tick()
        self.assertFalse(timer.running)
        timer.busy = lambda: False
        timer.tick()
        finish()
        self.assertEqual(requests, [100, 21700])
        self.assertEqual(deliveries[-1], {'n': 2})

    def test_real_offline_pool_and_rating_survive_prior_expiry_dates(self):
        with TemporaryDirectory() as tmp, patch.object(data, '_today', return_value=date(2027, 1, 18)), patch(
                'arena_pool_update.client_version', return_value=('37.2.2', '260747')), patch(
                'arena_data._request_body', side_effect=TimeoutError):
            before = data.load_data(cache_dir=tmp)
            after = data.refresh_data(cache_dir=tmp)
            self.assertEqual(after['metadata']['pool']['build'], '260747')
            self.assertIn('hsreplay_hero', after['metadata']['stats_refresh_failed'])
            self.assertEqual(before['stats'], after['stats'])
            self.assertEqual(len(after['opening']['hero_stats']), 11)
            self.assertEqual(before['opening']['hero_stats'], after['opening']['hero_stats'])
            self.assertFalse(list(Path(tmp).glob('*-cache.json')))
            detection = {'stage': 'hero', 'ids': ['PALADIN', 'DEATHKNIGHT', 'MAGE']}
            with patch('arena_opening.datetime') as current:
                current.now.return_value.date.return_value = date(2027, 1, 18)
                rows, comparison = opening_rows(detection, after, (), 'arena')
            self.assertTrue(comparison)
            badges = opening_badges(detection, rows, comparison)
            for badge in badges:
                self.assertIn(badge['rating'], {'S','A','B','C'})
                self.assertIn('12/24', badge['badge_text'])
                self.assertIn('2026-12-24', badge['metric'])
                self.assertTrue(all(value != '—' for _, value in badge['stats_band']))

    def test_personal_statistics_only_count_confirmed_finished_runs(self):
        first = dict(class_name='MAGE', mode='underground', wins=12, losses=2, match_count=14, status='completed')
        second = dict(first, wins=4, losses=3, match_count=7)
        ignored = [dict(first, mode='arena'), dict(first, status='active'), dict(first, unknown_results=1),
                   dict(first, wins=5, match_count=7), dict(first, run_id='unlinked:one'), dict(second, match_count=6)]
        stats = personal_totals([first, second, *ignored])
        self.assertEqual(stats, {'MAGE': {'runs': 2, 'average_wins': 8.0, 'twelve_win_rate': .5}})
        choice = {'stage': 'hero', 'ids': ['MAGE']}
        rows, comparison = opening_rows(choice, {'personal_stats': stats}, (), 'underground')
        self.assertIn('本机近90天', opening_badges(choice, rows, comparison)[0]['details'][0])
        self.assertIsNone(rows[0]['win_rate'])
