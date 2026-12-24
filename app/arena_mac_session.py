"""Read-only game synchronization for macOS. Run this module away from the Tk thread."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import sqlite3

from arena_battle import ArenaBattleReader, make_battle_model
from arena_battle_catalog import complete_battle_catalog
from arena_battle_win import estimate_win
from arena_constructed import CONSTRUCTED_SCENES, ConstructedReader, pending_ranked_deck
from arena_deck_model import make_deck_model
from arena_deck_prediction import predict_deck
from arena_draft_resume import DraftResumeStore
from arena_draft_tracking import DraftTracker
from arena_history import CHINA
from arena_history_ingest import ingest_history
from arena_history_review import review_run
from arena_live import (
    CONSTRUCTED_MODES, LOBBY_SCENES, RankedDeckDisplay, archetype_for_sidebar,
    arena_battle_baseline, evaluate, hero_class, history_offer, history_pick, history_signature,
    log_hero, offer_deck_count, opening_badges, opening_rows, plan_battle_position,
    selection_mode, visible_battle,
)
from arena_log import ArenaLogReader
from arena_mulligan_history import MulliganHistory, ingest_mulligans
from arena_ranked_meta import RankedMeta
from arena_redraft import recommend_cuts
from arena_rules import build_rules
from arena_tactical_review import build_tactical_reviews


@dataclass
class LiveView:
    mode: str
    deck: dict
    ledger: dict | None
    battle: object
    position: dict | None
    estimate: dict | None
    initial_deck: tuple
    profession: str | None
    drafting: bool
    can_scan: bool
    scan_key: tuple
    added: tuple
    ids: tuple
    badges: tuple
    anchors: tuple
    hitboxes: tuple
    has_logs: bool
    scan_options: dict


def game_directory(path):
    """Accept an installation, its .app, its Logs folder, or a client session."""
    folder = Path(path).expanduser()
    if folder.name.startswith('Hearthstone_') and folder.parent.name.lower() == 'logs':
        folder = folder.parent
    if folder.name.lower() in ('logs', 'hearthstone.app'):
        folder = folder.parent
    return folder


def discover_directory(home, saved=None):
    if saved:
        return game_directory(saved)
    roots = (Path('/Applications/Hearthstone'), Path(home) / 'Applications/Hearthstone',
             Path(home) / 'Library/Application Support/Blizzard/Hearthstone')
    return next((p for p in roots if (p / 'Logs').is_dir()),
                next((p for p in roots if (p / 'Hearthstone.app').is_dir()), roots[0]))


def log_config_path(home):
    return Path(home) / 'Library/Preferences/Blizzard/Hearthstone/log.config'


def create_log_config(path):
    """Only called from a confirmed menu action. Never replace an existing config."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        for section in ('Power', 'Arena', 'Decks', 'LoadingScreen'):
            stream.write(f'[{section}]\nLogLevel=1\nFilePrinting=true\nConsolePrinting=false\nScreenshots=false\n\n')


class Session:
    """Own mutable log readers, reconcile both evidence sources and publish complete views."""

    def __init__(self, directory, home, snapshot, history=None):
        self.directory = directory
        self.snapshot = snapshot
        self.catalog = complete_battle_catalog(snapshot['cards'])
        self.cards = {card['id']: card for card in self.catalog}
        self.rules = build_rules(snapshot['cards'])
        self.log_reader = ArenaLogReader(directory, cards=self.catalog, opening=snapshot.get('opening'))
        self.battle_reader = ArenaBattleReader(directory)
        self.scene_reader = ConstructedReader(directory)
        self.tracker = DraftTracker(cards=snapshot['cards'])
        self.resume = DraftResumeStore(home / 'draft-resume.json')
        self.ranked = RankedDeckDisplay()
        self.meta = RankedMeta(self.catalog, cache_dir=home)
        self.history = history
        self.mulligan = MulliganHistory(home / 'mulligan-history.sqlite3')
        self.history_key = self.scan_key = self.offer = self.last_offer = self.last_pick = None
        self.deck_key = self.match = self.model_key = None
        self.baseline = ()
        self.deck_model = None

    def update_snapshot(self, snapshot):
        self.snapshot = snapshot
        self.catalog = complete_battle_catalog(snapshot['cards'])
        self.cards = {card['id']: card for card in self.catalog}
        self.rules = build_rules(snapshot['cards'])
        self.log_reader = ArenaLogReader(self.directory, cards=self.catalog, opening=snapshot.get('opening'))
        self.tracker.update_catalog(snapshot['cards'])
        self.history_key = self.model_key = self.deck_key = None

    def sync_history(self):
        if self.history is None:
            return False
        signature = history_signature(self.directory)
        if signature == self.history_key:
            return False
        if self.history_key is None:
            self.mulligan.merge(ingest_mulligans(self.directory))
        records = ingest_history(self.directory, self.catalog, days=14)
        changed = self.history.merge(records, reviewer=lambda row: review_run(
            row, self.catalog, self.snapshot['stats'], self.rules))
        from arena_stats_refresh import personal_totals
        self.snapshot['personal_stats'] = personal_totals(self.history.list_runs(90))
        self.model_key = None
        self.history_key = signature
        return changed

    def tactical_review(self, run_id, match_id):
        run = self.history.get_run(run_id) or {}
        pending = [m for m in run.get('matches', ()) if m.get('match_id') == match_id and m.get('outcome') == 'loss']
        if not pending:
            return None
        review = build_tactical_reviews(self.directory, pending, self.catalog).get(match_id)
        if review:
            self.history.merge([{'run_id': run_id, 'matches': [
                {'match_id': match_id, 'outcome': 'loss', 'tactical_review': review}]}])
        return review

    def _record_pick(self, report, added, profession):
        tracker = self.tracker
        if not report or not self.history or not (added or self.last_offer):
            return
        pick = history_pick(report, self.last_offer, added, tracker.deck, tracker.expected_count, tracker.phase,
                            datetime.now(CHINA).isoformat())
        if pick and pick['id'] != self.last_pick:
            self.history.merge([{'run_id': str(report.token[1]), 'class_name': profession,
                                 'hero_card': report.hero_card, 'status': 'active', 'picks': [pick]}])
            self.last_pick = pick['id']
            self.last_offer = None

    def _update_report(self, report):
        if self.tracker.game_log == report:
            return
        self.offer = None
        if report is None:
            self.tracker.reset()
            self.last_offer = None
            return
        self.tracker.observe_log(report)
        self.tracker.hero = log_hero(report) or self.tracker.hero
        try:
            self.resume.restore(self.tracker)
        except (ValueError, OSError):
            pass

    def _read_screen(self, detection, report):
        tracker = self.tracker
        self.offer = None
        if not detection:
            return
        if not detection.get('stage'):
            tracker.observe({**detection, 'hero': log_hero(report) or detection.get('hero')})
            if detection.get('ids') and not detection.get('partial'):
                tracker.note_offers(detection['ids'], confirm_transition=not (
                    detection.get('redraft') or report and report.redraft))
        if detection.get('ids') and tracker.phase != 'redraft_edit':
            self.offer = detection

    def _badges(self, mode, profession):
        detection = self.offer
        if not detection or not detection.get('anchors'):
            return ()
        tracker = self.tracker
        if detection.get('stage') in ('hero', 'legendary'):
            rows, comparison = opening_rows(detection, self.snapshot, self.rules, mode, profession)
            if detection['stage'] == 'legendary':
                groups = [r['package_ids'] for r in rows if r.get('match_kind') and r.get('package_ids')]
                tracker.note_opening_options(groups, ids=detection['ids'])
            return tuple(opening_badges(detection, rows, comparison))
        observed = dict(detection)
        if tracker.expected_count is not None:
            observed['deck'] = list(tracker.deck)
        scores = evaluate(observed, self.snapshot, self.rules, mode, profession)
        if scores:
            self.last_offer = history_offer(tracker.game_log, observed, scores, tracker.deck,
                                            offer_deck_count(observed, tracker.expected_count),
                                            datetime.now(CHINA).isoformat())
        return tuple(scores or ())

    def _draft_model(self, mode, profession, offers):
        tracker = self.tracker
        report = tracker.game_log
        key = (mode, profession, tuple(tracker.deck), tracker.expected_count, tracker.phase,
               tracker.complete, offers, report)
        if key == self.deck_key:
            return self.deck_model
        model = make_deck_model(self.snapshot['cards'], tracker.deck, self.rules, class_name=profession,
                                mode=mode, expected_count=tracker.expected_count, offers=offers)
        if tracker.phase == 'redraft_edit':
            if tracker.cut_count and tracker.deck:
                model['redraft'] = recommend_cuts(tracker.deck, self.snapshot['cards'], self.snapshot['stats'],
                                                  self.rules, class_name=profession, current_count=tracker.expected_count)
            else:
                text = '已选足 30 张，可以确认。' if tracker.cut_count == 0 else '等待确认本次移出的牌。'
                model['redraft'] = {'current_count': tracker.expected_count, 'target_count': 30,
                                     'recommendations': (), 'notes': [text]}
        elif (report and profession and report.phase in {'ACTIVE_DRAFT_DECK', 'IN_REWARDS'}
              and len(tracker.verified_deck) == 30):
            run_id = str(report.token[1])
            run = (self.history.get_run(run_id) if self.history else None) or {}
            model['prediction'] = predict_deck(tracker.verified_deck, self.snapshot, class_name=profession,
                                                mode=mode, run_id=run_id, rules=self.rules,
                                                wins=run.get('wins') or 0, losses=run.get('losses') or 0)
        self.deck_key, self.deck_model = key, model
        return model

    def _constructed_model(self, context, battle, mode):
        if battle and mode == 'ranked':
            saved, source = self.ranked.resolve(context, battle, self.cards)
        else:
            saved, source = pending_ranked_deck(context) if mode == 'ranked' else None, 'queue'
        deck = saved.cards if saved else ()
        key = mode, saved, source
        if self.deck_key != key:
            model = make_deck_model(self.catalog, deck, (), mode=mode, expected_count=len(deck) or None)
            model.update(mode=mode, deck_name=saved.name if saved else None,
                         deck_status=('verified' if source == 'queue' else 'partial') if saved else 'pending')
            self.deck_model, self.deck_key = model, key
        self.baseline = deck if source == 'queue' else ()
        return self.deck_model

    def poll(self, selected_mode='arena', *, scan=None, capture=False):
        """Poll on a single worker. Discard OCR replies from previous turns or sessions."""
        context = self.scene_reader.current(self.catalog)
        report = self.log_reader.current()
        self._update_report(report)
        tracker = self.tracker
        drafting = bool(report and report.drafting or tracker.phase == 'redraft_edit')
        battle = visible_battle(self.battle_reader.current(), context.scene, drafting, self.offer)
        can_scan = context.scene in (None, 'DRAFT') and not (battle and battle.active)
        scan_key = (context.session, context.scene, report)
        if not capture or not can_scan or scan_key != self.scan_key:
            self.offer = None
        if scan and capture and can_scan and scan_key == scan[0]:
            self._read_screen(scan[1], report)
        self.scan_key = scan_key
        key = (selected_mode, context, report, battle, self.offer, tuple(tracker.deck), tracker.expected_count,
               tracker.phase, tracker.hero, capture)
        if self.model_key == key:
            return None
        if not battle or self.match != battle.match_key:
            self.baseline = ()
            self.match = battle.match_key if battle else None
        profession = log_hero(report) or tracker.hero or (self.offer or {}).get('hero')
        mode = selection_mode(selected_mode, self.offer, report)
        if battle:
            mode = battle.mode
            profession = hero_class(battle.local_hero) or profession
        elif context.scene in CONSTRUCTED_SCENES:
            mode = 'ranked'
        elif context.scene == 'TAVERN_BRAWL':
            mode = 'brawl'
        if mode in CONSTRUCTED_MODES or battle:
            self.offer = None
        badges = self._badges(mode, profession)
        regular = self.offer and not self.offer.get('stage')
        ids = tuple(self.offer['ids']) if regular else ()
        added = tuple(tracker.drain_live_added())
        if mode in CONSTRUCTED_MODES:
            model = self._constructed_model(context, battle, mode)
        elif context.scene in LOBBY_SCENES:
            model = {'mode': 'arena', 'waiting_for_game': True}
        else:
            model = self._draft_model(mode, profession, tuple(card for card in ids if card))
            if battle:
                self.baseline = arena_battle_baseline(battle, tracker, self.baseline)
        ledger = make_battle_model(battle, self.catalog, starting_deck=self.baseline)
        if ledger and mode == 'ranked':
            inference = self.meta.infer(battle, class_name=hero_class(battle.opponent_hero))
            ledger['opponent_archetype'] = archetype_for_sidebar(inference, self.cards)
        position = None
        if battle:
            position = (battle.position if battle.active else
                        {'turn': battle.turn, 'finished': True, 'outcome': battle.outcome})
        estimate = (estimate_win(position, self.cards)
                    if position and not position.get('finished') and not position.get('mulligan') else None)
        try:
            self.resume.save(tracker)
            self._record_pick(report, added, profession)
            if battle and battle.active and mode not in CONSTRUCTED_MODES and battle.mulligan_record:
                self.mulligan.merge([battle.mulligan_record])
        except (OSError, ValueError, sqlite3.Error):
            pass
        self.model_key = key
        details = self.offer or {}
        options = dict(include_deck=True, redraft=bool(report and report.redraft),
                       redraft_edit=tracker.phase == 'redraft_edit', cut_pool=tuple(tracker.cut_pool),
                       known_count=tracker.expected_count, recover=bool(report and report.phase == 'ACTIVE_DRAFT_DECK'
                       and tracker.phase != 'redraft_edit' and len(tracker.verified_deck) != 30))
        return LiveView(mode, model, ledger, battle, position, estimate, self.baseline, profession,
                        drafting, can_scan, scan_key, added, ids, badges, tuple(details.get('anchors') or ()),
                        tuple(details.get('hitboxes') or ()), bool(report or battle or context.scene), options)

    def plan(self, view):
        position = view.position
        if not position or position.get('finished'):
            return None
        if (position.get('own_turn') and not position.get('decision_ready', True)
                and not position.get('choice') and not position.get('mulligan')):
            return None
        return plan_battle_position(position, self.cards, self.snapshot['stats'], mode=view.mode,
                                    class_name=view.profession, deck=view.initial_deck,
                                    mulligan_rates=self.mulligan.stats() if position.get('mulligan') else None)
