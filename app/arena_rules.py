"""Reviewed interactions for the 37.2 season, keyed by Hearthstone card ID."""

import re


LEGENDARY_EXCAVATE_CLASSES = frozenset({
    'DEATHKNIGHT', 'MAGE', 'PALADIN', 'ROGUE', 'SHAMAN', 'WARLOCK', 'WARRIOR',
})
_EXCAVATE_EFFECT = re.compile(r'发掘\s*(?:一|两|二|三|[1-3])\s*个\s*宝藏')


def excavates(card):
    """Identify the sources of treasures, including conditional cards and weapons."""
    return ('EXCAVATE' in (card.get('tags') or ())
            and bool(_EXCAVATE_EFFECT.search(card.get('text') or '')))


def _rule(key, label, anchor_ids, *, partner_ids=(), partner_tags=(), value, mana_cost,
          min_partners=1, draws=10, confidence=0.85, win_condition=False):
    return dict(key=key, label=label, anchor_ids=anchor_ids, partner_ids=partner_ids,
                partner_tags=partner_tags, value=value, mana_cost=mana_cost,
                min_partners=min_partners, draws=draws, confidence=confidence,
                win_condition=win_condition)


def build_rules(cards):
    # Start-of-game restrictions, minion survival, play order and multiple
    # different C'Thun powers make drawing a package only a necessary condition.
    ids = {card['id'] for card in cards}
    deathrattles = tuple(card['id'] for card in cards
                         if card.get('type') == 'MINION' and 'DEATHRATTLE' in card.get('tags', ()))
    deios_partners = tuple(card['id'] for card in cards if card.get('type') == 'MINION'
                           and {'BATTLECRY', 'DEATHRATTLE'}.intersection(card.get('tags', ())))
    excavators = tuple(card['id'] for card in cards if excavates(card))
    cheap_spells = tuple(card['id'] for card in cards if card.get('type') == 'SPELL'
                         and isinstance(card.get('cost'), int) and card['cost'] <= 2)
    rules = [
        _rule('cthun-powers', '克苏恩：抽到自身及至少四张触发牌，实际须触发四种不同能力', ('BE_013',),
              partner_ids=('BE_012', 'BE_014', 'BE_204', 'BE_726', 'BE_771', 'BE_778', 'BE_EVENT_106', 'BE_EVENT_107'),
              value=100, mana_cost=3, min_partners=4, draws=15, confidence=0.68, win_condition=True),
        _rule('cthun-spawn', '克苏恩的子嗣：克苏恩已在套牌中时可触发能力', ('BE_014', 'BE_EVENT_106'),
              partner_ids=('BE_013',), value=62, mana_cost=0, draws=13, confidence=0.88),
        _rule('nzoth-deaths', '恩佐斯：召唤亡语随从降低费用', ('BE_017',),
              partner_ids=deathrattles, value=96, mana_cost=2, min_partners=4, draws=14, win_condition=True),
        _rule('drestagath', '德雷阿佳丝：定向抽取套牌内的上古之神', ('BE_703',),
              partner_ids=('BE_009', 'BE_013', 'BE_017', 'BE_784'), value=50, mana_cost=1, draws=12),
        _rule('deios', '戴欧斯：重复触发战吼和亡语；保守计入随从的已知触发牌', ('TIME_064',),
              partner_ids=deios_partners, value=84, mana_cost=1,
              min_partners=2, draws=12, confidence=0.75, win_condition=True),
        _rule('ammunae', '阿穆纳伊：后续打出的亡语随从获得额外复制', ('BE_852',),
              partner_ids=deathrattles, value=94, mana_cost=1, min_partners=2, draws=13, win_condition=True),
        _rule('baron', '瑞文戴尔男爵：亡语触发两次', ('CORE_FP1_031',),
              partner_ids=deathrattles, value=72, mana_cost=1, min_partners=2, draws=11, confidence=0.75),
        _rule('darkmarrow', '达克玛洛：打出亡语随从时引爆双份亡语', ('VAC_503',),
              partner_ids=deathrattles, value=75, mana_cost=1, min_partners=2, draws=11, confidence=0.74),
        _rule('rockfang', '原始石牙兽：获得相邻随从的亡语', ('BE_731',),
              partner_ids=deathrattles, value=61, mana_cost=1, draws=10, confidence=0.70),
        _rule('freya', '弗蕾亚：手牌和牌库中的野兽身材翻倍', ('BE_856',),
              partner_tags=('BEAST',), value=94, mana_cost=1, min_partners=2, draws=12,
              confidence=0.82, win_condition=True),
        _rule('beast-buff', '泰坦般巨大：强化手牌中的野兽', ('BE_208',),
              partner_tags=('BEAST',), value=61, mana_cost=0, min_partners=2, draws=9),
        _rule('neptulon', '耐普图隆：后续召唤的元素身材变为 5/5', ('BE_209',),
              partner_ids=tuple(card['id'] for card in cards if 'ELEMENTAL' in card.get('tags', ())
                                and isinstance(card.get('cost'), int) and card['cost'] <= 3),
              value=90, mana_cost=1, min_partners=2, draws=12, confidence=0.78, win_condition=True),
        _rule('jaina', '冰霜女巫吉安娜：元素获得吸血', ('CORE_ICC_833',),
              partner_tags=('ELEMENTAL',), value=84, mana_cost=0, min_partners=2, draws=13, win_condition=True),
        _rule('lynessa', '莱妮莎：费用不超过两点的法术施放两次', ('VAC_507',),
              partner_ids=cheap_spells, value=81, mana_cost=1, min_partners=2, draws=11, confidence=0.76,
              win_condition=True),
        _rule('gerry', '列车司机杰里：挖掘两次后，召唤六个突袭随从', ('WW_437',),
              partner_ids=excavators, value=96, mana_cost=1, min_partners=2, draws=12, win_condition=True),
        _rule('brawler', '乱斗打手：挖掘两次后稳定赢得乱斗', ('WW_349',),
              partner_ids=excavators, value=79, mana_cost=1, min_partners=2, draws=12),
        _rule('researcher', '遗物研究员：挖掘两次后施放两个奥秘', ('WW_432',),
              partner_ids=excavators, value=70, mana_cost=1, min_partners=2, draws=11),
        _rule('slagmaw', '偃息的焰喉：挖掘缩短休眠', ('WW_375',),
              partner_ids=excavators, value=83, mana_cost=1, min_partners=2, draws=10),
        _rule('ox', '泥犁耕牛：挖掘两次后，大幅降低本回合下一张牌的费用', ('WW_356',),
              partner_ids=excavators, value=80, mana_cost=1, min_partners=2, draws=12),
        _rule('southsea', '南海船长：强化其他海盗', ('CORE_NEW1_027',),
              partner_tags=('PIRATE',), value=72, mana_cost=1, min_partners=2, draws=9),
        _rule('warleader', '鱼人领军：增加其他鱼人的攻击力', ('CORE_EX1_507',),
              partner_tags=('MURLOC',), value=74, mana_cost=1, min_partners=2, draws=9),
        _rule('stonewright', '刻石匠：为此后整局的图腾提供攻击力', ('CORE_REV_921',),
              partner_tags=('TOTEM',), value=76, mana_cost=0, min_partners=2, draws=10),
    ]
    return [rule for rule in rules if set(rule['anchor_ids']) & ids and
            (set(rule['partner_ids']) & ids or rule['partner_tags'])]
