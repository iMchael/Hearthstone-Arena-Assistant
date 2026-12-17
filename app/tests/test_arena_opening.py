from datetime import date
import unittest

from arena_opening import CLASS_LABELS, hero_recommendations, legendary_recommendations


TODAY = date(2026, 12, 7)
PATCH = "37.2"


def card(card_id, classes=("HUNTER",), cost=4, pool_status="tier_listed"):
    return {"id": card_id, "name": f"牌 {card_id}", "cost": cost, "type": "MINION",
            "classes": classes, "pool_status": pool_status}


def measure(win_rate, class_name="HUNTER", *, source="hsreplay", mode="underground", sample_size=500, **fields):
    return {"win_rate": win_rate, "class_name": class_name, "source": source, "mode": mode,
            "sample_size": sample_size, "patch": PATCH, "observed_date": "2026-12-07", "region": "GLOBAL", **fields}


def repository(cards=(), stats=()):
    return {"cards": cards, "stats": stats, "metadata": {
        "patch": PATCH, "sources": {"hsreplay": {"label": "HSReplay 单卡", "url": "https://hsreplay.net/arena/cards/"}},
    }}


def opening(heroes=(), groups=()):
    return {"hero_stats": heroes, "legendary_group_stats": groups, "metadata": {
        "patch": PATCH, "sources": {"opening": {"label": "HSReplay 开局", "url": "https://hsreplay.net/arena/legendaries/",
                                               "status": "available", "window_days": 1}},
    }}


def groups(offers, repo, data, **kwargs):
    return legendary_recommendations(offers, repo, opening_stats=data, today=TODAY, class_name="HUNTER", **kwargs)


class OpeningRecommendationsTests(unittest.TestCase):
    def test_every_class_has_specific_tactical_guidance(self):
        rows = hero_recommendations(list(CLASS_LABELS.values()), repository(), today=TODAY)
        self.assertEqual({row["class_name"] for row in rows}, set(CLASS_LABELS))
        for attribute in ("control", "board", "buffs", "weakness"):
            self.assertEqual(len({row[attribute] for row in rows if row[attribute]}), 11)
        self.assertTrue(all(row["win_rate"] is None and not row["recommended"] for row in rows))

    def test_hero_rate_and_top_three_use_different_labeled_sources(self):
        cards = [card(str(number)) for number in range(1, 8)] + [card("neutral", classes=("NEUTRAL",))]
        stats = [measure(.55, id="1"), measure(.61, id="2"), measure(.58, id="3"), measure(.53, id="4"),
                 measure(.9, id="5", sample_size=12), measure(.91, id="6", package_only=True),
                 measure(.92, id="7", mode="arena"), measure(.93, id="neutral"), measure(.94, id="4", class_name="MAGE")]
        data = opening(heroes=[measure(.53, source="opening", sample_size=2155),
                               measure(.51, "MAGE", source="opening", sample_size=875)])
        hunter, mage = hero_recommendations(["猎人", "MAGE"], repository(cards, stats), opening_stats=data, today=TODAY)
        self.assertAlmostEqual(hunter["win_rate"], .53)
        self.assertEqual((hunter["sample_size"], hunter["sample_unit"]), (2155, "次选秀"))
        self.assertTrue(hunter["recommended"])
        self.assertFalse(mage["recommended"])
        self.assertEqual(hunter["source_label"], "HSReplay 开局")
        self.assertIn("近 1 天", hunter["scope"])
        self.assertEqual([row["id"] for row in hunter["top_cards"]], ["2", "3", "1"])
        self.assertEqual(hunter["top_cards"][0]["source_label"], "HSReplay 单卡")
        self.assertEqual(hunter["top_cards"][0]["sample_unit"], "局")
        self.assertEqual(hunter["top_cards"][0]["stat_label"], "含该牌套牌胜率")

    def test_wrong_mode_or_stale_statistics_never_turn_into_current_win_rate(self):
        stats = [dict(measure(.91, id="a"), observed_date="2026-11-01"),
                 dict(measure(.82, id="b"), patch="37.0"),
                 measure(.73, id="c", window_contains_previous_patch=True)]
        data = opening(heroes=[measure(.72, source="opening", mode="arena"),
                               dict(measure(.90, source="opening"), observed_date="2026-11-21")])
        row = hero_recommendations(["HUNTER"], repository([card("a"), card("b"), card("c")], stats),
                                   opening_stats=data, today=TODAY)[0]
        self.assertIsNone(row["win_rate"])
        self.assertEqual(row["top_cards"], [])
        self.assertFalse(row["recommended"])
        self.assertIsNone(row["rank"])
        self.assertIsNone(row["format_rank"])

    def test_hero_ordinals_keep_original_slots_and_rank_only_same_mode(self):
        observations = [measure(.53, source="opening", sample_size=20),
                        measure(.56, "MAGE", source="opening", sample_size=None),
                        measure(.58, "WARRIOR", source="opening"),
                        measure(.92, "PRIEST", source="opening", mode="arena")]
        hunter, priest, mage = hero_recommendations(["HUNTER", "PRIEST", "MAGE"], repository(),
                                                     opening_stats=opening(heroes=observations), today=TODAY)
        self.assertEqual([(row["offer_index"], row["rank"], row["format_rank"]) for row in (hunter, priest, mage)],
                         [(0, 2, 3), (1, None, None), (2, 1, 2)])
        self.assertEqual(hunter["quality"], "small_sample")
        self.assertEqual(mage["quality"], "unreported_sample")
        self.assertTrue(mage["recommended"])

    def test_hero_ratings_compare_to_the_global_leaderboard_even_with_leader_not_offered(self):
        names = list(CLASS_LABELS)
        stats = [measure(.65 - index * .02, name, source="opening") for index, name in enumerate(names)]
        common = dict(opening_stats=opening(heroes=stats), today=TODAY)
        all_rows = hero_recommendations(names, repository(), **common)
        self.assertEqual([row["rating"] for row in all_rows], ["S", *(["A"] * 3), *(["B"] * 4), *(["C"] * 3)])
        offered = hero_recommendations([names[5], names[6], names[9]], repository(), **common)
        self.assertEqual([row["rating"] for row in offered], ["B", "B", "C"])
        self.assertTrue(offered[0]["recommended"])

    def test_one_s_on_equal_win_rate_and_provisional_ratings_for_small_samples(self):
        stats = [measure(.51, "HUNTER", source="opening", sample_size=400),
                 measure(.51, "MAGE", source="opening", sample_size=800),
                 measure(.60, "WARRIOR", source="opening", sample_size=20),
                 measure(.51, "PRIEST", source="opening", sample_size=800)]
        hunter, mage, warrior, priest, rogue = hero_recommendations(
            ["HUNTER", "MAGE", "WARRIOR", "PRIEST", "ROGUE"], repository(),
            opening_stats=opening(heroes=stats), today=TODAY)
        self.assertEqual([row["rating"] for row in (hunter, mage, warrior, priest, rogue)], ["A", "S", "A", "A", None])
        self.assertTrue(mage["format_rank_tied"])
        self.assertEqual(warrior["quality"], "small_sample")

    def test_full_legendary_groups_match_multisets_and_keep_sample_data(self):
        repo = repository([card("a"), card("b"), card("c")])
        data = opening(groups=[measure(.57, source="opening", anchor_id="a", card_ids=["a", "b", "b", "c"],
                                       sample_size=95, pick_rate=.30)])
        matched, wrong = groups([["a", "c", "b", "b"], ["a", "b", "c", "c"]], repo, data)
        self.assertEqual(matched["match_kind"], "full_group")
        self.assertAlmostEqual(matched["win_rate"], .57)
        self.assertAlmostEqual(matched["pick_rate"], .30)
        self.assertEqual(matched["sample_size"], 95)
        self.assertTrue(matched["recommended"])
        self.assertIsNone(wrong["win_rate"])
        self.assertFalse(wrong["recommended"])

    def test_single_legendary_requires_verified_unique_package_and_marks_unsized_sample(self):
        repo = repository([card("a"), card("b")])
        unique = measure(.57, source="opening", anchor_id="a", card_ids=["a", "b"], unique_anchor=True, sample_size=None)
        unverified = measure(.85, source="opening", anchor_id="b", card_ids=["b", "a"], unique_anchor=False)
        first, second = groups([["a"], ["b"]], repo, opening(groups=[unique, unverified]))
        self.assertEqual(first["match_kind"], "unique_anchor")
        self.assertEqual(first["quality"], "unreported_sample")
        self.assertEqual(first["package_ids"], ["a", "b"])
        self.assertEqual(first["package_names"], ["牌 a", "牌 b"])
        self.assertIsNone(first["sample_size"])
        self.assertIn("样本量未公开", first["stat_label"])
        self.assertIsNone(second["win_rate"])
        repeated = groups([["a"], ["a"]], repo, opening(groups=[unique]))
        self.assertTrue(all(row["win_rate"] is None for row in repeated))
        conflicting = dict(unique, card_ids=["a", "a"], unique_anchor=False)
        self.assertIsNone(groups([["a"]], repo, opening(groups=[unique, conflicting]))[0]["win_rate"])
        unmeasured_alternative = dict(conflicting, win_rate=None)
        self.assertIsNone(groups([["a"]], repo, opening(groups=[unique, unmeasured_alternative]))[0]["win_rate"])
        incomplete = dict(unique, card_ids=["a"])
        row = groups([["a"]], repo, opening(groups=[incomplete]))[0]
        self.assertFalse(row["match_kind"])
        self.assertIsNone(row["win_rate"])

    def test_unmatched_groups_explain_the_recognized_cards_without_numerical_estimates(self):
        cards = [dict(card("a", cost=8), text="回溯。战吼：随机召唤2个传说随从。"),
                 dict(card("b", cost=2), text="战吼：造成3点伤害。", tags=["BATTLECRY"]), card("c")]
        stats = [{"id": "a", "class_name": "HUNTER", "mode": "", "tier": 69, "source": "heartharena"},
                 {"id": "b", "class_name": "HUNTER", "mode": "", "tier": 81, "source": "heartharena"},
                 measure(.99, id="c", package_only=True)]
        one, bundle, missing = groups([["a"], ["a", "b"], ["c"]], repository(cards, stats), opening())
        for row in (one, bundle, missing):
            self.assertIsNone(row["estimate_score"])
            self.assertIsNone(row["win_rate"])
            self.assertIsNone(row["rank"])
            self.assertFalse(row["recommended"])
            self.assertTrue(row["selection_reason"])
        self.assertIn("回溯", one["selection_reason"])
        self.assertIn("随附牌尚待核对", one["selection_reason"])
        self.assertIn("低费站场牌", bundle["selection_reason"])
        self.assertIn("解场牌", bundle["selection_reason"])

    def test_measured_packages_only_rank_against_measured_package_results(self):
        cards = [dict(card("a", cost=8), text="回溯。战吼：随机召唤2个传说随从。"), card("b", cost=2),
                 card("c"), card("d"), card("e"), card("f")]
        data = opening(groups=[measure(None, source="opening", anchor_id="a", card_ids=["a", "b"], unique_anchor=True),
                               measure(.66, source="opening", anchor_id="c", card_ids=["c", "d"], unique_anchor=True),
                               measure(.43, source="opening", anchor_id="e", card_ids=["e", "f"], unique_anchor=True)])
        missing, first, second = groups(["a", "c", "e"], repository(cards, [measure(.99, id="a")]), data)
        self.assertEqual(missing["match_kind"], "unique_anchor")
        self.assertEqual(missing["package_ids"], ["a", "b"])
        self.assertIn("召唤2个传说随从", missing["selection_reason"])
        self.assertIn("低费站场牌", missing["selection_reason"])
        self.assertIsNone(missing["rank"])
        self.assertIsNone(missing["win_rate"])
        self.assertIsNone(missing["estimate_score"])
        self.assertFalse(missing["recommended"])
        self.assertEqual([first["rank"], second["rank"]], [1, 2])
        self.assertEqual([first["win_rate"], second["win_rate"]], [.66, .43])
        self.assertTrue(first["recommended"])

    def test_tied_observations_produce_no_arbitrary_recommendation(self):
        data = opening(heroes=[measure(.51, source="opening"), measure(.51, "MAGE", source="opening")])
        rows = hero_recommendations(["HUNTER", "MAGE"], repository(), opening_stats=data, today=TODAY)
        self.assertFalse(any(row["recommended"] for row in rows))
        self.assertTrue(all(row["rank"] == 1 and row["rank_tied"] for row in rows))


if __name__ == "__main__":
    unittest.main()
