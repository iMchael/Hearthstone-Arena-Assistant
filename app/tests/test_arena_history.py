from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_history import ArenaHistory, CHINA
from arena_live import history_offer, history_pick
from arena_log import DraftLog


NOW = datetime(2026, 12, 8, 10, tzinfo=CHINA)
RECENT = (NOW - timedelta(days=1)).isoformat()
OLDER = (NOW - timedelta(days=9)).isoformat()


class ArenaHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.history = ArenaHistory(Path(directory.name) / 'history.sqlite3')

    def test_reopen_history_and_filter_by_activity(self):
        match = {'match_id': 'game', 'started_at': RECENT, 'ended_at': RECENT, 'outcome': 'win',
                 'deck': ['A', 'A', 'B'], 'deck_verified': True,
                 'plays': [{'turn': 2, 'order': 1, 'side': 'own', 'card_id': 'B'}]}
        run = {'run_id': 'round', 'started_at': OLDER, 'status': 'completed', 'matches': [match],
               'deck_snapshots': [{'at': OLDER, 'phase': 'initial', 'ids': ['A', 'A', 'B']},
                                  {'at': RECENT, 'phase': 'redraft', 'ids': ['A', 'B', 'C']}]}
        old = {'run_id': 'older', 'started_at': OLDER, 'status': 'ended'}
        reviewer = lambda record: {'summary': 'Stored recap', 'match_count': len(record['matches'])}
        self.assertEqual(self.history.merge([run, old], reviewer), 2)
        self.assertEqual(self.history.merge([run, old], reviewer), 0)
        reopened = ArenaHistory(self.history.path)
        self.assertEqual([row['run_id'] for row in reopened.list_runs(7, now=NOW)], ['round'])
        self.assertEqual([row['run_id'] for row in reopened.list_runs(14, now=NOW)], ['round', 'older'])
        record = reopened.get_run('round')
        self.assertEqual((record['wins'], record['losses'], record['status']), (1, 0, 'completed'))
        self.assertEqual(record['matches'], [match])
        self.assertEqual(record['deck'], ['A', 'A', 'B'])
        self.assertEqual(record['final_deck'], ['A', 'B', 'C'])
        self.assertEqual(record['review'], {'summary': 'Stored recap', 'match_count': 1})

    def test_attach_orphan_and_preserve_verified_match_on_shorter_refresh(self):
        verified = {'match_id': 'game', 'started_at': RECENT, 'ended_at': RECENT, 'outcome': 'loss',
                    'deck': ['A'], 'deck_verified': True, 'plays': [{'card_id': 'A'}, {'card_id': 'B'}]}
        self.history.merge([{'run_id': 'unlinked:game', 'matches': [verified]}])
        partial = {**verified, 'outcome': None, 'deck': [], 'deck_verified': False, 'plays': []}
        self.history.merge([{'run_id': 'round', 'matches': [partial]}])
        saved = self.history.get_run('round')
        self.assertEqual(saved['matches'], [verified])
        self.assertEqual(saved['losses'], 1)
        self.assertEqual([row['run_id'] for row in self.history.list_runs(now=NOW)], ['round'])

    def test_merge_nearby_log_pick_with_recorded_scores_once(self):
        historical = {'pick_id': 'log:pick', 'at': RECENT, 'stage': 'initial', 'card_id': 'A', 'confirmed': True}
        saved_at = (datetime.fromisoformat(RECENT) + timedelta(seconds=1)).isoformat()
        scored = {'id': 'live:pick', 'at': saved_at, 'stage': 'initial', 'selected': ['A'],
                  'confirmed': True, 'options': [{'ids': ['A'], 'score': 70}, {'ids': ['B'], 'score': 80}]}
        self.history.merge([{'run_id': 'round', 'picks': [historical]}])
        self.history.merge([{'run_id': 'round', 'picks': [scored]}])
        self.assertEqual(self.history.merge([{'run_id': 'round', 'picks': [historical]}]), 0)
        self.assertEqual(len(self.history.get_run('round')['picks']), 1)
        self.assertEqual(self.history.get_run('round')['picks'][0]['options'], scored['options'])
        later = {**historical, 'pick_id': 'log:another', 'at': NOW.isoformat()}
        self.history.merge([{'run_id': 'round', 'picks': [later]}])
        self.assertEqual(len(self.history.get_run('round')['picks']), 2)


class LiveHistoryTests(unittest.TestCase):
    def setUp(self):
        self.active = DraftLog(('fixture', 123, 0), (), (), drafting=True, phase='DRAFTING')
        self.recognition = {'ids': ['A', 'B', 'C']}
        self.scores = [{'score': 77}, {'score': 66}, {'score': 88}]

    def test_only_exact_scored_offer_is_retained(self):
        offer = history_offer(self.active, self.recognition, self.scores, ['X'], 1, RECENT)
        saved = history_pick(self.active, offer, ('B',), ['X', 'B'], 2, 'drafting', RECENT)
        self.assertEqual(saved['selected'], ['B'])
        self.assertEqual(saved['stage'], 'initial')
        self.assertEqual(saved['options'], offer['options'])
        unscored = history_pick(self.active, offer, ('D',), ['X', 'D'], 2, 'drafting', RECENT)
        self.assertFalse(unscored['offers_verified'])
        stale = history_pick(self.active, offer, ('B',), ['X', 'X', 'B'], 3, 'drafting', RECENT)
        self.assertFalse(stale['offers_verified'])

    def test_last_pick_is_verified_by_exact_single_addition(self):
        before = ['X'] * 29
        offer = history_offer(self.active, self.recognition, self.scores, before, 29, RECENT)
        exact = DraftLog(self.active.token, (), (), drafting=False, phase='ACTIVE_DRAFT_DECK',
                         exact_base=tuple(before + ['A']))
        final = history_pick(exact, offer, (), exact.exact_base, 30, None, RECENT)
        self.assertEqual(final['selected'], ['A'])
        redraft = DraftLog(self.active.token, (), (), drafting=True, redraft=True, redraft_at=900)
        redraft_offer = history_offer(redraft, self.recognition, self.scores, ['X'] * 34, 34, RECENT)
        editing = DraftLog(self.active.token, (), (), drafting=False, phase='ACTIVE_DRAFT_DECK', redraft_at=900)
        retry = history_pick(editing, redraft_offer, (), ['X'] * 34 + ['B'], 35, 'redraft_edit', RECENT)
        self.assertEqual(retry['selected'], ['B'])
        self.assertIsNone(history_pick(editing, redraft_offer, (), ['X'] * 33 + ['A', 'B'], 35,
                                       'redraft_edit', RECENT))
