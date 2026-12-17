"""Turn the confirmed draft's evidence into a short Chinese play guide."""

from collections import defaultdict
import re


_DRAW = re.compile(r"抽(?:取)?(?:\d+|[一二两三四五六七八九十]+|等量的)张")
_OPPONENT_ACQUIRES = re.compile(r"(?:对手|敌方英雄)(?:也|会)?(?:抽|获取|获得)")
_CARD_GAIN = re.compile(r"(?:获取|获得)(?:\d+|[一二两三四五六七八九十]+)张")
_DAMAGE = re.compile(r"造成(?:\s|[$#])*(?:\d+|[XＸx一二两三四五六七八九十]+|等同|等于|相当于)[^。；，]{0,25}伤害")
_REMOVAL_EFFECT = re.compile(r"消灭|变形|移回[^。；，]{0,8}手牌")
_MINION_TARGET = re.compile(r"敌方随从|所有随从|其他随从|一个随从|某个随从|任意随从|随机随从|敌人")
_AREA_TARGET = re.compile(r"(?:所有(?:其他)?|全部(?:其他)?|每个)(?:敌方|其他|战场上的)?(?:随从|敌人|角色)")
_SUMMON = re.compile(r"(?:^|[。；：，])(?:随机)?召唤(?:\d+|[一二两三四五六七八九十]+|等量|一枚)")
_BUFF = re.compile(r"(?:随从|野兽|机械|亡灵|海盗|图腾|鱼人)[^。；，]{0,24}(?:获得\s*[+＋]|属性值翻倍|攻击力翻倍)")


def _roles(card):
    tags = set(card.get("mechanics") or ()) | set(card.get("tags") or ())
    card_type = card.get("type")
    text = str(card.get("text") or "")
    clauses = re.split(r"[。；，]", text)
    sweep = False
    targeted = False
    for clause in clauses:
        damage = _DAMAGE.search(clause)
        hostile = _MINION_TARGET.search(clause)
        own_target = any(word in clause for word in ("你的英雄", "友方随从", "敌方英雄")) and not hostile
        targeted = targeted or bool(hostile and (_REMOVAL_EFFECT.search(clause) or damage))
        targeted = targeted or bool(damage and not own_target and (card_type == "SPELL" or "BATTLECRY" in tags))
        sweep = sweep or bool(_AREA_TARGET.search(clause) and "随机分配" not in clause
                              and (damage or _REMOVAL_EFFECT.search(clause)))
    resource = "DISCOVER" in tags or any(
        ("置入你的手牌" in clause or ((_CARD_GAIN.search(clause) or _DRAW.search(clause))
                                    and not _OPPONENT_ACQUIRES.search(clause)))
        for clause in clauses
    )
    board = ((card_type == "MINION" and not text.startswith("休眠"))
             or (card_type in {"SPELL", "LOCATION"} and bool(_SUMMON.search(text))))
    tempo = "RUSH" in tags or card_type == "WEAPON"
    buffs = any(_BUFF.search(clause) and "敌方随从" not in clause for clause in clauses)
    return board, bool(resource), targeted, sweep, tempo, buffs


def _example(rows, limit=2):
    return "、".join(row["name"] for row in rows[:limit])


def _links(active_rules, rows, copies):
    candidates = []
    for rule, anchors, partners, value, _, confidence, _, minimum in active_rules.values():
        partners_total = sum(copies[card_id] for card_id in partners)
        for row in rows:
            card_id = row["id"]
            if card_id not in anchors:
                continue
            available = partners_total - (card_id in partners)
            if available < minimum or confidence < .65:
                continue
            candidates.append({
                "name": row["name"], "id": card_id, "partners": available, "min_partners": minimum,
                "win_condition": bool(rule.get("win_condition")), "label": rule.get("label") or rule["key"],
                "priority": value * confidence, "cards": [partner for partner in rows
                    if partner["id"] in partners and (partner["id"] != card_id or copies[card_id] > 1)],
            })
    return sorted(candidates, key=lambda row: (-int(row["win_condition"]), -row["priority"], -row["partners"], row["id"]))


def analyze_deck(rows, catalog, copies, active_rules, *, expected_count=None):
    """Analyze only confirmed cards, aggregating evidence by physical copies."""
    observed = defaultdict(list)
    known_count = 0
    for row in rows:
        card = catalog.get(row["id"])
        if not card:
            continue
        known_count += row["count"]
        board, resource, removal, sweep, tempo, buffs = _roles(card)
        cost = row["cost"]
        if cost is not None:
            if board and cost <= 3:
                observed["early_board"].append(row)
            if board and 4 <= cost <= 6:
                observed["mid_board"].append(row)
            if cost >= 7:
                observed["top_end"].append(row)
        for key, applies in (("resources", resource), ("removal", removal or sweep), ("sweep", sweep),
                             ("tempo", tempo), ("buffs", buffs)):
            if applies:
                observed[key].append(row)

    signals = {key: {"count": sum(row["count"] for row in observed[key]), "cards": observed[key]}
               for key in ("early_board", "mid_board", "top_end", "resources", "removal", "sweep", "tempo", "buffs")}
    total = sum(copies.values())
    synergies = _links(active_rules, rows, copies)
    if not known_count:
        return {"text": "识别到已确认卡牌后，会按费用曲线、站场、解牌、补牌与联动生成打法。",
                "style": "等待牌组", "stage": "等待识别", "source": "离线规则分析", "signals": signals,
                "known_count": known_count, "synergies": synergies}

    early = signals["early_board"]["count"]
    mid = signals["mid_board"]["count"]
    heavy = signals["top_end"]["count"]
    removal = signals["removal"]["count"]
    resources = signals["resources"]["count"]
    style = "均衡过渡"
    if synergies and synergies[0]["win_condition"]:
        style = "联动续航" if resources >= 2 else "联动站场"
    elif early >= known_count * .40 and heavy <= known_count * .20:
        style = "低费节奏"
    elif heavy >= known_count * .25 and (removal >= 2 or resources >= 2):
        style = "控场后期" if removal >= 2 else "后期资源"
    elif early + mid >= known_count * .55:
        style = "中速站场"
    elif removal >= known_count * .20 and resources >= 2:
        style = "控场资源"

    missing = max(total - known_count, (expected_count or 0) - known_count)
    stage = "选牌初期" if known_count < 8 else "选牌中途" if known_count < 18 else "已确认牌组"
    summary = (f"按已识别的 {known_count} 张，当前暂偏{style}。"
               f"其中 0–3 费站场牌 {early} 张，4–6 费站场牌 {mid} 张，7 费以上 {heavy} 张。")
    if known_count < 8:
        summary += "选牌还早，当前方向只是雏形。"
    if missing > 0:
        summary += f"另有 {missing} 张已选牌尚未识别，打法随补全更新。"

    if observed["early_board"]:
        opening = f"起手优先找{_example(observed['early_board'])}，先按费站场。"
    else:
        opening = "后续选牌先补能立即站场的低费牌，对局起手优先找低费可用牌。"

    if observed["sweep"]:
        middle = f"对手铺开时用{_example(observed['sweep'], 1)}回场。"
    elif observed["removal"]:
        middle = f"把{_example(observed['removal'], 1)}留给妨碍站场的关键随从。"
    elif observed["tempo"]:
        middle = f"用{_example(observed['tempo'], 1)}换掉对手核心随从，保住己方场面。"
    elif observed["buffs"]:
        middle = f"有合适的增益目标后再用{_example(observed['buffs'], 1)}，把场面转成持续压力。"
    else:
        middle = "中段靠随从交换争取主动，后续选牌可补直接解场。"
    if observed["resources"]:
        middle += f"场面安全后用{_example(observed['resources'], 1)}补牌。"

    finish = ""
    if synergies:
        link = synergies[0]
        effect = link["label"].partition("：")[2].rstrip("。")
        finish = f"{link['name']}有 {link['partners']} 张已确认的联动牌，包括{_example(link['cards'])}。"
        if effect:
            finish += f"使用时注意{effect}。"
    elif heavy and style in {"控场后期", "后期资源"}:
        finish = f"手里的{_example(observed['top_end'], 1)}留作中后段资源或威胁。"
    elif not resources and known_count >= 8:
        finish = "若后续仍缺补牌，铺场时注意保留下一波手牌。"
    return {"text": summary + opening + middle + finish, "style": style, "stage": stage,
            "source": "离线规则分析", "signals": signals, "known_count": known_count, "synergies": synergies}
