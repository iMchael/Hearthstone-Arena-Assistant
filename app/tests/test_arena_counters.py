import unittest
from unittest.mock import Mock

from arena_battle import read_power_log, make_battle_model
from arena_plague import PlagueCount
from arena_plague_overlay import PlagueOverlay, plague_position, render_plague_badge
from test_arena_battle import beginning, entity, full, lines, play, PLAYING


def start(seed=1):
    return beginning(seed=seed) + lines('TAG_CHANGE Entity=GameEntity tag=STEP value=BEGIN_MULLIGAN') + PLAYING


def change(uid, tag, n):
    return lines(f'TAG_CHANGE Entity={uid} tag={tag} value={n}')


def rows(log, *deck):
    state = read_power_log(log, 'counter-regression')
    return {r['key']: r for r in make_battle_model(state, {}, starting_deck=deck)['counters']}


def death(uid, seat=2):
    return (full(uid, seat, 'SW_075', zone='PLAY').replace('value=SPELL', 'value=MINION')
            + lines('BLOCK_START BlockType=DEATHS Entity=GameEntity EffectCardId= Target=0')
            + change(uid, 'ZONE', 'GRAVEYARD') + lines('BLOCK_END'))


class MechanismTests(unittest.TestCase):
    def test_cthun_different_abilities_once_and_reset(self):
        log = start() + change(2, 'CTHUN_ABILITY2_USED', 1)
        self.assertNotIn('cthun', rows(log))
        for slot in (1, 1, 3, 4):
            log += change(3, f'CTHUN_ABILITY{slot}_USED', 1)
        self.assertEqual(rows(log)['cthun']['display'], '3/4')
        self.assertIn('领域', rows(log)['cthun']['detail'])
        log += change(3, 'CTHUN_ABILITY2_USED', 1)
        self.assertTrue(rows(log)['cthun']['reached'])
        self.assertNotIn('cthun', rows(log + start(2)))

    def test_progress_requires_an_active_quest_and_ignores_opponent(self):
        log = start() + full(31, 2, 'END_011', zone='HAND') + lines('tag=QUEST_PROGRESS_TOTAL value=3')
        log += full(32, 1, 'END_011', zone='SECRET') + lines('tag=QUEST_PROGRESS_TOTAL value=3')
        self.assertFalse(rows(log))
        log += change(31, 'ZONE', 'SECRET') + change(31, 'QUEST_PROGRESS', 1) * 2
        self.assertEqual(rows(log)['quest/31']['display'], '1/3')
        log += change(31, 'QUEST_PROGRESS', 3) + change(31, 'ZONE', 'GRAVEYARD')
        self.assertTrue(rows(log)['quest/31']['reached'])

    def test_paid_mana_not_printed_cost_or_hero_power(self):
        log = start() + change(3, 'NUM_RESOURCES_SPENT_THIS_GAME', 12)
        log += full(77, 2, 'BE_298', zone='HAND') + change(77, 'COST', 8)
        log += lines(f'BLOCK_START BlockType=PLAY Entity={entity(77, 2, "BE_298")} EffectCardId=x Target=0')
        log += change(3, 'NUM_RESOURCES_SPENT_THIS_GAME', 14) + change(77, 'ZONE', 'PLAY') + lines('BLOCK_END')
        log += play(79, 2, 'BE_298')
        self.assertEqual(rows(log, 'BE_784')['BE_784']['display'], '2/30')
        log += full(57, 2, 'BE_784', zone='HAND') + change(57, 'TAG_SCRIPT_DATA_NUM_1', 8)
        self.assertEqual(rows(log)['BE_784']['display'], '22/30')

    def test_infuse_uses_own_deaths_during_each_copys_hand_window(self):
        log = start() + death(35) + full(70, 2, 'CORE_REV_252') + change(70, 'ZONE', 'HAND')
        log += death(36) + death(37, 1) + full(71, 2, 'CORE_REV_252') + change(71, 'ZONE', 'HAND')
        log += death(38) + death(39)
        result = rows(log)
        self.assertTrue(result['CORE_REV_252/70']['reached'])
        self.assertEqual(result['CORE_REV_252/71']['display'], '2/3')
        log += change(70, 'ZONE', 'DECK') + change(70, 'ZONE', 'HAND')
        self.assertEqual(rows(log)['CORE_REV_252/70']['value'], 0)

    def test_per_turn_resets_and_game_totals_do_not(self):
        log = start() + death(11) + change(3, 'NUM_CARDS_DRAWN_THIS_TURN', 2) * 2
        self.assertEqual(rows(log, 'BE_565')['BE_565']['value'], 1)
        log += change(1, 'TURN', 8) + change(3, 'NUM_CARDS_DRAWN_THIS_TURN', 1)
        data = rows(log, 'BE_565', 'SW_075')
        self.assertEqual(data['BE_565']['value'], 0)
        self.assertEqual(data['SW_075']['value'], 1)
        self.assertEqual(data['cards_drawn']['value'], 3)

    def test_hero_power_damage_threshold_and_no_reconnect_inflation(self):
        log = start() + change(3, 'NUM_HERO_POWER_DAMAGE_THIS_GAME', 10)
        data = rows(log * 2, 'BAR_547')
        self.assertEqual(data['BAR_547']['display'], '10/10')
        self.assertTrue(data['BAR_547']['reached'])
        self.assertIn('所有敌人', data['BAR_547']['detail'])

    def test_overlay_lifecycle_and_position(self):
        hud = Mock(_key=None)
        result = Mock(active=True, local_player=1, phase='playing', plagues=PlagueCount(11, 5, 4, True, 1))
        for height in (720, 1080, 1440, 2160):
            width = round(height * 16 / 9)
            board = (0, 0, width, height)
            sidebar = (int(width * .84), 100, width, height)
            image = render_plague_badge(result.plagues, height / 1080)
            x, y = plague_position(board, image.size, sidebar)
            self.assertLessEqual(x + image.width, sidebar[0])
            self.assertGreater(x, width // 2)
            self.assertLess(y + image.height, height)
            self.assertGreater(y, height // 2)
        PlagueOverlay.update(hud, result, board)
        PlagueOverlay.update(hud, result, board)
        hud._present.assert_called_once()
        result.active = False
        PlagueOverlay.update(hud, result, board)
        hud.hide.assert_called_once()


if __name__ == '__main__':
    unittest.main()
