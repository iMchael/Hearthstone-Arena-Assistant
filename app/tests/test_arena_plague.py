import unittest

from arena_battle import read_power_log
from arena_plague import PlagueCount
from test_arena_battle import beginning, entity, full, lines, PLAYING


def effect(number, code, player=2, kind="TRIGGER"):
    ref = entity(number, player, code, "PLAY")
    return lines(f"BLOCK_START BlockType={kind} Entity={ref} EffectCardId=ignored Target=0")


def shuffle(number, creator, token="", target=1):
    stream = lines(f"FULL_ENTITY - Creating ID={number} CardID=", "tag=ZONE value=DECK",
                   f"tag=CONTROLLER value={target}", f"TAG_CHANGE Entity={number} tag=DISPLAYED_CREATOR value={creator}")
    if token:
        stream += lines(f"SHOW_ENTITY - Updating Entity={number} CardID={token}",
                        f"tag=CONTROLLER value={target}", "tag=ZONE value=DECK", f"tag=CREATOR value={creator}",
                        f"HIDE_ENTITY - Entity={number} tag=ZONE value=DECK")
    return stream


def draw(number, token):
    ref = entity(number, 1, "", "DECK")
    return lines(f"SHOW_ENTITY - Updating Entity={ref} CardID={token}", "tag=CONTROLLER value=1", "tag=ZONE value=DECK",
                 f"TAG_CHANGE Entity={ref} tag=ZONE value=HAND",
                 f"TAG_CHANGE Entity={ref} tag=ZONE value=SETASIDE",
                 f"HIDE_ENTITY - Entity={ref} tag=ZONE value=SETASIDE")


def count(events):
    return read_power_log(events, "plague-test").plagues


class PlagueTests(unittest.TestCase):
    def test_queued_draws_and_hidden_returns(self):
        tokens = ("TTN_450t", "TTN_450t2", "TTN_450t3")
        stream = beginning() + PLAYING + effect(62, "TTN_850", kind="POWER")
        self.assertEqual(count(stream), PlagueCount())
        for i, token in enumerate(tokens, 166):
            stream += shuffle(i, 62, token)
        stream += lines("SHUFFLE_DECK PlayerID=1", "BLOCK_END")
        stream += full(169, 2, "TTN_850e1", zone="PLAY", creator=62)
        self.assertEqual(count(stream), PlagueCount(added=3, endless=True))

        for i, token in enumerate(tokens, 166):
            stream += draw(i, token)
        self.assertEqual(count(stream), PlagueCount(added=3, drawn=3, endless=True))
        for i in range(3):
            stream += effect(169, "TTN_850e1")
            stream += full(300 + i, 1, zone="SETASIDE", creator=169)
            stream += shuffle(202 + i, 169) + lines("SHUFFLE_DECK PlayerID=1", "BLOCK_END")
            result = count(stream)
            self.assertEqual((result.outstanding, result.shuffles), (i + 1, 4 + i))
        stream += draw(203, tokens[1])
        self.assertEqual(count(stream), PlagueCount(added=3, drawn=4, returned=3, endless=True))

    def test_removal_before_helya_and_repeat_reveals(self):
        stream = beginning() + PLAYING + effect(38, "TTN_450")
        stream += shuffle(111, 38, "TTN_450t") + shuffle(112, 38, "TTN_450t3") + lines("BLOCK_END")
        stream += effect(60, "TTN_455", kind="POWER")
        stream += lines(f"SHOW_ENTITY - Updating Entity={entity(112, 1, '', 'DECK')} CardID=TTN_450t3",
                        "tag=CONTROLLER value=1", "tag=ZONE value=GRAVEYARD", "BLOCK_END")
        self.assertEqual(count(stream), PlagueCount(added=2, removed=1))
        stream += draw(111, "TTN_450t") * 2
        self.assertEqual(count(stream), PlagueCount(added=2, drawn=1, removed=1))

    def test_wrong_side_missing_creator_and_mirrored_render_are_ignored(self):
        stream = beginning(local=1) + PLAYING + effect(169, "TTN_850e1")
        stream += shuffle(202, 169) + shuffle(203, 169, "TTN_450t3") + lines("BLOCK_END")
        stream += shuffle(204, 999, target=2) + shuffle(205, 169, target=2)
        stream += shuffle(206, 169, "TTN_450t", target=2).replace("GameState.", "PowerTaskList.")
        stream += effect(42, "TTN_736", player=1) + lines("SHUFFLE_DECK PlayerID=2", "BLOCK_END")
        self.assertEqual(count(stream), PlagueCount())
        stream += shuffle(207, 42, target=2)
        self.assertEqual(count(stream), PlagueCount(added=1))

    def test_replay_and_reconnect_do_not_duplicate_or_revive_cards(self):
        first = beginning() + PLAYING + effect(34, "TTN_454", kind="POWER")
        first += shuffle(132, 34, "TTN_450t3") + shuffle(133, 34, "TTN_450t2") + lines("BLOCK_END")
        first += draw(132, "TTN_450t3")
        self.assertEqual(count(first + first), PlagueCount(added=2, drawn=1))
        resumed = first + beginning() + PLAYING + lines("TAG_CHANGE Entity=133 tag=ZONE value=HAND")
        resumed += effect(169, "TTN_850e1") + shuffle(178, 169) + lines("BLOCK_END")
        self.assertEqual(count(resumed), PlagueCount(added=2, drawn=2, returned=1, endless=True))
        self.assertEqual(count(resumed + beginning(seed=100) + PLAYING), PlagueCount())
