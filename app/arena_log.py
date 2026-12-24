"""Read the existing Arena.log without changing the game or its log settings."""

from base64 import b64decode
from binascii import Error as Base64Error
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
import os
import re


_ID = r'[A-Za-z0-9_]+'
_HEADER = re.compile(rf'DraftManager\.OnChoicesAndContents - Draft Deck ID: (\d+)(?:, Hero Card = ({_ID}))?')
_BEGIN = re.compile(r'DraftManager\.OnBegin - Got new draft deck with ID: (\d+)')
_REDRAFT_BEGIN = re.compile(r'DraftManager\.OnRedraftBegin - Got new redraft deck with ID: \d+')
_CARD = re.compile(rf'Draft deck contains card ({_ID})\s*$')
_CHOICE = re.compile(rf'Client chooses: .*?\(({_ID})\)\s*$')
_HERO_CONFIRMED = re.compile(rf'DraftManager\.OnChosen\(\): hero=({_ID})\s*$')
_STATE = re.compile(r'SetDraftMode - ([A-Z_]+)')
_DRAFT_STATES = {'DRAFTING', 'REDRAFTING'}
REDRAFT_PICKS = 5
REDRAFT_TARGET = 30
_LEGENDARY_BUNDLE_SIZE = 4
_CLOCK = re.compile(r'^\w\s+(\d{1,2}):(\d{2}):(\d{2})(\.\d+)?\s+')
_DECKS_START = re.compile(r'^.*?\s(Starting Arena Game With Deck|Finished Editing Deck):\s*$')
_DECKS_ID = re.compile(r'# Deck ID: (\d+)\s*$')
_DECKSTRING = re.compile(r'\s([A-Za-z0-9+/]{12,}={0,2})\s*$')


@dataclass(frozen=True)
class DraftLog:
    token: tuple
    base: tuple | None
    picks: tuple
    drafting: bool
    hero_card: str | None = None
    redraft: bool = False
    phase: str | None = None
    started_at: float | None = None
    redraft_at: float | None = None
    exact_base: tuple | None = None
    redraft_finished_at: float | None = None
    redraft_picks: tuple = ()
    pre_redraft_base: tuple | None = None
    exact_source: str | None = None
    has_match_checkpoint: bool = False
    initial_picks: tuple | None = None
    roster_at: float | None = None

    @property
    def redraft_edit(self):
        return (self.phase == 'ACTIVE_DRAFT_DECK' and self.redraft_finished_at is not None
                and self.exact_source != 'redraft_saved')


def _clock(line):
    match = _CLOCK.match(line)
    if not match:
        return None
    hour, minute, second = map(int, match.groups()[:3])
    return hour * 3600 + minute * 60 + second + float(match[4] or 0)


def _session_clock(value, session):
    if value is None:
        return None
    folder = re.search(r'Hearthstone_\d{4}_\d{2}_\d{2}_(\d{2})_(\d{2})_(\d{2})', str(session))
    if not folder:
        return value
    hour, minute, second = map(int, folder.groups())
    session_start = hour * 3600 + minute * 60 + second
    return value + (86400 if value + 20 < session_start else 0)


def read_log_text(contents, session, *, settled=False):
    # A line that the game is still writing is not evidence.
    lines = contents.splitlines()
    if contents and not contents.endswith(('\r', '\n')):
        lines.pop()
    key, base, phase, hero = None, None, None, None
    started_at, redraft_at, redraft_finished_at, roster_at = None, None, None, None
    redraft_picks = []
    initial_choices, initial_picks = [], None
    epoch, picks = 0, []
    index = 0
    while index < len(lines):
        line = lines[index]
        header = _HEADER.search(line)
        begin = _BEGIN.search(line)
        if header:
            end, cards = index + 1, []
            while end < len(lines):
                card = _CARD.search(lines[end])
                if not card:
                    break
                cards.append(card[1])
                end += 1
            if end == len(lines) and (not settled or not cards or not contents.endswith(('\r', '\n'))):
                break
            if key != header[1]:
                hero = None
                started_at = redraft_at = redraft_finished_at = None
                redraft_picks = []
                initial_choices, initial_picks = [], None
                if key is not None:
                    phase = None
            hero = header[2] or hero
            roster_at = _session_clock(_clock(line), session)
            key, epoch, base, picks = header[1], index, tuple(cards), []
            index = end
            continue
        if begin:
            roster_at = None
            key, epoch, base, phase, hero, picks = begin[1], index, (), 'DRAFTING', None, []
            started_at, redraft_at, redraft_finished_at = _session_clock(_clock(line), session), None, None
            redraft_picks = []
            initial_choices, initial_picks = [], None
        else:
            state = _STATE.search(line)
            if state:
                if state[1] == 'REDRAFTING' and phase != 'REDRAFTING':
                    redraft_at = _session_clock(_clock(line), session)
                    redraft_finished_at, redraft_picks = None, []
                elif state[1] == 'ACTIVE_DRAFT_DECK' and phase == 'REDRAFTING' and len(redraft_picks) >= REDRAFT_PICKS:
                    redraft_finished_at = _session_clock(_clock(line), session)
                elif state[1] == 'ACTIVE_DRAFT_DECK' and phase == 'DRAFTING' and started_at is not None and initial_picks is None:
                    initial_picks = tuple(initial_choices)
                phase = state[1]
            elif key and _REDRAFT_BEGIN.search(line):
                if phase != 'REDRAFTING':
                    redraft_at = _session_clock(_clock(line), session)
                    redraft_finished_at, redraft_picks = None, []
                    # The temporary redraft object usually has a different ID
                    # from the original run. That ID is never the deck key.
                    epoch, picks = index, []
                phase = 'REDRAFTING'
            elif key and phase in _DRAFT_STATES:
                chosen_hero = _HERO_CONFIRMED.search(line)
                if chosen_hero:
                    hero = chosen_hero[1]
                choice = _CHOICE.search(line)
                if choice and not choice[1].upper().startswith('HERO_'):
                    picks.append(choice[1])
                    if phase == 'REDRAFTING':
                        redraft_picks.append(choice[1])
                    elif started_at is not None and initial_picks is None:
                        initial_choices.append(choice[1])
        index += 1
    return DraftLog((session, key, epoch), base, tuple(picks), phase in _DRAFT_STATES, hero,
                    redraft=phase == 'REDRAFTING', phase=phase, started_at=started_at,
                    redraft_at=redraft_at, redraft_finished_at=redraft_finished_at,
                    redraft_picks=tuple(redraft_picks), initial_picks=initial_picks,
                    roster_at=roster_at) if key else None


def decode_deckstring(deckstring, card_ids, *, include_sideboard=False):
    """Decode the primary deck and optionally return its sideboard by owner."""
    try:
        raw = b64decode(deckstring, validate=True)
    except (Base64Error, ValueError):
        return None
    if len(raw) < 6 or len(raw) > 4096 or raw[0] != 0:
        return None
    offset = 1

    def number():
        nonlocal offset
        value = 0
        for shift in range(0, 35, 7):
            value |= (raw[offset] & 127) << shift
            chunk = raw[offset]
            offset += 1
            if chunk < 128:
                return value
        raise ValueError('invalid deckstring varint')

    try:
        if number() != 1:
            return None
        number()  # Format does not affect card multiplicity.
        heroes = number()
        if not 1 <= heroes <= 4:
            return None
        for _ in range(heroes):
            number()
        cards = []
        for copies in (1, 2, None):
            group_size = number()
            if group_size > 40:
                return None
            for _ in range(group_size):
                identifier = card_ids[number()]
                amount = copies if copies is not None else number()
                if not 1 <= amount <= 40 or len(cards) + amount > 40:
                    return None
                cards.extend([identifier] * amount)
        if not cards:
            return None
        if not include_sideboard:
            return tuple(cards)
        sideboard = []
        if offset < len(raw) and number() == 1:
            for copies in (1, 2, None):
                group_size = number()
                if group_size > 40:
                    return None
                for _ in range(group_size):
                    identifier = card_ids[number()]
                    amount = copies if copies is not None else number()
                    owner = card_ids[number()]
                    if owner not in cards or not 1 <= amount <= 40 or len(sideboard) + amount > 80:
                        return None
                    sideboard.extend((owner, identifier) for _ in range(amount))
        return tuple(cards), tuple(sideboard)
    except (IndexError, KeyError, ValueError):
        return None


def _checkpoints(contents, report, card_ids):
    """Find exact same-run pre-redraft and saved deck multisets independently."""
    if not report:
        return None, None, None, False
    session, wanted, _ = report.token
    rows = contents.splitlines()
    if contents and not contents.endswith(('\r', '\n')):
        rows.pop()
    baseline = Counter(report.base or ())
    exact, source, pre_redraft = None, None, None
    started = False
    for index in range(len(rows) - 1, -1, -1):
        match = _DECKS_START.match(rows[index])
        if not match:
            continue
        clock = _session_clock(_clock(rows[index]), session)
        if clock is None or report.started_at is not None and clock < report.started_at:
            continue
        key, encoded = None, None
        for line in rows[index + 1:index + 5]:
            if (identifier := _DECKS_ID.search(line)) is not None:
                key = identifier[1]
            elif key and (code := _DECKSTRING.search(line)) is not None:
                encoded = code[1]
                break
            elif _DECKS_START.match(line):
                break
        if key != wanted:
            continue
        started |= match[1] == 'Starting Arena Game With Deck'
        if not encoded or not card_ids or (report.drafting and not report.redraft):
            continue
        if report.redraft and (report.redraft_at is None or clock >= report.redraft_at):
            continue
        decoded = decode_deckstring(encoded, card_ids)
        # A new draft can finish before receiving a roster summary. A complete,
        # same-ID Arena export is enough to bind it even while the raw floor is empty.
        if not decoded or len(decoded) < 4 or not baseline and len(decoded) != REDRAFT_TARGET:
            continue
        # On relog Arena.log can include discarded redraft picks and omit
        # duplicates. Only a later, full same-ID game start can override that
        # conflict. Collection edits and prior matches still need corroboration.
        match_roster = (match[1] == 'Starting Arena Game With Deck' and len(decoded) == REDRAFT_TARGET
                        and report.roster_at is not None and clock >= report.roster_at)
        if report.redraft_at is not None and clock < report.redraft_at:
            if pre_redraft is None and (not report.redraft or match_roster or set(baseline) <= set(decoded)):
                pre_redraft = decoded
        elif report.redraft_at is not None:
            # The editable roster can contain removed cards. After a redraft,
            # a same-ID checkpoint at the target size supersedes that roster.
            earliest = report.redraft_finished_at or report.redraft_at
            if exact is None and clock >= earliest and len(decoded) == REDRAFT_TARGET:
                exact, source = decoded, 'redraft_saved'
        elif exact is None and (set(baseline) <= set(decoded)
                                or report.phase == 'ACTIVE_DRAFT_DECK' and match_roster):
            exact, source = decoded, 'arena_saved'
        if started and exact is not None and (report.redraft_at is None or pre_redraft is not None):
            break
    if report.redraft:
        return pre_redraft, 'pre_redraft' if pre_redraft is not None else None, pre_redraft, started
    return exact, source, pre_redraft, started


def deck_checkpoint(contents, report, card_ids):
    """Return the exact current baseline when a compatible checkpoint exists."""
    return _checkpoints(contents, report, card_ids)[0]


def completed_draft_choices(report, opening, cards):
    """Resolve a closed initial draft using its complete choices and one known opener."""
    if not (report and opening and report.phase == 'ACTIVE_DRAFT_DECK' and report.initial_picks
            and report.redraft_at is None and len(report.base or ()) < REDRAFT_TARGET and not report.has_match_checkpoint):
        return None
    number = REDRAFT_TARGET - _LEGENDARY_BUNDLE_SIZE
    if len(report.initial_picks) <= number:
        return None
    previews, choices = report.initial_picks[:-number], report.initial_picks[-number:]
    if (not all(cards.get(card_id, {}).get('rarity') == 'LEGENDARY' for card_id in previews)
            or not all(cards.get(card_id, {}).get('rarity') in {'COMMON', 'RARE', 'EPIC', 'FREE'} for card_id in choices)):
        return None
    hero = cards.get(report.hero_card, {})
    classes = hero.get('classes') or ()
    metadata = opening.get('metadata') or {}
    patch = metadata.get('patch')
    if hero.get('type') != 'HERO' or len(classes) != 1 or not patch:
        return None
    # Repeated opening clicks can be previews. The last Legendary choice
    # immediately before 26 ordinary choices is the only eligible anchor.
    anchor = previews[-1]
    candidates = [row for row in opening.get('legendary_group_stats', ())
                  if row.get('mode') == 'underground' and row.get('class_name') == classes[0]
                  and not row.get('previous_season')
                  and row.get('patch') == patch and row.get('anchor_id') == anchor]
    bundles = {tuple(row.get('card_ids') or ()) for row in candidates}
    if len(bundles) != 1 or not all(row.get('unique_anchor') is True for row in candidates):
        return None
    bundle, = bundles
    if (len(bundle) != _LEGENDARY_BUNDLE_SIZE or bundle[0] != anchor
            or not all(card_id in cards for card_id in bundle)):
        return None
    deck = bundle + choices
    return deck if Counter(report.base or ()) <= Counter(deck) else None


class ArenaLogReader:
    def __init__(self, game_directory=None, *, cards=None, opening=None):
        default = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Hearthstone'
        self.directory = Path(game_directory) if game_directory else default
        self._signature = None
        self._current = None
        self._arena_stats = None
        self._raw_arena = ''
        self._settled = False
        self.cards = {card['id']: card for card in (cards or ())}
        self.card_ids = {card['dbf_id']: card['id'] for card in self.cards.values() if type(card.get('dbf_id')) is int}
        self.opening = opening

    def _resumed_redraft(self, folder, report):
        # On relog the roster may omit extra copies. Only follow a redraft
        # which was still waiting for its first pick when that session ended.
        try:
            arena, decks = folder / 'Arena.log', folder / 'Decks.log'
            if max(arena.stat().st_size, decks.stat().st_size) > 2_000_000:
                return None
            previous = read_log_text(arena.read_text(encoding='utf-8-sig', errors='replace'),
                                     str(arena), settled=True)
            if (not previous or not previous.redraft or previous.redraft_picks
                    or previous.token[1] != report.token[1] or previous.hero_card != report.hero_card
                    or Counter(previous.base or ()) != Counter(report.base)):
                return None
            contents = decks.read_text(encoding='utf-8-sig', errors='replace')
            _, _, base, _ = _checkpoints(contents, previous, self.card_ids)
            if base and len(base) == REDRAFT_TARGET and Counter(report.base) <= Counter(base):
                return base
        except OSError:
            pass
        return None

    def current(self):
        try:
            folders = sorted((self.directory / 'Logs').glob('Hearthstone_*'), key=lambda folder: folder.name)
            if not folders:
                return None
            latest = folders[-1]
            path = latest / 'Arena.log'
            stat = path.stat()
            arena_stats = (path, stat.st_mtime_ns, stat.st_size)
            deck_path = latest / 'Decks.log'
            try:
                decks = deck_path.stat()
            except OSError:
                decks = None
            deck_stats = (decks.st_mtime_ns, decks.st_size) if decks is not None else None
            signature = arena_stats, deck_stats
            if arena_stats != self._arena_stats:
                if stat.st_size > 2_000_000:
                    return None
                self._raw_arena = path.read_text(encoding='utf-8-sig', errors='replace')
                self._arena_stats, self._settled = arena_stats, False
            if signature != self._signature:
                self._signature = signature
            elif self._settled:
                return self._current
            else:
                self._settled = True
            report = read_log_text(self._raw_arena, str(path), settled=self._settled)
            if decks is not None and decks.st_size <= 2_000_000:
                try:
                    contents = deck_path.read_text(encoding='utf-8-sig', errors='replace')
                    exact, source, pre_redraft, started = _checkpoints(contents, report, self.card_ids)
                except OSError:
                    self._signature = None
                    exact, source, pre_redraft = None, None, None
                    started = False
                if report is not None and (started or exact is not None or pre_redraft is not None):
                    report = replace(report, exact_base=exact, pre_redraft_base=pre_redraft, exact_source=source,
                                     has_match_checkpoint=started)
            if (report and (report.redraft or report.redraft_edit) and report.started_at is None
                    and report.hero_card and report.base and report.pre_redraft_base is None
                    and not report.has_match_checkpoint and len(folders) > 1 and self.card_ids):
                base = self._resumed_redraft(folders[-2], report)
                if base:
                    report = replace(report, pre_redraft_base=base, exact_base=base if report.redraft else None,
                                     exact_source='pre_redraft' if report.redraft else None)
            if report and report.exact_base is None and (recovered := completed_draft_choices(report, self.opening, self.cards)):
                report = replace(report, exact_base=recovered, exact_source='draft_choices')
            self._current = report
            return self._current
        except OSError:
            return None
