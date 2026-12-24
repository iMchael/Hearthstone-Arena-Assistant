"""The release bulletin and the updater share one verified document."""
import base64
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import arena_announcements as news
import arena_update as update
from arena_update_controller import UpdateController


class Dialog:
    def __init__(self, root, *, on_close):
        self.on_close = on_close
        self.window = None
        self.calls = []

    def show(self, entries, current):
        self.window = True
        self.calls.append((entries, current))

    def close(self):
        self.window = None


class AnnouncementTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.root = Mock()
        self.root.winfo_viewable.return_value = True
        self.root.grab_current.return_value = None
        self.center = self.start()

    def start(self):
        center = news.AnnouncementCenter(self.root, self.home, dialog_type=Dialog)
        center.ready_at = 0
        return center

    def signed(self, **changes):
        # Use a temporary publisher, independent of the user's installation.
        if sys.platform == 'darwin' or sys.maxsize <= 2**32:
            from nacl.signing import SigningKey
            key = SigningKey.generate()
            public = bytes(key.verify_key)
            sign = lambda v: key.sign(v).signature
        else:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            key = Ed25519PrivateKey.generate()
            public, sign = key.public_key().public_bytes_raw(), key.sign
        self.enterContext(patch.object(update, 'PUBLIC_KEY', base64.b64encode(public).decode()))
        package = {'size': 100, 'sha256': 'e' * 64}
        data = dict(schema=1, repository=update.REPOSITORY, version='99.0.0', revision=1, notes='自动更新',
                    exe=package, windows_x86=package, art=package, macos_arm64=package, macos_x86_64=package,
                    announcements=[['99.0.0', '2030-02-10', ['第一条', '第二条']]])
        data.update(changes)
        raw = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
        return json.dumps(dict(data=data, signature=base64.b64encode(sign(raw)).decode())).encode()

    def test_readme_and_window_show_same_five_dated_releases(self):
        self.center.show()
        rows, current = self.center.dialog.calls[0]
        self.assertEqual((rows[0].version, current), (update.VERSION, update.display_version()))
        self.assertEqual(len(rows), 5)
        body = news.readme_section()
        self.assertTrue(body.startswith('## 更新公告\n'))
        self.assertEqual(body.count('\n- **'), len(rows))
        for row in rows:
            self.assertIn(row.date + ' · v' + row.version, body)
            self.assertTrue(all(text in body for text in row.points))

    def test_visible_idle_once_then_manual_reopen_even_offline(self):
        c = self.center
        c.tick(lambda: True)
        c.tick(lambda: False, allow=False)
        self.root.winfo_viewable.return_value = False
        c.tick(lambda: False)
        self.root.winfo_viewable.return_value = True
        self.root.grab_current.return_value = object()
        c.tick(lambda: False)
        self.assertFalse(c.open)
        self.root.grab_current.return_value = None
        c.tick(lambda: False)
        self.assertTrue(c.open)
        c.tick(lambda: True)
        self.assertFalse(c.open)
        for instance in (c, self.start()):
            instance.tick(lambda: False)
            self.assertFalse(instance.open)
            instance.show()
            instance.tick(lambda: True)
            self.assertTrue(instance.open)

    def test_verified_history_survives_restart_and_stale_cache_never_downgrades(self):
        c = self.center
        c.show()
        c.close()
        button = Mock()
        c.bind_button(button)
        verified = self.signed()
        c.receive(verified)
        self.assertTrue(c.unread)
        button.configure.assert_called_with(text='更新公告 · 新')
        offline = self.start()
        self.assertEqual(offline.entries[0].points, ('第一条', '第二条'))
        self.assertEqual(offline.entries[1], news.LOCAL[0])
        self.assertEqual(len(offline.entries), 5)
        offline.receive(self.signed(version='98.0.0', announcements=[['98.0.0', '2029-12-12', ['旧公告']]]))
        self.assertEqual(offline.entries[0].version, '99.0.0')
        self.assertEqual(offline.cache.read_bytes(), verified)

    def test_corruption_untrusted_and_unsigned_or_missing_summaries(self):
        c = self.center
        c.cache.write_bytes(b'broken')
        c.seen_path.write_text('null', encoding='utf8')
        self.assertTrue(self.start().unread)
        raw = self.signed()
        c.receive(raw.replace(b'2030-02-10', b'2030-02-11'))
        for rows in (None, [], [['99.0.0', '2030-02-30', ['x']]], [['98.0.0', '2030-02-10', ['x']]],
                     [['99.0.0', '2030-02-10', ['x' * 161]]], [['99.0.0', '2030-02-10', ['']]]):
            c.receive(self.signed(announcements=rows))
        self.assertEqual(c.entries, news.LOCAL)
        self.assertEqual(c.cache.read_bytes(), b'broken')

    def test_read_only_directory_still_allows_the_session(self):
        self.center.seen_path = self.home / 'missing' / 'file'
        with patch('arena_announcements.os.replace', side_effect=PermissionError):
            self.center.show()
        self.assertFalse(self.center.unread)
        self.assertEqual(list((self.home / 'missing').iterdir()), [])

    def test_hero_screen_without_logs_defers_until_offers_disappear(self):
        from arena_live import update_busy
        watcher = Mock()
        watcher.battle_active.is_set.return_value = watcher.draft_active.is_set.return_value = False
        frame = (None, None, {'stage': 'hero'})
        self.center.tick(lambda: update_busy(False, watcher, None, frame))
        self.assertFalse(self.center.open)
        self.center.tick(lambda: update_busy(False, watcher, None, None))
        self.assertTrue(self.center.open)

    def test_offer_waits_for_existing_window_and_exposes_new_release(self):
        ctrl = UpdateController(self.root, busy=lambda: False, quit_app=Mock(), dialog_type=Mock())
        with patch('arena_announcement_ui.AnnouncementDialog', Dialog):
            c = ctrl.enable_announcements(self.home)
        c.show()
        raw = self.signed()
        ctrl.events.put((ctrl.token, 'result', (update.verify_manifest(raw), raw, 100)))
        ctrl.tick()
        self.assertEqual(ctrl.state, 'pending')
        c.close()
        ctrl.tick()
        self.assertEqual(ctrl.state, 'offer')
        ctrl.dialog.on_announcements()
        self.assertEqual(c.dialog.calls[-1][0][0].version, '99.0.0')
        self.assertFalse(c.unread)
