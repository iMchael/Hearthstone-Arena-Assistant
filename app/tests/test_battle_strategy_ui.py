import ctypes as ct
from ctypes import wintypes as wt
import os
import time
import tkinter as tk
import unittest

from arena_battle_strategy_ui import (
    BattleStrategyPanel, _board_attack, _clock_text, _lethal_text, _location_damage_text, _weapon_damage_text,
    strategy_box,
)


POSITION = {
    "turn": 7, "own_turn": True, "mana": 3, "max_mana": 4,
    "own_board": [{"attack": 4}, {"attack": 1}], "opponent_board": [{"attack": 3}],
    "own_hand_count": 4, "opponent_hand_count": 6,
}

PLAN = {
    "summary": "先站场，保留下一回合的随从。",
    "actions": [{"kind": "play", "label": "打出激流元素", "reason": "3 费随从用于站场。"},
                {"kind": "attack", "label": "攻击敌方英雄", "reason": "保留场攻并施加压力。"}],
    "next_turn": [{"kind": "play", "label": "打出长眠哨兵", "reason": "用下一回合的法力继续压场。"}],
}


def body_text(widget):
    value = (widget.cget("text"),) if isinstance(widget, tk.Label) else ()
    return (*value, *(text for child in widget.winfo_children() for text in body_text(child)))


class BattleStrategyLayoutTests(unittest.TestCase):
    def test_left_placement_inside_and_outside_windows(self):
        work = (-1600, -100, 400, 950)
        outside = strategy_box((-810, 55, 300, 900), work)
        self.assertLess(outside[2], -810)
        inside = strategy_box((-1600, -100, 400, 950), work)
        self.assertGreater(inside[0], work[0])
        self.assertLess(inside[2], -1200)
        for left, top, right, bottom in (outside, inside):
            self.assertLessEqual(work[0], left)
            self.assertLessEqual(work[1], top)
            self.assertLessEqual(right, work[2])
            self.assertLessEqual(bottom, work[3])

    def test_metrics_and_timer_preserve_unknowns(self):
        self.assertEqual("—", _board_attack(None))
        self.assertEqual("0", _board_attack([]))
        self.assertEqual("≥4", _board_attack([{"attack": 4}, {}, {"attack": 6, "dormant": True}]))
        self.assertEqual("—:—", _clock_text(None, 100))
        self.assertEqual("—:—", _clock_text(100, 99))
        self.assertEqual("01:02", _clock_text(100, 162.99))

    def test_lethal_line_distinguishes_zero_random_bound_and_incomplete_search(self):
        self.assertEqual(_lethal_text({}), "斩杀线 — · 敌方血甲 —")
        values = {"lethal_damage": 0, "lethal_max": 0, "lethal_target": 18}
        self.assertEqual(_lethal_text(values), "斩杀线 0 · 敌方血甲 18")
        self.assertEqual(_lethal_text(dict(values, lethal_damage=True, lethal_max=9, lethal_target=-1)),
                         "斩杀线 — · 敌方血甲 —")
        self.assertEqual(_lethal_text(dict(values, lethal_damage=12, lethal_max=19, lethal_estimated=True,
                                           lethal_limited=True)),
                         "预计斩杀线 12 · 敌方血甲 18\n随机上限 19 · 搜索未完成")

    def test_location_damage_shows_random_activation_and_remaining_cap(self):
        self.assertEqual("地标伤害 · 本回合随机分摊 3 点 · 余 4 次，最多 12 点",
                         _location_damage_text({"location_damage_now": 3.0, "location_damage_remaining": 12,
                                                "location_charges_remaining": 4}))
        self.assertIsNone(_location_damage_text({"location_damage_now": None, "location_damage_remaining": 0}))

    def test_weapon_damage_keeps_zero_distinct_from_unknown(self):
        self.assertEqual("武器伤害 · 本回合 4 点 · 下回合 0 点",
                         _weapon_damage_text({"weapon_damage_now": 4, "weapon_damage_next": 0}, show_next=True))
        self.assertEqual("武器伤害 · 本回合 4 点",
                         _weapon_damage_text({"weapon_damage_now": 4, "weapon_damage_next": None}, show_next=True))
        self.assertEqual("武器伤害 · 本回合 0 点 · 下回合最多 4 点",
                         _weapon_damage_text({"weapon_damage_now": 0, "weapon_damage_next": 4}, show_next=True))
        self.assertIsNone(_weapon_damage_text({"weapon_damage_now": True, "weapon_damage_next": float('inf')},
                                             show_next=True))

    def test_assemble_choice_markers_match_tile_positions(self):
        rows = [{"choice_index": index, "name": f"词条{index}", "score": 50 + index} for index in range(4)]
        plan = {"choice_rows": list(reversed(rows)), "actions": [rows[2]]}
        lines, markers, preferred = BattleStrategyPanel._choice_lines(plan, "assemble")
        self.assertEqual(markers, ("左上", "左下", "右上", "右下"))
        self.assertEqual(preferred, 2)
        self.assertIn("推荐", lines[2][0])


class BattleStrategyPanelTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.panel = BattleStrategyPanel(self.root)
        self.addCleanup(self.panel.close)

    def test_guide_is_opt_in_and_stays_set_across_turns(self):
        self.assertFalse(self.panel.guide_enabled)
        self.assertIn("AI 辅助", self.panel.guide_button.cget("text"))
        self.panel.guide_button.invoke()
        self.panel.update(POSITION, PLAN)
        self.panel.update({**POSITION, "own_turn": False}, None)
        self.assertTrue(self.panel.guide_enabled)
        self.assertIn("开", self.panel.guide_button.cget("text"))
        self.panel.guide_button.invoke()
        self.assertFalse(self.panel.guide_enabled)

    def test_own_turn_and_waiting_replace_advice(self):
        self.panel.show((20, 20, 1100, 720))
        self.panel.update({**POSITION, "turn_started_at": time.time() - 11.1}, PLAN)
        self.root.update()
        self.assertTrue(self.panel.visible)
        self.assertEqual("第 7 回合", self.panel.turn_text.get())
        self.assertEqual("我方法力 3/4", self.panel.mana_text.get())
        self.assertTrue(self.panel.clock_text.get().startswith("00:1"))
        self.assertEqual({"own_attack": "5", "opponent_attack": "3", "own_hand": "4", "opponent_hand": "6"},
                         {key: value.get() for key, value in self.panel.metrics.items()})
        for text in ("打出激流元素", "3 费随从用于站场。", "攻击敌方英雄", "打出长眠哨兵"):
            self.assertIn(text, body_text(self.panel.body))

        self.panel.update({**POSITION, "own_turn": False}, PLAN)
        self.assertIn("对手行动中，持续更新局面。", body_text(self.panel.body))
        self.assertNotIn("攻击敌方英雄", body_text(self.panel.body))
        self.assertIn("打出长眠哨兵", body_text(self.panel.body))
        self.panel.update(POSITION, None)
        self.assertIn("正在分析手牌、费用与攻击顺序。", body_text(self.panel.body))
        self.assertNotIn("打出长眠哨兵", body_text(self.panel.body))
        self.panel.update(POSITION, {**PLAN, "lethal": True})
        self.assertIn("攻击敌方英雄", body_text(self.panel.body))
        self.assertNotIn("下回合计划", body_text(self.panel.body))
        self.assertEqual(self.panel._status, "本回合可斩杀")
        self.panel.update(None, None)
        self.assertIn("等待炉石同步双方场面与手牌。", body_text(self.panel.body))
        self.assertEqual("—:—", self.panel.clock_text.get())

    def test_strategy_cue_leads_current_actions_and_wraps_in_compact_window(self):
        cue = "先解掉对手的大随从，再用低费随从补足费用并施加压力"
        self.panel.show((20, 20, 660, 440))
        self.panel.update(POSITION, {**PLAN, "strategy_cue": cue})
        self.root.update()
        rendered = body_text(self.panel.body)
        self.assertLess(rendered.index("当前回合"), rendered.index(cue))
        self.assertLess(rendered.index(cue), rendered.index("打出激流元素"))
        section = self.panel.body.winfo_children()[0]
        label = next(child for frame in section.winfo_children() for child in frame.winfo_children()
                     if isinstance(child, tk.Label) and child.cget("text") == cue)
        line_height = int(label.tk.call("font", "metrics", label.cget("font"), "-linespace"))
        self.assertGreater(label.winfo_height(), line_height)
        self.assertLessEqual(label.winfo_width(), label.master.winfo_width())

        changed = "先站场，再打脸"
        self.panel.update(POSITION, {**PLAN, "summary": changed, "strategy_cue": changed})
        rendered = body_text(self.panel.body)
        self.assertNotIn(cue, rendered)
        self.assertEqual(1, rendered.count(changed))

    def test_strategy_cue_is_not_reused_during_waiting_or_settlement(self):
        cue = "先解场，再站场"
        plan = {**PLAN, "strategy_cue": cue}
        cases = (({**POSITION, "own_turn": False}, plan),
                 ({**POSITION, "decision_ready": False}, plan),
                 ({**POSITION, "choice": {"kind": "effect", "options": [{"card_id": "A"}]}}, plan),
                 (POSITION, {**plan, "status": "waiting"}),
                 ({**POSITION, "finished": True, "outcome": "loss"}, plan),
                 (POSITION, PLAN),
                 (POSITION, None))
        for position, recommendation in cases:
            self.panel.update(position, recommendation)
            self.assertNotIn(cue, body_text(self.panel.body))

    def test_local_discover_shows_spatial_order_and_replaces_old_plan(self):
        discover = {**POSITION, "own_turn": False, "decision_ready": False,
                    "choice": {"kind": "discover", "options": [{"card_id": card} for card in ("A", "B", "C")]}}
        self.panel.update(POSITION, PLAN)
        self.panel.update(discover, None)
        self.assertIn("正在比较三张候选牌与当前场面。", body_text(self.panel.body))
        self.assertNotIn("下回合计划", body_text(self.panel.body))

        ranked = [{"choice_index": 2, "name": "火球术", "score": 96, "reason": "本回合可以斩杀。"},
                  {"choice_index": 0, "name": "烈焰风暴", "score": 74},
                  {"choice_index": 1, "name": "冰风雪人", "score": 62}]
        plan = {"status": "discover", "summary": "推荐火球术。", "actions": [ranked[0]], "choice_rows": ranked}
        self.panel.update(discover, plan)
        rendered = body_text(self.panel.body)
        self.assertLess(rendered.index("烈焰风暴  74 分"), rendered.index("冰风雪人  62 分"))
        self.assertLess(rendered.index("冰风雪人  62 分"), rendered.index("火球术  96 分 · 推荐"))
        self.assertIn("本回合可以斩杀。", rendered)

        self.panel.update(POSITION, None)
        self.assertNotIn("发现三选一", body_text(self.panel.body))
        self.assertNotIn("火球术  96 分 · 推荐", body_text(self.panel.body))

    def test_mulligan_shows_multiple_keeps_and_separate_model_confidence(self):
        position = {**POSITION, "own_turn": None, "decision_ready": False, "mulligan": {"coin": True}}
        values = ({"choice_index": 0, "name": "暗影升腾者", "cost": 2, "recommended": True, "keep_score": 84,
                   "reason": "两费可以站场。", "keep_rate": 2/3, "keep_samples": 3, "keep_source": "本机日志"},
                  {"choice_index": 1, "name": "力敌万世", "cost": 4, "recommended": False, "keep_score": 15,
                   "keep_samples": 0},
                  {"choice_index": 2, "name": "琥珀女祭司", "cost": 2, "recommended": True, "keep_score": 72})
        curve = [{"turn": 1, "mana_spent": 2, "mana_available": 2, "uses_coin": True},
                 {"turn": 2, "mana_spent": 2, "mana_available": 2},
                 {"turn": 3, "mana_spent": 0, "mana_available": 3, "draw_match_pct": 74}]
        self.panel.update(POSITION, PLAN)
        self.panel.update(position, None)
        self.assertIn("正在核对起始手牌与先后手。", body_text(self.panel.body))
        self.panel.update(position, {"status": "mulligan", "summary": "后手可用幸运币。", "choice_rows": values,
                                     "curve": curve})
        rendered = body_text(self.panel.body)
        self.assertIn("起手留牌", rendered)
        self.assertEqual(rendered.count("留"), 2)
        self.assertEqual(rendered.count("换"), 1)
        self.assertIn("2 费 · 暗影升腾者  模型 84 分", rendered)
        self.assertIn("T1 2/2（币） · T2 2/2", " ".join(rendered))
        self.assertIn("累计估算）  T3 74%", " ".join(rendered))
        self.assertIn("实测保留率 66.7% · 3 样本（本机日志）", " ".join(rendered))
        self.assertIn("实测保留率 — · 0 样本", " ".join(rendered))
        self.assertNotIn("下回合计划", rendered)
        self.panel.update(POSITION, PLAN)
        self.assertNotIn("2 费 · 暗影升腾者  模型 84 分", body_text(self.panel.body))

    def test_spell_finish_shows_total_cost_target_and_resets(self):
        observed = {**POSITION, "opponent_hero": {"health": 6, "armor": 1}}
        plan = {"status": "ready", "strategy_cue": "法术斩杀，直击敌方英雄", "lethal": True,
                "summary": "法术直伤 9 点 · 共用 6 费", "spell_damage": 9, "benefits": {"enemy_hero_damage": 9},
                "actions": [{"kind": "play", "label": "打出石头 → 敌方英雄", "mana": 1}]}
        self.panel.update(observed, plan)
        rendered = " ".join(body_text(self.panel.body))
        for snippet in ("法术斩杀", "法术直伤 9 点 · 共用 6 费", "对手血甲 7", "打出石头 → 敌方英雄 · 1 费"):
            self.assertIn(snippet, rendered)
        self.panel.update(observed, {**PLAN, "status": "ready", "spell_max": 3})
        self.assertIn("手牌直伤可打 3 · 对手血甲 7", " ".join(body_text(self.panel.body)))
        self.panel.update({**observed, "own_turn": False}, None)
        self.assertNotIn("直伤", " ".join(body_text(self.panel.body)))

    def test_lethal_damage_is_shown_with_enemy_health_and_armor(self):
        self.panel.update({**POSITION, "opponent_hero": {"health": 13, "armor": 2}},
                          {**PLAN, "lethal": True, "benefits": {"enemy_hero_damage": 16}})
        self.assertEqual(self.panel._status, "本回合可斩杀")
        self.assertIn("可确认伤害 16 · 对手血甲 15", " ".join(body_text(self.panel.body)))

    def test_fixed_lethal_line_refreshes_even_if_route_text_is_unchanged(self):
        metrics = {"lethal_damage": 8, "lethal_max": 12, "lethal_target": 11}
        plan = {**PLAN, "status": "ready", "metrics": metrics}
        self.panel.update(POSITION, plan)
        self.assertEqual("斩杀线 8 · 敌方血甲 11\n随机上限 12", self.panel.lethal_text.get())
        self.assertEqual("我方回合", self.panel._status)
        self.panel.update(POSITION, {**plan, "metrics": dict(metrics, lethal_damage=4, lethal_max=4,
                                                               lethal_target=7)})
        self.assertEqual("斩杀线 4 · 敌方血甲 7", self.panel.lethal_text.get())
        self.panel.update(POSITION, {**plan, "metrics": dict(metrics, lethal_estimated=True), "lethal": True})
        self.assertIn("预计", self.panel.lethal_text.get())
        self.assertEqual("我方回合", self.panel._status)

    def test_fixed_lethal_line_does_not_carry_across_prompts_or_settlement(self):
        plan = {**PLAN, "status": "ready", "lethal": True,
                "metrics": {"lethal_damage": 9, "lethal_max": 9, "lethal_target": 8}}
        for position, suggestion in (({"own_turn": False}, plan), ({"decision_ready": False}, plan),
                                     ({"choice": {"kind": "effect_target"}}, plan), ({"mulligan": True}, plan),
                                     ({"finished": True, "outcome": "win"}, plan),
                                     ({}, dict(plan, status="waiting")), ({}, None)):
            with self.subTest(position=position):
                self.panel.update(POSITION, plan)
                self.assertEqual("本回合可斩杀", self.panel._status)
                self.panel.update({**POSITION, **position}, suggestion)
                self.assertNotEqual("本回合可斩杀", self.panel._status)
                self.assertEqual("斩杀线 — · 敌方血甲 —", self.panel.lethal_text.get())

    def test_lethal_strip_stays_above_scroll_area_in_small_window(self):
        plan = {**PLAN, "status": "ready",
                "metrics": {"lethal_damage": 12, "lethal_max": 19, "lethal_target": 18,
                            "lethal_estimated": True, "lethal_limited": True}}
        self.panel.update(POSITION, plan)
        for game_box in ((20, 20, 660, 440), (10, 10, 1650, 1010), (20, 20, 460, 440)):
            self.panel.show(game_box)
            self.root.update()
            strip = self.panel._lethal
            self.assertTrue(strip.winfo_ismapped())
            self.assertGreaterEqual(strip.winfo_height(), strip.winfo_reqheight())
            self.assertGreaterEqual(strip.winfo_width(), strip.winfo_reqwidth())
            self.assertTrue(self.panel.canvas.winfo_ismapped())
            self.assertGreater(self.panel.canvas.winfo_height(), 1)
            self.assertLessEqual(strip.winfo_rooty() + strip.winfo_height(), self.panel.canvas.winfo_rooty())

    def test_effect_prompt_and_route_benefits_stay_in_current_plan(self):
        position = {**POSITION, "decision_ready": False,
                    "choice": {"kind": "effect", "options": [{"card_id": f"BE_013t{i}"} for i in range(1, 5)]}}
        rows = [{"choice_index": i, "name": f"技能{i + 1}", "score": 70 + i} for i in range(4)]
        benefit = {"own_attack_delta": 4, "enemy_attack_reduced": 5, "cards_gained": 1, "estimated": True}
        plan = {"summary": "推荐技能4。", "choice_rows": list(reversed(rows)),
                "actions": [rows[3], {"label": "用余费打出衍生牌"}], "benefits": benefit}
        self.panel.update(position, plan)
        rendered = body_text(self.panel.body)
        self.assertLess(rendered.index("技能1  70 分"), rendered.index("技能4  73 分 · 推荐"))
        for label in ("随从效果", "路线收益 · 含估算", "+4", "−5", "+1 张", "选择后可继续", "用余费打出衍生牌"):
            self.assertIn(label, rendered)
        self.panel.update({**position, "choice": {"kind": "effect_target", "legal_targets": [20]}},
                          {"actions": [{"label": "选择敌方随从"}], "benefits": {"enemy_attack_reduced": 3}})
        rendered = body_text(self.panel.body)
        for label in ("效果目标", "选择敌方随从", "−3", "—"):
            self.assertIn(label, rendered)
        self.assertNotIn("技能4  73 分 · 推荐", rendered)
        self.panel.update(POSITION, None)
        self.assertNotIn("预计路线收益", body_text(self.panel.body))

    def test_healing_benefit_distinguishes_numeric_estimate_and_pending(self):
        self.panel.show((20, 20, 660, 440))
        metrics = {"own_attack_delta": 2, "enemy_attack_reduced": 5, "cards_gained": 1}
        self.panel.update(POSITION, {**PLAN, "benefits": {**metrics, "healed": 3}})
        self.root.update()
        caption = "生命净恢复"
        rendered = body_text(self.panel.body)
        self.assertIn("预计路线收益", rendered)
        self.assertIn(caption, rendered)
        self.assertIn("+3 点", rendered)
        self.assertIn("我方场攻", rendered)
        self.assertIn("敌方场攻", rendered)
        self.assertIn("补牌", rendered)

        self.panel.update(POSITION, {**PLAN, "benefits": {**metrics, "healed": 1.4, "estimated": True}})
        rendered = body_text(self.panel.body)
        self.assertIn("路线收益 · 含估算", rendered)
        self.assertIn("约 +1.4 点", rendered)
        self.assertNotIn("+3 点", rendered)

        self.panel.update(POSITION, {**PLAN, "actions": [{**PLAN['actions'][0], 'heal_setup': True}],
                                     "benefits": {**metrics, "healed": None, "estimated": True}})
        rendered = body_text(self.panel.body)
        self.assertIn(caption, rendered)
        self.assertIn("待结算", rendered)
        self.assertNotIn("约 +1.4 点", rendered)

        self.panel.update(POSITION, {**PLAN, "benefits": {**metrics, "healed": 0}})
        self.assertNotIn(caption, body_text(self.panel.body))

    def test_next_turn_shows_ordered_actions_costs_and_a_provisional_cue(self):
        plan = {**PLAN, "next_summary": "根据已知场面推演，对手行动后重算。",
                "next_strategy_cue": "先解场，再铺场",
                "next_turn": [{"kind": "plan", "projected_kind": "play", "label": "火球术 → 敌方随从", "mana": 4},
                              {"kind": "plan", "projected_kind": "play", "label": "打出酸性沼泽软泥怪", "mana": 2},
                              {"kind": "plan", "projected_kind": "attack", "label": "激流元素 → 敌方英雄"}]}
        self.panel.update(POSITION, plan)
        text = body_text(self.panel.body)
        route = ("下回合计划", "先解场，再铺场", "根据已知场面推演，对手行动后重算。",
                 "火球术 → 敌方随从 · 4 费", "打出酸性沼泽软泥怪 · 2 费", "激流元素 → 敌方英雄")
        self.assertEqual([text.index(label) for label in route], sorted(text.index(label) for label in route))
        self.panel.update({**POSITION, "own_turn": False}, plan)
        self.assertIn("火球术 → 敌方随从 · 4 费", body_text(self.panel.body))

    def test_weapon_shows_both_turns_in_one_wrappable_row(self):
        self.panel.show((20, 20, 495, 440))
        weapon = {"weapon_damage_now": 4, "weapon_damage_next": 4, "healed": 3}
        plan = {**PLAN, "benefits": weapon}
        self.panel.update(POSITION, plan)
        self.root.update()
        expected = "武器伤害 · 本回合 4 点 · 下回合最多 4 点"
        rendered = body_text(self.panel.body)
        self.assertIn(expected, rendered)
        self.assertIn("+3 点", rendered)
        [weapon_label] = [label for label, _ in self.panel._wraps if label.cget("text") == expected]
        self.assertLessEqual(int(weapon_label.cget("wraplength")), self.panel._body_width - 36)

        self.panel.update(POSITION, {**plan, "lethal": True})
        self.assertIn("武器伤害 · 本回合 4 点", body_text(self.panel.body))
        self.assertNotIn(expected, body_text(self.panel.body))

        for unavailable in ({"own_turn": False}, {"decision_ready": False}, {"finished": True}):
            with self.subTest(unavailable=unavailable):
                self.panel.update({**POSITION, **unavailable}, plan)
                self.assertFalse(any("武器伤害" in text for text in body_text(self.panel.body)))

    def test_location_status_follows_actions_and_keeps_damage_and_next_plan_separate(self):
        statuses = ("现在的诺莫瑞根 · 余 2 次 · 冷却中", "星界之泉 · 余 1 次 · 本回合可用")
        action = {"kind": "location", "label": "启动过去的诺莫瑞根 → 激流元素", "reason": "使激流元素获得 +2/+1。"}
        benefits = {"own_attack_delta": 2, "location_damage_now": 3,
                    "location_charges_remaining": 4, "location_damage_remaining": 12}
        plan = {**PLAN, "status": "ready", "actions": [action, {"label": "启动大地之末号"}],
                "location_status": statuses, "benefits": benefits}
        self.panel.update(POSITION, plan)
        rendered = body_text(self.panel.body)
        route = ("+2", "地标伤害 · 本回合随机分摊 3 点 · 余 4 次，最多 12 点", action["label"], action["reason"],
                 "启动大地之末号", "按建议行动后的地标", *statuses, "下回合计划", "打出长眠哨兵")
        self.assertEqual([rendered.index(line) for line in route], sorted(rendered.index(line) for line in route))
        for line in statuses:
            [label] = [widget for widget, _ in self.panel._wraps if widget.cget("text") == line]
            self.assertLessEqual(int(label.cget("wraplength")), self.panel._body_width - 36)

    def test_location_status_refreshes_without_an_action_or_benefits(self):
        ready = "星界之泉 · 余 2 次 · 本回合可用"
        cooling = "星界之泉 · 余 1 次 · 冷却中"
        plan = {"status": "ready", "summary": "暂时保留地标。", "actions": []}
        self.panel.update(POSITION, {**plan, "location_status": (ready,)})
        self.assertIn(ready, body_text(self.panel.body))
        self.panel.update(POSITION, {**plan, "location_status": (cooling,)})
        rendered = body_text(self.panel.body)
        self.assertIn("场上地标", rendered)
        self.assertIn(cooling, rendered)
        self.assertNotIn(ready, rendered)
        self.assertNotIn("预计路线收益", rendered)
        self.panel.update(POSITION, plan)
        self.assertNotIn("场上地标", body_text(self.panel.body))

    def test_non_damage_location_alternative_and_status_only_show_during_normal_play(self):
        status = "树篱迷宫 · 余 1 次 · 冷却中"
        alternate = {"summary": "先布置地标，保留补牌机会。",
                     "actions": [{"label": "打出星界之泉", "reason": "后续可启动抽牌。"}]}
        plan = {**PLAN, "status": "ready", "location_status": (status,), "location_alternative": alternate}
        self.panel.update(POSITION, plan)
        rendered = body_text(self.panel.body)
        for line in (status, "地标备选", alternate["summary"], "打出星界之泉", "后续可启动抽牌。"):
            self.assertIn(line, rendered)
        self.assertFalse(any("地标伤害" in line for line in rendered))
        for position, recommendation in (({"own_turn": False}, {}), ({"decision_ready": False}, {}),
                                         ({"finished": True}, {}), ({"choice": {"kind": "effect_target"}}, {}),
                                         ({}, {"status": "waiting"}), ({}, {"lethal": True})):
            with self.subTest(position=position, recommendation=recommendation):
                self.panel.update({**POSITION, **position}, {**plan, **recommendation})
                rendered = body_text(self.panel.body)
                self.assertNotIn(status, rendered)
                self.assertNotIn("地标备选", rendered)

    def test_location_alternative_is_a_separate_route_on_our_turn(self):
        alternate = {"summary": "先投入地标，后续还能启用。",
                     "actions": [{"label": "打出大地之末号"}, {"label": "启动大地之末号"}]}
        plan = {**PLAN, "status": "ready", "location_alternative": alternate}
        self.panel.update(POSITION, plan)
        rendered = body_text(self.panel.body)
        self.assertIn("地标备选", rendered)
        self.assertIn("启动大地之末号", rendered)
        self.panel.update({**POSITION, "own_turn": False}, plan)
        self.assertNotIn("地标备选", body_text(self.panel.body))
        self.panel.update(POSITION, {**plan, "lethal": True})
        self.assertNotIn("地标备选", body_text(self.panel.body))

    def test_our_win_estimate_updates_across_turns_and_resets_per_match(self):
        self.panel.update_win(('match', 1), 7, {'probability': .55})
        self.assertEqual(self.panel.win_percent.get(), '≈55%')
        self.assertEqual(self.panel.win_change.get(), '较本回合初 持平')
        self.panel.update_win(('match', 1), 7, {'probability': .63})
        self.assertEqual(self.panel.win_change.get(), '较本回合初 +8 个百分点')
        self.panel.update_win(('match', 1), 8, None)
        self.assertEqual(self.panel.win_percent.get(), '—')

        self.panel.update_win(('match', 1), 8, {'probability': .52})
        self.assertEqual(self.panel.win_change.get(), '较上一回合 −11 个百分点')
        self.panel.update_win(('match', 1), 7, {'probability': .73})
        self.assertEqual(self.panel.win_percent.get(), '≈52%')
        self.panel.update_win(('match', 2), 3, {'probability': .48})
        self.assertEqual(self.panel.win_percent.get(), '≈48%')
        self.assertEqual(self.panel.win_change.get(), '较本回合初 持平')
        self.panel.update_win(('match', 2), 4, {'probability': 1.0})
        self.panel.show((20, 20, 660, 440))
        self.root.update()
        label = next(child for strip in self.panel.window.winfo_children() for child in strip.winfo_children()
                     if isinstance(child, tk.Label) and str(child.cget('textvariable')) == str(self.panel.win_percent))
        self.assertGreaterEqual(label.winfo_width(), label.winfo_reqwidth())
        self.assertLessEqual(label.winfo_x() + label.winfo_width(), label.master.winfo_width())
        self.panel.update_win(None, None, None)
        self.assertEqual(self.panel.win_percent.get(), '—')

    def test_confirmed_loss_keeps_panel_open_and_shows_zero_until_next_match(self):
        self.panel.show((20, 20, 1100, 720))
        self.panel.update(POSITION, PLAN)
        self.panel.update_win(('match', 1), 7, {'probability': .41})
        self.panel.update({'turn': 8, 'finished': True, 'outcome': 'loss'}, None)
        self.panel.update_win(('match', 1), 8, None, finished=True, outcome='loss')
        self.assertTrue(self.panel.visible)
        self.assertEqual(self.panel.win_percent.get(), '0%')
        self.assertEqual(self.panel._status, '战败')
        self.assertIn('本局已战败，等待下一场对局。', body_text(self.panel.body))
        self.assertNotIn('下回合计划', body_text(self.panel.body))
        self.panel.update({**POSITION, 'turn': 1}, PLAN)
        self.panel.update_win(('match', 2), 1, {'probability': .51})
        self.assertTrue(self.panel.visible)
        self.assertEqual(self.panel.win_percent.get(), '≈51%')
        self.assertIn('当前回合', body_text(self.panel.body))

    @unittest.skipUnless(os.name == "nt", "Windows overlay policy")
    def test_native_window_is_topmost_and_will_not_activate(self):
        user = ct.WinDLL("user32")
        get_styles = user.GetWindowLongW
        get_styles.argtypes = (wt.HWND, ct.c_int)
        user.IsWindowVisible.argtypes = (wt.HWND,)
        geometry = (20, 20, 1150, 740)
        self.panel.show(geometry)
        self.root.update()
        self.panel.show(geometry)
        style = get_styles(self.panel.hwnd, -20)
        self.assertTrue(style & 0x00000008)  # WS_EX_TOPMOST
        self.assertTrue(style & 0x08000000)  # WS_EX_NOACTIVATE
        self.assertTrue(user.IsWindowVisible(self.panel.hwnd))
        self.panel.hide()
        self.root.update()
        self.assertFalse(user.IsWindowVisible(self.panel.hwnd))
        self.panel.show(geometry)
        self.root.update()
        self.assertTrue(user.IsWindowVisible(self.panel.hwnd))
