"""Keep the collectible card catalogue distinct from the current Arena pool."""

from collections import defaultdict
from datetime import date
import gzip
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zlib

import arena_data as data


ROOT = 'https://api.hearthstonejson.com/v1/'
CACHE = 'pool-catalog.json'
PATCH_DAY = date(2026, 12, 11)
PATCH_URL = 'https://hs.blizzard.cn/news/24323167/index.html'
PATCH_BUILD = '260747'
PATCH_PERIOD = 19
MAX_BYTES = 9_000_000
# CN 37.2.2 Arena notes. CORE_ and historical VAN_ prints share the exclusion.
REMOVED = frozenset("""
BE_996 VAC_958 WW_003 WW_376 TIME_048 WORK_040 TIME_049 EX1_162 NEW1_023
WW_398 WW_900 VAC_938 TTN_732 EX1_082 TTN_734 GVG_103 TIME_101 EX1_507
END_035 VAC_441 TTN_924 VAC_439 TIME_050 LOOT_137 WON_351 CFM_325 TIME_054
TIME_061 EX1_043 TIME_055 TIME_EVENT_997 END_017 TIME_103 TIME_024 WW_359
WW_440 TIME_063
""".split())
WEAPON_CLASSES = ('DEATHKNIGHT', 'DEMONHUNTER', 'HUNTER', 'PALADIN', 'ROGUE', 'SHAMAN', 'WARRIOR')
RESTRICTED = {
    **{key: ('MAGE', 'SHAMAN') for key in ('WW_025', 'WW_397', 'WW_428', 'TTN_479', 'VAC_442', 'DEEP_034')},
    **{key: ('HUNTER',) for key in ('WW_435', 'WW_351', 'LOE_039')},
    'YOG_514': ('ROGUE', 'SHAMAN', 'WARLOCK'),
    'CS3_022': WEAPON_CLASSES, 'GIL_534': WEAPON_CLASSES,
    'KAR_062': ('DRUID', 'PRIEST'),
    'TLC_EVENT_400': ('DEATHKNIGHT', 'HUNTER'),
    'TTN_723': ('HUNTER', 'ROGUE'),
    'TIME_064': ('DEATHKNIGHT', 'HUNTER', 'SHAMAN'),
}
REDUCED = {'VAC_514', 'BE_285'}
BAD_PAYLOAD = (OSError, HTTPException, ValueError, KeyError, AttributeError, TypeError,
               OverflowError, RecursionError, EOFError, zlib.error)


def offer_allowed(card, class_name):
    """Extra class restriction for an offer. Existing decks keep their original cards."""
    allowed = card.get('pool_classes')
    return (card.get('pool_status') not in ('excluded', 'removed')
            and (not allowed or not class_name or str(class_name).upper() in allowed))


def client_version(game_dir=None):
    """Read only the numeric product version. Never send the installation record."""
    if game_dir:
        locations = [Path(game_dir)]
    elif sys.platform == 'darwin':
        locations = [Path('/Applications/Hearthstone'), Path.home() / 'Applications/Hearthstone']
    elif os.name == 'nt':
        locations = [Path(os.environ[key]) / 'Hearthstone' for key in ('ProgramFiles(x86)', 'ProgramFiles')
                     if os.environ.get(key)]
    else:
        locations = []
    for folder in locations:
        try:
            with (folder / '.product.db').open('rb') as handle:
                versions = re.findall(rb'(?<![\d.])(\d{2,3}\.\d{1,2}\.\d{1,2})\.(\d{5,8})(?!\d)', handle.read(131072))
        except OSError:
            continue
        if versions:
            patch, build = max(versions, key=lambda item: int(item[1]))
            return patch.decode('ascii'), build.decode('ascii')
    return '', ''


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _fetch(path, limit=MAX_BYTES):
    req = Request(ROOT + path, headers={'Accept-Encoding': 'gzip', 'User-Agent': 'ArenaDraftCompanion'})
    with build_opener(_NoRedirect).open(req, timeout=8) as response:
        if response.status != 200:
            raise ValueError('卡牌资料响应不完整')
        payload = response.read(limit + 1)
        if len(payload) <= limit and response.headers.get('Content-Encoding') == 'gzip':
            with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
                payload = stream.read(limit + 1)
        if len(payload) > limit:
            raise ValueError('卡牌资料超过大小限制')
        return payload.decode('utf-8')


def _online_build():
    # "latest" also serves files directly, so a HEAD request need not redirect.
    builds = re.findall(r'href=["\']/v1/([1-9]\d{4,7})/["\']', _fetch('', 1_000_000))
    if not builds:
        raise ValueError('卡牌目录缺少构建号')
    return max(builds, key=int)


def _validate_cards(cards, known):
    ids = set()
    dbfs = set()
    old_dbfs = {card['dbf_id']: key for key, card in known.items()}
    for card in cards:
        key, dbf = card['id'], card['dbf_id']
        if (not re.fullmatch('[a-zA-Z0-9_]{1,90}', key) or key in ids or type(dbf) is not int or dbf <= 0
                or dbf in dbfs or old_dbfs.get(dbf, key) != key
                or key in known and known[key]['dbf_id'] != dbf
                or card['type'] not in data.CARD_TYPES or not card['name'] or not card['name_en']
                or any(not isinstance(card[field], str) or len(card[field]) > 3000 for field in
                       ('name', 'name_en', 'set', 'rarity', 'text', 'text_en', 'spell_school'))
                or not card['classes'] or not set(card['classes']) <= {'NEUTRAL', *data.CLASSES}
                or any(not isinstance(card[field], list) or not all(isinstance(x, str) for x in card[field])
                       for field in ('classes', 'tags', 'mechanics', 'races'))
                or any(type(card[field]) is not int or not 0 <= card[field] <= 10000
                       for field in ('cost', 'attack', 'health', 'durability'))):
            raise ValueError('卡牌资料校验失败')
        ids.add(key)
        dbfs.add(dbf)
    return ids


def _catalog_delta(build, known, previous):
    languages = [json.loads(_fetch(f'{build}/{lang}/cards.collectible.json')) for lang in ('zhCN', 'enUS')]
    for cards in languages:
        if not isinstance(cards, list) or len(cards) != len({c['id'] for c in cards}):
            raise ValueError('卡牌资料重复或格式错误')
    if {c['id']: c['dbfId'] for c in languages[0]} != {c['id']: c['dbfId'] for c in languages[1]}:
        raise ValueError('中英文卡牌资料版本不一致')
    cards = data.normalize_cards(*languages, [])
    ids = _validate_cards(cards, known)
    if len(ids.intersection(known)) < .95 * len(known) or len(ids) < 8000:
        raise ValueError('新版卡牌目录不完整')
    # Keep cumulative differences to the bundled catalogue, not another full copy.
    delta = {card['id']: card for card in previous.get('changes', [])}
    for card in cards:
        key = card['id']
        prior = known.get(key, {})
        if any(prior.get(field) != value for field, value in card.items() if field != 'pool_status'):
            delta[key] = card
    return list(delta.values()), sorted(set(known) - ids)


def _read_delta(path, today, known):
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        return {}
    cached = data._read_json(path)
    if (cached['base'] != data.BUILD or not re.fullmatch('[1-9][0-9]{4,7}', cached['build'])
            or int(cached['build']) <= int(data.BUILD) or date.fromisoformat(cached['date']) > today
            or not isinstance(cached['changes'], list) or not isinstance(cached['inactive'], list)):
        return {}
    changed = _validate_cards(cached['changes'], known)
    if (len(cached['inactive']) > .05 * (len(known) + len(changed))
            or not set(cached['inactive']) <= known.keys() | changed):
        return {}
    return cached


def _latest_delta(cache_dir, today, known, base_dir):
    root = Path(base_dir) if base_dir else Path(__file__).resolve().parent
    bundled = root / 'data' / f'pool-{PATCH_BUILD}.json'
    best = {}
    for path in (bundled, Path(cache_dir) / CACHE):
        try:
            delta = _read_delta(path, today, known)
            if (delta and (path != bundled or delta['build'] == PATCH_BUILD)
                    and int(delta['build']) > int(best.get('build', data.BUILD))):
                best = delta
        except BAD_PAYLOAD:
            continue
    return best


def load_catalog(snapshot, cache_dir, today, *, base_dir=None):
    """Load the checked catalogue before resolving any external statistical IDs."""
    known = {card['id']: card for card in snapshot['cards']}
    cache = _latest_delta(cache_dir, today, known, base_dir)
    if not cache:
        return
    for card in cache['changes']:
        key = card['id']
        status = known.get(key, {}).get('pool_status', 'outside_known_sets')
        known[key] = dict(card, pool_status=status)
    for key in cache['inactive']:
        known[key]['pool_status'] = 'excluded'
    snapshot['cards'] = list(known.values())
    build = cache['build']
    snapshot['metadata']['sources']['cards'] = dict(
        label='HearthstoneJSON（国服简中/英文）', status='verified', date=cache['date'],
        build=build, url=f'{ROOT}{build}/zhCN/cards.collectible.json')


def refresh_pool(cache_dir, snapshot, today, *, game_dir=None, base_dir=None):
    """Refresh the matching pair of catalogues atomically. Never replace it with partial data."""
    try:
        _, client = client_version(game_dir)
        build = client or _online_build()
        known = {card['id']: card for card in snapshot['cards']}
        previous = _latest_delta(cache_dir, today, known, base_dir)
        if int(build) <= int(previous.get('build', data.BUILD)):
            return []
        updates, inactive = _catalog_delta(build, known, previous)
        data._write_json(Path(cache_dir) / CACHE, dict(base=data.BUILD, build=build, date=today.isoformat(),
                                                       changes=updates, inactive=inactive))
        return []
    except BAD_PAYLOAD as error:
        return [f'卡牌资料未更新，保留上次版本（{type(error).__name__}）']


def apply_pool(snapshot, cache_dir, today):
    """Combine trusted tier entries and current draft evidence, then apply official exceptions."""
    metadata = snapshot['metadata']
    sources = metadata['sources']
    hs = sources.get('hsreplay', {})
    tiers = sources.get('heartharena', {})
    period = hs.get('meta_period_id') or PATCH_PERIOD
    # Replays dated before this patch must not inherit the current install's build.
    patch, client = client_version() if today >= PATCH_DAY else ('', '')
    build = sources.get('cards', {}).get('build') or metadata['build']
    newer_catalog = int(build) > int(PATCH_BUILD)
    catalog_date = sources['cards'].get('date', '')
    changed_season = period != PATCH_PERIOD
    tier_ids = set()
    observed = defaultdict(set)
    restored = defaultdict(set)
    for row in snapshot['stats']:
        if row.get('source') == 'heartharena' and not row.get('tier_alias_of'):
            if not changed_season or tiers.get('date', '') >= hs.get('date', ''):
                tier_ids.add(row['id'])
        elif (row.get('source') == 'hsreplay' and row.get('class_name') in data.CLASSES
              and not row.get('package_only') and not row.get('window_contains_previous_patch')
              and type(row.get('sample_size')) is int and row['sample_size'] > 0):
            observed[row['id']].add(row['class_name'])
            # A later build may reintroduce a card before the next rotation.
            # Exclude attached packages and the day spanning the update.
            if (newer_catalog and row.get('observed_date', '') > catalog_date
                    and row['sample_size'] >= 30 and not row.get('package_key_card_ids')):
                restored[row['id']].add(row['class_name'])
    # Coverage is necessary before demoting the previous rotation. Records in a
    # deck can come from fixed packages, so do not label them as official offers.
    rotate = changed_season and len(observed) >= 300 and set().union(*observed.values()) == set(data.CLASSES)
    use_patch_rules = today >= PATCH_DAY and not rotate
    for card in snapshot['cards']:
        key = card['id']
        if card.get('pool_status') == 'excluded':
            continue
        card.pop('pool_classes', None)
        card.pop('pool_frequency', None)
        if rotate or not changed_season:
            if key in observed:
                card['pool_observed_classes'] = sorted(observed[key])
            else:
                card.pop('pool_observed_classes', None)
        if key in tier_ids:
            card['pool_status'] = 'tier_listed'
        elif key in observed and (rotate or not changed_season) and card.get('pool_status') != 'tier_listed':
            card['pool_status'] = 'rotation_candidate'
        elif rotate and key not in observed:
            card['pool_status'] = 'outside_known_sets'
        if use_patch_rules:
            base = key.removeprefix('CORE_').removeprefix('VAN_')
            if base in REMOVED and key in restored:
                card['pool_status'] = 'rotation_candidate'
                card['pool_classes'] = sorted(restored[key])
            elif base in REMOVED:
                card['pool_status'] = 'removed'
            elif base in RESTRICTED:
                card['pool_classes'] = sorted(set(RESTRICTED[base]).union(restored.get(key, ())))
            elif base in REDUCED:
                card['pool_frequency'] = 'reduced'
    if use_patch_rules:
        sources['blizzard'] = dict(label='国服竞技模式 37.2.2', status='verified', url=PATCH_URL,
                                   date=PATCH_DAY.isoformat())
    stale = bool(client and build != client) or (changed_season and not rotate)
    status = 'stale' if stale else ('verified' if use_patch_rules and build == PATCH_BUILD else 'inferred')
    message = {'verified': '37.2.2 公告与卡牌资料已同步',
               'inferred': '根据竞技场公开数据更新候选，以实际选项为准',
               'stale': '新版本资料待核对，已保留上次卡池'}[status]
    metadata['pool'] = dict(status=status, build=build, client_build=client,
                            patch=patch if client == build else ('37.2.2' if build == PATCH_BUILD else ''),
                            date=sources['cards']['date'], meta_period_id=period, detail=message)
