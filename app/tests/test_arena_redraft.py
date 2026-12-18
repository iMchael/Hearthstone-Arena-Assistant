from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_data import load_data
from arena_redraft import recommend_cuts
from arena_rules import build_rules


def card(card_id, cost, *, text="", card_type="MINION", tags=()):
    return {"id": card_id, "name": f"卡牌 {card_id}", "type": card_type,
            "cost": cost, "text": text, "tags": tags, "classes": ["HUNTER"]}


def tier(card_id, score, class_name="HUNTER"):
    return {"id": card_id, "tier": score, "class_name": class_name, "mode": ""}


def run(deck, cards, stats=(), rules=(), **kwargs):
    return recommend_cuts(deck, cards, stats, rules, class_name="HUNTER", **kwargs)


class ArenaRedraftTests(unittest.TestCase):
    def test_five_choices_refresh_until_target_without_overcutting(self):
        deck = list('abcdefg') + ['filler'] * 28
        cards = [card(identifier, 4) for identifier in dict.fromkeys(deck)]
        stats = [tier(identifier, 25 + 8 * i) for i, identifier in enumerate(dict.fromkeys(deck))]
        for index, removed in enumerate(('a', 'filler', 'b', 'g', 'c')):
            plan = run(deck, cards, stats)
            self.assertFalse(plan['partial'])
            self.assertEqual(plan['cut_count'], 5 - index)
            self.assertEqual(len(plan['recommendations']), 5 - index)
            self.assertEqual(plan['recommendations'], plan['candidates'][:5 - index])
            self.assertEqual(len(plan['remaining_deck']), 30)
            self.assertEqual([row['id'] for row in plan['candidates']], deck[:5])
            self.assertEqual([row['step'] for row in plan['candidates']], [1, 2, 3, 4, 5])
            self.assertEqual(sum(row['count'] for row in plan['candidate_groups']), 5)
            deck.remove(removed)
        self.assertEqual(run(deck, cards, stats)['candidates'], [])
        deck.append('a')
        self.assertEqual(run(deck, cards, stats)['candidates'][0]['id'], 'a')

    def test_partial_first_frame_can_rank_only_confirmed_remaining_copies(self):
        cards = [card(identifier, 4) for identifier in 'abcd']
        stats = [tier(identifier, score) for identifier, score in zip('abcd', (66, 70, 35, 22))]
        plan = run(['a', 'b', 'c', 'c'], cards, stats, current_count=34)
        self.assertEqual((plan['partial'], plan['cut_count'], plan['current_count']), (True, 4, 34))
        self.assertEqual([row['id'] for row in plan['candidates']], ['c', 'c', 'a', 'b'])
        self.assertEqual(plan['candidate_groups'][0]['steps'], [1, 2])
        self.assertEqual(plan['candidate_groups'][0]['count'], 2)
        self.assertEqual(plan['recommendations'], [])
        self.assertEqual(plan['remaining_deck'], ['a', 'b', 'c', 'c'])
        self.assertEqual(run(['a'], cards, stats, current_count=30)['candidates'], [])
        with self.assertRaises(ValueError):
            run(['b', 'a'], cards, stats, current_count=1)

    def test_35_to_30_removes_exact_copies_and_handles_manual_removal_and_undo(self):
        deck = ["early"] * 5 + ["three"] * 5 + ["mid"] * 12 + ["clear"] * 3 + ["late"] * 5 + ["weak"] * 5
        cards = [card("early", 2), card("three", 3), card("mid", 4), card("clear", 4, card_type="SPELL",
                 text="对所有敌方随从造成$3点伤害。"), card("late", 8), card("weak", 9)]
        stats = [tier(row["id"], 33 if row["id"] == "weak" else 85) for row in cards]
        initial = run(deck, cards, stats)
        self.assertEqual(len(deck), 35)
        self.assertEqual(initial["cut_count"], 5)
        self.assertEqual(len(initial["remaining_deck"]), 30)
        self.assertEqual([row["id"] for row in initial["recommendations"]], ["weak"] * 5)
        self.assertEqual(initial["groups"][0]["count"], 5)
        self.assertIn("减少高费拥堵", initial["recommendations"][0]["reason"])
        manually_edited = list(deck)
        manually_edited.remove("weak")
        repick = run(manually_edited, cards, stats)
        self.assertEqual(repick["cut_count"], 4)
        self.assertEqual(Counter(repick["remaining_deck"]), Counter(initial["remaining_deck"]))
        manually_edited.append("weak")
        self.assertEqual(run(manually_edited, cards, stats)["recommendations"], initial["recommendations"])

    def test_protects_early_curve_and_the_remaining_board_clear(self):
        deck = ["early"] * 4 + ["mid"] * 22 + ["high"] * 3 + ["clear", "other"]
        cards = [card("early", 2), card("mid", 4), card("high", 8),
                 card("clear", 5, card_type="SPELL", text="消灭所有敌方随从。"), card("other", 5)]
        stats = [tier("early", 62), tier("mid", 90), tier("high", 90), tier("clear", 60), tier("other", 68)]
        result = run(deck, cards, stats)
        self.assertEqual(result["recommendations"][0]["id"], "other")
        self.assertEqual(result["after_roles"]["early_two"], 4)
        self.assertEqual(result["after_roles"]["sweeps"], 1)

    def test_preserves_last_partner_in_a_concrete_finisher_package(self):
        cards = [card("finisher", 8), card("partner", 2, tags=["BEAST"]), card("alternate", 6),
                 card("filler", 4), card("early", 2)]
        deck = ["finisher", "partner", "partner", "alternate"] + ["filler"] * 17 + ["early"] * 10
        stats = [tier("finisher", 54), tier("partner", 49), tier("alternate", 62), tier("filler", 90), tier("early", 90)]
        combo = {"key": "close", "label": "组合：强化搭档", "anchor_ids": ["finisher"], "partner_tags": ["BEAST"],
                 "value": 100, "mana_cost": 0, "draws": 15, "min_partners": 2, "win_condition": True}
        self.assertEqual(run(deck, cards, stats)["recommendations"][0]["id"], "partner")
        result = run(deck, cards, stats, [combo])
        self.assertEqual(result["recommendations"][0]["id"], "alternate")
        self.assertEqual(result["remaining_deck"].count("partner"), 2)
        self.assertIn("保留组合", result["recommendations"][0]["reason"])

    def test_mode_and_class_win_rates_do_not_replace_same_context_stats(self):
        cards = [card("weak", 4), card("strong", 4), card("stable", 4)]
        deck = ["weak", "strong"] + ["stable"] * 29
        stats = [tier("weak", 58), tier("strong", 61), tier("stable", 85),
                 {"id": "weak", "class_name": "HUNTER", "mode": "arena", "win_rate": .85, "sample_size": 5000},
                 {"id": "weak", "class_name": "MAGE", "mode": "underground", "win_rate": .95, "sample_size": 5000}]
        self.assertEqual(run(deck, cards, stats)["recommendations"][0]["id"], "weak")
        self.assertEqual(run(deck, cards, stats, mode="arena")["recommendations"][0]["id"], "strong")

    def test_missing_data_is_labeled_without_fabricating_a_rating(self):
        cards = [card("early", 2), card("heavy", 8)]
        result = run(["early"] * 15 + ["heavy"] * 19, cards)
        self.assertEqual(result["status"], "limited_data")
        self.assertEqual(result["coverage"], 0)
        self.assertEqual(result["recommendations"][0]["id"], "heavy")
        self.assertIsNone(result["recommendations"][0]["quality"])
        self.assertIn("数据不足", result["recommendations"][0]["reason"])
        unknown = run(["missing"] * 35, [])
        self.assertEqual(unknown["recommendations"], [])
        self.assertEqual(unknown["cut_count"], 5)
        self.assertEqual(run(["early"] * 30, cards)["status"], "no_cuts")

    def test_real_hunter_redraft_keeps_correct_counts_and_checks_all_35(self):
        base = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as cache:
            snapshot = load_data(base_dir=base, cache_dir=Path(cache))
        deck = ("TTN_078 TTN_715 TTN_731 TTN_860 WW_812 WW_360 WW_813 WW_397 DEEP_005 VAC_407 "
                "VAC_410 VAC_412 VAC_415 VAC_416 VAC_421 VAC_441 WORK_019 CORE_KAR_062 TIME_059 END_013 "
                "END_015 END_033 BE_553 BE_555 BE_730 WORK_018 WORK_018 WW_807 WW_807 WW_807 "
                "WW_809 BE_204 TLC_EVENT_400 TTN_731 TTN_079").split()
        cards = snapshot["cards"]
        result = run(deck, cards, snapshot["stats"], build_rules(cards))
        self.assertEqual(result["known_count"], 35)
        self.assertEqual(len(result["recommendations"]), 5)
        self.assertEqual(len(result["remaining_deck"]), 30)
        self.assertEqual(Counter(result["remaining_deck"]) + Counter(row["id"] for row in result["recommendations"]),
                         Counter(deck))
        self.assertEqual(result["after_roles"]["sweeps"], result["before_roles"]["sweeps"])
        self.assertGreaterEqual(result["after_roles"]["early_two"], 5)


if __name__ == "__main__":
    unittest.main()
