import os
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from arena_vision import (
    Gem, Recognizer, _deck_rows, _frame_variants, _gem_candidates, _hud_state, _locate, _redraft_state,
    _strings, locate_offer,
)


class ArenaVisionTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (1920, 1080))
        self.cards = [
            {"id": "example-a", "name": "测试甲", "classes": ["NEUTRAL"], "pool_status": "tier_listed"},
            {"id": "example-b", "name": "测试乙", "classes": ["HUNTER"], "pool_status": "tier_listed"},
            {"id": "example-c", "name": "测试丙", "classes": ["HUNTER"], "pool_status": "tier_listed"},
        ]
        self.recognizer = Recognizer(self.cards)

    def test_rejects_blank_and_incomplete_image_without_starting_ocr(self):
        with patch("arena_vision._read_groups") as ocr:
            self.assertIsNone(self.recognizer.recognize(self.image))
            self.assertIsNone(self.recognizer.recognize(self.image.crop((200, 300, 700, 550))))
        ocr.assert_not_called()
        self.assertEqual(self.recognizer.last_offer_failure, {"stage": "layout", "reason": "layout_absent"})

    def test_narrow_chooser_crop_skips_probe_columns_outside_the_image(self):
        image = Image.new("RGB", (800, 620))
        self.assertEqual(_gem_candidates(image, -143, .107, 7), [])
        self.assertEqual(_gem_candidates(image, 971, .107, 7), [])
        self.assertEqual(_gem_candidates(image, 240, lane=(1.1, 1.2)), [])
        self.assertIsNone(_locate(image))

    def check_scene(self, hud, class_name=None, **options):
        groups = {f"card{index}-0": {"raw": [card["name"]]} for index, card in enumerate(self.cards)}
        groups["hud"] = hud
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        with patch("arena_vision._locate", return_value=gems), patch("arena_vision._banner_variants", return_value={}), patch(
            "arena_vision._body_variants", return_value={}
        ), patch("arena_vision._read_groups", return_value=groups):
            return self.recognizer.recognize(self.image, class_name, **options)

    def test_requires_draft_evidence_even_with_three_confident_names(self):
        self.assertIsNone(self.check_scene({"hero-raw": ["猎人"], "prompt-raw": ["选择一张牌"]}))
        self.assertEqual(self.recognizer.last_offer_failure, {"stage": "draft_context", "reason": "draft_context_absent"})

    def test_offer_diagnostic_reports_no_ocr_and_clears_on_next_success(self):
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        with patch("arena_vision._locate", return_value=gems), patch("arena_vision._read_groups", return_value={}):
            self.assertIsNone(self.recognizer.recognize(self.image))
        self.assertEqual(self.recognizer.last_offer_failure, {"stage": "quick_ocr", "reason": "ocr_empty"})
        self.assertTrue(self.recognizer.ocr_failed)
        self.assertIsNotNone(self.check_scene({"count0-raw": ["4/30"], "hero-raw": ["猎人"]}))
        self.assertIsNone(self.recognizer.last_offer_failure)

    def test_offer_diagnostic_keeps_only_unresolved_lanes_and_no_ocr_words(self):
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        quick = {"hud": {"count0-raw": ["4/30"], "hero-raw": ["猎人"]},
                 "card0-0": {"raw": ["测试甲"]}, "card1-0": {"raw": ["测试乙", "测试丙"]}}
        detail = {"card1-full-0": {"raw": ["测试乙"]}}
        with patch("arena_vision._locate", return_value=gems), patch(
            "arena_vision._read_groups", side_effect=[quick, detail]
        ):
            self.assertIsNone(self.recognizer.recognize(self.image, include_deck=False))
        self.assertEqual(self.recognizer.last_offer_failure, {
            "stage": "catalog_match", "reason": "unresolved_lanes",
            "lanes": [{"column": 2, "state": "title_ambiguous", "title_reads": 2, "body_reads": 0, "confidence": 1},
                      {"column": 3, "state": "no_text", "title_reads": 0, "body_reads": 0, "confidence": 0}],
        })

    def test_offer_diagnostic_preserves_missing_lanes_when_detail_ocr_expires(self):
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        quick = {"hud": {"count0-raw": ["4/30"], "hero-raw": ["猎人"]},
                 "card0-0": {"raw": ["测试甲"]}}
        with patch("arena_vision._locate", return_value=gems), patch("arena_vision.time.monotonic", return_value=1) as clock:
            def fake_ocr(groups, **_):
                if any("-full-" in group for group in groups):
                    clock.return_value = 3
                    return {}
                return quick

            with patch("arena_vision._read_groups", side_effect=fake_ocr):
                self.assertIsNone(self.recognizer.recognize(self.image, include_deck=False, deadline=2))
        failure = self.recognizer.last_offer_failure
        self.assertEqual((failure["stage"], failure["reason"]), ("detail_ocr", "deadline"))
        self.assertEqual([lane["column"] for lane in failure["lanes"]], [2, 3])

    def test_partial_redraft_uses_confirmed_positions_even_when_detail_ocr_expires(self):
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        quick = {"hud": {"count0-raw": ["30/30"]},
                 "redraft": {"step-raw": ["（4/5）"], "right-title-raw": ["新卡牌"], "hero-raw": ["猎人"]},
                 "card1-0": {"raw": ["测试乙"]}, "card2-0": {"raw": ["测试丙"]}}
        with patch("arena_vision._locate", return_value=gems), patch("arena_vision.time.monotonic", return_value=1) as clock:
            def fake_ocr(groups, **_):
                if any("-full-" in group for group in groups):
                    clock.return_value = 3
                    return {}
                return quick

            with patch("arena_vision._read_groups", side_effect=fake_ocr), patch.object(
                self.recognizer, "_read_deck_cards"
            ) as deck:
                data = self.recognizer.recognize(self.image, deadline=2, allow_partial=True)
        self.assertEqual(data["ids"], [None, "example-b", "example-c"])
        self.assertEqual((data["redraft_index"], data["deck_count"], data["partial"]), (4, 30, True))
        self.assertEqual(len(data["anchors"]), 3)
        self.assertEqual(data["anchors"], sorted(data["anchors"]))
        self.assertEqual(self.recognizer.last_offer_failure["lanes"][0]["column"], 1)
        deck.assert_not_called()

    def test_partial_redraft_requires_a_verified_round_and_a_confirmed_name(self):
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        redraft = {"step-raw": ["（4/5）"], "right-title-raw": ["新卡牌"], "hero-raw": ["猎人"]}
        for caption, names in ((redraft, {}), (
            {**redraft, "step-raw": ["（4/5）", "（3/5）"]},
            {"card1-0": {"raw": ["测试乙"]}},
        )):
            with self.subTest(caption=caption, names=names), patch("arena_vision._locate", return_value=gems), patch(
                "arena_vision._read_groups", side_effect=[{"redraft": caption, **names}, {}]
            ):
                self.assertIsNone(self.recognizer.recognize(self.image, allow_partial=True))

    def test_uses_prompt_and_normalizes_stylized_profession(self):
        result = self.check_scene({"hero-raw": ["犭昔人"], "prompt-raw": ["为你的套牌选择一张牌"]})
        self.assertEqual(result["ids"], [card["id"] for card in self.cards])
        self.assertEqual(result["hero"], "HUNTER")
        self.assertTrue(result["anchors"][0][0] < result["anchors"][1][0] < result["anchors"][2][0])

    def test_keeps_hud_evidence_separate_from_manual_profession(self):
        hud = {"hero-raw": ["战士"], "count0-raw": ["0/30"]}
        self.assertIsNone(self.check_scene(hud))
        result = self.check_scene(hud, "HUNTER")
        self.assertEqual(result["hero"], "WARRIOR")
        self.assertEqual(result["deck_count"], 0)
        self.assertEqual(result["deck"], [])

    def test_visible_profession_recovers_all_offer_names_from_a_stale_hint(self):
        hud = {"hero-shift-raw": ["猎人"], "count-low-white": ["5/30"],
               "prompt-raw": ["为你的套牌选择一张牌"]}
        result = self.check_scene(hud, "WARRIOR", include_deck=False)
        self.assertEqual(result["ids"], [card["id"] for card in self.cards])
        self.assertEqual((result["hero"], result["deck_count"]), ("HUNTER", 5))

    def test_real_ordinary_offer_keeps_exact_cards_and_badge_axes(self):
        fixture = os.environ.get("ARENA_VISION_OFFER_FIXTURE")
        if not fixture:
            self.skipTest("optional ordinary offer screenshot fixture")
        from arena_data import load_data

        with Image.open(fixture) as source:
            image = source.convert("RGB")
        reader = Recognizer(load_data()["cards"])
        for height in (image.height, 1080):
            ratio = height / image.height
            frame = image if height == image.height else image.resize(
                (round(image.width * ratio), height), Image.Resampling.LANCZOS)
            for hint in (None, "DEATHKNIGHT", "HUNTER"):
                with self.subTest(height=height, hint=hint):
                    start = time.monotonic()
                    anchors = locate_offer(frame)
                    result = reader.recognize(frame, hint, include_deck=False, deadline=start + 2.2)
                    self.assertIsNotNone(result)
                    self.assertEqual(result["ids"], ["TTN_744", "BE_285", "RLK_709"])
                    self.assertEqual((result["hero"], result["deck_count"]), ("DEATHKNIGHT", 5))
                    self.assertEqual(result["anchors"], anchors)
                    for (x, y), expected in zip(anchors, (698, 1254, 1815)):
                        self.assertAlmostEqual(x / ratio, expected, delta=13)
                        self.assertTrue(396 < y / ratio < 420)

    def test_real_full_window_offer_reads_higher_portrait_caption_and_count(self):
        fixture = os.environ.get("ARENA_VISION_LIVE_FULL_FIXTURE")
        if not fixture:
            self.skipTest("optional native full-window draft screenshot fixture")
        from arena_data import load_data
        from arena_opening_vision import OpeningRecognizer

        with Image.open(fixture) as source:
            image = source.convert("RGB")
        cards = load_data()["cards"]
        opening = OpeningRecognizer(cards)
        reader = Recognizer(cards)
        for hint in (None, "DEATHKNIGHT", "HUNTER"):
            with self.subTest(hint=hint):
                frame = image.copy()
                start = time.monotonic()
                self.assertFalse(opening.may_detect(frame, stage="hero"))
                anchors = locate_offer(frame)
                result = reader.recognize(frame, hint, include_deck=False, deadline=start + 2.2)
                self.assertIsNotNone(result)
                self.assertEqual(result["ids"], ["TTN_744", "BE_285", "RLK_709"])
                self.assertEqual((result["hero"], result["deck_count"]), ("DEATHKNIGHT", 5))
                self.assertEqual(result["anchors"], anchors)
                for (x, y), expected in zip(anchors, (1034, 1565, 2129)):
                    self.assertAlmostEqual(x, expected, delta=17)
                    self.assertTrue(405 < y < 438)

    def test_real_tightly_cropped_gold_offer_uses_card_spacing(self):
        fixture = os.environ.get("ARENA_TRIPLE_GOLD_FIXTURE")
        if not fixture:
            self.skipTest("optional tightly cropped gold offer screenshot fixture")
        from arena_data import load_data

        with Image.open(fixture) as source:
            image = source.convert("RGB")
        reader = Recognizer(load_data()["cards"])
        for hint in (None, "DEATHKNIGHT", "HUNTER"):
            with self.subTest(hint=hint):
                start = time.monotonic()
                anchors = locate_offer(image)
                result = reader.recognize(image, hint, include_deck=False, deadline=start + 2.2)
                self.assertIsNotNone(result)
                self.assertEqual(result["ids"], ["TTN_457", "TIME_056", "WON_357"])
                self.assertNotIn("deck_count", result)
                self.assertEqual(result["anchors"], anchors)
                for (x, y), expected in zip(anchors, (428, 988, 1548)):
                    self.assertAlmostEqual(x, expected, delta=12)
                    self.assertTrue(293 < y < 316)

    def test_repeated_short_card_body_needs_corroborating_titles(self):
        card = {**self.cards[0], "name": "青铜雏龙", "text": "吸血。圣盾"}
        reader = Recognizer([card])
        title = [["青铜雒"], ["青铜骓"]]
        body = [["吸血。圣盾"], ["吸血圣盾"]]
        self.assertEqual(reader._match_body(title, body, None), (card["id"], .92))
        self.assertEqual(reader._match_body(title, body[:1], None), (None, 0))
        self.assertEqual(reader._match_body([["别的卡牌"]] * 2, body, None), (None, 0))
        ambiguous = {**card, "id": "another", "name": "青铜幼龙"}
        ambiguous_reader = Recognizer([card, ambiguous])
        diagnostic = {}
        groups = {"card0-0": {str(i): lines for i, lines in enumerate(title)},
                  "body0": {str(i): lines for i, lines in enumerate(body)}}
        self.assertEqual(ambiguous_reader._resolve_offer(groups, 0, None, diagnostic=diagnostic), (None, 0))
        self.assertEqual(diagnostic["state"], "body_ambiguous")

    def test_signature_frame_bands_stay_relative_to_each_gem_and_scale(self):
        for height in (720, 1080, 2160):
            with self.subTest(height=height):
                image = Image.new("RGB", (height, height), "#291524")
                draw = ImageDraw.Draw(image)
                gems = [Gem(height * x, height * .236, 2) for x in (.08, .35, .62)]
                for gem, offset in zip(gems, (.148, .265)):
                    for x in (.07, .09, .11, .13):
                        draw.rectangle((gem.x + height * x, gem.y + height * offset,
                                        gem.x + height * (x + .009), gem.y + height * (offset + .013)), "white")
                frames = _frame_variants(image, gems, (height, height))
                self.assertIn("0-wide-light", frames)
                self.assertNotIn("0-lower-invert", frames)
                self.assertIn("1-lower-invert", frames)
                self.assertIn("1-lower-light", frames)
                self.assertNotIn("1-wide-light", frames)
                self.assertNotIn("2-lower-light", frames)

    def test_signature_without_rules_and_split_title_resolve_in_first_pass(self):
        cards = [dict(self.cards[0], name="青铜雏龙"), dict(self.cards[1], name="拼接骑士"), self.cards[2]]
        groups = {"hud": {"count0-white": ["4/30"], "hero0-raw": ["猎人"]},
                  "frames": {"0-lower-light": ["青钅同刍隹龙"], "0-lower-invert": ["青铜雏龙"],
                             "1-wide-light": ["拼扌妾马奇士"]},
                  "card2-0": {"raw": ["测试丙"]}}
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        with patch("arena_vision._locate", return_value=gems), patch("arena_vision._read_groups", return_value=groups) as ocr:
            result = Recognizer(cards).recognize(self.image, include_deck=False)
        ocr.assert_called_once()
        self.assertIn("frames", ocr.call_args.args[0])
        self.assertEqual(result["ids"], [card["id"] for card in cards])
        self.assertNotIn("青铜雏龙", _strings(["青钅同刍隹龙"]))

    def test_signature_lower_area_cannot_override_title_or_infer_a_card_from_flavour_text(self):
        lower = {"0-lower-light": ["测试乙"], "0-lower-invert": ["测试乙"]}
        for frames in ({"0-lower-light": ["测试乙"]},
                       {**lower, "0-lower-invert": ["测试丙"]},
                       {**lower, "0-lower-invert": ["其他说明", "测试乙"]},
                       {"0-lower-light": ["测试乙方"], "0-lower-invert": ["测试乙方"]}):
            with self.subTest(frames=frames):
                self.assertEqual(self.recognizer._resolve_offer({"frames": frames}, 0, "HUNTER"), (None, 0))
        self.assertEqual(self.recognizer._resolve_offer({"frames": lower}, 0, "MAGE"), (None, 0))
        self.assertEqual(self.recognizer._resolve_offer({"frames": lower}, 1, "HUNTER"), (None, 0))
        groups = {"frames": lower, "card0-0": {"raw": ["测试甲"]}}
        self.assertEqual(self.recognizer._resolve_offer(groups, 0, "HUNTER"), ("example-a", 1))
        rules = {"raw": ["获得一张", "测试乙"], "dark": ["获得一张", "测试乙"]}
        self.assertEqual(self.recognizer._resolve_offer({"frames": lower, "body0": rules}, 0, "HUNTER"), (None, 0))
        for condition in ({"pool_status": "removed"}, {"pool_classes": ["DRUID"]}):
            reader = Recognizer([dict(self.cards[1], **condition)])
            self.assertEqual(reader._resolve_offer({"frames": lower}, 0, "HUNTER"), (None, 0))

    def test_partially_obscured_title_can_use_wide_rules_text(self):
        card = dict(self.cards[0], name="螳螂妖先驱", text="战吼：如果你装备着武器，获得+1/+1和突袭。")
        groups = {"card0-0": {"raw": ["妖先马区"]},
                  "frames": {"0-body-light": ["战吼：如果你装备着", "武器，获得+1/+1和突袭。"]}}
        self.assertEqual(Recognizer([card])._resolve_offer(groups, 0, "HUNTER")[0], card["id"])

    def test_indexed_fuzzy_match_keeps_repeated_glyphs_and_independent_votes(self):
        card = dict(self.cards[0], name="阿阿阿先驱")
        reader = Recognizer([card])
        self.assertEqual(reader._match([["阿阿阿先冯"]], None), (None, 0))
        self.assertEqual(reader._match([["阿阿阿先冯"]] * 2, None), ("example-a", .8))
        other = dict(card, id="ambiguous", name="阿阿阿先手")
        self.assertEqual(Recognizer([card, other])._match([["阿阿阿先冯"]] * 2, None), (None, 0))

    def test_matching_reprints_ignore_only_card_text_layout_markers(self):
        tier = {**self.cards[0], "name_en": "Example", "text_en": "Gain +1 Attack, draw a card."}
        other = {**tier, "id": "reprint", "text_en": "Gain +1 Attack,& draw a card.",
                 "pool_status": "rotation_candidate"}
        self.assertEqual(Recognizer._prefer([tier, other]), tier["id"])
        distinct = {**other, "text_en": "Gain -1 Attack,& draw a card."}
        self.assertIsNone(Recognizer._prefer([tier, distinct]))

    def test_profession_prefix_needs_two_caption_reads(self):
        self.assertIsNone(_hud_state({"hero0-raw": ["死亡骑"]})[0])
        self.assertEqual(_hud_state({"hero0-raw": ["死亡骑"], "hero1-raw": ["死亡骑"]})[0], "DEATHKNIGHT")

    def test_native_offer_resolves_with_tooltip_over_hero_caption(self):
        fixture = os.environ.get("ARENA_NATIVE_19_FIXTURE")
        if not fixture:
            self.skipTest("optional native draft fixture with partially covered profession")
        from arena_data import load_data

        with Image.open(fixture) as source:
            image = source.convert("RGB")
        # This archived offer contains EX1_162, removed on December 11.
        with TemporaryDirectory() as cache, patch("arena_data._today", return_value=date(2026, 12, 8)):
            reader = Recognizer(load_data(cache_dir=cache)["cards"])
        for hint in (None, "DEATHKNIGHT", "HUNTER"):
            with self.subTest(hint=hint):
                start = time.monotonic()
                result = reader.recognize(image, hint, include_deck=False, deadline=start + 2.2)
                self.assertIsNotNone(result)
                self.assertEqual(result["ids"], ["EX1_162", "TIME_053", "BE_999"])
                self.assertEqual((result["hero"], result["deck_count"]), ("DEATHKNIGHT", 19))

    def test_finds_compressed_and_normal_deck_rows_beyond_seven(self):
        for size, pitch in ((9, 42), (19, 33), (27, 27)):
            with self.subTest(rows=size, pitch=pitch):
                image = Image.new("RGB", (1920, 1080), "#46150c")
                canvas = ImageDraw.Draw(image)
                centers = [107 + index * pitch for index in range(size)]
                for center in centers:
                    canvas.ellipse((1375, center - 8, 1396, center + 8), fill="#2182e9")
                found = _deck_rows(image, 1360)
                self.assertEqual(len(found), size)
                self.assertTrue(all(abs(row[1] - pitch) <= 1 for row in found))

    def test_counts_verified_quantities_and_rejects_unreadable_rows(self):
        recognized = {"deck-0": {"deck0-0": ["测试甲×2"], "deck1-0": ["测试乙"],
                                 "quantity1-0": ["3"], "quantity1-1": ["3"], "deck2-0": ["测试丙"]}}
        result = self.recognizer._resolve_deck(recognized, 3, 6, "HUNTER")
        self.assertEqual(result["deck"], ["example-a", "example-a", "example-b", "example-b", "example-b", "example-c"])
        partial = self.recognizer._resolve_deck(recognized, 4, 8, "HUNTER")
        self.assertEqual(partial["visible_deck"], result["deck"])
        self.assertNotIn("deck", partial)
        self.assertEqual(partial["deck_count"], 8)

    def test_deck_row_mana_rejects_a_truncated_title_matching_another_card(self):
        cards = [
            {"id": "OG_042", "name": "亚煞极", "cost": 10, "classes": ["NEUTRAL"], "pool_status": "tier_listed"},
            {"id": "BE_784", "name": "亚煞极，泰坦杀神", "cost": 9, "classes": ["NEUTRAL"], "pool_status": "tier_listed"},
        ]
        reader = Recognizer(cards)
        split = {"deck-0": {"deck0-0": ["亚煞极"], "deck0-6": ["亚煞极，", "泰坦杀神"]}}
        self.assertEqual(reader._resolve_deck(split, 1, 1, "DEATHKNIGHT", mana_costs=(9,))["deck"], ["BE_784"])
        self.assertEqual(reader._resolve_deck(split, 1, 1, "DEATHKNIGHT", mana_costs=(10,))["deck"], ["OG_042"])
        truncated = {"deck-0": {"deck0-0": ["亚煞极"]}}
        self.assertEqual(reader._resolve_deck(truncated, 1, 1, "DEATHKNIGHT", exact_only=True, mana_costs=(9,)),
                         {"deck_count": 1})

    def test_deck_only_reading_does_not_require_the_candidate_frames(self):
        matching = {"hud": {"count0-white": ["2/30"], "hero0-raw": ["猎人"],
                            "prompt-raw": ["为你的套牌选择一张牌"]},
                    "deck-0": {"deck0-0": ["测试甲"], "deck1-0": ["测试乙"]}}
        with patch("arena_vision._locate", return_value=None), patch("arena_vision._deck_rows", return_value=[(107, 42), (149, 42)]), patch(
            "arena_vision._read_groups", return_value=matching
        ):
            outcome = self.recognizer.recognize_deck(self.image)
        self.assertEqual(outcome, {"deck_count": 2, "visible_deck": ["example-a", "example-b"],
                                   "deck": ["example-a", "example-b"], "hero": "HUNTER"})

    def test_recovers_only_exact_visible_rows_when_game_counter_is_clipped(self):
        matching = {"hud": {"hero0-raw": ["猎人"], "prompt-compact-raw": ["为你的套牌选择一张牌"]},
                    "deck-0": {"deck0-0": ["测试甲"], "deck1-0": ["测试乙"], "deck2-0": ["待核对"]}}
        gems = [Gem(x, 204, 2) for x in (170, 525, 880)]
        with patch("arena_vision._locate", return_value=gems), patch(
            "arena_vision._deck_rows", return_value=[(27, 57), (84, 57), (141, 57)]
        ), patch("arena_vision._read_groups", return_value=matching):
            result = self.recognizer.recognize_deck(self.image)
            self.assertIsNone(self.recognizer.recognize_deck(self.image, recover=True))
        self.assertEqual(result, {"visible_deck": ["example-a", "example-b"],
                                  "deck_count_source": "visible", "hero": "HUNTER"})

    def test_real_clipped_priest_deck_rows(self):
        fixture = os.environ.get("ARENA_VISIBLE_DECK_FIXTURE")
        if not fixture or not Path(fixture).is_file():
            self.skipTest("cropped draft capture unavailable")
        from arena_data import load_data

        with Image.open(fixture) as original:
            frame = original.convert("RGB")
        reader = Recognizer(load_data()["cards"])
        report = reader.recognize_deck(frame, class_name="PRIEST")
        self.assertEqual(report, {"visible_deck": ["TTN_742", "WW_423", "VAC_461", "TLC_888", "WORK_027", "BE_151"],
                                  "deck_count_source": "visible"})
        offer = reader.recognize(frame, class_name="PRIEST", include_deck=False)
        self.assertEqual(offer["ids"], ["BE_044", "ICC_210", "BE_223"])
        combined = reader.recognize(frame, class_name="PRIEST")
        self.assertEqual(combined["ids"], offer["ids"])
        self.assertEqual(combined["visible_deck"], report["visible_deck"])
        self.assertNotIn("deck_count", combined)

    def test_saved_deck_view_requires_the_exact_title_and_total(self):
        for header, count in (("构筑套牌", "30/30"), ("查看套牌", "25/30"), ("查看套牌", "")):
            with self.subTest(header=header, count=count), patch(
                "arena_vision._read_groups", return_value={"viewer": {"viewer-title-raw": [header],
                                                                    "count-viewer-white": [count]}}
            ), patch("arena_vision._deck_rows") as rows:
                self.assertIsNone(self.recognizer._recognize_saved_deck(self.image, "HUNTER"))
                rows.assert_not_called()

    def test_saved_deck_view_never_sums_repeat_title_reads_as_copies(self):
        header = {"viewer": {"viewer-title-raw": ["查看套牌"], "count-viewer-white": ["30/30"]}}
        readings = {"deck-0": {f"deck{idx}-0": [self.cards[0]["name"]] for idx in range(15)}}
        rows = [(108 + row * 42, 42) for row in range(15)]
        with patch("arena_vision._read_groups", side_effect=[header, readings]), patch(
            "arena_vision._deck_rows", return_value=rows
        ), patch("arena_vision._viewer_quantity", return_value=2):
            result = self.recognizer._recognize_saved_deck(self.image, "HUNTER")
        self.assertEqual(result, {"deck_count": 30, "deck_count_source": "viewer",
                                  "visible_deck": ["example-a", "example-a"]})

    def test_real_saved_priest_deck_view_preserves_all_visible_copies(self):
        fixture = os.environ.get("ARENA_SAVED_DECK_FIXTURE")
        if not fixture or not Path(fixture).is_file():
            self.skipTest("saved deck capture unavailable")
        from arena_data import load_data

        with Image.open(fixture) as original:
            frame = original.convert("RGB")
        report = Recognizer(load_data()["cards"]).recognize_deck(frame, recover=True)
        self.assertEqual((report["deck_count"], report["deck_count_source"], report["hero"]), (30, "viewer", "PRIEST"))
        actual = Counter(report["visible_deck"])
        expected = Counter(("END_027", "BE_220", "BE_228", "TTN_742", "ICC_210", "WW_423", "TIME_431", "VAC_461",
                            "BE_044", "TLC_888", "WORK_027", "END_025", "CS1_112", "BE_012", "DEEP_024", "END_028",
                            "EX1_197", "TTN_458", "BAR_313"))
        expected.update({"WW_001": 3, "BE_222": 2})
        self.assertEqual(actual, expected)
        self.assertNotIn("deck", report)

    def test_fast_offer_preserves_count_and_skips_deck_cards(self):
        hud = {"hero0-raw": ["猎人"], "count0-white": ["32/30"]}
        with patch.object(self.recognizer, "_read_deck_cards") as deck:
            result = self.check_scene(hud, include_deck=False)
        self.assertEqual(result["deck_count"], 32)
        self.assertEqual(len(result["ids"]), 3)
        deck.assert_not_called()
        self.assertEqual(_hud_state({"count0-white": ["41/30"]})[1], None)

    def test_hud_only_skips_deck_row_ocr(self):
        groups = {"hud": {"count0-white": ["33/30"], "hero0-raw": ["猎人"],
                          "prompt-raw": ["为你的套牌选择一张牌"]}}
        with patch("arena_vision._read_groups", return_value=groups), patch("arena_vision._deck_rows") as rows:
            result = self.recognizer.recognize_deck(self.image, include_cards=False)
        self.assertEqual(result, {"deck_count": 33, "hero": "HUNTER"})
        rows.assert_not_called()

    def test_hud_normalizes_split_glyph_only_in_draft_prompt(self):
        readings = {"prompt-raw": ["为你的套片卑远搽一张片卑："], "count-low-white": ["5/30"]}
        self.assertEqual(_hud_state(readings), (None, 5, True))
        self.assertEqual(_hud_state({"prompt-raw": ["你的套片卑"], "count-low-white": ["5/30"]}), (None, 5, False))

    def test_real_death_knight_draft_reads_bottom_count_and_five_exact_cards(self):
        fixture = os.environ.get("ARENA_FIVE_PICK_FIXTURE")
        if not fixture or not Path(fixture).is_file():
            self.skipTest("five-pick death knight capture unavailable")
        from arena_data import load_data

        with Image.open(fixture) as original:
            frame = original.convert("RGB")
        result = Recognizer(load_data()["cards"]).recognize_deck(frame, class_name="DEATHKNIGHT")
        self.assertIsNotNone(result)
        self.assertEqual(result["deck_count"], 5)
        expected = ["BE_044", "BE_861", "BE_327", "RLK_720", "BE_784"]
        self.assertEqual(result["visible_deck"], expected)
        self.assertEqual(result["deck"], expected)

    def test_real_live_full_death_knight_window_reads_five_exact_cards(self):
        fixture = os.environ.get("ARENA_VISION_LIVE_FULL_FIXTURE")
        if not fixture or not Path(fixture).is_file():
            self.skipTest("full live draft capture unavailable")
        from arena_data import load_data

        with Image.open(fixture) as original:
            frame = original.convert("RGB")
        result = Recognizer(load_data()["cards"]).recognize_deck(frame, class_name="DEATHKNIGHT")
        self.assertIsNotNone(result)
        expected = ["BE_044", "BE_861", "BE_327", "RLK_720", "BE_784"]
        self.assertEqual(result["deck_count"], len(expected))
        self.assertEqual(result["visible_deck"], expected)
        self.assertEqual(result["deck"], expected)

    def test_detailed_fallback_only_reads_unresolved_offer_column(self):
        first = {"hud": {"count0-white": ["4/30"], "hero0-raw": ["猎人"]},
                 "card0-0": {"raw": ["测试甲"]}, "card1-0": {"raw": ["测试乙"]}}
        second = {"card2-full-0": {"raw": ["测试丙"]}}
        gems = [Gem(x, 256, 2) for x in (400, 688, 974)]
        tile = Image.new("L", (100, 55))
        with patch("arena_vision._locate", return_value=gems), patch(
            "arena_vision._banner_variants", return_value={"raw": tile}
        ), patch("arena_vision._body_variants", return_value={}), patch(
            "arena_vision._read_groups", side_effect=[first, second]
        ) as ocr:
            data = self.recognizer.recognize(self.image, include_deck=False)
            self.assertEqual(locate_offer(self.image), data["anchors"])
        self.assertEqual([card["id"] for card in self.cards], data["ids"])
        self.assertEqual(len(ocr.call_args_list), 2)
        requested = ocr.call_args_list[1].args[0]
        self.assertTrue(all(key.startswith(("card2-", "body2")) for key in requested))

    def test_recognizes_redraft_when_main_prompt_is_covered(self):
        matching = {f"card{index}-0": {"raw": [card["name"]]} for index, card in enumerate(self.cards)}
        matching["redraft"] = {"step-tight-raw": ["（1/5）："], "right-title-white": ["新卡牌"],
                              "hero-raw": ["犭昔人"], "left-prompt-raw": ["为你的"]}
        gems = [Gem(x, 256, 2) for x in (360, 675, 990)]
        with patch("arena_vision._locate", return_value=gems), patch("arena_vision._read_groups", return_value=matching):
            result = self.recognizer.recognize(self.image, include_deck=False)
        self.assertEqual(result["ids"], [card["id"] for card in self.cards])
        self.assertEqual((result["redraft"], result["redraft_index"], result["redraft_total"]), (True, 1, 5))
        self.assertNotIn("deck_count", result)
        self.assertEqual(result["hero"], "HUNTER")

    def test_isolated_number_and_ordinary_progress_do_not_signal_redraft(self):
        self.assertEqual(_redraft_state({"step-raw": ["1/5"]}), (None, {}))
        hero, state = _redraft_state({"hero-raw": ["猎人"], "step-raw": ["4/30"], "left-prompt-raw": ["为你的"]})
        self.assertEqual((hero, state), ("HUNTER", {}))
        _, state = _redraft_state({"hero-raw": ["猎人"], "step-raw": ["0/5"],
                                   "left-prompt-raw": ["为你的"], "right-title-raw": ["新卡牌"]})
        self.assertEqual(state, {"redraft": True})

    def test_redraft_step_can_come_from_the_full_prompt(self):
        redraft_caption = {"hero-raw": ["死亡骑"], "hero-inverted": ["死亡骑。"]}
        hud = {"prompt-raw": ["尔的套片卑远扌畢新卡片卑1/5"], "count-low-white": ["30/30"]}
        hero, state = _redraft_state(redraft_caption, hud=hud)
        self.assertEqual(hero, "DEATHKNIGHT")
        self.assertEqual(state, {"redraft": True, "redraft_index": 1, "redraft_total": 5})
        isolated = {"prompt-raw": ["你的套牌", "新卡牌", "1/5"]}
        self.assertEqual(_redraft_state(redraft_caption, hud=isolated)[1], {})

    def test_card_body_cost_disambiguates_with_repeated_text_and_title_evidence(self):
        guard = {**self.cards[0], "name": "行程保安",
                 "text": "嘲讽。亡语：随机召唤一个法力值消耗为（8）的随从。"}
        alternate = {**guard, "id": "other-guard", "name": "行程保镖", "text": guard["text"].replace("8", "6")}
        reader = Recognizer([guard, alternate])
        title = [["行程保囗"]]
        body = [["嘲讽。亡语：随机召唤一个法力值消耗为（8）的随从。"],
                ["嘲讽。亡语：随枳", "唤一个法力值消耗", "（8）的随从。"]]
        self.assertEqual(reader._match_body(title, body, None), (guard["id"], .94))
        self.assertEqual(reader._match_body(title, body[:1], None), (None, 0))
        self.assertEqual(reader._match_body([["未知的卡牌"]], body, None), (None, 0))

    def test_real_redraft_offer_reads_all_three_at_multiple_sizes_and_stale_hint(self):
        fixture = os.environ.get("ARENA_LIVE_REDRAFT_FIXTURE")
        if not fixture:
            self.skipTest("optional real 1/5 redraft offer screenshot fixture")
        from arena_data import load_data

        with Image.open(fixture) as source:
            image = source.convert("RGB")
        # TIME_054 in this capture belongs to the pre-37.2.2 pool.
        with TemporaryDirectory() as cache, patch("arena_data._today", return_value=date(2026, 12, 8)):
            reader = Recognizer(load_data(cache_dir=cache)["cards"])
        for height in (image.height, 1080, 900, 720):
            ratio = height / image.height
            frame = image if height == image.height else image.resize(
                (round(image.width * ratio), height), Image.Resampling.LANCZOS)
            for hint in (None, "DEATHKNIGHT", "HUNTER"):
                with self.subTest(height=height, hint=hint):
                    start = time.monotonic()
                    anchors = locate_offer(frame)
                    result = reader.recognize(frame, hint, include_deck=False, deadline=start + 2.2)
                    self.assertIsNotNone(result, reader.last_offer_failure)
                    self.assertEqual(result["ids"], ["TIME_054", "TIME_052", "WORK_010"])
                    self.assertEqual((result["redraft"], result["redraft_index"], result["redraft_total"]), (True, 1, 5))
                    self.assertEqual(result["hero"], "DEATHKNIGHT")
                    self.assertEqual(result["anchors"], anchors)
                    self.assertIn(result.get("deck_count"), (30,) if height == image.height else (None, 30))

        for offset in ((302, 100), (302, 180), (220, 140)):
            with self.subTest(framed_offset=offset):
                frame = Image.new("RGB", (3840, 2160), "#1d150e")
                frame.paste(image, offset)
                start = time.monotonic()
                anchors = locate_offer(frame)
                result = reader.recognize(frame, "HUNTER", include_deck=False, deadline=start + 2.2)
                self.assertIsNotNone(result, reader.last_offer_failure)
                self.assertEqual(result["ids"], ["TIME_054", "TIME_052", "WORK_010"])
                self.assertEqual(result["anchors"], anchors)
                self.assertEqual((result["redraft_index"], result["redraft_total"], result["deck_count"]), (1, 5, 30))

    def test_real_redraft_round_four_keeps_spanning_rules_text_and_profession(self):
        fixture = os.environ.get("ARENA_LIVE_REDRAFT_ROUND_FOUR_FIXTURE")
        if not fixture:
            self.skipTest("optional real 4/5 redraft screenshot fixture")
        from arena_data import load_data

        with Image.open(fixture) as source:
            image = source.convert("RGB")
        reader = Recognizer(load_data()["cards"])
        for hint in (None, "DEATHKNIGHT", "HUNTER"):
            with self.subTest(hint=hint):
                result = reader.recognize(image, hint, include_deck=False, deadline=time.monotonic() + 4)
                self.assertIsNotNone(result, reader.last_offer_failure)
                self.assertEqual(result["ids"], ["BE_169", "RLK_024", "TTN_457"])
                self.assertEqual((result["hero"], result["redraft_index"], result["deck_count"]), ("DEATHKNIGHT", 4, 30))

    def test_real_redraft_deck_rail_starts_below_the_new_card_preview(self):
        fixture = os.environ.get("ARENA_REDRAFT_FIXTURE")
        if not fixture or not Path(fixture).is_file():
            self.skipTest("redraft capture unavailable")
        from arena_data import load_data

        with Image.open(fixture) as original:
            frame = original.convert("RGB")
        frame.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
        reader = Recognizer(load_data()["cards"])
        report = reader.recognize_deck(frame, class_name="HUNTER", redraft=True, known_count=30)
        self.assertIsNotNone(report)
        self.assertEqual((report["redraft_index"], report["redraft_total"]), (1, 5))
        self.assertEqual(report["deck_count"], 30)
        self.assertTrue({"BE_730", "TTN_078", "WORK_018", "TIME_059", "WW_812", "WW_813"}
                        <= set(report["visible_deck"]))
        self.assertNotIn("deck", report)

    def test_expired_recognition_deadline_does_not_scan_or_launch_ocr(self):
        with patch("arena_vision._locate") as locate, patch("arena_vision._read_groups") as ocr:
            self.assertIsNone(self.recognizer.recognize(self.image, deadline=time.monotonic() - 1))
        locate.assert_not_called()
        ocr.assert_not_called()
        self.assertEqual(self.recognizer.last_offer_failure, {"stage": "layout", "reason": "deadline"})

    def test_compact_layout_finds_intact_gems_above_standard_lane(self):
        canvas = Image.new("RGB", (1920, 1080), "#58110d")
        draw = ImageDraw.Draw(canvas)
        for center in (245, 570, 896):
            draw.ellipse((center - 27, 166, center + 27, 228), fill="#257de6")
            draw.rectangle((center - 8, 182, center + 8, 210), fill="#ffffff")
        gems = _locate(canvas)
        self.assertIsNotNone(gems)
        self.assertTrue(all(abs(gem.y - 197) < 8 and gem.quality > .6 for gem in gems))

    def test_confirmed_redraft_prefers_intact_step_or_keeps_phase_only(self):
        readings = {"right-title-low-white": ["新卡牌"], "left-prompt-white": ["尔的套"],
                    "step-intact-raw": ["（3/5）"], "step-tight-white": ["5/5）"]}
        self.assertEqual(_redraft_state(readings, "HUNTER"), ("HUNTER", {"redraft": True, "redraft_index": 3, "redraft_total": 5}))
        readings["step-intact-inverted"] = ["（5/5）"]
        self.assertEqual(_redraft_state(readings, "HUNTER"), ("HUNTER", {"redraft": True}))


if __name__ == "__main__":
    unittest.main()
