import tempfile
import unittest
from datetime import date, timedelta
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

import arena_data as data


class ArenaDataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.cache = Path(self.temporary.name)
        today = patch.object(data, "_today", return_value=data.VERIFIED + timedelta(days=3))
        today.start()
        self.addCleanup(today.stop)

    def load(self):
        return data.load_data(cache_dir=self.cache)

    def fixture_csv(self, *rows):
        target = self.cache / "sample.csv"
        target.write_text(",".join(data.CSV_COLUMNS) + "\n" + "\n".join(rows), encoding="utf-8")
        return target

    def test_packaged_snapshot_reproduces_source_metrics(self):
        snapshot = self.load()
        self.assertEqual(snapshot["metadata"]["build"], "258741")
        cards = {card["id"]: card for card in snapshot["cards"]}
        self.assertEqual(cards["BE_090"]["pool_status"], "removed")
        self.assertEqual(cards["BE_201"]["name"], "冰冷恶兆")
        rows = [r for r in snapshot["stats"] if r["id"] == "BE_201" and r["class_name"] == "MAGE"]
        by_mode = {row["mode"]: row for row in rows}
        self.assertEqual(by_mode[""]["tier"], 102)
        self.assertAlmostEqual(by_mode["underground"]["win_rate"], .501)
        self.assertAlmostEqual(by_mode["underground"]["deck_rate"], .518)
        self.assertEqual(by_mode["underground"]["sample_size"], 1270)
        self.assertNotIn("pick_rate", by_mode["underground"])
        self.assertNotIn("arena", by_mode)

    def test_normalization_preserves_zero_and_leaves_missing_minion_stats_unknown(self):
        base = {"collectible": True, "type": "MINION", "name": "测试随从"}
        raw = [dict(base, id="MISSING", dbfId=1, health=1),
               dict(base, id="ZERO", dbfId=2, cost=0, attack=0, health=1)]
        missing, zero = data.normalize_cards(raw, [], [])
        self.assertIsNone(missing["cost"])
        self.assertIsNone(missing["attack"])
        self.assertEqual((zero["cost"], zero["attack"], zero["health"]), (0, 0, 1))

    def test_incomplete_html_fails_instead_of_emptying_cache(self):
        with self.assertRaises(ValueError):
            data.parse_tier_page('<section class="tierlist" id="mage"></section>')
        with patch("arena_opening_source.refresh_opening", return_value=[]), patch(
            "arena_pool_update.refresh_pool", return_value=[]), patch.object(
            data, "_get", side_effect=[("<html>incomplete</html>", {}), OSError("network unavailable")]
        ):
            refreshed = data.refresh_data(cache_dir=self.cache)
        self.assertEqual(len(refreshed["metadata"]["refresh_errors"]), 2)
        self.assertGreater(len(refreshed["stats"]), 9000)

    def test_imported_cn_beats_public_on_same_card_mode_and_class(self):
        target = self.fixture_csv("131200,MAGE,underground,37.2,2026-12-04,CN,55%,37%,,230")
        updated = data.import_stats(target, cache_dir=self.cache)
        rows = [r for r in updated["stats"] if (r["id"], r["class_name"], r["mode"]) == ("BE_201", "MAGE", "underground")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["region"], "CN")
        self.assertEqual(rows[0]["pick_rate"], .37)
        self.assertEqual(rows[0]["sample_size"], 230)
        self.assertNotIn("deck_rate", rows[0])

    def test_invalid_csv_keeps_last_good_file(self):
        good = "BE_201,MAGE,arena,37.2,2026-12-04,CN,55%,37%,,230"
        data.import_stats(self.fixture_csv(good), cache_dir=self.cache)
        prior = (self.cache / "imported-stats.json").read_bytes()
        for bad in (
            good.replace(",230", ","), good.replace("2026-12-04", "2026-11-29"),
            good.replace("37.2", "37.0"), good.replace("55%", "55"), good.replace("55%", "NaN"),
            good.replace("BE_201", "BE_090"), good.replace(",arena", ",standard"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                data.import_stats(self.fixture_csv(bad), cache_dir=self.cache)
        self.assertEqual((self.cache / "imported-stats.json").read_bytes(), prior)

    def test_localized_csv_with_legacy_excel_encodings(self):
        for encoding, separator in (("gbk", ","), ("utf-8-sig", ","), ("utf-16", "\t")):
            with self.subTest(encoding=encoding):
                target = self.cache / '老版 Excel.csv'
                header = ("卡牌名称", "职业", "赛制", "补丁版本", "统计日期", "区服", "套牌胜率", "选取率", "对局数")
                latest = ("冰冷恶兆", "法师", "地下竞技场", "37.2", "2026/12/4", "国服", "55％", "0.37", "230")
                target.write_bytes(('\r\n'.join(separator.join(row) for row in (header, latest))).encode(encoding))
                result = data.import_stats(target, cache_dir=self.cache)
                row, = [item for item in result["stats"] if item["source"] == "local"]
                self.assertEqual((row['id'], row['class_name'], row['mode'], row['region']),
                                 ('BE_201', 'MAGE', 'underground', 'CN'))
                self.assertEqual((row['win_rate'], row['pick_rate'], row['sample_size']), (.55, .37, 230))

    def test_import_errors_identify_header_and_card_name(self):
        target = self.cache / 'sample.csv'
        target.write_text('id,职业,模式,补丁,日期,区服,胜率,套牌胜率,手牌胜率\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, r'CSV 第 1 行.*重复 win_rate.*无法识别 手牌胜率'):
            data.import_stats(target, cache_dir=self.cache)
        target.write_text('卡名,职业,模式,补丁,地区,入组率\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, r'CSV 第 1 行.*缺少 observed_date'):
            data.import_stats(target, cache_dir=self.cache)
        target.write_text('id,卡名,职业,模式,补丁,日期,地区,入组率\n'
                          'BE_201,基希克斯,法师,竞技场,37.2,2026-12-04,国服,0.1\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, r'CSV 第 2 行.*卡牌 ID BE_201.*牌名.*不一致'):
            data.import_stats(target, cache_dir=self.cache)
        target.write_text('卡名,职业,模式,补丁,日期,地区,入组率\n'
                          '查无此牌,法师,竞技场,37.2,2026-12-04,国服,0.1\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, r'CSV 第 2 行.*找不到牌名.*查无此牌'):
            data.import_stats(target, cache_dir=self.cache)

    def assert_workbook_normalized(self, target):
        result = data.import_stats(target, cache_dir=self.cache)
        imported = {(row['id'], row['mode']): row for row in result['stats'] if row['source'] == 'local'}
        self.assertEqual(set(imported), {('BE_201', 'arena'), ('BE_201', 'underground')})
        self.assertEqual(imported['BE_201', 'arena']['sample_size'], 230)
        self.assertEqual(imported['BE_201', 'arena']['observed_date'], '2026-12-04')
        self.assertEqual(imported['BE_201', 'arena']['win_rate'], .55)
        self.assertEqual(imported['BE_201', 'underground']['pick_rate'], .37)
        self.assertNotIn('win_rate', imported['BE_201', 'underground'])

    @unittest.skipUnless(find_spec('openpyxl'), 'XLSX reader not installed')
    def test_xlsx_typed_date_percent_dbf_id_and_empty_rows(self):
        from openpyxl import Workbook

        target = self.cache / '样例.XLSX'
        book = Workbook()
        sheet = book.active
        sheet.append([None])
        sheet.append(data.CSV_COLUMNS)
        sheet.append((131200, 'MAGE', 'arena', 37.2, date(2026, 12, 4), 'CN', .55, None, None, 230))
        sheet['G3'].number_format = '0.00%'
        sheet.append([None])
        sheet.append(('冰冷恶兆', '法师', '地下竞技场', '37.2', '2026年12月4日', '国服', None, '37%'))
        book.save(target)
        self.assert_workbook_normalized(target)

    @unittest.skipUnless(find_spec('xlrd') and find_spec('xlwt'), 'XLS reader or test-fixture writer not installed')
    def test_xls_typed_date_percent_dbf_id_and_empty_rows(self):
        import xlwt

        target = self.cache / '样例.XLS'
        book = xlwt.Workbook()
        sheet = book.add_sheet('统计')
        for index, header in enumerate(data.CSV_COLUMNS):
            sheet.write(1, index, header)
        first = (131200, 'MAGE', 'arena', 37.2, date(2026, 12, 4), 'CN', .55, None, None, 230)
        second = ('冰冷恶兆', '法师', '地下竞技场', '37.2', '2026年12月4日', '国服', None, '37%')
        date_style = xlwt.easyxf(num_format_str='YYYY-MM-DD')
        percent_style = xlwt.easyxf(num_format_str='0.00%')
        for row_number, row in ((2, first), (4, second)):
            for column, value in enumerate(row):
                if value is not None:
                    style = date_style if value == first[4] else percent_style if value == .55 else xlwt.Style.default_style
                    sheet.write(row_number, column, value, style)
        book.save(str(target))
        self.assert_workbook_normalized(target)

    def test_corrupt_workbook_and_unsupported_suffix_explain_the_format(self):
        for suffix, message in (('xlsx', '无法打开 XLSX'), ('txt', '请选择 CSV、XLS 或 XLSX')):
            with self.subTest(suffix=suffix):
                target = self.cache / f'invalid.{suffix}'
                target.write_bytes(b'invalid workbook')
                with self.assertRaisesRegex(ValueError, message):
                    data.import_stats(target, cache_dir=self.cache)

    def test_unavailable_new_build_keeps_prior_stats_and_marks_reference(self):
        with patch.object(data, "_today", return_value=date(2026, 12, 24)), patch(
            "arena_pool_update.client_version", return_value=("37.4.0", "269999")), patch(
            "arena_pool_update.refresh_pool", return_value=["更新失败"]), patch(
            "arena_opening_source.refresh_opening", return_value=[]), patch.object(data, "_get", side_effect=OSError):
            result = data.refresh_data(cache_dir=self.cache)
        self.assertEqual(result["metadata"]["pool"]["client_build"], "269999")
        self.assertTrue(result["metadata"]["pool_review_due"])
        self.assertEqual({r["source"] for r in result["stats"]}, {"heartharena", "hsreplay"})
        self.assertIn("pool", result["metadata"]["stats_refresh_failed"])

    def test_sample_expires_before_patch_review(self):
        with patch.object(data, "_today", return_value=data.VERIFIED + timedelta(days=18)):
            snapshot = self.load()
        self.assertEqual(snapshot["metadata"]["sources"]["hsreplay"]["status"], "stale")
        self.assertFalse(snapshot["metadata"].get("pool_review_due", False))
        self.assertTrue(any(row["source"] == "hsreplay" for row in snapshot["stats"]))


if __name__ == "__main__":
    unittest.main()
