from base64 import b64encode
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from arena_constructed import (ClientContext, ConstructedDeck, ConstructedReader, _CardIds, decode_shared_deck,
                               opened_deck, parse_decks, parse_scene, pending_ranked_deck, ranked_deck,
                               selected_ranked_deck)
from arena_deck_model import make_deck_model
from arena_live import archetype_for_sidebar, visible_battle
from arena_log import decode_deckstring


SESSION = Path('Logs/Hearthstone_2026_12_11_12_00_00')
CODE = b64encode(bytes((0, 1, 2, 1, 1, 2, 12, 13, 1, 20, 0))).decode()


def log_deck(title, name, identifier='452', clock='12:06:10'):
    return ''.join(f'I {clock}.1000 {body}\n' for body in (title, f'### {name}', f'# Deck ID: {identifier}', CODE))


class ConstructedTests(unittest.TestCase):
    def test_collection_and_queue_decks_preserve_copies_and_missing_names(self):
        contents = (log_deck('Deck Contents Received:', '样本') +
                    log_deck('Starting Arena Game With Deck:', '竞技场', '222') +
                    log_deck('Finding Game With Deck:', '排位套牌', '512', '12:06:40'))
        saved, queued = parse_decks(contents, SESSION, _CardIds({12: 'ONE', 20: 'PAIR'}))
        self.assertEqual([deck.name for deck in saved], ['样本', '排位套牌'])
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].cards, ('ONE', 'dbf:13', 'PAIR', 'PAIR'))

    def test_collection_batch_reads_multiple_decks_after_one_header(self):
        contents = (log_deck('Deck Contents Received:', '一') +
                    log_deck('Deck Contents Received:', '二', '312').split('\n', 1)[1])
        saved, queued = parse_decks(contents, SESSION, _CardIds())
        self.assertEqual([deck.name for deck in saved], ['一', '二'])
        self.assertFalse(queued)
        self.assertEqual(len(parse_decks(contents.rstrip('\n'), SESSION, _CardIds())[0]), 1)

    def test_sideboard_copies_are_separate_from_ranked_main_deck(self):
        code = b64encode(bytes((0, 1, 2, 1, 1, 1, 12, 0, 0, 1, 1, 15, 12, 0, 0))).decode()
        ids = _CardIds({12: 'OWNER', 15: 'SUB'})
        self.assertEqual(decode_deckstring(code, ids), ('OWNER',))
        self.assertEqual(decode_deckstring(code, ids, include_sideboard=True), (('OWNER',), (('OWNER', 'SUB'),)))

    def test_repeated_collection_titles_need_an_open_editor_and_a_unique_match(self):
        deck = ConstructedDeck('1', 'A 守卫', ('ONE',), 0)
        self.assertIsNone(opened_deck({'title-raw': ['A 守卫']}, (deck,)))
        readings = {'title-raw': ['Ａ守卫'], 'done-raw': ['完成']}
        self.assertEqual(opened_deck(readings, (deck,)), deck)
        self.assertIsNone(opened_deck(readings, (deck, replace(deck, deck_id='2', cards=('TWO',)))))
        newer = replace(deck, deck_id='3', clock=1)
        self.assertEqual(opened_deck(readings, (deck, newer)), newer)

    def test_editor_count_can_confirm_layout_and_reject_unsaved_total(self):
        deck = ConstructedDeck('1', '死亡骑士套牌', ('ONE',) * 30, 0)
        readings = {'title': ['死亡骑士套片卑'], 'total-compact': ['30／30']}
        self.assertEqual(opened_deck(readings, (deck,)), deck)
        self.assertIsNone(opened_deck({**readings, 'total-compact': ['29/30'], 'done': ['完成']}, (deck,)))

    def test_picker_only_uses_selected_hero_detail_and_requires_layout_labels(self):
        first = ConstructedDeck('1', '死亡骑士套牌', ('ONE',) * 30, 0)
        second = ConstructedDeck('2', '蛋牧', ('TWO',) * 30, 0)
        readings = {'selection-center': ['死亡骑士套片卑'], 'grid': ['死亡骑士套牌', '蛋牧'],
                    'prompt': ['远搽套牌'], 'collection': ['0我的收藏']}
        self.assertEqual(selected_ranked_deck(readings, (first, second)), first)
        switched = {**readings, 'selection-center': ['蛋牧']}
        self.assertEqual(selected_ranked_deck(switched, (first, second)), second)
        self.assertIsNone(selected_ranked_deck({**readings, 'selection-center': []}, (first, second)))
        self.assertIsNone(selected_ranked_deck({**switched, 'collection': []}, (first, second)))

    def test_shared_clipboard_deck_keeps_duplicate_copies_and_forces_single_export(self):
        cards = [{'dbf_id': 12, 'id': 'ONE'}, {'dbf_id': 20, 'id': 'PAIR'}]
        data = f'\ufeff### 已分享测试\r\n# 职业：术士\r\n{CODE}\r\n# 卡牌数据'
        deck = decode_shared_deck(data, cards)
        self.assertEqual(deck.name, '已分享测试')
        self.assertEqual(deck.cards, ('ONE', 'dbf:13', 'PAIR', 'PAIR'))
        self.assertEqual(decode_shared_deck(CODE, cards).deck_id, deck.deck_id)
        other = b64encode(bytes((0, 1, 2, 1, 1, 1, 99, 0, 0, 0))).decode()
        self.assertIsNone(decode_shared_deck(f'{data}\n{other}', cards))

    def test_selected_ranked_deck_ignores_previous_match_queue_and_brawl(self):
        previous, current = (ConstructedDeck(str(i), name, cards, clock) for i, name, cards, clock in (
            (1, '旧套牌', ('A', 'C'), 43500), (2, '当前套牌', ('A', 'B'), 43600)))
        context = ClientContext(str(SESSION), 'GAMEPLAY', 'TOURNAMENT', (previous, current), (previous, current), 43550)
        battle = SimpleNamespace(mode='ranked', start_ref=(SESSION / 'Power.log', 'D 12:06:50.1'),
                                 deck_entities=(), deck_continuous=False)
        self.assertEqual(ranked_deck(context, battle), (current, 'queue'))
        self.assertEqual(ranked_deck(replace(context, queued=(previous,)), battle), (None, None))
        battle.mode = 'brawl'
        self.assertEqual(ranked_deck(context, battle), (None, None))

    def test_uncertain_queue_falls_back_to_unique_collection_card_evidence(self):
        old = ConstructedDeck('1', '旧套牌', ('A', 'C'), 43600)
        current = ConstructedDeck('2', '当前套牌', ('A', 'B'), 43600)
        context = ClientContext(str(SESSION), 'GAMEPLAY', 'TOURNAMENT', (old, current), (old,))
        entities = tuple(SimpleNamespace(initial=True, original_card_id=identifier) for identifier in ('A', 'B'))
        battle = SimpleNamespace(mode='ranked', start_ref=(SESSION / 'Power.log', 'D 12:06:50.0'),
                                 deck_entities=entities, deck_continuous=True)
        self.assertEqual(ranked_deck(context, battle), (current, 'matched'))
        same_cards = replace(current, deck_id='3')
        self.assertEqual(ranked_deck(replace(context, saved=(old, current, same_cards)), battle), (None, None))

    def test_queued_deck_bridges_picker_to_gameplay_before_power_log(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory) / SESSION
            folder.mkdir(parents=True)
            decks = (log_deck('Finding Game With Deck:', '上局', '1', '12:01:05') +
                     log_deck('Finding Game With Deck:', '本局', '2', '12:01:47'))
            scenes = ('D 12:01:10.0 LoadingScreen.OnSceneLoaded() - prevMode=TOURNAMENT currMode=GAMEPLAY\n'
                      'D 12:01:30.0 LoadingScreen.OnSceneLoaded() - prevMode=GAMEPLAY currMode=TOURNAMENT\n')
            enter = 'D 12:01:55.0 LoadingScreen.OnSceneLoaded() - prevMode=TOURNAMENT currMode=GAMEPLAY\n'
            (folder / 'Decks.log').write_text(decks, encoding='utf-8')
            scene_log = folder / 'LoadingScreen.log'
            scene_log.write_text(scenes, encoding='utf-8')
            reader = ConstructedReader(directory)
            catalog = ()
            picker = reader.current(catalog)
            self.assertIsNone(pending_ranked_deck(picker, now=43300))
            self.assertEqual(pending_ranked_deck(picker, now=43310), picker.queued[1])
            self.assertIsNone(pending_ranked_deck(picker, now=43458))

            scene_log.write_text(scenes + enter + enter, encoding='utf-8')
            gameplay = reader.current(catalog)
            self.assertEqual(gameplay.previous_gameplay, 43270)
            self.assertEqual(pending_ranked_deck(gameplay, now=43317), gameplay.queued[1])
            self.assertIsNone(pending_ranked_deck(gameplay, now=43336))

            battle = SimpleNamespace(mode='ranked', start_ref=(folder / 'Power.log', 'D 12:01:53.0'),
                                     deck_entities=(), deck_continuous=False)
            self.assertEqual(ranked_deck(gameplay, battle), (gameplay.queued[1], 'queue'))
            self.assertIsNone(pending_ranked_deck(replace(gameplay, scene_from='TAVERN_BRAWL'), now=43317))

            scene_log.write_text(scenes + enter + ('D 12:02:30.0 LoadingScreen.OnSceneLoaded() - '
                                                  'prevMode=GAMEPLAY currMode=TOURNAMENT\n'), encoding='utf-8')
            replay_picker = reader.current(catalog)
            self.assertIsNone(pending_ranked_deck(replay_picker, now=43352))
            self.assertEqual(ranked_deck(replay_picker, battle), (replay_picker.queued[1], 'queue'))
            battle.start_ref = (folder / 'Power.log', 'D 12:02:35.0')
            self.assertEqual(ranked_deck(replay_picker, battle), (None, None))

    def test_non_arena_battle_stays_visible_during_stale_arena_log_only_in_gameplay(self):
        battle = SimpleNamespace(mode='brawl', active=False)
        self.assertIs(visible_battle(battle, 'GAMEPLAY', True), battle)
        self.assertIsNone(visible_battle(battle, 'DRAFT', True))
        self.assertIsNone(visible_battle(battle, 'COLLECTIONMANAGER', True))
        self.assertEqual(parse_scene('D 12:10:00.0 LoadingScreen.OnSceneLoaded() - prevMode=TOURNAMENT currMode=GAMEPLAY\n'
                                     'D 12:11:00.0 LoadingScreen.OnSceneLoaded() - prevMode=GAMEPLAY currMode=TOURNAMENT\n'
                                     'D 12:12:00.0 LoadingScreen.OnSceneLoaded() - prevMode=TAVERN_BRAWL currMode=GAMEPLAY\n',
                                     SESSION), ('GAMEPLAY', 'TAVERN_BRAWL', 43800.0))

    def test_constructed_summary_has_no_arena_reference_and_names_public_evidence(self):
        roster = [{'id': 'SIGNATURE', 'name': '关键牌', 'cost': 4}]
        model = make_deck_model(roster, ['SIGNATURE'], [], mode='ranked')
        self.assertIsNone(model['curve_reference'])
        self.assertIsNone(model['strategy'])
        result = archetype_for_sidebar({'status': 'likely', 'best': {'name': '外部样本', 'matched_ids': ['SIGNATURE']}},
                                       {row['id']: row for row in roster})
        self.assertEqual(result['evidence'][0]['name'], '关键牌')
