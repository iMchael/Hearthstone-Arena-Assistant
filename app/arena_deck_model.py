"""Summarize committed picks and their direct relationships for the deck pane."""

from collections import Counter, defaultdict
import re

from arena_curve import curve_reference
from arena_deck_strategy import analyze_deck
from arena_minion_profile import minion_profile
from scoring import _active_rules, _class_name, _mode_name


MECHANIC_LABELS = {
    "BATTLECRY": "战吼", "DEATHRATTLE": "亡语", "TAUNT": "嘲讽", "RUSH": "突袭",
    "DISCOVER": "发现", "LIFESTEAL": "吸血", "DIVINE_SHIELD": "圣盾", "SECRET": "奥秘",
    "CHOOSE_ONE": "抉择", "COMBO": "连击", "STEALTH": "潜行", "OVERLOAD": "过载",
    "SPELLPOWER": "法术伤害", "TRADEABLE": "可交易", "INFUSE": "注能", "CHARGE": "冲锋",
    "ELUSIVE": "扰魔", "SPELLBURST": "法术迸发", "WINDFURY": "风怒", "OUTCAST": "流放",
    "REBORN": "复生", "CORRUPT": "腐蚀", "POISONOUS": "剧毒", "FREEZE": "冻结",
    "QUEST": "任务", "INSPIRE": "激励", "MAGNETIC": "磁力", "COLOSSAL": "巨型",
    "HONORABLE_KILL": "荣誉消灭", "START_OF_GAME_KEYWORD": "对战开始时", "DREDGE": "探底",
    "FORGE": "锻造", "FRENZY": "暴怒", "MINIATURIZE": "微缩", "MANATHIRST": "法力渴求",
    "EXCAVATE": "发掘", "QUICKDRAW": "快枪", "STARSHIP_PIECE": "星舰组件", "ECHO": "回响",
    "OVERKILL": "超杀", "TITAN": "泰坦", "TWINSPELL": "双生法术", "OVERHEAL": "过量治疗",
    "SIDE_QUEST": "支线任务", "SILENCE": "沉默", "GIGANTIFY": "扩大",
}

TRIBE_LABELS = {
    "BEAST": "野兽", "UNDEAD": "亡灵", "ELEMENTAL": "元素", "MECHANICAL": "机械",
    "DRAGON": "龙", "DEMON": "恶魔", "PIRATE": "海盗", "MURLOC": "鱼人",
    "DRAENEI": "德莱尼", "NAGA": "纳迦", "TOTEM": "图腾", "QUILBOAR": "野猪人",
    "ALL": "全部种族",
}

TYPE_LABELS = {
    "MINION": "随从", "SPELL": "法术", "WEAPON": "武器", "LOCATION": "地标", "HERO": "英雄",
}
PRINTED_KEYWORDS = re.compile(r"(?:^|[。；，：]\s*)(奇闻\+|奇闻|回溯|延系|休眠|拼装|古神|压轴|对战开始时)(?=$|[：，。；+\s\d])")


def _labels(labels, values):
    if isinstance(values, str):
        values = (values,)
    keys = {str(value).upper() for value in values or ()}
    return [label for key, label in labels.items() if key in keys]


def _sorted_counts(by_attribute):
    counts = [(label, sum(row["count"] for row in cards)) for label, cards in by_attribute.items()]
    return sorted(counts, key=lambda item: (-item[1], item[0]))


def _relationships(rows, copies, offers, active):
    deck_links = {row["id"]: set() for row in rows}
    offer_links = {card_id: set() for card_id in offers}
    for _, anchors, partners, *_ in active.values():
        draft_anchors = deck_links.keys() & anchors
        draft_partners = deck_links.keys() & partners
        for anchor in draft_anchors:
            for partner in draft_partners:
                if anchor == partner and copies[anchor] == 1:
                    continue
                deck_links[anchor].add(partner)
                deck_links[partner].add(anchor)
        for card_id in offer_links.keys() & anchors:
            offer_links[card_id].update(draft_partners)
        for card_id in offer_links.keys() & partners:
            offer_links[card_id].update(draft_anchors)
    row_order = {row["id"]: index for index, row in enumerate(rows)}

    def ordered(links):
        return {card_id: sorted(partners, key=row_order.__getitem__) for card_id, partners in links.items()}

    return ordered(deck_links), ordered(offer_links)


def make_deck_model(cards, deck, rules, *, class_name=None, mode="arena", expected_count=None, offers=()):
    """Return counts and direct card pairs for the already committed list of IDs.

    A direct pair can exist before a rule's scoring threshold is reached. Cards
    sharing a partner role are unrelated unless another rule connects them.
    Current offers contribute only links from their IDs to drafted cards.
    """
    copies = Counter(str(card_id) for card_id in deck)
    offers = tuple(dict.fromkeys(str(card_id) for card_id in offers))
    relevant_ids = set(copies).union(offers)
    catalog = {str(card["id"]): card for card in cards if str(card["id"]) in relevant_ids}
    curve = [0] * 11
    unknown_cost = 0
    rows = []

    for card_id, count in copies.items():
        card = catalog.get(card_id, {})
        cost = card.get("cost")
        if type(cost) is int and cost >= 0:
            curve[min(cost, 10)] += count
        else:
            cost = None
            unknown_cost += count
        name = card.get("name") or card.get("name_en") or card_id
        mechanics = _labels(MECHANIC_LABELS, card.get("mechanics", card.get("tags")))
        tribes = _labels(TRIBE_LABELS, card.get("races", card.get("race", card.get("tags"))))
        keywords = list(dict.fromkeys([*mechanics, *PRINTED_KEYWORDS.findall(card.get("text") or "")]))
        body, traits = minion_profile(card)
        rows.append({"id": card_id, "name": name, "cost": cost, "count": count,
                     "type_name": TYPE_LABELS.get(str(card.get("type") or "").upper(), ""),
                     "tribes": tribes, "mechanics": mechanics, "keywords": keywords,
                     "body": body, "traits": traits})

    rows.sort(key=lambda row: (row["cost"] is None, row["cost"] or 0, row["name"].casefold(), row["id"]))
    arena = mode not in {'ranked', 'brawl'}
    active = _active_rules(rules or (), catalog, _class_name(class_name), _mode_name(mode)) if arena else {}
    deck_links, offer_links = _relationships(rows, copies, offers, active)
    attributes = {key: defaultdict(list) for key in ("types", "tribes", "mechanics", "keywords", "traits")}
    by_cost = defaultdict(list)
    for row in rows:
        if row["cost"] is not None:
            by_cost[row["cost"]].append(row)
        if row["type_name"]:
            attributes["types"][row["type_name"]].append(row)
        for key in ("tribes", "mechanics", "keywords", "traits"):
            for label in row[key]:
                attributes[key][label].append(row)
    return {
        "rows": rows,
        "deck_count": sum(copies.values()),
        "expected_count": expected_count,
        "curve": curve,
        "curve_reference": curve_reference(class_name, mode) if arena else None,
        "curve_exact": [{"cost": cost, "count": sum(row["count"] for row in cost_rows), "cards": cost_rows}
                        for cost, cost_rows in by_cost.items()],
        "mechanics": _sorted_counts(attributes["mechanics"]),
        "tribes": _sorted_counts(attributes["tribes"]),
        "types": _sorted_counts(attributes["types"]),
        "keywords": _sorted_counts(attributes["keywords"]),
        "traits": _sorted_counts(attributes["traits"]),
        "attribute_cards": {key: dict(group) for key, group in attributes.items()},
        "strategy": analyze_deck(rows, catalog, copies, active, expected_count=expected_count) if arena else None,
        "unclassified_count": unknown_cost,
        "related": {**deck_links, **offer_links},
        "deck_related": deck_links,
        "offer_related": offer_links,
    }
