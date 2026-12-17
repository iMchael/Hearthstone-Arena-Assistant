import json
import unittest
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from arena_capture import Client, GameWindowLocator, fingerprint, frame_changed, grab_client
from arena_constructed import ClientContext, ConstructedDeck
from arena_live import arena_battle_baseline, sidebar_for_scene
from arena_live import (MODE_LABELS, CaptureLoop, RankedDeckDisplay, arena_log_rotated, battle_for_scene, evaluate,
                        live_status_text, opening_badges, opening_hover, opening_rows, offer_deck_count,
                        plan_battle_position, same_draft_window, schedule_repeating)


class LiveTests(unittest.TestCase):
    def test_sidebar_stays_visible_from_launch_to_the_first_power_event(self):
        for scene, source in [('STARTUP', None), ('LOGIN', 'STARTUP'), ('HUB', 'LOGIN'), ('DRAFT', 'HUB'),
                              ('GAMEPLAY', 'DRAFT'), ('GAMEPLAY', 'TOURNAMENT'), ('GAMEPLAY', 'TAVERN_BRAWL')]:
            self.assertTrue(sidebar_for_scene(ClientContext(scene=scene, scene_from=source), None, None), scene)
        for scene in ['BATTLEGROUNDS', 'GAMEPLAY']:
            self.assertFalse(sidebar_for_scene(ClientContext(scene=scene, scene_from='BACON'), None, None))

    def test_arena_match_can_correct_an_early_roster_but_rejects_other_sessions(self):
        previous = ('old',) * 30
        saved = ('current',) * 30
        report = Mock(phase='ACTIVE_DRAFT_DECK', redraft_edit=False, token=('today/Arena.log', '7', 0),
                      exact_source='arena_saved', exact_base=saved)
        tracker = Mock(game_log=report, verified_deck=previous)
        battle = Mock(active=True, start_ref=('today/Power.log', 'start'))
        self.assertEqual(arena_battle_baseline(battle, tracker, previous), saved)
        report.token = ('yesterday/Arena.log', '7', 0)
        self.assertEqual(arena_battle_baseline(battle, tracker, ()), ())
        tracker.game_log = None
        self.assertEqual(arena_battle_baseline(battle, tracker, saved), saved)

    def test_constructed_status_keeps_draft_mode_selector_arena_only(self):
        self.assertIn('排位对战', live_status_text('ranked', 'waiting'))
        self.assertIn('乱斗对战', live_status_text('brawl', 'waiting'))
        self.assertEqual(set(MODE_LABELS), {'arena', 'underground'})

    def test_ranked_deck_is_held_through_log_gaps_and_reset_for_the_next_match(self):
        first = Mock(match_key=('first', 1))
        second = Mock(match_key=('second', 2))
        matched = ConstructedDeck('1', 'matched', ('A',), 0)
        queued = ConstructedDeck('2', 'queued', ('B',), 1)
        display = RankedDeckDisplay()
        with patch('arena_live.ranked_deck', side_effect=[
                (matched, 'matched'), (None, None), (queued, 'queue'), (None, None)]) as resolve:
            self.assertEqual(display.resolve(None, first, ()), (matched, 'matched'))
            self.assertEqual(display.resolve(None, first, ()), (matched, 'matched'))
            self.assertEqual(display.resolve(None, first, ()), (queued, 'queue'))
            self.assertEqual(display.resolve(None, first, ()), (queued, 'queue'))
            self.assertEqual(display.resolve(None, second, ()), (None, None))
        self.assertEqual(resolve.call_count, 4)

    def test_draft_suppresses_only_the_finished_strategy_panel(self):
        ended = Mock(active=False)
        playing = Mock(active=True)
        self.assertIs(battle_for_scene(ended, False), ended)
        self.assertIsNone(battle_for_scene(ended, True))
        self.assertIsNone(battle_for_scene(ended, False, {'stage': 'legendary'}))
        self.assertIs(battle_for_scene(playing, True, {'stage': 'legendary'}), playing)

    def test_measured_mulligan_rate_uses_only_current_format_and_seat(self):
        position = {'mulligan': {'going_first': False}}
        plan = {'status': 'mulligan', 'going_first': False,
                'choice_rows': [{'card_id': 'A', 'keep_score': 72, 'recommended': True}, {'card_id': 'B'}]}
        rates = {('underground', False): {'A': (2, 3)}, ('underground', True): {'A': (0, 5)},
                 ('arena', False): {'A': (6, 6), 'B': (1, 2)}}
        with patch('arena_mulligan.recommend_mulligan', return_value=plan):
            result = plan_battle_position(position, {}, mode='underground', mulligan_rates=rates)
        first, second = result['choice_rows']
        self.assertEqual((first['keep_count'], first['keep_samples'], first['keep_rate']), (2, 3, 2/3))
        self.assertEqual(first['keep_score'], 72)
        self.assertEqual((second['keep_count'], second['keep_samples'], second['keep_rate']), (0, 0, None))

    def test_mulligan_runs_without_a_normal_turn_and_receives_verified_starting_deck(self):
        position = {'own_turn': None, 'decision_ready': False,
                    'mulligan': {'options': [{'card_id': name} for name in 'ABC'], 'coin': False}}
        catalog = {name: {'id': name} for name in 'ABC'}
        deck = ('A', 'A', 'B', 'C')
        with patch('arena_mulligan.recommend_mulligan', return_value={'status': 'mulligan'}) as evaluate_hand, \
             patch('arena_battle_strategy.recommend_turn') as battle:
            plan = plan_battle_position(position, catalog, mode='underground', class_name='PRIEST', deck=deck)
            self.assertEqual(plan['status'], 'mulligan')
            evaluate_hand.assert_called_once_with(position, catalog, deck=deck, stats=(), mode='underground',
                                                  class_name='PRIEST')
            battle.assert_not_called()

    def test_opening_capture_discards_anchors_if_the_prompt_changed(self):
        client = Client(1, (0, 0, 1000, 750))
        pixels = Image.new('RGB', (1000, 750))
        anchors = ((270, 340), (500, 340), (730, 340))
        token = (('match', '1'), 1, 3)
        for finished in (False, True):
            with self.subTest(finished=finished):
                results = SimpleQueue()
                loop = CaptureLoop(Mock(), results, Event())
                loop.battle_active.set()
                loop.mulligan_request = token
                loop.stop = Mock()
                loop.stop.wait.side_effect = [False, True]
                camera = Mock(active=Mock(return_value=client), grab=Mock(return_value=pixels))

                def locate(image, count):
                    if finished:
                        loop.mulligan_request = None
                    self.assertIs(image, pixels)
                    self.assertEqual(count, 3)
                    return anchors

                with (patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'),
                      patch('arena_mulligan_overlay.locate_mulligan_anchors', side_effect=locate)):
                    loop.run()
                captured = []
                while not results.empty():
                    action, payload = results.get_nowait()
                    if action == 'mulligan_view':
                        captured.append(payload)
                self.assertEqual(captured, [] if finished else [(token, client, pixels, anchors)])

    def test_verified_discover_uses_own_class_and_mode_even_before_normal_options(self):
        position = {'own_turn': False, 'decision_ready': False, 'own_hero': {'card_id': 'HERO_08bp'},
                    'choice': {'kind': 'discover', 'options': [{'card_id': name} for name in 'ABC']}}
        catalog = {name: {'id': name} for name in 'ABC'}
        stats = ({'id': 'C', 'tier': 73},)
        with patch('arena_discover.discover_quality', return_value={'C': 73}) as quality, \
             patch('arena_discover.recommend_discover', return_value={'status': 'discover'}) as discover, \
             patch('arena_battle_strategy.recommend_turn') as battle:
            self.assertEqual(plan_battle_position(position, catalog, stats, mode='underground')['status'], 'discover')
            quality.assert_called_once_with(position, catalog, stats, class_name='MAGE', mode='underground')
            discover.assert_called_once_with(position, catalog, quality={'C': 73})
            battle.assert_not_called()

    def test_battle_catalog_names_the_actual_tokens_missing_from_draft_data(self):
        from arena_battle_catalog import complete_battle_catalog

        catalog = {card['id']: card for card in complete_battle_catalog(())}
        self.assertEqual(catalog['VAC_410t']['name'], '愤怒的小鸟')
        self.assertEqual(catalog['WORK_018t']['name'], '劳作小马')
        self.assertEqual(catalog['EDR_100t9']['name'], '回荡恐怖')
        self.assertEqual(catalog['JAIL_COIN2']['name'], '幸运币')
        self.assertGreater(catalog['TIME_890t2']['dbf_id'], 0)

    def test_sidebar_anchor_survives_alt_tab_move_and_minimize_until_game_closes(self):
        locator = GameWindowLocator()
        original = Client(73, (0, 0, 1280, 720))
        moved = Client(73, (140, 80, 1420, 800))
        with patch('arena_capture._window_pid', side_effect=[700, 700, 700, 700, 0]), \
             patch('arena_capture.client_area', side_effect=[original, moved, None]), \
             patch('arena_capture._top_level_windows', return_value=[]):
            self.assertEqual(locator.locate(original, r'C:\Games\Hearthstone'), original)
            self.assertEqual(locator.locate(), original)
            self.assertEqual(locator.locate(), moved)
            self.assertEqual(locator.locate(), moved)
            self.assertIsNone(locator.locate())
            self.assertIsNone(locator.directory)

    def test_sidebar_can_attach_when_hearthstone_starts_minimized_and_unfocused(self):
        locator = GameWindowLocator()
        restored = Client(73, (-1280, 40, 0, 760))
        with patch('arena_capture._top_level_windows', return_value=[5, 73]), \
             patch('arena_capture._window_pid', side_effect=[500, 700]), \
             patch('arena_capture._hearthstone_process', side_effect=[None, 'hearthstone']), \
             patch('arena_capture.client_area', return_value=None), \
             patch('arena_capture._restored_area', return_value=restored) as placement:
            self.assertEqual(locator.locate(), restored)
            placement.assert_called_once_with(73)

    def test_timer_keeps_running_after_an_isolated_ui_error(self):
        pending = []
        root = Mock()
        root.after.side_effect = lambda _interval, action: pending.append(action)
        root.winfo_exists.return_value = True
        task = Mock(side_effect=[ValueError('temporary error'), None])
        schedule_repeating(root, 75, 'test timer', task)
        with patch('arena_live.LOG.exception') as logged:
            pending.pop(0)()
            pending.pop(0)()
            self.assertEqual(task.call_count, 2)
            logged.assert_called_once()
            self.assertEqual(len(pending), 1)

    def test_overlay_does_not_change_offer_signature(self):
        image = Image.new('RGB', (1280, 720), '#381522')
        candidate = image.copy()
        draw = ImageDraw.Draw(candidate)
        draw.rectangle((310, 115, 390, 140), fill='white')
        self.assertFalse(frame_changed(fingerprint(image), fingerprint(candidate)))
        draw.rectangle((250, 255, 755, 300), fill='white')
        self.assertTrue(frame_changed(fingerprint(image), fingerprint(candidate)))

    def test_single_changed_name_invalidates_all_badges(self):
        before = Image.new('L', (96, 14), 50)
        after = before.copy()
        ImageDraw.Draw(after).rectangle((77, 5, 85, 8), fill=110)
        self.assertTrue(frame_changed(before, after))

    def test_evaluation_preserves_screen_order_and_labels_only_best(self):
        snapshot = {
            'cards': [{'id': card, 'name': card, 'classes': ['HUNTER']} for card in 'abc'],
            'stats': [{'id': card, 'class_name': 'HUNTER', 'mode': '', 'tier': tier}
                      for card, tier in zip('abc', (58, 80, 70))],
        }
        scores = evaluate({'hero': 'HUNTER', 'ids': list('abc'), 'deck': []}, snapshot, [], 'arena')
        self.assertEqual([row['score'] for row in scores], [58, 80, 70])
        self.assertEqual([row['recommended'] for row in scores], [False, True, False])
        self.assertEqual(evaluate({'ids': list('abc')}, snapshot, [], 'arena'), scores)

    def test_without_class_or_with_a_tied_top(self):
        snapshot = {'cards': [], 'stats': []}
        self.assertIsNone(evaluate({'ids': list('abc')}, snapshot, [], 'arena'))
        scores = evaluate({'ids': list('abc')}, snapshot, [], 'arena', 'HUNTER')
        self.assertFalse(any(row['recommended'] for row in scores))

    def test_partial_offer_scores_confirmed_slots_in_place_without_recommendation(self):
        snapshot = {
            'cards': [{'id': card, 'name': card, 'classes': ['DEATHKNIGHT']} for card in 'ac'],
            'stats': [{'id': card, 'class_name': 'DEATHKNIGHT', 'mode': 'underground', 'tier': tier}
                      for card, tier in zip('ac', (58, 80))],
        }
        detection = {'ids': ['a', None, 'c'], 'hero': 'DEATHKNIGHT', 'partial': True, 'redraft': True}
        scores = evaluate(detection, snapshot, [], 'arena')
        self.assertEqual([row['score'] for row in scores], [58, None, 80])
        self.assertFalse(any(row['recommended'] for row in scores))
        self.assertEqual(evaluate({**detection, 'hero': None}, snapshot, [], 'arena'), scores)
        single = evaluate({**detection, 'ids': [None, 'c', None]}, snapshot, [], 'arena')
        self.assertEqual([row['score'] for row in single], [None, 80, None])
        self.assertFalse(any(row['recommended'] for row in single))

    def test_known_cards_without_public_statistics_can_still_use_local_scoring(self):
        snapshot = {'cards': [{'id': card, 'name': card, 'classes': ['HUNTER']} for card in 'ac'],
                    'stats': [{'id': 'c', 'class_name': 'HUNTER', 'mode': 'arena', 'tier': 77}]}
        detection = {'ids': list('abc'), 'hero': 'HUNTER'}
        scores = evaluate(detection, snapshot, [], 'arena')
        self.assertEqual([row['score'] for row in scores], [55, None, 77])
        self.assertFalse(any(row['recommended'] for row in scores))

    def test_crop_can_score_three_verified_cards_without_visible_hero(self):
        snapshot = {
            'cards': [{'id': card, 'name': card, 'classes': classes}
                      for card, classes in zip('abc', (['DEATHKNIGHT'], ['NEUTRAL'], ['NEUTRAL']))],
            'stats': [],
        }
        detection = {'ids': list('abc')}
        self.assertEqual(evaluate(detection, snapshot, [], 'arena'),
                         evaluate(detection, snapshot, [], 'arena', 'DEATHKNIGHT'))
        self.assertIsNotNone(evaluate(detection, snapshot, [], 'arena'))
        snapshot['cards'][1]['classes'] = ['HUNTER']
        self.assertIsNone(evaluate(detection, snapshot, [], 'arena'))

    def test_all_neutral_offer_can_show_generic_rating_while_waiting_for_the_class(self):
        snapshot = {
            'cards': [{'id': card, 'name': card, 'classes': ['NEUTRAL']} for card in 'abc'],
            'stats': [{'id': row, 'class_name': 'NEUTRAL', 'tier': tier}
                      for row, tier in zip('abc', (61, 80, 73))],
        }
        scores = evaluate({'ids': list('abc')}, snapshot, [], 'arena')
        self.assertEqual([row['score'] for row in scores], [61, 80, 73])
        self.assertEqual([row['badge_text'] for row in scores], ['通用评分', '通用推荐', '通用评分'])
        authoritative = evaluate({'ids': list('abc'), 'hero': 'DEATHKNIGHT'}, snapshot, [], 'arena')
        self.assertFalse(any('badge_text' in row for row in authoritative))

    def test_black_desktop_capture_tries_target_window(self):
        black = Image.new('RGB', (640, 360), 'black')
        readable = Image.new('RGB', (640, 360), '#443322')
        client = Client(1, (0, 0, 640, 360))
        with patch('arena_capture._grab_screen', return_value=black), \
             patch('arena_capture._grab_window', return_value=readable) as fallback:
            self.assertIs(grab_client(client), readable)
            fallback.assert_called_once_with(client)

    def test_capture_loop_probes_first_visible_game_frame(self):
        client = Client(1, (0, 0, 640, 360))
        image = Image.new('RGB', (640, 360), '#443322')
        expected = {'ids': ['a', 'b', 'c'], 'anchors': [(1, 2), (2, 2), (3, 2)]}
        recognizer = Mock()
        recognizer.recognize.return_value = expected
        camera = Mock()
        camera.active.return_value = client
        camera.grab.return_value = image
        results = SimpleQueue()
        loop = CaptureLoop(recognizer, results, Event())
        loop.stop = Mock()
        loop.stop.wait.side_effect = [False, True]
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'):
            loop.run()
        seen = []
        while not results.empty():
            seen.append(results.get())
        self.assertIn(('frame', (0, client, image, expected)), seen)

    def test_active_battle_stops_draft_image_scans(self):
        camera = Mock()
        reader = Mock()
        events = SimpleQueue()
        loop = CaptureLoop(reader, events, Event())
        loop.draft_active.set()
        loop.battle_active.set()
        loop.stop = Mock()
        for action in (loop.run, lambda: loop.run_deck(reader)):
            loop.stop.wait.side_effect = [False, True]
            with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'):
                action()
        camera.active.assert_not_called()
        reader.recognize.assert_not_called()
        reader.recognize_deck.assert_not_called()

    def test_hero_selection_preempts_single_card_scan(self):
        client = Client(1, (0, 0, 640, 360))
        image = Image.new('RGB', (640, 360), '#1c5360')
        selected = {'stage': 'hero', 'ids': ['WARRIOR', 'SHAMAN', 'DEATHKNIGHT'],
                    'anchors': [(90, 60), (270, 60), (445, 60)]}
        standard = Mock()
        opening = Mock()
        opening.may_detect.return_value = True
        opening.recognize.return_value = selected
        camera = Mock()
        camera.active.return_value = client
        camera.grab.return_value = image
        results = SimpleQueue()
        loop = CaptureLoop(standard, results, Event(), opening)
        loop.stop = Mock()
        loop.stop.wait.side_effect = [False, True]
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'):
            loop.run()
        self.assertEqual(results.get_nowait(), ('hide', 0))
        self.assertEqual(results.get_nowait(), ('status', 'hero_scanning'))
        kind, scan = results.get_nowait()
        self.assertEqual(kind, 'scan')
        self.assertEqual(scan[:4], (0, client, image, None))
        self.assertIs(scan[-1], True)
        self.assertEqual(results.get_nowait(), ('frame', (0, client, image, selected)))
        standard.recognize.assert_not_called()

    def _offer_playback(self, frames, ratings, *, reset=None, pointers=None, scene_for=None, processes=None, redraft=None):
        client = Client(1, (0, 0, 640, 360))
        anchors = [(120, 64), (288, 64), (459, 64)]
        camera = Mock(status='waiting')
        clock = [-1]
        recognized = Mock(side_effect=lambda image, **kwargs: ratings(image, **kwargs) if callable(ratings) else
                          ratings.get(id(image)))
        results = SimpleQueue()
        loop = CaptureLoop(Mock(recognize=recognized), results, Event())
        if redraft is not None:
            loop.deck_run = (('arena.log', 'run', 20), 100.0, 'REDRAFTING')
            if isinstance(redraft, int):
                loop.redraft_progress = (loop.deck_run, redraft)

        def advance(_):
            clock[0] += 1
            if isinstance(redraft, dict) and clock[0] in redraft:
                loop.redraft_progress = (loop.deck_run, redraft[clock[0]])
            if reset and clock[0] == reset[0]:
                loop.rescan(previous=reset[1], deck_count=reset[2], commit=True)
            if processes and clock[0] < len(frames):
                camera.last_process = (client.hwnd, processes[clock[0]])
            return clock[0] == len(frames)

        camera.active.side_effect = lambda: client if frames[clock[0]] is not None else None
        camera.grab.side_effect = lambda *_args, **_kwargs: frames[clock[0]]
        loop.stop = Mock(wait=Mock(side_effect=advance))
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'), \
             patch('arena_vision.locate_offer', side_effect=scene_for or (lambda _: anchors)), \
             patch('arena_live.pointer_state', side_effect=lambda: ((pointers or {}).get(id(frames[clock[0]])), False)), \
             patch('arena_live.time.monotonic', side_effect=lambda: 100.0 + clock[0] * .5):
            loop.run()
        events = []
        while not results.empty():
            events.append(results.get_nowait())
        return events, recognized

    @staticmethod
    def _offer_picture(reversed_lanes=()):
        image = Image.new('RGB', (640, 360), '#381522')
        draw = ImageDraw.Draw(image)
        for index, center in enumerate((120, 288, 459)):
            left = center - 24
            for step in range(8):
                dark = (step % 2 == 0) ^ (index in reversed_lanes)
                draw.rectangle((left + step * 6, 82, left + (step + 1) * 6 - 1, 139), fill='black' if dark else 'white')
        return image

    def test_confirmed_scores_survive_card_hovers_sidebar_focus_and_elapsed_time(self):
        held = self._offer_picture()
        hovers = [self._offer_picture((column,)) for column in range(3)]
        sidebar = held.copy()
        ImageDraw.Draw(sidebar).rectangle((512, 78, 639, 155), fill='#efc015')
        anchors = [(120, 64), (288, 64), (459, 64)]
        original = {'ids': ['a', 'b', 'c'], 'anchors': anchors}
        events, reader = self._offer_playback([held] * 40 + [None, held, sidebar, sidebar], {id(held): original})
        self.assertEqual(reader.call_count, 1)
        self.assertEqual([action for action, _ in events if action in {'frame', 'scan', 'hide'}], ['hide', 'scan', 'frame'])
        frames = [held]
        for hover in hovers:
            frames += [hover] * 3 + [held]
        side_preview = self._offer_picture((1, 2))
        frames += [side_preview] * 3 + [held]
        pointers = {id(hover): (anchors[index][0], 120) for index, hover in enumerate(hovers)}
        pointers[id(side_preview)] = (530, 140)
        false_read = {'ids': ['other', 'fake', 'c'], 'anchors': anchors}
        ratings = {id(held): original, **{id(image): false_read for image in (*hovers, side_preview)}}
        events, reader = self._offer_playback(frames, ratings, pointers=pointers)
        self.assertEqual([event[3] for action, event in events if action == 'frame'], [original])
        self.assertEqual(reader.call_count, 1)

    def test_ambiguous_hover_reads_do_not_replace_scores_and_one_change_can_be_confirmed(self):
        original = {'ids': ['a', 'b', 'c'], 'anchors': [(120, 64), (288, 64), (459, 64)]}
        replaced = {**original, 'ids': ['a', 'x', 'c']}
        held, occluded, rerolled = (self._offer_picture(lanes) for lanes in ((), (0, 1, 2), (1,)))
        events, _ = self._offer_playback([held, *[occluded] * 10, held, *[rerolled] * 9],
                                         {id(held): original, id(rerolled): replaced})
        self.assertEqual([event[3] for action, event in events if action == 'frame'], [original, replaced])
        self.assertEqual(sum(action == 'scan' for action, _ in events), 1)

    def test_confirmed_pick_generation_excludes_stale_frame_for_both_draft_modes(self):
        held, changed = self._offer_picture(), self._offer_picture((0, 1))
        for redraft in (True, False):
            with self.subTest(redraft=redraft):
                original = {'ids': ['a', 'b', 'c'], 'anchors': [(120, 64), (288, 64), (459, 64)],
                            'deck_count': 31 if redraft else 11, 'redraft': redraft}
                current = {**original, 'ids': ['x', 'y', 'c'], 'deck_count': original['deck_count'] + 1}
                events, read = self._offer_playback([held] * 8 + [changed] * 7,
                                                    {id(held): original, id(changed): current},
                                                    reset=(1, original, current['deck_count']))
                self.assertEqual([event[0] for action, event in events if action == 'frame'], [0, 1])
                self.assertLessEqual(read.call_count, 5)
        self.assertTrue(same_draft_window(Client(1, (1, 5, 641, 365)), Client(1, (20, 20, 660, 380))))
        self.assertFalse(same_draft_window(Client(1, (1, 5, 641, 365)), Client(1, (20, 20, 661, 380))))

    def test_opening_retires_after_the_deck_confirms_even_if_old_artwork_still_matches(self):
        opening = self._offer_picture()
        single_cards = opening.copy()
        anchors = [(120, 64), (288, 64), (459, 64)]
        group = {'stage': 'legendary', 'ids': ['a', 'b', 'c'], 'anchors': anchors}
        single = {'ids': ['x', 'y', 'z'], 'anchors': anchors, 'deck_count': 4}
        events, _ = self._offer_playback([opening, opening, single_cards, single_cards],
                                        {id(opening): group, id(single_cards): single}, reset=(2, group, 4))
        self.assertEqual([event[3] for action, event in events if action == 'frame'], [group, single])
        self.assertIn(('hide', 1), events)

    def test_opening_changes_to_the_three_cards_under_a_parked_pointer(self):
        opening = self._offer_picture()
        single_cards = self._offer_picture((0, 1, 2))
        anchors = [(120, 64), (288, 64), (459, 64)]
        group = {'stage': 'legendary', 'ids': ['a', 'b', 'c'], 'anchors': anchors}
        single = {'ids': ['x', 'y', 'z'], 'anchors': anchors, 'deck_count': 4}
        events, _ = self._offer_playback([opening] + [single_cards] * 6,
                                        {id(opening): group, id(single_cards): single},
                                        pointers={id(single_cards): (120, 120)})
        self.assertEqual([event[3] for action, event in events if action == 'frame'], [group, single])

    def test_same_window_game_menu_retires_one_offer_then_restores_it_on_reentry(self):
        held = self._offer_picture()
        menu = self._offer_picture((0, 1, 2))
        anchors = [(120, 64), (288, 64), (459, 64)]
        selected = {'ids': ['a', 'b', 'c'], 'anchors': anchors}
        events, reader = self._offer_playback([held, menu, menu, menu, held, held],
                                               {id(held): selected}, pointers={id(menu): (560, 140)},
                                               scene_for=lambda frame: None if frame is menu else anchors)
        self.assertEqual([action for action, _ in events if action in {'frame', 'hide'}],
                         ['hide', 'frame', 'hide', 'frame'])
        self.assertEqual(reader.call_count, 2)

    def test_reused_window_handle_drops_retired_offer_from_another_hearthstone_process(self):
        image = self._offer_picture()
        selected = {'ids': ['a', 'b', 'c'], 'anchors': [(120, 64), (288, 64), (459, 64)], 'deck_count': 5}
        events, _ = self._offer_playback([image] * 5, {id(image): selected}, reset=(1, selected, 6),
                                        processes=[20, 20, 21, 21, 21])
        self.assertEqual([event[0] for action, event in events if action == 'frame'], [0, 1])

    def test_new_three_card_scene_retries_after_a_transient_read_with_pointer_on_rail(self):
        held, changed = self._offer_picture(), self._offer_picture((0, 1, 2))
        anchors = [(120, 64), (288, 64), (459, 64)]
        original = {'ids': ['a', 'b', 'c'], 'anchors': anchors}
        replacement = {'ids': ['x', 'y', 'z'], 'anchors': anchors}
        answers = iter((None, replacement))
        events, calls = self._offer_playback([held] + [changed] * 10,
                                            lambda frame, **_: original if frame is held else next(answers),
                                            pointers={id(changed): (560, 140)})
        self.assertEqual([event[3] for action, event in events if action == 'frame'], [original, replacement])
        self.assertEqual(calls.call_count, 3)

    def test_arena_log_rotation_differs_from_a_transient_missing_report(self):
        with TemporaryDirectory() as directory:
            old = Path(directory) / 'Logs' / 'Hearthstone_2026_12_10_00_06_18'
            old.mkdir(parents=True)
            previous = Mock(token=(str(old / 'Arena.log'), '7', 0))
            self.assertFalse(arena_log_rotated(previous, directory))
            old.with_name('Hearthstone_2026_12_10_12_18_07').mkdir()
            self.assertTrue(arena_log_rotated(previous, directory))
            self.assertFalse(arena_log_rotated(None, directory))

    def test_old_window_capture_must_agree_with_fresh_foreground_before_scoring(self):
        client = Client(1, (0, 0, 640, 360))
        old = self._offer_picture()
        fresh = self._offer_picture((0, 1, 2))
        anchors = [(120, 64), (288, 64), (459, 64)]
        group = {'stage': 'legendary', 'ids': ['a', 'b', 'c'], 'anchors': anchors}
        recorder = SimpleQueue()
        camera = Mock()
        camera.active.return_value = client
        camera.grab.side_effect = [old, fresh]
        loop = CaptureLoop(Mock(recognize=Mock(return_value=group)), recorder, Event())
        loop.window_first = True
        loop.stop = Mock(wait=Mock(side_effect=[False, True]))
        with (patch('arena_live.GameCapture', return_value=camera),
              patch('arena_live.enable_physical_pixels'),
              patch('arena_vision.locate_offer', return_value=anchors)):
            loop.run()
        self.assertEqual([call.kwargs.get('window_first', False) for call in camera.grab.call_args_list], [True, False])
        events = []
        while not recorder.empty():
            events.append(recorder.get_nowait()[0])
        self.assertNotIn('frame', events)
        self.assertIn('scan', events)

    def test_unconfirmed_redraft_names_do_not_switch_away_from_viable_screen(self):
        client = Client(1, (0, 0, 640, 360))
        screen = self._offer_picture()
        blank = Image.new('RGB', screen.size, '#080808')
        anchors = [(120, 64), (288, 64), (459, 64)]
        selected = {'ids': ['a', 'b', 'c'], 'anchors': anchors, 'redraft': True}
        camera = Mock()
        camera.active.return_value = client
        camera.grab.side_effect = lambda *_, window_first=False, **__: blank if window_first else screen
        reader = Mock(last_offer_failure={'stage': 'catalog_match', 'reason': 'unresolved_lanes'})
        reader.recognize.side_effect = [None, selected]
        results = SimpleQueue()
        loop = CaptureLoop(reader, results, Event())
        loop.draft_active.set()
        loop.stop = Mock(wait=Mock(side_effect=[False, False, True]))
        with (patch('arena_live.GameCapture', return_value=camera),
              patch('arena_live.enable_physical_pixels'),
              patch('arena_vision.locate_offer', side_effect=lambda frame: anchors if frame is screen else None),
              patch('arena_live.time.monotonic', side_effect=[100, 100, 101, 101, 101])):
            loop.run()
        self.assertEqual([call.args[0] for call in reader.recognize.call_args_list], [screen, screen])
        self.assertTrue(all(not call.kwargs.get('window_first') for call in camera.grab.call_args_list))
        events = list(iter(lambda: results.get_nowait() if not results.empty() else None, None))
        self.assertIn(('frame', (0, client, screen, selected)), events)

    def test_missing_layout_tries_alternate_and_restores_visible_screen_after_offer_changes(self):
        client = Client(1, (0, 0, 640, 360))
        redraft = self._offer_picture()
        blank = Image.new('RGB', redraft.size, '#080808')
        newer = self._offer_picture((1,))
        anchors = [(120, 64), (288, 64), (459, 64)]
        stale = {'ids': ['old', 'cards', 'here'], 'anchors': anchors, 'redraft': True}
        selected = {**stale, 'ids': ['a', 'b', 'c']}
        camera = Mock()
        camera.active.return_value = client
        # The desktop starts blank, the window route has the previous offer,
        # and fresh desktop verification now sees the replacement offer.
        camera.grab.side_effect = [blank, redraft, newer, newer, newer]
        reader = Mock()
        reader.recognize.side_effect = [stale, selected]
        results = SimpleQueue()
        loop = CaptureLoop(reader, results, Event())
        loop.draft_active.set()
        loop.stop = Mock(wait=Mock(side_effect=[False, False, True]))
        with (patch('arena_live.GameCapture', return_value=camera),
              patch('arena_live.enable_physical_pixels'),
              patch('arena_vision.locate_offer', side_effect=lambda frame: None if frame is blank else anchors),
              patch('arena_live.time.monotonic', side_effect=[100, 100, 101, 101, 101])):
            loop.run()
        self.assertEqual([call.args[0] for call in reader.recognize.call_args_list], [redraft, newer])
        self.assertEqual([call.kwargs.get('window_first', False) for call in camera.grab.call_args_list],
                         [False, True, False, False, False])
        events = list(iter(lambda: results.get_nowait() if not results.empty() else None, None))
        self.assertEqual([event for kind, event in events if kind == 'frame'], [(0, client, newer, selected)])

    def test_window_only_redraft_requires_current_log_round_and_another_matching_frame(self):
        client = Client(1, (0, 0, 640, 360))
        window = self._offer_picture()
        moved = self._offer_picture((1,))
        blank = Image.new('RGB', window.size, '#080808')
        anchors = [(120, 64), (288, 64), (459, 64)]
        selected = {'ids': ['a', 'b', 'c'], 'anchors': anchors, 'redraft': True,
                    'redraft_index': 1, 'redraft_total': 5}
        scope = (('arena.log', 'run', 20), 100.0, 'REDRAFTING')
        for desktop, expected_round, verify, publish in ((blank, 1, window, True), (None, 1, window, True),
                                                         (blank, None, window, False), (blank, 2, window, False),
                                                         (blank, 1, moved, False)):
            with self.subTest(desktop_available=desktop is not None, expected_round=expected_round,
                              publish=publish, verify=verify is window):
                camera = Mock()
                camera.active.return_value = client
                camera.grab.side_effect = [desktop, window, desktop, verify]
                reader = Mock(recognize=Mock(return_value=selected))
                results = SimpleQueue()
                loop = CaptureLoop(reader, results, Event())
                loop.draft_active.set()
                loop.deck_run = scope
                if expected_round is not None:
                    loop.redraft_progress = (scope, expected_round)
                loop.stop = Mock(wait=Mock(side_effect=[False, True]))
                with (patch('arena_live.GameCapture', return_value=camera),
                      patch('arena_live.enable_physical_pixels'),
                      patch('arena_vision.locate_offer', side_effect=lambda frame: None if frame is blank else anchors)):
                    loop.run()
                reader.recognize.assert_called_once()
                events = list(iter(lambda: results.get_nowait() if not results.empty() else None, None))
                expected = [(0, client, window, selected)] if publish else []
                self.assertEqual([event for kind, event in events if kind == 'frame'], expected)

    def test_redraft_next_round_can_repeat_the_same_cards_but_previous_round_cannot(self):
        first = self._offer_picture()
        second = self._offer_picture((1,))
        anchors = [(120, 64), (288, 64), (459, 64)]
        old = {'ids': ['a', 'b', 'c'], 'anchors': anchors, 'redraft': True,
               'redraft_index': 1, 'redraft_total': 5, 'deck_count': 30}
        current = {**old, 'redraft_index': 2}
        events, _ = self._offer_playback([first, first, second, second], {id(first): old, id(second): current},
                                         reset=(1, old, 31))
        self.assertEqual([(event[0], event[3]) for kind, event in events if kind == 'frame'], [(0, old), (1, current)])

    def test_confirmed_redraft_round_can_reappear_after_delayed_deck_refresh(self):
        image = self._offer_picture()
        offer = {'ids': ['a', 'b', 'c'], 'anchors': [(120, 64), (288, 64), (459, 64)],
                 'redraft': True, 'redraft_index': 4, 'redraft_total': 5, 'deck_count': 30}
        self.assertEqual(offer_deck_count(offer, 32), 33)
        self.assertEqual(offer_deck_count(offer, 33), 33)
        self.assertEqual(offer_deck_count(offer, 34), 34)
        for deck_count, expected_generations in ((33, [0, 1]), (34, [0])):
            with self.subTest(deck_count=deck_count):
                events, _ = self._offer_playback([image] * 5, {id(image): offer}, redraft=4,
                                                 reset=(1, offer, deck_count))
                self.assertEqual([event[0] for kind, event in events if kind == 'frame'], expected_generations)

    def test_partial_offer_appears_after_timeout_and_upgrades_on_same_picture(self):
        image = self._offer_picture()
        full = {'ids': ['a', 'b', 'c'], 'anchors': [(120, 64), (288, 64), (459, 64)],
                'redraft': True, 'redraft_index': 4, 'redraft_total': 5}
        partial = {**full, 'ids': [None, 'b', 'c'], 'partial': True}
        first_partial_time = []

        def read(_image, *, deadline, allow_partial=False, **_):
            if not allow_partial:
                self.assertLessEqual(deadline, 115.0)
                return None
            if not first_partial_time:
                first_partial_time.append(deadline - 2)
                return partial
            return full

        events, _ = self._offer_playback([image] * 45, read, redraft=4)
        self.assertGreaterEqual(first_partial_time[0], 115.0)
        self.assertLessEqual(first_partial_time[0], 116.5)
        self.assertEqual([event[3] for kind, event in events if kind == 'frame'], [partial, full])

    def test_partial_offer_never_publishes_an_outdated_redraft_round(self):
        image = self._offer_picture()
        old = {'ids': ['a', None, 'c'], 'anchors': [(120, 64), (288, 64), (459, 64)], 'partial': True,
               'redraft': True, 'redraft_index': 3, 'redraft_total': 5}
        events, recognized = self._offer_playback([image] * 41, lambda _image, **kw: old if kw.get('allow_partial') else None,
                                                  redraft=4)
        self.assertTrue(any(call.kwargs.get('allow_partial') for call in recognized.call_args_list))
        self.assertFalse(any(kind == 'frame' for kind, _ in events))

    def test_recognition_timeout_restarts_when_log_advances_without_confirmed_cards(self):
        image = self._offer_picture()
        next_image = self._offer_picture((0, 1, 2))
        partial = {'ids': ['a', None, 'c'], 'anchors': [(120, 64), (288, 64), (459, 64)], 'partial': True,
                   'redraft': True, 'redraft_index': 4, 'redraft_total': 5}
        events, _ = self._offer_playback([image] * 24 + [next_image] * 18,
                                         lambda frame, **kw: partial if frame is next_image and kw.get('allow_partial') else None,
                                         redraft={0: 3, 24: 4})
        self.assertFalse(any(kind == 'frame' for kind, _ in events))
        new_round_budgets = [payload[4] for kind, payload in events if kind == 'scan' and payload[2] is next_image]
        self.assertEqual(set(new_round_budgets), {112.0})

    def test_window_stale_redraft_round_yields_to_new_desktop_round(self):
        client = Client(1, (0, 0, 640, 360))
        old_image = self._offer_picture()
        new_image = self._offer_picture((0, 1, 2))
        anchors = [(120, 64), (288, 64), (459, 64)]
        old = {'ids': ['a', 'b', 'c'], 'anchors': anchors, 'redraft': True, 'redraft_index': 1, 'redraft_total': 5}
        current = {**old, 'ids': ['d', 'e', 'f'], 'redraft_index': 2}
        camera = Mock()
        camera.active.return_value = client
        camera.grab.side_effect = lambda *_, window_first=False, **__: old_image if window_first else new_image
        reader = Mock()
        reader.recognize.side_effect = lambda image, **_: old if image is old_image else current
        results = SimpleQueue()
        loop = CaptureLoop(reader, results, Event())
        loop.draft_active.set()
        loop.deck_run = (('arena.log', 'run', 20), 100.0, 'REDRAFTING')
        loop.redraft_progress = (loop.deck_run, 2)
        loop.window_first = True
        loop.stop = Mock(wait=Mock(side_effect=[False, False, True]))
        with (patch('arena_live.GameCapture', return_value=camera),
              patch('arena_live.enable_physical_pixels'),
              patch('arena_vision.locate_offer', return_value=anchors),
              patch('arena_live.time.monotonic', side_effect=[100, 100, 101, 101, 101])):
            loop.run()
        self.assertEqual([call.kwargs.get('window_first', False) for call in camera.grab.call_args_list],
                         [True, False, False])
        events = list(iter(lambda: results.get_nowait() if not results.empty() else None, None))
        self.assertEqual([event for kind, event in events if kind == 'frame'], [(0, client, new_image, current)])

    def test_confirmed_window_offer_is_retired_when_log_advances_without_rescan(self):
        client = Client(1, (0, 0, 640, 360))
        window = self._offer_picture()
        desktop = self._offer_picture((0, 1, 2))
        anchors = [(120, 64), (288, 64), (459, 64)]
        first = {'ids': ['a', 'b', 'c'], 'anchors': anchors, 'redraft': True, 'redraft_index': 1, 'redraft_total': 5}
        second = {**first, 'ids': ['d', 'e', 'f'], 'redraft_index': 2}
        camera = Mock()
        camera.active.return_value = client
        now = [100.0]
        camera.grab.side_effect = lambda *_, window_first=False, **__: (
            window if window_first else desktop if now[0] > 100 else None)
        reader = Mock()
        reader.recognize.side_effect = lambda image, **_: first if image is window else second
        results = SimpleQueue()
        loop = CaptureLoop(reader, results, Event())
        loop.draft_active.set()
        loop.deck_run = (('arena.log', 'run', 20), 100.0, 'REDRAFTING')
        loop.redraft_progress = (loop.deck_run, 1)

        def ticks():
            yield False
            now[0] += 1
            loop.redraft_progress = (loop.deck_run, 2)
            yield False
            yield True

        loop.stop = Mock(wait=Mock(side_effect=ticks()))
        with (patch('arena_live.GameCapture', return_value=camera),
              patch('arena_live.enable_physical_pixels'),
              patch('arena_vision.locate_offer', return_value=anchors),
              patch('arena_live.time.monotonic', side_effect=lambda: now[0])):
            loop.run()
        events = list(iter(lambda: results.get_nowait() if not results.empty() else None, None))
        self.assertEqual([event for kind, event in events if kind == 'frame'],
                         [(0, client, window, first), (0, client, desktop, second)])

    def test_layout_missing_during_exhausted_redraft_keeps_the_retry_clock(self):
        client = Client(1, (0, 0, 640, 360))
        screen = self._offer_picture()
        blank = Image.new('RGB', screen.size, '#dfdfdf')
        anchors = [(120, 64), (288, 64), (459, 64)]
        selected = {'ids': ['a', 'b', 'c'], 'anchors': anchors, 'redraft': True}
        reader = Mock(last_offer_failure={'stage': 'detail_ocr', 'reason': 'deadline'})
        camera = Mock()
        camera.active.return_value = client
        camera.grab.side_effect = [screen, blank, blank, screen, screen, screen]
        results = SimpleQueue()
        loop = CaptureLoop(reader, results, Event())
        loop.draft_active.set()
        clock = [100.0]

        def recognize(_frame, **kwargs):
            if reader.recognize.call_count == 1:
                clock[0] = kwargs['deadline'] + .01
                return None
            return selected

        def ticks():
            yield False
            clock[0] += .20
            yield False
            clock[0] += .20
            yield False
            self.assertEqual(reader.recognize.call_count, 1)
            clock[0] += 1
            yield False
            yield True

        reader.recognize.side_effect = recognize
        loop.stop = Mock(wait=Mock(side_effect=ticks()))
        with (patch('arena_live.GameCapture', return_value=camera),
              patch('arena_live.enable_physical_pixels'),
              patch('arena_vision.locate_offer', side_effect=lambda frame: anchors if frame is screen else None),
              patch('arena_live.time.monotonic', side_effect=lambda: clock[0]),
              self.assertLogs('arena_live', level='INFO') as logged):
            loop.run()
        events = list(iter(lambda: results.get_nowait() if not results.empty() else None, None))
        self.assertIn(('frame', (0, client, screen, selected)), events)
        self.assertEqual([payload[4] for kind, payload in events if kind == 'scan'], [100.0, 100.0])
        messages = [json.loads(output.split('draft_scan ', 1)[1]) for output in logged.output]
        self.assertEqual([entry['reason'] for entry in messages], ['deadline', 'capture_layout_unavailable', 'confirmed'])

    def test_opening_hover_uses_the_whole_portrait_in_client_coordinates(self):
        client = Client(1, (-100, 45, 640, 640))
        hitboxes = [(30, 70, 140, 358), (175, 70, 280, 358), (312, 70, 430, 358)]
        self.assertEqual(opening_hover(client, hitboxes, (90, 360)), 1)
        self.assertIsNone(opening_hover(client, hitboxes, (90, 410)))

    def test_underground_comparison_labels_the_value_and_recommendation(self):
        from datetime import datetime, timedelta, timezone

        today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        selection = {'stage': 'hero', 'ids': ['SHAMAN', 'WARRIOR']}
        data = {'opening': {'hero_stats': [{'class_name': name, 'mode': 'underground', 'win_rate': rate,
                                           'source': 'hsreplay', 'region': 'GLOBAL', 'sample_size': 400,
                                           'observed_date': today}
                                          for name, rate in (('SHAMAN', .519), ('WARRIOR', .481))]}}
        rows, comparison = opening_rows(selection, data, (), 'arena')
        pills = opening_badges(selection, rows, comparison)
        self.assertTrue(comparison)
        self.assertEqual(pills[0]['score'], '地下 51.90%')
        self.assertEqual(pills[0]['badge_text'], '参考首选')
        self.assertTrue(pills[0]['recommended'])
        self.assertFalse(pills[1]['recommended'])

    def test_deck_worker_reads_hud_even_while_candidate_recognition_is_busy(self):
        client = Client(1, (0, 0, 640, 360))
        image = Image.new('RGB', (640, 360), '#443322')
        camera = Mock()
        camera.active.return_value = client
        camera.grab.return_value = image
        reader = Mock()
        expected = {'deck_count': 17}
        reader.recognize_deck.return_value = expected
        results = SimpleQueue()
        loop = CaptureLoop(Mock(), results, Event())
        loop.draft_active.set()
        loop.candidate_ocr.set()
        loop.stop = Mock()
        loop.stop.wait.side_effect = [False, True]
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'):
            loop.run_deck(reader)
        reader.recognize_deck.assert_called_once_with(image, class_name=None, include_cards=False)
        self.assertEqual(results.get_nowait(), ('deck', (client, expected)))

    def test_deck_worker_can_recover_visible_cards_after_draft_closes(self):
        client = Client(1, (0, 0, 640, 400))
        image = Image.new('RGB', (640, 400))
        camera = Mock()
        camera.active.return_value = client
        camera.grab.return_value = image
        reader = Mock()
        observed = {'deck_count': 30, 'visible_deck': ['CS2_029', 'CS2_029']}
        reader.recognize_deck.return_value = observed
        results = SimpleQueue()
        loop = CaptureLoop(Mock(), results, Event())
        loop.deck_recovery = ('arena.log', '42', 0)
        loop.stop = Mock()
        loop.stop.wait.side_effect = [False, True]
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'):
            loop.run_deck(reader)
        reader.recognize_deck.assert_called_once_with(image, class_name=None, include_cards=True, recover=True)
        self.assertEqual(results.get_nowait(), ('deck', (client, {**observed, '_recovery_run': loop.deck_recovery})))

    def test_deck_worker_keeps_urgent_row_read_pending_until_the_candidate_reader_releases(self):
        client = Client(1, (0, 0, 640, 400))
        image = Image.new('RGB', (640, 400))
        camera = Mock()
        camera.active.return_value = client
        camera.grab.return_value = image
        reader = Mock()
        loop = CaptureLoop(Mock(), SimpleQueue(), Event())
        loop.deck_incomplete = False
        loop.draft_active.set()
        loop.deck_retry.set()
        loop.candidate_ocr.set()

        def wait_sequence():
            yield False
            self.assertTrue(loop.deck_retry.is_set())
            loop.candidate_ocr.clear()
            yield False
            yield True

        loop.stop = Mock()
        loop.stop.wait.side_effect = wait_sequence()
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'):
            loop.run_deck(reader)
        self.assertEqual([call.kwargs['include_cards'] for call in reader.recognize_deck.call_args_list], [False, True])
        self.assertFalse(loop.deck_retry.is_set())

    def test_hud_growth_bypasses_full_scan_delay_and_publishes_the_batch(self):
        client = Client(1, (0, 0, 640, 400))
        image = Image.new('RGB', (640, 400))
        camera = Mock()
        camera.active.return_value = client
        camera.grab.return_value = image
        results = SimpleQueue()
        loop = CaptureLoop(Mock(), results, Event())
        loop.deck_context = False, 4
        loop.deck_incomplete = False
        loop.draft_active.set()
        loop.deck_retry.set()
        batch = {'deck_count': 6, 'deck': ['a', 'b', 'c', 'd', 'e', 'f']}
        reader = Mock()
        reader.recognize_deck.side_effect = [{'deck_count': 4}, {'deck_count': 6}, batch]
        clock = [99.6]

        def wait_tick(_):
            clock[0] += .4
            return clock[0] > 101

        loop.stop = Mock(wait=Mock(side_effect=wait_tick))
        with (patch('arena_live.GameCapture', return_value=camera),
              patch('arena_live.enable_physical_pixels'),
              patch('arena_live.time.monotonic', side_effect=lambda: clock[0])):
            loop.run_deck(reader)
        self.assertEqual([call.kwargs['include_cards'] for call in reader.recognize_deck.call_args_list],
                         [True, False, True])
        self.assertEqual([results.get_nowait()[1][1] for _ in range(3)],
                         [{'deck_count': 4}, {'deck_count': 6}, batch])

    def test_deck_worker_scopes_rail_and_inflight_reads_to_the_log_snapshot(self):
        client = Client(1, (0, 0, 640, 400))
        image = Image.new('RGB', (640, 400))
        camera = Mock(last_process=(1, 20))
        camera.active.return_value = client
        camera.grab.return_value = image
        reader = Mock()
        loop = CaptureLoop(Mock(), SimpleQueue(), Event())
        loop.draft_active.set()
        earlier = (('arena.log', '7', 0), None, 'DRAFTING')
        later = (('arena.log', '7', 11), None, 'DRAFTING')
        layout = (image.size, 420, 100.0)
        loop.deck_run = earlier
        loop.offer_layout = ((1, 20), 0, earlier, layout)
        received = []

        def read(*_, **__):
            received.append(reader.last_draft)
            loop.deck_run = later
            return {'deck_count': 5}

        reader.recognize_deck.side_effect = read
        loop.stop = Mock(wait=Mock(side_effect=[False, False, True]))
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'):
            loop.run_deck(reader)
        self.assertEqual(received, [layout, None])
        self.assertEqual(loop.results.get_nowait(), ('deck', (client, {'deck_count': 5, '_draft_run': later})))
        self.assertTrue(loop.results.empty())

    def test_failed_offer_automatically_retries_the_same_frame_after_a_cooldown(self):
        client = Client(1, (0, 0, 640, 360))
        image = Image.new('RGB', (640, 360), '#343322')
        anchors = [(90, 65), (215, 65), (400, 65)]
        camera = Mock()
        camera.active.return_value = client
        camera.grab.return_value = image
        reader = Mock(ocr_failed=False)
        results = SimpleQueue()
        loop = CaptureLoop(reader, results, Event())
        clock = [100.0]
        selected = {'ids': ['a', 'b', 'c'], 'anchors': anchors}

        def finish_timed_out_scan(*_args, **kwargs):
            if reader.recognize.call_count > 1:
                return selected
            clock[0] = kwargs['deadline'] + .01
            return None

        reader.recognize.side_effect = finish_timed_out_scan

        def wait_sequence():
            yield False
            clock[0] += .5
            yield False
            self.assertEqual(reader.recognize.call_count, 1)
            clock[0] += 1
            yield False
            yield True

        loop.stop = Mock(wait=Mock(side_effect=wait_sequence()))
        with patch('arena_live.GameCapture', return_value=camera), patch('arena_live.enable_physical_pixels'), \
             patch('arena_vision.locate_offer', return_value=anchors), patch('arena_live.time.monotonic', side_effect=lambda: clock[0]), \
             self.assertLogs('arena_live', level='INFO') as logged:
            loop.run()
        events = []
        while not results.empty():
            events.append(results.get_nowait())
        self.assertIn(('status', 'scan_exhausted'), events)
        self.assertEqual(reader.recognize.call_count, 2)
        self.assertTrue(any(action == 'scan' and payload[-2] for action, payload in events))
        self.assertEqual([payload[4] for action, payload in events if action == 'scan'], [100.0, 100.0])
        self.assertIn(('frame', (0, client, image, selected)), events)
        messages = [json.loads(output.split('draft_scan ', 1)[1]) for output in logged.output]
        self.assertEqual([(entry['result'], entry['reason'], entry['attempt']) for entry in messages],
                         [('retry', 'deadline', 1), ('accepted', 'confirmed', 2)])
