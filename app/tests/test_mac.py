"""Offline Mac entry-point and game data checks. No game, camera or live access."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import arena_data
from arena_mac import MacApp, sidebar_box
from arena_mac_overlay import render_offers
from arena_mac_session import Session, create_log_config, discover_directory, game_directory, log_config_path
from test_arena_battle import position_fixture
from test_arena_log import BASELINE, chosen


class MacSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as cache:
            cls.snapshot = arena_data.load_data(Path(__file__).resolve().parents[1], cache_dir=Path(cache))

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.game = self.home / 'Applications/Hearthstone'
        self.folder = self.game / 'Logs/Hearthstone_2026_12_01_21_00_00'
        self.folder.mkdir(parents=True)
        self.arena = self.folder / 'Arena.log'
        self.offer = {'ids': ['VAC_415', 'VAC_407', 'VAC_410'],
                      'anchors': [(140, 240), (450, 240), (760, 240)]}

    def session(self):
        return Session(self.game, self.home, self.snapshot)

    def test_resolves_macos_game_application_log_and_session_paths(self):
        for chosen_path in (self.folder, self.folder.parent, self.game / 'Hearthstone.app', self.game):
            self.assertEqual(game_directory(chosen_path), self.game)
            self.assertEqual(discover_directory(self.home, str(chosen_path)), self.game)

    def test_log_configuration_is_explicit_and_never_overwrites(self):
        config = log_config_path(self.home)
        self.session().poll()
        self.assertFalse(config.exists())
        create_log_config(config)
        self.assertIn('[Power]', config.read_text(encoding='utf-8'))
        self.assertIn('[Arena]', config.read_text(encoding='utf-8'))
        config.write_text('[Custom]\n', encoding='utf-8')
        with self.assertRaises(FileExistsError):
            create_log_config(config)
        self.assertEqual(config.read_text(encoding='utf-8'), '[Custom]\n')

    def test_manual_enable_requests_permission_only_after_action(self):
        app = Mock(screen_enabled=False)
        with patch('arena_mac.request_capture_permission', return_value=False) as ask:
            with patch('arena_mac.messagebox.showinfo'):
                MacApp.enable_screen(app)
            self.assertFalse(app.screen_enabled)
            ask.assert_called_once_with()
        with patch('arena_mac.request_capture_permission', return_value=True):
            MacApp.enable_screen(app)
        self.assertTrue(app.screen_enabled)
        app.rescan.assert_called_once_with()

    def test_offers_only_after_opt_in_and_cleared_at_next_pick(self):
        self.arena.write_text(BASELINE, encoding='utf-8')
        session = self.session()
        view = session.poll()
        self.assertTrue(view.drafting)
        self.assertEqual((view.profession, view.deck['deck_count']), ('HUNTER', 4))
        request = view.scan_key, self.offer
        self.assertIsNone(session.poll(scan=request))
        result = session.poll(scan=request, capture=True)
        self.assertEqual(len(result.badges), 3)
        self.assertEqual(result.ids, tuple(self.offer['ids']))
        self.arena.write_text(BASELINE + chosen('VAC_415'), encoding='utf-8')
        updated = session.poll(scan=request, capture=True)
        self.assertFalse(updated.badges)
        self.assertNotEqual(updated.scan_key, result.scan_key)
        self.assertFalse(updated.ids)
        self.assertFalse(session.poll(capture=False).badges)

    def test_screen_only_offer_blocks_announcements_without_logs(self):
        app = MacApp.__new__(MacApp)
        session = self.session()
        app.view = session.poll(capture=True)
        self.assertFalse(MacApp.busy(app))
        app.view = session.poll(capture=True, scan=(app.view.scan_key, self.offer))
        self.assertFalse(app.view.drafting)
        self.assertTrue(app.view.badges)
        self.assertTrue(MacApp.busy(app))
        app.view = session.poll(capture=False)
        self.assertFalse(MacApp.busy(app))

    def test_scene_changes_invalidate_outstanding_ocr_and_update_battle_ledger(self):
        self.arena.write_text(BASELINE, encoding='utf-8')
        session = self.session()
        view = session.poll(capture=True)
        self.assertTrue(session.poll(capture=True, scan=(view.scan_key, self.offer)).badges)
        (self.folder / 'Power.log').write_text(''.join(position_fixture()) + 'D next line\n', encoding='utf-8')
        view = session.poll(capture=True, scan=(view.scan_key, self.offer))
        self.assertTrue(view.battle.active)
        self.assertFalse(view.can_scan)
        self.assertFalse(view.badges)
        self.assertEqual(view.ledger['turn'], 7)
        self.assertTrue(view.position['decision_ready'])
        self.assertTrue(session.plan(view)['summary'])
        self.assertNotIn('HIDDEN_RECORD', str(view.ledger))
        (self.folder / 'LoadingScreen.log').write_text(
            'D 22:13:58.0 LoadingScreen.OnSceneLoaded() - prevMode=GAMEPLAY currMode=HUB\n', encoding='utf-8')
        view = session.poll(capture=True)
        self.assertIsNone(view.battle)
        self.assertIsNone(view.ledger)
        self.assertIsNone(view.position)

    def test_badge_bounds_are_checked_before_rendering(self):
        marks = self.offer['anchors']
        values = [{'score': n, 'recommended': n == 82} for n in (82, 55, 46)]
        self.assertIsNone(render_offers((600, 340), marks, values))
        self.assertIsNone(render_offers((900, 440), marks[:2], values))
        (left, top), image = render_offers((900, 440), marks, values)
        self.assertGreaterEqual(left, 0)
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(left + image.width, 900)
        self.assertLessEqual(top + image.height, 440)
        self.assertEqual(image.mode, 'RGBA')

    def test_sidebar_uses_logical_coordinates_inside_and_outside_client(self):
        self.assertGreater(sidebar_box((0, 0, 950, 580), 1440)[0], 950)
        self.assertLess(sidebar_box((0, 0, 1440, 840), 1440)[2], 1440)


if __name__ == '__main__':
    unittest.main()
