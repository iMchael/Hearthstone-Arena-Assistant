"""Transactional, local history for Arena runs and their observed games."""

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3


CHINA = timezone(timedelta(hours=8))
_STATUS = {'partial': 0, 'active': 1, 'ended': 2, 'completed': 3}
_OUTCOMES = {'win', 'loss', 'tie'}


def _epoch(value):
    if not value:
        return 0.0
    try:
        stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=CHINA)).timestamp()
    except (AttributeError, OverflowError, TypeError, ValueError):
        return 0.0


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _read(value):
    return json.loads(value) if value else {}


def _selection(pick):
    identifiers = pick.get('selected') or pick.get('chosen_ids')
    if not identifiers and pick.get('card_id'):
        identifiers = (pick['card_id'],)
    return tuple(sorted(identifiers or ()))


def _has_options(pick):
    return bool(pick.get('options') or pick.get('offers'))


def _merge_picks(previous, incoming):
    rows = {(pick.get('id') or pick.get('pick_id')): pick for pick in previous}
    for pick in incoming:
        key = pick.get('id') or pick.get('pick_id')
        if not isinstance(key, str) or not key or not _selection(pick):
            continue
        pick = {**pick, 'id': key}
        current = rows.get(key)
        if current is None and _epoch(pick.get('at')):
            # Join a live scored pick to one unambiguous nearby log event. Do
            # not merge two clicks merely because they chose the same card.
            compatible = [other for other, row in rows.items()
                          if _has_options(row) != _has_options(pick) and row.get('stage') == pick.get('stage')
                          and _selection(row) == _selection(pick) and _epoch(row.get('at'))
                          and abs(_epoch(row.get('at')) - _epoch(pick.get('at'))) <= 3]
            if len(compatible) == 1:
                key = compatible[0]
                current = rows[key]
        if current:
            richer = pick if _has_options(pick) else current
            pick = {**current, **pick, **richer, 'id': key}
        rows[key] = pick
    return sorted(rows.values(), key=lambda row: (_epoch(row.get('at')), row.get('id') or row.get('pick_id') or ''))


def _events(previous, incoming):
    result = {}
    for event in (*previous, *incoming):
        ids = event.get('ids')
        if ids:
            key = event.get('at'), tuple(sorted(Counter(ids).items()))
            exact = result.get(key)
            if not exact or (exact.get('phase') == 'match' and event.get('phase') in {'initial', 'redraft'}):
                result[key] = event
    return sorted(result.values(), key=lambda row: _epoch(row.get('at')))


def _merge_match(previous, incoming):
    result = {**previous, **{key: value for key, value in incoming.items() if value is not None}}
    if previous.get('outcome') in _OUTCOMES and incoming.get('outcome') not in _OUTCOMES:
        result['outcome'] = previous['outcome']
    if previous.get('deck_verified') and not incoming.get('deck_verified'):
        result['deck'], result['deck_verified'] = previous['deck'], True
    if len(previous.get('plays') or ()) > len(incoming.get('plays') or ()):
        result['plays'] = previous['plays']
    if previous.get('started_at') and incoming.get('started_at'):
        result['started_at'] = min((previous['started_at'], incoming['started_at']), key=_epoch)
    return result


class ArenaHistory:
    """Read and merge verified snapshots without replacing richer prior records."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    activity REAL NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS runs_activity ON runs(activity DESC);
                CREATE TABLE IF NOT EXISTS matches (
                    match_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    started REAL NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS matches_run ON matches(run_id, started);
            ''')

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=4)
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def _matches(self, db, run_id):
        return [_read(payload) for payload, in db.execute(
            'SELECT payload FROM matches WHERE run_id=? ORDER BY started, match_id', (run_id,))]

    def list_runs(self, days=14, *, now=None):
        cutoff = (now or datetime.now(CHINA)).timestamp() - max(1, int(days)) * 86400
        with closing(self._connect()) as db:
            runs = [_read(payload) for payload, in db.execute('SELECT payload FROM runs WHERE activity>=? ORDER BY activity DESC',
                                                              (cutoff,))]
        return [run for run in runs if not run['run_id'].startswith('unlinked:') or run.get('match_count')]

    def get_run(self, run_id):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            existing = db.execute('SELECT payload FROM runs WHERE run_id=?', (str(run_id),)).fetchone()
            if not existing:
                return None
            return {**_read(existing[0]), 'matches': self._matches(db, str(run_id))}

    def merge(self, records, reviewer=None):
        touched = set()
        before = {}
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            for incoming in records:
                run_id = incoming.get('run_id')
                if not isinstance(run_id, str) or not run_id:
                    continue
                stored = db.execute('SELECT payload FROM runs WHERE run_id=?', (run_id,)).fetchone()
                previous = _read(stored[0] if stored else None)
                if run_id not in before:
                    before[run_id] = (previous, self._matches(db, run_id))
                run = self._merge_run(previous, incoming)
                db.execute('INSERT INTO runs VALUES (?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET payload=excluded.payload',
                           (run_id, 0, _json(run)))
                touched.add(run_id)
                for match in incoming.get('matches') or ():
                    match_id = match.get('match_id')
                    if not isinstance(match_id, str) or not match_id:
                        continue
                    stored = db.execute('SELECT run_id, payload FROM matches WHERE match_id=?', (match_id,)).fetchone()
                    owner = run_id
                    if stored and stored[0] != run_id:
                        old_owner = stored[0]
                        touched.add(old_owner)
                        if old_owner not in before:
                            old_run = db.execute('SELECT payload FROM runs WHERE run_id=?', (old_owner,)).fetchone()
                            before[old_owner] = (_read(old_run[0] if old_run else None), self._matches(db, old_owner))
                        if not old_owner.startswith('unlinked:'):
                            owner = old_owner
                    if stored and stored[0] == owner and owner != run_id and not run_id.startswith('unlinked:'):
                        continue
                    saved = _merge_match(_read(stored[1]) if stored else {}, match)
                    db.execute('''INSERT INTO matches VALUES (?, ?, ?, ?) ON CONFLICT(match_id) DO UPDATE SET
                                  run_id=excluded.run_id, started=excluded.started, payload=excluded.payload''',
                               (match_id, owner, _epoch(saved.get('started_at')), _json(saved)))
            updated = 0
            for run_id in touched:
                stored = db.execute('SELECT payload FROM runs WHERE run_id=?', (run_id,)).fetchone()
                run = _read(stored[0])
                matches = self._matches(db, run_id)
                outcomes = Counter(match.get('outcome') for match in matches)
                run.update(wins=outcomes['win'], losses=outcomes['loss'], ties=outcomes['tie'], match_count=len(matches),
                           unknown_results=sum(bool(match.get('ended_at')) and match.get('outcome') not in _OUTCOMES
                                               for match in matches))
                previous, old_matches = before[run_id]
                changed = run != previous or matches != old_matches
                if reviewer and (changed or not run.get('review')):
                    run['review'] = reviewer({**run, 'matches': matches})
                stamps = [run.get('started_at'), run.get('ended_at')]
                stamps.extend(row.get('at') for row in (*run.get('picks', ()), *run.get('deck_snapshots', ())))
                stamps.extend(match.get('ended_at') or match.get('started_at') for match in matches)
                activity = max(map(_epoch, stamps), default=0.0)
                db.execute('UPDATE runs SET activity=?, payload=? WHERE run_id=?', (activity, _json(run), run_id))
                updated += int(changed)
        return updated

    @staticmethod
    def _merge_run(previous, incoming):
        summaries = {'matches', 'review', 'wins', 'losses', 'ties', 'match_count', 'unknown_results',
                     'picks', 'deck_snapshots', 'started_at', 'ended_at', 'status', 'deck', 'final_deck'}
        result = {**previous, **{key: val for key, val in incoming.items() if key not in summaries and val is not None}}
        old_status, new_status = previous.get('status', 'partial'), incoming.get('status', 'partial')
        result['status'] = max((old_status, new_status), key=lambda status: _STATUS.get(status, 0))
        starts = [value for value in (previous.get('started_at'), incoming.get('started_at')) if _epoch(value)]
        ends = [value for value in (previous.get('ended_at'), incoming.get('ended_at')) if _epoch(value)]
        result['started_at'] = min(starts, key=_epoch, default=None)
        result['ended_at'] = max(ends, key=_epoch, default=None)
        result['picks'] = _merge_picks(previous.get('picks') or (), incoming.get('picks') or ())
        snapshots = result['deck_snapshots'] = _events(previous.get('deck_snapshots') or (), incoming.get('deck_snapshots') or ())
        result['deck'] = (snapshots[0]['ids'] if snapshots else previous.get('deck') or incoming.get('deck'))
        result['final_deck'] = (snapshots[-1]['ids'] if snapshots else incoming.get('final_deck') or previous.get('final_deck'))
        return result
