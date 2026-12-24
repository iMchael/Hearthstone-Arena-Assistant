"""Signed GitHub update feed and transactional Windows installer for the portable app."""

import base64
import hashlib
import http.client
import json
import os
import platform
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

VERSION = '3.26.0'
REVISION = 1
PUBLIC_KEY = 'po9EqBIqngDbjHgkCeTdCbZHLqNKTg/z4FMct9Anos8='
REPOSITORY = 'iMchael/Hearthstone-Arena-Assistant'
FEED = f'https://raw.githubusercontent.com/{REPOSITORY}/main/release/update.json'
API_FEED = f'https://api.github.com/repos/{REPOSITORY}/contents/release/update.json?ref=main'
MEDIA = f'https://media.githubusercontent.com/media/{REPOSITORY}/main/release/'
BATCH = f'https://github.com/{REPOSITORY}.git/info/lfs/objects/batch'
HOSTS = {'github.com', 'api.github.com', 'raw.githubusercontent.com', 'media.githubusercontent.com',
         'github-cloud.githubusercontent.com', 'objects.githubusercontent.com', 'github-cloud.s3.amazonaws.com'}
FEED_LIMIT = 16384
CHUNK = 256 * 1024
ART = 'card-art.sqlite3'
SEMVER = r'(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}'
EXE_NAME = re.compile(r'ArenaDraftCompanion(?:-' + SEMVER + r')?(?:-x86)?\.exe', re.I)
STAGE_NAME = re.compile(r'\.arena-update-[a-z0-9_]{8,32}')
FILES = ('worker.exe', 'update.json', 'new.exe', ART, 'restore.exe', 'prior-art', 'armed', 'go', 'started')
NETWORK_ERRORS = (OSError, http.client.HTTPException)


class UpdateError(Exception):
    """Only present safe, actionable messages to the player."""


class Cancelled(UpdateError):
    pass


def target():
    # A 32-bit portable install stays 32-bit, even when running under WOW64.
    if sys.platform == 'darwin':
        return {'arm64': 'macos_arm64', 'x86_64': 'macos_x86_64'}.get(platform.machine(), 'unsupported')
    return 'windows_x86' if sys.maxsize <= 2**32 else 'exe'


def binary_name(version, kind=None):
    suffix = {'exe': '.exe', 'windows_x86': '-x86.exe',
              'macos_arm64': '-macos-arm64.zip', 'macos_x86_64': '-macos-x86_64.zip'}
    return 'ArenaDraftCompanion-' + version + suffix[kind or target()]


def _verify_signature(public, signature, signed):
    if sys.platform == 'darwin' or sys.maxsize <= 2**32:
        from nacl.exceptions import BadSignatureError
        from nacl.signing import VerifyKey
        try:
            VerifyKey(public).verify(signed, signature)
        except BadSignatureError as error:
            raise ValueError from error
    else:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        try:
            Ed25519PublicKey.from_public_bytes(public).verify(signature, signed)
        except InvalidSignature as error:
            raise ValueError from error


def display_version(version=VERSION, revision=REVISION):
    return version if revision == 1 else f'{version} · 修订 {revision}'


def newer(data):
    return (tuple(map(int, data['version'].split('.'))), data['revision']) > (
        tuple(map(int, VERSION.split('.'))), REVISION)


def verify_manifest(raw):
    try:
        if len(raw) > FEED_LIMIT:
            raise ValueError
        obj = json.loads(raw.decode('utf-8'))
        data = obj['data']
        signed = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        _verify_signature(base64.b64decode(PUBLIC_KEY, validate=True),
                          base64.b64decode(obj['signature'], validate=True), signed)
        if (type(data['schema']) is not int or data['schema'] != 1 or data['repository'] != REPOSITORY
                or not re.fullmatch(SEMVER, data['version']) or type(data['revision']) is not int
                or not 1 <= data['revision'] <= 9999 or not isinstance(data['notes'], str)
                or not data['notes'].strip() or len(data['notes']) > 1000):
            raise ValueError
        for kind, limit in (('exe', 512), ('art', 1024), ('windows_x86', 512),
                            ('macos_arm64', 1024), ('macos_x86_64', 1024)):
            if kind not in ('exe', 'art') and kind not in data:
                continue
            item = data[kind]
            if (type(item['size']) is not int or not 0 < item['size'] <= limit * 1024**2
                    or not re.fullmatch('[a-f0-9]{64}', item['sha256'])):
                raise ValueError
        # The original exe field remains x64 for clients released before 3.24.
        kind = target()
        if kind not in data:
            if newer(data):
                raise UpdateError('此版本未发布适用于当前系统和处理器的更新包，已停止安装。')
            return data
        return {**data, 'exe': data[kind]}
    except (KeyError, TypeError, ValueError, RecursionError) as error:
        raise UpdateError('更新清单未通过签名或格式校验，已停止更新。请稍后重新检查。') from error


def _trusted(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc.lower() not in HOSTS:
        raise UpdateError('更新地址不属于指定的 GitHub 下载服务。')
    return url


class _GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, _trusted(newurl))


def _open(url, *, post=None, timeout=20):
    headers = {'User-Agent': 'ArenaDraftCompanion/' + VERSION, 'Accept-Encoding': 'identity'}
    if post is not None:
        headers.update({'Content-Type': 'application/vnd.git-lfs+json', 'Accept': 'application/vnd.git-lfs+json'})
    elif url == API_FEED:
        headers['Accept'] = 'application/vnd.github.raw+json'
    req = urllib.request.Request(_trusted(url), data=post, headers=headers)
    return urllib.request.build_opener(_GitHubRedirect).open(req, timeout=timeout)


def check():
    for url in (FEED, API_FEED):
        try:
            with _open(url, timeout=8) as response:
                raw = response.read(FEED_LIMIT + 1)
            return verify_manifest(raw), raw
        except NETWORK_ERRORS:
            continue
    raise UpdateError('暂时无法连接 GitHub。请检查网络，稍后重试。')


def _lfs_download(item):
    body = {'operation': 'download', 'transfers': ['basic'],
            'objects': [{'oid': item['sha256'], 'size': item['size']}]}
    with _open(BATCH, post=json.dumps(body).encode(), timeout=10) as response:
        obj = json.loads(response.read(FEED_LIMIT))['objects'][0]
    if obj['oid'] != item['sha256']:
        raise ValueError
    return _trusted(obj['actions']['download']['href'])


def _cancelled(cancel):
    if cancel.is_set():
        raise Cancelled()


def _download(path, item, remote, cancel, progress):
    failure = '下载未完成。请检查网络或磁盘空间，稍后重试。'
    for direct in (True, False):
        _cancelled(cancel)
        try:
            url = MEDIA + remote if direct else _lfs_download(item)
            digest, count = hashlib.sha256(), 0
            with _open(url) as source, path.open('wb') as dest:
                while True:
                    _cancelled(cancel)
                    block = source.read(CHUNK)
                    if not block:
                        break
                    count += len(block)
                    if count > item['size']:
                        break
                    dest.write(block)
                    digest.update(block)
                    progress(count)
            if count == item['size'] and digest.hexdigest() == item['sha256']:
                return
            failure = '下载文件的大小或 SHA-256 校验不符，已停止安装。请稍后重试。'
        except (*NETWORK_ERRORS, ValueError, KeyError, IndexError, TypeError):
            continue
    raise UpdateError(failure)


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _plain(path):
    if path.is_symlink() or path.is_junction():
        raise UpdateError('安装目录含有链接，请将助手解压到独立的可写目录。')
    return path


def _matches(path, item):
    return (_plain(path).is_file() and path.stat().st_size == item['size'] and _digest(path) == item['sha256'])


def art_path(exe):
    return _plain(_plain(exe.parent / 'data') / ART)


def missing_art(exe, data):
    return not _matches(art_path(exe), data['art'])


def _stage_ok(stage):
    return STAGE_NAME.fullmatch(stage.name) and not stage.is_symlink() and not stage.is_junction()


def cleanup(stage):
    """Never recursively delete an installation or follow junctions."""
    if not _stage_ok(stage):
        return
    for name in FILES:
        try:
            (stage / name).unlink(missing_ok=True)
        except OSError:
            pass
    try:
        stage.rmdir()
    except OSError:
        pass


def prepare(exe, raw, cancel, progress):
    data = verify_manifest(raw)
    if (target() not in ('exe', 'windows_x86') or not newer(data)
            or not EXE_NAME.fullmatch(exe.name) or not _plain(exe).is_file()):
        raise UpdateError('请使用原名的 Windows 发行版程序更新。')
    get_art = missing_art(exe, data)
    total = data['exe']['size'] + (data['art']['size'] if get_art else 0)
    if shutil.disk_usage(exe.parent).free < total + exe.stat().st_size + 64 * 1024**2:
        raise UpdateError('安装目录的可用空间不足，请清理磁盘后重试。')
    stage = Path(tempfile.mkdtemp(prefix='.arena-update-', dir=exe.parent))
    try:
        (stage / 'update.json').write_bytes(raw)
        _download(stage / 'new.exe', data['exe'], binary_name(data['version']),
                  cancel, lambda count: progress(count, total))
        if get_art:
            _download(stage / ART, data['art'], 'data/' + ART, cancel,
                      lambda count: progress(data['exe']['size'] + count, total))
        _cancelled(cancel)
        shutil.copyfile(exe, stage / 'worker.exe')
        if _digest(exe) != _digest(stage / 'worker.exe'):
            raise UpdateError('本地安装程序校验失败，请重试。')
        _cancelled(cancel)
        return stage
    except BaseException:
        cleanup(stage)
        raise


def _spawn(app, *args, restart_stage=None):
    # An independent one-file bootloader must not share the exiting app's temporary runtime.
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    env.pop('ARENA_UPDATE_RESUME', None)
    if restart_stage:
        env['ARENA_UPDATE_RESUME'] = restart_stage.name
    return subprocess.Popen([str(app), *args], cwd=str(app.parent), env=env, close_fds=True)


def start_worker(stage, exe, hidden):
    return _spawn(stage / 'worker.exe', '--apply-update', exe.name, *(['--start-in-tray'] if hidden else []))


def _replace(source, destination, timeout=35):
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.25)


def _restart(exe, hidden, stage=None):
    return _spawn(exe, *(['--start-in-tray'] if hidden else []), restart_stage=stage)


def _swap(stage, exe, hidden):
    """The running worker is also the recoverable copy of the previous EXE."""
    art = art_path(exe)
    replaced = saved = installed = False
    try:
        _replace(stage / 'new.exe', exe)
        replaced = True
        if (stage / ART).exists():
            art.parent.mkdir(exist_ok=True)
            if art.exists():
                _replace(art, stage / 'prior-art')
                saved = True
            _replace(stage / ART, art)
            installed = True
        child = _restart(exe, hidden, stage)
        deadline = time.monotonic() + 60
        while not (stage / 'started').exists():
            if child.poll() is not None:
                raise UpdateError('新版未能启动。')
            if time.monotonic() > deadline:
                # Do not terminate a possibly running player session.
                return False
            time.sleep(.2)
        return True
    except (OSError, UpdateError) as error:
        try:
            if installed:
                art.unlink(missing_ok=True)
            if saved:
                _replace(stage / 'prior-art', art)
            if replaced:
                shutil.copyfile(stage / 'worker.exe', stage / 'restore.exe')
                _replace(stage / 'restore.exe', exe)
            _restart(exe, hidden)
        except OSError as recovery:
            raise UpdateError(f'更新中断。请退出助手并从此目录恢复备份：{stage}') from recovery
        raise UpdateError('安装未完成，已恢复原版本。请检查目录权限或文件占用后重试。') from error


def run_worker(target, hidden):
    worker = Path(sys.executable)
    stage = worker.parent
    if (not getattr(sys, 'frozen', False) or worker.name != 'worker.exe' or not _stage_ok(stage)
            or not EXE_NAME.fullmatch(target)):
        return 2
    exe = stage.parent / target
    try:
        for name in FILES:
            _plain(stage / name)
        with (stage / 'update.json').open('rb') as feed:
            data = verify_manifest(feed.read(FEED_LIMIT + 1))
        def validated():
            art = stage / ART if (stage / ART).exists() else art_path(exe)
            return (newer(data) and _digest(_plain(exe)) == _digest(worker)
                    and _matches(stage / 'new.exe', data['exe']) and _matches(art, data['art']))

        if not validated() or (stage / 'go').exists() or (stage / 'started').exists():
            return 2
        (stage / 'armed').touch(exist_ok=False)
        deadline = time.monotonic() + 50
        while not (stage / 'go').is_file():
            if time.monotonic() > deadline or not (stage / 'armed').exists():
                return 2
            time.sleep(.1)
    except (OSError, UpdateError):
        return 2
    try:
        if not validated():
            raise UpdateError('文件在安装前发生变化，已停止替换。请重新打开助手。')
    except OSError as error:
        raise UpdateError('安装文件无法读取，已停止替换。请重新打开助手。') from error
    if not _swap(stage, exe, hidden):
        raise UpdateError(f'未收到新版的启动确认，已保留旧版备份：{stage}')
    return 0


def signal_started(root):
    marker = os.environ.pop('ARENA_UPDATE_RESUME', '')
    if not getattr(sys, 'frozen', False) or not STAGE_NAME.fullmatch(marker):
        return
    stage = Path(sys.executable).parent / marker
    if not _stage_ok(stage) or not (stage / 'go').is_file():
        return
    (stage / 'started').touch(exist_ok=False)

    def reap(attempt):
        try:
            (stage / 'worker.exe').unlink(missing_ok=True)
        except OSError:
            if attempt < 30:
                root.after(1000, reap, attempt + 1)
        else:
            cleanup(stage)

    root.after(2500, reap, 0)
