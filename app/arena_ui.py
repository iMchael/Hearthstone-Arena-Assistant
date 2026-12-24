"""Desktop drafting window. The ranker and data loaders are injected."""

from __future__ import annotations

import csv
import json
import os
import queue
import re
import sys
import tempfile
import threading
import unicodedata
import tkinter as tk
from collections import Counter, defaultdict
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from arena_glass import (
    ACCENT, ACCENT_BORDER, ACCENT_SURFACE, ALERT as GOLD, ALERT_SURFACE, BASE as BG,
    FONT, HAIRLINE, MAIN_OPACITY, MUTED, OUTLINE, PANEL, RAISED as FIELD, TEXT,
    GlassChip, apply_native_opacity, glass_frame, style_scrollbar,
)
from arena_history_ui import CardHover, HistoryView, card_strip
from arena_pool_update import offer_allowed
from scoring import PRIORITY_CONFIDENCE, PRIORITY_INDEX, PRIORITY_PROBABILITY, PRIORITY_QUALITY


CLASSES = {
    "死亡骑士": "DEATHKNIGHT", "恶魔猎手": "DEMONHUNTER", "德鲁伊": "DRUID",
    "猎人": "HUNTER", "法师": "MAGE", "圣骑士": "PALADIN", "牧师": "PRIEST",
    "潜行者": "ROGUE", "萨满祭司": "SHAMAN", "术士": "WARLOCK", "战士": "WARRIOR",
}
MODES = {"普通竞技场": "arena", "地下竞技场": "underground"}
DECK_SIZE = 30
GROUP_SEPARATOR = re.compile(r"[+＋\r\n]+")
POOL_RANK = {"observed": 0, "tier_listed": 0, "published": 0, "rotation_candidate": 1,
             "rotation": 1, "outside_known_sets": 3, "removed": 4}
POOL_ALERT = {"rotation_candidate": "轮换系列，未核实单卡投放",
              "outside_known_sets": "未列入已知轮换，需核对实际候选", "removed": "官方已移出"}

def folded(value):
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


def class_key(value):
    return re.sub(r"[^A-Z]", "", str(value).upper())


class CardLookup:
    def __init__(self, cards):
        self.cards = {str(card["id"]): card for card in cards}
        self.aliases = defaultdict(set)
        self.terms = {}
        self.classes = {}
        self.labels = {}
        for card_id, card in self.cards.items():
            name = card.get("name") or card.get("name_en") or card_id
            label = f"{name} [{card_id}]"
            dbf_id = card.get("dbf_id") or card.get("dbfId")
            terms = tuple(dict.fromkeys(folded(value) for value in
                                       (name, card.get("name_en"), card_id, dbf_id) if value))
            for alias in (*terms, folded(label)):
                self.aliases[alias].add(card_id)
            self.labels[card_id] = label
            self.terms[card_id] = terms
            self.classes[card_id] = {class_key(value) for value in card.get("classes", [])}

    def name(self, card_id):
        card = self.cards.get(card_id, {})
        return card.get("name") or card.get("name_en") or card_id

    def pool(self, card_id):
        return self.cards.get(card_id, {}).get("pool_status", "")

    def _preference(self, card_id, hero):
        scope = POOL_RANK.get(self.pool(card_id), 2)
        classes = self.classes[card_id]
        class_mismatch = bool(classes and not classes.intersection((class_key(hero), "NEUTRAL")))
        return not offer_allowed(self.cards[card_id], hero), class_mismatch, scope

    def suggestions(self, query, hero, limit=15):
        term = folded(query)
        if not term:
            return []
        matches = []
        for card_id, aliases in self.terms.items():
            relevance = next((rank for rank, predicate in enumerate((
                lambda alias: term == alias, lambda alias: alias.startswith(term),
                lambda alias: term in alias,
            )) if any(predicate(alias) for alias in aliases)), None)
            if relevance is None:
                continue
            matches.append((relevance, *self._preference(card_id, hero), self.labels[card_id]))
        matches.sort()
        return [entry[-1] for entry in matches[:limit]]

    def resolve(self, value, hero):
        token = value.strip()
        if token in self.cards:
            return token
        candidates = self.aliases.get(folded(token), set())
        if len(candidates) == 1:
            return next(iter(candidates))
        if candidates:
            preference = {card_id: self._preference(card_id, hero) for card_id in candidates}
            best = min(preference.values())
            preferred = [card_id for card_id, measure in preference.items() if measure == best]
            if len(preferred) == 1:
                return preferred[0]
            preview = "、".join(self.labels[card_id] for card_id in sorted(candidates)[:5])
            raise ValueError(f"「{token}」对应多张牌，请从下拉列表选择：{preview}")
        choices = self.suggestions(token, hero, limit=3)
        hint = f"。可选：{'、'.join(choices)}" if choices else ""
        raise ValueError(f"卡库中找不到「{token}」{hint}")

    def groups(self, values, hero):
        groups = []
        for index, value in enumerate(values, start=1):
            parts = [part.strip() for part in GROUP_SEPARATOR.split(value) if part.strip()]
            if not parts:
                raise ValueError(f"请填写选项 {index}。")
            group = [self.resolve(part, hero) for part in parts]
            removed = next((card_id for card_id in group if self.pool(card_id) == "removed"), None)
            if removed:
                raise ValueError(f"「{self.name(removed)}」已被官方移出当前卡池，请核对选项 {index}。")
            if not offer_allowed(self.cards[group[0]], hero):
                raise ValueError(f"「{self.name(group[0])}」不在该职业的选牌池中，请核对选项 {index}。")
            groups.append(group)
        return groups


class DraftSession:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.hero = "法师"
        self.mode = "普通竞技场"
        self.history = []
        self.replacements = []
        self.load_error = None
        if self.path and self.path.is_file():
            try:
                state = json.loads(self.path.read_text(encoding="utf-8"))
                history = state["history"]
                replacements = state.get("replacements", [])
                if (state["hero"] not in CLASSES or state["mode"] not in MODES
                        or not isinstance(history, list)
                        or any(not isinstance(group, list) or not group
                               or any(not isinstance(card_id, str) or not card_id for card_id in group)
                               for group in history)
                        or sum(map(len, history)) > DECK_SIZE
                        or not self._valid_replacements(replacements, history, state["mode"])):
                    raise ValueError("Invalid draft session")
                self.hero, self.mode, self.history = state["hero"], state["mode"], history
                self.replacements = replacements
            except (OSError, ValueError, TypeError, KeyError):
                self.load_error = "上次选牌进度读取失败，已开启新的记录。"

    @property
    def deck(self):
        return [card_id for group in self.history for card_id in group]

    def commit(self, group):
        if not group or len(self.deck) + len(group) > DECK_SIZE:
            raise ValueError(f"这组选项加入后会超过 {DECK_SIZE} 张。")
        self.history.append(list(group))

    @staticmethod
    def _valid_replacements(replacements, history, mode):
        if not isinstance(replacements, list) or len(replacements) > 5:
            return False
        if replacements and (mode != "地下竞技场" or sum(map(len, history)) != DECK_SIZE):
            return False
        restored = [group.copy() for group in history]
        for replacement in reversed(replacements):
            if not isinstance(replacement, list) or len(replacement) != 4:
                return False
            round_index, card_index, old, new = replacement
            if (type(round_index) is not int or not 0 <= round_index < len(restored)
                    or type(card_index) is not int or not 0 <= card_index < len(restored[round_index])
                    or not isinstance(old, str) or not old or restored[round_index][card_index] != new):
                return False
            restored[round_index][card_index] = old
        return True

    def replace(self, old, new):
        if (self.mode != "地下竞技场" or len(self.deck) != DECK_SIZE
                or len(self.replacements) >= 5 or old not in self.deck):
            raise ValueError("当前无法进行地下竞技场换牌。")
        round_index, group = next((index, group) for index, group in enumerate(self.history) if old in group)
        card_index = group.index(old)
        group[card_index] = new
        self.replacements.append([round_index, card_index, old, new])

    def undo(self):
        if self.replacements:
            round_index, card_index, old, new = self.replacements.pop()
            self.history[round_index][card_index] = old
            return [new]
        return self.history.pop()

    def save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"hero": self.hero, "mode": self.mode, "history": self.history,
                   "replacements": self.replacements}
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                         prefix=self.path.name + ".", delete=False) as writer:
            temporary = Path(writer.name)
            json.dump(payload, writer, ensure_ascii=False)
        try:
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)


def percent(value):
    return "缺数据" if value is None else f"{value:.1%}"


def source_summary(metadata):
    patch = metadata.get("patch") or "未标注"
    region = metadata.get("region") or "未标注"
    checked = metadata.get("verified_date") or metadata.get("verified_on") or "未核验"
    source_names = {"hsreplay_hero": "英雄评级", "hsreplay_legendary": "传奇组",
                    "blizzard": "补丁公告", "heartharena": "HearthArena", "hsreplay": "HSReplay",
                    "cards": "中文卡库", "local": "手动统计"}
    status_labels = {"verified": "已核对", "available": "", "mixed_patch": "跨版本", "stale": "已过期",
                     "season_prior": "同赛季旧版", "unavailable": "无可用数据", "imported": "已导入",
                     "update_required": "待核对新构建"}
    sources = metadata.get("sources", {})
    parts = [f"补丁 {patch} · 范围 {region} · 卡池核查 {checked}"]
    pool = metadata.get("pool")
    if pool:
        parts = [pool["detail"] + f" · 构建 {pool['build']}"]
    for name, label in source_names.items():
        source = sources.get(name)
        if isinstance(source, dict):
            status = source.get("status") or "未标注"
            date_stamp = source.get("date")
            scope = [status_labels.get(status, status)]
            if name in metadata.get("stats_refresh_failed", ()):
                scope.insert(0, "沿用缓存")
            if source.get("region"):
                scope.append({"CN": "国服", "GLOBAL": "全球汇总"}.get(source["region"], source["region"]))
            if source.get("mode"):
                scope.append({"arena": "普通", "underground": "地下"}.get(source["mode"], source["mode"]))
            if source.get("window_days"):
                scope.append(f"近{source['window_days']}天")
            context = " ".join(filter(None, scope))
            parts.append(label + (f" {context}" if context else "") + (f"（{date_stamp}）" if date_stamp else ""))
        elif source:
            parts.append(f"{label} {source}")
    if metadata.get("refresh_errors"):
        parts.append("刷新有未完成项，保留上次统计")
    return "   ·   ".join(parts)


class ArenaWindow:
    def __init__(self, root, snapshot_loader, ranker, *, rules, refresh=None, ocr=None,
                 import_stats=None, state_path=None, live_toggle=None, hide_panel=None, mode_changed=None,
                 history=None, load_strip=None, load_card=None, launch_game=None, request_tactical_review=None,
                 floating_actions=(), check_updates=None, update_version="", announcements=None):
        self.root = root
        self.snapshot_loader = snapshot_loader
        self.ranker = ranker
        self.rules = rules
        self.refresh = refresh
        self.ocr = ocr
        self.import_stats = import_stats
        self.live_toggle = live_toggle
        self.hide_panel = hide_panel
        self.mode_changed = mode_changed
        self.launch_game = launch_game
        self.request_tactical_review = request_tactical_review
        self.floating_actions = floating_actions
        self.check_updates = check_updates
        self.announcements = announcements
        self.update_version = update_version
        self.history = history
        self.history_view = None
        self.view_name = "draft"
        self.load_strip = load_strip
        self.session = DraftSession(state_path)
        self.jobs = queue.Queue()
        self.active_job = False
        self.revision = 0
        self.ranked = []
        self.replacing = None
        self.deck_row_ids = []
        self.snapshot = snapshot_loader()
        self.lookup = CardLookup(self.snapshot.get("cards", []))
        self.history_cards = self._history_card_catalog()
        self.card_hover = CardHover(root, self._card_details, load_strip=load_strip, load_card=load_card)
        self.hero = tk.StringVar(value=self.session.hero)
        self.mode = tk.StringVar(value=self.session.mode)
        self.top = tk.BooleanVar(value=live_toggle is None)
        self.live_status = tk.StringVar(value="正在启动自动识别…")
        self.live_enabled = tk.BooleanVar(value=True)
        self.live_offers = None
        self.source_status = tk.StringVar()
        self.info = tk.StringVar()
        self.deck_count = tk.StringVar()
        self.curve = tk.StringVar()
        self.option_values = [tk.StringVar() for _ in range(3)]
        self.option_inputs = []
        self.job_buttons = []
        self._layout()
        self._show_sources()
        self._show_deck()
        self._placeholder("输入游戏里出现的三组选项，然后比较推荐。")
        self.report(self.session.load_error or "准备选牌")
        if self.history is not None:
            self.show_history()
        if os.name == "nt":
            root.update_idletasks()
            apply_native_opacity(int(root.wm_frame(), 0), MAIN_OPACITY)

    def _history_card_catalog(self):
        if self.history is None:
            return {}
        from arena_battle_catalog import complete_battle_catalog

        return {str(card["id"]).casefold(): card for card in complete_battle_catalog(self.snapshot.get("cards", []))}

    def _card_details(self, card_id):
        key = str(card_id)
        return self.lookup.cards.get(key) or self.history_cards.get(key.casefold())

    def _styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TCombobox", foreground=TEXT, fieldbackground=FIELD, background=FIELD,
                        arrowcolor=ACCENT, bordercolor=OUTLINE, lightcolor=FIELD, darkcolor=FIELD,
                        insertcolor=TEXT, padding=7, font=(FONT, 10))
        style.map("TCombobox", bordercolor=[("focus", ACCENT_BORDER)], fieldbackground=[("readonly", FIELD)],
                  selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)])
        self.scroll_style = style_scrollbar(self.root)
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", BG)
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 10))

    def _label(self, parent, text="", *, variable=None, level=10, color=TEXT, surface=PANEL,
               bold=False, **kwargs):
        return tk.Label(parent, text=text, textvariable=variable, bg=surface, fg=color,
                        font=(FONT, level, "bold" if bold else "normal"), anchor="w",
                        justify="left", **kwargs)

    def _button(self, parent, text, command, *, primary=False):
        color = ACCENT if primary else TEXT
        return tk.Button(parent, text=text, command=command, bg=ACCENT_SURFACE if primary else FIELD,
                         fg=color, activebackground=OUTLINE, activeforeground=TEXT,
                         disabledforeground="#93a4aa", font=(FONT, 10, "bold" if primary else "normal"),
                         relief="flat", padx=12, pady=5, borderwidth=0, cursor="hand2",
                         highlightthickness=1, highlightbackground=ACCENT_BORDER if primary else OUTLINE,
                         highlightcolor=ACCENT)

    def _layout(self):
        root = self.root
        root.title("炉石传说竞技场选牌助手")
        root.configure(bg=BG)
        root.attributes("-topmost", self.top.get(), "-alpha", MAIN_OPACITY)
        available_width = root.winfo_screenwidth() - 48
        available_height = root.winfo_screenheight() - 80
        min_width = min(1000 if self.history else 780, available_width)
        min_height = min(600, available_height)
        root.minsize(min_width, min_height)
        width = min(1440 if self.history else 1120, available_width)
        height = min(860, available_height)
        root.geometry(f"{width}x{height}")
        self._styles()

        header = tk.Frame(root, bg=BG, padx=17, pady=13)
        header.pack(fill="x")
        brand = tk.Frame(header, bg=BG)
        brand.pack(side="left")
        tk.Frame(brand, bg=ACCENT, width=4, height=27).pack(side="left", padx=(0, 9))
        self._label(brand, "竞技场助手", level=19, bold=True, surface=BG).pack(side="left")
        tools = tk.Menubutton(header, text="工具 ▾", bg=FIELD, fg=TEXT, activebackground=OUTLINE,
                              activeforeground=TEXT, font=(FONT, 10), padx=10, pady=6,
                              relief="flat", cursor="hand2", highlightthickness=1, highlightbackground=OUTLINE)
        menu = tk.Menu(tools, tearoff=False, bg=PANEL, fg=TEXT, activebackground=ACCENT_SURFACE,
                       activeforeground=ACCENT, selectcolor=ACCENT, relief="flat", font=(FONT, 10))
        menu.add_checkbutton(label="窗口置顶", variable=self.top, command=self._toggle_top)
        if self.refresh:
            menu.add_command(label="刷新卡池数据", command=self._refresh)
        if self.import_stats:
            menu.add_command(label="导入统计表（Excel / CSV）", command=self._import)
        if self.history is not None:
            menu.add_command(label="导出近 14 天 Excel", command=lambda: self.export_history_excel(all_runs=True))
        if self.check_updates:
            menu.add_command(label="检查更新", command=self.check_updates)
        if self.announcements:
            menu.add_command(label="更新公告", command=self.announcements.show)
        if self.floating_actions:
            menu.add_separator()
            for caption, action in self.floating_actions:
                menu.add_command(label=caption, command=action)
        if self.hide_panel:
            menu.add_separator()
            menu.add_command(label="隐藏主面板" if sys.platform == "darwin" else "收进托盘", command=self.hide_panel)
        tools.configure(menu=menu)
        tools.pack(side="right")
        if self.launch_game:
            self._button(header, "打开炉石", self._open_game, primary=True).pack(side="right", padx=(0, 7))
        if self.history is not None:
            navigation = tk.Frame(header, bg=BG)
            navigation.pack(side="left", padx=(20, 0))
            self.draft_nav = self._button(navigation, "选牌工作台", self.show_draft)
            self.history_nav = self._button(navigation, "竞技场记录", self.show_history, primary=True)
            for action in (self.history_nav, self.draft_nav):
                action.pack(side="left", padx=(0, 4))
            self._button(header, "导出套牌", self._export_deck).pack(side="right", padx=(0, 7))
            excel_button = self._button(header, "导出对局 Excel", self.export_history_excel)
            excel_button.pack(side="right", padx=(0, 7))
            self.job_buttons.append(excel_button)

        if self.live_toggle or self.check_updates or self.announcements:
            status = glass_frame(root, bg=BG, edge=HAIRLINE, padx=12, pady=5)
            status.pack(fill="x", side="bottom", padx=16, pady=(0, 9))
        if self.check_updates:
            update_button = self._button(status, "检查更新", self.check_updates, primary=True)
            update_button.configure(font=(FONT, 9, "bold"), padx=9, pady=2)
            update_button.pack(side="right")
            if self.update_version:
                self._label(status, self.update_version, level=9, color=MUTED, surface=BG).pack(
                    side="right", padx=(8, 10))
        if self.announcements:
            news = self._button(status, "更新公告", self.announcements.show)
            news.configure(font=(FONT, 9, "bold"), padx=9, pady=2)
            news.pack(side="right", padx=(6, 0))
            self.announcements.bind_button(news)
        if self.live_toggle:
            tk.Checkbutton(status, text="自动浮层", variable=self.live_enabled,
                           command=lambda: self.live_toggle(self.live_enabled.get()), bg=BG, fg=TEXT,
                           selectcolor=FIELD, activebackground=BG, activeforeground=TEXT, font=(FONT, 9),
                           highlightthickness=0).pack(side="left", padx=(0, 8))
            self._label(status, variable=self.live_status, level=9, color=ACCENT, surface=BG).pack(side="left")

        self.page_host = tk.Frame(root, bg=BG)
        self.page_host.pack(fill="both", expand=True)
        self.draft_page = tk.Frame(self.page_host, bg=BG)
        self.draft_page.pack(fill="both", expand=True)

        sources = glass_frame(self.draft_page, padx=10, pady=7)
        sources.pack(fill="x", padx=16)
        sources.grid_columnconfigure(0, weight=1)
        source_label = self._label(sources, variable=self.source_status, level=9, color=MUTED, wraplength=480)
        source_label.grid(row=0, column=0, sticky="nsew")
        if self.refresh:
            refresh_button = self._button(sources, "刷新数据", self._refresh)
            refresh_button.grid(row=0, column=1, padx=(4, 0))
            self.job_buttons.append(refresh_button)
        if self.import_stats:
            import_button = self._button(sources, "导入 Excel / CSV", self._import)
            import_button.grid(row=0, column=2, padx=(4, 0))
            self.job_buttons.append(import_button)
        source_label.bind("<Configure>", lambda event: source_label.configure(wraplength=max(220, event.width)))

        if self.live_toggle:
            self.live_fill = self._button(sources, "填入最近识别", self._fill_live_offers)
            self.live_fill.grid(row=0, column=3, padx=(4, 0))
            self.live_fill.configure(state="disabled")

        footer = self._label(self.draft_page, variable=self.info, color=GOLD, surface=BG, level=9, wraplength=720,
                             padx=16, pady=5)
        footer.pack(fill="x", side="bottom")
        footer.bind("<Configure>", lambda event: footer.configure(wraplength=max(450, event.width - 32)))

        body = tk.Frame(self.draft_page, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=12)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        left = glass_frame(body, padx=12, pady=10, width=330)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self._layout_inputs(left)
        self._layout_results(body)

        self.option_inputs[0].focus_set()
        root.bind("<Control-Return>", lambda event: self._rank() if self.view_name == "draft" else None)
        root.bind("<Control-z>", lambda event: self._undo() if self.view_name == "draft" else None)

    def _mark_view(self, view):
        self.view_name = view
        for name, button in (("draft", self.draft_nav), ("history", self.history_nav)):
            selected = name == view
            button.configure(bg=ACCENT_SURFACE if selected else FIELD, fg=ACCENT if selected else TEXT,
                             highlightbackground=ACCENT_BORDER if selected else OUTLINE)

    def show_history(self):
        if self.history is None:
            return
        self.card_hover.hide()
        if self.history_view is None:
            self.history_view = HistoryView(self.page_host, self.history, self.card_hover, load_strip=self.load_strip,
                                            request_tactical_review=self.request_tactical_review)
        self.draft_page.pack_forget()
        self.history_view.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self._mark_view("history")
        self.history_view.refresh()

    def show_draft(self):
        if self.history_view is None:
            return
        self.card_hover.hide()
        self.history_view.pack_forget()
        self.draft_page.pack(fill="both", expand=True)
        self._mark_view("draft")
        self.option_inputs[0].focus_set()

    def _open_game(self):
        try:
            self.launch_game()
        except OSError as error:
            messagebox.showerror("无法打开炉石", str(error), parent=self.root)

    def _export_deck(self):
        if self.view_name == "history" and self.history_view is not None:
            cards = self.history_view.deck_ids
        else:
            cards = self.session.deck
        if not cards:
            messagebox.showinfo("导出套牌", "先选一轮已有完整牌表的竞技场记录。", parent=self.root)
            return
        destination = filedialog.asksaveasfilename(parent=self.root, title="导出竞技场套牌",
                                                   initialfile="竞技场套牌.csv", defaultextension=".csv",
                                                   filetypes=[("套牌 CSV", "*.csv")])
        if not destination:
            return
        try:
            with Path(destination).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("卡牌", "卡牌 ID", "法力值", "数量"))
                for card_id, count in Counter(cards).items():
                    card = self._card_details(card_id) or {}
                    writer.writerow((card.get("name") or card.get("name_en") or card_id,
                                     card_id, card.get("cost"), count))
        except OSError as error:
            messagebox.showerror("保存套牌失败", str(error), parent=self.root)

    def export_history_excel(self, *, all_runs=False):
        if self.history is None or self.active_job:
            return
        if self.view_name != "history":
            self.show_history()
        selected = self.history_view.selected_record if self.history_view is not None else None
        run_id = (selected or {}).get("run_id")
        if not all_runs and not run_id:
            messagebox.showinfo("导出对局 Excel", "请选择一轮竞技场记录。", parent=self.root)
            return
        title = "导出近 14 天竞技场记录" if all_runs else "导出所选竞技场记录"
        destination = filedialog.asksaveasfilename(
            parent=self.root, title=title, initialfile="竞技场记录.xlsx",
            defaultextension=".xlsx", filetypes=[("Excel 工作簿", "*.xlsx")],
        )
        if not destination:
            return
        catalog = {card["id"]: card for card in self.history_cards.values()}
        catalog.update(self.lookup.cards)

        def save():
            from arena_history_export import export_history

            summaries = self.history.list_runs(days=14) if all_runs else ({"run_id": run_id},)
            runs = [record for summary in summaries if (record := self.history.get_run(summary["run_id"]))]
            if not runs:
                raise ValueError("没有可导出的竞技场记录。")
            return export_history(destination, runs, cards=catalog)

        def saved(path):
            messagebox.showinfo("已导出 Excel", f"文件已保存到\n{path}", parent=self.root)

        self._start_job("正在导出竞技场记录…", save, saved,
                        failed=lambda text: messagebox.showerror("导出 Excel 失败", text, parent=self.root))

    def set_live_status(self, message, enabled):
        self.live_status.set(message)
        self.live_enabled.set(enabled)

    def set_live_offers(self, ids):
        if self.live_toggle:
            complete = len(ids) == 3 and all(card in self.lookup.labels for card in ids)
            self.live_offers = tuple(ids) if complete else None
            self.live_fill.configure(state="normal" if complete else "disabled")

    def _fill_live_offers(self):
        if self.live_offers:
            for field, card in zip(self.option_values, self.live_offers):
                field.set(self.lookup.labels[card])
            self.report("已填入最近一次识别的候选牌。请核对当前轮次及职业，再比较推荐。")

    def set_snapshot(self, snapshot):
        self.snapshot = snapshot
        self.lookup = CardLookup(snapshot.get("cards", []))
        self.history_cards = self._history_card_catalog()
        self.card_hover.hide()
        self._invalidate()
        self._show_sources()
        self._show_deck()

    def _layout_inputs(self, parent):
        context = tk.Frame(parent, bg=PANEL)
        context.pack(fill="x")
        for col, (label, values, variable) in enumerate((
                ("职业", CLASSES, self.hero), ("竞技场模式", MODES, self.mode))):
            context.grid_columnconfigure(col, weight=1)
            self._label(context, label, color=MUTED).grid(row=0, column=col, sticky="w", padx=(0, 4))
            select = ttk.Combobox(context, values=list(values), textvariable=variable, state="readonly", width=12)
            select.grid(row=1, column=col, sticky="ew", padx=(0, 4))
            select.bind("<<ComboboxSelected>>", self._context_changed)

        title = "卡名或卡牌 ID。连选卡牌用 + 连接。"
        self._label(parent, title, color=MUTED, level=9).pack(fill="x", pady=(13, 3))
        for index, variable in enumerate(self.option_values):
            row = tk.Frame(parent, bg=PANEL)
            row.pack(fill="x", pady=3)
            self._label(row, f"选项 {index + 1}", color=MUTED, level=9).pack(side="left", padx=(0, 8))
            box = ttk.Combobox(row, textvariable=variable, width=25, font=(FONT, 10))
            box.pack(side="left", fill="x", expand=True)
            box.configure(postcommand=lambda i=index: self._suggest(i))
            box.bind("<KeyRelease>", lambda event, i=index: self._filter_key(event, i))
            box.bind("<<ComboboxSelected>>", lambda event, i=index: self._suggest(i))
            variable.trace_add("write", lambda *_: self._invalidate())
            self.option_inputs.append(box)

        actions = tk.Frame(parent, bg=PANEL)
        actions.pack(fill="x", pady=(8, 7))
        self._button(actions, "比较推荐", self._rank, primary=True).pack(side="left")
        if self.ocr:
            ocr_button = self._button(actions, "识别剪贴板截图", self._ocr)
            ocr_button.pack(side="right")
            self.job_buttons.append(ocr_button)

        tk.Frame(parent, bg=HAIRLINE, height=1).pack(fill="x", pady=(3, 7))
        self._label(parent, variable=self.deck_count, level=13, bold=True).pack(fill="x")
        self._label(parent, variable=self.curve, color=MUTED, level=9, wraplength=264).pack(fill="x", pady=(0, 4))
        self.deck_actions = tk.Frame(parent, bg=PANEL)
        self.deck_actions.pack(fill="x", side="bottom", pady=(8, 0))
        self.undo_button = self._button(self.deck_actions, "撤销上次选择", self._undo)
        self.undo_button.pack(side="left")
        self._button(self.deck_actions, "新建选牌", self._reset).pack(side="right")
        self.replace_button = self._button(parent, "地下重选：换下所选牌", self._stage_replacement)
        deck_region = glass_frame(parent, bg=FIELD, edge=HAIRLINE)
        deck_region.pack(fill="both", expand=True)
        self.deck_list = tk.Listbox(deck_region, bg=FIELD, fg=TEXT, activestyle="none", height=6, exportselection=False,
                                    relief="flat", font=(FONT, 10), highlightthickness=0,
                                    selectbackground=ACCENT, selectforeground=BG)
        deck_scroll = ttk.Scrollbar(deck_region, command=self.deck_list.yview, style=self.scroll_style)
        self.deck_list.configure(yscrollcommand=deck_scroll.set)
        self.deck_list.pack(fill="both", expand=True, side="left")
        self.deck_list.bind("<Motion>", self._hover_draft_card)
        self.deck_list.bind("<Leave>", lambda _: self.card_hover.dismiss(self.deck_list))
        deck_scroll.pack(fill="y", side="right")

    def _layout_results(self, parent):
        results = glass_frame(parent, padx=10, pady=10)
        results.grid(row=0, column=1, sticky="nsew")
        self._label(results, "推荐", level=14, bold=True).pack(fill="x", padx=3, pady=(0, 6))
        priority_criteria = (f"致胜优先条件   单项联动指数 ≥{PRIORITY_INDEX:.1f}   同抽概率 ≥{PRIORITY_PROBABILITY:.0%}\n"
                             f"基础分 ≥{PRIORITY_QUALITY:g}   联动置信度 ≥{PRIORITY_CONFIDENCE:.0%}   数据覆盖 ≥50%")
        self._label(results, priority_criteria, color=MUTED, level=9).pack(fill="x", padx=3, pady=(0, 7))
        self.canvas = tk.Canvas(results, bg=PANEL, highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(results, command=self.canvas.yview, style=self.scroll_style)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.results = tk.Frame(self.canvas, bg=PANEL)
        window = self.canvas.create_window(0, 0, window=self.results, anchor="nw")
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(window, width=event.width))
        self.results.bind("<Configure>", lambda event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        parent.bind_all("<MouseWheel>", self._scroll, add="+")

    def _scroll(self, event):
        if str(event.widget).startswith(str(self.canvas)):
            self.card_hover.hide()
            if event.delta:
                ticks = max(1, abs(event.delta) // 120)
                self.canvas.yview_scroll(-ticks if event.delta > 0 else ticks, "units")

    def _toggle_top(self):
        self.root.attributes("-topmost", self.top.get())

    def _show_sources(self):
        summary = source_summary(self.snapshot.get("metadata", {}))
        self.source_status.set(summary)

    def report(self, message):
        self.info.set(message)

    def _persist(self):
        try:
            self.session.save()
        except OSError:
            self.report("选牌进度已保留在当前窗口，写入保存文件失败。")

    def _candidate_text(self):
        return tuple(variable.get() for variable in self.option_values)

    def _suggest(self, index):
        value = self.option_values[index].get()
        parts = GROUP_SEPARATOR.split(value)
        prefix = " + ".join(part.strip() for part in parts[:-1]) + " + " if len(parts) > 1 else ""
        options = self.lookup.suggestions(parts[-1], CLASSES[self.hero.get()])
        self.option_inputs[index].configure(values=[prefix + option for option in options])

    def _filter_key(self, event, index):
        if event.keysym not in ("Down", "Up", "Return", "Escape", "Tab"):
            self._suggest(index)

    def _show_deck(self):
        self.card_hover.dismiss(self.deck_list)
        deck = self.session.deck
        if self.replacing:
            self.deck_count.set("待换下：" + self.lookup.name(self.replacing))
        else:
            self.deck_count.set(f"已选 {len(deck)} / {DECK_SIZE} 张")
        self.undo_button.configure(state="normal" if deck else "disabled")
        if self.session.mode == "地下竞技场" and len(deck) == DECK_SIZE and len(self.session.replacements) < 5:
            if not self.replace_button.winfo_manager():
                self.replace_button.pack(fill="x", side="bottom", after=self.deck_actions, pady=(8, 0))
            title = "取消地下重选" if self.replacing else "地下重选：换下所选牌"
            self.replace_button.configure(text=title)
        else:
            self.replace_button.pack_forget()
        self.deck_list.delete(0, "end")
        self.deck_row_ids = []
        buckets = Counter()
        sorted_cards = []
        for card_id, copies in Counter(deck).items():
            card = self.lookup.cards.get(card_id, {})
            cost = card.get("cost")
            if isinstance(cost, int) and cost >= 0:
                buckets[min(cost, 7)] += copies
            else:
                cost = None
            sorted_cards.append((cost if cost is not None else 999, self.lookup.name(card_id), card_id, copies))
        for cost, name, card_id, copies in sorted(sorted_cards):
            self.deck_list.insert("end", f"  {cost if cost < 999 else '—'}费   {name} ×{copies}")
            self.deck_row_ids.append(card_id)
        low = sum(buckets[cost] for cost in range(3))
        middle = sum(buckets[cost] for cost in (3, 4))
        high = sum(buckets[cost] for cost in (5, 6, 7))
        unknown = len(deck) - (low + middle + high)
        self.curve.set(f"0–2费 {low}   3–4费 {middle}   5费以上 {high}"
                       + (f"   费用未知 {unknown}" if unknown else ""))

    def _hover_draft_card(self, event):
        index = self.deck_list.nearest(event.y)
        box = self.deck_list.bbox(index)
        if (0 <= index < len(self.deck_row_ids) and box and box[1] <= event.y < box[1] + box[3]):
            self.card_hover.request(self.deck_list, self.deck_row_ids[index], event.x_root, event.y_root)
        else:
            self.card_hover.dismiss(self.deck_list)

    def _clear_results(self):
        for widget in self.results.winfo_children():
            widget.destroy()
        self.canvas.yview_moveto(0)

    def _placeholder(self, message):
        self._clear_results()
        self._label(self.results, message, color=MUTED, wraplength=380, padx=10, pady=10).pack(fill="x")

    def _invalidate(self):
        self.revision += 1
        if self.ranked:
            self.ranked = []
            self._placeholder("选项或牌库已变更，请重新比较推荐。")

    def _context_changed(self, _event=None):
        hero, mode = self.hero.get(), self.mode.get()
        if (hero, mode) == (self.session.hero, self.session.mode):
            return
        if self.session.deck and not messagebox.askyesno("切换选牌环境", "切换职业或模式会清空当前进度。继续吗？",
                                                        parent=self.root):
            self.hero.set(self.session.hero)
            self.mode.set(self.session.mode)
            return
        self.session.hero, self.session.mode = hero, mode
        if self.mode_changed:
            self.mode_changed(MODES[mode])
        self._reset(confirm=False)

    def _reset(self, *, confirm=True):
        if confirm and self.session.deck and not messagebox.askyesno(
                "新建选牌", "清空当前选牌进度吗？", parent=self.root):
            return
        self.session.history.clear()
        self.session.replacements.clear()
        self.replacing = None
        self._invalidate()
        for variable in self.option_values:
            variable.set("")
        self._show_deck()
        self._placeholder("输入游戏里出现的三组选项，然后比较推荐。")
        self.report("已开启新的选牌记录。")
        self._persist()

    def _undo(self):
        if self.replacing:
            self._stage_replacement()
            return
        if not self.session.history:
            return
        last = self.session.undo()
        self._invalidate()
        self._show_deck()
        self.report("已撤销：" + "、".join(self.lookup.name(card_id) for card_id in last))
        self._persist()

    def _stage_replacement(self):
        if self.replacing:
            self.replacing = None
            self._invalidate()
            self._show_deck()
            self.report("已取消地下重选。")
            return
        selection = self.deck_list.curselection()
        if not selection:
            self.report("请先在牌库列表中点击要换下的牌。")
            return
        self.replacing = self.deck_row_ids[selection[0]]
        self._invalidate()
        self._show_deck()
        self.report("输入三张换入候选牌，比较后记入实际换入的一张。")

    def _rank(self):
        self._invalidate()
        class_name, mode = CLASSES[self.hero.get()], MODES[self.mode.get()]
        try:
            offers = self.lookup.groups(self._candidate_text(), class_name)
            deck = self.session.deck
            if self.replacing:
                deck.remove(self.replacing)
            remaining = DECK_SIZE - len(deck)
            if remaining <= 0:
                raise ValueError("当前牌库已满，可以撤销上次选择或开启新的一轮。")
            if any(len(group) > remaining for group in offers):
                raise ValueError(f"当前只剩 {remaining} 个牌位，请核对选项中的连选卡牌。")
            outside = {card_id for group in offers for card_id in group
                       if self.lookup.pool(card_id) == "outside_known_sets"}
            if outside:
                names = "、".join(sorted(self.lookup.name(card_id) for card_id in outside))
                if not messagebox.askyesno("核对候选卡牌", f"以下卡牌未列入已知轮换：{names}。"
                                           "请核对它们确实出现在游戏候选中。继续比较吗？", parent=self.root):
                    self.report("请核对游戏里的候选名称或卡牌 ID。")
                    return
            self.ranked = self.ranker(offers, deck, self.snapshot.get("cards", []),
                                      self.snapshot.get("stats", []), self.rules, class_name=class_name,
                                      mode=mode, deck_size=DECK_SIZE)
        except (ValueError, KeyError) as exc:
            self.report(str(exc))
            return
        self._clear_results()
        any_evidence = any(row["coverage"] for row in self.ranked)
        for position, row in enumerate(self.ranked):
            self._show_result(row, position == 0 and any_evidence)
        if self.ranked:
            if any_evidence:
                self.report("在游戏中选牌后，用对应的“记入选项”按钮记录实际选择。")
            else:
                self.report("三组选项都缺少直接统计。分差来自已建模的联动和曲线。")
        else:
            self._placeholder("当前数据无法给出推荐。")
            self.report("请确认卡牌名称和来源数据。")

    def _show_result(self, row, first):
        block = glass_frame(self.results, bg=FIELD, edge=ACCENT_BORDER if first else HAIRLINE, padx=9, pady=7)
        block.pack(fill="x", pady=(0, 7))
        top = tk.Frame(block, bg=FIELD)
        top.pack(fill="x")
        ids = row["ids"]
        index = row["offer_index"] + 1
        names = " + ".join(self.lookup.name(card_id) for card_id in ids)
        mark = row.get("priority")
        score_chip = GlassChip(top, font=(FONT, 12, "bold"), surface=FIELD)
        score_chip.show(f"{row['score']:.1f} 分", color=ACCENT if first else TEXT,
                        fill=ACCENT_SURFACE if first else PANEL, edge=ACCENT_BORDER if first else OUTLINE)
        score_chip.pack(side="left")
        if mark:
            priority_chip = GlassChip(top, font=(FONT, 9), surface=FIELD)
            priority_chip.show("致胜点优先", color=GOLD, fill=ALERT_SURFACE, edge=OUTLINE)
            priority_chip.pack(side="left", padx=(6, 0))
        self._button(top, f"记入选项 {index}", lambda: self._commit(row), primary=first).pack(side="right")
        title = self._label(block, f"选项 {index} · {names}", level=11, bold=True, surface=FIELD, wraplength=330)
        title.pack(fill="x")
        title.bind("<Configure>", lambda event: title.configure(wraplength=max(150, event.width)))
        if len(ids) == 1:
            title.configure(cursor="question_arrow")
            self.card_hover.bind(title, ids[0])
        coverage = row.get("coverage", 0)
        summary = (f"基础 {row.get('base_score', 0):.1f}  ·  曲线 {row.get('curve_bonus', 0):+.1f}  ·  "
                   f"联动 {row.get('synergy_bonus', 0):+.1f}")
        if row.get("mechanic_bonus"):
            summary += f"  ·  机制 {row['mechanic_bonus']:+.1f}"
        summary += f"  ·  直接数据覆盖 {coverage:.0%}"
        self._result_line(block, summary, ACCENT if first else MUTED)
        for note in row.get("curve_notes", ()):
            self._result_line(block, note)
        for card in row.get("cards", []):
            name = self.lookup.name(card["id"])
            if self.load_strip:
                card_strip(block, self.card_hover, card["id"], load_strip=self.load_strip).pack(fill="x", pady=(4, 0))
            low = card.get("sample_size")
            pick_count = card.get("pick_sample_size")
            pool_alert = POOL_ALERT.get(self.lookup.pool(card["id"]))
            metrics = [f"{name}：套牌胜率 {percent(card.get('win_rate'))}",
                       f"选取率 {percent(card.get('pick_rate'))}",
                       f"HearthArena {card['tier']:.0f}" if card.get("tier") is not None else "HearthArena 缺评分"]
            if card.get("deck_rate") is not None:
                metrics.append(f"入套率 {percent(card['deck_rate'])}")
            if low is not None:
                metrics.append(f"胜率样本 {low:,}")
            if pick_count is not None:
                metrics.append(f"选取样本 {pick_count:,}")
            if pool_alert:
                metrics.append(pool_alert)
            details = self._result_line(block, "  ·  ".join(metrics))
            details.configure(cursor="question_arrow")
            self.card_hover.bind(details, card["id"])
        for note in row.get("mechanic_notes", ()):
            self._result_line(block, note)
        for synergy in row.get("synergies", []):
            self._result_line(block, (f"{synergy['label']}：看 {synergy.get('draws', '—')} 张时同抽 "
                                      f"{percent(synergy.get('probability'))}"
                                      f"，提升 {percent(synergy.get('increase'))}"
                                      f"，性价比 {percent(synergy.get('efficiency'))}"
                                      f"，联动指数 {synergy.get('index', 0):.1f}"), GOLD if mark else MUTED)

    def _result_line(self, block, value, color=MUTED):
        line = self._label(block, value, level=9, surface=FIELD, color=color, wraplength=380)
        line.pack(fill="x", pady=(2, 0))
        line.bind("<Configure>", lambda event: line.configure(wraplength=max(150, event.width)))
        return line

    def _commit(self, row):
        if row not in self.ranked:
            return
        try:
            if self.replacing:
                self.session.replace(self.replacing, row["ids"][0])
                self.replacing = None
            else:
                self.session.commit(row["ids"])
        except ValueError as exc:
            self.report(str(exc))
            return
        names = "、".join(self.lookup.name(card_id) for card_id in row["ids"])
        self._invalidate()
        for variable in self.option_values:
            variable.set("")
        self._show_deck()
        self._placeholder("牌库已满。" if len(self.session.deck) == DECK_SIZE else "输入下一轮的三组选项。")
        self.option_inputs[0].focus_set()
        self.report(f"已记入：{names}")
        self._persist()

    def _start_job(self, banner, operation, completed, *, failed=None):
        if self.active_job:
            return
        self.active_job = True
        for button in self.job_buttons:
            button.configure(state="disabled")
        self.report(banner)

        def run():
            try:
                self.jobs.put((True, operation()))
            except Exception as exc:
                self.jobs.put((False, exc))

        def poll():
            try:
                ok, result = self.jobs.get_nowait()
            except queue.Empty:
                self.root.after(80, poll)
                return
            self.active_job = False
            for button in self.job_buttons:
                button.configure(state="normal")
            if ok:
                completed(result)
            else:
                text = str(result) or "操作失败，请稍后再试。"
                self.report(text)
                if failed:
                    failed(text)

        threading.Thread(target=run, daemon=True).start()
        self.root.after(80, poll)

    def _refresh(self):
        self._reload_job("正在刷新数据…", self.refresh, "已刷新数据")

    def _import(self):
        path = filedialog.askopenfilename(parent=self.root, title="导入竞技场统计表",
                                          filetypes=[("统计表（Excel、CSV）", "*.xlsx *.xls *.csv"),
                                                     ("Excel 工作簿", "*.xlsx *.xls"), ("CSV 统计表", "*.csv")])
        if path:
            self._reload_job("正在导入统计…", lambda: self.import_stats(path), "统计导入成功")

    def _reload_job(self, banner, operation, success):
        def fetch():
            result = operation()
            if isinstance(result, dict) and "cards" in result and "stats" in result:
                return result
            return self.snapshot_loader()

        def loaded(snapshot):
            self.snapshot = snapshot
            self.lookup = CardLookup(snapshot.get("cards", []))
            self._invalidate()
            self._show_sources()
            self._show_deck()
            errors = snapshot.get("metadata", {}).get("refresh_errors")
            if errors:
                self.report("继续使用已加载数据。" + "。".join(str(error) for error in errors))
            else:
                self.report(success)

        self._start_job(banner, fetch, loaded)

    def _ocr(self):
        class_name = CLASSES[self.hero.get()]
        revision = self.revision
        cards = self.snapshot.get("cards", [])

        def recognized(ids):
            if revision != self.revision:
                self.report("截图识别完成时当前选项已变更，请重新识别。")
                return
            if len(ids) != 3 or any(str(card_id) not in self.lookup.labels for card_id in ids):
                self.report("截图未能识别为三张已知卡牌，请手动核对。")
                return
            for variable, card_id in zip(self.option_values, ids):
                variable.set(self.lookup.labels[str(card_id)])
            self.report("已填入识别结果。请与游戏中的三张牌核对，再比较推荐。")

        self._start_job("正在识别剪贴板截图…", lambda: self.ocr(cards, class_name), recognized)


def launch(snapshot_loader, ranker, *, rules, refresh=None, ocr=None, import_stats=None, state_path=None,
           history=None, load_strip=None, load_card=None):
    root = tk.Tk()
    panel = ArenaWindow(root, snapshot_loader, ranker, rules=rules, refresh=refresh, ocr=ocr,
                        import_stats=import_stats, state_path=state_path, history=history,
                        load_strip=load_strip, load_card=load_card)
    if refresh:
        from arena_stats_refresh import start_background
        start_background(panel, refresh)
    root.mainloop()
