import unittest
from itertools import combinations, combinations_with_replacement

from arena_curve import curve_reference, mana_curve
from scoring import _joint_probability, rank_offers


CARDS = [
    {"id": "a", "name": "收尾", "cost": 9, "type": "MINION", "tags": ["dragon"]},
    {"id": "b", "name": "搭档", "cost": 4, "type": "MINION", "tags": ["DRAGON"]},
    {"id": "c", "name": "三费", "cost": 3, "type": "MINION"},
    {"id": "d", "name": "七费", "cost": 7, "type": "MINION"},
]

STRONG_RULE = {
    "key": "closing", "label": "双龙", "anchor_ids": ["a"], "partner_tags": ["dragon"],
    "value": 90, "mana_cost": 1, "draws": 10, "win_condition": True,
}


def tier(card_id, value, class_name="MAGE", mode=""):
    return {"id": card_id, "tier": value, "class_name": class_name, "mode": mode}


def hs(card_id, class_name="MAGE", mode="arena", **metrics):
    return {"id": card_id, "mode": mode, "class_name": class_name, **metrics}


def rank(offers, deck=(), stats=(), rules=(), **kwargs):
    return rank_offers(offers, deck, CARDS, stats, rules, class_name="MAGE", **kwargs)


class ScoringTests(unittest.TestCase):
    def test_win_rate_precedes_pick_rate_across_equal_tiers(self):
        stats = [
            tier("c", 65), tier("d", 65),
            hs("c", win_rate=.61, pick_rate=.40, sample_size=4000, pick_sample_size=1000),
            hs("d", win_rate=.50, pick_rate=.80, sample_size=4000, pick_sample_size=1000),
        ]
        self.assertEqual(rank([["d"], ["c"]], stats=stats)[0]["ids"], ["c"])

    def test_true_pick_rate_breaks_quality_tie(self):
        stats = [
            tier("c", 62), tier("d", 62),
            hs("c", pick_rate=.7, pick_sample_size=400, deck_rate=.01),
            hs("d", pick_rate=.4, pick_sample_size=400, deck_rate=.90),
        ]
        self.assertEqual(rank([["d"], ["c"]], stats=stats)[0]["ids"], ["c"])

    def test_only_play_rate_is_displayed_without_implying_quality(self):
        result = rank([["c"]], stats=[hs("c", deck_rate=.9)])[0]
        self.assertEqual(result["base_score"], 55)
        self.assertEqual(result["coverage"], 0)
        self.assertEqual(result["cards"][0]["deck_rate"], .9)
        self.assertIsNone(result["cards"][0]["pick_rate"])

    def test_stats_shrink_one_game_rate_toward_neutral(self):
        stats = [
            hs("c", win_rate=1, sample_size=1),
            hs("d", win_rate=.58, sample_size=3500),
        ]
        results = rank([["c"], ["d"]], stats=stats)
        self.assertEqual(results[0]["ids"], ["d"])
        self.assertLess(results[1]["score"], 56)

    def test_sparse_win_estimate_cannot_overwhelm_independent_tier(self):
        stats = [tier("a", 69), hs("a", win_rate=.38, sample_size=17)]
        result = rank([["a"]], deck=["b", "b"], stats=stats, rules=[STRONG_RULE])[0]
        self.assertAlmostEqual(result["base_score"], 67.82)
        self.assertTrue(result["priority"])

    def test_mixes_class_tier_with_only_exact_mode_and_class_wins(self):
        stats = [
            tier("c", 110, "NEUTRAL"), tier("c", 69),
            hs("c", class_name="HUNTER", win_rate=.99, sample_size=1000),
            hs("c", mode="underground", pick_rate=.84, pick_sample_size=2000),
            hs("c", mode="", win_rate=.89, sample_size=9000),
            hs("c", win_rate=.52, sample_size=180),
        ]
        result = rank([["c"]], stats=stats)[0]["cards"][0]
        self.assertEqual(result["tier"], 69)
        self.assertEqual(result["win_rate"], .52)
        self.assertIsNone(result["pick_rate"])

    def test_tier_above_ninety_remains_monotonic(self):
        result = rank([["c"], ["d"]], stats=[tier("c", 110), tier("d", 128)])
        self.assertEqual(result[0]["ids"], ["d"])
        self.assertLess(result[0]["score"], 100)

    def test_joint_probability_matches_exhaustive_draws_with_overlapping_roles(self):
        deck = ["a", "x", "x", "b", "z", "z", "z"]
        anchors, partners = {"a", "x"}, {"x", "b"}
        samples = list(combinations(range(len(deck)), 4))
        successes = 0
        for draw in samples:
            for anchor in draw:
                if deck[anchor] in anchors and sum(idx != anchor and deck[idx] in partners for idx in draw) >= 2:
                    successes += 1
                    break
        result = _joint_probability(deck, anchors, partners, len(deck), 4, 2)
        self.assertAlmostEqual(result, successes / len(samples))

    def test_model_matches_all_unordered_five_card_decks_and_draw_windows(self):
        anchors, partners = {"a", "x"}, {"x", "b"}
        samples = {draws: list(combinations(range(5), draws)) for draws in range(2, 6)}
        for deck in combinations_with_replacement("abxz", 5):
            for draws, sample_set in samples.items():
                for minimum in range(1, draws):
                    successful = sum(any(
                        deck[anchor] in anchors
                        and sum(index != anchor and deck[index] in partners for index in sample) >= minimum
                        for anchor in sample
                    ) for sample in sample_set)
                    predicted = _joint_probability(deck, anchors, partners, 5, draws, minimum)
                    self.assertAlmostEqual(predicted, successful / len(sample_set))

    def test_no_self_synergy_from_one_physical_card(self):
        result = rank([["a"]], stats=[tier("a", 85)], rules=[STRONG_RULE])[0]
        self.assertEqual(result["synergies"], [])
        self.assertFalse(result["priority"])

    def test_synergy_reaches_priority_with_two_partners_and_strong_direct_quality(self):
        args = {"rules": [STRONG_RULE], "stats": [tier("a", 68), tier("d", 70)]}
        single = rank([["a"], ["d"]], deck=["b"], **args)
        double = rank([["a"], ["d"]], deck=["b", "b"], **args)
        one_partner = next(row for row in single if row["ids"] == ["a"])
        self.assertFalse(one_partner["priority"])
        self.assertAlmostEqual(one_partner["synergies"][0]["probability"], 10 * 9 / (30 * 29))
        self.assertEqual(double[0]["ids"], ["a"])
        self.assertTrue(double[0]["priority"])
        self.assertGreaterEqual(double[0]["synergy_index"], 8)

    def test_already_available_combo_only_counts_marginal_lift(self):
        row = rank([["b"]], deck=["a", "b"], stats=[tier("b", 90)], rules=[STRONG_RULE])[0]
        detail = row["synergies"][0]
        self.assertGreater(detail["baseline_probability"], 0)
        self.assertAlmostEqual(detail["increase"], detail["probability"] - detail["baseline_probability"])
        self.assertFalse(row["priority"])

    def test_same_bundle_combination_and_mana_efficiency(self):
        stats = [tier("a", 70), tier("b", 70)]
        cheap = rank([["a", "b", "b"]], stats=stats, rules=[STRONG_RULE])[0]
        expensive_rule = dict(STRONG_RULE, mana_cost=9)
        expensive = rank([["a", "b", "b"]], stats=stats, rules=[expensive_rule])[0]
        self.assertEqual(cheap["synergies"][0]["probability"], expensive["synergies"][0]["probability"])
        self.assertGreater(cheap["score"], expensive["score"])
        self.assertTrue(cheap["priority"])
        self.assertFalse(expensive["priority"])

    def test_favorable_synergy_without_quality_evidence_cannot_get_priority(self):
        row = rank([["a"]], deck=["b"] * 4, rules=[STRONG_RULE])[0]
        self.assertGreater(row["synergy_index"], 8)
        self.assertFalse(row["priority"])

    def test_general_synergy_gain_never_implies_closing_card(self):
        rule = dict(STRONG_RULE, win_condition=False)
        row = rank([["a"]], deck=["b"] * 4, stats=[tier("a", 89)], rules=[rule])[0]
        self.assertGreater(row["synergy_index"], 8)
        self.assertFalse(row["priority"])

    def test_tentative_rule_cannot_trigger_priority_even_with_large_nominal_lift(self):
        rule = dict(STRONG_RULE, confidence=.50)
        row = rank([["a"]], deck=["b"] * 8, stats=[tier("a", 89)], rules=[rule])[0]
        self.assertGreater(row["synergy_index"], 8)
        self.assertFalse(row["priority"])

    def test_curve_bonus_can_break_late_tie_but_not_early_tie(self):
        offers = [["d"], ["c"]]
        stats = [tier("c", 75), tier("d", 75)]
        early = rank(offers, stats=stats)
        late = rank(offers, deck=["d"] * 8, stats=stats)
        self.assertEqual(early[0]["offer_index"], 0)
        self.assertEqual(late[0]["offer_index"], 1)
        self.assertEqual(late[0]["curve_bonus"], 2)

    def test_late_curve_fills_real_low_cost_plays_over_moderately_better_heavy_card(self):
        cards = CARDS + [
            {"id": "two", "cost": 2, "type": "MINION"},
            {"id": "remove", "cost": 2, "type": "SPELL", "text": "造成$3点伤害。"},
            {"id": "draw", "cost": 2, "type": "SPELL", "text": "抽两张牌。"},
        ]
        deck = ["two"] * 2 + ["c"] * 4 + ["d"] * 4 + ["b"] * 18
        stats = [tier("a", 81), tier("remove", 70), tier("draw", 73)]
        offers = [["a"], ["remove"], ["draw"]]
        early = rank_offers(offers, deck[:4], cards, stats, (), class_name="MAGE")
        self.assertEqual(early[0]["ids"], ["a"])
        for mode in ("arena", "underground"):
            with self.subTest(mode=mode):
                rows = rank_offers(offers, deck, cards, stats, (), class_name="MAGE", mode=mode)
                self.assertEqual(rows[0]["ids"], ["remove"])
                self.assertEqual(rows[0]["base_score"], 70)
                self.assertIn("0–2 费可用牌已有 2 张", rows[0]["curve_notes"][0])
                by_id = {row["ids"][0]: row for row in rows}
                self.assertEqual(by_id["draw"]["curve_bonus"], 0)
                self.assertIn("7 费以上已有 4 张", by_id["a"]["curve_notes"][0])
                self.assertGreaterEqual(by_id["a"]["curve_bonus"], -6)
        very_strong = rank_offers(offers, deck, cards, [*stats[1:], tier("a", 99)], (), class_name="MAGE")
        self.assertEqual(very_strong[0]["ids"], ["a"])

    def test_redraft_uses_final_thirty_card_curve_and_waits_for_complete_roster(self):
        cards = CARDS + [{"id": "two", "cost": 2, "type": "MINION"}]
        deck = ["two"] * 3 + ["c"] * 4 + ["d"] * 3 + ["b"] * 24
        stats = [tier("a", 81, "DEATHKNIGHT"), tier("two", 70, "DEATHKNIGHT")]
        offers = [["a"], ["two"]]
        rows = rank_offers(offers, deck, cards, stats, (), class_name="DEATHKNIGHT", mode="underground", deck_size=35)
        self.assertEqual(rows[0]["ids"], ["two"])
        self.assertIn("参考至少 5 张", rows[0]["curve_notes"][0])
        self.assertIn("7 费以上已有 3 张", rows[1]["curve_notes"][0])
        partial = rank_offers(offers, deck[:-1] + ["unknown"], cards, stats, (), class_name="DEATHKNIGHT",
                              mode="underground", deck_size=35)
        self.assertEqual(partial[0]["ids"], ["a"])
        self.assertTrue(all(row["curve_bonus"] == 0 for row in partial))

    def test_curve_reference_keeps_local_sample_separate_from_smoothing(self):
        reference = curve_reference("DEATH_KNIGHT", "underground")
        self.assertEqual(reference["sample_size"], 1)
        self.assertEqual(reference["observed"], (0, 2, 5, 6, 4, 6, 4, 3))
        self.assertEqual(sum(reference["target"]), 30)
        self.assertEqual(reference["target"][3:5], (6, 6))
        self.assertIsNone(curve_reference("MAGE", "arena")["observed"])
        self.assertEqual(mana_curve([{"cost": 2}, {"cost": 2}, {"cost": 9}, {"cost": None}]),
                         (0, 0, 2, 0, 0, 0, 0, 1))

    def test_early_saturated_deck_fills_midgame_instead_of_another_early_pick(self):
        costs = {'existing': 2, 'extra_early': 3, 'mid': 4}
        cards = [{"id": card_id, "type": "MINION", "cost": cost} for card_id, cost in costs.items()]
        rows = rank_offers([['extra_early'], ['mid']], ['existing'] * 29, cards, (), (),
                           class_name='DEATHKNIGHT', mode='underground')
        self.assertEqual(rows[0]["ids"], ['mid'])
        self.assertIn("4 费已有 0 张", rows[0]["curve_notes"][0])
        self.assertLess(rows[1]["curve_bonus"], 0)

    def test_excavate_rewards_fourth_source_for_a_legendary_treasure(self):
        cards = [
            {"id": "miner", "name": "矿工", "type": "MINION", "tags": ["EXCAVATE"], "text": "战吼：发掘一个宝藏。"},
            {"id": "shovel", "type": "WEAPON", "tags": ["EXCAVATE"], "text": "亡语：发掘 一个 宝藏。"},
            {"id": "payoff", "type": "MINION", "tags": ["EXCAVATE"], "text": "如果你已经发掘过两次，获得一个加成。"},
        ]
        def compare(deck, hero):
            return rank_offers([["miner"], ["payoff"]], deck, cards, (), (), class_name=hero)

        early, payoff = compare(["shovel"], "PALADIN")
        fourth, _ = compare(["shovel"] * 3 + ["payoff"], "PALADIN")
        capped, _ = compare(["shovel"] * 3 + ["payoff"], "PRIEST")
        self.assertEqual(early["ids"], ["miner"])
        self.assertEqual(payoff["mechanic_bonus"], 0)
        self.assertEqual(payoff["mechanic_notes"], [])
        self.assertIn("还缺 2 张", " ".join(early["mechanic_notes"]))
        self.assertIn("约 7%", " ".join(fourth["mechanic_notes"]))
        self.assertIn("职业传说宝藏", " ".join(fourth["mechanic_notes"]))
        self.assertGreater(fourth["mechanic_bonus"], early["mechanic_bonus"])
        self.assertGreater(fourth["mechanic_bonus"], capped["mechanic_bonus"])
        self.assertNotIn("职业传说宝藏", " ".join(capped["mechanic_notes"]))

    def test_bilateral_resource_is_separate_from_standard_minion_stats(self):
        cards = [
            {"id": "panda", "name": "原始熊猫人", "type": "MINION", "attack": 3, "health": 2, "cost": 2,
             "text": "在一张卡牌进入你的手牌后，使双方玩家各获得一张随机法术牌。"},
        ]
        row, = rank_offers([["panda"]], [], cards, [tier("panda", 75)], (), class_name="MAGE")
        self.assertEqual(row["base_score"], 75)
        self.assertEqual(row["score"], 74)
        self.assertIn("3/2 达到 2 费身材标准", row["mechanic_notes"][0])
        self.assertIn("对手获得的资源", row["mechanic_notes"][1])

    def test_invalid_offer_that_cannot_fit_fails(self):
        with self.assertRaises(ValueError):
            rank([["a", "b"]], deck=["d"] * 29)


if __name__ == "__main__":
    unittest.main()
