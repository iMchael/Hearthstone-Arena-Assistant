from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from arena_history_export import export_history


def rows(sheet):
    return list(sheet.iter_rows(min_row=3, values_only=True))


class HistoryExportTests(unittest.TestCase):
    def test_exports_typed_history_local_decks_and_ordered_events_without_formulas(self):
        cards = {'B': {'name': '=1+1', 'cost': 0, 'type': 'SPELL'},
                 'D': {'name': 'https://example.invalid/', 'cost': 6, 'type': 'MINION'}}
        start = '2026-12-09T15:11:00+00:00'
        finished = {'run_id': 'round-a', 'mode': 'underground', 'status': 'completed', 'class_name': 'PALADIN',
                    'wins': 2, 'losses': 1, 'ties': 0, 'unknown_results': 1, 'started_at': start,
                    'deck': ['B', 'C'], 'final_deck': ['B', 'B', 'D'], 'review': {'summary': '=ROUNDUP(1.3,0)'},
                    'matches': [{'match_id': 'match-a', 'outcome': 'win', 'opponent_hero': 'HERO_11e',
                                 'started_at': start, 'deck_verified': True, 'deck': ['B', 'B', 'D'],
                                 'plays': [{'turn': 3, 'order': 2, 'side': 'opponent', 'card_id': 'D', 'origin': 'generated'},
                                           {'turn': 3, 'order': 1, 'side': 'own', 'card_id': 'B', 'origin': 'deck'}]}]}
        active = {'run_id': 'round-b', 'mode': 'arena', 'status': 'active', 'deck': ['D'], 'matches': []}
        with TemporaryDirectory() as directory:
            path = Path(directory) / '竞技场—12月.xlsx'
            self.assertEqual(export_history(path, (finished, active), cards=cards), path)
            opened = load_workbook(path)
            self.addCleanup(opened.close)
            self.assertEqual(opened.sheetnames, ['轮次总览', '套牌', '对局', '回合记录'])
            for sheet in opened:
                self.assertEqual(sheet.freeze_panes, 'B3')
                self.assertTrue(sheet.auto_filter.ref.startswith('A2:'))
            run_row = rows(opened['轮次总览'])[0]
            self.assertEqual(run_row[:5], ('round-a', '地下竞技场', '圣骑士', '已完成', datetime(2026, 12, 9, 23, 11)))
            self.assertAlmostEqual(run_row[10], 2 / 3)
            self.assertEqual(run_row[12], 3)
            self.assertEqual(opened['轮次总览']['N3'].data_type, 's')
            deck_rows = rows(opened['套牌'])
            self.assertIn(('round-a', '最终牌组', 0, '=1+1', 2, '法术', 'B'), deck_rows)
            self.assertEqual(deck_rows[-1], ('round-b', '当前牌组', 6, 'https://example.invalid/', 1, '随从', 'D'))
            self.assertIsNone(opened['套牌'].cell(len(deck_rows) + 2, 4).hyperlink)
            self.assertEqual(rows(opened['对局'])[0][5], '死亡骑士')
            timeline = rows(opened['回合记录'])
            self.assertEqual([row[8] for row in timeline], ['B', 'D'])
            self.assertEqual(timeline[0][3:8], (3, 1, '我方', '出牌', '=1+1'))
            self.assertNotIn('f', {cell.data_type for sheet in opened for line in sheet for cell in line})

    def test_failed_generation_leaves_previous_workbook_intact(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'current.xlsx'
            path.write_bytes(b'previous version')
            with patch('arena_history_export._write_history', side_effect=ValueError('invalid record')):
                with self.assertRaisesRegex(ValueError, 'invalid record'):
                    export_history(path, [])
            self.assertEqual(path.read_bytes(), b'previous version')
            self.assertEqual(list(path.parent.iterdir()), [path])
