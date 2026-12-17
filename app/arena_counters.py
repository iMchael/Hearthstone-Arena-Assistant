"""Read-only mechanism ledger. Never use concealed cards or renderer duplicates."""

from collections import Counter
from dataclasses import dataclass, replace

from arena_counter_catalog import card_features, counter_rules, play_history_progress


PLAYER_TAGS = {
    'NUM_FRIENDLY_MINIONS_THAT_DIED_THIS_GAME': 'friendly_deaths',
    'NUM_RESOURCES_SPENT_THIS_GAME': 'mana_spent',
    'NUM_SPELLS_PLAYED_THIS_GAME': 'spells_played',
    'NUM_TIMES_HERO_POWER_USED_THIS_GAME': 'hero_power',
    'NUM_HERO_POWER_DAMAGE_THIS_GAME': 'hero_power_damage',
    'AMOUNT_HEALED_THIS_GAME': 'healing',
    'ARMOR_GAINED_THIS_GAME': 'armor',
    'OVERLOAD_THIS_GAME': 'overload',
    'CORPSES': 'corpses',
    'CORPSES_SPENT_THIS_GAME': 'corpses_spent',
    'FATIGUE': 'fatigue',
    'CURRENT_EXCAVATE_TIER': 'excavate',
    'NUM_CARDS_DRAWN_THIS_TURN': 'draws',
    **{f'CTHUN_ABILITY{i}_USED': f'cthun_{i}' for i in range(1, 5)},
}
_PROGRESS_TAGS = {'QUEST_PROGRESS', 'QUEST_PROGRESS_TOTAL', 'COST'}
_HELD_TOTALS = ('mana_spent', 'armor', 'overload', 'healing', 'corpses_gained')


@dataclass(frozen=True)
class EntityProgress:
    uid: int
    card_id: str
    zone: str
    tags: tuple
    # Entry snapshots for effects that count only while this exact copy is held.
    entry: tuple | None


@dataclass(frozen=True)
class CounterFacts:
    values: tuple = ()
    entities: tuple = ()
    summons: tuple = ()
    attacks: tuple = ()
    costs: tuple = ()
    abilities: tuple = ()
    incomplete: bool = False


def merge_facts(previous, current, lagging):
    """A reconnect reprints totals. Union event keys and keep the newest gauges."""
    if lagging:
        return previous
    old = {e.uid: e for e in previous.entities}
    entities = []
    for e in current.entities:
        prior = old.get(e.uid)
        if prior and prior.card_id == e.card_id and prior.zone == e.zone == 'HAND' and not e.entry:
            e = replace(e, entry=prior.entry)
        entities.append(e)
    values = dict(previous.values)
    for key, value in current.values:
        values[key] = (value if key in ('corpses', 'excavate', 'turn_draws') else max(value, values.get(key, 0)))
    return CounterFacts(tuple(values.items()), tuple(entities),
                        tuple(dict.fromkeys(previous.summons + current.summons)),
                        tuple(dict.fromkeys(previous.attacks + current.attacks)),
                        tuple({**dict(previous.costs), **dict(current.costs)}.items()),
                        tuple(dict.fromkeys(previous.abilities + current.abilities)), True)


def _key(play):
    return play.turn, play.entity_id, play.occurrence


class CounterTracker:
    def __init__(self):
        self.values = {1: {}, 2: {}}
        self.tags = {}
        self.entries = {}
        self.draws = Counter()
        self.summons = []
        self.attacks = []
        self.costs = {}
        self.abilities = []
        self.serial = Counter()
        self.pending_summons = set()

    def _baseline(self, seat):
        return (tuple(self.values[seat].get(key, 0) for key in _HELD_TOTALS),
                sum(a[0] == seat for a in self.attacks), sum(s[0] == seat for s in self.summons))

    def tag(self, match, uid, tag, value):
        seat = match.players.get(uid)
        if seat and tag in PLAYER_TAGS and value.isdigit():
            key = PLAYER_TAGS[tag]
            if key == 'draws':
                self.draws[seat, match.turn] = max(self.draws[seat, match.turn], int(value))
            else:
                stats = self.values[seat]
                n = int(value)
                if key == 'mana_spent' and match.blocks:
                    # Only the actual resource delta of this play is spend.
                    # A cost printed on a free or discounted card is not.
                    play = match.blocks[-1]
                    if play and play.player == seat and ('mana_spent' in stats or match.opening_observed):
                        delta = n - stats.get('mana_spent', 0)
                        if delta > 0:
                            self.costs[_key(play)] = (seat, delta)
                if key == 'excavate' and n != stats.get(key, 0):
                    # Tier wraps back to zero after the final treasure.
                    stats['excavations'] = stats.get('excavations', 0) + 1
                elif key == 'corpses':
                    stats['corpses_gained'] = stats.get('corpses_gained', 0) + max(0, n - stats.get(key, 0))
                stats[key] = n
        elif tag == 'TAG_SCRIPT_DATA_NUM_1' and match.entities[uid].card_id == 'BE_784' and value.isdigit():
            # Verified remaining mana on Y'Shaarj only. The same script tag has
            # unrelated meanings on other cards.
            self.tags.setdefault(uid, {})['remaining_mana'] = int(value)
        elif tag in _PROGRESS_TAGS and value.isdigit():
            self.tags.setdefault(uid, {})[tag] = int(value)
        elif tag == 'ZONE':
            entity = match.entities[uid]
            if entity.zone == value:
                return
            if value == 'HAND':
                if entity.zone or match.phase == 'mulligan' or entity.creator:
                    # Current hand can be reported as a batch after a reconnect.
                    self.entries[uid] = (len(match.events), len(match.graveyard.deaths),
                                         self._baseline(1), self._baseline(2))
            else:
                self.entries.pop(uid, None)
            self.pending_summons.discard(uid)
            if value == 'PLAY' and match.phase == 'playing':
                self.pending_summons.add(uid)

    def details(self, match, uid):
        if uid not in self.pending_summons:
            return
        e = match.entities[uid]
        if e.card_type in ('', 'INVALID') or not e.card_id or e.owner not in (1, 2):
            return
        self.pending_summons.discard(uid)
        if e.card_type == 'MINION' and e.zone == 'PLAY':
            k = ('summon', match.turn, uid)
            self.serial[k] += 1
            self.summons.append((e.owner, match.turn, uid, self.serial[k], e.card_id))

    def block(self, match, kind, source):
        if kind not in ('ATTACK', 'POWER') or match.phase != 'playing':
            return
        uid = match.reference(source)
        e = match.entities.get(uid)
        if not e or e.owner not in (1, 2):
            return
        if kind == 'ATTACK' and uid == match.heroes.get(e.owner):
            key = ('attack', match.turn, uid)
            self.serial[key] += 1
            self.attacks.append((e.owner, match.turn, uid, self.serial[key]))
        if kind == 'POWER' and e.card_id.startswith('BE_013t'):
            self.abilities.append((e.owner, e.card_id))

    def play(self, action, complete):
        if complete and ('mana_spent' in self.values[action.player] or
                         self.tags.get(action.entity_id, {}).get('COST') == 0):
            self.costs.setdefault(_key(action), (action.player, 0))

    def snapshot(self, match, seat):
        if seat not in (1, 2):
            return CounterFacts()
        rows = []
        for uid, e in match.entities.items():
            if e.owner != seat or not e.card_id:
                continue
            tags = self.tags.get(uid, {})
            if e.zone not in ('HAND', 'PLAY', 'SECRET') and not tags.get('QUEST_PROGRESS'):
                continue
            if e.card_type in ('ENCHANTMENT', 'HERO', 'PLAYER', 'HERO_POWER') and 'QUEST_PROGRESS' not in tags:
                continue
            entry = self.entries.get(uid)
            if entry:
                i, j, *_ = entry
                marker = _key(match.events[i - 1]) if i else ()
                entry = marker, j, entry[seat + 1]
            rows.append(EntityProgress(uid, e.card_id, e.zone, tuple(tags.items()), entry))
        stats = dict(self.values[seat])
        stats['cards_drawn'] = sum(n for (owner, _), n in self.draws.items() if owner == seat)
        stats['turn_draws'] = self.draws[seat, match.turn]
        return CounterFacts(tuple(stats.items()), tuple(rows),
                            tuple(row[1:] for row in self.summons if row[0] == seat),
                            tuple(row[1:] for row in self.attacks if row[0] == seat),
                            tuple((key, n) for key, (owner, n) in self.costs.items() if owner == seat),
                            tuple(dict.fromkeys(cid for owner, cid in self.abilities if owner == seat)),
                            not match.opening_observed)


def _matches(card, selectors, cost):
    for field, wanted in selectors.items():
        value = card.get(field) if field != 'cost' else cost
        if isinstance(value, (list, tuple)):
            if wanted not in value and not (field == 'race' and 'ALL' in value):
                return False
        elif value != wanted:
            return False
    return True


def _row(key, title, value, detail, target=None, *, exact=True, card_id=None, repeat=False):
    reached = bool(target and value >= target and exact)
    progress = f'{value}/{target}' if target else str(value)
    if repeat and target:
        detail = f'已触发 {value // target} 次 · {detail}' if exact else detail
        progress = f'{value % target}/{target}'
        reached = False
    return dict(key=key, title=title, value=value, target=target, detail=detail, reached=reached,
                display=('' if exact else '≥') + progress, exact=exact, card_id=card_id,
                fraction=(value % target if repeat else min(value, target)) / target if target else None)


def counter_rows(state, catalog, starting_deck=()):
    """Build JSON-compatible sidebar data from confirmed local cards and objective logs."""
    seat = state.local_player
    if seat not in (1, 2):
        return []
    rules, features = counter_rules(), card_features()
    facts = state.counter_facts
    stats, costs = dict(facts.values), dict(facts.costs)
    own = [p for p in state.plays if p.player == seat]
    active = list(dict.fromkeys([e.card_id for e in facts.entities] +
                                [p.card_id for p in own] + [cid for cid in starting_deck if isinstance(cid, str)]))
    rows, supporting = [], []
    plagues = state.plagues
    if plagues.shuffles or plagues.endless:
        status = '海拉生效 · 永久' if plagues.endless else '对手牌库'
        rows.append(_row('plagues', '疫病 · 累计洗入', plagues.shuffles,
                         f'{status} · 剩余 {plagues.outstanding} 张\n'
                         f'新增 {plagues.added} · 洗回 {plagues.returned} · 抽中 {plagues.drawn} · 移除 {plagues.removed}'))

    def card(cid):
        return features.get(cid) or catalog.get(cid, {})

    cthun = rules.get('BE_013', {})
    mapping = cthun.get('abilities', {})
    names = [mapping.get(f'BE_013t{i}', name) for i, name in enumerate(('愤怒', '领域', '凝视', '仆从'), 1)]
    marked = {name for i, name in enumerate(names, 1) if stats.get(f'cthun_{i}')}
    marked.update(mapping[cid] for cid in facts.abilities if cid in mapping)
    if marked or 'BE_013' in active:
        missing = [name.removeprefix('克苏恩的') for name in names if name not in marked]
        detail = '还差' + '、'.join(missing) + ' · 集齐后效果变为四倍' if missing else '四种技能均已触发 · 效果变为四倍'
        rows.append(_row('cthun', '克苏恩，帝国之眼', len(marked), detail, 4, card_id='BE_013'))

    native = set()
    for entity in facts.entities:
        tags = dict(entity.tags)
        cid = entity.card_id
        rule = rules.get(cid, {})
        objective = rule.get('metric') == 'quest' or 'QUEST_PROGRESS' in tags
        target = tags.get('QUEST_PROGRESS_TOTAL') or (rule.get('target') if objective else None)
        if (not target and not tags.get('QUEST_PROGRESS')) or (
                entity.zone not in ('PLAY', 'SECRET') and not tags.get('QUEST_PROGRESS')):
            continue
        native.add(entity.uid)
        name = rule.get('name') or card(cid).get('name') or '任务进度'
        rows.append(_row(f'quest/{entity.uid}', name, tags.get('QUEST_PROGRESS', 0),
                         rule.get('effect') or '日志记录的触发进度', target, card_id=cid))

    def measured(rule_id, rule, entity):
        metric, scope = rule['metric'], rule['scope']
        selectors = rule.get('filter') or {}
        exact = not facts.incomplete
        plays, dead = own, state.deaths
        attacks, summons = facts.attacks, facts.summons
        if metric == 'minion_mana':
            for item in facts.entities:
                if item.card_id == 'BE_784' and item.zone == 'HAND':
                    remaining = dict(item.tags).get('remaining_mana')
                    if remaining is not None and 0 <= remaining <= 30:
                        return 30 - remaining, True
        if scope == 'hand':
            if not entity.entry:
                return None
            marker, offset, (before, num_attacks, num_summons) = entity.entry
            if marker:
                index = next((i for i, p in enumerate(state.plays) if _key(p) == marker), None)
                if index is None:
                    return None
                plays = [p for p in state.plays[index+1:] if p.player == seat]
            dead = dead[offset:]
            attacks, summons = attacks[num_attacks:], summons[num_summons:]
            if metric in _HELD_TOTALS:
                return max(0, stats.get(metric, 0) - before[_HELD_TOTALS.index(metric)]), exact
        elif scope == 'turn':
            if metric == 'cards_drawn':
                return stats.get('turn_draws', 0), True
            plays = [p for p in own if p.turn == state.turn]
            dead = [p for p in state.deaths if p.turn == state.turn]
        if scope == 'game' and not selectors and metric in stats:
            return stats[metric], metric not in ('cards_drawn', 'excavations') or exact
        if scope == 'game' and not selectors and metric in ('hero_power', 'hero_power_damage', 'armor',
                'overload', 'healing', 'corpses_spent', 'excavations'):
            return 0, exact
        progress = play_history_progress(rule, plays, state.turn)
        if progress is not None:
            return progress, exact
        if metric == 'native':
            value = dict(entity.tags).get(rule.get('tag'))
            if value is not None:
                return value, True
            return None
        if metric in ('friendly_deaths', 'infuse', 'deaths'):
            return sum((metric == 'deaths' or d.player == seat)
                       and _matches(card(d.card_id), selectors, card(d.card_id).get('cost')) for d in dead), exact
        if metric == 'hero_attacks':
            return sum(scope != 'turn' or a[0] == state.turn for a in attacks), exact
        if metric == 'minions_summoned':
            return sum((scope != 'turn' or turn == state.turn) and not (rule_id == 'TSC_934' and cid == rule_id)
                       and _matches(card(cid), selectors, card(cid).get('cost'))
                       for turn, _, _, cid in summons), False
        if metric not in ('cards_played', 'spells_played', 'minions_played', 'spell_mana', 'minion_mana', 'spell_schools'):
            return None
        total, schools = 0, set()
        for p in plays:
            c = card(p.card_id)
            if not c and (metric != 'cards_played' or selectors):
                exact = False
                continue
            if metric.startswith('spell') and c.get('type') != 'SPELL':
                continue
            if metric.startswith('minion') and c.get('type') != 'MINION':
                continue
            spent = costs.get(_key(p))
            if ('cost' in selectors or metric.endswith('_mana')) and spent is None:
                exact = False
                continue
            if not _matches(c, selectors, spent):
                continue
            if c.get('school'):
                schools.add(c['school'])
            total += spent if metric.endswith('_mana') else 1
        return (len(schools) if metric == 'spell_schools' else total), exact

    for cid in active:
        rule = rules.get(cid)
        if not rule or rule['metric'] in ('plagues', 'cthun_abilities', 'quest'):
            continue
        if rule.get('requires_board') and not any(e.card_id == cid and e.zone == 'PLAY' for e in facts.entities):
            continue
        by_copy = rule['scope'] in ('hand', 'entity')
        copies = ([e for e in facts.entities if e.card_id == cid and e.uid not in native
                   and (e.zone == 'HAND' or rule['scope'] == 'entity' and e.zone in ('PLAY', 'SECRET'))]
                  if by_copy else [None])
        for index, entity in enumerate(copies, 1):
            result = measured(cid, rule, entity)
            if result is None:
                continue
            value, exact = result
            title = rule['name'] + (f' · {index}' if len(copies) > 1 else '')
            detail = ' · '.join(filter(None, [rule['label'], rule.get('effect')]))
            key = f'{cid}/{entity.uid}' if entity else cid
            rows.append(_row(key, title, value, detail, rule.get('target'), card_id=cid, exact=exact,
                             repeat=rule.get('repeat', False)))

    if 'corpses' in stats or 'corpses_spent' in stats:
        supporting.append(_row('corpses', '残骸 · 可用', stats.get('corpses', 0),
                               f'本局已消耗 {stats.get("corpses_spent", 0)} 份'))
    for key, title in (('excavate', '发掘层级'), ('hero_power_damage', '英雄技能伤害'), ('hero_power', '英雄技能使用'),
                       ('friendly_deaths', '友方随从死亡'), ('spells_played', '法术使用'), ('cards_drawn', '抽牌'),
                       ('healing', '治疗量'), ('armor', '获得护甲'), ('overload', '过载'),
                       ('fatigue', '疲劳'), ('mana_spent', '已消耗法力')):
        if stats.get(key):
            supporting.append(_row(key, title, stats[key], '', exact=key != 'cards_drawn' or not facts.incomplete))
    return rows + supporting
