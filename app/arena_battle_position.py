"""Current Arena position derived from public zones and local client options."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
import re

from arena_battle_effects import effect_choices, effect_for_option


_SESSION = re.compile(r"Hearthstone_(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d{2})_(\d{2})")
_CLOCK = re.compile(r"^\w\s+(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?\s*$")
_CARD_STATS = {"ATK", "HEALTH", "DAMAGE", "ARMOR", "COST", "NUM_ATTACKS_THIS_TURN",
               "SPELLPOWER", "TAUNT", "DIVINE_SHIELD", "STEALTH", "FROZEN", "RUSH", "CHARGE", "WINDFURY",
               "MEGA_WINDFURY", "POISONOUS", "LIFESTEAL", "IMMUNE", "ELUSIVE", "DORMANT",
               "SILENCED", "EXHAUSTED", "CANT_ATTACK", "CANT_ATTACK_HEROES", "CANT_BE_ATTACKED",
               "TO_BE_DESTROYED", "NUM_TURNS_IN_PLAY", "TITAN", "REBORN", "DURABILITY",
               "DARK_GIFT_ENTITY", "IS_NIGHTMARE_BONUS", "LOCATION_ACTION_COOLDOWN", "ASSEMBLE_TARGET",
               "CRAFTABLE_FIRST_HALF_DBID", "CRAFTABLE_SECOND_HALF_DBID"}
_PLAYER_STATS = {"RESOURCES", "MAXRESOURCES", "RESOURCES_USED", "TEMP_RESOURCES", "OVERLOAD_OWED",
                 "OVERLOAD_LOCKED", "TIMEOUT", "NUM_CARDS_IN_HAND", "NUM_CARDS_PLAYED_THIS_TURN",
                 "CORPSES", "CORPSES_SPENT_THIS_GAME", "AMOUNT_HEALED_THIS_GAME",
                 "CURRENT_EXCAVATE_TIER", "MAX_EXCAVATE_TIER"}
_KEYWORDS = ("TAUNT", "DIVINE_SHIELD", "STEALTH", "FROZEN", "WINDFURY", "POISONOUS", "LIFESTEAL",
             "IMMUNE", "ELUSIVE", "DORMANT", "SILENCED", "CANT_BE_ATTACKED", "REBORN")


@lru_cache(maxsize=8)
def _session_start(session):
    match = _SESSION.search(session)
    try:
        return datetime(*map(int, match.groups())) if match else None
    except ValueError:
        return None


def _epoch(session, stamp):
    start = _session_start(session)
    clock = _CLOCK.match(stamp or "")
    if not start or not clock:
        return None
    h, m, s = map(int, clock.groups()[:3])
    micros = int(((clock[4] or "") + "000000")[:6])
    now = start.replace(hour=h, minute=m, second=s, microsecond=micros)
    # Client log segments are named in local time and can cross midnight.
    if now < start - timedelta(seconds=20):
        now += timedelta(days=1)
    return now.timestamp()


@dataclass
class _ChoicePrompt:
    identifier: int
    owner: int | None
    single_card: bool
    choice_type: str | None
    source: str | None = None
    source_entity: int | None = None
    source_owner: int | None = None
    options: dict = field(default_factory=dict)
    shown: bool = False


@dataclass
class _MulliganPrompt:
    identifier: int
    owner: int | None
    count: int
    started_at: float | None
    options: dict = field(default_factory=dict)


class DecisionPosition:
    def __init__(self):
        self.cards = defaultdict(dict)
        self.players = defaultdict(dict)
        self.current_player = None
        self.turn = 0
        self.turn_started_at = None
        self.step = None
        self.options = {}
        self.loading_options = False
        self.stable_options = False
        self.current_option = None
        self.has_end_turn = False
        self.waiting_choice = False
        self.choice = None
        self.submitted_choice = None
        self.selected_effect = None
        self.first_player = None
        self.mulligan_states = {}
        self.mulligan_prompts = {}
        self.current_mulligan = None
        self.mulligan_cards = {}
        self.mulligan_context = None
        self.mulligan_submitted = False
        self.opening_observed = False
        self.healed_players = set()
        self.fel_fissures = []

    def observe_fel_fissure(self, caster, turn):
        self.fel_fissures.append((caster, turn))

    def pending_area_snapshot(self, local):
        return tuple({"card_id": "DEEP_013", "caster": "own" if caster == local else "opponent",
                      "base_damage": 2, "source_turn": turn}
                     for caster, turn in self.fel_fissures)

    def clear_options(self):
        if self.options:
            self.options.clear()
        self.loading_options = self.stable_options = False
        self.current_option = None
        self.has_end_turn = False

    def track_tag(self, entity_id, player, game, tag, value, session, stamp):
        if game and tag == "STEP":
            self.clear_options()
            if self.step != value:
                self.reset_choices()
            self.step = value
            if value == "BEGIN_MULLIGAN":
                self.opening_observed = True
            if value == "MAIN_ACTION":
                self.turn_started_at = _epoch(session, stamp)
                # Turn-start effects have settled when the caster gets their
                # next main action. This also handles consecutive extra turns.
                self.fel_fissures = [(owner, turn) for owner, turn in self.fel_fissures
                                     if owner != self.current_player or turn >= self.turn]
        elif game and tag == "TURN":
            self.clear_options()
            self.reset_choices()
            self.turn_started_at = None
            self.healed_players.clear()
            self.turn = _int(value) or self.turn
        elif player and tag == "CURRENT_PLAYER":
            previous = self.current_player
            if value == "1":
                self.current_player = player
            elif value == "0" and self.current_player == player:
                self.current_player = 3 - player
            if previous != self.current_player:
                self.reset_choices()
            self.clear_options()
        elif player and tag == "FIRST_PLAYER" and value == "1":
            self.first_player = player
        elif player and tag == "MULLIGAN_STATE":
            self.mulligan_states[player] = value
        elif tag in _PLAYER_STATS and player:
            number = _int(value)
            if number is not None:
                if (tag in {"CORPSES", "CORPSES_SPENT_THIS_GAME", "RESOURCES", "RESOURCES_USED",
                            "TEMP_RESOURCES", "OVERLOAD_LOCKED"}
                        and tag in self.players[player] and self.players[player][tag] != number):
                    self.clear_options()
                if tag == "AMOUNT_HEALED_THIS_GAME" and (self.step or "").startswith("MAIN_") and self.current_player == player:
                    previous = self.players[player].get(tag, 0 if self.opening_observed else None)
                    if previous is not None and number > previous:
                        self.healed_players.add(player)
                self.players[player][tag] = number
        elif tag in _CARD_STATS and not game and not player:
            number = _int(value)
            if number is not None:
                if self.stable_options and self.cards[entity_id].get(tag) != number:
                    self.clear_options()
                self.cards[entity_id][tag] = number

    def open_mulligan(self, identifier, owner, count, session, stamp):
        self.current_mulligan = identifier
        self.mulligan_prompts[identifier] = _MulliganPrompt(identifier, owner, count, _epoch(session, stamp))

    def mulligan_option(self, index, entity_id, owner, zone):
        prompt = self.mulligan_prompts.get(self.current_mulligan)
        if prompt is not None and 0 <= index < prompt.count:
            prompt.options[index] = entity_id, owner, zone

    def mulligan_prompt_owner(self, identifier):
        prompt = self.mulligan_prompts.get(identifier)
        if prompt is None:
            return None
        owners = {owner for _, owner, _ in prompt.options.values()}
        if prompt.owner in (1, 2) and owners <= {prompt.owner, None}:
            return prompt.owner
        if prompt.owner is None and len(prompt.options) == prompt.count and owners in ({1}, {2}):
            return next(iter(owners))
        return None

    def send_mulligan(self):
        self.mulligan_submitted = True

    def reveal_mulligan(self, entity_id, owner, zone, card_id):
        self.mulligan_context = None
        if card_id in (None, "", "0") or not any(
                entity_id == option[0] and owner == option[1]
                for prompt in self.mulligan_prompts.values() for option in prompt.options.values()):
            return
        self.mulligan_context = entity_id
        self.mulligan_cards[entity_id] = {"entity_id": entity_id, "card_id": card_id,
                                          "owner": owner, "zone": zone, "cost": None}

    def mulligan_render_tag(self, tag, value):
        if row := self.mulligan_cards.get(self.mulligan_context):
            if tag == "ZONE":
                row["zone"] = value
            elif tag in {"COST", "TAG_LAST_KNOWN_COST_IN_HAND"} and value.isdigit():
                row["cost"] = int(value)

    def mulligan_snapshot(self, match, local, is_coin):
        if self.step != "BEGIN_MULLIGAN" or match.phase != "mulligan" or self.mulligan_submitted:
            return None
        candidates = []
        for prompt in self.mulligan_prompts.values():
            if prompt.count not in (3, 4, 5) or set(prompt.options) != set(range(prompt.count)):
                continue
            ordered = [prompt.options[index] for index in range(prompt.count)]
            owners = {owner for _, owner, _ in ordered}
            if len(owners) != 1 or len({identifier for identifier, _, _ in ordered}) != prompt.count:
                continue
            owner, = owners
            if (owner not in (1, 2) or prompt.owner not in (None, owner)
                    or local not in (None, owner) or self.mulligan_states.get(owner) != "INPUT"):
                continue
            first = prompt.count == 3
            if self.first_player is not None and first != (owner == self.first_player):
                continue
            rows = [self._mulligan_card(match, entity_id, owner, known_local=local == owner)
                    for entity_id, _, _ in ordered[:3 if first else 4]]
            if not all(row is not None and not is_coin(row["card_id"]) for row in rows):
                continue
            if prompt.count == 5:
                entity_id, _, zone = ordered[4]
                coin = self._mulligan_card(match, entity_id, owner, known_local=local == owner)
                # Power may leave the fifth ID hidden until the coin animation.
                # The initial deal independently grants exactly one reserve
                # hand slot to the confirmed second player.
                if (coin and not is_coin(coin["card_id"]) or not coin and
                        (self.first_player != 3 - owner or zone != "HAND")):
                    continue
            candidates.append((owner, {"kind": "mulligan", "id": prompt.identifier, "options": rows,
                                       "coin": not first, "going_first": first, "started_at": prompt.started_at}))
        return candidates[0] if len(candidates) == 1 else None

    def _mulligan_card(self, match, entity_id, owner, *, known_local):
        rendered = self.mulligan_cards.get(entity_id)
        if rendered and rendered["owner"] == owner and rendered["zone"] == "HAND":
            return {key: rendered[key] for key in ("entity_id", "card_id", "cost")}
        entity = match.entities.get(entity_id)
        if known_local and entity and entity.owner == owner and entity.zone == "HAND" and entity.card_id:
            return {"entity_id": entity_id, "card_id": entity.card_id, "cost": self.cards.get(entity_id, {}).get("COST")}
        return None

    def open_choice(self, identifier, owner, *, choice_type=None, single_card, shown=False):
        self.clear_options()
        self.waiting_choice = True
        self.choice = _ChoicePrompt(identifier, owner, single_card, choice_type, shown=shown)
        self.submitted_choice = None
        if choice_type != "TARGET":
            self.selected_effect = None

    def clear_choice(self, identifier=None):
        if identifier is None or self.choice is None or self.choice.identifier == identifier:
            if self.choice and self.choice.choice_type == "TARGET":
                self.selected_effect = None
            self.waiting_choice = False
            self.choice = None

    def reset_choices(self):
        self.clear_choice()
        self.submitted_choice = self.selected_effect = None

    def submit_choice(self, identifier, local, entities=None):
        if self.choice and self.choice.identifier != identifier:
            return
        self.submitted_choice = self.choice_snapshot(local, entities)
        self.selected_effect = None
        self.clear_choice(identifier)

    def selected_option(self, entity_id, card_id, owner, local):
        prompt, self.submitted_choice = self.submitted_choice, None
        if not prompt or owner != local or not any(
                (option["entity_id"], option["card_id"]) == (entity_id, card_id)
                for option in prompt.get("options", ())):
            return None
        if prompt["kind"] == "effect":
            effect = effect_for_option(card_id)
            if effect and effect.target == "enemy_minion":
                self.selected_effect = prompt["source_card_id"], prompt["source_entity_id"], card_id
        return prompt["kind"]

    def show_choice(self, identifier):
        if self.choice and self.choice.identifier == identifier:
            self.choice.shown = True

    def choice_snapshot(self, local, entities=None):
        choice = self.choice
        if not (choice and choice.shown and local in (1, 2) and choice.single_card and choice.owner in (None, local)):
            return None
        if choice.choice_type == "TARGET":
            return self._effect_targets(choice, local)
        if choice.choice_type == "GENERAL" and entities:
            base_id = self.cards.get(choice.source_entity, {}).get("ASSEMBLE_TARGET")
            base = entities.get(base_id)
            # A partial Assemble packet must never appear as a three-card Discover.
            if base and base.zone == "SETASIDE":
                return self._assemble_choice(choice, local, entities, base_id)
        effects = effect_choices(choice.source, observed=True)
        size = len(effects) if effects else 3
        if set(choice.options) != set(range(size)):
            return None
        cards = tuple(choice.options[index] for index in range(size))
        if len({entity_id for entity_id, _, _ in cards}) != size or not all(
                entity_id and card_id and card_id != "0" and owner == local for entity_id, card_id, owner in cards):
            return None
        if effects and (choice.source_owner != local or not choice.source_entity
                        or {card_id for _, card_id, _ in cards} != {effect.card_id for effect in effects}):
            return None
        result = {"kind": "effect" if effects else "discover", "id": choice.identifier, "source_card_id": choice.source,
                  "options": [self._choice_row(entity_id, card_id, local, choice, entities)
                              for entity_id, card_id, _ in cards]}
        if effects:
            result["source_entity_id"] = choice.source_entity
        return result

    def _assemble_choice(self, choice, local, entities, base_id):
        if choice.source_owner != local or not choice.source_entity or set(choice.options) != {0, 1, 2, 3}:
            return None

        def offered(entity_id):
            entry = entities.get(entity_id)
            if (entry and entry.owner_verified and entry.owner == local
                    and entry.zone == "SETASIDE" and entry.card_type == "MINION"
                    and entry.creator == choice.source_entity and entry.card_id):
                return entry
            return None

        base = offered(base_id)
        if base is None:
            return None
        used = {base_id}
        options = []
        for index in range(4):
            entity_id, card_id, owner = choice.options[index]
            entry = offered(entity_id)
            if not entry or owner != local or card_id != entry.card_id or entity_id in used:
                return None
            used.add(entity_id)
            stats = self.cards.get(entity_id, {})
            # Candidate markers identify which half is still on the base.
            # The missing half is the tile that this choice will replace.
            first = stats.get("CRAFTABLE_FIRST_HALF_DBID", 0)
            second = stats.get("CRAFTABLE_SECOND_HALF_DBID", 0)
            if (first, second) != ((0, 1) if index % 2 == 0 else (1, 0)):
                return None
            if index % 2 and card_id != options[-1]["card_id"]:
                return None
            options.append({"card_id": card_id, "entity_id": entity_id, "choice_index": index,
                            "side": "left" if index < 2 else "right",
                            "half": "trigger" if index % 2 == 0 else "effect"})
        return {"kind": "assemble", "id": choice.identifier, "source_card_id": choice.source,
                "source_entity_id": choice.source_entity,
                "base": self._choice_row(base_id, base.card_id, local, choice, entities), "options": options}

    def _choice_row(self, entity_id, card_id, owner, choice, entities):
        stats = self.cards.get(entity_id, {})
        row = {"entity_id": entity_id, "card_id": card_id, "cost": stats.get("COST")}
        for field, tag in (("attack", "ATK"), ("health", "HEALTH")):
            if tag in stats:
                row[field] = stats[tag]
        gift_id = stats.get("DARK_GIFT_ENTITY")
        if gift_id and entities and choice.source_owner == owner and choice.source_entity:
            item, gift = entities.get(entity_id), entities.get(gift_id)
            if (item and gift and item.card_id == card_id and item.owner == gift.owner == owner
                    and item.zone == gift.zone == "SETASIDE" and item.creator == gift.creator == choice.source_entity
                    and gift.card_id and self.cards.get(gift_id, {}).get("IS_NIGHTMARE_BONUS") == 1):
                # The offer still shows the base body. The explicitly linked
                # effect only applies after the Discover result is accepted.
                row["gift_card_id"] = gift.card_id
        return row

    def _effect_targets(self, choice, local):
        selected = self.selected_effect
        if (not selected or not choice.options or choice.source_owner != local
                or (choice.source, choice.source_entity) != selected[:2]
                or set(choice.options) != set(range(len(choice.options)))):
            return None
        # TARGET packets open immediately and emit no ChoiceCardMgr BEGIN line.
        # Only locally selected, matching effects can publish the public targets.
        cards = tuple(choice.options[index] for index in range(len(choice.options)))
        if len({entity_id for entity_id, _, _ in cards}) != len(cards) or not all(
                entity_id and card_id and card_id != "0" and owner == 3 - local
                for entity_id, card_id, owner in cards):
            return None
        return {"kind": "effect_target", "id": choice.identifier, "source_card_id": choice.source,
                "source_entity_id": choice.source_entity, "effect_card_id": selected[2],
                "targets": [{"entity_id": entity_id, "card_id": card_id} for entity_id, card_id, _ in cards],
                "legal_targets": [entity_id for entity_id, _, _ in cards]}

    def open_options(self):
        self.clear_options()
        self.loading_options = True

    def add_option(self, entity_id, error, *, end_turn=False):
        if self.loading_options and end_turn:
            self.has_end_turn = True
        # Cards with Forge or alternate actions can appear again in the same
        # list. The first main option is the ordinary play or attack.
        self.current_option = entity_id if self.loading_options and entity_id not in self.options else None
        if self.current_option is not None:
            self.options[entity_id] = {"error": error}

    def add_target(self, entity_id, error):
        if self.current_option is not None:
            targets = self.options[self.current_option].setdefault("targets", [])
            if entity_id is not None and error == "NONE":
                targets.append(entity_id)

    def finish_options(self):
        if self.loading_options:
            self.loading_options = False
            self.stable_options = self.has_end_turn or bool(self.options)
            self.current_option = None

    @staticmethod
    def _durability(stats):
        maximum = stats.get("DURABILITY", stats.get("HEALTH"))
        remaining = max(0, maximum - stats.get("DAMAGE", 0)) if maximum is not None else None
        return remaining, maximum

    def card_fields(self, entity_id, entity, *, ready):
        stats = self.cards.get(entity_id, {})
        maximum = stats.get("HEALTH")
        option = self.options.get(entity_id) if ready else None
        fields = {"entity_id": entity_id, "card_id": entity.card_id or None, "zone_position": entity.zone_position,
                  "card_type": entity.card_type or None, "cost": stats.get("COST"),
                  "attack": stats.get("ATK", 0 if maximum is not None else None),
                  "health": max(0, maximum - stats.get("DAMAGE", 0)) if maximum is not None else None,
                  "max_health": maximum, "legal": option["error"] == "NONE" if option else None}
        fields.update({tag.lower(): bool(stats.get(tag, 0)) for tag in _KEYWORDS})
        if entity.card_type in {"WEAPON", "LOCATION"}:
            fields["durability"], capacity = self._durability(stats)
            if entity.card_type == "LOCATION":
                fields["max_durability"] = capacity
        if option:
            fields["play_error"] = option["error"]
            if "targets" in option:
                fields["legal_targets"] = tuple(option["targets"])
        return fields

    def location_fields(self, entity_id, entity, *, ready):
        stats = self.cards.get(entity_id, {})
        option = self.options.get(entity_id) if ready else None
        error = option["error"] if option else None
        legal = error == "NONE" if error is not None else None
        exhausted = stats.get("EXHAUSTED")
        durability, maximum = self._durability(stats)
        fields = {"entity_id": entity_id, "card_id": entity.card_id or None, "card_type": "LOCATION",
                  "zone_position": entity.zone_position,
                  "durability": durability, "max_durability": maximum, "legal": legal,
                  "ready": legal and durability != 0 if legal is not None else None,
                  "exhausted": (bool(exhausted) if exhausted is not None else True if error == "REQ_NOT_EXHAUSTED_LOCATION"
                                else False if legal is True else None),
                  "location_cooldown": stats.get("LOCATION_ACTION_COOLDOWN")}
        if option:
            fields["play_error"] = error
            if "targets" in option:
                fields["legal_targets"] = tuple(option["targets"])
        return fields

    def combatant(self, entity_id, entity, *, ready, hero=False, complete=False):
        fields = self.card_fields(entity_id, entity, ready=ready)
        stats = self.cards.get(entity_id, {})
        if stats.get("SPELLPOWER"):
            fields["spell_power"] = stats["SPELLPOWER"]
        if hero:
            fields["armor"] = stats.get("ARMOR", 0)
            fields["attacks_used"] = stats.get("NUM_ATTACKS_THIS_TURN", 0 if complete else None)
            fields["attack_permitted"] = (not fields["frozen"] and not stats.get("CANT_ATTACK", 0)
                                          and fields.get("play_error") in {"NONE", "REQ_ATTACK_GREATER_THAN_0"}
                                          if ready else None)
        elif stats.get("RUSH") and not stats.get("CHARGE"):
            # Options are definitive for the current attack. Expose the Rush
            # restriction separately for simulated attacks after clearing Taunt.
            fields["rush_only"] = bool(stats.get("CANT_ATTACK_HEROES")) or stats.get("NUM_TURNS_IN_PLAY", 0) == 0
        confirmed = fields["legal"]
        fields["can_attack"] = (confirmed and bool(fields["attack"]) and not fields["dormant"] and not fields["frozen"]
                                and not stats.get("TITAN", 0) and not stats.get("CANT_ATTACK", 0)
                                if confirmed is not None else None)
        if fields["can_attack"]:
            total = 4 if stats.get("MEGA_WINDFURY") else 2 if stats.get("WINDFURY") else 1
            fields["attacks_remaining"] = max(1, total - stats.get("NUM_ATTACKS_THIS_TURN", 0))
        return fields

    def snapshot(self, match, local, *, own_deck_count=None):
        if match.phase != "playing" or local not in (1, 2):
            return None
        opponent = 3 - local
        active_player = self.current_player
        own_turn = local == active_player if active_player is not None else None
        mana_tags = self.players.get(local, {})
        max_excavate = mana_tags.get("MAX_EXCAVATE_TIER")
        excavate = mana_tags.get("CURRENT_EXCAVATE_TIER")
        if excavate is None and max_excavate is not None and self.opening_observed:
            # The client omits the default zero until a player's first Excavate.
            excavate = 0
        opponent_mana_tags = self.players.get(opponent, {})
        active_mana_tags = self.players.get(active_player, {})
        crystals = mana_tags.get("RESOURCES")
        cap = mana_tags.get("MAXRESOURCES", 10)
        active_crystals = active_mana_tags.get("RESOURCES")
        active_mana = (max(0, active_crystals + active_mana_tags.get("TEMP_RESOURCES", 0)
                           - active_mana_tags.get("RESOURCES_USED", 0) - active_mana_tags.get("OVERLOAD_LOCKED", 0))
                       if active_crystals is not None else None)
        mana = active_mana if own_turn else None
        next_mana = (max(0, min(crystals + 1, cap) - mana_tags.get("OVERLOAD_OWED", 0))
                     if crystals is not None else None)
        ready = bool(own_turn and mana is not None and self.step == "MAIN_ACTION" and self.stable_options
                     and not match.blocks and not self.waiting_choice)
        hand, boards, heroes, weapons = [], {1: [], 2: []}, {}, {}
        locations = {1: [], 2: []}
        counts, slots, secrets = {1: 0, 2: 0}, {1: 0, 2: 0}, {1: 0, 2: 0}
        hero_power = None
        for entity_id, entity in match.entities.items():
            player = entity.owner
            if player not in (1, 2):
                continue
            if entity.zone == "HAND":
                counts[player] += 1
                if player == local and entity.card_id:
                    card = self.card_fields(entity_id, entity, ready=ready)
                    card["origin"] = match.origin(entity, entity.card_id)
                    hand.append(card)
            elif entity.zone == "SECRET":
                secrets[player] += 1
            elif entity.zone != "PLAY":
                continue
            elif entity.card_type in {"MINION", "LOCATION"}:
                slots[player] += 1
                if entity.card_type == "MINION":
                    boards[player].append(self.combatant(entity_id, entity, ready=ready and player == local))
                else:
                    locations[player].append(self.location_fields(entity_id, entity, ready=ready and player == local))
            elif entity.card_type == "HERO" and match.heroes.get(player, entity_id) == entity_id:
                heroes[player] = self.combatant(entity_id, entity, ready=ready and player == local,
                                                hero=True, complete=match.opening_observed)
            elif entity.card_type == "WEAPON":
                candidate = self.card_fields(entity_id, entity, ready=False)
                if candidate["durability"] != 0 and (player not in weapons or entity_id > weapons[player]["entity_id"]):
                    weapons[player] = candidate
            elif entity.card_type == "HERO_POWER" and player == local:
                candidate = self.card_fields(entity_id, entity, ready=ready)
                candidate["ready"] = candidate["legal"]
                if hero_power is None or (hero_power["ready"] is not True and entity_id > hero_power["entity_id"]):
                    hero_power = candidate
        for player in (1, 2):
            if player not in heroes and (entity_id := match.heroes.get(player)) in match.entities:
                heroes[player] = self.combatant(entity_id, match.entities[entity_id], ready=ready and player == local,
                                                hero=True, complete=match.opening_observed)

        def hand_count(player):
            tags = self.players.get(player, {})
            count = tags.get("NUM_CARDS_IN_HAND")
            return count if count is not None else counts[player] if match.opening_observed else None

        def board_attack(player):
            living = [row["attack"] for row in boards[player] if not row["dormant"] and row["health"] != 0]
            exact_empty = self.step == "MAIN_ACTION" and (match.opening_observed or player in heroes)
            return sum(living) if (living or exact_empty) and None not in living else None

        timer = active_mana_tags.get("TIMEOUT")
        cards_played = mana_tags.get("NUM_CARDS_PLAYED_THIS_TURN")
        earned = mana_tags.get("CORPSES")
        spent = mana_tags.get("CORPSES_SPENT_THIS_GAME", 0 if self.opening_observed else None)
        corpses = max(0, earned - spent) if earned is not None and spent is not None else None
        if cards_played is None and own_turn and match.opening_observed:
            cards_played = sum(event.player == local and event.turn == match.turn for event in match.events)
        return {"turn": match.turn, "own_turn": own_turn, "decision_ready": ready,
                "turn_started_at": self.turn_started_at, "turn_timeout": timer if timer and timer > 0 else None,
                "own_hand": hand, "own_hand_count": hand_count(local), "opponent_hand_count": hand_count(opponent),
                "own_deck_count": own_deck_count, "own_corpses": corpses,
                "own_excavate_tier": excavate, "own_excavate_max_tier": max_excavate,
                "own_board": boards[local], "opponent_board": boards[opponent], "own_board_slots": slots[local],
                "opponent_board_slots": slots[opponent],
                "own_locations": locations[local], "enemy_locations": locations[opponent],
                "own_board_attack": board_attack(local), "opponent_board_attack": board_attack(opponent),
                "own_hero": heroes.get(local), "opponent_hero": heroes.get(opponent),
                "own_weapon": weapons.get(local), "opponent_weapon": weapons.get(opponent),
                "own_secret_count": secrets[local] if self.opening_observed or secrets[local] else None,
                "opponent_secret_count": secrets[opponent] if self.opening_observed or secrets[opponent] else None,
                "healed_this_turn": (local in self.healed_players if own_turn and (self.opening_observed or local in self.healed_players)
                                     else None),
                "mana": mana, "max_mana": crystals, "next_mana": next_mana, "hero_power": hero_power,
                "active_mana": active_mana, "opponent_max_mana": opponent_mana_tags.get("RESOURCES"),
                "choice": self.choice_snapshot(local, match.entities),
                "pending_aoe": self.pending_area_snapshot(local),
                "cards_played_this_turn": cards_played if own_turn else None}


def _int(value):
    return int(value) if value.lstrip("-").isdigit() else None
