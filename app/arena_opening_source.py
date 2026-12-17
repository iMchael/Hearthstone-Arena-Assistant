"""Offline snapshots of HSReplay's public Arena opening statistics."""

from collections import Counter
from datetime import timedelta
import json

from arena_data import (CLASSES, GLOBAL_PATCH_CUTOFF, HSREPLAY_META_PERIOD, PATCH,
                        PATCH_REVIEW_DAYS, VERIFIED, _get, _observation, _rate, _read_json,
                        _write_json)


PUBLIC = 'https://hsreplay.net/api/v1/arena'
FILES = {
    'hero_stats': (f'{PUBLIC}/classes_stats/', 'https://hsreplay.net/arena/'),
    'legendary_group_stats': (f'{PUBLIC}/card_packages/free/?ArenaTimestampRangeFilter=LAST_1_DAY',
                              'https://hsreplay.net/arena/legendaries/'),
}
SOURCE = {'hero_stats': 'hsreplay_hero', 'legendary_group_stats': 'hsreplay_legendary'}
DECK_CLASS = {1: 'DEATHKNIGHT', 2: 'DRUID', 3: 'HUNTER', 4: 'MAGE', 5: 'PALADIN', 6: 'PRIEST',
              7: 'ROGUE', 8: 'SHAMAN', 9: 'WARLOCK', 10: 'WARRIOR', 14: 'DEMONHUNTER'}
MODES = {'BGT_ARENA': 'arena', 'BGT_UNDERGROUND_ARENA': 'underground'}


def normalize(body, last_modified, field):
    payload = json.loads(body)
    mode_code, window = (entry.rsplit('.', 1)[-1] for entry in payload['selected_params'])
    stamp = _observation(last_modified)
    mode = MODES.get(mode_code)
    if (mode is None or window != 'LAST_1_DAY' or stamp - timedelta(days=1) < GLOBAL_PATCH_CUTOFF
            or stamp.date() > VERIFIED + timedelta(days=PATCH_REVIEW_DAYS)):
        raise ValueError('统计赛制、日期或采样窗口需要重新核对')
    observed_date = stamp.date().isoformat()
    common = dict(mode=mode, observed_date=observed_date, patch=PATCH, region='GLOBAL', source=SOURCE[field])
    meta = dict(label='HSReplay', url=FILES[field][1], date=observed_date, status='available',
                mode=mode, region='GLOBAL', window_days=1, last_modified=stamp.isoformat())
    entries = []
    if field == 'hero_stats':
        if payload['metadata'].get('is_dual_class') is not False:
            raise ValueError('职业胜率来自双职业赛季')
        for row in payload['data']:
            cls, drafts = DECK_CLASS.get(row['deck_class']), row['num_drafts']
            if cls and type(drafts) is int and drafts > 0:
                entries.append(dict(common, class_name=cls, win_rate=_rate(row['win_rate'] / 100, 'win_rate'),
                                    sample_size=drafts, pick_rate=_rate(row['pick_rate'] / 100, 'pick_rate')))
        if len({row['class_name'] for row in entries}) != len(CLASSES):
            raise ValueError('职业胜率未覆盖全部职业')
    else:
        if payload['metadata'].get('meta_period_id') != HSREPLAY_META_PERIOD:
            raise ValueError('传说套牌发生赛季轮换')
        for cls in CLASSES:
            groups = payload['data'].get(cls, [])
            key_counts = Counter(row['package_key_card_id'] for row in groups)
            for row in groups:
                anchor, members = row['package_key_card_id'], row['package_card_ids']
                if not anchor or not isinstance(members, list) or any(not isinstance(card, str) or not card for card in members):
                    raise ValueError('传说套牌存在无效成员')
                rate = row['win_rate']
                entries.append(dict(common, class_name=cls, anchor_id=anchor, card_ids=[anchor, *members],
                                    unique_anchor=key_counts[anchor] == 1,
                                    win_rate=_rate(rate / 100, 'win_rate') if rate is not None else None))
        if not entries:
            raise ValueError('传说套牌胜率为空')
    return entries, meta


def load_opening(base_dir, cache_dir, today):
    result = {'metadata': {'patch': PATCH, 'sources': {}}, **{field: [] for field in FILES}}
    packaged_path = base_dir / 'data' / 'opening-stats.json'
    try:
        packaged = _read_json(packaged_path)
        if packaged['metadata']['patch'] == PATCH:
            result['card_names'] = packaged.get('card_names', {})
    except (OSError, ValueError, TypeError, KeyError):
        packaged = {}
    for field in FILES:
        candidates = {}
        locations = (packaged_path, cache_dir / f'{SOURCE[field]}-cache.json')
        for path in locations:
            try:
                payload = packaged if path == packaged_path else _read_json(path)
                metadata = payload['metadata']['sources'][SOURCE[field]]
                mode, stamp = metadata['mode'], metadata['date']
                if (payload['metadata']['patch'] != PATCH or mode not in MODES.values()
                        or not (today - timedelta(days=14)).isoformat() <= stamp <= today.isoformat()):
                    continue
                if mode not in candidates or metadata['last_modified'] >= candidates[mode][0]['last_modified']:
                    candidates[mode] = metadata, payload[field]
            except (OSError, ValueError, TypeError, KeyError):
                continue
        for mode, (metadata, rows) in candidates.items():
            result[field].extend(row for row in rows if row.get('mode') == mode)
            result['metadata']['sources'][SOURCE[field]] = metadata
    return result


def refresh_opening(cache_dir):
    errors = []
    for field, (url, _) in FILES.items():
        try:
            body, headers = _get(url, 800_000)
            rows, metadata = normalize(body, headers['Last-Modified'], field)
            target = cache_dir / f'{SOURCE[field]}-cache.json'
            try:
                previous = _read_json(target)['metadata']['sources'][SOURCE[field]]
                if previous['last_modified'] > metadata['last_modified']:
                    continue
            except (OSError, ValueError, TypeError, KeyError):
                pass
            _write_json(target, {'metadata': {'patch': PATCH, 'sources': {SOURCE[field]: metadata}}, field: rows})
        except (OSError, ValueError, TypeError, KeyError) as error:
            errors.append(f'{SOURCE[field]}：{error}')
    return errors
