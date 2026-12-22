"""Signed package routing and macOS download behavior without installing an application."""

import base64
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import arena_update as update
import arena_mac_update as mac


class PackageRouting(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        key = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.enterContext(patch.multiple(update, PUBLIC_KEY=key, VERSION='3.24.0'))
        self.data = dict(repository=update.REPOSITORY, schema=1, version='3.25.0', revision=1, notes='多平台测试')
        for k in ('exe', 'windows_x86', 'macos_arm64', 'macos_x86_64', 'art'):
            self.data[k] = dict(size=len(k), sha256=hashlib.sha256(k.encode()).hexdigest())
        self.raw = self.sign()

    def sign(self):
        encoded = json.dumps(self.data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        return json.dumps(dict(data=self.data, signature=base64.b64encode(self.key.sign(encoded)).decode())).encode()

    def test_same_manifest_selects_only_matching_target(self):
        for key, suffix in (('exe', '.exe'), ('windows_x86', '-x86.exe'),
                            ('macos_arm64', '-macos-arm64.zip'), ('macos_x86_64', '-macos-x86_64.zip')):
            with self.subTest(key=key), patch.object(update, 'target', return_value=key):
                chosen = update.verify_manifest(self.raw)
                self.assertEqual(chosen['exe'], self.data[key])
                self.assertEqual(update.binary_name(chosen['version']), 'ArenaDraftCompanion-3.25.0' + suffix)

    def test_x86_interpreter_and_native_macs(self):
        with patch.object(update.sys, 'platform', 'win32'), patch.object(update.sys, 'maxsize', 2**31-1):
            self.assertEqual(update.target(), 'windows_x86')
        for machine in ('arm64', 'x86_64'):
            with patch.object(update.sys, 'platform', 'darwin'), patch.object(update.platform, 'machine', return_value=machine):
                self.assertEqual(update.target(), 'macos_' + machine)

    def test_unavailable_or_tampered_package_is_not_replaced_with_x64(self):
        del self.data['windows_x86']
        with patch.object(update, 'target', return_value='windows_x86'), self.assertRaises(update.UpdateError):
            update.verify_manifest(self.sign())
        with self.assertRaises(update.UpdateError):
            update.verify_manifest(self.raw.replace(b'macos_arm64', b'macos_arm65'))

    def test_x86_installer_chooses_x86_program(self):
        with TemporaryDirectory() as temp, patch.object(update, 'target', return_value='windows_x86'):
            path = Path(temp) / 'ArenaDraftCompanion-3.24.0-x86.exe'
            path.write_bytes(b'old')
            (path.parent / 'data').mkdir()
            (path.parent / 'data' / update.ART).write_bytes(b'art')
            with patch.object(update, '_open', return_value=io.BytesIO(b'windows_x86')) as opened:
                stage = update.prepare(path, self.raw, Event(), lambda *_: None)
            self.assertEqual((stage / 'new.exe').read_bytes(), b'windows_x86')
            opened.assert_called_once_with(update.MEDIA + 'ArenaDraftCompanion-3.25.0-x86.exe')
            update.cleanup(stage)

    def test_mac_download_is_verified_and_never_overwrites_existing_package(self):
        with TemporaryDirectory() as temp, patch.object(update, 'target', return_value='macos_arm64'):
            folder = Path(temp)
            existing = folder / update.binary_name('3.25.0')
            existing.write_bytes(b'existing')
            with patch.object(update, '_open', return_value=io.BytesIO(b'macos_arm64')) as opened:
                output = mac.download_package(self.raw, Event(), lambda *_: None, folder)
            opened.assert_called_once_with(update.MEDIA + existing.name)
            self.assertEqual(output.read_bytes(), b'macos_arm64')
            self.assertEqual(existing.read_bytes(), b'existing')
            self.assertNotEqual(existing, output)

    def test_mac_cancel_never_launches_helper(self):
        with TemporaryDirectory() as temp, patch.object(update, 'target', return_value='macos_x86_64'):
            cancel = Event()
            cancel.set()
            with self.assertRaises(update.Cancelled), patch.object(update, '_open', side_effect=AssertionError):
                mac.download_package(self.raw, cancel, lambda *_: None, Path(temp))
            self.assertFalse(list(Path(temp).iterdir()))
