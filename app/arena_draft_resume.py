"""Keep verified Arena draft progress across helper process restarts."""

from collections import Counter
import json
import os
from pathlib import Path

from arena_log import REDRAFT_TARGET


_PHASES = {'DRAFTING', 'REDRAFTING', 'ACTIVE_DRAFT_DECK'}
_COUNTS = ('first_regular_pick', 'reserved_slots', 'redraft_base_slots', 'offer_start', 'offer_count')
_ROSTERS = ('opening_baseline', 'redraft_base', 'cut_pool', 'cut_removed')


def _cards(items):
    if not isinstance(items, (list, tuple)) or any(not isinstance(item, str) or not item for item in items):
        raise ValueError('invalid card list')
    return tuple(items)


def _cursor(value, limit):
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= limit:
        raise ValueError('invalid saved draft cursor')
    return value


class DraftResumeStore:
    def __init__(self, path):
        self.path = Path(path)
        try:
            self._saved = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self._saved = None

    def save(self, tracker):
        report = tracker.game_log
        verified = tracker.verified_deck
        viewer_partial = not verified and bool(tracker.viewer_deck)
        deck = verified or tracker.viewer_deck
        if not report or report.phase not in _PHASES or not deck or tracker.phase == 'redraft_edit' and not tracker.cut_pool:
            return False
        document = {'version': 1, 'token': list(report.token), 'phase': report.phase, 'redraft_at': report.redraft_at,
                    'editing': tracker.phase == 'redraft_edit', 'deck': list(deck), 'ledger': list(report.picks),
                    'viewer_partial': viewer_partial,
                    'ledger_complete': Counter(deck) == Counter(tracker._verified()),
                    'hero': tracker.hero, 'offers': list(tracker.offers),
                    'log_selected': sorted(tracker._log_selected), 'log_checked': sorted(tracker._log_checked)}
        for field in _COUNTS:
            document[field] = getattr(tracker, '_' + field)
        for field in _ROSTERS:
            value = getattr(tracker, field if field.startswith('cut_') else '_' + field)
            document[field] = list(value) if value is not None else None
        if document == self._saved:
            return False
        pending = self.path.with_name(f'{self.path.name}.{os.getpid()}.tmp')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            pending.write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
            pending.replace(self.path)
        except OSError:
            return False
        self._saved = document
        return True

    def restore(self, tracker):
        saved, report = self._saved, tracker.game_log
        if (not isinstance(saved, dict) or saved.get('version') != 1 or not report or report.phase not in _PHASES
                or report.exact_source in {'arena_saved', 'redraft_saved'}):
            return False
        try:
            return self._bind(tracker, report, saved)
        except (KeyError, TypeError, ValueError):
            return False

    @staticmethod
    def _bind(tracker, report, saved):
        token = tuple(saved['token'])
        if len(token) != 3 or token[:2] != report.token[:2] or saved['redraft_at'] != report.redraft_at:
            return False
        deck, ledger = _cards(saved['deck']), _cards(saved['ledger'])
        if not 1 <= len(deck) <= 40 or tracker.complete and len(tracker.deck) >= len(deck):
            return False
        if saved.get('viewer_partial') is True:
            if saved['phase'] != 'ACTIVE_DRAFT_DECK' or len(deck) >= REDRAFT_TARGET:
                return False
            return tracker.observe_viewer({'deck_count': REDRAFT_TARGET, 'deck_count_source': 'viewer',
                                           'visible_deck': deck, 'hero': saved['hero']})
        if report.redraft_edit or saved['editing']:
            return DraftResumeStore._bind_cut(tracker, report, saved, deck, token)
        if not Counter(report.base or ()) <= Counter(deck):
            return False
        if report.phase == 'ACTIVE_DRAFT_DECK':
            if len(deck) != REDRAFT_TARGET:
                # At the closing transition the normal draft has exactly 30
                # cards. Recover the tail only when all intervening picks are
                # forced by that count and the raw journal prefix still agrees.
                tail = report.picks[len(ledger):]
                if (token != report.token or saved['phase'] != 'DRAFTING' or report.redraft_at is not None
                        or saved.get('ledger_complete') is not True
                        or report.picks[:len(ledger)] != ledger or len(deck) + len(tail) != REDRAFT_TARGET):
                    return False
                deck = (*deck, *tail)
            if saved['phase'] not in {'DRAFTING', 'ACTIVE_DRAFT_DECK'}:
                return False
            tracker.deck = list(deck)
            tracker.expected_count = tracker._confirmed_count = len(deck)
            return True
        if token != report.token or saved['phase'] != report.phase or report.picks[:len(ledger)] != ledger:
            return False
        if tracker.expected_count is not None and tracker.expected_count > len(deck):
            return False
        counts = {field: _cursor(saved[field], len(ledger) if field in ('first_regular_pick', 'offer_start') else 40)
                  for field in _COUNTS}
        rosters = {field: _cards(saved[field]) if saved[field] is not None else None
                   for field in ('opening_baseline', 'redraft_base')}
        selected, checked = (set(saved[field]) for field in ('log_selected', 'log_checked'))
        if not selected <= checked or any(type(index) is not int or not 0 <= index < len(ledger) for index in checked):
            return False
        offers = _cards(saved['offers'])
        if len(offers) not in (0, 3) or counts['offer_start'] is None:
            return False
        if rosters['opening_baseline'] is not None and not Counter(rosters['opening_baseline']) <= Counter(deck):
            return False
        for field, value in {**counts, **rosters}.items():
            setattr(tracker, '_' + field, value)
        tracker.deck = list(deck)
        tracker.expected_count = tracker._confirmed_count = len(deck)
        tracker._log_selected, tracker._log_checked = selected, checked
        tracker.offers = offers
        if not tracker.hero and isinstance(saved['hero'], str):
            tracker.hero = saved['hero']
        return True

    @staticmethod
    def _bind_cut(tracker, report, saved, deck, token):
        if not report.redraft_edit or not saved['editing'] or token != report.token or tracker.phase != 'redraft_edit':
            return False
        pool, removed = _cards(saved['cut_pool']), _cards(saved['cut_removed'])
        if not pool or not Counter(removed) <= Counter(pool) or Counter(pool) - Counter(removed) != Counter(deck):
            return False
        if tracker.cut_pool and Counter(tracker.cut_pool) != Counter(pool):
            return False
        tracker.cut_pool, tracker.cut_removed = pool, removed
        tracker.cut_source = 'log' if report.pre_redraft_base else 'visual'
        tracker.deck = list(deck)
        tracker.expected_count = tracker._confirmed_count = len(deck)
        return True
