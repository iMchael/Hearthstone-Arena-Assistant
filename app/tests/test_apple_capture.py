"""macOS-only system APIs are mocked except for the on-device Vision smoke test."""

from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont

import arena_apple_capture as capture
import arena_ocr
import arena_vision


OBJC = SimpleNamespace(autorelease_pool=nullcontext)
WINDOW = capture._Window(51, 123, (-800, 25, 0, 525))


def window_info(pid=51, number=123, width=800, **overrides):
    return dict(kCGWindowOwnerPID=pid, kCGWindowLayer=0, kCGWindowNumber=number,
                kCGWindowBounds=dict(X=-800, Y=25, Width=width, Height=500), **overrides)


class AppleCaptureTests(unittest.TestCase):
    def test_window_selection_excludes_hidden_auxiliary_and_other_app_windows(self):
        rows = [window_info(number=2, width=500), window_info(), window_info(pid=12, width=2000),
                window_info(width=1200, kCGWindowIsOnscreen=False), window_info(width=1500, kCGWindowAlpha=0)]
        self.assertEqual(capture._largest_window(51, rows), WINDOW)
        self.assertIsNone(capture._largest_window(77, rows))

    def test_frontmost_process_must_be_the_game_before_window_enumeration(self):
        quartz = Mock(kCGWindowListOptionOnScreenOnly=1, kCGWindowListExcludeDesktopElements=2)
        quartz.CGWindowListCopyWindowInfo.return_value = [window_info()]
        appkit = Mock()
        front = appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        front.processIdentifier.return_value = 51
        with patch.dict(sys.modules, dict(AppKit=appkit, objc=OBJC, Quartz=quartz)):
            front.executableURL().lastPathComponent.return_value = 'Hearthstone Companion'
            self.assertIsNone(capture.game_bounds())
            quartz.CGWindowListCopyWindowInfo.assert_not_called()
            front.executableURL().lastPathComponent.return_value = 'Hearthstone'
            self.assertEqual(capture.game_bounds(), WINDOW.box)
            quartz.CGRequestScreenCaptureAccess.assert_not_called()

    def test_background_scan_never_requests_permission(self):
        quartz = Mock()
        quartz.CGPreflightScreenCaptureAccess.return_value = False
        quartz.CGRequestScreenCaptureAccess.return_value = True
        with patch.dict(sys.modules, dict(Quartz=quartz)), patch.object(capture.subprocess, 'run') as run:
            with self.assertRaisesRegex(arena_ocr.RecognitionError, '屏幕录制'):
                capture._capture(WINDOW)
            run.assert_not_called()
            quartz.CGRequestScreenCaptureAccess.assert_not_called()
            self.assertTrue(capture.request_capture_permission())
            quartz.CGRequestScreenCaptureAccess.assert_called_once()

    def test_specific_window_only_and_clean_up_when_focus_changes(self):
        quartz = Mock()
        quartz.CGPreflightScreenCaptureAccess.return_value = True
        with patch.dict(sys.modules, dict(Quartz=quartz)), patch.object(capture.subprocess, 'run') as run, \
                patch.object(capture, '_front_window', side_effect=[WINDOW, None]):
            def capture_file(args, **kwargs):
                self.assertEqual(args[:-1], ['/usr/sbin/screencapture', '-x', '-o', '-l', '123'])
                Image.new('RGB', (800, 500)).save(args[-1])

            run.side_effect = capture_file
            self.assertIsNone(capture._capture(WINDOW))
            self.assertFalse(Path(run.call_args.args[0][-1]).exists())

    def test_vision_coordinates_and_split_text_map_to_correct_tiles(self):
        vision = Mock()
        handler = vision.VNImageRequestHandler.alloc().initWithData_options_.return_value
        handler.performRequests_error_.return_value = True, None
        request = vision.VNRecognizeTextRequest.alloc().init()

        def observation(text, x, y):
            return SimpleNamespace(boundingBox=lambda: ((x, y), (.15, .15)),
                                   topCandidates_=lambda _: [SimpleNamespace(string=lambda: text)])

        request.results.return_value = [observation('术士', .2, .1), observation('法师', .4, .75),
                                        observation('奥秘', .05, .76)]
        with patch.dict(sys.modules, dict(objc=OBJC, Vision=vision, Foundation=Mock())):
            image = Image.new('RGB', (200, 40))
            self.assertEqual(capture.read_groups({'hud': {'first': image, 'last': image}}),
                             {'hud': {'first': ['奥秘法师'], 'last': ['术士']}})
        request.setRecognitionLanguages_.assert_called_once_with(['zh-Hans', 'en-US'])
        handler.performRequests_error_.return_value = False, object()
        with patch.dict(sys.modules, dict(objc=OBJC, Vision=vision, Foundation=Mock())):
            with self.assertRaises(arena_ocr.RecognitionError):
                capture._vision_words(image)

    def test_mac_ocr_dispatch_interleaves_lanes_and_respects_deadline(self):
        tile = Image.new('RGB', (120, 24))
        groups = {i: {j: tile for j in range(8)} for i in range(3)}
        with patch.object(sys, 'platform', 'darwin'), patch.object(capture, '_vision_words') as perform:
            self.assertEqual(arena_vision._read_groups(groups, deadline=0), {})
            perform.assert_not_called()
            perform.return_value = [{'words': [dict(x=50, y=y * 112 + 44, text=str(y))]} for y in range(3)]
            results = arena_vision._read_groups(groups)
            self.assertEqual([results[i][0] for i in range(3)], [['0'], ['1'], ['2']])
            self.assertEqual(perform.call_count, 2)

    def test_clipboard_png_three_columns_and_empty_clipboard(self):
        appkit = Mock()
        clipboard = appkit.NSPasteboard.generalPasteboard()
        data = BytesIO()
        Image.new('RGB', (601, 52)).save(data, format='PNG')
        clipboard.dataForType_.return_value = data.getvalue()
        cards = [{'id': str(i), 'name': name} for i, name in enumerate(('火球术', '寒冰箭', '冰锥术'))]
        readings = {'clipboard': {i: [card['name']] for i, card in enumerate(cards)}}
        with patch.dict(sys.modules, dict(objc=OBJC, AppKit=appkit)), patch.object(sys, 'platform', 'darwin'), \
                patch.object(capture, 'read_groups', return_value=readings) as read:
            self.assertEqual(arena_ocr.recognize_clipboard(cards, 'MAGE'), ['0', '1', '2'])
            tiles = read.call_args.args[0]['clipboard']
            self.assertEqual([tile.width for tile in tiles.values()], [200, 200, 201])
            clipboard.dataForType_.return_value = None
            with self.assertRaisesRegex(arena_ocr.RecognitionError, '剪贴板'):
                capture.recognize_clipboard(cards)

    def test_retina_and_window_title_bar_are_mapped_back_to_logical_points(self):
        image = Image.new('RGB', (1600, 1000))
        draw = ImageDraw.Draw(image)
        for x, color in zip((28, 68, 108), ((255, 95, 87), (254, 188, 45), (40, 200, 64))):
            draw.ellipse((x - 12, 16, x + 11, 39), fill=color)
        title = capture._title_height(image, 800)
        self.assertEqual(title, 56)
        display = capture._coordinates({'anchors': [(400, 200)], 'hitboxes': [(40, 100, 160, 200)]},
                                       WINDOW, image.size, title)
        self.assertEqual(display, {'anchors': [(200, 128)], 'hitboxes': [(20, 78, 80, 128)]})

    def test_scan_avoids_duplicate_ocr_and_discards_changed_or_stale_offers(self):
        scanner = capture.GameScanner([])
        frame = Image.new('RGB', (800, 500))
        response = dict(ids=['one', 'two', 'three'], anchors=[(200, 100), (400, 100), (600, 100)])
        with patch.object(capture, '_front_window', return_value=WINDOW) as foreground, \
                patch.object(capture, '_capture', return_value=frame) as grab, \
                patch.object(scanner.opening, 'recognize', return_value=None), \
                patch.object(scanner.ordinary, 'recognize', return_value=response) as read:
            self.assertEqual(scanner.scan(), response)
            self.assertIsNone(scanner.scan())
            self.assertTrue(scanner.unchanged)
            read.assert_called_once()
            grab.side_effect = [frame, Image.new('RGB', frame.size, 'white')]
            self.assertIsNone(scanner.scan(force=True))
            self.assertFalse(scanner.unchanged)
            self.assertEqual(read.call_count, 2)
            foreground.return_value = None
            self.assertIsNone(scanner.scan())
            self.assertFalse(scanner.unchanged)
            self.assertEqual(grab.call_count, 5)

    def test_deck_and_editor_reports_reuse_shared_recognizers(self):
        scanner = capture.GameScanner([])
        frame = Image.new('RGB', (800, 500))
        deck = {'deck_count': 32, 'visible_deck': ['one', 'two']}
        edit = dict(deck, redraft_edit=True, removed_deck=['three'])
        with patch.object(capture, '_front_window', return_value=WINDOW), \
                patch.object(capture, '_capture', return_value=frame), \
                patch.object(scanner.opening, 'recognize', return_value=None), \
                patch.object(scanner.ordinary, 'recognize', return_value=None), \
                patch.object(scanner.ordinary, 'recognize_deck', return_value=deck) as read, \
                patch.object(capture, 'recognize_editor', return_value=edit) as editor:
            self.assertEqual(scanner.scan('MAGE', include_deck=True, redraft=True, known_count=32), deck)
            read.assert_called_once_with(frame, class_name='MAGE', redraft=True, known_count=32, recover=False)
            self.assertEqual(scanner.scan(redraft_edit=True, cut_pool=['one', 'two', 'three'], known_count=32), edit)
            editor.assert_called_once_with(frame, scanner.ordinary, ['one', 'two', 'three'], 32)

    @unittest.skipUnless(sys.platform == 'darwin', 'requires the native Apple Vision framework')
    def test_native_vision_reads_sample_without_screen_recording(self):
        image = Image.new('RGB', (540, 90), 'white')
        ImageDraw.Draw(image).text((15, 8), 'Arena Companion', font=ImageFont.load_default(size=48), fill='black')
        lines = capture._vision_words(image)
        self.assertIn('arena', ''.join(word['text'] for line in lines for word in line['words']).casefold())
