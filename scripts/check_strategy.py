"""Frozen-app replay of the three video rules using the bundled card catalog."""
import json
from pathlib import Path
import sys


def minion(entity, attack, health, card_id="CS2_182", **tags):
    return dict(entity_id=entity, card_id=card_id, attack=attack, health=health, can_attack=False) | tags


def frame(name, *, mana, hand, own=(), enemy=(), health=30, enemy_health=30, **extras):
    return dict(
        case=name, mode="underground", turn=14, own_turn=True, decision_ready=True,
        own_board=list(own), own_board_slots=len(own), opponent_board=list(enemy),
        own_hand=[{"entity_id": 20 + i, "card_id": card, "legal": True} for i, card in enumerate(hand)],
        own_hand_count=len(hand), opponent_hand_count=4,
        own_hero=minion(1, 0, health, "HERO_11", max_health=30, frozen=health == 6),
        opponent_hero=minion(2, 0, enemy_health, "HERO_11", max_health=30),
        mana=mana, max_mana=mana, next_mana=min(10, mana + 1),
    ) | extras


def scenarios():
    night = frame("ghoul_night", mana=8, hand=["VAC_438", "VAC_445"],
                  own=[minion(10, 6, 4, can_attack=True, legal_targets=[2, 11])],
                  enemy=[minion(11, 1, 2)],
                  hero_power={"entity_id": 4, "card_id": "HERO_11bp2", "ready": True})
    # Low health and insufficient 6 damage to remove this documented pressure
    # shape show the +12 route without assuming any concealed enemy cards.
    life = frame("friendly_lifesteal", mana=10, hand=["TIME_060", "RLK_024"],
                 enemy=[minion(30, 10, 9)], health=6)
    life["own_hand"][1]["legal_targets"] = [30]
    neutral = frame("normal_develop", mana=4, hand=["CS2_171", "CS2_171"])
    fissure = {"card_id": "DEEP_013", "caster": "opponent", "base_damage": 2, "source_turn": 13}
    pending = dict(neutral, case="delayed_clear", pending_aoe=[fissure, fissure])
    return [night, life, neutral, pending]


def verify(rows):
    night, life, neutral, pending = [row["plan"] for row in rows]
    sequence = [row.get("card_id") for row in night["actions"]]
    assert sequence.index("HERO_11bp2") < sequence.index("HERO_11bp2t") < sequence.index("VAC_445"), night
    assert night["benefits"]["enemy_hero_damage"] == 11 and not night["lethal"], night
    assert [row.get("card_id") for row in life["actions"]] == ["TIME_060", "RLK_024"], life
    assert life["actions"][-1]["target_id"] == 20 and life["benefits"]["healed"] == 12, life
    assert life["remaining_mana"] == 3, life
    assert len(pending["actions"]) < len(neutral["actions"]), (neutral, pending)
    assert "2 次群伤" in pending["summary"] and pending["next_turn"], pending
    for name, plan in zip(("night", "life", "normal", "clear"), (night, life, neutral, pending)):
        print(name, [action.get("label") for action in plan["actions"]], plan["benefits"])


if __name__ == "__main__":
    mode, path = sys.argv[1], Path(sys.argv[2])
    if mode == "prepare":
        path.write_text(json.dumps(scenarios(), ensure_ascii=False), encoding="utf-8")
    else:
        verify(json.loads(path.read_text(encoding="utf-8")))
