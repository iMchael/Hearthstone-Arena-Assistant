"""Verified choices and deterministic hand additions for the battle planner."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BattleEffect:
    card_id: str
    name: str
    kind: str
    amount: int
    target: str
    health: int = 0
    count: int = 1
    token_id: str | None = None
    cost: int = 0


_CTHUN_ABILITIES = (
    BattleEffect('BE_013t1', '克苏恩的愤怒', 'random_damage', 6, 'all_enemies'),
    BattleEffect('BE_013t2', '克苏恩的领域', 'random_buff', 2, 'other_friendly_minions', health=2, count=2),
    BattleEffect('BE_013t3', '克苏恩的凝视', 'lifesteal_damage', 5, 'enemy_minion'),
    BattleEffect('BE_013t4', '克苏恩的仆从', 'summon', 2, 'none', health=2, count=2, token_id='BE_013t5'),
)
_PLAY_CHOICES = {'BE_204': _CTHUN_ABILITIES}
_OBSERVED_CTHUN_SOURCES = {'BE_012', 'BE_726', 'BE_EVENT_107'}
_OPTION_EFFECTS = {effect.card_id: effect for effect in _CTHUN_ABILITIES}
# The targeted continuation in the client has a distinct template ID.
_OPTION_EFFECTS['BE_013t6'] = _OPTION_EFFECTS['BE_013t3']


# Guaranteed hand additions as a direct consequence of playing the source.
# Keep duplicate copies and only list fixed identities. This excludes libraries,
# discovers, random generation, and delayed deathrattles or end-of-turn triggers.
_HAND_ADDITIONS = {
    'AV_136': ('AV_136t',) * 2,  # 狗头人监工 → 护甲碎片
    'AV_219': ('AV_219t',) * 2,  # 群羊指挥官 → 作战山羊
    'AV_260': ('AV_266',),      # 破霰元素 → 冷风
    'AV_282': ('AV_282t2',),    # 堆塑雪人 → 堆塑雪怪 → 堆塑巨怪
    'AV_282t2': ('AV_282t4',),
    'AV_323': ('AV_323t',) * 2,  # 废料铁匠 → 废铁步兵
    'VAC_323': ('VAC_323t',),  # 麦芽岩浆 → 下一杯
    'VAC_323t': ('VAC_323t2',),
    'BE_553': ('BE_553t',),      # 修补 → 超负荷运转
    'BE_802': ('BE_802t',) * 2,  # 死亡绽放 → 食肉植物
    'BOT_219': ('BOT_219t',),   # 增生手臂 → 更多手臂
    'BOT_538': ('BOT_102t',),   # 火花引擎 → 火花
    'DMF_733': ('DMF_058', 'DMF_057'),  # 基利，艾露恩之眷 → 日蚀、月蚀
    'DRG_035': ('DRG_035t',) * 2,  # 血帆飞贼 → 空中海盗
    'GIL_663': ('GIL_663t',) * 2,  # 女巫森林苹果 → 树人
    'ICC_069': ('CS2_027',),    # 鬼影巫师 → 镜像
    'RLK_222': ('RLK_222t1',),  # 阿斯塔洛·血誓 → 护卫阿斯塔洛 → 火焰使者阿斯塔洛
    'RLK_222t1': ('RLK_222t2',),
    'RLK_548': ('RLK_843',),    # 奥术浮龙 → 奥术箭
    'SCH_617': ('SCH_617t',),   # 萌物来袭 → 魔鼠宝宝
    'SC_001': ('SC_019t',),     # 爆虫冲锋至少固定给一张爆虫
    'SW_108': ('SW_108t',),    # 初始之火 → 传承之火
    'TRL_348': ('TRL_348t',),  # 魔泉山猫 → 山猫
    'TRL_509': ('TRL_509t',) * 2,  # 香蕉小丑 → 香蕉
    'TSC_631': ('TSC_638t',) * 3,  # 鱼群聚集 → 食人鱼集群（同效果模板）
    'UNG_018': ('UNG_809t1',),  # 烈焰喷涌 → 烈焰元素
    'UNG_057': ('UNG_057t1',) * 2,  # 刀瓣齐射 → 刀瓣
    'UNG_058': ('UNG_057t1',),  # 刀瓣鞭笞者 → 刀瓣
    'UNG_809': ('UNG_809t1',),  # 火羽精灵 → 烈焰元素
    'YOP_019': ('YOP_019t',),  # 制造法力饼干 → 法力饼干
}

# The second part of these spells is a hand addition and is tracked separately.
_PRIMARY_EFFECTS = {
    'SW_108': ('对一个随从造成$2点伤害。', 'Deal 2 damage to a minion.'),
    'CORE_SW_108': ('对一个随从造成$2点伤害。', 'Deal 2 damage to a minion.'),
    'UNG_018': ('造成$2点伤害。', 'Deal 2 damage.'),
    'CORE_UNG_018': ('造成$2点伤害。', 'Deal 2 damage.'),
}


def effect_choices(card_id, *, observed=False):
    """Return immediate effects, or a verified source for an observed prompt."""
    if observed and card_id in _OBSERVED_CTHUN_SOURCES:
        return _CTHUN_ABILITIES
    return _PLAY_CHOICES.get(card_id, ())


def effect_for_option(card_id):
    """Return the verified effect for a virtual option or its target selector."""
    return _OPTION_EFFECTS.get(card_id)


def immediate_effect_text(card_id):
    """Return isolated rules for an independently modeled compound effect."""
    return _PRIMARY_EFFECTS.get(card_id)


def _same_rules(first, second):
    def normalized(card, key):
        return ''.join((card.get(key) or '').split()).rstrip('。.!')

    if first.get('type') != second.get('type'):
        return False
    for key in ('text', 'text_en'):
        first_rules, second_rules = normalized(first, key), normalized(second, key)
        if first_rules and second_rules:
            return first_rules == second_rules
    return False


def generated_cards(card_id, cards):
    """Return observable-template IDs that can enter hand immediately on play.

    Card IDs without available details do not enter the simulated hand. A Core
    printing may share the rule only if the installed text supports it.
    """
    if not card_id or card_id not in cards:
        return ()
    source = card_id
    if source.startswith('CORE_') and (original := source.removeprefix('CORE_')) in _HAND_ADDITIONS:
        if not _same_rules(cards[source], cards.get(original, {})):
            return ()
        source = original
    return tuple(child for child in _HAND_ADDITIONS.get(source, ()) if child in cards)
