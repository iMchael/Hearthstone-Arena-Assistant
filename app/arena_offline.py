"""Indexed name lookup over the card catalog bundled with the assistant."""

from bisect import bisect_left
from collections import Counter, defaultdict
import ctypes
from difflib import SequenceMatcher
from functools import lru_cache
from math import ceil
import os
import unicodedata

from arena_pool_update import offer_allowed


POOL_STATUSES = frozenset({"rotation_candidate", "tier_listed", "observed"})
EXCLUDED_STATUSES = frozenset({"removed", "excluded"})
FUZZY_FLOOR = .70
IDENTITY_FIELDS = ("name", "name_en", "type", "cost", "attack", "health", "durability", "text_en", "spell_school")


@lru_cache(maxsize=32768)
def normalize_name(value):
    """Normalize card names and Chinese Windows OCR punctuation or spacing."""
    if os.name == "nt" and any("\u3400" <= char <= "\u9fff" for char in value):
        converted = ctypes.create_unicode_buffer(len(value) + 1)
        result = ctypes.windll.kernel32.LCMapStringEx(
            "zh-CN", 0x02000000, value, -1, converted, len(converted), None, None, 0,
        )
        if result:
            value = converted.value
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


def _class_key(value):
    return str(value or "").upper().replace(" ", "").replace("_", "")


class OfflineCardIndex:
    """Build exact, prefix and character postings once for one card snapshot."""

    def __init__(self, cards, *, normalizer=normalize_name):
        self._normalize = normalizer
        self.cards = {card["id"]: card for card in cards}
        self._classes = {
            card_id: frozenset(map(_class_key, card.get("classes") or ()))
            for card_id, card in self.cards.items()
        }
        names = defaultdict(set)
        for card_id, card in self.cards.items():
            aliases = card.get("aliases") or ()
            if isinstance(aliases, str):
                aliases = (aliases,)
            for value in (card.get("name"), card.get("name_en"), *aliases):
                if isinstance(value, str) and (key := normalizer(value)):
                    names[key].add(card_id)
        self._by_name = {name: tuple(sorted(ids)) for name, ids in names.items()}
        self._names = tuple(sorted(self._by_name))

        postings = defaultdict(list)
        pairs = defaultdict(list)
        for name in self._names:
            for char, count in Counter(name).items():
                postings[len(name), char].append((name, count))
            for pair, count in Counter(zip(name, name[1:])).items():
                pairs[len(name), pair].append((name, count))
        self._postings = {key: tuple(values) for key, values in postings.items()}
        self._pairs = {key: tuple(values) for key, values in pairs.items()}

    def _eligible(self, card_id, hero, cost, pool_only):
        card = self.cards[card_id]
        status = card.get("pool_status")
        if status in EXCLUDED_STATUSES or (pool_only and (status not in POOL_STATUSES or not offer_allowed(card, hero))):
            return False
        classes = self._classes[card_id]
        return (not hero or not classes or "NEUTRAL" in classes or hero in classes) and (
            cost is None or cost == card.get("cost")
        )

    def _eligible_ids(self, name, hero, cost, pool_only):
        return [card_id for card_id in self._by_name[name] if self._eligible(card_id, hero, cost, pool_only)]

    def _lookup_variants(self, variants):
        sightings = defaultdict(set)
        for group_index, group in enumerate(variants):
            values = (group,) if isinstance(group, str) else group
            for value in values:
                if isinstance(value, str) and (key := self._normalize(value)):
                    sightings[key].add(group_index)
        return sightings

    def _shortlist(self, observed):
        # A sufficient alignment shares enough characters. It must also share
        # adjacent pairs if the unmatched characters cannot separate every
        # matching run. Either bound safely screens out impossible candidates.
        characters = Counter(observed)
        pairs = Counter(zip(observed, observed[1:]))
        length = len(observed)
        shortlisted = []
        for size in range(max(1, length - 2), length + 3):
            shared_characters = ceil(FUZZY_FLOOR * (length + size) / 2)
            shared_pairs = 3 * shared_characters - length - size - 1
            parts, postings, minimum = (
                (pairs, self._pairs, shared_pairs) if shared_pairs > 0
                else (characters, self._postings, shared_characters)
            )
            overlap = Counter()
            for part, count in parts.items():
                for name, copies in postings.get((size, part), ()):
                    overlap[name] += min(count, copies)
            shortlisted.extend(name for name, shared in overlap.items() if shared >= minimum)
        return shortlisted

    def _ranking(self, variants, class_name, cost, pool_only, min_fuzzy_length):
        hero = _class_key(class_name)
        sightings = self._lookup_variants(variants)
        exact = defaultdict(dict)
        for name, groups in sightings.items():
            if name in self._by_name:
                for card_id in self._eligible_ids(name, hero, cost, pool_only):
                    exact[card_id].update((group, 1.0) for group in groups)
        if exact:
            return self._rows(exact, "exact")

        fuzzy = defaultdict(dict)
        for observed, groups in sightings.items():
            if not min_fuzzy_length <= len(observed) <= 35:
                continue
            for name in self._shortlist(observed):
                ids = self._eligible_ids(name, hero, cost, pool_only)
                if not ids:
                    continue
                score = SequenceMatcher(None, observed, name, autojunk=False).ratio()
                if score >= FUZZY_FLOOR:
                    for card_id in ids:
                        for group in groups:
                            fuzzy[card_id][group] = max(score, fuzzy[card_id].get(group, 0.0))
        return self._rows(fuzzy, "fuzzy")

    def _rows(self, matches, kind):
        rows = []
        for card_id, evidence in matches.items():
            rows.append({
                "id": card_id, "card": self.cards[card_id], "score": max(evidence.values()),
                "match": kind, "support": len(evidence), "group_scores": tuple(sorted(evidence.values(), reverse=True)),
            })
        return sorted(rows, key=lambda row: (-row["score"], -row["support"], row["id"]))

    @staticmethod
    def _identity(row):
        card = row["card"]
        # Unknown definitions cannot safely collapse to the same printing.
        if not card.get("type") or not (card.get("text_en") or card.get("attack") is not None):
            return (row["id"],)
        fields = tuple(card.get(field) for field in IDENTITY_FIELDS)
        return (*fields, frozenset(card.get("races") or ()), frozenset(card.get("classes") or ()))

    @staticmethod
    def _prefer(rows):
        return max(rows, key=lambda row: (row["score"], row["card"].get("pool_status") == "tier_listed",
                                         row["card"].get("set") == "CORE", row["id"]))

    def matches(self, names, *, class_name=None, cost=None, pool_only=False):
        """Return ranked IDs with scores while leaving ambiguous rows visible."""
        return self._ranking((names,), class_name, cost, pool_only, 4)

    def match(self, names, *, class_name=None, cost=None, pool_only=False):
        """Return one confident name match, or None if the OCR is ambiguous."""
        return self.match_grouped((names,), class_name=class_name, cost=cost, pool_only=pool_only)

    def match_grouped(self, variants, *, class_name=None, cost=None, pool_only=False,
                      threshold=.88, supported_threshold=.79, margin=.09, min_fuzzy_length=4):
        """Use separately preprocessed OCR variants as independent agreement."""
        rows = self._ranking(variants, class_name, cost, pool_only, min_fuzzy_length)
        if not rows:
            return None
        top = rows[0]
        identity = self._identity(top)
        same_card = [row for row in rows if self._identity(row) == identity]
        next_score = next((row["score"] for row in rows if self._identity(row) != identity), 0.0)
        if top["match"] == "exact":
            return self._prefer(same_card) if next_score == 0 else None
        repeated = supported_threshold is not None and sum(
            score >= supported_threshold for score in top["group_scores"]
        ) >= 2
        if top["score"] - next_score >= margin and (top["score"] >= threshold or repeated):
            return self._prefer(same_card)
        return None

    def prefix_matches(self, prefix, *, class_name=None, cost=None, pool_only=False, max_length=None):
        """Return unique card dictionaries matching a visible name prefix."""
        prefix = self._normalize(prefix)
        if not prefix:
            return []
        hero = _class_key(class_name)
        ids = set()
        left = bisect_left(self._names, prefix)
        right = bisect_left(self._names, prefix + "\U0010ffff", lo=left)
        for name in self._names[left:right]:
            if max_length is None or len(name) <= max_length:
                ids.update(self._eligible_ids(name, hero, cost, pool_only))
        return [self.cards[card_id] for card_id in sorted(ids)]
