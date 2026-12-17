import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

from arena_ui import ArenaWindow, CardLookup, DraftSession, source_summary
from scoring import rank_offers


CARDS = [
    {"id": "A", "name": "山谷守望者", "name_en": "Vale Watcher", "cost": 2,
     "classes": ["MAGE"], "type": "MINION"},
    {"id": "B", "name": "星火斥候", "name_en": "Fire Scout", "cost": 5,
     "classes": ["NEUTRAL"], "type": "MINION"},
    {"id": "C", "name": "风暴狼", "name_en": "Storm Wolf", "cost": 4,
     "classes": ["NEUTRAL"], "type": "MINION"},
    {"id": "D", "name": "风暴狼", "name_en": "Storm Wolf", "cost": 3,
     "classes": ["HUNTER"], "type": "MINION"},
]


def snapshot(tier=90):
    return {
        "metadata": {"patch": "37.2", "verified_date": "2026-12-04", "region": "CN",
                     "sources": {"heartharena": {"status": "已载入", "date": "2026-12-04"}}},
        "cards": CARDS,
        "stats": [{"id": "A", "class_name": "MAGE", "mode": "arena", "tier": tier}],
    }


class SessionTests(unittest.TestCase):
    def test_search_bundles_and_duplicate_names(self):
        lookup = CardLookup(CARDS)
        self.assertEqual(["山谷守望者 [A]"], lookup.suggestions("Vale", "MAGE"))
        self.assertEqual([["A", "B"], ["C"], ["D"]], lookup.groups(
            ["山谷守望者 ＋ Fire Scout", "风暴狼", "风暴狼 [D]"], "MAGE"))
        with self.assertRaisesRegex(ValueError, "对应多张牌"):
            lookup.resolve("风暴狼", "HUNTER")
        with self.assertRaisesRegex(ValueError, "请填写选项 2"):
            lookup.groups(["A", "", "C"], "MAGE")

    def test_state_round_trip_and_corrupt_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.json"
            draft = DraftSession(path)
            draft.commit(["A", "A", "B"])
            draft.save()
            self.assertEqual(["A", "A", "B"], DraftSession(path).deck)
            path.write_text("broken", encoding="utf-8")
            draft = DraftSession(path)
            self.assertEqual([], draft.deck)
            self.assertIsNotNone(draft.load_error)

    def test_source_status_keeps_verification_date_distinct(self):
        footer = source_summary(snapshot()["metadata"])
        self.assertIn("补丁 37.2 · 范围 CN · 卡池核查 2026-12-04", footer)
        self.assertIn("HearthArena 已载入（2026-12-04）", footer)
        metadata = snapshot()["metadata"]
        metadata["sources"]["hsreplay"] = {"status": "mixed_patch", "region": "GLOBAL",
                                          "mode": "underground", "window_days": 4, "date": "2026-12-04"}
        metadata["refresh_errors"] = ["缓存仍可用"]
        footer = source_summary(metadata)
        self.assertIn("HSReplay 跨版本 全球汇总 地下 近4天（2026-12-04）", footer)
        self.assertIn("刷新有未完成项", footer)

    def test_current_card_preferred_and_removed_card_rejected(self):
        catalog = [dict(CARDS[2], pool_status="rotation_candidate"),
                   dict(CARDS[3], classes=["NEUTRAL"], pool_status="removed")]
        lookup = CardLookup(catalog)
        self.assertEqual("C", lookup.resolve("风暴狼", "MAGE"))
        with self.assertRaisesRegex(ValueError, "已被官方移出"):
            lookup.groups(["D", "C", "C"], "MAGE")

    def test_replacement_round_trip_and_undo(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.json"
            draft = DraftSession(path)
            draft.mode = "地下竞技场"
            draft.commit(["A"] * 30)
            draft.replace("A", "B")
            draft.save()
            draft = DraftSession(path)
            self.assertEqual(1, draft.deck.count("B"))
            self.assertEqual(["B"], draft.undo())
            self.assertEqual(["A"] * 30, draft.deck)


class WindowTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def fill(self, window, names=("A", "B", "C")):
        for variable, name in zip(window.option_values, names):
            variable.set(name)

    def drain(self, window):
        deadline = time.monotonic() + 3
        while window.active_job and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(window.active_job)

    def test_rank_commit_undo_and_refresh(self):
        window = ArenaWindow(self.root, snapshot, rank_offers, rules=[], refresh=lambda: snapshot(20))
        self.fill(window)
        window._rank()
        self.assertEqual("A", window.ranked[0]["ids"][0])
        old_rank = window.ranked[0]
        window._commit(old_rank)
        self.assertEqual(["A"], window.session.deck)
        self.assertEqual("已选 1 / 30 张", window.deck_count.get())
        window._undo()
        self.assertEqual([], window.session.deck)
        window._commit(old_rank)
        self.assertEqual([], window.session.deck)
        window._refresh()
        self.drain(window)
        self.fill(window)
        window._rank()
        self.assertNotEqual("A", window.ranked[0]["ids"][0])

    def test_ocr_fills_three_candidates_and_context_clears_draft(self):
        window = ArenaWindow(self.root, snapshot, rank_offers, rules=[], ocr=lambda cards, hero: ["A", "B", "C"])
        window._ocr()
        self.drain(window)
        self.assertEqual(("山谷守望者 [A]", "星火斥候 [B]", "风暴狼 [C]"), window._candidate_text())
        self.assertEqual([], window.session.deck)
        window._rank()
        window._commit(window.ranked[0])
        window.mode.set("地下竞技场")
        with patch("arena_ui.messagebox.askyesno", return_value=False):
            window._context_changed()
        self.assertEqual("普通竞技场", window.mode.get())
        self.assertEqual(["A"], window.session.deck)
        window.mode.set("地下竞技场")
        with patch("arena_ui.messagebox.askyesno", return_value=True):
            window._context_changed()
        self.assertEqual("地下竞技场", window.session.mode)
        self.assertEqual([], window.session.deck)

    def test_underground_replacement_commits_one_for_one(self):
        window = ArenaWindow(self.root, snapshot, rank_offers, rules=[])
        window.mode.set("地下竞技场")
        window._context_changed()
        window.session.commit(["A"] * 30)
        window._show_deck()
        window.deck_list.selection_set(0)
        window._stage_replacement()
        self.fill(window, ("B", "C", "D"))
        window._rank()
        window._commit(window.ranked[0])
        self.assertEqual(30, len(window.session.deck))
        self.assertEqual(29, window.session.deck.count("A"))
        self.assertEqual(1, window.session.deck.count("B"))
        window._undo()
        self.assertEqual(["A"] * 30, window.session.deck)


if __name__ == "__main__":
    unittest.main()
