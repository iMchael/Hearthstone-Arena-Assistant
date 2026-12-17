from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena_data import load_data
from arena_offline import FUZZY_FLOOR, OfflineCardIndex, normalize_name


class OfflineCardIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as cache:
            cls.catalog = load_data(base_dir=base, cache_dir=Path(cache))["cards"]
        cls.index = OfflineCardIndex(cls.catalog)

    def test_current_screenshot_three_names_map_to_catalog_ids_with_mana_and_class(self):
        self.assertGreaterEqual(len(self.index.cards), 8_000)
        for name, mana, card_id in (
            ("骷 髅 牛", 3, "WW_809"), ("青铜龙士兵", 5, "TIME_720"), ("黑曜亡魂", 6, "DEEP_005"),
        ):
            with self.subTest(card_id=card_id):
                result = self.index.match(name, class_name="HUNTER", cost=mana, pool_only=True)
                self.assertEqual((result["id"], result["score"], result["match"]), (card_id, 1.0, "exact"))
                self.assertIsNone(self.index.match(name, class_name="HUNTER", cost=mana + 1, pool_only=True))

    def test_inexact_candidate_requires_independent_support_in_close_range(self):
        filters = {"class_name": "HUNTER", "cost": 5, "pool_only": True}
        self.assertIsNone(self.index.match(["青铜龙土兵", "青铜龙土兵"], **filters))
        result = self.index.match_grouped([{"青铜龙土兵"}, {"青铜龙土兵"}], **filters)
        self.assertEqual(result["id"], "TIME_720")
        self.assertEqual(result["support"], 2)
        self.assertEqual(result["score"], .8)

    def test_chinese_prefix_and_normalized_english_are_offline(self):
        card = self.index.cards["TIME_720"]
        english = " / ".join(card["name_en"].swapcase().split())
        result = self.index.match(english, class_name="hunter", cost=5, pool_only=True)
        self.assertEqual(result["id"], "TIME_720")
        cards = self.index.prefix_matches("青 铜 龙", class_name="HUNTER", pool_only=True, max_length=7)
        self.assertIn("TIME_720", [card["id"] for card in cards])

    def test_fuzzy_shortlist_reproduces_bruteforce_candidates_with_fewer_exact_comparisons(self):
        observed = "青铜龙土兵"
        scored_ids = set()
        possible_cards = 0
        for card in self.catalog:
            if (card.get("pool_status") not in {"tier_listed", "rotation_candidate"}
                    or not {"NEUTRAL", "HUNTER"}.intersection(card["classes"])):
                continue
            for label in (card.get("name"), card.get("name_en")):
                if not label or abs(len(key := normalize_name(label)) - len(observed)) > 2:
                    continue
                possible_cards += 1
                if SequenceMatcher(None, observed, key, autojunk=False).ratio() >= FUZZY_FLOOR:
                    scored_ids.add(card["id"])
        with patch("arena_offline.SequenceMatcher", wraps=SequenceMatcher) as matcher:
            indexed = self.index.matches(observed, class_name="HUNTER", pool_only=True)
        self.assertEqual({row["id"] for row in indexed}, scored_ids)
        self.assertGreater(possible_cards, 300)
        self.assertLess(matcher.call_count, possible_cards // 10)

    def test_alias_and_class_narrowing_do_not_hide_true_ambiguity(self):
        cards = [
            {"id": "a", "name": "同名牌", "aliases": ["空 格"], "classes": ["HUNTER"], "type": "MINION",
             "text_en": "First effect.", "cost": 3, "pool_status": "tier_listed"},
            {"id": "b", "name": "同名牌", "aliases": ["空格"], "classes": ["MAGE"], "type": "MINION",
             "text_en": "Second effect.", "cost": 4, "pool_status": "rotation_candidate"},
            {"id": "c", "name": "早已移出", "text_en": "Old effect.", "pool_status": "removed"},
        ]
        index = OfflineCardIndex(cards)
        self.assertEqual([row["id"] for row in index.matches("空格")], ["a", "b"])
        self.assertIsNone(index.match("空格"))
        self.assertEqual(index.match("空．格", class_name="hunter")["id"], "a")
        self.assertEqual(index.match("同名牌", cost=4)["id"], "b")
        self.assertIsNone(index.match("早已移出"))

    def test_identical_reprints_choose_current_listed_version(self):
        card = {"name": "同一张牌", "name_en": "One Card", "type": "MINION", "cost": 4,
                "attack": 3, "health": 5, "text_en": "A known effect.", "classes": ["NEUTRAL"]}
        index = OfflineCardIndex([dict(card, id="original", pool_status="rotation_candidate"),
                                  dict(card, id="current", pool_status="tier_listed", set="CORE")])
        self.assertEqual(index.match("同一张牌", pool_only=True)["id"], "current")


if __name__ == "__main__":
    unittest.main()
