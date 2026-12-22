"""Offline tests. All signed test data uses a fresh, process-local publisher."""

import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, call, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import arena_update as update


OLD = b'old program'
NEW = b'MZ' + b'x' * update.CHUNK
ART = b'example art'


def artifact(content):
    return {'size': len(content), 'sha256': hashlib.sha256(content).hexdigest()}


class UpdateCoreTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.enterContext(patch.multiple(update, PUBLIC_KEY=public, VERSION='3.9.2', REVISION=3))
        self.data = dict(repository=update.REPOSITORY, schema=1, version='3.10.0', revision=1,
                         notes='测试更新', exe=artifact(NEW), art=artifact(ART))
        self.raw = self.sign()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.exe = self.root / 'ArenaDraftCompanion-3.9.2.exe'
        self.exe.write_bytes(OLD)
        self.art = self.root / 'data' / update.ART
        self.cancel = Event()
        self.progress = Mock()
        self.enterContext(patch.object(update.shutil, 'disk_usage', return_value=Mock(free=2**31)))
        self.enterContext(patch.object(update.subprocess, 'Popen', side_effect=AssertionError('real process')))
        self.open = self.enterContext(patch.object(update, '_open', side_effect=AssertionError('unexpected request')))

    def sign(self, **changes):
        data = {**self.data, **changes}
        payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        signature = base64.b64encode(self.key.sign(payload)).decode()
        return json.dumps({'signature': signature, 'data': data}, indent=2).encode()

    def prepare(self):
        return update.prepare(self.exe, self.raw, self.cancel, self.progress)

    def assert_unchanged(self):
        self.assertEqual(self.exe.read_bytes(), OLD)
        self.assertFalse(self.art.exists())
        self.assertEqual(list(self.root.glob('.arena-update-*')), [])

    def test_version_comparison_uses_numeric_components_and_revision(self):
        self.assertEqual(update.verify_manifest(self.raw), self.data)
        for version, revision, expected in [('3.10.0', 1, True), ('4.0.0', 1, True),
                                            ('3.9.2', 4, True), ('3.9.2', 3, False),
                                            ('3.9.2', 2, False), ('3.9.1', 9999, False)]:
            with self.subTest(version=version, revision=revision):
                self.assertEqual(update.newer(dict(version=version, revision=revision)), expected)

    def test_invalid_signature_tampering_and_oversized_feed(self):
        forged = self.raw.replace(b'3.10.0', b'3.11.0')
        self.key = Ed25519PrivateKey.generate()
        for raw in (forged, self.sign(), b'{}', b'\xff', self.raw + b' ' * update.FEED_LIMIT):
            with self.assertRaises(update.UpdateError):
                update.verify_manifest(raw)

    def test_valid_signature_cannot_override_manifest_constraints(self):
        for changes in [dict(repository='other/project'), dict(schema=True), dict(schema=2), dict(version='../4.0.0'),
                        dict(version='03.9.0'), dict(revision=True), dict(revision=10000),
                        dict(notes=''), dict(notes='  '), dict(notes='a' * 1001),
                        dict(exe={**self.data['exe'], 'size': 512 * 1024**2 + 1}),
                        dict(art={**self.data['art'], 'size': 0}),
                        dict(exe={**self.data['exe'], 'sha256': 'z' * 64})]:
            with self.subTest(fields=list(changes)), self.assertRaises(update.UpdateError):
                update.verify_manifest(self.sign(**changes))

    def test_unavailable_feed_retries_api_but_invalid_signature_fails_closed(self):
        self.open.side_effect = [TimeoutError(), io.BytesIO(self.raw)]
        self.assertEqual(update.check(), (self.data, self.raw))
        self.assertEqual([c.args[0] for c in self.open.call_args_list], [update.FEED, update.API_FEED])
        self.open.side_effect = [io.BytesIO(self.raw.replace(b'3.10.0', b'3.11.0'))]
        with self.assertRaises(update.UpdateError):
            update.check()
        self.open.side_effect = OSError('offline')
        with self.assertRaises(update.UpdateError):
            update.check()

    def test_disallowed_download_hosts_and_transport(self):
        for url in ('http://github.com/file', 'https://github.com.example.org/file',
                    'https://github.com@other.org/file', 'file:///tmp/x', 'https://other.org@github.com/'):
            with self.subTest(url=url), self.assertRaises(update.UpdateError):
                update._trusted(url)

    def test_lfs_fallback_requests_signed_oid_and_skips_unchanged_art(self):
        self.art.parent.mkdir()
        self.art.write_bytes(ART)
        url = 'https://objects.githubusercontent.com/content'
        oid = self.data['exe']['sha256']
        batch = {'objects': [{'oid': oid, 'actions': {'download': {'href': url}}}]}
        self.open.side_effect = [OSError(), io.BytesIO(json.dumps(batch).encode()), io.BytesIO(NEW)]
        stage = self.prepare()
        self.assertEqual([c.args[0] for c in self.open.call_args_list],
                         [update.MEDIA + 'ArenaDraftCompanion-3.10.0.exe', update.BATCH, url])
        request = json.loads(self.open.call_args_list[1].kwargs['post'])
        self.assertEqual(request['objects'], [{'oid': oid, 'size': len(NEW)}])
        self.progress.assert_called_with(len(NEW), len(NEW))
        self.assertFalse((stage / update.ART).exists())
        self.assertEqual((stage / 'new.exe').read_bytes(), NEW)
        self.assertEqual((stage / 'worker.exe').read_bytes(), OLD)
        self.assertEqual(self.exe.read_bytes(), OLD)

    def test_corrupt_truncated_and_oversized_payloads_never_reach_installation(self):
        for payload in (b'!' + NEW[1:], NEW[:-1], NEW + b'!', b''):
            self.open.side_effect = [io.BytesIO(payload), OSError()]
            with self.subTest(size=len(payload)), self.assertRaises(update.UpdateError):
                self.prepare()
            self.assert_unchanged()
        self.open.side_effect = [io.BytesIO(NEW), io.BytesIO(b'bad art'), OSError()]
        with self.assertRaises(update.UpdateError):
            self.prepare()
        self.assert_unchanged()

    def test_cancel_during_stream_removes_only_staged_files(self):
        self.open.side_effect = [io.BytesIO(NEW)]
        self.progress.side_effect = lambda *_: self.cancel.set()
        with self.assertRaises(update.Cancelled):
            self.prepare()
        self.assertEqual(self.open.call_count, 1)
        self.progress.assert_called_once_with(update.CHUNK, len(NEW) + len(ART))
        self.assert_unchanged()

    def test_equal_version_and_low_disk_space_block_download(self):
        with self.assertRaises(update.UpdateError):
            update.prepare(self.exe, self.sign(version='3.9.2', revision=3), self.cancel, self.progress)
        update.shutil.disk_usage.return_value.free = 0
        with self.assertRaises(update.UpdateError):
            self.prepare()
        self.open.assert_not_called()
        self.assert_unchanged()

    def staged(self, previous_art=b'old art'):
        if previous_art is not None:
            self.art.parent.mkdir()
            self.art.write_bytes(previous_art)
        self.open.side_effect = [io.BytesIO(NEW), io.BytesIO(ART)]
        stage = self.prepare()
        total = len(NEW) + len(ART)
        self.progress.assert_called_with(total, total)
        return stage

    def test_swap_replaces_program_and_art_preserving_entrypoint_and_settings(self):
        settings = self.root / 'settings.json'
        settings.write_bytes(b'unrelated')
        stage = self.staged()

        def started(exe, hidden, resume):
            self.assertEqual(exe, self.exe)
            self.assertTrue(hidden)
            self.assertEqual(resume, stage)
            self.assertEqual(exe.read_bytes(), NEW)
            self.assertEqual(self.art.read_bytes(), ART)
            (stage / 'started').touch()

        with patch.object(update, '_restart', side_effect=started):
            self.assertTrue(update._swap(stage, self.exe, True))
        self.assertEqual((stage / 'prior-art').read_bytes(), b'old art')
        self.assertEqual((stage / 'worker.exe').read_bytes(), OLD)
        update.cleanup(stage)
        self.assertFalse(stage.exists())
        self.assertEqual(settings.read_bytes(), b'unrelated')

    def test_failed_start_restores_both_files_and_restarts_original(self):
        stage = self.staged()
        failed_child = Mock()
        failed_child.poll.return_value = 1
        with patch.object(update, '_restart', return_value=failed_child) as restart:
            with self.assertRaises(update.UpdateError):
                update._swap(stage, self.exe, False)
        self.assertEqual(restart.call_args_list, [call(self.exe, False, stage), call(self.exe, False)])
        self.assertEqual(self.exe.read_bytes(), OLD)
        self.assertEqual(self.art.read_bytes(), b'old art')

    def test_launch_error_removes_newly_installed_art_when_none_previously_existed(self):
        stage = self.staged(None)
        with patch.object(update, '_restart', side_effect=[OSError(), None]):
            with self.assertRaises(update.UpdateError):
                update._swap(stage, self.exe, False)
        self.assertEqual(self.exe.read_bytes(), OLD)
        self.assertFalse(self.art.exists())

    def test_failed_art_replace_recovers_saved_art_and_original_exe(self):
        stage = self.staged()
        replace = update._replace

        def blocked(source, dest):
            if source == stage / update.ART:
                raise PermissionError()
            replace(source, dest)

        with patch.object(update, '_replace', side_effect=blocked), patch.object(update, '_restart') as restart:
            with self.assertRaises(update.UpdateError):
                update._swap(stage, self.exe, True)
        restart.assert_called_once_with(self.exe, True)
        self.assertEqual(self.exe.read_bytes(), OLD)
        self.assertEqual(self.art.read_bytes(), b'old art')

    def test_worker_rejects_unsafe_target_and_tampered_stage(self):
        stage = self.staged()

        def changed_during_handoff(_):
            self.assertTrue((stage / 'armed').is_file())
            (stage / 'new.exe').write_bytes(b'!' + NEW[1:])
            (stage / 'go').touch()

        with patch.object(update.sys, 'frozen', True, create=True), \
                patch.object(update.sys, 'executable', str(stage / 'worker.exe')), \
                patch.object(update.time, 'sleep', side_effect=changed_during_handoff), \
                patch.object(update, '_swap') as swap:
            for target in ('../' + self.exe.name, 'other.exe'):
                self.assertEqual(update.run_worker(target, False), 2)
            (stage / 'new.exe').write_bytes(b'!' + NEW[1:])
            self.assertEqual(update.run_worker(self.exe.name, False), 2)
            self.assertFalse((stage / 'armed').exists())
            (stage / 'new.exe').write_bytes(NEW)
            with self.assertRaises(update.UpdateError):
                update.run_worker(self.exe.name, False)
        swap.assert_not_called()
        self.assertEqual(self.exe.read_bytes(), OLD)

    def test_cleanup_never_recurses_or_touches_unrelated_directories(self):
        for name in ('release', '.arena-update-x', '.arena-update-12345678'):
            stage = self.root / name
            stage.mkdir()
            (stage / 'worker.exe').write_bytes(OLD)
            keep = stage / 'player-data'
            keep.mkdir()
            (keep / 'new.exe').write_bytes(NEW)
            update.cleanup(stage)
            self.assertEqual((stage / 'worker.exe').exists(), name != '.arena-update-12345678')
            self.assertEqual((keep / 'new.exe').read_bytes(), NEW)
        self.assertEqual(self.exe.read_bytes(), OLD)
