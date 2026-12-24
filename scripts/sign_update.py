"""Sign the four staged application packages using the Windows publisher account."""

import argparse
import ast
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import struct
import tempfile
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class _Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]


def _dpapi(value: bytes, *, protect: bool) -> bytes:
    """Use current-user DPAPI, with neither a password prompt nor machine scope."""
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    blob_ptr = ctypes.POINTER(_Blob)
    fn.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, blob_ptr]
    fn.restype = wintypes.BOOL
    free = ctypes.WinDLL('kernel32', use_last_error=True).LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(value)
    src = _Blob(len(value), ctypes.addressof(buf))
    dst = _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN
        if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.memset(src.data, 0, src.size)
        if dst.data:
            ctypes.memset(dst.data, 0, dst.size)
            free(dst.data)


def _publisher_key(init: bool) -> Ed25519PrivateKey:
    if os.name != 'nt':
        raise SystemExit('Signing requires the Windows publisher account.')
    path = Path(os.environ['LOCALAPPDATA']) / 'ArenaDraftCompanionPublisher' / 'updates-ed25519.dpapi'
    if init and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        wrapped = _dpapi(key.private_bytes_raw(), protect=True)
        if _dpapi(wrapped, protect=False) != key.private_bytes_raw():
            raise SystemExit('Could not verify DPAPI key storage.')
        with path.open('xb') as out:
            out.write(wrapped)
    if not path.is_file():
        raise SystemExit('Missing publisher key. Restore it under the original Windows account.')
    return Ed25519PrivateKey.from_private_bytes(_dpapi(path.read_bytes(), protect=False))


def _base64(value: bytes) -> str:
    return base64.b64encode(value).decode('ascii')


def _release_info(path: Path) -> tuple[str, int, str]:
    values = {}
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            name = node.target
        else:
            continue
        if isinstance(name, ast.Name) and name.id in ('VERSION', 'REVISION', 'PUBLIC_KEY'):
            if name.id in values:
                raise SystemExit('Duplicate update constant.')
            values[name.id] = ast.literal_eval(node.value)
    version = values.get('VERSION')
    revision = values.get('REVISION')
    part = r'(?:0|[1-9][0-9]{0,3})'
    if not isinstance(version, str) or not re.fullmatch(rf'{part}\.{part}\.{part}', version):
        raise SystemExit('Invalid VERSION.')
    if type(revision) is not int or not 1 <= revision <= 9999:
        raise SystemExit('Invalid REVISION.')
    return version, revision, values.get('PUBLIC_KEY', '')


def _artifact(path: Path, magic: bytes, max_mib: int) -> dict:
    with path.open('rb') as stream:
        if stream.read(len(magic)) != magic:
            raise SystemExit(f'Invalid artifact or unexpanded LFS pointer: {path.name}')
        stream.seek(0)
        size = os.fstat(stream.fileno()).st_size
        if size > max_mib * 1024 * 1024:
            raise SystemExit(f'Artifact larger than {max_mib} MiB: {path.name}')
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'size': size, 'sha256': digest}


def _windows(path: Path, machine: int):
    with path.open('rb') as f:
        f.seek(60)
        f.seek(struct.unpack('<I', f.read(4))[0])
        if f.read(6) != b'PE\x00\x00' + struct.pack('<H', machine):
            raise SystemExit(f'Unexpected Windows CPU: {path.name}')
    return _artifact(path, b'MZ', 512)


def _mac(path: Path, version: str, cpu: int):
    prefix = 'ArenaDraftCompanion.app/Contents/'
    with zipfile.ZipFile(path) as z:
        meta = plistlib.loads(z.read(prefix + 'Info.plist'))
        if meta.get('CFBundleShortVersionString') != version or meta.get('CFBundleExecutable') != 'ArenaDraftCompanion':
            raise SystemExit(f'Unexpected Mac bundle version: {path.name}')
        with z.open(prefix + 'MacOS/ArenaDraftCompanion') as exe:
            if exe.read(8) != struct.pack('<II', 0xfeedfacf, cpu):
                raise SystemExit(f'Unexpected Mac CPU: {path.name}')
    return _artifact(path, b'PK\x03\x04', 1024)


def sign(root: Path, notes: str, key: Ed25519PrivateKey) -> None:
    if not notes.strip() or len(notes) > 1000:
        raise SystemExit('Release notes must contain 1 to 1000 characters.')
    version, revision, pinned = _release_info(root / 'app' / 'arena_update.py')
    if pinned != _base64(key.public_key().public_bytes_raw()):
        raise SystemExit('Publisher key does not match the pinned update key.')
    release = root / 'release'
    data = {
        'schema': 1,
        'repository': 'iMchael/Hearthstone-Arena-Assistant',
        'version': version,
        'revision': revision,
        'notes': notes,
        'exe': _windows(release / f'ArenaDraftCompanion-{version}.exe', 0x8664),
        'windows_x86': _windows(release / f'ArenaDraftCompanion-{version}-x86.exe', 0x014c),
        'macos_arm64': _mac(release / f'ArenaDraftCompanion-{version}-macos-arm64.zip', version, 0x0100000c),
        'macos_x86_64': _mac(release / f'ArenaDraftCompanion-{version}-macos-x86_64.zip', version, 0x01000007),
        'art': _artifact(release / 'data' / 'card-art.sqlite3', b'SQLite format 3\x00', 1024),
    }
    # Read only the release literal. Never import the staged app into the signing process.
    source = root / 'app' / 'arena_announcements.py'
    if source.is_file():
        tree = ast.parse(source.read_text(encoding='utf-8-sig'))
        values = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == 'BULLETINS' for t in node.targets)]
        if len(values) != 1 or not values[0] or values[0][0][0] != version:
            raise SystemExit('Update the announcement list before signing this release.')
        data['announcements'] = values[0]
    payload = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    signature = key.sign(payload)
    key.public_key().verify(signature, payload)
    document = {'data': data, 'signature': _base64(signature)}
    raw = (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    if len(raw) > 16384:
        raise SystemExit('Signed update feed exceeds the client size limit.')
    out = tempfile.NamedTemporaryFile(dir=release, prefix='.update-', delete=False)
    temporary = Path(out.name)
    try:
        with out:
            out.write(raw)
        temporary.replace(release / 'update.json')
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--init-key', action='store_true', help='Create once and print only the public key.')
    parser.add_argument('distribution', type=Path, nargs='?')
    parser.add_argument('--notes')
    args = parser.parse_args()
    if args.init_key:
        if args.distribution or args.notes is not None:
            parser.error('--init-key must be used alone')
        print(_base64(_publisher_key(True).public_key().public_bytes_raw()))
    else:
        if not args.distribution or not (args.notes or '').strip():
            parser.error('provide a distribution directory and --notes')
        sign(args.distribution, args.notes.strip(), _publisher_key(False))


if __name__ == '__main__':
    main()
