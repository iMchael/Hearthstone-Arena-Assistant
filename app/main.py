"""Application entry point for the Windows Arena companion."""

import argparse
import json
import os
from pathlib import Path
import sys

import arena_data
from arena_ocr import recognize_clipboard
from arena_rules import build_rules
from scoring import rank_offers


ROOT = Path(__file__).resolve().parent


def rank_with_reviewed_rules(offers, deck, cards, stats, rules, **options):
    # Rebuild the ID scopes using the refreshed card database, if any.
    return rank_offers(offers, deck, cards, stats, build_rules(cards), **options)


def main():
    parser = argparse.ArgumentParser(description='炉石竞技场选牌助手')
    parser.add_argument('--status', action='store_true', help='输出卡牌与评分数据的来源和版本')
    args = parser.parse_args()

    state_dir = Path(os.environ.get('ARENA_ASSISTANT_HOME') or
                     (Path(os.environ.get('LOCALAPPDATA') or ROOT) / 'ArenaDraftCompanion'))

    def load_snapshot():
        return arena_data.load_data(base_dir=ROOT, cache_dir=state_dir)

    if args.status:
        snapshot = load_snapshot()
        print(json.dumps({
            'cards': len(snapshot['cards']),
            'stat_rows': len(snapshot['stats']),
            'rules': len(build_rules(snapshot['cards'])),
            'metadata': snapshot['metadata'],
        }, ensure_ascii=False, indent=2))
        return

    from arena_ui import launch

    def refresh():
        return arena_data.refresh_data(base_dir=ROOT, cache_dir=state_dir)

    def import_stats(path):
        return arena_data.import_stats(path, base_dir=ROOT, cache_dir=state_dir)

    launch(load_snapshot, rank_with_reviewed_rules, rules=(), refresh=refresh,
           ocr=recognize_clipboard, import_stats=import_stats, state_path=state_dir / 'draft.json')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'启动失败：{error}', file=sys.stderr)
        raise SystemExit(1) from error
