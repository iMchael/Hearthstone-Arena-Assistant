"""macOS application entry point. Tk and AppKit are confined to the main thread."""

import argparse
import json
import logging
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import arena_data
import arena_update
from arena_apple_capture import GameScanner, game_bounds, recognize_clipboard, request_capture_permission
from arena_battle_guide import guide_markers
from arena_battle_strategy_ui import BattleStrategyPanel
from arena_card_art import load_card, load_strip
from arena_history import ArenaHistory
from arena_live import MATCH_LABELS, load_floating_layout, write_floating_layout
from arena_mac_overlay import NativeLayer
from arena_mac_session import Session, create_log_config, discover_directory, game_directory, log_config_path
from arena_sidebar import DeckSidebar
from arena_ui import ArenaWindow, MODES
from scoring import rank_offers


ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('ARENA_ASSISTANT_HOME') or
            (Path.home() / 'Library/Application Support/ArenaDraftCompanion'))
LOG = logging.getLogger('arena.mac')


def sidebar_box(box, screen_width):
    left, top, right, bottom = box
    height = bottom - top
    width = min(350, max(240, round(height * .32)))
    gap = max(6, round(height * .01))
    x = right + gap if right + width + gap <= screen_width else max(left, right - width - gap)
    return x, top + round(height * .055), x + width, bottom - round(height * .055)


def launch_game():
    subprocess.Popen(['/usr/bin/open', '-a', 'Hearthstone'], close_fds=True)


def launch_history(home):
    try:
        return ArenaHistory(home / 'history.sqlite3')
    except (OSError, sqlite3.Error, ValueError):
        LOG.exception('History unavailable')
        return None


class MacApp:
    """Coordinate snapshot updates, independent workers and the shared interactive panels."""

    def __init__(self, root, home, *, diagnostic=False, directory=None):
        self.root, self.home = root, home
        self.home.mkdir(parents=True, exist_ok=True)
        self.snapshot = arena_data.load_data(ROOT, cache_dir=home)
        saved = home / 'game-directory.txt'
        try:
            preferred = saved.read_text(encoding='utf-8').strip()
        except (OSError, ValueError):
            preferred = None
        self.directory = discover_directory(Path.home(), directory or preferred)
        self.history = launch_history(home)
        self.session = Session(self.directory, home, self.snapshot, self.history)
        self.results = SimpleQueue()
        self.running = set()
        self.poll_at = self.scan_at = self.history_at = 0
        self.layout_path = home / 'floating-layout.json'
        self.layout = load_floating_layout(self.layout_path)
        self.enabled = True
        self.screen_enabled = False
        self.stopped = False
        self.view = self.recommendation = self.detected = self.box = None
        self.revision = 0
        self.layer = NativeLayer()
        self.scanner = None
        self.last_screen_error = None
        self.force_scan = False
        self.sidebar = DeckSidebar(
            root, load_strip=load_strip, card_for=lambda identifier: self.session.cards.get(identifier),
            custom_box=self.layout['sidebar']['box'], on_close=lambda: self._remember('sidebar', 'enabled', False),
            on_geometry=lambda box: self._remember('sidebar', 'box', box))
        self.strategy = BattleStrategyPanel(
            root, custom_box=self.layout['strategy']['box'],
            on_close=lambda: self._remember('strategy', 'enabled', False),
            on_geometry=lambda box: self._remember('strategy', 'box', box))
        self.updates = None
        if not diagnostic:
            from arena_mac_update import MacUpdateController

            self.updates = MacUpdateController(root, busy=self.busy)
            announcements = self.updates.enable_announcements(home)
        else:
            from arena_announcements import AnnouncementCenter
            announcements = AnnouncementCenter(root, home)
        actions = (
            ('启用屏幕识别…', self.enable_screen),
            ('关闭屏幕识别', self.disable_screen),
            ('重新识别候选牌', self.rescan),
            ('选择炉石日志文件夹…', self.choose_logs),
            ('设置炉石日志…', self.enable_logs),
            ('显示右侧记牌器', lambda: self._remember('sidebar', 'enabled', True)),
            ('显示左侧策略窗', lambda: self._remember('strategy', 'enabled', True)),
            ('重置浮窗位置和大小', self.reset_layout),
        )
        self.panel = ArenaWindow(
            root, lambda: self.snapshot, self.rank, rules=self.session.rules,
            refresh=lambda: arena_data.refresh_data(ROOT, cache_dir=home),
            import_stats=lambda path: arena_data.import_stats(path, ROOT, cache_dir=home),
            ocr=recognize_clipboard, state_path=home / 'draft.json', live_toggle=self.toggle,
            history=self.history, load_strip=load_strip, load_card=load_card, launch_game=launch_game,
            request_tactical_review=self.review, floating_actions=actions,
            check_updates=self.updates.manual if self.updates else None, update_version=arena_update.display_version(),
            announcements=announcements)
        self.status()
        root.protocol('WM_DELETE_WINDOW', self.close)
        if sys.platform == 'darwin':
            root.createcommand('tk::mac::Quit', self.close)
        if not diagnostic:
            from arena_stats_refresh import start_background
            start_background(self.panel, lambda: arena_data.refresh_data(ROOT, cache_dir=home))
            root.after(150, self.tick)

    def busy(self):
        view = self.view
        return bool(getattr(getattr(self, 'panel', None), 'active_job', False)
                    or view and (view.drafting or view.badges or view.battle and view.battle.active))

    def rank(self, offers, deck, cards, stats, _rules, **options):
        return rank_offers(offers, deck, cards, stats, self.session.rules, **options)

    def _remember(self, side, field, value):
        self.layout[side][field] = value
        try:
            write_floating_layout(self.layout_path, self.layout)
        except OSError:
            LOG.warning('Cannot save panel layout')

    def reset_layout(self):
        for side, panel in (('sidebar', self.sidebar), ('strategy', self.strategy)):
            panel.reset_placement()
            self._remember(side, 'box', None)
            self._remember(side, 'enabled', True)

    def status(self):
        view = self.view
        if not self.enabled:
            text = '已暂停自动浮层'
        elif self.last_screen_error:
            text = self.last_screen_error
        elif view and view.battle and view.battle.active:
            text = f'{MATCH_LABELS.get(view.mode, "炉石对战")} · 第 {view.battle.turn} 回合'
        elif self.screen_enabled:
            text = '选牌已评分' if view and view.badges else '屏幕识别已启用，等待炉石选牌画面'
        elif view and view.has_logs:
            text = '日志已连接 · 在「工具」中启用屏幕识别可显示选牌评分'
        else:
            text = '等待炉石日志 · 在「工具」中设置日志或启用屏幕识别'
        self.panel.set_live_status(text, self.enabled)

    def choose_logs(self):
        selected = filedialog.askdirectory(parent=self.root, title='选择 Hearthstone 或其中的 Logs 文件夹')
        if not selected:
            return
        directory = game_directory(selected)
        if not (directory / 'Logs').is_dir() and not (directory / 'Hearthstone.app').is_dir():
            messagebox.showerror('无法读取日志', '请选取包含 Logs 或 Hearthstone.app 的文件夹。', parent=self.root)
            return
        try:
            (self.home / 'game-directory.txt').write_text(str(directory), encoding='utf-8')
        except OSError:
            self.panel.report('本次设置有效，但目录无法保存。')
        self.directory = directory
        self._reload()

    def enable_logs(self):
        path = log_config_path(Path.home())
        if path.exists():
            messagebox.showinfo('炉石日志', '检测到已有 log.config，已保留原文件。\n'
                                '请确认 Power、Arena、Decks 和 LoadingScreen 已启用 FilePrinting。', parent=self.root)
            subprocess.Popen(['/usr/bin/open', '-R', str(path)], close_fds=True)
            return
        if not messagebox.askyesno('设置炉石日志', '要为炉石创建本机日志设置吗？\n\n'
                                   '启用对局、选牌、套牌和场景日志。日志会保存在本机，可能包含玩家名称。'
                                   '助手不会上传这些日志。\n\n请先退出炉石，保存设置后再重新打开游戏。', parent=self.root):
            return
        try:
            create_log_config(path)
        except OSError as error:
            messagebox.showerror('未能保存设置', str(error), parent=self.root)
        else:
            messagebox.showinfo('日志设置已保存', '重新启动炉石后生效。', parent=self.root)

    def _reload(self):
        self.snapshot = self.panel.snapshot
        # Keep the active draft and the known deck across statistics updates.
        if self.directory == self.session.directory:
            self.session.update_snapshot(self.snapshot)
        else:
            self.session = Session(self.directory, self.home, self.snapshot, self.history)
        self.panel.rules = self.session.rules
        self.scanner = self.view = self.recommendation = self.detected = None
        self.panel.set_live_offers(())
        self.layer.hide()
        self.revision += 1
        self.history_at = self.poll_at = self.scan_at = 0

    def enable_screen(self):
        if not request_capture_permission():
            messagebox.showinfo('需要屏幕录制权限', '请在系统设置的「隐私与安全性」中允许助手录制屏幕，'
                                '再重新打开助手并启用识别。也可使用剪贴板截图或手动选牌。', parent=self.root)
            return
        self.screen_enabled = True
        self.toggle(True)
        self.rescan()

    def disable_screen(self):
        self.screen_enabled = False
        self.last_screen_error = self.detected = None
        self.panel.set_live_offers(())
        self.layer.hide()
        self.revision += 1
        self.status()

    def rescan(self):
        if not self.screen_enabled:
            self.enable_screen()
            return
        self.force_scan = True
        self.scan_at = 0
        self.last_screen_error = None
        self.status()

    def toggle(self, enabled):
        self.enabled = enabled
        if not enabled:
            self.sidebar.hide()
            self.strategy.hide()
            self.layer.hide()
            self.detected = self.box = None
            self.revision += 1
        else:
            self.force_scan = True
        self.status()

    def _submit(self, task, operation, *, token=None):
        if task in self.running:
            return
        session = self.session
        self.running.add(task)

        def run():
            try:
                result = operation()
            except Exception as error:
                LOG.exception('Background job failed: %s', task)
                self.results.put((session, task, token, None, error))
            else:
                self.results.put((session, task, token, result, None))

        Thread(target=run, daemon=True, name=f'mac-{task}').start()

    def review(self, run_id, match_id):
        session = self.session
        self._submit(('review', run_id, match_id), lambda: session.tactical_review(run_id, match_id))

    def _present(self, view):
        self.view = view
        if self.sidebar.model is not view.deck:
            self.sidebar.update(view.deck, confirmed_ids=view.added, confirmation_source='draft' if view.added else None)
        self.sidebar.update_battle(view.ledger)
        self.panel.set_live_offers(view.ids if self.screen_enabled else ())
        battle = view.battle
        self.strategy.set_mode(view.mode)
        self.strategy.update_win(battle.match_key if battle else None, (view.position or {}).get('turn'), view.estimate,
                                 finished=bool(battle and not battle.active), outcome=battle.outcome if battle else None)
        self.strategy.update(view.position, None)
        self.recommendation = None
        self.layer.hide()
        self.status()

    def _deliver(self):
        while True:
            try:
                session, task, token, result, error = self.results.get_nowait()
            except Empty:
                break
            self.running.discard(task)
            if session is not self.session:
                continue
            if task == 'scan':
                if not self.enabled or not self.screen_enabled or token[0] != self.revision:
                    continue
                if error:
                    self.last_screen_error = '识别失败，请核对屏幕录制权限和炉石窗口'
                    self.detected = (token[1], None)
                else:
                    self.last_screen_error = None
                    if result or not self.scanner.unchanged:
                        self.detected = token[1], result
                self.status()
            elif task == 'poll':
                if error:
                    self.recommendation = self.view = None
                    session.model_key = None
                    self.panel.set_live_status('读取日志失败，正在重试', self.enabled)
                    self.poll_at = time.monotonic() + 1.5
                elif result is not None:
                    self._present(result)
            elif task == 'plan' and token is self.view:
                self.recommendation = result or {'summary': '等待下一次局面更新。', 'actions': []}
                self.strategy.update(token.position, self.recommendation)
            elif task == 'history' and result and self.panel.view_name == 'history' and self.panel.history_view:
                self.panel.history_view.refresh()
            elif isinstance(task, tuple) and self.panel.history_view:
                self.panel.history_view.finish_tactical_review(task[1], task[2], result)

    def _schedule(self, now):
        session, view = self.session, self.view
        if now >= self.history_at:
            self.history_at = now + 18
            self._submit('history', session.sync_history)
        if not self.enabled:
            return
        if now >= self.poll_at and 'poll' not in self.running:
            self.poll_at = now + (.16 if view and view.position else .35)
            scan, self.detected = self.detected, None
            mode = MODES.get(self.panel.mode.get(), 'arena')
            capture = self.screen_enabled
            self._submit('poll', lambda: session.poll(mode, scan=scan, capture=capture))
        if not view:
            return
        if view.position and not view.position.get('finished') and self.recommendation is None:
            self._submit('plan', lambda: session.plan(view), token=view)
        if (self.box and now >= self.scan_at and view.can_scan and self.screen_enabled
                and 'scan' not in self.running and not self.detected):
            self.scan_at = now + .85
            scanner = self.scanner
            if scanner is None:
                scanner = self.scanner = GameScanner(self.snapshot['cards'])
            force, self.force_scan = self.force_scan, False
            self._submit('scan', lambda: scanner.scan(view.profession, force=force, **view.scan_options),
                         token=(self.revision, view.scan_key))

    def _using_panel(self):
        # Clicking a Tk tab, search field or resize grip temporarily makes the
        # helper the front app. Keep the panels, but stop capturing and drawing.
        try:
            focus = self.root.focus_displayof()
            return bool(focus and focus.winfo_toplevel() in (self.sidebar.window, self.strategy.window))
        except (tk.TclError, KeyError):
            return False

    def _paint(self):
        view = self.view
        box = self.box if self.enabled else None
        if self.enabled and not box and self._using_panel():
            self.layer.hide()
            return
        if box and view and self.layout['sidebar']['enabled']:
            self.sidebar.show(sidebar_box(box, self.root.winfo_screenwidth()))
        else:
            self.sidebar.hide()
        if box and view and view.battle and self.layout['strategy']['enabled']:
            self.strategy.show(box)
            self.strategy.refresh_clock()
        else:
            self.strategy.hide()
        if not box or not view:
            self.layer.hide()
            return
        if self.strategy.visible and self.strategy.guide_enabled and view.position:
            self.layer.show(box, markers=guide_markers(view.position, self.recommendation))
        elif self.screen_enabled and view.can_scan and view.badges:
            px, py = self.root.winfo_pointerxy()
            hovered = next((i for i, (x1, y1, x2, y2) in enumerate(view.hitboxes)
                            if x1 <= px - box[0] < x2 and y1 <= py - box[1] < y2), None)
            self.layer.show(box, offers=view.badges, anchors=view.anchors, hovered=hovered)
        else:
            self.layer.hide()

    def tick(self):
        if self.stopped:
            return
        try:
            self._deliver()
            if self.panel.snapshot is not self.snapshot and 'poll' not in self.running:
                self._reload()
            box = game_bounds() if self.enabled else None
            if self.box and self.box != box and self.screen_enabled:
                # Coordinates from a previous display, size or game focus are stale.
                self.detected = (self.view.scan_key, None) if self.view else None
                self.revision += 1
                self.force_scan = True
            self.box = box
            self._schedule(time.monotonic())
            self._paint()
        except Exception:
            self.layer.hide()
            LOG.exception('Live panels could not be refreshed')
        if not self.stopped:
            self.root.after(110, self.tick)

    def close(self):
        if self.stopped:
            return
        self.stopped = True
        if self.updates:
            self.updates.dismiss()
        self.layer.close()
        self.sidebar.close()
        self.strategy.close()
        self.root.destroy()


def startup_check(path, feed=None):
    """Build real widgets in an isolated home, without requests for game or screen access."""
    with TemporaryDirectory(prefix='arena-mac-check-') as temporary:
        root = tk.Tk()
        app = MacApp(root, Path(temporary), diagnostic=True, directory=Path(temporary))
        try:
            view = app.session.poll()
            app._present(view)
            # Aqua may keep producing native window events, so update() can
            # wait indefinitely for an empty event queue. Exercise mainloop
            # exactly as the real application does, with a timed check.
            root.after(250, root.quit)
            root.mainloop()
            app.panel.show_draft()
            width, height = root.winfo_screenwidth(), root.winfo_screenheight()
            app.sidebar.show(sidebar_box((0, 32, width, height - 48), width))
            app.strategy.show((0, 32, width, height - 48))
            app.panel.announcements.show()
            root.after(200, root.quit)
            root.mainloop()
            notices = app.panel.announcements
            announcement_ok = bool(notices.dialog.window.winfo_viewable() and notices.entries
                                   and notices.entries[0].version == arena_update.VERSION and not notices.unread)
            notices.close()
            card_count = len(app.snapshot['cards'])
            result = dict(version=arena_update.display_version(), main_panel=bool(root.winfo_exists()),
                          announcements=announcement_ok,
                          sidebar=bool(app.sidebar.current_box), strategy=app.strategy.visible,
                          card_count=card_count, history=bool(app.history),
                          loaded_art=sum(load_strip(c['id']) is not None for c in app.snapshot['cards'][:24]))
            if sys.platform == 'darwin':
                from PIL import Image, ImageDraw, ImageFont
                from arena_apple_capture import _vision_words
                from arena_battle_guide import Marker
                sample = Image.new('RGB', (540, 90), 'white')
                ImageDraw.Draw(sample).text((15, 8), 'Arena Companion', font=ImageFont.load_default(size=48),
                                            fill='black')
                words = [w['text'] for line in _vision_words(sample) for w in line['words']]
                result['vision'] = 'arena' in ''.join(words).casefold()
                app.layer.show((0, 40, 800, 520), markers=(Marker(1, 400, 250, 40, 40),))
                result['click_through'] = bool(app.layer.window and app.layer.window.ignoresMouseEvents())
                app.layer.hide()
            if feed:
                result['feed'] = arena_update.verify_manifest(feed.read_bytes())['version']
            if not all(result.values()):
                raise RuntimeError(f'Mac startup check failed: {result}')
            path.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
        finally:
            app.close()


def main():
    parser = argparse.ArgumentParser(description='炉石传说竞技场助手 · macOS')
    parser.add_argument('--check-startup', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--write-result', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--verify-feed', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--game-directory', type=Path)
    args = parser.parse_args()
    if args.check_startup:
        if args.write_result is None:
            parser.error('--check-startup needs --write-result')
        try:
            startup_check(args.write_result, args.verify_feed)
        except Exception as error:
            args.write_result.write_text(json.dumps({'error': str(error)}, ensure_ascii=False), encoding='utf-8')
            raise
        return
    root = tk.Tk()
    try:
        MacApp(root, HOME, directory=args.game_directory)
    except Exception as error:
        messagebox.showerror('竞技场助手启动失败', str(error), parent=root)
        root.destroy()
        raise
    root.mainloop()


if __name__ == '__main__':
    main()
