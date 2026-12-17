import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from arena_history_ui import _portrait_content
from arena_ui import ArenaWindow
from scoring import rank_offers


CARDS = [
    {"id": "A", "name": "激流元素", "cost": 3, "type": "MINION", "classes": ["MAGE"],
     "attack": 3, "health": 4, "text": "<b>战吼</b>：抽一张牌。"},
    {"id": "B", "name": "火球术", "cost": 4, "type": "SPELL", "classes": ["MAGE"], "text": "造成 6 点伤害。"},
    {"id": "C", "name": "破晓战斧", "cost": 5, "type": "WEAPON", "classes": ["WARRIOR"]},
]


def record(run_id, wins):
    return {
        "run_id": run_id, "mode": "underground", "class_name": "MAGE", "wins": wins, "losses": 1,
        "ties": 0, "unknown_results": 0, "started_at": "2026-12-07T10:00:00+00:00",
        "ended_at": "2026-12-07T11:00:00+00:00", "status": "finished",
        "deck": ["A", "A", "B"], "final_deck": ["A", "B", "C"],
        "picks": [{"id": 1, "selected": ["A"], "confirmed": True}],
        "matches": [{"match_id": "m1", "started_at": "2026-12-07T10:20:00+00:00", "outcome": "win",
                     "deck": ["A", "B", "C"],
                     "plays": [{"side": "opponent", "card_id": "C", "turn": 2, "order": 3},
                               {"side": "own", "card_id": "A", "turn": 1, "order": 1}]},
                    {"match_id": "m2", "started_at": "2026-12-07T10:40:00+00:00", "outcome": "loss",
                     "plays": []}],
        "review": {"summary": "已保存轮次分析。", "recommendations": ["保留更均衡的前期曲线。"],
                   "match_reviews": [{"match_id": "m1", "outcome": "win", "summary": "已保存第一场分析。"}],
                   "pick_reviews": [{"id": "A", "number": 1, "summary": "已保存真实候选比较。"}]},
    }


class MemoryHistory:
    def __init__(self):
        self.calls = []
        self.records = [record("recent", 3), record("older", 2)]

    def list_runs(self, days=14):
        self.calls.append(days)
        return self.records[:1] if days == 7 else self.records

    def get_run(self, run_id):
        return next((run for run in self.records if run["run_id"] == run_id), None)


def tree(widget):
    yield widget
    for child in widget.winfo_children():
        yield from tree(child)


def labels(widget):
    strings = []
    for child in tree(widget):
        if isinstance(child, (tk.Label, tk.Button)):
            strings.append(child.cget("text"))
        elif isinstance(child, tk.Canvas):
            strings.extend(child.itemcget(item, "text") for item in child.find_all() if child.type(item) == "text")
    return strings


class HistoryUITests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.history = MemoryHistory()
        self.panel = ArenaWindow(self.root, lambda: {"cards": CARDS, "stats": []}, rank_offers,
                                 rules=[], history=self.history,
                                 load_strip=lambda _: Image.new("RGB", (160, 34), "#c38950"),
                                 load_card=lambda card_id: Image.new("RGB", (256, 256), "#4e946e") if card_id == "A" else None)
        self.root.geometry("1100x720+90+90")
        self.root.update()

    def test_excel_export_uses_selected_run_or_all_recent_runs(self):
        self.panel.history_view.select_run("older")
        calls = []

        def run_job(_banner, operation, completed, *, failed=None):
            completed(operation())

        def export(path, runs, *, cards):
            calls.append((path, [run["run_id"] for run in runs], tuple(cards)))
            return Path(path)

        with (patch.object(self.panel, "_start_job", side_effect=run_job),
              patch("arena_ui.filedialog.asksaveasfilename", return_value="test.xlsx") as dialog,
              patch("arena_history_export.export_history", side_effect=export),
              patch("arena_ui.messagebox.showinfo")):
            self.panel.export_history_excel()
            self.panel.export_history_excel(all_runs=True)
        self.assertEqual([call[1] for call in calls], [["older"], ["recent", "older"]])
        self.assertEqual(dialog.call_args.kwargs["defaultextension"], ".xlsx")
        self.assertIn("A", calls[0][2])

    def test_history_filters_and_keeps_manual_draft_state(self):
        self.history.calls.clear()
        for variable, value in zip(self.panel.option_values, ("A", "B", "C")):
            variable.set(value)
        self.panel._rank()
        self.panel.show_history()
        self.root.update()
        view = self.panel.history_view
        self.assertEqual("history", self.panel.view_name)
        self.assertIn("2 轮  ·  5胜  2负", labels(view))
        self.assertTrue(any(text.startswith("开始 12-07 18:00") for text in labels(view.content)))
        view.select_run("older")
        view.set_days(7)
        self.assertEqual([14, 7], self.history.calls)
        self.assertEqual("recent", view.run_id)
        self.assertIn("1 轮  ·  3胜  1负", labels(view))
        self.panel.show_draft()
        self.assertEqual("draft", self.panel.view_name)
        self.assertEqual(("A", "B", "C"), self.panel._candidate_text())
        self.assertTrue(self.panel.ranked)

    def test_right_archived_deck_version_and_keyword_filter(self):
        view = self.panel.history_view
        self.assertIs(view.selected_record, view.record)
        self.assertIn("75%", labels(view.content))
        self.assertIn("对手职业分布", labels(view.content))
        self.assertIn("3 张", labels(view.deck_panel))
        self.assertIn("破晓战斧", labels(view.deck_body))
        view._select_deck("initial")
        view._set_deck_measure("tags")
        self.root.update()
        self.assertNotIn("破晓战斧", labels(view.deck_body))
        self.assertIn("×2", labels(view.deck_body))
        spell = next(widget for widget in tree(view.deck_measure_body)
                     if isinstance(widget, tk.Button) and widget.cget("text") == "法术 1")
        spell.invoke()
        self.root.update()
        self.assertEqual("法术 · 1 张", view.deck_filter_note.cget("text"))
        self.assertIn("火球术", labels(view.deck_body))
        self.assertNotIn("激流元素", labels(view.deck_body))

    def test_search_and_tactical_review_drill_down(self):
        view = self.panel.history_view
        view.mode_filter.set("普通竞技场")
        view._apply_filters()
        self.assertIsNone(view.selected_record)
        view.mode_filter.set("全部模式")
        view.query.set("法师 older")
        self.assertEqual("older", view.run_id)
        self.assertEqual(["older"], [row["run_id"] for row in view.filtered_runs])
        requests = []
        view.request_tactical_review = lambda *keys: requests.append(keys)
        view._open_tactical(view.record["matches"][1])
        self.assertEqual([("older", "m2")], requests)
        self.assertIn("正在用本场日志核对当时场面、实际行动和备选路线。", labels(view.content))
        report = {"summary": "处理场面时留下了后续抽牌。", "status": "reviewed", "evidence_note": "仅基于当时已知信息。",
                  "coverage": {"decision_count": 4, "reviewed_count": 2},
                  "turns": [{"turn": 8, "headline": "先限制抽牌", "position": {"mana": 5, "max_mana": 5,
                     "own_attack": 2, "opponent_attack": 4, "own_hand": [{"card_id": "B", "name": "火球术", "cost": 4}]},
                     "actual_actions": [{"label": "用随从攻击英雄"}],
                     "alternative_actions": [{"label": "用火球术去除敌方随从", "card_id": "B", "reason": "限制后续补牌。"}],
                     "rationale": "去除抽牌点能减少对手的后续价值。"}]}
        view.finish_tactical_review("older", "m2", report)
        rendered = labels(view.content)
        for line in ("日志第 8 回合 · 先限制抽牌", "我方法力 5/5 · 场攻 2–4", "实际路线", "1. 用随从攻击英雄",
                     "备选路线", "1. 用火球术去除敌方随从", "限制后续补牌。", "已核对 2/4 个决策片段", "仅基于当时已知信息。"):
            self.assertIn(line, rendered)

        view.finish_tactical_review("older", "m2", {"summary": "记录还需要核对。", "status": "limited"})
        retry = next(widget for widget in tree(view.content)
                     if isinstance(widget, tk.Button) and widget.cget("text") == "重新分析")
        retry.invoke()
        self.assertEqual([("older", "m2"), ("older", "m2")], requests)

    def test_deck_timeline_review_and_full_hover_share_real_metadata(self):
        self.panel.show_history()
        self.root.update()
        view = self.panel.history_view
        view.select_tab("构筑")
        self.root.update()
        self.assertIn("原始牌组  ·  3 张", labels(view.content))
        self.assertIn("重选后牌组  ·  3 张", labels(view.content))
        self.assertIn("相对原始牌组加入 1 张、移出 1 张", labels(view.content))
        self.assertIn("×2", labels(view.content))
        source = next(widget for widget in tree(view.content) if isinstance(widget, tk.Canvas)
                      and "激流元素" in labels(widget))
        x, y = source.winfo_rootx() + 12, source.winfo_rooty() + 8
        hover = self.panel.card_hover
        hover.request(source, "A", x, y)
        self.root.after_cancel(hover.pending)
        hover._show(x, y)
        self.assertIsNotNone(hover.photo)
        self.assertEqual((176, 176), (hover.photo.width(), hover.photo.height()))
        self.assertIn("3 费  ·  随从  ·  法师  ·  3/4", labels(hover.panel))
        self.assertIn("战吼：抽一张牌。", labels(hover.panel))
        view.select_tab("对局时间线")
        self.root.update()
        self.assertIsNone(hover.panel)
        timeline = labels(view.content)
        self.assertLess(timeline.index("第 1 回合"), timeline.index("第 2 回合"))
        self.assertLess(timeline.index("激流元素"), timeline.index("破晓战斧"))
        self.assertIn("查看本场牌组 · 3 张", timeline)
        view._choose_match(view.record["matches"][1])
        self.assertIn("本场缺少可核对的出牌记录。", labels(view.content))
        view.select_tab("复盘")
        self.root.update()
        for saved in ("已保存轮次分析。", "已保存第一场分析。", "已保存真实候选比较。"):
            self.assertIn(saved, labels(view.content))

    def test_empty_history_has_no_invented_runs(self):
        self.history.records.clear()
        self.panel.show_history()
        self.root.update()
        view = self.panel.history_view
        self.assertIsNone(view.run_id)
        self.assertEqual("最近 14 天暂无竞技场记录。", view.totals.cget("text"))

    def test_white_letterbox_cropped_without_trimming_illustration(self):
        art = Image.new("RGB", (30, 30), "white")
        image = Image.new("RGB", (21, 30), "#61a487")
        art.paste(image, (5, 0))
        self.assertEqual(image.tobytes(), _portrait_content(art).tobytes())
        self.assertEqual((30, 30), art.size)
