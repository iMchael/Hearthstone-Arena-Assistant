import ctypes as ct
from ctypes import wintypes as wt
import os
import tkinter as tk
import unittest

from arena_glass import MAIN_OPACITY, SIDEBAR_OPACITY
from arena_battle_strategy_ui import BattleStrategyPanel
from arena_sidebar import DeckSidebar
from arena_ui import ArenaWindow
from scoring import rank_offers


@unittest.skipUnless(os.name == "nt", "Requires Windows")
class GlassWindowTests(unittest.TestCase):
    def test_desktop_and_both_side_windows_default_to_full_opacity(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        ArenaWindow(root, lambda: {"cards": [], "stats": []}, rank_offers, rules=[])
        sidebar = DeckSidebar(root)
        self.addCleanup(sidebar.close)
        strategy = BattleStrategyPanel(root)
        self.addCleanup(strategy.close)
        sidebar.show((600, 140, 855, 620))
        strategy.show((30, 40, 1100, 730))
        root.update()

        user = ct.WinDLL("user32", use_last_error=True)
        read_layer = user.GetLayeredWindowAttributes
        read_layer.argtypes = (wt.HWND, ct.POINTER(wt.DWORD), ct.POINTER(ct.c_ubyte), ct.POINTER(wt.DWORD))
        read_layer.restype = wt.BOOL
        user.GetWindowLongW.argtypes = (wt.HWND, ct.c_int)
        user.GetWindowLongW.restype = ct.c_long
        for window, handle, configured in ((root, int(root.wm_frame(), 0), MAIN_OPACITY),
                                           (sidebar.window, sidebar.hwnd, SIDEBAR_OPACITY),
                                           (strategy.window, strategy.hwnd, SIDEBAR_OPACITY)):
            self.assertEqual(float(window.attributes("-alpha")), configured)
            self.assertEqual(configured, 1.0)
            self.assertTrue(user.GetWindowLongW(handle, -20) & 0x00080000)  # WS_EX_LAYERED
            alpha, flags = ct.c_ubyte(), wt.DWORD()
            self.assertTrue(read_layer(handle, None, ct.byref(alpha), ct.byref(flags)))
            self.assertEqual(2, flags.value)
            self.assertAlmostEqual(configured, alpha.value / 255, delta=1 / 255)
