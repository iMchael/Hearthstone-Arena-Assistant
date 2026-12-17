"""Read saved and queued Hearthstone decks from the local client logs."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re
import unicodedata

from arena_log import _clock, _session_clock, decode_deckstring


_BODY = re.compile(r'^\w\s+\d+:\d+:\d+(?:\.\d+)?\s+(.*?)\s*$')
_DECK_ID = re.compile(r'# Deck ID: (\d+)')
_CODE = re.compile(r'[A-Za-z0-9+/]{12,}={0,2}')
_SCENE = re.compile(r'LoadingScreen\.OnSceneLoaded\(\).*?prevMode=(\w+) currMode=(\w+)')
_DECK_TOTAL = re.compile(r'(?<!\d)(\d{1,2})\s*[/／]\s*(30|40)(?!\d)')
_HEADERS = {'Deck Contents Received:': 'collection', 'Finished Editing Deck:': 'collection',
            'Finding Game With Deck:': 'queued', 'Starting Game With Deck:': 'queued',
            'Starting Arena Game With Deck:': 'arena'}
_QUEUE_WINDOW = 150
_GAMEPLAY_HANDOFF_WINDOW = 20
CONSTRUCTED_SCENES = {'COLLECTIONMANAGER', 'TOURNAMENT'}


@dataclass(frozen=True)
class ConstructedDeck:
    deck_id: str
    name: str
    cards: tuple
    clock: float
    sideboard: tuple = ()


@dataclass(frozen=True)
class ClientContext:
    session: str | None = None
    scene: str | None = None
    scene_from: str | None = None
    saved: tuple = ()
    queued: tuple = ()
    previous_gameplay: float | None = None
    scene_clock: float | None = None
    tournament_clock: float | None = None


class _CardIds(dict):
    def __missing__(self, dbf):
        return f'dbf:{dbf}'


def _card_ids(cards):
    cards = cards.values() if isinstance(cards, Mapping) else cards
    return _CardIds((card['dbf_id'], card['id']) for card in cards if type(card.get('dbf_id')) is int)


def decode_shared_deck(text, cards):
    """Decode one deck copied via Hearthstone's public Share Deck action."""
    if not isinstance(text, str) or len(text) > 50_000:
        return None
    identifiers = _card_ids(cards)
    name = '已导入套牌'
    decks = {}
    for line in text.lstrip('\ufeff').splitlines():
        line = line.strip()
        if line.startswith('###') and line[3:].strip():
            name = line[3:].strip()[:160]
        elif _CODE.fullmatch(line) and (decoded := decode_deckstring(line, identifiers, include_sideboard=True)):
            key = sha256(line.encode('ascii')).hexdigest()[:16]
            roster, sideboard = decoded
            decks[key] = ConstructedDeck(f'shared:{key}', name, roster, 0, sideboard)
    return next(iter(decks.values())) if len(decks) == 1 else None


def parse_decks(contents, session, card_ids):
    saved, queued = {}, []
    kind = deck_id = name = None
    clock = 0.0
    for line in contents.splitlines(keepends=True):
        if not line.endswith(('\r', '\n')) or not (match := _BODY.match(line)):
            continue
        body = match[1]
        timestamp = _session_clock(_clock(line), session)
        if body in _HEADERS or body.startswith('Finding Game With Hero:'):
            kind, deck_id, name = _HEADERS.get(body), None, None
            clock = timestamp
        elif kind and timestamp - clock <= 3 and body.startswith('###'):
            deck_id, name = None, body[3:].strip()
        elif kind and name is not None and (identifier := _DECK_ID.fullmatch(body)):
            deck_id = identifier[1]
        elif deck_id and timestamp - clock <= 3 and _CODE.fullmatch(body):
            decoded = decode_deckstring(body, card_ids, include_sideboard=True) if name and kind != 'arena' else None
            if decoded:
                cards, sideboard = decoded
                deck = ConstructedDeck(deck_id, name, cards, clock, sideboard)
                saved[deck_id] = deck
                if kind == 'queued':
                    queued.append(deck)
            deck_id, name = None, None
        else:
            deck_id = name = None
    return tuple(saved.values()), tuple(queued)


def _scene_context(contents, session):
    scene = scene_from = None
    scene_clock = tournament_clock = None
    gameplay = previous_gameplay = None
    for line in contents.splitlines(keepends=True):
        if line.endswith(('\r', '\n')) and (match := _SCENE.search(line)):
            source, target = match.groups()
            if (source, target) == (scene_from, scene):
                continue
            scene_from, scene = source, target
            scene_clock = _session_clock(_clock(line), session)
            if scene == 'TOURNAMENT':
                tournament_clock = scene_clock
            if scene == 'GAMEPLAY' and scene_from != 'GAMEPLAY':
                previous_gameplay, gameplay = gameplay, scene_clock
    return ClientContext(str(session), scene, scene_from, previous_gameplay=previous_gameplay,
                         scene_clock=scene_clock, tournament_clock=tournament_clock)


def parse_scene(contents, session):
    context = _scene_context(contents, session)
    return context.scene, context.scene_from, context.previous_gameplay


class ConstructedReader:
    def __init__(self, directory):
        self.directory = Path(directory)
        self._source = None
        self._catalog = None
        self._context = ClientContext()

    def current(self, cards):
        folder = max((self.directory / 'Logs').glob('Hearthstone_*'), default=None)
        if folder is None:
            return ClientContext()
        paths = folder / 'Decks.log', folder / 'LoadingScreen.log'

        def signature(path):
            try:
                info = path.stat()
                return info.st_size, info.st_mtime_ns
            except FileNotFoundError:
                return None

        source = folder, *(signature(path) for path in paths)
        if source == self._source and cards is self._catalog:
            return self._context
        decks, scenes = (path.read_text(encoding='utf-8-sig', errors='replace') if stamp else ''
                         for path, stamp in zip(paths, source[1:]))
        saved, queued = parse_decks(decks, folder, _card_ids(cards))
        self._context = replace(_scene_context(scenes, folder), saved=saved, queued=queued)
        self._source, self._catalog = source, cards
        return self._context


def pending_ranked_deck(context, now=None):
    """Bridge the gap between selecting Play and receiving the match's Power events."""
    if context.tournament_clock is None or context.scene_clock is None:
        return None
    if now is None:
        timestamp = datetime.now()
        now = timestamp.hour * 3600 + timestamp.minute * 60 + timestamp.second + timestamp.microsecond / 1_000_000
    now = _session_clock(now, context.session)
    if context.scene == 'TOURNAMENT':
        cutoff = now
    elif (context.scene == 'GAMEPLAY' and context.scene_from == 'TOURNAMENT'
          and 0 <= now - context.scene_clock <= _GAMEPLAY_HANDOFF_WINDOW):
        cutoff = context.scene_clock
    else:
        return None
    return max((deck for deck in context.queued if context.tournament_clock <= deck.clock
                and 0 <= cutoff - deck.clock <= _QUEUE_WINDOW
                and (context.previous_gameplay is None or context.previous_gameplay < deck.clock)),
               key=lambda deck: deck.clock, default=None)


def ranked_deck(context, battle, catalog=()):
    """Resolve the current ranked deck. A previous match's queue record expires."""
    if not battle or battle.mode != 'ranked' or not battle.start_ref:
        return None, None
    path, line = battle.start_ref
    folder = Path(path).parent
    clock = _session_clock(_clock(line + ' '), folder)
    if context.session != str(folder) or clock is None:
        return None, None
    catalog = catalog if isinstance(catalog, Mapping) else {card['id']: card for card in catalog}

    def matching_key(identifier):
        card = catalog.get(identifier, {})
        return card.get('name_en') or card.get('name') or identifier

    originals = [record for record in battle.deck_entities if record.initial]
    seen = Counter(matching_key(record.original_card_id) for record in originals if record.original_card_id)

    def fits(deck):
        if battle.deck_continuous and originals and len(deck.cards) != len(originals):
            return False
        deck_names = Counter(map(matching_key, deck.cards))
        unknown = sum(card.startswith('dbf:') for card in deck.cards)
        return (seen - deck_names).total() <= unknown

    # CREATE_GAME can arrive before LoadingScreen reports that the picker was replaced.
    picker = context.tournament_clock
    queues = [deck for deck in context.queued if 0 <= clock - deck.clock <= _QUEUE_WINDOW
              and (context.previous_gameplay is None or context.previous_gameplay < deck.clock)
              and (picker is None or clock < picker or picker <= deck.clock)]
    if queues:
        queued = max(queues, key=lambda deck: deck.clock)
        if fits(queued):
            return queued, 'queue'
    if len(seen) >= 2:
        candidates = [deck for deck in context.saved if fits(deck) and not any(card.startswith('dbf:') for card in deck.cards)]
        if len(candidates) == 1:
            return candidates[0], 'matched'
    return None, None


def _name_key(text):
    value = ''.join(char for char in unicodedata.normalize('NFKC', text).casefold() if char.isalnum())
    # The stylized 牌 is often split into its two glyph components by WinRT.
    return value.replace('片卑', '牌').replace('爿卑', '牌')


def _tokens(readings, prefix):
    return {_name_key(line) for key, lines in readings.items() if key.startswith(prefix) for line in lines}


def _named_deck(titles, saved, totals=()):
    matches = [deck for deck in saved if _name_key(deck.name) in titles and _name_key(deck.name)
               and (not totals or len(deck.cards) in totals)]
    if not matches:
        return None
    # Equal labels can exist in the collection. Display only a single compatible list.
    actual = {(tuple(sorted(deck.cards)), tuple(sorted(deck.sideboard))) for deck in matches}
    return max(matches, key=lambda deck: deck.clock) if len(actual) == 1 else None


def opened_deck(readings, saved):
    editor = {word.strip('口囗') for word in _tokens(readings, 'done')}
    totals = {int(match[1]) for key, lines in readings.items() if key.startswith('total') for line in lines
              for match in _DECK_TOTAL.finditer(line) if int(match[1]) <= int(match[2])}
    # A small 完 can lose its roof in the default UI font.
    if not editor.intersection({'完成', '元成', 'done'}) and not totals:
        return None
    return _named_deck(_tokens(readings, 'title'), saved, totals)


def selected_ranked_deck(readings, saved):
    collection = _tokens(readings, 'collection')
    prompt = _tokens(readings, 'prompt')
    formats = _tokens(readings, 'game-mode')
    if not any(word.endswith(('我的收藏', 'mycollection')) and len(word) <= 14 for word in collection):
        return None
    deck_prompt = any(word.endswith('套牌') and len(word) == 4 for word in prompt)
    recognizable = formats.intersection({'标准对战', '狂野对战', 'standard', 'wild'})
    if not deck_prompt and not recognizable and not prompt.intersection({'chooseadeck', 'selectadeck'}):
        return None
    # Only the hero detail uses the selected title. The tile grid can show many other names.
    return _named_deck(_tokens(readings, 'selection'), saved)


def _screen_text(image, regions):
    from PIL import Image, ImageOps
    from arena_vision import _binary_fill, _crop, _read_groups

    if image.height > 1080:
        image = image.resize((round(image.width * 1080 / image.height), 1080), Image.Resampling.LANCZOS)
    height = image.height
    center = image.width / 2
    tiles = {}
    for region, (left, top, right, bottom), styles in regions:
        first, last = max(0, center + height * left), min(image.width, center + height * right)
        if round(last) <= round(first):
            continue
        crop = _crop(image, first, height * top, last, height * bottom)
        grey = ImageOps.autocontrast(crop.convert('L'))
        for style in styles:
            if style == 'raw':
                value = crop
            elif style == 'invert':
                value = ImageOps.invert(grey)
            elif style == 'fill':
                value = _binary_fill(crop, 145, 56)
            else:
                value = grey
            tiles[f'{region}-{style}'] = value
    return _read_groups({'deck-screen': tiles}, timeout=2.5).get('deck-screen', {}) if tiles else {}


def collection_deck(image, saved):
    """Match the title of an open editor to the complete logged deck."""
    regions = (
        ('title-compact', (.397, .056, .609, .083), ('raw', 'invert', 'fill')),
        ('title-wide', (.382, .052, .630, .092), ('raw', 'invert', 'fill')),
        ('title-upper', (.361, .043, .616, .077), ('raw', 'contrast')),
        ('title-layout', (.260, .022, .670, .198), ('raw', 'contrast')),
        ('done-right', (.561, .962, .645, .984), ('raw', 'invert', 'contrast')),
        ('done-right-tight', (.570, .965, .642, .982), ('invert', 'contrast')),
        ('total-compact', (.399, .952, .502, .978), ('raw', 'contrast')),
        ('total-shift', (.370, .905, .502, .952), ('raw', 'contrast')),
        ('done-center', (.345, .867, .600, .943), ('raw', 'invert', 'contrast')),
        ('done-middle', (.345, .897, .600, .968), ('raw', 'contrast')),
        ('done-lower', (.345, .924, .600, .997), ('raw', 'contrast')),
    )
    return opened_deck(_screen_text(image, regions), saved) if saved else None


def ranked_picker_deck(image, saved):
    """Match the title of the highlighted deck before pressing Play."""
    regions = (
        ('selection-center', (.298, .654, .565, .681), ('raw', 'invert', 'contrast')),
        ('selection-wide', (.249, .638, .614, .696), ('raw', 'invert', 'contrast')),
        ('selection-upper', (.240, .610, .574, .657), ('raw', 'invert', 'fill')),
        ('prompt', (-.342, .110, -.108, .145), ('raw', 'invert', 'contrast')),
        ('prompt-upper', (-.345, .102, -.110, .139), ('raw', 'contrast')),
        ('game-mode', (-.349, .025, -.136, .053), ('raw', 'invert', 'contrast')),
        ('collection', (-.400, .932, -.109, .981), ('raw', 'invert', 'contrast')),
        ('collection-upper', (-.400, .878, -.104, .947), ('raw', 'invert', 'contrast')),
    )
    return selected_ranked_deck(_screen_text(image, regions), saved) if saved else None
