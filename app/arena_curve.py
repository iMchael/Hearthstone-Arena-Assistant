"""Shared, advisory targets for the 30-card Arena mana curve."""

from arena_deck_strategy import _roles


CURVE_REFERENCE_LABEL = "高胜套牌费用曲线参考"
CURVE_REFERENCE_SOURCE = "离线参考模板"
_GENERAL_TARGET = (0, 2, 6, 6, 5, 4, 4, 3)
# Costs of the locally verified 30-card Death Knight Underground deck, then a
# smoothed target moving one 5- and 6-cost slot into the 4-cost trough.
_DEATH_KNIGHT_OBSERVED = (0, 2, 5, 6, 4, 6, 4, 3)
_DEATH_KNIGHT_TARGET = (0, 2, 5, 6, 6, 5, 3, 3)


def curve_reference(class_name=None, mode=None):
    """Return 0 through 6 and 7+ counts plus minima for usable early plays."""
    hero = str(class_name or "").upper().replace(" ", "").replace("_", "").replace("-", "")
    death_knight = hero in {"DEATHKNIGHT", "死亡骑士"} and str(mode or "").strip().lower() == "underground"
    return {
        "target": _DEATH_KNIGHT_TARGET if death_knight else _GENERAL_TARGET,
        "observed": _DEATH_KNIGHT_OBSERVED if death_knight else None,
        "label": CURVE_REFERENCE_LABEL,
        "source": CURVE_REFERENCE_SOURCE,
        "sample_size": int(death_knight),
        "early_two_min": 5,
        "early_min": 9,
        "heavy_max": 3,
    }


def mana_cost(card):
    cost = card.get("cost")
    return cost if type(cost) is int and cost >= 0 else None


def mana_curve(cards, *, top=7):
    """Count each physical card once. The last bucket includes higher costs."""
    counts = [0] * (top + 1)
    for card in cards:
        cost = mana_cost(card)
        if cost is not None:
            counts[min(top, cost)] += 1
    return tuple(counts)


def early_play(card):
    """Cost when a card can develop the board or interact in the opening turns."""
    cost = mana_cost(card)
    if cost is None or cost > 3:
        return None
    card_type = str(card.get("type") or "").upper()
    if "early_tempo" in (card.get("tags") or ()):
        return cost
    if card_type == "MINION":
        return None if str(card.get("text") or "").startswith("休眠") else cost
    if card_type in {"SPELL", "WEAPON", "LOCATION"}:
        role_card = card if card_type == card.get("type") else {**card, "type": card_type}
        board, _, removal, sweep, tempo, _ = _roles(role_card)
        if board or removal or sweep or tempo:
            return cost
    return None
