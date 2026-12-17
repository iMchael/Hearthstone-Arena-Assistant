"""Read packaged illustrations and full Chinese card renders without network I/O."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
import sqlite3
import sys

from PIL import Image


PACKAGED = Path(__file__).resolve().parent / 'data' / 'card-strips.sqlite3'
ART_PACK_NAME = 'card-art.sqlite3'


def _art_paths():
    paths = (PACKAGED.with_name(ART_PACK_NAME), PACKAGED)
    if getattr(sys, 'frozen', False):
        return (Path(sys.executable).parent / 'data' / ART_PACK_NAME, *paths)
    source = PACKAGED.parent.parent
    if source.name == 'app':
        return (paths[0], source.parent / 'release' / 'data' / ART_PACK_NAME, paths[1])
    return paths


@lru_cache(maxsize=4)
def _catalog(path):
    if path.is_file():
        try:
            connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True,
                                         check_same_thread=False)
            try:
                tables = frozenset(row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"))
            except sqlite3.Error:
                connection.close()
                raise
            return connection, tables
        except (OSError, sqlite3.Error, ValueError):
            pass
    return None


def _aliases(card_id, catalogs):
    for connection, tables in catalogs:
        if 'asset_aliases' in tables:
            try:
                match = connection.execute('SELECT target_id FROM asset_aliases WHERE card_id = ?', (card_id,)).fetchone()
                if match:
                    yield match[0]
            except sqlite3.Error:
                pass
    for prefix in ('CORE_', 'VAN_'):
        if card_id.startswith(prefix) and len(card_id) > len(prefix):
            yield card_id[len(prefix):]


def _load(card_id, variants, *, aliases=False):
    if not isinstance(card_id, str) or not card_id:
        return None
    catalogs = [catalog for path in _art_paths() if (catalog := _catalog(path)) is not None]
    if not catalogs:
        return None
    identifiers = dict.fromkeys((card_id, *_aliases(card_id, catalogs))) if aliases else (card_id,)
    for identifier in identifiers:
        for table, trim in variants:
            for connection, tables in catalogs:
                if table not in tables:
                    continue
                try:
                    record = connection.execute(f'SELECT image FROM {table} WHERE card_id = ?', (identifier,)).fetchone()
                    if record:
                        with Image.open(BytesIO(record[0])) as image:
                            if max(image.size) > 4096:
                                continue
                            decoded = image.convert('RGBA')
                        if decoded.getchannel('A').getbbox() is None:
                            continue
                        if (art := trim(decoded) if trim else decoded) is not None:
                            return art
                except (OSError, sqlite3.Error, TypeError, ValueError, Image.DecompressionBombError):
                    continue
    return None


def clean_strip(source):
    """Crop the useful illustration around the renderer's full-height white bands."""
    image = source.convert('RGBA')
    width, height = image.size
    if width < 8 or height < 4:
        return image
    pixels = image.load()
    needed = max(1, height - height // 32)

    def matte(column):
        return sum(alpha <= 10 or min(red, green, blue) >= 245
                   for red, green, blue, alpha in (pixels[column, y] for y in range(height))) >= needed

    columns = [matte(x) for x in range(width)]
    artwork = []
    left = x = 0
    while x < width:
        if not columns[x]:
            x += 1
            continue
        end = x + 1
        while end < width and columns[end]:
            end += 1
        # A thin bright stroke inside the card may belong to the illustration.
        if x == 0 or end == width or end - x >= 6:
            artwork.append((left, x))
            left = end
        x = end
    artwork.append((left, width))
    left, right = max(artwork, key=lambda bounds: (bounds[1] - bounds[0], bounds[1]))
    if right - left < width // 4:
        return None
    return image.crop((left, 0, right, height)) if (left, right) != (0, width) else image


@lru_cache(maxsize=196)
def load_strip(card_id):
    """Prefer a wide tile and use the card's illustration if the tile is missing."""
    return _load(card_id, (('strips', clean_strip), ('portraits', None), ('renders_zhcn', _render_art)),
                 aliases=True)


@lru_cache(maxsize=48)
def load_card(card_id):
    """Return the best available illustration for a textual detail panel."""
    return _load(card_id, (('portraits', None), ('renders_zhcn', _render_art), ('strips', clean_strip)),
                 aliases=True)


@lru_cache(maxsize=64)
def load_card_render(card_id):
    """Return a bundled exact Chinese card render when available."""
    return _load(card_id, (('renders_zhcn', None),))


def _render_art(card):
    left, top, right, bottom = card.getchannel('A').getbbox()
    width, height = right - left, bottom - top
    # The central illustration sits above the name banner across the card types.
    artwork = card.crop((left + round(.22 * width), top + round(.17 * height),
                         left + round(.78 * width), top + round(.48 * height)))
    return artwork if artwork.width and artwork.height and artwork.getchannel('A').getbbox() else None
