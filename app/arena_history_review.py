"""Replay saved Arena picks and summarize a run from recorded evidence."""

from collections import Counter
from math import ceil, isfinite

from arena_deck_model import make_deck_model
from arena_deck_strategy import _roles


_FORMAT = {"arena": "普通竞技场", "underground": "地下竞技场"}
_MEANINGFUL_SCORE_GAP = 5.0


def _ids(value):
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) and item for item in value):
        return tuple(value)
    return ()


def _score(value):
    return value if type(value) in {int, float} and 0 <= value <= 100 and isfinite(value) else None


def _source_label(value):
    if isinstance(value, dict):
        value = value.get("label") or value.get("source")
    return value.strip() if isinstance(value, str) else ""


def _catalog(cards):
    return cards if isinstance(cards, dict) else {card["id"]: card for card in cards}


def _name(card_id, cards):
    card = cards.get(card_id, {})
    return card.get("name") or card.get("name_en") or "未识别卡牌"


def _option(raw, cards, source):
    row = raw if isinstance(raw, dict) else {"ids": raw}
    ids = _ids(row.get("ids")) or _ids(row.get("card_id")) or _ids(row.get("id"))
    if not ids:
        return None
    names = [_name(card_id, cards) for card_id in ids]
    if len(names) == 1:
        title = names[0]
    else:
        title = f"{names[0]}套牌"
    return {"id": ids[0], "ids": list(ids), "name": title, "card_names": names,
            "score": _score(row.get("score")),
            "score_source": _source_label(row.get("score_source") or row.get("source")) or source,
            "base_score": _score(row.get("base_score")), "curve_bonus": row.get("curve_bonus"),
            "synergy_bonus": row.get("synergy_bonus"), "selected": False}


def _largest_advantage(chosen, other, cards):
    gains = []
    for signal, label in (("base_score", "基础卡质"), ("curve_bonus", "费用曲线适配"), ("synergy_bonus", "已有牌组联动")):
        before, after = chosen.get(signal), other.get(signal)
        if type(before) in {int, float} and type(after) in {int, float} and isfinite(before) and isfinite(after):
            if after - before >= .75:
                gains.append((after - before, label))
    if gains:
        return f"保存的评分拆分里，备选在{max(gains)[1]}上占优。"
    chosen_card = cards.get(chosen["id"], {})
    other_card = cards.get(other["id"], {})
    cost = other_card.get("cost")
    if len(other["ids"]) == 1 and other_card.get("type") == "MINION" and type(cost) is int and 0 <= cost <= 3:
        chosen_cost = chosen_card.get("cost")
        if chosen_card.get("type") != "MINION" or type(chosen_cost) is int and chosen_cost >= 4:
            return f"备选是 {cost} 费随从，重视起手站场时可把它列入比较。"
    return "遇到相似选牌时，结合当时的费用缺口和联动需求再比较。"


def review_pick(pick, cards, *, number=1):
    """Compare a confirmed selection only with its saved candidate frame."""
    catalog = _catalog(cards)
    selected = _ids(pick.get("selected")) or _ids(pick.get("chosen_ids")) or _ids(pick.get("card_id")) or _ids(pick.get("chosen_id"))
    first = selected[0] if selected else None
    selected_name = _name(first, catalog) if first else "选牌待核对"
    if len(selected) > 1:
        selected_name += "套牌"
    confirmed = bool(selected) and (pick.get("confirmed") if "confirmed" in pick else pick.get("verified")) is True
    source = _source_label(pick.get("score_source") or pick.get("score_context"))
    frame = pick.get("options", pick.get("offers", ())) or ()
    alternatives = [option for raw in frame if (option := _option(raw, catalog, source))] if isinstance(frame, (list, tuple)) else []
    key = Counter(selected)
    candidates = [option for option in alternatives if Counter(option["ids"]) == key]
    has_frame = confirmed and pick.get("offers_verified") is not False and len(alternatives) >= 2 and len(candidates) == 1
    result = {"number": pick.get("number") or pick.get("pick_number") or pick.get("order") or number,
              "id": first, "decision_id": pick.get("id") or pick.get("pick_id"), "at": pick.get("at"), "stage": pick.get("stage"),
              "name": selected_name, "selected": list(selected), "chosen_score": None,
              "best_card_id": None, "best_card_name": None, "score_gap": None,
              "evidence": "confirmed_only" if confirmed else "unconfirmed", "score_source": source,
              "summary": "已确认选牌，候选牌或当时评分需更多记录。" if confirmed else "该次选牌仍待日志核对。",
              "alternatives": alternatives if has_frame else [], "detail": ""}
    if not has_frame:
        return result

    chosen = candidates[0]
    chosen["selected"] = True
    result["id"], result["name"] = chosen["id"], chosen["name"]
    ranked = sorted((option for option in alternatives if option["score"] is not None), key=lambda option: -option["score"])
    result["evidence"] = "recorded_options"
    result["summary"] = "已记录实际候选牌，分数资料待补齐。"
    sources = {option["score_source"] for option in ranked if option["score_source"]}
    if chosen["score"] is None or len(ranked) < 2 or (not source and len(sources) > 1):
        return result

    best = ranked[0]
    gap = round(best["score"] - chosen["score"], 2)
    if gap < .01:
        best = chosen
    scope = "本次候选" if len(ranked) == len(alternatives) else "已留分候选"
    result.update({"evidence": "recorded_scores", "chosen_score": chosen["score"], "best_card_id": best["id"],
                   "best_card_name": best["name"], "score_gap": gap,
                   "score_source": source or next(iter(sources), "当时保存的估分 · 来源未注明")})
    if gap < .01:
        result["summary"] = f"所选{chosen['name']}达到{scope}最高记录估分 {chosen['score']:.1f}。"
    elif gap < _MEANINGFUL_SCORE_GAP:
        result["summary"] = f"所选{chosen['name']}与{best['name']}的记录估分相差 {gap:.1f} 分，差距较小。"
    else:
        result["summary"] = (f"所选{chosen['name']}记录估分 {chosen['score']:.1f}，"
                             f"{scope}的{best['name']}高 {gap:.1f} 分，适合回看当时的取舍。")
        result["detail"] = _largest_advantage(chosen, best, catalog)
    return result


def _plays(match):
    return [event for event in (match.get("plays") or ())
            if isinstance(event, dict) and event.get("side") in {"own", "opponent"}
            and isinstance(event.get("card_id"), str) and event["card_id"]]


def _early_board(card):
    cost = card.get("cost")
    return type(cost) is int and 0 <= cost <= 3 and _roles(card)[0]


def _observations(matches, catalog):
    totals = Counter()
    first_turns, early_games = 0, 0
    for match in matches:
        events = _plays(match)
        totals.update(event["side"] for event in events)
        totals["matches_with_plays"] += bool(events)
        early_own = [event for event in events if event["side"] == "own" and type(event.get("turn")) is int
                     and 1 <= event["turn"] <= 6]
        if early_own:
            first_turns += 1
            for event in early_own:
                card = catalog.get(event["card_id"], {})
                if _early_board(card):
                    early_games += 1
                    break
    return {"own_plays": totals["own"], "opponent_plays": totals["opponent"],
            "matches_with_plays": totals["matches_with_plays"], "early_own_observed_matches": first_turns,
            "early_board_observed_matches": early_games}


def _choose_deck(record, matches):
    phases = {"initial": "已记录的初始牌组", "redraft": "最近确认的重铸牌组", "match": "最近记录的对局牌组"}
    snapshots = [item for item in (record.get("deck_snapshots") or ()) if isinstance(item, dict)
                 and item.get("phase") in phases and item.get("verified") is not False and _ids(item.get("ids"))]
    if deck := _ids(record.get("final_deck")):
        phase = next((item["phase"] for item in reversed(snapshots) if Counter(item["ids"]) == Counter(deck)), None)
        return deck, phases.get(phase, "最新已确认牌组" if record.get("status") == "active" else "最终牌组")
    if snapshots:
        last = snapshots[-1]
        return _ids(last["ids"]), phases[last["phase"]]
    for match in reversed(matches):
        if match.get("deck_verified") is not False and (deck := _ids(match.get("deck"))):
            return deck, "最近记录的对局牌组"
    if record.get("deck_verified") is not False and (deck := _ids(record.get("deck"))):
        return deck, "最早已确认牌组"
    return (), ""


def _deck_recommendations(strategy, size):
    signals = strategy["signals"]
    early = signals["early_board"]["count"]
    heavy = signals["top_end"]["count"]
    answers = signals["removal"]["count"]
    resources = signals["resources"]["count"]
    tips = []
    if early < ceil(size * .28):
        tips.append(f"0–3 费站场牌有 {early} 张，再遇到相近构筑时可优先补能立即站场的 2–3 费随从。")
    if answers <= 1:
        tips.append(f"牌面可识别的解牌有 {answers} 张，后续可以优先比较能处理较大随从的单解或群解。")
    if resources < ceil(size * .08):
        tips.append(f"可识别的补牌来源有 {resources} 张，交换后手牌容易变薄，可为后期留一个过牌或发现位置。")
    if heavy > ceil(size * .22):
        tips.append(f"7 费以上有 {heavy} 张，下次费用分布相近时优先检查高费段是否挤占 4–6 费选择。")
    if strategy["synergies"]:
        link = strategy["synergies"][0]
        names = "、".join(card["name"] for card in link["cards"][:2])
        tips.append(f"{link['name']}已配到 {link['partners']} 张联动牌（如{names}），回放时可查看它们的出场次序和触发窗口。")
    if not tips and signals["early_board"]["cards"]:
        names = "、".join(card["name"] for card in signals["early_board"]["cards"][:2])
        tips.append(f"费用分布已有 {early} 张低费站场牌，回看起手能否用{names}衔接到中费威胁。")
    return tips


def _review_match(match, catalog, mode, class_name, rules):
    outcome = match.get("outcome")
    result_text = {"win": "本场获胜。", "loss": "本场落败。", "tie": "本场打平。"}
    summary = [result_text.get(outcome, "本场结束，结果待核对。")]
    turns = match.get("turns")
    if type(turns) is int and turns > 0:
        summary.append(f"日志记录到第 {turns} 个交替回合。")
    events = _plays(match)
    own = [event for event in events if event["side"] == "own"]
    opponent = [event for event in events if event["side"] == "opponent"]
    if events:
        summary.append(f"观察到我方 {len(own)} 次、对手 {len(opponent)} 次出牌。")
        if not turns:
            latest_play = max((event["turn"] for event in events if type(event.get("turn")) is int), default=0)
            if latest_play > 0:
                summary.append(f"最后一条出牌记录在第 {latest_play} 个交替回合。")
    else:
        summary.append("本场出牌记录待补齐。")

    deck = _ids(match.get("deck")) if match.get("deck_verified") is not False else ()
    known = 0
    draft_tip = None
    if deck:
        model = make_deck_model(catalog.values(), deck, rules, class_name=class_name, mode=mode, expected_count=len(deck))
        strategy = model["strategy"]
        known = strategy["known_count"]
        summary.append(f"本场已确认牌组 {len(deck)} 张。")
        if known == len(deck):
            draft_tip = next(iter(_deck_recommendations(strategy, len(deck))), None)

    early = next((event for event in own if type(event.get("turn")) is int and 1 <= event["turn"] <= 6
                  and _early_board(catalog.get(event["card_id"], {}))), None)
    recommendations = []
    if early:
        name = _name(early["card_id"], catalog)
        recommendations.append(f"第 {early['turn']} 个交替回合记录到{name}，回看当时如何从这张低费牌接到下一轮铺场或交换。")

    tool = next(((event, roles) for event in own if type(event.get("turn")) is int and event["turn"] >= 1
                 and (roles := _roles(catalog.get(event["card_id"], {}))) and (roles[2] or roles[3] or roles[1])), None)
    if tool:
        event, roles = tool
        name = _name(event["card_id"], catalog)
        if roles[2] or roles[3]:
            recommendations.append(f"第 {event['turn']} 个交替回合使用过{name}，可复查解牌目标和保留的场面资源。")
        else:
            recommendations.append(f"第 {event['turn']} 个交替回合用过{name}补充资源，回看该回合还能否兼顾站场。")

    if len(recommendations) < 2:
        threat = next((event for event in opponent if type(event.get("turn")) is int and event["turn"] >= 1
                       and catalog.get(event["card_id"], {}).get("type") == "MINION"), None)
        if threat:
            name = _name(threat["card_id"], catalog)
            recommendations.append(f"对手第 {threat['turn']} 个交替回合打出{name}，可将它作为复查前后两轮交换的定位点。")

    if draft_tip:
        recommendations.append(draft_tip)
    if not recommendations:
        recommendations.append("补齐这场的牌组或出牌记录后，可以回看费用衔接和交换时机。")
    return {"match_id": match.get("match_id"), "outcome": outcome, "summary": "".join(summary),
            "recommendations": recommendations, "coverage": {"own_plays": len(own), "opponent_plays": len(opponent),
                                                               "deck_count": len(deck), "known_count": known}}


def review_run(record, cards, stats=(), rules=()):
    """Summarize a saved run; current stats never replace historical pick scores."""
    catalog = _catalog(cards)
    matches = [match for match in (record.get("matches") or ()) if isinstance(match, dict)]
    picks = [review_pick(pick, catalog, number=i) for i, pick in enumerate(record.get("picks") or (), 1)
             if isinstance(pick, dict)]
    played = _observations(matches, catalog)
    outcomes = Counter(match.get("outcome") for match in matches)
    counts = {label: record[label] if type(record.get(label)) is int and record[label] >= 0 else outcomes[result]
              for label, result in (("wins", "win"), ("losses", "loss"), ("ties", "tie"))}
    recorded_results = sum(outcomes[value] for value in ("win", "loss", "tie"))
    declared_unknown = record.get("unknown_results")
    unknown = declared_unknown if type(declared_unknown) is int and declared_unknown >= 0 else len(matches) - recorded_results
    mode = record.get("mode") or "arena"
    class_name = record.get("class_name")
    format_name = _FORMAT.get(mode, "竞技场")
    score = f"{counts['wins']} 胜 {counts['losses']} 负" + (f" {counts['ties']} 平" if counts["ties"] else "")
    explicit_results = any(type(record.get(key)) is int for key in ("wins", "losses", "ties"))
    summary = [f"本轮{format_name}已记录 {score}。" if recorded_results or explicit_results else f"本轮{format_name}的战绩待核对。"]
    if unknown:
        summary.append(f"另有 {unknown} 场结果待核对。")
    if played["matches_with_plays"]:
        summary.append(f"{played['matches_with_plays']} 场日志记录了我方 {played['own_plays']} 次、对手 {played['opponent_plays']} 次出牌。")

    deck, deck_source = _choose_deck(record, matches)
    deck_profile = {"source": deck_source, "deck_count": len(deck), "known_count": 0, "curve_exact": [], "traits": [],
                    "style": "", "summary": ""}
    recommendations = []
    reviewable = [pick for pick in picks if pick["evidence"] == "recorded_scores"]
    gaps = [pick for pick in reviewable if pick["score_gap"] >= _MEANINGFUL_SCORE_GAP]
    if gaps:
        candidate = max(gaps, key=lambda pick: pick["score_gap"])
        recommendations.append(f"优先回看第 {candidate['number']} 手。{candidate['summary']}{candidate['detail']}")
    if deck:
        model = make_deck_model(catalog.values(), deck, rules, class_name=class_name,
                                mode=mode, expected_count=len(deck))
        strategy = model["strategy"]
        known = strategy["known_count"]
        summary.append(f"{deck_source} {len(deck)} 张" + (f"，本地已核对其中 {known} 张。" if known < len(deck) else "。"))
        deck_profile.update({"known_count": known, "curve_exact": [{"cost": row["cost"], "count": row["count"]}
                                                                 for row in model["curve_exact"]],
                             "traits": model.get("traits", []), "style": strategy["style"], "summary": strategy["text"],
                             "signals": {key: value["count"] for key, value in strategy["signals"].items()}})
        if known and known == len(deck):
            recommendations.extend(_deck_recommendations(strategy, len(deck)))
        elif known:
            recommendations.append("先补齐缺失牌名，再对费用与功能密度下结论。")
    if played["early_own_observed_matches"]:
        present = played["early_board_observed_matches"]
        observed = played["early_own_observed_matches"]
        recommendations.append(f"有前 6 个交替回合我方出牌日志的 {observed} 场中，{present} 场记录到低费站场牌。可对照起手与前期交换。")
    if not reviewable:
        summary.append("历史候选和评分记录有限，本次按已确认牌组和实战日志回顾。" if deck else "历史选牌证据待补齐。")
        if not deck:
            recommendations.append("补齐历史候选牌或已确认牌组，可以进一步分析选牌与打法。")

    match_reviews = [_review_match(match, catalog, mode, class_name, rules) for match in matches
                     if match.get("outcome") in {"win", "loss", "tie"} or match.get("ended_at")]
    return {"summary": "".join(summary), "recommendations": recommendations[:5], "pick_reviews": picks,
            "match_reviews": match_reviews,
            "coverage": {"matches": len(matches), "confirmed_results": recorded_results, "unknown_results": unknown,
                         "confirmed_picks": sum(review["evidence"] != "unconfirmed" for review in picks),
                         "scored_picks": len(reviewable), **played},
            "deck_profile": deck_profile}
