"""Normalized card catalog and source data for the CN 37.2 Arena season."""

import argparse
import gzip
import html
from http.client import HTTPException
from threading import RLock, Thread
import io
import json
import os
import re
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen


PATCH = "37.2"
BUILD = "258741"
VERIFIED = date(2026, 12, 4)
PATCH_DATE = date(2026, 12, 2)
CN_TZ = timezone(timedelta(hours=8))
CARD_ROOT = f"https://api.hearthstonejson.com/v1/{BUILD}"
HEARTHARENA = "https://www.heartharena.com/zh-cn/tierlist"
HSREPLAY = "https://hsreplay.net/arena/cards/"
HSREPLAY_FREE = "https://hsreplay.net/api/v1/arena/card_stats/free/?ArenaTimestampRangeFilter=LAST_1_DAY"
ROTATION_URL = "https://hearthstone.blizzard.com/en-us/news/24301454"
PATCH_URL = "https://hs.blizzard.cn/news/24315645/index.html"
BAN_URL = "https://hs.blizzard.cn/news/24307311/"
SETS = {
    "BE": "黑暗帝国的统治", "TIME_TRAVEL": "穿越时间流", "TITANS": "泰坦诸神",
    "WILD_WEST": "决战荒芜之地", "ISLAND_VACATION": "胜地历险记", "CORE": "核心系列",
    "EVENT": "活动系列",
}
REMOVED = {"BE_090"}  # Kith'ix, confirmed removed by 37.0.2.
CLASSES = (
    "DEATHKNIGHT", "DEMONHUNTER", "DRUID", "HUNTER", "MAGE", "PALADIN",
    "PRIEST", "ROGUE", "SHAMAN", "WARLOCK", "WARRIOR",
)
CSV_COLUMNS = (
    "id", "class_name", "mode", "patch", "observed_date", "region", "win_rate",
    "pick_rate", "deck_rate", "sample_size",
)
CARD_TYPES = {"MINION", "SPELL", "WEAPON", "LOCATION", "HERO"}
REAL_STATS_MAX_AGE = 14
_REFRESH_LOCK = RLock()
HSREPLAY_META_PERIOD = 19
GLOBAL_PATCH_CUTOFF = datetime(2026, 12, 2, 16, tzinfo=CN_TZ)


def _read_json(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return json.load(stream)


def _today():
    return datetime.now(CN_TZ).date()


def _base_dir(base_dir):
    return Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent


def _cache_dir(cache_dir):
    if cache_dir is not None:
        return Path(cache_dir)
    if os.environ.get("ARENA_ASSISTANT_HOME"):
        return Path(os.environ["ARENA_ASSISTANT_HOME"])
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache")) / "ArenaDraftCompanion"


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _class_name(value):
    return re.sub(r"[-_\s]", "", value.upper())


def _text(value):
    value = re.sub(r"<[^>]+>|\[x\]", "", value or "", flags=re.I)
    return " ".join(html.unescape(value).replace("_", " ").split())


class _TierParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.class_name = ""
        self.id = ""
        self.read_score = False
        self.score = ""
        self.rows = {}
        self.read_date = False
        self.last_update = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "section" and "tierlist" in classes:
            self.class_name = _class_name(values.get("id", ""))
            if self.class_name == "ANY":
                self.class_name = "NEUTRAL"
        elif tag == "dt" and self.class_name:
            image = values.get("data-card-image", "")
            match = re.search(r"/([A-Za-z0-9_]+)\.(?:webp|png)(?:\?.*)?$", image)
            self.id = match[1] if match else ""
        elif tag == "dd" and self.id and "score" in classes:
            self.read_score = True
            self.score = ""
        elif tag == "h3" and "table-header" in classes and self.last_update is None:
            self.read_date = True

    def handle_data(self, data):
        if self.read_score:
            self.score += data
        if self.read_date:
            match = re.match(r"\s*(\d{1,2}/\d{1,2}/\d{2})\s*:", data)
            if match:
                self.last_update = datetime.strptime(match[1], "%m/%d/%y").date()

    def handle_endtag(self, tag):
        if tag == "dd":
            number = re.match(r"\s*(\d{1,3})\b", self.score) if self.read_score else None
            if number is not None:
                key = (self.id, self.class_name)
                score = int(number[1])
                if key in self.rows and self.rows[key] != score:
                    raise ValueError(f"HearthArena 对 {key} 给出了多条不一致评分")
                self.rows[key] = score
            self.id = ""
            self.read_score = False
        elif tag == "section":
            self.class_name = ""
        elif tag == "h3":
            self.read_date = False


def parse_tier_page(body):
    parser = _TierParser()
    parser.feed(body)
    parser.close()
    valid_classes = set(CLASSES) | {"NEUTRAL"}
    if {cls for _, cls in parser.rows} != valid_classes or len(parser.rows) < 1000 or not parser.last_update:
        raise ValueError("HearthArena 页面缺少完整职业评分或更新时间")
    update = parser.last_update.isoformat()
    rows = [
        {"id": identifier, "class_name": cls, "mode": "", "tier": score,
         "source": "heartharena", "observed_date": update}
        for (identifier, cls), score in sorted(parser.rows.items()) if identifier not in REMOVED
    ]
    return rows, update


def normalize_cards(zh_cards, en_cards, tier_rows):
    english = {row["id"]: row for row in en_cards}
    listed = {row["id"] for row in tier_rows}
    cards = []
    for row in zh_cards:
        identifier = row["id"]
        card_type = row.get("type")
        if not (row.get("collectible") and card_type in CARD_TYPES):
            continue
        english_row = english.get(identifier, {})
        classes = row.get("classes") or [row.get("cardClass", "NEUTRAL")]
        rules_text = _text(row.get("collectionText") or row.get("text"))
        rules_english = _text(english_row.get("collectionText") or english_row.get("text"))
        mechanics = row.get("mechanics", [])
        races = row.get("races") or ([row["race"]] if "race" in row else [])
        school = row.get("spellSchool", "")
        tags = set(mechanics) | set(races)
        if school:
            tags.update((school, f"SPELL_SCHOOL_{school}"))
        if card_type == "SPELL":
            tags.add("SPELL")
        pool = "outside_known_sets"
        if row.get("set") in SETS:
            pool = "rotation_candidate"
        if identifier in listed:
            pool = "tier_listed"
        if identifier in REMOVED:
            pool = "removed"
        stat_default = None if card_type == "MINION" else 0
        cards.append({
            "id": identifier, "dbf_id": row["dbfId"], "name": row["name"],
            "name_en": english_row.get("name", ""), "cost": row.get("cost", stat_default),
            "type": card_type, "classes": classes, "rarity": row.get("rarity", ""),
            "set": row.get("set", ""), "pool_status": pool, "text": rules_text,
            "text_en": rules_english, "tags": sorted(tags), "mechanics": mechanics,
            "races": races, "spell_school": school, "attack": row.get("attack", stat_default),
            "health": row.get("health", stat_default), "durability": row.get("durability", 0),
        })
    return sorted(cards, key=lambda card: card["id"])


def _rate(value, field):
    if isinstance(value, str) and value.endswith("%"):
        result = float(value[:-1]) / 100
    elif not isinstance(value, bool):
        result = float(value)
    else:
        raise ValueError(f"{field} 需为比例")
    if not 0 <= result <= 1:
        raise ValueError(f"{field} 需为 0～1 的比例或带 % 的百分数")
    return result


def _observation(value):
    return parsedate_to_datetime(value).astimezone(CN_TZ)


def parse_hsreplay(body, last_modified):
    payload = json.loads(body)
    game, range_filter = payload["selected_params"]
    period = payload["metadata"].get("meta_period_id")
    if type(period) is not int or not HSREPLAY_META_PERIOD <= period <= 99999:
        raise ValueError("无法核对竞技场赛季")
    modes = {"BGT_UNDERGROUND_ARENA": "underground", "BGT_ARENA": "arena"}
    game = game.rsplit(".", 1)[-1]
    mode = modes.get(game)
    match = re.fullmatch(r"(?:ArenaTimestampRangeFilter\.)?LAST_(\d+)_DAYS?", range_filter)
    if mode is None or match is None:
        raise ValueError("HSReplay 返回了无法识别的模式或采样窗口")
    days = int(match[1])
    observation = _observation(last_modified)
    if days != 1 or not PATCH_DATE <= observation.date() <= _today():
        raise ValueError("需要先核对当前竞技场版本，才能使用此 HSReplay 时间窗口")
    stamp = observation.date().isoformat()
    # End of the international live announcement's Dec 1 date (Pacific time).
    mixed = observation - timedelta(days=days) < GLOBAL_PATCH_CUTOFF
    rows = []
    for hero, cards in payload["data"].items():
        cls = _class_name(hero)
        if cls not in {"ALL", *CLASSES}:
            continue
        for card in cards:
            if card["card_id"] in REMOVED:
                continue
            samples = card["num_games"]
            if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
                continue
            row = {
                "id": card["card_id"], "class_name": cls, "mode": mode,
                "source": "hsreplay", "observed_date": stamp, "region": "GLOBAL",
                "patch": PATCH, "window_contains_previous_patch": mixed,
                "win_rate": _rate(card["win_rate"] / 100, "win_rate"),
                "deck_rate": _rate(card["popularity"] / 100, "deck_rate"),
                "sample_size": samples,
                "package_only": card.get("package_only", False),
            }
            if card.get("package_key_card_ids"):
                row["package_key_card_ids"] = card["package_key_card_ids"]
            rows.append(row)
    if (len({r["id"] for r in rows}) < 300
            or not set(CLASSES) <= {r["class_name"] for r in rows if not r["package_only"]}
            or len(rows) < 500):
        raise ValueError("HSReplay 公开数据缺少足够的职业卡牌行")
    status = {
        "label": "HSReplay（站点汇总·地下竞技场）" if mode == "underground" else "HSReplay（站点汇总·普通竞技场）",
        "status": "mixed_patch" if mixed else "available", "url": HSREPLAY, "date": stamp,
        "mode": mode, "region": "GLOBAL", "window_days": days, "meta_period_id": period,
        "detail": "入组胜率和入组率，单卡选取率缺失", "last_modified": observation.isoformat(),
    }
    return rows, status


def build_snapshot(registry, tier_html, hsreplay_path=None, last_modified=None):
    registry = Path(registry)
    tier_rows, updated = parse_tier_page(Path(tier_html).read_text(encoding="utf-8"))
    cards = normalize_cards(_read_json(registry / "cards-zhCN.json"), _read_json(registry / "cards-enUS.json"), tier_rows)
    sources = {
        "blizzard": {"label": "国服补丁公告", "status": "verified", "url": PATCH_URL, "date": PATCH_DATE.isoformat()},
        "cards": {"label": "HearthstoneJSON（国服简中/英文）", "status": "verified", "url": CARD_ROOT + "/zhCN/cards.collectible.json", "date": PATCH_DATE.isoformat()},
        "heartharena": _tier_metadata(updated),
        "hsreplay": {"label": "HSReplay", "status": "unavailable", "url": HSREPLAY, "date": "", "detail": "待导入或刷新"},
    }
    hs_rows = []
    if hsreplay_path:
        hs_rows, sources["hsreplay"] = parse_hsreplay(Path(hsreplay_path).read_text(encoding="utf-8"), last_modified)
    return {
        "metadata": {
            "patch": PATCH, "build": BUILD, "patch_date": PATCH_DATE.isoformat(),
            "verified_date": VERIFIED.isoformat(), "region": "CN", "sources": sources,
            "supported_sets": list(SETS.values()), "rotation_url": ROTATION_URL, "ban_url": BAN_URL,
            "pool_notes": ["正式公告给出系列范围，卡牌逐张可选性以客户端提供的选项为准。",
                           "37.2 取消了黑暗帝国的统治系列的额外出现频率。",
                           "基希克斯在 37.0.2 中移出选牌池。"],
        },
        "cards": cards,
        "stats": _known_rows(_tier_reprints(tier_rows, cards) + hs_rows, cards),
    }


def _known_rows(rows, cards):
    ids = {card["id"] for card in cards}
    return [row for row in rows if row["id"] in ids and row["id"] not in REMOVED]


def _tier_reprints(tiers, cards):
    by_id = {card["id"]: card for card in cards}
    by_original = {}
    for card in cards:
        if card["set"] == "CORE" and card["id"].startswith("CORE_"):
            by_original[card["id"][5:]] = card["id"]
    scores = {(row["id"], row["class_name"]): row for row in tiers}
    for row in tiers:
        identifier = row["id"]
        alias = identifier[5:] if identifier.startswith("CORE_") else by_original.get(identifier)
        alias_key = (alias, row["class_name"])
        if alias not in by_id or identifier not in by_id or alias_key in scores:
            continue
        original, reprint = by_id[identifier], by_id[alias]
        # Reprints occasionally have different card text or stats. Only use a true match.
        fields = ("name_en", "cost", "type", "classes", "attack", "health", "text_en", "spell_school", "races")
        if all(original[field] == reprint[field] for field in fields):
            scores[alias_key] = dict(row, id=alias, tier_alias_of=identifier)
    return list(scores.values())


def _tier_metadata(updated):
    pre_patch = updated < PATCH_DATE.isoformat()
    return {"label": "HearthArena（同赛季旧版评分）" if pre_patch else "HearthArena（按职业评分）",
            "status": "season_prior" if pre_patch else "available", "url": HEARTHARENA, "date": updated,
            "detail": "同赛季人工评分，更新时间早于 37.2" if pre_patch else "按职业给出的评分"}


def _get(url, max_size):
    # Retry a transient connection once. Invalid or incomplete payloads are never cached.
    from urllib.error import HTTPError
    for attempt in range(2):
        try:
            return _request_body(url, max_size)
        except HTTPError:
            raise
        except (OSError, HTTPException, EOFError):
            if attempt:
                raise


def _request_body(url, max_size):
    request = Request(url, headers={"User-Agent": "ArenaDraftCompanion/1.0 (personal Arena reference)",
                                   "Accept-Encoding": "gzip"})
    with urlopen(request, timeout=10) as response:
        if response.headers.get("Content-Encoding") == "gzip":
            wire = response.read(max_size + 1)
            if len(wire) > max_size:
                raise ValueError("数据来源响应体超出限制")
            with gzip.GzipFile(fileobj=io.BytesIO(wire)) as archive:
                content = archive.read(max_size + 1)
        else:
            content = response.read(max_size + 1)
        if len(content) > max_size:
            raise ValueError("数据来源响应体超出限制")
        return content.decode("utf-8"), response.headers


def _current_rows(rows, today):
    threshold = max(PATCH_DATE, today - timedelta(days=REAL_STATS_MAX_AGE))
    return [row for row in rows if threshold.isoformat() <= row.get("observed_date", "") <= today.isoformat()]


def _merge_stats(tiers, public, user):
    rows = {(row["id"], row["class_name"], row["mode"]): row for row in tiers + public}
    for row in user:
        key = (row["id"], row["class_name"], row["mode"])
        base = rows.get(key, {})
        if base.get("observed_date", "") > row["observed_date"] and row["region"] != "CN":
            continue
        rows[key] = row
    return list(rows.values())


def load_data(base_dir=None, *, cache_dir=None):
    from arena_opening_source import load_opening

    base_dir = _base_dir(base_dir)
    cache_dir = _cache_dir(cache_dir)
    database = base_dir / "data" / "catalog.sqlite3"
    if database.is_file():
        from arena_store import read_catalog

        snapshot = read_catalog(database)
    else:
        with gzip.open(base_dir / "data" / "snapshot.json.gz", mode="rt", encoding="utf-8") as stream:
            snapshot = json.load(stream)
    from arena_pool_update import apply_pool, load_catalog

    today = _today()
    load_catalog(snapshot, cache_dir, today, base_dir=base_dir)
    source_metadata = snapshot["metadata"]["sources"]
    patch = snapshot["metadata"]["patch"]
    tiers = [row for row in snapshot["stats"] if row["source"] == "heartharena"]
    public = [row for row in snapshot["stats"] if row["source"] == "hsreplay"]
    user = []
    for provider, filename in (
        ("heartharena", "heartharena-cache.json"), ("hsreplay", "hsreplay-cache.json"), ("local", "imported-stats.json")
    ):
        path = cache_dir / filename
        if not path.is_file():
            continue
        try:
            cached = _read_json(path)
            if cached["patch"] != patch or cached["metadata"]["date"] < source_metadata.get(provider, {}).get("date", ""):
                continue
            known = _known_rows(cached["stats"], snapshot["cards"])
            if not known or not _valid_rows(known, provider, cached["metadata"], today):
                continue
            source_metadata[provider] = cached["metadata"]
            if provider == "local":
                user = known
            elif provider == "heartharena":
                tiers = known
            else:
                public = known
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
    metadata = snapshot["metadata"]
    period = source_metadata["hsreplay"].get("meta_period_id", HSREPLAY_META_PERIOD)
    # Retain the last verified rows, but do not apply the player's imports to another season.
    if user and source_metadata["local"].get("meta_period_id", HSREPLAY_META_PERIOD) != period:
        source_metadata["local"]["status"] = "stale"
        user = []
    for provider, rows in (("hsreplay", public), ("local", user)):
        if rows and not _current_rows(rows, today):
            source_metadata[provider]["status"] = "stale"
    snapshot["stats"] = _merge_stats(tiers, public, user)
    apply_pool(snapshot, cache_dir, today)
    if metadata.get("pool", {}).get("status") == "stale":
        metadata["pool_review_due"] = True
    snapshot["opening"] = load_opening(base_dir, cache_dir, today, expected_period=period)
    source_metadata.update(snapshot["opening"]["metadata"]["sources"])
    for name in ("hsreplay_hero", "hsreplay_legendary"):
        info = source_metadata.get(name)
        if info and (today - date.fromisoformat(info["date"])).days > REAL_STATS_MAX_AGE:
            info["status"] = "stale"
    rules_path = base_dir / "data" / "rules.json"
    if rules_path.is_file():
        snapshot["rules"] = _read_json(rules_path)
    return snapshot


def import_stats(path, base_dir=None, *, cache_dir=None):
    from arena_opening import CLASS_BY_LABEL
    from arena_stats_table import METRICS, cell_text, name_key, statistics_rows

    snapshot = load_data(base_dir, cache_dir=cache_dir)
    if snapshot["metadata"].get("pool_review_due"):
        raise ValueError("请先重新核对竞技场版本，再导入该版本的统计")
    by_id, by_name = {}, defaultdict(set)
    for card in snapshot["cards"]:
        identifier = card["id"]
        by_id[identifier.upper()] = identifier
        if type(dbf_id := card.get("dbf_id")) is int:
            by_id[str(dbf_id)] = identifier
        for field in ("name", "name_en"):
            if name := name_key(card.get(field)):
                by_name[name].add(identifier)

    def match_card(raw):
        card_id, card_name = raw.get("id", ""), raw.get("card_name", "")
        if not card_id and not card_name:
            raise ValueError("请填写卡牌 ID、数字 DBF ID 或卡牌名称")
        identifier = by_id.get(card_id.upper())
        if identifier:
            if card_name and identifier not in by_name.get(name_key(card_name), ()):
                raise ValueError(f"卡牌 ID {card_id} 与牌名「{card_name}」不一致")
            return identifier
        candidates = by_name.get(name_key(card_id or card_name), ())
        if not candidates:
            kind = "卡牌 ID 或牌名" if card_id else "牌名"
            raise ValueError(f"卡牌目录中找不到{kind}「{card_id or card_name}」，请核对卡名或使用卡牌 ID")
        if card_id and card_name:
            candidates = candidates & by_name.get(name_key(card_name), set())
            if not candidates:
                raise ValueError(f"卡牌识别值「{card_id}」与牌名「{card_name}」不一致")
        if len(candidates) != 1:
            options = '、'.join(sorted(candidates)[:5])
            raise ValueError(f"牌名「{card_name or card_id}」对应多张卡（{options}），请改用确切的卡牌 ID")
        return next(iter(candidates))

    def observed_date(value):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = cell_text(value)
        if parts := re.fullmatch(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?", text):
            try:
                return date(*map(int, parts.groups()))
            except ValueError:
                pass
        raise ValueError("统计日期无效，请用 YYYY-MM-DD 或 Excel 日期单元格")

    classes = {"ALL", *CLASSES}
    class_aliases = {**CLASS_BY_LABEL, "全职业": "ALL", "所有职业": "ALL", "全部": "ALL",
                     "盗贼": "ROGUE", "萨满": "SHAMAN", "恶魔猎人": "DEMONHUNTER"}
    mode_aliases = {"竞技场": "arena", "普通竞技场": "arena", "普通": "arena",
                    "地下竞技场": "underground", "地下": "underground", "underground arena": "underground"}
    region_aliases = {"国服": "CN", "中国": "CN", "中国大陆": "CN", "全球": "GLOBAL", "全球样本": "GLOBAL"}
    metric_labels = {"win_rate": "套牌胜率", "pick_rate": "选取率", "deck_rate": "入组率"}
    today = _today()
    rows = []
    keys = set()
    for location, cells in statistics_rows(path):
        try:
            raw = {key: cell_text(value) for key, value in cells.items()}
            identifier = match_card(raw)
            if identifier in REMOVED:
                raise ValueError("这张卡已移出当前竞技场选牌池")
            cls = class_aliases.get(raw["class_name"], _class_name(raw["class_name"]))
            if cls not in classes:
                raise ValueError("职业无效，请填写职业名称或 ALL（全职业）")
            mode = mode_aliases.get(raw["mode"].lower(), raw["mode"].lower())
            if mode not in {"arena", "underground"}:
                raise ValueError("模式须为普通竞技场（arena）或地下竞技场（underground）")
            region = region_aliases.get(raw["region"], raw["region"].upper())
            if region not in {"CN", "GLOBAL"}:
                raise ValueError("区服须为国服（CN）或全球（GLOBAL）")
            if raw["patch"] != PATCH:
                raise ValueError(f"补丁版本应为 {PATCH}，请核对统计所属版本")
            observed = observed_date(cells.get("observed_date"))
            if not PATCH_DATE <= observed <= today:
                raise ValueError("统计日期超出当前补丁的可用范围")
            key = (identifier, cls, mode)
            if key in keys:
                raise ValueError("卡牌、职业和模式组合重复")
            keys.add(key)
            row = {"id": identifier, "class_name": cls, "mode": mode, "patch": PATCH,
                   "region": region, "observed_date": observed.isoformat(), "source": "local"}
            for metric in METRICS:
                if value := raw.get(metric):
                    try:
                        row[metric] = _rate(value, metric_labels[metric])
                    except ValueError:
                        raise ValueError(f"{metric_labels[metric]}须为 0～1 的小数或带百分号的百分数") from None
            if sample := raw.get("sample_size"):
                if not re.fullmatch(r"[0-9]{1,9}", sample) or not 1 <= int(sample) <= 100_000_000:
                    raise ValueError("样本数必须是 1～100,000,000 的整数")
                row["sample_size"] = int(sample)
            if "win_rate" in row and "sample_size" not in row:
                raise ValueError("填写胜率时须同时填写入组对局样本数（sample_size）")
            if not any(metric in row for metric in METRICS):
                raise ValueError("至少填写一项胜率、选取率或入组率")
            rows.append(row)
        except ValueError as error:
            raise ValueError(f"{location}无效（{error}）") from error
    if not rows:
        raise ValueError("统计表没有可导入的数据，请在表头下填写统计")
    source = {"label": "手动统计", "status": "imported", "date": max(row["observed_date"] for row in rows), "rows": len(rows),
              "detail": "手动导入，地区及选取率口径以导入文件为准"}
    source["meta_period_id"] = snapshot["metadata"]["sources"]["hsreplay"].get("meta_period_id", HSREPLAY_META_PERIOD)
    _write_json(_cache_dir(cache_dir) / "imported-stats.json", {"patch": PATCH, "metadata": source, "stats": rows})
    return load_data(base_dir, cache_dir=cache_dir)


def _valid_rows(rows, provider, meta, today):
    if date.fromisoformat(meta["date"]) > today:
        return False
    if provider == "local":
        return all(r["source"] == "local" and r["observed_date"] <= today.isoformat() for r in rows)
    if provider == "heartharena":
        return len(rows) >= 1000 and all(r["source"] == provider and type(r["tier"]) in (int, float)
                                         and 0 <= r["tier"] < 1000 for r in rows)
    period = meta.get("meta_period_id", HSREPLAY_META_PERIOD)
    return (type(period) is int and HSREPLAY_META_PERIOD <= period <= 99999 and len(rows) >= 500
            and all(r["source"] == provider and r["mode"] == meta["mode"] and r["observed_date"] == meta["date"]
                    and r["class_name"] in (*CLASSES, "ALL") and type(r["sample_size"]) is int
                    and r["sample_size"] > 0 and type(r["win_rate"]) in (int, float)
                    and 0 <= r["win_rate"] <= 1 for r in rows))


def _refresh_cards(directory, snapshot, provider, url, limit):
    body, headers = _get(url, limit)
    if provider == "heartharena":
        rows, updated = parse_tier_page(body)
        rows = _tier_reprints(rows, snapshot["cards"])
        metadata = _tier_metadata(updated)
    else:
        rows, metadata = parse_hsreplay(body, headers["Last-Modified"])
    previous = snapshot["metadata"]["sources"].get(provider, {})
    if (not _valid_rows(rows, provider, metadata, _today())
            or not _valid_rows(_known_rows(rows, snapshot['cards']), provider, metadata, _today())
            or metadata["date"] < previous.get("date", "")
            or metadata.get("last_modified", "") < previous.get("last_modified", "")
            or metadata.get("meta_period_id", 0) < previous.get("meta_period_id", 0)):
        raise ValueError("数据不完整或早于现有统计")
    target = directory / f"{provider}-cache.json"
    _write_json(target, {"patch": PATCH, "metadata": metadata, "stats": rows})
    return metadata


def refresh_data(base_dir=None, *, cache_dir=None):
    """Refresh independent sources off the UI thread. Serialize tray, timer and manual requests."""
    with _REFRESH_LOCK:
        return _refresh(base_dir, _cache_dir(cache_dir))


def _refresh(base_dir, directory):
    from arena_opening_source import refresh_opening
    from arena_pool_update import refresh_pool

    snapshot = load_data(base_dir, cache_dir=directory)
    period = snapshot["metadata"]["sources"]["hsreplay"].get("meta_period_id", HSREPLAY_META_PERIOD)
    errors = []
    pool_errors = []

    def update_catalog():
        try:
            pool_errors.extend(refresh_pool(directory, snapshot, _today(), base_dir=base_dir))
        except Exception:
            pool_errors.append("卡牌资料未更新，保留上次版本")

    pool_worker = Thread(target=update_catalog, daemon=True)
    pool_worker.start()
    for provider, url, limit in (("heartharena", HEARTHARENA, 5_000_000), ("hsreplay", HSREPLAY_FREE, 2_000_000)):
        try:
            info = _refresh_cards(directory, snapshot, provider, url, limit)
            if provider == "hsreplay":
                period = info["meta_period_id"]
        except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, OverflowError, EOFError) as error:
            errors.append(f"{provider}：{error}")
    try:
        errors.extend(refresh_opening(directory, expected_period=period))
    except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, EOFError):
        errors.extend(["hsreplay_hero：职业数据未更新", "hsreplay_legendary：开局数据未更新"])
    pool_worker.join()
    errors.extend(f"pool：{error}" for error in pool_errors)
    result = load_data(base_dir, cache_dir=directory)
    result["metadata"]["stats_refresh_failed"] = [e.partition("：")[0] for e in errors]
    result["metadata"]["refresh_errors"] = errors
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从本地的公开来源副本生成内置快照")
    parser.add_argument("registry", type=Path)
    parser.add_argument("tier_html", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--hsreplay", type=Path)
    parser.add_argument("--last-modified")
    options = parser.parse_args()
    snapshot = build_snapshot(options.registry, options.tier_html, options.hsreplay, options.last_modified)
    options.output.parent.mkdir(parents=True, exist_ok=True)
    with options.output.open("wb") as file, gzip.GzipFile(fileobj=file, mode="wb", mtime=0) as archive:
        archive.write(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
