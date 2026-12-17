import ctypes as ct
from ctypes import wintypes as wt
import os
import tkinter as tk
import unittest

from arena_battle_strategy_ui import BattleStrategyPanel
from arena_floating import fit_box, gesture_box, work_area
from arena_sidebar import DeckSidebar

if os.name == "nt":
    from arena_capture import user32


class PlacementMathTests(unittest.TestCase):
    def test_drag_and_resize_inside_a_monitor_with_negative_coordinates(self):
        work = (-1920, -100, 0, 940)
        start = (-950, 0, -650, 400)
        self.assertEqual(gesture_box(start, "move", (-1200, -100), work, (240, 280)),
                         (-1920, -100, -1620, 300))
        self.assertEqual(gesture_box(start, "nw", (210, 310), work, (240, 280)),
                         (-890, 120, -650, 400))
        self.assertEqual(gesture_box(start, "se", (1700, 900), work, (240, 280)),
                         (-950, 0, 0, 940))
        self.assertEqual(gesture_box(start, "e", (-150, 50), work, (240, 280)),
                         (-950, 0, -710, 400))

    def test_disconnected_monitor_moves_custom_rectangle_into_available_work_area(self):
        self.assertEqual(fit_box((-1500, -200, -1100, 350), (0, 0, 1280, 720), (240, 280)),
                         (0, 0, 400, 550))


@unittest.skipUnless(os.name == "nt", "Requires Windows")
class NativePlacementTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(self.root.destroy)
        self.root.withdraw()

    def get_box(self, panel):
        rectangle = wt.RECT()
        self.assertTrue(user32.GetWindowRect(panel.hwnd, ct.byref(rectangle)))
        return rectangle.left, rectangle.top, rectangle.right, rectangle.bottom

    def assert_opaque_layer(self, panel):
        read_layer = user32.GetLayeredWindowAttributes
        read_layer.argtypes = (wt.HWND, ct.POINTER(wt.DWORD), ct.POINTER(ct.c_ubyte), ct.POINTER(wt.DWORD))
        read_layer.restype = wt.BOOL
        alpha, flags = ct.c_ubyte(), wt.DWORD()
        self.assertTrue(read_layer(panel.hwnd, None, ct.byref(alpha), ct.byref(flags)))
        self.assertEqual((255, 2), (alpha.value, flags.value))

    def drag(self, widget, delta):
        x0, y0 = widget.winfo_rootx() + 2, widget.winfo_rooty() + 2
        args = dict(x=2, y=2)
        widget.event_generate("<ButtonPress-1>", rootx=x0, rooty=y0, **args)
        after = dict(rootx=x0 + delta[0], rooty=y0 + delta[1])
        widget.event_generate("<B1-Motion>", **args, **after)
        widget.event_generate("<ButtonRelease-1>", **args, **after)
        self.root.update()

    def verify_panel(self, panel_type, visible):
        closed, saved = [], []
        work = work_area((0, 0, 1, 1))
        left, top, _, _ = work
        box = (left + 150, top + 90, left + 480, top + 490)
        different_anchor = (left + 270, top + 170, left + 780, top + 670)
        panel = panel_type(self.root, custom_box=box, on_close=lambda: closed.append(True), on_geometry=saved.append)
        self.addCleanup(panel.close)
        panel.show(different_anchor)
        self.root.update()
        self.assertEqual(self.get_box(panel), box)
        self.assert_opaque_layer(panel)
        previous_foreground = user32.GetForegroundWindow()

        self.drag(panel.heading, (28, 33))
        moved = (box[0] + 28, box[1] + 33, box[2] + 28, box[3] + 33)
        self.assertEqual(self.get_box(panel), moved)
        self.assertEqual(panel.custom_box, moved)
        self.assertEqual(saved, [moved])

        self.drag(panel._placement._grips[-1], (45, 51))
        resized = (*moved[:2], moved[2] + 45, moved[3] + 51)
        self.assertEqual(self.get_box(panel), resized)
        self.assertEqual(panel.custom_box, resized)
        self.assertEqual(saved, [moved, resized])

        panel.show(box)
        panel.hide()
        self.assertEqual(closed, [])
        panel.show(different_anchor)
        self.root.update()
        self.assertEqual(self.get_box(panel), resized)
        self.assertEqual(user32.GetForegroundWindow(), previous_foreground)
        self.assert_opaque_layer(panel)
        panel.close_button.invoke()
        self.assertFalse(getattr(panel, visible))
        self.assertEqual(closed, [True])
        self.assertEqual(panel.custom_box, resized)

        panel.reset_placement()
        self.assertIsNone(panel.custom_box)
        self.assertIsNone(saved[-1])
        panel.show(different_anchor)
        self.root.update()
        self.assertNotEqual(self.get_box(panel), resized)

    def test_right_tracker_drag_resize_hiding_and_reset(self):
        self.verify_panel(DeckSidebar, "_visible")

    def test_left_strategy_drag_resize_hiding_and_reset(self):
        self.verify_panel(BattleStrategyPanel, "visible")
