import tkinter as tk
import unittest

from arena_ui import ArenaWindow
from arena_update_ui import UpdateDialog


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


def button(parent, caption):
    return next(item for item in widgets(parent)
                if isinstance(item, tk.Button) and item.cget("text") == caption)


class UpdateUITests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.actions = []
        self.dialog = UpdateDialog(
            self.root, on_install=lambda: self.actions.append("install"),
            on_close=lambda: self.actions.append("close"),
            on_retry=lambda: self.actions.append("retry"),
            on_cancel=lambda: self.actions.append("cancel"))

    def test_bulletin_button_shows_unread_and_can_reopen_from_update_offer(self):
        from arena_announcements import AnnouncementCenter
        from tempfile import TemporaryDirectory
        news = AnnouncementCenter(self.root, self.enterContext(TemporaryDirectory()))
        ArenaWindow(self.root, lambda: {"cards": [], "metadata": {}}, None, rules={},
                    check_updates=lambda: None, announcements=news, update_version=news.current)
        self.root.deiconify()
        self.root.update()
        badge = button(self.root, "更新公告 · 新")
        self.assertTrue(badge.winfo_viewable())
        badge.invoke()
        self.assertTrue(news.open)
        self.assertEqual(badge.cget("text"), "更新公告")
        news.close()
        dialog = UpdateDialog(self.root, on_install=lambda: None, on_close=lambda: None,
                              on_retry=lambda: None, on_cancel=lambda: None)
        dialog.on_announcements = news.show
        dialog.show_offer(news.current, "99.0.0", "示例", 101)
        button(dialog.window, "更新公告").invoke()
        self.assertTrue(news.open)
        self.assertEqual(dialog.state, "offer")
        news.close()
        dialog.close()

    def test_check_button_displays_version_and_works_with_live_status(self):
        ArenaWindow(self.root, lambda: {"cards": [], "metadata": {}}, None, rules={},
                    live_toggle=lambda enabled: None, update_version="3.23.0",
                    check_updates=lambda: self.actions.append("check"))
        self.root.deiconify()
        self.root.update()
        check = button(self.root, "检查更新")
        self.assertTrue(check.winfo_viewable())
        self.assertTrue(any(isinstance(item, tk.Label) and item.cget("text") == "3.23.0"
                            for item in widgets(check.master)))
        check.invoke()
        self.assertEqual(self.actions, ["check"])

    def test_offer_visible_above_hidden_tray_without_grab_or_forcing_a_download(self):
        dialog = self.dialog
        dialog.show_checking("3.22.0")
        prompt = dialog.window
        dialog.show_offer("3.22.0", "3.23.0", "新版本说明\n" * 800, 10485760)
        self.root.update()
        self.assertIs(prompt, dialog.window)
        self.assertEqual(self.root.state(), "withdrawn")
        self.assertTrue(prompt.winfo_viewable())
        self.assertIsNone(prompt.grab_current())
        self.assertLess(prompt.winfo_height(), prompt.winfo_screenheight())
        self.assertTrue(button(prompt, "自动更新").winfo_viewable())
        button(prompt, "稍后").invoke()
        self.assertEqual(self.actions, ["close"])
        self.assertIsNone(dialog.window)
        dialog.show_offer("3.22.0", "3.23.0", "", 0)
        button(dialog.window, "自动更新").invoke()
        self.assertEqual(self.actions, ["close", "install"])

    def test_download_window_close_and_cancel_both_request_cancellation(self):
        dialog = self.dialog
        dialog.show_progress(0, 0)
        bar = dialog.bar
        dialog.show_progress(50, 100)
        self.assertIs(dialog.bar, bar)
        self.assertIn("50%", dialog.progress.cget("text"))
        win = dialog.window
        win.tk.call(win.protocol("WM_DELETE_WINDOW"))
        self.assertIsNone(dialog.window)
        dialog.show_progress(1, 10)
        button(dialog.window, "取消下载").invoke()
        self.assertEqual(self.actions, ["cancel", "cancel"])

    def test_retry_waiting_and_silent_close(self):
        dialog = self.dialog
        dialog.show_error("连接 GitHub 失败")
        button(dialog.window, "重试").invoke()
        dialog.show_current("3.23.0")
        dialog.close()
        dialog.close()
        self.assertEqual(self.actions, ["retry"])
        dialog.show_waiting("对局结束后可继续。")
        button(dialog.window, "取消更新").invoke()
        self.assertEqual(self.actions, ["retry", "close"])
