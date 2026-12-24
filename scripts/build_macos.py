"""Build native, signed-for-local-use macOS bundles on the matching CPU."""
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
NAME = 'ArenaDraftCompanion'
DIST = ROOT / 'dist'
ASSETS = ('catalog.sqlite3', 'card-strips.sqlite3', 'opening-stats.json', 'pool-260747.json', 'battle-card-labels.json.gz',
          'ranked-meta.json', 'counter-rules.json', 'counter-features.json.gz')


def run(*args, **kwargs):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True, **kwargs)


def main():
    if sys.platform != 'darwin' or platform.machine() not in ('arm64', 'x86_64'):
        raise SystemExit('Run with native Python 3.12 on macOS Intel or Apple silicon.')
    sys.path.insert(0, str(APP))
    from arena_update import VERSION, REVISION, binary_name
    arch = platform.machine()
    build = ROOT / 'build' / ('mac-' + arch)
    build.mkdir(exist_ok=True, parents=True)
    flags = []
    for file in ASSETS:
        path = APP / 'data' / file
        if file.endswith('.sqlite3'):
            with path.open('rb') as f:
                if f.read(16) != b'SQLite format 3\x00':
                    raise SystemExit(f'Run git lfs pull for {file} before packaging.')
        flags += ['--add-data', f'{path}:data']
    for module in ('AppKit', 'Quartz', 'Vision', 'Foundation', 'objc', 'nacl.signing', '_cffi_backend'):
        flags += ['--hidden-import', module]
    for module in ('arena_capture', 'arena_windows', 'pystray', 'cryptography', 'numpy'):
        flags += ['--exclude-module', module]
    # Capture import errors during CI before the windowed bootloader opens a modal alert.
    entry = build / 'start_assistant.py'
    entry.write_text("""import sys
from pathlib import Path
if '--check-startup' in sys.argv and '--write-result' in sys.argv:
    import faulthandler, traceback
    output = Path(sys.argv[sys.argv.index('--write-result') + 1])
    with output.with_suffix('.trace').open('w') as diagnostic:
        faulthandler.enable(file=diagnostic)
        faulthandler.dump_traceback_later(30, file=diagnostic)
        try:
            import arena_mac
            arena_mac.main()
        except Exception:
            traceback.print_exc(file=diagnostic)
            raise SystemExit(1)
        finally:
            faulthandler.cancel_dump_traceback_later()
            faulthandler.disable()
else:
    import arena_mac
    arena_mac.main()
""", encoding='utf-8')
    run(sys.executable, '-m', 'PyInstaller', '--clean', '--noconfirm', '--windowed', '--onedir',
        '--name', NAME, '--target-arch', arch, '--specpath', build, '--distpath', DIST,
        '--workpath', build, '--osx-bundle-identifier', 'com.imchael.ArenaDraftCompanion',
        '--icon', ROOT / 'assets/arena-app.ico', '--paths', APP, *flags, entry)
    app = DIST / (NAME + '.app')
    info = app / 'Contents/Info.plist'
    plist = plistlib.loads(info.read_bytes())
    plist.update(CFBundleDisplayName='炉石竞技场助手', CFBundleShortVersionString=VERSION,
                 CFBundleVersion=f'{VERSION}.{REVISION}', NSHighResolutionCapable=True,
                 NSScreenCaptureUsageDescription='仅在你启用画面识别后读取炉石窗口，在本机识别候选牌。')
    info.write_bytes(plistlib.dumps(plist))
    run('codesign', '--force', '--deep', '--sign', '-', '--timestamp=none', app)
    run('codesign', '--verify', '--deep', '--strict', '--verbose=2', app)
    archive = DIST / binary_name(VERSION)
    run('ditto', '-c', '-k', '--keepParent', '--sequesterRsrc', app, archive)
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        run('ditto', '-x', '-k', archive, temp)
        extracted = temp / app.name
        run('codesign', '--verify', '--deep', '--strict', extracted)
        exe = extracted / 'Contents/MacOS' / NAME
        run('lipo', exe, '-verify_arch', arch)
        result = temp / 'startup.json'
        env = dict(os.environ, ARENA_ASSISTANT_HOME=str(temp / 'test-home'))
        # Test the extracted .app without relying on packages installed on the runner.
        env.pop('PYTHONPATH', None)
        env.pop('PYTHONHOME', None)
        try:
            run(exe, '--check-startup', '--verify-feed', ROOT / 'release/update.json',
                '--write-result', result, timeout=90, env=env)
        finally:
            trace = result.with_suffix('.trace')
            if trace.is_file():
                print(trace.read_text(encoding='utf-8')[-3200:], flush=True)
            if result.is_file():
                print('Startup check', result.read_text(encoding='utf-8')[:1200], flush=True)
        report = json.loads(result.read_text(encoding='utf-8'))
        if not all(report.get(key) for key in ('main_panel', 'sidebar', 'strategy')) or report.get('card_count', 0) < 500:
            raise SystemExit('Incomplete packaged UI check')
    with archive.open('rb') as stream:
        print('VERIFIED', arch, archive.name, archive.stat().st_size, hashlib.file_digest(stream, 'sha256').hexdigest())


if __name__ == '__main__':
    main()
