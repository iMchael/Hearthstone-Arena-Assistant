"""Deck quality and a conservative, locally correctable Arena finish forecast."""

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from math import comb, exp, floor, isfinite, log
from pathlib import Path
import sqlite3
import time

from arena_opening import _class_key, _primary_measurement, _source_context, _valid_measurement
from arena_rules import build_rules
from scoring import NEUTRAL_SCORE, rank_offers


MODEL_VERSION = 1
DECK_SIZE = 30
CAPS = {"arena": (5, 2), "underground": (12, 3)}
CHINA = timezone(timedelta(hours=8))


def _clip(value, lower, upper):
    return max(lower, min(upper, value))


def _bounded_rate(value):
    return type(value) in (int, float) and isfinite(value) and 0 <= value <= 1


def _count(value):
    return type(value) is int and value >= 0


def _roster(deck):
    if isinstance(deck, (list, tuple)) and all(isinstance(card, str) and card for card in deck):
        return tuple(deck)
    return ()


def _timestamp(value):
    if type(value) in (int, float):
        return value if isfinite(value) and value > 0 else None
    if not isinstance(value, (datetime, str)):
        return None
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=CHINA)).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def finish_distribution(p, mode, *, wins=0, losses=0):
    """Model capped wins with a constant rate for future non-drawn games."""
    if mode not in CAPS or not _bounded_rate(p) or not (_count(wins) and _count(losses)):
        return {}
    win_cap, loss_cap = CAPS[mode]
    if wins > win_cap or losses > loss_cap or (wins == win_cap and losses == loss_cap):
        return {}
    if wins == win_cap or losses == loss_cap:
        return {wins: 1.0}
    more_losses, more_wins = loss_cap - losses, win_cap - wins
    probabilities = {wins + w: comb(w + more_losses - 1, w) * p ** w * (1 - p) ** more_losses
                     for w in range(more_wins)}
    probabilities[win_cap] = sum(comb(more_wins + failures - 1, failures) * p ** more_wins * (1 - p) ** failures
                                 for failures in range(more_losses))
    total = sum(probabilities.values())
    return {wins: weight / total for wins, weight in probabilities.items()}


def _quantile(probabilities, fraction):
    total = 0.0
    for wins, weight in probabilities.items():
        total += weight
        if total >= fraction:
            return wins
    return next(reversed(probabilities))


def _hero_effect(snapshot, mode, class_name):
    opening, context = _source_context(snapshot, snapshot.get('opening', {}), mode, None)
    patch = opening.get('metadata', {}).get('patch', '')
    observed = _primary_measurement([measurement for row in opening.get('hero_stats', ())
                                     if _class_key(row.get('class_name')) == class_name
                                     if (measurement := _valid_measurement(row, context, default_patch=patch))])
    if not observed:
        return 0.0
    samples = observed['sample_size']
    weight = samples / (samples + 400) if samples else .45
    return _clip(.5 * (observed['win_rate'] - .5) * weight, -.035, .035)


def _curve_adjustment(deck, catalog):
    early = missing = 0
    for card_id in deck:
        card = catalog.get(card_id, {})
        cost = card.get('cost')
        if not _count(cost):
            missing += 1
        elif cost <= 3 and (card.get('type') == 'MINION' or 'early_tempo' in (card.get('tags') or ())):
            early += 1
    # Missing card metadata never counts as evidence of a slow curve.
    return -.0035 * max(0, 7 - early - missing)


def _log_odds(p):
    return log(p / (1 - p))


def _calibrate(base, rows, mode, patch, run_id):
    records = {}
    win_cap, loss_cap = CAPS[mode]
    for row in rows:
        identity, wins, losses = row.get('run_id'), row.get('wins'), row.get('losses')
        p = row.get('base_match_win_rate')
        if (not identity or identity == run_id or identity in records or row.get('mode') != mode
                or row.get('patch') != patch or row.get('model_version') != MODEL_VERSION
                or not _bounded_rate(p) or not _valid_record(wins, losses, win_cap, loss_cap)):
            continue
        records[identity] = wins, losses, p
        if len(records) == 80:
            break
    # Calibrate a shared log-odds offset, with a strong symmetric penalty around
    # the initial estimate. Matches in a long run contribute several outcomes;
    # each run is admitted only once and the adjustment remains bounded.
    wins_residual = sum(w - (w + l) * p for w, l, p in records.values())
    information = sum((w + l) * p * (1 - p) for w, l, p in records.values())
    shift = _clip(wins_residual / (20 + information), -.48, .48)
    rate = 1 / (1 + exp(-(_log_odds(base) + shift)))
    games = sum(w + l for w, l, _ in records.values())
    return rate, len(records), games


def predict_deck(deck, snapshot, *, class_name, mode, run_id=None, calibration=(), wins=0, losses=0, rules=None):
    """Score a known full deck, then project total wins under the Arena caps."""
    deck = _roster(deck)
    class_name = _class_key(class_name)
    mode = str(mode or '').strip().lower()
    win_cap, loss_cap = CAPS.get(mode, (None, None))
    patch = str(snapshot.get('metadata', {}).get('patch') or '')
    forecast = dict(model_version=MODEL_VERSION, mode=mode, patch=patch, class_name=class_name, run_id=run_id,
                    wins=wins, losses=losses, wins_so_far=wins, losses_so_far=losses,
                    deck_size=len(deck), target_size=DECK_SIZE, win_cap=win_cap,
                    loss_cap=loss_cap, total_score=None, average_score=None, coverage=None, rated_cards=0,
                    expected_wins=None, likely_wins=None, range_low=None, range_high=None, match_win_rate=None,
                    calibration_runs=0, calibration_games=0, model_status='waiting_deck')
    if len(deck) != DECK_SIZE:
        return {**forecast, 'details': '等当前 30 张套牌核对齐全后再计算总分和预测胜场。'}
    if mode not in CAPS or not class_name:
        return {**forecast, 'details': '等当前职业和赛制确认后再计算套牌总分。'}
    cards = snapshot.get('cards') or ()
    card_scores = rank_offers([deck], (), cards, snapshot.get('stats'), build_rules(cards) if rules is None else rules,
                             class_name=class_name, mode=mode, deck_size=DECK_SIZE)[0]
    details = card_scores['cards']
    total = round(sum(card['base_score'] for card in details), 2)
    average = total / DECK_SIZE
    rated = sum(card['has_evidence'] for card in details)
    coverage = rated / DECK_SIZE
    curve = _curve_adjustment(deck, {card['id']: card for card in cards})
    class_effect = _hero_effect(snapshot, mode, class_name)
    quality = _clip((average - NEUTRAL_SCORE) / 225, -.12, .12)
    synergy_points = card_scores['synergy_bonus']
    synergy = min(.025, synergy_points * .0025)
    base = _clip(.5 + class_effect + quality + curve + synergy, .30, .70)
    adjusted, used_runs, games = _calibrate(base, calibration, mode, patch, run_id)
    distribution = finish_distribution(adjusted, mode, wins=wins, losses=losses)
    expected = sum(value * prob for value, prob in distribution.items()) if distribution else None
    missing = DECK_SIZE - rated
    explanations = ['单卡评分按 30 张逐一加总，重复牌按张数计。']
    if missing:
        explanations.append(f'{missing} 张缺少评分证据的牌按中性 {NEUTRAL_SCORE:g} 分计。')
    explanations.append(f'预测同时计入费用、联动和可用的职业数据，按 {win_cap} 胜或 {loss_cap} 负结束。')
    if used_runs:
        explanations.append(f'使用 {used_runs} 轮同赛制实战小幅校正。')
    else:
        explanations.append('当前按初始模型估算，完整实战记录积累后会校正。')
    if distribution and (wins or losses):
        explanations.append(f'当前 {wins} 胜 {losses} 负，预测显示结算总胜场。')
    return {**forecast, 'deck_ids': list(deck), 'total_score': total, 'average_score': round(average, 2),
            'coverage': coverage, 'rated_cards': rated, 'base_match_win_rate': base, 'match_win_rate': adjusted,
            'curve_rate_adjustment': curve, 'synergy_bonus': synergy_points, 'class_rate_adjustment': class_effect,
            'expected_wins': round(expected, 2) if expected is not None else None,
            'likely_wins': floor(expected + .5) if expected is not None else None,
            'range_low': _quantile(distribution, .10) if distribution else None,
            'range_high': _quantile(distribution, .90) if distribution else None,
            'calibration_runs': used_runs, 'calibration_games': games,
            'model_status': 'partial_evidence' if coverage < .60 else 'calibrated' if used_runs else 'uncalibrated',
            'details': ''.join(explanations)}


def _valid_record(wins, losses, win_cap, loss_cap):
    return (_count(wins) and _count(losses) and
            (wins == win_cap and losses < loss_cap or losses == loss_cap and wins < win_cap))


def _comparable_result(record, stored, recorded_at):
    mode = stored.get('mode')
    if (record.get('status') != 'completed' or record.get('mode') != mode
            or _class_key(record.get('class_name')) != stored.get('class_name')):
        return None
    wins, losses, ties = record.get('wins'), record.get('losses'), record.get('ties', 0)
    if not (_valid_record(wins, losses, *CAPS[mode]) and _count(ties)) or record.get('unknown_results'):
        return None
    matches = record.get('matches') or ()
    if len(matches) != wins + losses + ties:
        return None
    match_ids = [match.get('match_id') for match in matches]
    starts = [_timestamp(match.get('started_at')) for match in matches]
    ends = [_timestamp(match.get('ended_at')) for match in matches]
    if (not all(match_ids) or len(set(match_ids)) != len(matches) or None in starts or None in ends
            or any(end < start for start, end in zip(starts, ends))):
        return None
    progress, previous_end = Counter(), None
    order = sorted(range(len(matches)), key=starts.__getitem__)
    for i in order:
        outcome = matches[i].get('outcome')
        if (outcome not in {'win', 'loss', 'tie'} or _valid_record(progress['win'], progress['loss'], *CAPS[mode])
                or previous_end is not None and starts[i] < previous_end):
            return None
        progress[outcome] += 1
        previous_end = ends[i]
    initial = matches[order[0]]
    ended_at = _timestamp(record.get('ended_at'))
    if ((progress['win'], progress['loss'], progress['tie']) != (wins, losses, ties)
            or ended_at is None or ended_at < ends[order[-1]] or recorded_at >= starts[order[0]]
            or initial.get('deck_verified') is not True
            or Counter(_roster(initial.get('deck'))) != Counter(stored['deck_ids'])):
        return None
    return wins, losses, ended_at


class DeckPredictionStore:
    """Keep an immutable pre-game prediction and compare it with full archived results."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS forecasts (
                run_id TEXT PRIMARY KEY, mode TEXT NOT NULL, recorded REAL NOT NULL, payload TEXT NOT NULL,
                wins INTEGER, losses INTEGER, ended REAL
            )''')

    def _connect(self):
        return sqlite3.connect(self.path, timeout=2)

    def record_baseline(self, run_id, forecast, *, recorded_at=None):
        recorded = time.time() if recorded_at is None else _timestamp(recorded_at)
        if (not isinstance(run_id, str) or not run_id or run_id.startswith('unlinked:') or not recorded
                or forecast.get('run_id') not in (None, run_id) or forecast.get('mode') not in CAPS
                or forecast.get('model_version') != MODEL_VERSION or not forecast.get('class_name')
                or len(_roster(forecast.get('deck_ids'))) != DECK_SIZE or not _bounded_rate(forecast.get('base_match_win_rate'))
                or forecast.get('expected_wins') is None or (forecast.get('wins'), forecast.get('losses')) != (0, 0)):
            return False
        with closing(self._connect()) as db, db:
            saved = db.execute('INSERT OR IGNORE INTO forecasts (run_id, mode, recorded, payload) VALUES (?, ?, ?, ?)',
                               (run_id, forecast['mode'], recorded, json.dumps(forecast, ensure_ascii=False, allow_nan=False)))
            return saved.rowcount == 1

    def update_outcomes(self, archive_runs):
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            updated = 0
            for record in archive_runs:
                key = record.get('run_id')
                if record.get('status') != 'completed' or not isinstance(key, str) or key.startswith('unlinked:'):
                    continue
                saved = db.execute('SELECT payload, recorded, wins, losses, ended FROM forecasts WHERE run_id=?', (key,)).fetchone()
                if not saved:
                    continue
                result = _comparable_result(record, json.loads(saved[0]), saved[1])
                if result and result != saved[2:]:
                    db.execute('UPDATE forecasts SET wins=?, losses=?, ended=? WHERE run_id=?', (*result, key))
                    updated += 1
            return updated

    def calibration(self, mode, *, exclude_run_id=None):
        with closing(self._connect()) as db:
            rows = db.execute('SELECT run_id, payload, wins, losses FROM forecasts WHERE mode=? AND ended IS NOT NULL '
                              'ORDER BY ended DESC, run_id LIMIT 100', (mode,)).fetchall()
        return [{**json.loads(payload), 'run_id': run_id, 'wins': wins, 'losses': losses}
                for run_id, payload, wins, losses in rows if run_id != exclude_run_id]
