"""Compare an independent tier list with an observational HSReplay proxy."""

from collections import defaultdict
from itertools import combinations
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arena_data import load_data


def compare(snapshot, sample_floor=200, minimum_difference=0.02):
    allowed = {card['id'] for card in snapshot['cards']
               if card.get('pool_status') in {'tier_listed', 'rotation_candidate', 'observed'} }
    tiers = {}
    grouped = defaultdict(dict)
    for row in snapshot['stats']:
        card_id = row['id']
        if card_id not in allowed:
            continue
        name = row['class_name']
        if row.get('tier') is not None:
            tiers[name, card_id] = row['tier']
        if (row.get('mode') == 'underground' and row.get('win_rate') is not None
                and (row.get('sample_size') or 0) >= sample_floor):
            grouped[name][card_id] = row['win_rate']

    rows = {}
    for name, wins in grouped.items():
        if name in {'ALL', 'NEUTRAL', ''}:
            continue
        joined = [(win, tiers.get((name, card_id), tiers.get(('NEUTRAL', card_id))))
                  for card_id, win in wins.items()]
        joined = [(win, tier) for win, tier in joined if tier is not None]
        pairs = 0
        agreement = 0
        for (win_a, tier_a), (win_b, tier_b) in combinations(joined, 2):
            if abs(win_a - win_b) < minimum_difference - 1e-12 or tier_a == tier_b:
                continue
            pairs += 1
            agreement += (win_a - win_b) * (tier_a - tier_b) > 0
        if pairs:
            rows[name] = (len(joined), pairs, agreement)
    return rows


if __name__ == '__main__':
    results = compare(load_data())
    print('CLASS | joined cards | eligible pairs | agreeing pairs | agreement')
    for hero, (cards, pairs, correct) in sorted(results.items()):
        print(f'{hero:12} | {cards:4} | {pairs:7} | {correct:7} | {correct / pairs:.1%}')
    pairs = sum(row[1] for row in results.values())
    correct = sum(row[2] for row in results.values())
    if pairs:
        print(f'Total: {correct}/{pairs} ({correct / pairs:.1%})')
    else:
        print('No overlapping data met the criteria.')
