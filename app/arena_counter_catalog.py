"""Offline, versioned-by-source counter rules, separate from draft scores.

Regenerate with python arena_counter_catalog.py path/to/cards-zhCN-all.json.
Only the generator needs the original data. Tags in card descriptions are
rendering hints, not evidence of progress. Native rules require a game signal.
"""

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

from arena_battle_catalog import PLAYABLE_TYPES


DATA = Path(__file__).resolve().parent / "data"
RULES = DATA / "counter-rules.json"
FEATURES = DATA / "counter-features.json.gz"


@lru_cache(maxsize=1)
def counter_rules():
    try:
        return json.loads(RULES.read_bytes())
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=1)
def card_features():
    try:
        with gzip.open(FEATURES, "rt", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, EOFError, ValueError):
        return {}


def play_history_progress(rule, plays, current_turn):
    """Special counters for local play records, never reveals or mere summons."""
    metric = rule["metric"]
    if metric == "rafaams":
        return len({p.card_id for p in plays if p.card_id in rule["members"]})
    if metric == "si7":
        cards = card_features()
        return sum(cards.get(p.card_id, {}).get("name", "").startswith("军情七处") for p in plays)
    if metric == "elemental_streak":
        cards = card_features()
        if not current_turn:
            return None
        turns = set()
        for p in plays:
            features = cards.get(p.card_id, {})
            if features.get("type") != "MINION" or not {"ELEMENTAL", "ALL"}.intersection(features["race"]):
                continue
            if not p.turn:
                return None
            if p.turn <= current_turn:
                turns.add(p.turn)
        # The log counts both players' turns. Before playing another elemental,
        # the streak from our last turn is still available for this turn.
        end = max(turns, default=0)
        if current_turn - end > 2:
            return 0
        length = 0
        while end in turns:
            length += 1
            end -= 2
        return length
    return None


def _text(card):
    return re.sub(r"<[^>]+>|\s+|\[x\]|[$#_]", "", card.get("text") or card.get("collectionText") or "").split("@")[0]


def _features(card):
    return {
        "name": card.get("name", ""),
        "type": card["type"],
        "cost": card.get("cost"),
        "race": card.get("races") or ([card["race"]] if card.get("race") else []),
        "school": card.get("spellSchool", ""),
        "class": card.get("cardClass", ""),
        "mechanic": card.get("mechanics", []),
    }


def _rule(metric, label, target=None, effect="", scope="game", **extra):
    return dict(metric=metric, label=label, target=target, effect=effect, scope=scope, **extra)


def _specific():
    """Hand-checked exceptions and thresholds. Never infer a goal from damage,
    mana cost or a stat line. Absent goals denote open-ended counts.
    """
    rules = {}

    def group(ids, *args, **kw):
        rule = _rule(*args, **kw)
        for key in ids.split():
            if key in rules:
                raise ValueError(f"Duplicated rule {key}")
            rules[key] = rule

    group("BE_013", "cthun_abilities", "不同技能", 4, "技能效果变为四倍",
          abilities={"BE_013t1": "愤怒", "BE_013t2": "领域", "BE_013t3": "凝视",
                     "BE_013t4": "仆从", "BE_013t6": "凝视"})
    group("TTN_850 TTN_450 TTN_454 TTN_455 TTN_736 TTN_459", "plagues", "向对手洗入疫病")
    group("GDB_142", "native", "当前费用", None, "战吼消灭所有其他随从", "entity", tag="COST")
    group("BE_784", "minion_mana", "随从耗费", 30, "获得免疫1回合")
    group("BE_565", "friendly_deaths", "本回合友方随从死亡", 5, "突袭随从拥有冲锋", "turn")
    group("EDR_430", "friendly_deaths", "友方随从死亡", 20, "随机分配20点伤害")
    group("SW_075", "friendly_deaths", "友方野猪死亡", 10, "亡语装备锯齿符文剑",
          filter={"name": "艾尔文野猪"})
    group("JAIL_974", "friendly_deaths", "其他同名随从死亡", 4, "亡语随机施放火球术",
          filter={"name": "被绑的大法师"})
    group("DINO_410", "friendly_deaths", "同名蛋死亡", 5, "同一枚蛋连续破壳5次孵化", filter={"name": "凯洛斯的蛋"})
    group("EDR_465", "friendly_deaths", "伊森德雷死亡", filter={"name": "伊森德雷"})
    group("FP1_014", "deaths", "费尔根死亡", 1, "亡语召唤塔迪乌斯", filter={"name": "费尔根"})
    group("FP1_015", "deaths", "斯塔拉格死亡", 1, "亡语召唤塔迪乌斯", filter={"name": "斯塔拉格"})
    group("BOT_523 END_009", "friendly_deaths", "树人死亡", filter={"name": "树人"})
    group("AV_265 EDR_941", "friendly_deaths", "友方随从死亡")
    group("WW_373", "deaths", "双方随从死亡", effect="每个减1费")
    group("BT_481", "friendly_deaths", "持有时友方随从死亡", scope="hand")
    group("DAL_561", "friendly_deaths", "持有时友方恶魔死亡", scope="hand", filter={"race": "DEMON"})
    group("AV_207 DMF_084 OG_133 LOOT_187 SCH_162 TLC_106 TRL_537", "friendly_deaths",
          "友方亡语随从死亡", filter={"mechanic": "DEATHRATTLE"})
    group("ICC_831", "friendly_deaths", "友方恶魔死亡", filter={"race": "DEMON"})
    group("ICC_835", "friendly_deaths", "友方嘲讽随从死亡", filter={"mechanic": "TAUNT"})
    group("LOE_026", "deaths", "双方鱼人死亡", filter={"race": "MURLOC"})
    group("DMF_004", "spells_played", "施放法术", 10, "转动命运之轮")
    group("YOG_411", "spells_played", "施放法术", 5, "对所有敌人造成2点伤害")
    group("YOG_518", "spells_played", "施放法术", 5, "抽两张牌")
    group("YOG_521", "spells_played", "施放法术", 5, "英雄本回合获得4点攻击力")
    group("YOG_528", "spells_played", "施放法术", 5, "复原4个法力水晶")
    group("DMF_060 KAR_711 TRL_408 OG_134 TRL_065", "spells_played", "施放法术")
    group("AV_257", "spells_played", "冰霜法术", filter={"school": "FROST"})
    group("CATA_529 SW_044", "spells_played", "邪能法术", filter={"school": "FEL"})
    group("MIS_918", "spells_played", "神圣法术", filter={"school": "HOLY"})
    group("AV_200 DED_524 TSC_648 TTN_071 TTN_085 TTN_476 TTN_478 TTN_480 VAC_301 VAC_308",
          "spell_schools", "不同法术派系")
    group("TSC_829", "spell_mana", "法术耗费", effect="每点减1费")
    group("TSC_061", "spell_mana", "神圣法术耗费", filter={"school": "HOLY"})
    group("TOY_530", "cards_drawn", "累计抽牌", effect="每张减1费")
    group("TOY_385", "minions_played", "使用其他龙牌", 8, "获得额外回合", filter={"race": "DRAGON"})
    group("ONY_005", "minions_played", "使用其他龙牌", 4, "替换宝藏牌库", filter={"race": "DRAGON"})
    group("TSC_934", "minions_summoned", "召唤其他海盗", 7, "劫掠敌人", filter={"race": "PIRATE"})
    group("BE_017", "minions_summoned", "召唤亡语随从", filter={"mechanic": "DEATHRATTLE"})
    group("AT_041 AV_291 WON_003", "minions_summoned", "召唤野兽", filter={"race": "BEAST"})
    group("OG_028 REV_838", "minions_summoned", "召唤图腾", filter={"race": "TOTEM"})
    group("WW_825", "minions_summoned", "召唤龙", filter={"race": "DRAGON"})
    group("TTN_401", "minions_summoned", "召唤星界自动机", filter={"name": "星界自动机"})
    group("TTN_856 TTN_900", "minions_summoned", "召唤土灵", filter={"name": "土灵魔像"})
    group("TTN_954", "minions_summoned", "召唤树人", filter={"name": "树人"})
    group("GDB_131", "minions_played", "使用德莱尼", filter={"race": "DRAENEI"})
    group("ETC_336 BOT_283 EDR_526 CATA_557", "cards_played", "使用同名牌")
    group("CATA_560", "minions_played", "使用1费随从", filter={"cost": 1})
    group("WW_387", "cards_played", "使用1费牌", filter={"cost": 1})
    group("JAIL_474", "cards_played", "使用2费牌", filter={"cost": 2})
    group("TID_077", "cards_played", "使用圣骑士牌", filter={"class": "PALADIN"})
    group("GIL_820", "cards_played", "使用战吼牌", filter={"mechanic": "BATTLECRY"})
    group("CFM_760 WON_308", "cards_played", "使用奥秘牌", filter={"mechanic": "SECRET"})
    group("ETC_073", "cards_played", "使用连击牌", filter={"mechanic": "COMBO"})
    group("RLK_213", "cards_played", "使用流放牌", filter={"mechanic": "OUTCAST"})
    group("SW_035", "cards_played", "使用过载牌", filter={"mechanic": "OVERLOAD"})
    group("AV_204 JAIL_200 RLK_825", "hero_attacks", "英雄攻击")
    group("AT_120 EDR_477", "hero_power", "使用英雄技能", effect="每次减1费")
    group("BAR_547", "hero_power_damage", "英雄技能伤害", 10, "对所有敌人造成10点伤害")
    group("TRL_316", "hero_power_damage", "英雄技能伤害", 8, "召唤拉格纳罗斯")
    group("DAL_799", "healing", "累计治疗", 5, "召唤自身复制")
    group("TRL_545", "healing", "累计治疗", 10, "获得+4/+4和嘲讽")
    group("JAIL_735", "spells_played", "本回合施法", 3, "再召唤一次", "turn")
    group("DAL_603 TSC_213 TSC_828", "spells_played", "本回合施法", scope="turn")
    group("TTN_831", "spells_played", "本回合自然法术", scope="turn", filter={"school": "NATURE"})
    group("BE_721", "cards_played", "本回合连击牌", scope="turn", filter={"mechanic": "COMBO"})
    group("BRM_001 BRM_003 BRM_009 BRM_025 END_004 ETC_410 ICC_904", "deaths", "本回合随从死亡", scope="turn")
    group("BT_427", "friendly_deaths", "本回合友方死亡", scope="turn")
    group("AV_134 DMF_519 EX1_613 FIR_919 ICC_910 JAIL_909 MAW_020 REV_750 REV_940 UNG_063 YOD_017",
          "cards_played", "本回合出牌", scope="turn")
    group("YOG_402 SW_037 TOY_519 TTN_841 TTN_844", "cards_drawn", "本回合抽牌", scope="turn")
    group("BT_255", "spells_played", "本回合施法", 3, "每第三个法术为1费", "turn",
          repeat=True, requires_board=True)
    group("REV_021", "minions_played", "本回合随从牌", 3, "每第三张随从牌为0费", "turn",
          repeat=True, requires_board=True)
    group("TTN_731", "cards_drawn", "本回合抽牌", 2, "消灭自身", "turn", requires_board=True)
    group("TSC_658", "spells_played", "持有时施放法术", scope="hand")
    group("CFM_064", "minions_summoned", "持有时召唤战吼随从", scope="hand", filter={"mechanic": "BATTLECRY"})
    group("BE_171 BE_303 VAC_449", "spell_schools", "持有时不同派系", 2, scope="hand")
    group("BE_012", "spells_played", "持有时暗影法术", 1, "选择克苏恩技能", "hand", filter={"school": "SHADOW"})
    group("LOOT_507 LOOT_507t", "spells_played", "持有时施放法术", 4, "升级", "hand")
    group("LOOT_103 LOOT_103t1", "minions_played", "持有时使用元素", 2, "升级", "hand", filter={"race": "ELEMENTAL"})
    group("LOOT_503 LOOT_503t", "cards_played", "持有时使用亡语牌", 3, "升级", "hand", filter={"mechanic": "DEATHRATTLE"})
    group("LOOT_080 LOOT_080t2 FB_Champs_LOOT_080", "cards_played", "持有时使用奥秘", 1, "升级", "hand",
          filter={"mechanic": "SECRET"})
    group("LOOT_091 LOOT_091t1", "healing", "持有时治疗", 3, "升级", "hand")
    group("TOY_645 TOY_645t", "hero_attacks", "持有时英雄攻击", 2, "升级", "hand")
    group("TIME_005", "rafaams", "其余不同拉法姆", 9, "消灭敌方英雄",
          members=[f"TIME_005t{n}" for n in range(1, 10)])
    group("SW_411 SW_417 ONY_030", "si7", "使用军情七处牌")
    group("WW_025 WW_026 WW_424 VAC_442", "elemental_streak", "连续使用元素回合数")
    group("AV_145", "armor", "累计获得护甲", 15, "获得+3/+3和冲锋")
    group("TOY_825 TOY_825t", "corpses_gained", "持有时获得残骸", 5, "升级", "hand")
    group("LOOT_051 LOOT_051t1", "armor", "持有时获得护甲", 3, "升级", "hand")
    group("LOOT_064 LOOT_064t1", "overload", "持有时过载水晶", 3, "升级", "hand")
    group("ICC_090 END_030", "overload", "累计过载水晶", effect="每个减1费")
    group("RLK_744", "corpses_spent", "累计消耗残骸", effect="每份减1费")
    # Only show these when the client exposes progress on the entity. Examples
    # of misleading proxies include equating plays and triggers, or mana and
    # overloaded mana. Unavailable progress must not be represented as zero.
    group("DAL_357", "native", "休眠后恢复生命", 5, "唤醒", "entity")
    group("VAC_945", "native", "己方回合受到伤害", 8, "召唤乌洛波斯", "entity")
    group("CATA_190h", "native", "兆示", 2, "升级", "entity")
    group("BE_254", "native", "冻结后法术耗费", 15, "解除冻结", "entity")
    group("ETC_408 ETC_409", "native", "使用随从类型数", scope="entity")
    group("DMF_109 MIS_914", "native", "触发友方奥秘", scope="entity")
    group("ICC_841 CATA_493", "native", "累计弃牌", scope="entity")
    group("JAIL_470", "native", "射击次数", scope="entity")
    group("DAL_007 DAL_008 DAL_009 DAL_010 DAL_011 CATA_498", "native", "回合升级", scope="entity")
    return rules


def _quest(card_id, text):
    condition, _, reward = text.split("：", 1)[1].partition("奖励：")
    condition = condition.rstrip("。")
    # Several quests list costs, damage or attack values before the actual
    # quantity. Prefer explicit totals and the game's own QUEST_PROGRESS_TOTAL.
    special = {
        "SW_039": 5, "SW_039t": 6, "SW_039t3": 6,
        "SW_433": 3, "SW_433t": 2, "SW_433t2": 2,
        "SW_450": 3, "SW_450t": 3, "SW_450t2": 3,
        "TLC_830": 4, "TLC_817": None, "END_017": None, "DRG_258": 1,
    }
    if card_id in special:
        target = special[card_id]
    else:
        numbers = str.maketrans("一二两三四五六七八九", "1223456789")
        match = re.search(r"\d+", condition.split("总计")[-1].translate(numbers))
        target = int(match.group()) if match else None
    if card_id == "TLC_817":
        condition, reward = "神圣与暗影任务", "分别施放6个法术"
    return _rule("quest", condition, target, reward.rstrip("。"), "entity",
                 **({"repeat": True} if text.startswith("可重复") else {}))


def _from_text(card_id, text):
    if re.match(r"^(?:可重复|支线)?任务线?：", text):
        return _quest(card_id, text)
    if match := re.search(r"(无限)?注能（(\d+)(?:个|只)?(恶魔|野兽|图腾)?）：", text):
        repeated, n, tribe = match.groups()
        options = {}
        if tribe:
            options["filter"] = {"race": {"恶魔": "DEMON", "野兽": "BEAST", "图腾": "TOTEM"}[tribe]}
        if repeated:
            options["repeat"] = True
        return _rule("infuse", ("无限" if repeated else "") + "注能" + (tribe or ""), int(n),
                     text[match.end():].rstrip("。"), "hand", **options)
    if match := re.search(r"本牌在你手中时消耗过(\d+)点法力值，", text):
        return _rule("mana_spent", "持有时消耗法力", int(match[1]), text[match.end():].split("。")[0], "hand")
    if match := re.search(r"本牌在你手中时施放过([三3]个)?法术，(?:则)?", text):
        return _rule("spells_played", "持有时施放法术", 3 if match[1] else 1, text[match.end():].rstrip("。"), "hand")
    if "本牌在你手中时使用过纳迦牌" in text:
        return _rule("minions_played", "持有时使用纳迦", 1, scope="hand", filter={"race": "NAGA"})
    if match := re.search(r"已经(祈求|发掘)过两次，(?:则)?", text):
        if match[1] == "发掘":
            return _rule("excavations", "累计发掘", 2, text[match.end():].rstrip("。"))
        return _rule("native", match[1], 2, text[match.end():].rstrip("。"), "entity")
    if "本局" in text and "本牌的法力值消耗便减少" in text:
        return _rule("native", "当前费用", scope="entity", tag="COST")
    return None


def build_catalog(registry, output=DATA):
    cards = json.loads(Path(registry).read_bytes())
    specific = _specific()
    features = {}
    rules = {}
    for card in sorted(cards, key=lambda c: c["id"]):
        key = card["id"]
        if card.get("type") not in PLAYABLE_TYPES or not card.get("name"):
            continue
        features[key] = _features(card)
        # Include the questline stages, repeatable infusions and generated
        # cards where appropriate. Exclude similarly-worded adventure cards.
        if not card.get("collectible") and key not in specific and not key.startswith(
                ("SW_", "TLC_", "VAC_464t", "REV_906t", "DINO_410t")):
            continue
        base = re.sub(r"^(?:CORE_|LEG_|VAN_)", "", key)
        if base.startswith("DINO_410t") and card["name"] == "凯洛斯的蛋":
            base = "DINO_410"
        rule = specific.get(base) or _from_text(key, _text(card))
        if rule:
            entry = {"name": card["name"], **rule}
            if entry["label"] == "使用同名牌":
                entry["filter"] = {"name": card["name"]}
            rules[key] = entry
    output = Path(output)
    output.mkdir(exist_ok=True, parents=True)
    (output / RULES.name).write_text(json.dumps(rules, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    payload = json.dumps(features, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    (output / FEATURES.name).write_bytes(gzip.compress(payload, compresslevel=9, mtime=0))
    counter_rules.cache_clear()
    card_features.cache_clear()
    return len(rules), len(features)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    args = parser.parse_args()
    print("Rules and card identities:", build_catalog(args.registry))
