from collections import Counter
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from arena_redraft_vision import _edit_state, _observe_rows, _remove_one, recognize_editor


class RedraftEditorVisionTest(unittest.TestCase):
    def test_editor_caption_requires_a_real_footer_to_change_count(self):
        caption = {'caption-high-raw': ['从你的套牌中弃掉5张牌：']}
        self.assertEqual(_edit_state(caption, 35), (True, None))
        self.assertEqual(_edit_state({**caption, 'count-tight-raw': ['34 / 30']}, 35), (True, 34))
        self.assertEqual(_edit_state({**caption, 'count-tight-raw': ['36 / 30']}, 35), (True, None))
        self.assertEqual(_edit_state({**caption, 'count-tight-raw': ['34 / 30'],
                                      'count-wide-raw': ['33 / 30']}, 35), (True, None))

    def test_ordinary_draft_and_deck_view_do_not_enter_editing(self):
        for caption in ('为你的套牌选择新卡牌（3/5）：', '为你的套牌选择一张牌', '查看套牌'):
            self.assertEqual(_edit_state({'caption-high-raw': [caption], 'count-tight-raw': ['30/30']}, 35),
                             (False, None))

    def test_countless_editor_keeps_missing_evidence_explicit(self):
        image = Image.new('RGB', (1600, 900))
        with patch('arena_redraft_vision._read_groups', return_value={
            'editor': {'caption-high-raw': ['从你的套牌中弃掉5张牌']}
        }):
            self.assertEqual(recognize_editor(image, SimpleNamespace(last_draft=None), ('A',) * 35, 35),
                             {'redraft_edit': True})

    def test_visible_middle_deletion_and_restoration_require_two_frames(self):
        before = tuple((str(ix), 1) for ix in range(8))
        after = before[:3] + before[4:] + (('8', 1),)
        pool = Counter(str(ix) for ix in range(35))
        reader = SimpleNamespace()
        self.assertEqual(_observe_rows(reader, pool, 35, before, ()), ())
        self.assertIsNone(_observe_rows(reader, pool, 34, after, None))
        self.assertEqual(_observe_rows(reader, pool, 34, after, None), ('3',))
        self.assertIsNone(_observe_rows(reader, pool, 35, before, None))
        self.assertEqual(_observe_rows(reader, pool, 35, before, None), ())

    def test_duplicate_copy_decrement_and_scroll(self):
        before = [('W', 1), ('X', 1), ('Y', 2), ('Z', 1), ('P', 1), ('Q', 1), ('R', 1)]
        self.assertEqual(_remove_one(before, [*before[:2], ('Y', 1), *before[3:]]), 'Y')
        self.assertIsNone(_remove_one(before, before[1:] + [('S', 1)]))
        self.assertIsNone(_remove_one(before, before[:2] + [None] + before[3:]))

    @unittest.skipUnless(os.environ.get('ARENA_TEST_EDITOR_OCR'), 'optional Windows OCR integration')
    def test_real_ocr_of_localized_editor_fixture(self):
        from arena_vision import Recognizer

        font_path = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'Fonts/msyh.ttc'
        for height in (720, 1080, 2088):
            w = round(height * 1.82)
            image = Image.new('RGB', (w, height), '#401918')
            draw = ImageDraw.Draw(image)
            font = ImageFont.truetype(str(font_path), round(height * .025))
            draw.text((w / 2 - height * .36, height * .103), '从你的套牌中弃掉5张牌：',
                      fill='#ffffeb', font=font)
            draw.text((w / 2 + height * .407, height * .963), '34/30', fill='white', font=font, anchor='lm')
            with self.subTest(height=height):
                report = recognize_editor(image, Recognizer([]), ('A',) * 35, 35)
                self.assertEqual(report, {'redraft_edit': True, 'deck_count': 34})
