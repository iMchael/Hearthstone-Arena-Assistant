"""Release summaries shared by the README, application and signed update feed."""
from dataclasses import dataclass
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time


# Newest first. The publisher reads this literal without executing application code.
BULLETINS = (
    ('3.27.0', '2026-12-24', (
        '主面板新增「更新公告」，可回看最近 5 版的变化。新公告会在空闲时提醒一次。',
    )),
    ('3.26.0', '2026-12-24', (
        '左侧斩杀线区分稳定伤害和随机上限，5 费起优先出牌。选牌时更容易识别异画卡牌。',
    )),
    ('3.25.0', '2026-12-24', (
        '恢复职业评级，补充估算均胜场和 12 胜率。每次启动及每隔 6 小时刷新，断网时保留上次数据和日期。',
    )),
    ('3.24.0', '2026-12-22', (
        '新增 Windows 32 位、Apple 芯片和 Intel Mac 安装包，按电脑类型提供下载与更新。',
    )),
    ('3.23.1', '2026-12-22', (
        '修复部分 Windows 电脑检查更新时无法连接 GitHub 的问题。',
    )),
)


@dataclass(frozen=True)
class Entry:
    version: str
    date: str
    points: tuple[str, ...]

    @property
    def key(self):
        return tuple(map(int, self.version.split('.')))

    @property
    def identity(self):
        return hashlib.sha256('\n'.join((self.version, self.date, *self.points)).encode()).hexdigest()


def _entries(rows):
    if not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= 5:
        raise ValueError('Invalid release count')
    result = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise ValueError('Invalid announcement')
        version, day, points = row
        if (not isinstance(version, str) or not re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,4}){2}', version)
                or not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
                or not isinstance(points, (list, tuple)) or not 1 <= len(points) <= 3
                or not all(isinstance(p, str) and p.isprintable() and 0 < len(p.strip()) <= 160 for p in points)):
            raise ValueError('Invalid release summary')
        entry = Entry(version, day, tuple(points))
        if result and (result[-1].key <= entry.key or result[-1].date < day):
            raise ValueError('Releases out of order')
        result.append(entry)
    return tuple(result)


LOCAL = _entries(BULLETINS)


def readme_section():
    lines = ['## 更新公告', '']
    for entry in LOCAL:
        lines.append(f'- **{entry.date} · v{entry.version}**　' + ''.join(entry.points))
    lines.extend(('', f'[下载最新版本](#下载-{LOCAL[0].version.replace(".", "")}) · [完整更新记录](CHANGELOG.md)'))
    return '\n'.join(lines)


def _write(path, raw):
    """Keep an earlier working file if the cache is locked or read-only."""
    temp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(raw)
        os.replace(temp, path)
    except OSError:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


class AnnouncementCenter:
    """Use only the installed summaries or the updater's verified release document."""

    def __init__(self, root, home, *, dialog_type=None):
        import arena_update as update
        if dialog_type is None:
            from arena_announcement_ui import AnnouncementDialog
            dialog_type = AnnouncementDialog
        self.root = root
        self.current = update.display_version()
        self.dialog = dialog_type(root, on_close=self._dismissed)
        self.seen_path = Path(home) / 'announcements-seen.json'
        self.cache = Path(home) / 'announcements-feed.json'
        self.entries = LOCAL
        self.release = (LOCAL[0].key, update.REVISION)
        self.button = None
        self.automatic = False
        self.ready_at = time.monotonic() + 3
        self.seen = set()
        try:
            with self.seen_path.open('rb') as f:
                rows = json.loads(f.read(2048))
            if isinstance(rows, list):
                self.seen = {v for v in rows if isinstance(v, str) and len(v) == 64}
        except (OSError, ValueError, RecursionError):
            pass
        try:
            with self.cache.open('rb') as f:
                self.receive(f.read(update.FEED_LIMIT + 1), save=False)
        except OSError:
            pass

    @property
    def open(self):
        return self.dialog.window is not None

    @property
    def unread(self):
        return self.entries[0].identity not in self.seen

    def bind_button(self, button):
        self.button = button
        self._refresh()

    def _refresh(self):
        if self.button is not None:
            self.button.configure(text='更新公告 · 新' if self.unread else '更新公告')

    def receive(self, raw, *, save=True):
        import arena_update as update
        try:
            data = update.verify_manifest(raw)
            rows = _entries(data.get('announcements'))
            release = (rows[0].key, data['revision'])
            if rows[0].version != data['version'] or release <= self.release:
                return
        except (ValueError, TypeError, KeyError, update.UpdateError):
            return
        merged = {entry.key: entry for entry in (*self.entries, *rows)}
        self.entries = tuple(merged[k] for k in sorted(merged, reverse=True)[:5])
        self.release = release
        if save:
            _write(self.cache, raw)
        self._refresh()

    def show(self, *, automatic=False):
        if not self.open:
            self.automatic = automatic
        elif not automatic:
            self.automatic = False
        self.dialog.show(self.entries, self.current)
        self.seen = {entry.identity for entry in self.entries}
        _write(self.seen_path, json.dumps(sorted(self.seen)).encode())
        self._refresh()

    def _dismissed(self):
        self.automatic = False

    def close(self):
        self.dialog.close()
        self._dismissed()

    def tick(self, busy, *, allow=True):
        if self.open:
            if self.automatic and (busy() or not self.root.winfo_viewable()):
                self.close()
            return
        if not allow or not self.unread or time.monotonic() < self.ready_at:
            return
        if self.root.winfo_viewable() and not self.root.grab_current() and not busy():
            self.show(automatic=True)
