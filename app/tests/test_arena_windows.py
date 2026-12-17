import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena_windows import launch_hearthstone


class HearthstoneLaunchTests(unittest.TestCase):
    def test_registered_launcher_gets_the_game_launch_command(self):
        with TemporaryDirectory() as directory:
            executable = Path(directory) / 'Battle.net.exe'
            executable.touch()
            with (patch('arena_windows.winreg.OpenKey'),
                  patch('arena_windows.winreg.QueryValueEx', return_value=(f'"{executable}" --uri="%1"', 1)),
                  patch('arena_windows.os.startfile') as start):
                launch_hearthstone()

            start.assert_called_once_with(str(executable), 'open', '--exec="launch WTCG"', str(executable.parent))

    def test_launch_works_from_default_install_when_protocol_is_missing(self):
        with TemporaryDirectory() as directory:
            executable = Path(directory) / 'Battle.net' / 'Battle.net.exe'
            executable.parent.mkdir()
            executable.touch()
            with (patch.dict(os.environ, {'ProgramFiles(x86)': directory, 'ProgramFiles': ''}),
                  patch('arena_windows.winreg.OpenKey', side_effect=FileNotFoundError),
                  patch('arena_windows.os.startfile') as start):
                launch_hearthstone()

            start.assert_called_once_with(str(executable), 'open', '--exec="launch WTCG"', str(executable.parent))

    def test_missing_battle_net_install_has_a_specific_error(self):
        with (patch.dict(os.environ, {'ProgramFiles(x86)': '', 'ProgramFiles': ''}),
              patch('arena_windows.winreg.OpenKey', side_effect=FileNotFoundError),
              patch('arena_windows.os.startfile') as start):
            with self.assertRaisesRegex(OSError, '找不到战网客户端'):
                launch_hearthstone()

        start.assert_not_called()
