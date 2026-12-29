import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import vdf

import steam_libraries as steam


class SteamLibraryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.installation = self.make_library('Steam')
        (self.installation / 'steam.exe').touch()

    def make_library(self, name):
        library = self.root / name
        (library / 'steamapps').mkdir(parents=True)
        return library

    def write_config(self, folders, key='libraryfolders'):
        config = self.installation / 'steamapps' / 'libraryfolders.vdf'
        config.write_text(vdf.dumps({key: folders}, pretty=True), encoding='utf-8')
        return config

    def test_registry_installation(self):
        with patch.object(steam, 'registry_steam_paths', return_value=iter([
            self.root / 'Missing', self.installation,
        ])):
            self.assertEqual(steam.find_steam_installation(), self.installation)

    @unittest.skipIf(steam.winreg is None, 'Windows registry required')
    def test_registry_checks_machine_when_user_key_missing(self):
        with patch.object(steam.winreg, 'OpenKey') as open_key:
            with patch.object(steam.winreg, 'QueryValueEx') as query:
                open_key.side_effect = [FileNotFoundError(), open_key.return_value,
                                        FileNotFoundError()]
                query.return_value = (str(self.installation), steam.winreg.REG_SZ)
                self.assertEqual(list(steam.registry_steam_paths()), [self.installation])
                self.assertEqual(query.call_args.args[1], 'InstallPath')

    def test_program_files_fallback(self):
        with patch.object(steam, 'registry_steam_paths', return_value=iter([])):
            with patch.dict(os.environ, {'ProgramFiles(x86)': str(self.root)}, clear=True):
                self.assertEqual(steam.find_steam_installation(), self.installation)

    def test_no_installation(self):
        with patch.object(steam, 'registry_steam_paths', return_value=iter([])):
            with patch.dict(os.environ, {}, clear=True):
                self.assertIsNone(steam.find_steam_installation())
                self.assertEqual(steam.find_library_folders(), [])

    def test_modern_library_config(self):
        secondary = self.make_library('Other Drive')
        self.write_config({
            '0': {'path': str(self.installation), 'apps': {'123': '0'}},
            '1': {'path': str(secondary)},
            '2': {'path': str(secondary)},
            '3': {'path': str(self.root / 'Missing')},
            '4': {'path': 'relative'},
            '5': {},
        })
        self.assertEqual(steam.find_library_folders(self.installation), [self.installation, secondary])

    def test_legacy_library_config(self):
        secondary = self.make_library('Legacy')
        self.write_config({'TimeNextStatsReport': '123', '1': str(secondary)}, 'LibraryFolders')
        self.assertEqual(steam.find_library_folders(self.installation), [self.installation, secondary])

    def test_missing_and_invalid_library_config(self):
        self.assertEqual(steam.find_library_folders(self.installation), [self.installation])
        config = self.installation / 'steamapps' / 'libraryfolders.vdf'
        config.write_text('"libraryfolders"\n{', encoding='utf-8')
        self.assertEqual(steam.find_library_folders(self.installation), [self.installation])


if __name__ == '__main__':
    unittest.main()
