"""Search current-turn face damage independently from board-control preferences."""

from dataclasses import dataclass, replace
from itertools import chain
from time import perf_counter

from arena_battle_strategy import (
    BOARD_LIMIT, Line, _BURSTS, _action, _attack_outcome, _attackable, _choices,
    _damageable, _effective_health, _ghoul_enemies, _healing_converted, _hurt,
    _lifesteal_heal, _location_after_friendly_death, _location_lines, _remaining,
    _unresolved_death, _weapon_hit, _weapon_swing,
)


@dataclass
class Window:
    damage: int = 0
    maximum: int = 0
    finish: Line | None = None
    possible: tuple = ()
    limited: bool = False


def _actors(line):
    converted = _healing_converted(line.own)
    for unit in (*line.own, line.own_hero):
        if (unit.entity is not None and unit.attacks and unit.attack and unit.health != 0
                and not unit.tags.intersection({'frozen', 'dormant', 'cant_attack'})
                and _weapon_swing(unit, converted)[0].health != 0):
            yield unit


def _room(line, actors, taunts, allow_risk):
    """Cheap terminal score for spending all currently legal face attacks."""
    face = line.enemy_hero
    amounts = []
    for unit in actors:
        if not allow_risk and 'misdirect' in unit.tags and _ghoul_enemies(line.enemy):
            continue
        if not _attackable(unit, face, taunts, line.cleared_taunts):
            continue
        swings = unit.attacks
        if unit.weapon and not unit.weapon.minion_costs_attack:
            swings = min(swings, unit.weapon.durability)
        amounts.extend([unit.attack] * swings)
    return sum(amounts) - (min(amounts, default=0) if 'divine_shield' in face.tags else 0)


def _strikes(line, actors, taunts, trade):
    """A single actual swing, including shield, durability, retaliation and Taunt."""
    face = line.enemy_hero
    converted = _healing_converted(line.own)
    victims = (face, *line.enemy) if taunts or trade else (face,)
    for actor in actors:
        for target in victims:
            if target.health is None or not _attackable(actor, target, taunts, line.cleared_taunts):
                continue
            if not target.hero and (actor.hero and target.attack is None or not actor.health):
                continue
            if not target.hero and actor.targets is None and 'projected' not in actor.tags:
                continue
            after, defender = _attack_outcome(actor, target, healing_converted=converted)
            if actor.hero and after.health == 0:
                continue
            own = line.own if actor.hero else _remaining(line.own, after)
            enemy = line.enemy if target.hero else _remaining(line.enemy, defender)
            if _unresolved_death(line.enemy, enemy) or _unresolved_death(line.own, own):
                continue
            hero, recovery = _lifesteal_heal(after if actor.hero else line.own_hero, actor, target, line.own)
            cleared = line.cleared_taunts
            if target.hero:
                face_after = defender
                dealt = 0 if 'divine_shield' in face.tags else actor.attack
                reason = f'先打脸 {dealt} 点，对方剩 {defender.health} 血、{defender.armor} 甲。' if dealt else '先打破圣盾。'
            else:
                face_after, _ = _lifesteal_heal(face, target, actor, enemy)
                if target.entity in taunts and not defender.health:
                    cleared = cleared | {target.entity}
                reason = '先处理嘲讽，腾出打脸路线。' if taunts else '先处理分摊伤害的目标。'
            name = '英雄用' + actor.weapon.name if actor.weapon else actor.name
            action = _action('attack', f'{name} → {target.name}', reason, source=actor.entity,
                             target=target.entity, card_id=actor.card_id)
            if 'misdirect' in actor.tags and _ghoul_enemies(line.enemy):
                action['may_miss'] = True
            if target.hero:
                action.update(face_damage=dealt, attack_overkill=max(0, dealt - _effective_health(face)))
            if (damage := _weapon_hit(actor, target)) is not None:
                action['weapon_damage'] = damage
            if recovery:
                action['healing'] = recovery
            locations, death = _location_after_friendly_death(line, own)
            if locations != line.locations:
                action['reason'] += '友方随从死亡后可重新开启地标。'
            yield replace(line, own=own, enemy=enemy, own_hero=hero, enemy_hero=face_after, locations=locations,
                          healed_this_turn=line.healed_this_turn or bool(recovery), cleared_taunts=cleared,
                          unresolved_friendly_death=death, actions=(*line.actions, action))


def _options(line):
    for option in line.hand:
        if not option.usable or option.cost > line.mana:
            continue
        if (option.kind in {'LOCATION', 'WEAPON'} or option.abilities or option.generated
                or option.traits.intersection({'CHARGE', 'RUSH'})
                or option.effect.role in _BURSTS
                or option.effect.role in {'damage', 'destroy', 'armed_hit', 'return_enemy', 'random_damage', 'summon_attack',
                                          'equip', 'buff', 'coin', 'silence', 'transform', 'splash'}
                or option.effect.scope == 'temporary_ghoul' or 'CHARGE' in option.effect.grants):
            yield option


def _lucky(line):
    """Only used to measure a possible ceiling. Never return this as an instruction."""
    count, hit = line.actions[-1].get('random_hits', (0, 0))
    if not count or not hit or 'immune' in line.enemy_hero.tags:
        return None
    face = line.enemy_hero
    amount = hit * max(0, count - int('divine_shield' in face.tags))
    if 'divine_shield' in face.tags:
        face = _hurt(face, hit)
    action = dict(line.actions[-1], roll_overkill=max(0, amount - _effective_health(face)))
    return replace(line, enemy_hero=_hurt(face, amount), random_pending=False, actions=(*line.actions[:-1], action))


def damage_window(initial, deadline):
    """Keep upper-only lines separate even when they reach an identical board."""
    window = Window()
    target = _effective_health(initial.enemy_hero)
    if not target or 'immune' in initial.enemy_hero.tags:
        return window
    frontier = [(initial, False)]
    seen = set()
    best = None
    for depth in range(18):
        candidates = []
        for line, risky in frontier:
            actors = tuple(_actors(line))
            taunts = {u.entity for u in line.enemy if 'taunt' in u.tags and _damageable(u)}
            landed = target - _effective_health(line.enemy_hero)
            if not risky:
                window.damage = max(window.damage, landed + _room(line, actors, taunts, False))
            window.maximum = max(window.maximum, landed + _room(line, actors, taunts, True))
            if perf_counter() >= deadline:
                window.limited = True
                return window
            options = tuple(_options(line))
            locations = any(loc.ready and loc.rule for loc in line.locations)
            trade = (bool(line.locations) or len(line.own) >= BOARD_LIMIT or any(
                o.effect.role in _BURSTS or o.effect.role in {'random_damage', 'summon_attack'}
                or o.kind == 'LOCATION' or o.abilities for o in options))
            # Ordinary face attacks commute with each other and direct spells.
            # Expand them individually when order can change the result.
            ordered = (taunts or trade or 'divine_shield' in line.enemy_hero.tags
                       or any(o.effect.scope in {'all_characters', 'all_board'} or o.kind == 'WEAPON'
                              or o.effect.role == 'buff' for o in options))
            swings = _strikes(line, actors, taunts, trade) if ordered else ()
            cards = (child for option in options for child in _choices(line, option, line.own_hero))
            uses = _location_lines(line, line.own_hero) if locations else ()
            for child in chain(swings, uses, cards):
                if perf_counter() >= deadline:
                    window.limited = True
                    return window
                if child.heal_pending or child.own_hero.health == 0:
                    continue
                speculative = risky or child.random_pending or child.actions[-1].get('may_miss', False)
                if child.random_pending:
                    child = _lucky(child)
                    if child is None:
                        continue
                action = child.actions[-1]
                damage = target - _effective_health(child.enemy_hero)
                dead = not child.enemy_hero.health
                if dead:
                    damage += sum(action.get(k, 0) for k in ('attack_overkill', 'spell_overkill', 'roll_overkill'))
                if not speculative:
                    window.damage = max(window.damage, damage)
                if damage > window.maximum:
                    window.maximum = damage
                if dead:
                    if speculative:
                        if not window.possible or len(child.actions) < len(window.possible):
                            window.possible = child.actions
                    elif not child.unresolved_enemy_death and not child.unresolved_friendly_death:
                        rank = (len(child.actions), -child.mana, -damage)
                        if best is None or rank < best:
                            best, window.finish = rank, child
                    continue
                if child.unresolved_enemy_death or child.unresolved_friendly_death:
                    continue
                key = (child.mana, child.hand, child.own, child.enemy, child.own_hero, child.enemy_hero,
                       child.locations, child.cleared_taunts, child.played, child.corpses, speculative)
                if key in seen:
                    continue
                seen.add(key)
                score = damage + child.mana * .1 - sum(u.health or 0 for u in child.enemy if 'taunt' in u.tags)
                candidates.append((score, child, speculative))
        if not candidates:
            return window
        if len(candidates) > 32:
            window.limited = True
            candidates.sort(key=lambda entry: entry[0], reverse=True)
        frontier = [(child, risk) for _, child, risk in candidates[:32]]
    window.limited = True
    return window
