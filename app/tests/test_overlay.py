import ctypes as ct
from ctypes import wintypes as wt
import os
import unittest
from unittest.mock import patch

from PIL import Image

from arena_overlay import Overlay, render_overlay, render_pending


def _inputs():
    return (Image.new("RGB", (960, 640), (93, 35, 41)), [(240, 160), (410, 160), (580, 160)],
            [{"score": 54.1}, {"score": 91.6, "recommended": True}, {"score": 61.9}])


class RenderingTests(unittest.TestCase):
    def test_waiting_card_leaves_the_center_prompt_clear(self):
        image, anchors, _ = _inputs()
        (left, top), first = render_pending(image, anchors, .2)
        _, later = render_pending(image, anchors, 2.7, retrying=True)
        self.assertLess(top + first.height, anchors[0][1])
        self.assertAlmostEqual(left + first.width / 2, anchors[0][0], delta=1)
        self.assertNotEqual(first.tobytes(), later.tobytes())
        self.assertLess(first.getpixel((0, 0))[3], 60)

    def test_expired_wait_updates_seconds_without_animating_the_track(self):
        image, anchors, _ = _inputs()
        _, first = render_pending(image, anchors, 6.5, exhausted=True)
        _, later = render_pending(image, anchors, 38.0, exhausted=True)
        track = (0, round(first.height * .625), first.width, first.height)
        self.assertNotEqual(first.tobytes(), later.tobytes())
        self.assertEqual(first.crop(track).tobytes(), later.crop(track).tobytes())

    def test_positions_follow_card_centers_with_transparent_gaps(self):
        image, anchors, scores = _inputs()
        (left, top), band = render_overlay(image, anchors, scores)
        self.assertLessEqual(top + band.height, min(y for _, y in anchors))
        sample_y = band.height // 2
        for x, _ in anchors:
            self.assertGreater(band.getpixel((x - left, sample_y))[3], 180)
        self.assertEqual(0, band.getpixel((325 - left, sample_y))[3])
        self.assertEqual((0, 255), band.getchannel("A").getextrema())

    def test_at_most_one_recommendation_badge(self):
        image, anchors, scores = _inputs()
        expected = render_overlay(image, anchors, scores)
        scores[-1]["recommended"] = True
        actual = render_overlay(image, anchors, scores)
        self.assertEqual(expected[0], actual[0])
        self.assertEqual(expected[1].tobytes(), actual[1].tobytes())

    def test_missing_score_draws_a_placeholder_in_original_slot_without_recommendation(self):
        image, anchors, scores = _inputs()
        scores[0]['score'] = None
        with patch('arena_overlay._pill', side_effect=lambda *_args, **_kwargs: (0, 0, Image.new('RGBA', (1, 1)))) as pill:
            render_overlay(image, anchors, scores)
        self.assertEqual([call.args[1:4] for call in pill.call_args_list],
                         [(anchors[0], '—', False), (anchors[1], '91.6', False), (anchors[2], '61.9', False)])

    def test_rejects_mismatched_invalid_and_offscreen_input(self):
        image, anchors, scores = _inputs()
        with self.assertRaises(ValueError):
            render_overlay(image, anchors[:-1], scores)
        with self.assertRaises(ValueError):
            render_overlay(image, [(-1, 160), *anchors[1:]], scores)
        with self.assertRaises(ValueError):
            render_overlay(image, anchors, [*scores[:-1], {"score": float("nan")}])


@unittest.skipUnless(os.name == "nt", "Requires Windows")
class WindowTests(unittest.TestCase):
    def test_native_styles_exact_bounds_and_visibility(self):
        overlay = Overlay()
        self.addCleanup(overlay.close)
        user = ct.WinDLL("user32", use_last_error=True)
        user.GetWindowLongW.argtypes = (wt.HWND, ct.c_int)
        user.GetWindowLongW.restype = wt.LONG
        user.IsWindowVisible.argtypes = (wt.HWND,)
        user.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
        user.GetForegroundWindow.restype = wt.HWND
        user.WindowFromPoint.argtypes = (wt.POINT,)
        user.WindowFromPoint.restype = wt.HWND
        user.SetThreadDpiAwarenessContext.argtypes = (ct.c_void_p,)
        user.SetThreadDpiAwarenessContext.restype = ct.c_void_p
        foreground = user.GetForegroundWindow()
        styles = user.GetWindowLongW(overlay.hwnd, -20)
        expected_styles = 0x80000 | 0x20 | 0x08000000 | 0x80
        self.assertEqual(expected_styles, styles & expected_styles)
        image, anchors, scores = _inputs()
        previous = user.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
        try:
            for origin in ((110, 85), (-480, 70)):
                probe = wt.POINT(origin[0] + anchors[1][0], origin[1] + anchors[1][1] - 17)
                window_under_score = user.WindowFromPoint(probe)
                overlay.show(origin, image, anchors, scores)
                self.assertTrue(user.IsWindowVisible(overlay.hwnd))
                self.assertEqual(foreground, user.GetForegroundWindow())
                self.assertEqual(window_under_score, user.WindowFromPoint(probe))
                rect = wt.RECT()
                self.assertTrue(user.GetWindowRect(overlay.hwnd, ct.byref(rect)))
                (left, top), band = render_overlay(image, anchors, scores)
                self.assertEqual((origin[0] + left, origin[1] + top, band.width, band.height),
                                 (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top))
            overlay.hide()
            self.assertFalse(user.IsWindowVisible(overlay.hwnd))
        finally:
            if previous:
                user.SetThreadDpiAwarenessContext(previous)
