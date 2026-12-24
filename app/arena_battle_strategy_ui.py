"""Non-activating live battle recommendations and public board metrics."""

import math
import os
import time
import tkinter as tk
from tkinter import font as tkfont, ttk

from arena_floating import FloatingPlacement, apply_box, work_area
from arena_glass import (
    ACCENT, ACCENT_BORDER, ACCENT_SURFACE, BASE, FONT, HAIRLINE, MUTED,
    OUTLINE, PANEL, RAISED, SIDEBAR_OPACITY, TEXT, GlassChip, glass_frame, style_scrollbar,
)


_PROMPTS = {
    "mulligan": ("起手留牌", "起手留牌", "正在核对起始手牌与先后手。"),
    "discover": ("发现选牌", "发现三选一", "正在比较三张候选牌与当前场面。"),
    "assemble": ("拼装选词条", "拼装四选一", "正在比较替换后的四种组合。"),
    "effect": ("选择效果", "随从效果", "正在估算各项效果的收益。"),
    "effect_target": ("指定目标", "效果目标", "正在核对可选择的目标。"),
}
_RESULTS = {
    "loss": ("战败", "本局已战败，等待下一场对局。", "0%"),
    "win": ("胜利", "本局已获胜，等待下一场对局。", "100%"),
    "tie": ("平局", "本局已结束，战绩为平局。", "—"),
}


def strategy_box(client, work):
    """Fit alongside the game where possible, inside its left edge otherwise."""
    left, top, right, bottom = client
    work_left, work_top, work_right, work_bottom = work
    span = bottom - top
    gap = max(9, round(span * .011))
    width = min(485, max(236, round(span * .275)), max(160, round((right - left) * .36)),
                work_right - work_left - 2 * gap)
    # Narrow windows wrap the damage and target comparison onto additional lines.
    height = min(max(335 if width < 222 else 290, round(span * .69)), work_bottom - work_top - 2 * gap)
    outside = left - width - gap
    x = outside if outside >= work_left + gap else max(left + gap, work_left + gap)
    x = min(x, work_right - width - gap)
    y = min(max(top + round(span * .145), work_top + gap), work_bottom - height - gap)
    return x, y, x + width, y + height


def _metric(value):
    return str(value) if type(value) is int and value >= 0 else "—"


def _lethal_text(metrics):
    damage = metrics.get("lethal_damage")
    maximum = metrics.get("lethal_max")
    target = _metric(metrics.get("lethal_target"))
    known = _metric(damage) != "—"
    prefix = "预计" if known and metrics.get("lethal_estimated") else ""
    line = f"{prefix}斩杀线 {_metric(damage)} · 敌方血甲 {target}"
    notes = []
    if known and type(maximum) is int and maximum > damage:
        notes.append(f"随机上限 {maximum}")
    if metrics.get("lethal_limited"):
        notes.append("搜索未完成")
    return "\n".join(filter(None, (line, " · ".join(notes))))


def _board_attack(board):
    if board is None:
        return "—"
    attacks = [row.get("attack") for row in board if not row.get("dormant")]
    known = [value for value in attacks if type(value) is int and value >= 0]
    if len(known) == len(attacks):
        return str(sum(known))
    return f"≥{sum(known)}" if known else "—"


def _clock_text(started_at, now):
    if not isinstance(started_at, (int, float)) or isinstance(started_at, bool) or not math.isfinite(started_at):
        return "—:—"
    if started_at <= 0 or now < started_at:
        return "—:—"
    minutes, seconds = divmod(int(now - started_at), 60)
    return f"{minutes:02}:{seconds:02}"


def _route_benefits(values, *, healing_pending=False):
    if not values and not healing_pending:
        return ()
    values = values or {}
    rows = []
    for label, key, direction in (("我方场攻", "own_attack_delta", 1), ("敌方场攻", "enemy_attack_reduced", -1),
                                  ("补牌", "cards_gained", 1)):
        value = values.get(key)
        if type(value) not in (int, float) or not math.isfinite(value):
            display = "—"
        else:
            value *= direction
            display = "0" if value == 0 else f"{value:+g}".replace("-", "−")
            if label == "补牌":
                display += " 张"
        rows.append((label, display))
    if not any(display != "—" for _, display in rows):
        rows.clear()
    recovery = values.get("healed")
    if type(recovery) in (int, float) and math.isfinite(recovery) and recovery > 0:
        qualifier = "约 " if values.get("estimated") else ""
        rows.append(("生命净恢复", f"{qualifier}+{recovery:g} 点"))
    elif healing_pending:
        rows.append(("生命净恢复", "待结算"))
    return tuple(rows)


def _weapon_damage_text(values, *, show_next):
    current = values.get("weapon_damage_now")
    future = values.get("weapon_damage_next") if show_next else None
    known = tuple(value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None
                  for value in (current, future))
    if not any(known):
        return None
    current, future = known
    parts = ["武器伤害"]
    if current is not None:
        parts.append(f"本回合 {current:g} 点")
    if future is not None:
        horizon = "下回合最多" if future > 0 else "下回合"
        parts.append(f"{horizon} {future:g} 点")
    return " · ".join(parts)


def _location_damage_text(values):
    current = values.get("location_damage_now")
    remaining = values.get("location_damage_remaining")
    charges = values.get("edge_charges_remaining", values.get("location_charges_remaining"))
    parts = ["地标伤害"]
    if type(current) in (int, float) and math.isfinite(current) and current > 0:
        parts.append(f"本回合随机分摊 {current:g} 点")
    if type(remaining) in (int, float) and math.isfinite(remaining) and remaining > 0:
        prefix = f"余 {charges} 次，" if type(charges) is int and charges > 0 else ""
        parts.append(f"{prefix}最多 {remaining:g} 点")
    return " · ".join(parts) if len(parts) > 1 else None


class BattleStrategyPanel:
    def __init__(self, root, *, on_close=None, on_geometry=None, custom_box=None):
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.title("对局策略")
        self.window.configure(bg=BASE, highlightbackground=OUTLINE, highlightthickness=1)
        self.hwnd = None
        self.visible = False
        self.guide_enabled = False
        self._closed = False
        self._move = self._restack = None
        self._placement = FloatingPlacement(self.window, self._place, self.hide, minimum=(236, 290),
                                            custom_box=custom_box, on_close=on_close, on_geometry=on_geometry)
        self._position = None
        self._content_key = None
        self._status = None
        self._wraps = []
        self._body_width = 214
        self._win_match = None
        self._win_turn = None
        self._win_last = None
        self._win_baseline = None
        self._win_reference = "较本回合初"
        if os.name == "nt":
            from arena_sidebar import _configure_native_window

            self.window.attributes("-toolwindow", True, "-alpha", SIDEBAR_OPACITY)
            self.window.update_idletasks()
            self.hwnd = int(self.window.wm_frame(), 0)
            self._move, self._native_hook, _, _, self._restack = _configure_native_window(
                self.hwnd, lambda *_: False)

        self.turn_text = tk.StringVar(self.window)
        self.clock_text = tk.StringVar(self.window)
        self.mana_text = tk.StringVar(self.window)
        self.lethal_text = tk.StringVar(self.window)
        self.win_percent = tk.StringVar(self.window, value="—")
        self.win_change = tk.StringVar(self.window, value="等待局面同步")
        self.metrics = {name: tk.StringVar(self.window)
                        for name in ("own_attack", "opponent_attack", "own_hand", "opponent_hand")}
        self._build()
        self._placement.add_edges(BASE)
        self.update(None, None)

    def set_mode(self, mode):
        label = {"ranked": "排位对局策略", "brawl": "乱斗对局策略"}.get(mode, "对局策略")
        if self.heading.cget("text") != label:
            self.heading.configure(text=label)

    @staticmethod
    def _label(parent, text="", *, bg=BASE, fg=TEXT, size=11, bold=False, **options):
        return tk.Label(parent, text=text, bg=bg, fg=fg, anchor="w", justify="left", borderwidth=0,
                        font=(FONT, size, "bold" if bold else "normal"), **options)

    def toggle_guide(self):
        self.guide_enabled = not self.guide_enabled
        self._refresh_guide_button()

    def _refresh_guide_button(self):
        enabled = self.guide_enabled
        self.guide_button.configure(
            text="AI 辅助  ·  开    ① 先行动" if enabled else "AI 辅助  ·  关",
            bg="#124176" if enabled else PANEL, fg="#dcf8ff" if enabled else TEXT,
            activebackground="#17538b" if enabled else RAISED, activeforeground=TEXT,
            highlightbackground="#59caff" if enabled else HAIRLINE, relief="flat")

    def _build(self):
        header = tk.Frame(self.window, bg=BASE)
        header.pack(fill="x", padx=12, pady=(11, 6))
        self.heading = self._label(header, "对局策略", size=15, bold=True)
        self.heading.pack(side="left")
        self.status = GlassChip(header, font=tkfont.Font(self.window, family=FONT, size=9), surface=BASE)
        self.close_button = self._placement.add_header(header, self.heading, self.status, surface=BASE,
                                                        color=MUTED, active_color=TEXT, active_surface=RAISED,
                                                        font=(FONT, 15))
        self.status.pack(side="right", padx=(6, 3))

        self.guide_button = tk.Button(self.window, command=self.toggle_guide, cursor="hand2",
                                      font=(FONT, 10, "bold"), bd=0, highlightthickness=1,
                                      takefocus=False, pady=2, padx=1)
        self._refresh_guide_button()
        self.guide_button.pack(fill="x", padx=12, pady=(0, 6))

        timing = glass_frame(self.window, bg=PANEL, edge=HAIRLINE)
        self._timing = timing
        timing.pack(fill="x", padx=12, pady=(0, 7))
        turn = tk.Frame(timing, bg=PANEL)
        turn.pack(side="left", padx=(9, 2), pady=4)
        self._label(turn, bg=PANEL, fg=MUTED, size=9, textvariable=self.turn_text).pack(anchor="w")
        self._label(turn, bg=PANEL, fg=ACCENT, size=10, bold=True, textvariable=self.mana_text).pack(anchor="w")
        clock = tk.Frame(timing, bg=PANEL)
        clock.pack(side="right", padx=(2, 9), pady=4)
        self._label(clock, "回合用时", bg=PANEL, fg=MUTED, size=9).pack(anchor="e")
        self._label(clock, bg=PANEL, size=14, bold=True, textvariable=self.clock_text).pack(anchor="e")

        victory = glass_frame(self.window, bg=PANEL, edge=HAIRLINE)
        self._victory = victory
        victory.pack(fill="x", padx=12, pady=(0, 7))
        victory.columnconfigure(0, weight=1)
        self._label(victory, "我方胜率估计", bg=PANEL, size=10, bold=True).grid(
            row=0, column=0, padx=(8, 2), pady=(3, 0), sticky="w")
        self._label(victory, bg=PANEL, fg=ACCENT, size=16, bold=True, textvariable=self.win_percent).grid(
            row=0, column=1, padx=(2, 8), pady=(2, 0), sticky="e")
        self._label(victory, bg=PANEL, fg=MUTED, size=8, textvariable=self.win_change).grid(
            row=1, column=0, columnspan=2, padx=8, pady=(0, 4), sticky="w")

        metrics = tk.Frame(self.window, bg=BASE)
        self._board_tiles = metrics
        metrics.pack(fill="x", padx=12, pady=(0, 7))
        for column, (side, title, color) in enumerate((("own", "我方", ACCENT), ("opponent", "对手", TEXT))):
            metrics.columnconfigure(column, weight=1, uniform="side")
            tile = glass_frame(metrics, bg=PANEL, edge=HAIRLINE)
            tile.grid(row=0, column=column, sticky="ew", padx=(0, 3) if column == 0 else (3, 0))
            self._label(tile, title, bg=PANEL, fg=color, size=10, bold=True).pack(anchor="w", padx=7, pady=(3, 1))
            for detail, title in (("attack", "场攻"), ("hand", "手牌")):
                row = tk.Frame(tile, bg=PANEL)
                row.pack(fill="x", padx=7, pady=(0, 2))
                self._label(row, title, bg=PANEL, fg=MUTED, size=9).pack(side="left")
                self._label(row, bg=PANEL, fg=color, size=11, bold=True,
                            textvariable=self.metrics[f"{side}_{detail}"]).pack(side="right", padx=(3, 0))

        # Keep the damage comparison visible while the player scrolls through actions.
        self._compact_stats = self._label(self.window, size=-12, fg=MUTED)
        self._lethal = self._label(self.window, bg=ACCENT_SURFACE, fg=ACCENT, size=-13, bold=True,
                                   textvariable=self.lethal_text, padx=5, pady=3)
        self._lethal.pack(fill="x", padx=12, pady=(0, 6))
        well = tk.Frame(self.window, bg=BASE)
        well.pack(fill="both", expand=True, padx=(12, 10), pady=(0, 9))
        self.canvas = tk.Canvas(well, bg=BASE, highlightthickness=0, bd=0, takefocus=False)
        scroll = ttk.Scrollbar(well, command=self.canvas.yview, style=style_scrollbar(self.window), takefocus=False)
        self.canvas.pack(side="left", fill="both", expand=True)

        def scroll_state(first, last):
            scroll.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scroll.pack_forget()
            elif not scroll.winfo_manager():
                scroll.pack(side="right", fill="y", before=self.canvas)

        self.canvas.configure(yscrollcommand=scroll_state)
        self.body = tk.Frame(self.canvas, bg=BASE)
        self._body_item = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.canvas.bind("<Configure>", self._resized)
        self.body.bind("<Configure>", self._resize_scroll)
        self.window.bind("<MouseWheel>", self._mouse_wheel)
        self.window.bind("<Button-4>", self._mouse_wheel)
        self.window.bind("<Button-5>", self._mouse_wheel)

    def _resized(self, event):
        self._body_width = event.width
        self.canvas.itemconfigure(self._body_item, width=event.width)
        for label, padding in self._wraps:
            label.configure(wraplength=max(44, event.width - padding))

    def _resize_scroll(self, _):
        self.canvas.configure(scrollregion=self.canvas.bbox(self._body_item))

    def _mouse_wheel(self, event):
        direction = -1 if event.num == 4 or (event.num != 5 and event.delta > 0) else 1
        self.canvas.yview_scroll(direction, "units")
        return "break"

    def _paragraph(self, parent, text, *, bg, padding=22, fg=MUTED, size=10, bold=False):
        label = self._label(parent, text, bg=bg, fg=fg, size=size, bold=bold)
        label.configure(wraplength=max(44, self._body_width - padding))
        self._wraps.append((label, padding))
        return label

    def _benefits(self, section, values, estimated, damage_details):
        strip = glass_frame(section, bg=BASE, edge=HAIRLINE)
        strip.pack(fill="x", padx=8, pady=(1, 6))
        self._label(strip, "路线收益 · 含估算" if estimated else "预计路线收益", bg=BASE, fg=MUTED, size=8).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=6, pady=(3, 1))
        for column, (caption, value) in enumerate(values):
            color = MUTED if value in {"—", "待结算"} else ACCENT
            if caption == "生命净恢复":
                recovery = tk.Frame(strip, bg=BASE)
                recovery.grid(row=2, column=0, columnspan=3, sticky="ew", padx=5, pady=(0, 4))
                self._label(recovery, caption, bg=BASE, fg=MUTED, size=8).pack(side="left", padx=(0, 6))
                self._label(recovery, value, bg=BASE, fg=color, size=10, bold=True).pack(side="left")
                continue
            strip.columnconfigure(column, weight=1, uniform="yield")
            cell = tk.Frame(strip, bg=BASE)
            cell.grid(row=1, column=column, sticky="ew", padx=5, pady=(0, 4))
            self._label(cell, caption, bg=BASE, fg=MUTED, size=8).pack(anchor="w")
            self._label(cell, value, bg=BASE, fg=color, size=10, bold=True).pack(anchor="w")
        for row, damage in enumerate(damage_details, start=3):
            self._paragraph(strip, damage, bg=BASE, fg=ACCENT, size=9, padding=40).grid(
                row=row, column=0, columnspan=3, sticky="ew", padx=5, pady=(0, 4))

    def _section(self, title, summary, rows, *, current, strategy_cue=None, markers=(), preferred=None,
                 benefits=(), estimated=False, damage_details=(), location_status=()):
        surface = PANEL if current else BASE
        section = glass_frame(self.body, bg=surface, edge=HAIRLINE)
        section.pack(fill="x", pady=(0, 6))
        self._label(section, title, bg=surface, fg=ACCENT if current else TEXT, size=11, bold=True).pack(
            fill="x", padx=9, pady=(6, 2))
        if strategy_cue:
            cue = glass_frame(section, bg=ACCENT_SURFACE, edge=ACCENT_BORDER)
            cue.pack(fill="x", padx=8, pady=(2, 5))
            self._paragraph(cue, strategy_cue, bg=ACCENT_SURFACE, fg=ACCENT, bold=True, padding=36).pack(
                fill="x", padx=6, pady=4)
        if summary:
            self._paragraph(section, summary, bg=surface).pack(fill="x", padx=9, pady=(0, 6))
        if benefits or damage_details:
            self._benefits(section, benefits, estimated, damage_details)
        for index, (label, reason) in enumerate(rows):
            row = tk.Frame(section, bg=surface)
            row.pack(fill="x", padx=8, pady=(1, 5))
            selected = index in preferred if isinstance(preferred, tuple) else index == preferred
            highlight = current and (not markers or selected)
            marker = markers[index] if markers else str(index + 1)
            number_label = self._label(row, marker, bg=ACCENT_SURFACE if highlight else RAISED,
                                       fg=ACCENT if highlight else MUTED, size=9, bold=True)
            number_label.configure(anchor="center", width=2, padx=2, pady=2)
            number_label.pack(side="left", anchor="n", padx=(0, 6))
            detail = tk.Frame(row, bg=surface)
            detail.pack(side="left", fill="x", expand=True)
            self._paragraph(detail, label, bg=surface, fg=TEXT, size=11, bold=True, padding=52).pack(fill="x")
            if reason:
                self._paragraph(detail, reason, bg=surface, size=9, padding=52).pack(fill="x", pady=(1, 0))
        if location_status:
            strip = glass_frame(section, bg=BASE, edge=HAIRLINE)
            strip.pack(fill="x", padx=8, pady=(1, 6))
            self._label(strip, "按建议行动后的地标" if rows else "场上地标", bg=BASE, fg=MUTED, size=8).pack(
                anchor="w", padx=6, pady=(3, 1))
            for line in location_status:
                self._paragraph(strip, line, bg=BASE, fg=ACCENT, size=9, padding=40).pack(
                    fill="x", padx=5, pady=(0, 4))

    @staticmethod
    def _lines(rows, *, show_cost=False):
        display = []
        for row in rows or ():
            if not isinstance(row, dict) or not row.get("label"):
                continue
            label, cost = str(row["label"]), row.get("mana")
            kind = row.get("projected_kind", row.get("kind"))
            if show_cost and kind in {"play", "hero_power", "location"} and type(cost) is int and cost > 0:
                label += f" · {cost} 费"
            display.append((label, str(row.get("reason") or "")))
        return tuple(display)

    @staticmethod
    def _choice_lines(plan, kind):
        actions = plan.get("actions") or ()
        recommended = actions[0].get("choice_index") if actions else None
        positions = {"discover": ("左", "中", "右"), "assemble": ("左上", "左下", "右上", "右下")}.get(
            kind, ("1", "2", "3", "4"))
        candidates = sorted((row for row in (plan.get("choice_rows") or ())
                             if row.get("choice_index") in range(len(positions))), key=lambda row: row["choice_index"])
        rows, markers = [], []
        preferred = None
        for row in candidates:
            index = row["choice_index"]
            label = row.get("name") or row.get("label") or "牌名待核对"
            score = row.get("score")
            if type(score) in (int, float) and math.isfinite(score):
                label = f"{label}  {score:.0f} 分"
            if index == recommended:
                label += " · 推荐"
                preferred = len(rows)
            rows.append((label, row.get("reason") or ""))
            markers.append(positions[index])
        return tuple(rows), tuple(markers), preferred

    @staticmethod
    def _mulligan_lines(plan):
        rows, markers, kept = [], [], []
        for row in plan.get("choice_rows") or ():
            decision = row.get("recommended")
            marker = "留" if decision is True else "换" if decision is False else "—"
            if decision is True:
                kept.append(len(rows))
            cost = row.get("cost")
            name = row.get("name") or "牌名待核对"
            label = f"{cost} 费 · {name}" if type(cost) is int else name
            score = row.get("keep_score")
            if type(score) in (int, float) and 0 <= score <= 100:
                label += f"  模型 {score:.0f} 分"
            rate, samples = row.get("keep_rate"), row.get("keep_samples")
            reason = row.get("reason") or ""
            if type(samples) is int and samples > 0 and type(rate) in (int, float) and 0 <= rate <= 1:
                measured = f"实测保留率 {rate:.1%} · {samples} 样本"
                if source := row.get("keep_source"):
                    measured += f"（{source}）"
                reason = "\n".join(filter(None, (measured, reason)))
            elif samples == 0:
                reason = "\n".join(filter(None, ("实测保留率 — · 0 样本", reason)))
            rows.append((label, reason))
            markers.append(marker)
        return tuple(rows), tuple(markers), tuple(kept)

    @staticmethod
    def _mulligan_summary(plan):
        summary = plan.get("summary")
        if not plan.get("choice_rows"):
            return summary
        curve, draws = [], []
        for row in plan.get("curve") or ():
            turn, spent, mana = (row.get(name) for name in ("turn", "mana_spent", "mana_available"))
            if type(turn) is int and type(spent) is int and type(mana) is int:
                coin = "（币）" if row.get("uses_coin") else ""
                curve.append(f"T{turn} {spent}/{mana}{coin}")
                chance = row.get("draw_match_pct")
                if type(chance) is int and 0 <= chance <= 100:
                    draws.append(f"T{turn} {chance}%")
        explained = [summary] if summary else []
        if curve:
            explained.append("已知手牌曲线  " + " · ".join(curve))
        if draws:
            explained.append("补到可下随从（累计估算）  " + " · ".join(draws))
        explained.append("模型分按本手牌计算。实测样本按赛制和先后手统计。")
        return "\n".join(explained)

    @staticmethod
    def _set(variable, value):
        if variable.get() != value:
            variable.set(value)

    def update_win(self, match_key, turn, estimate, *, finished=False, outcome=None):
        if self._closed:
            return
        if match_key != self._win_match:
            self._win_match = match_key
            self._win_turn = self._win_last = self._win_baseline = None
            self._win_reference = "较本回合初"
        if finished:
            result = _RESULTS.get(outcome)
            self._set(self.win_percent, result[2] if result else "—")
            self._set(self.win_change, "本局已结算" if result else "等待结算结果")
            return
        if type(turn) is int and self._win_turn is not None and turn < self._win_turn:
            return
        probability = (estimate or {}).get("probability")
        if type(probability) not in (int, float) or not math.isfinite(probability) or not 0 <= probability <= 1:
            self._set(self.win_percent, "—")
            self._set(self.win_change, "局面信息待同步")
            return
        percent = round(probability * 100)
        self._set(self.win_percent, f"≈{percent}%")
        if type(turn) is not int or turn <= 0:
            self._set(self.win_change, "随局面更新")
            return
        if self._win_turn is None:
            self._win_baseline = percent
            self._win_reference = "较本回合初"
        elif turn > self._win_turn:
            self._win_baseline = self._win_last
            self._win_reference = "较上一回合" if turn == self._win_turn + 1 else "较上次估计"
        self._win_turn, self._win_last = turn, percent
        delta = percent - self._win_baseline
        change = f"{delta:+d} 个百分点".replace("-", "−") if delta else "持平"
        self._set(self.win_change, f"{self._win_reference} {change}")

    def update(self, position, recommendation):
        if self._closed:
            return
        self._position = position
        observed = position or {}
        turn, own_turn = observed.get("turn"), observed.get("own_turn")
        finished = bool(observed.get("finished"))
        result = _RESULTS.get(observed.get("outcome"))
        choice = observed.get("choice") or {}
        kind = "mulligan" if observed.get("mulligan") else choice.get("kind")
        if kind in {"discover", "effect", "assemble"} and not choice.get("options"):
            kind = None
        prompt = _PROMPTS.get(kind)
        self._set(self.turn_text, f"第 {turn} 回合" if type(turn) is int and turn > 0 else "当前回合")
        mana = _metric(observed.get("mana"))
        max_mana = _metric(observed.get("max_mana"))
        self._set(self.mana_text, f"我方法力 {mana}/{max_mana}")
        for side in ("own", "opponent"):
            board = observed.get(f"{side}_board")
            known_attack = observed.get(f"{side}_board_attack")
            if known_attack is not None:
                attack = _metric(known_attack)
            else:
                attack = _board_attack(board if board or f"{side}_board_attack" not in observed else None)
            self._set(self.metrics[f"{side}_attack"], attack)
            self._set(self.metrics[f"{side}_hand"], _metric(observed.get(f"{side}_hand_count")))
        plan = recommendation or {}
        ready = (own_turn is True and not finished and not prompt and observed.get("decision_ready") is not False
                 and plan.get("status") in (None, "ready"))
        details = (plan.get("metrics") or {}) if ready else {}
        self._set(self.lethal_text, _lethal_text(details))
        verified_lethal = bool(ready and plan.get("lethal") and not details.get("lethal_estimated"))
        if finished:
            status = result[0] if result else "已结束"
        else:
            status = (prompt[0] if prompt else "本回合可斩杀" if verified_lethal else "我方回合" if own_turn is True
                      else "对手回合" if own_turn is False else "等待同步")
        if self._status != status:
            accent = observed.get("outcome") == "win" if finished else bool(prompt) or own_turn is True
            self.status.show(status, color=ACCENT if accent else MUTED, fill=ACCENT_SURFACE if accent else RAISED,
                             edge=ACCENT_BORDER if accent else OUTLINE)
            self._status = status
        self.refresh_clock()

        current = self._lines(plan.get("actions"), show_cost=bool(plan.get("spell_damage"))) if own_turn is True else ()
        next_turn = self._lines(plan.get("next_turn"), show_cost=True)
        markers, preferred = (), None
        continuation = ()
        if finished:
            current = ()
            summary = result[1] if result else "本局已结束，等待炉石确认结果。"
        elif prompt:
            if kind == "mulligan":
                current, markers, preferred = self._mulligan_lines(plan)
            elif kind in {"discover", "effect", "assemble"}:
                current, markers, preferred = self._choice_lines(plan, kind)
                continuation = self._lines((plan.get("actions") or ())[1:])
            else:
                current = self._lines(plan.get("actions"))
            summary = (self._mulligan_summary(plan) if kind == "mulligan" else plan.get("summary")) or prompt[2]
        elif own_turn is True:
            waiting = "等待炉石同步手牌与可用费用。" if observed.get("decision_ready") is False else "正在分析手牌、费用与攻击顺序。"
            summary = plan.get("summary") or waiting
        else:
            summary = "对手行动中，持续更新局面。" if own_turn is False else "等待炉石同步双方场面与手牌。"
        cue = plan.get("strategy_cue")
        strategy_cue = cue if ready and isinstance(cue, str) and cue.strip() else None
        if strategy_cue and strategy_cue == summary:
            summary = None
        if verified_lethal and "lethal_damage" not in details:
            damage = (plan.get("benefits") or {}).get("enemy_hero_damage")
            enemy = observed.get("opponent_hero") or {}
            health, armor = enemy.get("health"), enemy.get("armor")
            if type(damage) in (int, float) and math.isfinite(damage) and type(health) is int and type(armor) is int:
                summary = "\n".join(filter(None, (summary, f"可确认伤害 {damage:g} · 对手血甲 {health + armor}")))
        elif (ready and not verified_lethal and plan.get("status") == "ready" and plan.get("spell_max")
              and not observed.get("opponent_secret_count")):
            enemy = observed.get("opponent_hero") or {}
            hp, armor = enemy.get("health"), enemy.get("armor")
            if type(hp) is int and type(armor) is int:
                summary = f"手牌直伤可打 {plan['spell_max']} · 对手血甲 {hp + armor}\n{summary}"
        next_summary = plan.get("next_summary")
        next_cue = plan.get("next_strategy_cue") if next_turn else None
        if next_cue == next_summary:
            next_cue = None
        if not next_summary and not next_turn:
            next_summary = "暂无可确定的下回合行动。" if recommendation is not None else "等待当前局面同步后规划。"
        show_next = not finished and not prompt and not plan.get("lethal")
        show_locations = (show_next and own_turn is True and plan.get("status") == "ready"
                          and observed.get("decision_ready") is not False)
        location_status = tuple(plan.get("location_status") or ()) if show_locations else ()
        alternative = (plan.get("location_alternative") or {}) if show_locations else {}
        alternative_actions = self._lines(alternative.get("actions"))
        alternative_summary = alternative.get("summary")
        benefit_values = plan.get("benefits") or {}
        healing_pending = (benefit_values.get("healed") is None and benefit_values.get("estimated") is True
                           and any(isinstance(action, dict) and action.get("heal_setup") is True
                                   for action in plan.get("actions") or ()))
        benefits = _route_benefits(benefit_values, healing_pending=healing_pending) if current or continuation else ()
        estimated = bool(benefit_values.get("estimated"))
        damage_details = ()
        if (own_turn is True and not finished and not prompt and observed.get("decision_ready") is not False
                and plan.get("status") != "waiting"):
            damage_details = tuple(filter(None, (_weapon_damage_text(benefit_values, show_next=show_next),
                                                _location_damage_text(benefit_values))))
        title = "对局结算" if finished else prompt[1] if prompt else "当前回合"
        key = (title, strategy_cue, summary, current, markers, preferred, continuation, benefits, estimated, damage_details,
               location_status, alternative_summary, alternative_actions, show_next, next_summary, next_cue, next_turn)
        if key == self._content_key:
            return
        self._content_key = key
        self._wraps.clear()
        for child in self.body.winfo_children():
            child.destroy()
        self._section(title, summary, current, current=True, strategy_cue=strategy_cue,
                      markers=markers, preferred=preferred, benefits=benefits, estimated=estimated,
                      damage_details=damage_details, location_status=location_status)
        if continuation:
            self._section("选择后可继续", None, continuation, current=False)
        if alternative_actions:
            self._section("地标备选", alternative_summary, alternative_actions, current=False)
        if show_next:
            self._section("下回合计划", next_summary, next_turn, current=False, strategy_cue=next_cue)
        self.canvas.yview_moveto(0)

    def refresh_clock(self):
        if not self._closed:
            started = (self._position or {}).get("turn_started_at")
            self._set(self.clock_text, _clock_text(started, time.time()))
            if self._compact_stats.winfo_manager():
                values = {key: var.get() for key, var in self.metrics.items()}
                self._compact_stats.configure(
                    text=f"{self.turn_text.get()} {self.mana_text.get().removeprefix('我方')} {self.clock_text.get()}\n"
                         f"我/敌  场攻 {values['own_attack']}/{values['opponent_attack']}"
                         f"  手牌 {values['own_hand']}/{values['opponent_hand']}")

    def show(self, client_box):
        if self._closed:
            return
        client = tuple(map(int, client_box))
        box = self._placement.resolve(strategy_box(client, work_area(client, self.window)))
        if box is None:
            return
        if self.visible and self._placement.actual_box == box:
            self.ensure_topmost()
            return
        left, top, right, bottom = box
        if right - left < 155 or bottom - top < 190:
            self.hide()
            return
        self._place(box)

    def _place(self, box):
        # At the minimum height, leave room for a scrollable action list below the fixed stats.
        width = box[2] - box[0]
        scaling = float(self.window.tk.call("tk", "scaling"))
        compact = box[3] - box[1] < max(425, 275 * scaling) or width < 222
        self._lethal.configure(wraplength=max(80, width - 36), font=(FONT, -11 if width < 222 else -13, "bold"))
        self._compact_stats.configure(font=(FONT, -10 if width < 222 else -12))
        if compact != bool(self._compact_stats.winfo_manager()):
            self.heading.configure(font=(FONT, -15 if compact else 15, "bold"))
            self.close_button.configure(font=(FONT, -13 if compact else 15))
            self.guide_button.configure(font=(FONT, -12 if compact else 10, "bold"))
            if compact:
                self._timing.pack_forget()
                self._board_tiles.pack_forget()
                self._compact_stats.pack(before=self._lethal, fill="x", padx=12, pady=(0, 4))
                self.refresh_clock()
            else:
                self._compact_stats.pack_forget()
                self._timing.pack(before=self._victory, fill="x", padx=12, pady=(0, 7))
                self._board_tiles.pack(before=self._lethal, fill="x", padx=12, pady=(0, 7))
        apply_box(self.window, box, hwnd=self.hwnd, move=self._move, visible=self.visible)
        self._placement.actual_box = box
        self.visible = True

    @property
    def custom_box(self):
        return self._placement.custom_box

    def reset_placement(self):
        self._placement.reset()

    def ensure_topmost(self):
        return bool(self.visible and self._restack and self._restack(self.hwnd))

    def hide(self):
        if self.visible:
            self.visible = False
            self._placement.finish()
            self.window.withdraw()

    def close(self):
        if not self._closed:
            self._closed = True
            self.visible = False
            try:
                self.window.destroy()
            except tk.TclError:
                pass
