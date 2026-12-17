from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_deck_prediction import DeckPredictionStore, finish_distribution, predict_deck


START = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
DECK = ['PREMIUM'] * 14 + ['MEDIUM'] * 15 + ['UNRATED']
SNAPSHOT = {'metadata': {'patch': '37.2'},
            'cards': [{'id': 'PREMIUM', 'type': 'MINION', 'cost': 3}, {'id': 'MEDIUM', 'type': 'SPELL', 'cost': 6}],
            'stats': [{'id': card, 'mode': 'underground', 'class_name': 'MAGE', 'tier': tier}
                      for card, tier in [('PREMIUM', 80), ('MEDIUM', 50)]]}


def _forecast(deck=DECK, **kwargs):
    return predict_deck(deck, SNAPSHOT, class_name='MAGE', mode='underground', rules=(), **kwargs)


def _archive(mode='underground', outcomes='wwlll', *, run='run-1', initial=DECK, start=START):
    matches = []
    for i, outcome in enumerate(outcomes):
        at = start + timedelta(minutes=i * 8)
        matches.append({'match_id': f'{run}-{i}', 'started_at': at.isoformat(),
                        'ended_at': (at + timedelta(minutes=5)).isoformat(),
                        'outcome': {'w': 'win', 'l': 'loss', 't': 'tie'}[outcome],
                        'deck': list(initial) if i == 0 else ['REDRAFT'] * 30, 'deck_verified': True})
    return {'run_id': run, 'mode': mode, 'class_name': 'MAGE', 'status': 'completed',
            'wins': outcomes.count('w'), 'losses': outcomes.count('l'), 'ties': outcomes.count('t'),
            'ended_at': (start + timedelta(minutes=len(outcomes) * 8)).isoformat(), 'matches': matches}


class DeckPredictionTests(unittest.TestCase):
    def test_distribution_respects_both_modes_and_known_record(self):
        ordinary = finish_distribution(.5, 'arena')
        underground = finish_distribution(.5, 'underground')
        self.assertAlmostEqual(sum(ordinary.values()), 1)
        self.assertAlmostEqual(sum(underground.values()), 1)
        self.assertEqual((max(ordinary), max(underground)), (5, 12))
        self.assertAlmostEqual(ordinary[0], .25)
        self.assertAlmostEqual(underground[0], .125)
        self.assertAlmostEqual(underground[3], .15625)
        self.assertEqual(finish_distribution(.5, 'underground', wins=4, losses=3), {4: 1})
        self.assertEqual(finish_distribution(.5, 'arena', wins=2, losses=1)[2], .5)
        self.assertEqual(finish_distribution(.5, 'arena', wins=5, losses=2), {})

    def test_deck_score_sums_copies_and_neutral_fallback(self):
        report = _forecast()
        self.assertEqual(report['deck_size'], 30)
        self.assertEqual(report['rated_cards'], 29)
        self.assertEqual(report['total_score'], 14 * 80 + 15 * 50 + 55)
        self.assertAlmostEqual(report['coverage'], 29 / 30)
        self.assertIn('中性 55 分', report['details'])
        self.assertLessEqual(report['range_low'], report['likely_wins'])
        self.assertLessEqual(report['likely_wins'], report['range_high'])
        self.assertLess(_forecast(['MEDIUM'] * 30)['expected_wins'], report['expected_wins'])

    def test_partial_roster_and_unfinished_redraft_are_withheld(self):
        for deck in (DECK[:-1], DECK + ['MEDIUM'] * 5):
            report = _forecast(deck)
            self.assertIsNone(report['total_score'])
            self.assertIsNone(report['expected_wins'])
            self.assertEqual(report['model_status'], 'waiting_deck')
        self.assertEqual(_forecast(wins=4, losses=3)['expected_wins'], 4)
        self.assertEqual(_forecast(['UNRATED'] * 30)['model_status'], 'partial_evidence')

    def test_prediction_uses_matching_mode_and_snapshot_patch_for_calibration(self):
        baseline = _forecast()
        valid = {**baseline, 'run_id': '1', 'wins': 12, 'losses': 0}
        wrong_mode = {**valid, 'run_id': '2', 'mode': 'arena', 'wins': 5}
        wrong_patch = {**valid, 'run_id': '3', 'patch': '37.0'}
        result = _forecast(calibration=[valid, valid, wrong_mode, wrong_patch])
        self.assertEqual(result['calibration_runs'], 1)
        self.assertEqual(result['calibration_games'], 12)
        self.assertGreater(result['expected_wins'], baseline['expected_wins'])
        self.assertLess(result['match_win_rate'] - baseline['match_win_rate'], .12)
        self.assertEqual(_forecast(run_id='1', calibration=[valid])['calibration_runs'], 0)

    def test_store_freezes_starting_deck_and_reuses_verified_outcome(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'prediction.sqlite3'
            store = DeckPredictionStore(path)
            first = _forecast(run_id='run-1')
            self.assertTrue(store.record_baseline('run-1', first, recorded_at=START - timedelta(minutes=2)))
            self.assertFalse(store.record_baseline('run-1', _forecast(['PREMIUM'] * 30),
                                                  recorded_at=START - timedelta(minutes=1)))
            archived = _archive(initial=list(reversed(DECK)))
            self.assertEqual(store.update_outcomes([archived, archived]), 1)
            verified = DeckPredictionStore(path).calibration('underground')
            self.assertEqual(len(verified), 1)
            saved = verified[0]
            self.assertEqual((saved['wins'], saved['losses']), (2, 3))
            self.assertEqual(saved['total_score'], first['total_score'])
            self.assertEqual(saved['deck_ids'], first['deck_ids'])
            self.assertEqual(store.calibration('arena'), [])

    def test_store_excludes_missing_or_post_game_forecasts_and_invalid_results(self):
        with TemporaryDirectory() as directory:
            store = DeckPredictionStore(Path(directory) / 'prediction.sqlite3')
            late = _forecast(run_id='late')
            store.record_baseline('late', late, recorded_at=START + timedelta(seconds=1))
            forecast = _forecast(run_id='run-1')
            store.record_baseline('run-1', forecast, recorded_at=START - timedelta(seconds=2))
            records = [_archive(run='unrecorded'), _archive(run='late'), _archive(outcomes='wll'),
                       _archive(initial=['REDRAFT'] * 30), {**_archive(), 'status': 'ended'},
                       _archive(outcomes='lllww')]
            altered = _archive()
            altered['matches'][0]['deck_verified'] = False
            records.append(altered)
            self.assertEqual(store.update_outcomes(records), 0)
            self.assertEqual(store.calibration('underground'), [])


if __name__ == '__main__':
    unittest.main()
