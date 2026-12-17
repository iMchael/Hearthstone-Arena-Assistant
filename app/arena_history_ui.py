"""Read-only run history and shared localized card hover for the Arena panel."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import html
import re
import sqlite3
import tkinter as tk
from tkinter import font as tkfont, ttk
import unicodedata

from PIL import Image, ImageChops, ImageOps, ImageTk

from arena_glass import (
    ACCENT, ACCENT_BORDER, ACCENT_SURFACE, ALERT, BASE, FONT, HAIRLINE,
    MUTED, OUTLINE, PANEL, RAISED, TEXT, glass_frame, style_scrollbar,
)
from arena_deck_model import make_deck_model
from arena_history_ingest import _hero_class


CLASS_NAMES = {
    "DEATHKNIGHT": "死亡骑士", "DEMONHUNTER": "恶魔猎手", "DRUID": "德鲁伊", "HUNTER": "猎人",
    "MAGE": "法师", "PALADIN": "圣骑士", "PRIEST": "牧师", "ROGUE": "潜行者", "SHAMAN": "萨满祭司",
    "WARLOCK": "术士", "WARRIOR": "战士", "NEUTRAL": "中立",
}
TYPE_NAMES = {"MINION": "随从", "SPELL": "法术", "WEAPON": "武器", "LOCATION": "地标", "HERO": "英雄"}
MODE_NAMES = {"arena": "普通竞技场", "underground": "地下竞技场"}
OUTCOMES = {"win": "胜利", "loss": "失败", "tie": "平局"}
TABS = ("概览", "构筑", "对局时间线", "复盘")
CN_TIME = timezone(timedelta(hours=8))
STATUS_NAMES = {"completed": "已完成", "ended": "已结束", "finished": "已结束", "active": "进行中",
                "drafting": "选牌中", "in_progress": "进行中", "partial": "记录不全"}
CLASS_COLORS = dict(zip(CLASS_NAMES, ("#9cd8ed", "#9bc98d", "#e4af82", "#bfda83", "#8bcfea",
                                     "#edd27b", "#f2dce0", "#e8bb80", "#8eaae4", "#c1a7df", "#e99f93",
                                     "#afbac6"), strict=True))


def _class_name(value):
    if not value:
        return "职业待核对"
    key = re.sub(r"[^A-Z]", "", str(value).upper())
    return CLASS_NAMES.get(key, str(value))


def _when(value):
    if not value:
        return "时间待核对"
    try:
        time = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (time.astimezone(CN_TIME) if time.tzinfo else time).strftime("%m-%d %H:%M")
    except ValueError:
        return str(value)


def _record_text(run):
    counts = [(run.get("wins") or 0, "胜"), (run.get("losses") or 0, "负")]
    counts.extend((value, label) for value, label in ((run.get("ties"), "平"), (run.get("unknown_results"), "待核对")) if value)
    return "  ".join(f"{value}{label}" for value, label in counts)


def _win_rate(record):
    wins, losses = record.get("wins") or 0, record.get("losses") or 0
    return f"{wins / (wins + losses):.0%}" if wins + losses else "—"


def _search_text(value):
    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


def _label(parent, text, *, color=TEXT, surface=PANEL, size=10, bold=False, wrap=False, **options):
    label = tk.Label(parent, text=text, bg=surface, fg=color, font=(FONT, size, "bold" if bold else "normal"),
                     anchor="w", justify="left", **options)
    if wrap:
        label.configure(wraplength=420)
        label.bind("<Configure>", lambda event: label.configure(wraplength=max(65, event.width - 8)))
    return label


def _button(parent, text, command, *, selected=False):
    return tk.Button(parent, text=text, command=command, cursor="hand2", relief="flat", bd=0,
                     padx=10, pady=5, font=(FONT, 10), highlightthickness=1, highlightcolor=ACCENT,
                     bg=ACCENT_SURFACE if selected else RAISED, fg=ACCENT if selected else TEXT,
                     highlightbackground=ACCENT_BORDER if selected else OUTLINE,
                     activebackground=OUTLINE, activeforeground=TEXT)


def _pick_asset(loader, card_id):
    if not loader or not card_id:
        return None
    try:
        image = loader(card_id)
        return image if isinstance(image, Image.Image) and image.width and image.height else None
    except (OSError, ValueError):
        return None


def _portrait_content(asset):
    image = asset.convert("RGB")
    corners = ((0, 0), (image.width - 1, 0), (0, image.height - 1), (image.width - 1, image.height - 1))
    if not all(min(image.getpixel(point)) >= 247 for point in corners):
        return asset
    white = Image.new("RGB", image.size, "white")
    mask = ImageChops.difference(image, white).convert("L").point(lambda value: 255 if value > 12 else 0)
    box = mask.getbbox()
    if box and (box[2] - box[0]) >= image.width / 2 and (box[3] - box[1]) >= image.height / 2:
        return image.crop(box)
    return asset


class CardHover:
    """A mouse-only inspector contained entirely in the application's main window."""

    def __init__(self, root, card_for, *, load_strip=None, load_card=None):
        self.root = root
        self.card_for = card_for
        self.load_strip = load_strip
        self.load_card = load_card
        self.panel = None
        self.pending = None
        self.source = None
        self.card_id = None
        self.photo = None

    def bind(self, widget, card_id):
        widget.bind("<Enter>", lambda event: self.request(widget, card_id, event.x_root, event.y_root), add="+")
        widget.bind("<Leave>", lambda _: self.dismiss(widget), add="+")
        widget.bind("<Destroy>", lambda _: self.dismiss(widget), add="+")

    def request(self, widget, card_id, screen_x, screen_y):
        if self.source is widget and self.card_id == card_id:
            return
        self.hide()
        if not card_id:
            return
        self.source, self.card_id = widget, card_id
        self.pending = self.root.after(210, self._show, screen_x, screen_y)

    def dismiss(self, widget):
        if widget is self.source:
            self.hide()

    def hide(self):
        try:
            if self.pending is not None:
                self.root.after_cancel(self.pending)
            if self.panel is not None:
                self.panel.destroy()
        except tk.TclError:
            pass
        self.pending, self.panel, self.source, self.card_id, self.photo = None, None, None, None, None

    def _show(self, screen_x, screen_y):
        self.pending = None
        if not self.source or not self.source.winfo_ismapped():
            self.hide()
            return
        card = self.card_for(self.card_id) or {}
        title = card.get("name") or card.get("name_en") or "卡牌名称待核对"
        full = _pick_asset(self.load_card, self.card_id)
        asset = _portrait_content(full) if full is not None else _pick_asset(self.load_strip, self.card_id)
        panel = self.panel = glass_frame(self.root, edge=ACCENT_BORDER, padx=12, pady=9)
        if asset is not None:
            fit = ImageOps.contain(asset.copy().convert("RGBA"), (176, 250) if full is not None else (370, 96))
            self.photo = ImageTk.PhotoImage(fit, master=panel)
            image = tk.Label(panel, image=self.photo, bg=PANEL, borderwidth=0, takefocus=False)
            image.pack(side="left" if full is not None else "top", padx=(0, 12) if full is not None else 0, pady=(0, 5))
        detail = tk.Frame(panel, bg=PANEL)
        detail.pack(fill="both", expand=True)
        self._describe(detail, card, title, 246 if full is not None else 350)
        # Only calculate geometry; do not raise the app or enter a native focus loop.
        panel.update_idletasks()
        if self.panel is not panel:
            return
        width, height = panel.winfo_reqwidth(), panel.winfo_reqheight()
        room_w, room_h = self.root.winfo_width(), self.root.winfo_height()
        if width + 16 > room_w or height + 16 > room_h:
            self.hide()
            return
        px, py = screen_x - self.root.winfo_rootx(), screen_y - self.root.winfo_rooty()
        x = px + 16 if px + width + 24 <= room_w else max(8, px - width - 16)
        y = py + 17 if py + height + 25 <= room_h else max(8, py - height - 15)
        panel.place(x=min(x, room_w - width - 8), y=min(y, room_h - height - 8))
        panel.lift()

    @staticmethod
    def _describe(parent, card, title, width):
        def line(value, size=10, color=MUTED, bold=False):
            text = _label(parent, value, size=size, color=color, bold=bold, pady=3)
            text.configure(wraplength=width)
            text.pack(fill="x")

        line(title, 15, TEXT, True)
        metadata = []
        if isinstance(card.get("cost"), int):
            metadata.append(f"{card['cost']} 费")
        if label := TYPE_NAMES.get(str(card.get("type", "")).upper()):
            metadata.append(label)
        if card.get("classes"):
            metadata.append(" / ".join(_class_name(item) for item in card["classes"]))
        if card.get("type") == "MINION" and isinstance(card.get("attack"), int) and isinstance(card.get("health"), int):
            metadata.append(f"{card['attack']}/{card['health']}")
        if metadata:
            line("  ·  ".join(metadata), color=ACCENT)
        source_text = card.get("text") or card.get("text_en")
        if source_text:
            clean = html.unescape(re.sub(r"</?(?:b|i)>", "", source_text)).replace("[x]", "").strip()
            if clean:
                line(clean, color=TEXT)


def card_strip(parent, hover, card_id, *, load_strip=None, tail="", side=None, origin=None):
    """Show card art behind one localized row and attach the common inspector."""
    row = tk.Canvas(parent, bg=RAISED, height=30, bd=0, highlightthickness=0, cursor="question_arrow")
    body_font, small_font = tkfont.Font(parent, font=(FONT, 10)), tkfont.Font(parent, font=(FONT, 9))
    card = hover.card_for(card_id) or {}
    title = card.get("name") or card.get("name_en") or "名称待核对"
    if origin in {"generated", "created"}:
        title += " · 生成"
    elif origin in {"coin", "game_rule"}:
        title += " · 规则牌"
    asset = _pick_asset(load_strip, card_id)
    last_width = 0

    def draw(event):
        nonlocal last_width
        width = event.width
        if width < 75 or width == last_width:
            return
        last_width = width
        row.delete("all")
        if asset is not None:
            image_width = max(64, round(width * .44))
            strip = ImageOps.fit(asset.convert("RGB"), (image_width, 28), Image.Resampling.LANCZOS)
            alpha = Image.new("L", (image_width, 1))
            alpha.putdata([round(174 * min(1, index / max(1, image_width * .65))) for index in range(image_width)])
            strip.putalpha(alpha.resize((image_width, 28)))
            row.art = ImageTk.PhotoImage(strip, master=row)
            row.create_image(width - 1, 1, anchor="ne", image=row.art)
        leading = side or (str(card["cost"]) if isinstance(card.get("cost"), int) else "—")
        start = max(30, small_font.measure(leading) + 15)
        end = width - (small_font.measure(tail) + 16 if tail else 9)
        row.create_text(7, 15, anchor="w", text=leading, fill=ACCENT if side != "对手" else ALERT, font=small_font)
        name = title
        if body_font.measure(name) > end - start:
            while name and body_font.measure(name + "…") > end - start:
                name = name[:-1]
            name += "…"
        row.create_text(start, 15, anchor="w", text=name, fill=TEXT, font=body_font)
        if tail:
            row.create_text(width - 7, 15, anchor="e", text=tail, fill=TEXT, font=small_font)

    row.bind("<Configure>", draw)
    hover.bind(row, card_id)
    return row


class _ScrollPane(tk.Frame):
    def __init__(self, parent, surface=PANEL):
        super().__init__(parent, bg=surface)
        self.canvas = tk.Canvas(self, bg=surface, width=1, height=1, highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(self, command=self.canvas.yview, style=style_scrollbar(self), takefocus=False)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.content = tk.Frame(self.canvas, bg=surface)
        window = self.canvas.create_window(0, 0, anchor="nw", window=self.content)
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(window, width=event.width))
        self.content.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))


class HistoryView(tk.Frame):
    def __init__(self, parent, history, hover, *, load_strip=None, request_tactical_review=None):
        super().__init__(parent, bg=BASE)
        self.history = history
        self.hover = hover
        self.load_strip = load_strip
        self.request_tactical_review = request_tactical_review
        self.days = 14
        self.runs = []
        self.filtered_runs = []
        self.run_id = None
        self.record = None
        self.active_tab = TABS[0]
        self.match_id = None
        self.review_match_id = None
        self.pending_reviews = {}
        self.tactical_reviews = {}
        self.deck_version = "latest"
        self.deck_measure = "curve"
        self.deck_filter = None
        self.match_deck = None
        self._painted_deck = None
        self.query = tk.StringVar(self)
        self.mode_filter = tk.StringVar(self, value="全部模式")
        self.class_filter = tk.StringVar(self, value="全部职业")
        self._layout()

    @property
    def selected_record(self):
        return self.record

    def _layout(self):
        body = tk.Frame(self, bg=BASE)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, minsize=194, weight=1)
        body.grid_columnconfigure(1, minsize=340, weight=3)
        body.grid_columnconfigure(2, minsize=235, weight=2)
        body.grid_rowconfigure(0, weight=1)
        left = glass_frame(body, padx=9, pady=9)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        left.pack_propagate(False)
        title = tk.Frame(left, bg=PANEL)
        title.pack(fill="x", pady=(0, 5))
        _label(title, "历史轮次", size=14, bold=True).pack(side="left")
        _button(title, "刷新", self.refresh).pack(side="right")
        period = tk.Frame(left, bg=PANEL)
        period.pack(fill="x", pady=(1, 6))
        self.period_buttons = {}
        for days in (7, 14):
            button = _button(period, f"近 {days} 天", lambda n=days: self.set_days(n), selected=days == self.days)
            button.pack(side="left", fill="x", expand=True, padx=(0, 3) if days == 7 else (3, 0))
            self.period_buttons[days] = button

        filters = tk.Frame(left, bg=PANEL)
        filters.pack(fill="x", pady=(0, 5))
        for column, (variable, options, title) in enumerate((
            (self.mode_filter, ["全部模式", *MODE_NAMES.values(), "模式待核对"], "模式"),
            (self.class_filter, ["全部职业", *(label for key, label in CLASS_NAMES.items() if key != "NEUTRAL"), "职业待核对"], "职业"),
        )):
            filters.grid_columnconfigure(column, weight=1, uniform="filter")
            _label(filters, title, size=9, color=MUTED).grid(row=0, column=column, sticky="w")
            chooser = self._selector(filters, variable, options)
            chooser.grid(row=1, column=column, sticky="ew", padx=(0, 3) if column == 0 else (3, 0))
            chooser.bind("<<ComboboxSelected>>", lambda _: self._apply_filters())
        search = tk.Frame(left, bg=PANEL)
        search.pack(fill="x", pady=(0, 6))
        _label(search, "搜索", size=9, color=MUTED).pack(side="left", padx=(0, 4))
        entry = tk.Entry(search, textvariable=self.query, bg=BASE, fg=TEXT, insertbackground=ACCENT,
                         relief="flat", highlightthickness=1, highlightbackground=OUTLINE,
                         highlightcolor=ACCENT_BORDER, font=(FONT, 9), width=5)
        entry.pack(side="left", fill="x", expand=True, ipady=3)
        entry.bind("<Escape>", lambda _: self.query.set(""))
        self.query.trace_add("write", lambda *_: self._apply_filters())
        self.totals = _label(left, "", color=MUTED, size=9, pady=2, wrap=True)
        self.totals.pack(fill="x", pady=(0, 5))
        self.run_list = _ScrollPane(left)
        self.run_list.pack(fill="both", expand=True)

        self.detail = glass_frame(body, padx=12, pady=9)
        self.detail.grid(row=0, column=1, sticky="nsew", padx=(0, 9))
        self.detail.pack_propagate(False)
        self.match_heading = _label(self.detail, "", size=16, bold=True)
        self.match_heading.pack(fill="x", pady=(0, 2))
        self.match_subhead = _label(self.detail, "", color=MUTED, size=9, wrap=True)
        self.match_subhead.pack(fill="x", pady=(0, 7))
        self.tab_row = tk.Frame(self.detail, bg=PANEL)
        self.tab_row.pack(fill="x")
        self.tab_buttons = {}
        for tab in TABS:
            button = _button(self.tab_row, tab, lambda name=tab: self.select_tab(name), selected=tab == self.active_tab)
            button.pack(side="left", padx=(0, 4))
            self.tab_buttons[tab] = button
        self.content = tk.Frame(self.detail, bg=PANEL)
        self.content.pack(fill="both", expand=True, pady=(7, 0))
        self._build_deck(body)
        self.bind_all("<MouseWheel>", self._wheel, add="+")
        self._render_detail()
        self._render_deck()

    @staticmethod
    def _selector(parent, variable, choices):
        style = ttk.Style(parent)
        name = "ArenaHistory.TCombobox"
        style.configure(name, font=(FONT, 9), fieldbackground=BASE, foreground=TEXT,
                        background=RAISED, arrowcolor=ACCENT, padding=3)
        style.map(name, fieldbackground=[("readonly", BASE)], foreground=[("readonly", TEXT)],
                  selectbackground=[("readonly", BASE)], selectforeground=[("readonly", TEXT)])
        return ttk.Combobox(parent, textvariable=variable, values=choices, width=5, state="readonly", style=name)

    def _build_deck(self, body):
        panel = self.deck_panel = glass_frame(body, padx=9, pady=9)
        panel.grid(row=0, column=2, sticky="nsew")
        panel.pack_propagate(False)
        heading = tk.Frame(panel, bg=PANEL)
        heading.pack(fill="x", pady=(0, 5))
        _label(heading, "归档套牌", size=14, bold=True).pack(side="left")
        self.deck_count = _label(heading, "", size=10, color=ACCENT, bold=True)
        self.deck_count.pack(side="right")
        versions = tk.Frame(panel, bg=PANEL)
        versions.pack(fill="x", pady=(0, 5))
        self.version_buttons = {}
        for version, title in (("latest", "最近牌组"), ("initial", "初始牌组")):
            button = _button(versions, title, lambda value=version: self._select_deck(value))
            button.pack(side="left", fill="x", expand=True, padx=(0, 2) if version == "latest" else (2, 0))
            self.version_buttons[version] = button
        self.deck_status = _label(panel, "", size=9, color=MUTED, wrap=True)
        self.deck_status.pack(fill="x", pady=(0, 4))

        footer = tk.Frame(panel, bg=PANEL)
        footer.pack(side="bottom", fill="x", pady=(5, 0))
        tabs = tk.Frame(footer, bg=PANEL)
        tabs.pack(fill="x", pady=(0, 4))
        self.measure_buttons = {}
        for measure, title in (("curve", "费用曲线"), ("tags", "组成与关键词")):
            button = _button(tabs, title, lambda value=measure: self._set_deck_measure(value))
            button.pack(side="left", fill="x", expand=True, padx=(0, 2) if measure == "curve" else (2, 0))
            self.measure_buttons[measure] = button
        self.deck_measure_body = tk.Frame(footer, bg=PANEL, height=116)
        self.deck_measure_body.pack(fill="x")
        self.deck_measure_body.pack_propagate(False)
        filter_row = tk.Frame(panel, bg=PANEL)
        filter_row.pack(fill="x", pady=(0, 4))
        self.deck_filter_note = _label(filter_row, "", size=9, color=MUTED)
        self.deck_filter_note.pack(side="left", fill="x", expand=True)
        self.clear_deck_filter = _button(filter_row, "清除", lambda: self._set_deck_filter(None))

        pane = _ScrollPane(panel)
        pane.pack(fill="both", expand=True)
        self.deck_list = pane
        self.deck_body = pane.content
        self.deck_model = {}
        self.deck_ids = ()

    def _select_deck(self, version):
        self.deck_version = version
        self.match_deck = self.deck_filter = None
        self._painted_deck = None
        self._render_deck()

    def _set_deck_measure(self, measure):
        self.deck_measure = measure
        self._render_deck_measure()

    def _set_deck_filter(self, selection):
        self.deck_filter = None if selection == self.deck_filter else selection
        self._render_deck_cards()

    def _render_deck(self):
        record = self.record or {}
        original = record.get("deck") or ()
        latest = record.get("final_deck") or original
        if self.match_deck is not None:
            self.deck_ids = tuple(self.match_deck)
            message = "本场牌组 · 返回轮次版本可用上方选项"
        elif self.deck_version == "initial":
            self.deck_ids = tuple(original)
            message = "初始牌组" if original else "暂无初始牌组快照"
        else:
            self.deck_ids = tuple(latest)
            edited = latest and original and Counter(original) != Counter(latest)
            message = "选牌与重选后的最近记录" if edited else "最近确认的牌组快照" if latest else "暂无已确认套牌"
        deck_key = self.run_id, self.deck_ids, self.deck_version, self.match_deck is not None, message
        if self._painted_deck == deck_key:
            return
        self._painted_deck = deck_key
        for button, records, version in ((self.version_buttons["latest"], latest, "latest"),
                                          (self.version_buttons["initial"], original, "initial")):
            button.configure(state="normal" if records else "disabled")
            self._selected(button, self.match_deck is None and self.deck_version == version)
        self.deck_status.configure(text=message)
        self.deck_count.configure(text=f"{len(self.deck_ids)} 张" if self.deck_ids else "—")
        self.deck_model = make_deck_model([card for card_id in dict.fromkeys(self.deck_ids)
                                           if (card := self.hover.card_for(card_id)) and card.get("id")],
                                          self.deck_ids, ()) if self.deck_ids else {}
        self._render_deck_cards()
        self._render_deck_measure()

    def _render_deck_cards(self):
        self.hover.hide()
        for child in self.deck_body.winfo_children():
            child.destroy()
        ids = self.deck_ids
        if self.deck_filter and self.deck_ids:
            name, accepted = self.deck_filter
            ids = tuple(card_id for card_id in ids if card_id in accepted)
            self.deck_filter_note.configure(text=f"{name} · {len(ids)} 张")
            self.clear_deck_filter.pack(side="right")
        else:
            self.deck_filter_note.configure(text="按费用排列" if ids else "")
            self.clear_deck_filter.pack_forget()
        self._deck_rows(self.deck_body, ids)
        self.deck_list.canvas.yview_moveto(0)

    def _render_deck_measure(self):
        for name, button in self.measure_buttons.items():
            self._selected(button, name == self.deck_measure)
        for child in self.deck_measure_body.winfo_children():
            child.destroy()
        if not self.deck_model:
            self._blurb(self.deck_measure_body, "确认套牌后可查看费用和组成。")
        elif self.deck_measure == "tags":
            self._deck_tags(self.deck_measure_body)
        else:
            self._deck_curve(self.deck_measure_body)

    def _deck_curve(self, parent):
        chart = tk.Canvas(parent, bg=BASE, height=86, bd=0, highlightthickness=1, highlightbackground=HAIRLINE)
        chart.pack(fill="both", expand=True)
        source = self.deck_model["curve"]
        counts = [*source[:7], sum(source[7:])]
        by_cost = self.deck_model["curve_exact"]

        def draw(event):
            width, height = event.width, event.height
            chart.delete("all")
            if width < 85 or height < 40:
                return
            baseline, step = height - 22, (width - 14) / 8
            scale = (baseline - 17) / max(1, max(counts))
            chart.create_line(7, baseline, width - 7, baseline, fill=HAIRLINE)
            for cost, count in enumerate(counts):
                x = 7 + (cost + .5) * step
                label = f"{cost}+" if cost == 7 else str(cost)
                tag = f"curve{cost}"
                chart.create_text(x, baseline + 11, text=label, fill=MUTED, font=(FONT, 8), tags=tag)
                if count:
                    bar_top = baseline - max(2, count * scale)
                    chart.create_rectangle(x - step * .31, bar_top, x + step * .31, baseline, fill=ACCENT,
                                           outline="", tags=tag)
                    chart.create_text(x, bar_top - 2, anchor="s", text=count, fill=TEXT, font=(FONT, 8, "bold"), tags=tag)
                    card_ids = frozenset(row["id"] for group in by_cost if min(group["cost"], 7) == cost
                                         for row in group["cards"])
                    chart.tag_bind(tag, "<Button-1>", lambda _, value=(f"{label} 费", card_ids): self._set_deck_filter(value))
                    chart.tag_bind(tag, "<Enter>", lambda _: chart.configure(cursor="hand2"))
                    chart.tag_bind(tag, "<Leave>", lambda _: chart.configure(cursor=""))

        chart.bind("<Configure>", draw)
        unknown = self.deck_model.get("unclassified_count")
        if unknown:
            _label(parent, f"费用待确认 {unknown} 张", color=MUTED, size=8).pack(fill="x", pady=(2, 0))

    def _deck_tags(self, parent):
        pane = _ScrollPane(parent)
        pane.pack(fill="both", expand=True)
        for key, title in (("types", "牌类"), ("tribes", "种族"), ("keywords", "关键词")):
            entries = self.deck_model.get(key) or ()
            if not entries:
                continue
            _label(pane.content, title, color=MUTED, size=8).pack(fill="x", padx=2, pady=(0, 2))
            line = tk.Frame(pane.content, bg=PANEL)
            line.pack(fill="x", pady=(0, 5))
            line.grid_columnconfigure((0, 1), minsize=70, weight=1, uniform="measure")
            for index, (label, amount) in enumerate(entries):
                ids = frozenset(row["id"] for row in self.deck_model["attribute_cards"][key][label])
                button = _button(line, f"{label} {amount}", lambda value=(label, ids): self._set_deck_filter(value))
                button.configure(font=(FONT, 8), padx=4, pady=3)
                button.grid(row=index // 2, column=index % 2, sticky="ew", padx=2, pady=2)

    @staticmethod
    def _selected(button, selected):
        button.configure(bg=ACCENT_SURFACE if selected else RAISED, fg=ACCENT if selected else TEXT,
                         highlightbackground=ACCENT_BORDER if selected else OUTLINE)

    def _wheel(self, event):
        widget = event.widget
        while isinstance(widget, tk.Misc):
            if isinstance(widget, _ScrollPane) and str(widget).startswith(str(self) + "."):
                self.hover.hide()
                if event.delta:
                    widget.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
                return "break"
            widget = widget.master
        return None

    def set_days(self, days):
        if days not in self.period_buttons:
            return
        self.days = days
        for value, button in self.period_buttons.items():
            self._selected(button, value == days)
        self.refresh()

    def refresh(self):
        self.hover.hide()
        try:
            runs = self.history.list_runs(days=self.days) or []
        except (OSError, sqlite3.Error, RuntimeError, ValueError):
            self.totals.configure(text="暂时无法读取历史记录，请刷新重试。")
            return
        self.runs = list(runs)
        self._apply_filters(reload=True)

    def _apply_filters(self, reload=False):
        query = _search_text(self.query.get()).split()
        mode_filter, class_filter = self.mode_filter.get(), self.class_filter.get()
        visible = []
        for run in self.runs:
            class_name = _class_name(run.get("class_name"))
            mode = MODE_NAMES.get(run.get("mode"), "模式待核对")
            date = _when(run.get("started_at") or run.get("ended_at"))
            searchable = _search_text(" ".join((class_name, mode, date, _record_text(run), _win_rate(run),
                                                str(run.get("class_name") or ""), str(run.get("run_id") or ""))))
            if (mode_filter in ("全部模式", mode) and class_filter in ("全部职业", class_name)
                    and all(word in searchable for word in query)):
                visible.append(run)
        self.filtered_runs = visible
        totals = {name: sum(run.get(name) or 0 for run in visible) for name in ("wins", "losses", "ties", "unknown_results")}
        if visible:
            caption = f"{len(visible)} 轮  ·  {_record_text(totals)}"
        elif self.runs:
            caption = "没有符合筛选条件的轮次。"
        else:
            caption = f"最近 {self.days} 天暂无竞技场记录。"
        self.totals.configure(text=caption)
        chosen = (self.run_id if any(run.get("run_id") == self.run_id for run in visible)
                  else visible[0].get("run_id") if visible else None)
        changed = chosen != self.run_id
        if changed:
            self._change_run(chosen)
        self._render_runs()
        if changed or reload:
            self._load_detail()

    def _change_run(self, run_id):
        self.run_id = run_id
        self.match_id = self.review_match_id = None
        self.deck_version, self.deck_filter, self.match_deck = "latest", None, None

    def _render_runs(self):
        panel = self.run_list.content
        for child in panel.winfo_children():
            child.destroy()
        for run in self.filtered_runs:
            identifier = run.get("run_id")
            color = ACCENT_SURFACE if identifier == self.run_id else RAISED
            item = glass_frame(panel, bg=color, edge=ACCENT_BORDER if identifier == self.run_id else HAIRLINE,
                               padx=8, pady=6)
            item.pack(fill="x", pady=(0, 6))
            mode = MODE_NAMES.get(run.get("mode"), "模式待核对")
            accent = CLASS_COLORS.get(run.get("class_name"), MUTED)
            first = _label(item, _class_name(run.get("class_name")), color=accent, size=10, bold=True, surface=color)
            score = _label(item, _win_rate(run), color=ACCENT if identifier == self.run_id else MUTED,
                           size=9, bold=True, surface=color)
            score.grid(row=0, column=1, sticky="e")
            first.grid(row=0, column=0, sticky="w")
            item.grid_columnconfigure(0, weight=1)
            second = _label(item, f"{_record_text(run)} · {mode}", color=TEXT, surface=color, size=9, wrap=True)
            second.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 0))
            mark = _when(run.get("started_at") or run.get("ended_at"))
            status = STATUS_NAMES.get(run.get("status"))
            date = _label(item, f"{mark} · {status}" if status else mark, color=MUTED, surface=color, size=8, wrap=True)
            date.grid(row=2, column=0, columnspan=2, sticky="ew")
            for widget in (item, first, score, second, date):
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _, n=identifier: self.select_run(n))

    def select_run(self, run_id):
        if run_id != self.run_id:
            self._change_run(run_id)
        self._render_runs()
        self._load_detail()

    def _load_detail(self):
        try:
            self.record = self.history.get_run(self.run_id) if self.run_id is not None else None
        except (OSError, sqlite3.Error, RuntimeError, ValueError):
            self.record = None
            self.totals.configure(text="暂时无法读取这一轮，请刷新重试。")
        for match in (self.record or {}).get("matches") or ():
            key = self.run_id, match.get("match_id")
            saved = match.get("tactical_review")
            if isinstance(saved, dict) and key in self.pending_reviews and saved != self.pending_reviews[key]:
                self.pending_reviews.pop(key, None)
        self._render_detail()
        self._render_deck()

    def select_tab(self, tab):
        if tab in self.tab_buttons:
            self.active_tab = tab
            if tab == "复盘":
                self.review_match_id = None
            self._render_detail()

    def _render_detail(self):
        self.hover.hide()
        for child in self.content.winfo_children():
            child.destroy()
        for tab, button in self.tab_buttons.items():
            self._selected(button, tab == self.active_tab)
        if self.record is None:
            self.match_heading.configure(text="轮次详情")
            self.match_subhead.configure(text="")
            _label(self.content, "选中左侧轮次后查看详情。" if self.runs else "完成一轮竞技场后可在这里查看构筑和对局记录。",
                   color=MUTED, wrap=True, padx=5, pady=9).pack(fill="x")
            return
        match = self.record
        mode = MODE_NAMES.get(match.get("mode"), "模式待核对")
        self.match_heading.configure(text=_class_name(match.get("class_name")))
        status = STATUS_NAMES.get(match.get("status"))
        self.match_subhead.configure(text=f"{mode}  ·  {status}" if status else mode)
        render = dict(zip(TABS, (self._overview, self._decks, self._matches, self._review), strict=True))
        render[self.active_tab](match)

    def _blurb(self, parent, text, *, bold=False, color=MUTED, size=10):
        _label(parent, text, bold=bold, color=color, size=size, wrap=True, padx=5, pady=4).pack(fill="x")

    def _overview(self, record):
        pane = _ScrollPane(self.content)
        pane.pack(fill="both", expand=True)
        parent = pane.content
        result = tk.Frame(parent, bg=PANEL)
        result.pack(fill="x", pady=(3, 5))
        metrics = (("胜场", str(record.get("wins") or 0), ACCENT), ("负场", str(record.get("losses") or 0), "#ffb4ae"),
                   ("胜率", _win_rate(record), TEXT))
        for index, (title, amount, color) in enumerate(metrics):
            result.grid_columnconfigure(index, weight=1, uniform="result")
            tile = glass_frame(result, bg=BASE, edge=HAIRLINE, padx=7, pady=4)
            tile.grid(row=0, column=index, sticky="ew", padx=(0, 5) if index < 2 else 0)
            _label(tile, title, size=9, color=MUTED, surface=BASE).pack(fill="x")
            _label(tile, amount, size=20, bold=True, color=color, surface=BASE).pack(fill="x")
        stamps = f"开始 {_when(record.get('started_at'))}"
        if record.get("ended_at"):
            stamps += f"  ·  结束 {_when(record['ended_at'])}"
        self._blurb(parent, stamps)
        unresolved = record.get("unknown_results") or 0
        ties = record.get("ties") or 0
        if unresolved or ties:
            self._blurb(parent, " · ".join(f"{label} {amount} 场" for label, amount in (("平局", ties), ("结果待核对", unresolved))
                                          if amount))
        picks = record.get("picks") or ()
        matches = record.get("matches") or ()
        self._blurb(parent, f"已记录 {len(matches)} 场对局、{sum(bool(row.get('confirmed')) for row in picks)} 次已确认选择。")
        if matches:
            self._opponents(parent, matches)
        games_header = tk.Frame(parent, bg=PANEL)
        games_header.pack(fill="x", pady=(7, 5))
        _label(games_header, "本轮对局", size=11, color=TEXT, bold=True).pack(side="left", padx=5)
        if record.get("review"):
            _button(games_header, "整轮复盘", lambda: self.select_tab("复盘")).pack(side="right")
        for index, match in enumerate(matches, 1):
            self._match_row(parent, index, match)
        if not matches:
            self._blurb(parent, "本轮暂无已关联的对局记录。")

    def _enemy_class(self, match):
        hero = match.get("opponent_hero")
        exact = match.get("opponent_class") or match.get("opponent_class_name") or _hero_class(hero)
        if exact:
            return exact
        card = (self.hover.card_for(hero) or {}) if hero else {}
        classes = tuple(name for name in card.get("classes") or () if name in CLASS_NAMES and name != "NEUTRAL")
        return classes[0] if len(classes) == 1 else None

    def _opponents(self, parent, matches):
        opponents = Counter(self._enemy_class(match) for match in matches)
        box = glass_frame(parent, bg=BASE, edge=HAIRLINE, padx=8, pady=5)
        box.pack(fill="x", pady=(4, 1))
        _label(box, "对手职业分布", size=10, bold=True, surface=BASE).pack(fill="x", pady=(0, 5))
        band = tk.Canvas(box, bg=BASE, width=1, height=8, bd=0, highlightthickness=0)
        band.pack(fill="x", pady=(0, 3))
        groups = sorted(opponents.items(), key=lambda item: (-item[1], _class_name(item[0])))

        def draw(event):
            band.delete("all")
            cursor = 0
            for name, count in groups:
                width = count / len(matches) * event.width
                band.create_rectangle(cursor, 0, cursor + width, event.height,
                                      fill=CLASS_COLORS.get(name, OUTLINE), outline=BASE)
                cursor += width

        band.bind("<Configure>", draw)
        legend = tk.Frame(box, bg=BASE)
        legend.pack(fill="x")
        legend.grid_columnconfigure((0, 1), weight=1, uniform="opponent")
        for index, (name, count) in enumerate(groups):
            label = f"{_class_name(name) if name else '待核对'} · {count} 场"
            _label(legend, label, size=9, color=CLASS_COLORS.get(name, MUTED), surface=BASE).grid(
                row=index // 2, column=index % 2, sticky="w", padx=(0, 4), pady=1)

    def _match_row(self, parent, index, match):
        outcome = match.get("outcome")
        result = OUTCOMES.get(outcome, "待核对")
        color = {"win": ACCENT, "loss": "#ffb4ae", "tie": ALERT}.get(outcome, MUTED)
        box = glass_frame(parent, bg=RAISED, edge=HAIRLINE, padx=6, pady=4)
        box.pack(fill="x", pady=(0, 5))
        box.grid_columnconfigure(0, weight=1)
        opponent = self._enemy_class(match)
        title = f"第 {index} 场 · {_class_name(opponent)}" if opponent else f"第 {index} 场"
        heading = _label(box, title, size=10, bold=True, surface=RAISED)
        heading.grid(row=0, column=0, sticky="w")
        stamp = _label(box, f"{_when(match.get('started_at'))}　{result}", size=8, color=color, surface=RAISED)
        stamp.grid(row=1, column=0, sticky="w")
        _button(box, "时间线", lambda: self._open_timeline(match)).grid(row=0, column=1, rowspan=2, padx=(3, 0))
        if outcome == "loss" or self._find_tactical(match):
            _button(box, "对局复盘", lambda: self._open_tactical(match)).grid(row=0, column=2, rowspan=2, padx=(4, 0))

    def _open_timeline(self, match):
        self.match_id = match.get("match_id")
        self.select_tab("对局时间线")

    def _decks(self, record):
        pair = tk.Frame(self.content, bg=PANEL)
        pair.pack(fill="both", expand=True)
        pair.grid_columnconfigure((0, 1), weight=1, uniform="deck")
        pair.grid_rowconfigure(0, weight=1)
        original, final = record.get("deck"), record.get("final_deck")
        edited = bool(original and final and Counter(original) != Counter(final))
        final_heading = "重选后牌组" if edited else "最近记录牌组"
        for col, (heading, values) in enumerate((("原始牌组", original), (final_heading, final))):
            box = glass_frame(pair, edge=HAIRLINE, padx=4, pady=4)
            box.grid(row=0, column=col, sticky="nsew", padx=(0, 4) if col == 0 else (4, 0))
            self._blurb(box, f"{heading}  ·  {len(values)} 张" if values is not None else heading, bold=True, color=TEXT)
            if col == 1 and edited:
                added = (Counter(values) - Counter(original)).total()
                removed = (Counter(original) - Counter(values)).total()
                self._blurb(box, f"相对原始牌组加入 {added} 张、移出 {removed} 张", size=9)
            pane = _ScrollPane(box)
            pane.pack(fill="both", expand=True)
            self._deck_rows(pane.content, values)

    def _deck_rows(self, parent, ids):
        if not ids:
            self._blurb(parent, "尚无已核对的牌组快照。")
            return
        counts = Counter(str(card_id) for card_id in ids)

        def order(item):
            card = self.hover.card_for(item[0]) or {}
            cost = card.get("cost")
            return cost if isinstance(cost, int) else 999, self._card_name(item[0]), item[0]

        for card_id, copies in sorted(counts.items(), key=order):
            self._card_row(parent, card_id, f"×{copies}")

    def _card_name(self, card_id):
        card = self.hover.card_for(card_id) or {}
        return card.get("name") or card.get("name_en") or "名称待核对"

    def _card_row(self, parent, card_id, tail="", *, side=None, origin=None):
        card_strip(parent, self.hover, card_id, load_strip=self.load_strip, tail=tail,
                   side=side, origin=origin).pack(fill="x", pady=(0, 2))

    def _matches(self, record):
        matches = record.get("matches") or ()
        if not matches:
            self._blurb(self.content, "本轮暂无已关联的对局时间线。")
            return
        names = [f"第 {index} 场  ·  {OUTCOMES.get(match.get('outcome'), '结果待核对')}  ·  {_when(match.get('started_at'))}"
                 for index, match in enumerate(matches, 1)]
        options = self._selector(self.content, tk.StringVar(self.content), names)
        options.pack(fill="x", pady=(0, 6))
        selected = next((index for index, match in enumerate(matches) if match.get("match_id") == self.match_id), 0)
        options.current(selected)
        options.bind("<<ComboboxSelected>>", lambda _: self._choose_match(matches[options.current()]))
        match = matches[selected]
        self.match_id = match.get("match_id")
        pane = _ScrollPane(self.content)
        pane.pack(fill="both", expand=True)
        parent = pane.content
        if hero := match.get("opponent_hero"):
            enemy = _label(parent, f"对手  {self._card_name(hero)}", color=TEXT, padx=5, pady=4)
            enemy.pack(fill="x")
            self.hover.bind(enemy, hero)
        if match.get("deck"):
            deck_button = _button(parent, f"查看本场牌组 · {len(match['deck'])} 张",
                                  lambda values=match['deck']: self._match_deck(values))
            deck_button.pack(anchor="w", padx=3, pady=(0, 6))
        if match.get("outcome") == "loss" or self._find_tactical(match):
            _button(parent, "查看本场复盘", lambda: self._open_tactical(match)).pack(anchor="w", padx=3, pady=(0, 6))
        plays = match.get("plays") or ()
        if not plays:
            self._blurb(parent, "本场缺少可核对的出牌记录。")
            return
        last_turn = object()
        for event in sorted(plays, key=lambda item: item.get("order") or 0):
            turn = event.get("turn")
            if turn != last_turn:
                self._blurb(parent, f"第 {turn} 回合" if turn else "回合待核对", bold=True, color=ACCENT)
                last_turn = turn
            side = {"own": "我方", "opponent": "对手"}.get(event.get("side"), "待核对")
            self._card_row(parent, event.get("card_id"), side=side, origin=event.get("origin"))

    def _choose_match(self, match):
        self.match_id = match.get("match_id")
        self._render_detail()

    def _match_deck(self, values):
        self.match_deck = values
        self.deck_filter = None
        self._painted_deck = None
        self._render_deck()

    def _find_tactical(self, match):
        key = (self.run_id, match.get("match_id"))
        completeness = {"unavailable": 0, "limited": 1, "reviewed": 2}
        reports = [report for report in (match.get("tactical_review"), self.tactical_reviews.get(key))
                   if isinstance(report, dict) and report]
        return max(reports, key=lambda report: completeness.get(report.get("status"), -1), default=None)

    def _open_tactical(self, match, *, force=False):
        self.match_id = self.review_match_id = match.get("match_id")
        self.active_tab = "复盘"
        key = (self.run_id, self.review_match_id)
        if (all(key) and key not in self.pending_reviews and (force or not self._find_tactical(match))
                and self.request_tactical_review):
            self.pending_reviews[key] = match.get("tactical_review")
            response = self.request_tactical_review(*key)
            if isinstance(response, dict):
                self.finish_tactical_review(*key, response)
            elif response is False:
                self.pending_reviews.pop(key, None)
        self._render_detail()

    def finish_tactical_review(self, run_id, match_id, report):
        key = (run_id, match_id)
        self.pending_reviews.pop(key, None)
        if isinstance(report, dict):
            self.tactical_reviews[key] = report
        if self.run_id == run_id and self.review_match_id == match_id and self.active_tab == "复盘":
            self._render_detail()

    def _review(self, record):
        match = next((entry for entry in record.get("matches") or ()
                      if self.review_match_id and entry.get("match_id") == self.review_match_id), None)
        if match is not None:
            self._tactical_view(record, match)
        else:
            self._run_review(record)

    def _tactical_view(self, record, match):
        actions = tk.Frame(self.content, bg=PANEL)
        actions.pack(fill="x", pady=(0, 5))
        _button(actions, "整轮复盘", lambda: self.select_tab("复盘")).pack(side="left")
        _button(actions, "查看时间线", lambda: self._open_timeline(match)).pack(side="right")
        pane = _ScrollPane(self.content)
        pane.pack(fill="both", expand=True)
        parent = pane.content
        index = next((n for n, row in enumerate(record.get("matches") or (), 1)
                      if row.get("match_id") == self.review_match_id), 1)
        result = OUTCOMES.get(match.get("outcome"), "结果待核对")
        self._blurb(parent, f"第 {index} 场 · {result}", size=13, color=TEXT, bold=True)
        is_pending = (self.run_id, self.review_match_id) in self.pending_reviews
        if is_pending:
            self._blurb(parent, "正在用本场日志核对当时场面、实际行动和备选路线。", color=ACCENT)
        if report := self._find_tactical(match):
            if self.request_tactical_review and not is_pending and report.get("status") in {"limited", "unavailable"}:
                _button(actions, "重新分析", lambda: self._open_tactical(match, force=True)).pack(side="left", padx=(5, 0))
            if report.get("summary"):
                self._blurb(parent, report["summary"], color=TEXT, size=11)
            coverage = report.get("coverage") or {}
            decision_count, checked = coverage.get("decision_count"), coverage.get("reviewed_count")
            if type(decision_count) is int and type(checked) is int and decision_count > 0:
                self._blurb(parent, f"已核对 {checked}/{decision_count} 个决策片段", size=9)
            for turn in report.get("turns") or ():
                self._review_turn(parent, turn)
            for note in self._text_items(report.get("evidence_note")):
                self._blurb(parent, note, size=9)
        elif not is_pending:
            self._blurb(parent, "本场暂无逐回合战术复盘。")
            if self.request_tactical_review:
                _button(parent, "生成本场复盘", lambda: self._open_tactical(match)).pack(anchor="w", padx=5, pady=5)

        saved = next((row for row in (record.get("review") or {}).get("match_reviews") or ()
                      if row.get("match_id") == self.review_match_id), None)
        if saved and (saved.get("summary") or saved.get("recommendations")):
            self._blurb(parent, "打法参考", size=11, color=ACCENT, bold=True)
            for text in [saved.get("summary"), *(saved.get("recommendations") or ())]:
                if text:
                    self._blurb(parent, text)

    @staticmethod
    def _text_items(value):
        if isinstance(value, str):
            return (value,) if value else ()
        return tuple(item for item in value or () if isinstance(item, str) and item)

    def _review_turn(self, parent, turn):
        box = glass_frame(parent, bg=BASE, edge=HAIRLINE, padx=6, pady=4)
        box.pack(fill="x", pady=(3, 6))
        number = turn.get("turn")
        headline = turn.get("headline")
        heading = f"日志第 {number} 回合" if type(number) is int else "回合待核对"
        if type(turn.get("own_turn")) is int:
            heading += f"（我方第 {turn['own_turn']} 回合）"
        if headline:
            heading = f"{heading} · {headline}"
        _label(box, heading, color=ACCENT, surface=BASE, bold=True, size=11, wrap=True).pack(fill="x", pady=(2, 4))
        if position := turn.get("position"):
            self._review_position(box, position)
        actual, alternative = turn.get("actual_actions"), turn.get("alternative_actions")
        if actual and alternative:
            compare = tk.Frame(box, bg=BASE)
            compare.pack(fill="x", pady=(3, 5))
            compare.grid_columnconfigure((0, 1), weight=1, uniform="turn_route")
            for index, (title, route) in enumerate((("实际路线", actual), ("备选路线", alternative))):
                column = glass_frame(compare, bg=BASE, edge=ACCENT_BORDER if index else HAIRLINE, padx=5, pady=3)
                column.grid(row=0, column=index, sticky="nsew", padx=(0, 3) if index == 0 else (3, 0))
                self._review_actions(column, title, route, bool(index))
        else:
            self._review_actions(box, "实际路线", actual, False)
            self._review_actions(box, "备选路线", alternative, True)
        for key in ("rationale", "impact"):
            for text in self._text_items(turn.get(key)):
                _label(box, text, color=MUTED, surface=BASE, size=9, wrap=True).pack(fill="x", pady=(2, 3))
        self._review_actions(box, "对手随后公开行动", turn.get("opponent_actions"), False)

    def _review_position(self, parent, position):
        badges = []
        if type(position.get("mana")) is int:
            maximum = position.get("max_mana")
            badges.append(f"我方法力 {position['mana']}/{maximum}" if type(maximum) is int else f"我方法力 {position['mana']}")
        for lhs, rhs, title in (("own_attack", "opponent_attack", "场攻"), ("own_health", "opponent_health", "生命"),
                                ("own_hand_count", "opponent_hand_count", "手牌")):
            own, opponent = position.get(lhs), position.get(rhs)
            if type(own) is int and type(opponent) is int:
                badges.append(f"{title} {own}–{opponent}")
        own_armor, enemy_armor = position.get("own_armor"), position.get("opponent_armor")
        if type(own_armor) is int and type(enemy_armor) is int and (own_armor or enemy_armor):
            badges.append(f"护甲 {own_armor}–{enemy_armor}")
        if badges:
            _label(parent, " · ".join(badges), color=MUTED, surface=BASE, size=9, wrap=True).pack(fill="x", pady=(0, 4))
        for key, title in (("own_board", "我方场面"), ("opponent_board", "对手场面"), ("own_hand", "我方手牌")):
            entries = position.get(key) or ()
            pieces = []
            for row in entries:
                if not isinstance(row, dict):
                    continue
                name = row.get("name") or self._card_name(row.get("card_id"))
                if key == "own_hand" and type(row.get("cost")) is int:
                    name += f"（{row['cost']}费）"
                elif key != "own_hand" and type(row.get("attack")) is int and type(row.get("health")) is int:
                    name += f"（{row['attack']}/{row['health']}）"
                pieces.append(name)
            if pieces:
                _label(parent, f"{title}　{'、'.join(pieces)}", color=MUTED, surface=BASE, size=9, wrap=True).pack(fill="x", pady=1)

    def _review_actions(self, parent, title, actions, alternative):
        if not actions:
            return
        color = ACCENT if alternative else TEXT
        _label(parent, title, color=color, surface=BASE, bold=True, size=10).pack(fill="x", pady=(4, 1))
        for index, action in enumerate(actions, 1):
            line = action.get("label") if isinstance(action, dict) else action
            if not line:
                continue
            label = _label(parent, f"{index}. {line}", color=TEXT, surface=BASE, size=9, wrap=True)
            label.pack(fill="x", padx=(7, 0), pady=1)
            if isinstance(action, dict):
                if card_id := action.get("card_id"):
                    self.hover.bind(label, card_id)
                if alternative and action.get("reason"):
                    _label(parent, action["reason"], color=MUTED, surface=BASE, size=9, wrap=True).pack(fill="x", padx=(14, 0), pady=1)

    def _run_review(self, record):
        pane = _ScrollPane(self.content)
        pane.pack(fill="both", expand=True)
        parent = pane.content
        review = record.get("review") or {}
        if not review:
            self._blurb(parent, "本轮尚无已保存的复盘。")
            return
        if review.get("summary"):
            self._blurb(parent, review["summary"], color=TEXT, size=11)
        recommendations = review.get("recommendations") or ()
        if recommendations:
            self._blurb(parent, "下一轮可调整", bold=True, color=ACCENT)
            for advice in recommendations:
                self._blurb(parent, f"• {advice}")
        matches = review.get("match_reviews") or ()
        if matches:
            self._blurb(parent, "对局复盘", bold=True, color=ACCENT)
            match_ids = {match.get("match_id"): (index, match) for index, match in enumerate(record.get("matches") or (), 1)}
            for match in matches:
                detail = glass_frame(parent, edge=HAIRLINE, padx=6, pady=4)
                detail.pack(fill="x", pady=(0, 5))
                index, source = match_ids.get(match.get("match_id"), (None, None))
                result = OUTCOMES.get(match.get("outcome"), "结果待核对")
                self._blurb(detail, f"第 {index} 场  ·  {result}" if index else result, bold=True, color=ACCENT)
                if match.get("summary"):
                    self._blurb(detail, match["summary"], color=TEXT)
                for advice in match.get("recommendations") or ():
                    self._blurb(detail, f"• {advice}")
                if source and (source.get("outcome") == "loss" or self._find_tactical(source)):
                    _button(detail, "查看逐回合复盘", lambda game=source: self._open_tactical(game)).pack(anchor="w", padx=5, pady=4)
        reviews = review.get("pick_reviews") or ()
        if reviews:
            self._blurb(parent, "已记录选择", bold=True, color=ACCENT)
            for pick in reviews:
                detail = glass_frame(parent, edge=HAIRLINE, padx=6, pady=4)
                detail.pack(fill="x", pady=(0, 5))
                card_id = pick.get("id")
                if card_id:
                    self._card_row(detail, card_id, f"第 {pick['number']} 选" if pick.get("number") else "")
                if pick.get("summary"):
                    self._blurb(detail, pick["summary"], color=TEXT)
                if pick.get("best_card_name") and pick.get("best_card_id") != card_id:
                    self._blurb(detail, f"模型参考  {pick['best_card_name']}", color=ACCENT)
                if pick.get("detail"):
                    self._blurb(detail, pick["detail"])
                for option in pick.get("alternatives") or ():
                    names = option.get("card_names") or [option.get("name") or "名称待核对"]
                    status = "已选" if option.get("selected") else "备选"
                    score = option.get("score")
                    tail = f"  ·  {score:.1f} 分" if isinstance(score, (int, float)) else "  ·  评分未记录"
                    line = _label(detail, f"{status}  {' + '.join(names)}{tail}", color=ACCENT if option.get("selected") else MUTED,
                                  size=9, wrap=True, padx=5, pady=2)
                    line.pack(fill="x")
                    if identifier := option.get("id"):
                        self.hover.bind(line, identifier)
