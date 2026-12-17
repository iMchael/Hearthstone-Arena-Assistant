import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest

from arena_tactical_log import Decision, MatchTrace, read_tactical_traces, tactical_match_id
from arena_tactical_review import _review_trace, build_tactical_reviews
from test_arena_battle import beginning, entity, lines


SESSION = 'Hearthstone_2026_12_09_00_01_00'
MATCH = tactical_match_id(('power', '9911'))
CARDS = {card['id']: card for card in (
    {'id': 'DRAIN', 'name': '灵魂虹吸', 'type': 'SPELL', 'cost': 4,
     'text': '消灭一个随从，为你的英雄恢复#3点生命值。'},
    {'id': 'THREAT', 'name': '先锋', 'type': 'MINION', 'cost': 3, 'attack': 5, 'health': 3},
    {'id': 'ACTUAL', 'name': '已出随从', 'type': 'MINION', 'cost': 2, 'attack': 2, 'health': 2},
    {'id': 'MID', 'name': '后续随从', 'type': 'MINION', 'cost': 5, 'attack': 4, 'health': 5},
    {'id': 'PAIR', 'name': '攻击者', 'type': 'MINION', 'cost': 5, 'attack': 4, 'health': 5},
    {'id': 'ONE', 'name': '小随从甲', 'type': 'MINION', 'cost': 1, 'attack': 1, 'health': 1},
    {'id': 'TWO', 'name': '小随从乙', 'type': 'MINION', 'cost': 2, 'attack': 2, 'health': 1},
    {'id': 'SPREAD', 'name': '死亡嘶吼', 'type': 'SPELL', 'cost': 1, 'text': '选择一个随从。将其亡语传播到相邻随从上。'},
)}


def source(number, owner, identifier, kind, zone, **tags):
    return lines(f'FULL_ENTITY - Creating ID={number} CardID={identifier}', f'tag=CONTROLLER value={owner}',
                 f'tag=ZONE value={zone}', f'tag=CARDTYPE value={kind}',
                 *(f'tag={tag} value={value}' for tag, value in tags.items()))


def options(index, *values):
    return lines(f'id={index}', 'option 0 type=END_TURN mainEntity= error=INVALID errorParam=', *values,
                 stream='GameState.DebugPrintOptions()')


def send(option, target=0):
    return lines(f'selectedOption={option} selectedSubOption=-1 selectedTarget={target} selectedPosition=0',
                 stream='GameState.SendOption()')


def replay():
    h = entity(42, 2, 'HERO_07', 'PLAY')
    victim = entity(30, 1, 'THREAT', 'PLAY')
    a = entity(12, 2, 'ACTUAL')
    log = beginning(seed=9911, local=2)
    log += source(42, 2, 'HERO_07', 'HERO', 'PLAY', ATK=0, HEALTH=30, DAMAGE=24)
    log += source(43, 1, 'HERO_01', 'HERO', 'PLAY', ATK=0, HEALTH=30, DAMAGE=4)
    log += source(30, 1, 'THREAT', 'MINION', 'PLAY', ATK=5, HEALTH=3)
    log += source(12, 2, 'ACTUAL', 'MINION', 'HAND', COST=2, ATK=2, HEALTH=2)
    log += source(14, 2, 'DRAIN', 'SPELL', 'HAND', COST=4)
    log += source(15, 2, 'MID', 'MINION', 'HAND', COST=5, ATK=4, HEALTH=5)
    log += source(16, 1, 'PRIVATE_OPPONENT_CARD', 'SPELL', 'HAND', COST=1)
    log += lines('TAG_CHANGE Entity=3 tag=HERO_ENTITY value=42', 'TAG_CHANGE Entity=2 tag=HERO_ENTITY value=43',
                 'TAG_CHANGE Entity=GameEntity tag=TURN value=17', 'TAG_CHANGE Entity=3 tag=CURRENT_PLAYER value=1',
                 'TAG_CHANGE Entity=3 tag=RESOURCES value=9', 'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION')
    log += options(1, f'option 1 type=POWER mainEntity={a} error=NONE errorParam=',
                   f'option 2 type=POWER mainEntity={entity(14, 2, "DRAIN")} error=NONE errorParam=',
                   f'target 0 entity={victim} error=NONE errorParam=',
                   f'option 3 type=POWER mainEntity={entity(15, 2, "MID")} error=NONE errorParam=')
    log += send(1)
    log += lines(f'BLOCK_START BlockType=PLAY Entity={a} EffectCardId=ignored Target=0',
                 f'TAG_CHANGE Entity={a} tag=ZONE value=PLAY', 'TAG_CHANGE Entity=3 tag=RESOURCES_USED value=2', 'BLOCK_END')
    log += options(2)
    log += send(0)
    log += lines('TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_END',
                 'TAG_CHANGE Entity=GameEntity tag=TURN value=18', 'TAG_CHANGE Entity=2 tag=CURRENT_PLAYER value=1',
                 'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION', f'TAG_CHANGE Entity={h} tag=DAMAGE value=31',
                 'TAG_CHANGE Entity=3 tag=PLAYSTATE value=LOST', 'TAG_CHANGE Entity=2 tag=PLAYSTATE value=WON',
                 'TAG_CHANGE Entity=GameEntity tag=STEP value=FINAL_GAMEOVER')
    return log


class TacticalLogTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        folder = self.root / 'Logs' / SESSION
        folder.mkdir(parents=True)
        self.log = folder / 'Power.log'

    def test_actual_choice_pairs_with_real_action_and_never_exports_hidden_cards(self):
        self.log.write_bytes(replay().encode('utf-8'))
        data, exhausted = read_tactical_traces(self.root, [MATCH], deadline=perf_counter() + 2)
        self.assertFalse(exhausted)
        trace = data[MATCH]
        self.assertTrue(trace.complete)
        self.assertEqual((trace.terminal_turn, trace.terminal_effective_health), (18, -1))
        first, end = trace.decisions
        self.assertEqual((first.kind, first.source, first.position['mana']), ('play', 12, 9))
        self.assertEqual((end.kind, end.position['mana']), ('end_turn', 7))
        self.assertEqual(first.position['opponent_hand_count'], 1)
        self.assertNotIn('PRIVATE_OPPONENT_CARD', json.dumps(first.position))

    def test_unsigned_or_different_record_does_not_forge_actual_play(self):
        log = replay().replace('selectedOption=1 selectedSubOption=-1 selectedTarget=0',
                               'selectedOption=1 selectedSubOption=-1 selectedTarget=30')
        self.log.write_bytes(log.encode('utf-8'))
        traces, _ = read_tactical_traces(self.root, [MATCH], deadline=perf_counter() + 2)
        self.assertEqual([row.kind for row in traces[MATCH].decisions], ['end_turn'])
        self.assertEqual(traces[MATCH].skipped, 1)

    def test_full_report_reaches_a_specific_and_comparable_defensive_line(self):
        self.log.write_bytes(replay().encode('utf-8'))
        match = {'match_id': MATCH, 'outcome': 'loss'}
        data = build_tactical_reviews(self.root, [match, {'match_id': 'other', 'outcome': 'win'}], CARDS)
        self.assertEqual(set(data), {MATCH})
        report = data[MATCH]
        self.assertEqual(report['status'], 'reviewed')
        self.assertEqual(report['coverage']['decision_count'], 2)
        row = report['turns'][0]
        self.assertEqual((row['turn'], row['own_turn'], row['category']), (17, 9, 'defense'))
        self.assertEqual(row['actual_actions'][0]['card_id'], 'ACTUAL')
        self.assertEqual(row['alternative_actions'][0]['target_card_id'], 'THREAT')
        self.assertEqual([x['card_id'] for x in row['alternative_actions']], ['DRAIN', 'MID'])
        self.assertIn('7 点生命与护甲', row['impact'])
        self.assertIn('可达 9 点', row['impact'])

    def test_game_logs_missing_or_time_limit_carries_explicit_gap(self):
        match = {'match_id': MATCH, 'outcome': 'loss'}
        self.assertEqual(build_tactical_reviews(self.root, [match], CARDS)[MATCH]['status'], 'unavailable')
        self.log.write_bytes(replay().encode('utf-8'))
        limited = build_tactical_reviews(self.root, [match], CARDS, budget_seconds=0)[MATCH]
        self.assertEqual(limited['status'], 'limited')
        self.assertEqual(limited['coverage']['decision_count'], 0)


class TacticalTradeTests(unittest.TestCase):
    def test_safe_two_target_swap_uses_observed_follow_up_and_marks_hindsight(self):
        actors = [{'entity_id': identifier, 'card_id': 'PAIR', 'can_attack': True, 'attack': 4, 'health': 5,
                   'legal_targets': (2, 10, 11)} for identifier in (3, 4)]
        opponents = [dict(entity_id=10, card_id='ONE', attack=1, health=1), dict(entity_id=11, card_id='TWO', attack=2, health=1)]
        evidence = {'own_turn': True, 'decision_ready': True, 'mana': 0, 'own_board_attack': 8, 'opponent_board_attack': 3,
                    'own_board': actors, 'opponent_board': opponents, 'own_hero': {'entity_id': 1, 'health': 24},
                    'opponent_hero': {'entity_id': 2, 'health': 20}}
        trace = MatchTrace([Decision(11, evidence, 'attack', 3, 2), Decision(11, evidence, 'attack', 4, 2)], complete=True)
        match = {'match_id': MATCH, 'plays': [{'turn': 12, 'side': 'opponent', 'card_id': 'SPREAD'}]}
        reviewed = _review_trace(match, trace, CARDS, deadline=perf_counter() + 2)
        selected = reviewed['turns'][0]
        self.assertEqual(selected['category'], 'replay_trade')
        self.assertEqual([row['target_card_id'] for row in selected['alternative_actions']], ['ONE', 'TWO'])
        self.assertIn('3 降到 0', selected['impact'])
        self.assertIn('事后核对', selected['impact'])
        self.assertEqual(_review_trace({**match, 'plays': []}, trace, CARDS,
                                       deadline=perf_counter() + 2)['turns'], [])


if __name__ == '__main__':
    unittest.main()
