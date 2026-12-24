"""Drive updater tasks on background threads; present results on Tk's main thread."""

import logging
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Event, Thread
import time

import arena_update as update
from arena_update_ui import UpdateDialog

LOG = logging.getLogger(__name__)


class UpdateController:
    def __init__(self, root, *, busy, quit_app, dialog_type=None):
        self.root, self.busy, self.quit_app = root, busy, quit_app
        self.dialog = (dialog_type or UpdateDialog)(root, on_install=self.install, on_close=self.dismiss,
                                                    on_retry=self.manual, on_cancel=self.dismiss)
        self.exe = Path(sys.executable)
        self.frozen = getattr(sys, 'frozen', False)
        self.current = update.display_version()
        self.state = 'idle'
        self.events = SimpleQueue()
        self.token = Event()
        self.snoozed = set()
        self.stage = self.worker = None
        self.visible = False
        self.next_check = time.monotonic() + 12
        self.announcements = None

    def enable_announcements(self, home):
        from arena_announcements import AnnouncementCenter
        self.announcements = AnnouncementCenter(self.root, home)
        self.dialog.on_announcements = self.announcements.show
        return self.announcements

    def _check(self, token):
        try:
            data, raw = update.check()
            size = data['exe']['size']
            if (update.newer(data) and self.frozen and sys.platform == 'win32'
                    and update.missing_art(self.exe, data)):
                size += data['art']['size']
            self.events.put((token, 'result', (data, raw, size)))
        except update.UpdateError as error:
            self.events.put((token, 'error', str(error)))
        except Exception:
            self.events.put((token, 'error', '无法检查版本。请检查安装目录和网络连接。'))

    def _begin(self, manual):
        self.next_check = time.monotonic() + 6 * 3600
        self.state, self.visible = 'checking', manual
        self.token = Event()
        if manual:
            self.dialog.show_checking(self.current)
        Thread(target=self._check, args=(self.token,), daemon=True).start()

    def manual(self):
        if self.announcements and self.announcements.open:
            self.announcements.close()
        if self.state in ('idle', 'message'):
            self._begin(True)
        elif self.state == 'checking' and not self.visible:
            self.visible = True
            self.dialog.show_checking(self.current)
        elif self.state in ('pending', 'offer'):
            self._offer()
        elif self.dialog.window is not None:
            self.dialog.window.deiconify()
            self.dialog.window.lift()

    def _offer(self):
        self.visible = True
        self.state = 'offer'
        self.dialog.show_offer(self.current, self.latest, self.data['notes'], self.size)

    def _error(self, message):
        self._discard_stage()
        self.state = 'message' if self.visible else 'idle'
        if self.visible:
            self.dialog.show_error(message)
        else:
            LOG.info('update_check_unavailable')

    def _discard_stage(self):
        if self.stage is None:
            return
        stage, worker = self.stage, self.worker
        self.stage = self.worker = None

        def discard():
            if worker is not None:
                # With no "go" marker the installer never touches the running app.
                for _ in range(240):
                    if worker.poll() is not None:
                        break
                    try:
                        (stage / 'armed').unlink(missing_ok=True)
                    except OSError:
                        pass
                    time.sleep(.25)
            update.cleanup(stage)

        Thread(target=discard, daemon=True).start()

    def dismiss(self):
        if self.state == 'restarting':
            return
        if self.state in ('offer', 'downloading', 'waiting', 'arming'):
            self.snoozed.add(self.latest)
        self.token.set()
        self.visible = False
        self.state = 'idle'
        self._discard_stage()

    def install(self):
        if self.state != 'offer':
            return
        if not self.frozen:
            self._error('源码运行模式仅支持检查版本。请通过 Windows 发行版程序安装更新。')
            return
        self.state = 'downloading'
        self.dialog.show_progress(0, self.size)
        Thread(target=self._prepare, args=(self.token, self.raw), daemon=True).start()

    def _prepare(self, token, raw):
        def progress(done, total):
            self.events.put((token, 'progress', (done, total)))

        try:
            stage = update.prepare(self.exe, raw, token, progress)
            if token.is_set():
                update.cleanup(stage)
            else:
                self.events.put((token, 'ready', stage))
        except update.Cancelled:
            pass
        except update.UpdateError as error:
            self.events.put((token, 'error', str(error)))
        except Exception:
            self.events.put((token, 'error', '无法写入安装目录。请检查磁盘空间和目录权限。'))

    def _handle(self, kind, value):
        if kind == 'result':
            self.data, self.raw, self.size = value
            if self.announcements and self.data.get('announcements'):
                self.announcements.receive(self.raw)
            self.latest = update.display_version(self.data['version'], self.data['revision'])
            if not update.newer(self.data):
                self.state = 'message' if self.visible else 'idle'
                if self.visible:
                    self.dialog.show_current(self.current)
            elif self.visible:
                self._offer()
            elif self.latest in self.snoozed:
                self.state = 'idle'
            else:
                self.state = 'pending'
        elif kind == 'error':
            self._error(value)
        elif kind == 'ready':
            self.stage, self.state = value, 'waiting'
            self.dialog.show_waiting('下载完成。对局或选牌结束、数据处理完成后，会自动重启助手。')

    def _arm(self):
        try:
            self.worker = update.start_worker(self.stage, self.exe, not self.root.winfo_viewable())
            self.deadline = time.monotonic() + 40
            self.state = 'arming'
            self.dialog.show_waiting('正在复核文件，校验通过后助手将自动重启。')
        except OSError:
            self._error('无法启动更新程序，请确认安装目录允许执行程序。')

    def _handoff(self):
        if self.worker.poll() is not None or time.monotonic() > self.deadline:
            self._error('安装前校验未完成，原版未改动。请稍后重试。')
            return
        if not (self.stage / 'armed').is_file():
            return
        if self.busy():
            self._error('助手正在对局、选牌或处理数据。请结束后再更新，原版未改动。')
            return
        try:
            (self.stage / 'go').touch(exist_ok=False)
        except OSError:
            self._error('无法确认安装，请检查目录权限。')
            return
        self.state = 'restarting'
        self.dialog.close()
        self.quit_app()

    def tick(self):
        progress = None
        while True:
            try:
                token, kind, value = self.events.get_nowait()
            except Empty:
                break
            if token is not self.token or token.is_set():
                if kind == 'ready':
                    Thread(target=update.cleanup, args=(value,), daemon=True).start()
            elif kind == 'progress':
                progress = value
            else:
                self._handle(kind, value)
        if progress and self.state == 'downloading':
            self.dialog.show_progress(*progress)
        if self.announcements:
            self.announcements.tick(self.busy, allow=self.state == 'idle' and not self.snoozed)
        if self.state == 'idle' and self.frozen and time.monotonic() >= self.next_check:
            self._begin(False)
        elif self.state == 'pending' and not (self.announcements and self.announcements.open) and not self.busy():
            self._offer()
        elif self.state == 'waiting' and not self.busy():
            self._arm()
        elif self.state == 'arming':
            self._handoff()
