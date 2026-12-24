"""Reconcile visible game evidence with the user's most recent pick."""

from collections import Counter
from time import monotonic
from arena_log import REDRAFT_PICKS, REDRAFT_TARGET


MAX_DRAFT_CARDS = 40
OPENING_SIZE = 4


class DraftTracker:
    def __init__(self, *, cards=()):
        self.update_catalog(cards)
        self.confirmed_revision = 0
        self.reset()

    def update_catalog(self, cards):
        """Refresh printings without discarding verified picks or pending offers."""
        catalog = {card["id"]: card for card in cards}
        self._rarities = {identifier: card.get("rarity") for identifier, card in catalog.items()}
        self._printings = {}
        fields = ("name", "name_en", "cost", "type", "classes", "attack", "health", "text_en", "spell_school", "races")
        for identifier, card in catalog.items():
            original = identifier[5:]
            if not identifier.startswith("CORE_") or not card.get("name_en") or original not in catalog:
                continue
            if all(card.get(field) == catalog[original].get(field) for field in fields):
                self._printings[original] = self._printings[identifier] = (original, identifier)

    def reset(self):
        self.deck = []
        self.viewer_deck = ()
        self._visible_floor = ()
        self._rejected_partial = set()
        self.expected_count = None
        self._confirmed_count = None
        self.hero = None
        self.offers = ()
        self._offer_start = 0
        self._offer_count = None
        self._clicks = {}
        self.game_log = None
        self._log_selected = set()
        self._log_checked = set()
        self._opening_baseline = None
        self._first_regular_pick = None
        self._reserved_slots = None
        self._redraft_base_slots = None
        self._redraft_base = None
        self.phase = None
        self.cut_source = None
        self.cut_pool = ()
        self.cut_removed = ()
        self._opening_anchors = set()
        self._opening_options = {}
        self._opening_click = None
        self._live_added = []

    def drain_live_added(self):
        cards = tuple(self._live_added)
        self._live_added.clear()
        return cards

    def _emit_live(self, cards):
        if cards:
            self._live_added.extend(cards)
            self.confirmed_revision += 1

    def _emit_one_added(self, before, lower_count):
        added = Counter(self.deck) - before
        if lower_count is not None and self.expected_count == lower_count + 1 and added.total() == 1:
            self._emit_live(tuple(added.elements()))

    def _emit_visible_added(self, before, observed):
        added = (Counter(self.deck) - before) & (observed - before)
        self._emit_live(tuple(added.elements()))

    def _card_key(self, identifier):
        return self._printings[identifier][0] if identifier in self._printings else identifier

    def _observed_roster(self, cards, *, known=None):
        observed = Counter(cards)
        equivalent = {self._printings[identifier] for identifier in observed if identifier in self._printings}
        if not equivalent:
            return observed
        if known is None:
            known = Counter(self.deck)
        report = self.game_log
        logged = set((report.base or ()) + report.picks) if report else set()
        for versions in equivalent:
            current = {identifier: observed.pop(identifier, 0) for identifier in versions}
            remaining = sum(current.values())
            for identifier in versions:
                kept = min(known[identifier], remaining)
                if kept:
                    observed[identifier] = kept
                    remaining -= kept
            supported = logged.intersection(versions)
            if remaining:
                preferred = next(iter(supported)) if len(supported) == 1 else max(versions, key=current.get)
                observed[preferred] += remaining
        return observed

    @property
    def log_confirmed(self):
        return len(self._log_selected)

    @property
    def complete(self):
        return bool(self.deck) and self.expected_count == len(self.deck) == self._confirmed_count

    @property
    def verified_deck(self):
        return tuple(self.deck) if self.complete else ()

    @property
    def cut_count(self):
        return (max(0, self.expected_count - REDRAFT_TARGET)
                if self.phase == 'redraft_edit' and self.expected_count is not None else None)

    @property
    def cut_complete(self):
        return self.phase == 'redraft_edit' and self.expected_count == len(self.deck)

    def _unresolved(self):
        return [(index, card) for index, card in enumerate(self.game_log.picks)
                if index not in self._log_checked and index >= (self._first_regular_pick or 0)]

    def _verified(self):
        report = self.game_log
        if report and report.phase == 'ACTIVE_DRAFT_DECK' and report.exact_base is not None:
            return list(report.exact_base)
        if not report or report.base is None:
            return []
        base = self._opening_baseline if self._opening_baseline is not None else (report.exact_base or report.base)
        return [*base, *(report.picks[index] for index in sorted(self._log_selected))]

    def _can_match_picks(self):
        return len(self.game_log.exact_base or self.game_log.base or ()) >= OPENING_SIZE or self._first_regular_pick is not None

    @property
    def pending_cards(self):
        report = self.game_log
        if report is None or not report.drafting or report.base is None:
            return ()
        if not self._can_match_picks():
            return ()
        visible = Counter(self.deck) - Counter(self._verified())
        pending = []
        for _, card in self._unresolved():
            if visible[card]:
                visible[card] -= 1
            else:
                pending.append(card)
        return tuple(pending)

    def observe_log(self, report):
        if report is None or report == self.game_log:
            return
        previous = self.game_log
        if report.redraft_edit:
            if previous and previous.token[1] != report.token[1]:
                self.reset()
                previous = None
            same_cycle = (previous is not None and previous.token[:2] == report.token[:2]
                          and previous.redraft_at == report.redraft_at)
            already_editing = self.phase == 'redraft_edit'
            recovered_pool = (not self.cut_pool and report.pre_redraft_base
                              and len(report.redraft_picks) == REDRAFT_PICKS)
            needs_initial_pool = not already_editing or not same_cycle or not previous.redraft_edit or recovered_pool
            if needs_initial_pool:
                current = {'redraft_edit': True, 'deck_count': self.expected_count,
                           'visible_deck': tuple(self.deck)}
                if self.cut_complete:
                    current['deck'] = tuple(self.deck)
                self._begin_cut(report, previous if same_cycle else None)
            self.game_log = report
            if needs_initial_pool and already_editing and (same_cycle or previous is None):
                self._observe_cut(current)
            return
        if report.exact_source == 'redraft_saved' and report.exact_base is not None:
            hero = self.hero if previous and previous.token[1] == report.token[1] else None
            self.reset()
            self.hero, self.game_log = hero, report
            self.deck = list(report.exact_base)
            self.expected_count = self._confirmed_count = len(self.deck)
            return
        if self.phase == 'redraft_edit':
            old_run = previous is not None and previous.token[1] != report.token[1]
            if (not old_run and report.phase == 'ACTIVE_DRAFT_DECK'
                    and report.exact_source != 'redraft_saved'):
                self.game_log = report
                return
            self.phase = self.cut_source = None
            self.cut_pool = self.cut_removed = ()
        new_block = previous is None or report.token != previous.token
        before = Counter(self.deck)
        prior_exact = (tuple(self.deck) if self.expected_count == len(self.deck)
                       and REDRAFT_TARGET <= len(self.deck) <= MAX_DRAFT_CARDS - REDRAFT_PICKS else None)
        transition = previous is not None and previous.redraft != report.redraft
        if previous and new_block:
            same_run = report.token[1] == previous.token[1]
            baseline = Counter(report.exact_base or report.base or ())
            combined = baseline | before
            missing_opening_member = (not previous.redraft and not report.redraft and self.expected_count is not None
                                      and set(before) <= set(baseline) and combined.total() <= self.expected_count)
            compatible = (same_run and bool(baseline) and (baseline <= before or missing_opening_member) and
                          not (previous.redraft and not report.redraft) and
                          (report.exact_base is None or baseline == before))
            expected = self.expected_count if compatible else None
            confirmed_count = self._confirmed_count if compatible else None
            visible_floor = self._visible_floor if compatible else ()
            rejected_partial = self._rejected_partial if compatible else set()
            hero = self.hero if same_run else None
            self.reset()
            self.expected_count, self.hero = expected, hero
            self._confirmed_count = confirmed_count
            self._visible_floor = visible_floor
            self._rejected_partial = rejected_partial
            if compatible:
                self.deck = list(combined.elements())
        self.game_log = report
        self.phase = 'redraft_drafting' if report.redraft else 'drafting' if report.drafting else None
        if report.base is not None and (new_block or report.exact_base != getattr(previous, 'exact_base', None)):
            baseline = Counter(report.exact_base or report.base)
            observed = Counter(self.deck)
            # Preserve a compatible HUD snapshot when the watcher gets the log late.
            if not baseline <= observed or (report.exact_base is not None and not report.drafting):
                self.deck = self._verified()
            if report.drafting and observed.total() > baseline.total() and baseline <= observed and previous is not None:
                self._opening_baseline = tuple(self.deck)
                self._reserved_slots = max(self.expected_count or 0, len(self.deck))
            if self.expected_count is None or self.expected_count < len(self.deck):
                self.expected_count = len(self.deck)
            if report.exact_base is not None and not report.drafting:
                self.expected_count = self._confirmed_count = len(self.deck)
            if report.redraft:
                if report.exact_base is not None:
                    self._redraft_base_slots = len(report.exact_base)
                    self._redraft_base = report.exact_base
                elif self._reserved_slots is not None and previous and not previous.redraft:
                    self._redraft_base_slots = self._reserved_slots
                if (self._redraft_base is None and previous and not previous.redraft
                        and previous.token[1] == report.token[1] and prior_exact
                        and Counter(report.base) <= Counter(prior_exact)):
                    self._redraft_base = prior_exact
                    self._redraft_base_slots = len(prior_exact)
        if report.phase == 'ACTIVE_DRAFT_DECK' and report.exact_base is None:
            self.expected_count = max(self.expected_count or 0, REDRAFT_TARGET)
        self._bind_logged_opening()
        visual_checkpoint = (self._visible_floor if self.phase == 'drafting' and self.complete
                             and len(self._visible_floor) == self.expected_count else None)
        self._reconcile_log(visual_checkpoint)
        if not new_block and not transition and len(report.picks) > len(previous.picks) and self.offers:
            added = Counter(self.deck) - before
            if added.total() == 1 and self._card_key(next(iter(added))) in {self._card_key(card) for card in self.offers}:
                self._emit_one_added(before, self._offer_count)

    def _begin_cut(self, report=None, previous=None):
        previous_deck = Counter(self.deck)
        starting = None
        self.cut_pool = ()
        if report is not None:
            starting = report.pre_redraft_base or (self._redraft_base if previous else None)
        if starting and REDRAFT_TARGET <= len(starting) <= MAX_DRAFT_CARDS - REDRAFT_PICKS:
            target = len(starting) + REDRAFT_PICKS
            choices = report.redraft_picks
            if len(choices) == REDRAFT_PICKS:
                self.cut_pool = (*starting, *choices)
            elif (previous and previous.redraft and self.offers and self._offer_count == target - 1
                  and self._offer_start >= REDRAFT_PICKS - 1 and self.expected_count == len(self.deck) == target - 1):
                final_choices = set(previous.picks[self._offer_start:]) | set(report.picks[self._offer_start:])
                if len(final_choices) == 1 and final_choices <= set(self.offers):
                    self.cut_pool = (*self.deck, next(iter(final_choices)))
            self.expected_count = target
            self.cut_source = 'log' if self.cut_pool else 'partial'
            self.deck = list(self.cut_pool or (previous_deck | Counter(starting)).elements())
        else:
            # The summarized Arena baseline can omit duplicate copies.
            self.expected_count = None
            self.cut_source = 'partial'
            baseline = previous_deck if report is None else previous_deck | Counter(report.base or ())
            self.deck = list(baseline.elements())
            if report is not None and len(report.redraft_picks) == REDRAFT_PICKS:
                settled_floor = Counter(report.base or ()) + Counter(report.redraft_picks)
                self.deck = list((Counter(self.deck) | settled_floor).elements())
        self.phase = 'redraft_edit'
        self._confirmed_count = None
        self.cut_removed = ()
        self.offers, self._offer_count = (), None
        self._clicks.clear()

    def _observe_cut(self, report):
        logged = self.game_log
        if logged and logged.exact_source == 'redraft_saved':
            return
        if self.phase != 'redraft_edit':
            self._begin_cut(logged if logged and logged.redraft_edit else None)
        self.hero = report.get('hero') or self.hero
        pool = Counter(self.cut_pool)
        removed = report.get('removed_deck')
        excluded = Counter(removed) if removed is not None else None
        verified_exclusion = excluded is not None and bool(pool) and excluded <= pool
        expected = report.get('deck_count')
        if expected is None and verified_exclusion:
            expected = pool.total() - excluded.total()
        if type(expected) is not int or not 0 <= expected <= MAX_DRAFT_CARDS:
            return
        previous = self.expected_count
        if pool and expected > pool.total():
            return
        complete = report.get('deck')
        if verified_exclusion and pool.total() - excluded.total() == expected:
            complete = tuple((pool - excluded).elements())
        if pool and expected == pool.total():
            complete = self.cut_pool
        self.expected_count = expected
        if complete is not None and len(complete) == expected and (not pool or Counter(complete) <= pool):
            self.deck = list(complete)
            if not pool and expected >= REDRAFT_TARGET + REDRAFT_PICKS:
                self.cut_pool = tuple(complete)
                pool = Counter(complete)
            self.cut_removed = tuple((pool - Counter(complete)).elements())
            self.cut_source = 'visual'
            return
        visible = Counter(report.get('visible_deck') or ())
        if visible.total() > expected or pool and not visible <= pool:
            visible.clear()
        known = Counter(self.deck)
        if previous == expected and visible <= known:
            return
        # Consecutive crops of the same edit can reveal different portions of
        # the scrollable list. A count change invalidates the earlier crop.
        if previous == expected and (known | visible).total() <= expected:
            visible |= known
        if pool:
            missing = pool.total() - expected
            certain = Counter({card: count - missing for card, count in pool.items() if count > missing})
            visible |= certain
            if visible.total() > expected:
                visible = certain
        self.deck = list(visible.elements())
        self.cut_removed = tuple((pool - visible).elements()) if self.cut_complete else ()
        self.cut_source = 'visual' if self.cut_complete else 'partial'

    def _reconcile_log(self, exact_deck=None):
        report = self.game_log
        if not report or report.base is None or self.expected_count is None or not self._can_match_picks():
            return
        verified = Counter(self._verified())
        verified_slots = max(verified.total(), (self._reserved_slots or 0) + len(self._log_selected))
        needed = self.expected_count - verified_slots
        unresolved = self._unresolved()
        if not 0 < needed <= len(unresolved):
            return
        possible = Counter(card for _, card in unresolved)
        observed = self._observed_roster(self.deck if exact_deck is None else exact_deck, known=verified)
        required = observed - verified
        if not required <= possible or required.total() > needed:
            return
        if exact_deck is not None and not verified <= observed:
            return
        # Even with extra candidates, some card counts can be forced by the HUD
        # total. If every possible completion agrees on a count, show those copies.
        optional = possible - required
        free_slots = needed - required.total()
        extras = optional.total() - free_slots
        certain = required + Counter({card: count - extras for card, count in optional.items() if count > extras})
        if not Counter(self._visible_floor) <= (verified + certain):
            return
        if certain.total() < needed:
            self.deck = list((verified + certain).elements())
            return
        keep = certain.copy()
        selected = set()
        # An exact row can correspond to a double-clicked log entry. Advance
        # through the newest matching event without creating another copy.
        matching = reversed(unresolved) if exact_deck is not None else unresolved
        for index, card in matching:
            if keep[card]:
                keep[card] -= 1
                selected.add(index)
        self._log_selected.update(selected)
        self._log_checked.update(selected)
        if exact_deck is not None:
            # Only a complete contemporaneous view can rule out skipped
            # events. A partial sidebar may show newer cards above old rows.
            self._log_checked.update(index for index, _ in unresolved if index < max(selected))
        self.deck = self._verified()

    def _reconcile_visible_deck(self, observed):
        # Full, exact rows may disprove a tentative choice inferred from the
        # HUD and a raw click. A known screenshot copy remains authoritative.
        if self._opening_baseline is not None:
            self._opening_baseline = tuple((Counter(self._opening_baseline) & observed).elements())
        if self._reserved_slots is not None:
            self._reserved_slots = min(self._reserved_slots, observed.total())
        opening = Counter(self._opening_baseline or self.game_log.base or ())
        available = observed - opening
        for index in sorted(self._log_selected):
            card = self.game_log.picks[index]
            if available[card]:
                available[card] -= 1
            else:
                self._log_selected.remove(index)
        self._enrich_opening_from_visible(observed)
        self._reconcile_log(observed.elements())

    def note_opening_options(self, groups, *, ids=()):
        for identifier in ids:
            if isinstance(identifier, str) and identifier:
                self._opening_anchors.add(identifier)
        for group in groups:
            cards = tuple(group)
            if len(cards) != OPENING_SIZE or any(not isinstance(card, str) or not card for card in cards):
                continue
            anchor = cards[0]
            if ids and anchor not in ids:
                continue
            if anchor in self._opening_options and Counter(self._opening_options[anchor]) != Counter(cards):
                # Conflicting package observations disable that anchor's inferred members.
                self._opening_options[anchor] = ()
                continue
            self._opening_anchors.add(anchor)
            self._opening_options[anchor] = cards

    def note_opening_click(self, card_id):
        if card_id in self._opening_anchors:
            self._opening_click = card_id

    def _logged_opening(self):
        report = self.game_log
        if (not report or not report.drafting or report.redraft or report.base or
                report.started_at is None or not report.hero_card):
            return None
        previews = []
        for index, identifier in enumerate(report.picks):
            rarity = self._rarities.get(identifier)
            if rarity == "LEGENDARY":
                previews.append(identifier)
                if len(set(previews)) > 3:
                    break
            elif rarity in {"FREE", "COMMON", "RARE", "EPIC"} and previews:
                # Only the initial three choices are package anchors. A known
                # regular offer proves the last package click advanced the draft.
                return index, previews[-1]
            else:
                break
        return None

    def _bind_logged_opening(self):
        # Also repair the empty placeholder created when the counter arrived
        # before independently reading the opening package.
        if self._first_regular_pick is not None and (self._opening_baseline or self._log_selected):
            return
        opening = self._logged_opening()
        if not opening:
            return
        boundary, anchor = opening
        observed = Counter(self.deck)
        if len(self.deck) == self._confirmed_count == OPENING_SIZE and anchor not in observed:
            return
        observed[anchor] = max(1, observed[anchor])
        self.deck = list(observed.elements())
        self._opening_baseline = (anchor,)
        self._first_regular_pick = boundary
        self._reserved_slots = OPENING_SIZE
        self.expected_count = max(self.expected_count or 0, OPENING_SIZE, len(self.deck))
        self._enrich_opening_from_visible(observed)

    def _enrich_opening_from_visible(self, observed):
        if (not self._opening_baseline or self._reserved_slots != OPENING_SIZE
                or len(self._opening_baseline) >= OPENING_SIZE or self._log_selected):
            return
        possible_regular = Counter(self.game_log.picks[self._first_regular_pick:])
        opening = observed - possible_regular
        if Counter(self._opening_baseline) <= opening and opening.total() <= OPENING_SIZE:
            self._opening_baseline = tuple(opening.elements())

    def _opening_boundary(self, cards, expected):
        picks = self.game_log.picks
        if evidence := self._logged_opening():
            return evidence[0]
        if self._opening_anchors and expected == OPENING_SIZE:
            return next((index for index, card in enumerate(picks) if card not in self._opening_anchors), len(picks))
        if len(cards) == expected == OPENING_SIZE:
            indexes = [index for index, card in enumerate(picks) if card in cards]
            return max(indexes, default=len(picks) - 1) + 1
        return len(picks)

    def _opening_checkpoint(self, expected, cards):
        report = self.game_log
        if not report or not report.drafting or report.redraft or len(report.base or ()) >= OPENING_SIZE:
            return
        if self._first_regular_pick is not None or expected < OPENING_SIZE:
            return
        before = Counter(self.deck)
        observed = Counter(cards)
        boundary = self._opening_boundary(cards, expected)
        if expected == OPENING_SIZE and len(cards) < OPENING_SIZE and self._opening_options:
            previews = [card for card in report.picks[:boundary] if card in self._opening_anchors]
            latest_anchor = previews[-1] if previews else None
            compatible = [group for group in self._opening_options.values() if group and observed <= Counter(group)]
            if len(compatible) == 1:
                match = compatible[0]
                options_complete = all(self._opening_options.get(anchor) for anchor in self._opening_anchors)
                has_visual = bool(observed) and (options_complete or latest_anchor == match[0])
                has_agreement = latest_anchor == match[0] and self._opening_click == match[0]
                if has_visual or has_agreement:
                    cards = list(match)
        self._first_regular_pick = boundary
        self._opening_baseline = tuple(cards)
        self._reserved_slots = expected
        self.deck = list(cards)
        self.expected_count = expected
        if expected == OPENING_SIZE and len(cards) == OPENING_SIZE and self._opening_anchors:
            self._emit_live(tuple((Counter(self.deck) - before).elements()))

    def _confirm_previous_offer(self, ids, confirm_transition):
        report = self.game_log
        if not report or not report.drafting or not self.offers or self._offer_count is None or not self._can_match_picks():
            return
        counted = self._confirmed_count == self._offer_count + 1
        near_offer = self.expected_count in (self._offer_count, self._offer_count + 1)
        if not counted and (not confirm_transition or not near_offer or report.redraft):
            return
        if not OPENING_SIZE <= self._offer_count < MAX_DRAFT_CARDS:
            return
        if any(index >= self._offer_start for index in self._log_selected):
            return
        unresolved = [(index, card) for index, card in self._unresolved() if index >= self._offer_start]
        previous_offer = {self._card_key(card) for card in self.offers}
        current_offer = {self._card_key(card) for card in ids}
        segment = [(index, card) for index, card in unresolved if self._card_key(card) in previous_offer]
        candidate_ids = {self._card_key(card) for _, card in segment}
        if len(candidate_ids) != 1 or not segment:
            return
        if candidate_ids <= current_offer and any(index > segment[-1][0] and self._card_key(card) in current_offer
                                                  for index, card in unresolved):
            # A new choice already has clicks for the same ID, so the gap cannot
            # be assigned to exactly one offer.
            return
        self._log_selected.add(segment[-1][0])
        self._log_checked.update(index for index, _ in segment)
        self.expected_count = max(self.expected_count or 0, self._offer_count + 1)
        if self._confirmed_count == self._offer_count:
            self._confirmed_count = self.expected_count
        before = Counter(self.deck)
        verified = Counter(self._verified())
        observed = verified | self._observed_roster(before.elements(), known=verified)
        self.deck = list((observed if observed.total() <= self.expected_count else verified).elements())
        self._clicks.clear()
        self._emit_one_added(before, self._offer_count)

    def note_offers(self, ids, *, confirm_transition=False):
        if (len(ids) != 3 or self.offers and
                Counter(map(self._card_key, ids)) == Counter(map(self._card_key, self.offers))):
            return
        report = self.game_log
        if report and report.drafting and not report.redraft and not self._can_match_picks():
            opening = self.expected_count
            if confirm_transition and self._opening_anchors and not set(ids) <= self._opening_anchors:
                opening = max(opening or 0, OPENING_SIZE)
            if opening is not None and opening >= OPENING_SIZE:
                self._opening_checkpoint(opening, self.deck)
        self._confirm_previous_offer(ids, confirm_transition)
        self.offers = tuple(ids)
        self._offer_start = len(report.picks) if report else 0
        self._offer_count = self.expected_count

    def note_click(self, card_id, now=None):
        if card_id in self.offers and self.expected_count is not None:
            self._clicks[card_id] = monotonic() if now is None else now

    def _observe_visible(self, report):
        """Add exact visible rows without treating a clipped count as a total."""
        logged = self.game_log
        if logged and (not logged.drafting or logged.redraft):
            return
        hero = report.get('hero')
        if hero and self.hero and self.hero != hero:
            if logged:
                return
            self.reset()
        before = Counter(self.deck)
        observed = self._observed_roster(report.get('visible_deck') or ())
        for identifier in self._rejected_partial.intersection(observed):
            observed[identifier] = min(observed[identifier], before[identifier])
        observed = +observed
        combined = before | observed
        if not observed or combined.total() > MAX_DRAFT_CARDS:
            return
        self.hero = hero or self.hero
        self.deck = list(combined.elements())
        self.expected_count = max(self.expected_count or 0, len(self.deck))
        if not logged:
            return
        self._bind_logged_opening()
        self._enrich_opening_from_visible(combined)
        self._reconcile_log()
        self._emit_visible_added(before, observed)

    def observe_viewer(self, report):
        """Merge exact rows from the finalized deck viewer of the active run."""
        logged = self.game_log
        hero = report.get('hero')
        if (not logged or logged.phase != 'ACTIVE_DRAFT_DECK' or logged.redraft_edit
                or self.phase == 'redraft_edit' or self.complete or report.get('deck_count') != REDRAFT_TARGET
                or report.get('deck_count_source') != 'viewer' or hero and self.hero and hero != self.hero):
            return False
        visible = self._observed_roster(report.get('visible_deck') or ())
        if not visible or visible.total() > REDRAFT_TARGET:
            return False
        if visible.total() == REDRAFT_TARGET and self._observed_roster(report.get('deck') or ()) != visible:
            return False
        evidence = Counter(self.viewer_deck) | visible
        combined = Counter(self.deck) | visible
        if combined.total() > REDRAFT_TARGET or evidence.total() > REDRAFT_TARGET:
            if visible.total() != REDRAFT_TARGET:
                return False
            # A complete in-game view can resolve a stale partial OCR row.
            evidence = combined = visible
        self.viewer_deck = tuple(evidence.elements())
        self.deck = list(combined.elements())
        self.hero = hero or self.hero
        self.expected_count = REDRAFT_TARGET
        supported = evidence | Counter(self._verified())
        self._confirmed_count = REDRAFT_TARGET if supported == combined and len(self.deck) == REDRAFT_TARGET else None
        return True

    def observe(self, report, now=None):
        if report.get('deck_count_source') == 'viewer':
            self.observe_viewer(report)
            return
        logged = self.game_log
        if (logged and not logged.drafting and not logged.redraft_edit
                and logged.exact_source in {'arena_saved', 'redraft_saved'} and logged.exact_base is not None):
            # An exact same-run save also disambiguates stale rendered cut or HUD rows.
            return
        if report.get('redraft_edit'):
            self._observe_cut(report)
            if self.cut_complete and self.cut_pool:
                self._confirmed_count = self.expected_count
            return
        if self.phase == 'redraft_edit':
            return
        if report.get('deck_count_source') == 'visible':
            self._observe_visible(report)
            return
        expected = report.get('deck_count')
        if ((type(expected) is not int or report.get('deck_count_source') == 'context')
                and logged and logged.redraft and self._redraft_base_slots is not None
                and report.get('redraft_total') == 5 and type(report.get('redraft_index')) is int
                and 1 <= report['redraft_index'] <= 5):
            expected = self._redraft_base_slots + report['redraft_index'] - 1
        if type(expected) is not int or not 0 <= expected <= MAX_DRAFT_CARDS:
            return
        hero = report.get('hero')
        complete = report.get('deck')
        exact_rows = self._observed_roster(complete) if complete is not None and len(complete) == expected else None
        live_draft = bool(logged and logged.drafting and not logged.redraft)
        wrong_hero = bool(hero and self.hero and hero != self.hero)
        older_count = self.expected_count is not None and expected < self.expected_count
        if logged and logged.drafting:
            if wrong_hero:
                return
            if live_draft and exact_rows is not None:
                floor = Counter(self._visible_floor) | Counter(logged.exact_base or logged.base or ())
                if expected < (self._confirmed_count or 0) or not floor <= exact_rows:
                    return
            elif older_count or expected < len(self._verified()):
                return
        elif older_count or wrong_hero:
            self.reset()
        self.hero = hero or self.hero
        previous = self.expected_count
        before = Counter(self.deck)
        self.expected_count = expected
        if report.get('deck_count_source') != 'context' or exact_rows is not None:
            self._confirmed_count = expected
        if exact_rows is not None:
            self.deck = list(exact_rows.elements()) if self._printings else list(complete)
            revision = self.confirmed_revision
            if logged and not self._can_match_picks() and expected == 4:
                self._opening_checkpoint(expected, self.deck.copy())
            elif self._opening_baseline is not None and expected == self._reserved_slots and not self._log_selected:
                self._opening_baseline = tuple(self.deck)
            if live_draft:
                self._rejected_partial.difference_update(exact_rows - Counter(self._visible_floor))
                self._rejected_partial.update(before - exact_rows)
                self._visible_floor = tuple(exact_rows.elements())
                if self._offer_count is not None and self._offer_count > expected:
                    self._offer_count = expected
                self._reconcile_visible_deck(exact_rows)
                if revision == self.confirmed_revision:
                    self._emit_visible_added(before, exact_rows)
            else:
                self._reconcile_log(self.deck)
                self._emit_one_added(before, previous)
            if previous != expected:
                self._clicks.clear()
            return

        observed = self._observed_roster(report.get('visible_deck') or ())
        known = Counter(self.deck)
        if observed.total() > expected:
            observed.clear()
        newly_visible = observed - known
        if (known | observed).total() <= expected:
            known |= observed
        if previous is not None and expected == previous + 1 and known.total() < expected:
            observed_moment = monotonic() if now is None else now
            recent = [card_id for card_id, stamp in self._clicks.items() if 0 <= observed_moment - stamp <= 14]
            if len(recent) == 1:
                picked = recent[0]
                # A visible additional copy already accounts for this click.
                if not newly_visible:
                    known[picked] += 1
        self.deck = list(known.elements())
        if logged and not self._can_match_picks() and expected == OPENING_SIZE and self._opening_anchors:
            self._opening_checkpoint(expected, self.deck)
        elif self._opening_baseline is not None and expected == self._reserved_slots and not self._log_selected:
            self._opening_baseline = tuple(self.deck)
        self._reconcile_log()
        self._emit_one_added(before, previous)
        if previous != expected:
            self._clicks.clear()
