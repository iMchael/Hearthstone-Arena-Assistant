"""Count opponent-deck plagues observed in the authoritative Power stream."""

from dataclasses import dataclass, field


_TOKENS = {"TTN_450t", "TTN_450t2", "TTN_450t3"}
_ENDLESS = "TTN_850e1"
_SOURCES = {"TTN_450", "TTN_454", "TTN_736", "TTN_850", _ENDLESS}


@dataclass(frozen=True)
class PlagueCount:
    added: int = 0
    drawn: int = 0
    returned: int = 0
    endless: bool = False
    removed: int = 0
    # Same-seed reconnects can replay all or just part of a game. Retain
    # (entity ID, Helya return, first exit) to deduplicate both kinds.
    _records: tuple = field(default=(), repr=False, compare=False)

    @property
    def shuffles(self):
        return self.added + self.returned

    @property
    def outstanding(self):
        return max(0, self.shuffles - self.drawn - self.removed)


def count_plagues(entities, sources, local, previous=None):
    """A player can be identified late, so resolve sides at snapshot time."""
    if local not in (1, 2):
        return PlagueCount()
    previous = previous or PlagueCount()
    records = {key: (returned, exit_zone) for key, returned, exit_zone in previous._records}
    endless = previous.endless or (_ENDLESS, local) in sources.values()
    for key, entity in entities.items():
        if entity.card_id == _ENDLESS and entity.owner == local and entity.zone == "PLAY":
            endless = True
        if key in records:
            returned, exit_zone = records[key]
            # A resumed stream may first show a known plague after it left
            # the deck, without replaying its original creation.
            if not exit_zone and entity.zone:
                records[key] = returned, entity.deck_exit or ("" if entity.zone == "DECK" else entity.zone)
            continue
        if (entity.owner != 3 - local or not entity.owner_verified
                or (entity.zone != "DECK" and not entity.deck_exit)):
            continue

        # Helya creates a *new*, often anonymous entity for each return.
        # DISPLAYED_CREATOR links it to the enchantment. Counting SHUFFLE_DECK
        # would undercount batches, and counting spell triggers would include
        # cancelled effects or non-deck entities.
        creator_id = entity.displayed_creator or entity.creator
        creator = entities.get(creator_id)
        source, actor = sources.get(creator_id, (creator.card_id, creator.owner) if creator else ("", None))
        known = entity.card_id in _TOKENS or entity.original in _TOKENS
        if not known and (entity.card_id not in ("", "0") or source not in _SOURCES or actor != local):
            continue
        returned = source == _ENDLESS and actor == local
        endless |= returned or (source == "TTN_850" and actor == local)
        records[key] = returned, entity.deck_exit

    returned = sum(is_return for is_return, _ in records.values())
    drawn = sum(zone == "HAND" for _, zone in records.values())
    removed = sum(bool(zone) and zone != "HAND" for _, zone in records.values())
    return PlagueCount(added=len(records) - returned, drawn=drawn, returned=returned,
                       endless=endless, removed=removed,
                       _records=tuple((key, *row) for key, row in records.items()))
