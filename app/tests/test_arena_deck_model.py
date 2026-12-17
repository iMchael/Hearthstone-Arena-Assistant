from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_data import load_data
from arena_deck_model import make_deck_model
from arena_minion_profile import minion_profile
from arena_rules import build_rules


CARDS = [
    {"id": "BE_856", "name": "弗蕾亚，翡翠构筑师", "cost": 7, "type": "MINION", "tags": ["BATTLECRY"]},
    {"id": "wolf", "name": "双种族随从", "cost": 2, "type": "MINION", "races": ["BEAST", "UNDEAD"],
     "mechanics": ["TAUNT", "TAUNT", "TRIGGER_VISUAL"], "tags": ["BEAST", "UNDEAD", "TAUNT"]},
    {"id": "tiger", "name": "野兽", "cost": 2, "type": "MINION", "races": ["BEAST"], "tags": ["BEAST"]},
    {"id": "zero", "name": "零费法术", "cost": 0, "type": "SPELL", "mechanics": ["DISCOVER"]},
    {"id": "large", "name": "高费", "cost": 11, "type": "MINION", "mechanics": ["TAUNT"]},
]


class DeckModelTests(unittest.TestCase):
    def test_counts_duplicates_multitypes_and_high_cost_bucket(self):
        deck = ["large", "wolf", "zero", "wolf", "unknown"]
        result = make_deck_model(CARDS, deck, (), expected_count=30, offers=["BE_856"])
        self.assertEqual(result["deck_count"], 5)
        self.assertEqual(result["expected_count"], 30)
        self.assertEqual([row["id"] for row in result["rows"]], ["zero", "wolf", "large", "unknown"])
        self.assertEqual(result["rows"][1]["count"], 2)
        self.assertEqual(result["curve"], [1, 0, 2, 0, 0, 0, 0, 0, 0, 0, 1])
        self.assertEqual(result["unclassified_count"], 1)
        self.assertEqual(dict(result["mechanics"]), {"嘲讽": 3, "发现": 1})
        self.assertEqual(dict(result["tribes"]), {"野兽": 2, "亡灵": 2})
        self.assertEqual(dict(result["types"]), {"随从": 3, "法术": 1})

    def test_curated_freya_links_beasts_symmetrically_but_not_to_each_other(self):
        deck = ["wolf", "tiger", "BE_856", "zero"]
        links = make_deck_model(CARDS, deck, build_rules(CARDS), class_name="DRUID")["deck_related"]
        self.assertEqual(set(links["BE_856"]), {"wolf", "tiger"})
        self.assertEqual(links["wolf"], ["BE_856"])
        self.assertEqual(links["tiger"], ["BE_856"])
        self.assertEqual(links["zero"], [])

    def test_offer_can_match_its_partner_or_anchor_in_deck_below_scoring_threshold(self):
        results = make_deck_model(CARDS, ["wolf", "BE_856"], build_rules(CARDS),
                                  class_name="DRUID", offers=["BE_856", "tiger", "zero"])
        self.assertEqual(results["offer_related"], {"BE_856": ["wolf"], "tiger": ["BE_856"], "zero": []})
        self.assertEqual(results["related"]["tiger"], ["BE_856"])
        self.assertEqual(results["deck_related"]["wolf"], ["BE_856"])
        self.assertEqual(results["deck_count"], 2)
        self.assertEqual(sum(results["curve"]), 2)

    def test_same_id_requires_distinct_physical_card_and_respects_rule_context(self):
        rule = {
            "key": "self-link", "anchor_ids": ["wolf"], "partner_tags": ["beast"],
            "value": 80, "mana_cost": 0, "classes": ["DEATH_KNIGHT"], "modes": ["underground"],
        }
        context = {"class_name": "DEATHKNIGHT", "mode": "underground"}
        one = make_deck_model(CARDS, ["wolf"], [rule], offers=["wolf"], **context)
        two = make_deck_model(CARDS, ["wolf", "wolf"], [rule], **context)
        arena = make_deck_model(CARDS, ["wolf", "wolf"], [rule], class_name="DEATHKNIGHT")
        self.assertEqual(one["deck_related"]["wolf"], [])
        self.assertEqual(one["offer_related"]["wolf"], ["wolf"])
        self.assertEqual(two["deck_related"]["wolf"], ["wolf"])
        self.assertEqual(arena["deck_related"]["wolf"], [])

    def test_exact_costs_and_attribute_lookup_keep_physical_copies(self):
        cards = [*CARDS, {"id": "edge", "name": "十费牌", "cost": 10, "type": "SPELL", "text": "回溯。"}]
        model = make_deck_model(cards, ["wolf", "edge", "large", "wolf", "edge", "missing"], ())
        self.assertEqual([(group["cost"], group["count"]) for group in model["curve_exact"]], [(2, 2), (10, 2), (11, 1)])
        self.assertEqual(model["curve"][10], 3)
        attributes = model["attribute_cards"]
        self.assertEqual([row["id"] for row in attributes["types"]["法术"]], ["edge"])
        self.assertEqual(attributes["keywords"]["回溯"][0]["count"], 2)
        self.assertEqual(attributes["tribes"]["亡灵"][0]["count"], 2)
        row = attributes["types"]["随从"][0]
        self.assertEqual((row["id"], row["type_name"], row["tribes"], row["keywords"]), ("wolf", "随从", ["野兽", "亡灵"], ["嘲讽"]))

    def test_strategy_only_changes_based_on_confirmed_cards(self):
        cards = [*CARDS, {"id": "a", "name": "群解", "cost": 7, "type": "SPELL", "text": "对所有敌方随从造成$5点伤害。"}]
        one = make_deck_model(cards, ["wolf"], (), expected_count=3, offers=["a"])["strategy"]
        same = make_deck_model(cards, ["wolf"], (), expected_count=3, offers=["large"])["strategy"]
        added = make_deck_model(cards, ["wolf", "a", "a"], (), expected_count=3)["strategy"]
        self.assertEqual(one, same)
        self.assertEqual(one["source"], "离线规则分析")
        self.assertIn("选牌还早", one["text"])
        self.assertIn("2 张已选牌尚未识别", one["text"])
        self.assertEqual(one["signals"]["sweep"]["count"], 0)
        self.assertEqual(added["signals"]["sweep"]["count"], 2)
        self.assertEqual(added["signals"]["removal"]["cards"][0]["id"], "a")
        self.assertIn("用群解回场", added["text"])

    def test_real_arena_cards_supply_play_style_and_rules_with_correct_targets(self):
        base = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as cache:
            cards = load_data(base_dir=base, cache_dir=Path(cache))["cards"]
        deck = ["TIME_064", "WORK_018", "WORK_018", "TIME_720", "DEEP_005", "VAC_416", "WW_813", "END_015"]
        model = make_deck_model(cards, deck, build_rules(cards), class_name="HUNTER", mode="underground")
        analysis = model["strategy"]
        self.assertIn("延系", model["attribute_cards"]["keywords"])
        self.assertEqual(analysis["signals"]["early_board"]["count"], 2)
        self.assertEqual(analysis["signals"]["resources"]["count"], 2)
        self.assertEqual(analysis["signals"]["sweep"]["count"], 0)
        self.assertIn("VAC_416", [row["id"] for row in analysis["signals"]["removal"]["cards"]])
        self.assertIn("WORK_018", [row["id"] for row in analysis["synergies"][0]["cards"]])
        self.assertIn("联动", analysis["style"])
        self.assertIn("重复触发战吼和亡语", analysis["text"])

    def test_opponent_draw_and_face_only_damage_not_scored_as_our_tools(self):
        cards = [{"id": "miss", "name": "误例", "cost": 2, "type": "SPELL",
                  "text": "你的对手抽两张牌。对敌方英雄造成$3点伤害。"},
                 {"id": "sleep", "name": "休眠", "cost": 2, "type": "MINION", "text": "休眠2回合。"}]
        result = make_deck_model(cards, ["miss", "sleep"], ())["strategy"]
        self.assertEqual(result["signals"]["resources"]["count"], 0)
        self.assertEqual(result["signals"]["removal"]["count"], 0)
        self.assertEqual(result["signals"]["early_board"]["count"], 0)

    def test_minion_body_uses_inclusive_threshold_and_real_zero(self):
        def body(cost, attack, health):
            return minion_profile({"type": "MINION", "cost": cost, "attack": attack, "health": health})[0]

        self.assertEqual(body(1, 1, 2), {"attack": 1, "health": 2, "total": 3, "benchmark": 3, "meets": True})
        self.assertFalse(body(2, 2, 2)["meets"])
        self.assertTrue(body(2, 3, 4)["meets"])
        self.assertEqual(body(0, 0, 1), {"attack": 0, "health": 1, "total": 1, "benchmark": 1, "meets": True})
        for values in [(None, 0, 1), (0, None, 1), (0, 0, None), (0, 0, 0), (True, 1, 1), (0, "1", 1)]:
            self.assertIsNone(body(*values))
        self.assertEqual(minion_profile({"type": "WEAPON", "cost": 2, "attack": 2, "health": 2, "text": "抽一张牌。"}), (None, []))

    def test_missing_body_can_keep_supported_minion_traits_and_copy_counts(self):
        cards = [{"id": "minion", "name": "语义可核对", "type": "MINION", "cost": 2, "text": "亡语：抽一张牌。"}]
        model = make_deck_model(cards, ["minion", "minion"], ())
        self.assertIsNone(model["rows"][0]["body"])
        self.assertEqual(model["rows"][0]["traits"], ["过牌"])
        self.assertEqual(dict(model["traits"]), {"过牌": 2})
        self.assertEqual(model["attribute_cards"]["traits"]["过牌"][0]["count"], 2)

    def test_real_minion_body_and_conservative_effect_traits(self):
        base = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as cache:
            catalog = {c["id"]: c for c in load_data(base_dir=base, cache_dir=Path(cache))["cards"]}
        expected_traits = {
            "CORE_EX1_096": ["过牌"], "DEEP_034": ["过牌"], "TTN_731": [], "TTN_843": ["站场"],
            "SCH_717": ["补牌"], "BE_150": [], "BE_151": ["增益"], "BE_152": ["补牌"],
            "BE_856": ["增益"], "TTN_715": ["补牌", "站场"], "DEEP_008": ["过牌", "续航"],
            "Core_UNG_072": ["补牌", "站场"], "CORE_NEW1_021": ["解场"],
        }
        for card_id, traits in expected_traits.items():
            with self.subTest(card_id=card_id):
                self.assertEqual(minion_profile(catalog[card_id])[1], traits)
        self.assertEqual(minion_profile(catalog["BE_193"])[0]["benchmark"], 3)
        self.assertIs(minion_profile(catalog["BE_193"])[0]["meets"], True)
        self.assertIs(minion_profile(catalog["BE_298"])[0]["meets"], False)
        self.assertEqual(minion_profile(catalog["GIL_531"])[0]["attack"], 0)
        self.assertIsNone(minion_profile(catalog["TOY_330"])[0])

    def test_opponent_and_trigger_clauses_do_not_invent_draw_or_friendly_board(self):
        cards = [
            {"type": "MINION", "text": "战吼：你的对手抽一张牌。为你的对手召唤一个随从。"},
            {"type": "MINION", "text_en": "Whenever you gain Armor and draw a card, destroy this."},
            {"type": "MINION", "text": "战吼：为敌方召唤两个恶魔。使一个敌方随从获得+1/+1。"},
        ]
        for card in cards:
            self.assertEqual(minion_profile(card)[1], [])


if __name__ == "__main__":
    unittest.main()
