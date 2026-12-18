import ctypes as ct
from ctypes import wintypes as wt
import os
import time
from types import SimpleNamespace
import tkinter as tk
import unittest

from PIL import Image, ImageDraw

from arena_card_art import clean_strip
from arena_card_preview import preview_box

from arena_curve import CURVE_REFERENCE_LABEL, CURVE_REFERENCE_SOURCE
from arena_deck_model import make_deck_model
from arena_sidebar import (
    ACCENT, BATTLE_TAB, BODY_LOW, BODY_MEETS, BRAWL_HAND_TAB, CURVE_TAB, LINK, MUTED, PANEL, RANKED_DECK_TAB, ROWS_TAB,
    CUT_YELLOW, DeckSidebar, _confirmed_delta,
)


DECK = {
    "rows": [{"id": "a", "name": "火球术", "cost": 4, "count": 2, "type_name": "法术"},
             {"id": "b", "name": "激流元素", "cost": 12, "count": 1, "type_name": "随从",
              "tribes": ["元素"], "keywords": ["战吼"]}],
    "deck_count": 3,
    "expected_count": 4,
    "curve": [0, 0, 0, 0, 2, 0, 0, 0, 0, 0, 1],
    "curve_exact": [{"cost": 4, "count": 2}, {"cost": 12, "count": 1}],
    "tribes": [("元素", 1)],
    "keywords": [("战吼", 1)],
    "mechanics": [("战吼", 1)],
    "types": [("法术", 2), ("随从", 1)],
    "attribute_cards": {"types": {"法术": [{"id": "a", "name": "火球术", "count": 2}]},
                        "tribes": {"元素": [{"id": "b", "name": "激流元素", "count": 1}]}},
    "strategy": {"style": "中速场面", "text": "先铺场，并用法术维持场面。", "source": "离线规则分析"},
    "deck_related": {"a": ["b"], "b": ["a"]},
    "offer_related": {"offered": ["a"]},
}

BATTLE = {
    "match_id": "match1",
    "turn": 5,
    "phase": "active",
    "own_played": [{"id": "a", "name": "火球术", "cost": 4, "count": 2},
                   {"id": "GAME_005", "name": "The Coin", "cost": 0, "count": 1, "origin": "coin"},
                   {"id": "c", "name": "灵感", "cost": 1, "count": 1, "origin": "generated"},
                   {"id": "UNKNOWN_TOKEN_1", "name": "UNKNOWN_TOKEN_1", "cost": None, "count": 1,
                    "origin": "generated"}],
    "remaining": [{"id": "a", "name": "火球术", "count": 1, "cost": 4}],
    "remaining_count": 5,
    "remaining_unknown_count": 4,
    "remaining_status": "partial",
    "remaining_exact": False,
    "opponent_played": [{"id": "b", "name": "激流元素", "count": 1, "cost": 12}],
    "opponent_revealed": [{"id": "c", "name": "已公开卡", "count": 1, "cost": None}],
    "own_graveyard": [{"id": "d", "name": "烈焰助手", "cost": 1, "count": 2, "origin": "generated"},
                      {"id": "UNKNOWN_TOKEN_2", "name": "未识别生成牌", "cost": None, "count": 1,
                       "origin": "generated"}],
    "opponent_graveyard": [{"id": "e", "name": "长眠哨兵", "cost": 3, "count": 1}],
}


class SidebarCardArtTests(unittest.TestCase):
    def test_trim_only_full_height_outer_matte(self):
        tile = Image.new('RGBA', (100, 32), 'white')
        paint = ImageDraw.Draw(tile)
        paint.rectangle((16, 0, 92, 31), fill='#87533f')
        paint.rectangle((40, 0, 55, 7), fill='white')
        paint.rectangle((93, 0, 99, 31), fill=(17, 19, 18, 0))
        result = clean_strip(tile)
        self.assertEqual((77, 32), result.size)
        self.assertEqual((255, 255, 255, 255), result.getpixel((28, 3)))
        self.assertEqual((135, 83, 63, 255), result.getpixel((0, 16)))
        self.assertIsNone(clean_strip(Image.new('RGB', (100, 32), 'white')))

    def test_embedded_white_band_keeps_main_art_and_thin_highlight(self):
        tile = Image.new('RGB', (140, 30), '#87533f')
        paint = ImageDraw.Draw(tile)
        paint.rectangle((12, 0, 34, 29), fill='white')
        paint.line((72, 0, 72, 29), fill='white', width=2)
        result = clean_strip(tile)
        self.assertEqual((105, 30), result.size)
        self.assertEqual((255, 255, 255, 255), result.getpixel((37, 12)))

    def test_hover_box_prefers_left_and_stays_in_monitor_work_area(self):
        monitor = (-1200, -40, 0, 660)
        deck = (-370, 70, -40, 610)
        left = preview_box(deck, 640, (240, 360), monitor)
        self.assertEqual((-620, 300, -380, 660), left)
        at_left = preview_box((-1200, 70, -870, 610), -100, (240, 360), monitor)
        self.assertEqual((-860, -40, -620, 320), at_left)


class DeckSidebarTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.sidebar = DeckSidebar(self.root)
        self.addCleanup(self.sidebar.close)
        self.sidebar.update(DECK)

    def _open_scheduled_preview(self):
        preview = self.sidebar._preview
        self.assertIsNotNone(preview._pending)
        preview.parent.after_cancel(preview._pending)
        preview._show()
        self.root.update()
        return preview

    def test_draft_hover_uses_full_image_on_left_and_keeps_synergy(self):
        self.sidebar._preview.load_render = lambda card: Image.new('RGBA', (256, 384), '#917855') if card == 'a' else None
        self.sidebar.show((520, 110, 890, 600))
        self.root.update()
        self.sidebar._card_motion(SimpleNamespace(y=5))
        preview = self._open_scheduled_preview()
        self.assertEqual('a', preview.card_id)
        self.assertTrue(preview.visible and preview.full_render)
        self.assertLess(preview._box[2], 520)
        self.assertEqual(frozenset({'b'}), self.sidebar._painted_related)
        if os.name == 'nt':
            user = ct.WinDLL('user32')
            user.GetWindowLongW.argtypes = (wt.HWND, ct.c_int)
            style = user.GetWindowLongW(preview.hwnd, -20)
            self.assertEqual(0x08000028, style & 0x08000028)
        self.sidebar._card_leave()
        self.assertFalse(preview.visible)

    def test_ledger_hover_falls_back_to_local_chinese_text_for_known_rows(self):
        self.sidebar._preview.load_render = lambda _: None
        self.sidebar._preview.card_for = lambda _: {'name': '火球术', 'type': 'SPELL', 'cost': 4,
                                                    'text': '造成6点伤害。'}
        self.sidebar.show((520, 110, 890, 600))
        self.sidebar.update_battle(BATTLE)
        self.root.update()
        self.assertEqual(ROWS_TAB, self.sidebar.active_tab)
        draw = self.sidebar.draw_canvas
        top, _, _ = self.sidebar._ledger_rows[draw][0]
        self.sidebar._ledger_motion(draw, top + 2)
        self.assertTrue(self._open_scheduled_preview().visible)
        self.sidebar.select_tab(BATTLE_TAB)
        self.root.update()
        canvas = self.sidebar.battle_canvas
        top, _, _ = self.sidebar._ledger_rows[canvas][0]
        self.sidebar._ledger_motion(canvas, top + 2)
        preview = self._open_scheduled_preview()
        self.assertTrue(preview.visible)
        self.assertFalse(preview.full_render)
        labels = [child.cget('text') for frame in preview.window.winfo_children() for child in frame.winfo_children()]
        self.assertIn('造成6点伤害。', labels)
        self.sidebar.select_tab(CURVE_TAB)
        self.assertFalse(preview.visible)

    def test_updates_preserve_tab_and_render_both_views(self):
        self.sidebar.show((450, 120, 708, 565))
        self.root.update()
        self.assertEqual("已识别 3 / 4 张", self.sidebar.count_text.get())
        self.assertEqual(ROWS_TAB, self.sidebar.active_tab)
        self.assertEqual(2, len(self.sidebar._items))
        self.sidebar.tabs[CURVE_TAB].event_generate("<Button-1>")
        self.root.update()
        self.assertEqual(CURVE_TAB, self.sidebar.active_tab)
        self.assertGreater(len(self.sidebar.chart.find_all()), 11)
        canvas = self.sidebar.tag_canvas
        rendered = [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]
        for label in ("战吼", "元素", "12 费 · 1 张", "火球术 ×2", "激流元素 ×1", "打法分析", "离线规则分析"):
            self.assertIn(label, rendered)
        self.assertIn("先铺场，并用法术维持场面。", rendered)
        self.assertEqual("已确认 3 张 · 已选 4 张", self.sidebar.overview.get())
        self.sidebar.hide()
        self.sidebar.update(dict(DECK, expected_count=3))
        self.sidebar.show((450, 120, 708, 565))
        self.root.update()
        self.assertEqual(CURVE_TAB, self.sidebar.active_tab)
        self.assertEqual("3 张", self.sidebar.count_text.get())

    def test_composition_two_curves_share_scale_cross_and_keep_seven_plus_bucket(self):
        cards = [{"id": card_id, "name": card_id, "type": "MINION", "cost": cost}
                 for card_id, cost in [("two", 2), ("three", 3), ("seven", 7), ("nine", 9), ("ten", 10)]]
        model = make_deck_model(cards, ["two"] * 7 + ["three", "seven", "nine", "ten"], (),
                                class_name='DEATHKNIGHT', mode='underground')
        self.sidebar.show((450, 120, 622, 565))
        self.sidebar.update(model)
        self.sidebar.select_tab(CURVE_TAB)
        self.root.update()
        chart = self.sidebar.chart
        reference, = chart.find_withtag("curve-reference")
        current, = chart.find_withtag("curve-current")
        self.assertEqual(chart.find_withtag("curve-series"), (reference, current))
        self.assertNotEqual(chart.itemcget(reference, "fill"), chart.itemcget(current, "fill"))
        self.assertTrue(chart.itemcget(reference, "dash"))
        self.assertFalse(chart.itemcget(current, "dash"))
        self.assertTrue(all(chart.type(item) != "rectangle" for item in chart.find_all()))
        ref_points, actual_points = chart.coords(reference), chart.coords(current)
        self.assertEqual((len(ref_points), len(actual_points)), (44, 44))
        self.assertEqual(ref_points[::6], actual_points[::6])
        self.assertLess(actual_points[13], ref_points[13])
        self.assertGreater(actual_points[19], ref_points[19])
        self.assertAlmostEqual(actual_points[-1], ref_points[-1])
        self.assertIn("7+", [chart.itemcget(item, "text") for item in chart.find_withtag("curve-axis")])
        self.assertEqual(self.sidebar.curve_reference_text.get(), CURVE_REFERENCE_LABEL)
        self.assertEqual(self.sidebar.curve_current_text.get(), "当前套牌")
        self.assertEqual(model["curve_reference"]["source"], CURVE_REFERENCE_SOURCE)
        self.assertLess(chart.winfo_width(), 185)
        self.assertTrue(all(0 <= x < chart.winfo_width() for x in actual_points[::6]))

    def test_mana_curve_distinguishes_pending_unknown_cost_and_confirmed_zero(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 565))
        sidebar.select_tab(CURVE_TAB)
        pending = make_deck_model([], [], (), expected_count=4)
        sidebar.update(pending)
        self.root.update()
        chart = sidebar.chart
        self.assertEqual(len(chart.find_withtag("curve-reference")), 1)
        self.assertFalse(chart.find_withtag("curve-current"))
        self.assertEqual(sidebar.unknown_cost.get(), "当前套牌费用待同步")

        sidebar.update(make_deck_model([], [], (), expected_count=0))
        self.root.update()
        current, = chart.find_withtag("curve-current")
        self.assertEqual(len(set(chart.coords(current)[1::6])), 1)
        self.assertEqual(sidebar.unknown_cost.get(), "")

        cards = [{"id": "a", "name": "A", "type": "MINION", "cost": 2}]
        sidebar.update(make_deck_model(cards, ["a", "missing"], (), expected_count=4))
        self.root.update()
        values = [chart.itemcget(item, "text") for item in chart.find_withtag("curve-current-value")]
        self.assertEqual(values, ["1"])
        self.assertEqual(sidebar.unknown_cost.get(), "费用未确认 1 张")

    def test_ranked_tab_uses_confirmed_collection_and_keeps_remaining_in_a_subview(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 565))
        ranked = dict(DECK, mode="ranked", expected_count=3, deck_status="collection", deck_name="我的法师",
                      deck_source="炉石收藏", prediction={"total_score": 2000, "likely_wins": 9})
        sidebar.update(ranked)
        self.root.update()
        self.assertEqual(sidebar.tabs[ROWS_TAB].cget("text"), RANKED_DECK_TAB)
        self.assertEqual(sidebar.heading.cget("text"), RANKED_DECK_TAB)
        self.assertEqual(sidebar.ranked_deck_status.get(), "我的法师\n收藏套牌已核对 · 炉石收藏")
        self.assertEqual([row["id"] for row in sidebar._rows], ["a", "b"])
        self.assertFalse(sidebar.tabs[CURVE_TAB].winfo_manager())
        self.assertFalse(sidebar.prediction_strip.winfo_manager())
        self.assertFalse(sidebar.chart.find_all())
        sidebar.select_tab(CURVE_TAB)
        self.assertEqual(sidebar.active_tab, ROWS_TAB)

        sidebar.update_battle(dict(BATTLE, mode="ranked"))
        self.root.update()
        self.assertEqual(sidebar.active_tab, ROWS_TAB)
        self.assertTrue(sidebar.card_page.winfo_ismapped())
        self.assertTrue(sidebar.deck_view_bar.winfo_ismapped())
        sidebar.select_deck_view("remaining")
        self.root.update()
        self.assertTrue(sidebar.draw_page.winfo_ismapped())
        self.assertEqual(sidebar.tabs[ROWS_TAB].cget("text"), RANKED_DECK_TAB)
        self.assertEqual(sidebar.heading.cget("text"), "当前余牌")
        sidebar.show_full_deck()
        self.root.update()
        self.assertTrue(sidebar.card_page.winfo_ismapped())

        sidebar.update(dict(ranked, deck_status="pending"))
        self.assertFalse(sidebar._rows)
        self.assertEqual(sidebar.count_text.get(), "套牌待确认")
        sidebar.set_mode("arena")
        self.root.update()
        self.assertEqual(sidebar.tabs[ROWS_TAB].cget("text"), ROWS_TAB)
        self.assertTrue(sidebar.tabs[CURVE_TAB].winfo_ismapped())
        self.assertFalse(sidebar._rows)

    def test_brawl_hand_uses_observed_rows_and_quantity_without_reconstructing_the_deck(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 565))
        hand = [{"id": "hand", "name": "现有手牌", "cost": 3, "count": 1, "origin": "generated"}]
        seen = [{"id": "seen", "name": "旧观察牌", "cost": 1, "count": 1, "origin": "deck"}]
        model = dict(BATTLE, mode="tavern_brawl", own_hand=hand, own_hand_count=3, own_seen=seen,
                     remaining_count=12, remaining_count_exact=True)
        sidebar.update_battle(model)
        self.root.update()
        self.assertEqual(sidebar.tabs[ROWS_TAB].cget("text"), BRAWL_HAND_TAB)
        self.assertEqual(sidebar.active_tab, ROWS_TAB)
        self.assertTrue(sidebar.hand_page.winfo_ismapped())
        self.assertFalse(sidebar.deck_view_bar.winfo_manager())
        self.assertFalse(sidebar.tabs[CURVE_TAB].winfo_manager())
        self.assertEqual(sidebar.hand_status.get(), "已辨认 1/3 张手牌\n日志确认牌库余量 12 张")
        canvas = sidebar.hand_canvas
        names = [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]
        self.assertIn("现有手牌 · 生成", names)
        self.assertIn("本局已见牌", names)
        self.assertIn("旧观察牌", names)
        self.assertNotIn("火球术", names)

        sidebar.update_battle(dict(model, own_hand=[], own_hand_count=0, remaining_count=None,
                                   remaining_count_exact=False, remaining_observed_count=3))
        self.root.update()
        self.assertEqual(sidebar.hand_status.get(), "当前手牌已空\n日志观察到牌库至少 3 张")
        self.assertNotIn("现有手牌 · 生成", [canvas.itemcget(item, "text") for item in canvas.find_all()
                                            if canvas.type(item) == "text"])
        sidebar.update_battle(None)
        self.assertEqual(sidebar.hand_status.get(), "等待手牌同步")

    def test_ranked_opponent_archetype_shows_only_public_evidence_and_uncertainty(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 565))
        evidence = [{"id": "shown", "name": "公开线索卡", "cost": 3, "count": 1}]
        report = {"status": "likely", "name": "节奏法", "source": "验证参考 · 本局公开牌", "evidence": evidence}
        model = dict(BATTLE, mode="ranked", opponent_archetype=report)
        sidebar.update_battle(model)
        sidebar.select_tab(BATTLE_TAB)
        self.root.update()
        self.assertTrue(sidebar.archetype_label.winfo_ismapped())
        self.assertEqual(sidebar.archetype_text.get(), "可能套牌 · 节奏法\n来源 · 验证参考 · 本局公开牌")
        canvas = sidebar.battle_canvas
        names = [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]
        self.assertIn("公开线索卡", names)
        self.assertIn("参考线索 · 已公开卡牌", names)
        sidebar.update_battle(dict(model, opponent_archetype={**report, "status": "insufficient"}))
        self.assertIn("公开证据不足", sidebar.archetype_text.get())
        self.assertNotIn("节奏法", sidebar.archetype_text.get())
        sidebar.select_battle_side("own")
        self.assertFalse(sidebar.archetype_label.winfo_manager())
        sidebar.update_battle(dict(model, mode="brawl"))
        sidebar.select_tab(BATTLE_TAB)
        sidebar.select_battle_side("opponent")
        self.assertFalse(sidebar.archetype_label.winfo_manager())

    def test_scope_query_filters_rows_but_keeps_whole_deck_analysis(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 565))
        self.root.update()
        for query, scope, expected in (("火球", "卡名", ["a"]), ("随从", "牌类", ["b"]),
                                       ("元素", "种族", ["b"]), ("战吼", "关键词", ["b"]),
                                       ("随从 战吼", "全部", ["b"]), ("火球", "种族", [])):
            with self.subTest(query=query, scope=scope):
                sidebar.set_filter_scope(scope)
                sidebar.search.delete(0, "end")
                sidebar.search.insert(0, query)
                self.assertEqual(expected, [row["id"] for row in sidebar._rows])
                self.assertTrue(sidebar.count_text.get().startswith("已识别 3"))
                self.assertIn("全牌库统计保留", sidebar.filter_status.get())
                self.assertFalse(sidebar._flash_ids)

    def test_confirmation_small_delta_flashes_once_and_clears(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 565))
        self.root.update()
        after = dict(DECK, deck_count=4, rows=[dict(DECK["rows"][0], count=3), DECK["rows"][1]])
        sidebar.update(after, confirmed_ids=["a"], confirmation_source="screen")
        self.assertEqual(frozenset({"a"}), sidebar._flash_ids)
        self.assertTrue(sidebar.card_canvas.find_withtag("confirmation-sparks"))
        limit = time.monotonic() + 1.5
        while sidebar._flash_ids and time.monotonic() < limit:
            self.root.update()
            time.sleep(.015)
        self.assertFalse(sidebar._flash_ids)
        sidebar.update(after, confirmed_ids=["a"], confirmation_source="screen")
        self.assertFalse(sidebar._flash_ids)
        batch = dict(after, deck_count=15, rows=[dict(after["rows"][0], count=14), after["rows"][1]])
        sidebar.update(batch, confirmed_ids=["a"], confirmation_source="log")
        self.assertFalse(sidebar._flash_ids)
        self.assertFalse(_confirmed_delta({}, after, ["a"], "screen"))
        self.assertFalse(_confirmed_delta(DECK, after, ["a"], None))

    def test_pending_rows_do_not_flash_or_mask_confirmed_addition(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 565))
        self.root.update()
        pending = [dict(id="c", name="待确认", cost=1, count=1, pending=True)]
        sidebar.update(dict(DECK, pending_rows=pending), confirmed_ids=["c"], confirmation_source="screen")
        self.assertEqual("确认 3/4 · 待核对 1", sidebar.count_text.get())
        self.assertFalse(sidebar._flash_ids)
        self.assertFalse(sidebar.card_canvas.find_withtag("confirmation-sparks"))
        after = dict(DECK, deck_count=4, rows=[dict(DECK["rows"][0], count=3), DECK["rows"][1]],
                     pending_rows=pending)
        sidebar.update(after, confirmed_ids=["a", "c"], confirmation_source="screen")
        self.assertEqual("确认 4 · 待核对 1", sidebar.count_text.get())
        self.assertEqual(frozenset({"a"}), sidebar._flash_ids)
        self.assertTrue(sidebar.card_canvas.find_withtag("confirmation-sparks"))

    def battle_strings(self):
        return self.canvas_strings(self.sidebar.battle_canvas)

    @staticmethod
    def canvas_strings(canvas):
        return [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]

    def test_battle_nested_sections_keep_sides_and_generated_origins_separate(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 615))
        self.root.update()
        sidebar.update_battle(BATTLE)
        sidebar.select_tab(BATTLE_TAB)
        self.root.update()
        self.assertEqual(BATTLE_TAB, sidebar.active_tab)
        self.assertEqual("对局进行中 · 第 5 回合", sidebar.battle_status.get())
        for label in ("我方已打出", "火球术", "×2", "幸运币 · 规则牌", "灵感 · 生成", "名称待核对 · 生成"):
            self.assertIn(label, self.battle_strings())
        self.assertNotIn("UNKNOWN_TOKEN_1", self.battle_strings())
        self.assertNotIn("对手已打出", self.battle_strings())
        sidebar.battle_sides["opponent"].event_generate("<Button-1>")
        self.assertIn("对手已打出", self.battle_strings())
        self.assertIn("对手公开卡牌", self.battle_strings())
        self.assertNotIn("我方已打出", self.battle_strings())
        sidebar.battle_sections["graveyard"].event_generate("<Button-1>")
        self.assertIn("对手坟场", self.battle_strings())
        self.assertIn("长眠哨兵", self.battle_strings())
        self.assertNotIn("激流元素", self.battle_strings())
        sidebar.update_battle(dict(BATTLE, turn=6))
        self.assertIn("对手坟场", self.battle_strings())
        sidebar.select_battle_side("own")
        self.assertIn("烈焰助手 · 生成", self.battle_strings())
        self.assertIn("我方坟场", self.battle_strings())
        self.assertIn("名称待核对 · 生成", self.battle_strings())
        sidebar.update_battle(dict(BATTLE, remaining=None, show_opponent=False, phase="ended"))
        self.assertEqual("本局结束 · 第 5 回合", sidebar.battle_status.get())
        sidebar.update_battle(dict(BATTLE, own_graveyard=None))
        self.assertIn("坟场待日志核对。", self.battle_strings())
        sidebar.update_battle(dict(BATTLE, own_graveyard=[]))
        self.assertIn("尚无已核对的死亡记录。", self.battle_strings())

    def test_draw_pile_uses_verified_data_and_preserves_draft_filters(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 680, 610))
        self.root.update()
        sidebar.set_filter_scope("牌类")
        sidebar.query.set("随从")
        sidebar.update_battle(BATTLE)
        sidebar.select_tab(ROWS_TAB)
        self.root.update()
        self.assertEqual("余牌", sidebar.tabs[ROWS_TAB].cget("text"))
        self.assertEqual("当前余牌", sidebar.heading.cget("text"))
        self.assertEqual("已确认数量 · 部分名称待核对", sidebar.draw_status.get())
        self.assertTrue(sidebar.draw_page.winfo_ismapped())
        self.assertIn("牌库 5 张", self.canvas_strings(sidebar.count_label))
        self.assertIn("火球术", self.canvas_strings(sidebar.draw_canvas))
        self.assertIn("名称待核对", self.canvas_strings(sidebar.draw_canvas))
        self.assertIn("×4", self.canvas_strings(sidebar.draw_canvas))
        self.assertNotIn("激流元素", self.canvas_strings(sidebar.draw_canvas))

        legacy = {key: value for key, value in BATTLE.items() if not key.startswith("remaining_")}
        sidebar.update_battle(legacy)
        self.assertNotIn("火球术", self.canvas_strings(sidebar.draw_canvas))
        sidebar.update_battle(dict(BATTLE, remaining=[], remaining_count=0, remaining_unknown_count=0,
                                    remaining_status="exact", remaining_exact=True))
        self.assertIn("牌库已空。", self.canvas_strings(sidebar.draw_canvas))
        sidebar.update_battle(dict(BATTLE, phase="finished"))
        self.root.update()
        self.assertEqual(ROWS_TAB, sidebar.tabs[ROWS_TAB].cget("text"))
        self.assertTrue(sidebar.card_page.winfo_ismapped())
        self.assertEqual("随从", sidebar.query.get())
        self.assertEqual("牌类", sidebar.filter_scope)
        self.assertEqual(["b"], [row["id"] for row in sidebar._rows])

    def test_prediction_distinguishes_partial_roster_and_completed_deck(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 680, 610))
        sidebar.update(dict(DECK, prediction={"deck_size": 30, "recognized_count": 3, "rated_cards": 0,
                                              "model_status": "incomplete",
                                              "details": ["牌表核对到 30 张后再预测。"]}))
        self.root.update()
        self.assertTrue(sidebar.prediction_strip.winfo_ismapped())
        self.assertEqual("待核对", sidebar.prediction_score.get())
        self.assertEqual("待预测", sidebar.prediction_wins.get())
        sidebar.select_tab(CURVE_TAB)
        rendered = self.canvas_strings(sidebar.tag_canvas)
        self.assertIn("已确认 3/30 张", rendered)
        self.assertIn("牌表核对到 30 张后再预测。", rendered)
        self.assertFalse(any(text.startswith("平均预测") for text in rendered))

        sidebar.update(dict(DECK, prediction={"deck_size": 30, "recognized_count": 30, "model_status": "pending"}))
        self.assertEqual("计算中", sidebar.prediction_score.get())
        self.assertEqual("计算中", sidebar.prediction_wins.get())
        complete = {"deck_size": 30, "rated_cards": 28, "total_score": 2150.5, "average_score": 71.7,
                    "expected_wins": 4.2, "likely_wins": 4, "range_low": 1, "range_high": 7,
                    "calibration_runs": 4, "model_status": "calibrated", "details": "已用本机 4 轮实际战绩校准。"}
        sidebar.update(dict(DECK, deck_count=30, expected_count=30, prediction=complete))
        self.root.update()
        self.assertEqual("2,150.5 分", sidebar.prediction_score.get())
        self.assertEqual("约 4 胜", sidebar.prediction_wins.get())
        rendered = self.canvas_strings(sidebar.tag_canvas)
        for line in ("已确认 30/30 张 · 有评分数据 28 张", "单卡平均 71.7 分", "平均预测 4.2 胜",
                     "预计区间 1–7 胜", "已用本机 4 轮实际战绩校准。"):
            self.assertIn(line, rendered)
        self.assertTrue(all(label.winfo_width() >= label.winfo_reqwidth()
                            for label in sidebar.prediction_strip.winfo_children()))
        sidebar.update(DECK)
        self.assertFalse(sidebar.prediction_strip.winfo_ismapped())
        self.assertNotIn("胜场预测", self.canvas_strings(sidebar.tag_canvas))

    def test_full_deck_can_rebind_during_battle_without_switching_draw_pile_default(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 680, 610))
        sidebar.update_battle(BATTLE)
        sidebar.select_tab(ROWS_TAB)
        self.root.update()
        self.assertEqual("余牌", sidebar.tabs[ROWS_TAB].cget("text"))
        self.assertTrue(sidebar.draw_page.winfo_ismapped())
        self.assertTrue(sidebar.deck_view_bar.winfo_ismapped())
        sidebar.deck_view_choices["full"].event_generate("<Button-1>")
        self.root.update()
        self.assertEqual("完整套牌", sidebar.heading.cget("text"))
        self.assertTrue(sidebar.card_page.winfo_ismapped())
        self.assertEqual(["a", "b"], [row["id"] for row in sidebar._rows])

        second = dict(DECK["rows"][1], count=28)
        sidebar.update(dict(DECK, rows=[DECK["rows"][0], second], deck_count=30, expected_count=30))
        sidebar.update_battle(dict(BATTLE, turn=6))
        self.root.update()
        self.assertEqual("30 张", sidebar.count_text.get())
        self.assertEqual(30, sum(row["count"] for row in sidebar._rows))
        self.assertTrue(sidebar.card_page.winfo_ismapped())
        sidebar.deck_view_choices["remaining"].event_generate("<Button-1>")
        self.root.update()
        self.assertTrue(sidebar.draw_page.winfo_ismapped())
        self.assertIn("牌库 5 张", self.canvas_strings(sidebar.count_label))
        sidebar.select_tab(BATTLE_TAB)
        sidebar.query.set("激流")
        sidebar.show_full_deck()
        self.root.update()
        self.assertTrue(sidebar.card_page.winfo_ismapped())
        self.assertEqual("", sidebar.query.get())
        self.assertEqual(30, sum(row["count"] for row in sidebar._rows))
        sidebar.update_battle(dict(BATTLE, phase="finished", active=False))
        self.root.update()
        self.assertTrue(sidebar.card_page.winfo_ismapped())
        self.assertFalse(sidebar.deck_view_bar.winfo_ismapped())
        self.assertEqual("已选牌", sidebar.tabs[ROWS_TAB].cget("text"))

    def test_bigger_sidebar_fonts_keep_compact_tabs_visible(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 680, 610))
        self.root.update()
        self.assertEqual(13, sidebar.name_font.cget("size"))
        self.assertEqual(10, sidebar.small_font.cget("size"))
        for tab in sidebar.tabs.values():
            self.assertGreaterEqual(tab.winfo_width(), sidebar.small_font.measure(tab.cget("text")))

    def test_arena_opens_draw_pile_once_and_respects_manual_tabs(self):
        sidebar = self.sidebar
        sidebar.select_tab(CURVE_TAB)
        sidebar.update_battle(BATTLE)
        self.assertEqual(ROWS_TAB, sidebar.active_tab)
        self.assertEqual("当前余牌", sidebar.heading.cget("text"))
        sidebar.select_tab(BATTLE_TAB)
        sidebar.update_battle(dict(BATTLE, turn=6))
        self.assertEqual(BATTLE_TAB, sidebar.active_tab)
        sidebar.select_tab(CURVE_TAB)
        sidebar.update_battle(dict(BATTLE, match_id="match2"))
        self.assertEqual(ROWS_TAB, sidebar.active_tab)
        sidebar.update_battle(None)
        self.assertEqual(ROWS_TAB, sidebar.active_tab)
        sidebar.select_tab(BATTLE_TAB)
        self.assertEqual("上局记录 · 第 5 回合", sidebar.battle_status.get())
        sidebar.update_battle(None)
        self.assertEqual(BATTLE_TAB, sidebar.active_tab)

    def test_lobby_and_mixed_observed_and_inferred_copies(self):
        sidebar = self.sidebar
        sidebar.update(dict(mode="arena", waiting_for_game=True))
        sidebar.select_tab(ROWS_TAB)
        self.assertEqual("记牌器", sidebar.heading.cget("text"))
        self.assertIn("选择套牌或进入竞技场后自动同步", self.canvas_strings(sidebar.card_canvas))
        sidebar.update(dict(mode="arena"))
        row = dict(id="TTN_454", name="殉船", cost=2)
        rows = [dict(row, count=1, origin="deck"), dict(row, count=3, origin="inferred"),
                dict(row, count=1, origin="generated")]
        sidebar.update_battle(dict(BATTLE, remaining=rows, remaining_count=5, remaining_status="exact",
                                   remaining_exact=True, remaining_unknown_count=0))
        labels = self.canvas_strings(sidebar.draw_canvas)
        self.assertEqual(labels.count("殉船"), 1)
        self.assertIn("×4", labels)
        self.assertIn("殉船 · 生成", labels)
        self.assertEqual(rows[0]["count"], 1)

    def test_art_renders_for_known_assets_and_falls_back_to_text(self):
        sidebar = self.sidebar
        requested = []

        def load(card_id):
            requested.append(card_id)
            return Image.new("RGB", (150, 42), "#a24c58") if card_id == "a" else None

        sidebar._load_strip = load
        sidebar.show((450, 120, 708, 565))
        self.root.update()
        sidebar.update(DECK)
        self.root.update()
        self.assertEqual(1, len(sidebar.card_canvas.find_withtag("card-art")))
        self.assertIn("b", requested)
        self.assertEqual("激流元素", sidebar.card_canvas.itemcget(sidebar._items[1][3], "text"))
        before = requested.count("a")
        sidebar.update(DECK)
        self.assertEqual(before, requested.count("a"))
        sidebar.update_battle(BATTLE)
        self.root.update()
        self.assertGreaterEqual(len(sidebar.battle_canvas.find_withtag("card-art")), 1)
        self.assertIn("幸运币 · 规则牌", self.battle_strings())

    def test_ranked_deck_hover_shows_full_render_or_card_art_and_description(self):
        sidebar = self.sidebar
        sidebar._load_strip = lambda _: Image.new('RGB', (150, 42), 'sienna')
        sidebar._preview.load_render = lambda card_id: (Image.new('RGBA', (96, 130), 'navy')
                                                       if card_id == 'a' else None)
        sidebar._preview.load_art = lambda _: Image.new('RGB', (96, 96), 'gold')
        sidebar.show((450, 120, 708, 565))
        self.root.update()
        sidebar.update(dict(DECK, mode='ranked', deck_status='verified'))
        self.root.update()
        self.assertEqual(2, len(sidebar.card_canvas.find_withtag('card-art')))

        for index, full in enumerate((True, False)):
            with self.subTest(full=full):
                sidebar._card_motion(SimpleNamespace(y=sidebar._row_edges[index] + 3))
                preview = sidebar._preview
                sidebar.window.after_cancel(preview._pending)
                preview._show()
                self.root.update()
                self.assertTrue(preview.window.winfo_ismapped())
                self.assertEqual(full, preview.full_render)
                self.assertIsNotNone(preview._photo)

    def test_redraft_cuts_show_progress_badges_and_scrolling_reason(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 708, 435))
        self.root.update()
        rows = [*DECK["rows"], *[{"id": str(index), "name": f"示例{index}", "cost": index, "count": 1}
                                     for index in range(25)]]
        model = dict(DECK, rows=rows, redraft={"current_count": 33, "target_count": 30, "cut_count": 3,
                     "recommendations": [{"id": "a", "count": 1, "reasons": ["用途重复"]},
                                         {"id": "a", "count": 1, "reasons": ["用途重复", "曲线拥挤"]},
                                         {"id": "b", "count": 1, "reasons": ["高费牌已足"]}]})
        sidebar.update(model)
        self.root.update()
        self.assertEqual("地下重选", sidebar.heading.cget("text"))
        self.assertIn("33 / 30 张", [sidebar.count_label.itemcget(item, "text") for item in sidebar.count_label.find_all()
                                     if sidebar.count_label.type(item) == "text"])
        canvas = sidebar.card_canvas

        def labels(tag):
            return [canvas.itemcget(item, "text") for item in canvas.find_withtag(tag) if canvas.type(item) == "text"]

        self.assertEqual(["建议剔除 ×2", "建议剔除"], labels("cut-badge"))
        sidebar._card_motion(SimpleNamespace(y=9))
        self.assertIn("• 用途重复\n• 曲线拥挤", labels("cut-tooltip"))
        canvas.yview_scroll(1, "units")
        self.root.update()
        self.assertIn("• 高费牌已足", labels("cut-tooltip"))
        sidebar._card_leave()
        self.assertEqual([], labels("cut-tooltip"))
        self.assertEqual(rows, sidebar.model["rows"])

    def test_redraft_five_candidates_repaint_after_cut_and_refresh_hover(self):
        sidebar = self.sidebar
        sidebar._load_strip = lambda _: Image.new("RGB", (180, 36), "#54321a")
        sidebar._preview.load_render = lambda _: Image.new("RGBA", (256, 384), "#917855")
        sidebar.show((520, 110, 820, 680))
        self.root.update()
        rows = [*DECK["rows"], *[dict(id=x, name=f"备选{x}", count=1) for x in "cde"]]
        groups = [{"id": "a", "count": 2, "steps": [1, 3], "reasons": ["单卡综合分 44.2"]},
                  {"id": "b", "steps": [2]}, {"id": "c", "steps": [4]}, {"id": "d", "steps": [5]}]
        plan = {"current_count": 35, "target_count": 30, "cut_count": 5, "candidate_groups": groups}
        sidebar.update(dict(DECK, rows=rows, redraft=plan))
        self.root.update()
        canvas = sidebar.card_canvas
        frames = canvas.find_withtag("cut-frame")
        self.assertEqual(len(frames), 4)
        self.assertEqual(len(canvas.find_withtag("card-art")), len(rows))
        self.assertTrue(all(canvas.itemcget(item, "outline") == CUT_YELLOW for item in frames))
        self.assertTrue(all(float(canvas.itemcget(item, "width")) >= 2 for item in frames))
        self.assertIn("候选 1 ×2", self.canvas_strings(canvas))
        sidebar._card_motion(SimpleNamespace(y=8))
        self.assertIn("同名牌占候选第 1、3 位。", " ".join(self.canvas_strings(canvas)))
        self.assertIn("单卡综合分 44.2", " ".join(self.canvas_strings(canvas)))
        self.assertEqual("a", self._open_scheduled_preview().card_id)
        sidebar._start_flash({"a"})
        self.assertEqual(canvas.find_withtag("cut-frame"), frames)
        sidebar._stop_flash()

        # The second copy is gone. The fifth-ranked replacement is highlighted
        # alongside the four remaining cuts, even without moving the cursor.
        revised = [dict(id=x, step=i, reason="调整后的评分") for i, x in enumerate("bacde", 1)]
        after = dict(current_count=34, target_count=30, cut_count=4, partial=True,
                     groups=revised[:4], candidates=revised)
        sidebar.update(dict(DECK, rows=[dict(rows[0], count=1), *rows[1:]], redraft=after))
        self.root.update()
        self.assertEqual(len(canvas.find_withtag("cut-frame")), 5)
        self.assertIn("候选 5", self.canvas_strings(canvas))
        self.assertNotIn("候选 1 ×2", self.canvas_strings(canvas))
        self.assertIn("调整后的评分", " ".join(self.canvas_strings(canvas)))
        self.assertNotIn("单卡综合分 44.2", " ".join(self.canvas_strings(canvas)))
        self.assertIn("还需移除 4 张 · 黄框候选 5 张", sidebar.filter_status.get())
        self.assertIn("待核对", sidebar.filter_status.get())
        sidebar.query.set("火球")
        self.assertEqual(len(canvas.find_withtag("cut-frame")), 1)
        self.assertIn("还需移除 4 张", sidebar.filter_status.get())
        sidebar.query.set("")
        sidebar.update(dict(DECK, redraft=dict(after, current_count=30, cut_count=0, notes="已完成")))
        self.assertFalse(canvas.find_withtag("cut-frame"))
        self.assertFalse(canvas.find_withtag("cut-badge"))
        self.assertEqual(sidebar.filter_status.get(), "已完成")

    def test_cut_frames_exclude_pending_copies_battle_and_other_modes(self):
        sidebar = self.sidebar
        sidebar.show((500, 120, 785, 620))
        self.root.update()
        plan = dict(current_count=31, target_count=30, cut_count=1, candidate_groups=[dict(id="a", steps=[1])])
        model = dict(DECK, pending_rows=[dict(DECK["rows"][0], pending=True)], redraft=plan)
        sidebar.update(model)
        canvas = sidebar.card_canvas
        frames = canvas.find_withtag("cut-frame")
        self.assertEqual(len(frames), 1)
        self.assertGreater(canvas.coords(frames[0])[1], sidebar._row_edges[1])
        sidebar.update_battle(BATTLE)
        sidebar.show_full_deck()
        self.assertFalse(canvas.find_withtag("cut-frame"))
        self.assertFalse(sidebar._cuts)
        sidebar.update(dict(model, mode="ranked"))
        self.assertFalse(canvas.find_withtag("cut-frame"))
        self.assertFalse(sidebar._cuts)

    def test_minion_details_wrap_under_cut_badge_and_follow_hover(self):
        sidebar = self.sidebar
        sidebar.show((450, 120, 680, 480))
        self.root.update()
        low = {"attack": 1, "health": 2, "total": 3, "benchmark": 5, "meets": False}
        good = {"attack": 4, "health": 3, "total": 7, "benchmark": 7, "meets": True}
        rows = [
            dict(id="a", name="很长的卡牌名字可以保留标签", count=3, cost=2, type_name="随从", body=low,
                 traits=["过牌", "补牌", "增益", "站场", "解场", "续航"]),
            dict(id="b", name="合格随从", count=1, cost=3, type_name="随从", body=good, traits=["站场"]),
            dict(id="c", name="法术", count=1, type_name="法术", body=good, traits=["增益"]),
            dict(id="d", name="未知身材随从", count=1, type_name="随从", body=None, traits=["增益"]),
        ]
        rows.extend(dict(id=str(index), name=f"示例{index}", count=1) for index in range(10))
        cut = {"current_count": 35, "target_count": 30, "cut_count": 5,
               "groups": [{"id": "a", "count": 2, "reasons": ["用途重复"]}]}
        sidebar.update(dict(DECK, rows=rows, redraft=cut))
        self.root.update()
        canvas = sidebar.card_canvas
        labels = canvas.find_withtag("body-status")
        self.assertEqual(["1/2 · 身材偏低", "4/3 · 身材达标"], [canvas.itemcget(item, "text") for item in labels])
        self.assertEqual([BODY_LOW, BODY_MEETS], [canvas.itemcget(item, "fill") for item in labels])
        traits = canvas.find_withtag("body-trait")
        self.assertTrue(all(canvas.itemcget(item, "fill") == MUTED for item in traits))
        self.assertEqual(8, len(traits))
        first = sidebar._row_edges[1]
        self.assertGreater(first, sidebar.row_height + sidebar.compact_font.metrics("linespace"))
        self.assertEqual(canvas.coords(canvas.find_withtag("cut-frame")[0])[3], first - 2)
        badge_boxes = [canvas.bbox(item) for item in canvas.find_withtag("cut-badge")]
        self.assertGreater(canvas.bbox(labels[0])[1], max(box[3] for box in badge_boxes))
        self.assertEqual(sidebar.row_height, sidebar._row_edges[3] - sidebar._row_edges[2])
        self.assertGreater(sidebar._row_edges[4] - sidebar._row_edges[3], sidebar.row_height)

        sidebar._card_motion(SimpleNamespace(y=sidebar.row_height + 2))
        self.assertEqual("a", sidebar._local_id)
        tooltips = [canvas.itemcget(item, "text") for item in canvas.find_withtag("cut-tooltip")
                    if canvas.type(item) == "text"]
        self.assertTrue(any("用途重复" in text and "参考线 5" in text for text in tooltips))
        canvas.yview_moveto(first / sidebar._row_edges[-1])
        self.root.update()
        sidebar._card_motion(SimpleNamespace(y=first + 5 - canvas.canvasy(0)))
        self.assertEqual("b", sidebar._local_id)
        sidebar.query.set("过牌")
        self.assertEqual(["a"], [row["id"] for row in sidebar._rows])

    def test_hover_prioritizes_local_row_then_restores_candidate(self):
        canvas = self.sidebar.card_canvas
        _, first_bg, _, first_name, _ = self.sidebar._items[0]
        _, second_bg, _, second_name, _ = self.sidebar._items[1]
        self.sidebar.highlight("offered")
        self.assertEqual(LINK, canvas.itemcget(first_bg, "fill"))
        self.assertEqual(ACCENT, canvas.itemcget(first_name, "fill"))
        self.sidebar._card_motion(SimpleNamespace(y=9))
        self.assertEqual(LINK, canvas.itemcget(second_bg, "fill"))
        self.assertEqual(ACCENT, canvas.itemcget(second_name, "fill"))
        self.sidebar._set_local(None)
        self.assertEqual(LINK, canvas.itemcget(first_bg, "fill"))
        self.assertEqual(PANEL, canvas.itemcget(second_bg, "fill"))
        self.sidebar.highlight()
        self.assertEqual(PANEL, canvas.itemcget(first_bg, "fill"))

    def test_close_is_idempotent_if_toplevel_already_destroyed(self):
        self.sidebar.window.destroy()
        self.sidebar.close()
        self.sidebar.close()
        self.assertIsNone(self.sidebar.hwnd)

    @unittest.skipUnless(os.name == "nt", "Requires Windows")
    def test_native_bounds_no_activation_and_show_restore(self):
        user = ct.WinDLL("user32", use_last_error=True)
        user.GetWindowLongW.argtypes = (wt.HWND, ct.c_int)
        user.GetWindowLongW.restype = wt.LONG
        user.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
        user.GetForegroundWindow.restype = wt.HWND
        user.IsWindowVisible.argtypes = (wt.HWND,)
        user.ShowWindow.argtypes = (wt.HWND, ct.c_int)
        user.ShowWindow.restype = wt.BOOL
        user.SendMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        user.SendMessageW.restype = ct.c_ssize_t
        user.GetCursorPos.argtypes = (ct.POINTER(wt.POINT),)
        initial = user.GetForegroundWindow()
        for box in ((450, 120, 708, 565), (-100, 145, 158, 590)):
            self.sidebar.show(box)
            self.root.update()
            self.assertEqual(initial, user.GetForegroundWindow())
            self.assertTrue(user.IsWindowVisible(self.sidebar.hwnd))
            self.assertEqual(0x08000080, user.GetWindowLongW(self.sidebar.hwnd, -20) & 0x08000080)
            user.ShowWindow(self.sidebar.hwnd, 0)
            self.assertFalse(user.IsWindowVisible(self.sidebar.hwnd))
            self.assertTrue(self.sidebar.ensure_topmost())
            self.assertEqual(initial, user.GetForegroundWindow())
            self.assertTrue(user.IsWindowVisible(self.sidebar.hwnd))
            self.assertTrue(user.GetWindowLongW(self.sidebar.hwnd, -20) & 0x00000008)
            self.sidebar._search_box = None
            self.assertEqual(3, user.SendMessageW(self.sidebar.hwnd, 0x0021, self.sidebar.hwnd, (0x0201 << 16) | 1))
            point = wt.POINT()
            if user.GetCursorPos(ct.byref(point)):
                self.sidebar._search_box = (point.x - 1, point.y - 1, point.x + 2, point.y + 2)
                self.assertEqual(1, user.SendMessageW(self.sidebar.hwnd, 0x0021, self.sidebar.hwnd, (0x0201 << 16) | 1))
                self.assertEqual(3, user.SendMessageW(self.sidebar.hwnd, 0x0021, self.sidebar.hwnd, (0x0200 << 16) | 1))
            rect = wt.RECT()
            self.assertTrue(user.GetWindowRect(self.sidebar.hwnd, ct.byref(rect)))
            self.assertEqual(box, (rect.left, rect.top, rect.right, rect.bottom))
            self.sidebar.hide()
            self.root.update()
            self.assertFalse(user.IsWindowVisible(self.sidebar.hwnd))
            self.assertFalse(self.sidebar.ensure_topmost())
