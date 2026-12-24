import tkinter as tk
import unittest

from arena_announcement_ui import AnnouncementDialog
from arena_announcements import Entry


class AnnouncementUITests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.closed = []
        self.dialog = AnnouncementDialog(self.root, on_close=lambda: self.closed.append(self.dialog.window))
        self.entries = tuple(Entry(f"3.{number}.0", "2026-12-24", ("优化选牌。", "改进策略。"))
                             for number in range(27, 21, -1))

    def show(self, current="3.26.0", entries=None):
        self.dialog.show(self.entries if entries is None else entries, current)
        self.root.update()
        return self.dialog.window

    def test_single_window_names_current_and_new_and_limits_history(self):
        win = self.show()
        self.assertIsNone(win.grab_current())
        self.assertTrue(win.winfo_viewable())
        self.assertEqual(self.root.state(), "withdrawn")
        text = self.dialog._log.get("1.0", "end")
        self.assertEqual(text.count("2026-12-24"), 5)
        self.assertEqual(text.count("•"), 10)
        self.assertIn("3.27.0   新版本", text)
        self.assertIn("3.26.0   已安装", text)
        self.assertNotIn("3.22.0", text)
        self.assertIs(win, self.show("3.27.0 · 修订 2"))
        self.assertNotIn("新版本", self.dialog._log.get("1.0", "end"))
        self.assertIn("3.27.0   已安装", self.dialog._log.get("1.0", "end"))
        self.dialog.close()
        self.assertIsNone(self.dialog.window)
        self.assertEqual(self.closed, [])

    def test_long_text_scrolls_without_moving_acknowledgement(self):
        data = (Entry("3.26.0", "2026-12-24", ("战斗策略。" * 30,) * 3),) * 5
        win = self.show(entries=data)
        win.geometry("348x310")
        self.root.update()
        log = self.dialog._log
        self.assertEqual(log.cget("state"), "disabled")
        self.assertLess(log.yview()[1], 1)
        log.yview_moveto(1)
        self.root.update()
        self.assertGreater(log.yview()[0], 0)
        self.assertIs(win, self.show(entries=data))
        self.assertGreater(log.yview()[0], 0)
        self.show()
        self.assertEqual(log.yview()[0], 0)
        button = next(b for row in win.winfo_children() for b in row.winfo_children()
                      if isinstance(b, tk.Button) and b.cget("text") == "知道了")
        self.assertTrue(button.winfo_viewable())
        self.assertLess(button.winfo_rooty() - win.winfo_rooty(), win.winfo_height())
        button.invoke()
        self.assertEqual(self.closed, [None])

    def test_native_close_and_escape_clear_window_before_callback(self):
        win = self.show()
        win.tk.call(win.protocol("WM_DELETE_WINDOW"))
        self.assertEqual(self.closed, [None])
        win = self.show()
        self.assertTrue(win.bind("<Escape>"))
        self.dialog._dismiss()
        self.assertEqual(self.closed, [None, None])
