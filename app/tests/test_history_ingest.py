from base64 import b64encode
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_history_ingest import ingest_history


CARD_DB = [{'id': 'CARD_A', 'dbf_id': 10}, {'id': 'CARD_B', 'dbf_id': 20}]
NOW = datetime(2026, 12, 8, 12)


def power(at, body, method='DebugPrintPower'):
    return f'D {at} GameState.{method}() - {body}\n'


def entry(at, body):
    return f'D {at} {body}\n'


def deck(at, run_id, first_amount=29, action='Starting Arena Game With Deck', *, valid=True):
    # Deckstring v1, one hero, no singles or doubles, two counted card entries.
    if first_amount == 29:
        raw = bytes([0, 1, 1, 1, 5, 1, 20, 0, 1, 10, 29])
    else:
        raw = bytes([0, 1, 1, 1, 5, 0, 1, 20, 1, 10, first_amount])
    code = b64encode(raw).decode() if valid else 'invalid-invalid-deckstring'
    return ''.join(entry(at, line) for line in (f'{action}:', '###', f'# Deck ID: {run_id}', code))


def match(start='23:58:10.0', finish='00:03:30.0', *, seed=2412,
          mode='GT_UNDERGROUND_ARENA', result=('WON', 'LOST'), known_local=True, with_plays=True,
          local_hero=None):
    lines = [power(start, 'CREATE_GAME'), power(start, 'GameEntity EntityID=1'),
             power(start, f'tag=GAME_SEED value={seed}'), power(start, f'GameType={mode}', 'DebugPrintGame'),
             power(start, 'PlayerID=1, PlayerName=TEST_PRIVATE_LOCAL', 'DebugPrintGame'),
             power(start, 'PlayerID=2, PlayerName=TEST_PRIVATE_OPPONENT', 'DebugPrintGame')]
    if local_hero:
        ref = f'[entityName=Hero id=36 zone=PLAY zonePos=0 cardId={local_hero} player=1]'
        lines.extend([power(start, 'Player EntityID=2 PlayerID=1'), power(start, 'tag=HERO_ENTITY value=36'),
                      power(start, f'SHOW_ENTITY - Updating Entity={ref} CardID={local_hero}'),
                      power(start, 'tag=CARDTYPE value=HERO')])
    own = '[entityName=Test id=12 zone=HAND zonePos=3 cardId=CARD_A player=1]'
    other = '[entityName=Test id=22 zone=HAND zonePos=3 cardId=CARD_B player=2]'
    if known_local:
        lines.extend([power(start, 'ChoiceType=MULLIGAN', 'SendChoices'),
                      power(start, 'm_chosenEntities[0]=' + own, 'SendChoices')])
    if with_plays:
        lines.append(power(start, 'TAG_CHANGE Entity=GameEntity tag=TURN value=2'))
        for ref in (own, other, own):
            lines.extend([power(start, f'BLOCK_START BlockType=PLAY Entity={ref} EffectIndex=0 Target=0'),
                          power(start, 'BLOCK_END')])
    if finish:
        lines.extend([power(finish, f'TAG_CHANGE Entity=TEST_PRIVATE_LOCAL tag=PLAYSTATE value={result[0]}'),
                      power(finish, f'TAG_CHANGE Entity=TEST_PRIVATE_OPPONENT tag=PLAYSTATE value={result[1]}'),
                      power(finish, 'TAG_CHANGE Entity=GameEntity tag=STEP value=FINAL_GAMEOVER')])
    return ''.join(lines)


class ArenaHistoryIngestTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def logs(self, name, *, power_log='', decks='', arena=''):
        folder = self.root / 'Logs' / ('Hearthstone_' + name)
        folder.mkdir(parents=True)
        for filename, data in [('Power.log', power_log), ('Decks.log', decks), ('Arena.log', arena)]:
            (folder / filename).write_text(data, encoding='utf-8')

    def collect(self):
        return ingest_history(self.root, CARD_DB, now=NOW)

    def test_exact_timed_join_outcome_readonly_order_and_midnight(self):
        arena = entry('23:50:00.0', 'DraftManager.OnBegin - Got new draft deck with ID: 6')
        arena += entry('23:50:01.0', 'DraftManager.OnChosen(): hero=HERO_05')
        arena += entry('23:56:00.0', 'SetDraftMode - ACTIVE_DRAFT_DECK')
        arena += entry('00:04:00.0', 'SetDraftMode - NO_ACTIVE_DRAFT')
        self.logs('2026_12_07_23_45_00', power_log=match(), decks=deck('23:58:06.0', 6), arena=arena)
        run, = self.collect()
        item, = run['matches']
        self.assertEqual(run['run_id'], '6')
        self.assertEqual((run['status'], run['wins'], run['losses']), ('active', 1, 0))
        self.assertEqual(run['hero_card'], 'HERO_05')
        self.assertEqual((run['class_name'], item['class_name']), ('HUNTER', 'HUNTER'))
        self.assertEqual(run['deck_snapshots'][0]['phase'], 'initial')
        self.assertTrue(item['deck_verified'])
        self.assertEqual(item['deck'].count('CARD_A'), 29)
        self.assertEqual(item['deck'].count('CARD_B'), 1)
        self.assertTrue(item['started_at'].startswith('2026-12-07T23:58:10'))
        self.assertTrue(item['ended_at'].startswith('2026-12-08T00:03:30'))
        self.assertEqual([(p['side'], p['card_id'], p['order']) for p in item['plays']],
                         [('own', 'CARD_A', 1), ('opponent', 'CARD_B', 2), ('own', 'CARD_A', 3)])
        self.assertNotIn('TEST_PRIVATE_', json.dumps(run))

    def test_two_starts_within_join_window_are_ambiguous(self):
        self.logs('2026_12_07_23_45_00', power_log=match(),
                  decks=deck('23:58:05.0', 7) + deck('23:58:06.0', 8))
        run, = self.collect()
        self.assertTrue(run['run_id'].startswith('unlinked:'))
        self.assertEqual(run['status'], 'partial')
        item, = run['matches']
        self.assertEqual(item['outcome'], 'win')
        self.assertIsNone(item['deck'])

    def test_non_arena_power_creation_prevents_consuming_stale_deck(self):
        log = match('23:58:07.0', None, mode='GT_RANKED', seed=99, with_plays=False) + match()
        self.logs('2026_12_07_23_45_00', power_log=log, decks=deck('23:58:06.0', 8))
        run, = self.collect()
        self.assertTrue(run['run_id'].startswith('unlinked:'))
        self.assertEqual(len(run['matches']), 1)

    def test_cross_session_reconnect_does_not_duplicate_match_or_cards(self):
        self.logs('2026_12_07_23_45_00', power_log=match(finish=None), decks=deck('23:58:06.0', 9))
        self.logs('2026_12_08_00_00_00', power_log=match('00:01:00.0', with_plays=False, known_local=False))
        run, = self.collect()
        item, = run['matches']
        self.assertEqual(run['run_id'], '9')
        self.assertEqual(item['outcome'], 'win')
        self.assertEqual(len(item['plays']), 3)
        self.assertTrue(item['started_at'].startswith('2026-12-07T23:58:10'))

    def test_outcome_does_not_infer_local_identity_from_player_names(self):
        self.logs('2026_12_07_23_45_00', power_log=match(known_local=False),
                  decks=deck('23:58:06.0', 8, valid=False))
        run, = self.collect()
        item, = run['matches']
        self.assertEqual(run['run_id'], '8')
        self.assertEqual(item['outcome'], None)
        self.assertFalse(item['deck_verified'])
        self.assertEqual({p['side'] for p in item['plays']}, {'unknown'})

    def test_explicit_draft_wins_over_later_header_and_changed_match_hero(self):
        arena = entry('23:50:00.0', 'DraftManager.OnBegin - Got new draft deck with ID: 6')
        arena += entry('23:50:01.0', 'DraftManager.OnChosen(): hero=HERO_05ba')
        arena += entry('23:55:00.0', 'DraftManager.OnChoicesAndContents - Draft Deck ID: 6, Hero Card = HERO_08')
        arena += entry('23:56:00.0', 'SetDraftMode - ACTIVE_DRAFT_DECK')
        self.logs('2026_12_07_23_45_00', power_log=match(local_hero='HERO_04'), decks=deck('23:58:06.0', 6), arena=arena)
        run, = self.collect()
        item, = run['matches']
        self.assertEqual((run['hero_card'], run['class_name']), ('HERO_05ba', 'HUNTER'))
        self.assertEqual((item['local_hero'], item['class_name']), ('HERO_04', 'HUNTER'))

    def test_match_portrait_recovers_class_even_without_a_draft_header(self):
        self.logs('2026_12_07_23_45_00', power_log=match(local_hero='HERO_11s_Scarlet_hls'), decks=deck('23:58:06.0', 6))
        run, = self.collect()
        self.assertEqual((run['class_name'], run['matches'][0]['class_name']), ('DEATHKNIGHT', 'DEATHKNIGHT'))

    def test_conflicting_portraits_have_per_match_classes_without_a_run_guess(self):
        first = match(finish='23:59:00.0', local_hero='HERO_09ar')
        second = match(start='00:04:00.0', finish='00:10:30.0', seed=22, local_hero='HERO_02')
        decks = deck('23:58:06.0', 6) + deck('00:03:56.0', 6)
        self.logs('2026_12_07_23_45_00', power_log=first + second, decks=decks)
        run, = self.collect()
        self.assertIsNone(run['class_name'])
        self.assertEqual([item['class_name'] for item in run['matches']], ['PRIEST', 'SHAMAN'])

    def test_non_portrait_battle_hero_does_not_establish_original_class(self):
        self.logs('2026_12_07_23_45_00', power_log=match(local_hero='AV_205'), decks=deck('23:58:06.0', 6))
        run, = self.collect()
        self.assertIsNone(run['class_name'])
        self.assertIsNone(run['matches'][0]['class_name'])

    def test_redraft_uses_same_run_after_saved_edit_and_does_not_treat_preview_as_offer(self):
        arena = entry('23:50:00.0', 'DraftManager.OnBegin - Got new draft deck with ID: 22')
        arena += entry('23:55:00.0', 'SetDraftMode - ACTIVE_DRAFT_DECK')
        arena += entry('00:04:00.0', 'SetDraftMode - REDRAFTING')
        arena += entry('00:04:04.0', 'DraftManager.OnRedraftBegin - Got new redraft deck with ID: 99')
        arena += ''.join(entry(f'00:04:1{ix}.0', f'Client chooses: Test ({card})')
                         for ix, card in enumerate(('CARD_B', 'CARD_A', 'CARD_A', 'CARD_B', 'CARD_A')))
        arena += entry('00:04:17.0', 'SetDraftMode - ACTIVE_DRAFT_DECK')
        arena += entry('00:16:00.0', 'SetDraftMode - IN_REWARDS')
        self.logs('2026_12_07_23_45_00', power_log=match(), arena=arena,
                  decks=deck('23:58:06.0', 22) + deck('00:06:00.0', 22, 28, 'Finished Editing Deck'))
        run, = self.collect()
        self.assertEqual(run['run_id'], '22')
        self.assertEqual(run['status'], 'ended')
        self.assertEqual([snapshot['phase'] for snapshot in run['deck_snapshots']], ['initial', 'redraft'])
        self.assertEqual(run['final_deck'].count('CARD_B'), 2)
        self.assertEqual([pick['card_id'] for pick in run['picks']],
                         ['CARD_B', 'CARD_A', 'CARD_A', 'CARD_B', 'CARD_A'])
        self.assertTrue(all('ids' not in pick and pick['stage'] == 'redraft' for pick in run['picks']))
