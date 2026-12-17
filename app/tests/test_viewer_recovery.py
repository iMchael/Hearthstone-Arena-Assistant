from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_draft_resume import DraftResumeStore
from arena_draft_tracking import DraftTracker
from arena_log import DraftLog


def viewer(cards, hero='PRIEST'):
    return {'deck_count': 30, 'deck_count_source': 'viewer', 'visible_deck': cards, 'hero': hero}


class ViewerRecoveryTests(unittest.TestCase):
    active = DraftLog(('Arena.log', '42', 0), (), (), False, phase='ACTIVE_DRAFT_DECK')

    def test_scroll_accumulates_exact_visible_counts_only_once(self):
        tracker = DraftTracker()
        tracker.observe_log(self.active)
        tracker.hero = 'PRIEST'
        first = ('repeat',) * 3 + tuple(f'card{i}' for i in range(13))
        later = ('repeat',) * 3 + tuple(f'card{i}' for i in range(10, 27))
        tracker.observe_viewer(viewer(first))
        tracker.observe_viewer(viewer(first))
        self.assertEqual(len(tracker.deck), 16)
        self.assertFalse(tracker.complete)
        self.assertEqual(tracker.drain_live_added(), ())
        tracker.observe_viewer(viewer(later))
        self.assertEqual(len(tracker.verified_deck), 30)
        self.assertEqual(Counter(tracker.verified_deck)['repeat'], 3)

    def test_partial_view_is_persisted_for_the_same_run_only(self):
        cards = ('known', 'known', 'different')
        first = DraftTracker()
        first.observe_log(self.active)
        first.observe_viewer(viewer(cards))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'draft-resume.json'
            self.assertTrue(DraftResumeStore(path).save(first))
            restored = DraftTracker()
            restored.observe_log(replace(self.active, token=('Arena.log', '42', 2)))
            self.assertTrue(DraftResumeStore(path).restore(restored))
            self.assertEqual(tuple(restored.deck), cards)
            self.assertEqual(restored.expected_count, 30)
            self.assertFalse(restored.complete)

            different = DraftTracker()
            different.observe_log(replace(self.active, token=('Arena.log', '43', 0)))
            self.assertFalse(DraftResumeStore(path).restore(different))
            self.assertEqual(different.deck, [])

    def test_viewer_does_not_replace_exact_log_or_another_class(self):
        tracker = DraftTracker()
        self.assertFalse(tracker.observe_viewer(viewer(['card'])))
        tracker.observe_log(self.active)
        tracker.hero = 'PRIEST'
        self.assertFalse(tracker.observe_viewer(viewer(['card'], 'MAGE')))
        exact = tuple(f'card{i}' for i in range(30))
        tracker.observe_log(replace(self.active, exact_base=exact, exact_source='arena_saved'))
        self.assertFalse(tracker.observe_viewer(viewer(['incorrect'])))
        self.assertEqual(tracker.verified_deck, exact)

    def test_whole_view_needs_an_unambiguous_roster_before_it_is_verified(self):
        tracker = DraftTracker()
        tracker.observe_log(self.active)
        exact = tuple(f'card{i}' for i in range(30))
        self.assertFalse(tracker.observe_viewer(viewer(exact)))
        self.assertFalse(tracker.complete)
        self.assertTrue(tracker.observe_viewer({**viewer(exact), 'deck': exact}))
        self.assertEqual(tracker.verified_deck, exact)

    def test_verified_final_roster_does_not_add_draft_picks_again(self):
        tracker = DraftTracker()
        draft = replace(self.active, drafting=True, phase='DRAFTING', base=('base',), picks=('pick',))
        tracker.observe_log(draft)
        tracker._log_selected.add(0)
        full = ('base', 'pick', *(f'card{i}' for i in range(28)))
        tracker.observe_log(replace(draft, drafting=False, phase='ACTIVE_DRAFT_DECK', exact_base=full,
                                    exact_source='draft_choices'))
        self.assertEqual(tracker.verified_deck, full)

    def test_first_redraft_editor_report_cannot_keep_another_runs_viewer_rows(self):
        tracker = DraftTracker()
        tracker.observe_log(self.active)
        tracker.observe_viewer(viewer(['previous-card']))
        cuts = ('new-card',) * 5
        tracker.observe_log(replace(self.active, token=('Arena.log', '43', 2), base=('new-base',),
                                    redraft_at=300, redraft_finished_at=400, redraft_picks=cuts))
        self.assertEqual(tracker.viewer_deck, ())
        self.assertEqual(Counter(tracker.deck), Counter(('new-base', *cuts)))
