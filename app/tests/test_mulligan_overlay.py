import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import unittest

from PIL import Image, ImageDraw

from arena_mulligan_overlay import MulliganOverlay, locate_mulligan_anchors, mulligan_labels, render_mulligan_overlay


def opening_frame(count, *, step=.318):
    frame = Image.new('RGB', (1520, 900), '#1a2030')
    draw = ImageDraw.Draw(frame)
    for index in range(count):
        x = round(frame.width / 2 + ((index - (count - 1) / 2) * step - .105) * frame.height)
        y = round(.352 * frame.height)
        draw.polygon(((x - 22, y), (x, y - 22), (x + 22, y), (x, y + 22)), fill='#3194ec')
        draw.rectangle((x - 7, y - 9, x + 7, y + 9), fill='#fffafa')
    return frame


def plan(count):
    choices = [dict(choice_index=i, recommended=i % 2 == 0, keep_score=67 if i % 2 == 0 else 34)
               for i in range(count)]
    choices[0].update(keep_rate=.625, keep_count=25, keep_samples=40, keep_source='本机日志')
    return {'status': 'mulligan', 'going_first': count == 3, 'choice_rows': choices}


class MulliganOverlayTests(unittest.TestCase):
    def test_visual_layout_three_four_and_empty(self):
        for count, step in ((3, .380), (4, .318), (4, .258)):
            frame = opening_frame(count, step=step)
            anchors = locate_mulligan_anchors(frame, count)
            self.assertEqual(count, len(anchors))
            for index, (x, y) in enumerate(anchors):
                want = frame.width / 2 + (index - (count - 1) / 2) * step * frame.height
                self.assertLess(abs(x - want), 12)
                self.assertTrue(245 < y < 285)
        self.assertIsNone(locate_mulligan_anchors(Image.new('RGB', (1520, 900)), 3))
        self.assertIsNone(locate_mulligan_anchors(opening_frame(3, step=.38), 4))

    def test_kept_observations_are_not_model_percentages(self):
        self.assertEqual(('留', '实测保留率 62.5% · 25/40', '模型建议 67 分'),
                         mulligan_labels(plan(3)['choice_rows'][0]))
        self.assertEqual(('换', '实测保留率 17.2% · 样本 12', '模型建议 30 分'),
                         mulligan_labels(dict(recommended=False, keep_rate=.172, keep_samples=12, keep_score=30)))
        self.assertEqual(('待核对', '实测保留率 暂无', '模型建议 待核对'),
                         mulligan_labels(dict(recommended=None, keep_rate=1, keep_samples=0, keep_score=60)))

    def test_render_stays_above_each_card_without_filling_gaps(self):
        frame = opening_frame(4)
        anchors = locate_mulligan_anchors(frame, 4)
        (left, top), band = render_mulligan_overlay(frame, anchors, plan(4))
        self.assertLess(top + band.height, min(y for _, y in anchors))
        self.assertTrue(all(band.getpixel((x - left, band.height // 2))[3] > 200 for x, _ in anchors))
        for a, b in zip(anchors, anchors[1:]):
            self.assertEqual(0, band.getpixel(((a[0] + b[0]) // 2 - left, band.height // 2))[3])
        malformed = plan(4)
        malformed['choice_rows'][1]['choice_index'] = 0
        self.assertIsNone(render_mulligan_overlay(frame, anchors, malformed))
        self.assertIsNone(render_mulligan_overlay(frame, anchors, {**plan(4), 'status': 'ready'}))

    @unittest.skipUnless(os.name == 'nt', 'Windows native layer')
    def test_native_overlay_stays_click_through_and_hides_without_prompt(self):
        user = ct.WinDLL('user32')
        user.GetWindowLongW.argtypes = (wt.HWND, ct.c_int)
        user.IsWindowVisible.argtypes = (wt.HWND,)
        layer = MulliganOverlay()
        self.addCleanup(layer.close)
        frame = opening_frame(3, step=.38)
        self.assertTrue(layer.show((20, 40), frame, plan(3)))
        style = user.GetWindowLongW(layer.hwnd, -20)
        self.assertEqual(0x08080028, style & 0x08080028)
        self.assertTrue(user.IsWindowVisible(layer.hwnd))
        self.assertFalse(layer.show((20, 40), frame, {'status': 'waiting'}))
        self.assertFalse(user.IsWindowVisible(layer.hwnd))

    def test_real_opening_with_replacement_marked(self):
        fixture = os.environ.get('ARENA_MULLIGAN_VISION_FIXTURE')
        if not fixture or not Path(fixture).is_file():
            self.skipTest('optional original screenshot of a three-card opening')
        with Image.open(fixture) as frame:
            anchors = locate_mulligan_anchors(frame, 3)
            self.assertEqual(3, len(anchors))
            for (x, y), fraction in zip(anchors, (.19, .49, .79)):
                self.assertLess(abs(x / frame.width - fraction), .03)
                self.assertTrue(.29 < y / frame.height < .33)
            self.assertIsNotNone(render_mulligan_overlay(frame, anchors, plan(3)))
