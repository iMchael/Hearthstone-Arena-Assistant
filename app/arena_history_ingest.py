"""Backfill Arena history from read-only client logs, preserving evidence gaps."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import re

from arena_battle import _POWER, _PowerParser, iter_power_matches
from arena_log import (_BEGIN, _CHOICE, _DECKS_ID, _DECKS_START, _DECKSTRING, _HEADER,
                       _HERO_CONFIRMED, _REDRAFT_BEGIN, _STATE, _clock, _session_clock,
                       decode_deckstring)


_SESSION = re.compile(r'^Hearthstone_(\d{4}_\d{2}_\d{2}_\d{2}_\d{2}_\d{2})$')
_JOIN_WINDOW = timedelta(seconds=35)
_FINISH_TOTALS = {'arena': (5, 2), 'underground': (12, 3)}
_HERO_PORTRAIT = re.compile(r'HERO_(0[1-9]|1[01])(?:[A-Za-z_][A-Za-z0-9_]*)?')
_HERO_CLASSES = ('WARRIOR', 'SHAMAN', 'ROGUE', 'PALADIN', 'HUNTER', 'DRUID',
                 'WARLOCK', 'MAGE', 'PRIEST', 'DEMONHUNTER', 'DEATHKNIGHT')


@dataclass(frozen=True)
class _DeckEvent:
    run_id: str
    at: datetime
    kind: str
    ids: tuple | None
    session: str


def _session_start(name):
    match = _SESSION.fullmatch(Path(name).name)
    if match is None:
        return None
    try:
        return datetime.strptime(match[1], '%Y_%m_%d_%H_%M_%S')
    except ValueError:
        return None


def _timestamp(session, line):
    start = _session_start(session)
    clock = _session_clock(_clock(line + ' '), session)
    if start is None or clock is None:
        return None
    return (start.replace(hour=0, minute=0, second=0) + timedelta(seconds=clock)).astimezone()


def _iso(at):
    return at.isoformat(timespec='microseconds') if at else None


def _fresh_run(run_id):
    return dict(run_id=run_id, mode=None, hero_card=None, class_name=None, started_at=None, ended_at=None,
                status='partial', wins=0, losses=0, ties=0, deck=None, final_deck=None,
                deck_snapshots=[], picks=[], matches=[])


def _hero_class(card_id):
    if isinstance(card_id, str) and (portrait := _HERO_PORTRAIT.fullmatch(card_id)):
        return _HERO_CLASSES[int(portrait[1]) - 1]
    return None


def _assign_classes(run):
    chosen = run.pop('_chosen_hero', None)
    draft_hero = chosen or run['hero_card']
    draft_class = _hero_class(draft_hero)
    observed = [(match, _hero_class(match['local_hero'])) for match in run['matches']]
    classes = {name for _, name in observed if name}
    run['class_name'] = draft_class or (next(iter(classes)) if len(classes) == 1 else None)
    if chosen:
        run['hero_card'] = chosen
    elif not run['hero_card'] and run['class_name']:
        run['hero_card'] = next((match['local_hero'] for match, name in observed if name == run['class_name']), None)
    for match, name in observed:
        # During the match a card can replace the active hero. The draft
        # token captures the game's starting class when it is available.
        match['class_name'] = draft_class or name or run['class_name']


def _rows(path):
    try:
        with path.open(encoding='utf-8-sig', errors='replace') as stream:
            for line in stream:
                if line.endswith(('\r', '\n')):
                    yield line
    except OSError:
        return


def _read_arena(lines, session, runs):
    run_id = phase = None
    choices = []
    drafts = []
    redrafts = defaultdict(list)
    for line in lines:
        if begin := _BEGIN.search(line):
            run_id, phase, choices = begin[1], 'DRAFTING', []
            run = runs.setdefault(run_id, _fresh_run(run_id))
            if run['started_at'] is None:
                run['started_at'] = _iso(_timestamp(session, line))
            if run['ended_at'] is None:
                run['status'] = 'active'
        elif header := _HEADER.search(line):
            if run_id != header[1]:
                run_id, phase, choices = header[1], None, []
            run = runs.setdefault(run_id, _fresh_run(run_id))
            if header[2]:
                run['hero_card'] = header[2]
        elif run_id is None:
            continue
        elif hero := _HERO_CONFIRMED.search(line):
            run = runs[run_id]
            run['hero_card'] = hero[1]
            if _hero_class(hero[1]):
                run['_chosen_hero'] = hero[1]
        elif state := _STATE.search(line):
            next_phase = state[1]
            at = _timestamp(session, line)
            if next_phase == 'REDRAFTING' and phase != 'REDRAFTING' and at:
                redrafts[run_id].append(at)
                choices = []
            elif next_phase == 'ACTIVE_DRAFT_DECK' and phase in {'DRAFTING', 'REDRAFTING'} and at:
                if choices:
                    drafts.append((run_id, phase, at, tuple(choices)))
                choices = []
            if next_phase == 'IN_REWARDS' and at:
                run = runs[run_id]
                if run['ended_at'] is None:
                    run['ended_at'] = _iso(at)
                    run['status'] = 'ended'
            elif next_phase in {'DRAFTING', 'REDRAFTING', 'ACTIVE_DRAFT_DECK'} and not runs[run_id]['ended_at']:
                runs[run_id]['status'] = 'active'
            phase = next_phase
        elif _REDRAFT_BEGIN.search(line) and phase != 'REDRAFTING':
            phase, choices = 'REDRAFTING', []
            if at := _timestamp(session, line):
                redrafts[run_id].append(at)
        elif phase in {'DRAFTING', 'REDRAFTING'} and (choice := _CHOICE.search(line)):
            if not choice[1].upper().startswith('HERO_') and (at := _timestamp(session, line)):
                choices.append((at, choice[1]))
    return drafts, redrafts


def _deck_events(lines, session, card_ids):
    rows = list(lines)
    for ix, line in enumerate(rows):
        event = _DECKS_START.match(line.rstrip())
        if not event or (at := _timestamp(session, line)) is None:
            continue
        run_id, code = None, None
        for entry in rows[ix + 1:ix + 7]:
            if found := _DECKS_ID.search(entry):
                run_id = found[1]
            elif _DECKS_START.match(entry.rstrip()):
                break
            elif run_id and (encoded := _DECKSTRING.search(entry)):
                code = encoded[1]
                break
        if run_id:
            ids = decode_deckstring(code, card_ids) if code and card_ids else None
            if ids and len(ids) < 30:
                ids = None
            yield _DeckEvent(run_id, at, 'match' if event[1][0] == 'S' else 'edit', ids, session)


def _match_id(key):
    return 'power:' + sha256('\x1f'.join(map(str, key)).encode('utf-8')).hexdigest()[:24]


def _match_record(state, started, checkpoint):
    plays = sorted(state.plays, key=lambda card: card.turn)
    return dict(
        match_id=_match_id(state.match_key), mode=state.mode, started_at=_iso(started),
        ended_at=_iso(_timestamp(*state.end_ref)) if state.end_ref else None,
        outcome=state.outcome, local_hero=state.local_hero, opponent_hero=state.opponent_hero,
        deck=list(checkpoint.ids) if checkpoint and checkpoint.ids else None,
        deck_verified=bool(checkpoint and checkpoint.ids),
        plays=[{'side': ('own' if event.player == state.local_player else 'opponent') if state.local_player else 'unknown',
                'player': event.player, 'card_id': event.card_id, 'turn': event.turn,
                'order': order, 'origin': event.origin}
               for order, event in enumerate(plays, 1)],
    )


def _attach_checkpoints(states, openings, deck_events, runs, cutoff):
    starts = defaultdict(list)
    for row in deck_events:
        if row.kind == 'match':
            starts[row.session].append(row)
    indexes = {session: [row.at for row in rows] for session, rows in starts.items()}
    used = set()
    for state in states.values():
        if not state.start_ref:
            continue
        session, stamp = state.start_ref
        started = _timestamp(session, stamp)
        if started is None or started < cutoff:
            continue
        boundaries = openings[session]
        boundary_position = bisect_left(boundaries, started)
        previous = boundaries[boundary_position - 1] if boundary_position else None
        floor = started - _JOIN_WINDOW
        lower = bisect_right(indexes.get(session, ()), previous) if previous and previous >= floor else bisect_left(indexes.get(session, ()), floor)
        upper = bisect_right(indexes.get(session, ()), started)
        candidates = starts[session][lower:upper]
        checkpoint = candidates[0] if len(candidates) == 1 and candidates[0] not in used else None
        if checkpoint and runs.get(checkpoint.run_id, {}).get('mode') not in {None, state.mode}:
            checkpoint = None
        match = _match_record(state, started, checkpoint)
        run_id = checkpoint.run_id if checkpoint else f"unlinked:{match['match_id']}"
        run = runs.setdefault(run_id, _fresh_run(run_id))
        run['mode'] = state.mode
        run['matches'].append(match)
        if checkpoint:
            used.add(checkpoint)
        if checkpoint and checkpoint.ids:
            run['deck_snapshots'].append({'at': _iso(checkpoint.at), 'phase': 'match', 'ids': list(checkpoint.ids)})


def _finish_runs(runs, deck_events, redrafts, drafts, card_types, cutoff):
    for event in deck_events:
        run = runs.get(event.run_id)
        if not run or event.kind != 'edit' or not event.ids or run['mode'] not in {None, 'underground'}:
            continue
        before = [at for at in redrafts.get(event.run_id, ()) if at <= event.at]
        if not before:
            continue
        latest = before[-1]
        if not any(snapshot['phase'] == 'redraft' and snapshot['at'] >= _iso(latest) for snapshot in run['deck_snapshots']):
            run['deck_snapshots'].append({'at': _iso(event.at), 'phase': 'redraft', 'ids': list(event.ids)})
    for run in runs.values():
        run['matches'].sort(key=lambda match: match['started_at'])
        run['deck_snapshots'].sort(key=lambda snapshot: snapshot['at'])
        _assign_classes(run)
        outcomes = Counter(match['outcome'] for match in run['matches'])
        run.update(wins=outcomes['win'], losses=outcomes['loss'], ties=outcomes['tie'])
        win_cap, loss_cap = _FINISH_TOTALS.get(run['mode'], (float('inf'), float('inf')))
        if run['ended_at'] and (run['wins'] >= win_cap or run['losses'] >= loss_cap):
            run['status'] = 'completed'
        if run['deck_snapshots']:
            first, last = run['deck_snapshots'][0], run['deck_snapshots'][-1]
            run['deck'], run['final_deck'] = first['ids'], last['ids']
            redraft_dates = redrafts.get(run['run_id'], ())
            if first['phase'] == 'match' and run['started_at'] and not any(_iso(at) <= first['at'] for at in redraft_dates):
                first['phase'] = 'initial'
    _add_picks(runs, drafts, card_types, cutoff)


def _add_picks(runs, drafts, card_types, cutoff):
    for run_id, phase, closed, choices in drafts:
        if closed < cutoff:
            continue
        run = runs[run_id]
        if phase == 'REDRAFTING':
            if len(choices) != 5:
                continue
            stage = 'redraft'
        else:
            snapshots = run['deck_snapshots']
            if (not snapshots or snapshots[0]['phase'] != 'initial' or closed > datetime.fromisoformat(snapshots[0]['at'])
                    or not run['started_at']):
                continue
            deck = Counter(snapshots[0]['ids'])
            standard_slots = deck.total() - 4
            if not 0 < standard_slots < len(choices):
                continue
            previews, selected = choices[:-standard_slots], choices[-standard_slots:]
            picked = Counter(card_id for _, card_id in selected)
            if (not picked <= deck or (deck - picked)[previews[-1][1]] == 0
                    or not all(card_types.get(card_id) == 'LEGENDARY' for _, card_id in previews)):
                continue
            choices, stage = selected, 'initial'
        for order, (at, card_id) in enumerate(choices, 1):
            run['picks'].append({'pick_id': f"log:{run_id}:{_iso(at)}:{order}", 'at': _iso(at), 'stage': stage,
                                 'card_id': card_id, 'order': order, 'source': 'arena_log', 'confirmed': True})


def ingest_history(logs_dir, cards, *, days=14, now=None):
    """Return JSON-ready independent runs, including partial unlinked matches."""
    root = Path(logs_dir)
    if (root / 'Logs').is_dir():
        root = root / 'Logs'
    if type(days) is not int or days < 1:
        raise ValueError('history days must be a positive integer')
    now = datetime.now().astimezone() if now is None else now.astimezone()
    cutoff = now - timedelta(days=days)
    cards = tuple(cards)
    card_ids = {card['dbf_id']: card['id'] for card in cards if type(card.get('dbf_id')) is int}
    rarity = {card['id']: card.get('rarity') for card in cards}
    runs, states, openings = {}, {}, defaultdict(list)
    checkpoints, drafts, redrafts = [], [], defaultdict(list)
    parser = _PowerParser()
    for folder in sorted(root.glob('Hearthstone_*')):
        start = _session_start(folder.name)
        if start is None or not cutoff.date() - timedelta(days=1) <= start.date() <= now.date():
            continue
        session = folder.name
        closed, revised = _read_arena(_rows(folder / 'Arena.log'), session, runs)
        drafts.extend(closed)
        for run_id, times in revised.items():
            redrafts[run_id].extend(times)
        checkpoints.extend(_deck_events(_rows(folder / 'Decks.log'), session, card_ids))

        def power_rows(path, source):
            for line in _rows(path):
                if _POWER in line and line.partition(_POWER)[2].strip() == 'CREATE_GAME':
                    if at := _timestamp(source, line):
                        openings[source].append(at)
                yield line

        if (folder / 'Power.log').is_file():
            for state in iter_power_matches(power_rows(folder / 'Power.log', session), session, parser=parser):
                states[state.match_key] = state
    for times in openings.values():
        times.sort()
    checkpoints.sort(key=lambda row: row.at)
    _attach_checkpoints(states, openings, checkpoints, runs, cutoff)
    _finish_runs(runs, checkpoints, redrafts, drafts, rarity, cutoff)
    floor = _iso(cutoff)
    result = [run for run in runs.values() if run['matches'] or any((at or '') >= floor for at in (run['started_at'], run['ended_at']))
              or any(snapshot['at'] >= floor for snapshot in run['deck_snapshots']) or run['picks']]
    return sorted(result, key=lambda run: run['matches'][-1]['started_at'] if run['matches'] else
                  run['ended_at'] or run['started_at'] or '', reverse=True)
