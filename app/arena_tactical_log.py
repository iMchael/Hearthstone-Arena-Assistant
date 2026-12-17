"""Pair local outbound actions with the client-confirmed public game transition."""

from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import re
from time import perf_counter

from arena_battle import _BLOCK, _ENTITY, _OPTION, _OPTION_ERROR, _OPTIONS, _POWER, _SEND_OPTION, _PowerParser


_HEADER = re.compile(r'^id=\d+\b')
_SEND = re.compile(r'\bselectedOption=(\d+)\s+selectedSubOption=(-?\d+)\s+selectedTarget=(\d+)\b')
_NUMERIC_REFERENCE = re.compile(r'^(\d+)\b')
_TURN_END = re.compile(r'^(?:TAG_CHANGE )?Entity=GameEntity tag=STEP value=MAIN_END$')
_MAX_DECISIONS_PER_GAME = 240
_MAX_PENDING_LINES = 2400


def tactical_match_id(key):
    # Keep the same stable Power.log identity as the existing history importer.
    return 'power:' + sha256('\x1f'.join(map(str, key)).encode('utf-8')).hexdigest()[:24]


@dataclass(frozen=True, slots=True)
class Decision:
    turn: int
    position: dict
    kind: str
    source: int | None = None
    target: int | None = None
    variant: int | None = None


@dataclass(slots=True)
class MatchTrace:
    decisions: list = field(default_factory=list)
    skipped: int = 0
    complete: bool = False
    terminal_turn: int | None = None
    terminal_effective_health: int | None = None


def _option_entity(reference):
    bracket = _ENTITY.search(reference)
    if bracket:
        return int(bracket[1])
    simple = _NUMERIC_REFERENCE.match(reference)
    return int(simple[1]) or None if simple else None


def _all_sources(position):
    for kind, rows in (('play', position.get('own_hand')), ('attack', position.get('own_board')),
                       ('attack', (position.get('own_hero'),)), ('hero_power', (position.get('hero_power'),))):
        for row in rows or ():
            if row and type(row.get('entity_id')) is int:
                yield row['entity_id'], kind, row


def _captured(match, indexed_option, send, fallback_local):
    if not match or not indexed_option or not send:
        return None
    option_kind, source, error = indexed_option
    turn = match.turn
    local = match.local() or fallback_local
    if not local or not turn or match.decision.current_player != local:
        return None
    match.decision.finish_options()
    position = match.decision.snapshot(match, local)
    if not position or not position.get('decision_ready'):
        return None
    if option_kind == 'END_TURN':
        # Real END_TURN can be printed INVALID while a mount animation runs.
        # The later MAIN_END transition independently confirms the action.
        return Decision(turn, position, 'end_turn')
    if option_kind != 'POWER' or error != 'NONE':
        return None
    found = next(((kind, row) for identifier, kind, row in _all_sources(position) if identifier == source), None)
    if not found:
        return None
    kind, row = found
    target, variant = int(send[3]) or None, int(send[2])
    targets = row.get('legal_targets')
    if variant < 0 and target is not None and targets is not None and target not in targets:
        return None
    return Decision(turn, position, kind, source, target, variant if variant >= 0 else None)


def _confirmed(match, decision, body):
    if not match or match.turn != decision.turn or match.blocks:
        return False
    if decision.kind == 'end_turn':
        return bool(_TURN_END.fullmatch(body))
    block = _BLOCK.match(body)
    expected = 'ATTACK' if decision.kind == 'attack' else 'PLAY'
    if not block or block[1] != expected or _option_entity(block[2]) != decision.source:
        return False
    resolution = _option_entity(body.partition(' Target=')[2])
    return resolution == decision.target


class _TraceReader:
    def __init__(self, requested):
        self.requested = set(requested)
        self.results = defaultdict(MatchTrace)
        self.parser = _PowerParser()
        self.identities = {}

    def identified(self):
        match = self.parser.match
        if match is None or match.mode not in {'arena', 'underground'}:
            return None
        key = match.key()
        if key not in self.identities:
            self.identities[key] = tactical_match_id(key)
        identifier = self.identities[key]
        return identifier if identifier in self.requested else None

    def archive(self):
        if (identifier := self.identified()) is None:
            return
        state = self.parser.snapshot()
        if state and not state.active and state.outcome == 'loss':
            trace = self.results[identifier]
            trace.complete = True
            trace.terminal_turn = max(state.turn, trace.terminal_turn or 0)
            match = self.parser.match
            hero_id = match.heroes.get(state.local_player)
            stats = match.decision.cards.get(hero_id, {})
            if type(stats.get('HEALTH')) is int:
                trace.terminal_effective_health = stats['HEALTH'] - stats.get('DAMAGE', 0) + stats.get('ARMOR', 0)

    def scan(self, lines, session, deadline):
        self.parser.new_file(session)
        options = {}
        pending = None
        for index, line in enumerate(lines):
            if index % 128 == 0 and perf_counter() >= deadline:
                self.archive()
                return False
            if not line.endswith(('\n', '\r')):
                continue
            if pending and index - pending[2] > _MAX_PENDING_LINES:
                self.results[pending[0]].skipped += 1
                pending = None
            match = self.parser.match
            if _OPTIONS in line:
                body = line.partition(_OPTIONS)[2].strip()
                if _HEADER.match(body):
                    options.clear()
                    if pending:
                        self.results[pending[0]].skipped += 1
                        pending = None
                elif (option := _OPTION.match(body)) and (error := _OPTION_ERROR.search(body)):
                    options[int(option[1])] = option[2], _option_entity(body[option.end():]), error[1]
            elif _SEND_OPTION in line and (identifier := self.identified()):
                send = _SEND.search(line.partition(_SEND_OPTION)[2])
                if send:
                    earlier = self.parser.prior.get(match.key())
                    selected = options.get(int(send[1]))
                    captured = _captured(match, selected, send, earlier.local_player if earlier else None)
                    if pending:
                        self.results[pending[0]].skipped += 1
                    if captured:
                        pending = identifier, captured, index
                    else:
                        pending = None
                        self.results[identifier].skipped += 1
            elif _POWER in line:
                body = line.partition(_POWER)[2].strip()
                if body == 'CREATE_GAME':
                    self.archive()
                    options.clear()
                    if pending:
                        self.results[pending[0]].skipped += 1
                        pending = None
                elif pending and _confirmed(match, pending[1], body):
                    trace = self.results[pending[0]]
                    if len(trace.decisions) < _MAX_DECISIONS_PER_GAME:
                        trace.decisions.append(pending[1])
                    else:
                        trace.skipped += 1
                    pending = None
            self.parser.feed(line)
        self.archive()
        if pending:
            self.results[pending[0]].skipped += 1
        return True


def read_tactical_traces(game_directory, match_ids, *, deadline):
    """Read without changing the game logs. Never retain opponent hidden cards."""
    root = Path(game_directory)
    if (root / 'Logs').is_dir():
        root = root / 'Logs'
    reader = _TraceReader(match_ids)
    exhausted = False
    for path in sorted(root.glob('Hearthstone_*/Power.log')):
        if perf_counter() >= deadline:
            exhausted = True
            break
        try:
            with path.open(encoding='utf-8-sig', errors='replace') as stream:
                finished = reader.scan(stream, path.parent.name, deadline)
        except OSError:
            continue
        if not finished:
            exhausted = True
            break
        if all(identifier in reader.results and reader.results[identifier].complete for identifier in reader.requested):
            break
    return dict(reader.results), exhausted
