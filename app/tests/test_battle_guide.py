import unittest
from unittest.mock import Mock

from arena_battle_guide import BattleGuideOverlay, guide_markers, render_guide


def sample():
    return {
        "own_turn": True, "decision_ready": True,
        "own_hand_count": 2,
        "own_hand": [{"entity_id": 10, "card_id": "S", "zone_position": 2, "legal": True, "legal_targets": (5, 6)},
                     {"entity_id": 11, "card_id": "S", "zone_position": 1, "legal": True}],
        "own_board_slots": 2, "opponent_board_slots": 1,
        "own_board": [{"entity_id": 3, "zone_position": 2, "can_attack": True, "legal_targets": (5, 6)}],
        "own_locations": [{"entity_id": 4, "card_type": "LOCATION", "zone_position": 1, "ready": True}],
        "opponent_board": [{"entity_id": 5, "zone_position": 1}],
        "opponent_hero": {"entity_id": 6}, "own_hero": {"entity_id": 7, "can_attack": True},
        "hero_power": {"entity_id": 8, "ready": True},
    }


def plan(*actions):
    return {"status": "ready", "actions": [
        {"kind": kind, "source_entity_id": entity, "target_id": target} for kind, entity, target in actions]}


class GuideTests(unittest.TestCase):
    def test_duplicate_cards_follow_slots_and_only_first_target(self):
        p = sample()
        steps = plan(("play", 10, 6), ("attack", 3, 5), ("play", 11, None))
        steps["next_turn"] = plan(("hero_power", 8, None))["actions"]
        target, first, attack, last = markers = guide_markers(p, steps)
        self.assertEqual([0, 1, 2, 3], [m.step for m in markers])
        self.assertLess(last.x, first.x)
        self.assertLess(target.y, attack.y)
        self.assertGreater(attack.x, 0)
        p["own_hand"].pop(0)
        p["own_hand_count"] = 1
        self.assertFalse(guide_markers(p, steps))
        self.assertEqual(1, guide_markers(p, plan(("attack", 3, 5)))[1].step)

    def test_hero_attack_power_and_location_have_distinct_sources(self):
        enemy, hero, power, location = guide_markers(sample(), plan(
            ("attack", 7, 5), ("hero_power", 8, None), ("location", 4, None)))
        self.assertEqual(hero.y, power.y)
        self.assertGreater(power.x, hero.x)
        self.assertLess(location.x, 0)
        self.assertLess(enemy.y, location.y)
        self.assertLess(location.y, hero.y)

    def test_location_follows_confirmed_target_on_board_or_in_hand(self):
        p = sample()
        source = p["own_locations"][0]
        source.update(card_id="TIME_044", legal_targets=(3, 5))
        move = plan(("location", 4, 3))
        move["actions"][0]["card_id"] = "TIME_044"
        ally, location = guide_markers(p, move)
        self.assertEqual(ally.y, location.y)
        self.assertLess(location.x, ally.x)
        source.update(card_id="TIME_044t1", ready=False)
        self.assertFalse(guide_markers(p, move))
        source.update(ready=True)
        self.assertFalse(guide_markers(p, move))  # Stale first form, same entity and slot.
        move = plan(("location", 4, 10))
        self.assertFalse(guide_markers(p, move))
        source.pop("legal_targets")
        self.assertFalse(guide_markers(p, move))
        source.update(card_id="HAND_BUFF_LOCATION", legal_targets=(10,))
        p["own_hand"][0]["legal"] = False
        held, location = guide_markers(p, move)
        self.assertTrue(held.fan)
        self.assertGreater(held.y, location.y)
        self.assertEqual([0, 1], [held.step, location.step])
        p["own_hand"][0]["zone_position"] = None
        self.assertFalse(guide_markers(p, move))

    def test_pending_or_orphaned_actions_never_promote_another_step(self):
        steps = plan(("play", 10, 6), ("attack", 3, 5))
        for change in ({"own_turn": False}, {"decision_ready": False}, {"finished": True},
                       {"mulligan": {"id": 1}}, {"choice": {"id": 22}}, {"own_hand_count": 3}):
            self.assertFalse(guide_markers({**sample(), **change}, steps))
        for change in ({"legal": False}, {"legal_targets": (5,)}, {"zone_position": None},
                       {"zone_position": 1}, {"zone_position": 3}):
            p = sample()
            p["own_hand"][0].update(change)
            self.assertFalse(guide_markers(p, steps))
        for action in (("attack", 3, 999), ("attack", 3, None), ("attack", 5, 3),
                       ("play", 99, None), ("play", ("future", 1), None), ("play", 3, None)):
            self.assertFalse(guide_markers(sample(), plan(action, ("location", 4, None))))
        self.assertFalse(guide_markers(sample(), {**steps, "status": "waiting"}))

    def test_repeated_sources_and_future_draws_do_not_stack_badges(self):
        markers = guide_markers(sample(), plan(("attack", 3, 5), ("attack", 3, 6),
                                               ("play", None, None), ("hero_power", 8, None)))
        self.assertEqual([0, 1, 4], [m.step for m in markers])

    def test_hand_fan_and_window_bounds(self):
        for n in range(1, 11):
            p = dict(sample(), own_hand_count=n, own_hand=[
                dict(entity_id=100+i, zone_position=i+1, legal=True) for i in range(n)])
            markers = guide_markers(p, plan(*[("play", 100+i, None) for i in range(n)]))
            self.assertEqual(n, len(markers))
            self.assertTrue(all(a.x < b.x for a, b in zip(markers, markers[1:])))
            for width, height in ((960, 720), (1920, 1080), (2560, 1080)):
                (x, y), band = render_guide((width, height), markers)
                self.assertTrue(0 <= x < x + band.width <= width)
                self.assertTrue(0 <= y < y + band.height <= height)
                self.assertEqual((0, 255), band.getchannel("A").getextrema())

    def test_layer_is_cached_and_cleared_on_change(self):
        layer = BattleGuideOverlay.__new__(BattleGuideOverlay)
        layer._present = Mock()
        layer.hide = Mock()
        box, p, steps = (-900, 20, 380, 740), sample(), plan(("attack", 3, 5))
        layer.update(box, p, steps)
        layer.update(box, p, steps)
        layer._present.assert_called_once()
        layer.update(box, p, None)
        layer.hide.assert_called_once()
        layer.update(box, p, steps)
        layer.update(None, p, steps)
        self.assertEqual(2, layer.hide.call_count)
