"""Opening draft choices, with observed rates kept separate from estimates."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from math import comb, isfinite

from arena_deck_model import TYPE_LABELS, make_deck_model


MAX_SAMPLE_AGE = 14
MIN_HERO_DRAFTS = 100
MIN_CARD_GAMES = 100
MIN_GROUP_GAMES = 30
MODE_LABELS = {"arena": "普通竞技场", "underground": "地下竞技场"}
REGION_LABELS = {"GLOBAL": "全球样本", "CN": "国服样本", "EU": "欧服样本", "US": "美服样本"}
POOL_STATUSES = frozenset({"rotation_candidate", "tier_listed", "observed"})
CLASS_LABELS = {
    "DEATHKNIGHT": "死亡骑士", "DEMONHUNTER": "恶魔猎手", "DRUID": "德鲁伊", "HUNTER": "猎人",
    "MAGE": "法师", "PALADIN": "圣骑士", "PRIEST": "牧师", "ROGUE": "潜行者", "SHAMAN": "萨满祭司",
    "WARLOCK": "术士", "WARRIOR": "战士",
}
CLASS_BY_LABEL = {name: key for key, name in CLASS_LABELS.items()}
CLASS_GUIDES = {
    "DEATHKNIGHT": ("用解牌、吸血和尸体资源打长局", "用低费随从、亡语和衍生物站场", "亡语、亡灵和尸体消耗联动",
                    "符文限制后续可选牌，缺铺场时尸体收益偏低"),
    "DEMONHUNTER": ("英雄攻击与突袭争夺先手交换", "低费随从和突袭适合快速抢场", "流放、英雄攻击与随从死亡联动",
                     "用脸解场会消耗生命，节奏中断后更难返场"),
    "DRUID": ("优先用随从交换，利用跳费或护甲拉长回合", "衍生物铺场或提前落下高费威胁", "群体增益、野兽与高费曲线",
              "遇到大随从或大面积铺场时，硬解及清场通常较少"),
    "HUNTER": ("用低费法术、武器和突袭换掉关键随从", "野兽与亡语随从持续给场面压力", "野兽增益、亡语与英雄技能补伤害",
               "应对大型场面的群解和持续回复通常有限"),
    "MAGE": ("用直伤、变形和清场控制场面", "以法术衍生物和中费随从补场", "法强、元素和法术生成提高资源或伤害",
             "前期生物密度低时容易被抢场，解牌过多可能缺收尾"),
    "PALADIN": ("靠圣盾、武器和小随从高效交换", "英雄技能和衍生物适合铺场", "手牌或场面增益、圣盾与报告兵联动",
                "空场时增益兑现慢，连续清场容易耗尽威胁"),
    "PRIEST": ("单解、群解和治疗适合拖入资源战", "靠能存活的随从、复生和衍生资源维持场面", "生命值增益、复生、亡语和资源生成",
               "前期曲线易偏慢，缺稳定的场外伤害收尾时更依赖站场"),
    "ROGUE": ("用节奏解、回手和武器制造费用差", "低费随从与连击回合抢占场面", "连击、偷取资源和低费法术联动",
              "回复与群解通常少，连击或资源依赖手牌顺序"),
    "SHAMAN": ("用群伤、变形与直接伤害处理场面", "图腾和小随从铺场，元素衔接中段", "过载交换费用节奏，图腾和元素有增益",
               "过载会压缩下回合用费，元素衔接失败时部分牌降质"),
    "WARLOCK": ("借解牌和生命资源打持久战", "低费随从和恶魔可以快速铺开", "自伤、牺牲、恶魔联动，英雄技能补手牌",
                "抽牌和部分解牌消耗生命，面对快攻需要补回复"),
    "WARRIOR": ("武器、护甲和范围伤害有效逆转交换", "靠高质量中费随从与突袭建立场面", "护甲、受伤随从与武器相关收益",
                "太多解牌和护甲会造成主动场面或补牌不足"),
}


def _class_key(value):
    text = str(value or "").strip()
    return CLASS_BY_LABEL.get(text, text.upper().replace("_", "").replace(" ", ""))


def _numeric(value, low=0.0, high=1.0):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and low <= value <= high


def _calendar_day(value):
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _source_context(repository, opening_stats, mode, today):
    opening = repository if opening_stats is None else opening_stats
    metadata = repository.get("metadata", {})
    source_meta = opening.get("metadata", {})
    patch = str(metadata.get("patch") or source_meta.get("patch") or "")
    sources = {**metadata.get("sources", {}), **source_meta.get("sources", {})}
    now = today or datetime.now(timezone(timedelta(hours=8))).date()
    return opening, (patch, sources, mode, now, bool(metadata.get("pool_review_due")),
                     metadata.get("stats_refresh_failed") or ())


def _valid_measurement(row, context, *, default_patch="", allow_missing=False, opening=False):
    patch, sources, mode, today, stale_pool, failed = context
    source = row.get("source") or ""
    metadata = sources.get(source, {})
    observation = _calendar_day(row.get("observed_date") or metadata.get("date"))
    rate = row.get("win_rate")
    if not _numeric(rate):
        if not allow_missing:
            return None
        rate = None
    if (row.get("mode") != mode or not source or not observation or observation > today
            or row.get("window_contains_previous_patch") or metadata.get("status") in {"unavailable", "mixed_patch"}):
        return None
    source_patch = str(row.get("patch") or default_patch)
    different = bool(patch and source_patch != patch) or bool(row.get("previous_season"))
    expired = (today - observation).days > MAX_SAMPLE_AGE or metadata.get("status") == "stale"
    # Only the explicit, checked opening snapshots may supply an older reference.
    # Do not relax validation of user imports or of the separate Top 3 card samples.
    snapshot = opening and row.get("opening_snapshot") is True
    if (different or stale_pool or expired) and not snapshot:
        return None
    reference = ""
    if snapshot:
        if different or stale_pool:
            reference = "旧版" if different else "卡池待核"
        elif expired:
            reference = "过期"
        elif source in failed:
            reference = "缓存"
        elif observation < today:
            reference = "历史"
    samples = row.get("sample_size")
    samples = samples if type(samples) is int and samples > 0 else None
    region = str(row.get("region") or metadata.get("region") or "").upper()
    window_days = row.get("window_days") or metadata.get("window_days")
    scope = row.get("scope") or metadata.get("scope") or " · ".join(filter(None, (
        MODE_LABELS.get(mode), REGION_LABELS.get(region, region),
        f"近 {window_days} 天" if type(window_days) is int and window_days > 0 else None,
    )))
    return {
        "win_rate": rate, "sample_size": samples,
        "pick_rate": row["pick_rate"] if _numeric(row.get("pick_rate")) else None,
        "sample_unit": row.get("sample_unit") or metadata.get("sample_unit") or "",
        "source": source, "source_label": row.get("source_label") or metadata.get("label") or source,
        "source_url": row.get("source_url") or metadata.get("url") or "",
        "scope": scope, "region": region, "observed_date": observation.isoformat(), "patch": source_patch,
        "reference": reference,
    }


def _win_label(measurement, minimum, metric):
    if not measurement:
        return "missing", f"暂无可用{metric}"
    if measurement.get("reference"):
        return "historical", f"{metric} · {measurement['reference']}参考"
    count = measurement.get("sample_size")
    if count is None:
        return "unreported_sample", f"{metric} · 样本量未公开"
    if count < minimum:
        return "small_sample", f"{metric} · 小样本"
    return "measured", metric


def _primary_measurement(matches):
    return max(matches, key=lambda row: (row["observed_date"], row["win_rate"] is not None,
                                         row["sample_size"] or 0), default=None)


def _win_ranks(rows):
    counts = Counter(row["win_rate"] for row in rows if row and row.get("win_rate") is not None)
    ranks = {}
    rank = 1
    for rate in sorted(counts, reverse=True):
        ranks[rate] = (rank, counts[rate] > 1)
        rank += counts[rate]
    return ranks


def _recommend(rows):
    ranks = _win_ranks(rows)
    for row in rows:
        row["rank"], row["rank_tied"] = ranks.get(row["win_rate"], (None, False))
        row["recommended"] = row["rank"] == 1 and not row["rank_tied"]
    return rows


def _hero_rating(rank, top_supported):
    if rank is None:
        return None
    if top_supported:
        return "S"
    return "A" if rank <= 4 else "B" if rank <= 8 else "C"


def _run_metrics(row, mode):
    """Keep actual run outcomes when available, estimate only absent fields."""
    win_cap, loss_cap = (12, 3) if mode == "underground" else (5, 2)
    average, twelve = row.get("average_wins"), row.get("twelve_win_rate")
    missing_average = not _numeric(average, high=win_cap)
    missing_twelve = win_cap == 12 and not _numeric(twelve)
    if missing_average or missing_twelve:
        p = row["win_rate"]
        # Reaching k wins requires k-1 wins and fewer than loss_cap losses before
        # the final win. Sum these survival probabilities for E[capped wins].
        reach = [sum(comb(k + losses - 1, losses) * p**k * (1 - p)**losses
                     for losses in range(loss_cap)) for k in range(1, win_cap + 1)]
        if missing_average:
            average = sum(reach)
        if missing_twelve:
            twelve = reach[-1]
    return {"average_wins": average, "average_wins_estimated": missing_average,
            "twelve_win_rate": twelve if win_cap == 12 else None, "twelve_win_rate_estimated": missing_twelve,
            "win_cap": win_cap, "loss_cap": loss_cap}


def _top_cards(card_lookup, stats, class_name, context):
    by_name = {}
    for row in stats:
        card = card_lookup.get(row.get("id"))
        if (not card or _class_key(row.get("class_name")) != class_name or row.get("package_only")
                or card.get("pool_status") not in POOL_STATUSES
                or class_name not in {_class_key(value) for value in card.get("classes") or ()}):
            continue
        measured = _valid_measurement(row, context)
        if not measured or (measured["sample_size"] or 0) < MIN_CARD_GAMES:
            continue
        name = card.get("name") or card.get("name_en") or card["id"]
        card_row = {**measured, "id": card["id"], "name": name, "quality": "measured",
                    "sample_unit": measured["sample_unit"] or "局",
                    "stat_label": "含该牌套牌胜率"}
        old = by_name.get(name)
        if old is None or (measured["observed_date"], measured["sample_size"]) > (old["observed_date"], old["sample_size"]):
            by_name[name] = card_row
    return sorted(by_name.values(), key=lambda row: (-row["win_rate"], -row["sample_size"], row["id"]))[:3]


def hero_recommendations(classes, repository, *, mode="underground", opening_stats=None, today=None):
    """Describe offered classes and provide class-specific Top 3 for this mode."""
    opening, context = _source_context(repository, opening_stats, mode, today)
    opening_patch = opening.get("metadata", {}).get("patch", "")
    stats = repository.get("stats", ())
    catalog = {card["id"]: card for card in repository.get("cards", ())}
    measurements = defaultdict(list)
    for row in opening.get("hero_stats", ()):
        class_name = _class_key(row.get("class_name"))
        if class_name in CLASS_LABELS and (measured := _valid_measurement(
                row, context, default_patch=opening_patch, opening=True)):
            measured.update(_run_metrics(row, mode))
            measurements[class_name].append(measured)
    by_class = {class_name: _primary_measurement(values) for class_name, values in measurements.items()}
    format_ranks = _win_ranks(by_class.values())
    supported = (name for name, row in by_class.items() if (row["sample_size"] or 0) >= MIN_HERO_DRAFTS)
    winner = min(supported, key=lambda name: (-by_class[name]["win_rate"], -by_class[name]["sample_size"], name), default=None)
    rows = []
    for offer_index, value in enumerate(classes):
        class_name = _class_key(value)
        control, board, buffs, weakness = CLASS_GUIDES.get(class_name, ("", "", "", ""))
        measured = by_class.get(class_name)
        quality, label = _win_label(measured, MIN_HERO_DRAFTS, "职业实测胜率")
        format_rank, rank_tied = format_ranks[measured["win_rate"]] if measured else (None, False)
        tops = _top_cards(catalog, stats, class_name, context)
        rows.append({
            "offer_index": offer_index, "class_name": class_name, "name": CLASS_LABELS.get(class_name, str(value)),
            "control": control, "board": board, "buffs": buffs, "weakness": weakness,
            "win_rate": None, "sample_size": None, "pick_rate": None,
            "source": "", "source_label": "", "source_url": "", "scope": "",
            **(measured or {}), "quality": quality, "stat_label": label, "format": MODE_LABELS.get(mode, mode),
            "sample_unit": measured["sample_unit"] or "次选秀" if measured else "",
            "top_cards": tops, "top_cards_label": f"本职业牌 · 按含该牌套牌胜率 · 每张至少 {MIN_CARD_GAMES} 局",
            "top_cards_quality": "measured" if tops else "missing", "estimate_score": None, "estimate_label": "",
            "format_rank": format_rank, "format_rank_tied": rank_tied,
            "rating": _hero_rating(format_rank, class_name == winner), "rating_total": len(by_class),
        })
    return _recommend(rows)


def _group_measurement(offer, anchor_counts, statistics, context, class_name, default_patch):
    if not offer:
        return None, ""
    exact, anchor_only = [], []
    anchor_identities = set()
    for row in statistics:
        if _class_key(row.get("class_name")) != class_name:
            continue
        measured = _valid_measurement(row, context, default_patch=default_patch, allow_missing=True, opening=True)
        if not measured:
            continue
        ids = row.get("card_ids")
        names = tuple(ids) if isinstance(ids, (list, tuple)) and all(isinstance(card, str) and card for card in ids) else ()
        measured["package_ids"] = list(names)
        anchor = str(row.get("anchor_id") or "")
        if len(offer) > 1 and len(names) > 1 and (not anchor or anchor == names[0] == offer[0]) and Counter(offer) == Counter(names):
            exact.append(measured)
        elif len(offer) == 1 and anchor == offer[0] and measured["reference"] not in {"旧版", "卡池待核"}:
            anchor_identities.add(frozenset(Counter(names).items()))
            if len(names) > 1 and names[0] == anchor and row.get("unique_anchor") is True and anchor_counts[anchor] == 1:
                anchor_only.append(measured)
    if exact:
        return _primary_measurement(exact), "full_group"
    if anchor_only and len(anchor_identities) == 1:
        return _primary_measurement(anchor_only), "unique_anchor"
    return None, ""


def _selection_reason(offer, catalog, deck, rules, class_name, mode):
    if not offer:
        return "先核对主牌与随附牌，优先考虑能按费站场或解场的组合。"
    anchor = catalog.get(offer[0], {})
    summary = []
    if anchor:
        kind = TYPE_LABELS.get(anchor.get("type"), "卡牌")
        cost = anchor.get("cost")
        printed = " ".join(str(anchor.get("text") or "").replace("：", "，").split()).rstrip("。")
        description = f"{cost} 费{kind}" if type(cost) is int else kind
        summary.append(f"主牌是{description}" + (f"，{printed[:52]}{'…' if len(printed) > 52 else ''}。" if printed else "。"))
    if len(offer) == 1:
        if "随机" in str(anchor.get("text") or ""):
            summary.append("具体收益取决于随机结果。")
        return "".join(summary) + "随附牌尚待核对，选择前可看低费站场牌和关键联动。"

    available = tuple(catalog[card_id] for card_id in dict.fromkeys(offer) if card_id in catalog)
    if not available:
        return "已识别到组合名单，牌面信息待核对。优先看费用曲线与解场手段。"
    strategy = make_deck_model(available, offer, rules, class_name=class_name, mode=mode)["strategy"]
    signals = strategy["signals"]
    clues = [f"{signals[key]['count']} 张{label}" for key, label in (
        ("early_board", "低费站场牌"), ("removal", "解场牌"), ("resources", "补牌"), ("top_end", "高费牌"),
    ) if signals[key]["count"]]
    if len(clues) > 1:
        summary.append("已见组合包含" + "、".join(clues[:2]) + "。")
    elif clues:
        summary.append(f"已见组合包含{clues[0]}。")

    links = strategy["synergies"]
    if links and links[0]["cards"]:
        link = links[0]
        partner = link["cards"][0]["name"]
        summary.append(f"可围绕{link['name']}与{partner}的联动构筑。")
    elif signals["early_board"]["count"] and signals["removal"]["count"]:
        summary.append("可以先站场，再处理对手关键随从。")
    elif not signals["early_board"]["count"] and not any(
            catalog.get(card_id, {}).get("type") == "MINION" and catalog[card_id].get("cost") in (0, 1, 2, 3)
            for card_id in deck):
        summary.append("选择后可优先补低费站场牌。")
    elif not signals["removal"]["count"]:
        summary.append("选择后可补直接解场。")
    if "随机" in str(anchor.get("text") or ""):
        summary.append("具体收益取决于随机结果。")
    if strategy["known_count"] < len(offer):
        summary.append("部分随附牌效果待核对。")
    return "".join(summary) or "组合牌面已识别，选择时可比较前期站场、解场与补牌。"


def legendary_recommendations(offers, repository, *, class_name, mode="underground", opening_stats=None,
                              deck=(), rules=(), today=None):
    """Match complete legendary bundles, or a source-verified unique anchor."""
    opening, context = _source_context(repository, opening_stats, mode, today)
    class_name = _class_key(class_name)
    opening_patch = opening.get("metadata", {}).get("patch", "")
    offers = [(offer,) if isinstance(offer, str) else tuple(map(str, offer)) for offer in offers]
    deck = tuple(deck)
    anchor_counts = Counter(offer[0] for offer in offers if offer)
    catalog = {card["id"]: card for card in repository.get("cards", ())}
    supplemental_names = opening.get("card_names", {})

    def localized_name(card_id):
        return catalog.get(card_id, {}).get("name") or supplemental_names.get(card_id) or card_id

    rows = []
    statistics = opening.get("legendary_group_stats", ())
    for index, offer in enumerate(offers):
        matched, match_kind = _group_measurement(offer, anchor_counts, statistics, context, class_name, opening_patch)
        measured = matched if matched and matched["win_rate"] is not None else None
        quality, label = _win_label(measured, MIN_GROUP_GAMES, "传说套牌实测胜率")
        names = [localized_name(card_id) for card_id in offer]
        package_ids = matched.get("package_ids", []) if matched else []
        rows.append({
            "offer_index": index, "ids": list(offer), "name": names[0] if names else "未识别", "card_names": names,
            "win_rate": None, "sample_size": None, "pick_rate": None, "source": "", "source_label": "",
            "source_url": "", "scope": "", **(matched or {}), "quality": quality, "stat_label": label,
            "sample_unit": measured["sample_unit"] or "局" if measured and measured["sample_size"] else "",
            "package_ids": package_ids,
            "package_names": [localized_name(card_id) for card_id in package_ids],
            "match_kind": match_kind, "format": MODE_LABELS.get(mode, mode),
            "estimate_score": None, "estimate_label": "",
            "selection_reason": "" if measured else _selection_reason(package_ids or offer, catalog, deck, rules, class_name, mode),
        })
    return _recommend(rows)
