"""Rank redraft cuts, keeping the actual plan separate from extra alternatives."""

from collections import Counter
from functools import lru_cache
from math import ceil
from statistics import median

from arena_deck_strategy import _roles
from scoring import MODE_NAMES, _active_rules, _card_quality, _class_name, _context_stats, _joint_probability, _mode_name


_SEARCH_WIDTH = 24
_SHORTLIST = 5
_ROLE_KEYS = ("early_two", "early_three", "midrange", "heavy", "removal", "sweeps", "resources")


def _card_roles(card):
    cost = card.get("cost")
    cost = cost if type(cost) is int and cost >= 0 else None
    board, resources, removal, sweep, _, _ = _roles(card)
    return (
        board and cost is not None and cost <= 2,
        board and cost is not None and cost <= 3,
        board and cost is not None and 4 <= cost <= 6,
        cost is not None and cost >= 7,
        removal or sweep, sweep, resources,
    )


def _thresholds(target, roles):
    return (
        ceil(target * .16), ceil(target * .29), ceil(target * .15),
        ceil(target * (.24 if roles[4] >= 4 and roles[6] >= 3 else .20)),
        ceil(target * .09), int(bool(roles[5])), ceil(target * .07),
    )


def _shape_penalty(roles, thresholds):
    low, early, mid, heavy, answers, sweeps, resources = roles
    t_low, t_early, t_mid, t_heavy, t_answers, t_sweeps, t_resources = thresholds
    return (3.0 * max(0, t_low - low) ** 2 + 2.0 * max(0, t_early - early) ** 2
            + 1.1 * max(0, t_mid - mid) ** 2 + 1.7 * max(0, heavy - t_heavy) ** 2
            + 2.8 * max(0, t_answers - answers) ** 2 + 9.0 * max(0, t_sweeps - sweeps)
            + 2.0 * max(0, t_resources - resources) ** 2)


def _sum_roles(counts, flags):
    return tuple(sum(quantity for quantity, includes in zip(counts, role) if includes) for role in flags)


@lru_cache(maxsize=32768)
def _probability(anchor, partner, both, size, draws, minimum):
    # Compress a rule's physical cards to three disjoint categories. The
    # common draft model still handles overlap and drawing without replacement.
    if anchor + both == 0 or partner + both < minimum or anchor + partner + both <= minimum:
        return 0.0
    deck = (1,) * anchor + (2,) * partner + (3,) * both
    return _joint_probability(deck, {1, 3}, {2, 3}, size, draws, minimum)


def _rule_signals(ids, rules, initial_counts):
    for rule, anchors, partners, value, cost, confidence, draws, minimum in rules.values():
        role_indices = tuple(tuple(index for index, card_id in enumerate(ids)
                                   if (card_id in anchors) + 2 * (card_id in partners) == role)
                             for role in (1, 2, 3))
        initial_roles = [sum(initial_counts[index] for index in indexes) for indexes in role_indices]
        if _probability(*initial_roles, sum(initial_counts), draws, minimum):
            yield (rule.get("label") or rule["key"], role_indices,
                   value * confidence / (1 + cost / 4), draws, minimum, bool(rule.get("win_condition")))


def _synergy_scores(counts, active, size):
    scores = []
    for _, indices, payoff, draws, minimum, close in active:
        matching = [sum(counts[index] for index in group) for group in indices]
        probability = _probability(*matching, size, draws, minimum)
        # Closing packages get an extra retention benefit when enough distinct
        # copies remain for the combination to exist at all.
        scores.append(payoff * (1.20 * probability + (.16 if close else .05)) if probability else 0.0)
    return tuple(scores)


def _discount_overlap(scores):
    strongest = max(scores, default=0)
    return strongest + .35 * (sum(scores) - strongest)


def _one_less(counts, index):
    return (*counts[:index], counts[index] - 1, *counts[index + 1:])


def _cut_reasons(detail, anchor, curve_change, before, after, card_role, rules, synergy_delta):
    reasons = []
    if detail["has_evidence"]:
        score = detail["base_score"]
        relative = "，低于本套牌中位" if score <= anchor - 4 else ""
        reasons.append(f"单卡综合分 {score:.1f}{relative}")
    else:
        reasons.append("当前职业与模式的单卡数据不足，优先参考构筑结构")
    if card_role[3] and before[3] > after[3] and curve_change < -.15:
        reasons.append(f"减少高费拥堵，7 费以上由 {before[3]} 张降到 {after[3]} 张")
    elif not card_role[0] and before[0] == after[0] and before[0]:
        reasons.append(f"保留现有 {before[0]} 张 0–2 费站场牌")
    elif card_role[1] and after[1] >= 1:
        reasons.append(f"删去一张低费站场牌后仍有 {after[1]} 张")
    if synergy_delta > .4 and rules:
        reasons.append(f"涉及{rules[0].split('：', 1)[0]}，已计入联动损失")
    elif rules:
        reasons.append(f"保留{rules[0].split('：', 1)[0]}的主要联动")
    if card_role[4] and after[4]:
        reasons.append(f"保留 {after[4]} 张可解场牌")
    return reasons[:3]


def _group_cuts(rows):
    grouped = {}
    for row in rows:
        card_id = row["id"]
        if card_id in grouped:
            grouped[card_id]["count"] += 1
            grouped[card_id]["steps"].append(row["step"])
        else:
            grouped[card_id] = {**row, "steps": [row["step"]]}
    return list(grouped.values())


def recommend_cuts(deck, cards, stats, rules, *, class_name, mode="underground", target=30, current_count=None):
    """Rank known copies. Only propose a final deck when all copies are known."""
    deck = tuple(map(str, deck))
    size = len(deck)
    if current_count is None:
        current_count = size
    if (type(target) is not int or not 1 <= target <= 60
            or type(current_count) is not int or not size <= current_count <= 60):
        raise ValueError("牌组与目标张数应在 1 到 60 之间。")
    partial = size < current_count
    mode = _mode_name(mode)
    if mode not in MODE_NAMES:
        raise ValueError("请选择可用的竞技场模式。")
    class_name = _class_name(class_name)
    copies = Counter(deck)
    ids = tuple(sorted(copies))
    cut_count = max(0, current_count - target)
    catalog = {str(card["id"]): card for card in cards if str(card["id"]) in copies}
    relevant, baseline = _context_stats(stats or (), class_name, mode)
    details = [_card_quality(card_id, catalog, relevant, baseline) for card_id in ids]
    covered = sum(copies[row["id"]] for row in details if row["has_evidence"])
    known = sum(copies[card_id] for card_id in catalog)
    limited = partial or covered < size * .70 or known < size or not class_name
    base_result = {"current_count": current_count, "target_count": target, "cut_count": cut_count,
                   "partial": partial, "candidates": [], "candidate_groups": [],
                   "recommendations": [], "groups": [], "remaining_deck": list(deck),
                   "coverage": covered / size if size else 0.0, "known_count": known}
    if not cut_count:
        return {**base_result, "status": "no_cuts", "notes": "目前无需删牌。"}
    if not known and not covered:
        return {**base_result, "status": "limited_data", "notes": "尚无可核对的卡牌信息，补全牌组后再给出删牌建议。"}

    initial = tuple(copies[card_id] for card_id in ids)
    known_scores = [row["base_score"] for row in details if row["has_evidence"] for _ in range(copies[row["id"]])]
    median_score = median(known_scores) if known_scores else 55.0
    strengths = [row["base_score"] if row["has_evidence"] else min(100.0, max(55.0, median_score + 4.0)) for row in details]
    card_roles = [_card_roles(catalog.get(card_id, {})) for card_id in ids]
    role_flags = tuple(zip(*card_roles))
    initial_roles = _sum_roles(initial, role_flags)
    thresholds = _thresholds(min(target, size), initial_roles)
    rules_by_card = _active_rules(rules or (), catalog, class_name, mode)
    active = tuple(_rule_signals(ids, rules_by_card, initial))

    @lru_cache(maxsize=8192)
    def evaluate(counts):
        remaining_roles = _sum_roles(counts, role_flags)
        penalty = _shape_penalty(remaining_roles, thresholds)
        rule_scores = _synergy_scores(counts, active, sum(counts))
        retained = sum(quality * n for quality, n in zip(strengths, counts))
        objective = penalty - retained - _discount_overlap(rule_scores)
        return objective, remaining_roles, penalty, rule_scores

    plan_size = 0 if partial else cut_count
    beam = [initial]
    for _ in range(plan_size):
        candidates = {_one_less(counts, index) for counts in beam for index, count in enumerate(counts) if count}
        beam = sorted(candidates, key=lambda counts: (round(evaluate(counts)[0], 8), counts))[:_SEARCH_WIDTH]

    final = beam[0]
    reductions = [have - keep for have, keep in zip(initial, final)]
    current = initial
    rows = []
    for step in range(1, max(plan_size, min(size, _SHORTLIST)) + 1):
        # Keep the real cuts first. Rank extra choices against the current
        # deck, without assuming a player will go below the target size.
        if step == plan_size + 1:
            current = initial
            reductions = list(final)
        index = min((index for index, count in enumerate(reductions) if count),
                    key=lambda index: (round(evaluate(_one_less(current, index))[0], 8), ids[index]))
        updated = _one_less(current, index)
        before, before_roles, before_shape, before_links = evaluate(current)
        after, after_roles, after_shape, after_links = evaluate(updated)
        synergy_delta = _discount_overlap(before_links) - _discount_overlap(after_links)
        curve_change = after_shape - before_shape
        ranked_rules = sorted(range(len(active)), key=lambda i: (-(before_links[i] - after_links[i]), -after_links[i]))
        link_labels = [active[i][0] for i in ranked_rules if max(before_links[i], after_links[i]) >= 3]
        detail = details[index]
        card_id = ids[index]
        reasons = _cut_reasons(detail, median_score, curve_change, before_roles, after_roles,
                               card_roles[index], link_labels, synergy_delta)
        row = {"id": card_id, "name": detail["name"], "cost": catalog.get(card_id, {}).get("cost"),
               "count": 1, "step": step, "loss": round(after - before, 2),
               "quality": round(detail["base_score"], 2) if detail["has_evidence"] else None,
               "synergy_loss": round(synergy_delta, 2), "curve_loss": round(curve_change, 2),
               "has_evidence": detail["has_evidence"], "reasons": reasons, "reason": "；".join(reasons)}
        rows.append(row)
        reductions[index] -= 1
        if step <= plan_size:
            current = updated

    notes = "按单卡统计、费用曲线及已核对联动综合估分。手动删牌或撤回后按当前牌组重算。"
    if partial:
        notes = f"已核对 {size}/{current_count} 张，仅对确认仍在套牌中的牌排序。"
    if covered < size:
        notes += f" {covered}/{size} 张有可用单卡数据，其余按牌组结构估算。"
    plan, shortlist = rows[:plan_size], rows[:_SHORTLIST]
    remaining = list(deck)
    for row in plan:
        remaining.remove(row["id"])
    return {**base_result, "status": "limited_data" if limited else "ready", "recommendations": plan,
            "groups": _group_cuts(plan), "remaining_deck": remaining, "notes": notes,
            "candidates": shortlist, "candidate_groups": _group_cuts(shortlist),
            "before_roles": dict(zip(_ROLE_KEYS, initial_roles)),
            "after_roles": dict(zip(_ROLE_KEYS, evaluate(final)[1]))}
