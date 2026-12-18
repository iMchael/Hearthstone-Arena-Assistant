"""Read the client Power.log for observed plays and public card identities."""

from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field, replace
from hashlib import sha256
import os
from pathlib import Path
import re

from arena_battle_position import DecisionPosition
from arena_graveyard import GraveyardTracker, graveyard_model, merge_deaths
from arena_plague import PlagueCount, count_plagues
from arena_counters import CounterFacts, CounterTracker, merge_facts, counter_rows


_ARENA_MODE = {"GT_ARENA": "arena", "GT_UNDERGROUND_ARENA": "underground"}
_MODE = {**_ARENA_MODE, "GT_RANKED": "ranked", "GT_TAVERNBRAWL": "brawl",
         "GT_FSG_BRAWL": "brawl", "GT_FSG_BRAWL_VS_FRIEND": "brawl"}
_DUOS = "GT_HEARTHSTONE_DUOS_RANDOMS"
_FORMAT = {"FT_STANDARD": "standard", "FT_WILD": "wild"}
_SCENE = re.compile(r"^(.+?) LoadingScreen\.OnSceneLoaded\(\) - prevMode=(\w+) currMode=(\w+)\s*$")
_CLOCK = re.compile(r"^\w\s+(\d{1,2}):(\d{2}):(\d{2}(?:\.\d+)?)\b")
_POWER = "GameState.DebugPrintPower() - "
_RENDER_POWER = "PowerTaskList.DebugPrintPower() - "
_GAME = "GameState.DebugPrintGame() - "
_OPTIONS = "GameState.DebugPrintOptions() - "
_SEND_OPTION = "GameState.SendOption() - "
_SEND_CHOICE = "GameState.SendChoices() - "
_ENTITY_CHOICES = "GameState.DebugPrintEntityChoices() - "
_ENTITIES_CHOSEN = "GameState.DebugPrintEntitiesChosen() - "
_SHOW_CHOICE = "ChoiceCardMgr.WaitThenShowChoices() - "
_HIDE_CHOICE = "ChoiceCardMgr.WaitThenHideChoicesFromPacket() - "
_CARD = r"[A-Za-z0-9_]+"
_ENTITY = re.compile(rf"\bid=(\d+) zone=(\w+) zonePos=-?\d+ cardId=({_CARD})? player=(\d+)\]")
_REFERENCE = re.compile(r"^(\d+|GameEntity)(?:\s|$)")
_FULL = re.compile(rf"^FULL_ENTITY - Creating ID=(\d+) CardID=({_CARD})?\s*$")
_UPDATE = re.compile(rf"^(FULL|SHOW|CHANGE)_ENTITY - Updating Entity=(.*?) CardID=({_CARD})?\s*$")
_RENDER_FULL = re.compile(rf"^FULL_ENTITY - Updating (.*?) CardID=({_CARD})?\s*$")
_TAG = re.compile(r"\btag=(\w+) value=([A-Za-z0-9_-]+)\s*$")
_PLAYER = re.compile(r"^Player EntityID=(\d+) PlayerID=(\d+)\b")
_PLAYER_NAME = re.compile(r"^PlayerID=(\d+),\s*PlayerName=(.+)$")
_TERMINAL_PLAYSTATE = {"WON": "win", "LOST": "loss", "TIED": "tie"}
_GAME_ENTITY = re.compile(r"^GameEntity EntityID=(\d+)\b")
_BLOCK = re.compile(r"^BLOCK_START BlockType=(\w+) Entity=(.*?) (?:EffectCardId|EffectIndex|Target)=")
_OPTION = re.compile(r"^option (\d+) type=(\w+) mainEntity=")
_OPTION_TARGET = re.compile(r"^target \d+ entity=")
_OPTION_ERROR = re.compile(r"\s+error=(\w+)(?:\s|$)")
_SELECTED_OPTION = re.compile(r"\bselectedOption=(\d+)\b")
_CHOICE_ID = re.compile(r"^id=(\d+)\b")
_CHOICE_HEADER = re.compile(r"^id=(\d+) Player=(.*?) TaskList=(-?\d+)? ChoiceType=(\w+) CountMin=(\d+) CountMax=(\d+)\s*$")
_CHOICE_ENTITY = re.compile(r"^Entities\[(\d+)\]=")
_CHOSEN_HEADER = re.compile(r"^id=(\d+) Player=(.*?) EntitiesCount=(\d+)\s*$")
_CHOSEN_SENT = re.compile(r"^m_chosenEntities\[(\d+)\]=")
_PUBLIC_ZONES = {"PLAY", "GRAVEYARD"}
_NON_CARDS = {"PLAYER", "GAME", "ENCHANTMENT", "HERO_POWER", "HERO"}
_COIN_ID = re.compile(r"GAME_005|[A-Z][A-Z0-9_]*_COIN\d*")
_NON_DECK = _NON_CARDS - {"HERO"}
_DECK_COUNT_TAGS = {"NUM_CARDS_IN_DECK", "CARDS_IN_DECK"}


def _is_coin(card_id):
    return bool(card_id and _COIN_ID.fullmatch(card_id))


def _log_clock(stamp):
    if match := _CLOCK.match(stamp):
        return int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])
    return None


def _scene_offset(scene, start):
    return (scene - start + 43200) % 86400 - 43200


@dataclass(frozen=True)
class BattleCard:
    card_id: str
    entity_id: int
    player: int
    turn: int
    origin: str = "unknown"
    original_card_id: str | None = None
    occurrence: int = 1


@dataclass(frozen=True)
class DeckEntity:
    entity_id: int
    in_deck: bool
    initial: bool
    card_id: str | None
    original_card_id: str | None
    origin: str
    transformed: bool


@dataclass(frozen=True)
class BattleState:
    match_key: tuple
    mode: str
    active: bool
    local_player: int | None
    turn: int
    phase: str
    plays: tuple = ()
    reveals: tuple = ()
    local_hero: str | None = None
    opponent_hero: str | None = None
    deck_entities: tuple = ()
    deck_count: int | None = None
    deck_continuous: bool = False
    deck_reported_count: int | None = None
    deaths: tuple = ()
    outcome: str | None = None
    start_ref: tuple | None = None
    end_ref: tuple | None = None
    position: dict | None = None
    mulligan_record: dict | None = None
    format: str | None = None
    game_type: str | None = None
    own_seen: tuple = ()
    plagues: PlagueCount = PlagueCount()
    counter_facts: CounterFacts = CounterFacts()

    @property
    def local_cards(self):
        return tuple(card.card_id for card in self.plays if card.player == self.local_player)

    @property
    def opponent_cards(self):
        return tuple(card.card_id for card in self.plays if self.local_player in (1, 2) and card.player == 3 - self.local_player)

    @property
    def opponent_revealed(self):
        return tuple(card.card_id for card in self.reveals if self.local_player in (1, 2) and card.player == 3 - self.local_player)


@dataclass
class _Entity:
    card_id: str = ""
    original: str | None = None
    owner: int | None = None
    owner_verified: bool = False
    card_type: str = ""
    zone: str = ""
    zone_position: int | None = None
    creator: int = 0
    displayed_creator: int = 0
    deck_exit: str = ""
    initial_deck: bool = False
    initial_owner: int | None = None
    original_learned_owner: int | None = None
    created: bool = False
    transformed: bool = False


@dataclass
class _Play:
    entity_id: int
    player: int
    turn: int
    occurrence: int
    card_id: str = ""
    origin: str = "unknown"
    original: str | None = None
    explicitly_shown: bool = False


@dataclass
class _MulliganSubmission:
    identifier: int
    owner: int
    going_first: bool
    offered: dict
    sent: dict = field(default_factory=dict)
    accepted: dict = field(default_factory=dict)
    accepted_count: int | None = None

    def replaced(self):
        if self.accepted_count is None:
            return None
        indexes = set(range(self.accepted_count))
        if set(self.sent) != indexes or set(self.accepted) != indexes or set(self.sent.values()) != set(self.accepted.values()):
            return None
        entities = tuple(self.sent[index] for index in range(self.accepted_count))
        if len(set(entities)) != len(entities) or any(entity_id not in self.offered for entity_id in entities):
            return None
        return tuple(self.offered[entity_id] for entity_id in entities)


@dataclass
class _Match:
    session: str
    begin: str
    mode: str | None = None
    format: str | None = None
    game_type: str | None = None
    seed: str | None = None
    game_entity: int = 1
    turn: int = 0
    phase: str = "mulligan"
    context: int | None = None
    entities: dict = field(default_factory=lambda: defaultdict(_Entity))
    players: dict = field(default_factory=dict)
    raw_players: dict = field(default_factory=dict)
    heroes: dict = field(default_factory=dict)
    explicit_local: set = field(default_factory=set)
    opening_local: set = field(default_factory=set)
    outbound_local: set = field(default_factory=set)
    options: dict = field(default_factory=dict)
    choice_type: str = ""
    blocks: list = field(default_factory=list)
    delayed_area_blocks: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    hidden: dict = field(default_factory=dict)
    occurrences: Counter = field(default_factory=Counter)
    public: dict = field(default_factory=dict)
    hand_seen: dict = field(default_factory=dict)
    opening_observed: bool = False
    reported_deck_counts: dict = field(default_factory=dict)
    graveyard: GraveyardTracker = field(default_factory=GraveyardTracker)
    plague_sources: dict = field(default_factory=dict)
    counters: CounterTracker = field(default_factory=CounterTracker)
    player_names: dict = field(default_factory=dict)
    terminal_playstates: dict = field(default_factory=dict)
    end_stamp: str | None = None
    decision: DecisionPosition = field(default_factory=DecisionPosition)
    mulligan_submission: _MulliganSubmission | None = None
    reading_mulligan_ack: bool = False
    mulligan_record: dict | None = None

    def key(self):
        return ("power", self.seed) if self.seed else ("power", self.session, self.begin)

    def local(self):
        if self.explicit_local:
            return next(iter(self.explicit_local)) if len(self.explicit_local) == 1 else None
        if len(self.outbound_local) == 1:
            return next(iter(self.outbound_local))
        return next(iter(self.opening_local)) if not self.outbound_local and len(self.opening_local) == 1 else None

    def player_seat(self, raw_owner):
        owner = int(raw_owner)
        if not self.raw_players and self.game_type != _DUOS and owner in (1, 2):
            # Cold attachment can start after the client printed its player
            # headers. Ordinary head-to-head logs retain their raw seats.
            return owner
        return self.raw_players.get(owner)

    def register_player(self, entity_id, raw_owner):
        if raw_owner not in self.raw_players:
            free = {1, 2} - set(self.raw_players.values())
            # Keep normal seat identifiers intact. A team brawl can use the
            # two active seats 2 and 4 while partner cards retain 1 and 3.
            self.raw_players[raw_owner] = raw_owner if raw_owner in free else min(free, default=None)
        if (seat := self.raw_players[raw_owner]) is not None:
            self.players[entity_id] = seat

    def reference(self, value):
        bracket = _ENTITY.search(value) if value.startswith("[") else None
        if bracket:
            key, zone, card_id, owner = bracket.groups()
            entity = self.entities[int(key)]
            if not entity.owner_verified:
                entity.owner = self.player_seat(owner) if owner != "0" else entity.owner
            if (card_id and card_id != "0" and (not entity.card_id or entity.card_id.casefold() == card_id.casefold())
                    and not entity.transformed):
                self.identify(entity, card_id)
            if not entity.zone:
                entity.zone = zone
            return int(key)
        simple = _REFERENCE.match(value)
        if simple:
            return self.game_entity if simple[1] == "GameEntity" else int(simple[1])
        named = self.player_names.get(value.rsplit(" tag=", 1)[0].strip())
        if named:
            return next((identifier for identifier, player in self.players.items() if player == named), None)
        return None

    @staticmethod
    def identify(entity, card_id):
        entity.card_id = card_id
        if entity.original is None and not entity.transformed:
            entity.original = card_id
            entity.original_learned_owner = entity.owner

    def origin(self, entity, card_id):
        if _is_coin(card_id):
            return "coin"
        if entity.transformed and card_id != entity.original:
            return "generated"
        if entity.creator:
            return "generated"
        return "deck" if entity.initial_deck else "unknown"

    def observed_original(self, entity, action):
        if entity.initial_deck and not entity.creator and (action.player == self.local() or entity.original == action.card_id):
            return entity.original
        return None

    def update_public(self, entity_id):
        entity = self.entities[entity_id]
        if entity.owner and entity.card_id and entity.zone in _PUBLIC_ZONES and entity.card_type not in _NON_CARDS:
            key = entity_id, entity.card_id, entity.owner
            self.public.setdefault(key, self.turn)

    def see_hand_card(self, entity_id):
        entity = self.entities[entity_id]
        if entity.owner not in (1, 2) or not entity.card_id or entity.zone != "HAND" or entity.card_type in _NON_CARDS:
            return
        if self.phase == "mulligan" and not self.decision.mulligan_submitted and entity.initial_deck:
            # A public opening reveal can name a card that is still in the deck.
            self.opening_local.add(entity.owner)
        key = entity_id, entity.card_id.casefold(), entity.owner
        previous = self.hand_seen.get(key)
        self.hand_seen[key] = BattleCard(entity.card_id, entity_id, entity.owner, previous.turn if previous else self.turn,
                                         self.origin(entity, entity.card_id))

    def update_tag(self, entity_id, tag, value, stamp=None):
        if entity_id is None:
            return
        entity = self.entities[entity_id]
        self.decision.track_tag(entity_id, self.players.get(entity_id), entity_id == self.game_entity,
                                tag, value, self.session, stamp)
        self.counters.tag(self, entity_id, tag, value)
        if entity_id == self.game_entity:
            if tag == "GAME_SEED" and value.isdigit():
                self.seed = value
            elif tag == "TURN" and value.isdigit():
                self.turn = int(value)
            elif tag == "STEP" and value == "BEGIN_MULLIGAN" and self.turn <= 1:
                self.opening_observed = True
            elif tag == "STEP" and value.startswith("MAIN_"):
                self.phase = "playing"
            elif (tag == "STEP" and value == "FINAL_GAMEOVER") or (tag == "STATE" and value == "COMPLETE"):
                self.phase = "finished"
        if tag == "CONTROLLER" and value.isdigit():
            previous_owner = entity.owner
            entity.owner = self.player_seat(value) if value != "0" else entity.owner
            if previous_owner and entity.owner != previous_owner:
                entity.zone_position = None
                self.decision.clear_options()
            entity.owner_verified |= bool(int(value))
            if previous_owner and entity.owner != previous_owner and entity.zone == "DECK":
                if previous_owner in self.reported_deck_counts:
                    self.reported_deck_counts[previous_owner] -= 1
                if entity.owner in self.reported_deck_counts:
                    self.reported_deck_counts[entity.owner] += 1
            if entity.initial_deck and (entity.initial_owner is None or not self.turn):
                entity.initial_owner = entity.owner
            if entity.original and entity.original_learned_owner is None:
                entity.original_learned_owner = entity.owner
        elif tag == "CARDTYPE":
            entity.card_type = value
        elif tag == "DISPLAYED_CREATOR" and value.isdigit():
            entity.displayed_creator = int(value)
        elif tag == "CREATOR" and value.isdigit():
            entity.creator = int(value)
            if entity.creator and not self.turn and entity.initial_deck:
                entity.initial_deck = False
                entity.initial_owner = None
        elif tag == "HERO_ENTITY" and value.isdigit() and entity_id in self.players:
            self.heroes[self.players[entity_id]] = int(value)
        elif tag in _DECK_COUNT_TAGS and value.isdigit() and entity_id in self.players:
            self.reported_deck_counts[self.players[entity_id]] = int(value)
        elif tag == "ZONE_POSITION":
            # DebugPrintOptions.zonePos can still describe the previous animation.
            # This tag belongs to the entity, even when CHANGE_ENTITY replaces its stats.
            slot = int(value) if value.isdigit() else 0
            slot = slot or None
            if entity.zone_position != slot and self.decision.stable_options:
                self.decision.clear_options()
            entity.zone_position = slot
        elif tag == "ZONE":
            if entity.zone and entity.zone != value:
                entity.zone_position = None
            if entity.zone != value and self.decision.stable_options:
                self.decision.clear_options()
            self.graveyard.transition(entity_id, entity, value, self.turn)
            if entity.zone == "DECK" and value != "DECK" and not entity.deck_exit:
                entity.deck_exit = value
            if entity.owner in self.reported_deck_counts and (value == "DECK") != (entity.zone == "DECK"):
                self.reported_deck_counts[entity.owner] += 1 if value == "DECK" else -1
            entity.zone = value
            if value == "DECK" and not self.turn and entity.created and not entity.creator:
                entity.initial_deck = True
                entity.initial_owner = entity.owner
        if tag in {"CONTROLLER", "CARDTYPE", "ZONE"}:
            self.update_public(entity_id)
            self.graveyard.details(entity_id, entity)
            self.counters.details(self, entity_id)
        if tag in {"CONTROLLER", "CARDTYPE", "ZONE", "CREATOR"}:
            self.see_hand_card(entity_id)

    def start_block(self, body):
        if not self.blocks:
            self.decision.clear_options()
        block = _BLOCK.match(body)
        if block:
            self.counters.block(self, block[1], block[2])
        if (block and block[1] in {"POWER", "TRIGGER"} and "cardId=TTN_" in block[2]
                and (source := _ENTITY.search(block[2]))):
            self.plague_sources[int(source[1])] = source[3], self.player_seat(source[4])
        action = None
        if block and block[1] == "PLAY" and (entity_id := self.reference(block[2])) is not None:
            entity = self.entities[entity_id]
            explicit = _ENTITY.search(block[2]) if block[2].startswith("[") else None
            zone = explicit[2] if explicit else entity.zone
            actor = self.player_seat(explicit[4]) if explicit and explicit[4] != "0" else entity.owner
            if zone == "HAND" and actor in {1, 2} and entity.card_type != "HERO_POWER":
                key = self.turn, entity_id
                self.occurrences[key] += 1
                declared = explicit[3] if explicit else None
                card_id = declared or (entity.card_id if actor == self.local() else "")
                action = _Play(entity_id, actor, self.turn, self.occurrences[key], card_id)
        elif (block and block[1] == "POWER" and self.phase == "playing" and self.turn > 0
              and (source := _ENTITY.search(block[2])) and (actor := self.player_seat(source[4])) is not None
              and re.search(r"\bEffectIndex=0\b", body)):
            entity = self.entities.get(int(source[1]))
            # Opponent spell blocks can retain a stale hidden reference after
            # SHOW_ENTITY revealed the spell and moved it onto the table.
            public_fissure = (source[3] in (None, "0") and entity and entity.zone in _PUBLIC_ZONES
                              and entity.owner_verified and entity.owner == actor and entity.card_type == "SPELL"
                              and entity.card_id == "DEEP_013")
            if source[3] == "DEEP_013" or public_fissure:
                self.delayed_area_blocks[len(self.blocks)] = actor, self.turn
        self.blocks.append(action)

    def end_block(self):
        if not self.blocks:
            return
        action = self.blocks.pop()
        if resolved := self.delayed_area_blocks.pop(len(self.blocks), None):
            self.decision.observe_fel_fissure(*resolved)
        if action is None:
            return
        entity = self.entities[action.entity_id]
        if entity.zone == "SECRET" and action.player != self.local() and not action.explicitly_shown:
            action.card_id = ""
        action.origin = self.origin(entity, action.card_id)
        action.original = self.observed_original(entity, action)
        self.counters.play(action, self.opening_observed)
        self.events.append(action)
        if not action.card_id:
            self.hidden[action.entity_id] = action

    def show(self, entity_id, card_id):
        entity = self.entities[entity_id]
        if entity.card_id and entity.card_id.casefold() != card_id.casefold():
            entity.transformed = True
        self.identify(entity, card_id)
        for action in reversed(self.blocks):
            if action and action.entity_id == entity_id and entity.owner in {None, action.player}:
                if not action.card_id:
                    action.card_id = card_id
                action.explicitly_shown = True
                break
        old = self.hidden.get(entity_id)
        if old and entity.owner in {None, old.player} and entity.zone in (_PUBLIC_ZONES | {"SECRET"}):
            old.card_id = card_id
            old.origin = self.origin(entity, card_id)
            old.original = self.observed_original(entity, old)
            del self.hidden[entity_id]
        self.update_public(entity_id)
        self.see_hand_card(entity_id)
        self.graveyard.details(entity_id, entity)
        self.counters.details(self, entity_id)

    def consume_power(self, body, stamp=None):
        tag = _TAG.search(body)
        if tag and body.startswith("tag="):
            self.update_tag(self.context, *tag.groups(), stamp)
            if self.context in self.players and tag[1] == "PLAYSTATE" and tag[2] in _TERMINAL_PLAYSTATE:
                self.record_terminal(self.context, tag[2], stamp)
            if self.phase == "finished" and self.end_stamp is None:
                self.end_stamp = stamp
            return
        self.context = None
        if body.startswith("TAG_CHANGE Entity=") or body.startswith("HIDE_ENTITY - Entity="):
            if tag:
                target = body.split("Entity=", 1)[1]
                entity_id = self.reference(target)
                if tag[1] == "PLAYSTATE" and tag[2] in _TERMINAL_PLAYSTATE:
                    key = entity_id if entity_id in self.players else target.rsplit(" tag=", 1)[0].strip()
                    self.record_terminal(key, tag[2], stamp)
                self.update_tag(entity_id, *tag.groups(), stamp)
                if self.phase == "finished" and self.end_stamp is None:
                    self.end_stamp = stamp
        elif body.startswith("BLOCK_START "):
            self.graveyard.consume_block(body)
            self.start_block(body)
        elif body == "BLOCK_END":
            self.end_block()
            self.graveyard.consume_block(body)
        elif full := _FULL.match(body):
            self.context = int(full[1])
            self.entities[self.context].created = True
            if full[2]:
                self.identify(self.entities[self.context], full[2])
        elif update := _UPDATE.match(body):
            self.context = self.reference(update[2])
            if self.context is not None:
                entity = self.entities[self.context]
                if update[1] == "CHANGE":
                    # A staged location keeps its entity and slot, but not the
                    # previous activation's targets while the new tags arrive.
                    if entity.card_type == "LOCATION" and self.context in self.decision.options:
                        self.decision.clear_options()
                    entity.transformed = True
                    self.decision.cards.pop(self.context, None)
                    self.counters.tags.pop(self.context, None)
                    self.identify(entity, update[3] or "")
                    self.update_public(self.context)
                    self.see_hand_card(self.context)
                    self.graveyard.details(self.context, entity)
                elif update[3]:
                    self.show(self.context, update[3])
        elif player := _PLAYER.match(body):
            self.context = int(player[1])
            self.register_player(self.context, int(player[2]))
        elif game := _GAME_ENTITY.match(body):
            self.context = self.game_entity = int(game[1])

    def record_terminal(self, target, outcome, stamp):
        self.terminal_playstates.setdefault(target, set()).add(_TERMINAL_PLAYSTATE[outcome])
        self.end_stamp = self.end_stamp or stamp

    def consume_outbound(self, line):
        if _OPTIONS in line:
            body = line.partition(_OPTIONS)[2].strip()
            if body.startswith("id="):
                self.options.clear()
                self.decision.open_options()
            elif option := _OPTION.match(body):
                entity = _ENTITY.search(body[option.end():])
                error = _OPTION_ERROR.search(body)
                self.decision.add_option(int(entity[1]) if entity and error else None, error[1] if error else None,
                                         end_turn=option[2] == "END_TURN")
                if entity and entity[3] and (owner := self.player_seat(entity[4])) and entity[2] in {"HAND", "PLAY"}:
                    self.options[int(option[1])] = owner
                    if entity[2] == "HAND" and owner == self.local():
                        # An authoritative local hand option can reveal a
                        # generated card before the next entity update.
                        known = self.entities[int(entity[1])]
                        if self.remember_local_identity(known, entity[3], owner):
                            if known.zone != "HAND":
                                known.zone_position = None
                            known.zone = "HAND"
                            self.see_hand_card(int(entity[1]))
            elif _OPTION_TARGET.match(body):
                entity, error = _ENTITY.search(body), _OPTION_ERROR.search(body)
                self.decision.add_target(int(entity[1]) if entity else None, error[1] if error else None)
        elif _SEND_OPTION in line:
            selected = _SELECTED_OPTION.search(line)
            if selected:
                self.decision.clear_options()
                if player := self.options.get(int(selected[1])):
                    self.outbound_local.add(player)
        elif _SEND_CHOICE in line:
            body = line.partition(_SEND_CHOICE)[2].strip()
            if "ChoiceType=" in body:
                self.decision.clear_options()
                choice_id = _CHOICE_ID.match(body)
                self.decision.submit_choice(int(choice_id[1]) if choice_id else None, self.local(), self.entities)
                self.choice_type = body.split("ChoiceType=", 1)[1].split()[0]
                if self.choice_type == "MULLIGAN":
                    self.opening_observed = True
                    self.capture_mulligan_submission(int(choice_id[1]) if choice_id else None)
            elif row := _CHOSEN_SENT.match(body):
                entity = _ENTITY.search(body)
                if self.choice_type == "MULLIGAN" and self.mulligan_submission:
                    self.capture_mulligan_row(self.mulligan_submission.sent, row[1], entity)
                if entity and (owner := self.player_seat(entity[4])):
                    if self.choice_type == "MULLIGAN":
                        self.explicit_local.add(owner)
                    elif self.decision.selected_option(int(entity[1]), entity[3], owner, self.local()) == "discover":
                        # Preserve only the verified selection. The option
                        # stays off-hand until a real HAND transition occurs.
                        self.remember_local_identity(self.entities[int(entity[1])], entity[3], owner)
        elif _ENTITY_CHOICES in line:
            prefix, _, contents = line.partition(_ENTITY_CHOICES)
            self.consume_choice(contents.strip(), prefix.strip())
        elif _ENTITIES_CHOSEN in line:
            self.consume_mulligan_ack(line.partition(_ENTITIES_CHOSEN)[2].strip())
        elif _SHOW_CHOICE in line:
            body = line.partition(_SHOW_CHOICE)[2].strip()
            if body.endswith(" BEGIN") and (choice_id := _CHOICE_ID.match(body)):
                self.decision.show_choice(int(choice_id[1]))
        elif _HIDE_CHOICE in line:
            body = line.partition(_HIDE_CHOICE)[2].strip()
            if body.endswith(" END WAIT") and (choice_id := _CHOICE_ID.match(body)):
                self.decision.clear_choice(int(choice_id[1]))

    def capture_mulligan_submission(self, identifier):
        if self.phase == "mulligan" and (owner := self.decision.mulligan_prompt_owner(identifier)) is not None:
            # Keeping every card sends only the prompt ID, with no selected entity rows.
            self.explicit_local.add(owner)
        if (self.mode in _ARENA_MODE.values() and not self.mulligan_submission
                and (ready := self.decision.mulligan_snapshot(self, self.local(), _is_coin))):
            owner, prompt = ready
            if identifier == prompt["id"]:
                offered = {row["entity_id"]: row["card_id"] for row in prompt["options"]}
                self.mulligan_submission = _MulliganSubmission(identifier, owner, prompt["going_first"], offered)
        self.decision.send_mulligan()

    def consume_mulligan_ack(self, body):
        submission = self.mulligan_submission
        if not submission or self.phase != "mulligan" or self.mulligan_record:
            return
        if header := _CHOSEN_HEADER.match(body):
            identifier, player, count = header.groups()
            owner = self.player_names.get(player)
            # The matching outbound packet identifies the local seat even
            # when the receive packet cannot name that player.
            self.reading_mulligan_ack = (int(identifier) == submission.identifier and owner in (None, submission.owner)
                                         and int(count) <= len(submission.offered))
            if not self.reading_mulligan_ack:
                return
            submission.accepted_count = int(count)
            submission.accepted.clear()
        elif self.reading_mulligan_ack and (row := _CHOICE_ENTITY.match(body)):
            self.capture_mulligan_row(submission.accepted, row[1], _ENTITY.search(body))
        else:
            return
        if (replaced := submission.replaced()) is not None and self.local() in (None, submission.owner):
            session = Path(self.session)
            session_name = session.parent.name if session.suffix else session.name
            key = ("seed", self.seed) if self.seed else ("session", session_name, self.begin)
            digest = sha256("\x1f".join(key).encode("utf-8")).hexdigest()
            self.mulligan_record = {"decision_id": digest, "mode": self.mode, "going_first": submission.going_first,
                                    "offered": tuple(submission.offered.values()), "replaced": replaced}

    def capture_mulligan_row(self, destination, index, entity):
        submission = self.mulligan_submission
        entity_id = int(entity[1]) if entity and self.player_seat(entity[4]) == submission.owner and entity[2] == "HAND" else 0
        confirmed_card = submission.offered.get(entity_id)
        destination[int(index)] = entity_id if confirmed_card and entity[3] == confirmed_card else 0

    def consume_choice(self, body, stamp=None):
        if header := _CHOICE_HEADER.match(body):
            identifier, owner, task, kind, minimum, maximum = header.groups()
            if kind == "MULLIGAN":
                self.decision.reset_choices()
                if self.phase == "mulligan" and minimum == "0" and maximum in {"3", "4", "5"}:
                    self.decision.open_mulligan(int(identifier), self.player_names.get(owner), int(maximum), self.session, stamp)
                return
            self.decision.current_mulligan = None
            self.decision.open_choice(int(identifier), self.player_names.get(owner), choice_type=kind,
                                      single_card=kind in {"GENERAL", "TARGET"} and minimum == maximum == "1",
                                      shown=kind == "TARGET" and task is None)
        elif identifier := _CHOICE_ID.match(body):
            # An unfamiliar packet can still replace an earlier dialog.
            self.decision.current_mulligan = None
            self.decision.open_choice(int(identifier[1]), None, single_card=False)
        elif self.phase == "mulligan" and self.decision.current_mulligan is not None:
            if (row := _CHOICE_ENTITY.match(body)) and (entity := _ENTITY.search(body)) and entity[2] in {"DECK", "HAND"}:
                self.decision.mulligan_option(int(row[1]), int(entity[1]), self.player_seat(entity[4]), entity[2])
        elif self.decision.choice:
            entity = _ENTITY.search(body)
            if body.startswith("Source=") and entity:
                choice = self.decision.choice
                choice.source = entity[3]
                choice.source_entity = int(entity[1])
                choice.source_owner = self.player_seat(entity[4])
            elif row := _CHOICE_ENTITY.match(body):
                # Prompt candidates do not enter regular hand or board tracking.
                zone = "PLAY" if self.decision.choice.choice_type == "TARGET" else "SETASIDE"
                self.decision.choice.options[int(row[1])] = ((int(entity[1]), entity[3], self.player_seat(entity[4]))
                                                              if entity and entity[2] == zone else (0, None, None))

    def consume_mulligan_render(self, body):
        # The initial offer contains entity IDs. The renderer can supply the
        # corresponding visible hand cards when the primary stream omits them.
        if body.startswith("tag="):
            if tag := _TAG.match(body):
                self.decision.mulligan_render_tag(*tag.groups())
            return
        self.decision.mulligan_context = None
        if update := _UPDATE.match(body):
            if update[1] != "SHOW":
                return
            reference, card_id = update[2], update[3]
        elif full := _RENDER_FULL.match(body):
            reference, card_id = full.groups()
        else:
            return
        if entity := _ENTITY.search(reference):
            self.decision.reveal_mulligan(int(entity[1]), self.player_seat(entity[4]), entity[2], card_id)

    def remember_local_identity(self, entity, card_id, owner):
        if (not card_id or card_id == "0" or entity.owner not in (None, owner)
                or entity.zone not in {"", "SETASIDE", "HAND"}
                or entity.card_id and entity.card_id.casefold() != card_id.casefold()):
            return False
        entity.owner = owner
        self.identify(entity, card_id)
        return True

    def deck_snapshot(self, local):
        if local is None:
            return (), None, False, None
        records = []
        for entity_id, entity in self.entities.items():
            if entity.card_type in _NON_DECK:
                continue
            opening = entity.initial_owner == local
            in_deck = entity.owner == local and entity.zone == "DECK"
            if not (opening or in_deck):
                continue
            known_original = entity.original if opening and entity.original_learned_owner == local else None
            current = (entity.card_id or None) if in_deck else None
            records.append(DeckEntity(entity_id, in_deck, opening, current, known_original,
                                      self.origin(entity, current), entity.transformed))
        slots = sum(record.in_deck for record in records)
        continuous = self.opening_observed and any(record.initial for record in records)
        reported = self.reported_deck_counts.get(local)
        reported = reported if reported is not None and reported >= slots else None
        count = reported if reported is not None else slots if continuous else None
        return tuple(records), count, continuous, reported

    def snapshot(self, known_local=None, previous_plagues=None):
        if self.mode not in _MODE.values() or len(self.raw_players) > 2:
            return None
        local = known_local if known_local and not (self.explicit_local or self.opening_local or self.outbound_local) else self.local()
        mulligan = self.decision.mulligan_snapshot(self, local, _is_coin)
        if mulligan and local is None:
            local = mulligan[0]
        recorded = [(action.entity_id, action.card_id, action.player) for action in self.events if action.card_id]
        played = tuple(BattleCard(action.card_id, action.entity_id, action.player, action.turn,
                                  action.origin, action.original, action.occurrence)
                       for action in self.events if action.card_id)
        played_keys = set(recorded)
        reveals = []
        for (entity_id, card_id, owner), turn in self.public.items():
            entity = self.entities[entity_id]
            if (entity_id, card_id, owner) in played_keys or entity.card_type in _NON_CARDS or card_id.startswith("HERO_"):
                continue
            reveals.append(BattleCard(card_id, entity_id, owner, turn, self.origin(entity, card_id)))

        def hero(player):
            entity = self.entities.get(self.heroes.get(player))
            return entity.card_id if entity else None

        deck, count, continuous, reported = self.deck_snapshot(local)
        outcomes = {1: set(), 2: set()}
        for target, values in self.terminal_playstates.items():
            player = self.players.get(target) if isinstance(target, int) else self.player_names.get(target)
            if player in outcomes:
                outcomes[player].update(values)
        outcome = None
        if local in outcomes and len(outcomes[local]) == 1:
            own = next(iter(outcomes[local]))
            opposite = {"win": "loss", "loss": "win", "tie": "tie"}
            if not outcomes[3 - local] or outcomes[3 - local] == {opposite[own]}:
                outcome = own
        position = ({"turn": self.turn, "phase": "mulligan", "decision_ready": False, "own_turn": None,
                     "own_deck_count": count, "mulligan": mulligan[1]} if mulligan else
                    self.decision.snapshot(self, local, own_deck_count=count))
        if (position and self.game_type == _DUOS and position.get("own_turn") is True
                and local not in self.options.values()):
            position.update(decision_ready=False, own_turn=None)
        seen = {key[:2]: card for key, card in self.hand_seen.items() if local and card.player == local}
        for card in played:
            if local and card.player == local:
                seen.setdefault((card.entity_id, card.card_id.casefold()), card)
        return BattleState(self.key(), self.mode, self.phase != "finished", local, self.turn, self.phase,
                           played, tuple(reveals), hero(local), hero(3 - local) if local else None,
                           deck_entities=deck, deck_count=count, deck_continuous=continuous,
                           deck_reported_count=reported, deaths=self.graveyard.deaths, outcome=outcome,
                           plagues=count_plagues(self.entities, self.plague_sources, local, previous_plagues),
                           counter_facts=self.counters.snapshot(self, local),
                           start_ref=(self.session, self.begin),
                           end_ref=(self.session, self.end_stamp) if self.end_stamp else None,
                           position=position, mulligan_record=self.mulligan_record,
                           format=self.format, game_type=self.game_type, own_seen=tuple(seen.values()))


class _PowerParser:
    def __init__(self, arena_mode=None):
        self.fallback = arena_mode if arena_mode in _ARENA_MODE.values() else None
        self.session = ""
        self.match = None
        self.prior = OrderedDict()
        self.scenes = ()

    def read_scenes(self, contents):
        self.scenes = tuple((clock, scene[2], scene[3]) for line in contents.splitlines(keepends=True)
                            if line.endswith(("\r", "\n")) and (scene := _SCENE.match(line))
                            and (clock := _log_clock(scene[1])) is not None)

    def _refresh_mode(self):
        match = self.match
        if not match or not match.game_type:
            return
        if match.game_type == "GT_RANKED":
            match.mode = "ranked" if match.format else "other"
        elif match.game_type == _DUOS:
            start = _log_clock(match.begin)
            nearby = [(offset, source, target) for clock, source, target in self.scenes if start is not None
                      and abs(offset := _scene_offset(clock, start)) <= 20]
            exited = max((offset for offset, source, target in nearby
                          if source == "GAMEPLAY" and target != "GAMEPLAY" and offset <= 0), default=-21)
            candidates = [(abs(offset), source) for offset, source, target in nearby
                          if target == "GAMEPLAY" and offset > exited]
            previous = self.prior.get(match.key())
            if candidates:
                match.mode = "brawl" if min(candidates)[1] == "TAVERN_BRAWL" else "other"
            else:
                reconnect = not nearby and previous and previous.mode == "brawl" and previous.game_type == _DUOS
                match.mode = "brawl" if reconnect else "other"
        else:
            match.mode = _MODE.get(match.game_type, "other")

    def left_gameplay(self):
        start = _log_clock(self.match.begin) if self.match else None
        return (start is not None and any(source == "GAMEPLAY" and target != "GAMEPLAY"
                                         and _scene_offset(clock, start) >= 0 for clock, source, target in self.scenes))

    def _archive(self):
        state = self.snapshot()
        if state and len(state.match_key) == 2:
            previous = self.prior.get(state.match_key)
            if previous and previous.deck_continuous and not state.deck_continuous:
                state = replace(state, deck_entities=previous.deck_entities, deck_continuous=True)
            self.prior[state.match_key] = state
            self.prior.move_to_end(state.match_key)
            while len(self.prior) > 4:
                self.prior.popitem(last=False)

    def new_file(self, session):
        self._archive()
        self.session = str(session)
        self.match = None
        self.scenes = ()

    def feed(self, line):
        if self.match and self.match.decision.loading_options and _OPTIONS not in line:
            self.match.decision.finish_options()
        if _POWER in line:
            prefix, _, body = line.partition(_POWER)
            body = body.strip()
            if body == "CREATE_GAME":
                self._archive()
                self.match = _Match(self.session, prefix.strip(), mode=self.fallback)
            elif self.match:
                self.match.consume_power(body, prefix.strip())
        elif self.match and _GAME in line:
            body = line.partition(_GAME)[2].strip()
            if body.startswith("GameType="):
                self.match.game_type = body[9:]
                self._refresh_mode()
            elif body.startswith("FormatType="):
                self.match.format = _FORMAT.get(body[11:])
                self._refresh_mode()
            elif name := _PLAYER_NAME.match(body):
                if player := self.match.player_seat(name[1]):
                    old = self.match.player_names.setdefault(name[2], player)
                    if old != player:
                        self.match.player_names[name[2]] = None
        elif self.match and any(marker in line for marker in (_OPTIONS, _SEND_OPTION, _SEND_CHOICE, _ENTITY_CHOICES, _ENTITIES_CHOSEN,
                                                              _SHOW_CHOICE, _HIDE_CHOICE)):
            self.match.consume_outbound(line)
        elif self.match and self.match.phase == "mulligan" and self.match.decision.mulligan_prompts and _RENDER_POWER in line:
            self.match.consume_mulligan_render(line.partition(_RENDER_POWER)[2].strip())

    def snapshot(self):
        if not self.match:
            return None
        self._refresh_mode()
        previous = self.prior.get(self.match.key())
        if previous and (previous.mode != self.match.mode or previous.format and self.match.format
                         and previous.format != self.match.format):
            previous = None
        state = self.match.snapshot(previous.local_player if previous else None, previous.plagues if previous else None)
        if not state or not previous:
            return state
        records = {(card.entity_id, card.turn, card.occurrence): card for card in previous.plays}
        for card in state.plays:
            key = card.entity_id, card.turn, card.occurrence
            records.setdefault(key, card)
        public = {(card.entity_id, card.card_id, card.player): card for card in (*previous.reveals, *state.reveals)}
        used = {(card.entity_id, card.card_id, card.player) for card in records.values()}
        local = state.local_player
        if previous.local_player and state.local_player != previous.local_player:
            local = None
        lagging = state.turn < previous.turn
        deck = state.deck_entities
        continuous = state.deck_continuous
        count = state.deck_count
        reported = state.deck_reported_count
        if not local or lagging:
            deck, count, continuous, reported = (), None, False, None
        else:
            known = {record.entity_id: record for record in previous.deck_entities}
            # Same-match entity IDs can recover original identities. Recorded
            # positions come exclusively from the new stream.
            deck = tuple(replace(record, initial=record.initial or old.initial,
                                 transformed=record.transformed or old.transformed,
                                 original_card_id=record.original_card_id or old.original_card_id)
                         if (old := known.get(record.entity_id)) else record for record in deck)
            if previous.deck_continuous:
                previous_roster = {record.entity_id for record in previous.deck_entities if record.initial}
                current_roster = {record.entity_id for record in state.deck_entities if record.initial}
                continuous = continuous and current_roster == previous_roster
            count = reported if reported is not None else sum(record.in_deck for record in deck) if continuous else None
        active = state.active and previous.active
        phase = "finished" if not active else previous.phase if lagging else state.phase
        outcome = (state.outcome or previous.outcome) if local else None
        if state.outcome and previous.outcome and state.outcome != previous.outcome:
            outcome = None
        position = state.position if local and active and not lagging else None
        if position is not None and position["own_deck_count"] != count:
            position = {**position, "own_deck_count": count}
        seen = {(row.entity_id, row.card_id.casefold()): row for row in (*previous.own_seen, *state.own_seen)
                if local and row.player == local}
        return replace(state, local_player=local, plays=tuple(records.values()),
                       plagues=state.plagues if local else PlagueCount(),
                       counter_facts=merge_facts(previous.counter_facts, state.counter_facts, lagging)
                       if local else CounterFacts(),
                       reveals=tuple(card for key, card in public.items() if key not in used),
                       local_hero=state.local_hero or previous.local_hero,
                       opponent_hero=state.opponent_hero or previous.opponent_hero,
                       active=active, turn=max(previous.turn, state.turn), phase=phase,
                       deck_entities=deck, deck_count=count, deck_continuous=continuous,
                       deck_reported_count=reported, deaths=merge_deaths(previous.deaths, state.deaths),
                       outcome=outcome, start_ref=previous.start_ref or state.start_ref,
                       end_ref=previous.end_ref or state.end_ref, format=state.format or previous.format,
                       own_seen=tuple(seen.values()),
                       position=position, mulligan_record=state.mulligan_record or previous.mulligan_record)


def iter_power_matches(lines, session, *, parser=None):
    """Yield Arena match segments and coalesce reconnects with the same seed."""
    parser = parser or _PowerParser()
    parser.new_file(session)

    def snapshot():
        match = parser.match
        if match and match.mode is None and (previous := parser.prior.get(match.key())):
            match.mode = previous.mode
        state = parser.snapshot()
        return state if state and state.mode in _ARENA_MODE.values() else None

    for line in lines:
        if not line.endswith(("\r", "\n")):
            continue
        if _POWER in line and line.partition(_POWER)[2].strip() == "CREATE_GAME":
            if state := snapshot():
                yield state
        parser.feed(line)
    if state := snapshot():
        yield state


def read_power_log(contents, session, *, arena_mode=None, loading_contents=""):
    """Parse complete lines from a Power.log capture for regression tests."""
    parser = _PowerParser(arena_mode)
    parser.new_file(session)
    parser.read_scenes(loading_contents)
    lines = contents.splitlines()
    if contents and not contents.endswith(("\r", "\n")):
        lines.pop()
    for line in lines:
        parser.feed(line)
    return parser.snapshot()


class ArenaBattleReader:
    """Tail the newest local session without changing Hearthstone or log settings."""

    def __init__(self, game_directory=None):
        default = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Hearthstone"
        self.directory = Path(game_directory) if game_directory else default
        self._parser = _PowerParser()
        self._file = None
        self._offset = 0
        self._partial = b""
        self._signature = None
        self._state = None
        self._scene_signature = None

    def _update_scenes(self, path):
        try:
            stat = path.stat()
            signature = path, stat.st_ino, stat.st_mtime_ns, stat.st_size
            if signature == self._scene_signature:
                return False
            contents = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            signature = None
            contents = ""
            if self._scene_signature is None:
                return False
        self._parser.read_scenes(contents)
        self._scene_signature = signature
        return True

    def _current_snapshot(self):
        state = self._parser.snapshot()
        if state and state.mode in {"ranked", "brawl"} and self._parser.left_gameplay():
            return None
        return state

    def current(self):
        path = None
        try:
            folders = (self.directory / "Logs").glob("Hearthstone_*")
            latest = max(folders, key=lambda folder: folder.name, default=None)
            if latest is None:
                return None
            path = latest / "Power.log"
            stat = path.stat()
            identity = path, stat.st_ino
            signature = identity, stat.st_mtime_ns, stat.st_size
            if identity != self._file or stat.st_size < self._offset:
                self._parser.new_file(path)
                self._file, self._offset, self._partial = identity, 0, b""
                self._scene_signature = None
            scene_changed = self._update_scenes(latest / "LoadingScreen.log")
            if signature == self._signature:
                match = self._parser.match
                if match and match.decision.loading_options and match.decision.has_end_turn and not self._partial:
                    # The printer can leave the completed option list as the
                    # final lines while the user is considering the move.
                    match.decision.finish_options()
                    scene_changed = True
                if scene_changed:
                    self._state = self._current_snapshot()
                return self._state
            with path.open("rb") as stream:
                stream.seek(self._offset)
                while chunk := stream.read(256 * 1024):
                    self._offset += len(chunk)
                    *lines, self._partial = (self._partial + chunk).split(b"\n")
                    for line in lines:
                        self._parser.feed(line.decode("utf-8", errors="replace"))
            self._state = self._current_snapshot()
            self._signature = signature
            return self._state
        except OSError:
            return self._state if self._signature and self._signature[0][0] == path else None


def _remaining_model(state, starting_deck, canonical, row):
    count = state.deck_count if state.local_player else None
    pile = [record for record in state.deck_entities if record.in_deck] if state.local_player else []
    by_card = Counter((canonical(record.card_id), "generated" if record.origin == "generated" else "deck")
                      for record in pile if record.card_id)
    if state.deck_continuous and starting_deck:
        originals = [record for record in state.deck_entities if record.initial]
        opening = Counter(canonical(card_id) for card_id in starting_deck)
        named = Counter(canonical(record.original_card_id) for record in originals if record.original_card_id)
        if len(originals) == opening.total() and named <= opening:
            remaining_originals = opening - named
            unresolved_inside = sum(record.initial and record.in_deck and not record.transformed and not record.card_id for record in pile)
            # Each unknown original outside this pile could account for one
            # instance of any single residual name. Only guaranteed minima
            # follow from the starting-deck multiset without assigning IDs.
            unresolved_outside = max(0, remaining_originals.total() - unresolved_inside)
            for card_id, copies in remaining_originals.items():
                if copies > unresolved_outside:
                    by_card[card_id, "inferred"] += copies - unresolved_outside

    rows = [row(card_id, copies, origin) for (card_id, origin), copies in by_card.items()]
    rows.sort(key=lambda item: (item["cost"] is None, item["cost"] or 0, item["name"], item["id"], item["origin"]))
    unresolved = max(0, (count if count is not None else len(pile)) - by_card.total())
    if unresolved:
        rows.append({"id": "__unknown_deck__", "name": "名称待核对", "cost": None,
                     "count": unresolved, "origin": "unconfirmed", "has_name": False})
    unnamed = sum(item["count"] for item in rows if not item["has_name"] and item["origin"] != "unconfirmed")
    notes = []
    if count is None and pile:
        notes.append(f"当前日志确认至少 {len(pile)} 张在牌库中。")
    if unresolved:
        notes.append(f"其中 {unresolved} 张牌的身份尚待核对。")
    if unnamed:
        notes.append(f"其中 {unnamed} 张的本地牌名尚待核对。")
    if any(item["origin"] == "inferred" for item in rows):
        notes.append("部分牌名由本局起始牌组和已观察到的出入牌库反推。")
    if not notes and count is None:
        notes.append("等待本局牌库的日志证据。")
    exact = count is not None and not unresolved and not unnamed
    available = count is not None or bool(pile)
    return {"remaining": rows if available else None, "remaining_count": count,
            "remaining_observed_count": len(pile) if available else None, "remaining_count_exact": count is not None,
            "remaining_exact": exact, "remaining_unknown_count": unresolved if available else None,
            "remaining_unnamed_count": unnamed if available else None,
            "remaining_status": "exact" if exact else "partial" if available else "missing",
            "remaining_notes": " ".join(notes)}


def make_battle_model(state, cards, *, starting_deck=()):
    """Produce card rows for the sidebar using only confirmed log evidence."""
    if state is None:
        return None
    catalog = cards if isinstance(cards, dict) else {card["id"]: card for card in cards}
    lower = {}
    for card_id in catalog:
        key = card_id.casefold()
        lower[key] = card_id if key not in lower else None

    def canonical(card_id):
        if card_id in catalog:
            return card_id
        return lower.get(card_id.casefold()) or card_id

    def row(card_id, count, origin):
        card = catalog.get(card_id, {})
        name = card.get("name") or card.get("name_en") or ("幸运币" if _is_coin(card_id) else None)
        fallback = "未识别生成牌" if origin == "generated" else "名称待核对" if origin in {"deck", "inferred"} else "未辨认卡牌"
        return {"id": card_id, "name": name or fallback, "cost": card.get("cost", 0 if _is_coin(card_id) else None),
                "count": count, "origin": origin, "has_name": name is not None}

    def display(events):
        counts = Counter(("GAME_005" if event.origin == "coin" else canonical(event.card_id), event.origin) for event in events)
        return [row(card_id, count, origin) for (card_id, origin), count in counts.items()]

    own = [event for event in state.plays if event.player == state.local_player]
    position = state.position or {}
    hand = [BattleCard(item["card_id"], item["entity_id"], state.local_player, state.turn, item.get("origin") or "unknown")
            for item in position.get("own_hand", ()) if state.local_player and item.get("card_id")]
    opponent = 3 - state.local_player if state.local_player in (1, 2) else None
    other = [event for event in state.plays if event.player == opponent]
    revealed = [event for event in state.reveals if event.player == opponent]
    notes = ["记录已观察到的手牌出牌。未揭晓的对手牌保持隐藏。"]
    if state.local_player is None:
        notes.append("等待日志确认我方身份。")
    return {"match_id": state.match_key, "mode": state.mode, "format": state.format, "game_type": state.game_type,
            "turn": state.turn, "phase": state.phase,
            "active": state.active, "own_played": display(own), "opponent_played": display(other),
            "own_hand": display(hand), "own_hand_count": position.get("own_hand_count"),
            "own_seen": display(state.own_seen or own),
            "counters": counter_rows(state, catalog, starting_deck),
            "opponent_revealed": display(revealed), **_remaining_model(state, starting_deck, canonical, row),
            **graveyard_model(state.deaths, state.local_player, catalog),
            "show_opponent": state.local_player is not None, "notes": " ".join(notes)}
