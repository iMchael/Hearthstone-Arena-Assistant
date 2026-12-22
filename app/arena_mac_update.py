"""Keep macOS packages separate from the Windows executable swapper."""
from pathlib import Path
import os
import subprocess
import tempfile

import arena_update as update
from arena_update_controller import UpdateController
from arena_update_ui import UpdateDialog


def download_package(raw, cancel, progress, folder):
    data = update.verify_manifest(raw)
    key = update.target()
    if key not in ('macos_arm64', 'macos_x86_64') or key not in data or not update.newer(data):
        raise update.UpdateError('没有适合这台 Mac 的新版。')
    name = update.binary_name(data['version'], key)
    folder.mkdir(exist_ok=True, parents=True)
    item = data[key]
    with tempfile.TemporaryDirectory(dir=folder, prefix='.arena-download-') as tmp:
        archive = Path(tmp) / name
        update._download(archive, item, name, cancel, lambda n: progress(n, item['size']))
        update._cancelled(cancel)
        # Create a new directory; never replace another download or the running .app.
        location = Path(tempfile.mkdtemp(prefix='ArenaDraftCompanion-', dir=folder)) / name
        os.replace(archive, location)
        return location


class MacDialog(UpdateDialog):
    install_label = '下载 Mac 更新'
    offer_help = '校验后将在访达中显示安装包。退出助手后解压，将新版拖入「应用程序」即可保留设置和记录。'
    progress_help = '正在下载适合这台 Mac 的应用。下载后会校验安装包。'

    def downloaded(self, path):
        self._page('downloaded', '新版已下载并校验', '请退出助手后解压，在「应用程序」中替换旧版。')
        self._details(str(path))


class MacUpdateController(UpdateController):
    def __init__(self, root, *, busy):
        super().__init__(root, busy=busy, quit_app=lambda: None, dialog_type=MacDialog)
        root.after(200, self._poll)

    def _poll(self):
        try:
            self.tick()
        finally:
            self.root.after(200, self._poll)

    def _prepare(self, token, raw):
        try:
            result = download_package(raw, token,
                                      lambda n, size: self.events.put((token, 'progress', (n, size))),
                                      Path.home() / 'Downloads')
            self.events.put((token, 'archive', result))
        except update.Cancelled:
            pass
        except update.UpdateError as error:
            self.events.put((token, 'error', str(error)))
        except OSError:
            self.events.put((token, 'error', '请检查「下载」文件夹的写入权限和可用空间。'))

    def _handle(self, kind, value):
        if kind != 'archive':
            return super()._handle(kind, value)
        self.state = 'message'
        self.snoozed.add(self.latest)
        self.dialog.downloaded(value)
        if not self.busy():
            try:
                subprocess.Popen(['/usr/bin/open', '-R', str(value)])
            except OSError:
                pass
