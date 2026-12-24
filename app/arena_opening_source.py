"""Offline snapshots of HSReplay's public Arena opening statistics."""

from collections import Counter
from datetime import date, datetime, timedelta
from http.client import HTTPException
import json

from arena_data import (CLASSES, GLOBAL_PATCH_CUTOFF, HSREPLAY_META_PERIOD, PATCH,
                        _get, _observation, _rate, _read_json, _today, _write_json)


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


class _SeasonMismatch(ValueError):
    pass


def _percentage(value, field):
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ValueError(f'{field} 不是有效百分数')
    return _rate(value / 100, field)


def normalize(body, last_modified, field, expected_period=HSREPLAY_META_PERIOD, *, verified_groups=None):
    payload = json.loads(body)
    mode_code, window = (entry.rsplit('.', 1)[-1] for entry in payload['selected_params'])
    stamp = _observation(last_modified)
    mode = MODES.get(mode_code)
    if (mode is None or window != 'LAST_1_DAY' or stamp - timedelta(days=1) < GLOBAL_PATCH_CUTOFF
            or stamp.date() > _today()):
        raise ValueError('统计赛制、日期或采样窗口需要重新核对')
    period = payload['metadata'].get('meta_period_id')
    if type(expected_period) is not int or not HSREPLAY_META_PERIOD <= expected_period <= 99999:
        raise _SeasonMismatch('竞技场赛季编号无效')
    if period is None and field == 'hero_stats':
        if expected_period != HSREPLAY_META_PERIOD and (
                not verified_groups or verified_groups.get('meta_period_id') != expected_period
                or verified_groups.get('mode') != mode
                or abs((stamp.date() - date.fromisoformat(verified_groups['date'])).days) > 1):
            raise _SeasonMismatch('尚未确认新赛季的职业统计，保留上次评级')
        period = expected_period
    if type(period) is not int or period != expected_period:
        raise _SeasonMismatch('竞技场统计已轮换，请核对赛季')
    observed_date = stamp.date().isoformat()
    common = dict(mode=mode, observed_date=observed_date, patch=PATCH, region='GLOBAL', source=SOURCE[field])
    meta = dict(label='HSReplay', url=FILES[field][1], date=observed_date, status='available',
                mode=mode, region='GLOBAL', window_days=1, last_modified=stamp.isoformat(),
                meta_period_id=period)
    entries = []
    if field == 'hero_stats':
        if payload['metadata'].get('is_dual_class') is not False:
            raise ValueError('职业胜率来自双职业赛季')
        for row in payload['data']:
            cls, drafts = DECK_CLASS.get(row['deck_class']), row['num_drafts']
            if cls and type(drafts) is int and drafts > 0:
                entry = dict(common, class_name=cls, win_rate=_percentage(row['win_rate'], 'win_rate'),
                             sample_size=drafts, pick_rate=_percentage(row['pick_rate'], 'pick_rate'))
                # Current public data supplies pct_7_plus, which is not a 12-win rate.
                # Accept only explicit per-run outcomes if they become available.
                average = row.get('average_wins', row.get('avg_wins'))
                if type(average) in (float, int) and 0 <= average <= (12 if mode == 'underground' else 5):
                    entry['average_wins'] = average
                twelve = row.get('twelve_win_rate', row.get('pct_12_wins'))
                if mode == 'underground' and type(twelve) in (float, int) and 0 <= twelve <= 100:
                    entry['twelve_win_rate'] = _percentage(twelve, 'twelve_win_rate')
                entries.append(entry)
        if len(entries) != len(CLASSES) or {row['class_name'] for row in entries} != set(CLASSES):
            raise ValueError('职业胜率未覆盖全部职业')
    else:
        for cls in CLASSES:
            groups = payload['data'].get(cls, [])
            key_counts = Counter(row['package_key_card_id'] for row in groups)
            for row in groups:
                anchor, members = row['package_key_card_id'], row['package_card_ids']
                if (not isinstance(anchor, str) or not anchor or not isinstance(members, list) or not members
                        or any(not isinstance(card, str) or not card for card in members)):
                    raise ValueError('传说套牌存在无效成员')
                rate = row['win_rate']
                entries.append(dict(common, class_name=cls, anchor_id=anchor, card_ids=[anchor, *members],
                                    unique_anchor=key_counts[anchor] == 1,
                                    win_rate=_percentage(rate, 'win_rate') if rate is not None else None))
        if not any(row['win_rate'] is not None for row in entries):
            raise ValueError('传说套牌胜率为空')
    return entries, meta


def _snapshot(payload, field, today):
    """Validate a single source as a unit before allowing it to supersede a good copy."""
    source = SOURCE[field]
    patch = payload['metadata']['patch']
    info = payload['metadata']['sources'][source]
    rows = payload[field]
    observed = date.fromisoformat(info['date'])
    stamp = datetime.fromisoformat(info['last_modified'])
    if (not isinstance(patch, str) or not patch or info['mode'] not in MODES.values()
            or observed > today or observed != stamp.date() or stamp.tzinfo is None
            or info.get('status') not in ('available', 'stale') or not isinstance(rows, list) or not rows):
        raise ValueError('开局统计来源或日期无效')
    for row in rows:
        if (row['source'] != source or row.get('window_contains_previous_patch')
                or row['observed_date'] != info['date'] or row['mode'] != info['mode']
                or row['patch'] != patch or row['class_name'] not in CLASSES):
            raise ValueError('开局统计来源与内容不一致')
        if row.get('win_rate') is not None or field == 'hero_stats':
            if type(row['win_rate']) not in (int, float) or not 0 <= row['win_rate'] <= 1:
                raise ValueError('胜率异常')
        if field == 'legendary_group_stats':
            ids = row['card_ids']
            if (not isinstance(ids, list) or len(ids) < 2 or ids[0] != row['anchor_id']
                    or not all(isinstance(item, str) and item for item in ids)):
                raise ValueError('传说套牌成员异常')
    if field == 'hero_stats' and (len(rows) != len(CLASSES) or {r['class_name'] for r in rows} != set(CLASSES)):
        raise ValueError('职业统计不完整')
    if not any(row.get('win_rate') is not None for row in rows):
        raise ValueError('开局胜率为空')
    return stamp, info, rows


def load_opening(base_dir, cache_dir, today, expected_period=HSREPLAY_META_PERIOD):
    result = {'metadata': {'patch': PATCH, 'meta_period_id': expected_period, 'sources': {}},
              **{field: [] for field in FILES}}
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
                stamp, info, rows = _snapshot(payload, field, today)
                mode = info['mode']
                old = (payload['metadata']['patch'] != PATCH
                       or info.get('meta_period_id', HSREPLAY_META_PERIOD) != expected_period)
                priority = (not old, stamp)
                if mode not in candidates or priority >= candidates[mode][0]:
                    candidates[mode] = priority, info, rows, old
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
        for _, metadata, rows, old in candidates.values():
            result[field].extend(dict(row, opening_snapshot=True, previous_season=old) for row in rows)
            result['metadata']['sources'][SOURCE[field]] = metadata
    return result


def refresh_opening(cache_dir, expected_period=HSREPLAY_META_PERIOD):
    errors = []
    verified_groups = None
    # The classes endpoint omits a season ID. Never replace the classes cache
    # with an unversioned response when the packages endpoint reports rotation.
    for field in ('legendary_group_stats', 'hero_stats'):
        url = FILES[field][0]
        try:
            body, headers = _get(url, 800_000)
            rows, metadata = normalize(body, headers['Last-Modified'], field, expected_period,
                                       verified_groups=verified_groups)
            payload = {'metadata': {'patch': PATCH, 'sources': {SOURCE[field]: metadata}}, field: rows}
            stamp, _, _ = _snapshot(payload, field, _today())
            if field == 'legendary_group_stats':
                verified_groups = metadata
            target = cache_dir / f'{SOURCE[field]}-cache.json'
            try:
                previous, info, _ = _snapshot(_read_json(target), field, _today())
                if previous > stamp and info.get('meta_period_id', HSREPLAY_META_PERIOD) == expected_period:
                    continue
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pass
            _write_json(target, payload)
        except _SeasonMismatch as error:
            errors.append(f'{SOURCE[field]}：{error}')
            if field == 'legendary_group_stats':
                errors.append('hsreplay_hero：赛季已变化，保留上次职业统计')
                break
        except (OSError, HTTPException, EOFError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            errors.append(f'{SOURCE[field]}：{error}')
    return errors
