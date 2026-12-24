"""Live arena overlay and Windows tray entry point."""

import argparse
from collections import Counter
from dataclasses import replace
from datetime import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sqlite3
import sys
from threading import Event, Thread
import time

from PIL import Image, ImageDraw

import arena_data
import arena_update
from arena_update_controller import UpdateController
if sys.platform == 'win32':
    from arena_capture import (GameCapture, GameWindowLocator, candidate_at, enable_physical_pixels,
                               fingerprint, foreground_handle, offer_change_columns, offer_fingerprint,
                               pointer_state, sidebar_box)
    from arena_windows import launch_hearthstone, pick_statistics_file, show_error
from arena_constructed import (CONSTRUCTED_SCENES, ClientContext, ConstructedReader, collection_deck,
                               pending_ranked_deck, ranked_deck)
from arena_deck_model import make_deck_model
from arena_draft_tracking import DraftTracker
from arena_log import ArenaLogReader, REDRAFT_PICKS, REDRAFT_TARGET
from arena_opening import hero_recommendations, legendary_recommendations
from arena_rules import build_rules
from scoring import rank_offers


ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('ARENA_ASSISTANT_HOME') or
            (Path(os.environ.get('LOCALAPPDATA') or ROOT) / 'ArenaDraftCompanion'))
CLASSES = {'死亡骑士': 'DEATHKNIGHT', '恶魔猎手': 'DEMONHUNTER', '德鲁伊': 'DRUID', '猎人': 'HUNTER',
           '法师': 'MAGE', '圣骑士': 'PALADIN', '牧师': 'PRIEST', '潜行者': 'ROGUE', '萨满祭司': 'SHAMAN',
           '术士': 'WARLOCK', '战士': 'WARRIOR'}
MODE_LABELS = {'arena': '普通竞技场', 'underground': '地下竞技场'}
CONSTRUCTED_MODES = {'ranked', 'brawl'}
LOBBY_SCENES = {'STARTUP', 'LOGIN', 'HUB'}
MATCH_LABELS = {**MODE_LABELS, 'ranked': '排位对战', 'brawl': '乱斗对战'}
RANKED_NAMES = {
    'cthun-druid': '克苏恩德', 'cthun-warlock': '克苏恩术', 'cthun-warrior': '克苏恩战',
    'cthun-dh': '克苏恩瞎', 'void-cthun-dh': '虚空克苏恩瞎', 'yogg-warrior': '尤格萨隆战',
    'nzoth-warrior': '恩佐斯战', 'nzoth-rogue': '恩佐斯贼', 'nzoth-mech-hunter': '恩佐斯机械猎',
    'blood-dk': '血 DK', 'quest-priest': '任务牧', 'quest-mage': '任务法', 'quest-warrior': '任务战',
    'pirate-warrior': '海盗战', 'burn-mage': '直伤法', 'pure-paladin': '纯净骑', 'holy-paladin': '神圣骑',
    'zoolock': '动物园术', 'shadow-priest': '暗牧', 'lynessa-libram-paladin': '莱妮莎圣契骑',
    'miracle-druid': '奇迹德', 'miracle-rogue': '奇迹贼', 'clone-mech-paladin': '机械骑',
    'mechathun-druid': '机械克苏恩德', 'mill-rogue': '爆牌贼', 'token-dh': '铺场瞎',
    'taunt-warrior': '嘲讽战', 'discolock': '弃牌术', 'even-shaman': '偶数萨',
}
AUTO_SCAN_SECONDS = 6.0
OFFER_RETRY_SECONDS = 1.25
PARTIAL_OFFER_SECONDS = 15.0
PARTIAL_RETRY_SECONDS = 2.0
BATTLE_SEARCH_SECONDS = .45
HERO_CLASSES = ('WARRIOR', 'SHAMAN', 'ROGUE', 'PALADIN', 'HUNTER', 'DRUID', 'WARLOCK',
                'MAGE', 'PRIEST', 'DEMONHUNTER', 'DEATHKNIGHT')
LOG = logging.getLogger('arena_live')
LIVE_STATUS = {
    'waiting': '等待炉石成为前台窗口。切回炉石并进入竞技场选牌。',
    'window_unavailable': '炉石窗口当前无法完整捕获。请恢复窗口并使用窗口或无边框模式。',
    'scanning': '正在读取炉石画面与候选牌…',
    'no_offer': '已捕获炉石画面，暂未确认三张候选牌。请保持选牌画面可见。',
    'scan_exhausted': '本轮牌名尚未确认，正在自动重试。',
    'hero_scanning': '正在读取英雄选项与职业评级…',
    'hero_scan_exhausted': '本轮英雄职业尚未确认，正在自动重试。',
    'changing': '选牌画面发生变化，正在重新识别。',
    'deck_only': '已读取右侧套牌，等待下一组选牌。',
    'capture_error': '当前无法读取游戏画面。请在游戏中切换到窗口或无边框模式。',
    'ocr_error': '文字识别暂不可用。请检查 Windows 简体中文文字识别组件。',
    'paused': '已暂停自动浮层。',
    'hero_needed': '已识别出三张牌，职业尚未确认。可在托盘的「浮层职业」中指定。',
    'overlay_error': '识别成功，浮层未能显示。仍可在面板中填入识别结果。',
    'hero_choice': '已识别英雄选项，悬停可看职业优缺点及高胜率单卡。',
    'legendary_choice': '已识别传说套牌选项，悬停可看统计来源。',
}


def hero_class(card):
    if card and card.startswith('HERO_') and card[5:7].isdigit():
        index = int(card[5:7])
        if 1 <= index <= len(HERO_CLASSES):
            return HERO_CLASSES[index - 1]
    return None


def log_hero(report):
    return hero_class(report.hero_card) if report else None


def plan_battle_position(position, cards, stats=(), *, mode='arena', class_name=None, deck=(), mulligan_rates=None):
    if mode in CONSTRUCTED_MODES:
        stats, mulligan_rates = (), None
    if position.get('mulligan'):
        from arena_mulligan import recommend_mulligan

        plan = recommend_mulligan(position, cards, deck=deck, stats=stats, mode=mode, class_name=class_name)
        if isinstance(first := plan.get('going_first'), bool):
            rates = (mulligan_rates or {}).get((mode, first), {})
            for row in plan['choice_rows']:
                kept, offered = rates.get(row['card_id'], (0, 0))
                row.update(keep_count=kept, keep_samples=offered, keep_source='本机日志',
                           keep_rate=kept / offered if offered else None)
        return plan
    choice = position.get('choice') or {}
    if choice.get('kind') == 'assemble':
        from arena_assemble import recommend_assemble

        return recommend_assemble(position, cards)
    if choice.get('kind') == 'discover' and choice.get('options'):
        from arena_discover import discover_quality, recommend_discover

        profession = class_name or hero_class((position.get('own_hero') or {}).get('card_id'))
        quality = discover_quality(position, cards, stats, class_name=profession, mode=mode)
        return recommend_discover(position, cards, quality=quality)
    from arena_battle_strategy import recommend_turn

    return recommend_turn(position, cards, budget_seconds=BATTLE_SEARCH_SECONDS)


def selection_mode(mode, detection=None, report=None):
    if ((detection and (detection.get('redraft') or detection.get('redraft_edit')))
            or (report and (report.redraft or getattr(report, 'redraft_edit', False)))):
        return 'underground'
    return mode


def legendary_log_phase(report):
    # Arena.log writes a line for preview clicks as well as committed clicks.
    return bool(report and report.drafting and not report.redraft and log_hero(report)
                and len(report.base or ()) <= 4 and len(set(report.picks)) <= 4)


def battle_for_scene(battle, drafting, recognition=None):
    if battle and not battle.active and (drafting or (recognition or {}).get('stage') in {'hero', 'legendary'}):
        return None
    return battle


def update_busy(loading, watcher, phase, frame_info):
    # Hero selection may appear before the first draft log event.
    return (loading or watcher.battle_active.is_set() or watcher.draft_active.is_set()
            or phase == 'redraft_edit' or frame_info is not None)


def visible_battle(battle, scene, drafting, recognition=None):
    if scene not in (None, 'GAMEPLAY'):
        return None
    if battle and battle.mode in CONSTRUCTED_MODES:
        return battle
    return battle_for_scene(battle, drafting, recognition)


def sidebar_for_scene(context, battle, ranked_handoff):
    # Power.log can trail the transition to GAMEPLAY by several polls.
    if context.scene == 'GAMEPLAY':
        return (battle is not None or ranked_handoff is not None
                or context.scene_from in {'DRAFT', 'TOURNAMENT', 'TAVERN_BRAWL'})
    return (context.scene in (None, 'DRAFT', 'TAVERN_BRAWL') or context.scene in CONSTRUCTED_SCENES
            or context.scene in LOBBY_SCENES)


def arena_battle_baseline(battle, tracker, previous):
    """Latch the roster per match, allowing a late confirmed export to correct it."""
    report = tracker.game_log
    if not battle.active or not report or report.phase != 'ACTIVE_DRAFT_DECK' or report.redraft_edit:
        return previous
    if battle.start_ref and Path(battle.start_ref[0]).parent != Path(report.token[0]).parent:
        return previous
    if report.exact_source in {'arena_saved', 'redraft_saved'} and len(report.exact_base or ()) == REDRAFT_TARGET:
        return report.exact_base
    return previous or tracker.verified_deck


def live_status_text(mode, message):
    if mode in CONSTRUCTED_MODES and message in ('waiting', '等待进入竞技场选牌。'):
        detail = '正在读取炉石对局与套牌日志。'
    else:
        detail = LIVE_STATUS.get(message, message)
    return f"{MATCH_LABELS.get(mode, '炉石对战')}  ·  {detail}"


class RankedDeckDisplay:
    """Keep a resolved starting deck for the life of the ranked match."""

    def __init__(self):
        self.match = None
        self.deck = self.source = None

    def resolve(self, context, battle, catalog):
        if battle.match_key != self.match:
            self.match = battle.match_key
            self.deck = self.source = None
        if self.source != 'queue':
            deck, source = ranked_deck(context, battle, catalog)
            if deck is not None and (self.deck is None or source == 'queue'):
                self.deck, self.source = deck, source
                LOG.info('ranked_deck_bound source=%s cards=%d', source, len(deck.cards))
        return self.deck, self.source


def archetype_for_sidebar(inference, cards):
    best = inference.get('best') or {}
    contenders = inference.get('candidates') or ()
    matches = best.get('matched_ids') or (contenders[0].get('matched_ids', ()) if contenders else ())
    evidence = []
    for card_id in matches:
        card = cards.get(card_id, {})
        evidence.append({'id': card_id, 'name': card.get('name') or card.get('name_en') or card_id,
                         'cost': card.get('cost'), 'count': 1})

    def archetype_name(row):
        name = row.get('name')
        return RANKED_NAMES.get(row.get('archetype')) or (name.partition(' with ')[0] if name else None)

    status = inference.get('status')
    labels = {'unknown': '已打出的原始牌暂不符合公开样本中的主流套牌。',
              'stale': '公开样本已过期，可用托盘的「刷新数据」更新。',
              'unavailable': '当前环境没有可用的公开排位套牌样本。',
              'unsupported': '等待确认这局的排位赛制和对手职业。'}
    note = labels.get(status, '等待对手打出更多能区分套路的原始牌。')
    if status == 'ambiguous' and contenders:
        note = '可能的套路包括' + '、'.join(archetype_name(row) for row in contenders[:3]) + '。'
    if status == 'likely':
        note = '按已公开的牌与主流样本推断，实际套牌可能有调整。'
    source = ' · '.join(str(value) for field in ('source', 'mode_label', 'observed_date')
                        if (value := inference.get(field)))
    return {'status': 'likely' if status == 'likely' else 'insufficient', 'name': archetype_name(best),
            'source': source, 'note': note, 'evidence': evidence}


def configure_runtime_log():
    if LOG.handlers:
        return
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(HOME / 'runtime.log', maxBytes=512_000, backupCount=2, encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        LOG.addHandler(handler)
        LOG.setLevel(logging.INFO)
    except OSError:
        LOG.addHandler(logging.NullHandler())


def record_draft_scan(result, reason, generation, *, attempt=None, started=None, stage=None,
                      size=None, detail=None):
    if not LOG.isEnabledFor(logging.INFO):
        return
    event = {'result': result, 'reason': reason, 'generation': generation}
    if attempt is not None:
        event['attempt'] = attempt
    if started is not None:
        event['ms'] = round((time.monotonic() - started) * 1000)
    if stage:
        event['stage'] = stage
    if size:
        event['size'] = size
    if isinstance(detail, dict):
        event['detail'] = detail
    LOG.info('draft_scan %s', json.dumps(event, separators=(',', ':')))


def schedule_repeating(root, interval, name, action):
    import tkinter as tk

    def run():
        try:
            action()
        except Exception:
            LOG.exception('%s recovered after an error', name)
        finally:
            try:
                if root.winfo_exists():
                    root.after(interval, run)
            except tk.TclError:
                pass

    root.after(interval, run)


def evaluate(detection, snapshot, rules, mode, hero_override=None):
    ids = detection['ids']
    confirmed_offers = [(index, card_id) for index, card_id in enumerate(ids) if card_id is not None]
    if not confirmed_offers:
        return None
    hero = hero_override or detection.get('hero')
    generic = False
    if hero is None:
        offered = {card_id for _, card_id in confirmed_offers}
        classes = {card['id']: set(card.get('classes', ())) for card in snapshot['cards'] if card['id'] in offered}
        class_options = [classes[card_id] for _, card_id in confirmed_offers if card_id in classes]
        restricted = [options for options in class_options if options and 'NEUTRAL' not in options]
        if len(class_options) == len(confirmed_offers) and restricted:
            shared = set.intersection(*restricted)
            if len(shared) == 1:
                hero = shared.pop()
        elif len(class_options) == len(confirmed_offers) and all('NEUTRAL' in options for options in class_options):
            hero, generic = 'NEUTRAL', True
    if hero not in CLASSES.values() and not generic:
        return None
    offers = [[card_id] for _, card_id in confirmed_offers]
    confirmed = detection.get('deck')
    if confirmed is None:
        confirmed = detection.get('visible_deck') or []
    deck = list(confirmed) if len(confirmed) <= 40 else []
    rows = rank_offers(offers, deck, snapshot['cards'], snapshot['stats'], rules,
                      class_name=hero, mode=selection_mode(mode, detection), deck_size=max(30, len(deck) + 1))
    scores = [dict(score=None, recommended=False) for _ in ids]
    for row in rows:
        card = row['cards'][0]
        if card['known_card'] or card['has_evidence']:
            index, _ = confirmed_offers[row['offer_index']]
            scores[index]['score'] = row['score']
    if (not detection.get('partial') and all(row['score'] is not None for row in scores)
            and len(rows) > 1 and rows[0]['score'] > rows[1]['score']):
        index, _ = confirmed_offers[rows[0]['offer_index']]
        scores[index]['recommended'] = True
    if generic:
        for row in scores:
            if row['score'] is not None:
                row['badge_text'] = '通用推荐' if row['recommended'] else '通用评分'
    metadata = snapshot.get('metadata', {})
    sources = metadata.get('sources', {})
    for provider in ('hsreplay', 'heartharena'):
        info = sources.get(provider, {})
        if provider == 'hsreplay' and info.get('mode') != selection_mode(mode, detection):
            continue
        if info.get('date') and (provider in metadata.get('stats_refresh_failed', ())
                                 or info.get('status') == 'stale'):
            for row in scores:
                if row['score'] is not None:
                    prefix = '推荐' if row['recommended'] else '参考'
                    row['badge_text'] = f"{prefix} · {info['date'][5:]}"
            break
    return scores


def history_signature(directory):
    root = Path(directory) / 'Logs'
    files = sorted(path for folder in root.glob('Hearthstone_*')
                   for name in ('Arena.log', 'Decks.log', 'Power.log') if (path := folder / name).is_file())
    return tuple((path, stat.st_size, stat.st_mtime_ns) for path in files if (stat := path.stat()))


def history_offer(report, recognition, scores, picked_before, deck_count, when):
    if (not report or not report.drafting or not scores or len(scores) != len(recognition['ids'])
            or any(not card_id or row['score'] is None for card_id, row in zip(recognition['ids'], scores))):
        return None
    redraft = bool(recognition.get('redraft') or report.redraft)
    return {'run_id': str(report.token[1]), 'stage': 'redraft' if redraft else 'initial',
            'cycle': report.redraft_at if redraft else None, 'count': deck_count, 'at': when,
            'deck_before': list(picked_before),
            'options': [{'ids': [card_id], 'score': score['score']}
                        for card_id, score in zip(recognition['ids'], scores)]}


def history_pick(report, offer, added, deck, count, phase, when):
    if not report or count is None:
        return None
    stage = 'redraft' if report.redraft or phase == 'redraft_edit' else 'initial'
    cycle = report.redraft_at if stage == 'redraft' else None
    matching = (offer and offer['run_id'] == str(report.token[1]) and offer['stage'] == stage
                and offer['cycle'] == cycle and offer['count'] == count - 1)
    finished_draft = (not report.drafting and stage == 'initial' and report.phase == 'ACTIVE_DRAFT_DECK'
                      and report.redraft_at is None and report.exact_base and len(report.exact_base) == count == 30)
    finished_redraft = phase == 'redraft_edit' and len(deck) == count == 35
    if finished_draft or finished_redraft:
        if not matching or len(offer['deck_before']) != count - 1:
            return None
        previous = Counter(offer['deck_before'])
        confirmed_deck = Counter(report.exact_base if finished_draft else deck)
        if not previous <= confirmed_deck:
            return None
        added = tuple((confirmed_deck - previous).elements())
    elif not report.drafting or not added:
        return None
    options = offer['options'] if matching and len(added) == 1 and any(
        choice['ids'] == list(added) for choice in offer['options']) else []
    if (finished_draft or finished_redraft) and not options:
        return None
    pick_id = f'live:{report.token[1]}:{stage}:{cycle}:{count}'
    return {'id': pick_id, 'pick_id': pick_id, 'at': when, 'stage': stage, 'confirmed': True,
            'selected': list(added), 'options': options, 'offers_verified': bool(options),
            'score_source': '选牌时本机评分' if options else None}


def opening_rows(detection, snapshot, rules, mode, hero=None):
    opening = snapshot.get('opening', {})
    choosing_hero = detection['stage'] == 'hero'
    if choosing_hero:
        def recommend(stat_mode):
            return hero_recommendations(detection['ids'], snapshot, mode=stat_mode, opening_stats=opening)
    else:
        hero = hero or detection.get('hero')

        def recommend(stat_mode):
            return legendary_recommendations(detection.get('groups') or detection['ids'], snapshot,
                                             class_name=hero, mode=stat_mode, opening_stats=opening, rules=rules)

    rows = recommend(mode)
    comparison = False
    if choosing_hero and mode == 'arena' and rows and all(row['win_rate'] is None for row in rows):
        alternate = recommend('underground')
        if any(row['win_rate'] is not None for row in alternate):
            rows = alternate
            comparison = True
    if choosing_hero and (mode == 'underground' or comparison):
        for row in rows:
            personal = snapshot.get('personal_stats', {}).get(row['class_name'])
            if personal:
                row['personal_stats'] = personal
    return rows, comparison


def opening_badges(detection, rows, comparison):
    choosing_hero = detection['stage'] == 'hero'
    has_unknown = any(row['win_rate'] is None for row in rows)
    badges = []
    for row in rows:
        score = '胜率未知'
        metric = row['stat_label'] if row['win_rate'] is not None else ('职业统计' if choosing_hero else '套牌统计')
        if row['win_rate'] is not None:
            score = f"{row['win_rate']:.2%}"
            if comparison:
                score = f'地下 {score}'
        badge = ('已知首选' if has_unknown else '推荐') if row['recommended'] else None
        if choosing_hero and type(rank := row.get('rank')) is int:
            priority = {1: '首选', 2: '次选'}.get(rank, f'第{rank}')
            if row.get('rank_tied'):
                priority = f'并列第{rank}'
            badge = f'参考{priority}' if comparison else priority
        elif not choosing_hero and row['win_rate'] is None and row.get('selection_reason'):
            badge = '看理由'
        reference, observed = row.get('reference'), row.get('observed_date')
        if observed:
            metric += f' · {observed}'
        stamp = observed[5:].replace('-', '/') if reference and observed else ''
        if stamp and choosing_hero:
            short = '待核' if reference == '卡池待核' else reference
            badge = f"{short} {stamp}" + (f" {badge.replace('参考', '')}" if badge else '')
        notice = []
        if comparison:
            notice.append('此处四项均参考地下竞技场数据。')
        if reference:
            notice.append({'旧版': '旧版本或旧赛季统计，仅供参考。', '卡池待核': '卡池待核对，沿用上次评级。',
                           '过期': '统计已过期，沿用上次评级。', '缓存': '刷新未成功，显示上次统计。',
                           '历史': '显示上次统计。'}.get(reference, '历史统计，仅供参考。'))
        if choosing_hero and (row.get('average_wins_estimated') or row.get('twelve_win_rate_estimated')):
            notice.append(f"按每局胜率相同、{row['win_cap']} 胜或 {row['loss_cap']} 负结束估算，未计入补选和对手强度变化。")
        details = []
        if choosing_hero and (personal := row.get('personal_stats')) and personal.get('runs'):
            details.append(f"本机近90天 · {personal['runs']}轮 · 均胜{personal['average_wins']:.2f} · "
                           f"12胜率{personal['twelve_win_rate']:.2%}")
        if comparison:
            details.append('普通竞技场暂无同赛制数据 · 以下为地下竞技场参考')
        if row.get('scope') and row.get('source_label'):
            details.append(f"{row['source_label']} · {row['scope']}")
            details.append(f"截至 {row['observed_date']}")
        if row.get('sample_size') is not None:
            unit = '次竞技场征程' if choosing_hero else '局'
            details.append(f"样本 {row['sample_size']:,} {unit}")
        if choosing_hero and row.get('pick_rate') is not None:
            details.append(f"职业选取率 {row['pick_rate']:.2%}")
        if choosing_hero and type(format_rank := row.get('format_rank')) is int:
            tied = '并列' if row.get('format_rank_tied') else ''
            total = f"/{row['rating_total']}" if row.get('rating_total') else ''
            details.append(f"{row.get('format', '当前赛制')}胜率{tied}第 {format_rank}{total} 名")
            if row.get('rating') == 'S':
                details.append('S 级仅授予胜率最高的达标职业 · 至少 100 次选秀')
                if tied:
                    details.append('同胜率优先授予样本量较大的职业')
        if choosing_hero and row.get('top_cards'):
            details.append('职业牌按含该牌套牌胜率排列 · 每张至少 100 局')
        if row.get('match_kind') == 'unique_anchor':
            details.append('按该职业当前数据中唯一的传说主牌匹配')
        names = row.get('package_names') or row.get('card_names') or ()
        if not choosing_hero and len(names) > 1:
            details.insert(0, '附带 ' + '、'.join(names[1:]))
        badge_data = dict(
            name=row['name'], score=score, metric=metric, recommended=row['recommended'],
            badge_text=badge, kind='hero' if choosing_hero else 'package',
            summary=''.join(notice) + (row.get('selection_reason') or ''),
            strengths=[row[k] for k in ('control', 'board', 'buffs') if row.get(k)],
            weaknesses=[row['weakness']] if row.get('weakness') else [],
            top_cards=[f"{card['name']}  {card['win_rate']:.2%}" for card in row.get('top_cards', ())],
            details=details,
        )
        if choosing_hero:
            hitboxes = detection.get('hitboxes') or ()
            index = row.get('offer_index', len(badges))
            if 0 <= index < len(hitboxes):
                _, top, _, bottom = hitboxes[index]
                badge_data['metrics_y'] = round(bottom + (bottom - top) * .235)
            pick = row.get('pick_rate')
            averages = row.get('average_wins')
            longest = row.get('twelve_win_rate')
            prefix = '地下' if comparison else ''
            average_label = '估算均胜场' if row.get('average_wins_estimated') else '均胜场'
            twelve_label = '估算12胜率' if row.get('twelve_win_rate_estimated') else '12胜率'
            missing = '不适用' if row.get('win_cap') == 5 else '—'
            badge_data.update(hero_layout=True, rating=row.get('rating'), stats_band=(
                (f'{prefix}胜率', f"{row['win_rate']:.2%}" if row['win_rate'] is not None else '—'),
                (f'{prefix}选取率', f'{pick:.2%}' if pick is not None else '—'),
                (average_label, f'{averages:.2f}' if averages is not None else '—'),
                (twelve_label, f'{longest:.2%}' if longest is not None else missing),
            ))
        else:
            pick = row.get('pick_rate')
            win = row['win_rate']
            badge_data['package_metrics'] = (
                (f'旧 {stamp} 胜率' if stamp else '胜率', f'{win:.2%}' if win is not None else '—'),
                ('选取率', f'{pick:.2%}' if pick is not None else '—'),
            )
            if pick is None:
                details.append('当前来源未提供传说团队选取率')
        badges.append(badge_data)
    return badges


def opening_hover(client, hitboxes, point):
    if point is None:
        return None
    x, y = point[0] - client.box[0], point[1] - client.box[1]
    return next((i for i, (left, top, right, bottom) in enumerate(hitboxes)
                 if left <= x < right and top <= y < bottom), None)


def _icon():
    canvas = Image.new('RGBA', (64, 64))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((4, 11, 60, 53), radius=17, fill='#203039', outline='#a5dedb', width=3)
    draw.rounded_rectangle((16, 28, 23, 36), radius=3, fill='#dce6e8')
    draw.rounded_rectangle((28, 23, 35, 41), radius=3, fill='#b7eee5')
    draw.rounded_rectangle((40, 28, 47, 36), radius=3, fill='#dce6e8')
    return canvas


def load_settings():
    try:
        state = json.loads((HOME / 'live-settings.json').read_text(encoding='utf-8'))
        mode, hero = state.get('mode'), state.get('hero')
        return (mode if isinstance(mode, str) and mode in MODE_LABELS else 'arena',
                hero if hero in CLASSES.values() else None)
    except (OSError, ValueError, AttributeError):
        return 'arena', None


def save_settings(mode, hero):
    HOME.mkdir(parents=True, exist_ok=True)
    temporary = HOME / f'live-settings.{os.getpid()}.tmp'
    temporary.write_text(json.dumps({'mode': mode, 'hero': hero}), encoding='utf-8')
    temporary.replace(HOME / 'live-settings.json')


def load_floating_layout(path):
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        document = {}
    layout = {}
    for side in ('sidebar', 'strategy'):
        values = document.get(side) if isinstance(document, dict) else None
        values = values if isinstance(values, dict) else {}
        box = values.get('box')
        valid = (isinstance(box, list) and len(box) == 4 and all(type(point) is int and abs(point) < 100000 for point in box)
                 and box[0] + 150 <= box[2] and box[1] + 150 <= box[3])
        layout[side] = {'enabled': values.get('enabled') is not False, 'box': tuple(box) if valid else None}
    return layout


def write_floating_layout(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    temporary.write_text(json.dumps(value), encoding='utf-8')
    temporary.replace(path)


def offer_identity(detection):
    redraft = bool(detection.get('redraft'))
    index = detection.get('redraft_index')
    if not (redraft and detection.get('redraft_total') == REDRAFT_PICKS
            and type(index) is int and 1 <= index <= REDRAFT_PICKS):
        index = None
    return detection.get('stage'), redraft, tuple(detection['ids']), index


def offer_deck_count(detection, count):
    round_index = offer_identity(detection)[3]
    if round_index is not None:
        # The visible next offer can arrive before the deck refresh for its prior pick.
        return max(count or 0, REDRAFT_TARGET + round_index - 1)
    return count


def same_draft_window(previous, current):
    if previous is None or current is None or previous.hwnd != current.hwnd:
        return False
    return tuple(end - start for start, end in zip(previous.box, previous.box[2:])) == tuple(
        end - start for start, end in zip(current.box, current.box[2:]))


def capture_window_key(camera, client):
    identity = getattr(camera, 'last_process', None)
    return identity if isinstance(identity, tuple) and len(identity) == 2 and identity[0] == client.hwnd else (client.hwnd, None)


def arena_log_rotated(previous, directory):
    """Ignore temporary reads within the same Hearthstone log folder."""
    if previous is None:
        return False
    try:
        sessions = (Path(directory) / 'Logs').glob('Hearthstone_*')
        latest = max(sessions, key=lambda folder: folder.name, default=None)
    except OSError:
        return False
    return latest is not None and latest != Path(previous.token[0]).parent


def pointer_obscures_offer(client, detection, point):
    if point is None or not detection.get('anchors'):
        return False
    if detection.get('hitboxes'):
        hovering = opening_hover(client, detection['hitboxes'], point) is not None
    else:
        hovering = candidate_at(client, detection['anchors'], point) is not None
    left, top, right, bottom = client.box
    rail_start = left + detection['anchors'][-1][0] + .14 * (bottom - top)
    return hovering or (rail_start <= point[0] < right and top <= point[1] < bottom)


class CaptureLoop:
    def __init__(self, recognizer, results, paused, opening=None):
        self.recognizer = recognizer
        self.opening = opening
        self.results = results
        self.paused = paused
        self.stop = Event()
        self.hero_override = None
        self.offer_request = (0, None, None)
        self.last_selection_click = float('-inf')
        self.last_status = None
        self.game_directory = None
        self.draft_active = Event()
        self.candidate_ocr = Event()
        self.deck_retry = Event()
        self.deck_recovery = None
        self.deck_run = None
        self.redraft_progress = None
        self.offer_layout = None
        self.deck_incomplete = True
        self.deck_context = (False, None)
        self.battle_active = Event()
        self.mulligan_request = None
        self.redraft_edit = Event()
        self.cut_context = ((), None)
        self.window_first = False
        self.opening_legendary = False
        self.scene = None

    def draft_on_screen(self):
        return self.scene in (None, 'DRAFT')

    def rescan(self, *, previous=None, deck_count=None, commit=False):
        retired = (offer_identity(previous) if previous is not None else self.offer_request[1]) if commit else None
        if commit and previous is None and deck_count is None:
            deck_count = self.offer_request[2]
        self.offer_request = (self.offer_request[0] + 1, retired, deck_count)

    def status(self, value):
        if value != self.last_status:
            self.last_status = value
            self.results.put(('status', value))

    def _offer_geometry(self, frame):
        from arena_vision import locate_offer

        hero = self.opening is not None and self.opening.may_detect(frame, stage='hero')
        anchors = None if hero else locate_offer(frame)
        legendary = self.opening is not None and not (hero or anchors) and self.opening.may_detect(
            frame, stage='legendary')
        return hero, anchors, legendary

    def _recognize_offer(self, frame, now, deadline, *, allow_partial=False):
        stage = None
        if self.opening is not None:
            if self.opening.may_detect(frame, stage='hero'):
                stage = 'hero'
            elif (self.opening_legendary or not self.draft_active.is_set()
                  ) and self.opening.may_detect(frame, stage='legendary'):
                stage = 'legendary'
        if stage:
            selected = self.opening.recognize(frame, class_name=self.hero_override, stage=stage,
                                              deadline=min(deadline, now + 2.2))
            if selected or stage == 'hero':
                return selected, stage
        options = {'allow_partial': True} if allow_partial else {}
        selected = self.recognizer.recognize(frame, class_name=self.hero_override, include_deck=False,
                                             deadline=deadline, **options)
        if (selected and not selected.get('partial') and self.opening is not None
                and not selected.get('redraft') and selected.get('deck_count') == 0):
            selected = self.opening.from_card_offer(selected, frame.size) or selected
        return selected, None

    def run(self):
        from arena_mulligan_overlay import locate_mulligan_anchors

        enable_physical_pixels()
        camera = GameCapture()
        last_window = None
        last_size = None
        last_redraft_round = None
        request = None
        held = held_stamp = None
        probe = inspected = pending_identity = exhausted = None
        unavailable = None
        steady = 0
        scan_started = None
        waiting_since = None
        attempt = 0
        retrying = False
        next_ocr = 0.0
        next_layout_probe = 0.0
        retired = None
        retired_count = None
        captured_mulligan = None
        next_mulligan_capture = 0.0
        while not self.stop.wait(.14):
            try:
                playing = self.battle_active.is_set()
                editing = self.redraft_edit.is_set()
                if playing and not self.paused.is_set() and (opening := self.mulligan_request):
                    now = time.monotonic()
                    if now >= next_mulligan_capture:
                        next_mulligan_capture = now + .25
                        mulligan_client = camera.active()
                        layout_key = opening, mulligan_client
                        if mulligan_client and layout_key != captured_mulligan:
                            pixels = camera.grab(mulligan_client)
                            if pixels is not None and (anchors := locate_mulligan_anchors(pixels, opening[-1])):
                                if opening == self.mulligan_request and camera.active() == mulligan_client:
                                    self.results.put(('mulligan_view', (opening, mulligan_client, pixels, anchors)))
                                    captured_mulligan = layout_key
                outside_draft = not self.draft_on_screen()
                client = None if self.paused.is_set() or playing or editing or outside_draft else camera.active()
                if client is None:
                    self.status('对局进行中 · 右侧记牌器正在记录。' if playing else
                                '地下竞技场重选 · 右侧显示建议剔除的牌。' if editing else
                                'paused' if self.paused.is_set() else '等待进入竞技场选牌。' if outside_draft else camera.status)
                    # The UI hides the overlay out of focus. Retain confirmed IDs
                    # and scores so returning to the same client is immediate.
                    if (playing or editing or outside_draft) and request is not None:
                        held = held_stamp = None
                        self.offer_layout = None
                        request = None
                    continue
                directory = getattr(camera, 'game_directory', None)
                if directory:
                    self.game_directory = directory
                current = self.offer_request
                window = capture_window_key(camera, client)
                draft_run = self.deck_run
                redraft_progress = self.redraft_progress
                expected_round = redraft_progress[1] if redraft_progress and redraft_progress[0] == draft_run else None
                held_round = offer_identity(held)[3] if held is not None and expected_round is not None else None
                prior_round = held_round if held_round is not None else last_redraft_round
                redraft_advanced = expected_round is not None and prior_round is not None and prior_round < expected_round
                window_changed = last_window is not None and window != last_window
                if window_changed or redraft_advanced:
                    self.window_first = False
                preferred_window = self.window_first
                frame = camera.grab(client, window_first=preferred_window, require_preferred=True)
                tried_alternate = frame is None
                if frame is None:
                    preferred_window = not preferred_window
                    frame = camera.grab(client, window_first=preferred_window, require_preferred=True)
                    if frame is None:
                        if redraft_advanced:
                            held = held_stamp = request = None
                            self.offer_layout = None
                            self.results.put(('hide', current[0]))
                        self.status('capture_error')
                        continue
                resized = last_size is not None and last_size != frame.size
                if window != last_window or current != request or resized or redraft_advanced:
                    held = held_stamp = None
                    self.offer_layout = None
                    self.results.put(('hide', current[0]))
                    last_window, last_size, request = window, frame.size, current
                    probe = inspected = pending_identity = exhausted = None
                    unavailable, next_layout_probe = None, 0.0
                    steady, scan_started, waiting_since, next_ocr = 0, None, None, 0.0
                    retired, retired_count = (None, None) if window_changed else current[1:]
                    retrying = retired is not None
                    if window_changed:
                        self.last_selection_click = float('-inf')
                last_redraft_round = expected_round

                now = time.monotonic()
                locked_layout = held is not None and held_stamp is not None
                stamp = offer_fingerprint(frame, held['anchors']) if locked_layout else fingerprint(frame)
                if (not locked_layout and unavailable is not None and now < next_layout_probe
                        and not offer_change_columns(unavailable, stamp)):
                    continue
                changed = offer_change_columns(held_stamp, stamp) if locked_layout else set()
                rechecking_partial = bool(locked_layout and held.get('partial') and not changed)
                obscured = False
                if rechecking_partial:
                    if now < next_ocr or pointer_obscures_offer(client, held, pointer_state()[0]):
                        continue
                elif locked_layout:
                    if not changed:
                        probe = inspected = pending_identity = None
                        steady = 0
                        continue
                    opening_changed = held.get('stage') in {'hero', 'legendary'} and len(changed) >= 2
                    obscured = (not opening_changed and now - self.last_selection_click > 3
                                and pointer_obscures_offer(client, held, pointer_state()[0]))
                    if obscured and len(changed) < 3:
                        probe = pending_identity = None
                        steady = 0
                        continue
                    if inspected is not None and not offer_change_columns(inspected, stamp):
                        continue
                    if probe is None or offer_change_columns(probe, stamp):
                        probe, steady, pending_identity = stamp, 1, None
                        continue
                    steady += 1
                    if steady < 2:
                        continue
                elif exhausted is not None and now < next_ocr:
                    if not offer_change_columns(exhausted, stamp):
                        continue
                    # A genuinely changed scene can skip the cooldown. Check
                    # its geometry before treating an alternate blank capture
                    # as new evidence and clearing the existing scan budget.

                if now < next_ocr and exhausted is None:
                    continue
                hero_scene, anchors, legendary_scene = self._offer_geometry(frame)
                visible_layout = bool(hero_scene or anchors or legendary_scene)
                should_recover = self.draft_active.is_set() or locked_layout or preferred_window
                if not visible_layout and should_recover and not tried_alternate:
                    alternate = camera.grab(client, window_first=not preferred_window, require_preferred=True)
                    if alternate is not None and alternate.size == frame.size:
                        alt_hero, alt_anchors, alt_legendary = self._offer_geometry(alternate)
                        if alt_hero or alt_anchors or alt_legendary:
                            self.window_first = preferred_window = not preferred_window
                            if locked_layout:
                                # Recompute the held offer's visual comparison with
                                # a fresh frame from this source before replacing it.
                                continue
                            frame = alternate
                            stamp = fingerprint(frame)
                            hero_scene, anchors, legendary_scene = alt_hero, alt_anchors, alt_legendary
                            visible_layout = True
                if not visible_layout and should_recover and not locked_layout:
                    if self.draft_active.is_set():
                        record_draft_scan('retry', 'capture_layout_unavailable', request[0], attempt=attempt,
                                          started=waiting_since, size=frame.size,
                                          detail={'preferred': 'window' if preferred_window else 'screen'})
                    unavailable, next_layout_probe = stamp, now + .40
                    continue
                if visible_layout:
                    self.window_first = preferred_window
                unavailable = None
                if locked_layout and len(changed) == 3 and not visible_layout:
                    # A menu can reuse the same game HWND. Retire its old
                    # position evidence once both capture sources lose the scene.
                    held = held_stamp = probe = inspected = pending_identity = None
                    exhausted = fingerprint(frame)
                    retired = retired_count = scan_started = waiting_since = None
                    steady, next_ocr, retrying = 0, now + OFFER_RETRY_SECONDS, False
                    self.offer_layout = None
                    self.results.put(('hide', request[0]))
                    self.status('deck_only' if self.draft_active.is_set() else 'no_offer')
                    continue
                if exhausted is not None:
                    if now < next_ocr and not offer_change_columns(exhausted, stamp):
                        continue
                    exhausted, scan_started, next_ocr = None, None, 0.0
                    retrying = True
                visible_offer = visible_layout or self.draft_active.is_set()
                if not locked_layout and visible_offer:
                    self.status('hero_scanning' if hero_scene else 'scanning')
                    scan_started = scan_started if scan_started is not None else now
                    waiting_since = waiting_since if waiting_since is not None else now
                    self.results.put(('scan', (request[0], client, frame, anchors, waiting_since, retrying, hero_scene)))
                deadline = (scan_started if scan_started is not None else now) + AUTO_SCAN_SECONDS
                allow_partial = rechecking_partial or (waiting_since is not None
                                                       and now - waiting_since >= PARTIAL_OFFER_SECONDS)
                if now >= deadline and allow_partial:
                    scan_started = now
                    deadline = now + AUTO_SCAN_SECONDS
                if now >= deadline:
                    exhausted = stamp
                    next_ocr = now + OFFER_RETRY_SECONDS
                    record_draft_scan('retry', 'retry_budget_elapsed', request[0], attempt=attempt,
                                      started=waiting_since, size=frame.size)
                    self.status('hero_scan_exhausted' if hero_scene else 'scan_exhausted')
                    continue
                if allow_partial and not hero_scene and not legendary_scene:
                    deadline = min(deadline, now + PARTIAL_RETRY_SECONDS)
                elif waiting_since is not None and not hero_scene and not legendary_scene:
                    deadline = min(deadline, waiting_since + PARTIAL_OFFER_SECONDS)
                attempt += 1
                self.candidate_ocr.set()
                try:
                    selected, stage = self._recognize_offer(frame, now, deadline, allow_partial=allow_partial)
                finally:
                    self.candidate_ocr.clear()
                if (camera.active() != client or capture_window_key(camera, client) != window or self.paused.is_set()
                        or self.offer_request != request or self.deck_run != draft_run
                        or self.redraft_progress != redraft_progress):
                    if visible_offer:
                        record_draft_scan('discarded', 'capture_context_changed', request[0], attempt=attempt,
                                          started=now, stage=stage, size=frame.size)
                    continue
                next_ocr = time.monotonic() + (PARTIAL_RETRY_SECONDS if rechecking_partial else
                                                .25 if anchors or stage else .40)
                if not selected:
                    if visible_offer or stage:
                        diagnostic = getattr(self.recognizer, 'last_offer_failure', None) if not stage else None
                        reason = diagnostic.get('reason') if isinstance(diagnostic, dict) else None
                        reason = reason or ('deadline' if time.monotonic() >= deadline
                                            else 'opening_ocr_unconfirmed' if stage else 'offer_unconfirmed')
                        record_draft_scan('retry', reason, request[0], attempt=attempt,
                                          started=now, stage=stage, size=frame.size, detail=diagnostic)
                    if rechecking_partial:
                        continue
                    if locked_layout:
                        if ((opening_changed or len(changed) >= 2) and now - self.last_selection_click <= 6
                                or held.get('partial') and len(changed) >= 2 and visible_layout and not obscured):
                            held = held_stamp = None
                            probe = inspected = pending_identity = None
                            scan_started, retrying = now, True
                            waiting_since = now
                            self.offer_layout = None
                            self.results.put(('hide', request[0]))
                            self.results.put(('scan', (request[0], client, frame, anchors, now, True, hero_scene)))
                            continue
                        if len(changed) == 3 and (anchors or stage):
                            # A new stable three-card scene can fail one OCR
                            # attempt during the transition. Leave it eligible
                            # for a fresh read without discarding the old UI.
                            next_ocr = time.monotonic() + .65
                            continue
                        # An unreadable tooltip or another transient change does
                        # not replace a scored offer or display the scan notice.
                        inspected = stamp
                        pending_identity = None
                        continue
                    if scan_started is not None and time.monotonic() >= deadline:
                        exhausted = stamp
                        next_ocr = time.monotonic() + OFFER_RETRY_SECONDS
                        self.status('hero_scan_exhausted' if stage == 'hero' else 'scan_exhausted')
                    elif stage == 'hero':
                        self.status('hero_scanning')
                    else:
                        self.status('ocr_error' if getattr(self.recognizer, 'ocr_failed', False) else 'no_offer')
                    continue

                identity = offer_identity(selected)
                round_index = identity[3]
                previous_round = retired[3] if retired is not None else None
                # The deck count can catch up after the next offer is already visible.
                # A commit to the start of this round cannot retire the round itself.
                current_round = (expected_round is not None and round_index == expected_round
                                 and (retired_count is None or retired_count <= offer_deck_count(selected, None)))
                passed_round = expected_round is not None and not identity[1]
                if round_index is not None:
                    passed_round |= expected_round is not None and round_index < expected_round
                    passed_round |= previous_round is not None and (round_index < previous_round
                                                                    or round_index == previous_round and not current_round)
                if passed_round:
                    self.window_first = False
                    record_draft_scan('discarded', 'redraft_round_outdated', request[0], attempt=attempt,
                                      started=now, stage='redraft', size=frame.size,
                                      detail={'observed': round_index, 'expected': expected_round,
                                              'retired': previous_round, 'retired_count': retired_count})
                    continue

                # Prefer the current foreground. With no readable desktop
                # layout, a second independent window grab requires agreement
                # with both the candidate positions and the current game log.
                fresh = camera.grab(client, require_preferred=True)
                if (camera.active() != client or self.offer_request != request or self.deck_run != draft_run
                        or self.redraft_progress != redraft_progress or self.paused.is_set()
                        or capture_window_key(camera, client) != window):
                    record_draft_scan('discarded', 'capture_context_changed', request[0], attempt=attempt, started=now,
                                      stage=stage, size=frame.size)
                    continue
                if fresh is not None and fresh.size != frame.size:
                    fresh = None
                original_stamp = offer_fingerprint(frame, selected['anchors'])
                selected_stamp = offer_fingerprint(fresh, selected['anchors']) if fresh is not None else None
                motion = offer_change_columns(original_stamp, selected_stamp) if selected_stamp is not None else set()
                allowed_motion = 0 if preferred_window or locked_layout or retired is not None else 1
                foreground_verified = fresh is not None
                if preferred_window:
                    foreground_verified = fresh is not None and any(self._offer_geometry(fresh))
                    if foreground_verified:
                        self.window_first = False
                    elif not foreground_verified and round_index is not None and round_index == expected_round:
                        verified = camera.grab(client, window_first=True, require_preferred=True)
                        if (verified is not None and verified.size == frame.size
                                and self.offer_request == request and self.deck_run == draft_run
                                and self.redraft_progress == redraft_progress and not self.paused.is_set()
                                and capture_window_key(camera, client) == window):
                            verified_stamp = offer_fingerprint(verified, selected['anchors'])
                            if not offer_change_columns(original_stamp, verified_stamp) and any(self._offer_geometry(verified)):
                                fresh, selected_stamp, motion, foreground_verified = verified, verified_stamp, set(), True
                if (not foreground_verified or len(motion) > allowed_motion
                        or stage and not self.opening.may_detect(fresh, stage=stage)):
                    reason = 'offer_changed_during_scan' if foreground_verified else 'confirmation_layout_unavailable'
                    record_draft_scan('discarded', reason, request[0], attempt=attempt,
                                      started=now, stage=stage, size=frame.size,
                                      detail={'changed_columns': sorted(index + 1 for index in motion)})
                    continue
                if (retired is not None and not current_round and identity[:3] == retired[:3]
                        and (round_index == retired[3] or None in (round_index, retired[3]))):
                    confirmed_count = selected.get('deck_count')
                    if retired_count is None or type(confirmed_count) is not int or confirmed_count < retired_count:
                        record_draft_scan('discarded', 'previous_offer_still_visible', request[0], attempt=attempt,
                                          started=now, stage=stage, size=frame.size)
                        if locked_layout:
                            inspected = stamp
                        else:
                            exhausted = stamp
                            next_ocr = time.monotonic() + OFFER_RETRY_SECONDS
                            retrying = True
                        continue
                if rechecking_partial:
                    old_ids = offer_identity(held)[2]
                    if selected.get('partial') and (sum(bool(card) for card in identity[2]) <= sum(bool(card) for card in old_ids)
                            or any(old and old != new for old, new in zip(old_ids, identity[2]))):
                        continue
                elif locked_layout:
                    old_identity = offer_identity(held)
                    if (old_identity[:3] == identity[:3] and (round_index == old_identity[3] or round_index is None)
                            or round_index is not None and old_identity[3] is not None and round_index < old_identity[3]):
                        inspected, pending_identity = stamp, None
                        continue
                    differences = {index for index, (old, new) in enumerate(zip(old_identity[2], identity[2])) if old != new}
                    if obscured and len(differences) < 3:
                        inspected, pending_identity = stamp, None
                        continue
                    if old_identity[:2] == identity[:2] and old_identity[3] == round_index:
                        if not differences <= changed:
                            inspected, pending_identity = stamp, None
                            continue
                        if len(differences) < 2 and pending_identity != identity:
                            # A one-card reroll needs a second agreeing read.
                            pending_identity = identity
                            continue
                held, held_stamp = selected, selected_stamp
                self.last_selection_click = float('-inf')
                probe = inspected = pending_identity = None
                partial = bool(selected.get('partial'))
                detail = {'unconfirmed_slots': [index for index, card in enumerate(identity[2], 1) if not card]}
                record_draft_scan('accepted', 'partial_after_timeout' if partial else 'confirmed', request[0], attempt=attempt,
                                  started=waiting_since if waiting_since is not None else now,
                                  stage=selected.get('stage') or ('redraft' if identity[1] else 'ordinary'), size=fresh.size,
                                  detail=detail if partial else None)
                scan_started = waiting_since = None
                next_ocr = time.monotonic() + PARTIAL_RETRY_SECONDS if partial else 0.0
                retrying = False
                if selected.get('deck_count', 0) > 4 or (not selected.get('stage') and selected.get('redraft')):
                    self.opening_legendary = False
                if selected.get('stage') != 'hero':
                    self.draft_active.set()
                    if not selected.get('stage'):
                        layout = getattr(self.recognizer, 'last_draft', None)
                        if isinstance(layout, tuple) and layout[0] == fresh.size:
                            self.offer_layout = (window, request[0], draft_run, layout)
                self.results.put(('frame', (request[0], client, fresh, selected)))
            except Exception as error:
                if self.draft_active.is_set() or waiting_since is not None:
                    record_draft_scan('retry', 'capture_exception', self.offer_request[0], attempt=attempt,
                                      started=waiting_since, detail={'type': type(error).__name__})
                if self.last_status != 'capture_error':
                    LOG.exception('capture failed; retrying')
                self.status('capture_error')
                self.stop.wait(.9)

    def run_deck(self, reader):
        from arena_redraft_vision import recognize_editor

        enable_physical_pixels()
        camera = GameCapture()
        next_hud = next_full = 0.0
        last_client = None
        last_scope = None
        editor_reader_active = False
        while not self.stop.wait(.26):
            try:
                reader = getattr(self, 'deck_reader', reader)
                recovery_run = self.deck_recovery
                draft_run = self.deck_run
                client = (camera.active() if self.draft_on_screen() and (self.draft_active.is_set() or recovery_run) and not self.paused.is_set()
                          and not self.battle_active.is_set() else None)
                if client is None:
                    last_client = None
                    continue
                now = time.monotonic()
                window = capture_window_key(camera, client)
                request = self.offer_request[0]
                scope = (window, request, draft_run, recovery_run)
                if last_client != client or last_scope != scope:
                    last_client, last_scope = client, scope
                    next_hud = next_full = 0.0
                    editor_reader_active = False
                urgent = self.deck_retry.is_set()
                redraft, count = self.deck_context
                busy = self.candidate_ocr.is_set()
                full = bool((self.deck_incomplete or redraft or urgent or recovery_run)
                            and (urgent or now >= next_full) and not busy)
                if (recovery_run and not full) or (now < next_hud and not (urgent and full)):
                    continue
                frame = camera.grab(client)
                if frame is None:
                    continue
                if full:
                    self.deck_retry.clear()
                layout = self.offer_layout
                reader.last_draft = layout[3] if layout and layout[:3] == scope[:3] and layout[3][0] == frame.size else None
                if self.redraft_edit.is_set():
                    if not editor_reader_active:
                        reader._redraft_editor_rows = None
                    editor_reader_active = True
                    cut_pool, known_count = self.cut_context
                    report = recognize_editor(frame, reader, cut_pool, known_count)
                else:
                    editor_reader_active = False
                    context = {'redraft': True, 'known_count': count} if redraft else {}
                    if recovery_run:
                        context['recover'] = True
                    report = reader.recognize_deck(frame, class_name=self.hero_override, include_cards=full, **context)
                    if report is None and redraft and count is not None and count >= 34 and not busy:
                        report = recognize_editor(frame, reader, (), count)
                next_hud = time.monotonic() + (.32 if report and not recovery_run else .5)
                if full:
                    next_full = time.monotonic() + (1.5 if self.deck_incomplete else 2.5)
                if (report and camera.active() == client and capture_window_key(camera, client) == window
                        and self.deck_run == draft_run and self.deck_recovery == recovery_run
                        and self.offer_request[0] == request):
                    observed_count = report.get('deck_count')
                    if (not full and type(observed_count) is int and (count is None or observed_count > count)
                            and report.get('deck_count_source') not in {'visible', 'context'}):
                        self.deck_retry.set()
                    if draft_run is not None:
                        report = {**report, '_draft_run': draft_run}
                    if recovery_run:
                        report = {**report, '_recovery_run': recovery_run}
                    self.results.put(('deck', (client, report)))
            except Exception:
                LOG.exception('deck scan failed; retrying')
                self.stop.wait(1.7)


def _create_main_window():
    import tkinter as tk

    if getattr(sys, 'frozen', False):
        # Tcl on some Windows environments fails to resolve absolute paths in
        # an EXE extraction directory. Keep its resource paths local to it.
        os.chdir(sys._MEIPASS)
        os.environ['TCL_LIBRARY'] = '_tcl_data'
        os.environ['TK_LIBRARY'] = '_tk_data'
    return tk.Tk()


def _show_panel(root):
    from ctypes import WinDLL
    from ctypes.wintypes import HWND, BOOL

    root.deiconify()
    root.update_idletasks()
    original_topmost = bool(root.attributes('-topmost'))
    root.attributes('-topmost', True)
    root.lift()
    user32 = WinDLL('user32')
    user32.SetForegroundWindow.argtypes = (HWND,)
    user32.SetForegroundWindow.restype = BOOL
    user32.SetForegroundWindow(int(root.wm_frame(), 0))
    root.focus_force()
    if not original_topmost:
        root.after(300, lambda: root.attributes('-topmost', False))


def live(snapshot, activate=lambda: False, startup_check=None, start_hidden=False, startup_draft=None):
    import pystray

    from arena_battle import ArenaBattleReader, make_battle_model
    from arena_battle_catalog import complete_battle_catalog
    from arena_battle_strategy_ui import BattleStrategyPanel
    from arena_battle_win import estimate_win
    from arena_card_art import load_card, load_strip
    from arena_deck_prediction import DeckPredictionStore, predict_deck
    from arena_draft_resume import DraftResumeStore
    from arena_history import ArenaHistory, CHINA
    from arena_history_ingest import ingest_history
    from arena_history_review import review_run
    from arena_mulligan_history import MulliganHistory, ingest_mulligans
    from arena_mulligan_overlay import MulliganOverlay
    from arena_plague_overlay import PlagueOverlay
    from arena_battle_guide import BattleGuideOverlay
    from arena_ocr import recognize_clipboard
    from arena_opening_vision import OpeningRecognizer
    from arena_overlay import Overlay
    from arena_ranked_meta import RankedMeta
    from arena_redraft import recommend_cuts
    from arena_sidebar import DeckSidebar
    from arena_tactical_review import build_tactical_reviews
    from arena_ui import ArenaWindow
    from arena_vision import Recognizer

    configure_runtime_log()
    LOG.info('assistant_started version=%s check=%s', arena_update.display_version(), startup_check is not None)
    try:
        history = ArenaHistory(HOME / 'history.sqlite3')
    except (OSError, sqlite3.Error, ValueError):
        LOG.exception('Arena history could not be opened')
        history = None
    try:
        prediction_store = DeckPredictionStore(HOME / 'deck-predictions.sqlite3')
    except (OSError, sqlite3.Error, ValueError):
        LOG.exception('Arena forecast history could not be opened')
        prediction_store = None
    try:
        mulligan_history = MulliganHistory(HOME / 'mulligan-history.sqlite3')
    except (OSError, sqlite3.Error, ValueError):
        LOG.exception('Arena mulligan history could not be opened')
        mulligan_history = None
    draft_resume = DraftResumeStore(HOME / 'draft-resume.json')
    root = _create_main_window()
    if start_hidden:
        root.withdraw()
    root.report_callback_exception = lambda kind, value, trace: LOG.error(
        'Tk event failed', exc_info=(kind, value, trace))
    commands, results = SimpleQueue(), SimpleQueue()
    layout_path = HOME / 'floating-layout.json'
    floating_layout = load_floating_layout(layout_path)

    def remember_layout(side, key, value):
        if floating_layout[side][key] == value:
            return
        floating_layout[side][key] = value
        try:
            write_floating_layout(layout_path, floating_layout)
        except OSError:
            LOG.exception('Floating layout could not be saved')

    battle_catalog = complete_battle_catalog(snapshot['cards'])
    battle_cards = {card['id']: card for card in battle_catalog}
    ranked_meta = RankedMeta(battle_catalog, cache_dir=HOME)
    overlay = Overlay()
    mulligan_overlay = MulliganOverlay()
    plague_overlay = PlagueOverlay()
    guide_overlay = BattleGuideOverlay()
    sidebar = DeckSidebar(root, load_strip=load_strip, custom_box=floating_layout['sidebar']['box'],
                          card_for=lambda card_id: battle_cards.get(card_id),
                          on_close=lambda: commands.put(('sidebar', False)),
                          on_geometry=lambda box: remember_layout('sidebar', 'box', box))
    strategy_panel = BattleStrategyPanel(root, custom_box=floating_layout['strategy']['box'],
                                         on_close=lambda: commands.put(('strategy', False)),
                                         on_geometry=lambda box: remember_layout('strategy', 'box', box))
    tracker = DraftTracker(cards=snapshot['cards'])
    suspended_draft = None
    camera = GameCapture()
    game_window = GameWindowLocator()
    paused = Event()
    watcher = CaptureLoop(Recognizer(snapshot['cards']), results, paused, OpeningRecognizer(snapshot['cards']))
    mode, hero = load_settings()
    watcher.hero_override = hero
    rules = build_rules(snapshot['cards'])
    frame_info = None
    scan_info = None
    last_progress_draw = 0.0
    hero_wait_started = None
    overlay_retry = None
    loading = False
    shown = None
    last_status = 'waiting'
    side_enabled = floating_layout['sidebar']['enabled']
    strategy_enabled = floating_layout['strategy']['enabled']
    draft_window = None
    side_key = None
    side_box = None
    side_foreground = None
    next_side_raise = 0.0
    pressed = None
    hovered = None
    hovered_opening = None
    shown_opening = None
    score_cache = None
    opening_cache = None
    battle_state = None
    strategy_battle = None
    battle_key = None
    battle_baseline = ()
    battle_match = None
    client_context = ClientContext()
    ranked_display = RankedDeckDisplay()
    ranked_handoff = None
    collection_preview = None
    manual_preview = None
    strategy_jobs = SimpleQueue()
    mulligan_jobs = SimpleQueue()
    mulligan_rates = {}
    mulligan_view = mulligan_plan = mulligan_shown = None
    strategy_key = None
    strategy_revision = 0
    guide_plan = None
    strategy_box = None
    next_strategy_raise = 0.0
    cut_jobs = SimpleQueue()
    cut_key = None
    cut_plan = None
    history_jobs = SimpleQueue()
    tactical_jobs = SimpleQueue()
    history_rescan = Event()
    rebind_requested = Event()
    resume_key = None
    prediction_jobs = SimpleQueue()
    prediction_key = None
    prediction_result = None
    prediction_progress = None if history else {}
    seen_history_pick = None
    last_history_offer = None

    def update_status(message):
        nonlocal last_status
        last_status = message
        battle = visible_battle(battle_state, client_context.scene, watcher.draft_active.is_set())
        if battle and battle.active:
            active_mode = battle.mode
        elif client_context.scene in CONSTRUCTED_SCENES:
            active_mode = 'ranked'
        elif client_context.scene == 'TAVERN_BRAWL':
            active_mode = 'brawl'
        else:
            active_mode = selection_mode(mode, frame_info[2] if frame_info else None, tracker.game_log)
        panel.set_live_status(live_status_text(active_mode, message), not paused.is_set())

    def update_snapshot(action):
        current = action()
        commands.put(('updated', current))
        return current

    def manual_rank(offers, deck, cards, stats, _rules, **context):
        return rank_offers(offers, deck, cards, stats, rules, **context)

    launch_retry = None

    def retry_hearthstone_launch():
        nonlocal launch_retry
        launch_retry = None
        if not game_window.locate(camera.active(), watcher.game_directory):
            try:
                launch_hearthstone()
            except OSError:
                LOG.exception('Could not retry launching Hearthstone through Battle.net')

    def open_hearthstone():
        nonlocal launch_retry
        client = game_window.locate(camera.active(), watcher.game_directory)
        if client:
            if launch_retry is not None:
                root.after_cancel(launch_retry)
                launch_retry = None
            from ctypes import WinDLL, c_int
            from ctypes.wintypes import BOOL, HWND

            user32 = WinDLL('user32')
            user32.IsIconic.argtypes = (HWND,)
            user32.IsIconic.restype = BOOL
            user32.ShowWindow.argtypes = (HWND, c_int)
            user32.SetForegroundWindow.argtypes = (HWND,)
            user32.SetForegroundWindow.restype = BOOL
            if user32.IsIconic(client.hwnd):
                user32.ShowWindow(client.hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(client.hwnd)
            return
        if launch_retry is None:
            launch_hearthstone()
            # A cold Battle.net client may ignore the first command while starting.
            launch_retry = root.after(8000, retry_hearthstone_launch)

    updater = UpdateController(root, busy=lambda: update_busy(loading, watcher, tracker.phase, frame_info),
                               quit_app=lambda: commands.put(('quit', None)))
    announcements = updater.enable_announcements(HOME)
    panel = ArenaWindow(root, lambda: snapshot, manual_rank, rules=rules,
                        check_updates=updater.manual, update_version=arena_update.display_version(), announcements=announcements,
                        refresh=lambda: update_snapshot(lambda: arena_data.refresh_data(ROOT, cache_dir=HOME)),
                        import_stats=lambda path: update_snapshot(lambda: arena_data.import_stats(path, ROOT, cache_dir=HOME)),
                        ocr=recognize_clipboard, state_path=HOME / 'draft.json',
                        live_toggle=lambda enabled: commands.put(('enable', enabled)), hide_panel=root.withdraw,
                        mode_changed=lambda choice: commands.put(('mode', choice)), history=history,
                        load_strip=load_strip, load_card=load_card, launch_game=open_hearthstone,
                        request_tactical_review=lambda run_id, match_id: tactical_jobs.put((run_id, match_id)),
                        floating_actions=(('显示右侧记牌器', lambda: commands.put(('sidebar', True))),
                                          ('显示左侧策略窗', lambda: commands.put(('strategy', True))),
                                          ('重置浮窗位置和大小', lambda: commands.put(('reset_floating', None)))))
    root.protocol('WM_DELETE_WINDOW', root.withdraw)
    update_status('waiting')

    def send(name, value=None):
        def enqueue(_icon, _item):
            commands.put((name, value))
        return enqueue

    mode_menu = pystray.Menu(*(pystray.MenuItem(label, send('mode', key),
                                               checked=lambda item: MODE_LABELS[mode] == item.text, radio=True)
                              for key, label in MODE_LABELS.items()))
    class_menu = pystray.Menu(pystray.MenuItem('自动识别', send('hero'), checked=lambda _: hero is None, radio=True),
                              pystray.Menu.SEPARATOR,
                              *(pystray.MenuItem(label, send('hero', key),
                                                 checked=lambda item: CLASSES[item.text] == hero, radio=True)
                                for label, key in CLASSES.items()))
    tray = pystray.Icon('ArenaDraftCompanion', _icon(), '炉石竞技场选牌助手', pystray.Menu(
        pystray.MenuItem('打开主面板', send('panel'), default=True), pystray.Menu.SEPARATOR,
        pystray.MenuItem('浮层模式', mode_menu), pystray.MenuItem('浮层职业', class_menu),
        pystray.MenuItem('重新识别本轮', send('rescan')),
        pystray.MenuItem('重新同步当前牌库', send('rebind_deck')),
        pystray.MenuItem('从剪贴板导入套牌代码', send('import_deck_code'),
                         enabled=lambda _: client_context.scene in CONSTRUCTED_SCENES),
        pystray.MenuItem('显示右侧记牌器', send('sidebar'), checked=lambda _: side_enabled),
        pystray.MenuItem('显示左侧战斗策略', send('strategy'), checked=lambda _: strategy_enabled),
        pystray.MenuItem('重置浮窗位置和大小', send('reset_floating')),
        pystray.MenuItem('暂停识别', send('pause'), checked=lambda _: paused.is_set()),
        pystray.MenuItem('刷新数据', send('refresh'), enabled=lambda _: not loading),
        pystray.MenuItem('导入统计表（Excel / CSV）', send('import'), enabled=lambda _: not loading),
        pystray.MenuItem('导出近 14 天对局 Excel', send('export_history'), enabled=lambda _: history is not None),
        pystray.MenuItem('更新公告…', send('announcements')),
        pystray.MenuItem('检查更新…', send('check_updates')),
        pystray.Menu.SEPARATOR, pystray.MenuItem('退出', send('quit'))))

    def start_update(action):
        nonlocal loading
        loading = True

        def run():
            try:
                commands.put(('updated', action()))
            except (OSError, RuntimeError, ValueError) as error:
                commands.put(('update_failed', str(error)))

        Thread(target=run, daemon=True).start()

    def repaint():
        nonlocal shown, shown_opening, side_box, side_foreground, next_side_raise
        nonlocal draft_window, last_progress_draw, hero_wait_started, last_history_offer
        nonlocal strategy_box, next_strategy_raise
        nonlocal mulligan_shown
        nonlocal score_cache, opening_cache, overlay_retry
        foreground = camera.active()
        target = game_window.locate(foreground, camera.game_directory) if startup_check is None else None
        if target and game_window.directory:
            watcher.game_directory = game_window.directory
        client = (foreground if watcher.draft_on_screen() and not paused.is_set() and not watcher.battle_active.is_set()
                  and not watcher.redraft_edit.is_set() else None)
        now = time.monotonic()
        if foreground and tracker.game_log and tracker.game_log.drafting:
            draft_window = foreground.hwnd
        side_scene = sidebar_for_scene(client_context, battle_state, ranked_handoff)
        if side_enabled and target and side_scene:
            desired = sidebar_box(target)
            active_handle = foreground_handle()
            try:
                if side_box != desired:
                    sidebar.show(desired)
                    sidebar.highlight(hovered)
                    side_box = desired
                elif active_handle != side_foreground or now >= next_side_raise:
                    sidebar.ensure_topmost()
                    next_side_raise = now + .75
                side_foreground = active_handle
            except (OSError, RuntimeError):
                update_status('右侧记牌器暂未能显示。')
        elif side_box is not None:
            sidebar.hide()
            side_box = None
        battle = visible_battle(strategy_battle, client_context.scene, watcher.draft_active.is_set(),
                                frame_info[2] if frame_info else None)
        current = visible_battle(battle_state, client_context.scene, watcher.draft_active.is_set())
        try:
            plague_overlay.update(current, foreground.box if foreground and not paused.is_set() else None,
                                  sidebar.current_box if side_box else None)
        except (OSError, RuntimeError, ValueError):
            plague_overlay.update(None, None)
            LOG.exception('Could not display plague counter')
        if strategy_enabled and not paused.is_set() and battle and target:
            if strategy_box != target.box or now >= next_strategy_raise:
                strategy_panel.show(target.box)
                if strategy_box is None and strategy_panel.visible:
                    LOG.info('battle_strategy_shown mode=%s turn=%s', battle.mode, battle.turn)
                strategy_box = target.box
                next_strategy_raise = now + .75
        elif strategy_box is not None:
            strategy_panel.hide()
            strategy_box = None
        show_guide = (strategy_enabled and strategy_panel.visible and strategy_panel.guide_enabled
                      and not paused.is_set() and battle and battle.active and foreground and target
                      and foreground.hwnd == target.hwnd)
        try:
            guide_overlay.update(foreground.box if show_guide else None,
                                 battle.position if show_guide else None, guide_plan)
        except (OSError, RuntimeError, ValueError):
            guide_overlay.update(None, None, None)
            LOG.exception('Could not display battle guide')
        if (mulligan_view and mulligan_plan and foreground and not paused.is_set()
                and mulligan_view[0] == watcher.mulligan_request and same_draft_window(mulligan_view[1], foreground)):
            draw_key = (watcher.mulligan_request, foreground.box, mulligan_plan)
            if draw_key != mulligan_shown:
                _, _, pixels, anchors = mulligan_view
                try:
                    mulligan_overlay.show(foreground.box[:2], pixels, mulligan_plan, anchors=anchors)
                except (OSError, RuntimeError, ValueError):
                    mulligan_overlay.hide()
                    LOG.exception('Mulligan card overlay could not be shown')
                mulligan_shown = draw_key
        elif mulligan_shown is not None:
            mulligan_overlay.hide()
            mulligan_shown = None
        if frame_info is None or not same_draft_window(frame_info[0], client):
            if scan_info and client == scan_info[0]:
                _, image, anchors, started, retrying, hero_scene = scan_info
                elapsed = now - started
                exhausted = elapsed >= AUTO_SCAN_SECONDS
                if now - last_progress_draw >= (.65 if exhausted else .11):
                    label = ('英雄待确认' if exhausted else '正在识别英雄') if hero_scene else None
                    if not hero_scene and elapsed >= PARTIAL_OFFER_SECONDS:
                        label = '暂无已确认的牌名'
                    overlay.show_pending(client.box[:2], image, anchors, elapsed, retrying=retrying,
                                         label=label, exhausted=exhausted)
                    last_progress_draw = now
            else:
                overlay.hide()
            shown = None
            shown_opening = None
            hero_wait_started = None
            return
        _, pixels, recognition = frame_info
        stage = recognition.get('stage')
        offer_key = (watcher.offer_request[0], client.hwnd, offer_identity(recognition))
        if stage in {'hero', 'legendary'}:
            draft_hero = hero or recognition.get('hero') or log_hero(tracker.game_log) or tracker.hero
            active_mode = selection_mode(mode, recognition, tracker.game_log)
            badge_key = (offer_key, active_mode, draft_hero, id(snapshot))
            opening_key = (badge_key, client.box, tuple(recognition['anchors']), hovered_opening)
            if opening_key != shown_opening:
                if overlay_retry and overlay_retry[0] == opening_key and now < overlay_retry[1]:
                    return
                if opening_cache is None or opening_cache[0] != badge_key:
                    rows, comparison = opening_rows(recognition, snapshot, rules, active_mode, draft_hero)
                    opening_cache = badge_key, opening_badges(recognition, rows, comparison)
                badges = opening_cache[1]
                detail_anchor = None
                if hovered_opening is not None:
                    hitbox = recognition['hitboxes'][hovered_opening]
                    detail_anchor = ((hitbox[0] + hitbox[2]) // 2, hitbox[3])
                try:
                    overlay.show_choices(client.box[:2], pixels, recognition['anchors'], badges,
                                         hovered_opening, detail_anchor=detail_anchor)
                except (OSError, RuntimeError, ValueError) as error:
                    overlay.hide()
                    update_status('overlay_error')
                    overlay_retry = opening_key, now + .65
                    record_draft_scan('retry', 'overlay_draw_error', offer_key[0], stage=stage,
                                      detail={'type': type(error).__name__})
                    return
                overlay_retry = None
                record_draft_scan('displayed', 'overlay_drawn', offer_key[0], stage=stage,
                                  detail={'cards': len(badges)})
                update_status('hero_choice' if stage == 'hero' else 'legendary_choice')
                shown_opening = opening_key
            shown = None
            hero_wait_started = None
            return
        shown_opening = None
        profession = hero or recognition.get('hero') or tracker.hero
        active_mode = selection_mode(mode, recognition, tracker.game_log)
        scoring_key = (offer_key, tuple(tracker.deck), profession, active_mode, id(snapshot))
        display_key = (scoring_key, client.box, tuple(recognition['anchors']))
        if shown == display_key or (overlay_retry and overlay_retry[0] == display_key and now < overlay_retry[1]):
            return
        new_score = score_cache is None or score_cache[0] != scoring_key
        if new_score:
            selected = {'deck': tracker.deck} if tracker.expected_count is not None else {}
            scores = evaluate({**recognition, **selected}, snapshot, rules, active_mode, profession)
        else:
            scores = score_cache[1]
        if scores is None:
            if hero_wait_started is None:
                hero_wait_started = now
                update_status('hero_needed')
                record_draft_scan('retry', 'hero_unconfirmed', offer_key[0], stage='ordinary', size=pixels.size)
            elapsed = now - hero_wait_started
            exhausted = elapsed >= AUTO_SCAN_SECONDS
            if now - last_progress_draw >= (.65 if exhausted else .11):
                overlay.show_pending(client.box[:2], pixels, recognition['anchors'], elapsed,
                                     label='职业待确认' if exhausted else '正在确认职业', exhausted=exhausted)
                last_progress_draw = now
            return
        else:
            hero_wait_started = None
            try:
                overlay.show(client.box[:2], pixels, recognition['anchors'], scores)
            except (OSError, RuntimeError, ValueError) as error:
                overlay.hide()
                update_status('overlay_error')
                overlay_retry = display_key, now + .65
                record_draft_scan('retry', 'overlay_draw_error', offer_key[0], stage='ordinary',
                                  detail={'type': type(error).__name__})
                return
            if new_score:
                score_cache = scoring_key, scores
                last_history_offer = history_offer(tracker.game_log, recognition, scores, tracker.deck,
                                                   recognition.get('_offer_count', tracker.expected_count),
                                                   datetime.now(CHINA).isoformat())
            overlay_retry = None
            scored = sum(row['score'] is not None for row in scores)
            count_detail = {'cards': len(scores), 'scored': scored,
                            'generic': any(row.get('badge_text') for row in scores)}
            record_draft_scan('displayed', 'overlay_drawn' if scored == len(scores) else 'partial_overlay_drawn',
                              offer_key[0], stage='redraft' if recognition.get('redraft') else 'ordinary',
                              size=pixels.size, detail=count_detail)
            update_status('三张候选牌已评分，浮层已显示。' if scored == len(scores) else
                          f'已显示 {scored} 张评分，其余牌位暂留空。')
        shown = display_key

    def renew_offer(*, commit=False, count=None):
        nonlocal frame_info, scan_info, shown, shown_opening
        watcher.rescan(previous=frame_info[2] if frame_info else None, deck_count=count, commit=commit)
        frame_info = scan_info = shown = shown_opening = None

    def observe_deck(client, report):
        nonlocal draft_window
        if draft_window is not None and draft_window != client.hwnd:
            current_log = tracker.game_log
            tracker.reset()
            if current_log:
                tracker.observe_log(current_log)
        draft_window = client.hwnd
        if report.get('deck_count_source') == 'viewer':
            tracker.observe_viewer(report)
            return
        rooted_hero = log_hero(tracker.game_log)
        tracker.observe({**report, 'hero': rooted_hero} if rooted_hero else report)

    def update_sidebar():
        nonlocal side_key, battle_key, battle_baseline, battle_match, cut_key, cut_plan, seen_history_pick
        nonlocal resume_key, prediction_key, prediction_result, ranked_handoff
        observed_battle = visible_battle(battle_state, client_context.scene, watcher.draft_active.is_set())
        outside_arena = observed_battle and observed_battle.mode in CONSTRUCTED_MODES
        ranked_handoff = pending_ranked_deck(client_context) if observed_battle is None else None
        if client_context.scene in LOBBY_SCENES:
            # The user has launched the client but has not selected a mode.
            # Keep the tracker visible without presenting yesterday's deck.
            if side_key != ('lobby',):
                sidebar.update_battle(None)
                sidebar.update({'mode': 'arena', 'waiting_for_game': True})
                sidebar.select_tab('已选牌')
                side_key = ('lobby',)
                battle_key = battle_match = None
                battle_baseline = ()
            return
        if outside_arena or ranked_handoff or client_context.scene in (CONSTRUCTED_SCENES | {'TAVERN_BRAWL'}):
            battle = observed_battle if outside_arena else None
            view = battle.mode if battle else 'brawl' if client_context.scene == 'TAVERN_BRAWL' else 'ranked'
            saved = source = None
            if battle and view == 'ranked':
                saved, source = ranked_display.resolve(client_context, battle, battle_cards)
            elif view == 'ranked':
                saved = collection_preview
                source = 'collection' if client_context.scene == 'COLLECTIONMANAGER' else 'picker'
                if saved is not None and saved.deck_id.startswith('shared:'):
                    source = 'manual'
                elif ranked_handoff is not None and (saved is None or saved == ranked_handoff):
                    saved, source = ranked_handoff, 'queue'
                elif saved is None and manual_preview is not None and manual_preview[0] == client_context.session:
                    saved, source = manual_preview[1], 'manual'
            baseline = saved.cards if saved is not None else ()
            if battle_match != (battle.match_key if battle else None):
                battle_match = battle.match_key if battle else None
                battle_baseline = ()
            battle_baseline = baseline
            key = (view, saved, source, baseline, id(snapshot), battle_match)
            if key != side_key:
                sidebar.set_mode(view)
                model = make_deck_model(battle_catalog, baseline, (), mode=view,
                                        expected_count=len(baseline) if baseline else None)
                if saved and saved.sideboard:
                    sideboards = {}
                    for owner, card_id in saved.sideboard:
                        sideboards.setdefault(owner, []).append(card_id)
                    for owner, cards in sideboards.items():
                        label = '备选 · ' + (battle_cards.get(owner, {}).get('name') or owner)
                        for row in make_deck_model(battle_catalog, cards, (), mode=view)['rows']:
                            model['rows'].append({**row, 'traits': [label, *row['traits']]})
                model.update(mode=view, deck_name=saved.name if saved else None,
                             deck_status=('collection' if saved and source == 'collection' else
                                          'manual' if saved and source == 'manual' else
                                          'verified' if source in {'queue', 'picker'} and baseline
                                          and all(card in battle_cards for card in baseline) else
                                          'partial' if baseline else 'pending'),
                             deck_source={'queue': '游戏匹配时记录的套牌', 'matched': '按已知起始牌匹配收藏',
                                          'collection': '游戏收藏', 'picker': '传统对战当前所选套牌',
                                          'manual': '手动导入的预览'}.get(source)
                             if baseline else None)
                sidebar.update(model)
                side_key = key
                LOG.info('constructed_deck_display mode=%s scene=%s source=%s cards=%d',
                         view, client_context.scene, source, len(baseline))
            key = (view, battle, baseline, source, id(ranked_meta))
            if key != battle_key:
                model = make_battle_model(battle, battle_catalog, starting_deck=baseline if source == 'queue' else ())
                if battle and view == 'ranked':
                    opponent = battle_cards.get(battle.opponent_hero, {})
                    profession = hero_class(battle.opponent_hero) or next(iter(opponent.get('classes') or ()), None)
                    model['opponent_archetype'] = archetype_for_sidebar(ranked_meta.infer(battle, class_name=profession),
                                                                      battle_cards)
                sidebar.update_battle(model)
                battle_key = key
            return
        offers = tuple(card for card in frame_info[2]['ids'] if card) if frame_info and not frame_info[2].get('stage') else ()
        detection = frame_info[2] if frame_info else None
        report = tracker.game_log
        profession = hero or tracker.hero or (detection.get('hero') if detection else None)
        active_mode = selection_mode(mode, detection, tracker.game_log)
        if report:
            current_resume = (report, tuple(tracker.deck), tracker.viewer_deck, tracker.expected_count, tracker.phase)
            if current_resume != resume_key:
                try:
                    draft_resume.save(tracker)
                    resume_key = current_resume
                except (OSError, ValueError):
                    LOG.exception('Arena draft progress could not be saved')
        active_redraft = bool((detection and detection.get('redraft')) or (tracker.game_log and tracker.game_log.redraft))
        watcher.deck_context = (active_redraft, tracker.expected_count)
        watcher.deck_incomplete = not tracker.complete
        editing = tracker.phase == 'redraft_edit' and not watcher.battle_active.is_set()
        if editing:
            if not watcher.redraft_edit.is_set():
                sidebar.select_tab('已选牌')
            watcher.cut_context = (tracker.cut_pool or (), tracker.expected_count)
            watcher.redraft_edit.set()
            watcher.draft_active.set()
        else:
            if watcher.redraft_edit.is_set() and not (tracker.game_log and tracker.game_log.drafting):
                watcher.draft_active.clear()
            watcher.redraft_edit.clear()
        watcher.deck_recovery = (
            report.token if report and report.phase == 'ACTIVE_DRAFT_DECK' and not editing
            and len(tracker.verified_deck) != 30 else None
        )
        requested = ((tuple(sorted(tracker.deck)), profession or log_hero(report), id(snapshot), tracker.expected_count)
                     if editing and tracker.deck and (tracker.cut_count or 0) > 0 else None)
        if requested != cut_key:
            cut_key, cut_plan = requested, None
            if requested is not None:
                cut_jobs.put((requested, snapshot, rules))
        redraft_plan = None
        if editing:
            count = tracker.expected_count
            if cut_plan is not None:
                redraft_plan = cut_plan
            else:
                if tracker.cut_count == 0:
                    message = '已选足 30 张，可在炉石内确认。'
                elif requested is not None:
                    message = '正在比较费用曲线、单卡质量与联动。'
                else:
                    message = '正在核对已移出的牌，确认后会更新建议。'
                redraft_plan = {'current_count': count if count is not None else len(tracker.deck), 'target_count': 30,
                                'recommendations': (), 'notes': [message]}
        added = tracker.drain_live_added()
        if history and tracker.game_log and (added or last_history_offer):
            report = tracker.game_log
            stamp = datetime.now(CHINA).isoformat()
            pick = history_pick(report, last_history_offer, added, tracker.deck, tracker.expected_count, tracker.phase, stamp)
            if pick and pick['id'] != seen_history_pick:
                seen_history_pick = pick['id']
                history_jobs.put({'run_id': str(report.token[1]), 'class_name': profession, 'hero_card': report.hero_card,
                                  'mode': 'underground' if report.redraft or editing else None,
                                  'status': 'active', 'picks': [pick]})
        roster = tracker.verified_deck
        forecast = None
        request = None
        if report and report.phase in {'DRAFTING', 'REDRAFTING', 'ACTIVE_DRAFT_DECK', 'IN_REWARDS'} and (tracker.deck or tracker.expected_count):
            forecast = {'model_status': 'incomplete', 'deck_size': 30, 'rated_cards': 0,
                        'recognized_count': len(tracker.deck), 'details': ['正在核对完整的 30 张套牌。']}
            if tracker.viewer_deck and len(roster) != 30:
                forecast['details'] = ['已读取可见卡牌，滚动游戏内牌表可继续同步。']
            if len(roster) == 30 and report.phase in {'ACTIVE_DRAFT_DECK', 'IN_REWARDS'} and not editing:
                run_id = str(report.token[1])
                archived = (prediction_progress or {}).get(run_id, {})
                deck_class = archived.get('class_name') or log_hero(report) or profession
                deck_mode = archived.get('mode') or active_mode
                wins, losses = archived.get('wins') or 0, archived.get('losses') or 0
                can_record = bool(history and report.phase == 'ACTIVE_DRAFT_DECK' and not report.has_match_checkpoint
                                  and report.redraft_at is None and not archived.get('match_count'))
                if deck_class and prediction_progress is not None:
                    request = (run_id, tuple(sorted(roster)), deck_class, deck_mode, wins, losses, can_record,
                               id(snapshot), id(prediction_progress))
                forecast = {'model_status': 'pending', 'deck_size': 30, 'rated_cards': 0, 'recognized_count': 30,
                            'details': ['套牌已核对，正在计算整套评分与预计胜场。' if deck_class else
                                        '套牌已核对，正在确认本轮竞技场职业。']}
        if request != prediction_key:
            prediction_key, prediction_result = request, None
            if request is not None:
                prediction_jobs.put((request, snapshot, rules, datetime.now(CHINA).isoformat()))
        if prediction_result is not None:
            forecast = prediction_result
        display_count = tracker.expected_count
        if report and report.drafting and not tracker.complete and display_count == len(tracker.deck):
            display_count = None
        key = (tuple(tracker.deck), display_count, offers, profession, active_mode, id(snapshot), redraft_plan, forecast)
        if key != side_key:
            sidebar.set_mode(active_mode)
            model = make_deck_model(snapshot['cards'], tracker.deck, rules, class_name=profession,
                                    mode=active_mode, expected_count=display_count, offers=offers)
            if redraft_plan is not None:
                model['redraft'] = redraft_plan
            if forecast is not None:
                model['prediction'] = forecast
            sidebar.update(model, confirmed_ids=added, confirmation_source='draft' if added else None)
            side_key = key
        if observed_battle:
            new_match = battle_match != observed_battle.match_key
            if new_match:
                battle_match = observed_battle.match_key
                battle_baseline = ()
            previous_baseline = battle_baseline
            battle_baseline = arena_battle_baseline(observed_battle, tracker, battle_baseline)
            new_battle_key = (replace(observed_battle, position=None), battle_baseline, id(snapshot))
            if new_battle_key != battle_key:
                model = make_battle_model(observed_battle, battle_catalog, starting_deck=battle_baseline)
                if observed_battle.active and (new_match or previous_baseline != battle_baseline):
                    LOG.info('arena_deck_sync source=%s cards=%d remaining=%s unknown=%s',
                             report.exact_source if report else None, len(battle_baseline),
                             model['remaining_count'], model['remaining_unknown_count'])
                sidebar.update_battle(model)
                battle_key = new_battle_key
        elif battle_key is not None:
            sidebar.update_battle(None)
            battle_key = None

    def update_strategy():
        nonlocal strategy_key, strategy_revision, mulligan_view, mulligan_plan, guide_plan
        battle = strategy_battle if strategy_enabled and not paused.is_set() else None
        battle = visible_battle(battle, client_context.scene, watcher.draft_active.is_set(), frame_info[2] if frame_info else None)
        finished = bool(battle and not battle.active)
        position = battle.position if battle and battle.active else (
            {'turn': battle.turn, 'finished': True, 'outcome': battle.outcome} if finished else None)
        mulligan = bool(position and position.get('mulligan'))
        opening = position['mulligan'] if mulligan else {}
        count = len(opening.get('options') or ())
        request = (battle.match_key, opening.get('id'), count) if mulligan and count in (3, 4) else None
        if request != watcher.mulligan_request:
            watcher.mulligan_request = request
            mulligan_view = mulligan_plan = None
        starting_deck = battle_baseline if mulligan else ()
        local_rates = mulligan_rates if mulligan else None
        key = (battle.match_key, id(battle_cards), position, starting_deck, local_rates) if battle else None
        if key == strategy_key:
            return
        strategy_key = key
        strategy_revision += 1
        guide_plan = None
        strategy_panel.set_mode(battle.mode if battle else None)
        strategy_panel.update(position, None)
        estimate = estimate_win(position, battle_cards) if position and not (finished or mulligan) else None
        strategy_panel.update_win(battle.match_key if battle else None, (position or {}).get('turn'), estimate,
                                  finished=finished, outcome=battle.outcome if finished else None)
        if position and not finished and (mulligan or position.get('choice') or position.get('own_turn') is False
                         or position.get('decision_ready', True)):
            profession = hero_class(battle.local_hero)
            if not profession and battle.mode not in CONSTRUCTED_MODES:
                profession = log_hero(tracker.game_log)
            strategy_jobs.put((strategy_revision, position, battle_cards, snapshot['stats'], battle.mode,
                               profession, starting_deck, local_rates))

    def watch_pointer():
        nonlocal pressed, hovered, hovered_opening
        candidate = None
        hovered_opening = None
        client = camera.active() if frame_info is not None and not paused.is_set() else None
        if frame_info is not None and same_draft_window(frame_info[0], client):
            position, down = pointer_state()
            recognition = frame_info[2]
            if recognition.get('stage') in {'hero', 'legendary'}:
                hovered_opening = opening_hover(client, recognition['hitboxes'], position)
                if hovered_opening is not None and down and pressed is False:
                    watcher.last_selection_click = time.monotonic()
                    if recognition['stage'] == 'legendary':
                        tracker.note_opening_click(recognition['ids'][hovered_opening])
                        watcher.deck_retry.set()
                index = None
            else:
                index = candidate_at(client, recognition['anchors'], position)
            if index is not None:
                candidate = frame_info[2]['ids'][index]
                if down and pressed is False:
                    if candidate and not recognition.get('partial'):
                        tracker.note_click(candidate)
                    watcher.last_selection_click = time.monotonic()
                    watcher.deck_retry.set()
            pressed = down
        else:
            pressed = None
        if candidate != hovered:
            hovered = candidate
            sidebar.highlight(candidate)

    def pump_commands():
        nonlocal mode, hero, snapshot, rules, loading, shown, side_enabled, strategy_enabled, score_cache
        nonlocal opening_cache, shown_opening
        nonlocal battle_catalog, battle_cards, ranked_meta, side_box, strategy_box, manual_preview
        if activate():
            _show_panel(root)
        while not commands.empty():
            try:
                action, payload = commands.get_nowait()
            except Empty:
                break
            if action == 'quit':
                strategy_panel.close()
                sidebar.close()
                root.destroy()
                return
            if action == 'announcements':
                announcements.show()
                continue
            if action == 'check_updates':
                updater.manual()
                continue
            if action == 'panel':
                _show_panel(root)
                continue
            if action == 'sidebar':
                side_enabled = not side_enabled if payload is None else payload
                remember_layout('sidebar', 'enabled', side_enabled)
            elif action == 'strategy':
                strategy_enabled = not strategy_enabled if payload is None else payload
                remember_layout('strategy', 'enabled', strategy_enabled)
            elif action == 'reset_floating':
                sidebar.reset_placement()
                strategy_panel.reset_placement()
                side_box = strategy_box = None
            elif action == 'rescan':
                paused.clear()
                renew_offer()
                update_status('scanning')
            elif action == 'rebind_deck':
                rebind_requested.set()
                watcher.deck_retry.set()
                history_rescan.set()
                sidebar.show_full_deck()
                update_status('正在核对当前套牌。')
            elif action == 'import_deck_code' and client_context.scene in CONSTRUCTED_SCENES:
                from tkinter import TclError
                from arena_constructed import decode_shared_deck

                try:
                    text = root.clipboard_get()
                except TclError:
                    text = ''
                saved = decode_shared_deck(text, battle_catalog)
                if saved is None:
                    show_error('导入套牌', '请在炉石收藏中复制这套牌的代码，再使用这个菜单。')
                else:
                    manual_preview = client_context.session, saved
                    sidebar.show_full_deck()
                    update_status('已读取剪贴板中的套牌。')
            elif action in {'mode', 'hero'}:
                if action == 'mode':
                    mode = payload
                else:
                    hero = payload
                    watcher.hero_override = hero or log_hero(tracker.game_log)
                    renew_offer()
                try:
                    save_settings(mode, hero)
                except OSError:
                    pass
                shown = None
                score_cache = None
                update_status(last_status)
            elif action in {'pause', 'enable'}:
                enable = paused.is_set() if action == 'pause' else payload
                if enable:
                    paused.clear()
                else:
                    paused.set()
                renew_offer()
                update_status('waiting' if enable else 'paused')
            elif action == 'refresh' and not loading:
                def refresh_sources():
                    data = arena_data.refresh_data(ROOT, cache_dir=HOME)
                    from arena_ranked_meta_source import refresh_ranked_meta

                    try:
                        refresh_ranked_meta(data['cards'], cache_dir=HOME)
                    except (OSError, RuntimeError, ValueError):
                        LOG.exception('Public ranked deck samples could not be refreshed')
                    return data

                start_update(refresh_sources)
            elif action == 'import' and not loading:
                overlay.hide()
                renew_offer()
                path = pick_statistics_file()
                if path:
                    start_update(lambda: arena_data.import_stats(path, ROOT, cache_dir=HOME))
            elif action == 'export_history':
                _show_panel(root)
                panel.export_history_excel(all_runs=True)
            elif action == 'updated':
                loading = False
                catalog_changed = snapshot['cards'] != payload['cards']
                if 'personal_stats' in snapshot:
                    payload['personal_stats'] = snapshot['personal_stats']
                snapshot = payload
                battle_catalog = complete_battle_catalog(snapshot['cards'])
                battle_cards = {card['id']: card for card in battle_catalog}
                ranked_meta = RankedMeta(battle_catalog, cache_dir=HOME)
                rules = build_rules(payload['cards'])
                if catalog_changed:
                    watcher.recognizer = Recognizer(snapshot['cards'])
                    watcher.opening = OpeningRecognizer(snapshot['cards'])
                    watcher.deck_reader = Recognizer(snapshot['cards'])
                    tracker.update_catalog(snapshot['cards'])
                rebind_requested.set()
                if panel.snapshot is not payload:
                    panel.set_snapshot(payload)
                shown = None
                errors = payload['metadata'].get('refresh_errors') or []
                tray.title = '炉石竞技场选牌助手 · 刷新有未完成项' if errors else '炉石竞技场选牌助手 · 数据已更新'
            elif action == 'personal_stats':
                snapshot['personal_stats'] = payload
                opening_cache = shown_opening = None
            elif action == 'update_failed':
                loading = False
                show_error('竞技场助手', payload)
            tray.update_menu()

    def tick():
        nonlocal frame_info, scan_info, last_progress_draw, hero_wait_started
        nonlocal draft_window, battle_state, strategy_battle, cut_plan, prediction_progress, prediction_result
        nonlocal mulligan_rates, mulligan_view, mulligan_plan, guide_plan
        nonlocal tracker, suspended_draft, last_history_offer, client_context, collection_preview
        strategy_results = []
        while not results.empty():
            try:
                action, payload = results.get_nowait()
            except Empty:
                break
            if action == 'status':
                update_status(payload)
            elif action == 'history':
                if panel.view_name == 'history' and panel.history_view is not None:
                    panel.history_view.refresh()
            elif action == 'tactical_review':
                if panel.history_view is not None:
                    panel.history_view.finish_tactical_review(*payload)
            elif action == 'cut_plan':
                if payload[0] == cut_key:
                    cut_plan = payload[1]
            elif action == 'prediction_context':
                if prediction_progress != payload:
                    prediction_progress = payload
            elif action == 'prediction':
                if payload[0] == prediction_key:
                    prediction_result = payload[1]
            elif action == 'strategy':
                strategy_results.append(payload)
            elif action == 'mulligan_rates':
                mulligan_rates = payload
            elif action == 'mulligan_view':
                if payload[0] == watcher.mulligan_request:
                    mulligan_view = payload
            elif action == 'client_context':
                previous_context = client_context
                client_context = payload
                watcher.scene = payload.scene
                if (previous_context.session, previous_context.scene) != (payload.session, payload.scene):
                    returning_to_picker = (previous_context.session == payload.session
                                           and previous_context.scene == 'GAMEPLAY' and payload.scene == 'TOURNAMENT'
                                           and battle_state and battle_state.mode == 'ranked'
                                           and ranked_display.match == battle_state.match_key)
                    collection_preview = ranked_display.deck if returning_to_picker else None
                    update_status(last_status)
                    tray.update_menu()
                    if not watcher.draft_on_screen():
                        renew_offer()
                if payload.scene == 'TOURNAMENT' and payload.queued != previous_context.queued:
                    if queued := pending_ranked_deck(payload):
                        collection_preview = queued
            elif action == 'collection_deck':
                context, saved = payload
                if context == client_context and (saved is not None or context.scene != 'TOURNAMENT'):
                    collection_preview = saved
            elif action == 'battle':
                if (payload is None and client_context.scene == 'GAMEPLAY' and battle_state
                        and (battle_state.active or battle_state.mode in CONSTRUCTED_MODES)
                        and client_context.session and battle_state.start_ref
                        and Path(battle_state.start_ref[0]).parent == Path(client_context.session)):
                    continue
                if payload is not None or (strategy_battle and (strategy_battle.active or strategy_battle.mode in CONSTRUCTED_MODES)):
                    strategy_battle = payload
                if payload and not payload.active and payload.mode not in CONSTRUCTED_MODES:
                    history_rescan.set()
                drafting = tracker.phase == 'redraft_edit' or bool(tracker.game_log and tracker.game_log.drafting)
                battle_state = (None if drafting and payload and not payload.active
                                and payload.mode not in CONSTRUCTED_MODES else payload)
                if battle_state and battle_state.active:
                    if not watcher.battle_active.is_set():
                        renew_offer()
                    watcher.battle_active.set()
                elif watcher.battle_active.is_set():
                    watcher.battle_active.clear()
                    renew_offer()
                update_status(last_status)
            elif action == 'game_log':
                if payload is None:
                    if tracker.game_log:
                        suspended_draft = tracker
                    tracker = DraftTracker(cards=snapshot['cards'])
                    watcher.deck_run = watcher.deck_recovery = watcher.redraft_progress = None
                    watcher.hero_override = hero
                    watcher.opening_legendary = False
                    watcher.draft_active.clear()
                    watcher.redraft_edit.clear()
                    if battle_state and battle_state.mode not in CONSTRUCTED_MODES:
                        battle_state = strategy_battle = None
                    if not battle_state:
                        watcher.battle_active.clear()
                    draft_window = last_history_offer = None
                    renew_offer()
                    continue
                if suspended_draft is not None:
                    if suspended_draft.game_log.token[1] == payload.token[1] and not tracker.deck:
                        tracker = suspended_draft
                    suspended_draft = None
                previous = tracker.game_log
                old_revision = tracker.confirmed_revision
                offer_count = frame_info[2].get('_offer_count', tracker.expected_count) if frame_info else None
                tracker.observe_log(payload)
                watcher.deck_run = (payload.token, payload.redraft_at, payload.phase)
                watcher.redraft_progress = ((watcher.deck_run, len(payload.redraft_picks) + 1)
                                            if payload.redraft and len(payload.redraft_picks) < REDRAFT_PICKS else None)
                logged_hero = log_hero(payload) if payload.drafting or payload.phase == 'ACTIVE_DRAFT_DECK' else None
                watcher.hero_override = hero or logged_hero
                tracker.hero = logged_hero or tracker.hero
                try:
                    draft_resume.restore(tracker)
                except (OSError, ValueError):
                    LOG.exception('Arena draft progress could not be recovered')
                if payload.phase in {'ACTIVE_DRAFT_DECK', 'IN_REWARDS'} and (
                        not previous or payload.phase != previous.phase or payload.exact_base != previous.exact_base):
                    history_rescan.set()
                if tracker.phase == 'redraft_edit' and not watcher.battle_active.is_set():
                    battle_state = None
                watcher.opening_legendary = legendary_log_phase(payload)
                new_scope = previous and (payload.token[:2] != previous.token[:2]
                                          or payload.redraft_at != previous.redraft_at
                                          or payload.drafting != previous.drafting)
                if new_scope:
                    renew_offer()
                    last_history_offer = None
                elif (frame_info and frame_info[2].get('stage') == 'hero'
                      and logged_hero and not log_hero(previous)):
                    renew_offer(commit=True)
                if payload.drafting:
                    if not watcher.battle_active.is_set():
                        battle_state = None
                    watcher.draft_active.set()
                    watcher.deck_retry.set()
                    if (frame_info and not frame_info[2].get('stage') and offer_count is not None
                            and (tracker.expected_count or 0) > offer_count
                            and (tracker.confirmed_revision != old_revision or
                                 previous is not None and len(payload.base or ()) > len(previous.base or ()))):
                        renew_offer(commit=True, count=tracker.expected_count)
                elif new_scope and tracker.phase != 'redraft_edit':
                    watcher.draft_active.clear()
            elif action == 'scan':
                if (payload[0] != watcher.offer_request[0] or not watcher.draft_on_screen()
                        or watcher.battle_active.is_set() or tracker.phase == 'redraft_edit'):
                    continue
                scan_info = payload[1:]
                if frame_info is None:
                    last_progress_draw = 0.0
            elif action == 'frame':
                if (payload[0] != watcher.offer_request[0] or not watcher.draft_on_screen()
                        or watcher.battle_active.is_set() or tracker.phase == 'redraft_edit'):
                    continue
                payload = payload[1:]
                if frame_info is None or offer_identity(frame_info[2]) != offer_identity(payload[2]):
                    hero_wait_started = None
                if payload[2].get('stage') in {'hero', 'legendary'}:
                    stage = payload[2]['stage']
                    frame_info = payload
                    scan_info = None
                    if stage == 'legendary':
                        detected = payload[2]
                        draft_window = payload[0].hwnd
                        watcher.draft_active.set()
                        active_mode = selection_mode(mode, detected, tracker.game_log)
                        class_name = hero or detected.get('hero') or log_hero(tracker.game_log) or tracker.hero
                        rows, comparison = opening_rows(detected, snapshot, rules, active_mode, class_name)
                        groups = [row.get('package_ids') for row in rows if row.get('match_kind') and row.get('package_ids')]
                        tracker.note_opening_options(groups if not comparison else (), ids=detected['ids'])
                    continue
                observe_deck(payload[0], payload[2])
                ids = payload[2]['ids']
                is_redraft = payload[2].get('redraft') or bool(tracker.game_log and tracker.game_log.redraft)
                if not payload[2].get('partial'):
                    tracker.note_offers(ids, confirm_transition=not is_redraft)
                panel.set_live_offers(ids)
                count = offer_deck_count(payload[2], tracker.expected_count)
                if (frame_info and frame_info[0].hwnd == payload[0].hwnd
                        and offer_identity(frame_info[2]) == offer_identity(payload[2])):
                    count = frame_info[2].get('_offer_count', count)
                frame_info = payload[0], payload[1], {**payload[2], '_offer_count': count}
                scan_info = None
            elif action == 'deck':
                if watcher.battle_active.is_set() or not watcher.draft_on_screen():
                    continue
                client, observed = payload
                if observed.get('_draft_run') != watcher.deck_run:
                    continue
                recovery_run = observed.get('_recovery_run')
                if recovery_run is not None:
                    if recovery_run != watcher.deck_recovery or recovery_run != getattr(tracker.game_log, 'token', None):
                        continue
                    if observed.get('deck_count_source') == 'viewer':
                        observe_deck(client, observed)
                        continue
                    visible = Counter(observed.get('visible_deck') or ())
                    if observed.get('deck_count') != 30 or not visible or (Counter(tracker.deck) | visible).total() > 30:
                        continue
                old_count = tracker.expected_count
                old_revision = tracker.confirmed_revision
                offer_count = frame_info[2].get('_offer_count', old_count) if frame_info else old_count
                observe_deck(client, observed)
                advanced = (tracker.expected_count is not None and (offer_count is None or tracker.expected_count > offer_count)
                            and tracker.confirmed_revision != old_revision)
                counted = (type(observed.get('deck_count')) is int
                           and observed.get('deck_count_source') not in {'visible', 'context'}
                           and observed['deck_count'] == tracker.expected_count
                           and not observed.get('redraft_edit'))
                if (frame_info and frame_info[2].get('stage') == 'legendary'
                        and (advanced or counted) and (tracker.expected_count or 0) >= 4):
                    watcher.opening_legendary = False
                    renew_offer(commit=True, count=tracker.expected_count)
                elif frame_info and tracker.phase == 'redraft_edit':
                    renew_offer(commit=True)
                elif (frame_info and not frame_info[2].get('stage') and
                      (advanced or counted and offer_count is not None and tracker.expected_count > offer_count)):
                    renew_offer(commit=True, count=tracker.expected_count)
            elif action == 'hide' and payload == watcher.offer_request[0]:
                frame_info = None
                scan_info = None
        update_sidebar()
        update_strategy()
        for revision, position, suggestion in strategy_results:
            if revision == strategy_revision:
                guide_plan = suggestion
                strategy_panel.update(position, suggestion)
                mulligan_plan = suggestion if suggestion.get('status') == 'mulligan' and watcher.mulligan_request else None
        repaint()

    def watch_game_log():
        reader = ArenaLogReader(cards=battle_catalog, opening=snapshot.get('opening'))
        previous = None
        while not watcher.stop.wait(.30):
            directory = watcher.game_directory
            retry = rebind_requested.is_set()
            if retry:
                rebind_requested.clear()
            moved = bool(directory and reader.directory != Path(directory))
            if retry or moved:
                reader = ArenaLogReader(directory or reader.directory, cards=battle_catalog, opening=snapshot.get('opening'))
            try:
                current = reader.current()
                available = current is not None and (retry or current != previous)
                reset = current is None and previous is not None and (moved or arena_log_rotated(previous, reader.directory))
                if available or reset:
                    results.put(('game_log', current))
                    previous = current
            except Exception:
                LOG.exception('Arena log unavailable; retrying')
                watcher.stop.wait(2)

    def watch_battle_log():
        reader = ArenaBattleReader()
        previous = None
        while not watcher.stop.wait(.18 if watcher.battle_active.is_set() else .38):
            directory = watcher.game_directory
            if directory and reader.directory != Path(directory):
                reader = ArenaBattleReader(directory)
            try:
                current = reader.current()
                if current != previous:
                    if (mulligan_history and current and current.mode not in CONSTRUCTED_MODES and current.mulligan_record
                            and current.mulligan_record != getattr(previous, 'mulligan_record', None)):
                        mulligan_jobs.put(current.mulligan_record)
                    results.put(('battle', current))
                    previous = current
            except Exception:
                LOG.exception('Power log unavailable; retrying')
                watcher.stop.wait(2)

    def watch_client_context():
        reader = ConstructedReader(ArenaLogReader().directory)
        previous = None
        while not watcher.stop.wait(.35):
            directory = watcher.game_directory
            if directory and reader.directory != Path(directory):
                reader = ConstructedReader(directory)
            try:
                context = reader.current(battle_catalog)
                if context != previous:
                    results.put(('client_context', context))
                    previous = context
            except OSError:
                watcher.stop.wait(.7)

    def watch_collection():
        from arena_constructed import ranked_picker_deck

        enable_physical_pixels()
        camera = GameCapture()
        previous = None
        while not watcher.stop.wait(.45):
            context = client_context
            if context.scene not in CONSTRUCTED_SCENES:
                previous = None
                continue
            if paused.is_set() or not (client := camera.active()):
                continue
            try:
                pixels = camera.grab(client)
                if pixels is None:
                    continue
                recognize = collection_deck if context.scene == 'COLLECTIONMANAGER' else ranked_picker_deck
                candidates = context.saved
                if manual_preview and manual_preview[0] == context.session and not any(
                        deck.name == manual_preview[1].name for deck in candidates):
                    candidates = (*candidates, manual_preview[1])
                saved = recognize(pixels, candidates)
                current = context, saved
                if current != previous and context == client_context and camera.active() == client:
                    LOG.info('constructed_deck_sync scene=%s cards=%s', context.scene, len(saved.cards) if saved else 0)
                    results.put(('collection_deck', current))
                    previous = current
            except (OSError, RuntimeError, ValueError):
                LOG.exception('Collection deck could not be read')
                watcher.stop.wait(1.5)

    def watch_mulligan_history():
        default_directory = ArenaLogReader().directory
        last_directory = None
        published = None
        pending = []
        while not watcher.stop.wait(.25):
            try:
                if published is None:
                    published = mulligan_history.stats()
                    results.put(('mulligan_rates', published))
                directory = Path(watcher.game_directory or default_directory)
                if directory != last_directory:
                    pending.extend(ingest_mulligans(directory))
                    last_directory = directory
                while not mulligan_jobs.empty():
                    pending.append(mulligan_jobs.get_nowait())
                if pending:
                    mulligan_history.merge(pending)
                    pending.clear()
                    measured = mulligan_history.stats()
                    if measured != published:
                        results.put(('mulligan_rates', measured))
                        published = measured
            except (OSError, sqlite3.Error, ValueError):
                LOG.exception('Arena mulligan history synchronization will retry')
                watcher.stop.wait(2)

    def plan_battle_turn():
        while not watcher.stop.is_set():
            try:
                job = strategy_jobs.get(timeout=.35)
            except Empty:
                continue
            while not strategy_jobs.empty():
                job = strategy_jobs.get_nowait()
            revision, position, cards, statistics, battle_mode, profession, starting_deck, local_rates = job
            try:
                suggestion = plan_battle_position(position, cards, statistics, mode=battle_mode,
                                                  class_name=profession, deck=starting_deck, mulligan_rates=local_rates)
            except Exception:
                LOG.exception('Battle strategy failed')
                suggestion = {'summary': '这次分析未完成，局面更新后会重试。', 'actions': [], 'next_turn': []}
            results.put(('strategy', (revision, position, suggestion)))

    def review_history(record):
        try:
            return review_run(record, battle_catalog, snapshot['stats'], rules)
        except Exception:
            LOG.exception('Arena recap could not be generated')
            return {'summary': '这轮记录已保存，复盘暂时无法生成。', 'recommendations': []}

    def save_observed_history():
        pending = []
        while not history_jobs.empty():
            pending.append(history_jobs.get_nowait())
        if pending:
            try:
                if history.merge(pending, reviewer=review_history):
                    results.put(('history', None))
            except (OSError, sqlite3.Error, ValueError):
                for record in pending:
                    history_jobs.put(record)
                raise

    def watch_history():
        default_directory = ArenaLogReader().directory
        previous_signature = None
        automatic_review = None
        next_scan = 0.0
        try:
            while not watcher.stop.wait(.35):
                try:
                    save_observed_history()
                    now = time.monotonic()
                    if now < next_scan and not history_rescan.is_set():
                        continue
                    history_rescan.clear()
                    next_scan = now + 12
                    directory = watcher.game_directory or default_directory
                    signature = history_signature(directory)
                    if signature != previous_signature:
                        recovered = ingest_history(directory, battle_catalog, days=14)
                        if history.merge(recovered, reviewer=review_history):
                            results.put(('history', None))
                        summaries = history.list_runs(14)
                        from arena_stats_refresh import personal_totals
                        commands.put(('personal_stats', personal_totals(history.list_runs(90))))
                        latest_completed = next((row['run_id'] for row in summaries if row.get('status') == 'completed'
                                                 and row.get('losses')), None)
                        if latest_completed and latest_completed != automatic_review:
                            tactical_jobs.put((latest_completed, None))
                            automatic_review = latest_completed
                        if prediction_store:
                            completed = [history.get_run(row['run_id']) for row in summaries
                                         if row.get('status') == 'completed']
                            try:
                                prediction_store.update_outcomes([row for row in completed if row])
                            except (OSError, sqlite3.Error, ValueError):
                                LOG.exception('Arena forecast calibration could not be updated')
                        fields = ('mode', 'class_name', 'wins', 'losses', 'match_count', 'status')
                        results.put(('prediction_context', {row['run_id']: {key: row.get(key) for key in fields}
                                                            for row in summaries}))
                        previous_signature = signature
                except (OSError, sqlite3.Error, ValueError):
                    LOG.exception('Arena history synchronization will retry')
                    watcher.stop.wait(2)
        finally:
            try:
                save_observed_history()
            except (OSError, sqlite3.Error, ValueError):
                LOG.exception('Arena history final flush failed')

    def review_battles():
        default_directory = ArenaLogReader().directory
        while not watcher.stop.is_set():
            try:
                run_id, match_id = tactical_jobs.get(timeout=.5)
            except Empty:
                continue
            pending = []
            try:
                run = history.get_run(run_id) or {}
                pending = [match for match in run.get('matches', ()) if match.get('outcome') == 'loss'
                           and (match_id is None or match.get('match_id') == match_id)
                           and (match.get('tactical_review') or {}).get('status') != 'reviewed']
                reports = build_tactical_reviews(watcher.game_directory or default_directory, pending, battle_catalog) if pending else {}
            except Exception:
                LOG.exception('Arena turn review failed')
                reports = {}
            updates = []
            for match in pending:
                identifier = match['match_id']
                report = reports.get(identifier) or {'status': 'unavailable', 'summary': '本场暂时缺少可核对的战斗决策。',
                                                     'evidence_note': '可在炉石日志可用后重新分析。', 'turns': []}
                updates.append({'match_id': identifier, 'outcome': 'loss', 'tactical_review': report})
            changed = False
            if updates:
                try:
                    changed = history.merge([{'run_id': run_id, 'matches': updates}])
                except (OSError, sqlite3.Error, ValueError):
                    LOG.exception('Arena turn review could not be saved')
            if changed:
                results.put(('history', None))
            for match in updates:
                results.put(('tactical_review', (run_id, match['match_id'], match['tactical_review'])))
            if match_id is not None and not updates:
                results.put(('tactical_review', (run_id, match_id, None)))

    def plan_deck_prediction():
        while not watcher.stop.is_set():
            try:
                key, data, active_rules, observed_at = prediction_jobs.get(timeout=.4)
                while not prediction_jobs.empty():
                    key, data, active_rules, observed_at = prediction_jobs.get_nowait()
            except Empty:
                continue
            run_id, deck, class_name, deck_mode, wins, losses, can_record, _, _ = key
            calibration = ()
            if prediction_store:
                try:
                    calibration = prediction_store.calibration(deck_mode, exclude_run_id=run_id)
                except (OSError, sqlite3.Error, ValueError):
                    LOG.exception('Arena forecast calibration unavailable')
            try:
                forecast = predict_deck(deck, data, class_name=class_name, mode=deck_mode, run_id=run_id,
                                        calibration=calibration, wins=wins, losses=losses, rules=active_rules)
            except (OSError, sqlite3.Error, ValueError):
                LOG.exception('Arena deck prediction could not be calculated')
                forecast = {'model_status': 'unavailable', 'deck_size': 30, 'details': ['暂时无法计算这套牌的预计胜场。']}
            if can_record and prediction_store:
                try:
                    prediction_store.record_baseline(run_id, forecast, recorded_at=observed_at)
                except (OSError, sqlite3.Error, ValueError):
                    LOG.exception('Arena initial deck forecast could not be saved')
            results.put(('prediction', (key, forecast)))

    def plan_cuts():
        while not watcher.stop.is_set():
            try:
                job = cut_jobs.get(timeout=.4)
                while not cut_jobs.empty():
                    job = cut_jobs.get_nowait()
            except Empty:
                continue
            key, data, active_rules = job
            deck, profession, _, expected_count = key
            try:
                plan = recommend_cuts(deck, data['cards'], data['stats'], active_rules, class_name=profession,
                                      current_count=expected_count)
                results.put(('cut_plan', (key, plan)))
            except Exception:
                LOG.exception('Redraft cut planning failed')
                results.put(('cut_plan', (key, {'current_count': expected_count or len(deck), 'target_count': 30,
                                                'recommendations': (), 'notes': ['暂时无法计算剔除建议。']})))

    Thread(target=tray.run, daemon=True).start()
    history_worker = None
    if startup_check is None:
        Thread(target=watcher.run, daemon=True).start()
        Thread(target=watch_game_log, daemon=True).start()
        Thread(target=watch_battle_log, daemon=True).start()
        Thread(target=watch_client_context, daemon=True).start()
        Thread(target=watch_collection, daemon=True).start()
        if mulligan_history:
            Thread(target=watch_mulligan_history, daemon=True).start()
        Thread(target=plan_battle_turn, daemon=True).start()
        Thread(target=plan_deck_prediction, daemon=True).start()
        if history is not None:
            history_worker = Thread(target=watch_history, daemon=True)
            history_worker.start()
            Thread(target=review_battles, daemon=True).start()
        Thread(target=plan_cuts, daemon=True).start()
        Thread(target=watcher.run_deck, args=(Recognizer(snapshot['cards']),), daemon=True).start()
    else:
        def simulate_tray_click():
            from pystray._win32 import win32

            initially_visible = root.state() == 'normal'
            root.withdraw()
            tray()

            def verify(left_click):
                sidebar.show((50, 70, 310, 525))
                cards = ['VAC_407', 'BE_555', 'WW_807', 'WW_807', 'WORK_018', 'END_013', 'UNG_809', 'BE_900']
                sidebar.update(make_deck_model(snapshot['cards'], cards, rules, class_name='HUNTER',
                                              mode='underground', expected_count=len(cards)))
                card_text = [sidebar.card_canvas.itemcget(item, 'text') for item in sidebar.card_canvas.find_all()
                             if sidebar.card_canvas.type(item) == 'text']
                body_labels = [caption for caption in card_text if '达标' in caption or '身材偏低' in caption]
                art_loaded = sum(load_strip(card) is not None for card in dict.fromkeys(cards))
                sample_cuts = recommend_cuts((cards * 5)[:35], snapshot['cards'], snapshot['stats'], rules,
                                             class_name='HUNTER')
                sidebar.select_tab('曲线与标签')
                sidebar.update_battle({'match_id': 'startup-test', 'turn': 2,
                                       'own_played': [{'name': '快速射击', 'cost': 2, 'count': 1}],
                                       'own_graveyard': [{'id': 'VAC_410t', 'name': '愤怒的小鸟', 'cost': 3,
                                                         'count': 1, 'origin': 'generated'}],
                                       'opponent_played': [], 'opponent_graveyard': [],
                                       'remaining': [{'id': 'WW_807', 'name': '秃鹫信使', 'cost': 2, 'count': 2}],
                                       'remaining_count': 2, 'remaining_status': 'exact', 'remaining_exact': True,
                                       'active': True, 'phase': 'playing'})
                battle_tab = sidebar.active_tab
                sidebar.select_tab('对局')
                sidebar.select_battle_section('graveyard')
                graveyard_rendered = any('愤怒的小鸟' in sidebar.battle_canvas.itemcget(item, 'text')
                                         for item in sidebar.battle_canvas.find_all()
                                         if sidebar.battle_canvas.type(item) == 'text')
                sidebar.select_tab('已选牌')
                draw_caption = str(sidebar.tabs['已选牌'].cget('text'))
                topmost = sidebar.ensure_topmost()
                sidebar.update_battle(None)
                draft_caption = str(sidebar.tabs['已选牌'].cget('text'))
                sidebar.select_tab('曲线与标签')
                sample = Image.new('RGB', (1280, 720), '#243742')
                overlay.show_pending((0, 0), sample, None, 1.5)
                choices = {'stage': 'hero', 'ids': ['WARRIOR', 'SHAMAN', 'DEATHKNIGHT']}
                choice_rows, comparison = opening_rows(choices, snapshot, rules, 'underground')
                hero_badges = opening_badges(choices, choice_rows, comparison)
                overlay.show_choices((0, 0), sample, [(270, 128), (580, 128), (890, 128)],
                                     hero_badges, 2)
                groups = {'stage': 'legendary', 'ids': ['END_017', 'BE_009', 'TIME_038'], 'hero': 'WARLOCK'}
                group_rows, comparison = opening_rows(groups, snapshot, rules, 'underground')
                group_badges = opening_badges(groups, group_rows, comparison)
                overlay.hide()
                position = {'turn': 5, 'own_turn': True, 'turn_started_at': time.time() - 8,
                            'decision_ready': True, 'mana': 2, 'max_mana': 2, 'next_mana': 3,
                            'own_hand': [{'entity_id': 3, 'card_id': 'UNG_809', 'cost': 1, 'legal': True}],
                            'own_hand_count': 1, 'opponent_hand_count': 3, 'own_board': [], 'opponent_board': [],
                            'own_hero': {'health': 30, 'armor': 0, 'attack': 0, 'can_attack': False},
                            'opponent_hero': {'health': 26, 'armor': 0, 'attack': 0, 'can_attack': False},
                            'hero_power': {'cost': 2, 'ready': True, 'card_id': 'DS1h_292'}}
                suggestion = plan_battle_position(position, battle_cards, snapshot['stats'])
                strategy_panel.update(position, suggestion)
                win_position = {**position, 'max_mana': 4, 'opponent_board_attack': 0, 'own_board_attack': 0}
                strategy_panel.update_win(('startup',), position['turn'], estimate_win(win_position, battle_cards))
                strategy_panel.show((90, 40, 1280, 720))
                strategy_panel.refresh_clock()
                strategy_topmost = strategy_panel.ensure_topmost()
                guide_default_off = not strategy_panel.guide_enabled
                strategy_panel.guide_button.invoke()
                guide_overlay.update((90, 40, 1280, 720), {
                    **position, 'own_hand': [dict(position['own_hand'][0], zone_position=1)],
                    'opponent_hero': dict(position['opponent_hero'], entity_id=6),
                }, {'status': 'ready', 'actions': [{'kind': 'play', 'source_entity_id': 3, 'target_id': 6}]})
                guide_shown = strategy_panel.guide_enabled and bool(guide_overlay._key)
                strategy_panel.guide_button.invoke()
                guide_overlay.update(None, None, None)
                discover_position = {**position, 'mana': 4, 'max_mana': 4, 'decision_ready': False,
                                     'opponent_hero': {**position['opponent_hero'], 'health': 6},
                                     'choice': {'kind': 'discover', 'options': [
                                         {'card_id': card_id} for card_id in ('DRG_079', 'CS2_029', 'UNG_809')]}}
                discover = plan_battle_position(discover_position, battle_cards, snapshot['stats'])
                strategy_panel.update(discover_position, discover)
                displayed_discover = strategy_panel._status == '发现选牌'
                effect_position = {**position, 'decision_ready': False, 'own_board_slots': 1,
                                   'own_board': [{'entity_id': 12, 'card_id': 'BE_204', 'attack': 6, 'health': 7}],
                                   'choice': {'kind': 'effect', 'source_card_id': 'BE_204', 'source_entity_id': 12,
                                              'options': [{'card_id': f'BE_013t{i}', 'entity_id': 20 + i}
                                                          for i in range(1, 5)]}}
                effect = plan_battle_position(effect_position, battle_cards, snapshot['stats'])
                strategy_panel.update(effect_position, effect)
                displayed_effect = strategy_panel._status == '选择效果'
                strategy_panel.update(position, suggestion)
                dashboard_default = panel.view_name == 'history'
                panel.show_history()
                root.update_idletasks()
                history_open = panel.view_name == 'history' and panel.history_view.winfo_ismapped()
                dashboard_columns = (bool(panel.history_view.run_list.winfo_ismapped()),
                                     bool(panel.history_view.content.winfo_ismapped()),
                                     bool(panel.history_view.deck_panel.winfo_ismapped())) if history_open else ()
                history_count = len(history.list_runs(14)) if history else 0
                panel.show_draft()
                portrait = load_card('DRG_079')
                # Exercise packaged widgets without changing the player's unread state.
                announcements.dialog.show(announcements.entries, announcements.current)
                root.update_idletasks()
                announcement_ok = bool(announcements.dialog.window.winfo_viewable() and announcements.entries)
                announcements.close()
                if not announcement_ok:
                    raise RuntimeError('Announcement window unavailable')
                report = {'main_panel': initially_visible, 'tray_reopened_panel': left_click,
                          'announcements': announcement_ok,
                          'tray_right_menu_reopened_panel': root.state() == 'normal',
                          'native_overlay': bool(overlay.hwnd), 'card_count': len(snapshot['cards']),
                          'sidebar': bool(sidebar.hwnd), 'sidebar_tab': sidebar.active_tab, 'waiting_overlay': True,
                          'hero_hover_overlay': True, 'draft_cards': sidebar.model['deck_count'],
                          'strategy': bool(sidebar.model['strategy']['text']),
                          'deck_filters': len(sidebar.filter_buttons), 'battle_tab': battle_tab,
                          'sidebar_topmost': topmost, 'loaded_art': art_loaded, 'redraft_cut_count': sample_cuts['cut_count'],
                          'redraft_kept': len(sample_cuts['remaining_deck']), 'battle_graveyard': graveyard_rendered,
                          'battle_draw_tab': draw_caption, 'draft_tab_restored': draft_caption == '已选牌',
                          'routine_body_labels': body_labels, 'history_open': history_open,
                          'dashboard_default': dashboard_default, 'dashboard_columns': dashboard_columns,
                          'desktop_opacities': [float(window.attributes('-alpha'))
                                                for window in (root, sidebar.window, strategy_panel.window)],
                          'history_count': history_count, 'draft_view_restored': panel.view_name == 'draft',
                          'portrait_available': bool(portrait), 'strategy_visible': bool(strategy_panel.visible),
                          'strategy_topmost': bool(strategy_topmost),
                          'guide_default_off': guide_default_off, 'guide_shown': guide_shown,
                          'guide_cleared': not strategy_panel.guide_enabled and not guide_overlay._key,
                          'redraft_candidates': len(sample_cuts['candidates']),
                          'strategy_actions': [action['kind'] for action in suggestion['actions']],
                          'discover_displayed': displayed_discover, 'discover_options': len(discover['choice_rows']),
                          'discover_recommended': next((action['card_id'] for action in discover['actions']), None),
                          'effect_displayed': displayed_effect, 'effect_options': len(effect.get('choice_rows') or ()),
                          'effect_benefits': effect.get('benefits'), 'own_win_estimate': strategy_panel.win_percent.get(),
                          'opening_hero_badges': [row['badge_text'] for row in hero_badges],
                          'opening_group_scores': [row['score'] for row in group_badges]}
                if startup_draft is not None:
                    with Image.open(startup_draft) as fixture:
                        pick_frame = fixture.convert('RGB')
                    started = time.monotonic()
                    pick, _ = watcher._recognize_offer(pick_frame, started, started + AUTO_SCAN_SECONDS)
                    if pick is None:
                        fallback = time.monotonic()
                        pick, _ = watcher._recognize_offer(pick_frame, fallback, fallback + AUTO_SCAN_SECONDS,
                                                           allow_partial=True)
                    pick_scores = evaluate(pick, snapshot, rules, mode, hero) if pick and not pick.get('stage') else None
                    if pick_scores:
                        overlay.show((0, 0), pick_frame, pick['anchors'], pick_scores)
                    report['ordinary_draft'] = {
                        'ids': pick['ids'] if pick else [],
                        'badges': sum(row['score'] is not None for row in pick_scores or ()),
                        'scores': [row['score'] for row in pick_scores or ()],
                        'partial': bool(pick and pick.get('partial')),
                        'native_rendered': bool(overlay.hwnd and pick_scores),
                        'frame_to_overlay_seconds': round(time.monotonic() - started, 3),
                        'hero': pick.get('hero') if pick else None,
                        'redraft_index': pick.get('redraft_index') if pick else None,
                        'failure': watcher.recognizer.last_offer_failure,
                    }
                    overlay.hide()
                strategy_panel.update({'turn': 5, 'finished': True, 'outcome': 'loss'}, None)
                strategy_panel.update_win(('startup',), 5, None, finished=True, outcome='loss')
                full_deck = (cards * 4)[:30]
                complete_model = make_deck_model(snapshot['cards'], full_deck, rules, class_name='HUNTER',
                                                 mode='underground', expected_count=30)
                complete_model['prediction'] = predict_deck(full_deck, snapshot, class_name='HUNTER',
                                                             mode='underground', rules=rules)
                sidebar.update(complete_model)
                sidebar.show_full_deck()
                sidebar.select_tab('曲线与标签')
                root.update_idletasks()
                curve_shapes = sidebar.chart.find_withtag('curve-series')
                report['mana_curve'] = {'target': complete_model['curve_reference']['target'],
                                        'reference_line': len(sidebar.chart.find_withtag('curve-reference')) == 1,
                                        'current_line': len(sidebar.chart.find_withtag('curve-current')) == 1,
                                        'colors': [sidebar.chart.itemcget(item, 'fill') for item in curve_shapes],
                                        'reference_label': sidebar.curve_reference_text.get(),
                                        'current_label': sidebar.curve_current_text.get()}
                location_position = {**position, 'mana': 4, 'max_mana': 4, 'next_mana': 5,
                                     'own_hand': [{'entity_id': 4, 'card_id': 'VAC_425', 'cost': 4, 'legal': True}],
                                     'hero_power': None}
                location_plan = plan_battle_position(location_position, battle_cards, snapshot['stats'])
                report['location_plan'] = {
                    'actions': [row['kind'] for row in location_plan['actions']],
                    'current_damage': location_plan['benefits'].get('location_damage_now'),
                    'damage_cap': location_plan['benefits'].get('location_damage_remaining'),
                }
                next_position = {
                    **position, 'mana': 0, 'max_mana': 5, 'next_mana': 6, 'hero_power': None,
                    'own_hand': [{'entity_id': 10, 'card_id': 'CS2_029', 'legal': False,
                                  'play_error': 'REQ_ENOUGH_MANA'},
                                 {'entity_id': 11, 'card_id': 'EX1_066', 'legal': False,
                                  'play_error': 'REQ_ENOUGH_MANA'}],
                    'own_hand_count': 2,
                    'opponent_board': [{'entity_id': 12, 'card_id': 'CS2_200', 'attack': 5, 'health': 5}],
                }
                next_plan = plan_battle_position(next_position, battle_cards, snapshot['stats'])
                report['next_plan'] = {
                    'steps': [{key: row.get(key) for key in ('projected_kind', 'card_id', 'target_id', 'mana')}
                              for row in next_plan.get('next_turn', ())],
                    'summary': next_plan.get('next_summary'),
                }
                report.update(strategy_after_loss=strategy_panel.visible, confirmed_loss_win=strategy_panel.win_percent.get(),
                              restored_deck_cards=sidebar.model['deck_count'], score_label=sidebar.prediction_score.get(),
                              forecast_label=sidebar.prediction_wins.get())
                startup_check.write_text(json.dumps(report, indent=2), encoding='utf-8')
                strategy_panel.close()
                sidebar.close()
                root.destroy()

            def choose_popup_item():
                left_click = root.state() == 'normal'
                root.withdraw()
                native_popup = win32.TrackPopupMenuEx
                native_cursor = win32.GetCursorPos
                try:
                    # Simulate Windows returning the first menu item, through
                    # pystray's right-button notification handler. The test
                    # has no real popup or cursor on an isolated desktop.
                    win32.GetCursorPos = lambda *_: True
                    win32.TrackPopupMenuEx = lambda *_: 1
                    tray._on_notify(0, win32.WM_RBUTTONUP)
                finally:
                    win32.GetCursorPos = native_cursor
                    win32.TrackPopupMenuEx = native_popup
                root.after(225, lambda: verify(left_click))

            root.after(225, choose_popup_item)

        root.after(225, simulate_tray_click)
    try:
        schedule_repeating(root, 75, 'capture presentation', tick)
        schedule_repeating(root, 45, 'tray commands', pump_commands)
        schedule_repeating(root, 24, 'pointer sampling', watch_pointer)
        schedule_repeating(root, 250, 'battle turn clock', strategy_panel.refresh_clock)
        if startup_check is None:
            from arena_stats_refresh import start_background
            start_background(panel, lambda: arena_data.refresh_data(ROOT, cache_dir=HOME),
                             busy=lambda: loading, on_change=lambda data: commands.put(('updated', data)))
            schedule_repeating(root, 150, 'software updates', updater.tick)
            root.after(150, arena_update.signal_started, root)
        root.mainloop()
    finally:
        updater.dismiss()
        watcher.stop.set()
        if history_worker is not None:
            history_worker.join(timeout=1)
        tray.stop()
        overlay.close()
        mulligan_overlay.close()
        plague_overlay.close()
        guide_overlay.close()
        if strategy_panel.hwnd:
            strategy_panel.close()
        if sidebar.hwnd:
            sidebar.close()


def main():
    if sys.argv[1:2] == ['--apply-update']:
        if len(sys.argv) not in (3, 4) or sys.argv[3:] not in ([], ['--start-in-tray']):
            raise SystemExit(2)
        raise SystemExit(arena_update.run_worker(sys.argv[2], len(sys.argv) == 4))
    parser = argparse.ArgumentParser()
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument('--check-image', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-battle', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-deck-screen', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-history', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-review', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-strategy', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-cuts', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-prediction', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-stat-import', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-history-export', type=Path, help=argparse.SUPPRESS)
    checks.add_argument('--check-startup', action='store_true', help=argparse.SUPPRESS)
    checks.add_argument('--check-updates', action='store_true', help=argparse.SUPPRESS)
    checks.add_argument('--check-refresh', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--startup-draft-fixture', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--check-deck-logs', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--quick-scan', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--check-mode', choices=MODE_LABELS, help=argparse.SUPPRESS)
    parser.add_argument('--check-hero', choices=HERO_CLASSES, help=argparse.SUPPRESS)
    parser.add_argument('--start-in-tray', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--write-result', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.write_result is not None:
        args.write_result = args.write_result.resolve()
    if args.check_refresh:
        from tempfile import TemporaryDirectory
        if not args.write_result:
            parser.error('--check-refresh needs --write-result')
        with TemporaryDirectory(prefix='arena-refresh-test-') as temp:
            fresh = arena_data.refresh_data(ROOT, cache_dir=Path(temp))
            choices = {'stage': 'hero', 'ids': ['PALADIN', 'DEATHKNIGHT', 'MAGE']}
            rows, comparison = opening_rows(choices, fresh, (), 'underground')
            report = dict(version=arena_update.VERSION, platform=arena_update.target(),
                          pool=fresh['metadata']['pool'], failures=fresh['metadata']['stats_refresh_failed'],
                          heroes=len(fresh['opening']['hero_stats']), packages=len(fresh['opening']['legendary_group_stats']),
                          dates=[row.get('observed_date') for row in rows],
                          ratings=[row.get('rating') for row in rows],
                          metrics=[b['stats_band'] for b in opening_badges(choices, rows, comparison)])
            args.write_result.write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
        return
    if args.check_updates:
        if args.write_result is None:
            parser.error('--check-updates needs --write-result')
        data, _ = arena_update.check()
        report = {'current': arena_update.display_version(), 'platform': arena_update.target(),
                  'latest': arena_update.display_version(data['version'], data['revision']),
                  'available': arena_update.newer(data),
                  'sha256': data.get(arena_update.target(), {}).get('sha256')}
        args.write_result.write_text(json.dumps(report, indent=2), encoding='utf-8')
        return
    if args.check_startup:
        # Exercise packaged TLS dependencies without requiring network access.
        import ssl
        context = ssl.create_default_context()
        if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
            raise RuntimeError('HTTPS 证书验证不可用。')
    enable_physical_pixels()
    snapshot = arena_data.load_data(ROOT, cache_dir=HOME)
    if args.check_stat_import is not None:
        if args.write_result is None:
            parser.error('--check-stat-import needs --write-result')
        imported = arena_data.import_stats(args.check_stat_import, ROOT, cache_dir=HOME)
        args.write_result.write_text(json.dumps({'stats': len(imported['stats']), 'metadata': imported['metadata']},
                                                ensure_ascii=False, indent=2), encoding='utf-8')
        return
    if args.check_history_export is not None:
        from arena_battle_catalog import complete_battle_catalog
        from arena_history import ArenaHistory
        from arena_history_export import export_history

        if args.write_result is None:
            parser.error('--check-history-export needs --write-result')
        history = ArenaHistory(args.check_history_export)
        records = [record for row in history.list_runs() if (record := history.get_run(row['run_id']))]
        if not records:
            raise ValueError('没有可导出的竞技场记录。')
        export_history(args.write_result, records, cards=complete_battle_catalog(snapshot['cards']))
        return
    if args.check_startup:
        if args.write_result is None:
            parser.error('--check-startup needs --write-result')
        live(snapshot, startup_check=args.write_result, startup_draft=args.startup_draft_fixture)
        return
    if args.check_history is not None:
        from arena_battle_catalog import complete_battle_catalog
        from arena_card_art import load_card
        from arena_history import ArenaHistory
        from arena_history_ingest import ingest_history
        from arena_history_review import review_run

        if args.write_result is None:
            parser.error('--check-history needs --write-result')
        catalog = complete_battle_catalog(snapshot['cards'])
        rules = build_rules(snapshot['cards'])
        history = ArenaHistory(HOME / 'history.sqlite3')
        records = ingest_history(args.check_history, catalog, days=14)
        history.merge(records, reviewer=lambda run: review_run(run, catalog, snapshot['stats'], rules))
        reopened = ArenaHistory(history.path)
        runs = [reopened.get_run(row['run_id']) for row in reopened.list_runs(14)]
        art = load_card('DRG_079')
        args.write_result.write_text(json.dumps({'runs': runs, 'portrait_size': art.size if art else None},
                                                ensure_ascii=False, indent=2), encoding='utf-8')
        return
    if args.check_review is not None:
        from arena_battle_catalog import complete_battle_catalog
        from arena_history_ingest import ingest_history
        from arena_history_review import review_run
        from arena_tactical_review import build_tactical_reviews

        if args.write_result is None:
            parser.error('--check-review needs --write-result')
        catalog = complete_battle_catalog(snapshot['cards'])
        records = ingest_history(args.check_review, catalog, days=14)
        run = next((record for record in records if record.get('status') == 'completed' and record.get('losses')), None)
        if not run:
            raise ValueError('No completed Arena draft with a recorded defeat')
        losses = [match for match in run['matches'] if match.get('outcome') == 'loss']
        reports = build_tactical_reviews(args.check_review, losses, catalog)
        review = review_run(run, catalog, snapshot['stats'], build_rules(snapshot['cards']))
        args.write_result.write_text(json.dumps({'run_id': run['run_id'], 'format': run['mode'], 'class_name': run['class_name'],
                                                'wins': run['wins'], 'losses': run['losses'], 'ended_at': run['ended_at'],
                                                'deck': review['deck_profile'], 'reports': reports},
                                               ensure_ascii=False, indent=2), encoding='utf-8')
        return
    if args.check_strategy is not None:
        from arena_battle_catalog import complete_battle_catalog
        from arena_battle_win import estimate_win
        from arena_mulligan_history import MulliganHistory

        if args.write_result is None:
            parser.error('--check-strategy needs --write-result')
        replay = json.loads(args.check_strategy.read_text(encoding='utf-8-sig'))
        positions = replay if isinstance(replay, list) else [replay]
        cards = {card['id']: card for card in complete_battle_catalog(snapshot['cards'])}
        local_history = HOME / 'mulligan-history.sqlite3'
        mulligan_rates = MulliganHistory(local_history).stats() if local_history.is_file() else {}
        measured = []
        for position in positions:
            start = time.perf_counter()
            plan = plan_battle_position(position, cards, snapshot['stats'], mode=position.get('mode', 'arena'),
                                        class_name=args.check_hero, deck=position.get('starting_deck') or (),
                                        mulligan_rates=mulligan_rates)
            estimate = None if position.get('mulligan') else estimate_win(position, cards)
            measured.append({'wall_ms': round((time.perf_counter() - start) * 1000, 3), 'plan': plan, 'win': estimate})
        args.write_result.write_text(json.dumps(measured, ensure_ascii=False, indent=2), encoding='utf-8')
        return
    if args.check_battle is not None:
        from arena_battle import ArenaBattleReader, make_battle_model
        from arena_battle_catalog import complete_battle_catalog

        if args.write_result is None:
            parser.error('--check-battle needs --write-result')
        battle_catalog = complete_battle_catalog(snapshot['cards'])
        state = ArenaBattleReader(args.check_battle).current()
        baseline = ()
        saved = source = None
        if state and state.mode == 'ranked':
            context = ConstructedReader(args.check_battle).current(battle_catalog)
            saved, source = RankedDeckDisplay().resolve(context, state, battle_catalog)
            baseline = saved.cards if saved else ()
        elif state and state.active and state.mode not in CONSTRUCTED_MODES:
            draft = ArenaLogReader(args.check_battle, cards=battle_catalog, opening=snapshot.get('opening')).current()
            if draft and draft.phase == 'ACTIVE_DRAFT_DECK':
                tracker = DraftTracker(cards=battle_catalog)
                tracker.observe_log(draft)
                baseline = arena_battle_baseline(state, tracker, ())
        report = make_battle_model(state, battle_catalog, starting_deck=baseline) if state else {}
        if state and state.active and state.mode not in CONSTRUCTED_MODES:
            report.update(initial_deck_count=len(baseline), initial_deck_source=draft.exact_source if draft else None)
        if state and state.position and (state.position.get('choice') or {}).get('kind') == 'assemble':
            report['assemble'] = plan_battle_position(state.position, battle_catalog, mode=state.mode)
        if state and state.mode == 'ranked':
            from arena_card_art import load_card, load_card_render, load_strip

            report.update(initial_deck_count=len(baseline), initial_deck_source=source,
                          strategy_title=live_status_text(state.mode, 'waiting'))
            distinct = set(baseline)
            localized = {card for card in distinct if load_card_render(card) is not None}
            report['deck_art'] = {
                'distinct_cards': len(distinct),
                'row_images': sum(load_strip(card) is not None for card in distinct),
                'hover_images': len(localized) + sum(load_card(card) is not None for card in distinct - localized),
                'full_zhcn_hover_images': len(localized),
            }
            if state.position:
                report['strategy'] = plan_battle_position(state.position, battle_catalog, snapshot['stats'],
                                                          mode=state.mode, class_name=hero_class(state.local_hero),
                                                          deck=baseline)
        args.write_result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if state is None:
            raise SystemExit(2)
        return
    if args.check_deck_screen is not None:
        from arena_battle_catalog import complete_battle_catalog
        from arena_constructed import ranked_picker_deck

        if args.write_result is None or args.check_deck_logs is None:
            parser.error('--check-deck-screen needs --write-result and --check-deck-logs')
        cards = complete_battle_catalog(snapshot['cards'])
        saved = ConstructedReader(args.check_deck_logs).current(cards).saved
        with Image.open(args.check_deck_screen) as file:
            frame = file.convert('RGB')
        start = time.perf_counter()
        deck = collection_deck(frame, saved)
        source = 'collection'
        if deck is None:
            source = 'picker'
            deck = ranked_picker_deck(frame, saved)
        report = {'source': source if deck else None, 'card_count': len(deck.cards) if deck else 0,
                  'deck_name': deck.name if deck else None, 'elapsed': round(time.perf_counter() - start, 3)}
        args.write_result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if deck is None:
            raise SystemExit(2)
        return
    if args.check_prediction is not None:
        from arena_battle_catalog import complete_battle_catalog
        from arena_deck_prediction import predict_deck
        from arena_history_ingest import ingest_history

        if args.write_result is None:
            parser.error('--check-prediction needs --write-result')
        catalog = complete_battle_catalog(snapshot['cards'])
        draft = ArenaLogReader(args.check_prediction, cards=catalog, opening=snapshot.get('opening')).current()
        if draft is None:
            raise ValueError('No current Arena draft in the supplied game directory')
        tracker = DraftTracker()
        tracker.observe_log(draft)
        run_id = str(draft.token[1])
        archived = next((run for run in ingest_history(args.check_prediction, catalog) if run['run_id'] == run_id), {})
        wins, losses = archived.get('wins') or 0, archived.get('losses') or 0
        forecast = predict_deck(tracker.verified_deck, snapshot, class_name=archived.get('class_name') or log_hero(draft),
                                mode=archived.get('mode') or args.check_mode or 'arena', run_id=run_id,
                                wins=wins, losses=losses)
        diagnostics = {'forecast': forecast, 'recognized_cards': len(tracker.deck), 'verified_cards': len(tracker.verified_deck),
                       'distinct_cards': len(set(tracker.verified_deck)), 'exact_source': draft.exact_source,
                       'match_checkpoint': draft.has_match_checkpoint}
        args.write_result.write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding='utf-8')
        return
    if args.check_cuts is not None:
        from arena_card_art import load_strip
        from arena_redraft import recommend_cuts

        if args.write_result is None:
            parser.error('--check-cuts needs --write-result')
        replay = json.loads(args.check_cuts.read_text(encoding='utf-8-sig'))
        deck = replay['deck']
        cards = snapshot['cards']
        rules = build_rules(cards)
        class_name = replay.get('hero')
        report = recommend_cuts(deck, cards, snapshot['stats'], rules, class_name=class_name)
        report['draft_rows'] = make_deck_model(cards, deck, rules, class_name=class_name,
                                               mode='underground', expected_count=len(deck))['rows']
        report['artwork_loaded'] = sum(load_strip(card_id) is not None for card_id in deck)
        args.write_result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        return
    if args.check_image is None:
        from ctypes import WinDLL, get_last_error
        from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPVOID

        kernel = WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.argtypes = (LPVOID, BOOL, LPCWSTR)
        kernel.CreateMutexW.restype = HANDLE
        kernel.CloseHandle.argtypes = (HANDLE,)
        kernel.CreateEventW.argtypes = (LPVOID, BOOL, BOOL, LPCWSTR)
        kernel.CreateEventW.restype = HANDLE
        kernel.SetEvent.argtypes = (HANDLE,)
        kernel.WaitForSingleObject.argtypes = (HANDLE, DWORD)
        kernel.WaitForSingleObject.restype = DWORD
        instance_id = arena_update.VERSION.replace('.', '') + 'R' + str(arena_update.REVISION)
        instance = kernel.CreateMutexW(None, False, r'Local\ArenaDraftCompanionLiveV' + instance_id)
        if not instance:
            raise RuntimeError('无法创建竞技场助手实例。')
        already_running = get_last_error() == 183
        activation = kernel.CreateEventW(None, False, False, r'Local\ArenaDraftCompanionPanelV' + instance_id)
        try:
            if already_running and activation and not args.start_in_tray:
                kernel.SetEvent(activation)
            elif not already_running:
                live(snapshot, activate=lambda: bool(activation) and kernel.WaitForSingleObject(activation, 0) == 0,
                     start_hidden=args.start_in_tray)
        finally:
            if activation:
                kernel.CloseHandle(activation)
            kernel.CloseHandle(instance)
        return
    from arena_opening_vision import OpeningRecognizer
    from arena_vision import Recognizer

    mode, hero = load_settings()
    mode, hero = args.check_mode or mode, args.check_hero or hero
    with Image.open(args.check_image) as file:
        recognizer = Recognizer(snapshot['cards'])
        opening = OpeningRecognizer(snapshot['cards'])
        frame = file.convert('RGB')
        start = time.perf_counter()
        detection = opening.recognize(frame, class_name=hero)
        if detection is None:
            detection = recognizer.recognize(frame, class_name=hero, include_deck=not args.quick_scan)
            detection = opening.from_card_offer(detection, frame.size) or detection
        if detection is None and not args.quick_scan:
            recovered = recognizer.recognize_deck(frame, class_name=hero, recover=True)
            if recovered and recovered.get('deck_count_source') == 'viewer':
                detection = recovered
    report = {'recognition': detection, 'ocr_seconds': round(time.perf_counter() - start, 3)}
    if detection is None:
        report['failure'] = recognizer.last_offer_failure
    rules = build_rules(snapshot['cards'])
    if detection and detection.get('stage'):
        choice_rows, comparison = opening_rows(detection, snapshot, rules, mode, hero)
        report.update(opening=choice_rows, comparison=comparison,
                      badges=opening_badges(detection, choice_rows, comparison))
    elif detection and detection.get('deck_count_source') == 'viewer':
        report['sidebar_model'] = make_deck_model(snapshot['cards'], detection['visible_deck'], rules,
                                                  class_name=detection.get('hero') or hero, mode=mode,
                                                  expected_count=detection['deck_count'])
    elif detection is not None:
        report['scores'] = evaluate(detection, snapshot, rules, mode, hero)
        tracker = DraftTracker()
        tracker.observe(detection)
        report['sidebar_model'] = make_deck_model(snapshot['cards'], tracker.deck, rules,
                                                  class_name=hero or tracker.hero, mode=mode,
                                                  expected_count=tracker.expected_count, offers=detection['ids'])
    if args.write_result:
        args.write_result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    if detection is None:
        raise SystemExit(2)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        import sys

        diagnostics = ('--check-startup', '--check-updates', '--check-image', '--check-history', '--check-review', '--check-battle',
                       '--check-deck-screen', '--check-cuts', '--check-prediction',
                       '--check-strategy', '--check-stat-import')
        if any(flag in sys.argv for flag in diagnostics) and '--write-result' in sys.argv:
            Path(sys.argv[sys.argv.index('--write-result') + 1]).write_text(
                json.dumps({'error': str(error)}, ensure_ascii=False), encoding='utf-8')
        elif '--check-history-export' in sys.argv:
            raise SystemExit(2) from error
        elif '--apply-update' in sys.argv:
            show_error('助手更新未完成', str(error))
        elif os.environ.get('ARENA_UPDATE_RESUME'):
            raise SystemExit(1) from error
        else:
            show_error('竞技场助手启动失败', str(error))
        raise SystemExit(1) from error
