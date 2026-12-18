"""Interactive sidebar for the current Arena deck and battle ledger."""

from __future__ import annotations

from bisect import bisect_right
import ctypes as ct
from ctypes import wintypes as wt
from collections import Counter, OrderedDict
import math
import os
import tkinter as tk
from tkinter import font as tkfont, ttk
import unicodedata

from PIL import Image, ImageChops, ImageOps, ImageTk

from arena_card_art import load_card, load_card_render
from arena_card_preview import SidebarCardPreview
from arena_curve import CURVE_REFERENCE_LABEL, CURVE_REFERENCE_SOURCE, curve_reference
from arena_floating import FloatingPlacement, apply_box
from arena_glass import (
    ACCENT, ACCENT_BORDER, ACCENT_SURFACE, ALERT, ALERT_SURFACE, BASE as SURFACE, FONT, HAIRLINE, MUTED,
    OUTLINE as LINE, PANEL, RAISED, SIDEBAR_OPACITY, TEXT, GlassChip, apply_native_opacity, glass_frame, style_scrollbar,
)

LINK = ACCENT_SURFACE
ROWS_TAB = "已选牌"
CURVE_TAB = "曲线与标签"
BATTLE_TAB = "对局"
RANKED_DECK_TAB = "我的套牌"
BRAWL_HAND_TAB = "本局手牌"
FINISHED_PHASES = {"complete", "ended", "finished", "inactive"}
FILTERS = ("全部", "卡名", "牌类", "种族", "关键词")
FLASH_STEPS = 14
MAX_ROW_IMAGES = 180
BODY_MEETS = "#9ce7b6"
BODY_LOW = "#ffaca9"
CUT_YELLOW = "#ffdf42"
CUT_INK = "#28200a"
CURVE_REFERENCE_COLOR = "#ffc980"
CURVE_CURRENT_COLOR = ACCENT


def _sidebar_mode(value):
    mode = str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")
    if mode in {"ranked", "ranked_standard", "ranked_wild", "ranked_twist"}:
        return "ranked"
    if mode in {"brawl", "tavern_brawl", "tavernbrawl"}:
        return "brawl"
    return "arena" if mode in {"arena", "underground", "draft"} else None


def _draw_rows(rows):
    """Coalesce observed and inferred original copies without merging generated cards."""
    result, originals = [], {}
    for row in rows:
        card_id = row.get("id")
        if card_id and row.get("origin") in {"deck", "inferred"}:
            if card_id in originals:
                originals[card_id]["count"] += row.get("count", 1)
                continue
            row = dict(row, count=row.get("count", 1))
            originals[card_id] = row
        result.append(row)
    return result


def _brawl_hand(model):
    rows = model.get("own_hand")
    count = model.get("own_hand_count")
    total = count if type(count) is int and count >= 0 else None
    named = sum(row.get("count", 1) for row in (rows or ()) if row.get("origin") != "unconfirmed"
                and row.get("has_name") is not False and (row.get("id") or row.get("card_id"))
                and (row.get("name") or row.get("name_zh")))
    return rows, named, total


def _normalized(value):
    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


def _matches(row, scope, tokens):
    names = (row.get("name"), row.get("name_en"), row.get("id"))
    types = (row.get("type_name"),)
    tribes = row.get("tribes") or ()
    keywords = (*(row.get("keywords") or ()), *(row.get("mechanics") or ()), *_minion_traits(row))
    fields = {"卡名": names, "牌类": types, "种族": tribes, "关键词": keywords}
    values = fields.get(scope, (*names, *types, *tribes, *keywords))
    return all(any(token in _normalized(value) for value in values) for token in tokens)


def _confirmed_delta(before, after, claimed, source):
    if not source or not claimed or not before:
        return frozenset()

    def counts(model):
        return Counter({str(row["id"]): row.get("count", 1) for row in model.get("rows", ())})

    added = counts(after) - counts(before)
    increase = after.get("deck_count", 0) - before.get("deck_count", 0)
    if not 1 <= increase == added.total() <= 4:
        return frozenset()
    return frozenset(str(card_id) for card_id in claimed if str(card_id) in added)


def _blend(old, new, strength):
    color = tuple(round(int(old[i:i + 2], 16) * (1 - strength) + int(new[i:i + 2], 16) * strength)
                  for i in (1, 3, 5))
    return "#{:02x}{:02x}{:02x}".format(*color)


def _cut_groups(redraft):
    if not redraft or redraft.get("cut_count") == 0:
        return {}
    groups = {}
    entries = next((redraft[key] for key in ("candidate_groups", "candidates", "groups", "recommendations")
                    if redraft.get(key) is not None), ())
    for entry in entries:
        card_id = str(entry["id"])
        group = groups.setdefault(card_id, {"count": 0, "reasons": [], "steps": []})
        group["count"] += entry.get("count", 1)
        group["steps"].extend(entry.get("steps") or ([entry["step"]] if entry.get("step") else ()))
        reasons = entry.get("reasons") or ([entry["reason"]] if entry.get("reason") else ())
        if isinstance(reasons, str):
            reasons = (reasons,)
        for reason in reasons:
            if reason and reason not in group["reasons"]:
                group["reasons"].append(reason)
    return groups


def _cut_badge(group):
    # Keep the candidate count distinct from the card's total copies at right.
    label = f"候选 {group['steps'][0]}" if group["steps"] else "建议剔除"
    return label + (f" ×{group['count']}" if group["count"] > 1 else "")


def _is_minion(row):
    return not row.get("pending") and (row.get("type_name") == "随从" or (
        row.get("type_name") is None and (row.get("type") == "MINION" or isinstance(row.get("body"), dict))))


def _minion_traits(row):
    if not _is_minion(row):
        return ()
    return tuple(trait for trait in (row.get("traits") or ()) if isinstance(trait, str) and trait)


def _minion_body(row):
    if not _is_minion(row):
        return None
    body = row.get("body")
    if (isinstance(body, dict) and type(body.get("meets")) is bool
            and all(type(body.get(field)) is int for field in ("attack", "health", "total", "benchmark"))):
        return body
    return None


def _prediction_number(value):
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return f"{value:,.1f}".removesuffix(".0")
    return None


def _configure_native_window(hwnd, search_click):
    user = ct.WinDLL("user32", use_last_error=True)
    controls = ct.WinDLL("comctl32", use_last_error=True)
    apply_native_opacity(hwnd, SIDEBAR_OPACITY, include=0x08000080, exclude=0x00040000)  # no-activate tool window
    move = user.SetWindowPos
    move.argtypes = (wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)
    move.restype = wt.BOOL
    iconic = user.IsIconic
    iconic.argtypes = (wt.HWND,)
    iconic.restype = wt.BOOL
    show = user.ShowWindow
    show.argtypes = (wt.HWND, ct.c_int)
    show.restype = wt.BOOL
    subclass_type = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
                                  ct.c_size_t, ct.c_size_t)
    default = controls.DefSubclassProc
    default.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    default.restype = ct.c_ssize_t
    foreground = user.GetForegroundWindow
    foreground.restype = wt.HWND
    activate = user.SetForegroundWindow
    activate.argtypes = (wt.HWND,)
    activate.restype = wt.BOOL
    cursor = user.GetCursorPos
    cursor.argtypes = (ct.POINTER(wt.POINT),)
    cursor.restype = wt.BOOL
    attach = controls.SetWindowSubclass
    attach.argtypes = (wt.HWND, subclass_type, ct.c_size_t, ct.c_size_t)
    attach.restype = wt.BOOL
    detach = controls.RemoveWindowSubclass
    detach.argtypes = (wt.HWND, subclass_type, ct.c_size_t)
    detach.restype = wt.BOOL

    @subclass_type
    def wndproc(window, message, wparam, lparam, subclass_id, _):
        if message == 0x0021:  # WM_MOUSEACTIVATE
            point = wt.POINT()
            if (lparam >> 16) & 0xffff == 0x0201 and cursor(ct.byref(point)) and search_click(point, foreground()):
                return 1  # MA_ACTIVATE for an intentional click in the search input only.
            return 3  # MA_NOACTIVATE retains the click for the sidebar tab or scroll control.
        if message == 0x0082:  # WM_NCDESTROY
            detach(window, wndproc, subclass_id)
        return default(window, message, wparam, lparam)

    if not attach(hwnd, wndproc, 1, 0):
        raise RuntimeError("无法设置牌库侧栏的鼠标焦点行为。")

    def restack(window):
        if iconic(window):
            show(window, 4)  # SW_SHOWNOACTIVATE restores the previous size and position.
        flags = 0x0001 | 0x0002 | 0x0010 | 0x0200 | 0x0040  # NOSIZE, NOMOVE, NOACTIVATE, NOOWNERZORDER, SHOWWINDOW
        return bool(move(window, wt.HWND(-1), 0, 0, 0, 0, flags))

    return move, wndproc, foreground, activate, restack


class DeckSidebar:
    def __init__(self, root, *, load_strip=None, card_for=None, load_render=load_card_render,
                 on_close=None, on_geometry=None, custom_box=None):
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.title("竞技场当前牌库")
        self.window.overrideredirect(True)
        self.window.configure(bg=SURFACE, highlightbackground=LINE, highlightthickness=1)
        self.hwnd = None
        self._move = self._restack = None
        self._foreground = self._activate = None
        self._search_box = self._return_to = None
        self._searching = False
        if os.name == "nt":
            self.window.attributes("-toolwindow", True, "-alpha", SIDEBAR_OPACITY)
            self.window.update_idletasks()
            self.hwnd = int(self.window.wm_frame(), 0)
            (self._move, self._native_hook, self._foreground,
             self._activate, self._restack) = _configure_native_window(self.hwnd, self._search_clicked)

        self.model = {}
        self._load_strip = load_strip
        self._art_cache = OrderedDict()
        self._art_refs = {}
        self._preview = SidebarCardPreview(self.window, card_for=card_for or (lambda _: None), load_art=load_card,
                                           load_render=load_render,
                                           native_setup=_configure_native_window)
        self._ledger_rows = {}
        self._ledger_hover = None
        self._cuts = {}
        self._redraft = None
        self._cut_pointer = None
        self._cut_tip_key = None
        self._battle_model = None
        self._counter_deltas = {}
        self._counter_timer = None
        self._counter_expanded = False
        self._match_id = None
        self._battle_visible = False
        self._draw_active = False
        self._deck_view = "remaining"
        self._battle_side = "own"
        self._battle_section = "played"
        self._draft_tab = ROWS_TAB
        self.active_tab = ROWS_TAB
        self.mode = "arena"
        self._visible = False
        self._closed = False
        self._complete = False
        self._placement = FloatingPlacement(self.window, self._place, self.hide, minimum=(248, 280),
                                            custom_box=custom_box, on_close=on_close, on_geometry=on_geometry)
        self._local_id = None
        self._external_id = None
        self._all_rows = []
        self._rows = []
        self._row_edges = [0]
        self._items = []
        self._flash_after = None
        self._flash_ids = frozenset()
        self._flash_frame = 0
        self._painted_hover = None
        self._painted_related = frozenset()
        self.name_font = tkfont.Font(self.window, family=FONT, size=13)
        self.small_font = tkfont.Font(self.window, family=FONT, size=10)
        self.bold_font = tkfont.Font(self.window, family=FONT, size=13, weight="bold")
        self.compact_font = tkfont.Font(self.window, family=FONT, size=9)
        self.scroll_style = style_scrollbar(self.window)
        self.row_height = max(24, self.name_font.metrics("linespace") + 7)
        self.count_text = tk.StringVar(self.window)
        self.prediction_score = tk.StringVar(self.window)
        self.prediction_wins = tk.StringVar(self.window)
        self.query = tk.StringVar(self.window)
        self.filter_status = tk.StringVar(self.window)
        self.filter_scope = FILTERS[0]
        self._layout()
        self._placement.add_edges(SURFACE)
        self.query.trace_add("write", lambda *_: self._filter_changed())
        self.update({})

    def _label(self, parent, text="", *, variable=None, font=None, color=TEXT, bg=PANEL, anchor="w", **options):
        return tk.Label(parent, text=text, textvariable=variable, font=font or self.name_font,
                        fg=color, bg=bg, anchor=anchor, **options)

    def _layout(self):
        heading = tk.Frame(self.window, bg=SURFACE, padx=10, pady=6)
        heading.pack(fill="x")
        self.heading = self._label(heading, "当前牌库", font=self.bold_font, bg=SURFACE)
        self.heading.pack(side="left")
        self.count_label = GlassChip(heading, font=self.small_font, surface=SURFACE)
        self.close_button = self._placement.add_header(heading, self.heading, self.count_label, surface=SURFACE,
                                                        color=MUTED, active_color=TEXT, active_surface=RAISED,
                                                        font=(FONT, 15))
        self.count_label.pack(side="right", padx=(3, 3))

        tabs = tk.Frame(self.window, bg=SURFACE, padx=7)
        tabs.pack(fill="x", pady=(0, 6))
        self.tabs = {}
        for text in (ROWS_TAB, CURVE_TAB, BATTLE_TAB):
            tab = self._label(tabs, text, font=self.small_font, anchor="center", highlightthickness=1)
            tab.configure(cursor="hand2", pady=5)
            tab.pack(side="left", fill="x", expand=True, padx=2)
            tab.bind("<Button-1>", lambda event, name=text: self.select_tab(name))
            self.tabs[text] = tab

        self.deck_view_bar = tk.Frame(self.window, bg=SURFACE)
        self.deck_view_choices = self._ledger_choices(self.deck_view_bar,
            {"remaining": "剩余牌库", "full": "完整套牌"}, self.select_deck_view)
        self.prediction_strip = glass_frame(self.window, bg=PANEL, edge=HAIRLINE)
        for column, (label, value) in enumerate((("套牌总分", self.prediction_score), ("预计总胜", self.prediction_wins))):
            self.prediction_strip.columnconfigure(column, weight=1, uniform="forecast")
            self._label(self.prediction_strip, label, font=self.compact_font, color=MUTED).grid(
                row=0, column=column, sticky="w", padx=7, pady=(3, 0))
            self._label(self.prediction_strip, variable=value, font=self.small_font, color=ACCENT).grid(
                row=1, column=column, sticky="w", padx=7, pady=(0, 4))

        self.body = glass_frame(self.window, edge=HAIRLINE)
        self.body.pack(fill="both", expand=True, padx=7, pady=(0, 7))
        self.card_page = tk.Frame(self.body, bg=PANEL)
        self.ranked_deck_status = tk.StringVar(self.window)
        self.ranked_deck_info = self._label(self.card_page, variable=self.ranked_deck_status, font=self.small_font,
                                            color=MUTED, padx=7, pady=4, justify="left")
        self.ranked_deck_info.bind("<Configure>", lambda event: self.ranked_deck_info.configure(
            wraplength=max(60, event.width - 14)))
        self._layout_filters()
        card_list, self.card_canvas = self._scroll_page(self.card_page, on_scroll=self._sync_card_pointer)
        card_list.pack(fill="both", expand=True)
        self.card_canvas.bind("<Configure>", lambda _: self._render_cards())
        self.card_canvas.bind("<Motion>", self._card_motion)
        self.card_canvas.bind("<Leave>", self._card_leave)
        self.card_canvas.bind("<MouseWheel>", self._card_wheel)

        self.draw_page = tk.Frame(self.body, bg=PANEL)
        self.draw_status = tk.StringVar(self.window)
        self._ledger_status(self.draw_page, self.draw_status)
        draw_list, self.draw_canvas = self._scroll_page(self.draw_page, on_scroll=lambda: self._sync_ledger_preview(self.draw_canvas))
        draw_list.pack(fill="both", expand=True)
        self.draw_canvas.bind("<Configure>", lambda _: self._render_draw_pile())
        self.draw_canvas.bind("<MouseWheel>", lambda event: self._wheel(self.draw_canvas, event))
        self._bind_ledger_preview(self.draw_canvas)

        self.hand_page = tk.Frame(self.body, bg=PANEL)
        self.hand_status = tk.StringVar(self.window)
        self._ledger_status(self.hand_page, self.hand_status)
        hand_list, self.hand_canvas = self._scroll_page(self.hand_page, on_scroll=lambda: self._sync_ledger_preview(self.hand_canvas))
        hand_list.pack(fill="both", expand=True)
        self.hand_canvas.bind("<Configure>", lambda _: self._render_hand())
        self.hand_canvas.bind("<MouseWheel>", lambda event: self._wheel(self.hand_canvas, event))
        self._bind_ledger_preview(self.hand_canvas)

        self.curve_page = tk.Frame(self.body, bg=PANEL)
        self.overview = tk.StringVar(self.window)
        self._label(self.curve_page, variable=self.overview, color=MUTED, font=self.small_font,
                    padx=7, pady=5).pack(fill="x")
        curve_header = tk.Frame(self.curve_page, bg=PANEL)
        curve_header.pack(fill="x")
        self._label(curve_header, "费用分布", font=self.bold_font, padx=7, pady=3).pack(side="left")
        self._label(curve_header, CURVE_REFERENCE_SOURCE, color=MUTED, font=self.compact_font, padx=7).pack(side="right")
        self.curve_reference_text = tk.StringVar(self.window, value=CURVE_REFERENCE_LABEL)
        self.curve_current_text = tk.StringVar(self.window, value="当前套牌")
        legend = tk.Frame(self.curve_page, bg=PANEL)
        legend.pack(fill="x", padx=7)
        for row, (variable, color, swatch) in enumerate(((self.curve_reference_text, CURVE_REFERENCE_COLOR, "╌"),
                                                         (self.curve_current_text, CURVE_CURRENT_COLOR, "━"))):
            self._label(legend, swatch, color=color, font=self.bold_font, padx=0).grid(row=row, column=0, sticky="n")
            name = self._label(legend, variable=variable, color=color, font=self.compact_font, justify="left")
            name.grid(row=row, column=1, sticky="ew", padx=(5, 0))
            name.bind("<Configure>", lambda event, label=name: label.configure(wraplength=max(30, event.width)))
        legend.columnconfigure(1, weight=1)
        chart_height = max(102, self.small_font.metrics("linespace") * 6)
        self.chart = tk.Canvas(self.curve_page, bg=PANEL, highlightthickness=0, bd=0, height=chart_height)
        self.chart.pack(fill="x")
        self.chart.bind("<Configure>", lambda _: self._render_curve())
        self.unknown_cost = tk.StringVar(self.window)
        self.unknown_label = self._label(self.curve_page, variable=self.unknown_cost, font=self.small_font,
                                         color=MUTED, padx=7)
        tag_page, self.tag_canvas = self._scroll_page(self.curve_page)
        tag_page.pack(fill="both", expand=True, pady=(4, 0))
        self.tag_canvas.bind("<Configure>", lambda _: self._render_tags())
        self.tag_canvas.bind("<MouseWheel>", lambda event: self._wheel(self.tag_canvas, event))

        self.battle_page = tk.Frame(self.body, bg=PANEL)
        self.battle_status = tk.StringVar(self.window)
        self._ledger_status(self.battle_page, self.battle_status)
        self.battle_sides = self._ledger_choices(self.battle_page, {"own": "我方", "opponent": "对手"},
                                                 self.select_battle_side)
        self.battle_sections = self._ledger_choices(self.battle_page, {"played": "已出牌", "graveyard": "坟场"},
                                                    self.select_battle_section)
        self.archetype_text = tk.StringVar(self.window)
        self.archetype_label = self._label(self.battle_page, variable=self.archetype_text, font=self.small_font,
                                           color=ACCENT, padx=7, pady=5, justify="left")
        self.archetype_label.bind("<Configure>", lambda event: self.archetype_label.configure(
            wraplength=max(60, event.width - 14)))
        ledger, self.battle_canvas = self._scroll_page(self.battle_page,
                                                       on_scroll=lambda: self._sync_ledger_preview(self.battle_canvas))
        self.battle_ledger = ledger
        ledger.pack(fill="both", expand=True)
        self.battle_canvas.bind("<Configure>", lambda _: self._render_battle())
        self.battle_canvas.tag_bind("toggle-counters", "<Button-1>", self._toggle_counters)
        self.battle_canvas.tag_bind("toggle-counters", "<Enter>", lambda _: self.battle_canvas.configure(cursor="hand2"))
        self.battle_canvas.tag_bind("toggle-counters", "<Leave>", lambda _: self.battle_canvas.configure(cursor=""))
        self.battle_canvas.bind("<MouseWheel>", lambda event: self._wheel(self.battle_canvas, event))
        self._bind_ledger_preview(self.battle_canvas)
        self.select_tab(self.active_tab)

    def _ledger_status(self, page, variable):
        label = self._label(page, variable=variable, font=self.small_font, color=ACCENT,
                            justify="left", padx=7, pady=5)
        label.pack(fill="x")
        label.bind("<Configure>", lambda event: label.configure(wraplength=max(115, event.width - 14)))

    def _ledger_choices(self, page, entries, select):
        line = tk.Frame(page, bg=PANEL, padx=5)
        line.pack(fill="x", pady=(0, 4))
        labels = {}
        for key, text in entries.items():
            label = self._label(line, text, font=self.small_font, anchor="center", cursor="hand2",
                                highlightthickness=1, pady=2)
            label.pack(side="left", fill="x", expand=True, padx=2)
            label.bind("<Button-1>", lambda event, value=key: select(value))
            labels[key] = label
        return labels

    def _layout_filters(self):
        root = self.card_page
        search_row = tk.Frame(root, bg=PANEL, padx=6, pady=5)
        search_row.pack(fill="x")
        self._label(search_row, "搜索", font=self.small_font, color=MUTED).pack(side="left", padx=(0, 5))
        self.search = tk.Entry(search_row, textvariable=self.query, bg=RAISED, fg=TEXT,
                               font=self.small_font, borderwidth=0, highlightthickness=1,
                               highlightbackground=LINE, highlightcolor=ACCENT_BORDER,
                               insertbackground=ACCENT, selectbackground=ACCENT_BORDER, takefocus=False, width=1)
        self.search.pack(side="left", fill="x", expand=True, ipady=4)
        self.search.bind("<Configure>", self._refresh_search_box)
        self.search.bind("<Button-1>", self._begin_search)
        self.search.bind("<FocusOut>", self._leave_search)
        self.search.bind("<Return>", self._end_search)
        self.search.bind("<Escape>", self._end_search)
        clear = self._label(search_row, "清除", font=self.small_font, color=ACCENT, cursor="hand2", padx=4)
        clear.bind("<Button-1>", lambda event: self.query.set(""))
        clear.pack(side="right", padx=(4, 0))

        scope_row = tk.Frame(root, bg=PANEL, padx=5)
        scope_row.pack(fill="x")
        self.filter_buttons = {}
        for index, scope in enumerate(FILTERS):
            label = self._label(scope_row, scope, font=self.small_font, bg=SURFACE, anchor="center",
                                cursor="hand2", pady=3, highlightthickness=1)
            label.grid(row=0, column=index, sticky="ew", padx=1)
            scope_row.grid_columnconfigure(index, weight=1)
            label.bind("<Button-1>", lambda event, value=scope: self.set_filter_scope(value))
            self.filter_buttons[scope] = label
        self.filter_hint = self._label(root, variable=self.filter_status, font=self.small_font, color=MUTED,
                                       padx=6, pady=4, justify="left")
        self.filter_hint.pack(fill="x")
        self.filter_hint.bind("<Configure>", lambda event: self.filter_hint.configure(wraplength=max(120, event.width - 12)))

    def _search_clicked(self, point, previous):
        if (not self._search_box or not self._visible or self.active_tab != ROWS_TAB or self._viewing_draw()
                or self.mode == "brawl"):
            return False
        left, top, right, bottom = self._search_box
        if not (left <= point.x < right and top <= point.y < bottom):
            return False
        if previous and previous != self.hwnd:
            self._return_to = previous
        return True

    def _refresh_search_box(self, _event=None):
        left, top = self.search.winfo_rootx(), self.search.winfo_rooty()
        self._search_box = left, top, left + self.search.winfo_width(), top + self.search.winfo_height()

    def _begin_search(self, _event=None):
        self._searching = True
        if self._foreground and self._activate:
            previous = self._foreground()
            if previous != self.hwnd:
                self._return_to = previous
                self._activate(self.hwnd)
        self.search.focus_force()

    def _end_search(self, _event=None):
        if self.has_focus() and self._return_to and self._activate:
            self._activate(self._return_to)
        self._leave_search()
        return "break"

    def _leave_search(self, _event=None):
        self._searching = False
        self._return_to = None

    def has_focus(self):
        """Keep the sidebar visible while the user explicitly types a filter."""
        if self._foreground is not None:
            return bool(self.hwnd and self._foreground() == self.hwnd)
        return self._searching

    def set_filter_scope(self, scope):
        if scope not in FILTERS or scope == self.filter_scope:
            return
        self.filter_scope = scope
        self._filter_changed()

    def _filter_changed(self):
        self._stop_flash()
        self._apply_filter()
        self._render_cards(reset_scroll=True)

    def _apply_filter(self):
        tokens = _normalized(self.query.get()).split()
        self._rows = [row for row in self._all_rows if _matches(row, self.filter_scope, tokens)]
        if self._local_id and all(str(row["id"]) != self._local_id for row in self._rows):
            self._local_id = None
        matched = sum(row.get("count", 1) for row in self._rows)
        total = sum(row.get("count", 1) for row in self._all_rows)
        hint = "按牌名或属性筛选"
        if self._cuts:
            count = sum(group["count"] for group in self._cuts.values())
            required = self._redraft.get("cut_count", count)
            hint = f"还需移除 {required} 张 · 黄框候选 {count} 张"
            if self._redraft.get("partial"):
                hint += "（部分牌待核对）"
            if tokens:
                hint += f" · 筛选 {matched}/{total} 张"
        elif tokens:
            hint = f"列表显示 {matched}/{total} 张 · 全牌库统计保留"
        elif self._redraft and (notes := self._redraft.get("notes")):
            hint = notes if isinstance(notes, str) else notes[0]
        self.filter_hint.configure(fg=CUT_YELLOW if self._cuts else MUTED)
        self.filter_status.set(hint)
        for scope, label in self.filter_buttons.items():
            selected = scope == self.filter_scope
            label.configure(bg=ACCENT_SURFACE if selected else SURFACE, fg=ACCENT if selected else MUTED,
                            highlightbackground=ACCENT_BORDER if selected else HAIRLINE)

    def _scroll_page(self, parent, *, on_scroll=None):
        frame = tk.Frame(parent, bg=PANEL)
        canvas = tk.Canvas(frame, bg=PANEL, highlightthickness=0, bd=0)
        scroll = ttk.Scrollbar(frame, command=canvas.yview, style=self.scroll_style, takefocus=False)
        canvas.pack(side="left", fill="both", expand=True)

        def update_scroll(first, last):
            scroll.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scroll.pack_forget()
            elif not scroll.winfo_manager():
                scroll.pack(side="right", fill="y", before=canvas)
            if on_scroll is not None:
                on_scroll()

        canvas.configure(yscrollcommand=update_scroll)
        return frame, canvas

    def show(self, box):
        """Use the saved manual location or the current physical screen anchor."""
        if self._closed:
            return
        next_box = self._placement.resolve(tuple(map(int, box)))
        if next_box is None:
            return
        left, top, right, bottom = next_box
        if right - left < 160 or bottom - top < 180:
            self.hide()
            return
        self._place(next_box)

    def _place(self, box):
        if self._visible and self._placement.actual_box == box:
            return
        self._card_leave()
        apply_box(self.window, box, hwnd=self.hwnd, move=self._move, visible=self._visible)
        self._placement.actual_box = box
        self._visible = True
        self.window.after_idle(self._refresh_search_box)

    @property
    def custom_box(self):
        return self._placement.custom_box

    @property
    def current_box(self):
        return self._placement.actual_box if self._visible else None

    def reset_placement(self):
        self._placement.reset()

    def ensure_topmost(self):
        """Place a visible sidebar above ordinary windows without moving or activating it."""
        return bool(self._visible and self._restack and self._restack(self.hwnd))

    def hide(self):
        if self._visible:
            self._visible = False
            self._placement.finish()
            self._stop_flash()
            self._leave_search()
            self._search_box = None
            self._local_id = self._external_id = None
            self._card_leave()
            self._paint_highlight()
            self.window.withdraw()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._visible = False
        try:
            if self.window.winfo_exists():
                self._stop_flash()
                if self._counter_timer:
                    self.window.after_cancel(self._counter_timer)
                    self._counter_timer = None
                self._preview.close()
                self.window.destroy()
        except tk.TclError:
            pass  # The containing app may already have torn down its Tk interpreter.
        self.hwnd = None
        self._art_cache.clear()
        self._art_refs.clear()

    def set_mode(self, mode):
        mode = _sidebar_mode(mode)
        if mode is None or mode == self.mode:
            return
        if self._searching:
            self._end_search()
        self._stop_flash()
        self.mode = mode
        self._battle_model = self._match_id = None
        self._battle_visible = self._draw_active = False
        self._battle_side = "own"
        self._battle_section = "played"
        self._deck_view = "remaining" if mode == "arena" else "full"
        if self.query.get():
            self.query.set("")
        curve = self.tabs[CURVE_TAB]
        if mode == "arena":
            curve.pack(side="left", fill="x", expand=True, padx=2, before=self.tabs[BATTLE_TAB])
        else:
            curve.pack_forget()
            self.chart.delete("all")
            self.tag_canvas.delete("all")
        self.update({})
        self.select_tab(ROWS_TAB)
        self._render_battle(reset_scroll=True)
        if mode == "brawl":
            self._render_hand(reset_scroll=True)

    def update(self, model, *, confirmed_ids=(), confirmation_source=None):
        """Replace the read-only deck model and preserve the selected tab."""
        self.set_mode(model.get("mode"))
        confirmed = (_confirmed_delta(self.model, model, confirmed_ids, confirmation_source)
                     if self.mode == "arena" else ())
        self.model = model
        self._redraft = model.get("redraft") if self.mode == "arena" else None
        self._cuts = _cut_groups(self._redraft)
        deck_status = model.get("deck_status")
        rows = model.get("rows", ())
        if self.mode == "arena":
            self._all_rows = [*model.get("pending_rows", ()), *rows]
        elif self.mode == "ranked" and deck_status not in {"pending", "missing", "unknown"}:
            self._all_rows = list(rows)
        else:
            self._all_rows = []
        self._apply_filter()
        count = model.get("deck_count", 0)
        expected = model.get("expected_count")
        pending_count = sum(row.get("count", 1) for row in model.get("pending_rows", ())) if self.mode == "arena" else 0
        if pending_count:
            confirmed_count_text = str(count) if expected is None or expected == count else f"{count}/{expected}"
            caption = f"确认 {confirmed_count_text} · 待核对 {pending_count}"
        elif expected is None:
            caption = f"已识别 {count} 张"
        elif count != expected:
            caption = f"已识别 {count} / {expected} 张"
        else:
            caption = f"{count} 张"
        if model.get("waiting_for_game"):
            caption = "等待开局"
        elif self.mode == "ranked" and not self._all_rows:
            caption = "套牌待确认"
        self.count_text.set(caption)
        self._complete = (not pending_count and expected is not None and count == expected
                          and (self.mode != "ranked" or bool(self._all_rows)))
        overview = f"已确认 {count} 张"
        if expected is not None and count != expected:
            overview += f" · 已选 {expected} 张"
        if pending_count:
            overview += f" · 待核对 {pending_count} 张"
        if self._redraft:
            current = self._redraft.get("current_count", count)
            target = self._redraft.get("target_count", 30)
            overview = f"当前 {current} 张 · 目标 {target} 张"
            if cuts := self._redraft.get("cut_count"):
                overview += f" · 还需移除 {cuts} 张"
        self.overview.set(overview)
        self._paint_ranked_deck_info(deck_status)
        self._paint_heading()
        self._paint_count()
        self._paint_prediction()
        self._render_cards()
        if self.mode == "arena":
            self._render_curve()
            self._render_tags()
        if confirmed and self._visible:
            self._start_flash(confirmed)

    def _paint_count(self):
        if self.active_tab == BATTLE_TAB:
            model = self._battle_model or {}
            side = self._effective_battle_side()
            rows = model.get(f"{side}_{self._battle_section}")
            count = sum(row.get("count", 1) for row in (rows or ()))
            label = f"记录 {count} 张" if rows is not None else "等待日志核对"
            self.count_label.show(label, color=ACCENT if self._battle_model else MUTED,
                                  fill=ACCENT_SURFACE if self._battle_model else PANEL,
                                  edge=ACCENT_BORDER if self._battle_model else LINE)
            return
        if self.mode == "brawl":
            _, named, total = _brawl_hand(self._current_hand_model())
            label = f"手牌 {total} 张" if total is not None else f"确认 {named} 张" if named else "手牌待同步"
            self.count_label.show(label, color=ACCENT if total is not None or named else MUTED,
                                  fill=ACCENT_SURFACE if total is not None or named else PANEL,
                                  edge=ACCENT_BORDER if total is not None or named else LINE)
            return
        if self._viewing_draw() and self.active_tab == ROWS_TAB:
            model = self._battle_model or {}
            count = model.get("remaining_count")
            observed = model.get("remaining_observed_count", 0)
            label = (f"牌库 {count} 张" if count is not None else
                     f"至少 {observed} 张" if observed else "余量待核对")
            self.count_label.show(label, color=ACCENT if count is not None else MUTED,
                                  fill=ACCENT_SURFACE if count is not None else PANEL,
                                  edge=ACCENT_BORDER if count is not None else LINE)
            return
        if self._redraft:
            current = self._redraft.get("current_count", self.model.get("deck_count", 0))
            target = self._redraft.get("target_count", 30)
            complete = current == target
            self.count_label.show(f"{current} / {target} 张", color=ACCENT if complete else CUT_YELLOW,
                                  fill=ACCENT_SURFACE if complete else ALERT_SURFACE,
                                  edge=ACCENT_BORDER if complete else CUT_YELLOW)
            return
        flash = bool(self._flash_ids)
        border = ACCENT_BORDER if self._complete else LINE
        fill = ACCENT_SURFACE if flash or self._complete else PANEL
        if flash:
            border = _blend(border, ACCENT, .64 * (1 - self._flash_frame / FLASH_STEPS))
        self.count_label.show(self.count_text.get(), color=ACCENT if flash or self._complete else MUTED,
                              fill=fill, edge=border)

    def _paint_heading(self):
        title = ("当前对局" if self.active_tab == BATTLE_TAB else
                 "记牌器" if self.model.get("waiting_for_game") else
                 BRAWL_HAND_TAB if self.mode == "brawl" else
                 "当前余牌" if self._viewing_draw() and self.active_tab == ROWS_TAB else
                 RANKED_DECK_TAB if self.mode == "ranked" else
                 "完整套牌" if self._draw_active and self.active_tab == ROWS_TAB else
                 "地下重选" if self._redraft else "当前牌库")
        self.heading.configure(text=title)

    def _paint_ranked_deck_info(self, status):
        if self.mode != "ranked" or not self._all_rows:
            self.ranked_deck_info.pack_forget()
            return
        name = self.model.get("deck_name")
        source = self.model.get("deck_source")
        message = {"collection": "收藏套牌已核对", "partial": "已核对部分套牌",
                   "manual": "已读取套牌代码"}.get(status, "所选套牌已核对")
        self.ranked_deck_status.set("\n".join(filter(None, (name, f"{message} · {source}" if source else message))))
        if not self.ranked_deck_info.winfo_manager():
            self.ranked_deck_info.pack(fill="x", before=self.card_page.pack_slaves()[0])

    def _paint_prediction(self):
        prediction = self.model.get("prediction")
        if self.mode != "arena" or not prediction or self.active_tab == BATTLE_TAB:
            self.prediction_strip.pack_forget()
            return
        score = _prediction_number(prediction.get("total_score"))
        wins = _prediction_number(prediction.get("likely_wins"))
        calculating = prediction.get("model_status") == "pending"
        self.prediction_score.set(f"{score} 分" if score is not None else "计算中" if calculating else "待核对")
        self.prediction_wins.set(f"约 {wins} 胜" if wins is not None else "计算中" if calculating else "待预测")
        if not self.prediction_strip.winfo_manager():
            self.prediction_strip.pack(fill="x", padx=7, pady=(0, 6), before=self.body)

    def _start_flash(self, card_ids):
        self._stop_flash()
        self._flash_ids = card_ids
        self._flash_frame = 0
        self._advance_flash()

    def _advance_flash(self):
        self._flash_after = None
        if self._flash_frame >= FLASH_STEPS:
            self._stop_flash()
            return
        self._paint_count()
        self._paint_highlight(force=True)
        self._flash_frame += 1
        self._flash_after = self.window.after(30, self._advance_flash)

    def _stop_flash(self):
        if self._flash_after:
            self.window.after_cancel(self._flash_after)
            self._flash_after = None
        if self._flash_ids:
            self._flash_ids = frozenset()
            self._paint_count()
            self._paint_highlight(force=True)

    def select_tab(self, name):
        if (self.mode == "ranked" and name == RANKED_DECK_TAB) or (self.mode == "brawl" and name == BRAWL_HAND_TAB):
            name = ROWS_TAB
        if name not in self.tabs or name == CURVE_TAB and self.mode != "arena":
            return
        if name != ROWS_TAB and self._searching:
            self._end_search()
        self.active_tab = name
        if name != BATTLE_TAB:
            self._draft_tab = name
        self._card_leave()
        for tab_name, tab in self.tabs.items():
            selected = tab_name == name
            tab.configure(bg=ACCENT_SURFACE if selected else SURFACE, fg=ACCENT if selected else MUTED,
                          highlightbackground=ACCENT_BORDER if selected else HAIRLINE)
        self.card_page.pack_forget()
        self.draw_page.pack_forget()
        self.hand_page.pack_forget()
        self.curve_page.pack_forget()
        self.battle_page.pack_forget()
        list_page = self.hand_page if self.mode == "brawl" else self.draw_page if self._viewing_draw() else self.card_page
        page = {ROWS_TAB: list_page, CURVE_TAB: self.curve_page, BATTLE_TAB: self.battle_page}[name]
        page.pack(fill="both", expand=True)
        self._paint_heading()
        self._paint_count()
        self._paint_deck_view()
        self._paint_prediction()

    def _viewing_draw(self):
        return self.mode != "brawl" and self._draw_active and self._deck_view == "remaining"

    def _paint_deck_view(self):
        title = (RANKED_DECK_TAB if self.mode == "ranked" else BRAWL_HAND_TAB if self.mode == "brawl" else
                 "余牌" if self._viewing_draw() else "套牌" if self._draw_active else ROWS_TAB)
        self.tabs[ROWS_TAB].configure(text=title)
        if self._draw_active and self.active_tab == ROWS_TAB:
            self._paint_ledger_choices(self.deck_view_choices, self._deck_view)
            if not self.deck_view_bar.winfo_manager():
                below = self.prediction_strip if self.prediction_strip.winfo_manager() else self.body
                self.deck_view_bar.pack(fill="x", before=below)
        else:
            self.deck_view_bar.pack_forget()

    def select_deck_view(self, view):
        if not self._draw_active or view not in self.deck_view_choices or self._deck_view == view:
            return
        if view == "remaining" and self._searching:
            self._end_search()
        self._deck_view = view
        self.select_tab(ROWS_TAB)

    def show_full_deck(self):
        """Open the entire bound deck for an explicit show/rebind command."""
        if self.query.get():
            self.query.set("")
        if self._viewing_draw():
            self.select_deck_view("full")
        else:
            self.select_tab(ROWS_TAB)

    def update_battle(self, model):
        """Render observed battle facts and choose the mode's initial match view."""
        if model is None:
            if not self._battle_visible:
                return
            self._battle_visible = False
            self._set_draw_active(False)
            if self.active_tab == BATTLE_TAB:
                self.select_tab(self._draft_tab)
            self._render_battle()
            if self.mode == "brawl":
                self._paint_count()
                self._render_hand()
            return
        self.set_mode(model.get("mode"))
        if self._battle_visible and model == self._battle_model:
            return
        self._track_counter_changes(model)
        self._battle_visible = True
        self._battle_model = model
        match_id = model.get("match_id")
        self._set_draw_active(bool(self.mode != "brawl" and match_id and model.get("active", True)
                                   and model.get("phase") not in FINISHED_PHASES))
        new_match = bool(match_id and match_id != self._match_id)
        if new_match:
            self._match_id = match_id
            if not self._searching:
                if self.mode == "arena":
                    self._deck_view = "remaining"
                    self.select_tab(ROWS_TAB if self._draw_active else BATTLE_TAB)
                else:
                    self._deck_view = "full"
                    self._battle_side = "opponent" if self.mode == "ranked" else "own"
                    self.select_tab(ROWS_TAB)
        self._paint_count()
        self._render_battle(reset_scroll=new_match)
        if self._draw_active:
            self._render_draw_pile(reset_scroll=new_match)
        if self.mode == "brawl":
            self._render_hand(reset_scroll=new_match)

    def _track_counter_changes(self, model):
        previous = self._battle_model or {}
        if not self._battle_visible or previous.get("match_id") != model.get("match_id"):
            self._counter_expanded = False
            self._counter_deltas = {}
            return
        old = {r["key"]: r["value"] for r in previous.get("counters", ())}
        changes = {}
        for row in model.get("counters", ()):
            key = row["key"]
            if key in old or key == "plagues":
                delta = row["value"] - old.get(key, 0)
                if delta > 0:
                    changes[key] = delta
                elif delta < 0:
                    self._counter_deltas.pop(key, None)
        if changes:
            self._counter_deltas = changes
            if self._counter_timer:
                self.window.after_cancel(self._counter_timer)
            self._counter_timer = self.window.after(2800, self._clear_counter_changes)

    def _clear_counter_changes(self):
        self._counter_timer = None
        self._counter_deltas = {}
        if not self._closed:
            self._render_battle()

    def _toggle_counters(self, event):
        self._counter_expanded = not self._counter_expanded
        self._render_battle(reset_scroll=True)

    def _set_draw_active(self, active):
        if self._draw_active == active:
            return
        self._draw_active = active
        self._deck_view = "full" if self.mode == "ranked" or active and self._searching else "remaining"
        if active:
            self._stop_flash()
            if self._redraft:
                # The battle feed can arrive before the confirmed deck model.
                self.update({**self.model, "redraft": None})
        if self.active_tab == ROWS_TAB:
            self.select_tab(ROWS_TAB)
        else:
            self._paint_deck_view()

    def _effective_battle_side(self):
        return self._battle_side if (self._battle_model or {}).get("show_opponent", True) else "own"

    def select_battle_side(self, side):
        if side not in self.battle_sides or (side == "opponent" and not
                                             (self._battle_model or {}).get("show_opponent", True)):
            return
        self._battle_side = side
        self._paint_count()
        self._render_battle(reset_scroll=True)

    def select_battle_section(self, section):
        if section in self.battle_sections:
            self._battle_section = section
            self._paint_count()
            self._render_battle(reset_scroll=True)

    @staticmethod
    def _paint_ledger_choices(labels, selected, *, disabled=None):
        for key, label in labels.items():
            is_selected = key == selected
            label.configure(bg=ACCENT_SURFACE if is_selected else SURFACE,
                            fg=ACCENT if is_selected else MUTED,
                            cursor="" if key == disabled else "hand2",
                            state="disabled" if key == disabled else "normal",
                            highlightbackground=ACCENT_BORDER if is_selected else HAIRLINE)

    def _render_battle(self, reset_scroll=False):
        model = self._battle_model or {}
        turn = model.get("turn")
        ended = model.get("phase") in FINISHED_PHASES or model.get("active") is False
        state_text = "上局记录" if model and not self._battle_visible else "本局结束" if ended else "对局进行中"
        self.battle_status.set(state_text + (f" · 第 {turn} 回合" if turn else "") if model else "等待已识别对局")
        side = self._effective_battle_side()
        self._paint_ledger_choices(self.battle_sides, side,
                                   disabled="opponent" if not model.get("show_opponent", True) else None)
        self._paint_ledger_choices(self.battle_sections, self._battle_section)
        if not model:
            sections = [(None, (), "识别到对局后，这里会显示公开记录。")]
        else:
            player = "我方" if side == "own" else "对手"
            rows = model.get(f"{side}_{self._battle_section}")
            if self._battle_section == "graveyard":
                label = f"{player}坟场"
                empty = "坟场待日志核对。" if rows is None else "尚无已核对的死亡记录。"
            else:
                label = f"{player}已打出"
                empty = "尚无已核对的出牌。"
            sections = [(label, rows, empty)]
            if side == "opponent" and self._battle_section == "played" and (revealed := model.get("opponent_revealed")):
                sections.append(("对手公开卡牌", revealed, "暂无"))
        self._paint_archetype(model, side, sections)
        self._render_ledger(self.battle_canvas, sections, notes=model.get("notes"), reset_scroll=reset_scroll,
                            counters=model.get("counters"))

    def _paint_archetype(self, model, side, sections):
        if self.mode != "ranked" or not model or side != "opponent" or self._battle_section != "played":
            self.archetype_label.pack_forget()
            self.archetype_text.set("")
            return
        report = model.get("opponent_archetype") or {}
        name = report.get("name") or report.get("label")
        likely = report.get("status") == "likely" and name
        message = f"可能套牌 · {name}" if likely else "公开证据不足 · 暂无法判断对手套牌"
        source = report.get("source")
        note = report.get("note")
        self.archetype_text.set("\n".join(filter(None, (message, f"来源 · {source}" if source else None, note))))
        if not self.archetype_label.winfo_manager():
            self.archetype_label.pack(fill="x", before=self.battle_ledger)
        if evidence := report.get("evidence") or report.get("cards"):
            sections.insert(0, ("参考线索 · 已公开卡牌", evidence, "暂无已核对线索。"))

    def _current_hand_model(self):
        model = self._battle_model or {}
        return (model if self._battle_visible and model.get("active", True)
                and model.get("phase") not in FINISHED_PHASES else {})

    def _render_hand(self, reset_scroll=False):
        model = self._current_hand_model()
        rows, named, total = _brawl_hand(model)
        if total == 0:
            caption, empty = "当前手牌已空", "暂无手牌。"
        elif total is not None:
            caption = f"已辨认 {named}/{total} 张手牌" if named < total else f"当前手牌 {total} 张"
            empty = "手牌名称待日志核对。"
        elif rows:
            caption, empty = f"已辨认 {named} 张手牌", "手牌名称待日志核对。"
        elif self._battle_visible and not model:
            caption, empty = "本局已结束", "对局记录可在对局页查看。"
        else:
            caption, empty = "等待手牌同步", "日志确认手牌后会显示在这里。"
        remaining = model.get("remaining_count")
        observed = model.get("remaining_observed_count")
        if model:
            if type(remaining) is int and remaining >= 0 and model.get("remaining_count_exact") is not False:
                caption += f"\n日志确认牌库余量 {remaining} 张"
            elif type(observed) is int and observed > 0:
                caption += f"\n日志观察到牌库至少 {observed} 张"
            else:
                caption += "\n牌库余量待确认"
        self.hand_status.set(caption)
        sections = [(None, rows if total != 0 else (), empty)]
        if (seen := model.get("own_seen")) is not None:
            sections.append(("本局已见牌", seen, "暂无已观察到的牌。"))
        self._render_ledger(self.hand_canvas, sections, reset_scroll=reset_scroll)

    def _render_draw_pile(self, reset_scroll=False):
        model = self._battle_model or {}
        status = model.get("remaining_status")
        exact = bool(model.get("remaining_exact"))
        if status == "exact" or exact:
            description = "牌库位置已核对"
        elif model.get("remaining_count") is not None:
            names_unconfirmed = model.get("remaining_unknown_count") or model.get("remaining_unnamed_count")
            description = "已确认数量 · 部分名称待核对" if names_unconfirmed else "数量已确认 · 牌名以日志为准"
        elif model.get("remaining_observed_count"):
            description = "只显示日志能核对的余牌"
        else:
            description = "缺少足够日志核对余牌"
        self.draw_status.set(description)
        # Previous builds use `remaining` for unplayed starts, which is not a draw-pile observation.
        rows = _draw_rows(model.get("remaining") or ()) if status is not None or exact else []
        unknown = model.get("remaining_unknown_count") or 0
        shown_unknown = sum(row.get("count", 1) for row in rows if row.get("origin") == "unconfirmed")
        if unknown > shown_unknown:
            rows.append({"name": "名称待核对", "count": unknown - shown_unknown, "origin": "unconfirmed"})
        empty = "牌库已空。" if model.get("remaining_count") == 0 else "当前没有已核对的余牌名称。"
        self._render_ledger(self.draw_canvas, [(None, rows, empty)], notes=model.get("remaining_notes"),
                            reset_scroll=reset_scroll)

    def _draw_counters(self, canvas, rows, width):
        # Keep the whole ledger scrollable even in a short, resized sidebar.
        left, right = 12, width - 13
        bg = canvas.create_rectangle(4, 3, width - 5, 4, fill=SURFACE, outline=ACCENT_BORDER)
        y = 10
        canvas.create_text(left, y, text="机制计数", anchor="nw", font=self.bold_font, fill=ACCENT)
        limit = 4
        if len(rows) > limit:
            label = "收起" if self._counter_expanded else f"全部 {len(rows)} 项 ›"
            canvas.create_text(right, y + 2, text=label, anchor="ne", font=self.small_font, fill=ACCENT,
                               tags=("toggle-counters",))
        y += self.bold_font.metrics("linespace") + 6
        for row in rows if self._counter_expanded else rows[:limit]:
            canvas.create_line(left, y, right, y, fill=HAIRLINE)
            y += 5
            value = row["display"]
            if row["reached"]:
                value = "已达成  " + value
            delta = self._counter_deltas.get(row["key"])
            if delta:
                value = f"+{delta}   " + value
            vf = self.small_font if self.bold_font.measure(value) > width * .35 else self.bold_font
            available = right - left - vf.measure(value) - 10
            title = canvas.create_text(left, y, text=row["title"], font=self.name_font, anchor="nw", fill=TEXT,
                                       width=max(52, available))
            if available < 52:
                y = canvas.bbox(title)[3]
            canvas.create_text(right, y, text=value, font=vf, fill=ACCENT if row["exact"] else ALERT, anchor="ne")
            y = max(canvas.bbox(title)[3], y + vf.metrics("linespace")) + 3
            if goal := row.get("target"):
                canvas.create_rectangle(left, y, right, y + 3, fill=HAIRLINE, outline="")
                frac = row.get("fraction", min(1, row["value"] / goal))
                if frac:
                    canvas.create_rectangle(left, y, left + (right-left) * frac, y + 3, fill=ACCENT, outline="")
                y += 7
            if row["detail"]:
                line = canvas.create_text(left, y, text=row["detail"], anchor="nw", width=right-left,
                                          font=self.small_font, fill=MUTED)
                y = canvas.bbox(line)[3] + 3
            y += 4
        canvas.coords(bg, 4, 3, width - 5, y + 1)
        return y + 5

    def _render_ledger(self, canvas, sections, *, notes=None, reset_scroll=False, counters=None):
        previous = 0 if reset_scroll else canvas.yview()[0]
        canvas.delete("all")
        self._art_refs[canvas] = []
        hovered_rows = self._ledger_rows[canvas] = []
        width = max(160, canvas.winfo_width())
        y = self._draw_counters(canvas, counters, width) if counters else 3

        def text(value, *, font=None, color=MUTED, left=7, right=8):
            nonlocal y
            font = font or self.small_font
            item = canvas.create_text(left, y, text=value, font=font, fill=color,
                                      anchor="nw", width=max(40, width - left - right))
            y = max(y + font.metrics("linespace"), canvas.bbox(item)[3]) + 4

        for title, rows, empty in sections:
            if title:
                if y > 3:
                    y += 5
                    canvas.create_line(7, y, width - 8, y, fill=HAIRLINE)
                    y += 6
                text(title, font=self.bold_font, color=TEXT)
            if not rows:
                text(empty)
            for row in rows or ():
                top = y
                cost = row.get("cost")
                card_id = row.get("id") or row.get("card_id")
                origin = row.get("origin")
                name, color = self._ledger_name(row, card_id, origin)
                count_text = f"×{row.get('count', 1)}"
                copy_width = self.small_font.measure(count_text) + 16
                if color != MUTED:
                    self._draw_card_art(canvas, card_id, y - 1, self.name_font.metrics("linespace") + 4, width)
                canvas.create_text(8, y + 2, text=cost if cost is not None else "—", font=self.small_font,
                                   fill=MUTED if color == MUTED else ACCENT, anchor="nw")
                canvas.create_text(width - 8, y + 2, text=count_text, font=self.small_font,
                                   fill=MUTED if color == MUTED else ACCENT, anchor="ne")
                text(name, font=self.name_font, color=color, left=34, right=copy_width)
                if color != MUTED and card_id:
                    hovered_rows.append((top, y, row))
        for note in (notes,) if isinstance(notes, str) else (notes or ()):
            if note:
                text(note)
        canvas.configure(scrollregion=(0, 0, width, y + 4), yscrollincrement=self.row_height)
        canvas.yview_moveto(previous)
        self._sync_ledger_preview(canvas)

    def _bind_ledger_preview(self, canvas):
        canvas.bind("<Motion>", lambda event: self._ledger_motion(canvas, event.y))
        canvas.bind("<Leave>", lambda _: self._ledger_leave(canvas))

    def _ledger_motion(self, canvas, y):
        self._ledger_hover = canvas, y
        self._sync_ledger_preview(canvas)

    def _ledger_leave(self, canvas):
        if self._ledger_hover and self._ledger_hover[0] is canvas:
            self._ledger_hover = None
            self._preview.hide()

    def _sync_ledger_preview(self, canvas):
        if not self._ledger_hover or self._ledger_hover[0] is not canvas or not canvas.winfo_ismapped():
            return
        y = canvas.canvasy(self._ledger_hover[1])
        for top, bottom, row in self._ledger_rows.get(canvas, ()):
            if top <= y < bottom:
                self._request_preview(canvas, row, top, bottom)
                return
        self._preview.hide()

    @staticmethod
    def _ledger_name(row, card_id, origin):
        explicit_name = row.get("name_zh") or row.get("name") or ""
        if origin in {"coin", "game_rule"} and card_id == "GAME_005":
            explicit_name = "幸运币"
        name_missing = (not explicit_name or explicit_name == card_id or row.get("has_name") is False
                        or explicit_name in {"未识别生成牌", "未辨认随从", "未辨认卡牌", "名称待核对"})
        if origin == "unconfirmed":
            return (explicit_name if not name_missing else "名称待核对"), MUTED
        if origin in {"generated", "created"}:
            return (f"{explicit_name} · 生成", ACCENT) if not name_missing else ("名称待核对 · 生成", MUTED)
        if origin in {"coin", "game_rule"}:
            return (f"{explicit_name} · 规则牌", ACCENT) if not name_missing else ("名称待核对 · 规则牌", MUTED)
        if name_missing:
            return "名称待核对", MUTED
        return explicit_name, TEXT

    @staticmethod
    def _wheel(canvas, event):
        ticks = max(1, abs(event.delta) // 120)
        if event.delta:
            canvas.yview_scroll(-ticks if event.delta > 0 else ticks, "units")
        return "break"

    def _card_wheel(self, event):
        result = self._wheel(self.card_canvas, event)
        self._card_motion(event)
        return result

    def _shorten(self, label, width, font=None):
        font = font or self.name_font
        if font.measure(label) <= width:
            return label
        while label and font.measure(label + "…") > width:
            label = label[:-1]
        return label + "…"

    def _minion_lines(self, row, width):
        body = _minion_body(row)
        traits = _minion_traits(row)
        if (not body and not traits) or width < 120:
            return ()
        segments = []
        if body:
            label, color = ("身材达标", BODY_MEETS) if body["meets"] else ("身材偏低", BODY_LOW)
            stats = f"{body['attack']}/{body['health']} · {label}"
            segments.append((stats, color, "body-status"))
        segments.extend((trait, MUTED, "body-trait") for trait in traits)
        font = self.compact_font
        left, right = 29, width - 9
        lines = [[]]
        x = left
        for value, fill, tag in segments:
            value = self._shorten(value, right - left, font)
            separator = " · " if lines[-1] else ""
            if lines[-1] and x + font.measure(separator + value) > right:
                lines.append([])
                x, separator = left, ""
            if separator:
                lines[-1].append((x, separator, MUTED, "body-separator"))
                x += font.measure(separator)
            lines[-1].append((x, value, fill, tag))
            x += font.measure(value)
        return lines

    def _draw_card_art(self, canvas, card_id, top, height, width):
        if not self._load_strip or not card_id or width < 120 or height < 10:
            return
        art_width = round(width * .60)
        key = str(card_id), art_width, height
        if key not in self._art_cache:
            art = None
            try:
                source = self._load_strip(str(card_id))
                if isinstance(source, Image.Image) and source.width and source.height:
                    size = (art_width, height)
                    cropped = ImageOps.fit(source.convert("RGBA"), size, Image.Resampling.LANCZOS,
                                           centering=(.55, .48))
                    art = Image.blend(cropped.convert("RGB"), Image.new("RGB", size, (30, 40, 47)), .19)
                    fade = Image.new("L", (art_width, 1))
                    fade.putdata([round(187 * min(1, i / (art_width * .49)) *
                                        min(1, (art_width - i) / (art_width * .22))) for i in range(art_width)])
                    art.putalpha(ImageChops.multiply(fade.resize(size), cropped.getchannel("A")))
                    art = ImageTk.PhotoImage(art, master=self.window)
            except (OSError, ValueError):
                art = None
            self._art_cache[key] = art
            if len(self._art_cache) > MAX_ROW_IMAGES:
                self._art_cache.popitem(last=False)
        self._art_cache.move_to_end(key)
        if art := self._art_cache[key]:
            self._art_refs[canvas].append(art)
            canvas.create_image(width - 2, top, image=art, anchor="ne", tags="card-art")

    def _render_cards(self, reset_scroll=False):
        canvas = self.card_canvas
        previous_y = 0 if reset_scroll else canvas.yview()[0]
        canvas.delete("all")
        self._art_refs[canvas] = []
        self._cut_tip_key = None
        self._items = []
        self._row_edges = [0]
        width = max(1, canvas.winfo_width())
        detail_height = self.compact_font.metrics("linespace")
        if not self._rows:
            empty = "没有符合筛选条件的牌" if self._all_rows else (
                "选择套牌或进入竞技场后自动同步" if self.model.get("waiting_for_game") else
                "等待确认所选套牌" if self.mode == "ranked" else
                "尚未选牌" if self.model.get("expected_count") == 0 else "等待识别已选牌")
            self._empty(canvas, empty)
        for row in self._rows:
            top = self._row_edges[-1]
            mid = top + self.row_height / 2
            lines = self._minion_lines(row, width)
            bottom = top + self.row_height + (len(lines) * detail_height + 4 if lines else 0)
            self._row_edges.append(bottom)
            card_id = str(row["id"])
            background = canvas.create_rectangle(1, top + 1, width - 1, bottom - 1,
                                                 outline="", fill=PANEL)
            self._draw_card_art(canvas, card_id, top + 2, self.row_height - 4, width)
            cost = canvas.create_text(15, mid, text=row.get("cost") if row.get("cost") is not None else "—",
                                      font=self.small_font, fill=ACCENT)
            reserved = 88 if row.get("pending") else 66
            multiplicity = row.get('count', 1)
            label = (('待核对' if multiplicity == 1 else f'待核对 ×{multiplicity}')
                     if row.get("pending") else f'×{multiplicity}')
            cut = self._cuts.get(card_id) if not row.get("pending") else None
            if cut:
                badge = _cut_badge(cut)
                badge_right = width - self.small_font.measure(label) - 15
                if cut["steps"] and badge_right - self.small_font.measure(badge) < 44 + self.name_font.measure("卡牌…"):
                    badge = badge.replace("候选 ", "#").replace(" ×", "×")
                badge_left = badge_right - self.small_font.measure(badge) - 10
                badge_half = self.small_font.metrics("linespace") / 2 + 2
                canvas.create_rectangle(badge_left, mid - badge_half, badge_right, mid + badge_half,
                                        fill=CUT_YELLOW, outline="", tags="cut-badge")
                canvas.create_text((badge_left + badge_right) / 2, mid, text=badge, fill=CUT_INK,
                                   font=self.small_font, tags="cut-badge")
                reserved = max(reserved, width - badge_left + 34)
            name = canvas.create_text(29, mid, text=self._shorten(str(row.get("name") or card_id), width - reserved),
                                      font=self.name_font, fill=TEXT, anchor="w")
            copies = canvas.create_text(width - 8, mid, text=label, font=self.small_font,
                                        fill=MUTED, anchor="e")
            for line_number, line in enumerate(lines):
                y = top + self.row_height + line_number * detail_height
                for x, value, fill, tag in line:
                    canvas.create_text(x, y, text=value, font=self.compact_font, fill=fill, anchor="nw", tags=tag)
            if cut and width > 8:
                # Draw over the artwork and outside the hover/confirmation fill.
                canvas.create_rectangle(2, top + 2, width - 2, bottom - 2, width=2,
                                        outline=CUT_YELLOW, fill="", tags="cut-frame")
                canvas.create_line(4, top + 2, 4, bottom - 2, width=3, fill=CUT_YELLOW, tags="cut-rail")
            self._items.append((card_id, background, cost, name, copies))
        canvas.configure(scrollregion=(0, 0, width, self._row_edges[-1]), yscrollincrement=self.row_height)
        canvas.yview_moveto(previous_y)
        self._paint_highlight(force=True)
        self._sync_card_pointer()

    def _empty(self, canvas, message):
        canvas.create_text(8, 9, text=message, font=self.small_font, fill=MUTED, anchor="nw")

    def _card_motion(self, event):
        self._cut_pointer = event.y
        self._sync_card_pointer()

    def _card_index_at(self, screen_y):
        index = bisect_right(self._row_edges, self.card_canvas.canvasy(screen_y)) - 1
        return index if 0 <= index < len(self._rows) else None

    def _sync_card_pointer(self):
        if self._cut_pointer is not None:
            index = self._card_index_at(self._cut_pointer)
            row = self._rows[index] if index is not None else None
            self._set_local(str(row["id"]) if row else None)
            if row and not row.get("pending") and self.card_canvas.winfo_ismapped():
                self._request_preview(self.card_canvas, row, self._row_edges[index], self._row_edges[index + 1])
            else:
                self._preview.hide()
        self._render_cut_tooltip()

    def _request_preview(self, canvas, row, top, bottom):
        center = canvas.winfo_rooty() + (top + bottom) / 2 - canvas.canvasy(0)
        self._preview.request(row, self._placement.actual_box, center)

    def _card_leave(self, _event=None):
        self._cut_pointer = None
        self._ledger_hover = None
        self._preview.hide()
        self._render_cut_tooltip()
        self._set_local(None)

    def _render_cut_tooltip(self):
        canvas = self.card_canvas
        tag = "cut-tooltip"
        pointer = self._cut_pointer
        if pointer is None or self.active_tab != ROWS_TAB:
            if self._cut_tip_key is not None:
                canvas.delete(tag)
                self._cut_tip_key = None
            return
        canvas_top = canvas.canvasy(0)
        canvas_height = canvas.winfo_height()
        width = canvas.winfo_width()
        index = self._card_index_at(pointer)
        row = self._rows[index] if 0 <= pointer < canvas_height and index is not None else {}
        recommendation = self._cuts.get(str(row.get("id"))) if not row.get("pending") else None
        show_body = bool(row and canvas.canvasy(pointer) >= self._row_edges[index] + self.row_height)
        stats = _minion_body(row) if show_body else None
        key = (index, canvas_top, width, canvas_height, bool(stats)) if (recommendation or stats) and width >= 120 else None
        if key == self._cut_tip_key:
            return
        self._cut_tip_key = key
        canvas.delete(tag)
        if key is None:
            return
        content_width = width - 31
        explanation = []
        if recommendation:
            if len(recommendation["steps"]) > 1:
                ranks = "、".join(map(str, recommendation["steps"]))
                explanation.append(f"同名牌占候选第 {ranks} 位。")
            reasons = recommendation["reasons"]
            explanation.extend(f"• {reason}" for reason in reasons)
            if not reasons:
                explanation.append("暂无详细理由。")
        if stats:
            explanation.append(f"攻击 {stats['attack']} + 生命 {stats['health']} = {stats['total']}，参考线 {stats['benchmark']}。")
        body = "\n".join(explanation)
        title_text = _cut_badge(recommendation) if recommendation else "印刷身材"
        title = canvas.create_text(15, 0, text=title_text, font=self.bold_font,
                                   fill=CUT_YELLOW if recommendation else ACCENT, anchor="nw", tags=tag)
        title_height = self.bold_font.metrics("linespace")
        body_item = canvas.create_text(15, title_height + 3, text=body, font=self.small_font, fill=TEXT,
                                       width=content_width, anchor="nw", tags=tag)
        max_height = max(title_height * 2 + 14, canvas_height - 12)
        while (bounds := canvas.bbox(body_item)) and bounds[3] + 13 > max_height and len(body) > 24:
            body = body[:-12].rstrip() + "…"
            canvas.itemconfigure(body_item, text=body)
        tooltip_height = (canvas.bbox(body_item) or (0, 0, 0, title_height))[3] + 13
        row_start, row_end = self._row_edges[index:index + 2]
        bottom_limit = canvas_top + canvas_height - 5
        best = row_end + 4 if row_end + 4 + tooltip_height <= bottom_limit else row_start - tooltip_height - 4
        top = max(canvas_top + 5, min(best, bottom_limit - tooltip_height))
        canvas.move(tag, 0, top + 6)
        background = canvas.create_rectangle(6, top, width - 7, top + tooltip_height, fill=SURFACE,
                                             outline=CUT_YELLOW if recommendation else ACCENT_BORDER, tags=tag)
        canvas.tag_lower(background, title)

    def _set_local(self, card_id):
        self._local_id = card_id
        self._paint_highlight()

    def highlight(self, card_id=None):
        """Highlight drafted partners of the hovered game candidate."""
        self._external_id = str(card_id) if card_id is not None else None
        self._paint_highlight()

    def _paint_highlight(self, force=False):
        local = self._local_id
        field = "deck_related" if local else "offer_related"
        mapping = self.model.get(field, self.model.get("related", {}))
        related = frozenset(mapping.get(local or self._external_id, ()))
        if not force and (local, related) == (self._painted_hover, self._painted_related):
            return
        self._painted_hover, self._painted_related = local, related
        self.card_canvas.delete("confirmation-sparks")
        for index, (card_id, background, _, name, _) in enumerate(self._items):
            linked = card_id in related
            color = LINK if linked else (RAISED if card_id == local else PANEL)
            confirmed = card_id in self._flash_ids and not self._rows[index].get("pending")
            if confirmed and self.active_tab == ROWS_TAB:
                intensity = (1 - self._flash_frame / FLASH_STEPS) ** 2
                color = _blend(color, ACCENT_BORDER, .8 * intensity)
                self._draw_sparks(index, color, intensity)
            self.card_canvas.itemconfigure(background, fill=color)
            self.card_canvas.itemconfigure(name, fill=ACCENT if linked or confirmed else TEXT)

    def _draw_sparks(self, row_index, background, intensity):
        canvas = self.card_canvas
        x = canvas.winfo_width() - 52
        y = self._row_edges[row_index] + self.row_height / 2
        motion = self._flash_frame / FLASH_STEPS
        brightness = _blend(background, ACCENT, min(1, .86 * intensity + .12))
        # A few small, deterministic sparks contained inside the right end of this row.
        for index in range(4):
            angle = (index * 1.93) + .6
            point_x = x + math.cos(angle) * (4 + motion * 10)
            point_y = y + math.sin(angle) * (2 + motion * 5)
            radius = max(1, 1.8 * intensity)
            canvas.create_oval(point_x - radius, point_y - radius, point_x + radius, point_y + radius,
                               outline="", fill=brightness, tags="confirmation-sparks")
        canvas.tag_raise("confirmation-sparks")
        canvas.tag_raise("cut-tooltip")

    def _render_curve(self):
        chart = self.chart
        chart.delete("all")
        if self.mode != "arena":
            return
        width = chart.winfo_width()
        height = chart.winfo_height()
        if width < 80 or height < 46:
            return
        exact_curve = self.model.get("curve") or ()
        actual = ()
        if len(exact_curve) == 11 and all(type(value) is int and value >= 0 for value in exact_curve):
            known_empty = (self.model.get("deck_count") == self.model.get("expected_count") == 0
                           and not self.model.get("pending_rows"))
            if any(exact_curve) or known_empty:
                actual = (*exact_curve[:7], sum(exact_curve[7:]))
        reference = self.model.get("curve_reference") or {}
        target = reference.get("target") or ()
        if len(target) != 8 or any(type(value) is not int or value < 0 for value in target):
            target = curve_reference()["target"]

        maximum = max(1, *actual, *target)
        tick_step = max(1, math.ceil(maximum / 4))
        upper = math.ceil(maximum / tick_step) * tick_step
        line_height = self.compact_font.metrics("linespace")
        baseline = height - line_height - 4
        top = min(line_height + 6, baseline / 3)
        scale = (baseline - top) / upper
        left, right = max(21, self.compact_font.measure(str(upper)) + 9), width - 13
        columns = [left + index * (right - left) / 7 for index in range(8)]
        for tick in range(0, upper + 1, tick_step):
            y = baseline - tick * scale
            chart.create_line(left - 3, y, right + 3, y, fill=LINE if tick == 0 else HAIRLINE, tags="curve-grid")
            chart.create_text(left - 6, y, text=tick, fill=MUTED, font=self.compact_font, anchor="e", tags="curve-axis")
        for index, x in enumerate(columns):
            chart.create_text(x, baseline + 2, text=index if index < 7 else "7+", fill=MUTED,
                              font=self.compact_font, anchor="n", tags="curve-axis")
        for values, color, tag, radius, dash in ((target, CURVE_REFERENCE_COLOR, "curve-reference", 3.4, (5, 3)),
                                                  (actual, CURVE_CURRENT_COLOR, "curve-current", 2.0, ())):
            if not values:
                continue
            anchors = [(x, baseline - scale * value) for x, value in zip(columns, values)]
            points = list(anchors[0])
            for (x1, y1), (x2, y2) in zip(anchors, anchors[1:]):
                bend = (x2 - x1) / 3
                points.extend((x1 + bend, y1, x2 - bend, y2, x2, y2))
            chart.create_line(*points, smooth="raw", fill=color, width=4 if dash else 2,
                              dash=dash, tags=("curve-series", tag))
            for (x, y), value in zip(anchors, values):
                chart.create_oval(x - radius, y - radius, x + radius, y + radius, outline=color,
                                  fill="" if dash else color, tags=tag + "-point")
                if not dash and value:
                    chart.create_text(x, y - 3, text=value, fill=TEXT, font=self.compact_font, anchor="s",
                                      tags="curve-current-value")
        uncategorized = self.model.get("unclassified_count", 0)
        note = f"费用未确认 {uncategorized} 张" if uncategorized else "当前套牌费用待同步" if not actual else ""
        self.unknown_cost.set(note)
        if note:
            self.unknown_label.pack(fill="x", after=self.chart)
        else:
            self.unknown_label.pack_forget()

    def _render_tags(self):
        canvas = self.tag_canvas
        previous_y = canvas.yview()[0]
        canvas.delete("all")
        if self.mode != "arena":
            return
        width = max(1, canvas.winfo_width())
        y = 3
        line_height = self.name_font.metrics("linespace") + 4

        def text(value, *, font=None, color=MUTED, indent=7):
            nonlocal y
            font = font or self.small_font
            item = canvas.create_text(indent, y, text=value, font=font, fill=color,
                                      anchor="nw", width=max(40, width - indent - 9))
            bounds = canvas.bbox(item)
            y = max(y + font.metrics("linespace"), bounds[3]) + 4

        def section(title):
            nonlocal y
            if y > 3:
                y += 5
                canvas.create_line(7, y - 2, width - 8, y - 2, fill=HAIRLINE)
                y += 5
            text(title, font=self.bold_font, color=TEXT)

        def cards(entries):
            return "、".join(f"{row.get('name') or row['id']} ×{row.get('count', 1)}" for row in entries)

        if prediction := self.model.get("prediction"):
            section("胜场预测")
            deck_size = prediction.get("recognized_count", prediction.get("deck_size", self.model.get("deck_count", 0)))
            target_size = prediction.get("target_size", 30)
            count = (f"已确认 {deck_size} 张 · 目标 {target_size} 张" if deck_size > target_size else
                     f"已确认 {deck_size}/{target_size} 张")
            if prediction.get("total_score") is not None and (rated := prediction.get("rated_cards")) is not None:
                count += f" · 有评分数据 {rated} 张"
            text(count)
            if (average := _prediction_number(prediction.get("average_score"))) is not None:
                text(f"单卡平均 {average} 分")
            if (expected := _prediction_number(prediction.get("expected_wins"))) is not None:
                text(f"平均预测 {expected} 胜", color=ACCENT)
            low, high = (_prediction_number(prediction.get(key)) for key in ("range_low", "range_high"))
            if low is not None and high is not None:
                text(f"预计区间 {low}–{high} 胜")
            notes = prediction.get("details") or ()
            for detail in (notes,) if isinstance(notes, str) else notes:
                text(detail)

        section("打法分析")
        style = self.model.get("strategy") or {}
        if style.get("style"):
            text(style["style"], font=self.bold_font, color=ACCENT)
        text(style.get("text") or "已确认卡牌不足，暂未形成打法判断。")
        if style.get("source"):
            text(style["source"], color=MUTED)

        section("实际费用")
        costs = self.model.get("curve_exact", ())
        if costs:
            for group in costs:
                text(f"{group['cost']} 费 · {group['count']} 张", color=ACCENT)
        elif any(self.model.get("curve", ())):
            for cost, count in enumerate(self.model['curve']):
                if count:
                    text(f"{cost if cost < 10 else '10+'} 费 · {count} 张", color=ACCENT)
        else:
            text("暂无")

        attribute_cards = self.model.get("attribute_cards") or {}
        groups = [("牌类", "types"), ("种族", "tribes"), ("关键词", "keywords"), ("机制", "mechanics")]
        if self.model.get("traits"):
            groups.append(("功能", "traits"))
        for title, field in groups:
            section(title)
            pairs = self.model.get(field, ())
            if not pairs:
                text("暂无")
            for label, count in pairs:
                canvas.create_text(7, y, text=self._shorten(label, width - 48), font=self.name_font,
                                   fill=TEXT, anchor="nw")
                canvas.create_text(width - 8, y, text=f"{count} 张", font=self.small_font, fill=ACCENT, anchor="ne")
                y += line_height
                if entries := attribute_cards.get(field, {}).get(label):
                    text(cards(entries), indent=12)
        canvas.configure(scrollregion=(0, 0, width, y), yscrollincrement=line_height)
        canvas.yview_moveto(previous_y)
