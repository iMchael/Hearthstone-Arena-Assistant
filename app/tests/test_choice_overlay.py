import ctypes as ct
from ctypes import wintypes as wt
import os
import unittest

from PIL import Image

from arena_choice_overlay import _sections, _wrap, render_choice_overlay
from arena_live import opening_badges
from arena_overlay import Overlay, _font


ANCHORS = [(235, 270), (435, 270), (635, 270)]
HERO = {
    "kind": "hero", "name": "战士", "score": "53.4%", "metric": "职业胜率", "recommended": True,
    "summary": "依赖武器和扎实的解场牌稳定局面。",
    "strengths": ["高效清除", "续航"], "weaknesses": ["容易断牌", "缺少爆发"],
    "top_cards": ["甲 59.7%", {"name": "乙", "score": "57.1%"}, "丙 53.8%", "不能显示第四条"],
}
CHOICES = [HERO, dict(HERO, name="法师", score="51.1%", recommended=False),
           dict(HERO, name="猎人", score=None, recommended=False)]


class ChoiceOverlayTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (940, 660), (55, 92, 105))

    def test_score_band_is_above_options_and_hover_adds_detail(self):
        (x, y), pills = render_choice_overlay(self.image, ANCHORS, CHOICES)
        self.assertLess(y + pills.height, ANCHORS[0][1])
        self.assertEqual(0, pills.getpixel((337 - x, pills.height // 2))[3])
        (left, top), detail = render_choice_overlay(self.image, ANCHORS, CHOICES, 1, bounds=(115, 0, 790, 610))
        self.assertGreater(detail.height, pills.height)
        for test_y in range(y, y + pills.height):
            self.assertEqual(pills.crop((0, test_y - y, pills.width, test_y - y + 1)).tobytes(),
                             detail.crop((x - left, test_y - top, x - left + pills.width, test_y - top + 1)).tobytes())
        self.assertLess(top + detail.height, 610)

    def test_missing_score_has_no_recommended_badge(self):
        rows = [dict(row, recommended=False) for row in CHOICES]
        plain = render_choice_overlay(self.image, ANCHORS, rows)
        changed = [*rows[:-1], dict(rows[-1], recommended=True)]
        self.assertEqual(plain[1].tobytes(), render_choice_overlay(self.image, ANCHORS, changed)[1].tobytes())

    def test_custom_recommendation_badge_is_rendered_when_space_permits(self):
        rows = [dict(HERO, score="地下 53.1%"), *CHOICES[1:]]
        base = render_choice_overlay(self.image, ANCHORS, rows)
        rows[0]["badge_text"] = "参考首选"
        custom = render_choice_overlay(self.image, ANCHORS, rows)
        self.assertGreater(custom[1].width, base[1].width)
        close = [(320, 270), (403, 270), (485, 270)]
        narrow = render_choice_overlay(self.image, close, rows)
        rows[0].pop("badge_text")
        self.assertEqual(narrow[1].tobytes(), render_choice_overlay(self.image, close, rows)[1].tobytes())

    def test_hero_rank_badges_show_first_second_and_third_in_screen_order(self):
        rows = [{'name': name, 'win_rate': score, 'stat_label': '职业胜率', 'rank': rank, 'recommended': rank == 1}
                for name, score, rank in [('战士', .484, 3), ('猎人', .515, 1), ('萨满祭司', .507, 2)]]
        badges = opening_badges({'stage': 'hero'}, rows, False)
        self.assertEqual([badge['badge_text'] for badge in badges], ['第3', '首选', '次选'])
        self.assertEqual([badge['recommended'] for badge in badges], [False, True, False])
        no_secondary = [{**row, 'badge_text': None} if not row['recommended'] else row for row in badges]
        self.assertNotEqual(render_choice_overlay(self.image, ANCHORS, badges)[1].tobytes(),
                            render_choice_overlay(self.image, ANCHORS, no_secondary)[1].tobytes())

    def test_hero_metrics_are_below_portraits_and_preserve_unknown_values(self):
        rows = [{'name': name, 'win_rate': win_rate, 'pick_rate': pick_rate, 'rating': rating,
                 'stat_label': '职业胜率', 'rank': rank, 'recommended': rank == 1}
                for name, win_rate, pick_rate, rating, rank in [('法师', .4459, .2719, 'B', 2),
                                                               ('德鲁伊', None, None, None, None),
                                                               ('牧师', .4838, .3550, 'B', 1)]]
        boxes = [(x - 80, y, x + 80, 480) for x, y in ANCHORS]
        badges = opening_badges({'stage': 'hero', 'hitboxes': boxes}, rows, True)
        self.assertEqual([badge['rating'] for badge in badges], ['B', None, 'B'])
        self.assertEqual(badges[0]['stats_band'], (('地下胜率', '44.59%'), ('地下选取率', '27.19%'),
                                                   ('均胜场', '—'), ('12胜率', '—')))
        self.assertTrue(all(value == '—' for _, value in badges[1]['stats_band']))
        (left, top), overlay = render_choice_overlay(self.image, ANCHORS, badges)
        for (x, _), badge in zip(ANCHORS, badges):
            self.assertEqual(0, overlay.getpixel((x - left, 480 - top))[3])
            self.assertGreater(overlay.getpixel((x - left, badge['metrics_y'] + 10 - top))[3], 0)

    def test_missing_bundle_shows_explanation_and_ignores_legacy_single_card_estimate(self):
        rows = [{'name': '甲', 'win_rate': .5593, 'stat_label': '套牌胜率', 'recommended': True},
                {'name': '乙', 'win_rate': None, 'stat_label': '暂无套牌胜率', 'recommended': False,
                 'estimate_score': 98.5, 'estimate_label': '单卡分', 'selection_reason': '能提供中期站场。'},
                {'name': '丙', 'win_rate': .2381, 'stat_label': '套牌胜率', 'recommended': False}]
        badges = opening_badges({'stage': 'legendary'}, rows, False)
        self.assertEqual([badge['score'] for badge in badges], ['55.93%', '胜率未知', '23.81%'])
        self.assertEqual(badges[1]['badge_text'], '看理由')
        self.assertIn((None, ['能提供中期站场。']), [(title, lines) for title, lines, _ in _sections(badges[1])])

    def test_legendary_pill_shows_both_rates_above_each_card(self):
        rows = [{'name': name, 'win_rate': win, 'pick_rate': pick,
                 'stat_label': '传说套牌实测胜率', 'recommended': i == 0}
                for i, (name, win, pick) in enumerate((('甲', .5859, .32), ('乙', .3333, None), ('丙', None, None)))]
        badges = opening_badges({'stage': 'legendary'}, rows, False)
        self.assertEqual([badge['package_metrics'] for badge in badges], [
            (('胜率', '58.59%'), ('选取率', '32.00%')),
            (('胜率', '33.33%'), ('选取率', '—')),
            (('胜率', '—'), ('选取率', '—')),
        ])
        self.assertEqual(badges[0]['badge_text'], '已知首选')
        self.assertIn('当前来源未提供传说团队选取率', badges[1]['details'])
        anchor, pills = render_choice_overlay(self.image, ANCHORS, badges)
        self.assertLess(anchor[1] + pills.height, min(y for _, y in ANCHORS))
        old_rows = [{key: value for key, value in badge.items() if key != 'package_metrics'} for badge in badges]
        self.assertNotEqual(pills.tobytes(), render_choice_overlay(self.image, ANCHORS, old_rows)[1].tobytes())

    def test_hero_top_three_and_package_details_remain_distinct(self):
        hero_sections = [(title, lines) for title, lines, _ in _sections(HERO)]
        self.assertIn(("Top 3", ["1. 甲 59.7%", "2. 乙  57.1%", "3. 丙 53.8%"]), hero_sections)
        pack = dict(HERO, kind="package", summary="主选传说", details=["同组甲", "同组乙"])
        self.assertEqual([(None, ["主选传说"]), ("同组选牌", ["同组甲", "同组乙"])],
                         [(title, lines) for title, lines, _ in _sections(pack)])

    def test_chinese_wrap_fits_pixel_limit(self):
        font = _font(15, chinese=True)
        text = "已记录的场次不少，套牌质量仍取决于剩余选牌。附带 HearthArena 参考。"
        lines = _wrap(text, font, 122)
        self.assertGreater(len(lines), 3)
        self.assertTrue(all(font.getlength(line) <= 122 for line in lines))
        self.assertFalse(any(line[0] in "、，。！？" for line in lines))
        self.assertEqual(text.replace(" ", ""), "".join(lines).replace(" ", ""))

    @unittest.skipUnless(os.name == "nt", "Requires Windows")
    def test_reuses_click_through_native_surface_with_tooltip(self):
        overlay = Overlay()
        self.addCleanup(overlay.close)
        user = ct.WinDLL("user32", use_last_error=True)
        user.WindowFromPoint.argtypes = (wt.POINT,)
        user.WindowFromPoint.restype = wt.HWND
        cursor = wt.POINT(450, 520)
        before = user.WindowFromPoint(cursor)
        overlay.show_choices((15, 30), self.image, ANCHORS, CHOICES, hovered=1)
        self.assertEqual(before, user.WindowFromPoint(cursor))
