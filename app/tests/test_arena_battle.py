from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena_battle import ArenaBattleReader, iter_power_matches, make_battle_model, read_power_log
from arena_battle_effects import effect_choices


def lines(*parts, stream="GameState.DebugPrintPower()"):
    return "".join(f"D 21:59:07.8384493 {stream} - {part}\r\n" for part in parts)


def entity(number, player, card="", zone="HAND"):
    return f"[entityName=UNKNOWN ENTITY [cardType=INVALID] id={number} zone={zone} zonePos=1 cardId={card} player={player}]"


def beginning(mode="GT_UNDERGROUND_ARENA", seed=99, local=2):
    events = lines("CREATE_GAME", "GameEntity EntityID=1", f"tag=GAME_SEED value={seed}",
                   "Player EntityID=2 PlayerID=1", "Player EntityID=3 PlayerID=2")
    events += lines(f"GameType={mode}", stream="GameState.DebugPrintGame()")
    events += lines("id=1 ChoiceType=MULLIGAN", f"m_chosenEntities[0]={entity(41, local, 'EXAMPLE')}",
                    stream="GameState.SendChoices()")
    return events


def full(number, owner, card="", *, zone="DECK", creator=None):
    rows = [f"FULL_ENTITY - Creating ID={number} CardID={card}", f"tag=ZONE value={zone}",
            f"tag=CONTROLLER value={owner}", "tag=CARDTYPE value=SPELL"]
    if creator is not None:
        rows.append(f"tag=CREATOR value={creator}")
    return lines(*rows)


def play(number, owner, card="", *, zone="HAND", final_zone="PLAY", revealed=None, stream=None):
    reference = entity(number, owner, card, zone)
    start = f"BLOCK_START BlockType=PLAY Entity={reference} EffectCardId=ignored Target=0"
    events = [start]
    if revealed:
        events.extend((f"SHOW_ENTITY - Updating Entity={reference} CardID={revealed}", f"tag=CONTROLLER value={owner}",
                       f"tag=ZONE value={final_zone}"))
    events.extend((f"TAG_CHANGE Entity={reference} tag=ZONE value={final_zone}", "BLOCK_END"))
    return lines(*events, **({"stream":stream} if stream else {}))


PLAYING = lines("TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_READY", "TAG_CHANGE Entity=GameEntity tag=TURN value=7")


def position_fixture():
    start = beginning(local=2)
    start += lines("PlayerID=2, PlayerName=Local Pilot", stream="GameState.DebugPrintGame()")
    start += lines("TAG_CHANGE Entity=GameEntity tag=STEP value=BEGIN_MULLIGAN")

    def card(number, owner, code, card_type, zone, **tags):
        return lines(f"FULL_ENTITY - Creating ID={number} CardID={code}", f"tag=CONTROLLER value={owner}",
                     f"tag=ZONE value={zone}", f"tag=CARDTYPE value={card_type}",
                     *(f"tag={tag} value={value}" for tag, value in tags.items()))

    start += card(10, 2, "MY_MINION", "MINION", "PLAY", ATK=5, HEALTH=4, DAMAGE=2)
    start += card(11, 1, "TAUNT_CARD", "MINION", "PLAY", ATK=2, HEALTH=4, TAUNT=1, DIVINE_SHIELD=1)
    start += card(12, 1, "DORMANT_CARD", "MINION", "PLAY", ATK=8, HEALTH=8, DORMANT=1)
    start += card(13, 2, "HERO_05", "HERO", "PLAY", HEALTH=30, DAMAGE=14, ARMOR=3)
    start += card(14, 1, "HERO_01", "HERO", "PLAY", HEALTH=30, DAMAGE=13)
    start += card(15, 2, "HP_01", "HERO_POWER", "PLAY", COST=2)
    start += card(16, 1, "HIDDEN_RECORD", "SPELL", "HAND", COST=1)
    start += card(17, 2, "MY_SPELL", "SPELL", "HAND", COST=2)
    start += card(18, 2, "", "SPELL", "HAND")
    start += card(19, 2, "MY_LOCATION", "LOCATION", "PLAY", COST=2)
    start += lines("TAG_CHANGE Entity=3 tag=HERO_ENTITY value=13", "TAG_CHANGE Entity=2 tag=HERO_ENTITY value=14")
    start += lines("TAG_CHANGE Entity=GameEntity tag=TURN value=7", "TAG_CHANGE Entity=Local Pilot tag=CURRENT_PLAYER value=1",
                   "TAG_CHANGE Entity=Local Pilot tag=RESOURCES value=4", "TAG_CHANGE Entity=Local Pilot tag=RESOURCES_USED value=1",
                   "TAG_CHANGE Entity=Local Pilot tag=OVERLOAD_LOCKED value=1", "TAG_CHANGE Entity=Local Pilot tag=OVERLOAD_OWED value=2",
                   "TAG_CHANGE Entity=Local Pilot tag=TEMP_RESOURCES value=1", "TAG_CHANGE Entity=Local Pilot tag=TIMEOUT value=75",
                   "TAG_CHANGE Entity=Local Pilot tag=NUM_CARDS_PLAYED_THIS_TURN value=2",
                   "TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION").replace("21:59:07", "00:03:00")
    options = lines("id=11", "option 0 type=END_TURN mainEntity= error=INVALID",
                    f"option 1 type=POWER mainEntity={entity(10, 2, 'MY_MINION', 'PLAY')} error=NONE",
                    f"target 0 entity={entity(11, 1, 'TAUNT_CARD', 'PLAY')} error=NONE",
                    f"target 1 entity={entity(14, 1, 'HERO_01', 'PLAY')} error=REQ_TARGET_TAUNTER",
                    f"option 2 type=POWER mainEntity={entity(15, 2, 'HP_01', 'PLAY')} error=NONE",
                    f"option 3 type=POWER mainEntity={entity(17, 2, 'MY_SPELL')} error=REQ_TARGET_TO_PLAY",
                    f"option 4 type=POWER mainEntity={entity(17, 2, 'MY_SPELL')} error=NONE",
                    stream="GameState.DebugPrintOptions()")
    return start, options


def choice_packet(identifier, cards, *, owner=2, player="Local Pilot", kind="GENERAL",
                  source=("DISCOVER_SOURCE", 66), card_owner=None, task_list="100"):
    return lines(f"id={identifier} Player={player} TaskList={task_list} ChoiceType={kind} CountMin=1 CountMax=1",
                 f"Source={entity(source[1], owner, source[0], 'PLAY')}",
                 *(f"Entities[{index}]={entity(number, owner if card_owner is None else card_owner, display, zone)}"
                   for index, number, display, zone in cards), stream="GameState.DebugPrintEntityChoices()")


def choice_shown(identifier):
    return lines(f"id={identifier} BEGIN", stream="ChoiceCardMgr.WaitThenShowChoices()")


def choice_selected(identifier, number, owner, card_id, *, zone="SETASIDE", kind="GENERAL"):
    return lines(f"id={identifier} ChoiceType={kind}",
                 f"m_chosenEntities[0]={entity(number, owner, card_id, zone)}",
                 stream="GameState.SendChoices()")


def assemble_fixture():
    start, _ = position_fixture()
    source = ("BE_044", 66)
    cards = ((0, 51, "CS3_025", "SETASIDE"), (1, 52, "CS3_025", "SETASIDE"),
             (2, 53, "BE_701", "SETASIDE"), (3, 54, "BE_701", "SETASIDE"))
    start += lines("FULL_ENTITY - Creating ID=50 CardID=BE_734", "tag=CONTROLLER value=2",
                   "tag=CARDTYPE value=MINION", "tag=ZONE value=SETASIDE", "tag=CREATOR value=66",
                   "tag=COST value=4", "tag=ATK value=3", "tag=HEALTH value=2")
    for index, number, card, zone in cards:
        retained_half = "SECOND" if index % 2 == 0 else "FIRST"
        start += lines(f"FULL_ENTITY - Creating ID={number} CardID={card}", "tag=CONTROLLER value=2",
                       "tag=CARDTYPE value=MINION", f"tag=ZONE value={zone}", "tag=CREATOR value=66",
                       f"tag=CRAFTABLE_{retained_half}_HALF_DBID value=1")
    start += lines(f"TAG_CHANGE Entity={entity(source[1], 2, source[0], 'PLAY')} tag=ASSEMBLE_TARGET value=50")
    return start, cards, source


def rendered_mulligan(entity_id, owner, code, cost):
    reference = entity(entity_id, owner, zone="DECK")
    return lines(f"SHOW_ENTITY - Updating Entity={reference} CardID={code}", f"tag=COST value={cost}",
                 "tag=ZONE value=HAND", stream="PowerTaskList.DebugPrintPower()")


def mulligan_fixture():
    start = lines("CREATE_GAME", "GameEntity EntityID=1", "tag=GAME_SEED value=100",
                  "Player EntityID=2 PlayerID=1", "Player EntityID=3 PlayerID=2",
                  "TAG_CHANGE Entity=GameEntity tag=STEP value=BEGIN_MULLIGAN",
                  "TAG_CHANGE Entity=2 tag=FIRST_PLAYER value=1",
                  "TAG_CHANGE Entity=2 tag=MULLIGAN_STATE value=INPUT",
                  "TAG_CHANGE Entity=3 tag=MULLIGAN_STATE value=INPUT")
    start += lines("GameType=GT_ARENA", "PlayerID=1, PlayerName=First", "PlayerID=2, PlayerName=Second",
                   stream="GameState.DebugPrintGame()")
    for identifier, player, name, ids in ((1, 1, "First", (28, 12, 22)), (2, 2, "Second", (35, 36, 37, 38, 68))):
        start += lines(f"id={identifier} Player={name} TaskList=5 ChoiceType=MULLIGAN CountMin=0 CountMax={len(ids)}",
                       "Source=GameEntity", *(f"Entities[{index}]={entity(value, player, zone='HAND' if value == 68 else 'DECK')}"
                                              for index, value in enumerate(ids)),
                       stream="GameState.DebugPrintEntityChoices()")
    return start


class BattlePositionTests(unittest.TestCase):
    session = "Hearthstone_2026_12_07_21_13_38"

    def test_ranked_requires_an_explicit_supported_format_and_stays_out_of_arena_history(self):
        for raw, expected in (('FT_STANDARD', 'standard'), ('FT_WILD', 'wild')):
            start = beginning(mode='GT_RANKED') + lines(f'FormatType={raw}', stream='GameState.DebugPrintGame()') + PLAYING
            result = read_power_log(start, self.session)
            self.assertEqual((result.mode, result.format, result.game_type), ('ranked', expected, 'GT_RANKED'))
            model = make_battle_model(result, {})
            self.assertEqual((model['mode'], model['format']), ('ranked', expected))
            self.assertEqual(list(iter_power_matches(start.splitlines(keepends=True), self.session)), [])
        self.assertIsNone(read_power_log(beginning(mode='GT_RANKED') + PLAYING, self.session))
        unsupported = lines('FormatType=FT_TWIST', stream='GameState.DebugPrintGame()')
        self.assertIsNone(read_power_log(beginning(mode='GT_RANKED') + unsupported + PLAYING, self.session))
        self.assertIsNone(read_power_log(beginning(mode='GT_CASUAL') + PLAYING, self.session, arena_mode='arena'))
        self.assertEqual(read_power_log(beginning(mode='GT_TAVERNBRAWL') + PLAYING, self.session).mode, 'brawl')

    def test_ranked_keep_all_confirms_local_player_through_companion_reveal(self):
        start = mulligan_fixture().replace('GameType=GT_ARENA', 'GameType=GT_RANKED')
        start += lines('FormatType=FT_STANDARD', stream='GameState.DebugPrintGame()')
        start += full(28, 1) + full(70, 2) + full(71, 2, 'HIDDEN_OPPONENT_CARD', zone='HAND')
        sent = lines('id=1 ChoiceType=MULLIGAN', stream='GameState.SendChoices()')
        self.assertIsNone(read_power_log(start, self.session).local_player)
        self.assertEqual(read_power_log(start + sent, self.session).local_player, 1)
        start += lines(f'SHOW_ENTITY - Updating Entity={entity(28, 1, zone="DECK")} CardID=MY_CARD',
                       'tag=ZONE value=HAND')
        public_reveal = lines(f'SHOW_ENTITY - Updating Entity={entity(70, 2, zone="DECK")} CardID=COMPANION',
                              'tag=ZONE value=DECK')
        self.assertEqual(read_power_log(start + public_reveal, self.session).local_player, 1)
        playing = lines('TAG_CHANGE Entity=GameEntity tag=TURN value=1',
                        'TAG_CHANGE Entity=First tag=CURRENT_PLAYER value=1',
                        'TAG_CHANGE Entity=First tag=RESOURCES value=1',
                        'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION')
        playing += lines('id=1', 'option 0 type=END_TURN mainEntity= error=NONE',
                         f'option 1 type=POWER mainEntity={entity(28, 1, "MY_CARD")} error=NONE',
                         stream='GameState.DebugPrintOptions()')
        playing += lines('Finished native options burst', stream='GameState.DebugPrintPowerList()')
        for opening in (sent + public_reveal, public_reveal + sent):
            with self.subTest(revealed_before_submission=opening.startswith(public_reveal)):
                state = read_power_log(start + opening + playing, self.session)
                self.assertEqual((state.mode, state.local_player), ('ranked', 1))
                self.assertTrue(state.position['decision_ready'])
                self.assertEqual([row['card_id'] for row in state.position['own_hand']], ['MY_CARD'])
                self.assertNotIn('HIDDEN_OPPONENT_CARD', json.dumps(state.position))

    def test_duos_brawl_uses_only_two_declared_active_seats(self):
        start = beginning(mode='GT_HEARTHSTONE_DUOS_RANDOMS').replace('Player EntityID=2 PlayerID=1', 'Player EntityID=2 PlayerID=4')
        start += lines('PlayerID=2, PlayerName=Local', 'PlayerID=4, PlayerName=Opponent', 'FormatType=FT_WILD',
                       stream='GameState.DebugPrintGame()')
        start += PLAYING + lines('TAG_CHANGE Entity=Local tag=CURRENT_PLAYER value=1',
                                 'TAG_CHANGE Entity=Local tag=RESOURCES value=4',
                                 'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION')
        start += full(80, 2, 'OWN_HAND', zone='HAND') + full(81, 4, 'OPPONENT_HIDDEN', zone='HAND')
        start += full(82, 1, 'PARTNER_HIDDEN', zone='HAND') + full(83, 3, 'OPPONENT_PARTNER_HIDDEN', zone='HAND')
        start += full(84, 2, 'OWN_DRAW', zone='HAND') + lines(
            f'TAG_CHANGE Entity={entity(84, 2, "OWN_DRAW")} tag=ZONE value=GRAVEYARD')
        start += play(70, 2, 'OWN_PLAY') + play(71, 4, 'OPPONENT_PUBLIC')
        start += play(72, 1, 'PARTNER_PUBLIC') + play(73, 3, 'OPPONENT_PARTNER_PUBLIC')
        start += lines('id=10', 'option 0 type=END_TURN mainEntity= error=INVALID',
                       f'option 1 type=POWER mainEntity={entity(80, 2, "OWN_HAND")} error=NONE',
                       stream='GameState.DebugPrintOptions()') + 'D next line\n'
        scene = 'D 21:59:08.100 LoadingScreen.OnSceneLoaded() - prevMode=TAVERN_BRAWL currMode=GAMEPLAY\n'
        self.assertIsNone(read_power_log(start, self.session))
        self.assertIsNone(read_power_log(start, self.session, loading_contents=scene.replace('TAVERN_BRAWL', 'HUB')))
        self.assertIsNone(read_power_log(start, self.session, loading_contents=scene.replace('21:59:08', '21:30:08')))
        old_scene = scene.replace('21:59:08', '21:59:05') + scene.replace('21:59:08', '21:59:06').replace(
            'prevMode=TAVERN_BRAWL currMode=GAMEPLAY', 'prevMode=GAMEPLAY currMode=HUB')
        self.assertIsNone(read_power_log(start, self.session, loading_contents=old_scene))
        result = read_power_log(start, self.session, loading_contents=scene)
        self.assertEqual((result.mode, result.format, result.local_player), ('brawl', 'wild', 2))
        position = result.position
        self.assertTrue(position['decision_ready'])
        self.assertEqual([row['card_id'] for row in position['own_hand']], ['OWN_HAND'])
        self.assertEqual(position['opponent_hand_count'], 1)
        self.assertEqual(result.local_cards, ('OWN_PLAY',))
        self.assertEqual(result.opponent_cards, ('OPPONENT_PUBLIC',))
        self.assertNotIn('HIDDEN', json.dumps(position))
        model = make_battle_model(result, {})
        self.assertEqual(model['own_hand_count'], 1)
        self.assertEqual([row['id'] for row in model['own_hand']], ['OWN_HAND'])
        self.assertCountEqual([row['id'] for row in model['own_seen']], ['OWN_HAND', 'OWN_DRAW', 'OWN_PLAY'])
        partner = lines('id=11', 'option 0 type=END_TURN mainEntity= error=INVALID',
                        f'option 1 type=POWER mainEntity={entity(82, 1, "PARTNER_HIDDEN")} error=NONE',
                        stream='GameState.DebugPrintOptions()') + 'D next line\n'
        next_position = read_power_log(start + partner, self.session, loading_contents=scene).position
        self.assertFalse(next_position['decision_ready'])
        self.assertIsNone(next_position['own_turn'])
        self.assertNotIn('PARTNER', json.dumps(model))

    def test_live_brawl_appears_on_scene_evidence_and_clears_without_power_writes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'Logs' / self.session
            folder.mkdir(parents=True)
            power = folder / 'Power.log'
            screen = folder / 'LoadingScreen.log'
            power.write_text(beginning(mode='GT_HEARTHSTONE_DUOS_RANDOMS') + PLAYING, encoding='utf-8')
            reader = ArenaBattleReader(root)
            self.assertIsNone(reader.current())
            entry = 'D 21:59:08.100 LoadingScreen.OnSceneLoaded() - prevMode=TAVERN_BRAWL currMode=GAMEPLAY'
            screen.write_text(entry, encoding='utf-8')
            self.assertIsNone(reader.current())
            screen.write_text(entry + '\n', encoding='utf-8')
            self.assertEqual(reader.current().mode, 'brawl')
            exit = 'D 22:00:08.100 LoadingScreen.OnSceneLoaded() - prevMode=GAMEPLAY currMode=TAVERN_BRAWL'
            screen.write_text(entry + '\n' + exit + '\n', encoding='utf-8')
            self.assertIsNone(reader.current())


    def test_delayed_fissure_requires_public_power_and_expires_on_casters_next_action(self):
        start, options = position_fixture()
        opponent = lines('TAG_CHANGE Entity=2 tag=CURRENT_PLAYER value=1')
        local_action = lines('TAG_CHANGE Entity=GameEntity tag=TURN value=8',
                             'TAG_CHANGE Entity=3 tag=CURRENT_PLAYER value=1',
                             'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION')
        first = entity(90, 1, 'DEEP_013', 'HAND')
        copy = entity(91, 1, 'DEEP_013', 'PLAY')
        power = f'BLOCK_START BlockType=POWER Entity={first} EffectIndex=0 Target=0'
        echo = f'BLOCK_START BlockType=POWER Entity={copy} EffectIndex=0 Target=0'
        direct_play = f'BLOCK_START BlockType=PLAY Entity={first} EffectIndex=0 Target=0'
        header = start + opponent
        preview = lines(power, 'BLOCK_END', stream='PowerTaskList.DebugPrintPower()')
        for incomplete in (lines(power), lines(direct_play, 'BLOCK_END'), preview, full(90, 1, 'DEEP_013', zone='HAND')):
            self.assertFalse(read_power_log(header + incomplete, self.session).position['pending_aoe'])
        hidden = entity(90, 1)
        hidden_effect = f'BLOCK_START BlockType=POWER Entity={hidden} EffectIndex=0 Target=0'
        hidden_block = lines(hidden_effect, 'BLOCK_END')
        self.assertFalse(read_power_log(header + full(90, 1, 'DEEP_013', zone='HAND') + hidden_block,
                                        self.session).position['pending_aoe'])
        revealed = lines(f'SHOW_ENTITY - Updating Entity={hidden} CardID=DEEP_013', 'tag=CONTROLLER value=1',
                         'tag=CARDTYPE value=SPELL', 'tag=ZONE value=PLAY')
        casts = lines(direct_play) + revealed + hidden_block + lines('BLOCK_END', echo, 'BLOCK_END')
        pending = read_power_log(header + casts + local_action + options, self.session).position
        self.assertTrue(pending['own_turn'])
        self.assertEqual(pending['pending_aoe'], ({'card_id': 'DEEP_013', 'caster': 'opponent',
                                                   'base_damage': 2, 'source_turn': 7},) * 2)
        next_start = lines('TAG_CHANGE Entity=GameEntity tag=TURN value=9',
                           'TAG_CHANGE Entity=2 tag=CURRENT_PLAYER value=1',
                           'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_START_TRIGGERS')
        effect_token = entity(101, 1, 'DEEP_013t', 'SETASIDE')
        resolved = lines(f'BLOCK_START BlockType=TRIGGER Entity={effect_token} EffectIndex=0 Target=0', 'BLOCK_END',
                         'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION')
        self.assertTrue(read_power_log(header + casts + local_action + next_start, self.session).position['pending_aoe'])
        self.assertFalse(read_power_log(header + casts + local_action + next_start + resolved,
                                        self.session).position['pending_aoe'])
        self.assertFalse(read_power_log(header + casts + next_start + resolved,
                                        self.session).position['pending_aoe'])

    def test_only_unspent_friendly_corpses_are_available_for_damage(self):
        start, options = position_fixture()
        earned = lines('TAG_CHANGE Entity=Local Pilot tag=CORPSES value=11')
        other = lines('TAG_CHANGE Entity=2 tag=CORPSES_SPENT_THIS_GAME value=10')
        spent = lines('TAG_CHANGE Entity=Local Pilot tag=CORPSES_SPENT_THIS_GAME value=8')
        suffix = options + "D next line\n"
        for extra, expected in ((other, 11), (other + spent, 3)):
            p = read_power_log(start + earned + extra + suffix, self.session).position
            self.assertEqual(p['own_corpses'], expected)
        partial = start.replace('tag=STEP value=BEGIN_MULLIGAN', 'tag=STEP value=BEGIN_FIRST')
        self.assertIsNone(read_power_log(partial + earned + suffix, self.session).position['own_corpses'])

    def test_excavate_tags_track_only_the_local_player_and_keep_zero_based_tiers(self):
        start, options = position_fixture()
        suffix = options + "D next line\n"
        opponent = lines('TAG_CHANGE Entity=2 tag=CURRENT_EXCAVATE_TIER value=2')
        cap = lines('TAG_CHANGE Entity=Local Pilot tag=MAX_EXCAVATE_TIER value=3')
        planned = read_power_log(start + opponent + cap + suffix, self.session).position
        self.assertEqual((planned['own_excavate_tier'], planned['own_excavate_max_tier']), (0, 3))
        tier = lines('TAG_CHANGE Entity=Local Pilot tag=CURRENT_EXCAVATE_TIER value=2')
        advanced = read_power_log(start + opponent + cap + tier + suffix, self.session).position
        self.assertEqual((advanced['own_excavate_tier'], advanced['own_excavate_max_tier']), (2, 3))
        reset = lines('TAG_CHANGE Entity=Local Pilot tag=CURRENT_EXCAVATE_TIER value=0')
        wrapped = read_power_log(start + cap + tier + reset + suffix, self.session).position
        self.assertEqual(wrapped['own_excavate_tier'], 0)
        partial = start.replace('tag=STEP value=BEGIN_MULLIGAN', 'tag=STEP value=BEGIN_FIRST')
        missing = read_power_log(partial + cap + suffix, self.session).position
        self.assertIsNone(missing['own_excavate_tier'])

    def test_dark_gift_discover_links_only_visible_same_source_local_candidates(self):
        start, _ = position_fixture()
        source = ('EDR_102t', 66)
        rows = ((81, 'TTN_715', 4, 4, 5, 84, 'EDR_100t5'),
                (82, 'TRL_526', 5, 3, 6, 85, 'EDR_100t6'),
                (83, 'ONY_004', 10, 8, 8, 86, 'EDR_100t2'))
        for card_entity, card_id, cost, attack, health, gift_entity, gift_id in rows:
            start += lines(f'FULL_ENTITY - Creating ID={card_entity} CardID={card_id}', 'tag=CONTROLLER value=2',
                           'tag=CARDTYPE value=MINION', 'tag=ZONE value=SETASIDE', 'tag=CREATOR value=66',
                           f'tag=COST value={cost}', f'tag=ATK value={attack}', f'tag=HEALTH value={health}',
                           f'FULL_ENTITY - Creating ID={gift_entity} CardID={gift_id}', 'tag=CONTROLLER value=2',
                           'tag=CARDTYPE value=SPELL', 'tag=ZONE value=SETASIDE', 'tag=CREATOR value=66',
                           'tag=IS_NIGHTMARE_BONUS value=1',
                           f'TAG_CHANGE Entity={card_entity} tag=DARK_GIFT_ENTITY value={gift_entity}')
        packet = choice_packet(12, [(index, row[0], row[1], 'SETASIDE') for index, row in enumerate(rows)], source=source)
        self.assertIsNone(read_power_log(start + packet, self.session).position['choice'])
        shown = packet + choice_shown(12)
        choices = read_power_log(start + shown, self.session).position['choice']['options']
        for option, (entity_id, card_id, cost, attack, health, _, gift_id) in zip(choices, rows):
            self.assertEqual(option, {'entity_id': entity_id, 'card_id': card_id, 'cost': cost,
                                      'attack': attack, 'health': health, 'gift_card_id': gift_id})
        faulty = lines('TAG_CHANGE Entity=84 tag=CONTROLLER value=1', 'TAG_CHANGE Entity=85 tag=CREATOR value=99',
                       'TAG_CHANGE Entity=86 tag=IS_NIGHTMARE_BONUS value=0')
        choices = read_power_log(start + faulty + shown, self.session).position['choice']['options']
        self.assertTrue(all('gift_card_id' not in option for option in choices))

    def test_mulligan_waits_for_visible_cards_then_stops_after_submission_without_replacements(self):
        start = mulligan_fixture() + rendered_mulligan(35, 2, "OPPONENT_PRIVATE", 2)
        partial = start + rendered_mulligan(28, 1, "FIRST", 2) + rendered_mulligan(12, 1, "EXPENSIVE", 4)
        self.assertIsNone(read_power_log(partial, self.session).position)
        source = partial + rendered_mulligan(22, 1, "THIRD", 2)
        state = read_power_log(source, self.session)
        self.assertEqual(state.local_player, 1)
        self.assertEqual(state.phase, "mulligan")
        choice = state.position["mulligan"]
        self.assertEqual([(row["card_id"], row["cost"]) for row in choice["options"]],
                         [("FIRST", 2), ("EXPENSIVE", 4), ("THIRD", 2)])
        self.assertFalse(choice["coin"])
        self.assertTrue(choice["going_first"])
        self.assertNotIn("OPPONENT_PRIVATE", json.dumps(state.position))
        sent = lines("id=1 ChoiceType=MULLIGAN", stream="GameState.SendChoices()")
        self.assertIsNone(read_power_log(source + sent, self.session).position)
        # A duplicate prompt after the local confirmation cannot reopen the overlay.
        repeated = ''.join(line for line in source.splitlines(keepends=True)
                           if 'DebugPrintEntityChoices()' in line or 'PowerTaskList.DebugPrintPower()' in line)
        self.assertIsNone(read_power_log(source + sent + repeated, self.session).position)
        launched = read_power_log(source + sent, self.session)
        self.assertIsNone(launched.mulligan_record)
        accepted = lines("id=1 Player=First EntitiesCount=0", stream="GameState.DebugPrintEntitiesChosen()")
        record = read_power_log(source + sent + accepted, self.session).mulligan_record
        self.assertEqual(record['offered'], ('FIRST', 'EXPENSIVE', 'THIRD'))
        self.assertEqual(record['replaced'], ())
        self.assertEqual(record['mode'], 'arena')
        self.assertTrue(record['going_first'])
        withdrawn = lines("TAG_CHANGE Entity=2 tag=MULLIGAN_STATE value=WAITING")
        self.assertIsNone(read_power_log(source + withdrawn, self.session).position)

    def test_second_mulligan_reports_coin_but_excludes_it_from_the_four_options(self):
        source = mulligan_fixture() + rendered_mulligan(35, 2, "ONE", 1) + rendered_mulligan(36, 2, "TWO", 2)
        source += rendered_mulligan(37, 2, "TWO", 2) + rendered_mulligan(38, 2, "FOUR", 4)
        visible_coin = rendered_mulligan(68, 2, "TTN_COIN2", 0)
        state = read_power_log(source + visible_coin, self.session)
        self.assertEqual(state.local_player, 2)
        choice = state.position["mulligan"]
        self.assertTrue(choice["coin"])
        self.assertFalse(choice["going_first"])
        self.assertEqual([row["entity_id"] for row in choice["options"]], [35, 36, 37, 38])
        self.assertIsNone(read_power_log(source + rendered_mulligan(68, 2, "UNVERIFIED_FIFTH", 3), self.session).position)

        chosen = choice_selected(2, 37, 2, 'TWO', zone='HAND', kind='MULLIGAN')
        partial = lines('id=2 Player=Second EntitiesCount=1', stream='GameState.DebugPrintEntitiesChosen()')
        matching = lines(f'Entities[0]={entity(37, 2, "TWO")}', stream='GameState.DebugPrintEntitiesChosen()')
        different_copy = lines(f'Entities[0]={entity(36, 2, "TWO")}', stream='GameState.DebugPrintEntitiesChosen()')
        stream = source + visible_coin + chosen + partial
        self.assertIsNone(read_power_log(stream, self.session).mulligan_record)
        self.assertIsNone(read_power_log(stream + different_copy, self.session).mulligan_record)
        record = read_power_log(stream + matching, self.session).mulligan_record
        self.assertEqual(record['offered'], ('ONE', 'TWO', 'TWO', 'FOUR'))
        self.assertEqual(record['replaced'], ('TWO',))
        self.assertFalse(record['going_first'])

    def test_restoration_uses_positive_owned_game_counter_and_secret_stays_hidden(self):
        start, options = position_fixture()
        hidden = full(66, 1, 'PRIVATE_SECRET', zone='SECRET')
        healing = lines('TAG_CHANGE Entity=Local Pilot tag=AMOUNT_HEALED_THIS_GAME value=3')
        original = read_power_log(start + hidden + options + "D next line\n", self.session).position
        self.assertFalse(original['healed_this_turn'])
        self.assertEqual(original['opponent_secret_count'], 1)
        self.assertNotIn('PRIVATE_SECRET', json.dumps(original))
        recent = read_power_log(start + hidden + healing + options + "D next line\n", self.session).position
        self.assertTrue(recent['healed_this_turn'])
        pre_action = lines('TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_START_TRIGGERS') + healing
        pre_action += lines('TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION')
        early = read_power_log(start + hidden + pre_action + options + "D next line\n", self.session).position
        self.assertTrue(early['healed_this_turn'])
        next_turn = lines('TAG_CHANGE Entity=GameEntity tag=TURN value=8',
                          'TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION')
        later = read_power_log(start + healing + next_turn + healing + options + "D next line\n", self.session).position
        self.assertFalse(later['healed_this_turn'])

    def test_equipped_weapon_reports_durability_and_hero_attack_budget(self):
        start, _ = position_fixture()
        start += lines("FULL_ENTITY - Creating ID=20 CardID=MY_WEAPON", "tag=CONTROLLER value=2",
                       "tag=ZONE value=PLAY", "tag=CARDTYPE value=WEAPON", "tag=ATK value=2", "tag=HEALTH value=8",
                       "tag=DAMAGE value=2", "tag=WINDFURY value=1",
                       f"TAG_CHANGE Entity={entity(13, 2, 'HERO_05', 'PLAY')} tag=ATK value=5",
                       f"TAG_CHANGE Entity={entity(13, 2, 'HERO_05', 'PLAY')} tag=NUM_ATTACKS_THIS_TURN value=1")
        options = lines("id=12", "option 0 type=END_TURN mainEntity= error=INVALID",
                        f"option 1 type=POWER mainEntity={entity(13, 2, 'HERO_05', 'PLAY')} error=NONE",
                        stream="GameState.DebugPrintOptions()") + "D next line\n"
        position = read_power_log(start + options, self.session).position
        weapon, hero = position["own_weapon"], position["own_hero"]
        self.assertEqual((weapon["card_id"], weapon["attack"], weapon["durability"], weapon["windfury"]),
                         ("MY_WEAPON", 2, 6, True))
        self.assertEqual((hero["attack"], hero["attacks_used"], hero["attack_permitted"]), (5, 1, True))
        frozen = lines(f"TAG_CHANGE Entity={entity(13, 2, 'HERO_05', 'PLAY')} tag=FROZEN value=1")
        self.assertFalse(read_power_log(start + frozen + options, self.session).position["own_hero"]["attack_permitted"])

    def test_live_position_uses_exact_log_combat_and_opaque_opponent_hand(self):
        start, options = position_fixture()
        position = read_power_log(start + options + "D next line\n", self.session).position
        self.assertTrue(position["decision_ready"])
        self.assertTrue(position["own_turn"])
        self.assertEqual(position["turn_started_at"], datetime(2026, 12, 8, 0, 3, 0, 838449).timestamp())
        self.assertEqual(position["turn_timeout"], 75)
        self.assertEqual((position["mana"], position["max_mana"], position["next_mana"]), (3, 4, 3))
        self.assertEqual(position["active_mana"], 3)
        self.assertIsNone(position["opponent_max_mana"])
        self.assertEqual(position["cards_played_this_turn"], 2)
        self.assertEqual((position["own_hand_count"], position["opponent_hand_count"]), (2, 1))
        self.assertIsNone(position["own_deck_count"])
        self.assertEqual((position["own_board_attack"], position["opponent_board_attack"]), (5, 2))
        self.assertEqual(position["own_board_slots"], 2)
        self.assertTrue(position["hero_power"]["ready"])
        self.assertEqual((position["own_hero"]["health"], position["own_hero"]["armor"]), (16, 3))
        own = position["own_board"][0]
        self.assertEqual((own["attack"], own["health"], own["legal_targets"]), (5, 2, (11,)))
        self.assertTrue(own["can_attack"])
        self.assertTrue(position["opponent_board"][0]["divine_shield"])
        self.assertTrue(position["opponent_board"][0]["taunt"])
        self.assertFalse(position["own_hand"][0]["legal"])
        self.assertNotIn("HIDDEN_RECORD", json.dumps(position))

    def test_slot_tags_override_stale_option_positions_and_include_dormant_and_location_slots(self):
        start, options = position_fixture()
        start += full(33, 2, "MY_SPELL", zone="HAND")
        start += lines("TAG_CHANGE Entity=17 tag=ZONE_POSITION value=2",
                       "TAG_CHANGE Entity=33 tag=ZONE_POSITION value=1",
                       "TAG_CHANGE Entity=10 tag=ZONE_POSITION value=2",
                       "TAG_CHANGE Entity=19 tag=ZONE_POSITION value=1",
                       "TAG_CHANGE Entity=11 tag=ZONE_POSITION value=2",
                       "TAG_CHANGE Entity=12 tag=ZONE_POSITION value=1",
                       "CHANGE_ENTITY - Updating Entity=19 CardID=NEW_LOCATION")
        position = read_power_log(start + options + "D next line\n", self.session).position
        self.assertEqual({row["entity_id"]: row["zone_position"] for row in position["own_hand"]},
                         {17: 2, 33: 1})
        self.assertEqual(position["own_board"][0]["zone_position"], 2)
        self.assertEqual(position["own_locations"][0]["zone_position"], 1)
        self.assertEqual(position["own_board_slots"], 2)
        self.assertEqual({row["entity_id"]: row["zone_position"] for row in position["opponent_board"]},
                         {11: 2, 12: 1})
        self.assertEqual(position["opponent_board_slots"], 2)

    def test_slot_is_unknown_until_tagged_and_resets_on_move_or_control_change(self):
        start, options = position_fixture()

        def snapshot(data):
            return read_power_log(data + options + "D next line\n", self.session).position

        self.assertIsNone(snapshot(start)["own_hand"][0]["zone_position"])
        tagged = start + lines("TAG_CHANGE Entity=17 tag=ZONE_POSITION value=2",
                               "TAG_CHANGE Entity=10 tag=ZONE_POSITION value=1")
        for action in ("ZONE_POSITION value=0", "ZONE_POSITION value=-1", "ZONE value=DECK"):
            with self.subTest(action=action):
                transition = lines("TAG_CHANGE Entity=17 tag=" + action, "TAG_CHANGE Entity=17 tag=ZONE value=HAND")
                self.assertIsNone(snapshot(tagged + transition)["own_hand"][0]["zone_position"])
        switched = snapshot(tagged + lines("TAG_CHANGE Entity=10 tag=CONTROLLER value=1"))
        stolen = next(row for row in switched["opponent_board"] if row["entity_id"] == 10)
        self.assertIsNone(stolen["zone_position"])
        moved = tagged + options + lines("TAG_CHANGE Entity=17 tag=ZONE_POSITION value=1")
        self.assertFalse(read_power_log(moved, self.session).position["decision_ready"])
        self.assertEqual(snapshot(moved)["own_hand"][0]["zone_position"], 1)

    def test_location_keeps_slot_across_forms_but_not_old_targets_or_activation_state(self):
        log, _ = position_fixture()
        log += lines("TAG_CHANGE Entity=19 tag=ZONE value=HAND",
                     "TAG_CHANGE Entity=19 tag=ZONE_POSITION value=2",
                     "CHANGE_ENTITY - Updating Entity=19 CardID=TIME_044",
                     "tag=CARDTYPE value=LOCATION", "tag=COST value=2", "tag=HEALTH value=3")

        def options(card, *targets, zone="PLAY", error="NONE"):
            source = entity(19, 2, card, zone)
            return lines("id=42", "option 0 type=END_TURN mainEntity= error=INVALID",
                         f"option 1 type=POWER mainEntity={source} error={error}",
                         *(f"target {i} entity={target} error=NONE" for i, target in enumerate(targets)),
                         stream="GameState.DebugPrintOptions()") + "D next line\n"

        def position():
            return read_power_log(log, self.session).position

        log += options("TIME_044", zone="HAND")
        held = next(c for c in position()["own_hand"] if c["entity_id"] == 19)
        self.assertEqual((held["zone_position"], held["durability"], held["max_durability"]), (2, 3, 3))
        log += lines("TAG_CHANGE Entity=19 tag=ZONE_POSITION value=0",
                     "TAG_CHANGE Entity=19 tag=ZONE value=PLAY",
                     "TAG_CHANGE Entity=19 tag=ZONE_POSITION value=1",
                     "TAG_CHANGE Entity=10 tag=ZONE_POSITION value=2")
        ally = entity(10, 2, "MY_MINION", "PLAY")
        enemy = entity(11, 1, "TAUNT_CARD", "PLAY")
        log += options("TIME_044", ally)
        first = position()["own_locations"][0]
        self.assertEqual((first["durability"], first["ready"], first["legal_targets"]), (3, True, (10,)))
        for spent, card in enumerate(("TIME_044t1", "TIME_044t2"), start=1):
            log += lines(f"CHANGE_ENTITY - Updating Entity=19 CardID={card}")
            # Incremental reads may stop before the replacement's tags arrive.
            pending = position()
            self.assertFalse(pending["decision_ready"])
            self.assertNotIn("legal_targets", pending["own_locations"][0])
            log += lines("tag=CARDTYPE value=LOCATION", "tag=HEALTH value=3",
                         "tag=LOCATION_ACTION_COOLDOWN value=1", f"tag=DAMAGE value={spent}",
                         "tag=EXHAUSTED value=1")
            log += options(card, error="REQ_NOT_EXHAUSTED_LOCATION")
            used = position()["own_locations"][0]
            self.assertEqual((used["card_id"], used["zone_position"], used["max_durability"],
                              used["durability"], used["location_cooldown"]), (card, 1, 3, 3 - spent, 1))
            log += lines("TAG_CHANGE Entity=19 tag=LOCATION_ACTION_COOLDOWN value=0")
            log += options(card, error="REQ_NOT_EXHAUSTED_LOCATION")
            cooling = position()["own_locations"][0]
            self.assertEqual((cooling["location_cooldown"], cooling["exhausted"], cooling["ready"]), (0, True, False))
            log += lines("TAG_CHANGE Entity=19 tag=EXHAUSTED value=0")
            self.assertFalse(position()["decision_ready"])
            log += options(card, enemy, ally)
            active = position()["own_locations"][0]
            self.assertEqual((active["zone_position"], active["ready"], active["legal_targets"]), (1, True, (11, 10)))
        log += lines("TAG_CHANGE Entity=19 tag=DAMAGE value=3")
        self.assertEqual(position()["own_locations"][0]["durability"], 0)
        log += lines("TAG_CHANGE Entity=19 tag=ZONE_POSITION value=0",
                     "TAG_CHANGE Entity=19 tag=ZONE value=GRAVEYARD",
                     "TAG_CHANGE Entity=10 tag=ZONE_POSITION value=1")
        final = position()
        self.assertEqual((final["own_locations"], final["own_board_slots"], final["own_board"][0]["zone_position"]),
                         ([], 1, 1))

    def test_location_can_target_a_hand_entity_even_when_that_card_cannot_be_played(self):
        start, _ = position_fixture()
        start += lines("TAG_CHANGE Entity=19 tag=DURABILITY value=3",
                       "TAG_CHANGE Entity=19 tag=DAMAGE value=1", "TAG_CHANGE Entity=17 tag=ZONE_POSITION value=2")
        held = entity(17, 2, "MY_SPELL")
        source = entity(19, 2, "MY_LOCATION", "PLAY")
        log = start + lines("id=11", "option 0 type=END_TURN mainEntity= error=INVALID",
                            f"option 1 type=POWER mainEntity={source} error=NONE",
                            f"target 0 entity={held} error=NONE",
                            f"target 1 entity={entity(16, 1)} error=REQ_FRIENDLY_TARGET",
                            f"option 2 type=POWER mainEntity={held} error=REQ_ENOUGH_MANA",
                            stream="GameState.DebugPrintOptions()") + "D next line\n"
        pos = read_power_log(log, self.session).position
        location = pos["own_locations"][0]
        self.assertEqual((location["durability"], location["ready"], location["legal_targets"]), (2, True, (17,)))
        self.assertEqual((pos["own_hand"][0]["zone_position"], pos["own_hand"][0]["legal"]), (2, False))

    def test_location_slots_and_activation_options_are_separate_from_minion_combat(self):
        start, _ = position_fixture()
        own = entity(19, 2, 'MY_LOCATION', 'PLAY')
        foe = entity(26, 1, 'ENEMY_LOCATION', 'PLAY')
        start += lines(f'TAG_CHANGE Entity={own} tag=HEALTH value=5',
                       f'TAG_CHANGE Entity={own} tag=DAMAGE value=1',
                       'FULL_ENTITY - Creating ID=26 CardID=ENEMY_LOCATION', 'tag=CONTROLLER value=1',
                       'tag=CARDTYPE value=LOCATION', 'tag=ZONE value=PLAY', 'tag=HEALTH value=2',
                       'tag=EXHAUSTED value=1', 'tag=LOCATION_ACTION_COOLDOWN value=1')

        def options(error, *targets):
            return lines('id=11', 'option 0 type=END_TURN mainEntity= error=INVALID',
                         f'option 1 type=POWER mainEntity={own} error={error}', *targets,
                         stream='GameState.DebugPrintOptions()') + 'D next line\n'

        target = f'target 0 entity={entity(11, 1, "TAUNT_CARD", "PLAY")} error=NONE'
        rejected = f'target 1 entity={entity(14, 1, "HERO_01", "PLAY")} error=REQ_MINION_TARGET'
        before = read_power_log(start + options('NONE', target, rejected), self.session).position
        self.assertEqual((before['own_board_slots'], before['opponent_board_slots']), (2, 3))
        self.assertEqual((before['own_board_attack'], before['opponent_board_attack']), (5, 2))
        self.assertEqual(before['own_locations'], [{
            'entity_id': 19, 'card_id': 'MY_LOCATION', 'card_type': 'LOCATION', 'zone_position': None, 'durability': 4,
            'max_durability': 5, 'ready': True, 'legal': True, 'exhausted': False,
            'location_cooldown': None, 'play_error': 'NONE', 'legal_targets': (11,),
        }])
        self.assertEqual(before['enemy_locations'], [{
            'entity_id': 26, 'card_id': 'ENEMY_LOCATION', 'card_type': 'LOCATION', 'zone_position': None, 'durability': 2,
            'max_durability': 2, 'ready': None, 'legal': None, 'exhausted': True, 'location_cooldown': 1,
        }])
        used = lines(f'TAG_CHANGE Entity={own} tag=LOCATION_ACTION_COOLDOWN value=1',
                     f'TAG_CHANGE Entity={own} tag=EXHAUSTED value=1', f'TAG_CHANGE Entity={own} tag=DAMAGE value=2')
        afterward = read_power_log(start + used + options('REQ_NOT_EXHAUSTED_LOCATION'), self.session).position
        row = afterward['own_locations'][0]
        self.assertEqual((row['durability'], row['location_cooldown'], row['exhausted'], row['ready']), (3, 1, True, False))
        reopens = lines(f'TAG_CHANGE Entity={own} tag=LOCATION_ACTION_COOLDOWN value=0',
                        f'TAG_CHANGE Entity={own} tag=EXHAUSTED value=0')
        unsynced = read_power_log(start + used + options('REQ_NOT_EXHAUSTED_LOCATION') + reopens, self.session).position
        self.assertFalse(unsynced['decision_ready'])
        self.assertIsNone(unsynced['own_locations'][0]['ready'])
        synced = read_power_log(start + used + reopens + options('NONE'), self.session).position
        self.assertTrue(synced['own_locations'][0]['ready'])
        destroyed = lines(f'TAG_CHANGE Entity={foe} tag=ZONE value=GRAVEYARD')
        after_death = read_power_log(start + destroyed + options('NONE'), self.session).position
        self.assertEqual(after_death['enemy_locations'], [])
        self.assertEqual(after_death['opponent_board_slots'], 2)

    def test_live_reader_publishes_quiet_options_and_never_mutates_old_position(self):
        start, options = position_fixture()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "Logs" / self.session
            session.mkdir(parents=True)
            log = session / "Power.log"
            log.write_bytes((start + options).encode())
            reader = ArenaBattleReader(root)
            self.assertFalse(reader.current().position["decision_ready"])
            old = reader.current().position
            self.assertTrue(old["decision_ready"])
            with log.open("ab") as stream:
                choice = lines("id=3 Player=Local Pilot TaskList=1 ChoiceType=GENERAL CountMin=1 CountMax=1",
                               stream="GameState.DebugPrintEntityChoices()")
                stream.write((choice + options + "D next line\n").encode())
            self.assertFalse(reader.current().position["decision_ready"])
            with log.open("ab") as stream:
                confirm = lines("id=3 ChoiceType=GENERAL", stream="GameState.SendChoices()")
                damage = lines(f"TAG_CHANGE Entity={entity(10, 2, 'MY_MINION', 'PLAY')} tag=DAMAGE value=3")
                stream.write((confirm + damage + options + "D next line\n").encode())
            current = reader.current().position
            self.assertTrue(current["decision_ready"])
            self.assertEqual(current["own_board"][0]["health"], 1)
            self.assertEqual(old["own_board"][0]["health"], 2)
            outbound = lines("selectedOption=1 selectedSubOption=-1", stream="GameState.SendOption()")
            with log.open("ab") as stream:
                stream.write(outbound.encode())
            self.assertFalse(reader.current().position["decision_ready"])

    def test_suppress_advice_during_opponent_turn_and_after_game_over(self):
        start, options = position_fixture()
        transition = lines("TAG_CHANGE Entity=Local Pilot tag=CURRENT_PLAYER value=0", "TAG_CHANGE Entity=GameEntity tag=TURN value=8",
                           "TAG_CHANGE Entity=2 tag=RESOURCES value=5", "TAG_CHANGE Entity=2 tag=RESOURCES_USED value=2",
                           "TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION")
        opponent = read_power_log(start + options + transition, self.session).position
        self.assertFalse(opponent["own_turn"])
        self.assertFalse(opponent["decision_ready"])
        self.assertIsNone(opponent["own_board"][0]["can_attack"])
        self.assertIsNone(opponent["mana"])
        self.assertEqual((opponent["active_mana"], opponent["opponent_max_mana"]), (3, 5))
        final = lines("TAG_CHANGE Entity=GameEntity tag=STEP value=FINAL_GAMEOVER")
        self.assertIsNone(read_power_log(start + options + transition + final, self.session).position)

    def test_discover_requires_client_display_and_returns_ordered_runtime_costs(self):
        start, options = position_fixture()
        costs = lines("FULL_ENTITY - Creating ID=53 CardID=THIRD", "tag=ZONE value=SETASIDE", "tag=COST value=0")
        offer = choice_packet(4, ((2, 53, "THIRD", "SETASIDE"), (0, 51, "FIRST", "SETASIDE"),
                                  (1, 52, "SECOND", "SETASIDE")))
        log = start + options + costs + offer
        waiting = read_power_log(log, self.session).position
        self.assertFalse(waiting["decision_ready"])
        self.assertIsNone(waiting["choice"])
        visible = read_power_log(log + choice_shown(4), self.session).position
        self.assertEqual(visible["choice"], {
            "kind": "discover", "id": 4, "source_card_id": "DISCOVER_SOURCE",
            "options": [{"entity_id": 51, "card_id": "FIRST", "cost": None},
                        {"entity_id": 52, "card_id": "SECOND", "cost": None},
                        {"entity_id": 53, "card_id": "THIRD", "cost": 0}],
        })
        self.assertFalse(visible["decision_ready"])
        self.assertEqual(visible["own_hand_count"], waiting["own_hand_count"])
        self.assertNotIn("FIRST", {card["card_id"] for card in visible["own_hand"]})

    def test_discover_clears_on_confirm_hide_replacement_or_turn_change(self):
        start, options = position_fixture()
        cards = ((0, 51, "FIRST", "SETASIDE"), (1, 52, "SECOND", "SETASIDE"), (2, 53, "THIRD", "SETASIDE"))
        log = start + options + choice_packet(4, cards) + choice_shown(4)
        parse = lambda ending: read_power_log(log + ending, self.session).position
        self.assertEqual(parse(lines("id=3 END WAIT", stream="ChoiceCardMgr.WaitThenHideChoicesFromPacket()"))["choice"]["id"], 4)
        for closure in (lines("id=4 ChoiceType=GENERAL", stream="GameState.SendChoices()"),
                        lines("id=4 END WAIT", stream="ChoiceCardMgr.WaitThenHideChoicesFromPacket()"),
                        lines("TAG_CHANGE Entity=GameEntity tag=TURN value=8"),
                        choice_packet(5, cards, kind="MULLIGAN"),
                        choice_packet(5, cards, owner=1, player="Opposing Pilot") + choice_shown(5)):
            self.assertIsNone(parse(closure)["choice"])
        recovered = parse(lines("id=4 ChoiceType=GENERAL", stream="GameState.SendChoices()") + options + "D done\n")
        self.assertTrue(recovered["decision_ready"])

    def test_discover_skips_hidden_foreign_partial_and_nonthree_way_offers(self):
        start, options = position_fixture()
        cards = ((0, 51, "FIRST", "SETASIDE"), (1, 52, "SECOND", "SETASIDE"), (2, 53, "THIRD", "SETASIDE"))
        cases = (choice_packet(4, cards[:2]),
                 choice_packet(4, (*cards[:2], (2, 53, "", "SETASIDE"))),
                 choice_packet(4, (*cards, (3, 54, "FOURTH", "HAND"))),
                 choice_packet(4, (*cards[:2], (2, 52, "THIRD", "SETASIDE"))),
                 choice_packet(4, cards, owner=1, player="Opposing Pilot"),
                 choice_packet(4, cards, kind="MULLIGAN"))
        for offer in cases:
            self.assertIsNone(read_power_log(start + options + offer + choice_shown(4), self.session).position["choice"])

    def test_discover_during_opponent_turn_still_requires_local_owner(self):
        start, _ = position_fixture()
        start += lines("TAG_CHANGE Entity=Local Pilot tag=CURRENT_PLAYER value=0")
        cards = ((0, 51, "FIRST", "SETASIDE"), (1, 52, "SECOND", "SETASIDE"), (2, 53, "THIRD", "SETASIDE"))
        position = read_power_log(start + choice_packet(4, cards) + choice_shown(4), self.session).position
        self.assertFalse(position["own_turn"])
        self.assertEqual(position["choice"]["id"], 4)

    def test_known_four_way_effect_requires_exact_source_and_local_candidates(self):
        start, _ = position_fixture()
        cards = tuple((index, 51 + index, f"BE_013t{index + 1}", "SETASIDE") for index in range(4))
        source = ("BE_204", 66)
        menu = choice_packet(6, cards[::-1], source=source)
        self.assertIsNone(read_power_log(start + menu, self.session).position["choice"])
        position = read_power_log(start + menu + choice_shown(6), self.session).position
        self.assertEqual(position["choice"], {
            "kind": "effect", "id": 6, "source_card_id": "BE_204", "source_entity_id": 66,
            "options": [{"entity_id": number, "card_id": card_id, "cost": None}
                        for _, number, card_id, _ in cards],
        })
        self.assertFalse(position["decision_ready"])
        foreign = choice_packet(6, cards, source=source, card_owner=1)
        wrong_card = choice_packet(6, (*cards[:3], (3, 54, "UNRELATED", "SETASIDE")), source=source)
        wrong_source = choice_packet(6, cards)
        for invalid in (foreign, wrong_card, wrong_source):
            self.assertIsNone(read_power_log(start + invalid + choice_shown(6), self.session).position["choice"])

    def test_assemble_returns_only_a_shown_local_body_and_four_ordered_tiles(self):
        start, cards, source = assemble_fixture()
        offer = choice_packet(5, cards[::-1], source=source)
        log = start + offer
        self.assertIsNone(read_power_log(log, self.session).position["choice"])
        shown = log + choice_shown(5)
        position = read_power_log(shown, self.session).position
        choice = position["choice"]
        self.assertEqual((choice["kind"], choice["source_entity_id"]), ("assemble", 66))
        self.assertEqual(choice["base"], {"card_id": "BE_734", "entity_id": 50, "cost": 4, "attack": 3, "health": 2})
        self.assertEqual([(row["entity_id"], row["side"], row["half"]) for row in choice["options"]],
                         [(51, "left", "trigger"), (52, "left", "effect"),
                          (53, "right", "trigger"), (54, "right", "effect")])
        self.assertFalse({50, 51, 52, 53, 54} & {row["entity_id"] for row in position["own_hand"]})
        for closure in (choice_selected(5, 53, 2, "BE_701"),
                        lines("id=5 END WAIT", stream="ChoiceCardMgr.WaitThenHideChoicesFromPacket()"),
                        lines("TAG_CHANGE Entity=GameEntity tag=TURN value=8")):
            self.assertIsNone(read_power_log(shown + closure, self.session).position["choice"])

    def test_assemble_rejects_unverified_target_markers_and_nonlocal_choices(self):
        start, cards, source = assemble_fixture()
        offer = choice_packet(5, cards, source=source)
        invalid = (
            (start.replace("tag=ASSEMBLE_TARGET value=50", "tag=ASSEMBLE_TARGET value=51"), offer),
            (start.replace("tag=CRAFTABLE_SECOND_HALF_DBID value=1", "tag=CRAFTABLE_FIRST_HALF_DBID value=1", 1), offer),
            (start + lines("TAG_CHANGE Entity=51 tag=CREATOR value=99"), offer),
            (start + lines("TAG_CHANGE Entity=50 tag=ZONE value=HAND"), offer),
            (start, choice_packet(5, cards[:3], source=source)),
            (start, choice_packet(5, cards, source=source, owner=1, player="Opposing Pilot")),
        )
        for prefix, packet in invalid:
            self.assertIsNone(read_power_log(prefix + packet + choice_shown(5), self.session).position["choice"])

    def test_assemble_target_from_previous_action_does_not_hide_a_new_discover(self):
        start, cards, source = assemble_fixture()
        finished = (choice_packet(5, cards, source=source) + choice_shown(5) + choice_selected(5, 53, 2, "BE_701")
                    + lines("TAG_CHANGE Entity=50 tag=ZONE value=HAND"))
        choices = ((0, 71, "FIRST", "SETASIDE"), (1, 72, "SECOND", "SETASIDE"), (2, 73, "THIRD", "SETASIDE"))
        log = start + finished + choice_packet(6, choices, source=source) + choice_shown(6)
        self.assertEqual(read_power_log(log, self.session).position["choice"]["kind"], "discover")

    def test_conditional_and_delayed_effects_require_observed_local_prompt(self):
        start, _ = position_fixture()
        cards = tuple((index, 51 + index, f"BE_013t{index + 1}", "SETASIDE") for index in range(4))
        for card_id in ("BE_012", "BE_726", "BE_EVENT_107"):
            with self.subTest(card_id=card_id):
                self.assertEqual(effect_choices(card_id), ())
                local = start + choice_packet(6, cards, source=(card_id, 66))
                self.assertIsNone(read_power_log(local, self.session).position["choice"])
                effect = read_power_log(local + choice_shown(6), self.session).position["choice"]
                self.assertEqual((effect["kind"], effect["source_card_id"]), ("effect", card_id))
                foreign = start + choice_packet(6, cards, source=(card_id, 66), owner=1, card_owner=2)
                self.assertIsNone(read_power_log(foreign + choice_shown(6), self.session).position["choice"])

    def test_target_prompt_has_exact_targets_only_after_matching_confirmed_effect(self):
        start, options = position_fixture()
        source = ("BE_204", 66)
        cards = tuple((index, 51 + index, f"BE_013t{index + 1}", "SETASIDE") for index in range(4))
        menu = choice_packet(6, cards, source=source) + choice_shown(6)
        targets = ((0, 11, "TAUNT_CARD", "PLAY"), (1, 23, "SECOND_ENEMY", "PLAY"))
        packet = choice_packet(7, targets, source=source, kind="TARGET", card_owner=1, task_list="")
        selected = choice_selected(6, 53, 2, "BE_013t3")
        hidden = lines("id=6 END WAIT", stream="ChoiceCardMgr.WaitThenHideChoicesFromPacket()")
        log = start + menu + selected + hidden + packet
        position = read_power_log(log, self.session).position
        self.assertEqual(position["choice"], {
            "kind": "effect_target", "id": 7, "source_card_id": "BE_204", "source_entity_id": 66,
            "effect_card_id": "BE_013t3", "legal_targets": [11, 23],
            "targets": [{"entity_id": 11, "card_id": "TAUNT_CARD"}, {"entity_id": 23, "card_id": "SECOND_ENEMY"}],
        })
        self.assertFalse(position["decision_ready"])
        for invalid in (choice_selected(6, 51, 2, "BE_013t1"), choice_selected(6, 54, 2, "BE_013t3"),
                        choice_selected(6, 53, 1, "BE_013t3"), ""):
            self.assertIsNone(read_power_log(start + menu + invalid + packet, self.session).position["choice"])
        unrelated = choice_packet(7, targets, source=("BE_204", 67), kind="TARGET", card_owner=1, task_list="")
        self.assertIsNone(read_power_log(start + menu + selected + unrelated, self.session).position["choice"])
        queued = choice_packet(7, targets, source=source, kind="TARGET", card_owner=1, task_list="21")
        self.assertIsNone(read_power_log(start + menu + selected + queued, self.session).position["choice"])
        self.assertEqual(read_power_log(start + menu + selected + queued + choice_shown(7),
                                        self.session).position["choice"]["legal_targets"], [11, 23])
        chosen_target = choice_selected(7, 11, 1, "TAUNT_CARD", zone="PLAY", kind="TARGET")
        recovered = read_power_log(log + chosen_target + options + "D done\n", self.session).position
        self.assertIsNone(recovered["choice"])
        self.assertTrue(recovered["decision_ready"])

    def test_selected_and_logged_generated_hand_entities_are_available_for_planning(self):
        start, _ = position_fixture()
        cards = ((0, 51, "FIRST", "SETASIDE"), (1, 52, "SECOND", "SETASIDE"), (2, 53, "THIRD", "SETASIDE"))
        log = start + choice_packet(4, cards) + choice_shown(4) + choice_selected(4, 52, 2, "SECOND")
        waiting = read_power_log(log, self.session).position
        self.assertNotIn("SECOND", {card["card_id"] for card in waiting["own_hand"]})
        log += lines("TAG_CHANGE Entity=52 tag=ZONE value=HAND",
                     "TAG_CHANGE Entity=52 tag=COST value=0", "TAG_CHANGE Entity=52 tag=CREATOR value=66",
                     "TAG_CHANGE Entity=3 tag=NUM_CARDS_IN_DECK value=0")
        gained = read_power_log(log, self.session).position
        self.assertIn("SECOND", {card["card_id"] for card in gained["own_hand"]})
        self.assertEqual(gained["own_deck_count"], 0)
        public_options = lines("id=12", "option 0 type=END_TURN mainEntity= error=NONE",
                               f"option 1 type=POWER mainEntity={entity(52, 2, 'SECOND')} error=NONE",
                               f"option 2 type=POWER mainEntity={entity(61, 2, 'NEW_GENERATED')} error=NONE",
                               f"option 3 type=POWER mainEntity={entity(62, 1, 'FOREIGN_PRIVATE')} error=REQ_YOUR_TURN",
                               stream="GameState.DebugPrintOptions()")
        position = read_power_log(log + public_options + "D done\n", self.session).position
        hand = {card["card_id"]: card for card in position["own_hand"]}
        self.assertEqual((hand["SECOND"]["cost"], hand["SECOND"]["legal"], hand["SECOND"]["origin"]),
                         (0, True, "generated"))
        self.assertTrue(hand["NEW_GENERATED"]["legal"])
        self.assertNotIn("FIRST", hand)
        self.assertNotIn("THIRD", hand)
        self.assertNotIn("FOREIGN_PRIVATE", json.dumps(position))


class BattleLogTests(unittest.TestCase):
    def parse(self, contents):
        return read_power_log(contents, "fixture")

    def test_verified_own_and_opposing_plays_resolve_nested_reveal_and_keep_copies(self):
        start = beginning("GT_ARENA") + full(10, 2) + full(11, 2) + full(12, 1) + full(14, 2) + PLAYING
        own = play(10, 2, "EXAMPLE") + play(11, 2, "EXAMPLE") + play(10, 2, "EXAMPLE")
        opponent = play(12, 1, revealed="OPPONENT")
        duplicated_stream = play(10, 2, "EXAMPLE", stream="PowerTaskList.DebugPrintPower()")
        hero_power = play(63, 2, "HERO_05power", zone="PLAY")
        summoned = full(13, 1, "SUMMONED", zone="PLAY", creator=12)
        resolved = self.parse(start + own + opponent + duplicated_stream + hero_power + summoned)
        self.assertEqual(resolved.mode, "arena")
        self.assertEqual(resolved.turn, 7)
        self.assertEqual(resolved.local_player, 2)
        self.assertEqual(resolved.local_cards, ("EXAMPLE",) * 3)
        self.assertEqual(resolved.opponent_cards, ("OPPONENT",))
        self.assertIn("SUMMONED", resolved.opponent_revealed)
        self.assertNotIn("SUMMONED", resolved.opponent_cards)
        self.assertTrue(resolved.active)
        model = make_battle_model(resolved, [], starting_deck=("EXAMPLE",) * 3)
        self.assertEqual(model["own_played"][0]["count"], 3)
        self.assertEqual(model["remaining"][0]["count"], 1)
        self.assertFalse(model["remaining_exact"])

    def test_hidden_deck_and_secret_id_are_held_until_reveal(self):
        start = beginning() + full(10, 1, "HIDDEN_DECK") + full(11, 1, "HIDDEN_HAND", zone="HAND")
        start += full(12, 1, "SECRET_CODE") + PLAYING
        hidden = play(12, 1, "SECRET_CODE", final_zone="SECRET")
        first = self.parse(start + hidden)
        self.assertEqual(first.opponent_cards, ())
        self.assertEqual(first.opponent_revealed, ())
        reveal = lines(f"SHOW_ENTITY - Updating Entity={entity(12, 1, zone='SECRET')} CardID=SECRET_CODE",
                       "tag=ZONE value=GRAVEYARD")
        after = self.parse(start + hidden + reveal)
        self.assertEqual(after.opponent_cards, ("SECRET_CODE",))
        self.assertEqual(after.opponent_revealed, ())

    def test_zone_movement_from_hand_without_play_block_is_only_public_reveal(self):
        text = beginning() + full(10, 1) + PLAYING
        ref = entity(10, 1, zone="HAND")
        text += lines(f"SHOW_ENTITY - Updating Entity={ref} CardID=PULLED", "tag=ZONE value=PLAY")
        state = self.parse(text)
        self.assertEqual(state.opponent_cards, ())
        self.assertEqual(state.opponent_revealed, ("PULLED",))

    def test_generated_and_both_verified_coin_ids_aggregate_without_deck_subtraction(self):
        start = beginning() + full(10, 2) + full(14, 2) + PLAYING + full(11, 2, zone="HAND", creator=10)
        start += full(12, 2, zone="HAND", creator=1) + full(13, 2, zone="HAND", creator=10)
        played = play(10, 2, "DUPLICATE") + play(11, 2, "DUPLICATE") + play(12, 2, "GAME_005") + play(13, 2, "ETC_COIN2")
        model = make_battle_model(self.parse(start + played), [], starting_deck=("DUPLICATE", "ANOTHER"))
        self.assertEqual([(r["id"], r["origin"], r["count"]) for r in model["own_played"]],
                         [("DUPLICATE", "deck", 1), ("DUPLICATE", "generated", 1), ("GAME_005", "coin", 2)])
        self.assertEqual([r["id"] for r in model["remaining"]], ["ANOTHER"])

    def test_mode_gate_and_finish_signals(self):
        self.assertIsNone(self.parse(beginning("GT_RANKED") + PLAYING + play(10, 2, "OTHER")))
        over = self.parse(beginning() + PLAYING + play(10, 2, "A") +
                          lines("TAG_CHANGE Entity=GameEntity tag=STATE value=COMPLETE"))
        self.assertFalse(over.active)
        self.assertEqual(over.phase, "finished")
        self.assertEqual(over.local_cards, ("A",))

    def test_cold_attach_without_explicit_actor_hides_both_sides_until_confirmed(self):
        start = lines("CREATE_GAME") + lines("GameType=GT_ARENA", stream="GameState.DebugPrintGame()")
        start += PLAYING + play(21, 1, "A") + play(22, 2, "B")
        state = self.parse(start)
        self.assertIsNone(state.local_player)
        self.assertEqual(state.local_cards, ())
        self.assertEqual(state.opponent_cards, ())
        start += lines("id=2", f"option 1 type=POWER mainEntity={entity(22, 2, 'B')} error=NONE",
                       stream="GameState.DebugPrintOptions()")
        start += lines("selectedOption=1 selectedSubOption=-1", stream="GameState.SendOption()")
        state = self.parse(start)
        self.assertEqual(state.local_player, 2)
        self.assertEqual(state.local_cards, ("B",))

    def test_file_rollover_reconnect_keeps_same_seed_and_resets_new_game(self):
        base = beginning(seed=91) + PLAYING + play(10, 2, "FIRST")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "Logs" / "Hearthstone_2026_12_07_21_00_00"
            first.mkdir(parents=True)
            (first / "Power.log").write_bytes(base.encode())
            reader = ArenaBattleReader(root)
            original = reader.current()
            second = first.with_name("Hearthstone_2026_12_07_21_01_00")
            second.mkdir()
            live_file = second / "Power.log"
            self.assertIsNone(reader.current())
            reconnect = beginning(seed=91) + PLAYING + play(10, 2, "FIRST") + play(11, 1, "SECOND")
            live_file.write_bytes(reconnect.encode())
            resumed = reader.current()
            self.assertEqual(resumed.match_key, original.match_key)
            self.assertEqual(resumed.local_cards, ("FIRST",))
            self.assertEqual(resumed.opponent_cards, ("SECOND",))
            with live_file.open("ab") as stream:
                stream.write((beginning(seed=92, local=1) + PLAYING + play(12, 1, "NEW")).encode())
            self.assertEqual(reader.current().local_cards, ("NEW",))
            self.assertEqual(reader.current().opponent_cards, ())

    def test_reader_keeps_partial_lines_and_last_state_on_same_file_read_error(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "Logs" / "Hearthstone_2026_12_07_21_00_00"
            session.mkdir(parents=True)
            log = session / "Power.log"
            log.write_bytes((beginning() + PLAYING + play(12, 2, "A").rstrip()).encode())
            reader = ArenaBattleReader(root)
            self.assertEqual(reader.current().local_cards, ())
            with log.open("ab") as stream:
                stream.write(b"\r\n")
            self.assertEqual(reader.current().local_cards, ("A",))
            real_stat = Path.stat

            def blocked(path, *args, **kwargs):
                if path.name == "Power.log":
                    raise OSError("temporary file lock")
                return real_stat(path, *args, **kwargs)

            with patch.object(Path, "stat", blocked):
                self.assertEqual(reader.current().local_cards, ("A",))

    def test_real_pile_uses_drawn_cards_mulligan_replacements_and_reinsertions(self):
        cards = [{"id": card_id, "name": f"牌{card_id}", "cost": 3} for card_id in "ABCD"]
        source = beginning() + "".join(full(n, 2) for n in range(10, 15)) + PLAYING

        def draw(number, card_id):
            return lines(f"SHOW_ENTITY - Updating Entity={entity(number, 2, zone='DECK')} CardID={card_id}",
                         "tag=ZONE value=HAND")

        source += draw(10, "A") + draw(11, "B")
        source += lines(f"HIDE_ENTITY - Entity={entity(10, 2, 'A')} tag=ZONE value=DECK") + draw(12, "C")
        model = make_battle_model(self.parse(source), cards, starting_deck=("A", "A", "B", "C", "D"))
        self.assertEqual(model["remaining_count"], 3)
        self.assertTrue(model["remaining_exact"])
        self.assertEqual({(row["id"], row["origin"], row["count"]) for row in model["remaining"]},
                         {("A", "deck", 1), ("A", "inferred", 1), ("D", "inferred", 1)})
        self.assertEqual(model["own_played"], [])

    def test_unknown_draw_gives_only_multiplicity_lower_bound_until_same_entity_revealed(self):
        cards = [{"id": name, "name": f"牌{name}", "cost": 3} for name in "AB"]
        source = beginning() + "".join(full(n, 2) for n in range(10, 14)) + PLAYING
        source += lines(f"TAG_CHANGE Entity={entity(10, 2, zone='DECK')} tag=ZONE value=HAND")
        starting = ("A", "A", "A", "B")
        model = make_battle_model(self.parse(source), cards, starting_deck=starting)
        self.assertEqual(model["remaining_count"], 3)
        self.assertTrue(model["remaining_count_exact"])
        self.assertFalse(model["remaining_exact"])
        self.assertEqual(model["remaining_unknown_count"], 1)
        self.assertEqual([(r["id"], r["count"]) for r in model["remaining"]], [("A", 2), ("__unknown_deck__", 1)])

        source += lines(f"SHOW_ENTITY - Updating Entity={entity(10, 2)} CardID=B", "tag=ZONE value=HAND")
        model = make_battle_model(self.parse(source), cards, starting_deck=starting)
        self.assertTrue(model["remaining_exact"])
        self.assertEqual([(r["id"], r["count"]) for r in model["remaining"]], [("A", 3)])
        mismatch = make_battle_model(self.parse(source), cards, starting_deck=("A",) * 4)
        self.assertEqual(mismatch["remaining_unknown_count"], 3)
        self.assertFalse(mismatch["remaining_exact"])

    def test_hidden_transform_keeps_slot_and_preserves_original_multiset_history(self):
        cards = [{"id": name, "name": f"牌{name}", "cost": 3} for name in ("A", "B", "TRANSFORMED")]
        source = beginning() + full(10, 2, "A") + full(11, 2) + PLAYING
        source += lines(f"CHANGE_ENTITY - Updating Entity={entity(10, 2, 'A', 'DECK')} CardID=", "tag=CREATOR value=5")
        model = make_battle_model(self.parse(source), cards, starting_deck=("A", "B"))
        self.assertEqual(model["remaining_count"], 2)
        self.assertEqual([(row["id"], row["count"]) for row in model["remaining"]], [("B", 1), ("__unknown_deck__", 1)])
        source += lines(f"SHOW_ENTITY - Updating Entity={entity(10, 2, zone='DECK')} CardID=TRANSFORMED",
                        "tag=ZONE value=DECK")
        source += full(20, 2, "GENERATED_X", zone="DECK", creator=11)
        model = make_battle_model(self.parse(source), cards, starting_deck=("A", "B"))
        self.assertEqual(model["remaining_count"], 3)
        self.assertEqual(model["remaining_unknown_count"], 0)
        self.assertEqual(model["remaining_unnamed_count"], 1)
        self.assertFalse(model["remaining_exact"])
        self.assertEqual({(row["id"], row["origin"]) for row in model["remaining"]},
                         {("B", "inferred"), ("TRANSFORMED", "generated"), ("GENERATED_X", "generated")})
        self.assertEqual(next(row["name"] for row in model["remaining"] if row["id"] == "GENERATED_X"), "未识别生成牌")

    def test_reconnect_does_not_show_old_deck_positions_as_current(self):
        original = beginning(seed=91) + full(10, 2, "A") + full(11, 2, "B") + PLAYING
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "Logs" / "Hearthstone_2026_12_07_21_00_00"
            session.mkdir(parents=True)
            (session / "Power.log").write_bytes(original.encode())
            reader = ArenaBattleReader(root)
            self.assertEqual(reader.current().deck_count, 2)
            newer = session.with_name("Hearthstone_2026_12_07_21_01_00")
            newer.mkdir()
            resumed = newer / "Power.log"
            resumed.write_bytes((lines("CREATE_GAME", "GameEntity EntityID=1", "tag=GAME_SEED value=91")
                                 + lines("GameType=GT_UNDERGROUND_ARENA", stream="GameState.DebugPrintGame()")).encode())
            state = reader.current()
            self.assertEqual(state.turn, 7)
            self.assertIsNone(state.deck_count)
            self.assertFalse(state.deck_entities)
            with resumed.open("ab") as stream:
                stream.write((PLAYING + full(10, 2, "A")).encode())
            model = make_battle_model(reader.current(), [{"id": "A", "name": "甲牌"}], starting_deck=("A", "B"))
            self.assertIsNone(model["remaining_count"])
            self.assertFalse(model["remaining_count_exact"])
            self.assertEqual(model["remaining_observed_count"], 1)
            self.assertEqual([row["id"] for row in model["remaining"]], ["A"])

    def test_known_empty_deck_and_unknown_battle_are_distinct(self):
        source = beginning() + full(10, 2, "A") + PLAYING
        source += lines(f"TAG_CHANGE Entity={entity(10, 2, zone='DECK')} tag=ZONE value=HAND")
        model = make_battle_model(self.parse(source), [])
        self.assertEqual(model["remaining_count"], 0)
        self.assertEqual(model["remaining"], [])
        self.assertTrue(model["remaining_exact"])
        unknown = make_battle_model(self.parse(beginning() + PLAYING), [])
        self.assertIsNone(unknown["remaining"])
        self.assertEqual(unknown["remaining_status"], "missing")

    def test_authoritative_controller_change_overrides_stale_inline_player(self):
        cards = [{"id": "A", "name": "甲牌"}, {"id": "B", "name": "乙牌"}]
        source = beginning() + full(10, 2, "A") + full(11, 2, "B") + PLAYING
        old = entity(10, 2, "A", "DECK")
        source += lines(f"TAG_CHANGE Entity={old} tag=CONTROLLER value=1",
                        f"TAG_CHANGE Entity={old} tag=ZONE value=DECK")
        model = make_battle_model(self.parse(source), cards, starting_deck=("A", "B"))
        self.assertEqual(model["remaining_count"], 1)
        self.assertEqual([row["id"] for row in model["remaining"]], ["B"])


if __name__ == "__main__":
    unittest.main()
