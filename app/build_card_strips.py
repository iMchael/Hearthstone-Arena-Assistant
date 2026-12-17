"""Build or audit an offline Hearthstone image library using public CardID assets."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from functools import partial
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from threading import Lock
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from PIL import Image, ImageOps, UnidentifiedImageError

from arena_battle_catalog import PLAYABLE_TYPES
from arena_card_art import _render_art, clean_strip


HOST = 'https://art.hearthstonejson.com/v1'
STRIP_SIZE = (256, 59)
PORTRAIT_SIZE = (256, 256)
PRIORITY = ('DRG_079', 'BE_900', 'UNG_809', 'VAC_407', 'WW_807', 'TIME_059', 'TTN_731', 'CORE_CS2_029', 'GAME_005')
TABLES = ('strips', 'portraits', 'renders_zhcn')
MAX_BYTES = 1024 * 1024
RETRYABLE = {408, 425, 429, 500, 502, 503, 504}
NOT_FOUND = {'http_404', 'http_410'}
REPRINT_METADATA = {'id', 'dbfId', 'howToEarn', 'howToEarnGolden', 'set'}
REPRINT_STATUS = 'equivalent_reprint:'


@dataclass(frozen=True)
class Download:
    image: bytes | None
    status: str


def select_cards(registries, *, include_noncollectible=False):
    """Include historical and current playable cards across every available class."""
    candidates = {}
    for registry in registries:
        for card in registry:
            identifier = card.get('id')
            kind = card.get('type')
            if not (identifier and card.get('name') and kind in PLAYABLE_TYPES):
                continue
            if card.get('collectible') or (include_noncollectible and card.get('set') not in {'BATTLEGROUNDS', 'LETTUCE'}):
                candidates[identifier] = kind
    return candidates


def equivalent_reprints(registries, target_ids):
    """Allow confirmed Core or Classic copies whose displayed rules match the original."""
    cards = {card['id']: card for registry in registries for card in registry if card.get('id')}
    equivalents = {}
    for card_id in target_ids:
        prefix, _, base_id = card_id.partition('_')
        if prefix not in {'CORE', 'VAN'} or card_id not in cards or base_id not in cards:
            continue
        reprint, original = cards[card_id], cards[base_id]
        if (reprint.get('name') and reprint.get('type') in PLAYABLE_TYPES
                and all(reprint.get(key) == original.get(key)
                        for key in reprint.keys() | original.keys() if key not in REPRINT_METADATA)):
            equivalents[card_id] = base_id
    return equivalents


def _arena_cards():
    from arena_data import load_data

    snapshot = load_data()
    current = {card['id']: card['type'] for card in snapshot['cards']
               if card['pool_status'] in {'tier_listed', 'rotation_candidate'}}
    for row in snapshot['stats']:
        current.setdefault(row['id'], 'other')
    for row in snapshot['opening']['legendary_group_stats']:
        for card_id in row['card_ids']:
            current.setdefault(card_id, 'other')
    return current


def _retry_delay(value, fallback):
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError, AttributeError):
            return fallback


def _webp(image, quality):
    output = BytesIO()
    image.save(output, 'WEBP', quality=quality, method=3)
    return output.getvalue()


def _payload(data, kind):
    with Image.open(BytesIO(data)) as image:
        width, height = image.size
        if kind == 'renders_zhcn':
            if image.format != 'PNG' or not (160 <= width <= 380 and width < height <= 600):
                return None
            card = image.convert('RGBA')
            if not card.getchannel('A').getbbox():
                return None
            return _webp(card, quality=91)
        size = STRIP_SIZE if kind == 'strips' else PORTRAIT_SIZE
        if image.format != 'WEBP' or image.size != size:
            return None
        art = image.convert('RGBA')
        if art.getchannel('A').getbbox() is None or (kind == 'strips' and clean_strip(art) is None):
            return None
        return data


def _derive_strip(data, source):
    with Image.open(BytesIO(data)) as image:
        art = image.convert('RGBA')
        if source == 'renders_zhcn':
            if not art.getchannel('A').getbbox():
                return None
            art = _render_art(art)
        if art and art.getchannel('A').getbbox():
            return _webp(ImageOps.fit(art, STRIP_SIZE, centering=(.50, .43)), quality=86)
    return None


class ImageSource:
    def __init__(self, *, attempts=3, host=HOST):
        self.attempts = attempts
        self.host = host.rstrip('/')
        self.lock = Lock()
        self.resume_at = 0.0

    def fetch(self, card_id, kind):
        encoded = quote(card_id, safe='')
        prefix = {'strips': 'tiles', 'portraits': '256x', 'renders_zhcn': 'render/latest/zhCN/256x'}[kind]
        extension = 'png' if kind == 'renders_zhcn' else 'webp'
        url = f'{self.host}/{prefix}/{encoded}.{extension}'
        status = 'unavailable'
        for attempt in range(self.attempts):
            while (pause := self.resume_at - time.monotonic()) > 0:
                time.sleep(pause)
            delay = min(8, 2 ** attempt)
            try:
                request = Request(url, headers={'User-Agent': 'ArenaDraftCompanion offline card library/1.0'})
                with urlopen(request, timeout=9) as response:
                    data = response.read(MAX_BYTES + 1)
                image = _payload(data, kind) if len(data) <= MAX_BYTES else None
                return Download(image, 'exact' if image else 'invalid_response')
            except HTTPError as error:
                status = f'http_{error.code}'
                if error.code not in RETRYABLE:
                    return Download(None, status)
                retry_after = _retry_delay(error.headers.get('Retry-After') if error.headers else None, delay)
                if retry_after >= 120:
                    return Download(None, status)
                delay = max(delay, retry_after)
                if error.code in {429, 503}:
                    with self.lock:
                        self.resume_at = max(self.resume_at, time.monotonic() + delay)
            except (ValueError, UnidentifiedImageError, Image.DecompressionBombError):
                return Download(None, 'invalid_response')
            except OSError:
                status = 'network_error'
            if attempt + 1 < self.attempts:
                time.sleep(delay)
        return Download(None, status)


def _initialize(catalog):
    for table in TABLES:
        catalog.execute(f'CREATE TABLE IF NOT EXISTS {table} (card_id TEXT PRIMARY KEY, image BLOB NOT NULL) WITHOUT ROWID')
    catalog.execute('CREATE TABLE IF NOT EXISTS asset_fetches (card_id TEXT NOT NULL, kind TEXT NOT NULL, '
                    'status TEXT NOT NULL, PRIMARY KEY (card_id, kind)) WITHOUT ROWID')


def _seed(catalog, path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as original:
        available = {row[0] for row in original.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in TABLES:
            if table in available:
                source = original.execute(f'SELECT card_id, image FROM {table}')
                while batch := source.fetchmany(96):
                    catalog.executemany(f'INSERT OR IGNORE INTO {table} VALUES (?, ?)', batch)
                    catalog.commit()


def _find(catalog, table, card_id):
    row = catalog.execute(f'SELECT image FROM {table} WHERE card_id = ?', (card_id,)).fetchone()
    return row[0] if row else None


def _strip_fallbacks(catalog, card_id):
    for table in ('portraits', 'renders_zhcn'):
        if data := _find(catalog, table, card_id):
            try:
                image = _derive_strip(data, table)
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
            if image:
                return Download(image, f'derived_{table}')
    return None


def _job(source, job):
    card_id, kind = job
    return card_id, kind, source.fetch(card_id, kind)


def _save(catalog, card_id, kind, download):
    if download.image is not None:
        catalog.execute(f'INSERT OR REPLACE INTO {kind} VALUES (?, ?)', (card_id, download.image))
    catalog.execute('INSERT OR REPLACE INTO asset_fetches VALUES (?, ?, ?)', (card_id, kind, download.status))


def _download(catalog, source, jobs, available, workers):
    if not jobs:
        return
    downloader = partial(_job, source)
    batch_size = max(16, workers * 4)
    print(f'checking {len(jobs)} missing downloadable assets', flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(jobs), batch_size):
            batch = jobs[start:start + batch_size]
            for card_id, kind, result in pool.map(downloader, batch):
                _save(catalog, card_id, kind, result)
                if result.image is not None:
                    available[kind].add(card_id)
            catalog.commit()
            completed = start + len(batch)
            if (start // batch_size) % 4 == 0 or completed == len(jobs):
                print(f'{completed}/{len(jobs)} checked', flush=True)


def _derive_missing(catalog, candidates, strips):
    for index, card_id in enumerate(candidates, 1):
        if card_id not in strips and (fallback := _strip_fallbacks(catalog, card_id)):
            _save(catalog, card_id, 'strips', fallback)
            strips.add(card_id)
        if index % 256 == 0:
            catalog.commit()
    catalog.commit()


def _fill_equivalent_reprints(catalog, kinds, reprints):
    statuses = {(card_id, kind): status for card_id, kind, status in catalog.execute('SELECT * FROM asset_fetches')}
    repairable = NOT_FOUND | {'reprint_art'}
    for card_id, base_id in reprints.items():
        for kind in kinds:
            if statuses.get((card_id, kind)) not in repairable:
                continue
            if (base_status := statuses.get((base_id, kind))) and base_status.startswith(REPRINT_STATUS):
                continue
            if image := _find(catalog, kind, base_id):
                _save(catalog, card_id, kind, Download(image, REPRINT_STATUS + base_id))
    catalog.commit()


def build(catalog, candidates, kinds, source, *, workers, offline=False, retry_missing=False, reprints=None):
    statuses = {(card_id, kind): status for card_id, kind, status in catalog.execute('SELECT * FROM asset_fetches')}
    available = {kind: {row[0] for row in catalog.execute(f'SELECT card_id FROM {kind}')} for kind in TABLES}
    jobs = [(card_id, kind) for card_id in candidates for kind in kinds if card_id not in available[kind]
            and (retry_missing or statuses.get((card_id, kind)) not in NOT_FOUND)]
    if not offline:
        _download(catalog, source, jobs, available, workers)
    if 'strips' in kinds:
        strips = available['strips']
        _derive_missing(catalog, candidates, strips)
        if not offline:
            portraits = [(card_id, 'portraits') for card_id in candidates
                         if (card_id not in strips or ('renders_zhcn' in kinds
                                                      and card_id not in available['renders_zhcn']))
                         and card_id not in available['portraits']
                         and (retry_missing or statuses.get((card_id, 'portraits')) not in NOT_FOUND)]
            _download(catalog, source, portraits, available, workers)
            _derive_missing(catalog, (card_id for card_id, _ in portraits), strips)
    if reprints:
        _fill_equivalent_reprints(catalog, kinds, reprints)


def coverage(catalog, candidates, kinds):
    available = {kind: {row[0] for row in catalog.execute(f'SELECT card_id FROM {kind}')} for kind in kinds}
    verified = {(card_id, kind): status for card_id, kind, status in catalog.execute('SELECT * FROM asset_fetches')}
    by_type = {}
    gaps = []
    reprints = []
    counts = Counter()
    for card_id, card_type in candidates.items():
        entry = by_type.setdefault(card_type, Counter())
        entry['cards'] += 1
        missing = {}
        for kind, ids in available.items():
            if card_id in ids:
                entry[kind] += 1
                counts[kind] += 1
                status = verified.get((card_id, kind), '')
                if status.startswith(REPRINT_STATUS):
                    entry[f'{kind}_equivalent_reprint'] += 1
                    counts[f'{kind}_equivalent_reprint'] += 1
                    reprints.append({'id': card_id, 'source_id': status.removeprefix(REPRINT_STATUS), 'variant': kind})
                elif kind == 'strips' and status.startswith(('derived_', 'reprint_')):
                    entry['strip_fallback'] += 1
                    counts['strip_fallback'] += 1
            else:
                missing[kind] = verified.get((card_id, kind), 'not_attempted')
        if missing:
            gaps.append({'id': card_id, 'type': card_type, 'missing': missing})
    return {'cards': len(candidates), 'available': dict(counts), 'by_type': by_type,
            'equivalent_reprints': reprints, 'gaps': gaps}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--limit', type=int)
    category = parser.add_mutually_exclusive_group()
    category.add_argument('--all', action='store_true', help='package tiles and exact Chinese card renders')
    category.add_argument('--portraits', action='store_true')
    category.add_argument('--renders', action='store_true', help='package full simplified Chinese card renders')
    parser.add_argument('--card', action='append', default=[], help='fetch this exact card ID')
    parser.add_argument('--catalog', type=Path, action='append', default=[], help='full or collectible zhCN card JSON')
    parser.add_argument('--include-noncollectible', action='store_true', help='also include gameplay tokens and effects')
    parser.add_argument('--seed', type=Path, help='import existing artwork without fetching it again')
    parser.add_argument('--report', type=Path, help='write per-type coverage and missing asset IDs to JSON')
    parser.add_argument('--workers', type=int, choices=range(1, 33), default=12, metavar='1-32')
    parser.add_argument('--attempts', type=int, choices=range(1, 6), default=3, metavar='1-5')
    parser.add_argument('--offline', action='store_true', help='skip downloads and audit existing images')
    parser.add_argument('--retry-missing', action='store_true', help='also recheck assets previously reported missing')
    args = parser.parse_args()
    if args.seed and args.output.resolve() == args.seed.resolve():
        parser.error('choose a separate seed database')
    if args.limit is not None and args.limit < 0:
        parser.error('--limit must be nonnegative')
    registries = [json.loads(path.read_text(encoding='utf-8-sig')) for path in args.catalog]
    if registries:
        candidates = select_cards(registries, include_noncollectible=args.include_noncollectible)
    elif args.card:
        candidates = {card_id: 'other' for card_id in args.card}
    else:
        candidates = _arena_cards()
        for card_id in PRIORITY:
            candidates.setdefault(card_id, 'other')
    if args.card:
        candidates = {card_id: candidates.get(card_id, 'other') for card_id in args.card}
    else:
        ordered = dict.fromkeys((*PRIORITY, *sorted(candidates)))
        candidates = {card_id: candidates[card_id] for card_id in ordered if card_id in candidates}
    candidates = dict(list(candidates.items())[:args.limit])

    kinds = (('renders_zhcn', 'strips') if args.all else ('renders_zhcn',) if args.renders
             else ('portraits',) if args.portraits else ('strips',))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.output)) as catalog:
        _initialize(catalog)
        if args.seed:
            _seed(catalog, args.seed)
        build(catalog, candidates, kinds, ImageSource(attempts=args.attempts), workers=args.workers,
              offline=args.offline, retry_missing=args.retry_missing, reprints=equivalent_reprints(registries, candidates))
        catalog.commit()
        report = coverage(catalog, candidates, kinds)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in {'gaps', 'equivalent_reprints'}},
                     ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
