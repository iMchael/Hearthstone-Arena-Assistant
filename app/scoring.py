"""Evaluate Arena card offers with contextual statistics and known-draft synergies."""

from collections import defaultdict
from itertools import product
from math import comb, isfinite
import re
from statistics import median

from arena_curve import curve_reference, early_play, mana_curve
from arena_rules import LEGENDARY_EXCAVATE_CLASSES, excavates


NEUTRAL_SCORE = 55.0
METRIC_WEIGHTS = {"win_rate": 0.55, "pick_rate": 0.15, "tier": 0.30}
MODE_NAMES = {"arena", "underground"}
PRIORITY_INDEX = 8.0
PRIORITY_PROBABILITY = 0.12
PRIORITY_QUALITY = 62.0
PRIORITY_CONFIDENCE = 0.65
_SHARED_SPELL = re.compile(r'双方玩家各获得一张随机法术牌')


def _number(value, low, high=float("inf")):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if isfinite(value) and low <= value <= high else None


def _clip(value, low=0.0, high=100.0):
    return max(low, min(high, value))


def _weight(sample, prior):
    return sample / (sample + prior) if sample is not None else 0.60


def _mode_name(value):
    return str(value or "").strip().lower()


def _class_name(value):
    return str(value or "").strip().upper().replace(" ", "").replace("_", "")


def _tier_score(tier):
    if tier <= 90:
        return tier
    return 90 + 10 * (tier - 90) / (tier - 80)


def _context_stats(stats, class_name, mode):
    exact = {}
    tiers = {}
    for row in stats:
        row_class = _class_name(row.get("class_name"))
        row_mode = _mode_name(row.get("mode"))
        card_id = str(row["id"])
        tier = _number(row.get("tier"), 0)
        if tier is not None and row_mode in {"", mode} and row_class in {class_name, "NEUTRAL", "ALL", ""}:
            precedence = 2 * (row_class == class_name) + (row_mode == mode)
            if card_id not in tiers or precedence > tiers[card_id][0]:
                tiers[card_id] = (precedence, tier)
        if row_class != class_name or row_mode != mode:
            continue
        combined = exact.setdefault(card_id, {})
        for metric, count_key in (("win_rate", "sample_size"), ("pick_rate", "pick_sample_size")):
            value = _number(row.get(metric), 0, 1)
            count = _number(row.get(count_key), 0)
            previous = combined.get(count_key) or 0
            if value is not None and (metric not in combined or (count or 0) > previous):
                combined.update({metric: value, count_key: count})
        deck_rate = _number(row.get("deck_rate"), 0, 1)
        if deck_rate is not None:
            combined.setdefault("deck_rate", deck_rate)

    for card_id, (_, tier) in tiers.items():
        exact.setdefault(card_id, {})["tier"] = tier
    wins = [
        row["win_rate"] for row in exact.values()
        if "win_rate" in row and (row.get("sample_size") or 0) >= 100
    ]
    return exact, median(wins) if len(wins) >= 12 else 0.50


def _card_quality(card_id, cards, stats, win_baseline):
    row = stats.get(card_id, {})
    win = row.get("win_rate")
    pick = row.get("pick_rate")
    tier = row.get("tier")
    win_weight = _weight(row.get("sample_size"), 400)
    pick_weight = _weight(row.get("pick_sample_size"), 150)
    scores = {}
    if win is not None and win_weight > 0:
        scores["win_rate"] = _clip(NEUTRAL_SCORE + 600 * (win - win_baseline) * win_weight)
    if pick is not None and pick_weight > 0:
        scores["pick_rate"] = _clip(NEUTRAL_SCORE + 100 * (pick - 1 / 3) * pick_weight)
    if tier is not None:
        scores["tier"] = _tier_score(tier)

    reliability = {"win_rate": win_weight, "pick_rate": pick_weight, "tier": 1.0}
    weights = {metric: METRIC_WEIGHTS[metric] * reliability[metric] for metric in scores}
    observed_weight = sum(weights.values())
    base = (
        sum(weights[metric] * score for metric, score in scores.items()) / observed_weight
        if observed_weight else NEUTRAL_SCORE
    )
    card = cards.get(card_id, {})
    return {
        "id": card_id,
        "name": card.get("name") or card.get("name_en") or card_id,
        "base_score": base,
        "tier": tier,
        "win_rate": win,
        "pick_rate": pick,
        "deck_rate": row.get("deck_rate"),
        "sample_size": row.get("sample_size"),
        "pick_sample_size": row.get("pick_sample_size"),
        "has_evidence": bool(scores),
        "known_card": card_id in cards,
        "metrics": {key: round(score, 2) for key, score in scores.items()},
    }


def _rule_card_ids(tag_index, ids, tags):
    result = {str(card_id) for card_id in ids}
    for tag in tags:
        result.update(tag_index.get(str(tag).casefold(), ()))
    return result


def _active_rules(rules, cards, class_name, mode):
    tag_index = defaultdict(set)
    for card_id, card in cards.items():
        for tag in card.get("tags") or ():
            tag_index[str(tag).casefold()].add(card_id)
    active = {}
    for rule in rules:
        classes = {_class_name(name) for name in rule.get("classes", ())}
        modes = {_mode_name(name) for name in rule.get("modes", ())}
        if (classes and class_name not in classes) or (modes and mode not in modes):
            continue
        key = rule["key"]
        anchors = _rule_card_ids(tag_index, rule.get("anchor_ids", ()), rule.get("anchor_tags", ()))
        partners = _rule_card_ids(tag_index, rule.get("partner_ids", ()), rule.get("partner_tags", ()))
        value = _number(rule.get("value"), 0, 100)
        cost = _number(rule.get("mana_cost"), 0)
        confidence = _number(rule.get("confidence", 1.0), 0, 1)
        draws = rule.get("draws", 10)
        minimum = rule.get("min_partners", 1)
        if not key or key in active or None in (value, cost, confidence):
            raise ValueError(f"联动规则 {key!r} 的标识、收益、额外费用或置信度无效。")
        if type(draws) is not int or type(minimum) is not int or not (1 <= minimum < draws):
            raise ValueError(f"联动规则 {key!r} 的观察张数或搭档数量无效。")
        if not anchors or not partners:
            continue
        active[key] = (rule, anchors, partners, value, cost, confidence, draws, minimum)
    return active


def _joint_probability(deck, anchors, partners, deck_size, draws, minimum):
    """Probability of at least one anchor and minimum distinct partners in a sample."""
    draws = min(deck_size, draws)
    anchor_only = sum(card_id in anchors and card_id not in partners for card_id in deck)
    partner_only = sum(card_id in partners and card_id not in anchors for card_id in deck)
    both = sum(card_id in anchors and card_id in partners for card_id in deck)
    other = deck_size - anchor_only - partner_only - both
    arrangements = 0
    categories = product(
        range(min(draws, anchor_only) + 1),
        range(min(draws, partner_only) + 1),
        range(min(draws, both) + 1),
    )
    for a, p, b in categories:
        rest = draws - a - p - b
        if a + b < 1 or p + b < minimum or a + p + b < minimum + 1 or not 0 <= rest <= other:
            continue
        arrangements += comb(anchor_only, a) * comb(partner_only, p) * comb(both, b) * comb(other, rest)
    return arrangements / comb(deck_size, draws)


def _synergies(offer, deck, after, active_rules, deck_size):
    result = []
    offered = set(offer)
    for key, (rule, anchors, partners, value, cost, confidence, draws, minimum) in active_rules.items():
        if offered.isdisjoint(anchors) and offered.isdisjoint(partners):
            continue
        before_probability = _joint_probability(deck, anchors, partners, deck_size, draws, minimum)
        probability = _joint_probability(after, anchors, partners, deck_size, draws, minimum)
        increase = probability - before_probability
        if increase <= 0:
            continue
        efficiency = 1 / (1 + cost / 4)
        result.append({
            "key": key,
            "label": rule.get("label") or key,
            "probability": probability,
            "baseline_probability": before_probability,
            "increase": increase,
            "efficiency": efficiency,
            "index": increase * value * efficiency * confidence,
            "confidence": confidence,
            "win_condition": bool(rule.get("win_condition", False)),
            "draws": min(deck_size, draws),
            "min_partners": minimum,
        })
    return sorted(result, key=lambda item: (-item["index"], item["key"]))


def _curve_bonus(offer, deck, cards, deck_size, reference):
    if len(deck) < 8:
        return 0.0, []
    known = [cards.get(card_id, {}) for card_id in deck]
    curve = mana_curve(known)
    if sum(curve) < len(deck):
        return 0.0, []

    offered = [cards.get(card_id, {}) for card_id in offer]
    additions = mana_curve(offered)
    existing_plays = [cost for card in known if (cost := early_play(card)) is not None]
    new_plays = [cost for card in offered if (cost := early_play(card)) is not None]
    deficit = min(len(deck), deck_size) * min(10, deck_size) / deck_size - len(existing_plays)
    early_points = _clip(deficit, -2, 2) * len(new_plays)
    progress = _clip((len(deck) / deck_size - .50) / .45, 0, 1)
    if not progress:
        return early_points / len(offer), []

    scale = deck_size / 30
    targets = [int(count * scale + .5) for count in reference["target"]]
    early_two = sum(cost <= 2 for cost in existing_plays)
    new_two = sum(cost <= 2 for cost in new_plays)
    min_two = int(reference["early_two_min"] * scale + .5)
    min_early = int(reference["early_min"] * scale + .5)
    capped_two = min(new_two, max(0, min_two - early_two))
    capped_early = min(len(new_plays), max(0, min_early - len(existing_plays)))
    shortages = [cost for cost in (1, 2, 3) if cost in new_plays and curve[cost] < targets[cost]
                 and (capped_two if cost <= 2 else capped_early)]
    exact_adds = sum(min(new_plays.count(cost), targets[cost] - curve[cost]) for cost in shortages)
    low_gain = 4.5 * capped_two + 3.5 * capped_early + 2.5 * exact_adds
    mid_shortages = [cost for cost in (4, 5, 6) if additions[cost] and curve[cost] < targets[cost]]
    mid_gain = .9 * sum(min(additions[cost], targets[cost] - curve[cost]) for cost in mid_shortages)

    heavy_limit = int(reference["heavy_max"] * scale + .5)
    extra_before = max(0, curve[7] - heavy_limit)
    extra_after = max(0, curve[7] + additions[7] - heavy_limit)
    clog = sum(min(6.0, 3.5 + 1.25 * (extra - 1)) for extra in range(extra_before + 1, extra_after + 1))
    points = _clip((early_points + progress * (low_gain + mid_gain - clog)) / len(offer), -6, 10)
    notes = []
    if capped_two:
        notes.append(f"0–2 费可用牌已有 {early_two} 张，参考至少 {min_two} 张。本选项能补早期站场或解场。")
    elif capped_early:
        notes.append(f"0–3 费可用牌已有 {len(existing_plays)} 张，参考至少 {min_early} 张。本选项能补早期站场或解场。")
    if mid_shortages:
        notes.extend(f"{cost} 费已有 {curve[cost]} 张，参考约 {targets[cost]} 张。" for cost in mid_shortages)
    if clog:
        notes.append(f"7 费以上已有 {curve[7]} 张，再选会达到 {curve[7] + additions[7]} 张。参考约 {heavy_limit} 张。")
    return points, notes


def _treasure_chances(deck_size, draws, sources, tiers):
    denominator = comb(deck_size, draws)
    weights = [comb(sources, count) * comb(deck_size - sources, draws - count)
               for count in range(min(sources, draws) + 1)]
    return [sum(weights[threshold:]) / denominator for threshold in range(1, tiers + 1)]


def _draft_mechanics(offer, cards, sources, before, deck_size, draws, class_name):
    notes = []
    points = 0.0
    added = sum(card_id in sources for card_id in offer)
    if added:
        tier_points = (3.0, 6.0, 11.0, 36.0) if class_name in LEGENDARY_EXCAVATE_CLASSES else (3.0, 6.0, 11.0)
        previous = _treasure_chances(deck_size, draws, before, len(tier_points))
        current = _treasure_chances(deck_size, draws, before + added, len(tier_points))
        # The first treasure has standalone value. Higher rewards use the marginal
        # chance of seeing enough separate sources among the known draft picks.
        points += 3.0 * added + sum(weight * (end - start)
                                    for weight, start, end in zip(tier_points, previous, current))
        count = before + added
        notes.append(f'已知套牌有 {count} 张发掘来源。发掘会依次获得更高阶的宝藏。')
        if len(tier_points) == 4:
            if count >= 4:
                notes.append(f'看到 {draws} 张牌时，抽到至少四张来源的概率约 {current[3]:.0%}，打出并触发后可拿职业传说宝藏。')
            else:
                notes.append(f'距离凑齐第四次发掘还缺 {4 - count} 张来源，职业宝藏的场面收益按达成机会计入。')
    for card_id in offer:
        card = cards.get(card_id, {})
        if not _SHARED_SPELL.search(card.get('text') or ''):
            continue
        attack = _number(card.get('attack'), 0)
        health = _number(card.get('health'), 1)
        cost = _number(card.get('cost'), 0)
        if None not in (cost, attack, health) and attack + health >= 2 * cost + 1:
            name = card.get('name') or card.get('name_en') or card_id
            points += 1.0
            notes.append(f'{name}的 {attack}/{health} 达到 {cost} 费身材标准。')
        # The opponent receives the same number of spells. Keep most of the
        # measured quality and avoid attributing full one-sided draw value.
        points -= 2.0
        notes.append('双方各获得一张随机法术牌，对手获得的资源已计入。')
    return _clip(points / len(offer), -4.0, 15.0), notes


def rank_offers(offers, deck, cards, stats, rules, *, class_name, mode="arena", deck_size=30):
    """Rank alternative card bundles. Returns ranked rows with original zero-based offer indexes.

    Each rule connects anchor IDs/tags to distinct partner IDs/tags. Its probability
    is conditional on the current picks and the offered bundle, with remaining deck
    slots modeled as unrelated cards and a random sample of ``draws`` cards.
    """
    mode = _mode_name(mode)
    class_name = _class_name(class_name)
    if mode not in MODE_NAMES or not class_name:
        raise ValueError("请选择竞技场模式和职业。")
    if type(deck_size) is not int or not 1 <= deck_size <= 60:
        raise ValueError("牌组容量应为 1 到 60 的整数。")
    deck = tuple(map(str, deck))
    cards = {str(card["id"]): card for card in cards}
    relevant_stats, win_baseline = _context_stats(stats or (), class_name, mode)
    active_rules = _active_rules(rules or (), cards, class_name, mode)
    reference = curve_reference(class_name, mode)
    final_size = min(30, deck_size) if mode == 'underground' and len(deck) >= 30 else deck_size
    sources = {card_id for card_id, card in cards.items() if excavates(card)}
    excavators = sum(card_id in sources for card_id in deck)
    treasure_draws = min(deck_size, 16)
    results = []

    for offer_index, offered_cards in enumerate(offers):
        if isinstance(offered_cards, (str, bytes)):
            raise ValueError("每个选项应为卡牌 ID 列表。")
        offer = tuple(map(str, offered_cards))
        after = deck + offer
        if not offer or len(after) > deck_size:
            raise ValueError("选项不能为空或使牌组超出容量。")
        details = [_card_quality(card_id, cards, relevant_stats, win_baseline) for card_id in offer]
        base_score = sum(detail["base_score"] for detail in details) / len(details)
        coverage = sum(detail["has_evidence"] for detail in details) / len(details)
        synergies = _synergies(offer, deck, after, active_rules, deck_size)
        strongest = synergies[0]["index"] if synergies else 0.0
        synergy_index = min(100.0, strongest + 0.35 * sum(item["index"] for item in synergies[1:]))
        synergy_bonus = min(12.0, 0.65 * synergy_index)
        curve_bonus, curve_notes = _curve_bonus(offer, deck, cards, final_size, reference)
        mechanic_bonus, mechanic_notes = _draft_mechanics(offer, cards, sources, excavators, deck_size,
                                                          treasure_draws, class_name)
        priority = base_score >= PRIORITY_QUALITY and coverage >= 0.5 and any(
            item["win_condition"] and item["index"] >= PRIORITY_INDEX
            and item["probability"] >= PRIORITY_PROBABILITY
            and item["confidence"] >= PRIORITY_CONFIDENCE for item in synergies
        )
        for detail in details:
            detail["base_score"] = round(detail["base_score"], 2)
        results.append({
            "offer_index": offer_index,
            "ids": list(offer),
            "score": round(_clip(base_score + synergy_bonus + curve_bonus + mechanic_bonus), 2),
            "base_score": round(base_score, 2),
            "synergy_bonus": round(synergy_bonus, 2),
            "synergy_index": round(synergy_index, 2),
            "curve_bonus": round(curve_bonus, 2),
            "curve_notes": curve_notes,
            "mechanic_bonus": round(mechanic_bonus, 2),
            "mechanic_notes": mechanic_notes,
            "priority": priority,
            "coverage": coverage,
            "cards": details,
            "synergies": synergies,
        })
    return sorted(results, key=lambda row: (-row["score"], -row["coverage"], row["offer_index"]))
