from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_mulligan_history import MulliganHistory, ingest_mulligans
from test_arena_battle import lines, mulligan_fixture, rendered_mulligan


class MulliganHistoryTests(unittest.TestCase):
    def test_repeat_import_is_idempotent_and_grouped_by_mode_and_initiative(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'mulligans.sqlite3'
            store = MulliganHistory(path)
            first = {'decision_id': 'a' * 64, 'mode': 'arena', 'going_first': True,
                     'offered': ('A', 'A', 'B'), 'replaced': ('A',)}
            second = {'decision_id': 'b' * 64, 'mode': 'arena', 'going_first': False,
                      'offered': ('A', 'A', 'C', 'D'), 'replaced': ()}
            other = {**first, 'decision_id': 'c' * 64, 'mode': 'underground', 'replaced': ('B',)}
            no_offer = {**first, 'decision_id': 'd' * 64, 'replaced': ('B', 'B')}
            coin = {**first, 'decision_id': 'e' * 64, 'offered': ('TTN_COIN2', 'A', 'B')}
            self.assertEqual(store.merge([first, second, other, no_offer, coin]), 3)
            self.assertEqual(store.merge([first, second, other]), 0)
            data = MulliganHistory(path).stats()
            self.assertEqual(data[('arena', True)], {'A': (1, 2), 'B': (1, 1)})
            self.assertEqual(data[('arena', False)], {'A': (2, 2), 'C': (1, 1), 'D': (1, 1)})
            self.assertEqual(data[('underground', True)], {'A': (2, 2), 'B': (0, 1)})

    def test_reopened_database_keeps_log_rotated_mulligan_and_hashes_repeated_match(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'mulligans.sqlite3'
            store = MulliganHistory(path)
            logs = root / 'Logs'
            source = mulligan_fixture() + rendered_mulligan(28, 1, 'FIRST', 2)
            source += rendered_mulligan(12, 1, 'SECOND', 4) + rendered_mulligan(22, 1, 'THIRD', 2)
            source += lines('id=1 ChoiceType=MULLIGAN', stream='GameState.SendChoices()')
            source += lines('id=1 Player=First EntitiesCount=0', stream='GameState.DebugPrintEntitiesChosen()')
            folders = [logs / 'Hearthstone_2026_12_07_21_00_00', logs / 'Hearthstone_2026_12_07_21_01_00']
            for folder in folders:
                folder.mkdir(parents=True)
                (folder / 'Power.log').write_text(source, encoding='utf-8')
            now = datetime(2026, 12, 8)
            observations = ingest_mulligans(root, now=now)
            self.assertEqual(len(observations), 1)
            self.assertEqual(store.merge(observations), 1)
            for folder in folders:
                (folder / 'Power.log').unlink()
            self.assertEqual(ingest_mulligans(root, now=now), [])
            self.assertEqual(MulliganHistory(path).stats()[('arena', True)]['FIRST'], (1, 1))
