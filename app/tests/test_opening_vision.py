import os
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from arena_opening_vision import HeroFrames, OpeningRecognizer, _group_prompt, _hero_frames, _refine_legendary_marks
from arena_vision import Gem


class OpeningVisionTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (1920, 1080), "#153c46")
        self.cards = [{"id": key, "name": label, "rarity": "LEGENDARY", "classes": ["NEUTRAL"]}
                      for key, label in [("alpha", "甲统帅"), ("beta", "乙冠军"), ("gamma", "丙英雄")]]
        self.cards.append({"id": "HERO_11v", "name": "波克西", "classes": ["DEATHKNIGHT"], "set": "HERO_SKINS"})
        self.vision = OpeningRecognizer(self.cards)

    def test_portrait_geometry_uses_three_even_gold_frames(self):
        painter = ImageDraw.Draw(self.image)
        for x in (200, 580, 960):
            painter.rectangle((x, 442, x + 278, 451), fill="#d2a45c")
        frames = _hero_frames(self.image)
        self.assertIsNotNone(frames)
        self.assertEqual(len(frames.centers), 3)
        self.assertTrue(all(abs(q - expect) < 3 for q, expect in zip(frames.centers, (339, 719, 1099))))
        self.assertIsNone(_hero_frames(Image.new("RGB", self.image.size)))

    def test_hero_prompt_and_skin_resolve_professions_in_screen_order(self):
        frames = HeroFrames((375, 750, 1125), ((215, 535), (590, 910), (965, 1285)), 460, 1080)
        readings = {"prompt-0": ["远搽英雄："], "class0-0": ["战士"], "class1-0": ["萨满祭司"], "skin2-0": ["波克西"]}
        with patch("arena_opening_vision._hero_frames", return_value=frames), patch(
            "arena_opening_vision._read_groups", return_value={"hero": readings}
        ):
            result = self.vision.recognize(self.image, stage="hero")
        self.assertEqual(result["stage"], "hero")
        self.assertEqual(result["ids"], ["WARRIOR", "SHAMAN", "DEATHKNIGHT"])
        self.assertTrue(result["hitboxes"][0][2] < result["hitboxes"][1][0])

    def test_portraits_with_exact_professions_survive_an_obscured_hero_prompt(self):
        frames = HeroFrames((375, 750, 1125), ((215, 535), (590, 910), (965, 1285)), 460, 1080)
        readings = {"class0-0": ["战士"], "class1-0": ["萨满祭司"], "skin2-0": ["波克西"]}
        with patch("arena_opening_vision._hero_frames", return_value=frames), patch(
            "arena_opening_vision._read_groups", return_value={"hero": readings}
        ):
            self.assertEqual(self.vision.recognize(self.image, stage="hero")["ids"],
                             ["WARRIOR", "SHAMAN", "DEATHKNIGHT"])
            readings["class1-0"] = ["druidd"]
            self.assertIsNone(self.vision.recognize(self.image, stage="hero"))

    def test_split_caption_is_only_accepted_with_an_explicit_hero_heading(self):
        frames = HeroFrames((375, 750, 1125), ((215, 535), (590, 910), (965, 1285)), 460, 1080)
        readings = {"prompt-0": ["选择英雄"], "class0-0": ["法师"], "class1-0": ["德鲁伊"],
                    "class2-bright": ["丬攵罗币"]}
        with patch("arena_opening_vision._hero_frames", return_value=frames), patch(
            "arena_opening_vision._read_groups", return_value={"hero": readings}
        ):
            self.assertEqual(self.vision.recognize(self.image, stage="hero")["ids"], ["MAGE", "DRUID", "PRIEST"])
            del readings["prompt-0"]
            self.assertIsNone(self.vision.recognize(self.image, stage="hero"))

    def test_real_hero_framing_and_short_chinese_professions(self):
        options = [os.environ.get(key) for key in ("ARENA_HERO_OPENING_FIXTURE", "ARENA_HERO_RATING_FIXTURE")]
        if not any(options):
            self.skipTest("optional original and rating screenshot fixtures")
        from arena_data import load_data

        reader = OpeningRecognizer(load_data()["cards"])
        for fixture in filter(None, options):
            with Image.open(fixture) as file:
                image = file.convert("RGB")
            for height in (image.height, 720):
                frame = image if height == image.height else image.resize(
                    (round(image.width * height / image.height), height), Image.Resampling.LANCZOS)
                with self.subTest(fixture=fixture, height=height):
                    start = time.monotonic()
                    self.assertTrue(reader.may_detect(frame))
                    result = reader.recognize(frame, stage="hero", deadline=start + 2.2)
                    self.assertEqual(result["ids"], ["MAGE", "DRUID", "PRIEST"])

    def test_real_ordinary_offer_is_not_a_hero_scene(self):
        fixture = os.environ.get("ARENA_HERO_NEGATIVE_FIXTURE")
        if not fixture:
            self.skipTest("optional ordinary pick screenshot fixture")
        with Image.open(fixture) as file:
            self.assertFalse(self.vision.may_detect(file.convert("RGB")))

    def test_requires_legendary_group_prompt_or_verified_first_pick(self):
        self.assertTrue(_group_prompt({"prompt": ["为你的套牌选择一个传说团队："]}))
        self.assertTrue(_group_prompt({"prompt": ["Choose a Legendary Group for your deck:"]}))
        self.assertFalse(_group_prompt({"prompt": ["为你的套牌选择一张牌："]}))
        self.assertFalse(_group_prompt({"panel": ["包含卡牌："]}))
        gems = [Gem(x, 250, 2) for x in (285, 575, 865)]
        labels = {f"card{i}-0": {"name": [self.cards[i]["name"]]} for i in range(3)}
        labels["group"] = {"prompt": ["为你的套牌选择一个传说团队"]}
        with patch("arena_opening_vision._locate", return_value=gems), patch(
            "arena_opening_vision._read_groups", return_value=labels
        ):
            result = self.vision.recognize(self.image, "WARRIOR", stage="legendary")
        self.assertEqual(result["stage"], "legendary")
        self.assertEqual(result["ids"], ["alpha", "beta", "gamma"])
        self.assertEqual(result["hero"], "WARRIOR")

    def test_refines_gem_fragments_using_aligned_title_jewels(self):
        image = Image.new("RGB", (1240, 620), "#500600")
        painter = ImageDraw.Draw(image)
        digit_centers = (266, 446, 626)
        jewel_centers = tuple(x + 64 for x in digit_centers)
        for digit, jewel in zip(digit_centers, jewel_centers):
            painter.ellipse((digit - 9, 129, digit + 9, 157), fill="white")
            painter.ellipse((jewel - 4, 253, jewel + 4, 265), fill="#e4871e")
        seeds = [Gem(x + drift, y, 2) for x, drift, y in zip(digit_centers, (13, 11, -6), (151, 144, 146))]
        refined, anchors = _refine_legendary_marks(image, seeds, (620, 620))
        self.assertEqual([gem.x for gem in refined], list(digit_centers))
        self.assertEqual(anchors, list(jewel_centers))
        painter.rectangle((jewel_centers[-1] - 6, 250, jewel_centers[-1] + 6, 268), fill="#500600")
        self.assertEqual(_refine_legendary_marks(image, seeds, (620, 620)), (seeds, None))

    def test_group_stage_reuses_geometry_for_the_same_frame(self):
        labels = {f"card{i}-0": {"name": [self.cards[i]["name"]]} for i in range(3)}
        labels["group"] = {"prompt": ["为你的套牌选择一个传说团队"]}
        gems = [Gem(x, 250, 2) for x in (285, 575, 865)]
        with patch("arena_opening_vision._locate", return_value=gems) as locate, patch(
            "arena_opening_vision._read_groups", return_value=labels
        ):
            self.assertTrue(self.vision.may_detect(self.image, stage="legendary"))
            self.assertIsNotNone(self.vision.recognize(self.image, stage="legendary"))
            locate.assert_called_once()

    def test_real_shifted_legendary_offer_and_card_axes(self):
        fixture = os.environ.get("ARENA_LEGENDARY_GROUP_FIXTURE")
        if not fixture:
            self.skipTest("optional shifted Legendary Group screenshot fixture")
        from arena_data import load_data

        with Image.open(fixture) as source:
            image = source.convert("RGB")
        # The archived offer includes TIME_063, removed from the pool on 11 December.
        from datetime import date
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as cache, patch("arena_data._today", return_value=date(2026, 12, 8)):
            reader = OpeningRecognizer(load_data(cache_dir=cache)["cards"])
        for height in (image.height, 1080, 720):
            ratio = height / image.height
            resized = image if height == image.height else image.resize(
                (round(image.width * ratio), height), Image.Resampling.LANCZOS)
            for hero in (None, "DEATHKNIGHT"):
                with self.subTest(height=height, hero=hero):
                    frame = resized.copy()
                    start = time.monotonic()
                    self.assertFalse(reader.may_detect(frame, stage="hero"))
                    self.assertTrue(reader.may_detect(frame, stage="legendary"))
                    result = reader.recognize(frame, hero, stage="legendary", deadline=start + 2.2)
                    self.assertIsNotNone(result)
                    self.assertEqual(result["ids"], ["BE_784", "TIME_063", "TTN_751"])
                    self.assertEqual(result["hero"], "DEATHKNIGHT")
                    for (x, y), center, box in zip(result["anchors"], (1022, 1579, 2126), result["hitboxes"]):
                        self.assertAlmostEqual(x / ratio, center, delta=15)
                        self.assertTrue(305 < y / ratio < 353)
                        self.assertAlmostEqual((box[0] + box[2]) / 2, x, delta=1)
                        self.assertEqual(box[1], y)

    def test_normal_offer_promotion_refuses_duplicates_or_nonempty_deck(self):
        offer = {"ids": ["alpha", "beta", "gamma"], "anchors": [(305, 200), (580, 200), (855, 200)], "deck_count": 0}
        result = self.vision.from_card_offer(offer, self.image.size)
        self.assertEqual(result["stage"], "legendary")
        self.assertEqual(len(result["hitboxes"]), 3)
        self.assertIsNone(self.vision.from_card_offer({**offer, "deck_count": 4}, self.image.size))
        self.assertIsNone(self.vision.from_card_offer({**offer, "redraft": True}, self.image.size))
        self.assertIsNone(self.vision.from_card_offer({**offer, "ids": ["alpha", "alpha", "beta"]}, self.image.size))

    def test_expired_deadline_skips_both_opening_scans(self):
        with patch("arena_opening_vision._hero_frames") as heroes, patch("arena_opening_vision._locate") as cards:
            self.assertIsNone(self.vision.recognize(self.image, deadline=time.monotonic() - 1))
        heroes.assert_not_called()
        cards.assert_not_called()
