import os
from pathlib import Path
import unittest

from arena_ocr import RecognitionError, match_columns, read_columns


CARDS = [
    {'id': 'BE_013', 'name': '克苏恩，帝国之眼', 'name_en': "C'Thun, Eye of the Empire", 'classes': ['NEUTRAL']},
    {'id': 'BE_856', 'name': '弗蕾亚，翡翠构筑师', 'classes': ['DRUID']},
    {'id': 'TIME_064', 'name': '时空领主戴欧斯', 'classes': ['NEUTRAL']},
    {'id': 'BE_090', 'name': '基希克斯', 'classes': ['NEUTRAL'], 'pool_status': 'removed'},
]


class OcrTests(unittest.TestCase):
    def test_rejoins_spaces_and_punctuation_in_order(self):
        columns = [['克 苏 恩，帝 国 之 眼'], ['弗蕾亚', '翡翠构筑师'], ['时 空 领 主 戴 欧 斯']]
        self.assertEqual(match_columns(columns, CARDS, 'DRUID'), ['BE_013', 'BE_856', 'TIME_064'])

    def test_rejoins_split_glyphs_in_cropped_title_bands(self):
        cards = [dict(id=str(i), name=name) for i, name in enumerate(('悼词宣诵者', '青铜雏龙', '苦痛侍僧'))]
        columns = [['悼讠司宣讠甬者'], ['青钅同刍隹龙'], ['苦痛亻寺亻曾']]
        self.assertEqual(match_columns(columns, cards, 'DRUID'), ['0', '1', '2'])

    def test_accepts_confident_english_name_and_preserves_duplicates(self):
        columns = [["C'Thun, Eye of the Empirc"], ['时空领主戴欧斯'], ['时空领主戴欧斯']]
        self.assertEqual(match_columns(columns, CARDS, 'DRUID'), ['BE_013', 'TIME_064', 'TIME_064'])

    def test_rejects_unknown_or_removed_cards(self):
        with self.assertRaisesRegex(RecognitionError, '1、2'):
            match_columns([['基希克斯'], ['乱码'], ['时空领主戴欧斯']], CARDS, 'DRUID')

    def test_rejects_a_column_with_multiple_exact_cards(self):
        with self.assertRaisesRegex(RecognitionError, '第 1 列'):
            match_columns([['克苏恩，帝国之眼', '时空领主戴欧斯'], ['时空领主戴欧斯'], ['时空领主戴欧斯']], CARDS, 'DRUID')

    @unittest.skipUnless(os.environ.get('ARENA_OCR_FIXTURE'), '需显式提供 Windows OCR 测试图片')
    def test_actual_windows_ocr(self):
        columns = read_columns(Path(os.environ['ARENA_OCR_FIXTURE']))
        self.assertEqual(match_columns(columns, CARDS, 'DRUID'), ['BE_013', 'BE_856', 'TIME_064'])
