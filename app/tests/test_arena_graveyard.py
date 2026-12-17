from dataclasses import replace
from types import SimpleNamespace
import unittest

from arena_graveyard import GraveyardTracker, MinionDeath, graveyard_model, merge_deaths


def entity(card_id='MINION_A', *, owner=1, card_type='MINION', zone='PLAY', creator=0,
           initial_deck=True, original=None, transformed=False):
    return SimpleNamespace(card_id=card_id, owner=owner, card_type=card_type, zone=zone,
                           creator=creator, initial_deck=initial_deck, original=original,
                           transformed=transformed)


def movement(tracker, eid, card, zone, turn=3):
    tracker.transition(eid, card, zone, turn)
    card.zone = zone


class GraveyardTest(unittest.TestCase):
    def test_only_real_minion_deaths_inside_death_blocks_count(self):
        tracker = GraveyardTracker()
        movement(tracker, 11, entity(), 'GRAVEYARD')
        tracker.consume_block('BLOCK_START BlockType=DEATHS Entity=GameEntity')
        tracker.consume_block('BLOCK_START BlockType=TRIGGER Entity=GameEntity')
        for index, card_type in enumerate(('SPELL', 'WEAPON', 'LOCATION', 'HERO', 'ENCHANTMENT'), 10):
            movement(tracker, index, entity(card_type=card_type), 'GRAVEYARD')
        for index, old_zone in enumerate(('HAND', 'DECK', 'SETASIDE'), 20):
            movement(tracker, index, entity(zone=old_zone), 'GRAVEYARD')
        for index, new_zone in enumerate(('HAND', 'DECK', 'SETASIDE', 'REMOVEDFROMGAME'), 30):
            movement(tracker, index, entity(), new_zone)
        tracker.consume_block('BLOCK_END')
        movement(tracker, 41, entity(), 'GRAVEYARD')
        tracker.consume_block('BLOCK_END')
        movement(tracker, 42, entity(), 'GRAVEYARD')
        self.assertEqual(tracker.deaths, (MinionDeath('MINION_A', 41, 1, 3, 'deck'),))

    def test_distinct_copies_and_repeated_deaths_of_same_entity(self):
        tracker = GraveyardTracker()
        tracker.consume_block('BLOCK_START BlockType=DEATHS Entity=GameEntity')
        base = entity()
        movement(tracker, 1, base, 'GRAVEYARD')
        movement(tracker, 1, base, 'GRAVEYARD')
        movement(tracker, 2, entity(), 'GRAVEYARD')
        movement(tracker, 1, base, 'PLAY')
        movement(tracker, 1, base, 'GRAVEYARD')
        self.assertEqual([(card.entity_id, card.occurrence) for card in tracker.deaths], [(1, 1), (2, 1), (1, 2)])
        self.assertEqual(merge_deaths(tracker.deaths[:2], tracker.deaths), tracker.deaths)

    def test_current_controller_and_transformed_identity_are_snapshotted(self):
        tracker = GraveyardTracker()
        card = entity('GENERATED_A', owner=2, transformed=True, original='MINION_A')
        tracker.consume_block('BLOCK_START BlockType=DEATHS Entity=GameEntity')
        movement(tracker, 1, card, 'GRAVEYARD')
        card.owner = 1
        card.card_id = 'MINION_A'
        tracker.details(1, card)
        self.assertEqual(tracker.deaths, (MinionDeath('GENERATED_A', 1, 2, 3, 'generated'),))

    def test_late_type_is_used_only_for_the_same_current_death(self):
        tracker = GraveyardTracker()
        tracker.consume_block('BLOCK_START BlockType=DEATHS Entity=GameEntity')
        hidden = entity('', card_type='INVALID')
        movement(tracker, 9, hidden, 'GRAVEYARD')
        self.assertEqual(tracker.deaths, ())
        hidden.card_type = 'MINION'
        hidden.card_id = 'MINION_B'
        tracker.details(9, hidden)
        self.assertEqual(tracker.deaths, (MinionDeath('MINION_B', 9, 1, 3, 'deck'),))
        uncertain = entity('', card_type='INVALID')
        movement(tracker, 10, uncertain, 'GRAVEYARD')
        movement(tracker, 10, uncertain, 'PLAY')
        uncertain.card_type = 'MINION'
        uncertain.card_id = 'MINION_C'
        tracker.details(10, uncertain)
        self.assertEqual(len(tracker.deaths), 1)

    def test_model_combines_copies_but_preserves_both_players_and_generated_counts(self):
        rows = (MinionDeath('MINION_A', 1, 1, 3, 'deck'), MinionDeath('MINION_A', 2, 1, 5, 'generated'),
                MinionDeath('MINION_A', 3, 2, 4, 'generated'), MinionDeath('UNKNOWN_X', 4, 2, 3))
        model = graveyard_model(rows, 1, [{'id': 'MINION_A', 'name': '本地译名', 'cost': 3}])
        self.assertEqual([(item['name'], item['count'], item['generated_count'], item['turn'])
                          for item in model['own_graveyard']], [('本地译名', 2, 1, 5)])
        self.assertEqual([(item['id'], item['count']) for item in model['opponent_graveyard']],
                         [('MINION_A', 1), ('UNKNOWN_X', 1)])
        self.assertEqual(model['opponent_graveyard'][1]['name'], '未辨认随从')
        self.assertEqual(graveyard_model((rows[2],), 1, {})['opponent_graveyard'][0]['name'], '未识别生成牌')
        self.assertIsNone(graveyard_model(rows, None, {})['own_graveyard'])
        self.assertEqual(graveyard_model((), 1, {})['opponent_graveyard'], [])

    def test_reconnect_enriches_same_death_without_duplicates(self):
        known = MinionDeath('MINION_A', 1, 1, 3, 'generated')
        later = MinionDeath('MINION_A', 1, 1, 5, 'generated')
        self.assertEqual(merge_deaths((replace(known, origin='unknown'),), (known, later)), (known, later))

    def test_power_stream_counts_nested_death_once_and_ignores_animation_replay(self):
        from arena_battle import read_power_log

        def line(body, stream='GameState'):
            return f'D 00:13:00.0 {stream}.DebugPrintPower() - {body}\n'

        played = '[entityName=Token id=54 zone=PLAY zonePos=1 cardId=MINION_X player=2]'
        transition = f'TAG_CHANGE Entity={played} tag=ZONE value=GRAVEYARD'
        text = ''.join([
            line('CREATE_GAME'),
            'D 00:13:00.0 GameState.DebugPrintGame() - GameType=GT_UNDERGROUND_ARENA\n',
            line('GameEntity EntityID=1'), line('tag=TURN value=7'),
            line(f'SHOW_ENTITY - Updating Entity={played} CardID=MINION_X'),
            line('tag=CARDTYPE value=MINION'), line('tag=CREATOR value=45'),
            line('BLOCK_START BlockType=POWER Entity=GameEntity EffectIndex=0 Target=0'),
            line('BLOCK_START BlockType=DEATHS Entity=GameEntity EffectIndex=0 Target=0'),
            line(transition), line(transition), line('BLOCK_END'), line('BLOCK_END'),
            line('BLOCK_START BlockType=DEATHS Entity=GameEntity EffectIndex=0 Target=0', 'PowerTaskList'),
            line(transition, 'PowerTaskList'), line('BLOCK_END', 'PowerTaskList'),
        ])
        parsed = read_power_log(text, 'synthetic')
        self.assertEqual(parsed.deaths, (MinionDeath('MINION_X', 54, 2, 7, 'generated'),))
