"""Location rules shared by live activation, hand evaluation and the turn preview.

Remaining uses come from the live entity, never the number of elapsed turns.
A client option is required for a real activation. Only a newly projected
play can supply a first use in advance of the next options packet.
"""

from dataclasses import dataclass, replace


EDGE = 'VAC_425'


@dataclass(frozen=True, slots=True)
class Rule:
    role: str
    uses: int
    description: str
    next_id: str = ''
    next_name: str = ''


RULES = {
    EDGE: Rule('edge', 5, '随机分摊 3 点伤害，友方随从死亡后可重新开启'),
    'TIME_044': Rule('buff', 3, '给随从 +2/+1', 'TIME_044t1', '现在的诺莫瑞根'),
    'TIME_044t1': Rule('buff', 2, '给随从 +2/+1 和亡语', 'TIME_044t2', '未来的诺莫瑞根'),
    'TIME_044t2': Rule('buff', 1, '给随从 +2/+1、圣盾和亡语'),
    'REV_290': Rule('buff_draw', 3, '给随从 +2/+1 并抽牌'),
    'REV_362': Rule('kennels', 3, '给友方随从 +2 攻击力'),
    'REV_371': Rule('library', 2, '给友方随从至少 +1/+1'),
    'CATA_477': Rule('hand_buff', 2, '给手牌随从 +2/+2'),
    'REV_602': Rule('freeze', 3, '冻结随从并召唤 2/2 骷髅'),
    'REV_983': Rule('set_stats', 3, '将一个随从变为 3/3'),
    'REV_750': Rule('ghost', 2, '按本回合出牌数召唤幽灵'),
    'BE_561': Rule('forge', 2, '召唤嘲讽魔像，护甲足够时强化'),
    'JAIL_877': Rule('rat', 2, '召唤带抽牌亡语的 2/1 老鼠'),
    'SC_403': Rule('starport', 2, '召唤 2/1 星舰组件'),
    'VAC_929': Rule('pirates', 3, '召唤两个 1/1 冲锋海盗'),
    'TTN_465': Rule('giant', 2, '按友方随从身材召唤突袭巨人'),
    'WON_053t7': Rule('wall', 2, '复制友方随从，增加生命与嘲讽，复制体无法攻击'),
    'SC_019': Rule('sweep', 3, '对所有敌人造成 1 点伤害，耗尽后召唤突袭雷兽'),
    'WON_053t': Rule('destroy', 2, '消灭攻击力低于所选随从的所有随从'),
    'CATA_584': Rule('volcano', 3, '随机分摊至少 3 点伤害'),
    'CATA_527': Rule('ping', 5, '造成 1 点伤害'),
    'TLC_433t2': Rule('hit', 2, '造成 4 点伤害'),
    'TIME_810': Rule('silvermoon', 3, '随机打一个敌方随从 5 点', 'TIME_810t1', '现在的银月城'),
    'TIME_810t1': Rule('silvermoon', 2, '随机打 5 点，溢出伤害打脸', 'TIME_810t2', '未来的银月城'),
    'TIME_810t2': Rule('silvermoon', 1, '对最低生命随从打 5 点，溢出伤害打脸'),
    'ETC_449': Rule('heal', 2, '为所有友方角色恢复 3 点生命值'),
    'VAC_334': Rule('draw', 4, '抽一张牌'),
    'BE_251': Rule('draw', 2, '抽一张牌，非随从牌可复原法力'),
    'TOY_507': Rule('draw', 2, '抽取战吼随从并减费'),
    'CATA_492': Rule('draw', 2, '兆示并抽一张牌'),
    'VAC_517': Rule('discover', 3, '发现嘲讽随从'),
    'VAC_522': Rule('discover', 3, '发现低费法术'),
    'TLC_449': Rule('discover', 2, '发现临时的 1 费随从'),
    'TIME_446': Rule('discover', 3, '发现高费恶魔'),
    'JAIL_987': Rule('discover', 3, '获取一张随机萨满祭司牌'),
    'TIME_436': Rule('dragon', 3, '随机召唤高费龙', 'TIME_436t1', '现在的时光流汇'),
    'TIME_436t1': Rule('dragon', 2, '发现并召唤高费龙', 'TIME_436t2', '未来的时光流汇'),
    'TIME_436t2': Rule('dragon', 1, '发现并召唤高费龙，获取一张复制'),
    'TIME_890t2': Rule('karazhan', 2, '随机召唤两个 8 费随从'),
    'BE_780': Rule('runes', 2, '符文条件满足后可随机召唤 5 费随从'),
}
for _alias, _base in {'REV_790': 'REV_362', 'REV_791': 'REV_290', 'REV_794': 'REV_983',
                      'REV_795': 'REV_750', 'REV_796': 'REV_602', 'REV_799': 'REV_371'}.items():
    RULES[_alias] = RULES[_base]


def rule_for(card_id):
    return RULES.get((card_id or '').removeprefix('CORE_'))


@dataclass(frozen=True, slots=True)
class Location:
    entity: object
    card_id: str
    name: str
    durability: int | None
    ready: bool
    reopens_after_death: bool = False
    targets: tuple | None = None
    cooling: bool = False
    projected: bool = False

    @property
    def rule(self):
        return rule_for(self.card_id)

    def spent(self):
        rule = self.rule
        remaining = None if self.durability is None else self.durability - 1
        return replace(self, ready=False, cooling=True, durability=remaining,
                       targets=None, reopens_after_death=self.card_id == EDGE and bool(remaining),
                       card_id=rule.next_id or self.card_id, name=rule.next_name or self.name)


def live_locations(rows, catalog):
    for row in rows:
        entity, card_id = row.get('entity_id'), row.get('card_id')
        if entity is None or not card_id:
            continue
        uses = row.get('durability')
        if type(uses) is not int or uses < 0:
            uses = None
        if uses == 0:
            continue
        error = str(row.get('play_error') or '').upper()
        cooldown = row.get('location_cooldown')
        cooling = (row.get('exhausted') is True or error == 'REQ_NOT_EXHAUSTED_LOCATION'
                   or type(cooldown) is int and cooldown > 0)
        ready = (not cooling and error in {'', 'NONE'} and row.get('legal') is not False
                 and (row.get('ready') is True or row.get('ready') is None and row.get('legal') is True))
        targets = row.get('legal_targets')
        name = catalog.get(card_id, {}).get('name') or ('大地之末号' if card_id == EDGE else '地标')
        yield Location(entity, card_id, name, uses, ready,
                       card_id == EDGE and bool(uses) and cooling and error in {'', 'REQ_NOT_EXHAUSTED_LOCATION'},
                       tuple(targets) if targets is not None else None, cooling)


def location_status(locations):
    for item in locations:
        uses = f'余 {item.durability} 次' if item.durability is not None else '次数待确认'
        if item.cooling:
            state = '冷却中'
        elif not item.rule:
            state = '效果待核对'
        elif item.ready:
            state = '可用' if not item.projected else '待确认目标'
        else:
            state = '待开启'
        yield f'{item.name} · {uses} · {state}'
