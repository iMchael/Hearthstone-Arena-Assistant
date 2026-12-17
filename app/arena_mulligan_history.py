"""Durable local observations of confirmed Arena opening-hand decisions."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import re
import sqlite3

from arena_battle import _PowerParser, _is_coin, iter_power_matches


_DECISION_ID = re.compile(r"[0-9a-f]{64}")
_CARD_ID = re.compile(r"[A-Za-z0-9_]{1,64}")
_MODE = {"arena", "underground"}


def _counts(record):
    if not isinstance(record, Mapping):
        return None
    identifier = record.get("decision_id")
    first = record.get("going_first")
    mode = record.get("mode")
    offered, replaced = record.get("offered"), record.get("replaced")
    if (not isinstance(identifier, str) or not _DECISION_ID.fullmatch(identifier) or type(first) is not bool
            or mode not in _MODE or not isinstance(offered, (list, tuple)) or not isinstance(replaced, (list, tuple))
            or len(offered) != (3 if first else 4) or len(replaced) > len(offered)):
        return None
    if any(not isinstance(card, str) or not _CARD_ID.fullmatch(card) or _is_coin(card) for card in (*offered, *replaced)):
        return None
    seen, swaps = Counter(offered), Counter(replaced)
    return (identifier, mode, int(first), seen, swaps) if swaps <= seen else None


class MulliganHistory:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS mulligans (
                    id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    going_first INTEGER NOT NULL CHECK (going_first IN (0, 1))
                );
                CREATE TABLE IF NOT EXISTS mulligan_cards (
                    mulligan_id TEXT NOT NULL REFERENCES mulligans(id),
                    card_id TEXT NOT NULL,
                    kept INTEGER NOT NULL,
                    offered INTEGER NOT NULL,
                    PRIMARY KEY (mulligan_id, card_id)
                );
            """)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=4)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def merge(self, records):
        inserted = 0
        with closing(self._connect()) as db, db:
            for record in records:
                if not (counts := _counts(record)):
                    continue
                identifier, mode, first, seen, swaps = counts
                added = db.execute("INSERT OR IGNORE INTO mulligans VALUES (?, ?, ?)", (identifier, mode, first))
                if not added.rowcount:
                    continue
                db.executemany("INSERT INTO mulligan_cards VALUES (?, ?, ?, ?)",
                               ((identifier, card, amount - swaps[card], amount) for card, amount in seen.items()))
                inserted += 1
        return inserted

    def stats(self):
        groups = defaultdict(dict)
        with closing(self._connect()) as db:
            for mode, first, card, kept, offered in db.execute("""
                    SELECT m.mode, m.going_first, c.card_id, SUM(c.kept), SUM(c.offered)
                    FROM mulligans AS m JOIN mulligan_cards AS c ON c.mulligan_id = m.id
                    GROUP BY m.mode, m.going_first, c.card_id
                    """):
                groups[mode, bool(first)][card] = kept, offered
        return dict(groups)


def ingest_mulligans(game_directory, *, days=14, now=None):
    """Backfill recognized mulligans from retained complete client log lines."""
    root = Path(game_directory)
    if (root / "Logs").is_dir():
        root /= "Logs"
    cutoff = (now or datetime.now()).astimezone().replace(tzinfo=None) - timedelta(days=days + 1)
    parser = _PowerParser()
    verified = {}
    for folder in sorted(root.glob("Hearthstone_*")):
        try:
            started = datetime.strptime(folder.name, "Hearthstone_%Y_%m_%d_%H_%M_%S")
            if started < cutoff:
                continue
            with (folder / "Power.log").open(encoding="utf-8-sig", errors="replace") as lines:
                for state in iter_power_matches(lines, folder.name, parser=parser):
                    if (record := state.mulligan_record) and _counts(record):
                        verified[record["decision_id"]] = record
        except (OSError, ValueError):
            continue
    return list(verified.values())
