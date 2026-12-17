"""Describe printed minion bodies and directly supported tactical traits."""

import re


_HTML = re.compile(r"</?[^>]+>")
_SENTENCES = re.compile(r"[。！？；;.!?]+")
_CLAUSES = re.compile(r"[，,：:]+")
_COMPOUND_EFFECT = re.compile(
    r"(?:并且?|然后|再)(?=(?:抽|发现|获取|获得|召唤|消灭|变形|使|恢复))"
    r"|\s+(?:and |then )(?:then )?(?=(?:draw|discover|add|put|summon|give|destroy|restore|gain)\b)", re.I,
)
_ACTION_START = re.compile(
    r"^(?:(?:你)?(?:随机)?(?:获得|获取|造成|抽|恢复|召唤|发现|给予|使|消灭|将|把)"
    r"|(?:you )?(?:gain|draw|discover|add|put|summon|give|destroy|restore|deal)\b)", re.I,
)
_QUANTITY = r"(?:\d+|[一二两三四五六七八九十]+|等量的?)"
_ZH_DRAW = re.compile(rf"^(?:你)?抽(?:取)?(?:\s*{_QUANTITY}张|牌(?:直到|直至|$))")
_EN_DRAW = re.compile(r"^(?:you )?draw(?: an?| \d+| two| three| four| five| cards? until)\b", re.I)
_ZH_DISCOVER = re.compile(rf"^(?:你)?发现{_QUANTITY}张")
_ZH_GAIN = re.compile(rf"^(?:你)?(?:随机)?(?:获取|获得)\s*{_QUANTITY}张")
_ZH_TO_HAND = re.compile(r"^(?:随机)?(?:将|把)[^，。；]{1,48}(?:置入|放入|加入|置于)你的手牌")
_EN_DISCOVER = re.compile(r"^discover (?:an?|\d+|two|three)\b.{0,38}\b(?:cards?|spells?|minions?|weapons?|dragon|beast)\b", re.I)
_EN_TO_HAND = re.compile(r"^(?:add|put) (?:an?|\d+|two|three|copies|a copy)\b.{0,55}\b(?:to|into) your hand\b", re.I)
_DECK_DESTINATION = re.compile(r"牌库顶|牌库的顶部|洗入[^，。；]{0,12}牌库|top of (?:your |the )?deck|shuffle[^.!?]{0,28}\bdeck\b", re.I)
_FROM_DECK = re.compile(r"从(?:你|对手|双方)?的?牌库(?:中)?|你(?:的)?牌库中的|(?:from|in) (?:your |the |their )?deck\b", re.I)
_ZH_SUMMON = re.compile(rf"^(?:从你的牌库中)?(?:随机)?召唤(?:额外的?)?{_QUANTITY}(?:个|只|名|条|具|头|张)")
_EN_SUMMON = re.compile(r"^summon (?:an?|\d+|two|three|four|five)\b", re.I)
_ENEMY_SUMMON = re.compile(r"(?:为|给)你的对手|(?:为|给|在)敌方|召唤[^，。；]{0,30}在对手|\b(?:for your opponent|on your opponent's side)\b", re.I)
_BOARD_KEYWORDS = frozenset({"TAUNT", "DIVINE_SHIELD", "REBORN", "ELUSIVE", "STEALTH", "COLOSSAL"})
_ZH_FRIENDLY_BUFF = re.compile(
    r"^(?:使|令|给予?|你的|相邻|友方)[^，。；]{0,45}"
    r"(?:随从|野兽|机械|亡灵|元素|龙|恶魔|海盗|鱼人|图腾|纳迦|野猪人|德莱尼|手牌)"
    r"[^，。；]{0,18}(?:(?:获得|拥有|具有)\s*[+＋]|属性值翻倍|攻击力翻倍|获得圣盾)"
)
_EN_FRIENDLY_BUFF = re.compile(
    r"^(?:give (?:an? |other |adjacent |your )?(?:friendly |other )?(?:minions?|beasts?|pirates?|murlocs?|dragons?)"
    r"\b.{0,36}(?:\+\d|divine shield)|double the stats of .{1,35}\byour\b)", re.I,
)
_OTHER_TEAM = re.compile(r"敌方|对手|\benemy\b|\bopponent\b", re.I)
_SELF = re.compile(r"(?:本随从|该随从)的?|\bthis minion\b", re.I)
_SURVIVAL = re.compile(r"^(?:(?:本|该)随从的生命值翻倍|(?:本|该)随从获得圣盾|double this minion's health)", re.I)
_REMOVAL = re.compile(
    r"^(?:(?:随机)?(?:消灭|变形).{0,24}(?:敌方随从|敌方角色|一个随从|所有随从|所有其他随从)"
    r"|对.{0,24}(?:敌方随从|所有随从)造成.{0,18}伤害"
    r"|(?:destroy|transform) .{0,18}(?:enemy minion|a minion|all minions)\b)", re.I,
)
_SUSTAIN = re.compile(r"^(?:为你的英雄恢复|为你的英雄获得护甲|获得\d+点护甲|restore .{1,24} health to your hero\b|gain \d+ armor\b)", re.I)


def _text(value):
    return " ".join(_HTML.sub("", str(value or "")).replace("[x]", "").replace("&", " ").split())


def _integer(value, *, minimum=0):
    return type(value) is int and value >= minimum


def _body(card):
    attack, health, cost = (card.get(key) for key in ("attack", "health", "cost"))
    if not (_integer(attack) and _integer(health, minimum=1) and _integer(cost)) or card.get("hideCost"):
        return None
    total = attack + health
    benchmark = 2 * cost + 1
    return {"attack": attack, "health": health, "total": total, "benchmark": benchmark, "meets": total >= benchmark}


def _actions(sentence):
    for part in _CLAUSES.split(sentence):
        part = part.strip()
        if _ACTION_START.search(part):
            yield from (piece.strip() for piece in _COMPOUND_EFFECT.split(part))
        else:
            yield part


def _traits(card):
    raw = (card.get("mechanics"), card.get("tags"))
    mechanics = {str(key).upper() for values in raw for key in ((values,) if isinstance(values, str) else values or ())}
    facts = set()
    if mechanics & _BOARD_KEYWORDS:
        facts.add("站场")
    if "LIFESTEAL" in mechanics:
        facts.add("续航")

    for english, value in ((False, card.get("text")), (True, card.get("text_en"))):
        for sentence in _SENTENCES.split(_text(value)):
            held = not _DECK_DESTINATION.search(sentence)
            for part in _actions(sentence):
                if (_EN_DRAW if english else _ZH_DRAW).search(part):
                    facts.add("过牌")
                if held and not _FROM_DECK.search(part):
                    gained = (_EN_DISCOVER.search(part) or _EN_TO_HAND.search(part)) if english else (
                        _ZH_DISCOVER.search(part) or _ZH_GAIN.search(part) or _ZH_TO_HAND.search(part)
                    )
                    if gained:
                        facts.add("补牌")
                if ((_EN_SUMMON if english else _ZH_SUMMON).search(part) and not _ENEMY_SUMMON.search(part)
                        or _SURVIVAL.search(part)):
                    facts.add("站场")
                if ((_EN_FRIENDLY_BUFF if english else _ZH_FRIENDLY_BUFF).search(part)
                        and not _OTHER_TEAM.search(part) and not _SELF.search(part)):
                    facts.add("增益")
                if _REMOVAL.search(part):
                    facts.add("解场")
                if _SUSTAIN.search(part):
                    facts.add("续航")
    return [label for label in ("过牌", "补牌", "增益", "站场", "解场", "续航") if label in facts]


def minion_profile(card):
    """Return a fixed printed body and independently verified minion traits."""
    if str(card.get("type") or "").upper() != "MINION":
        return None, []
    return _body(card), _traits(card)
