"""Write a standalone Excel workbook of the verified local Arena history."""

from collections import Counter
from collections.abc import Mapping
from datetime import datetime
import os
from pathlib import Path
from tempfile import mkstemp

from arena_history import CHINA
from arena_history_ingest import _hero_class
from arena_opening import CLASS_LABELS


_MODES = {"arena": "普通竞技场", "underground": "地下竞技场"}
_STATES = {"active": "进行中", "completed": "已完成", "ended": "已结束", "finished": "已结束", "partial": "记录不完整"}
_RESULTS = {"win": "胜利", "loss": "失败", "tie": "平局"}
_SIDES = {"own": "我方", "opponent": "对手"}
_ORIGINS = {"deck": "原始牌库", "generated": "生成", "coin": "幸运币", "unknown": "待核对"}
_TYPES = {"MINION": "随从", "SPELL": "法术", "WEAPON": "武器", "LOCATION": "地标", "HERO": "英雄",
          "HERO_POWER": "英雄技能"}


def _timestamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(CHINA).replace(tzinfo=None)
    return value


def _class_label(profession, hero):
    return CLASS_LABELS.get(profession or _hero_class(hero), "待核对")


def _card_label(catalog, card_id):
    card = catalog.get(card_id, {})
    return card.get("name") or card.get("name_en") or card_id


def _final_cards(run):
    if run.get("final_deck"):
        return run["final_deck"]
    for snapshot in reversed(run.get("deck_snapshots") or ()):
        if snapshot.get("ids"):
            return snapshot["ids"]
    return run.get("deck") or ()


class _Sheet:
    def __init__(self, workbook, name, columns, formats, *, percent=()):
        self.sheet = workbook.add_worksheet(name)
        self.columns = len(columns)
        self.formats = formats
        self.percent = percent
        self.index = 2
        self.sheet.merge_range(0, 0, 0, self.columns - 1, name, formats["title"])
        self.sheet.set_row(0, 25)
        self.sheet.set_row(1, 21)
        self.sheet.freeze_panes(2, 1)
        for index, (caption, width) in enumerate(columns):
            self.sheet.set_column(index, index, width)
            self.sheet.write_string(1, index, caption, formats["heading"])

    def row(self, values):
        for column, value in enumerate(values):
            if value is None:
                continue
            name = "percent" if column in self.percent else "text"
            if isinstance(value, datetime):
                self.sheet.write_datetime(self.index, column, value, self.formats["date"])
            elif type(value) in (int, float):
                self.sheet.write_number(self.index, column, value, self.formats[name])
            else:
                self.sheet.write_string(self.index, column, str(value), self.formats["text"])
        self.index += 1

    def finish(self):
        self.sheet.autofilter(1, 0, max(1, self.index - 1), self.columns - 1)


def _write_history(workbook, runs, catalog):
    name_style = {"font_name": "Microsoft YaHei", "font_size": 10, "valign": "vcenter"}
    formats = {"title": workbook.add_format({**name_style, "bg_color": "#243845", "font_color": "#FFFFFF",
                                               "bold": True, "font_size": 14}),
               "heading": workbook.add_format({**name_style, "bg_color": "#DFEBED", "font_color": "#243845", "bold": True}),
               "text": workbook.add_format(name_style),
               "date": workbook.add_format({**name_style, "num_format": "yyyy-mm-dd hh:mm:ss"}),
               "percent": workbook.add_format({**name_style, "num_format": "0.0%"})}
    overview = _Sheet(workbook, "轮次总览", (("轮次 ID", 23), ("模式", 16), ("职业", 12), ("状态", 14),
                             ("开始时间", 23), ("结束时间", 23), ("胜", 8), ("负", 8), ("平", 8), ("结果待核对", 12),
                             ("胜率", 11), ("记录场次", 12), ("最新牌组张数", 15), ("整轮复盘", 64)), formats, percent=(10,))
    decks = _Sheet(workbook, "套牌", (("轮次 ID", 23), ("版本", 17), ("费用", 8), ("卡牌名称", 28),
                                     ("数量", 8), ("牌类", 12), ("卡牌 ID", 20)), formats)
    matches = _Sheet(workbook, "对局", (("轮次 ID", 23), ("对局 ID", 32), ("本轮场次", 12), ("结果", 12),
                                         ("我方职业", 13), ("对手职业", 13), ("对手英雄", 29), ("开始时间", 23), ("结束时间", 23),
                                         ("已核对套牌", 14), ("套牌张数", 12), ("记录事件数", 12)), formats)
    events = _Sheet(workbook, "回合记录", (("轮次 ID", 23), ("对局 ID", 32), ("本轮场次", 12), ("回合", 8), ("事件序号", 11),
                                             ("一方", 12), ("动作", 12), ("卡牌名称", 28), ("卡牌 ID", 20), ("来源", 14),
                                             ("目标", 28), ("时间", 23)), formats)

    for run in runs:
        identifier = run.get("run_id")
        status, game_rows = run.get("status"), run.get("matches") or ()
        profession = run.get("class_name")
        final, initial = _final_cards(run), run.get("deck") or ()
        wins, losses = run.get("wins") or 0, run.get("losses") or 0
        overview.row((identifier, _MODES.get(run.get("mode"), "待核对"), _class_label(profession, run.get("hero_card")),
                      _STATES.get(status, "待核对"), _timestamp(run.get("started_at")), _timestamp(run.get("ended_at")),
                      wins, losses, run.get("ties") or 0, run.get("unknown_results") or 0,
                      wins / (wins + losses) if wins + losses else None, len(game_rows), len(final) if final else None,
                      (run.get("review") or {}).get("summary")))
        versions = [("当前牌组" if status == "active" else "最终牌组", final)]
        if initial and Counter(initial) != Counter(final):
            versions.insert(0, ("原始牌组", initial))
        for version, identifiers in versions:
            counts = Counter(identifiers)
            for card_id, count in sorted(counts.items(), key=lambda pair: (
                    catalog.get(pair[0], {}).get("cost") is None, catalog.get(pair[0], {}).get("cost") or 0,
                    _card_label(catalog, pair[0]), pair[0])):
                card = catalog.get(card_id, {})
                decks.row((identifier, version, card.get("cost"), _card_label(catalog, card_id), count,
                           _TYPES.get(card.get("type")), card_id))
        for game_number, game in enumerate(game_rows, 1):
            match_id, enemy = game.get("match_id"), game.get("opponent_hero")
            timeline = game.get("events") or game.get("plays") or ()
            matches.row((identifier, match_id, game_number, _RESULTS.get(game.get("outcome"), "待核对"),
                         _class_label(game.get("class_name") or profession, game.get("local_hero")),
                         _class_label(game.get("opponent_class") or game.get("opponent_class_name"), enemy),
                         _card_label(catalog, enemy), _timestamp(game.get("started_at")), _timestamp(game.get("ended_at")),
                         "是" if game.get("deck_verified") else "待核对", len(game["deck"]) if game.get("deck") else None,
                         len(timeline)))
            for sequence, event in enumerate(sorted(timeline, key=lambda entry: entry.get("order") or 0), 1):
                card_id = event.get("card_id")
                kind = event.get("kind") or event.get("action") or "出牌"
                action = {"play": "出牌", "attack": "攻击", "draw": "抽牌", "hero_power": "英雄技能", "death": "阵亡"}.get(kind, kind)
                events.row((identifier, match_id, game_number, event.get("turn"), event.get("order") or sequence,
                            _SIDES.get(event.get("side"), "待核对"), action,
                            event.get("card_name") or _card_label(catalog, card_id), card_id,
                            _ORIGINS.get(event.get("origin"), event.get("origin")),
                            event.get("target_name") or _card_label(catalog, event.get("target_id")),
                            _timestamp(event.get("at"))))

    for sheet in (overview, decks, matches, events):
        sheet.finish()


def export_history(path, runs, *, cards=()):
    """Write fully materialized run records and replace the destination only on success."""
    from xlsxwriter import Workbook

    target = Path(path)
    catalog = cards if isinstance(cards, Mapping) else {card["id"]: card for card in cards}
    descriptor, name = mkstemp(prefix=f".{target.stem}.", suffix=".xlsx", dir=target.parent)
    os.close(descriptor)
    temporary = Path(name)
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    try:
        with Workbook(str(temporary), options) as workbook:
            _write_history(workbook, runs, catalog)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
