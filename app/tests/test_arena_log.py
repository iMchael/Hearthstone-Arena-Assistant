import unittest

from arena_draft_resume import DraftResumeStore
from arena_draft_tracking import DraftTracker
from arena_log import ArenaLogReader, completed_draft_choices, decode_deckstring, read_log_text
from base64 import b64encode
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory


BASELINE = (
    'D 21:13:58.0 DraftManager.OnChoicesAndContents - Draft Deck ID: 7, Hero Card = HERO_05ba\n'
    'D 21:13:58.0 DraftManager.OnChoicesAndContents - Draft deck contains card VAC_415\n'
    'D 21:13:58.0 DraftManager.OnChoicesAndContents - Draft deck contains card VAC_407\n'
    'D 21:13:58.0 DraftManager.OnChoicesAndContents - Draft deck contains card VAC_410\n'
    'D 21:13:58.0 DraftManager.OnChoicesAndContents - Draft deck contains card VAC_416\n'
    'D 21:13:58.0 SetDraftMode - DRAFTING\n'
)


def chosen(*cards):
    return ''.join(f'D 21:15:16.0 Client chooses: 卡名 ({card})\n' for card in cards)


def fresh_draft():
    return ('D 21:13:58.0 DraftManager.OnBegin - Got new draft deck with ID: 7\n'
            'D 21:13:58.0 SetDraftMode - DRAFTING\n'
            'D 21:13:58.0 DraftManager.OnChosen(): hero=HERO_11v\n')


REDRAFT_BASE = tuple(f'CARD_{i}' for i in range(1, 30)) + ('CARD_1',)
REDRAFT_NEW = ('CARD_31', 'CARD_32', 'CARD_33', 'CARD_34', 'CARD_1')


def draft_snapshot(cards, time='21:14:00.0'):
    return (f'D {time} DraftManager.OnChoicesAndContents - Draft Deck ID: 7, Hero Card = HERO_05ba\n'
            + ''.join(f'D {time} DraftManager.OnChoicesAndContents - Draft deck contains card {card}\n' for card in cards))


def completed_redraft(choices=REDRAFT_NEW):
    return (draft_snapshot(dict.fromkeys(REDRAFT_BASE))
            + 'D 21:14:01.0 SetDraftMode - REDRAFTING\n'
            + chosen(*choices)
            + 'D 21:16:00.0 SetDraftMode - ACTIVE_DRAFT_DECK\n')


def deck_row(event, time, cards, key=7):
    grouped = Counter(int(card.split('_')[1]) for card in cards)
    raw = [0, 1, 1, 1, 6]
    for copies in (1, 2, None):
        block = [identifier for identifier, amount in grouped.items()
                 if amount == copies or copies is None and amount > 2]
        raw.append(len(block))
        for identifier in block:
            raw.append(identifier)
            if copies is None:
                raw.append(grouped[identifier])
    code = b64encode(bytes(raw)).decode('ascii')
    return f'I {time} {event}:\nI {time} # Deck ID: {key}\nI {time} {code}\n'


def choice_recovery_fixture():
    bundle = ('CARD_2', 'CARD_3', 'CARD_4', 'CARD_5')
    regular = REDRAFT_BASE[4:]
    cards = {f'CARD_{i}': dict(id=f'CARD_{i}', dbf_id=i, rarity='COMMON') for i in range(1, 37)}
    for identifier in (2, 36):
        cards[f'CARD_{identifier}']['rarity'] = 'LEGENDARY'
    cards['HERO_11v'] = dict(id='HERO_11v', dbf_id=60, type='HERO', classes=['DEATHKNIGHT'])
    group = dict(card_ids=bundle, mode='underground', class_name='DEATHKNIGHT', patch='37.2',
                 anchor_id=bundle[0], unique_anchor=True)
    opening = dict(metadata={'patch': '37.2'}, legendary_group_stats=[group])
    confirmed = 'D 21:16:00.0 SetDraftMode - ACTIVE_DRAFT_DECK\n'
    return cards, opening, regular, bundle, confirmed


class ArenaLogTest(unittest.TestCase):
    def test_relogged_redraft_uses_current_start_even_with_removed_pick_in_summary(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Logs' / 'Hearthstone_2026_12_13_19_47_37'
            folder.mkdir(parents=True)
            # An old pick remains in the summary while four real copies appear only once.
            stale = REDRAFT_BASE[:23] + ('CARD_1', 'CARD_2', 'CARD_3', 'CARD_31', 'CARD_4')
            roster = REDRAFT_BASE[:23] + ('CARD_1',) * 3 + REDRAFT_BASE[1:5]
            (folder / 'Arena.log').write_text(draft_snapshot(stale, '19:49:31.0') +
                                              'D 19:49:31.0 SetDraftMode - ACTIVE_DRAFT_DECK\n')
            reader = ArenaLogReader(temporary, cards=[dict(id=f'CARD_{i}', dbf_id=i) for i in range(1, 35)])
            decks = folder / 'Decks.log'
            tracker = DraftTracker()
            tracker.observe_log(reader.current())
            self.assertFalse(tracker.verified_deck)
            event = 'Starting Arena Game With Deck'
            other = (deck_row(event, '19:49:30.0', roster) + deck_row(event, '19:49:37.0', roster, key=8) +
                     deck_row('Finished Editing Deck', '19:49:38.0', roster) +
                     deck_row(event, '19:49:39.0', roster[:-1]))
            match = deck_row(event, '19:49:41.0', roster)
            decks.write_text(other + match.rstrip())
            self.assertIsNone(reader.current().exact_base)
            decks.write_text(other + match)
            report = reader.current()
            self.assertEqual(report.exact_source, 'arena_saved')
            self.assertCountEqual(report.exact_base, roster)
            tracker.observe_log(report)
            self.assertCountEqual(tracker.verified_deck, roster)
            self.assertEqual(tracker.verified_deck.count('CARD_1'), 4)
            self.assertNotIn('CARD_31', tracker.verified_deck)
            restarted = DraftTracker()
            restarted.observe_log(ArenaLogReader(temporary, cards=reader.cards.values()).current())
            self.assertEqual(restarted.verified_deck, tracker.verified_deck)

    def test_war_loss_redraft_records_choices_separately(self):
        fixture = BASELINE.replace('SetDraftMode - DRAFTING', 'SetDraftMode - REDRAFTING')
        report = read_log_text(fixture + chosen('WW_809'), 'sample')
        self.assertTrue(report.drafting)
        self.assertTrue(report.redraft)
        self.assertEqual(report.picks, ('WW_809',))

    def test_snapshot_and_picks_from_same_session(self):
        report = read_log_text(BASELINE + chosen('BE_555', 'END_015', 'WORK_018', 'WW_813'), 'sample')
        self.assertEqual(len(report.base), 4)
        self.assertEqual(report.hero_card, 'HERO_05ba')
        self.assertEqual(report.picks, ('BE_555', 'END_015', 'WORK_018', 'WW_813'))
        tracker = DraftTracker()
        tracker.observe_log(report)
        self.assertEqual(len(tracker.deck), 4)
        self.assertEqual(tracker.pending_cards, report.picks)
        tracker.observe({'deck_count': 8})
        self.assertEqual(tracker.deck, list(report.base + report.picks))
        self.assertEqual(tracker.pending_cards, ())

    def test_one_live_pick_updates_if_screenshot_cannot_read_the_new_row(self):
        tracker = DraftTracker()
        tracker.observe_log(read_log_text(BASELINE, 'sample'))
        tracker.note_offers(['BE_555', 'VAC_430', 'END_013'])
        tracker.observe_log(read_log_text(BASELINE + chosen('BE_555'), 'sample'))
        self.assertEqual(tracker.pending_cards, ('BE_555',))
        tracker.note_offers(['END_015', 'BE_710', 'CORE_CS2_029'], confirm_transition=True)
        self.assertIn('BE_555', tracker.deck)
        self.assertEqual(tracker.expected_count, 5)

    def test_previews_are_not_committed_when_the_counter_disagrees(self):
        report = read_log_text(BASELINE + chosen('BE_555', 'END_015'), 'sample')
        tracker = DraftTracker()
        tracker.observe_log(report)
        tracker.observe({'deck_count': 5})
        self.assertEqual(len(tracker.deck), 4)
        tracker.observe({'deck_count': 5, 'deck': [*report.base, 'END_015']})
        self.assertEqual(tracker.deck[-1], 'END_015')
        self.assertNotIn('BE_555', tracker.deck)

    def test_partial_last_line_and_post_draft_events_are_ignored(self):
        report = read_log_text(BASELINE + chosen('BE_555') + 'D 21:16 Client chooses: x (END_015)', 'sample')
        self.assertEqual(report.picks, ('BE_555',))
        report = read_log_text(BASELINE + 'D 22:00 SetDraftMode - ACTIVE_DRAFT_DECK\n' + chosen('END_015'), 'sample')
        self.assertFalse(report.drafting)
        self.assertEqual(report.picks, ())

    def test_new_snapshot_replaces_old_client_events_in_same_draft(self):
        first = read_log_text(BASELINE + chosen('BE_555'), 'sample')
        updated = BASELINE + chosen('BE_555') + BASELINE.replace('VAC_410\n', 'BE_555\n')
        second = read_log_text(updated, 'sample')
        self.assertEqual(second.base, ('VAC_415', 'VAC_407', 'BE_555', 'VAC_416'))
        self.assertEqual(second.picks, ())
        tracker = DraftTracker()
        tracker.observe_log(first)
        tracker.observe_log(second)
        self.assertEqual(tracker.deck, list(second.base))
        self.assertEqual(tracker.pending_cards, ())

    def test_mid_draft_log_lists_all_pending_and_preserves_copy_multiplicity(self):
        picks = ('BE_555', 'END_015', 'WORK_018', 'WW_813', 'TTN_715', 'TTN_860',
                 'WORK_018', 'BE_730', 'WW_807', 'WW_812', 'WW_807')
        tracker = DraftTracker()
        report = read_log_text(BASELINE + chosen(*picks), 'sample')
        tracker.observe_log(report)
        self.assertEqual(tracker.pending_cards, picks)
        tracker.observe({'deck_count': 15, 'visible_deck': [*report.base, *picks[:6]]})
        self.assertEqual(tracker.deck, list(report.base + picks))
        self.assertEqual(tracker.deck.count('WORK_018'), 2)
        self.assertEqual(tracker.deck.count('WW_807'), 2)
        self.assertEqual(tracker.pending_cards, ())
        tracker.observe({'deck_count': 10, 'visible_deck': list(report.base)})
        self.assertEqual(tracker.expected_count, 15)
        self.assertEqual(tracker.deck, list(report.base + picks))

    def test_extra_picks_with_identical_ids_have_forced_multiplicity(self):
        report = read_log_text(BASELINE + chosen('BE_555', 'BE_555', 'END_015'), 'sample')
        tracker = DraftTracker()
        tracker.observe_log(report)
        tracker.observe({'deck_count': 6})
        self.assertEqual(tracker.deck, [*report.base, 'BE_555'])
        self.assertEqual(tracker.pending_cards, ('BE_555', 'END_015'))
        tracker.observe({'deck_count': 6, 'deck': [*report.base, 'BE_555', 'END_015']})
        self.assertEqual(tracker.deck, [*report.base, 'BE_555', 'END_015'])
        self.assertEqual(tracker.pending_cards, ())

    def test_partial_sidebar_does_not_discard_older_entries_hidden_by_scrolling(self):
        report = read_log_text(BASELINE + chosen('BE_555', 'END_015', 'WORK_018'), 'sample')
        tracker = DraftTracker()
        tracker.observe_log(report)
        tracker.observe({'deck_count': 5, 'visible_deck': ['WORK_018']})
        self.assertEqual(tracker.deck, [*report.base, 'WORK_018'])
        self.assertEqual(tracker.pending_cards, ('BE_555', 'END_015'))
        tracker.observe({'deck_count': 7})
        self.assertEqual(tracker.deck, [*report.base, *report.picks])
        self.assertEqual(tracker.pending_cards, ())

    def test_later_offer_advances_even_if_mid_draft_history_is_ambiguous(self):
        history = BASELINE + chosen('BE_555', 'END_015')
        tracker = DraftTracker()
        tracker.observe_log(read_log_text(history, 'sample'))
        tracker.observe({'deck_count': 5})
        tracker.note_offers(['WORK_018', 'WW_813', 'TTN_715'])
        tracker.observe_log(read_log_text(history + chosen('WORK_018', 'WORK_018'), 'sample'))
        tracker.note_offers(['TTN_860', 'BE_730', 'WW_807'], confirm_transition=True)
        self.assertEqual(tracker.expected_count, 6)
        self.assertEqual(tracker.deck.count('WORK_018'), 1)
        self.assertEqual(tracker.pending_cards, ('BE_555', 'END_015'))

    def test_opening_previews_require_separate_bundle_confirmation(self):
        started = ('D 00:51 DraftManager.OnBegin - Got new draft deck with ID: 7\n'
                   'D 01:00 DraftManager.OnChosen(): hero=HERO_05ba\n')
        previews = chosen('VAC_415', 'TIME_064', 'VAC_415', 'VAC_415')
        tracker = DraftTracker()
        report = read_log_text(started + previews, 'sample')
        self.assertEqual(report.hero_card, 'HERO_05ba')
        tracker.observe_log(report)
        tracker.observe({'deck_count': 4})
        self.assertEqual(tracker.deck, [])
        self.assertEqual(tracker.pending_cards, ())
        package = ['VAC_415', 'VAC_407', 'VAC_410', 'VAC_416']
        tracker.observe({'deck_count': 4, 'deck': package})
        tracker.observe_log(read_log_text(started + previews + chosen('END_015'), 'sample'))
        self.assertEqual(tracker.pending_cards, ('END_015',))
        tracker.observe({'deck_count': 5})
        self.assertEqual(tracker.deck, [*package, 'END_015'])
        self.assertEqual(tracker.pending_cards, ())

    def test_known_regular_offer_confirms_only_the_opening_anchor_without_a_counter(self):
        cards = [dict(id=identifier, rarity=rarity) for identifier, rarity in (
            ('WW_392', 'LEGENDARY'), ('WORK_027', 'LEGENDARY'), ('BE_036', 'LEGENDARY'),
            ('VAC_461', 'COMMON'), ('BE_151', 'COMMON'), ('BE_044', 'COMMON'))]
        tracker = DraftTracker(cards=cards)
        previews = fresh_draft() + chosen('WW_392', 'WW_392', 'WORK_027', 'BE_036', 'WORK_027')
        tracker.observe_log(read_log_text(previews, 'sample'))
        tracker.observe({'deck_count': 4})
        tracker.note_offers(['VAC_461', 'BE_151', 'BE_044'], confirm_transition=True)
        self.assertEqual(tracker.deck, [])
        tracker.observe_log(read_log_text(previews + chosen('VAC_461', 'BE_151'), 'sample'))
        self.assertEqual(tracker.deck, ['WORK_027'])
        self.assertEqual(tracker.pending_cards, ('VAC_461', 'BE_151'))
        self.assertEqual(tracker.expected_count, 4)
        tracker.observe({'deck_count': 6})
        self.assertCountEqual(tracker.deck, ['WORK_027', 'VAC_461', 'BE_151'])
        self.assertFalse(tracker.complete)

    def test_exact_visible_rows_recover_late_opening_and_keep_real_duplicate_copies(self):
        cards = [dict(id=identifier, rarity=rarity) for identifier, rarity in (
            ('WW_392', 'LEGENDARY'), ('WORK_027', 'LEGENDARY'), ('BE_036', 'LEGENDARY'),
            ('VAC_461', 'COMMON'), ('BE_151', 'COMMON'), ('BE_044', 'COMMON'))]
        tracker = DraftTracker(cards=cards)
        draft = fresh_draft() + chosen('WW_392', 'WW_392', 'BE_036', 'WORK_027', 'VAC_461', 'BE_151')
        tracker.observe_log(read_log_text(draft, 'sample'))
        deck = ['TTN_742', 'WW_423', 'VAC_461', 'TLC_888', 'WORK_027', 'BE_151']
        tracker.observe({'deck_count_source': 'visible', 'visible_deck': deck})
        self.assertCountEqual(tracker.deck, deck)
        self.assertEqual(tracker.expected_count, 6)
        self.assertEqual(tracker.pending_cards, ())
        self.assertFalse(tracker.complete)
        tracker.observe({'deck_count_source': 'visible', 'visible_deck': deck[:3]})
        self.assertCountEqual(tracker.deck, deck)

        tracker.note_offers(['VAC_461', 'BE_044', 'A'])
        tracker.observe_log(read_log_text(draft + chosen('VAC_461', 'VAC_461'), 'sample'))
        self.assertEqual(tracker.deck.count('VAC_461'), 1)
        tracker.note_offers(['B', 'C', 'D'], confirm_transition=True)
        self.assertEqual(tracker.deck.count('VAC_461'), 2)
        self.assertEqual(tracker.expected_count, 7)

    def test_equivalent_core_visual_printing_does_not_create_a_second_copy(self):
        original = {'id': 'VAC_407', 'name': '示例', 'name_en': 'Example', 'cost': 2, 'rarity': 'COMMON'}
        cards = [original, {**original, 'id': 'CORE_VAC_407'}]
        tracker = DraftTracker(cards=cards)
        tracker.observe_log(read_log_text(BASELINE, 'sample'))
        tracker.observe({'deck_count_source': 'visible', 'visible_deck': ['CORE_VAC_407']})
        self.assertEqual(tracker.deck.count('VAC_407'), 1)
        self.assertNotIn('CORE_VAC_407', tracker.deck)
        tracker.observe({'deck_count_source': 'visible', 'visible_deck': ['CORE_VAC_407', 'CORE_VAC_407']})
        self.assertEqual(tracker.deck.count('VAC_407'), 2)
        self.assertNotIn('CORE_VAC_407', tracker.deck)
        self.assertEqual(tracker.expected_count, 5)

    def test_missing_opening_member_does_not_block_every_regular_pick(self):
        prefix = fresh_draft() + chosen('TIME_063', 'RLK_223', 'TIME_618', 'RLK_223')
        tracker = DraftTracker()
        tracker.observe_log(read_log_text(prefix, 'sample'))
        tracker.observe({'deck_count': 4, 'visible_deck': ['RLK_223', 'RLK_512', 'RLK_516']})
        tracker.note_offers(['BE_204', 'BE_300', 'BE_400'], confirm_transition=True)
        tracker.observe_log(read_log_text(prefix + chosen('BE_204'), 'sample'))
        self.assertEqual(tracker.pending_cards, ('BE_204',))
        tracker.observe({'deck_count': 5})
        self.assertEqual(tracker.deck, ['RLK_223', 'RLK_512', 'RLK_516', 'BE_204'])
        self.assertEqual(tracker.expected_count, 5)
        self.assertEqual(tracker.drain_live_added(), ('BE_204',))
        self.assertEqual(tracker.drain_live_added(), ())

    def test_confirmed_opening_uses_same_mode_matches_with_multiplicity(self):
        prefix = fresh_draft() + chosen('TIME_063', 'RLK_223', 'TIME_618', 'RLK_223')
        tracker = DraftTracker()
        tracker.observe_log(read_log_text(prefix, 'sample'))
        tracker.note_opening_options([['RLK_223', 'RLK_512', 'RLK_512', 'RLK_505']],
                                     ids=['TIME_063', 'RLK_223', 'TIME_618'])
        tracker.note_opening_click('RLK_223')
        self.assertEqual(tracker.deck, [])
        self.assertEqual(tracker.drain_live_added(), ())
        tracker.observe({'deck_count': 4, 'visible_deck': ['RLK_223', 'RLK_512']})
        self.assertCountEqual(tracker.deck, ['RLK_223', 'RLK_512', 'RLK_512', 'RLK_505'])
        self.assertEqual(tracker.pending_cards, ())

    def test_recent_opening_transition_can_close_without_hud_counter(self):
        base = fresh_draft()
        tracker = DraftTracker()
        tracker.observe_log(read_log_text(base, 'sample'))
        tracker.note_opening_options([['RLK_223', 'RLK_512', 'RLK_516', 'RLK_505']], ids=['TIME_063', 'RLK_223', 'TIME_618'])
        tracker.observe_log(read_log_text(base + chosen('TIME_063', 'RLK_223'), 'sample'))
        tracker.note_opening_click('RLK_223')
        tracker.note_offers(['BE_204', 'END_015', 'WORK_018'], confirm_transition=True)
        self.assertEqual(tracker.expected_count, 4)
        self.assertEqual(tracker.deck, ['RLK_223', 'RLK_512', 'RLK_516', 'RLK_505'])
        self.assertEqual(len(tracker.drain_live_added()), 4)

    def test_visual_count_confirmed_offer_uses_scoped_click_after_history(self):
        ambiguous = BASELINE + chosen('BE_555', 'END_015')
        tracker = DraftTracker()
        tracker.observe_log(read_log_text(ambiguous, 'sample'))
        tracker.observe({'deck_count': 5})
        tracker.note_offers(['WORK_018', 'WW_813', 'TTN_715'])
        tracker.observe_log(read_log_text(ambiguous + chosen('WORK_018', 'WORK_018'), 'sample'))
        tracker.observe({'deck_count': 6})
        tracker.note_offers(['TTN_860', 'BE_730', 'WW_807'], confirm_transition=False)
        self.assertEqual(tracker.expected_count, 6)
        self.assertEqual(tracker.deck.count('WORK_018'), 1)
        self.assertEqual(tracker.drain_live_added(), ('WORK_018',))

    def test_redraft_begin_does_not_switch_to_temporary_deck_id(self):
        fixture = BASELINE.replace('DRAFTING', 'ACTIVE_DRAFT_DECK')
        fixture += 'D 21:17:00.0 DraftManager.OnRedraftBegin - Got new redraft deck with ID: 9999\n'
        report = read_log_text(fixture + chosen('WW_809'), 'sample')
        self.assertEqual(report.token[1], '7')
        self.assertEqual(report.phase, 'REDRAFTING')
        self.assertEqual(report.picks, ('WW_809',))
        self.assertEqual(report.redraft_at, 21 * 3600 + 17 * 60)

    def test_redraft_step_uses_only_trusted_opening_count(self):
        fixture = BASELINE.replace('DRAFTING', 'REDRAFTING')
        report = read_log_text(fixture + chosen('WW_809'), 'sample')
        tracker = DraftTracker()
        tracker.observe_log(report)
        tracker.observe({'redraft_index': 2, 'redraft_total': 5})
        self.assertEqual(tracker.expected_count, 4)
        tracker = DraftTracker()
        tracker.observe_log(replace(report, exact_base=(*report.base, 'VAC_407')))
        tracker.observe({'redraft_index': 2, 'redraft_total': 5})
        self.assertEqual(tracker.expected_count, 6)
        self.assertEqual(tracker.deck.count('VAC_407'), 2)
        self.assertIn('WW_809', tracker.deck)
        self.assertEqual(tracker.drain_live_added(), ('WW_809',))

    def test_fifth_pick_enters_cut_with_full_multiset_and_keeps_latest_after_new_arena_snapshot(self):
        fixture = completed_redraft()
        report = read_log_text(fixture, 'sample')
        self.assertTrue(report.redraft_edit)
        self.assertFalse(report.drafting)
        self.assertEqual(report.redraft_picks, REDRAFT_NEW)
        tracker = DraftTracker()
        tracker.observe_log(replace(report, pre_redraft_base=REDRAFT_BASE))
        self.assertEqual(tracker.phase, 'redraft_edit')
        self.assertEqual(tracker.cut_count, 5)
        self.assertCountEqual(tracker.deck, REDRAFT_BASE + REDRAFT_NEW)
        self.assertEqual(tracker.deck.count('CARD_1'), 3)
        tracker.observe({'redraft_edit': True, 'deck_count': 34, 'removed_deck': ['CARD_1']})
        update = read_log_text(fixture + draft_snapshot(REDRAFT_BASE + REDRAFT_NEW, '21:16:30.0')
                               + 'D 21:16:30.1 SetDraftMode - ACTIVE_DRAFT_DECK\n', 'sample')
        tracker.observe_log(replace(update, pre_redraft_base=REDRAFT_BASE))
        self.assertEqual(tracker.cut_count, 4)
        self.assertTrue(tracker.cut_complete)
        self.assertEqual(tracker.deck.count('CARD_1'), 2)
        tracker.observe({'redraft_edit': True, 'deck_count': 35, 'removed_deck': []})
        self.assertCountEqual(tracker.deck, REDRAFT_BASE + REDRAFT_NEW)
        self.assertEqual(tracker.cut_count, 5)

    def test_unscoped_extra_clicks_and_incomplete_roster_are_not_stated_as_exact(self):
        tracker = DraftTracker()
        report = read_log_text(completed_redraft((*REDRAFT_NEW, 'CARD_37')), 'sample')
        tracker.observe_log(replace(report, pre_redraft_base=REDRAFT_BASE))
        self.assertEqual(tracker.cut_count, 5)
        self.assertEqual(tracker.cut_pool, ())
        self.assertFalse(tracker.cut_complete)
        tracker = DraftTracker()
        tracker.observe_log(read_log_text(completed_redraft(), 'sample'))
        self.assertEqual(tracker.phase, 'redraft_edit')
        self.assertIsNone(tracker.cut_count)

    def test_partial_visual_count_cannot_assert_a_removed_card_that_was_not_seen(self):
        tracker = DraftTracker()
        tracker.observe_log(replace(read_log_text(completed_redraft(), 'sample'), pre_redraft_base=REDRAFT_BASE))
        tracker.observe({'redraft_edit': True, 'deck_count': 34, 'visible_deck': ['CARD_4']})
        self.assertCountEqual(tracker.deck, ['CARD_1', 'CARD_1', 'CARD_4'])
        self.assertEqual(tracker.cut_removed, ())
        self.assertFalse(tracker.cut_complete)
        tracker.observe({'redraft_edit': True, 'removed_deck': ['CARD_32']})
        self.assertEqual(tracker.expected_count, 34)
        self.assertNotIn('CARD_32', tracker.deck)
        self.assertTrue(tracker.cut_complete)

    def test_resumed_redraft_restores_copies_only_from_same_unfinished_run(self):
        with TemporaryDirectory() as temporary:
            old = Path(temporary) / 'Logs' / 'Hearthstone_2026_12_18_19_48_09'
            new = old.with_name('Hearthstone_2026_12_18_21_00_00')
            old.mkdir(parents=True)
            new.mkdir()
            cards = [dict(id=f'CARD_{i}', dbf_id=i) for i in range(1, 40)]
            base = REDRAFT_BASE[:25] + REDRAFT_BASE[:5]
            summary = draft_snapshot(dict.fromkeys(base)) + 'D 21:14:01.0 SetDraftMode - REDRAFTING\n'
            start = deck_row('Starting Arena Game With Deck', '21:13:00.0', base)
            (old / 'Decks.log').write_text(start)
            (old / 'Arena.log').write_text(summary)
            current = new / 'Arena.log'
            current.write_text(summary)
            reader, tracker = ArenaLogReader(temporary, cards=cards), DraftTracker()
            report = reader.current()
            self.assertEqual(report.exact_source, 'pre_redraft')
            self.assertCountEqual(report.exact_base, base)
            tracker.observe_log(report)
            current.write_text(summary + chosen(*REDRAFT_NEW) + 'D 21:16:00.0 SetDraftMode - ACTIVE_DRAFT_DECK\n',
                               encoding='utf-8')
            report = reader.current()
            self.assertTrue(report.redraft_edit)
            self.assertIsNone(report.exact_base)
            self.assertFalse(report.has_match_checkpoint)
            tracker.observe_log(report)
            self.assertCountEqual(tracker.cut_pool, base + REDRAFT_NEW)
            self.assertEqual(tracker.cut_count, 5)
            cold = DraftTracker()
            cold.observe_log(ArenaLogReader(temporary, cards=cards).current())
            self.assertCountEqual(cold.deck, tracker.deck)
            for changed in (summary.replace('ID: 7', 'ID: 8'), summary.replace('HERO_05ba', 'HERO_01'),
                            summary.replace('CARD_23', 'CARD_29'), summary + chosen('CARD_31'),
                            summary.replace('REDRAFTING', 'ACTIVE_DRAFT_DECK')):
                (old / 'Arena.log').write_text(changed, encoding='utf-8')
                self.assertIsNone(ArenaLogReader(temporary, cards=cards).current().pre_redraft_base)
            (old / 'Arena.log').write_text(summary)
            saved = base[5:] + REDRAFT_NEW
            (new / 'Decks.log').write_text(deck_row('Finished Editing Deck', '21:16:10.0', saved))
            tracker.observe_log(reader.current())
            self.assertCountEqual(tracker.verified_deck, saved)
            self.assertIsNone(tracker.cut_count)

    def test_partial_crops_merge_only_until_next_click_and_late_log_preserves_count(self):
        tracker = DraftTracker()
        report = read_log_text(completed_redraft(), 'sample')
        tracker.observe_log(report)
        tracker.observe({'redraft_edit': True, 'deck_count': 34, 'visible_deck': ['CARD_3', 'CARD_4']})
        tracker.observe_log(replace(report, pre_redraft_base=REDRAFT_BASE))
        self.assertEqual((len(tracker.cut_pool), tracker.cut_count), (35, 4))
        tracker.observe({'redraft_edit': True, 'deck_count': 34, 'visible_deck': ['CARD_5', 'CARD_6']})
        self.assertCountEqual(tracker.deck, ['CARD_1'] * 2 + ['CARD_3', 'CARD_4', 'CARD_5', 'CARD_6'])
        tracker.observe({'redraft_edit': True, 'deck_count': 33, 'visible_deck': ['CARD_5', 'CARD_6']})
        self.assertEqual(tracker.cut_count, 3)
        self.assertCountEqual(tracker.deck, ['CARD_1', 'CARD_5', 'CARD_6'])
        self.assertFalse(tracker.cut_complete)
        self.assertFalse(tracker.verified_deck)
        self.assertEqual(tracker.cut_removed, ())
        remaining = list(REDRAFT_BASE + REDRAFT_NEW)
        remaining.remove('CARD_3')
        remaining.remove('CARD_4')
        remaining.sort()
        for part in (remaining[:19], remaining[16:]):
            tracker.observe({'redraft_edit': True, 'deck_count': 33, 'visible_deck': part})
        self.assertTrue(tracker.cut_complete)
        self.assertCountEqual(tracker.cut_removed, ('CARD_3', 'CARD_4'))
        self.assertCountEqual(tracker.verified_deck, remaining)

    def test_first_edit_before_any_log_survives_late_redraft_report(self):
        tracker = DraftTracker()
        tracker.observe({'redraft_edit': True, 'deck_count': 34, 'visible_deck': ['CARD_2', 'CARD_3']})
        tracker.observe_log(replace(read_log_text(completed_redraft(), 'sample'), pre_redraft_base=REDRAFT_BASE))
        self.assertEqual(tracker.cut_count, 4)
        self.assertCountEqual(tracker.deck, ['CARD_1', 'CARD_1', 'CARD_2', 'CARD_3'])
        self.assertFalse(tracker.cut_complete)

    def test_saved_redraft_checkpoint_overrides_the_uncut_raw_arena_snapshot(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Logs' / 'Hearthstone_2026_12_07_21_00_00'
            folder.mkdir(parents=True)
            (folder / 'Arena.log').write_text(completed_redraft(), encoding='utf-8')
            path = folder / 'Decks.log'
            pre = deck_row('Starting Arena Game With Deck', '21:13:00.0', REDRAFT_BASE)
            saved = REDRAFT_BASE[5:] + REDRAFT_NEW
            unrelated = deck_row('Finished Editing Deck', '21:16:10.0', saved, key=8)
            path.write_text(pre + unrelated, encoding='utf-8')
            cards = [dict(id=f'CARD_{i}', dbf_id=i) for i in range(1, 40)]
            reader, tracker = ArenaLogReader(temporary, cards=cards), DraftTracker()
            tracker.observe_log(reader.current())
            self.assertEqual(tracker.phase, 'redraft_edit')
            path.write_text(pre + unrelated + deck_row('Finished Editing Deck', '21:16:12.0', saved), encoding='utf-8')
            report = reader.current()
            self.assertEqual(report.exact_source, 'redraft_saved')
            self.assertFalse(report.redraft_edit)
            tracker.observe_log(report)
            self.assertIsNone(tracker.phase)
            self.assertCountEqual(tracker.deck, saved)
            tracker.observe({'redraft_edit': True, 'deck_count': 35, 'deck': REDRAFT_BASE + REDRAFT_NEW})
            self.assertIsNone(tracker.cut_count)
            self.assertCountEqual(tracker.deck, saved)

    def test_editing_screen_can_supply_an_exact_deck_when_the_logs_are_unavailable(self):
        tracker = DraftTracker()
        tracker.observe({'redraft_edit': True, 'deck_count': 35, 'deck': REDRAFT_BASE + REDRAFT_NEW})
        self.assertEqual(tracker.phase, 'redraft_edit')
        self.assertEqual(tracker.cut_source, 'visual')
        self.assertTrue(tracker.cut_complete)
        self.assertEqual(tracker.cut_count, 5)
        tracker.observe({'redraft_edit': True, 'deck_count': 34, 'removed_deck': ['CARD_1']})
        self.assertEqual(tracker.deck.count('CARD_1'), 2)

    def test_reconnect_does_not_erase_verified_duplicates_from_matching_baseline(self):
        first = read_log_text(BASELINE + chosen('VAC_407'), 'sample')
        tracker = DraftTracker()
        tracker.observe_log(first)
        tracker.observe({'deck_count': 5})
        self.assertEqual(tracker.deck.count('VAC_407'), 2)
        tracker.observe_log(read_log_text(BASELINE + chosen('VAC_407') + BASELINE, 'sample'))
        self.assertEqual(tracker.deck.count('VAC_407'), 2)
        self.assertEqual(tracker.expected_count, 5)
        self.assertEqual(tracker.pending_cards, ())

    def test_local_deckstring_checkpoints_preserve_duplicate_count_and_ignore_constructed(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Logs' / 'Hearthstone_2026_12_07_21_00_00'
            folder.mkdir(parents=True)
            arena = folder / 'Arena.log'
            arena.write_text(BASELINE.replace('DRAFTING', 'ACTIVE_DRAFT_DECK'), encoding='utf-8')
            # Header v1, one hero, three singles, one duplicate pair, no other blocks.
            code = b64encode(bytes([0, 1, 1, 1, 6, 3, 1, 3, 4, 1, 2, 0])).decode('ascii')
            cards = [dict(id=key, dbf_id=index) for index, key in enumerate(('VAC_415', 'VAC_407', 'VAC_410', 'VAC_416'), 1)]
            ids = {card['dbf_id']: card['id'] for card in cards}
            self.assertEqual(decode_deckstring(code, ids).count('VAC_407'), 2)
            (folder / 'Decks.log').write_text('I 21:20:00.0 Starting Arena Game With Deck:\n'
                                               f'I 21:20:00.0 # Deck ID: 7\nI 21:20:00.0 {code}\n'
                                               'I 21:21:00.0 Deck Contents Received:\n'
                                               'I 21:21:00.0 # Deck ID: 7\nI 21:21:00.0 INVALID000000000\n', encoding='utf-8')
            report = ArenaLogReader(temporary, cards=cards).current()
            self.assertEqual(len(report.exact_base), 5)
            self.assertEqual(report.exact_base.count('VAC_407'), 2)

    def test_completed_draft_recovers_from_same_run_export_before_roster_refresh(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Logs' / 'Hearthstone_2026_12_07_21_00_00'
            folder.mkdir(parents=True)
            arena = folder / 'Arena.log'
            arena.write_text(fresh_draft() + chosen(*REDRAFT_BASE[4:])
                             + 'D 21:16:00.0 SetDraftMode - ACTIVE_DRAFT_DECK\n', encoding='utf-8')
            cards = [dict(id=f'CARD_{identifier}', dbf_id=identifier) for identifier in range(1, 40)]
            edit = deck_row('Finished Editing Deck', '21:16:01.0', REDRAFT_BASE)
            unrelated = deck_row('Starting Arena Game With Deck', '21:16:02.0', REDRAFT_BASE, key=8)
            decks = folder / 'Decks.log'
            decks.write_text(edit + unrelated, encoding='utf-8')
            reader, tracker = ArenaLogReader(temporary, cards=cards), DraftTracker()
            report = reader.current()
            self.assertEqual(report.base, ())
            self.assertEqual(report.exact_source, 'arena_saved')
            self.assertFalse(report.has_match_checkpoint)
            tracker.observe_log(report)
            self.assertCountEqual(tracker.verified_deck, REDRAFT_BASE)

            decks.write_text(edit + unrelated + deck_row('Starting Arena Game With Deck', '21:16:03.0', REDRAFT_BASE),
                             encoding='utf-8')
            report = reader.current()
            self.assertTrue(report.has_match_checkpoint)
            tracker.observe_log(report)
            tracker.observe({'deck_count': 29, 'visible_deck': list(dict.fromkeys(REDRAFT_BASE))})
            tracker.observe({'redraft_edit': True, 'deck_count': 35, 'deck': REDRAFT_BASE + REDRAFT_NEW})
            self.assertTrue(tracker.complete)
            self.assertIsNone(tracker.phase)
            self.assertCountEqual(tracker.verified_deck, REDRAFT_BASE)

    def test_completed_initial_choices_restore_duplicate_counts_before_first_match(self):
        cards, opening, regular, bundle, confirmed = choice_recovery_fixture()
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Logs' / 'Hearthstone_2026_12_07_21_00_00'
            folder.mkdir(parents=True)
            source = fresh_draft() + chosen('CARD_36', 'CARD_36', bundle[0], *regular) + confirmed
            arena = folder / 'Arena.log'
            arena.write_text(source, encoding='utf-8')
            reader = ArenaLogReader(temporary, cards=cards.values(), opening=opening)
            report = reader.current()
            self.assertEqual(report.exact_source, 'draft_choices')
            self.assertEqual(report.exact_base, bundle + regular)
            self.assertEqual(report.exact_base.count('CARD_5'), 2)
            self.assertFalse(report.has_match_checkpoint)
            snapshot = draft_snapshot(dict.fromkeys(report.exact_base)).replace('HERO_05ba', 'HERO_11v')
            arena.write_text(source + snapshot + confirmed, encoding='utf-8')
            report = reader.current()
            self.assertEqual(len(report.base), 29)
            self.assertEqual(report.exact_base, bundle + regular)
            official = regular + ('CARD_2', 'CARD_3', 'CARD_4', 'CARD_30')
            (folder / 'Decks.log').write_text(deck_row('Starting Arena Game With Deck', '21:16:03.0', official), encoding='utf-8')
            report = reader.current()
            self.assertEqual(report.exact_source, 'arena_saved')
            self.assertCountEqual(report.exact_base, official)

    def test_completed_choices_require_one_supported_bundle_and_conclusive_phase(self):
        cards, opening, regular, bundle, confirmed = choice_recovery_fixture()
        source = fresh_draft() + chosen('CARD_36', bundle[0], *regular)
        report = read_log_text(source + confirmed, 'sample')
        self.assertEqual(completed_draft_choices(report, opening, cards), bundle + regular)
        self.assertIsNone(completed_draft_choices(read_log_text(source, 'sample'), opening, cards))
        self.assertIsNone(completed_draft_choices(replace(report, redraft_at=1), opening, cards))
        self.assertIsNone(completed_draft_choices(replace(report, initial_picks=report.initial_picks[:-1]), opening, cards))
        self.assertIsNone(completed_draft_choices(replace(report, base=('CARD_30',)), opening, cards))
        self.assertIsNone(completed_draft_choices(replace(report, has_match_checkpoint=True), opening, cards))
        group = opening['legendary_group_stats'][0]
        for alternative in ({**group, 'unique_anchor': False}, {**group, 'patch': '37.0'},
                            {**group, 'card_ids': bundle[:-1] + ('UNKNOWN',)}):
            self.assertIsNone(completed_draft_choices(report, {**opening, 'legendary_group_stats': [alternative]}, cards))
        conflict = {**group, 'card_ids': bundle[:-1] + ('CARD_30',)}
        self.assertIsNone(completed_draft_choices(report, {**opening, 'legendary_group_stats': [group, conflict]}, cards))

    def test_raw_active_deck_rows_do_not_certify_a_partial_roster(self):
        report = read_log_text(draft_snapshot(dict.fromkeys(REDRAFT_BASE))
                               + 'D 21:16:00.0 SetDraftMode - ACTIVE_DRAFT_DECK\n', 'sample')
        tracker = DraftTracker()
        tracker.observe_log(report)
        self.assertEqual(tracker.expected_count, 30)
        self.assertEqual(len(tracker.deck), 29)
        self.assertFalse(tracker.complete)

    def test_draft_progress_can_resume_without_losing_duplicate_copies_or_pending_picks(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'draft.json'
            tracker = DraftTracker()
            initial = BASELINE + chosen('VAC_407')
            tracker.observe_log(read_log_text(initial, 'sample'))
            tracker.observe({'deck_count': 5})
            store = DraftResumeStore(path)
            self.assertTrue(store.save(tracker))
            self.assertFalse(store.save(tracker))

            tracker = DraftTracker()
            tracker.observe_log(read_log_text(initial + chosen('END_015'), 'sample'))
            self.assertTrue(DraftResumeStore(path).restore(tracker))
            self.assertEqual(tracker.verified_deck.count('VAC_407'), 2)
            self.assertEqual(tracker.pending_cards, ('END_015',))
            tracker.observe({'deck_count': 6})
            self.assertIn('END_015', tracker.verified_deck)

            for other in (initial.replace('Deck ID: 7', 'Deck ID: 8'), BASELINE + chosen('BE_555')):
                tracker = DraftTracker()
                tracker.observe_log(read_log_text(other, 'sample'))
                self.assertFalse(DraftResumeStore(path).restore(tracker))
                self.assertEqual(tracker.verified_deck, ())

    def test_one_remaining_pick_binds_full_roster_without_a_game_or_export(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'draft.json'
            initial = BASELINE + chosen(*(f'PICK_{identifier}' for identifier in range(25)))
            tracker = DraftTracker()
            tracker.observe_log(read_log_text(initial, 'sample'))
            tracker.observe({'deck_count': 29})
            self.assertTrue(DraftResumeStore(path).save(tracker))

            resumed = DraftTracker()
            resumed.observe_log(read_log_text(initial + chosen('VAC_407')
                                              + 'D 21:16:00.0 SetDraftMode - ACTIVE_DRAFT_DECK\n', 'sample'))
            self.assertTrue(DraftResumeStore(path).restore(resumed))
            self.assertEqual(len(resumed.verified_deck), 30)
            self.assertEqual(resumed.verified_deck.count('VAC_407'), 2)

    def test_settled_trailing_snapshot_is_read_on_second_poll(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Logs' / 'Hearthstone_2026_12_07_21_00_00'
            folder.mkdir(parents=True)
            (folder / 'Arena.log').write_text(BASELINE.split('D 21:13:58.0 SetDraftMode')[0], encoding='utf-8')
            reader = ArenaLogReader(temporary)
            self.assertIsNone(reader.current())
            self.assertEqual(len(reader.current().base), 4)
