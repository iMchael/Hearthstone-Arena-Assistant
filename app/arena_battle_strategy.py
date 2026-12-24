"""Bounded, local recommendations from the currently observable Arena board."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import chain, combinations
import re
from time import perf_counter

from arena_battle_effects import effect_choices, effect_for_option, generated_cards, immediate_effect_text
from arena_battle_locations import EDGE as _HORIZONS_EDGE, Location, live_locations, location_status, rule_for
from arena_battle_threat import threat_profile


CARD_VALUE = 3.25
BOARD_LIMIT = 7
HAND_LIMIT = 10
BEAM_WIDTH = 16
AREA_SCOPES = {'enemy_board', 'all_board', 'enemy_characters', 'all_characters'}
_AREA_DAMAGE = re.compile(r'对(?:所有|每个)(敌方随从|敌方角色|敌人|随从|角色)(?:各)?造成([#$]?\d+)点伤害')
_AREA_DESTROY = re.compile(r'(?:消灭|摧毁)(?:所有|每个)(敌方随从|随从)')
_AREA_CN = {'敌方随从': 'enemy_board', '随从': 'all_board', '敌方角色': 'enemy_characters',
            '敌人': 'enemy_characters', '角色': 'all_characters'}
_AREA_EN = {'enemy minions': 'enemy_board', 'minions': 'all_board', 'enemies': 'enemy_characters',
            'enemy characters': 'enemy_characters', 'characters': 'all_characters'}
_AREA_EN_DAMAGE = re.compile(r'deal ([#$]?\d+) damage to all (enemy minions|minions|enemies|enemy characters|characters)', re.I)
_AREA_EN_DESTROY = re.compile(r'destroy all (enemy minions|minions)', re.I)
_OVERLOAD = re.compile(r'[，,。]?过载[：:][（(]?(\d+)[）)]?$')
_RANK_REMINDER = re.compile(r'[（(]当你有\d+点法力值时升级[。.!]?[）)]$')
_DAMAGE = re.compile(r'(?:(对(?:一个|任意|一名|所有)?(?:敌方)?(?:随从|角色|敌人|英雄)))?造成\s*([#$]?\d+)\s*点伤害')
_DESTROY = re.compile(r'(?:消灭|摧毁)(?:一个|一名)?(?:敌方)?随从')
_DESTROY_HEAL = re.compile(r'(?:消灭|摧毁)(?:一个|一名)(?:敌方)?随从[，,。.]并?为你的英雄恢复[#$]?(\d+)点生命值')
_EN_DESTROY_HEAL = re.compile(r'destroy (?:a|an enemy) minion[.,]\s*(?:and )?restore [#$]?(\d+) health to your hero', re.I)
_DRAW_SELF_DAMAGE = re.compile(r'(抽(?:取)?[#$]?[一两二三四五\d]+张牌)(?:[，,。]并?|并)(?:你的英雄)?受到[#$]?(\d+)点伤害')
_EN_DRAW_SELF_DAMAGE = re.compile(r'(draw (?:a|an|one|two|three|\d+) cards?)[. ,]+(?:and )?(?:you )?take [#$]?(\d+) damage', re.I)
_RESTORED_SELF_BUFF = re.compile(r'如果你(?:在)?本回合(?:中)?恢复过生命值[，,。]?&?(?:便)?获得\+(\d+)/\+(\d+)')
_EN_RESTORED_SELF_BUFF = re.compile(r"if you've restored health this turn,[\s&]*gain \+(\d+)/\+(\d+)", re.I)
_RESTORE_HEALTH = re.compile(r'(?:为你的英雄)?恢复[#$]?(\d+)点生命值')
_EN_RESTORE_HEALTH = re.compile(r'restore [#$]?(\d+) health(?: to your hero)?', re.I)
_BOARD_BUFF = re.compile(r'(?:使|令|给予?)(?:一个|一名)(?:友方)?随从(?:获得)?\s*\+\s*(\d+)\s*/\s*\+\s*(\d+)')
_STAT_BUFF = re.compile(
    r'(?:使|令)(一个(?:友方)?随从|你的(?:所有|全部)随从|(?:所有|全部)友方随从)(?:获得)?'
    r'(?:(嘲讽)和)?\+(\d+)(?:/\+(\d+)|攻击力)(?:[。.!]?[（(]\+\d+攻击力/\+\d+生命值[）)])?')
_TEMP_ATTACK = re.compile(r'(?:在)?本回合(?:中)?[，,]?(?:使|令)(一个友方角色|你的英雄)获得\+?(\d+)攻击力')
_TEMP_ATTACK_EN = re.compile(r'give (a friendly character|your hero) \+(\d+) attack this turn', re.I)
_TEMP_SHIFT = re.compile(r'本回合\+\$?a?(\d+)攻击力(?:[。，,.+]\+?\$?d?(\d+)护甲值)?')
_EQUIP = re.compile(r'装备(?:一|1)把(\d+)/(\d+)的匕首')
_WEAPON_BUFF = re.compile(r'(?:使)?(?:你(?:装备)?的武器)获得\+(\d+)(?:/\+(\d+)|攻击力)')
_WEAPON_SWING_HEAL = re.compile(r'每当你的英雄(?:进攻|攻击)(?:时)?[，,]便为其恢复[#$]?(\d+)点生命值')
_WEAPON_SWING_ARMOR = re.compile(r'每当你的英雄(?:进攻|攻击)(?:时)?[，,]便获得[#$]?(\d+)点护甲值')
_EN_WEAPON_SWING_HEAL = re.compile(r'whenever your hero attacks, restore [#$]?(\d+) health to it', re.I)
_EN_WEAPON_SWING_ARMOR = re.compile(r'whenever your hero attacks, gain [#$]?(\d+) armor', re.I)
_SPLASH = re.compile(r'对一个敌人造成[#$]?(\d+)点伤害[，,]并对所有其他敌人造成[#$]?(\d+)点伤害')
_TRANSFORM = re.compile(r'使一个随从变形成为(?:一个|一只)?(\d+)/(\d+)(?:并具有(嘲讽))?的(?:绵羊|青蛙)')
_SILENCE = re.compile(r'沉默一个(?:敌方)?随从(?:[，,]并对其造成[#$]?(\d+)点伤害)?')
_COMPOUND_DRAW = re.compile(r'(.+?)(?:[。.!；;，,]+并?|并)(抽(?:取)?[#$]?[一两二三四五六七八九十\d]+张牌)')
_SHIELD_EXCAVATE = re.compile(r'使一个(?:友方)?随从获得圣盾[。.!]发掘一个宝藏')
_EN_SHIELD_EXCAVATE = re.compile(r'give a(?: friendly)? minion divine shield[.!]\s*excavate a treasure', re.I)
_REINFORCE = re.compile(r'召唤一个(?:\{0\}|1/1)的?白银之手新兵')
_EN_REINFORCE = re.compile(r'summon a 1/1 silver hand recruit', re.I)
_GHOUL_POWER = re.compile(r'召唤一个([12])/1并具有冲锋的食尸鬼[。.!]它会在回合结束时死亡')
_GHOUL_POWER_EN = re.compile(r'summon a ([12])/1 ghoul with charge[.!] it dies at end of turn', re.I)
_SUMMON = re.compile(r'召唤(一个|一只|一名|两个|两只|两名|三个|三只|三名|[1-3](?:个|只|名))\s*(.*)')
_RESOURCE = re.compile(r'(?:发现|抽(?:取)?|获取|获得)[#$]?[一两二三四五六七八九十\d]+张|(?:将|把).{1,42}(?:置入|加入|放入|置于)你的手牌')
_ENGINE = re.compile(r'(?:每当|每回合|在.*?回合(?:开始|结束)时|在你.*?(?:之后|后))')
_EN_DRAW = re.compile(r'(?:draw|discover) (?:a|an|one|two|three|[1-4])\b', re.I)
_RESOURCE_COUNT = re.compile(r'(?:抽(?:取)?|发现|获取|获得|将|把)[#$]?([一两二三四五六七八九十0-9]+)张')
_RESOURCE_COUNT_EN = re.compile(r'(?:draw|discover|add) (a|an|one|two|three|four|five|\d+)\b', re.I)
_NUMBER_WORDS = dict(zip('一二三四五六七八九十', range(1, 11))) | {'两': 2}
_NUMBER_WORDS_EN = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5}
_COND = re.compile(r'随机|如果|若|每|交换|相邻|本回合|在你的|敌方英雄以外|抽到|获得法术伤害')
_COIN = re.compile(r'(?:在)?本回合(?:中)?[，,]?获得[（(]?([一两二1-9])[）)]?个法力水晶')
_REFRESH = re.compile(r'(?:(?:在)?本回合(?:中)?[，,]?)?复原[（(]?([一两二三四五1-9])[）)]?个法力水晶')
_DEFINED_SUMMON = re.compile(r'(?P<attack>\d+)/(?P<health>\d+)')
_RANDOM_DAMAGE_SUMMON = re.compile(r'(?:(吸血)[。.!])?造成[#$]?(\d+)点伤害[，,]随机分配到所有敌人身上'
                                   r'[。.!]召唤(?:一个|一名)法力值消耗为[（(]?(\d+)[）)]?的(?:随机)?随从')
_EN_RANDOM_DAMAGE_SUMMON = re.compile(r'(?:(lifesteal)[. ]+)?deal [#$]?(\d+) damage randomly split among all enemies'
                                      r'[. ]+summon (?:an?|one) (\d+)[- ]cost minion', re.I)
_CLEAN = re.compile(r'<[^>]+>|\[x\]', re.I)
_EN_DAMAGE = re.compile(r'deal [#$]?(\d+) damage(?: to (an enemy minion|a minion|the enemy hero|an enemy|a character))?', re.I)
# These clauses leave the first hit unconditional. Never strip arbitrary
# trailing text (random splits, replacement effects and discards matter).
_AFTER_HIT = re.compile(r'(?:。发掘一个宝藏|。消耗\d+份残骸，在你的回合结束时将本牌移回你的手牌|，并使其冻结)$')
_AFTER_HIT_EN = re.compile(r'(?:\. Excavate a treasure|\. Spend \d+ Corpses to return this to your hand at the end of your turn| and Freeze it)$', re.I)
_LIFE_TAP = {'HERO_07bp', 'CS2_056'}
_KEYWORDS = {'嘲讽': 'TAUNT', '圣盾': 'DIVINE_SHIELD', '突袭': 'RUSH', '冲锋': 'CHARGE',
             '连击': 'COMBO', '风怒': 'WINDFURY', '剧毒': 'POISONOUS', '吸血': 'LIFESTEAL',
             '战吼': 'BATTLECRY', '亡语': 'DEATHRATTLE', '潜行': 'STEALTH', '扰魔': 'ELUSIVE', '复生': 'REBORN'}
_AURAS = {'TIME_064': ('BATTLECRY', 'DEATHRATTLE'), 'BE_852': ('DEATHRATTLE',),
          'VAC_503': ('DEATHRATTLE',), 'VAC_507': ('CHEAP_SPELL',), 'VAC_436': ('DEATHRATTLE',)}
_BOARD_SPACE_ERRORS = {'REQ_NUM_MINION_SLOTS', 'REQ_MINION_SLOT', 'BOARD_FULL'}
_FRIENDLY_TARGET_ERRORS = {'REQ_MINION_TARGET', 'REQ_FRIENDLY_TARGET', 'REQ_TARGET_TO_PLAY', 'NOT_ENOUGH_TARGETS'}
_WEAPON_REQUIRED_ERRORS = {'REQ_WEAPON_EQUIPPED', 'REQ_WEAPON'}
_DEATH_STRIKE_IDS = {'RLK_024', 'CORE_RLK_024'}
_DOUBLE_DAMAGE_BODIES = {'TIME_060', 'CORE_TIME_060'}
_EDGE_DAMAGE = 3


def _nat(value):
    return value if type(value) is int and value >= 0 else None


def _number(row, printed, field):
    observed = _nat(row.get(field))
    return observed if observed is not None else _nat(printed.get(field))


@dataclass(frozen=True, slots=True)
class Effect:
    role: str = ''
    amount: int = 0
    scope: str = ''
    extra: int = 0
    summon_body: tuple | None = None
    draw: int = 0
    grants: tuple = ()
    heal: int = 0
    self_damage: int = 0
    summon_cost: int = 0
    lifesteal: bool = False


def _resource_count(text, english):
    match = _RESOURCE_COUNT.match(text) if text else _RESOURCE_COUNT_EN.match(english)
    if not match:
        return 1
    amount = match[1].lower()
    words = _NUMBER_WORDS if text else _NUMBER_WORDS_EN
    return min(HAND_LIMIT, int(amount) if amount.isdigit() else words.get(amount, 1))


@lru_cache(maxsize=2048)
def _effect(text, english):
    text = re.sub(r'\s+', '', _CLEAN.sub('', text)).removeprefix('英雄技能').lstrip('：:').rstrip('。.!')
    english = re.sub(r'^hero power\b\s*:?\s*', '', _CLEAN.sub('', english).strip().rstrip('.!'), flags=re.I)
    if _SHIELD_EXCAVATE.fullmatch(text) or not text and _EN_SHIELD_EXCAVATE.fullmatch(english):
        return Effect('shield_excavate', 1, 'friendly')
    if _REINFORCE.fullmatch(text) or not text and _EN_REINFORCE.fullmatch(english):
        return Effect('summon', 1, 'silver_hand_recruit', summon_body=(1, 1))
    ghoul_power = _GHOUL_POWER.fullmatch(text) if text else _GHOUL_POWER_EN.fullmatch(english)
    if ghoul_power:
        return Effect('summon', 1, 'temporary_ghoul', summon_body=(int(ghoul_power[1]), 1), grants=('CHARGE',))
    random_summon = _RANDOM_DAMAGE_SUMMON.fullmatch(text) if text else _EN_RANDOM_DAMAGE_SUMMON.fullmatch(english)
    if random_summon:
        lifesteal, amount, cost = random_summon.groups()
        if 1 <= int(amount) <= 8 and 1 <= int(cost) <= 10:
            return Effect('random_damage', int(amount), 'all_enemies', summon_cost=int(cost), lifesteal=bool(lifesteal))
    combined = _DESTROY_HEAL.fullmatch(text) if text else _EN_DESTROY_HEAL.fullmatch(english)
    if combined:
        return Effect('destroy', scope='minion', heal=int(combined[1]))
    painful_draw = _DRAW_SELF_DAMAGE.fullmatch(text) if text else _EN_DRAW_SELF_DAMAGE.fullmatch(english)
    if painful_draw:
        count = _resource_count(painful_draw[1], '') if text else _resource_count('', painful_draw[1])
        return Effect('resource', count, 'deck', self_damage=int(painful_draw[2]))
    healed_buff = _RESTORED_SELF_BUFF.fullmatch(text) if text else _EN_RESTORED_SELF_BUFF.fullmatch(english)
    if healed_buff:
        return Effect('healed_buff', int(healed_buff[1]), extra=int(healed_buff[2]))
    heal = _RESTORE_HEALTH.fullmatch(text) if text else _EN_RESTORE_HEALTH.fullmatch(english)
    if heal:
        return Effect('heal', int(heal[1]), 'own_hero' if text.startswith('为你的英雄') or
                      english.lower().endswith('to your hero') else 'friendly_character')
    if match := _COMPOUND_DRAW.fullmatch(text):
        primary = _effect(match[1], '')
        if primary.role in {'damage', 'destroy', 'buff', 'summon', 'splash', 'silence', 'transform'}:
            return replace(primary, draw=_resource_count(match[2], ''))
    if match := _COIN.fullmatch(text):
        amount = {'一': '1', '两': '2', '二': '2'}.get(match[1], match[1])
        return Effect('coin', int(amount))
    if match := _REFRESH.fullmatch(text):
        amount = _NUMBER_WORDS.get(match[1], 0)
        return Effect('refresh', amount or int(match[1]))
    attack_buff = _TEMP_ATTACK.fullmatch(text) if text else _TEMP_ATTACK_EN.fullmatch(english)
    if attack_buff:
        scope = 'friendly_character' if attack_buff[1].lower() in {'一个友方角色', 'a friendly character'} else 'own_hero'
        return Effect('buff', int(attack_buff[2]), scope, grants=('temporary_attack',))
    if match := _TEMP_SHIFT.fullmatch(text):
        return Effect('buff', int(match[1]), 'own_hero', grants=('temporary_attack',), heal=int(match[2] or 0))
    if match := _EQUIP.fullmatch(text):
        return Effect('equip', int(match[1]), extra=int(match[2]))
    if match := _WEAPON_BUFF.fullmatch(text):
        return Effect('buff', int(match[1]), 'weapon', int(match[2] or 0))
    area_lifesteal = text.startswith('吸血。') or text.startswith('吸血.')
    area_text = _RANK_REMINDER.sub('', text).rstrip('。.!')
    area_text = re.sub(r'^(?:(?:吸血|双生法术)[。.!]*)+', '', area_text)
    overload = _OVERLOAD.search(area_text)
    if overload:
        area_text = area_text[:overload.start()].rstrip('。.!')
    if match := _AREA_DAMAGE.fullmatch(area_text):
        return Effect('damage', int(match[2].lstrip('#$')), _AREA_CN[match[1]], int(overload[1]) if overload else 0,
                      lifesteal=area_lifesteal)
    if match := _AREA_DESTROY.fullmatch(area_text):
        return Effect('destroy', scope=_AREA_CN[match[1]], extra=int(overload[1]) if overload else 0)
    area_en = re.sub(r'^lifesteal[.!]\s*', '', english, flags=re.I)
    if not text and (match := _AREA_EN_DAMAGE.fullmatch(area_en)):
        return Effect('damage', int(match[1].lstrip('#$')), _AREA_EN[match[2].lower()], lifesteal=area_en != english)
    if not text and (match := _AREA_EN_DESTROY.fullmatch(english)):
        return Effect('destroy', scope=_AREA_EN[match[1].lower()])
    if match := _SPLASH.fullmatch(text):
        return Effect('splash', int(match[1]), 'enemy', int(match[2]))
    if match := _TRANSFORM.fullmatch(text):
        return Effect('transform', int(match[1]), 'minion', int(match[2]), grants=('taunt',) if match[3] else ())
    if match := _SILENCE.fullmatch(text):
        return Effect('silence', int(match[1] or 0), 'minion')
    text = _AFTER_HIT.sub('', _RANK_REMINDER.sub('', text)).rstrip('。.!')
    english = _AFTER_HIT_EN.sub('', english)
    if _DAMAGE.fullmatch(area_text) and overload and not area_lifesteal:
        text = area_text
    if text and not _COND.search(text):
        if match := _DAMAGE.fullmatch(text):
            target = match[1] or ''
            if '所有' not in target:
                scope = 'minion' if '随从' in target else 'face' if '英雄' in target else 'enemy'
                return Effect('damage', int(match[2].lstrip('#$')), scope, extra=int(overload[1]) if overload else 0)
        if _DESTROY.fullmatch(text):
            return Effect('destroy', scope='minion')
        if match := _BOARD_BUFF.fullmatch(text):
            return Effect('buff', int(match[1]), 'friendly', int(match[2]))
        if match := _STAT_BUFF.fullmatch(text):
            scope = 'friendly' if match[1].startswith('一个') else 'friendly_board'
            return Effect('buff', int(match[3]), scope, int(match[4] or 0), grants=('taunt',) if match[2] else ())
        if (match := _SUMMON.fullmatch(text)) and not re.search(r'敌方|对手|从(?:你的|手牌|牌库|墓地)|直到', match[2]):
            count = {'一': 1, '两': 2, '三': 3}.get(match[1][0], 0)
            if not count:
                count = int(match[1][0])
            size = _DEFINED_SUMMON.search(match[2])
            lead = match[2].split('亡语', 1)[0].split('战吼', 1)[0]
            grants = tuple(key for word, key in _KEYWORDS.items()
                           if key in {'TAUNT', 'DIVINE_SHIELD', 'RUSH', 'CHARGE', 'LIFESTEAL', 'REBORN', 'POISONOUS'}
                           and word in lead)
            return Effect('summon', count, 'taunt' if 'TAUNT' in grants else '',
                          summon_body=tuple(map(int, size.groups())) if size else None, grants=grants)
    if not text and (match := _EN_DAMAGE.fullmatch(english)):
        target = match[2] or ''
        scope = 'minion' if 'minion' in target else 'face' if 'hero' in target else 'enemy'
        return Effect('damage', int(match[1]), scope)
    if (_RESOURCE.match(text) or (not text and _EN_DRAW.match(english))) and not _COND.search(text):
        return Effect('resource', _resource_count(text, english), 'deck' if text.startswith('抽') or english.lower().startswith('draw ') else '')
    return Effect()


def _trigger_text(card, trigger):
    text = _CLEAN.sub('', card.get('text') or '').strip()
    english = _CLEAN.sub('', card.get('text_en') or '').strip()
    chinese = {'battlecry': '战吼', 'deathrattle': '亡语', 'combo': '连击'}[trigger]
    pattern = rf'(?:^|[。！.!\n])\s*{chinese}\s*[：:]\s*([^。！\n]*)'
    found = re.search(pattern, text)
    alternate = re.search(rf'(?:^|[.!\n])\s*{trigger}\s*:\s*([^.!\n]*)', english, re.I)
    return (found[1].strip() if found else '', alternate[1].strip() if alternate else '')


_BURSTS = {'lowest', 'scatter', 'missiles', 'corpse_hits'}
_REPEATS = {'两': 2, '二': 2, '三': 3, '四': 4, '五': 5}


def _burst_effect(card):
    """Only immediate, non-targeted hits. Keep conditional and delayed text out."""
    key = (card.get('id') or '').removeprefix('CORE_')
    if key == 'WW_044t':
        amount = re.search(r'最低的敌人造成[$#]?(\d+)点伤害', card.get('text') or '')
        return Effect('lowest', int(amount[1]) if amount else 4, extra=1)
    if key == 'RLK_505':
        return Effect('corpse_hits', 2)
    if key == 'WW_405':
        return Effect('lowest', 1, extra=6)
    if key == 'CS3_022':
        return Effect('armed_hit', 2, 'enemy')
    if key == 'WW_001t7':
        return Effect('return_enemy', scope='minion')
    if key in {'VAC_323', 'VAC_323t', 'VAC_323t2'}:
        return Effect('damage', 1, 'enemy_characters')
    if key == 'TIME_712':
        return Effect('destroy', scope='minion')
    if key == 'WW_331t':
        return Effect('damage', 0, 'enemy')
    text = re.sub(r'\s+', '', _CLEAN.sub('', card.get('text') or '')).strip('。.!')
    if card.get('type') == 'MINION':
        battlecry = re.fullmatch(r'(?:(?:吸血|复生|回溯|突袭|圣盾)[。.!])*战吼(?:，亡语)?[：:](.+)', text)
        if not battlecry:
            return None
        text = battlecry[1]
    elif not key or card.get('type') != 'SPELL':
        return None
    if match := re.fullmatch(r'造成[$#]?(\d+)点伤害，随机分配到所有敌(?:人|方角色)身上', text):
        return Effect('missiles', 1, extra=int(match[1]))
    match = re.fullmatch(r'(对生命值最低的敌人|随机对一个敌人|对一个随机敌人)造成[$#]?(\d+)点伤害'
                         r'(?:(?:，触发)?([两二三四五2-5])次)?(?:。过载：（1）)?', text)
    if match:
        count = _REPEATS.get(match[3], int(match[3]) if match[3] and match[3].isdigit() else 1)
        return Effect('lowest' if '最低' in match[1] else 'scatter', int(match[2]), extra=count)


def visible_card_effect(card):
    """Identify printed unconditional spells and battlecries that can be simulated."""
    if burst := _burst_effect(card):
        return burst
    if card.get('id') in _DEATH_STRIKE_IDS:
        text = re.sub(r'^\s*吸血[。.!]?\s*', '', _CLEAN.sub('', card.get('text') or ''))
        english = re.sub(r'^\s*lifesteal[. ]*', '', _CLEAN.sub('', card.get('text_en') or ''), flags=re.I)
        effect = _effect(text, english)
        if effect.role == 'damage' and effect.scope == 'minion':
            return replace(effect, lifesteal=True)
    if card.get('id') == 'END_004':
        return Effect('resource', 2, 'deck')
    if card.get('id') == 'DEEP_999t3':
        return Effect('discover_summon', 1, 'elemental')
    if card.get('id') == 'VAC_445':
        return Effect('summon_attack', 5, 'night_ghouls', summon_body=(1, 1))
    if exact := immediate_effect_text(card.get('id')):
        return _effect(*exact)
    if card.get('type') == 'MINION':
        return _effect(*_trigger_text(card, 'battlecry'))
    return _effect(card.get('text') or '', card.get('text_en') or '')


def _traits(card):
    printed = set(card.get('mechanics') or ()) | set(card.get('tags') or ())
    if '攻击错误的敌人' in (card.get('text') or '') or 'wrong enemy' in (card.get('text_en') or '').lower():
        printed.add('MISDIRECT')
    if '消耗' in (card.get('text') or '') and '残骸' in (card.get('text') or ''):
        printed.add('SPENDS_CORPSES')
    for prefix in re.split(r'[。！、，：:\s]+', _CLEAN.sub('', card.get('text') or '').strip()):
        if prefix not in _KEYWORDS:
            break
        printed.add(_KEYWORDS[prefix])
    return frozenset(printed)


_MINION_KEYWORD_VALUE = {'TAUNT': (1.8, '嘲讽护场'), 'DIVINE_SHIELD': (2.2, '圣盾保留身材'),
                        'RUSH': (1.3, '突袭抢回节奏'), 'CHARGE': (2.0, '冲锋立即施压'),
                        'REBORN': (1.7, '复生保留场面'), 'ELUSIVE': (.9, '扰魔降低被解风险'),
                        'LIFESTEAL': (.9, '吸血回复'), 'POISONOUS': (1.25, '剧毒交换'),
                        'WINDFURY': (1.2, '风怒提高输出'), 'STEALTH': (.75, '潜行保留输出')}


def _body_value(attack, health):
    return 1.25 + 1.05 * attack + .64 * health + .11 * attack * min(7, health)


def _standing_value(unit, enemy_count):
    if unit.attack is None or unit.health is None:
        return 1.5
    crowded = enemy_count >= 4 and 'divine_shield' not in unit.tags
    return _body_value(unit.attack, unit.health) - (.3 * max(0, 4 - unit.health) if crowded else 0)


def _minion_bonus(card, traits):
    effects = [(_MINION_KEYWORD_VALUE[tag]) for tag in _MINION_KEYWORD_VALUE if tag in traits]
    battlecry = visible_card_effect(card)
    death_text = _trigger_text(card, 'deathrattle')
    deathrattle = _effect(*death_text)
    text = card.get('text') or ''
    if battlecry.role == 'resource' or deathrattle.role == 'resource':
        effects.append((2.2 if battlecry.role == 'resource' else 1.5, '附带补牌'))
    elif battlecry.role == 'summon' or deathrattle.role == 'summon':
        effects.append((1.45 * max(battlecry.amount, deathrattle.amount), '额外召唤'))
    elif battlecry.role in {'damage', 'destroy', 'buff'} and battlecry.scope not in AREA_SCOPES:
        effects.append((1.55 + .28 * min(5, battlecry.amount), '带有战吼收益'))
    elif re.match(r'随机召唤(?:一|两|二|三|[1-3])', death_text[0]):
        effects.append((1.45, '亡语可以补充站场'))
    if _ENGINE.search(text) and _RESOURCE.search(text):
        effects.append((2.3, '持续补牌'))
    return min(8.0, sum(value for value, _ in effects)), tuple(reason for _, reason in effects)


def minion_quality(card):
    """Estimate printed durable pressure for a minion before situational adjustments."""
    return _body_value(_nat(card.get('attack')) or 0, _nat(card.get('health')) or 0) + _minion_bonus(card, _traits(card))[0]


@dataclass(frozen=True, slots=True)
class Weapon:
    card_id: str | None
    name: str
    attack: int
    durability: int
    tags: frozenset
    opaque: bool = False
    minion_costs_attack: bool = False
    swing_heal: int = 0
    swing_armor: int = 0
    remaining_known: bool = True


def _weapon(row, card, *, equipped=False):
    attack = _number(row, card, 'attack')
    durability = (_nat(row.get('durability')) if row.get('durability') is not None else _nat(row.get('health')))
    remaining_known = durability is not None or not equipped
    if durability is None:
        durability = _nat(card.get('durability')) or _nat(card.get('health'))
    if attack is None or not durability:
        return None
    keywords = {'WINDFURY', 'MEGA_WINDFURY', 'LIFESTEAL', 'POISONOUS'}
    printed = _traits(card)
    tags = frozenset(name.lower() for name in keywords if row.get(name.lower(), name in printed) is True)
    text = re.sub(r'\s+', '', _CLEAN.sub('', card.get('text') or '')).strip('。.!')
    english = _CLEAN.sub('', card.get('text_en') or '').strip(' .!')
    uncomplicated = (re.fullmatch(r'(?:[，,。.!]*(?:风怒|超级风怒|吸血|剧毒|过载[：:][（(]?\d+[）)]?))*', text)
                     if text or not english else re.fullmatch(
                         r'(?:(?:[, .!]*)(?:windfury|mega windfury|lifesteal|poisonous|overload\s*:\s*\(?\d+\)?))*',
                         english, re.I))
    preserves = text == '攻击随从不会消耗耐久度，改为降低1点攻击力'
    healing = _WEAPON_SWING_HEAL.fullmatch(text) if text else _EN_WEAPON_SWING_HEAL.fullmatch(english)
    armor = _WEAPON_SWING_ARMOR.fullmatch(text) if text else _EN_WEAPON_SWING_ARMOR.fullmatch(english)
    return Weapon(row.get('card_id') or card.get('id'), card.get('name') or '武器', attack, durability,
                  tags, opaque=not card or not (uncomplicated or preserves or healing or armor), minion_costs_attack=preserves,
                  swing_heal=int(healing[1]) if healing else 0, swing_armor=int(armor[1]) if armor else 0,
                  remaining_known=remaining_known)


@dataclass(frozen=True, slots=True)
class Unit:
    entity: object
    card_id: str | None
    name: str
    attack: int | None
    health: int | None
    armor: int
    tags: frozenset
    attacks: int = 0
    targets: tuple | None = None
    rush_only: bool | None = None
    engine: float = 0.0
    hero: bool = False
    max_health: int | None = None
    engine_reason: str = ''
    engine_kind: str = ''
    printed_attack: int | None = None
    printed_health: int | None = None
    attacks_used: int | None = None
    attack_permitted: bool = False
    weapon: Weapon | None = None
    temporary_attack: int = 0
    spell_power: int = 0


def _unit(row, catalog, hero_name=None, *, board=(), hand_count=None, mana=None, weapon=None):
    card = catalog.get(row.get('card_id'), {})
    fields = ('taunt', 'divine_shield', 'stealth', 'frozen', 'immune', 'elusive', 'poisonous', 'lifesteal', 'windfury',
              'mega_windfury', 'reborn', 'cant_be_attacked', 'cant_attack', 'dormant', 'silenced')
    printed = _traits(card)
    tags = frozenset(field for field in fields if row.get(field, False) is True)
    if 'silenced' not in tags:
        tags |= printed.intersection({'BATTLECRY', 'DEATHRATTLE', 'RUSH'})
        if 'TITAN' in printed or row.get('titan') is True:
            tags |= {'titan'}
        text = _CLEAN.sub('', card.get('text') or '').strip()
        if 'CANT_ATTACK' in printed or re.search(r'(?:^|[。.!])\s*(?:无法|不能)攻击(?=[。.!]|$)', text):
            tags |= {'printed_cant_attack'}
        if re.search(r'(?:无法|不能)攻击(?:敌方)?英雄', text):
            tags |= {'cant_attack_heroes'}
        if 'MISDIRECT' in printed:
            tags |= {'misdirect'}
    profile = threat_profile(card, minion=row, board=board, catalog=catalog, hand_count=hand_count, mana=mana)
    if row.get('cant_attack') is True or row.get('can_attack') is not True:
        attacks = 0
    else:
        attacks = min(4 if hero_name or 'mega_windfury' in tags else 2,
                      1 if row.get('attacks_remaining') is None else _nat(row['attacks_remaining']) or 0)
    if weapon:
        tags |= weapon.tags
        if weapon.opaque:
            attacks = min(1, attacks)
        elif not weapon.minion_costs_attack:
            attacks = min(weapon.durability, attacks)
    targets = tuple(row['legal_targets']) if row.get('legal_targets') is not None else None
    return Unit(row.get('entity_id'), row.get('card_id'), hero_name or card.get('name') or '未识别随从',
                _nat(row.get('attack')), _nat(row.get('health')), _nat(row.get('armor')) or 0, tags,
                attacks, targets, row.get('rush_only'), profile.value, hero_name is not None, _nat(row.get('max_health')),
                profile.reason, profile.kind, _nat(card.get('attack')), _nat(card.get('health')),
                _nat(row.get('attacks_used')), row.get('attack_permitted') is True, weapon,
                spell_power=_nat(row.get('spell_power')) or 0)


@dataclass(frozen=True, slots=True)
class Option:
    index: int | tuple
    entity: object
    card_id: str | None
    name: str
    kind: str
    cost: int
    attack: int
    health: int
    traits: frozenset
    effect: Effect
    usable: bool
    targets: tuple | None
    quality_bonus: float = 0.0
    quality_reasons: tuple = ()
    generated: tuple = ()
    generated_count: int = 0
    abilities: tuple = ()
    origin: str | None = None
    death_discount: bool = False
    next_cost: int | None = None
    weapon: Weapon | None = None
    weapon_overload: int = 0
    play_error: str = ''
    uses: int | None = None


def _card_option(row, index, catalog, seen=()):
    card_id = row.get('card_id')
    if not card_id or card_id not in catalog:
        return None
    card = catalog[card_id]
    cost = _number(row, card, 'cost')
    if cost is None or cost > 30:
        return None
    kind = row.get('card_type') or row.get('type') or card.get('type')
    traits = _traits(card)
    effect = visible_card_effect(card) if kind in {'SPELL', 'MINION'} else Effect()
    generated = generated_cards(card_id, catalog) if kind in {'SPELL', 'MINION'} and card_id not in seen else ()
    if not (kind in {'MINION', 'WEAPON', 'LOCATION'} or kind == 'SPELL' and (effect.role or generated)):
        return None
    uses = None
    if kind == 'LOCATION':
        # Printed health is the charge count, while the weapon durability column is often zero.
        uses = _nat(row.get('durability'))
        if uses is None:
            uses = _number(row, card, 'health') or _nat(card.get('durability')) or None
        if uses == 0:
            return None
    templates = tuple(_card_option({'card_id': token}, (*index, ordinal) if isinstance(index, tuple) else (index, ordinal),
                                   catalog, (*seen, card_id)) if len(seen) < 2 else None
                      for ordinal, token in enumerate(generated[:HAND_LIMIT]))
    quality_bonus, reasons = _minion_bonus(card, traits) if kind == 'MINION' else (0.0, ())
    error = str(row.get('play_error') or '').upper()
    usable = (row.get('legal') is True or row.get('legal') is None and not error
              or error in {'REQ_ENOUGH_MANA', 'NOT_ENOUGH_MANA'}
              or error in _BOARD_SPACE_ERRORS and (kind in {'MINION', 'LOCATION'} or effect.role in {'summon', 'summon_attack'})
              or error in _FRIENDLY_TARGET_ERRORS and kind == 'SPELL' and effect.role in {'buff', 'shield_excavate'}
              and effect.scope in {'friendly', 'friendly_character'}
              or error in _WEAPON_REQUIRED_ERRORS and effect.scope == 'weapon'
              or error in _FRIENDLY_TARGET_ERRORS and card_id in _DEATH_STRIKE_IDS and effect.lifesteal)
    discount = (card_id == 'END_004' and _nat(row.get('cost')) is not None
                and (row.get('legal') is True or error in {'REQ_ENOUGH_MANA', 'NOT_ENOUGH_MANA'}))
    targets = tuple(row['legal_targets']) if row.get('legal_targets') is not None else None
    if card_id in _DEATH_STRIKE_IDS and error in _FRIENDLY_TARGET_ERRORS and row.get('legal') is not True:
        targets = ()
    return Option(index, row.get('entity_id'), card_id, card.get('name') or card_id, kind, cost,
                  _number(row, card, 'attack') or 0, _number(row, card, 'health') or 0, traits, effect, usable,
                  targets,
                  quality_bonus, reasons, templates, len(templates), effect_choices(card_id) if kind == 'MINION' else (),
                  row.get('origin'), discount, max(cost, _nat(card.get('cost')) or 7) if card_id == 'END_004' else None,
                  _weapon(row, card) if kind == 'WEAPON' else None,
                  int(overload[1]) if kind == 'WEAPON' and (overload := _OVERLOAD.search((card.get('text') or '').rstrip('。.!'))) else 0,
                  error, uses)


def _options(rows, hero_power, catalog):
    for index, row in enumerate(rows):
        if option := _card_option(row, index, catalog):
            yield option
    if hero_power:
        card_id = hero_power.get('card_id')
        card = catalog.get(card_id, {})
        cost = _number(hero_power, card, 'cost')
        if cost is not None:
            effect = _effect(card.get('text') or '', card.get('text_en') or '')
            ready = hero_power.get('ready') is True
            yield Option(len(rows), hero_power.get('entity_id'), card_id, card.get('name') or '英雄技能', 'POWER',
                         cost, 0, 0, frozenset(), effect, ready,
                         tuple(hero_power['legal_targets']) if hero_power.get('legal_targets') is not None else None,
                         play_error=str(hero_power.get('play_error') or '').upper())


def _action(kind, label, reason, *, card_id=None, source=None, target=None, mana=None):
    action = {'kind': kind, 'label': label, 'reason': reason}
    if card_id is not None:
        action['card_id'] = card_id
    if source is not None:
        action['source_entity_id'] = source
    if target is not None and not isinstance(target, tuple):
        action['target_id'] = target
    if mana is not None:
        action['mana'] = mana
    return action


def _damageable(unit):
    return not unit.tags.intersection({'immune', 'stealth', 'cant_be_attacked', 'dormant'})


def _damage_multiplier(unit):
    return 2 if unit.card_id in _DOUBLE_DAMAGE_BODIES and 'silenced' not in unit.tags else 1


def _hurt(unit, damage, *, poison=False):
    if 'immune' in unit.tags:
        return unit
    if not damage:
        return unit
    if 'divine_shield' in unit.tags:
        return replace(unit, tags=unit.tags - {'divine_shield'})
    if unit.health is None:
        return unit
    if poison and not unit.hero:
        return replace(unit, health=0)
    damage *= _damage_multiplier(unit)
    return replace(unit, armor=max(0, unit.armor - damage), health=max(0, unit.health - max(0, damage - unit.armor)))


def _reborn(original, updated):
    if updated.health == 0 and 'reborn' in original.tags:
        return replace(updated, health=1, tags=updated.tags - {'reborn', 'divine_shield'}, attacks=0)
    return updated


def _remaining(board, updated):
    return tuple(updated if unit.entity == updated.entity else unit for unit in board
                 if unit.entity != updated.entity or updated.health != 0)


def _effective_health(hero):
    return hero.health + hero.armor if hero.health is not None else None


def _field_attack(board):
    total = 0
    for unit in board:
        if 'dormant' in unit.tags or unit.health == 0:
            continue
        if unit.attack is None:
            return None
        total += unit.attack
    return total


def _enemy_value(unit):
    attack = unit.attack or 0
    if 'frozen' in unit.tags:
        attack = 0
    elif 'windfury' in unit.tags:
        attack *= 1.8
    utility = attack + unit.engine + min(1.65, (unit.health or 0) * 0.33)
    utility += 1.35 if 'taunt' in unit.tags else 0
    utility += 1.0 if 'poisonous' in unit.tags else 0
    utility += 0.9 if 'lifesteal' in unit.tags else 0
    if 'DEATHRATTLE' in unit.tags or 'reborn' in unit.tags:
        utility -= 1.3
    return max(0.0, utility)


def _key_enemy(unit):
    return unit.engine >= 3.0 and bool(unit.engine_reason)


def _stop_engine(unit):
    if not _key_enemy(unit):
        return ''
    benefit = f'持续补牌约 {CARD_VALUE:g} 点等效收益。' if unit.engine_kind in {'draw', 'resource'} else ''
    return '优先处理关键随从。' + unit.engine_reason + benefit


def _incoming_field_attack(board, own):
    block = sum(unit.health or 0 for unit in own if 'taunt' in unit.tags and _damageable(unit))
    attack = _field_attack(unit for unit in board if 'frozen' not in unit.tags)
    return max(0, attack - block) if attack is not None else None


def _threat(board, own, hero):
    health = _effective_health(hero)
    attack = _incoming_field_attack(board, own)
    return health is not None and attack is not None and attack >= health > 0


def _outmatched(own, enemy):
    active = tuple(unit for unit in own if unit.health != 0 and not unit.tags.intersection({'frozen', 'dormant'}))
    their_attack = _field_attack(unit for unit in enemy if 'frozen' not in unit.tags)
    our_attack = _field_attack(active)
    if their_attack is None or our_attack is None:
        return False
    durable = sum(unit.health is not None and (unit.health >= 3 or 'divine_shield' in unit.tags) for unit in active)
    return their_attack >= max(3, our_attack + 2) and (durable < 2 or their_attack >= our_attack + 4)


def _removed_value(unit):
    return 1.25 + .95 * min(11, _enemy_value(unit)) + .60 * min(6, unit.engine)


def _removal_prevention(line, hero, enemies_after, allies_after, hero_after):
    before = _incoming_field_attack(line.enemy, line.own)
    after = _incoming_field_attack(enemies_after, allies_after)
    health, remaining = _effective_health(hero), _effective_health(hero_after)
    if before is None or after is None or health is None or remaining is None:
        return 0.0
    prevented = max(0, before - after)
    if not prevented or before < health - 3:
        return 0.0
    if before >= health > 0 and after < remaining:
        return 5.8 + min(3.0, .42 * prevented)
    return min(3.2, .65 * prevented)


def _heal_removal(hero, amount, own, before_enemy, after_enemy):
    if not amount or hero.health is None or hero.max_health is None or hero.health <= 0:
        return hero, 0, 0.0, False
    restored = min(amount, max(0, hero.max_health - hero.health))
    if not restored:
        return hero, 0, 0.0, False
    health = _effective_health(hero)
    before = _incoming_field_attack(before_enemy, own)
    after = _incoming_field_attack(after_enemy, own)
    serious = before is not None and after is not None and 0 < health <= before + 3 and after < before
    value = restored * (1.45 if health <= 10 else .8)
    if serious:
        value += min(7, 2.5 + .55 * (before - after + restored))
    return replace(hero, health=hero.health + restored), restored, value, serious


def _restore(unit, amount):
    if unit.health is None or unit.max_health is None or not unit.health or amount <= 0:
        return unit, 0
    health = min(unit.max_health, unit.health + amount)
    if health <= unit.health:
        return unit, 0
    return replace(unit, health=health), health - unit.health


def _healing_converted(board):
    return any(unit.card_id in {'EX1_591', 'CORE_EX1_591', 'TRL_502'} and unit.health != 0
               and not unit.tags.intersection({'silenced', 'dormant'}) for unit in board)


@dataclass(frozen=True, slots=True)
class FieldChange:
    survivors: tuple
    removed: tuple
    shields: int
    health_lost: int
    reborn_used: int


def _sweep(board, effect, *, exclude=None):
    survivors, removed = [], []
    shields = health_lost = reborn_used = 0
    for unit in board:
        hit = unit
        if (exclude is None or unit.entity != exclude) and not unit.tags.intersection({'immune', 'dormant'}):
            if effect.role == 'destroy':
                # Public minions may lack usable printed health after a reconnect.
                hit = _reborn(unit, replace(unit, health=0))
            elif effect.role == 'damage':
                hit = _reborn(unit, _hurt(unit, effect.amount))
        if hit.health == 0 and unit.health != 0:
            removed.append(unit)
        elif hit.health != 0:
            survivors.append(hit)
            if unit.health is not None and hit.health is not None:
                health_lost += max(0, unit.health - hit.health)
            shields += 'divine_shield' in unit.tags and 'divine_shield' not in hit.tags
            reborn_used += 'reborn' in unit.tags and 'reborn' not in hit.tags
    return FieldChange(tuple(survivors), tuple(removed), shields, health_lost, reborn_used)


def _area_changes(own, enemy, own_hero, enemy_hero, effect, *, source=None):
    ally = (_sweep(own, effect, exclude=source) if effect.scope in {'all_board', 'all_characters'}
            else FieldChange(own, (), 0, 0, 0))
    foe = _sweep(enemy, effect)
    if effect.scope in {'enemy_characters', 'all_characters'}:
        enemy_hero = _hurt(enemy_hero, effect.amount)
    if effect.scope == 'all_characters':
        own_hero = _hurt(own_hero, effect.amount)
    return ally, foe, own_hero, enemy_hero


def _pending_fissure_hits(position):
    return sum(row.get('card_id') == 'DEEP_013' and row.get('caster') == 'opponent' and row.get('base_damage') == 2
               for row in position.get('pending_aoe') or ())


def _after_fissures(board, hits):
    effect = Effect('damage', 2, 'all_board')
    for _ in range(hits):
        board = _sweep(board, effect).survivors
    return board


def _fissure_loss(board, survivors, initial_ids, enemy):
    # Only newly committed bodies can be held in hand. Current attacks and
    # Deathrattle can still make a short-lived body useful before the wipe.
    remaining = {unit.entity: unit for unit in survivors}
    loss = 0.0
    for unit in board:
        if unit.entity in initial_ids:
            continue
        survivor = remaining.get(unit.entity)
        if survivor is None:
            body = _standing_value(unit, len(enemy))
            discount = .54 if 'DEATHRATTLE' in unit.tags else 1.0
            immediate = min(3.4, .75 * unit.attack) if unit.attacks and unit.attack else 0.0
            loss += max(0.0, (body + 2.8) * discount - immediate)
        elif survivor.health is not None and unit.health is not None:
            loss += .42 * max(0, unit.health - survivor.health)
            if 'divine_shield' in unit.tags and 'divine_shield' not in survivor.tags:
                loss += 1.2
    return loss


def aoe_impact(position, cards, effect):
    """Summarize one observable area effect for both current moves and choice scoring."""
    if effect.scope not in AREA_SCOPES:
        return None
    catalog = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards}
    own = tuple(_unit(row, catalog) for row in position.get('own_board') or ())
    enemy = tuple(_unit(row, catalog) for row in position.get('opponent_board') or ())
    own_hero = _unit(position.get('own_hero') or {}, catalog, '我方英雄')
    enemy_hero = _unit(position.get('opponent_hero') or {}, catalog, '敌方英雄')
    ally, foe, own_after, enemy_after = _area_changes(own, enemy, own_hero, enemy_hero, effect)
    return {'enemy_removed': len(foe.removed), 'own_removed': len(ally.removed),
            'enemy_attack_removed': sum(unit.attack or 0 for unit in foe.removed),
            'own_attack_removed': sum(unit.attack or 0 for unit in ally.removed),
            'enemy_shields': foe.shields, 'own_shields': ally.shields,
            'enemy_hero_damage': (_effective_health(enemy_hero) or 0) - (_effective_health(enemy_after) or 0),
            'own_hero_damage': (_effective_health(own_hero) or 0) - (_effective_health(own_after) or 0),
            'enemy_hero_lethal': enemy_after.health == 0,
            'own_hero_lethal': own_after.health == 0}


@dataclass(frozen=True, slots=True)
class Line:
    mana: int
    hand: tuple
    own: tuple
    enemy: tuple
    enemy_hero: Unit
    actions: tuple = ()
    score: float = 0.0
    played: int = 0
    used_power: bool = False
    cleared_taunts: frozenset = frozenset()
    resources: int = 0
    own_hero: Unit | None = None
    overload: int = 0
    hand_count: int = 0
    random_pending: bool = False
    estimated_own_attack: float = 0.0
    estimated_enemy_reduction: float = 0.0
    estimated_hero_damage: float = 0.0
    estimated_healing: float = 0.0
    deck_count: int | None = None
    mana_cap: int | None = None
    setup_attacks: int = 0
    pending_death_discount: bool = False
    required_clears: frozenset = frozenset()
    healed_this_turn: bool = False
    heal_pending: bool = False
    heal_setup_unfulfilled: bool = False
    opponent_secret_count: int = 0
    excavate_tier: int | None = None
    excavate_max_tier: int | None = None
    pending_fissure_hits: int = 0
    unresolved_enemy_death: bool = False
    ghoul_conditions_known: bool = True
    locations: tuple = ()
    unresolved_friendly_death: bool = False
    forecasting: bool = False
    corpses: int | None = None
    unmapped_playable_cost: int | None = None


@dataclass(frozen=True, slots=True)
class AbilityResult:
    own: tuple
    enemy: tuple
    own_hero: Unit
    enemy_hero: Unit
    value: float
    reason: str
    target: Unit | None = None
    random_pending: bool = False
    estimated_own_attack: float = 0.0
    estimated_enemy_reduction: float = 0.0
    estimated_hero_damage: float = 0.0
    estimated_healing: float = 0.0
    projected_damage: float = 0.0


@lru_cache(maxsize=256)
def _missile_odds(amount, thresholds, absorbed, recovery_cap):
    hits = {(0,) * len(thresholds): 1.0}
    for _ in range(amount):
        advanced = {}
        for state, probability in hits.items():
            live = [index for index, threshold in enumerate(thresholds) if state[index] < threshold]
            if not live or state[0] >= thresholds[0]:
                advanced[state] = advanced.get(state, 0.0) + probability
                continue
            weight = probability / len(live)
            for index in live:
                next_state = (*state[:index], state[index] + 1, *state[index + 1:])
                advanced[next_state] = advanced.get(next_state, 0.0) + weight
        hits = advanced
    hero_damage = total_damage = recovery = clear = 0.0
    deaths = [0.0] * len(thresholds)
    for state, weight in hits.items():
        hero_damage += max(0, state[0] - absorbed[0]) * weight
        killed = tuple(count >= threshold for count, threshold in zip(state, thresholds))
        for index, result in enumerate(killed):
            if result:
                deaths[index] += weight
        if all(killed[1:]):
            clear += weight
        landed = sum(max(0, count - blocked) for count, blocked in zip(state, absorbed))
        total_damage += landed * weight
        if recovery_cap:
            recovery += min(recovery_cap, landed) * weight
    return hero_damage, tuple(deaths), recovery, clear, total_damage


def _random_damage(line, hero, amount, *, lifesteal=False, uncertain=False):
    targets = (line.enemy_hero, *(unit for unit in line.enemy if unit.health != 0 and 'dormant' not in unit.tags))
    recovery_cap = (max(0, hero.max_health - hero.health) if lifesteal and hero.health is not None and
                    hero.max_health is not None and not _healing_converted(line.own) else 0)
    recovery_weight = 1.42 if (hero.health or 0) <= 12 else 1.04
    if len(targets) == 1 and not uncertain:
        struck = line.enemy_hero
        for _ in range(amount):
            struck = _hurt(struck, 1)
        damage = max(0, (_effective_health(line.enemy_hero) or 0) - (_effective_health(struck) or 0))
        restored = _restore(hero, min(recovery_cap, damage))[0]
        reason = f'敌方场上没有其他可分摊目标，预计对英雄造成 {damage} 点伤害。' if damage else '未确认这次分摊伤害的有效收益。'
        healing = (restored.health or 0) - (hero.health or 0)
        if healing:
            reason += f'吸血可恢复 {healing} 点生命。'
        return AbilityResult(line.own, line.enemy, restored, struck, damage * (1.8 if struck.health is not None and
                             struck.health <= 5 else 1.25) + healing * recovery_weight, reason,
                             projected_damage=damage)

    def threshold(unit):
        health = _effective_health(unit)
        if health is None or 'immune' in unit.tags:
            return amount + 1
        return min(amount + 1, health + int('divine_shield' in unit.tags) + int('reborn' in unit.tags))

    absorbed = tuple(amount if 'immune' in unit.tags else int('divine_shield' in unit.tags) for unit in targets)
    hero_damage, deaths, estimated_healing, clear, total_damage = _missile_odds(
        amount, tuple(threshold(unit) for unit in targets), absorbed, recovery_cap)
    attack = sum((unit.attack or 0) * chance for unit, chance in zip(targets[1:], deaths[1:]))
    removal = sum((1.25 + _enemy_value(unit)) * chance for unit, chance in zip(targets[1:], deaths[1:]))
    danger_value = 2.75 * sum(deaths[1:]) if _threat(line.enemy, line.own, hero) else 0.0
    reason = f'{amount} 点伤害随机分摊，预计削减 {attack:.1f} 点场攻、打到英雄 {hero_damage:.1f} 点。'
    if estimated_healing:
        reason += f'预计吸血恢复 {estimated_healing:.1f} 点生命。'
    deaths_can_change_board = any('DEATHRATTLE' in unit.tags for unit in targets[1:])
    if lifesteal and len(targets) > 1 and not deaths_can_change_board and not uncertain:
        reason += f'按当前可见随从，清空敌场约 {clear:.0%}。'
    if deaths_can_change_board or uncertain:
        reason += '亡语或奥秘可能改变结算，以实际结果为准。'
    reason += '结算后重新规划。'
    return AbilityResult(line.own, line.enemy, hero, line.enemy_hero,
                         .86 * (removal + hero_damage + danger_value) + 5.25 * deaths[0]
                         + estimated_healing * recovery_weight + (1.8 * clear if len(targets) > 1 else 0), reason,
                         random_pending=True, estimated_enemy_reduction=attack, estimated_hero_damage=hero_damage,
                         estimated_healing=estimated_healing, projected_damage=total_damage)


def _damage_enemy_minions(line, hero, effect, *, targets=None, lifesteal=False):
    for victim in line.enemy:
        if (victim.entity is None or victim.health in (0, None) or not _damageable(victim) or
                targets is not None and victim.entity not in targets):
            continue
        hit = _reborn(victim, replace(victim, health=0) if effect.role == 'destroy' else _hurt(victim, effect.amount))
        other = _remaining(line.enemy, hit)
        removed = hit.health == 0
        damage = max(0, min(effect.amount, (victim.health or 0) + victim.armor))
        shield = 'divine_shield' in victim.tags and 'divine_shield' not in hit.tags
        lost_reborn = 'reborn' in victim.tags and 'reborn' not in hit.tags
        healed = hero
        recovery = 0
        if lifesteal and damage and not shield and hero.health is not None:
            # Use only the observed missing health; overkill is not needed to justify the estimate.
            recovery = min(damage, max(0, (hero.max_health or hero.health) - hero.health))
            if recovery:
                healed = replace(hero, health=hero.health + recovery)
        if removed:
            danger = 4.8 if _threat(line.enemy, line.own, hero) else 0.0
            value = 3.25 + min(11, _enemy_value(victim)) + danger + .65 * min(6, victim.engine)
            phrase = f'消灭{victim.name}，预计削减 {victim.attack or 0} 点场攻。' + _stop_engine(victim)
        elif lost_reborn or shield:
            value = 2.4 if lost_reborn else 1.5
            phrase = f'消耗{victim.name}的' + ('复生。' if lost_reborn else '圣盾。')
        else:
            value = .57 * damage if hit != victim else 0.0
            phrase = f'削弱{victim.name}，为后续交换创造条件。' if value else f'当前无法有效伤害{victim.name}。'
        if recovery:
            value += recovery * (2.25 if (hero.health or 0) <= 10 else 1.10)
            phrase += f'并预计回复 {recovery} 点生命。'
        yield AbilityResult(line.own, other, healed, line.enemy_hero, value, phrase, target=victim)


def _ability_projections(line, hero, ability, *, source, targets=None):
    if ability.kind == 'lifesteal_damage':
        effect = Effect('damage', ability.amount, 'minion')
        yield from _damage_enemy_minions(line, hero, effect, targets=targets, lifesteal=True)
    elif ability.kind == 'random_damage':
        yield _random_damage(line, hero, ability.amount)
    elif ability.kind == 'summon':
        count = min(ability.count, BOARD_LIMIT - len(line.own))
        occupied = tuple(Unit(('summon', source, ability.card_id, index), ability.token_id, '无面狂热者',
                              ability.amount, ability.health, 0, frozenset({'taunt'})) for index in range(count))
        threat = _threat(line.enemy, line.own, hero)
        value = count * (1.05 * ability.amount + .8 * ability.health + 1.25 + (1.65 if threat else .6))
        reason = f'召唤 {count} 个 {ability.amount}/{ability.health} 嘲讽，为我方增加 {count * ability.amount} 点场攻。' if count else '场位已满，无法召唤额外随从。'
        yield AbilityResult((*line.own, *occupied), line.enemy, hero, line.enemy_hero, value, reason)
    elif ability.kind == 'random_buff':
        candidates = tuple(unit for unit in line.own if unit.entity != source and 'dormant' not in unit.tags and unit.health != 0)
        count = min(ability.count, len(candidates))
        if count == 0:
            yield AbilityResult(line.own, line.enemy, hero, line.enemy_hero, 0.0, '场上没有其他友方随从可以强化。')
            return
        random = len(candidates) > count
        own = line.own if random else tuple(
            replace(unit, attack=unit.attack + ability.amount if unit.attack is not None else None,
                    health=unit.health + ability.health if unit.health is not None else None)
            if unit in candidates else unit for unit in line.own)
        reason = f'为 {count} 个其他友方随从加 +{ability.amount}/+{ability.health}，增加 {count * ability.amount} 点场攻。'
        if random:
            reason += '结算后按实际获得强化的随从重新规划。'
        value = count * (1.35 * ability.amount + 1.12 * ability.health) + (.6 if any(unit.attacks for unit in candidates) else 0)
        yield AbilityResult(own, line.enemy, hero, line.enemy_hero, value, reason, random_pending=random,
                            estimated_own_attack=count * ability.amount if random else 0.0)


def _update_projection(line, result):
    restored = (line.own_hero is not None and line.own_hero.health is not None and result.own_hero.health is not None
                and result.own_hero.health > line.own_hero.health)
    return replace(line, own=result.own, enemy=result.enemy, own_hero=result.own_hero, enemy_hero=result.enemy_hero,
                   healed_this_turn=line.healed_this_turn or restored,
                   random_pending=result.random_pending, estimated_own_attack=result.estimated_own_attack,
                   estimated_enemy_reduction=result.estimated_enemy_reduction, estimated_hero_damage=result.estimated_hero_damage,
                   estimated_healing=result.estimated_healing,
                   cleared_taunts=line.cleared_taunts | frozenset(
                       unit.entity for unit in line.enemy if 'taunt' in unit.tags
                       and all(other.entity != unit.entity for other in result.enemy)))


def _resource_quantity(line, option, resource):
    resource += option.effect.draw
    if (option.effect.scope == 'deck' or option.effect.draw) and line.deck_count is not None:
        return min(resource, line.deck_count)
    return option.generated_count or resource


def _draw_damage(option):
    return option.effect.self_damage or (2 if option.card_id in _LIFE_TAP else 0)


def _unresolved_death(before, after):
    return any('DEATHRATTLE' in unit.tags and 'silenced' not in unit.tags and unit.health != 0
               and not any(unit.entity == other.entity and not ('reborn' in unit.tags and 'reborn' not in other.tags)
                           for other in after) for unit in before)


def _died_in_projection(unit, after):
    if unit.hero or not unit.health or 'dormant' in unit.tags:
        return False
    survivor = next((other for other in after if other.entity == unit.entity), None)
    return (survivor is None or survivor.health == 0 or
            ('reborn' in unit.tags and survivor.card_id == unit.card_id and survivor.health == 1
             and not survivor.tags.intersection({'reborn', 'silenced'})))


def _location_after_friendly_death(line, own):
    if own == line.own or not (line.locations or any(option.card_id == _HORIZONS_EDGE for option in line.hand)):
        return line.locations, line.unresolved_friendly_death
    casualties = tuple(unit for unit in line.own if _died_in_projection(unit, own))
    if not casualties:
        return line.locations, line.unresolved_friendly_death
    opened = tuple(replace(location, ready=True, cooling=False, reopens_after_death=False) if location.reopens_after_death else location
                   for location in line.locations)
    return opened, (line.unresolved_friendly_death or any('DEATHRATTLE' in unit.tags for unit in casualties))


def _played(line, option, own=None, enemy=None, hero=None, *, value, label=None, reason, target=None, resource=0,
            own_hero=None, priority=None, refreshed=0, healing=0):
    is_power = option.kind == 'POWER'
    refunded = option.effect.amount if option.effect.role == 'coin' else refreshed
    spent = option.cost - refunded
    new_enemy = enemy if enemy is not None else line.enemy
    new_own = own if own is not None else line.own
    locations, friendly_death = _location_after_friendly_death(line, new_own)
    used_card = not is_power
    hand_count = max(0, line.hand_count - int(used_card))
    drawn = _resource_quantity(line, option, resource)
    additions = max(0, min(HAND_LIMIT - hand_count, drawn))
    remaining_deck = line.deck_count
    if remaining_deck is not None and (option.effect.scope == 'deck' or option.effect.draw):
        remaining_deck -= drawn
    if additions and option.effect.draw:
        reason += f'还可补 {additions} 张牌。'
        value += min(6.0, additions * (2.7 if line.hand_count <= 3 else 2.0))
    new_hand = tuple(row for row in line.hand if row.index != option.index)
    if option.generated_count and additions:
        new_hand += tuple(token for token in option.generated[:additions] if token is not None)
        visible = tuple(token.name for token in option.generated[:additions] if token is not None)
        if visible:
            reason += '可获得衍生牌' + '、'.join(visible) + '。'
    simulated = isinstance(option.index, tuple)
    generated = simulated or option.origin == 'generated'
    if simulated:
        reason = '获得该衍生牌后再执行。' + reason
    label = label or ('使用' if is_power else '打出') + option.name
    action = _action('hero_power' if is_power else 'play', ('衍生牌 · ' if generated else '') + label,
                     reason, card_id=option.card_id, source=option.entity, target=target, mana=option.cost)
    if generated:
        action['generated'] = True
    if additions:
        action['cards_gained'] = additions
    if option.kind == 'WEAPON' or option.effect.role == 'equip':
        action['equipment'] = True
    if option.kind == 'LOCATION':
        action['location'] = True
    if option.effect.role == 'buff' and own_hero is not None:
        action['hero_attack'] = True
    if healing:
        action['healing'] = healing
    if priority is None:
        priority = (4 if option.kind == 'MINION' or option.effect.role == 'coin'
                    else 0 if is_power else 3 if option.effect.role in {'damage', 'destroy', 'summon', 'summon_attack'}
                    else 1 if option.effect.role == 'resource' else 2)
    value += .024 * priority / (1 + len(line.actions))
    cap = max(10, line.mana)
    corpses = line.corpses
    if corpses and option.effect.role != 'corpse_hits' and 'SPENDS_CORPSES' in option.traits:
        if option.card_id == 'VAC_427':
            corpses -= 3 if corpses >= 3 else 0
        else:
            corpses = None
    restored = (own_hero is not None and own_hero.health is not None and line.own_hero is not None
                and line.own_hero.health is not None and own_hero.health > line.own_hero.health)
    return replace(line, mana=min(cap, line.mana - spent), hand=new_hand, hand_count=hand_count + additions,
                   corpses=corpses,
                   deck_count=remaining_deck,
                   healed_this_turn=line.healed_this_turn or bool(healing) or restored,
                   heal_setup_unfulfilled=line.heal_setup_unfulfilled and option.effect.role != 'healed_buff',
                   pending_death_discount=line.pending_death_discount and not option.death_discount,
                   own=new_own, enemy=new_enemy,
                   enemy_hero=hero if hero is not None else line.enemy_hero, own_hero=own_hero or line.own_hero,
                   actions=(*line.actions, action), score=line.score + value, played=line.played + used_card,
                   used_power=line.used_power or is_power, resources=line.resources + additions,
                   locations=locations, unresolved_friendly_death=friendly_death,
                   unresolved_enemy_death=line.unresolved_enemy_death or
                   (new_enemy != line.enemy and _unresolved_death(line.enemy, new_enemy)),
                   cleared_taunts=line.cleared_taunts | frozenset(unit.entity for unit in line.enemy if 'taunt' in unit.tags
                                                                and not any(u.entity == unit.entity and 'taunt' in u.tags
                                                                            for u in new_enemy)),
                   overload=line.overload + option.weapon_overload + int(option.card_id == 'TLC_227')
                   + (option.effect.extra if option.effect.role in {'damage', 'destroy'} else 0))


def _targeted(option, units, *, allow_new=False):
    if option.targets is None:
        return units
    return tuple(unit for unit in units if unit.entity in option.targets or allow_new and 'projected' in unit.tags)


def _summoned(board, option):
    effect = option.effect
    slots = min(BOARD_LIMIT - len(board), effect.amount)
    attack, health = effect.summon_body or (None, None)
    tags = frozenset(key.lower() for key in effect.grants) | {'projected'}
    if effect.scope == 'taunt':
        tags |= {'taunt'}
    attacks = int(bool(attack) and bool({'charge', 'rush'} & tags))
    token = {'silver_hand_recruit': ('CS2_101t2', '白银之手新兵'),
             'night_ghouls': ('VAC_445t', '夜场食尸鬼')}.get(effect.scope, (option.card_id, '召唤的随从'))
    if effect.scope == 'temporary_ghoul':
        token = ('HERO_11bp2t', '疯狂的食尸鬼') if attack == 2 else ('HERO_11bpt', '脆弱的食尸鬼')
        tags |= {'expires'}
    return tuple(Unit(('summon', option.index, index), *token, attack, health, 0, tags,
                      attacks=attacks, rush_only=True if 'rush' in tags and 'charge' not in tags else False)
                 for index in range(slots))


def _ghoul_enemies(board):
    return tuple(unit for unit in board if unit.health != 0 and 'dormant' not in unit.tags)


def _ghoul_uncertainty(line):
    return not line.ghoul_conditions_known or line.opponent_secret_count or line.unresolved_enemy_death


def _stays_next_turn(unit):
    return 'expires' not in unit.tags and unit.card_id not in {'HERO_11bpt', 'HERO_11bp2t', 'TUTR_HERO_11bpt'}


def _location_placeholder(entity, card_id):
    return Unit(entity, card_id, '', 0, None, 0, frozenset({'dormant', 'location'}))


def _early_location_investment(line, hero):
    health = _effective_health(hero)
    threat = _incoming_field_attack(line.enemy, line.own)
    return (line.mana_cap is not None and line.mana_cap <= 7 and health is not None and threat is not None
            and health - threat >= 12 and len(_ghoul_enemies(line.enemy)) <= 2)


def _place_location(line, option):
    if len(line.own) >= BOARD_LIMIT:
        return None
    source = option.entity if option.entity is not None else ('location', option.index)
    rule = rule_for(option.card_id)
    uses = option.uses or (rule.uses if rule else None)
    active = bool(rule and rule.role != 'runes')
    location = Location(source, option.card_id, option.name, uses, active, projected=True)
    own = (*line.own, _location_placeholder(source, option.card_id))
    safe = not _threat(line.enemy, line.own, line.own_hero)
    if not rule:
        # Unmodelled locations may be offered as a fallback without inventing
        # immediate effects, targets or an automatic activation.
        if not safe or len(line.own) >= BOARD_LIMIT - 1 or not uses:
            return None
        future = .35
        reason = f'有余费可提前布置，预计可用 {uses} 次。具体效果请核对牌面。'
    else:
        # Credit only discounted, later charges here. The first activation
        # competes in the same turn search as spells, minions and attacks.
        rate = .60 if _outmatched(line.own, line.enemy) else 1.0
        # Most locations skip our next turn. Discount each future use by
        # two turns and stop counting distant charges once their value caps.
        future = min(3.25, sum(2.0 * .78 ** (2 * i) for i in range(1, min(uses, 8)))) * rate if safe else 0
        if len(own) >= BOARD_LIMIT - 1:
            future *= .45
        if rule.role == 'edge':
            active_minions = sum(bool(unit.health) and 'dormant' not in unit.tags for unit in line.own)
            future = 2.75 + .37 * min(3, active_minions)
            if _early_location_investment(line, line.own_hero):
                future += 1.20
        reason = f'{rule.description}。可用 {uses} 次，占 1 个场位。'
    staged = _played(line, option, own=own, value=future, reason=reason)
    return replace(staged, locations=(*staged.locations, location))


def _location_targets(location, units):
    for unit in units:
        if (unit.entity is None or unit.health in (None, 0) or unit.attack is None
                or unit.tags.intersection({'dormant', 'immune'})):
            continue
        if location.targets is not None and unit.entity not in location.targets:
            continue
        # A newly played location has no packet yet. Existing locations
        # with no listed targets cannot be presumed to target every minion.
        if location.targets is not None or location.projected:
            yield unit


def _location_summon(line, location, attack, health, name, tags=(), *, count=1, target=None, armor=0):
    slots = min(count, BOARD_LIMIT - len(line.own))
    if slots <= 0:
        return
    tags = frozenset(tags) | {'projected'}
    instant = bool(tags & {'charge', 'rush'})
    bodies = tuple(Unit(('location', location.entity, n), None, name, attack, health, 0, tags,
                        attacks=int(instant), rush_only='rush' in tags, max_health=health) for n in range(slots))
    value = _standing_value(bodies[0], len(line.enemy))
    value += sum(data[0] for key, data in _MINION_KEYWORD_VALUE.items() if key.lower() in tags)
    value = slots * value + (0 if _ghoul_enemies(line.own) else 3.4)
    hero = line.own_hero
    if armor:
        hero = replace(hero, armor=hero.armor - armor)
        value -= armor * (1.5 if _threat(line.enemy, line.own, hero) else .65)
    if 'taunt' in tags and _outmatched(line.own, line.enemy):
        value += min(3, health * .65)
    if 'cant_attack' in tags:
        value -= attack * .85
    reason = (f'消耗 {armor} 点护甲，' if armor else '') + f'召唤 {slots} 个 {attack}/{health} {name}。'
    if 'cant_attack' not in tags:
        reason += f'增加 {slots * attack} 点场攻。'
    yield AbilityResult((*line.own, *bodies), line.enemy, hero, line.enemy_hero, value, reason, target)


def _location_buffs(line, location):
    role = location.rule.role
    for unit in _location_targets(location, line.own):
        if role == 'giant':
            yield from _location_summon(line, location, unit.attack, unit.health, '突袭巨人', ('rush',), target=unit)
            continue
        if role == 'wall':
            yield from _location_summon(line, location, unit.attack, unit.health + 3, '嘲讽复制体',
                                        ('taunt', 'cant_attack'), target=unit)
            continue
        attack, health = (1 if role == 'library' else 2), (0 if role == 'kennels' else 1)
        grants = set()
        reason = f'使{unit.name}获得 +{attack}/+{health}。'
        if role == 'library':
            reason = '按基础 +1/+1 估算，额外的小鬼增益待结算。'
        elif role == 'kennels':
            reason = '增加 2 点攻击力，野兽额外获得突袭。'
        if location.card_id in {'TIME_044t1', 'TIME_044t2'}:
            grants.add('DEATHRATTLE')
            reason += '亡语可打脸 2 点，未计入当前斩杀。'
        if location.card_id == 'TIME_044t2' and 'divine_shield' not in unit.tags:
            grants.add('divine_shield')
            reason += '获得圣盾。'
        boosted = replace(unit, attack=unit.attack + attack, health=unit.health + health, tags=unit.tags | grants,
                          max_health=unit.max_health + health if unit.max_health is not None else None)
        value = _standing_value(boosted, len(line.enemy)) - _standing_value(unit, len(line.enemy))
        if unit.attacks and 'frozen' not in unit.tags:
            value += attack * unit.attacks * .92
            reason += '先强化再攻击。'
        else:
            value *= .8
        if 'divine_shield' in grants:
            value += 2.1 + .24 * unit.attack
        if 'DEATHRATTLE' in grants:
            value += 1.1
        yield AbilityResult(_remaining(line.own, boosted), line.enemy, line.own_hero, line.enemy_hero,
                            value, reason, unit)


def _silvermoon(line, location):
    victims = _ghoul_enemies(line.enemy)
    if not victims or any(unit.health is None for unit in victims):
        return
    if location.card_id == 'TIME_810t2':
        low = min(unit.health for unit in victims)
        victims = tuple(unit for unit in victims if unit.health == low)
    options = []
    for unit in victims:
        hit = _reborn(unit, _hurt(unit, 5))
        overflow = 0
        if location.card_id != 'TIME_810' and not unit.tags.intersection({'divine_shield', 'immune'}):
            overflow = max(0, 5 - unit.health - unit.armor)
        hero = _hurt(line.enemy_hero, overflow)
        damage = (_effective_health(line.enemy_hero) or 0) - (_effective_health(hero) or 0)
        value = _removed_value(unit) + 2 if not hit.health else 1.5 if hit != unit else 0
        value += damage * 1.2
        reason = f'对{unit.name}造成 5 点伤害。' + (f'溢出伤害打脸 {damage} 点。' if damage else '')
        options.append(AbilityResult(line.own, _remaining(line.enemy, hit), line.own_hero, hero, value, reason,
                                     estimated_enemy_reduction=0 if hit.health else unit.attack or 0,
                                     projected_damage=damage))
    if len(options) == 1 and not _ghoul_uncertainty(line):
        yield replace(options[0], estimated_enemy_reduction=0)
    else:
        n = len(options)
        yield AbilityResult(line.own, line.enemy, line.own_hero, line.enemy_hero,
                            sum(item.value for item in options) / n,
                            location.rule.description + '，命中后重新规划。', random_pending=True,
                            estimated_enemy_reduction=sum(item.estimated_enemy_reduction for item in options) / n,
                            estimated_hero_damage=sum(item.projected_damage for item in options) / n)


def _location_impact(line, location, hero):
    role = location.rule.role
    if role in {'buff', 'buff_draw', 'library', 'kennels', 'giant', 'wall'}:
        yield from _location_buffs(line, location)
    elif role == 'forge':
        armor = 3 if hero.armor >= 3 else 0
        yield from _location_summon(line, location, 3 + armor, 3 + armor, '嘲讽魔像', ('taunt',), armor=armor)
    elif role == 'pirates':
        yield from _location_summon(line, location, 1, 1, '冲锋海盗', ('charge',), count=2)
    elif role == 'ghost':
        size = 1 + max(0, line.played - int(location.projected and not line.forecasting))
        yield from _location_summon(line, location, size, size, '幽灵')
    elif role in {'rat', 'starport'}:
        if role == 'rat':
            yield from _location_summon(line, location, 2, 1, '亡语抽牌的老鼠', ('DEATHRATTLE',))
        else:
            yield from _location_summon(line, location, 2, 1, '星舰组件')
    elif role in {'dragon', 'karazhan', 'runes'}:
        count = min(2 if role == 'karazhan' else 1, BOARD_LIMIT - len(line.own))
        if count > 0:
            value = (15 if role == 'karazhan' else 10.5) * count
            yield AbilityResult(line.own, line.enemy, hero, line.enemy_hero, value,
                                location.rule.description + '，身材和场攻待结算。', random_pending=True)
    elif role == 'silvermoon':
        yield from _silvermoon(line, location)
    elif role in {'edge', 'volcano'}:
        uncertain = (_ghoul_uncertainty(line) or line.unresolved_friendly_death or line.enemy_hero.health is None)
        impact = _random_damage(line, hero, _EDGE_DAMAGE, uncertain=bool(uncertain))
        if role == 'volcano':
            impact = replace(impact, reason=impact.reason + '未计入火焰法术的额外伤害。')
        yield impact
    elif role in {'ping', 'hit'}:
        amount = 1 if role == 'ping' else 4
        if location.targets is None and not location.projected:
            return
        yield from _damage_enemy_minions(line, hero, Effect('damage', amount), targets=location.targets)
        face = line.enemy_hero
        if (face.entity is not None and _damageable(face) and face.health
                and (location.targets is None or face.entity in location.targets)):
            hit = _hurt(face, amount)
            if hit != face:
                yield AbilityResult(line.own, line.enemy, hero, hit, amount * 1.2,
                                    f'对敌方英雄造成 {amount} 点伤害。', face)
    elif role == 'sweep':
        foe = _sweep(line.enemy, Effect('damage', 1))
        face = _hurt(line.enemy_hero, 1)
        value = (sum(_removed_value(u) for u in foe.removed) + 1.7 * foe.shields + 1.6 * foe.reborn_used
                 + .5 * foe.health_lost + float(face != line.enemy_hero))
        reason = f'对所有敌人造成 1 点伤害，预计消灭 {len(foe.removed)} 个随从。'
        yield AbilityResult(line.own, foe.survivors, hero, face, value, reason)
    elif role == 'freeze':
        for victim in _location_targets(location, line.enemy):
            if not _damageable(victim) or 'frozen' in victim.tags:
                continue
            frozen = replace(victim, tags=victim.tags | {'frozen'})
            value = .8 * victim.attack + .4
            body = next(_location_summon(line, location, 2, 2, '不稳定的骷髅', ('DEATHRATTLE',)), None)
            reason = f'冻结{victim.name}，阻止其下回合攻击。'
            yield AbilityResult(body.own if body else line.own, _remaining(line.enemy, frozen), hero, line.enemy_hero,
                                value + (body.value if body else 0), reason + (body.reason if body else ''), victim)
    elif role == 'set_stats':
        for unit in _location_targets(location, (*line.own, *line.enemy)):
            ally = unit in line.own
            if not ally and not _damageable(unit):
                continue
            change = replace(unit, attack=3, health=3, max_health=3)
            value = (_standing_value(change, 0) - _standing_value(unit, 0)) * (1 if ally else -1)
            if value > 0:
                yield AbilityResult(_remaining(line.own, change) if ally else line.own,
                                    line.enemy if ally else _remaining(line.enemy, change), hero, line.enemy_hero,
                                    value, f'把{unit.name}的身材改为 3/3。', unit)
    elif role == 'destroy':
        for target in _location_targets(location, (*line.own, *line.enemy)):
            if target in line.enemy and not _damageable(target):
                continue
            def cleared(board):
                victims = [u for u in board if u.attack is not None and u.attack < target.attack
                           and not u.tags.intersection({'immune', 'dormant'})]
                kept = tuple(_reborn(u, replace(u, health=0)) if u in victims else u for u in board)
                return tuple(u for u in kept if u.health != 0), sum(_removed_value(u) for u in victims if 'reborn' not in u.tags)
            own, loss = cleared(line.own)
            enemy, gain = cleared(line.enemy)
            yield AbilityResult(own, enemy, hero, line.enemy_hero, gain - loss,
                                f'消灭双方攻击力低于 {target.attack} 的随从。', target)
    elif role == 'heal' and not _healing_converted(line.own):
        healed, hp = _restore(hero, 3)
        own = tuple(_restore(unit, 3)[0] if 'dormant' not in unit.tags else unit for unit in line.own)
        total = hp + sum((a.health or 0) - (b.health or 0) for a, b in zip(own, line.own))
        if total:
            yield AbilityResult(own, line.enemy, healed, line.enemy_hero, total + (hp if (hero.health or 0) < 10 else 0),
                                f'预计为友方角色恢复共 {total} 点生命值。')
    elif role in {'draw', 'discover'}:
        if line.hand_count < HAND_LIMIT and (role != 'draw' or line.deck_count != 0):
            yield AbilityResult(line.own, line.enemy, hero, line.enemy_hero, 0, location.rule.description + '。')
    elif role == 'hand_buff':
        for card in line.hand:
            if card.kind == 'MINION' and card.entity is not None and (
                    location.projected or card.entity in (location.targets or ())):
                yield AbilityResult(line.own, line.enemy, hero, line.enemy_hero,
                                    4.1 if card.cost <= line.mana else 2.2, '手牌随从获得 +2/+2。', card)


def _location_lines(line, own_hero):
    for location in line.locations:
        if not location.ready or not location.rule:
            continue
        role = location.rule.role
        for impact in _location_impact(line, location, own_hero):
            reason = impact.reason
            value = impact.value
            drawn = 0
            if role in {'draw', 'buff_draw', 'discover'}:
                if line.hand_count >= HAND_LIMIT or role != 'discover' and line.deck_count == 0:
                    continue
                drawn = 1
                value += CARD_VALUE if line.hand_count < 5 else 2.25
                if role == 'buff_draw':
                    reason += '再抽 1 张牌。'
            if role == 'edge':
                shield = 'divine_shield' in line.enemy_hero.tags and 'divine_shield' not in impact.enemy_hero.tags
                value = .85 * value + (.65 if shield else 0) - .45 - (.45 if location.durability == 1 else 0)
                if value <= 0 and not shield:
                    continue
            elif value <= 0 and not (role == 'sweep' and location.durability == 1):
                continue
            after = location.spent()
            own = impact.own
            if after.durability == 0:
                own = tuple(unit for unit in own if unit.entity != location.entity)
                reason += '最后一次启动。'
                if role == 'sweep' and len(own) < BOARD_LIMIT:
                    body = Unit(('beast', location.entity), None, '雷兽', 8, 8, 0, frozenset({'rush', 'projected'}),
                                attacks=1, rush_only=True, max_health=8)
                    own = (*own, body)
                    value += _standing_value(body, len(impact.enemy)) + 1.3
                    reason += '召唤 8/8 突袭雷兽。'
            elif after.durability is not None:
                reason += f'用后余 {after.durability} 次。'
            if after.reopens_after_death:
                reason += '友方随从死亡后可重新开启。'
            elif after.durability and location.card_id.startswith('TIME_'):
                reason += '通常隔一个己方回合再开。'
            target = impact.target
            label = f'启动{location.name}' + (f' → {target.name}' if target else '')
            action = _action('location', label, reason, card_id=location.card_id,
                             source=None if isinstance(location.entity, tuple) else location.entity,
                             target=target.entity if target else None, mana=0)
            action['location'] = True
            if impact.random_pending and role in {'edge', 'volcano'} and _ghoul_enemies(line.enemy):
                action['random_hits'] = (_EDGE_DAMAGE, 1)
            elif impact.random_pending and role == 'silvermoon' and location.card_id != 'TIME_810':
                victims = _ghoul_enemies(line.enemy)
                low = min(u.health for u in victims)
                overflow = max((max(0, 5 - u.health - u.armor) for u in victims
                                if not u.tags.intersection({'immune', 'divine_shield'})
                                and (location.card_id != 'TIME_810t2' or u.health == low)), default=0)
                action['random_hits'] = (1, overflow)
            if role == 'edge':
                action['location_damage'] = round(impact.projected_damage, 1)
            if after.durability is not None:
                action['durability_remaining'] = after.durability
            if drawn:
                action['cards_gained'] = drawn
            updated = _update_projection(line, impact)
            locations, friendly_death = _location_after_friendly_death(line, own)
            locations = tuple(after if row.entity == location.entity else row for row in locations
                              if row.entity != location.entity or after.durability != 0)
            hand = line.hand
            if role == 'hand_buff':
                hand = tuple(replace(card, attack=card.attack + 2, health=card.health + 2)
                             if card.entity == target.entity else card for card in hand)
            deck = line.deck_count
            if deck is not None and role != 'discover':
                deck -= drawn
            yield replace(updated, actions=(*line.actions, action), own=own, locations=locations,
                          score=line.score + value, hand=hand, hand_count=line.hand_count + drawn,
                          resources=line.resources + drawn, deck_count=deck,
                          unresolved_friendly_death=friendly_death,
                          unresolved_enemy_death=line.unresolved_enemy_death or _unresolved_death(line.enemy, impact.enemy))


def _location_alternative(initial, actions):
    if (any(action.get('location') for action in actions) or _ghoul_uncertainty(initial)
            or not _early_location_investment(initial, initial.own_hero)):
        return None
    candidates = []
    for option in initial.hand:
        if (option.kind != 'LOCATION' or not option.usable or option.entity is None or option.cost > initial.mana
                or not (deployed := _place_location(initial, option))):
            continue
        plan = max((update for update in _location_lines(deployed, initial.own_hero)
                    if update.actions[-1].get('source_entity_id') == option.entity),
                   key=lambda line: line.score, default=deployed)
        candidates.append((option, plan))
    if not candidates:
        return None
    option, plan = max(candidates, key=lambda pair: pair[1].score)
    use = plan.actions[-1]
    summary = f'若想保留后续收益，可先布置{option.name}。'
    if option.card_id == _HORIZONS_EDGE and use['kind'] == 'location':
        summary = f'当前血线有余量，可以先打出并启动{option.name}，结算后继续规划。'
        if any(unit.health and unit.health + unit.armor > _EDGE_DAMAGE * _damage_multiplier(unit)
               for unit in _ghoul_enemies(initial.enemy)):
            summary += '单次伤害无法消灭当前高血量随从。'
    return {'summary': summary, 'actions': list(plan.actions), 'damage_now': use.get('location_damage'),
            'charges_remaining': use.get('durability_remaining'), 'estimated': plan.random_pending}


def _ghoul_night(line, option, synergy):
    if option.targets or not (ghouls := _summoned(line.own, option)):
        return None
    enemy_hero = line.enemy_hero
    value = sum(_standing_value(unit, len(line.enemy)) for unit in ghouls)
    count = len(ghouls)
    reason = f'按当前场位召唤 {count} 个 1/1 食尸鬼并立即攻击。'
    if _ghoul_enemies(line.enemy) or _ghoul_uncertainty(line):
        reason += '随机目标、反击或未确认触发会影响结果，结算后重新规划。'
        return _played(replace(line, random_pending=True), option, value=.40 * value + synergy, reason=reason)
    if enemy_hero.health is None or not _damageable(enemy_hero):
        reason += '英雄可承受的伤害待结算确认，结算后重新规划。'
        return _played(replace(line, random_pending=True), option, value=.65 * value + synergy, reason=reason)
    hero = enemy_hero
    for ghoul in ghouls:
        if hero.health == 0:
            break
        hero = _hurt(hero, ghoul.attack)
    damage = _effective_health(enemy_hero) - _effective_health(hero)
    reason += (f'敌方英雄是唯一攻击目标，预计造成 {damage} 点伤害。' if damage else
               '敌方英雄是唯一攻击目标，可打掉其圣盾。')
    return _played(line, option, own=(*line.own, *ghouls), hero=hero,
                   value=value + 1.5 * damage + synergy, reason=reason)


def _synergy(line, option):
    if line.played and 'COMBO' in option.traits:
        return 1.15, '前面先出过牌，可触发连击。'
    for unit in line.own:
        if unit.tags.intersection({'silenced', 'dormant'}) or unit.health == 0:
            continue
        supported = _AURAS.get(unit.card_id, ())
        if option.traits.intersection(supported) or 'CHEAP_SPELL' in supported and option.kind == 'SPELL' and option.cost <= 2:
            return 1.05, f'先让{unit.name}留场，此时可触发联动。'
    return 0.0, ''


def _excavate_shield(line, option, synergy):
    tier, maximum = line.excavate_tier, line.excavate_max_tier
    next_tier = tier + 1 if tier is not None and maximum is not None and 0 <= tier < maximum else None
    treasure = f'按已记录层级，本次为第 {next_tier} 阶宝藏。' if next_tier is not None else '宝藏层级以炉石结算为准。'
    for target in _targeted(option, line.own, allow_new=True):
        projected = 'projected' in target.tags
        if (target.entity is None or not target.health or target.tags.intersection({'elusive', 'dormant'})
                or option.targets is None and not (projected or line.forecasting)):
            continue
        already = 'divine_shield' in target.tags
        protected = replace(target, tags=target.tags | {'divine_shield'})
        reason = ('这个友方随从已有圣盾，这次主要用于发掘。' if already else f'为{target.name}保留一次伤害抵挡。')
        if projected:
            reason = '待新随从站场并成为实际可选目标后再施放。' + reason
        reason += treasure + '先结算宝藏，再按实际获得的牌重新规划。'
        value = 2.4 + .40 * (next_tier or 1)
        if not already:
            value += 2.2 + min(1.8, .26 * (target.attack or 0))
        staged = replace(line, random_pending=True)
        yield _played(staged, option, own=_remaining(line.own, protected), value=value + synergy, resource=1,
                      label=f'打出{option.name} → {target.name}', reason=reason, target=target.entity)


def _area_play(line, option, own_hero, *, board=None, value=0.0, reason=''):
    effect = option.effect
    if effect.scope == 'all_characters' and own_hero.health is None:
        return None
    own = line.own if board is None else board
    ally, foe, own_after, enemy_after = _area_changes(own, line.enemy, own_hero, line.enemy_hero, effect)
    if own_after.health == 0:
        return None
    removed = len(foe.removed)
    attack_removed = sum(unit.attack or 0 for unit in foe.removed)
    enemy_face = (_effective_health(line.enemy_hero) or 0) - (_effective_health(enemy_after) or 0)
    own_face = (_effective_health(own_hero) or 0) - (_effective_health(own_after) or 0)
    gain = sum(_removed_value(unit) for unit in foe.removed) + .72 * enemy_face
    followup = False
    if (foe.health_lost or foe.shields or foe.reborn_used) and board is None:
        original = {unit.entity: unit for unit in line.enemy}
        survivors = replace(line, own=ally.survivors, own_hero=own_after)
        followup = any(unit != original[unit.entity] and _finishing_options(survivors, option, original[unit.entity], unit)
                       for unit in foe.survivors)
    healed = 0
    if effect.lifesteal and effect.scope == 'enemy_board':
        damage = sum(min(effect.amount, unit.health + unit.armor) for unit in line.enemy
                     if unit.health and not unit.tags.intersection({'divine_shield', 'immune', 'dormant'}))
        pressure = _incoming_field_attack(line.enemy, line.own)
        current = _effective_health(own_hero)
        needed = current is not None and current <= max(11, (pressure or 0) + 4)
        if damage and _healing_converted(own):
            own_after = _hurt(own_after, damage)
            own_face += (_effective_health(own_hero) or 0) - (_effective_health(own_after) or 0)
            if own_after.health == 0:
                return None
        elif removed or followup or needed:
            own_after, healed = _restore(own_after, damage)
            gain += healed * (1.45 if needed else .72)
            if healed and _threat(line.enemy, line.own, own_hero) and not _threat(foe.survivors, ally.survivors, own_after):
                gain += 4.2
    if removed or followup:
        gain += min(3.2, .24 * foe.health_lost + .82 * foe.shields + 1.1 * foe.reborn_used)
    if removed >= 2:
        gain += 3.2 + 1.7 * (removed - 2)
    if removed >= 3 and len(line.enemy) >= 4:
        gain += 3.0 + .26 * attack_removed
    gain += _removal_prevention(line, own_hero, foe.survivors, ally.survivors, own_after)
    reopening = (not line.opponent_secret_count and line.locations and (ally.removed or ally.reborn_used)
                 and any(location.reopens_after_death for location in line.locations))
    collateral = sum(2.0 + .78 * (unit.attack or 0) + .46 * (unit.health or 0) + unit.engine
                     for unit in ally.removed)
    collateral += .40 * ally.health_lost + 1.6 * ally.shields + 1.65 * ally.reborn_used
    collateral += (2.0 if (_effective_health(own_after) or 0) <= 7 else 1.05) * own_face
    if board is None and (gain <= 0 or gain <= collateral) and enemy_after.health != 0 and not reopening:
        return None
    if removed:
        area_reason = f'范围效果预计清掉 {removed} 个敌方随从，减少 {attack_removed} 点场攻。'
        engines = sorted((unit for unit in foe.removed if _key_enemy(unit)), key=lambda unit: unit.engine, reverse=True)
        if engines:
            area_reason += _stop_engine(engines[0])
    elif foe.shields:
        area_reason = f'范围效果打掉 {foe.shields} 个敌方圣盾，便于后续清场。'
    elif foe.reborn_used:
        area_reason = f'范围效果消耗 {foe.reborn_used} 个敌方复生。'
    elif foe.health_lost:
        area_reason = '仅削弱敌方随从，需配合后续交换。' if followup else '同时削弱敌方随从。'
    else:
        area_reason = ''
    if enemy_face:
        area_reason += f'对敌方英雄造成 {enemy_face} 点伤害。'
    if healed:
        area_reason += f'吸血预计恢复 {healed} 点生命。'
    if ally.removed:
        area_reason += f'会同时损失 {len(ally.removed)} 个己方随从。'
    if reopening:
        area_reason += '友方随从死亡还可重新开启大地之末号。'
    if own_face:
        area_reason += f'我方英雄会受到 {own_face} 点伤害。'
    if effect.extra:
        area_reason += f'下回合会锁定 {effect.extra} 点法力。'
    result = _played(line, option, ally.survivors, foe.survivors, enemy_after,
                     own_hero=own_after, value=value + gain - collateral - .82 * effect.extra, healing=healed,
                     reason=reason + area_reason, priority=8 if removed >= 3 else None)
    if option.kind == 'SPELL' and enemy_face:
        result.actions[-1].update(spell_damage=effect.amount, spell_overkill=max(0, effect.amount - enemy_face))
    return result


def _targeted_spells(line, option, own_hero, synergy, combo_reason, *, body_value=0):
    effect = option.effect
    candidates = tuple(unit for unit in line.enemy if _damageable(unit) and unit.health is not None
                       and ('elusive' not in unit.tags or option.kind == 'MINION') and unit.entity is not None)
    if effect.role == 'splash':
        candidates = (*candidates, line.enemy_hero) if _damageable(line.enemy_hero) and line.enemy_hero.health is not None else candidates
    for victim in _targeted(option, candidates):
        if effect.role == 'splash':
            primary = _reborn(victim, _hurt(victim, effect.amount))
            incoming = tuple(unit for unit in line.enemy if unit.entity != victim.entity)
            secondary = _sweep(incoming, Effect('damage', effect.extra))
            survivors = {unit.entity: unit for unit in secondary.survivors}
            if not victim.hero and primary.health != 0:
                survivors[primary.entity] = primary
            enemy = tuple(survivors[unit.entity] for unit in line.enemy if unit.entity in survivors)
            enemy_hero = primary if victim.hero else _hurt(line.enemy_hero, effect.extra)
            removed = (*secondary.removed, victim) if not victim.hero and primary.health == 0 else secondary.removed
            face = (_effective_health(line.enemy_hero) or 0) - (_effective_health(enemy_hero) or 0)
            removed_attack = sum(unit.attack or 0 for unit in removed)
            value = sum(_removed_value(unit) for unit in removed) + .9 * face
            if removed:
                value += min(2.4, .24 * secondary.health_lost + .82 * secondary.shields + 1.1 * secondary.reborn_used)
            if not victim.hero and primary.health and _finishing_options(line, option, victim, primary):
                value += .4 * max(0, victim.health - primary.health)
            value += _removal_prevention(line, own_hero, enemy, line.own, own_hero)
            if value <= 0 and enemy_hero.health != 0:
                continue
            reason = f'主目标承受 {effect.amount} 点伤害，其余敌人各承受 {effect.extra} 点伤害。'
            if removed:
                reason += f'预计清掉 {len(removed)} 个敌方随从，削减 {removed_attack} 点场攻。'
            engine = max(removed, key=lambda unit: unit.engine, default=None)
            if engine:
                reason += _stop_engine(engine)
        else:
            enemy_hero = line.enemy_hero
            if effect.role == 'transform':
                transformed = replace(victim, card_id=None, attack=effect.amount, health=effect.extra, armor=0,
                                      max_health=effect.extra, tags=frozenset(effect.grants), engine=0.0,
                                      engine_reason='', engine_kind='', attacks=0, printed_attack=effect.amount,
                                      printed_health=effect.extra, name='变形后的随从')
                reason = f'变形为 {effect.amount}/{effect.extra} 随从，去除原效果。'
            else:
                attack = victim.printed_attack if victim.printed_attack is not None else victim.attack
                health = victim.health
                if victim.printed_health is not None and victim.max_health is not None:
                    health = max(0, victim.printed_health - max(0, victim.max_health - victim.health))
                transformed = replace(victim, attack=attack, health=health, engine=0.0, engine_reason='',
                                      engine_kind='', tags=frozenset({'silenced'}))
                if effect.amount:
                    transformed = _hurt(transformed, effect.amount)
                reason = '沉默该随从的持续效果和附加能力。'
                if 'frozen' in victim.tags and transformed.health and transformed.attack:
                    if line.forecasting:
                        reason += f'若该随从届时仍被冻结，沉默也会解冻，并让它恢复 {transformed.attack} 点场攻。'
                    else:
                        reason += f'同时解除冻结，目标会恢复 {transformed.attack} 点可用攻击力。'
            value = 1.8 * victim.engine + max(0, _enemy_value(victim) - _enemy_value(transformed))
            value += (2.5 if transformed.health == 0 else 0) + (1.8 if 'taunt' in victim.tags and 'taunt' not in transformed.tags else 0)
            if 'frozen' in victim.tags and transformed.health:
                value -= .5 * (transformed.attack or 0)
            if 'taunt' in victim.tags and 'taunt' not in transformed.tags:
                value += min(4, sum(unit.attack or 0 for unit in line.own if unit.attacks) * .52)
            if value <= 1.4:
                continue
            enemy = _remaining(line.enemy, transformed)
            reason += _stop_engine(victim)
        yield _played(line, option, enemy=enemy, hero=enemy_hero, value=value + synergy + body_value,
                      label=f'打出{option.name} → {victim.name}', reason=reason + combo_reason, target=victim.entity,
                      priority=10 if _key_enemy(victim) else None)


def _boosted(unit, effect):
    return replace(unit, attack=unit.attack + effect.amount, health=unit.health + effect.extra,
                   tags=unit.tags.union(effect.grants))


def _rearm(hero, attack, tags, weapon=None):
    """Project an attack change without resetting hero attack usage or target restrictions."""
    attacks = 0
    if attack > 0 and hero.health and not tags.intersection({'frozen', 'cant_attack', 'dormant'}):
        if hero.attack_permitted and hero.attacks_used is not None:
            total = 4 if 'mega_windfury' in tags else 2 if 'windfury' in tags else 1
            attacks = max(0, total - hero.attacks_used)
        else:
            attacks = hero.attacks
        if weapon:
            attacks = min(attacks, min(1, hero.attacks) if weapon.opaque else weapon.durability)
    # A hero with zero Attack had no target list. Regaining Attack can only
    # unlock it if the parser confirmed this was the missing requirement.
    targets = None if attacks and hero.attack == 0 and hero.attack_permitted and not hero.targets else hero.targets
    return replace(hero, attack=attack, attacks=attacks, tags=tags, weapon=weapon, targets=targets)


def _equip_weapon(line, option, hero, weapon, synergy):
    if any(action.get('equipment') for action in line.actions):
        return None
    current = hero.weapon
    old_attack = current.attack if current else 0
    old_tags = current.tags if current else frozenset()
    attack = max(0, (hero.attack or 0) - old_attack) + weapon.attack
    new_hero = _rearm(hero, attack, (hero.tags - old_tags) | weapon.tags, weapon)
    if weapon.opaque or current and current.opaque or hero.attack is None:
        new_hero = replace(new_hero, attacks=0)
    if new_hero.attacks:
        reason = f'装备后英雄攻击力为 {attack}，本回合有 {new_hero.attacks} 次攻击机会。'
    else:
        reason = '装备武器，为后续回合留主动进攻手段。'
    if option.weapon_overload:
        reason += f'下回合会锁定 {option.weapon_overload} 点法力。'
    # The actual attack windows and replacing an existing weapon are scored
    # together from the resulting board in _searched.
    value = 1.2 + .16 * weapon.attack + synergy - .72 * option.weapon_overload
    label = f'装备{option.name}' if option.kind == 'WEAPON' else f'使用{option.name}装备匕首'
    return _played(line, option, value=value, label=label, reason=reason, own_hero=new_hero, priority=5)


def _attack_buff(line, option, hero, synergy):
    effect = option.effect
    if effect.scope == 'weapon':
        if not hero.weapon or hero.weapon.opaque or hero.attack is None:
            return
        weapon = replace(hero.weapon, attack=hero.weapon.attack + effect.amount, durability=hero.weapon.durability + effect.extra)
        updated = _rearm(hero, hero.attack + effect.amount, hero.tags, weapon)
        yield _played(line, option, value=2.6 + .9 * effect.amount * max(1, updated.attacks) + .8 * effect.extra + synergy,
                      reason=f'强化已装备武器。英雄攻击力提高到 {updated.attack}。', own_hero=updated)
        return
    targets = (hero,) if effect.scope == 'own_hero' else (hero, *line.own)
    for target in _targeted(option, targets, allow_new=True):
        if target.entity is None or target.attack is None or not target.health or target.tags.intersection({'elusive', 'dormant'}):
            continue
        if target.hero:
            updated = _rearm(target, target.attack + effect.amount, target.tags, target.weapon)
            if effect.heal:
                updated = replace(updated, armor=updated.armor + effect.heal)
        else:
            updated = replace(target, attack=target.attack + effect.amount,
                              temporary_attack=target.temporary_attack + effect.amount)
        if not updated.attacks and not effect.heal:
            continue
        label = f'{"使用" if option.kind == "POWER" else "打出"}{option.name}'
        if effect.scope == 'friendly_character':
            label += f' → {target.name}'
        reason = f'本回合攻击力提高到 {updated.attack}。'
        if updated.attacks:
            reason += f'还有 {updated.attacks} 次攻击机会。'
        if effect.heal:
            reason += f'获得 {effect.heal} 点护甲。'
        value = 1.4 * (updated.attack * updated.attacks - target.attack * target.attacks) + .8 * effect.heal + synergy
        yield _played(line, option, line.own if target.hero else _remaining(line.own, updated), value=value,
                      label=label, reason=reason, own_hero=updated if target.hero else None,
                      target=target.entity if effect.scope == 'friendly_character' else None, priority=5)


def _coin_supports_weapon(hand, hero, mana, available):
    if not hero.entity or not (hero.attacks or hero.attack_permitted and hero.attacks_used is not None):
        return False
    buffs = [option for option in hand if option.effect.role == 'buff'
             and option.effect.scope in {'weapon', 'own_hero', 'friendly_character'}
             and (option.targets is None or hero.entity in option.targets)]
    if hero.weapon and not hero.weapon.opaque and any(mana < buff.cost <= available for buff in buffs):
        return True
    equips = [option for option in hand if option.weapon and not option.weapon.opaque or option.effect.role == 'equip']
    return any(mana < equip.cost + buff.cost <= available for equip in equips for buff in buffs)


def _affords_damage(option, mana, target):
    return (option.usable and option.cost <= mana and option.effect.role == 'damage'
            and option.effect.scope not in AREA_SCOPES and option.effect.scope != 'face'
            and (option.targets is None or target.entity in option.targets)
            and (option.kind == 'MINION' or 'elusive' not in target.tags))


def _finishing_options(line, playing, target, hit):
    if hit.health is None:
        return False
    remaining = line.mana - playing.cost
    target_hp = hit.health + hit.armor
    taunts = {unit.entity for unit in line.enemy if 'taunt' in unit.tags and _damageable(unit)}
    if 'divine_shield' not in hit.tags and 'reborn' not in hit.tags:
        if any(option.index != playing.index and _affords_damage(option, remaining, hit)
               and option.effect.amount >= target_hp for option in line.hand):
            return True
        if line.forecasting and target.attack is None:
            return False
        actors = (*line.own, *((line.own_hero,) if line.own_hero is not None else ()))
        return any(actor.attacks and actor.attack and ('poisonous' in actor.tags or actor.attack >= target_hp)
                   and not actor.tags.intersection({'frozen', 'dormant'})
                   and _attackable(actor, target, taunts, line.cleared_taunts) for actor in actors)
    return False


def _lifesteal_survival_buffer(line, hero, enemies_after, allies_after, healed):
    before_attack = _incoming_field_attack(line.enemy, line.own)
    after_attack = _incoming_field_attack(enemies_after, allies_after)
    before_health, after_health = _effective_health(hero), _effective_health(healed)
    if None in (before_attack, after_attack, before_health, after_health):
        return 0.0
    before_margin = before_health - before_attack
    if before_margin > 3:
        return 0.0
    before_buffer = min(6, max(0, before_margin - 1))
    after_buffer = min(6, max(0, after_health - after_attack - 1))
    return .88 * max(0, after_buffer - before_buffer)


def _friendly_lifesteal_lines(line, option, hero, synergy):
    effect = option.effect
    if option.card_id not in _DEATH_STRIKE_IDS or not effect.lifesteal or line.opponent_secret_count:
        return
    health = _effective_health(hero)
    threat = _incoming_field_attack(line.enemy, line.own)
    if health is None or health > max(7, (threat or 0) + 3) or _healing_converted(line.own):
        return
    for target in line.own:
        if (target.entity is None or not target.health or _damage_multiplier(target) == 1
                or not _damageable(target) or target.tags.intersection({'elusive', 'divine_shield', 'DEATHRATTLE'})):
            continue
        # An existing friendly target needs the actual client option. Only the
        # exact any-minion spell may use this known newly played body in a plan.
        if target.entity not in (option.targets or ()) and 'projected' not in target.tags and not line.forecasting:
            continue
        damage = effect.amount * _damage_multiplier(target)
        struck = _reborn(target, _hurt(target, effect.amount))
        healed, restored = _restore(hero, damage)
        if not restored:
            continue
        board = _remaining(line.own, struck)
        resulting_threat = _incoming_field_attack(line.enemy, board)
        remaining = _effective_health(healed)
        prevents_lethal = (threat is not None and resulting_threat is not None
                           and threat >= health and resulting_threat < remaining)
        if resulting_threat is not None and resulting_threat >= remaining:
            continue
        lost = _standing_value(target, len(line.enemy))
        if struck.health:
            lost = max(0, lost - _standing_value(struck, len(line.enemy)))
        elif 'projected' in target.tags and len(line.own) == 1:
            lost += 3.4  # Undo the bonus for temporarily filling an empty board.
        recovered_value = restored * (1.64 if health <= 10 else 1.20) + (7.2 if prevents_lethal else 0)
        recovered_value += _lifesteal_survival_buffer(line, hero, line.enemy, board, healed)
        reason = f'对己方{target.name}的伤害翻倍至 {damage} 点，吸血恢复 {restored} 点生命。'
        if struck.health == 0:
            reason += f'这次会牺牲该随从，换取英雄回到 {healed.health} 血。'
        if prevents_lethal:
            reason += '回复后可以扛住当前可见的敌方场攻。'
        planned = _played(line, option, own=board, own_hero=healed, value=recovered_value - lost + synergy,
                          label=f'打出{option.name} → 己方{target.name}', reason=reason,
                          target=target.entity, healing=restored, priority=11 if prevents_lethal else None)
        planned.actions[-1]['friendly_lifesteal'] = 'sacrifice' if struck.health == 0 else 'damaged'
        yield planned


def _can_hit_hero(option, hero, *, forecasting=False):
    if (option.effect.role != 'damage' or option.effect.scope not in {'enemy', 'face'}
            or not hero.health or hero.entity is None or not _damageable(hero)):
        return False
    if option.targets is None:
        return option.effect.scope == 'face' or (forecasting and 'elusive' not in hero.tags)
    return hero.entity in option.targets and 'elusive' not in hero.tags


def _direct_hit(line, option, synergy=0):
    hero = line.enemy_hero
    hit = _hurt(hero, option.effect.amount)
    face = 0 if 'divine_shield' in hero.tags else option.effect.amount
    value = face * (1.2 if option.kind == 'POWER' else .84) if face else .65
    reason = f'对敌方英雄造成 {face} 点伤害。' if face else '先打掉敌方英雄的圣盾。'
    result = _played(line, option, hero=hit, value=value + synergy,
                     label=f'{"使用" if option.kind == "POWER" else "打出"}{option.name} → 敌方英雄',
                     reason=reason, target=hero.entity)
    if option.kind == 'SPELL':
        result.actions[-1]['spell_damage'] = face
        if face > _effective_health(hero):
            result.actions[-1]['spell_overkill'] = face - _effective_health(hero)
    return result


def _powered(line, option):
    if option.kind != 'SPELL' or option.effect.role not in {'damage', 'random_damage', *_BURSTS}:
        return option
    power = sum(u.spell_power for u in (*line.own, line.own_hero)
                if u.health and not u.tags.intersection({'silenced', 'dormant'}))
    if not power:
        return option
    effect = option.effect
    # Missile spells add missiles. Repeated individual blasts gain damage per hit.
    if effect.role == 'missiles' or option.card_id == 'WW_405':
        return replace(option, effect=replace(effect, extra=effect.extra + power))
    return replace(option, effect=replace(effect, amount=effect.amount + power))


def _burst_play(line, option, value, reason=''):
    """Resolve forced hits in order. Pause at the first ambiguous target."""
    effect = option.effect
    face, board = line.enemy_hero, line.enemy
    lowest = effect.role == 'lowest'
    damage, hits = effect.amount, effect.extra
    if effect.role == 'corpse_hits':
        hits = min(5, line.corpses or 0)
        if hits:
            line = replace(line, corpses=line.corpses - hits)
            reason += f'使用 {hits} 份残骸。'
    if not hits or not face.health or not line.ghoul_conditions_known or option.targets:
        if option.kind == 'MINION':
            return _played(line, option, value=value, reason=reason + '触发条件待确认。')
        return None
    if effect.lifesteal or 'LIFESTEAL' in option.traits:
        if _healing_converted(line.own):
            return None
    total = 0
    chance = None
    for remaining in range(hits, 0, -1):
        enemies = _ghoul_enemies(board)
        if lowest and any(u.health is None for u in enemies):
            return None
        targets = (face, *enemies)
        if lowest:
            low = min(u.health for u in targets)
            targets = tuple(u for u in targets if u.health == low)
        if len(targets) > 1:
            # A tie among minions does not make the hero a valid target.
            chance = (remaining, damage) if face in targets else (0, damage)
            reason += ('生命值并列最低，目标随机。' if lowest else '伤害随机分配。') + '结算后重新规划。'
            break
        target = targets[0]
        hit = _hurt(target, damage)
        if target.hero:
            if not target.tags.intersection({'divine_shield', 'immune'}):
                total += damage
            face = hit
            if not face.health:
                break
        else:
            board = _remaining(board, _reborn(target, hit))
            if not hit.health and 'DEATHRATTLE' in target.tags and remaining > 1:
                chance = (0, damage)
                reason += '先确认亡语，再重新规划。'
                break
    if total:
        reason += ('敌方英雄生命值最低，' if lowest else '敌方英雄是唯一目标，') + f'打脸 {total} 点。'
    elif chance is None:
        reason += '按最低生命值逐次结算，优先命中随从。' if lowest else '结算后核对实际伤害。'
    value += total + .5 * sum(_removed_value(u) for u in line.enemy if u not in board)
    if chance is not None:
        value += .55 * chance[0] * damage
        line = replace(line, random_pending=True)
    result = _played(line, option, enemy=board, hero=face, value=value, reason=reason)
    action = result.actions[-1]
    if option.kind == 'SPELL' and total:
        action['spell_damage'] = total
        action['spell_overkill'] = max(0, total - _effective_health(line.enemy_hero))
    if chance is not None:
        action['random_hits'] = chance
    return result


def _spell_finish(line):
    """Check actual hand copies before the value beam can prune cheap burn."""
    hero = line.enemy_hero
    spells = [powered for o in line.hand if o.kind == 'SPELL' and o.usable and o.cost <= line.mana
              and o.play_error in {'', 'NONE'}
              and _can_hit_hero(o, hero) and not o.effect.draw and (powered := _powered(line, o)).effect.amount > 0]
    if not spells:
        return None, 0
    # At most 2**10 subsets. A shield consumes the smallest hit first.
    shield = 'divine_shield' in hero.tags
    spells.sort(key=lambda o: (o.effect.amount if shield else 0, o.cost, o.index))
    hp = _effective_health(hero)
    best, route, maximum = None, (), 0
    for size in range(1, len(spells) + 1):
        for subset in combinations(spells, size):
            cost = sum(o.cost for o in subset)
            if cost > line.mana:
                continue
            total = sum(o.effect.amount for o in subset) - (subset[0].effect.amount if shield else 0)
            maximum = max(maximum, total)
            rank = cost, size, -total
            if total >= hp and (best is None or rank < best):
                best, route = rank, subset
    if not route:
        return None, maximum
    for spell in route:
        line = _direct_hit(line, spell)
    return line, maximum


def _choices(line, option, own_hero):
    if option.cost > line.mana or not option.usable or line.used_power and option.kind == 'POWER':
        return
    option = _powered(line, option)
    if option.effect.role == 'damage' and option.effect.amount == 0:
        return
    if option.effect.role == 'armed_hit' and own_hero.weapon:
        option = replace(option, effect=replace(option.effect, role='damage'))
    if option.kind == 'LOCATION':
        if placed := _place_location(line, option):
            yield placed
        return
    effect = option.effect
    role = effect.role
    synergy, combo_reason = _synergy(line, option)
    if option.kind == 'MINION':
        if len(line.own) >= BOARD_LIMIT:
            return
        tags = frozenset(t.lower() for t in option.traits if t in _MINION_KEYWORD_VALUE) | {'projected'}
        tags |= option.traits.intersection({'DEATHRATTLE', 'BATTLECRY', 'RUSH'})
        source = option.entity if option.entity is not None else ('planned', option.index)
        reborn = ('DEATHRATTLE' in option.traits and any(unit.card_id == 'VAC_436' and
                  not unit.tags.intersection({'silenced', 'dormant'}) and unit.health != 0 for unit in line.own))
        if reborn:
            tags |= {'reborn'}
        attacks = (2 if 'windfury' in tags else 1) if option.attack and tags.intersection({'rush', 'charge'}) else 0
        if 'MISDIRECT' in option.traits:
            tags |= {'misdirect'}
        healed_buff = role == 'healed_buff' and (line.healed_this_turn or line.heal_pending)
        attack = option.attack + (effect.amount if healed_buff else 0)
        health = option.health + (effect.extra if healed_buff else 0)
        body = Unit(source, option.card_id, option.name, attack, health, 0, tags, attacks=attacks,
                    rush_only='rush' in tags and 'charge' not in tags, max_health=health)
        empty = not any('dormant' not in unit.tags for unit in line.own)
        value = _standing_value(body, len(line.enemy)) + option.quality_bonus + (3.4 if empty else 0.0)
        if option.cost >= 6:
            reason = f'{attack}/{health} 的身材提供持续场攻，节省手牌和场位。'
        else:
            reason = f'先用 {attack}/{health} 随从建立场面。' if empty else '补充场上随从，保持站场压力。'
        if healed_buff:
            reason = (f'确认吸血实际恢复生命后再出，战吼可强化为 {attack}/{health}。' if line.heal_pending else
                      f'本回合已恢复生命，战吼强化为 {attack}/{health}。') + reason
        if option.quality_reasons:
            reason += '另外有' + '、'.join(option.quality_reasons[:2]) + '。'
        if 'taunt' in tags and option.health > 0 and _outmatched(line.own, line.enemy):
            value += min(3.0, option.health * .65)
            reason += '当前场面承压，先用嘲讽挡住敌方攻击。'
        if combo_reason:
            reason += combo_reason
        elif 'COMBO' in option.traits and empty and not line.played:
            reason += '空场优先站场，可以放弃本次连击。'
        if reborn:
            value += 1.7
            reason += '脆骨海盗可给该亡语随从复生。'
        board = (*line.own, body)
        base = replace(line, own=board)
        if role == 'return_enemy' and option.targets:
            for unit in _targeted(option, line.enemy):
                if not _damageable(unit):
                    continue
                # Returning a minion does not trigger Reborn or Deathrattle.
                remaining = tuple(u for u in line.enemy if u.entity != unit.entity)
                played = _played(base, option, enemy=remaining, value=value + .8 * _removed_value(unit),
                                 label=f'打出{option.name} → {unit.name}', target=unit.entity,
                                 reason='战吼将敌方随从移回手牌。' + ('解除嘲讽后再打脸。' if 'taunt' in unit.tags else ''))
                yield replace(played, unresolved_enemy_death=line.unresolved_enemy_death)
            return
        if role in _BURSTS:
            if result := _burst_play(base, option, value + synergy, reason):
                yield result
            return
        if option.abilities:
            for ability in option.abilities:
                for impact in _ability_projections(base, own_hero, ability, source=source):
                    target = f' → {impact.target.name}' if impact.target else ''
                    planned = _played(_update_projection(base, impact), option, value=value + synergy + impact.value,
                                      label=f'打出{option.name} → 选择{ability.name}{target}',
                                      reason=reason + impact.reason, target=impact.target.entity if impact.target else None)
                    planned.actions[-1]['effect_card_id'] = ability.card_id
                    if ability.kind == 'random_damage' and impact.random_pending:
                        planned.actions[-1]['random_hits'] = (ability.amount, 1)
                    yield planned
            return
        if effect.scope in AREA_SCOPES:
            if result := _area_play(line, option, own_hero, board=board, value=value + synergy, reason=reason):
                yield result
            return
        if role == 'silence':
            targeted = list(_targeted_spells(base, option, own_hero, synergy, combo_reason, body_value=value))
            if targeted:
                yield from targeted
                return
        if role == 'summon':
            summoned = _summoned(board, option)
            if summoned:
                reason += f'战吼可额外召唤 {len(summoned)} 个随从。'
            yield _played(line, option, (*board, *summoned), value=value + synergy + 1.1 * len(summoned), reason=reason)
            return
        if role == 'buff':
            candidates = [unit for unit in _targeted(option, line.own) if unit.attack is not None and unit.health
                          and _damageable(unit) and unit.entity is not None]
            for target in candidates:
                updated = _boosted(target, effect)
                yield _played(line, option, _remaining(board, updated),
                              value=value + synergy + 1.05 * effect.amount + .6 * effect.extra,
                              label=f'打出{option.name} → {target.name}',
                              reason=reason + f'战吼使{target.name}获得 +{effect.amount}/+{effect.extra}。',
                              target=target.entity)
            if candidates:
                return
        if role in {'damage', 'destroy'}:
            planned = False
            impacts = _damage_enemy_minions(base, own_hero, effect, targets=option.targets,
                                           lifesteal='LIFESTEAL' in option.traits) if effect.scope != 'face' else ()
            for impact in impacts:
                planned = True
                yield _played(_update_projection(base, impact), option, value=value + synergy + impact.value,
                              label=f'打出{option.name} → {impact.target.name}', reason=reason + '战吼可' + impact.reason,
                              target=impact.target.entity)
            enemy_hero = line.enemy_hero
            if (role == 'damage' and effect.scope != 'minion' and _damageable(enemy_hero) and enemy_hero.health is not None
                    and (effect.scope == 'face' or line.forecasting
                         or option.targets is not None and enemy_hero.entity in option.targets)):
                planned = True
                hit = _hurt(enemy_hero, effect.amount)
                yield _played(line, option, board, hero=hit, value=value + synergy + max(0, effect.amount - .15),
                              label=f'打出{option.name} → 敌方英雄', reason=reason + '战吼可压低对方英雄血线。',
                              target=enemy_hero.entity)
            if planned:
                return
        if option.targets:
            reason += '有可选目标，请按牌面和实际目标确认。'
        if role == 'resource' and not option.generated_count:
            drawn = min(max(0, HAND_LIMIT - line.hand_count + 1), _resource_quantity(line, option, effect.amount))
            if drawn:
                reason += f'战吼可补充 {drawn} 张牌。'
            elif effect.scope == 'deck' and line.deck_count == 0:
                if (_effective_health(own_hero) or 0) <= 1:
                    return
                reason += '当前牌库无牌可抽。'
        yield _played(line, option, board, value=value + synergy, reason=reason,
                      resource=effect.amount if role == 'resource' else 0)
        return
    if role in _BURSTS:
        if result := _burst_play(line, option, synergy):
            yield result
        return
    if role == 'shield_excavate':
        yield from _excavate_shield(line, option, synergy)
        return
    if role == 'discover_summon':
        if len(line.own) < BOARD_LIMIT and not option.targets:
            staged = replace(line, random_pending=True)
            reason = '开启已获得的宝藏，保留一个召唤位。等待炉石显示元素候选，再评价召唤目标和另外两张牌。'
            yield _played(staged, option, value=6.0 + synergy, reason=reason, resource=2)
        return
    if role == 'summon_attack':
        if result := _ghoul_night(line, option, synergy):
            yield result
        return
    if effect.scope in AREA_SCOPES:
        if not option.targets and (result := _area_play(line, option, own_hero, value=synergy, reason=combo_reason)):
            yield result
        return
    if role == 'random_damage':
        if option.targets:
            return
        converted = effect.lifesteal and _healing_converted(line.own)
        if converted and (_effective_health(own_hero) or 0) <= effect.amount:
            return
        impact = _random_damage(line, own_hero, effect.amount,
                                lifesteal=effect.lifesteal, uncertain=bool(line.opponent_secret_count))
        value, reason = impact.value, impact.reason
        reason = reason.removesuffix('结算后重新规划。')
        if effect.summon_cost and impact.enemy_hero.health != 0:
            if len(line.own) < BOARD_LIMIT:
                # Use a conservative standing value for the mana band.
                # The exact summoned minion and its effects are unknown.
                attack = max(1.0, min(8.0, effect.summon_cost * .75))
                health = max(1.0, min(8.0, effect.summon_cost * .88))
                value += _body_value(attack, health) + (3.4 if not line.own else 0.0)
                reason += f'有空位时再随机召唤一名 {effect.summon_cost} 费随从，预计增加约 {attack:g} 点场攻。'
                impact = replace(impact, random_pending=True, estimated_own_attack=attack)
            else:
                reason += '己方场位已满，仅结算伤害和吸血。'
        if converted:
            reason += '当前治疗会转为伤害，请留意自身血量。'
            value -= effect.amount
        if impact.random_pending:
            reason += '结算后重新规划。'
        result = _played(_update_projection(line, impact), option, value=value + synergy, reason=reason + combo_reason)
        if impact.random_pending and _ghoul_enemies(line.enemy):
            result.actions[-1]['random_hits'] = (effect.amount, 1)
        yield result
        return
    if role in {'splash', 'silence', 'transform'}:
        yield from _targeted_spells(line, option, own_hero, synergy, combo_reason)
        return
    if role in {'destroy', 'damage'}:
        if effect.lifesteal and _healing_converted(line.own):
            return
        yield from _friendly_lifesteal_lines(line, option, own_hero, synergy)
        for victim in _targeted(option, line.enemy):
            if effect.scope == 'face' or not _damageable(victim) or 'elusive' in victim.tags or victim.health is None:
                continue
            hit = _reborn(victim, replace(victim, health=0) if role == 'destroy' else _hurt(victim, effect.amount))
            stripped_reborn = 'reborn' in victim.tags and 'reborn' not in hit.tags
            shield = 'divine_shield' in victim.tags and 'divine_shield' not in hit.tags
            lifesteal = (effect.amount * _damage_multiplier(victim)
                         if effect.lifesteal and not shield and not line.opponent_secret_count else 0)
            if hit.health != 0 and not stripped_reborn:
                immediate_recovery = bool(lifesteal and own_hero.max_health is not None and own_hero.health is not None
                                          and own_hero.health < min(own_hero.max_health, 11))
                if hit == victim or not (_finishing_options(line, option, victim, hit) or immediate_recovery):
                    continue
                board_damage = max(0, (victim.health or 0) - (hit.health or 0))
                value = .50 + (.72 if shield else min(1.6, .23 * board_damage))
            else:
                value = 2.30 if stripped_reborn else _removed_value(victim)
            if hit.health == 0:
                reason = f'消灭{victim.name}，削减 {victim.attack or 0} 点场攻。' + _stop_engine(victim)
            elif stripped_reborn:
                reason = '先消耗这张随从的复生，仍需进一步解场。'
            else:
                reason = '先打掉圣盾，留出后续解场窗口。' if shield else '先削弱目标，再用后续伤害或交换解场。'
            survivors = _remaining(line.enemy, hit)
            healed, restored, recovery, urgent = _heal_removal(own_hero, effect.heal + lifesteal,
                                                              line.own, line.enemy, survivors)
            value += _removal_prevention(line, own_hero, survivors, line.own, healed)
            if lifesteal:
                value += _lifesteal_survival_buffer(line, own_hero, survivors, line.own, healed)
            if restored:
                reason += f'同时为我方英雄恢复 {restored} 点生命。'
                if urgent:
                    reason += '当前血线接近对方场攻，优先解场并回血。'
            yield _played(line, option, enemy=survivors, value=value + synergy + recovery, own_hero=healed if restored else None,
                          label=f'{"使用" if option.kind == "POWER" else "打出"}{option.name} → {victim.name}',
                          reason=reason + combo_reason, target=victim.entity,
                          priority=12 if urgent else 10 if hit.health == 0 and _key_enemy(victim) else None)
        if _can_hit_hero(option, line.enemy_hero, forecasting=line.forecasting):
            yield _direct_hit(line, option, synergy)
        return
    if role == 'summon':
        occupants = _summoned(line.own, option)
        if occupants:
            if effect.scope == 'temporary_ghoul':
                reason = f'召唤 {effect.summon_body[0]}/1 食尸鬼，能立即攻击，回合结束时死亡。'
                yield _played(line, option, (*line.own, *occupants), value=1.15 + synergy, reason=reason)
                return
            value = sum(_standing_value(unit, len(line.enemy)) for unit in occupants)
            value += sum(_MINION_KEYWORD_VALUE[tag][0] for tag in effect.grants) * len(occupants)
            if not any('dormant' not in unit.tags for unit in line.own):
                value += 3.4
            attack = _field_attack(occupants)
            size = f' {effect.summon_body[0]}/{effect.summon_body[1]}' if effect.summon_body else ''
            reason = f'召唤 {len(occupants)} 个{size} 随从站场。'
            if len(occupants) < effect.amount:
                reason += '按当前空余场位计算。'
            if attack is not None:
                reason += f'可增加 {attack} 点场攻。'
            else:
                reason += '召唤体身材待结算确认。'
            yield _played(line, option, (*line.own, *occupants), value=value + synergy, reason=reason + combo_reason)
        return
    if role == 'heal':
        candidates = (own_hero,) if effect.scope == 'own_hero' else (own_hero, *line.own)
        for target in _targeted(option, candidates):
            if target.entity is None or target.tags.intersection({'elusive', 'dormant'}):
                continue
            healed, recovered = _restore(target, effect.amount)
            if not recovered:
                continue
            value = recovered * (1.45 if target.hero and (target.health or 0) <= 10 else .85)
            label = f'{"使用" if option.kind == "POWER" else "打出"}{option.name}'
            target_id = target.entity if effect.scope == 'friendly_character' else None
            if target_id is not None:
                label += f' → {target.name}'
            yield _played(line, option, own=line.own if target.hero else _remaining(line.own, healed),
                          own_hero=healed if target.hero else None, value=value + synergy, healing=recovered,
                          label=label, reason=f'为{target.name}恢复 {recovered} 点生命。', target=target_id)
        return
    if role == 'buff':
        if effect.scope in {'friendly_character', 'own_hero', 'weapon'}:
            yield from _attack_buff(line, option, own_hero, synergy)
            return
        if effect.scope == 'friendly_board':
            eligible = tuple(unit for unit in line.own if unit.attack is not None and unit.health
                             and 'dormant' not in unit.tags)
            if eligible:
                own = tuple(_boosted(unit, effect) if unit in eligible else unit for unit in line.own)
                value = sum(1.1 * effect.amount + .72 * effect.extra + (.5 if unit.attacks else 0) for unit in eligible)
                yield _played(line, option, own, value=value + synergy,
                              reason=f'强化 {len(eligible)} 个己方随从，增加 {len(eligible) * effect.amount} 点场攻。' + combo_reason)
            return
        for target in _targeted(option, line.own, allow_new=True):
            if target.entity is None or target.attack is None or not target.health or target.tags.intersection({'elusive', 'dormant'}):
                continue
            updated = _boosted(target, effect)
            value = 3.3 + .8 * effect.amount + .55 * effect.extra + (.65 if target.attacks else 0)
            if 'taunt' in effect.grants and 'taunt' not in target.tags:
                value += 3.1 if _threat(line.enemy, line.own, own_hero) else 1.3
            yield _played(line, option, _remaining(line.own, updated), value=value + synergy,
                          label=f'打出{option.name} → {target.name}', reason='强化已有随从，扩大站场优势。' + combo_reason,
                          target=target.entity)
        return
    if role == 'resource' or option.generated_count:
        damage = _draw_damage(option)
        health = _effective_health(own_hero)
        if damage and (health is None or health <= damage):
            return
        count = _resource_quantity(line, option, effect.amount)
        if count and (line.hand_count < HAND_LIMIT or option.kind == 'SPELL'):
            health_after = _hurt(own_hero, damage) if damage else None
            if health_after and _threat(line.enemy, line.own, health_after) and not _threat(line.enemy, line.own, own_hero):
                return
            cost = damage * (3.2 if damage and health <= 9 else .65)
            usable_copies = min(count, max(0, HAND_LIMIT - line.hand_count + (option.kind == 'SPELL')))
            supplies = line.hand_count - int(option.kind == 'SPELL')
            danger = _threat(line.enemy, line.own, health_after or own_hero)
            can_develop = not _outmatched(line.own, line.enemy)
            known_supply = any(card is not None for card in option.generated)
            value = (.7 + min(1.55, .52 * (usable_copies - 1))) if not known_supply else (
                2.75 + min(2.4, .90 * (usable_copies - 1)))
            need = (3.0 if supplies <= 1 else 1.55) if supplies <= 2 and can_develop and not danger else 0.0
            if danger and not known_supply:
                value -= 3.5
            reason = f'可补充约 {usable_copies} 张牌，维持后续资源。'
            if supplies <= 1 and can_develop and not danger:
                reason += '当前手牌很少，场面允许先补充后续选项。'
            elif danger and not known_supply:
                reason += '当前场面承压，补牌后仍需按实际抽到的牌判断。'
            if damage:
                reason += f'会对我方英雄造成 {damage} 点伤害。'
            yield _played(line, option, value=value + need + synergy - cost,
                          reason=reason + combo_reason,
                          resource=count, own_hero=health_after)
        return
    if role in {'coin', 'refresh'}:
        restored = effect.amount if role == 'coin' else min(effect.amount, max(0, (line.mana_cap or 0) - line.mana))
        new_mana = min(max(10, line.mana), line.mana + restored - option.cost)
        available = tuple(card for card in line.hand if card.usable and card.index != option.index
                          and (card.kind != 'POWER' or not line.used_power))
        weapon_setup = _coin_supports_weapon(available, own_hero, line.mana, new_mana)
        affordable = any(line.mana < card.cost <= new_mana and
                         (card.kind in {'MINION', 'WEAPON', 'LOCATION'} or role == 'refresh' or line.forecasting)
                         for card in available)
        if restored and (weapon_setup or affordable):
            reason = ('回复已用法力，供后续出牌。' if role == 'refresh' else
                      '临时补足费用，完成装备和强化攻击。' if weapon_setup else '临时补足法力，提前完成出牌。')
            yield _played(line, option, value=-1.1, reason=reason, refreshed=restored)
        return
    if option.kind == 'WEAPON' or role == 'equip':
        weapon = option.weapon if option.kind == 'WEAPON' else Weapon(None, '匕首', effect.amount, effect.extra, frozenset())
        if weapon and (result := _equip_weapon(line, option, own_hero, weapon, synergy)):
            yield result
        return
    if option.kind == 'POWER':
        if (damage := _draw_damage(option)) and (_effective_health(own_hero) or 0) <= damage:
            return
        target = None
        if option.targets is not None:
            if own_hero.entity not in option.targets:
                return
            target = own_hero.entity
        yield _played(line, option, value=2.7, reason='没有更值得打出的牌时，用英雄技能利用余费。', target=target)


def _attackable(attacker, target, taunts, cleared_taunts):
    if target.entity is None or not _damageable(target):
        return False
    if target.hero and (taunts or attacker.rush_only is True or 'cant_attack_heroes' in attacker.tags):
        return False
    if taunts and target.entity not in taunts:
        return False
    if attacker.targets is None or target.entity in attacker.targets:
        return True
    return bool(attacker.targets and cleared_taunts.issuperset(attacker.targets) and not taunts
                and (not target.hero or attacker.rush_only is False or 'RUSH' not in attacker.tags))


def _weapon_swing(actor, healing_converted=False):
    weapon = actor.weapon if actor.hero else None
    if weapon is None or not (weapon.swing_heal or weapon.swing_armor):
        return actor, 0, 0
    if healing_converted and weapon.swing_heal:
        return _hurt(actor, weapon.swing_heal), 0, 0
    restored, healed = _restore(actor, weapon.swing_heal)
    return replace(restored, armor=restored.armor + weapon.swing_armor), healed, weapon.swing_armor


def _attack_outcome(actor, target, *, healing_converted=False):
    protected, _, _ = _weapon_swing(actor, healing_converted)
    if protected.health == 0:
        return protected, target
    defender = _hurt(target, actor.attack, poison='poisonous' in actor.tags)
    attacker = replace(protected, attacks=actor.attacks - 1,
                       attacks_used=actor.attacks_used + 1 if actor.attacks_used is not None else None,
                       tags=actor.tags - {'stealth'})
    if actor.hero and (weapon := actor.weapon):
        if not target.hero and weapon.minion_costs_attack:
            updated = replace(weapon, attack=max(0, weapon.attack - 1))
        else:
            updated = replace(weapon, durability=max(0, weapon.durability - 1))
        if not updated.durability:
            attacker = _rearm(attacker, max(0, attacker.attack - weapon.attack), attacker.tags - weapon.tags)
        else:
            attacker = _rearm(attacker, max(0, attacker.attack - weapon.attack + updated.attack), attacker.tags, updated)
        if weapon.opaque:
            attacker = replace(attacker, attacks=0)
    if not target.hero:
        attacker = _hurt(attacker, target.attack or 0, poison='poisonous' in target.tags)
    return _reborn(actor, attacker), _reborn(target, defender)


def _weapon_hit(actor, target):
    if not (actor.hero and actor.weapon):
        return None
    if target.tags.intersection({'divine_shield', 'immune'}):
        return 0
    health = _effective_health(target)
    # Track the weapon's own contribution. Temporary hero attack is reported
    # in total damage and valued by its own play, without double counting it here.
    return min(actor.weapon.attack, actor.attack, health) if health is not None else None


def _lifesteal_heal(hero, actor, target, board):
    if 'lifesteal' not in actor.tags or target.tags.intersection({'immune', 'divine_shield'}) or not target.health:
        return hero, 0
    # Do not use converted healing to activate restoration-dependent effects.
    if _healing_converted(board):
        return hero, 0
    return _restore(hero, min(actor.attack or 0, target.health + target.armor))


def _can_finish_taunt(actors, actor, attacker, defender, taunts, cleared, *, healing_converted=False):
    remaining = [unit if unit != actor else attacker for unit in actors]
    hits = [unit for unit in remaining if unit.health and unit.attacks and unit.attack
            and _attackable(unit, defender, taunts, cleared)]
    if not hits:
        return False
    for unit in sorted(hits, key=lambda item: item.attack, reverse='divine_shield' not in defender.tags):
        while unit.attacks and unit.attack and unit.health:
            unit, defender = _attack_outcome(unit, defender, healing_converted=healing_converted)
            if unit.hero and not unit.health:
                return False
            if defender.health == 0:
                return True
    return False


def _surviving_clear(actors, target, taunts, cleared):
    # Compare only legal single attacks. A reborn replacement is not the
    # original survivor, and a shield or Reborn on the defender can stop a kill.
    for unit in actors:
        if unit.hero or not unit.health or not _attackable(unit, target, taunts, cleared):
            continue
        ally, enemy = _attack_outcome(unit, target)
        if not enemy.health and ally.health and not _died_in_projection(unit, (ally,)):
            return True
    return False


def _hold_attack_reason(hero, projected, target, defender):
    before, after = _effective_health(hero), _effective_health(projected)
    resource = '生命与护甲' if hero.armor or projected.armor else '生命'
    result = (f'{target.name}仍有 {defender.health} 点生命' if defender.health != target.health
              else f'无法击杀{target.name}')
    return f'若攻击会损失 {before - after} 点{resource}（{before} → {after}）。{result}，本回合无法补刀。'


def _trade_health_text(hero):
    return f'交换后英雄预计剩余 {hero.health} 点生命、{hero.armor} 点护甲。'


def _incoming_savings(actor, attacker_after, target, defender_after, behind_taunt, in_danger):
    killed = defender_after.health == 0 and target.health != 0
    if not killed and not behind_taunt:
        return None
    if actor.hero:
        hero_health = _effective_health(attacker_after)
        if hero_health is None or hero_health <= 0:
            return None
        opportunity = (_effective_health(actor) or hero_health) - hero_health
    else:
        if actor.health is None or target.attack is None:
            return None
        opportunity = (0.55 * actor.attack + 0.26 * actor.health + actor.engine if attacker_after.health == 0
                       else 0.22 * max(0, actor.health - attacker_after.health))
    if killed:
        benefit = _enemy_value(target) - opportunity
        benefit += (target.attack or 0) * .55 if in_danger else 0
        return benefit
    health_lost = (target.health or 0) - (defender_after.health or 0)
    shield_removed = 'divine_shield' in target.tags and 'divine_shield' not in defender_after.tags
    reborn_removed = 'reborn' in target.tags and 'reborn' not in defender_after.tags
    return max(0, health_lost) * .8 + (1.6 if shield_removed or reborn_removed else 0) - opportunity


@dataclass(frozen=True, slots=True)
class CombatResult:
    actions: tuple
    lethal: bool
    own: tuple
    enemy: tuple
    own_hero: Unit
    enemy_hero: Unit
    hold_reason: str = ''


def _outside_face_clock(line, own, faces, hero):
    health = _effective_health(hero)
    board = _field_attack(own)
    if health is None or board is None:
        return False
    mana = min(10, line.mana_cap + 1) - line.overload if line.mana_cap is not None else None
    known_burn = sum(option.effect.amount for option in line.hand
                     if option.kind in {'SPELL', 'POWER'} and option.effect.role == 'damage'
                     and option.effect.scope in {'enemy', 'face', 'enemy_characters'}
                     and (option.targets is None or hero.entity in option.targets)
                     and (mana is None or option.cost <= mana))
    now = sum(unit.attack * unit.attacks for unit in faces)
    # An upper bound protects the face line when it could close the game. It
    # does not present a next-turn lethal prediction through unknown responses.
    return health > now + board + known_burn


def _combat(line, own_hero, *, only_lethal=False, allow_paid_setup=True):
    own, enemy = line.own, line.enemy
    own_hero = line.own_hero or own_hero
    enemy_hero = line.enemy_hero
    original = CombatResult((), False, own, enemy, own_hero, enemy_hero)
    actions = []
    paid_targets = set()
    hold_reason = ''
    cleared_taunts = line.cleared_taunts
    if line.heal_pending:
        return original
    if enemy_hero.health == 0:
        return replace(original, lethal=True)
    if line.random_pending:
        return original
    for _ in range(2 * BOARD_LIMIT + 4):
        healing_converted = _healing_converted(own)
        actors = [unit for unit in (*own, own_hero) if unit.entity is not None and unit.attacks and unit.attack
                  and unit.health != 0 and not unit.tags.intersection({'frozen', 'dormant'})
                  and _weapon_swing(unit, healing_converted)[0].health != 0]
        if not actors:
            break
        taunts = {unit.entity for unit in enemy if 'taunt' in unit.tags and _damageable(unit)}
        faces = [unit for unit in actors if _attackable(unit, enemy_hero, taunts, cleared_taunts)]
        effective_health = _effective_health(enemy_hero)
        shield_cost = min((actor.attack for actor in faces), default=0) if 'divine_shield' in enemy_hero.tags else 0
        possible_lethal = (effective_health is not None and _damageable(enemy_hero)
                           and sum(actor.attack * actor.attacks for actor in faces) - shield_cost >= effective_health)
        if only_lethal and not possible_lethal and not taunts:
            break
        best = None
        hold_reason = ''
        danger = _threat(enemy, own, own_hero)
        favor_safe_exchange = (not only_lethal and not possible_lethal and not taunts and _outmatched(own, enemy)
                               and _outside_face_clock(line, own, faces, enemy_hero))
        trade_bonus = 0.0
        if favor_safe_exchange:
            gap = _field_attack(unit for unit in enemy if 'frozen' not in unit.tags) - _field_attack(
                unit for unit in own if not unit.tags.intersection({'frozen', 'dormant'}))
            healing = any('lifesteal' in unit.tags and unit.attack and unit.health and 'frozen' not in unit.tags for unit in enemy)
            trade_bonus = min(3.3, 1.5 + .55 * gap) + (.35 if healing else 0)
        for actor in actors:
            can_go_face = actor in faces
            if can_go_face:
                after, defender = _attack_outcome(actor, enemy_hero, healing_converted=healing_converted)
                value = (-actor.attack if shield_cost else actor.attack) + (10000 if possible_lethal else 0)
                reason = ('可见伤害足够完成斩杀。' if possible_lethal
                          else f'可直接打出 {actor.attack} 点英雄伤害，优先压低血线。')
                if best is None or value > best[0]:
                    best = value, actor, enemy_hero, after, defender, reason
            if possible_lethal:
                continue
            for target in enemy:
                if (not _attackable(actor, target, taunts, cleared_taunts) or target.health is None
                        or (actor.hero or line.forecasting) and target.attack is None):
                    continue
                after, defender = _attack_outcome(actor, target, healing_converted=healing_converted)
                projected = after
                if actor.hero and not line.opponent_secret_count:
                    projected, _ = _lifesteal_heal(after, actor, target, own)
                benefit = _incoming_savings(actor, projected, target, defender, bool(taunts), danger)
                if benefit is None:
                    if actor.hero and taunts and projected.health == 0:
                        hold_reason = f'攻击{target.name}会使我方英雄生命降至 0。'
                    continue
                pays_life = actor.hero and _effective_health(projected) < _effective_health(actor)
                if (pays_life and not only_lethal and _surviving_clear(actors, target, taunts, cleared_taunts)):
                    continue
                if taunts:
                    if defender == target:
                        continue
                    # Taunt restricts targets, but passing is always legal. Only
                    # pay life for a partial hit if this turn can finish the job.
                    value = benefit - .28 * actor.attack + (3.4 if defender.health == 0 else 0)
                    if defender.health:
                        finish = _can_finish_taunt(actors, actor, projected, defender, taunts, cleared_taunts,
                                                   healing_converted=healing_converted)
                        if pays_life and finish and not allow_paid_setup:
                            hold_reason = f'当前路线无法确保击杀{target.name}，避免英雄承受反击。'
                            continue
                        if not finish:
                            if pays_life:
                                hold_reason = _hold_attack_reason(actor, projected, target, defender)
                            if pays_life or not after.health or 'frozen' in target.tags or value <= 0:
                                continue
                        reason = ('先削弱嘲讽，本回合还有攻击可以补刀。' if finish else
                                  '削弱嘲讽，本次交换后我方仍能存活。')
                    else:
                        if value <= 0 and not only_lethal and (pays_life or not after.health):
                            continue
                        reason = '先处理嘲讽，给后续攻击打开路线。'
                        if not actor.hero and after.health and not _died_in_projection(actor, (after,)):
                            reason += f'我方随从仍可存活，剩余 {after.health} 点生命。'
                else:
                    baseline = actor.attack if can_go_face else 0
                    safe_exchange = (trade_bonus and can_go_face and not actor.hero and target.entity in (actor.targets or ())
                                     and defender.health == 0 and after.health is not None and after.health >= 2
                                     and (target.attack or 0) >= 2 and not target.tags.intersection({'frozen', 'DEATHRATTLE'}))
                    pressure_choice = safe_exchange and benefit <= baseline < benefit + trade_bonus
                    if safe_exchange:
                        benefit += trade_bonus
                    if benefit <= baseline:
                        continue
                    value = benefit if can_go_face else actor.attack + benefit
                    if _key_enemy(target):
                        value += min(2.5, .45 * target.engine)
                    if pressure_choice:
                        reason = f'当前场攻落后，这次交换可减少对方 {target.attack} 点场攻，我方随从仍可存活。'
                    elif can_go_face:
                        reason = f'预计换掉的场面收益约 {benefit:.1f} 点，高于本次打脸的 {baseline} 点。'
                    else:
                        reason = '当前可攻击该随从，交换能降低对手的场面收益。'
                    reason += _stop_engine(target)
                # When either survivor can make the same exchange, reserve the larger hit for face.
                preserves_damage = (
                    best is not None and value == best[0] and target == best[2] and defender.health == 0
                    and can_go_face and best[1] in faces and not (actor.hero or best[1].hero)
                    and actor.attacks == best[1].attacks == 1 and actor.attack < best[1].attack
                    and (after.health or 0) >= 2 and (best[3].health or 0) >= 2
                    and 'lifesteal' not in actor.tags | best[1].tags
                )
                if best is None or value > best[0] or preserves_damage:
                    best = value, actor, target, after, defender, reason
        if best is None:
            break
        hold_reason = ''
        _, actor, target, attacker, defender, reason = best
        healed, recovery = _lifesteal_heal(attacker if actor.hero else own_hero, actor, target, own)
        if actor.hero and actor.weapon:
            label = f'英雄用{actor.weapon.name} → {target.name}'
            reason = f'本次攻击 {actor.attack} 点。' + reason
            _, swing_heal, swing_armor = _weapon_swing(actor, healing_converted)
            if swing_heal:
                reason = f'攻击前恢复 {swing_heal} 点生命。' + reason
            if swing_armor:
                reason = f'攻击前获得 {swing_armor} 点护甲。' + reason
        else:
            label = f'{actor.name} → {target.name}'
        if actor.hero and not target.hero:
            projected = attacker if line.opponent_secret_count else healed
            reason += _trade_health_text(projected)
            if defender.health and _effective_health(projected) < _effective_health(actor):
                paid_targets.add(target.entity)
        action = _action('attack', label, reason, card_id=actor.card_id, source=actor.entity, target=target.entity)
        if 'misdirect' in actor.tags and _ghoul_enemies(enemy):
            action['may_miss'] = True
        if target.hero:
            action['face_damage'] = 0 if 'divine_shield' in target.tags else actor.attack
        if (weapon_damage := _weapon_hit(actor, target)) is not None:
            action['weapon_damage'] = weapon_damage
        if recovery and not line.opponent_secret_count:
            action['healing'] = recovery
            action['reason'] += f'可恢复 {recovery} 点生命。'
            own_hero = healed
        elif actor.hero:
            own_hero = attacker
        actions.append(action)
        if not actor.hero:
            own = _remaining(own, attacker)
        if target.hero:
            enemy_hero = defender
            if enemy_hero.health == 0:
                return CombatResult(tuple(actions), True, own, enemy, own_hero, enemy_hero)
        else:
            enemy_hero, _ = _lifesteal_heal(enemy_hero, target, actor, enemy)
            enemy = _remaining(enemy, defender)
            if 'taunt' in target.tags and defender.health == 0:
                cleared_taunts = cleared_taunts | {target.entity}
    # A second taunt may draw away the intended finisher. Validate the actual
    # sequence before committing any health to a partial hero hit.
    if not only_lethal and allow_paid_setup and any(unit.entity in paid_targets for unit in enemy):
        return _combat(line, original.own_hero, allow_paid_setup=False)
    return original if only_lethal else CombatResult(tuple(actions), False, own, enemy, own_hero, enemy_hero, hold_reason)


def _next_weapon_damage(hero):
    if not hero.weapon or hero.health == 0 or 'cant_attack' in hero.tags:
        return 0
    swings = 4 if 'mega_windfury' in hero.weapon.tags else 2 if 'windfury' in hero.weapon.tags else 1
    if hero.weapon.opaque:
        swings = 1
    return hero.weapon.attack * min(swings, hero.weapon.durability)


def _weapon_window_value(line, hero):
    # Use the combat legality and retaliation model, with our other attackers
    # held in reserve. It values only current safe swings and one following turn.
    idle = tuple(replace(unit, attacks=0) if unit.attacks else unit for unit in line.own)
    combat = _combat(replace(line, own=idle, own_hero=hero, hand=(), actions=()), hero)
    damage = sum(action.get('weapon_damage', 0) for action in combat.actions)
    enemy_before, enemy_after = _field_attack(line.enemy), _field_attack(combat.enemy)
    reduced = max(0, enemy_before - enemy_after) if enemy_before is not None and enemy_after is not None else 0
    before, after = _effective_health(hero), _effective_health(combat.own_hero)
    life = after - before if before is not None and after is not None else 0
    survival_cost = .78 if before is not None and before <= 10 else .42
    current = 1.34 * damage + .78 * reduced + (life * survival_cost if life < 0 else .35 * life)
    future = 0 if combat.lethal else _next_weapon_damage(combat.own_hero)
    discount = .56 if 'frozen' in hero.tags else .76
    if _threat(combat.enemy, combat.own, combat.own_hero):
        discount *= .36
    return current + 1.34 * discount * future


def _setup_attack_lines(line, hero):
    if line.setup_attacks >= 2:
        return
    later = tuple(option for option in line.hand if option.usable and option.cost <= line.mana and
                  (option.kind != 'POWER' or not line.used_power))
    slot_needed = len(line.own) == BOARD_LIMIT and any(option.kind in {'MINION', 'LOCATION'} or
                      option.effect.role in {'summon', 'summon_attack'} for option in later)
    location_reopen = any(location.reopens_after_death for location in line.locations)
    location_ready = (any(location.ready and location.card_id == _HORIZONS_EDGE for location in line.locations)
                      or any(option.card_id == _HORIZONS_EDGE for option in later))
    night = any(option.effect.role == 'summon_attack' for option in later)
    targets = _ghoul_enemies(line.enemy) if (night or location_ready) and not _ghoul_uncertainty(line) else ()
    last_enemy = (targets[0] if len(targets) == 1 and _effective_health(line.enemy_hero) is not None and
                  _damageable(line.enemy_hero) else None)
    finishers = tuple(option for option in later if option.effect.role == 'damage'
                     and option.effect.scope not in AREA_SCOPES and option.effect.scope != 'face')
    discount = any(option.death_discount and option.usable and line.mana < option.cost <= line.mana + 4
                   for option in line.hand)
    heal_payoff = next((option for option in later if option.effect.role == 'healed_buff'), None)
    heal_setup = (heal_payoff is not None and not (line.healed_this_turn or line.heal_pending)
                  and hero.health is not None and hero.max_health is not None and hero.health < hero.max_health)
    if not (heal_setup or line.enemy and (slot_needed or finishers or discount or last_enemy or location_reopen)):
        return
    taunts = {unit.entity for unit in line.enemy if 'taunt' in unit.tags and _damageable(unit)}
    healing_converted = _healing_converted(line.own)
    candidates = []
    for actor in (*line.own, hero):
        if not (actor.attacks and actor.attack and actor.health) or actor.tags.intersection({'frozen', 'dormant'}):
            continue
        victims = (*line.enemy, line.enemy_hero) if heal_setup and 'lifesteal' in actor.tags else line.enemy
        for victim in victims:
            if (victim.health is None or not _attackable(actor, victim, taunts, line.cleared_taunts)
                    or (actor.hero or line.forecasting) and not victim.hero and victim.attack is None):
                continue
            ally, enemy = _attack_outcome(actor, victim, healing_converted=healing_converted)
            free_slot = slot_needed and not actor.hero and not victim.hero and ally.health == 0
            verified_hit = line.forecasting or victim.entity in (actor.targets or ()) or 'projected' in actor.tags
            opens_face = (victim == last_enemy and enemy.health == 0 and verified_hit and
                          ('DEATHRATTLE' not in victim.tags or 'silenced' in victim.tags))
            opens_night = opens_face and night and (len(line.own) < BOARD_LIMIT or free_slot)
            opens_location = verified_hit and location_reopen and _died_in_projection(actor, (ally,))
            completes = (not victim.hero and enemy.health > 0 and not enemy.tags.intersection({'divine_shield', 'reborn'})
                         and any(_affords_damage(spell, line.mana, victim)
                                 and enemy.health + enemy.armor <= spell.effect.amount
                                 and (victim.health + victim.armor > spell.effect.amount
                                      or victim.tags.intersection({'divine_shield', 'reborn'})) for spell in finishers))
            deaths = 0
            if discount and not victim.hero and (line.forecasting or victim.entity in (actor.targets or ())):
                # A Reborn unit still died when the keyword was consumed. Shield loss alone is not a death.
                fallen = [before for before, after in ((actor, ally), (victim, enemy)) if not before.hero
                          and (after.health == 0 or 'reborn' in before.tags and 'reborn' not in after.tags)]
                if not any('DEATHRATTLE' in unit.tags for unit in fallen):
                    deaths = len(fallen)
            attack_hero = ally if actor.hero else hero
            healed, recovery = (_lifesteal_heal(attack_hero, actor, victim, line.own)
                                if heal_setup and victim.entity in (actor.targets or ()) else (attack_hero, 0))
            if (not (free_slot or completes or deaths or recovery or opens_night or opens_location or
                     opens_face and location_ready)) or actor.hero and ally.health == 0:
                continue
            opportunity = actor.engine + .45 * actor.attack + .25 * actor.health if ally.health == 0 else .32 * (actor.health - ally.health)
            if actor.hero:
                opportunity += .65 * ((_effective_health(actor) or 0) - (_effective_health(ally) or 0))
            value = ((actor.attack * .68 if victim.hero else .72 * _enemy_value(victim) if enemy.health == 0 else .35)
                     - opportunity)
            value += (.50 * victim.engine) if completes else 0
            reason = (f'先完成合法交换。预计 {deaths} 个随从死亡，愤怒残魂减少 {deaths} 费。' if deaths else
                      '先换掉最后一个敌方随从，食尸鬼之夜的攻击便可集中打脸。' if opens_night else
                      '这次交换会使友方随从死亡，可重新开启大地之末号。' if opens_location else
                      '换掉最后一个敌方随从后，大地之末号的分摊伤害可集中打脸。' if opens_face and location_ready else
                      '先交换腾出一个场位，再打出后续随从。' if free_slot else '先用攻击削弱目标，为后续法术解场。')
            heal_pending = bool(recovery and line.opponent_secret_count)
            next_hero = attack_hero if heal_pending else healed
            if recovery:
                value += recovery * (.65 if heal_pending else .95)
                if not actor.hero and ally.health:
                    value += min(2.5, .45 * actor.attack + .35 * ally.health)
                reason = (f'此攻击可触发吸血。先结算未知奥秘，确认实际恢复生命再使用{heal_payoff.name}。' if heal_pending else
                          f'先用吸血攻击恢复 {recovery} 点生命，再使用{heal_payoff.name}触发战吼。')
            required_clears = line.required_clears
            if actor.hero and not victim.hero:
                reason += _trade_health_text(next_hero)
                if enemy.health and _effective_health(next_hero) < _effective_health(actor):
                    required_clears = required_clears | {victim.entity}
            action = _action('attack', f'{actor.name} → {victim.name}', reason, card_id=actor.card_id,
                             source=actor.entity, target=victim.entity)
            if 'misdirect' in actor.tags and _ghoul_enemies(line.enemy):
                action['may_miss'] = True
            if (weapon_damage := _weapon_hit(actor, victim)) is not None:
                action['weapon_damage'] = weapon_damage
            if recovery and not heal_pending:
                action['healing'] = recovery
            if recovery:
                action['heal_setup'] = True
            if victim.hero:
                action['face_damage'] = 0 if 'divine_shield' in victim.tags else actor.attack
            cleared = line.cleared_taunts | ({victim.entity} if victim.entity in taunts and enemy.health == 0 else set())
            survivors = line.enemy if victim.hero else _remaining(line.enemy, enemy)
            own = line.own if actor.hero else _remaining(line.own, ally)
            locations, friendly_death = _location_after_friendly_death(line, own)
            changed = replace(line, own=own,
                              enemy=survivors, own_hero=next_hero,
                              enemy_hero=enemy if victim.hero else _lifesteal_heal(line.enemy_hero, victim, actor, line.enemy)[0],
                              hand=tuple(replace(option, cost=max(0, option.cost - deaths)) if option.death_discount else option
                                         for option in line.hand) if deaths else line.hand,
                              actions=(*line.actions, action), score=line.score + value, cleared_taunts=cleared,
                              setup_attacks=line.setup_attacks + 1,
                              required_clears=required_clears,
                              healed_this_turn=line.healed_this_turn or bool(recovery and not heal_pending),
                              heal_pending=line.heal_pending or heal_pending,
                              heal_setup_unfulfilled=line.heal_setup_unfulfilled or bool(recovery),
                              locations=locations, unresolved_friendly_death=friendly_death,
                              unresolved_enemy_death=line.unresolved_enemy_death or
                              (survivors != line.enemy and _unresolved_death(line.enemy, survivors)),
                              pending_death_discount=line.pending_death_discount or bool(deaths and not free_slot and not completes))
            candidates.append((value, changed))
    yield from (changed for _, changed in sorted(candidates, key=lambda entry: entry[0], reverse=True)[:4])


def _future_weight(option, free_slots=BOARD_LIMIT):
    if option.kind == 'MINION':
        return 1.8 + min(9.0, .45 * (_body_value(option.attack, option.health) + option.quality_bonus)) if free_slots else 0.0
    if option.kind == 'LOCATION':
        return 3.9 if free_slots else 0.0
    if option.effect.role in {'summon', 'summon_attack'}:
        count = min(free_slots, option.effect.amount)
        if not count:
            return 0.0
        if not option.effect.summon_body:
            return 2.35
        body = _body_value(*option.effect.summon_body) + sum(_MINION_KEYWORD_VALUE[tag][0] for tag in option.effect.grants)
        return 1.8 + min(9.0, .45 * body * count)
    if option.kind == 'WEAPON':
        return 2.2 + .38 * option.attack + .25 * (option.weapon.durability > 1 if option.weapon else False)
    if option.effect.role in {'damage', 'destroy', 'buff', 'splash', 'transform', 'silence'}:
        return 3.35
    if option.effect.role == 'shield_excavate':
        return 2.35
    if option.effect.role == 'discover_summon':
        return 3.5 if free_slots else 0.0
    if option.effect.role == 'random_damage':
        return 3.35 + .2 * option.effect.summon_cost
    return 1.9 if option.effect.role == 'resource' else 0


_FORECAST_TARGETS = {'damage', 'destroy', 'silence', 'splash', 'transform', 'buff', 'heal', 'shield_excavate'}
_FORECAST_POWER_ERRORS = {'', 'NONE', 'REQ_ENOUGH_MANA', 'NOT_ENOUGH_MANA', 'REQ_NOT_EXHAUSTED_HERO_POWER'}


def _forecast_option(option):
    targeted = option.effect.role in _FORECAST_TARGETS or bool(option.abilities)
    if option.kind == 'POWER':
        available = option.usable or option.play_error in _FORECAST_POWER_ERRORS
    else:
        available = (option.usable or targeted and option.play_error in _FRIENDLY_TARGET_ERRORS)
    if not available or option.targets and not targeted:
        return None
    cost = option.cost if option.next_cost is None else option.next_cost
    return replace(option, cost=cost, usable=True, targets=None)


def _forecast_attacker(unit):
    permitted = bool(unit.health) and not unit.tags.intersection({'frozen', 'dormant', 'cant_attack', 'printed_cant_attack', 'titan'})
    attack = unit.attack
    tags = unit.tags - {'projected'}
    weapon = unit.weapon
    if unit.hero:
        if weapon and not weapon.remaining_known:
            tags -= weapon.tags
            weapon = None
        attack = weapon.attack if weapon and not weapon.opaque else 0
    elif attack is not None:
        attack = max(0, attack - unit.temporary_attack)
    attacks = 4 if 'mega_windfury' in tags else 2 if 'windfury' in tags else 1
    if unit.hero and weapon and not weapon.minion_costs_attack:
        attacks = min(attacks, weapon.durability)
    return replace(unit, attack=attack, attacks=attacks if permitted and attack else 0,
                   targets=None, rush_only='cant_attack_heroes' in tags, attacks_used=0, attack_permitted=permitted,
                   temporary_attack=0, tags=tags, weapon=weapon)


def _forecast(line, next_mana, power, catalog, deadline):
    if next_mana is None:
        return (), '等待下回合费用和抽牌。', None
    base = f'预计下回合 {next_mana} 费。'
    if line.deck_count == 0:
        return (), base + '牌库已空，先确认疲劳结算后的血量。', None
    if perf_counter() >= deadline:
        return (), base + '等待对手行动和抽牌后重算。', None
    options = (*tuple(option for option in line.hand if option.kind != 'POWER'), *((power,) if power else ()))
    hand = tuple(projected for option in options if (projected := _forecast_option(option)) is not None)
    own = tuple(_forecast_attacker(unit) for unit in line.own)
    hero = _forecast_attacker(line.own_hero)
    # Account for the next draw's hand slot without assigning a card to it.
    draw = int(line.deck_count is not None and line.deck_count > 0)
    projected = Line(next_mana, hand, own, line.enemy, line.enemy_hero, own_hero=hero,
                     hand_count=min(HAND_LIMIT, line.hand_count + draw), deck_count=line.deck_count - draw if draw else line.deck_count,
                     mana_cap=next_mana, opponent_secret_count=line.opponent_secret_count,
                     excavate_tier=line.excavate_tier, excavate_max_tier=line.excavate_max_tier,
                     locations=tuple(replace(loc, projected=False) for loc in line.locations),
                     ghoul_conditions_known=line.ghoul_conditions_known, forecasting=True)
    chosen, combat, timed_out = _searched(projected, hero, next_mana, None, min(deadline, perf_counter() + .040))
    # Prefer actionable card sequencing and consequential exchanges over routine face attacks.
    combat_steps = tuple(action for action in combat.actions if combat.lethal or not chosen.actions
                         or action.get('target_id') != line.enemy_hero.entity)
    route = (*chosen.actions, *combat_steps)
    if not route:
        return (), base + ('等待对手行动和抽牌后重算。' if timed_out else '已知手牌和场面暂时没有合适路线，等抽牌后再算。'), None
    actions = [{**action, 'kind': 'plan', 'projected_kind': action['kind'], 'conditional': True,
                'reason': action['reason'].replace('可见伤害足够完成斩杀。', '按这条路线预计伤害足够。')}
               for action in route]
    summary = base + '假设所示随从仍在场，只用已知手牌。对手行动和抽牌后将重新计算。'
    cue = _strategy_cue(route, catalog, line.enemy_hero.entity, own, line.enemy, False)
    return actions, summary, cue


def _searched(initial, own_hero, original_mana, next_mana, deadline):
    best, best_value = initial, float('-inf')
    # The mana cap survives earlier plays, overload and temporary mana.
    # Preserve the original beam scores so power setups can still lead to lethal.
    prefer_hand = ((initial.mana_cap or 0) >= 5 and not initial.used_power
                   and any(c.usable and c.kind == 'POWER' and c.cost <= original_mana for c in initial.hand)
                   and (initial.unmapped_playable_cost is not None
                        or any(c.usable and c.kind != 'POWER' and c.cost <= original_mana for c in initial.hand)))
    current = [(initial, 0.0)]
    timed_out = False
    future_cache = {}
    weapon_cache = {}
    area_cache = {}
    initial_weapon = _weapon_window_value(initial, own_hero) if own_hero.weapon else 0
    danger = _threat(initial.enemy, initial.own, own_hero)
    behind = _outmatched(initial.own, initial.enemy)
    existing = frozenset(unit.entity for unit in initial.own)
    # The location keeps its future uses on the board. The usual bonus for
    # saving a minion must not make a weak, equally priced investment win
    # simply because the minion is still in hand after paying for it.
    location_costs = {card.cost for card in initial.hand if card.kind == 'LOCATION' and card.usable
                      and card.cost <= original_mana and card.card_id != _HORIZONS_EDGE}

    def value(line):
        own_after = line.own
        area_risk = 0.0
        if initial.pending_fissure_hits:
            if line.own not in area_cache:
                area_cache[line.own] = _after_fissures(line.own, initial.pending_fissure_hits)
            own_after = area_cache[line.own]
            area_risk = _fissure_loss(line.own, own_after, existing, line.enemy)
            if danger and not _threat(line.enemy, line.own, line.own_hero or own_hero):
                area_risk *= .45
        available_next = max(0, next_mana - line.overload) if next_mana is not None else None
        slots = max(0, BOARD_LIMIT - sum(_stays_next_turn(unit) for unit in own_after))
        key = available_next, slots, tuple(option.index for option in line.hand if option.kind != 'POWER')
        if key not in future_cache:
            future_cache[key] = max((weight + .45 * option.cost for option in line.hand
                                     if option.kind != 'POWER' and available_next is not None
                                     and not (option.kind in {'MINION', 'LOCATION'} and option.cost in location_costs)
                                     and (option.next_cost if option.next_cost is not None else option.cost) <= available_next
                                     and (weight := _future_weight(option, slots)) > 0), default=0.0)
        future = future_cache[key]
        reservation = min(10.6, 2.1 + .82 * future) if future else 0
        if initial.own and future and not behind:
            reservation *= 1.33
            if len(initial.own) >= 2 and not danger and any(unit.attack and unit.attack >= 2 for unit in initial.own):
                reservation += 3.9
        # Do not reward saving a playable card for later as well as spending
        # its mana on a routine power. Only discount this in the final advice.
        hand_reserve = .2 * reservation if prefer_hand else reservation
        if line.resources:
            gained = min(4.5, 2.0 * line.resources)
            reservation = max(reservation, gained)
            hand_reserve = max(hand_reserve, gained)
        urgency = 6.2 if danger and _threat(line.enemy, line.own, line.own_hero or own_hero) else 0
        urgency += sum(min(2.6, .38 * unit.engine) for unit in line.enemy if _key_enemy(unit))
        weapon_gain = 0.0
        if not (line.random_pending or line.heal_pending):
            active = line.own_hero or own_hero
            if active.weapon:
                weapon_key = (active, line.own, line.enemy, line.enemy_hero, line.cleared_taunts)
                if weapon_key not in weapon_cache:
                    weapon_cache[weapon_key] = _weapon_window_value(line, active)
                weapon_gain = weapon_cache[weapon_key]
            weapon_gain -= initial_weapon
        raw = line.score + 1.13 * (original_mana - line.mana) + reservation - urgency + weapon_gain - area_risk
        return raw, raw - (reservation - hand_reserve)

    def decisive_power(before, after):
        if (_threat(before.enemy, before.own, before.own_hero or own_hero)
                and not _threat(after.enemy, after.own, after.own_hero or own_hero)):
            return True
        # Check the projected outcome. A hit into a shield or reborn minion
        # is not a clean removal, even if its target has one health.
        return before.enemy != after.enemy and any(
            (_key_enemy(unit) or (unit.attack or 0) >= 4 and 'frozen' not in unit.tags)
            and not any(other.entity == unit.entity for other in after.enemy) for unit in before.enemy)

    def advice_score(line, raw, adjusted, discount):
        if discount is None:
            return raw
        if (prefer_hand and line.used_power and line.unmapped_playable_cost is None
                and not any(c.usable and c.cost <= original_mana for c in line.hand)):
            # All cards fit. Keep valuable power setups (heal before a battlecry,
            # summon a target) but break equivalent ties in favour of cards first.
            return raw + (.1 if line.actions[-1]['kind'] == 'hero_power' else 0.0)
        return adjusted - discount

    def complete(line):
        # A setup attack that costs health must not win the search if the
        # proposed spell was never cast, e.g. after a timeout or a mana change.
        return not (line.pending_death_discount or line.heal_setup_unfulfilled or
                    line.required_clears and any(u.entity in line.required_clears for u in line.enemy))

    for _ in range(HAND_LIMIT + 6):
        frontier = {}
        lethal_line = None
        for line, discount in current:
            raw, rank = value(line)
            candidate = advice_score(line, raw, rank, discount)
            if complete(line) and candidate > best_value:
                best, best_value = line, candidate
            if perf_counter() >= deadline:
                timed_out = True
                break
            if line.random_pending or (line.heal_pending and not line.heal_setup_unfulfilled):
                continue
            active_hero = line.own_hero or own_hero
            plays = (updated for option in line.hand for updated in _choices(line, option, active_hero))
            for updated in chain(plays, _location_lines(line, active_hero), _setup_attack_lines(line, active_hero)):
                if perf_counter() >= deadline:
                    timed_out = True
                    break
                if updated.enemy_hero.health == 0 and not updated.heal_pending:
                    return updated, _combat(updated, own_hero), timed_out
                if (updated.enemy != line.enemy or updated.enemy_hero != line.enemy_hero or updated.own != line.own
                        or updated.own_hero != line.own_hero):
                    combat = _combat(updated, own_hero, only_lethal=True)
                    if combat.lethal:
                        landed = (_effective_health(initial.enemy_hero) or 0) - (_effective_health(updated.enemy_hero) or 0)
                        landed += sum(action.get('face_damage', 0) for action in combat.actions)
                        ranked = (updated.mana, landed, -len(combat.actions), -updated.overload)
                        if lethal_line is None or ranked > lethal_line[0]:
                            lethal_line = ranked, updated, combat
                        continue
                key = (updated.mana, updated.hand, updated.own, updated.enemy, updated.own_hero, updated.enemy_hero,
                       updated.used_power, updated.overload, updated.hand_count, updated.deck_count, updated.random_pending,
                       updated.corpses,
                       updated.estimated_own_attack, updated.estimated_enemy_reduction, updated.estimated_hero_damage,
                       updated.estimated_healing,
                       updated.setup_attacks, updated.cleared_taunts, updated.pending_death_discount, updated.required_clears,
                       updated.healed_this_turn, updated.heal_pending, updated.heal_setup_unfulfilled,
                       updated.unresolved_enemy_death, updated.locations, updated.unresolved_friendly_death)
                ranked, advice = value(updated)
                penalty = discount
                if prefer_hand and updated.used_power and not line.used_power:
                    # A useful power can break a tie after developing the hand.
                    # Carry the adjustment forward so leading with it cannot
                    # bypass the preference. Later combo payoffs still count.
                    if decisive_power(line, updated):
                        penalty = None
                    elif line.unmapped_playable_cost is not None and line.unmapped_playable_cost <= line.mana:
                        # Wait for the player to resolve a legal but unmodelled
                        # hand card. Its effects and sequencing are unknown.
                        penalty = float('inf')
                    else:
                        penalty = max(0.0, advice - rank - .02)
                candidate = advice_score(updated, ranked, advice, penalty)
                if complete(updated) and candidate > best_value:
                    best, best_value = updated, candidate
                if key not in frontier or ranked > frontier[key][0]:
                    frontier[key] = ranked, updated, penalty
        if lethal_line:
            return lethal_line[1], lethal_line[2], timed_out
        if timed_out or not frontier:
            break
        current = [(line, penalty) for _, line, penalty in
                   sorted(frontier.values(), key=lambda item: item[0], reverse=True)[:BEAM_WIDTH]]
    return best, _combat(best, own_hero), timed_out


def _plan_benefits(initial, end, combat, own_hero, metrics):
    own_before = metrics['own_attack']
    enemy_before = metrics['opponent_attack']
    own_after = _field_attack(combat.own)
    enemy_after = _field_attack(combat.enemy)
    before_hp = _effective_health(initial.enemy_hero)
    after_hp = _effective_health(combat.enemy_hero)
    hp_before_attacks = _effective_health(end.enemy_hero)
    projected_attacks = sum(action.get('face_damage', 0) for action in combat.actions)
    confirmed_damage = (max(before_hp - after_hp, before_hp - hp_before_attacks + projected_attacks)
                        if before_hp is not None and after_hp is not None and hp_before_attacks is not None else None)
    if confirmed_damage is not None and end.enemy_hero.health == 0 and end.actions:
        # Health clamps to zero, but the final spell still deals its full hit.
        last = end.actions[-1]
        confirmed_damage += last.get('spell_overkill', last.get('attack_overkill', 0))
    health = combat.own_hero.health
    weapon_hits = [action['weapon_damage'] for action in (*end.actions, *combat.actions) if 'weapon_damage' in action]
    used_weapon = own_hero.weapon or combat.own_hero.weapon or weapon_hits or any(
        action.get('equipment') for action in end.actions)
    location_used = bool(initial.locations or end.locations or any(action.get('location') for action in end.actions))
    edges = tuple(loc for loc in end.locations if loc.card_id == _HORIZONS_EDGE)
    edge_used = bool(edges or any('location_damage' in act for act in end.actions))
    edge_charges = (sum(loc.durability for loc in edges) if edge_used and
                    all(loc.durability is not None for loc in edges) else None)
    charges = (sum(loc.durability for loc in end.locations) if location_used and
               all(loc.durability is not None for loc in end.locations) else None)
    return {'own_attack_delta': (round(own_after - own_before + end.estimated_own_attack, 1)
                                 if own_before is not None and own_after is not None else None),
            'enemy_attack_reduced': (round(max(0, enemy_before - enemy_after + end.estimated_enemy_reduction), 1)
                                     if enemy_before is not None and enemy_after is not None else None),
            'cards_gained': end.resources,
            'enemy_hero_damage': (round(max(0, confirmed_damage + end.estimated_hero_damage), 1)
                                  if confirmed_damage is not None else None),
            'healed': (round(max(0, health - own_hero.health + end.estimated_healing), 1)
                       if not end.heal_pending and health is not None and own_hero.health is not None else None),
            'weapon_damage_now': sum(weapon_hits) if used_weapon else None,
            'location_damage_now': round(sum(action.get('location_damage', 0) for action in end.actions), 1)
            if edge_used else None,
            'location_charges_remaining': charges, 'edge_charges_remaining': edge_charges,
            'location_damage_remaining': edge_charges * _EDGE_DAMAGE if edge_charges is not None else None,
            'weapon_damage_next': _next_weapon_damage(combat.own_hero) if used_weapon and not combat.lethal else None,
            'estimated': end.random_pending or end.heal_pending}


def _effect_advice(position, initial, own_hero, next_mana, metrics, deadline):
    choice = position['choice']
    target_only = choice['kind'] == 'effect_target'
    source = choice.get('source_entity_id')
    if source is None:
        matches = tuple(unit for unit in initial.own if unit.card_id and unit.card_id == choice.get('source_card_id'))
        source = matches[0].entity if len(matches) == 1 else None
    raw_options = choice.get('targets' if target_only else 'options') or ()
    offered_targets = choice.get('legal_targets')
    if offered_targets is None:
        offered_targets = [item.get('entity_id') for item in raw_options]
    actual_targets = frozenset(offered_targets) if target_only else None
    prepared = []
    for index, option in enumerate(raw_options):
        option_id = choice.get('effect_card_id') if target_only else option.get('card_id')
        ability = effect_for_option(option_id)
        targeted = {option.get('entity_id')} & actual_targets if target_only else None
        options = _ability_projections(initial, own_hero, ability, source=source, targets=targeted) if ability else ()
        impact = max(options, key=lambda row: (row.enemy_hero.health == 0, row.value), default=None)
        if target_only:
            target_id = option.get('entity_id')
            name = next((unit.name for unit in initial.enemy if unit.entity == target_id), '未确认目标')
        else:
            name = ability.name if ability else '效果待核对'
        if impact and impact.target and not target_only:
            label = f'选择{name} → {impact.target.name}'
        else:
            label = f'指定{name}' if target_only else f'选择{name}'
        row = _action(choice['kind'], label, (impact.reason if impact else '当前没有可核对的有效目标。' if ability else
                      '等待同步完整的效果信息。'), card_id=option_id,
                      target=impact.target.entity if impact and impact.target else None)
        row.update(name=name, choice_index=index, effect_card_id=option_id, recommended=False,
                   score=round(min(100, 45 + 3 * impact.value), 1) if impact else None)
        prepared.append((row, impact))
    rows = [row for row, _ in prepared]
    hero = own_hero
    end = initial
    combat = CombatResult((), False, initial.own, initial.enemy, hero, initial.enemy_hero)
    timed_out = False
    explanation = '等待确认可用效果与目标。'
    allowed = [(row, impact) for row, impact in prepared if impact]
    if allowed:
        primary, impact = max(allowed, key=lambda item: (item[1].enemy_hero.health == 0, item[1].value))
        primary['recommended'] = True
        end = replace(_update_projection(initial, impact), actions=(primary,), score=impact.value)
        if position.get('own_turn') is True:
            combat = _combat(end, hero, only_lethal=True)
            if not combat.lethal and not end.random_pending and metrics['mana'] is not None:
                end, combat, timed_out = _searched(end, hero, initial.mana, next_mana, deadline)
        else:
            combat = CombatResult((), end.enemy_hero.health == 0, end.own, end.enemy, end.own_hero, end.enemy_hero)
        explanation = f'推荐「{primary["name"]}」。' + ('当前可见伤害足够斩杀。' if combat.lethal else '')
    return end, combat, timed_out, explanation, rows


def _action_focus(action, catalog, enemy_hero, enemy_taunts):
    if action.get('location'):
        return '启动地标' if action['kind'] == 'location' else '布置地标'
    kind = action['kind']
    target = action.get('target_id')
    reason = action.get('reason') or ''
    if kind == 'attack':
        if target == enemy_hero and target is not None:
            return '打脸'
        if '愤怒残魂减少' in reason:
            return '交换降低费用'
        if '腾出一个场位' in reason:
            return '交换腾出场位'
        if '削弱目标' in reason:
            return '削弱目标'
        return '处理嘲讽' if reason.startswith('先处理嘲讽') else '交换稳场'
    if kind in {'effect', 'effect_target'}:
        return '选择技能效果' if kind == 'effect' else '指定技能目标'
    card = catalog.get(action.get('card_id'), {})
    effect = visible_card_effect(card)
    if action.get('friendly_lifesteal'):
        return '牺牲随从回血' if action['friendly_lifesteal'] == 'sacrifice' else '吸血回血'
    if effect.role == 'shield_excavate':
        return '发掘宝藏'
    if effect.role == 'discover_summon':
        return '开启发现召唤'
    if effect.role == 'random_damage':
        healing = '恢复 ' in reason
        summon = effect.summon_cost and '场位已满' not in reason
        return ('分摊伤害、回血并站场' if summon and healing else '分摊伤害并站场' if summon else
                '分摊伤害并回血' if healing else '分摊伤害')
    if effect.heal and '恢复' in reason:
        return '解场并回血'
    if kind == 'hero_power':
        if action.get('equipment'):
            return '装备武器'
        if action.get('hero_attack'):
            return '强化英雄攻击'
        if action.get('cards_gained'):
            return '补牌'
        if effect.role == 'summon':
            return '站场'
        if effect.role == 'damage' and target is not None:
            if target in enemy_taunts:
                return '处理嘲讽'
            return '打脸' if target == enemy_hero else '解场'
        return '使用英雄技能'
    if effect.role in {'coin', 'refresh'}:
        return '补足费用'
    if card.get('type') == 'MINION' or effect.role == 'summon':
        return '站场并补牌' if action.get('cards_gained') else '站场'
    if effect.role in {'damage', 'destroy', 'splash', 'silence', 'transform'}:
        if target in enemy_taunts:
            return '处理嘲讽'
        return '打脸' if target is not None and target == enemy_hero else '解场'
    if action.get('cards_gained'):
        return '补牌'
    if effect.role == 'buff':
        if action.get('hero_attack'):
            return '强化英雄攻击'
        return '强化场上随从'
    if action.get('equipment'):
        return '装备武器'
    return '打出手牌'


def _verified_attack_split(actions, own, enemy, enemy_hero):
    if len(actions) < 2:
        return False
    trade, face = actions[:2]
    if trade['kind'] != 'attack' or face['kind'] != 'attack' or face.get('target_id') != enemy_hero:
        return False
    small = next((unit for unit in own if unit.entity == trade.get('source_entity_id')), None)
    large = next((unit for unit in own if unit.entity == face.get('source_entity_id')), None)
    victim = next((unit for unit in enemy if unit.entity == trade.get('target_id')), None)
    if not (small and large and victim and small.attacks and large.attacks and small.attack and large.attack
            and small.attack < large.attack and victim.health and victim.entity in (small.targets or ())
            and enemy_hero is not None and enemy_hero in (large.targets or ())):
        return False
    after, defeated = _attack_outcome(small, victim)
    return (defeated.health == 0 and 'DEATHRATTLE' not in victim.tags
            and (after.health != 0 or 'DEATHRATTLE' not in small.tags))


def _strategy_cue(actions, catalog, enemy_hero, own, enemy, lethal):
    if not actions:
        return None
    enemy_taunts = {unit.entity for unit in enemy if 'taunt' in unit.tags and unit.entity is not None}
    primary = _action_focus(actions[0], catalog, enemy_hero, enemy_taunts)
    if lethal:
        return '先处理嘲讽，再完成斩杀' if primary == '处理嘲讽' else '优先完成可见斩杀'
    if primary == '交换稳场' and _verified_attack_split(actions, own, enemy, enemy_hero):
        return '低攻随从先交换，高攻随从再打脸'
    covered = set(primary.split('并'))
    for action in actions[1:]:
        focus = _action_focus(action, catalog, enemy_hero, enemy_taunts)
        novel = [part for part in focus.split('并') if part not in covered]
        if novel:
            return f'先{primary}，再{"并".join(novel)}'
    return f'先{primary}'


def recommend_turn(position, cards, *, budget_seconds=.35):
    """Rank verifiable plays and attacks, and plan a follow-up from known hand cards."""
    from arena_battle_lethal import damage_window

    start = perf_counter()
    deadline = start + min(1.5, max(0, float(budget_seconds)))
    catalog = cards if isinstance(cards, Mapping) else {card['id']: card for card in cards}
    position = position or {}
    own_rows = tuple(position.get('own_board') or ())[:BOARD_LIMIT]
    enemy_rows = tuple(position.get('opponent_board') or ())[:BOARD_LIMIT]
    own = tuple(_unit(row, catalog, board=own_rows, hand_count=position.get('own_hand_count'),
                      mana=position.get('max_mana')) for row in own_rows)
    enemy_mana = _nat(position.get('opponent_max_mana'))
    if enemy_mana is not None and position.get('own_turn') is True:
        enemy_mana = min(10, enemy_mana + 1)
    enemy = tuple(_unit(row, catalog, board=enemy_rows, hand_count=position.get('opponent_hand_count'),
                        mana=enemy_mana) for row in enemy_rows)
    weapon_row = position.get('own_weapon') or {}
    weapon = _weapon(weapon_row, catalog.get(weapon_row.get('card_id'), {}), equipped=True) if weapon_row else None
    own_hero = _unit(position.get('own_hero') or {}, catalog, '我方英雄', weapon=weapon)
    enemy_hero = _unit(position.get('opponent_hero') or {}, catalog, '敌方英雄')
    max_mana, mana = _nat(position.get('max_mana')), _nat(position.get('mana'))
    next_mana = _nat(position.get('next_mana'))
    if next_mana is None and max_mana is not None:
        next_mana = min(10, max_mana + 1)
    hand_count = _nat(position.get('own_hand_count'))
    metrics = {'own_attack': _field_attack(own) if 'own_board' in position else None,
               'opponent_attack': _field_attack(enemy) if 'opponent_board' in position else None,
               'own_hand_count': hand_count, 'opponent_hand_count': _nat(position.get('opponent_hand_count')),
               'mana': mana, 'max_mana': max_mana, 'turn_started_at': position.get('turn_started_at')}
    location_rows = tuple(row for row in (position.get('own_locations') or ()) if _nat(row.get('durability')) != 0)
    location_rows = location_rows[:max(0, BOARD_LIMIT - len(own))]
    own = (*own, *(_location_placeholder(row.get('entity_id', ('location-slot', index)), row.get('card_id'))
                   for index, row in enumerate(location_rows)))
    slots = min(BOARD_LIMIT, _nat(position.get('own_board_slots')) or len(own))
    own = (*own, *(Unit(f'occupied:{i}', None, '', 0, None, 0, frozenset({'dormant'}))
                   for i in range(max(0, slots - len(own)))))
    rows = tuple(position.get('own_hand') or ())[:HAND_LIMIT]
    choices = tuple(_options(rows, position.get('hero_power'), catalog))
    modeled = {option.index for option in choices if option.kind != 'POWER'}
    unmodeled = min((cost for index, row in enumerate(rows) if index not in modeled and row.get('legal') is True
                     and (cost := _number(row, catalog.get(row.get('card_id'), {}), 'cost')) is not None
                     and mana is not None and cost <= mana), default=None)
    power = next((card for card in choices if card.kind == 'POWER'), None)
    initial = Line(mana or 0, choices, own, enemy, enemy_hero, played=_nat(position.get('cards_played_this_turn')) or 0,
                   hand_count=max(len(rows), hand_count or 0), deck_count=_nat(position.get('own_deck_count')),
                   mana_cap=max_mana, own_hero=own_hero, healed_this_turn=position.get('healed_this_turn') is True,
                   corpses=_nat(position.get('own_corpses')),
                   unmapped_playable_cost=unmodeled,
                   opponent_secret_count=_nat(position.get('opponent_secret_count')) or 0,
                   ghoul_conditions_known=(position.get('opponent_board') is not None and
                                           position.get('opponent_secret_count', 0) is not None),
                   excavate_tier=_nat(position.get('own_excavate_tier')),
                   excavate_max_tier=_nat(position.get('own_excavate_max_tier')),
                   pending_fissure_hits=_pending_fissure_hits(position) if position.get('own_turn') is True else 0,
                   locations=tuple(live_locations(location_rows, catalog)))
    end = initial
    combat = CombatResult((), False, own, enemy, own_hero, enemy_hero)
    timed_out, status, choice_rows = False, 'waiting', None
    spell_max = 0
    window = None
    modal = position.get('choice') or {}
    if modal.get('kind') in {'effect', 'effect_target'}:
        status = modal['kind']
        end, combat, timed_out, summary, choice_rows = _effect_advice(position, initial, own_hero, next_mana, metrics, deadline)
    elif position.get('own_turn') is False:
        status, summary = 'opponent_turn', '对方回合。先看下回合可用的手牌。'
    elif position.get('own_turn') is not True or position.get('decision_ready') is False:
        summary = '正在同步当前回合和可操作选项。'
    else:
        status = 'ready'
        if (mana is not None and enemy_hero.health and enemy_hero.entity is not None
                and position.get('opponent_board') is not None and not position.get('finished')):
            window = damage_window(initial, start + min(.065, (deadline - start) * .23))
        combat = _combat(end, own_hero, only_lethal=True)
        if not combat.lethal or any(a.get('may_miss') for a in combat.actions):
            if mana is None:
                combat = _combat(end, own_hero)
            else:
                finish, spell_max = _spell_finish(initial)
                if finish:
                    end, combat = finish, _combat(finish, own_hero)
                elif window and window.finish:
                    end = window.finish
                    combat = _combat(end, own_hero, only_lethal=True)
                else:
                    end, combat, timed_out = _searched(end, own_hero, mana, next_mana, deadline)
        if combat.lethal:
            summary = '当前可见伤害足够斩杀，优先结束对局。'
        elif end.heal_pending:
            summary = '先吸血并观察奥秘结算，确认实际回血后再打出增益随从。'
        elif mana is None:
            summary = '费用待确认。先显示可核对的攻击动作。' if combat.actions else '正在同步当前可用费用。'
        elif end.actions or combat.actions:
            spent = mana - end.mana
            summary = (f'这条路线使用 {spent} 费，剩余 {end.mana} 费。' if spent >= 0 else
                       f'这条路线补充临时法力后剩余 {end.mana} 费。')
        elif unmodeled is not None:
            summary = '有可用手牌，先核对牌面和目标，再决定是否用剩余费用发动英雄技能。'
        elif not choices or not any(choice.usable and choice.cost <= mana for choice in choices):
            summary = '当前未发现可确认的出牌动作。'
        else:
            summary = '当前可考虑保留手牌，等待更合适的目标或下回合。'
    actions = [*end.actions, *combat.actions]
    if status == 'ready' and not combat.lethal and not any(action['kind'] == 'attack' for action in actions):
        frozen_taunt = next((unit for unit in combat.enemy if {'frozen', 'taunt'} <= unit.tags and _damageable(unit)), None)
        forced = [unit for unit in combat.own if frozen_taunt and unit.attacks and frozen_taunt.entity in (unit.targets or ())]
        if forced and frozen_taunt.health and sum((unit.attack or 0) * unit.attacks for unit in forced) < frozen_taunt.health:
            summary += f'现有攻击无法击杀冻结的{frozen_taunt.name}，先保留随从。'
    next_mana = max(0, next_mana - end.overload) if next_mana is not None else None
    next_cue = None
    if combat.lethal:
        next_turn, next_summary = (), ''
    elif end.random_pending:
        next_turn, next_summary = (), '随机效果结算后重新规划。'
    elif end.heal_pending:
        next_turn, next_summary = (), '吸血和奥秘结算后重新规划。'
    elif status not in {'ready', 'opponent_turn'} or position.get('own_board') is None or position.get('opponent_board') is None:
        next_turn, next_summary = (), '等待当前场面和选项同步。'
    else:
        next_own = tuple(unit for unit in combat.own if _stays_next_turn(unit))
        next_enemy = tuple(unit for unit in combat.enemy if _stays_next_turn(unit))
        if initial.pending_fissure_hits:
            next_own = _after_fissures(next_own, initial.pending_fissure_hits)
            next_enemy = _after_fissures(next_enemy, initial.pending_fissure_hits)
        locations, own_death = _location_after_friendly_death(end, next_own)
        if (end.unresolved_enemy_death or own_death or _unresolved_death(end.own, next_own)
                or _unresolved_death(end.enemy, next_enemy)):
            next_turn, next_summary = (), '有亡语待结算，结算后按实际场面重新规划。'
        else:
            after = replace(end, own=next_own, enemy=next_enemy, own_hero=combat.own_hero, enemy_hero=combat.enemy_hero,
                            locations=locations)
            next_turn, next_summary, next_cue = _forecast(after, next_mana, power, catalog, deadline)
    if status == 'ready' and initial.pending_fissure_hits and not combat.lethal:
        summary += f'对手下回合开始时有已知的邪能陷隙，共 {initial.pending_fissure_hits} 次群伤，每次基础 2 点。'
        if next_turn:
            next_summary += '已按延迟群伤预留补场空间，结算后重新评估。'
    strategy_cue = _strategy_cue(actions, catalog, enemy_hero.entity, own, enemy, combat.lethal)
    if status == 'ready' and not combat.lethal and combat.hold_reason:
        hold = '保留武器' if combat.own_hero.weapon else '英雄暂不攻击'
        if actions:
            summary += f'{hold}。{combat.hold_reason}'
        else:
            strategy_cue = hold + ('，结束回合' if mana == 0 and not timed_out else '')
            summary = combat.hold_reason
    if actions and actions[0].get('heal_setup') and not combat.lethal:
        payoff = next((option.name for option in choices if option.effect.role == 'healed_buff'
                       and any(action.get('card_id') == option.card_id for action in actions[1:])), None)
        if payoff:
            strategy_cue = f'先吸血，回血后再出{payoff}'
    spell_damage = sum(action.get('spell_damage', 0) for action in actions)
    may_miss = any(action.get('may_miss') for action in actions)
    uncertain = bool(combat.lethal and (may_miss or initial.opponent_secret_count))
    if status == 'ready' and combat.lethal and spell_damage:
        pure = all('spell_damage' in action for action in actions)
        strategy_cue = ('法术斩杀' if pure else '组合斩杀') + ('待确认' if uncertain else '，直击敌方英雄' if pure else '，按顺序出手')
        summary = (f'法术直伤 {spell_damage} 点 · 共用 {mana - end.mana} 费'
                   if pure else f'其中法术直伤 {spell_damage} 点。按顺序完成斩杀。')
        if uncertain:
            summary = f'预计法术直伤 {spell_damage} 点，对方有奥秘，先试探再判断。'
    if uncertain and may_miss:
        strategy_cue = '可能斩杀，攻击目标随机'
        summary = '有随从可能攻击错误目标。先看实际命中，再重新判断。'
        actions = actions[:next(i for i, a in enumerate(actions, 1) if a.get('may_miss'))]
        actions[-1]['reason'] = summary
    elif uncertain and not spell_damage:
        strategy_cue = '有奥秘，斩杀待确认'
        summary = '对方有奥秘，先试探再判断。'
    if window:
        target = _effective_health(enemy_hero)
        window.damage = max(window.damage, spell_max)
        if combat.lethal and not may_miss:
            window.damage = max(window.damage, target)
        metrics.update(lethal_damage=window.damage, lethal_max=max(window.damage, window.maximum),
                       lethal_target=target, lethal_estimated=bool(initial.opponent_secret_count),
                       lethal_limited=window.limited)
        if not combat.lethal and window.damage < target <= window.maximum and window.possible:
            labels = '，'.join(a['label'].replace(' → 敌方英雄', '打脸') for a in window.possible)
            summary = f'随机斩杀机会（需命中）· {labels}。结算后重新判断。\n' + summary
    result = {'status': status, 'summary': summary, 'actions': actions, 'next_turn': list(next_turn),
              'next_summary': next_summary, 'metrics': metrics, 'remaining_mana': end.mana if mana is not None else None,
              'next_mana': next_mana, 'lethal': combat.lethal and not uncertain, 'timed_out': timed_out,
              'spell_damage': spell_damage, 'spell_max': spell_max,
              'strategy_cue': strategy_cue, 'next_strategy_cue': next_cue,
              'benefits': _plan_benefits(initial, end, combat, own_hero, metrics)}
    if uncertain:
        result['benefits']['estimated'] = True
        result['next_summary'] = '攻击目标确定后重新规划。' if may_miss else '奥秘结算后重新规划。'
    if choice_rows is not None:
        result['choice_rows'] = choice_rows
    if status == 'ready' and not (combat.lethal or timed_out) and mana is not None:
        if alternate := _location_alternative(initial, actions):
            result['location_alternative'] = alternate
    if status == 'ready' and not combat.lethal and end.locations:
        result['location_status'] = tuple(location_status(end.locations))
    result['elapsed_ms'] = round((perf_counter() - start) * 1000, 2)
    return result


def recommend_effect_choice(position, cards, *, budget_seconds=.35):
    """Evaluate a verified effect menu or its follow-up targeting prompt."""
    return recommend_turn(position, cards, budget_seconds=budget_seconds)
