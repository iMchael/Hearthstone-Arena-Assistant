"""Build a compact ranked reference from the public deck lists players can copy."""

from base64 import b64decode
from binascii import Error as Base64Error
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from arena_battle_catalog import complete_battle_catalog
from arena_data import _write_json
from arena_log import decode_deckstring
from arena_ranked_meta import CACHE_NAME, CLASS_ORDER, FORMAT_LABELS, _read


HOST = 'https://hsmonk.com'
PAGE_BYTES = 4_000_000
PAGES_PER_MODE = 3
MAX_CLASS_PAGES = 6
_LIST = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
_CLOCK = re.compile(r'<time\b[^>]*\bdatetime="([0-9:.TZ+-]+)"', re.I)
_DETAILS = re.compile(r'<details\b[^>]*>(.*?)</details>', re.S)
_DECK_REF = re.compile(r'href="(/decks/[a-f0-9]{12,48})(?=[?\"])')
_ARCHETYPE_REF = re.compile(r'href="(/meta/(?:wild/)?[a-z0-9-]+)(?=[?\"])')
_FLIGHT = re.compile(r'self\.__next_f\.push\((\[1,"(?:[^"\\]|\\.)*"\])\)')
_COPY = re.compile(r'"code":("### (?:[^"\\]|\\.)*")')
_EXPORTED = re.compile(r'(?m)^# Deck from HSMonk: (https://hsmonk\.com/decks/[a-f0-9]{12,48})\s*$')
_BASE64_LINE = re.compile(r'(?m)^[A-Za-z0-9+/]{40,600}={0,2}$')
_CN_TZ = timezone(timedelta(hours=8))


def deck_page(mode, page=1, class_name=None):
    path = '/decks/wild' if mode == 'wild' else '/decks'
    options = {'rank': 'all'}
    if page > 1:
        options['page'] = page
    if class_name in CLASS_ORDER:
        options['class'] = class_name
    return HOST + path + '?' + urlencode(options)


def _read_page(url):
    request = Request(url, headers={'User-Agent': 'ArenaDraftCompanion (local ranked deck reference)'})
    with urlopen(request, timeout=12) as response:
        if urlsplit(response.geturl()).netloc != 'hsmonk.com':
            raise ValueError('来源重定向到站外')
        body = response.read(PAGE_BYTES + 1)
    if len(body) > PAGE_BYTES:
        raise ValueError('套牌列表超过读取限制')
    return body.decode('utf-8')


def _copied_deckstrings(document):
    """Find public Copy button text in Next.js inline JSON, without executing JS."""
    result = {}
    for item in _FLIGHT.finditer(document):
        content = json.loads(item[1])[1]
        for raw in _COPY.finditer(content):
            copied = json.loads(raw[1])
            origin, encoded = _EXPORTED.search(copied), _BASE64_LINE.search(copied)
            if origin and encoded:
                result[origin[1]] = encoded[0]
    return result


def _public_labels(document):
    labels = {}
    for item in _LIST.finditer(document):
        data = json.loads(item[1])
        if not isinstance(data, dict) or data.get('@type') != 'ItemList':
            continue
        for row in data.get('itemListElement', ()):
            if not isinstance(row, dict) or not isinstance(row.get('name'), str):
                continue
            match = re.fullmatch(r'(.*?) \(([^()]+)\)', row['name'])
            if match:
                card_class = match[2].upper().replace(' ', '')
                if card_class in CLASS_ORDER:
                    labels[row.get('url')] = match[1], card_class
    return labels


def parse_ranked_page(document, mode, by_dbf):
    """Decode exact publicly linked lists. Discard any incomplete or wrong-mode code."""
    if not isinstance(document, str) or len(document) > PAGE_BYTES or mode not in FORMAT_LABELS:
        raise ValueError('套牌清单格式无效')
    if not (timestamp := _CLOCK.search(document)):
        raise ValueError('套牌清单缺少来源更新时间')
    stamp = datetime.fromisoformat(timestamp[1].replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('套牌清单更新时间缺少时区')
    labels, codes = _public_labels(document), _copied_deckstrings(document)
    rows = []
    for detail in _DETAILS.finditer(document):
        deck_ref, archetype_ref = _DECK_REF.search(detail[1]), _ARCHETYPE_REF.search(detail[1])
        if not deck_ref or not archetype_ref:
            continue
        reference = HOST + deck_ref[1]
        if reference not in labels or reference not in codes:
            continue
        path = archetype_ref[1]
        if path.startswith('/meta/wild/') != (mode == 'wild'):
            continue
        code = codes[reference]
        try:
            prefix = b64decode(code, validate=True)[:3]
        except (Base64Error, ValueError):
            continue
        if prefix != bytes((0, 1, 1 if mode == 'wild' else 2)):
            continue
        cards = decode_deckstring(code, by_dbf)
        if cards and 30 <= len(cards) <= 40:
            name, card_class = labels[reference]
            rows.append({'name': name, 'class_name': card_class, 'archetype': path.rsplit('/', 1)[1],
                         'url': reference, 'cards': list(cards)})
    if not rows:
        raise ValueError('套牌清单缺少可确认的公开套牌代码')
    return stamp.astimezone(_CN_TZ), rows


def build_ranked_format(mode, cards, pages):
    card_rows = cards.values() if isinstance(cards, dict) else cards
    by_dbf = {card['dbf_id']: card['id'] for card in complete_battle_catalog(card_rows)
              if type(card.get('dbf_id')) is int}
    return _build_format(mode, by_dbf, pages)


def _build_format(mode, by_dbf, pages):
    stamps, decks = [], {}
    for document in pages:
        stamp, parsed = parse_ranked_page(document, mode, by_dbf)
        stamps.append(stamp)
        decks.update((deck['url'], deck) for deck in parsed)
    if not decks or not stamps or max(stamps) - min(stamps) > timedelta(days=1):
        raise ValueError('套牌清单缺少同一时间段的样本')
    oldest = min(stamps)
    return {'source': 'HSMonk · Firestone', 'source_url': deck_page(mode), 'observed_date': oldest.date().isoformat(),
            'updated_at': oldest.isoformat(), 'rank': 'all', 'window_days': 7, 'decks': list(decks.values())}


def refresh_ranked_meta(cards, *, cache_dir, fetch=None):
    """Optional user-initiated refresh. The caller can run it in a background worker."""
    fetch = fetch or _read_page
    destination = Path(cache_dir) / CACHE_NAME
    formats = _read(destination)
    reports = {}

    def collect(mode):
        card_rows = cards.values() if isinstance(cards, dict) else cards
        by_dbf = {card['dbf_id']: card['id'] for card in complete_battle_catalog(card_rows)
                  if type(card.get('dbf_id')) is int}
        pages = (fetch(deck_page(mode, page)) for page in range(1, PAGES_PER_MODE + 1))
        formatted = _build_format(mode, by_dbf, pages)
        groups = defaultdict(set)
        for deck in formatted['decks']:
            groups[deck['class_name']].add(deck['archetype'])
        sparse = sorted(CLASS_ORDER, key=lambda cls: (len(groups[cls]), cls))
        minimum_stamp = datetime.fromisoformat(formatted['updated_at'])
        decks = {deck['url']: deck for deck in formatted['decks']}
        for cls in [cls for cls in sparse if len(groups[cls]) < 2][:MAX_CLASS_PAGES]:
            try:
                stamp, supplement = parse_ranked_page(fetch(deck_page(mode, class_name=cls)), mode, by_dbf)
            except (OSError, URLError, TypeError, ValueError):
                continue
            if abs(stamp - minimum_stamp) <= timedelta(days=1):
                minimum_stamp = min(stamp, minimum_stamp)
                decks.update((deck['url'], deck) for deck in supplement if deck['class_name'] == cls)
        return dict(formatted, decks=list(decks.values()), observed_date=minimum_stamp.date().isoformat(),
                    updated_at=minimum_stamp.isoformat())

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {mode: pool.submit(collect, mode) for mode in FORMAT_LABELS}
        for mode, future in futures.items():
            try:
                record = future.result()
                previous = formats.get(mode, {})
                if len(record['decks']) < 20 or record['updated_at'] < previous.get('updated_at', previous.get('observed_date', '')):
                    raise ValueError('新样本不完整或早于当前数据')
                formats[mode] = record
                reports[mode] = {'status': 'updated', 'observed_date': record['observed_date'], 'decks': len(record['decks'])}
            except (OSError, URLError, TypeError, ValueError) as error:
                reports[mode] = {'status': 'error', 'message': str(error)}
    if any(report['status'] == 'updated' for report in reports.values()):
        _write_json(destination, {'schema': 1, 'formats': formats})
    return reports
