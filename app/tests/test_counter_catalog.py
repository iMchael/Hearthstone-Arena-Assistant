import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from arena_counter_catalog import build_catalog, card_features, counter_rules, play_history_progress


def _plays(*pairs):
    return [SimpleNamespace(card_id=cid, turn=turn) for cid, turn in pairs]


class CounterCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = counter_rules()
        cls.cards = card_features()

    def test_packaged_rules_match_the_card_index(self):
        self.assertGreater(len(self.cards), 20000)
        self.assertGreater(len(self.rules), 350)
        names = {card["name"] for card in self.cards.values()}
        for cid, rule in self.rules.items():
            with self.subTest(cid=cid):
                self.assertEqual(self.cards[cid]["name"], rule["name"])
                self.assertIn(rule["scope"], {"game", "turn", "hand", "entity"})
                self.assertTrue(rule["metric"] and rule["label"])
                if rule["target"] is not None:
                    self.assertGreater(rule["target"], 0)
                if "name" in rule.get("filter", {}):
                    self.assertIn(rule["filter"]["name"], names)
        self.assertEqual(set(self.cards["AT_123"]["race"]), {"UNDEAD", "DRAGON"})
        self.assertIn("TAUNT", self.cards["AT_123"]["mechanic"])

    def test_cthun_uses_four_distinct_effects_not_mirrored_ids_or_tokens(self):
        rule = self.rules["BE_013"]
        self.assertEqual(rule["target"], 4)
        self.assertIn("四倍", rule["effect"])
        skills = rule["abilities"]
        self.assertEqual(len(set(skills.values())), 4)
        self.assertEqual(skills["BE_013t3"], skills["BE_013t6"])
        self.assertNotIn("BE_013t5", skills)
        for key, skill in skills.items():
            self.assertEqual(self.cards[key]["name"], "克苏恩的" + skill)

    def test_thresholds_keep_conditions_apart_from_rewards(self):
        for cid, metric, goal, scope in [
            ("BE_784", "minion_mana", 30, "game"),
            ("BE_565", "friendly_deaths", 5, "turn"),
            ("CATA_140", "mana_spent", 25, "hand"),
            ("TSC_212", "spells_played", 3, "hand"),
            ("DMF_004", "spells_played", 10, "game"),
            ("YOG_411", "spells_played", 5, "game"),
            ("EDR_430", "friendly_deaths", 20, "game"),
            ("BAR_547", "hero_power_damage", 10, "game"),
            ("SW_075", "friendly_deaths", 10, "game"),
            ("TTN_850", "plagues", None, "game"),
            ("GDB_142", "native", None, "entity"),
        ]:
            with self.subTest(cid=cid):
                rule = self.rules[cid]
                self.assertEqual((rule["metric"], rule["target"], rule["scope"]), (metric, goal, scope))
        self.assertEqual(self.rules["SW_075"]["filter"], {"name": "艾尔文野猪"})
        self.assertEqual(self.rules["GDB_142"]["tag"], "COST")
        self.assertIn("消灭所有其他随从", self.rules["GDB_142"]["effect"])

    def test_quests_and_infusion_only_when_the_card_itself_counts(self):
        for cid, goal in [("SW_039", 5), ("SW_039t", 6), ("SW_039t3", 6), ("TLC_631", 12),
                          ("TLC_830", 4), ("SW_433", 3), ("SW_433t2", 2), ("UNG_116", 4)]:
            self.assertEqual(self.rules[cid]["metric"], "quest")
            self.assertEqual(self.rules[cid]["target"], goal, cid)
        self.assertTrue(self.rules["TLC_426"]["repeat"])
        self.assertTrue(self.rules["REV_906"]["repeat"])
        self.assertEqual(self.rules["REV_906"]["target"], 2)
        for cid in ("MAW_012", "CORE_MAW_012"):
            self.assertEqual(self.rules[cid]["filter"], {"race": "DEMON"})
        self.assertNotIn("MAW_031", self.rules)
        self.assertNotIn("CS2_029", self.rules)

    def test_special_history_progress_counts_distinct_rafaams_and_consecutive_turns(self):
        rule = self.rules["TIME_005"]
        plays = _plays(("TIME_005t1", 1), ("TIME_005t1", 3), ("TIME_005t9t", 5), ("TIME_005t9", 7))
        self.assertEqual(play_history_progress(rule, plays, 7), 2)
        self.assertEqual(play_history_progress(self.rules["SW_411"], _plays(("SW_412", 1), ("EX1_134", 3)), 3), 2)
        plays = _plays(("AV_257", 1), ("AV_257", 3), ("AV_257", 3), ("AV_257", 7))
        rule = self.rules["WW_026"]
        self.assertEqual(play_history_progress(rule, plays, 5), 2)
        self.assertEqual(play_history_progress(rule, plays, 6), 0)
        self.assertEqual(play_history_progress(rule, plays, 7), 1)
        self.assertEqual(play_history_progress(rule, plays, 11), 0)
        self.assertIsNone(play_history_progress(rule, plays, None))

    def test_generator_scans_unseen_cards_and_ignores_ordinary_stats(self):
        rows = [
            {"id": "TEST_1", "name": "测试随从", "text": "<b>战吼：</b>\n注能（4只野兽）：抽两张牌。"},
            {"id": "TEST_2", "name": "测试随从二", "text": "战吼：召唤两个1/1的野兽。"},
        ]
        with tempfile.TemporaryDirectory() as dirname:
            folder = Path(dirname)
            source = folder / "cards.json"
            source.write_text(json.dumps([dict(row, type="MINION", collectible=True) for row in rows]), encoding="utf-8")
            self.assertEqual(build_catalog(source, folder), (1, 2))
            generated = json.loads((folder / "counter-rules.json").read_bytes())
            self.assertEqual(generated["TEST_1"]["target"], 4)
            self.assertEqual(generated["TEST_1"]["filter"], {"race": "BEAST"})
            self.assertNotIn("TEST_2", generated)


if __name__ == "__main__":
    unittest.main()
