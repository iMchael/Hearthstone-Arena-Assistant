from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_data import load_data
from arena_history_review import review_pick, review_run
from arena_rules import build_rules


CARDS = [
    {"id": "slow", "name": "慢牌", "cost": 7, "type": "MINION"},
    {"id": "board", "name": "前期随从", "cost": 2, "type": "MINION"},
    {"id": "spell", "name": "定点解牌", "cost": 4, "type": "SPELL", "text": "消灭一个敌方随从。"},
    {"id": "draw", "name": "补给随从", "cost": 4, "type": "MINION", "text": "战吼：抽一张牌。"},
]


def event(side, card_id, turn, order=1):
    return {"side": side, "card_id": card_id, "turn": turn, "order": order, "origin": "deck"}


class HistoryReviewTests(unittest.TestCase):
    def test_actual_pick_uses_captured_scores_features_and_source(self):
        pick = {"id": "decision-1", "selected": ["slow"], "confirmed": True, "stage": "draft",
                "score_source": {"label": "当时版本估分"}, "options": [
                    {"ids": ["slow"], "score": 62, "curve_bonus": -2},
                    {"ids": ["board"], "score": 72, "curve_bonus": 2},
                    {"ids": ["draw"], "score": 66, "curve_bonus": 0},
                ]}
        review = review_pick(pick, CARDS, number=4)
        self.assertEqual((review["id"], review["decision_id"], review["number"]), ("slow", "decision-1", 4))
        self.assertEqual((review["evidence"], review["best_card_id"], review["score_gap"]), ("recorded_scores", "board", 10))
        self.assertTrue(review["alternatives"][0]["selected"])
        self.assertEqual(review["score_source"], "当时版本估分")
        self.assertIn("费用曲线适配", review["detail"])
        after = review_run({"picks": [pick]}, CARDS, stats=[{"id": "slow", "tier": 100}])
        self.assertEqual(after["pick_reviews"][0]["chosen_score"], 62)
        self.assertIn("优先回看", after["recommendations"][0])

    def test_unverified_or_missing_candidates_never_become_a_historical_mistake(self):
        tentative = {"selected": ["slow"], "confirmed": True, "offers_verified": False,
                     "options": [{"ids": ["slow"], "score": 10}, {"ids": ["board"], "score": 100}]}
        run = review_run({"mode": "arena", "picks": [tentative, {"selected": ["draw"], "confirmed": True}],
                          "deck": ["slow"] * 20 + ["board"] * 3 + ["draw"] * 7}, CARDS)
        self.assertEqual(run["coverage"]["confirmed_picks"], 2)
        self.assertEqual(run["coverage"]["scored_picks"], 0)
        self.assertEqual(run["pick_reviews"][0]["alternatives"], [])
        self.assertIsNone(run["pick_reviews"][0]["score_gap"])
        self.assertIn("历史候选和评分记录有限", run["summary"])
        self.assertIn("0–3 费站场牌有 3 张", run["recommendations"][0])

    def test_bundle_identity_uses_order_independent_copies_and_ties_show_chosen(self):
        pick = {"selected": ["board", "slow", "board"], "confirmed": True, "stage": "legendary", "options": [
            {"ids": ["spell", "slow", "board"], "score": 79},
            {"ids": ["slow", "board", "board"], "score": 79},
            {"ids": ["slow", "slow", "board"], "score": 77},
        ]}
        result = review_pick(pick, CARDS)
        self.assertEqual(result["name"], "慢牌套牌")
        self.assertEqual(result["best_card_id"], "slow")
        self.assertEqual(result["score_gap"], 0)
        self.assertEqual([row["selected"] for row in result["alternatives"]], [False, True, False])

    def test_partial_scores_label_scope_and_comparability(self):
        pick = {"selected": ["slow"], "confirmed": True, "options": [
            {"ids": ["slow"], "score": 42}, {"ids": ["board"], "score": 66}, {"ids": ["draw"], "score": None},
        ]}
        result = review_pick(pick, CARDS)
        self.assertIn("已留分候选", result["summary"])
        self.assertIn("2 费随从", result["detail"])
        pick["options"][0]["source"] = "来源甲"
        pick["options"][1]["source"] = "来源乙"
        self.assertEqual(review_pick(pick, CARDS)["evidence"], "recorded_options")

    def test_actual_results_and_completed_match_specific_review(self):
        record = {"mode": "underground", "wins": 1, "losses": 1, "unknown_results": 1, "final_deck": ["slow", "draw"],
                  "matches": [
                      {"match_id": "m1", "outcome": "win", "turns": 10, "deck": ["board", "spell"],
                       "plays": [event("own", "board", 3), event("opponent", "slow", 6), event("own", "spell", 9)]},
                      {"match_id": "m2", "outcome": "loss", "turns": 12, "plays": [event("opponent", "board", 4)]},
                      {"match_id": "m3", "outcome": None, "ended_at": "2026-12-08T00:12:00+08:00"},
                      {"match_id": "live", "outcome": None},
                  ]}
        result = review_run(record, CARDS)
        self.assertIn("1 胜 1 负", result["summary"])
        self.assertIn("1 场结果待核对", result["summary"])
        self.assertIn("我方 2 次、对手 2 次", result["summary"])
        self.assertEqual(result["deck_profile"]["source"], "最终牌组")
        self.assertEqual([review["match_id"] for review in result["match_reviews"]], ["m1", "m2", "m3"])
        first, second, third = result["match_reviews"]
        self.assertIn("本场获胜", first["summary"])
        self.assertIn("第 3 个交替回合记录到前期随从", first["recommendations"][0])
        self.assertIn("定点解牌", first["recommendations"][1])
        self.assertIn("对手第 4 个交替回合打出前期随从", second["recommendations"][0])
        self.assertEqual(second["coverage"]["deck_count"], 0)
        self.assertIn("结果待核对", third["summary"])

    def test_real_hunter_deck_local_catalog_advice_resolves_names(self):
        base = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as cache:
            repo = load_data(base_dir=base, cache_dir=Path(cache))
        deck = "TTN_078 TTN_715 TTN_731 TTN_860 WW_812 WW_360 WW_813 WW_397 DEEP_005 VAC_407 VAC_410 VAC_412 VAC_415 VAC_416 VAC_421 VAC_441 WORK_019 CORE_KAR_062 TIME_059 END_013 END_015 END_033 BE_553 BE_555 BE_730 WORK_018 WORK_018 WW_807 WW_807 WW_807".split()
        summary = review_run({"mode": "underground", "class_name": "HUNTER", "deck": deck}, repo["cards"],
                             rules=build_rules(repo["cards"]))
        self.assertEqual(summary["deck_profile"]["known_count"], 30)
        self.assertEqual(sum(row["count"] for row in summary["deck_profile"]["curve_exact"]), 30)
        self.assertEqual(summary["coverage"]["confirmed_results"], 0)
        self.assertIn("最早已确认牌组 30 张", summary["summary"])

    def test_verified_redraft_snapshot_takes_precedence_over_previous_match(self):
        record = {"deck": ["board"], "deck_snapshots": [{"phase": "initial", "ids": ["board"]},
                  {"phase": "redraft", "ids": ["slow", "spell"]}],
                  "matches": [{"match_id": "earlier", "outcome": "win", "deck": ["board"], "deck_verified": True}]}
        result = review_run(record, CARDS)
        self.assertEqual(result["deck_profile"]["source"], "最近确认的重铸牌组")
        self.assertEqual(result["deck_profile"]["deck_count"], 2)
        self.assertEqual(result["match_reviews"][0]["coverage"]["deck_count"], 1)


if __name__ == "__main__":
    unittest.main()
