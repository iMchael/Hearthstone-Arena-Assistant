import unittest

from arena_draft_tracking import DraftTracker
from arena_log import DraftLog


class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.tracker = DraftTracker()

    def test_partial_reads_merge_duplicates_without_recounting_old_rows(self):
        self.tracker.observe({'deck_count': 5, 'visible_deck': ['a', 'a', 'b']})
        self.tracker.observe({'deck_count': 5, 'visible_deck': ['a', 'b', 'c']})
        self.assertCountEqual(self.tracker.deck, ['a', 'a', 'b', 'c'])
        self.assertEqual(self.tracker.expected_count, 5)

    def test_click_does_not_commit_until_hud_advances(self):
        self.tracker.observe({'deck_count': 2, 'deck': ['a', 'b']})
        self.tracker.note_offers(['a', 'c', 'd'])
        self.tracker.note_click('a', 10)
        self.tracker.observe({'deck_count': 2, 'visible_deck': ['a', 'b']}, 11)
        self.assertCountEqual(self.tracker.deck, ['a', 'b'])
        self.tracker.observe({'deck_count': 3, 'visible_deck': ['a', 'b']}, 12)
        self.assertCountEqual(self.tracker.deck, ['a', 'a', 'b'])

    def test_multiple_or_expired_clicks_are_not_assumed_to_be_picks(self):
        for clicks in ((('c', 10), ('d', 12)), (('c', 0),)):
            self.tracker.reset()
            self.tracker.observe({'deck_count': 2, 'deck': ['a', 'b']})
            self.tracker.note_offers(['a', 'c', 'd'])
            for card, moment in clicks:
                self.tracker.note_click(card, moment)
            self.tracker.observe({'deck_count': 3, 'visible_deck': ['a', 'b']}, 18)
            self.assertCountEqual(self.tracker.deck, ['a', 'b'])
            self.assertEqual(self.tracker.expected_count, 3)

    def test_complete_and_new_run_replace_provisional_cards(self):
        self.tracker.observe({'deck_count': 4, 'visible_deck': ['a', 'b']})
        self.tracker.observe({'deck_count': 4, 'deck': ['d', 'e', 'f', 'f']})
        self.assertCountEqual(self.tracker.deck, ['d', 'e', 'f', 'f'])
        self.tracker.observe({'deck_count': 1, 'visible_deck': ['z']})
        self.assertEqual(self.tracker.deck, ['z'])

    def test_does_not_add_click_if_another_new_row_is_visible(self):
        self.tracker.observe({'deck_count': 3, 'visible_deck': ['a']})
        self.tracker.note_offers(['a', 'b', 'c'])
        self.tracker.note_click('b', 15)
        self.tracker.observe({'deck_count': 4, 'visible_deck': ['a', 'c']}, 16)
        self.assertCountEqual(self.tracker.deck, ['a', 'c'])

    def test_opening_four_reconciles_visible_fifth_and_skips_preview(self):
        initial = ('BE_784', 'open-a', 'open-b', 'open-c')
        previews = ('BE_784', 'TIME_063', 'TTN_751', 'BE_784')

        def log(picks):
            return DraftLog(('session', 'run', 0), (), picks, True, 'HERO_11v', phase='DRAFTING', started_at=1)

        self.tracker.observe_log(log(previews))
        self.tracker.observe({'deck_count': 4, 'deck': initial, 'hero': 'DEATHKNIGHT'})
        self.assertTrue(self.tracker.complete)
        self.tracker.drain_live_added()
        self.tracker.observe_log(log((*previews, 'preview', 'RLK_720')))
        self.assertCountEqual(self.tracker.deck, initial)
        self.tracker.observe({'deck_count': 5, 'deck': (*initial, 'RLK_720'), 'hero': 'DEATHKNIGHT'})
        self.assertCountEqual(self.tracker.verified_deck, (*initial, 'RLK_720'))
        self.assertEqual(self.tracker.drain_live_added(), ('RLK_720',))
        self.assertEqual(self.tracker.pending_cards, ())
        self.assertEqual(self.tracker.log_confirmed, 1)

    def test_one_exact_view_recovers_multiple_picks_and_ignores_stale_ocr(self):
        initial = ('opening', 'a', 'b', 'c')
        draft = DraftLog(('session', 'run', 0), initial, (), True, 'HERO_11v', phase='DRAFTING')
        self.tracker.observe_log(draft)
        self.tracker.observe({'deck_count': 4, 'deck': initial, 'hero': 'DEATHKNIGHT'})
        later = (*initial, 'b', 'b', 'new')
        report = {'deck_count': 7, 'deck': later, 'hero': 'DEATHKNIGHT'}
        self.tracker.observe(report)
        self.assertCountEqual(self.tracker.verified_deck, later)
        self.assertCountEqual(self.tracker.drain_live_added(), ('b', 'b', 'new'))
        self.tracker.observe_log(DraftLog(draft.token, initial, ('wrong', 'b', 'b', 'new'), True,
                                          draft.hero_card, phase='DRAFTING'))
        for old in ({'deck_count': 4, 'deck': initial},
                    {**report, 'deck': (*initial, 'b', 'b', 'wrong')},
                    {**report, 'hero': 'PRIEST'}, report):
            self.tracker.observe(old)
            self.assertCountEqual(self.tracker.verified_deck, later)
        self.assertEqual(self.tracker.pending_cards, ())
        self.assertEqual(self.tracker.drain_live_added(), ())

    def test_partial_exact_rows_recover_batch_without_inventing_the_total(self):
        initial = ('opening', 'a', 'b', 'c')
        self.tracker.observe_log(DraftLog(('session', 'run', 0), initial, (), True, 'HERO_11v', phase='DRAFTING'))
        self.tracker.observe({'deck_count': 4, 'deck': initial})
        self.tracker.drain_live_added()
        self.tracker.observe({'deck_count_source': 'visible', 'visible_deck': ['b', 'b', 'new']})
        self.assertCountEqual(self.tracker.deck, (*initial, 'b', 'new'))
        self.assertEqual(self.tracker.expected_count, 6)
        self.assertFalse(self.tracker.complete)
        self.assertCountEqual(self.tracker.drain_live_added(), ('b', 'new'))
        self.tracker.observe({'deck_count_source': 'visible', 'visible_deck': ['b', 'new']})
        self.assertEqual(self.tracker.drain_live_added(), ())

    def test_repeated_raw_click_does_not_become_another_copy_after_exact_confirmation(self):
        initial = ('opening', 'a', 'b', 'c')
        draft = DraftLog(('session', 'run', 0), initial, ('real', 'real'), True, 'HERO_11v', phase='DRAFTING')
        self.tracker.observe_log(draft)
        self.tracker.observe({'deck_count': 5, 'deck': (*initial, 'real')})
        self.tracker.drain_live_added()
        self.assertEqual(self.tracker.pending_cards, ())
        self.tracker.observe({'deck_count': 6})
        self.assertEqual(self.tracker.deck.count('real'), 1)
        self.assertFalse(self.tracker.complete)
        self.tracker.observe({'deck_count': 6, 'deck': (*initial, 'real', 'real')})
        self.assertCountEqual(self.tracker.verified_deck, (*initial, 'real', 'real'))
        self.assertEqual(self.tracker.drain_live_added(), ('real',))

    def test_exact_view_repairs_a_tentative_click_at_the_same_total(self):
        initial = ('opening', 'a', 'b', 'c')
        token = ('session', 'run', 0)
        self.tracker.observe_log(DraftLog(token, initial, ('preview',), True, phase='DRAFTING'))
        self.tracker.observe({'deck_count': 4, 'deck': initial})
        self.tracker.observe({'deck_count': 5})
        self.assertIn('preview', self.tracker.deck)
        self.tracker.drain_live_added()
        self.tracker.observe_log(DraftLog(token, initial, ('preview', 'real'), True, phase='DRAFTING'))
        self.tracker.observe({'deck_count': 5, 'deck': (*initial, 'real')})
        self.assertCountEqual(self.tracker.verified_deck, (*initial, 'real'))
        self.assertEqual(self.tracker._verified()[-1], 'real')
        self.assertEqual(self.tracker.drain_live_added(), ('real',))

    def test_exact_five_can_replace_six_inferred_from_split_partial_reads(self):
        initial = ('BE_784', 'open-a', 'open-b', 'open-c')
        draft = DraftLog(('session', 'run', 0), initial, ('RLK_720',), True, 'HERO_11v', phase='DRAFTING')
        self.tracker.observe_log(draft)
        self.tracker.observe({'deck_count': 4, 'deck': initial})
        self.tracker.observe({'deck_count': 5})
        ghost = {'deck_count_source': 'visible', 'visible_deck': ['BE_784', 'OG_042', 'RLK_720']}
        self.tracker.observe(ghost)
        self.assertEqual(self.tracker.expected_count, 6)
        self.assertIn('OG_042', self.tracker.deck)
        exact = (*initial, 'RLK_720')
        self.tracker.observe({'deck_count': 5, 'deck': exact})
        self.tracker.observe(ghost)
        self.assertEqual(self.tracker.game_log, draft)
        self.assertCountEqual(self.tracker.verified_deck, exact)
        self.assertEqual(self.tracker.expected_count, 5)
        self.assertNotIn('OG_042', self.tracker.deck)
        self.tracker.observe({'deck_count': 6, 'deck': (*exact, 'RLK_720')})
        self.assertEqual(self.tracker.verified_deck.count('RLK_720'), 2)

    def test_exact_lower_frame_cannot_reduce_an_independent_hud_count(self):
        initial = ('BE_784', 'open-a', 'open-b', 'open-c')
        self.tracker.observe_log(DraftLog(('session', 'run', 0), initial, (), True, 'HERO_11v', phase='DRAFTING'))
        self.tracker.observe({'deck_count': 4, 'deck': initial})
        self.tracker.observe({'deck_count': 6})
        self.tracker.observe({'deck_count': 5, 'deck': (*initial, 'RLK_720')})
        self.assertEqual(self.tracker.expected_count, 6)
        self.assertCountEqual(self.tracker.deck, initial)
