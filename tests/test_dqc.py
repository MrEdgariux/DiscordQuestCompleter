import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ['KIVY_NO_ARGS'] = '1'

import discord_quest_completer as main
import dqc
import steam_catalog
import wiki_catalog


class LaunchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.app = main.DiscordGameQuestCompletionApp()
        self.app.game_threads = {}
        self.app.show_error = Mock()
        self.app.layout = SimpleNamespace(ids={
            'name_input': SimpleNamespace(text=''),
            'addr_input': SimpleNamespace(text='game.exe'),
            'time_input': SimpleNamespace(text='5'),
        })
        self.source = self.root / 'dqc.exe'
        self.source.write_bytes(b'dummy executable')
        for patcher in (
            patch.object(main, 'common_folder_addr', str(self.root)),
            patch.object(main, 'find_library_folders', return_value=[]),
            patch.object(steam_catalog, 'find_library_folders', return_value=[]),
            patch.object(main, 'resource_path', return_value=str(self.source)),
            patch.object(main, 'wiki_catalog', Mock(installed_paths=Mock(return_value=[]), paths_in_library=Mock(return_value=[]))),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def finish(self):
        for thread in self.app.game_threads.values():
            thread.join()

    def test_empty_fields(self):
        self.app.layout.ids['addr_input'].text = '  '
        with patch.object(main, 'search_catalog') as lookup:
            self.app.launch()
            lookup.assert_not_called()
        self.app.show_error.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_duration(self):
        for value, expected in [(' ', 990000), ('5', 5000), ('(3 * 60) + 20', 200000), ('0.5', 500)]:
            self.assertEqual(main.parse_duration(value), expected)
        for value in ['0', '-1', '1/0', 'bad', 'float("inf")', '2**1000']:
            with self.assertRaises(ValueError):
                main.parse_duration(value)

    def test_invalid_duration_leaves_original(self):
        target = self.root / 'game.exe'
        target.write_bytes(b'original')
        self.app.layout.ids['time_input'].text = 'oops'
        self.app.launch()
        self.assertEqual(target.read_bytes(), b'original')
        self.app.show_error.assert_called_once()

    def test_missing_executable_in_existing_directory(self):
        target = self.root / 'game.exe'
        with patch.object(main.subprocess, 'run') as run:
            self.app.launch()
            self.finish()
            run.assert_called_once_with([str(target), '5000'], check=True)
        self.assertFalse(target.exists())
        self.app.show_error.assert_not_called()

    def test_default_duration(self):
        self.app.layout.ids['time_input'].text = ''
        with patch.object(main.subprocess, 'run') as run:
            self.app.launch()
            self.finish()
        run.assert_called_once_with([str(self.root / 'game.exe'), '990000'], check=True)

    def test_duplicate_launch(self):
        target = self.root / 'game.exe'
        target.write_bytes(b'original')
        running = Mock()
        running.is_alive.return_value = True
        self.app.game_threads[target] = running
        with patch.object(main.shutil, 'copy') as copy:
            self.app.launch()
            copy.assert_not_called()
        self.app.show_error.assert_called_once()
        self.assertEqual(target.read_bytes(), b'original')

    def test_name_only(self):
        target = self.root / 'game.exe'
        self.app.layout.ids['addr_input'].text = ''
        self.app.layout.ids['name_input'].text = 'Example'
        entry = steam_catalog.CatalogEntry(123, 'Example', 'public store')
        with patch.object(main, 'search_catalog', return_value=[entry]) as search, patch.object(main, 'get_game_path', return_value={'full_path': str(target)}) as lookup:
            with patch.object(main.subprocess, 'run') as run:
                self.app.launch()
                self.finish()
        search.assert_called_once_with('Example')
        lookup.assert_called_once_with(entry)
        run.assert_called_once_with([str(target), '5000'], check=True)
        self.app.show_error.assert_not_called()

    def test_ambiguous_search_launches_only_selected_app(self):
        self.app.layout.ids['addr_input'].text = ''
        self.app.layout.ids['name_input'].text = 'Exodus'
        matches = [steam_catalog.CatalogEntry(101, 'Exodus', 'public store'),
                   steam_catalog.CatalogEntry(202, 'Metro Exodus', 'public store')]
        target = self.root / 'selected.exe'
        with patch.object(main, 'search_catalog', return_value=matches) as search, \
             patch.object(main, 'get_game_path', return_value={'full_path': str(target)}) as lookup, \
             patch.object(main.Popup, 'open', autospec=True) as opened, \
             patch.object(main.Popup, 'dismiss', autospec=True), \
             patch.object(main.subprocess, 'run') as run:
            self.app.launch()
            lookup.assert_not_called()
            run.assert_not_called()
            popup = opened.call_args.args[0]
            buttons = [widget for widget in popup.content.walk() if isinstance(widget, main.Button)]
            selected = next(button for button in buttons if 'App ID 202' in button.text)
            selected.dispatch('on_release')
            self.finish()
            lookup.assert_called_once_with(matches[1])
            search.assert_called_once_with('Exodus')
            run.assert_called_once_with([str(target), '5000'], check=True)
        self.app.show_error.assert_not_called()

    def test_cancel_game_selection_does_not_launch(self):
        self.app.layout.ids['addr_input'].text = ''
        self.app.layout.ids['name_input'].text = 'Exodus'
        matches = [steam_catalog.CatalogEntry(101, 'Exodus', 'public store'),
                   steam_catalog.CatalogEntry(202, 'Metro Exodus', 'public store')]
        with patch.object(main, 'search_catalog', return_value=matches), \
             patch.object(main, 'get_game_path') as lookup, \
             patch.object(main.Popup, 'open', autospec=True) as opened, \
             patch.object(main.Popup, 'dismiss', autospec=True) as dismissed:
            self.app.launch()
            popup = opened.call_args.args[0]
            cancel = next(widget for widget in popup.content.walk()
                          if isinstance(widget, main.Button) and widget.text == 'Cancel')
            cancel.dispatch('on_release')
            dismissed.assert_called_once_with(popup)
            lookup.assert_not_called()
        self.assertFalse(self.app.game_threads)

    def test_steam_login_failure(self):
        self.app.layout.ids['addr_input'].text = ''
        self.app.layout.ids['name_input'].text = 'Example'
        with patch.object(steam_catalog.requests, 'get') as request:
            request.return_value.json.return_value = {'items': [{'id': 123, 'name': 'Example'}]}
            with patch.object(main, 'SteamClient') as steam:
                client = steam.return_value
                client.anonymous_login.return_value = main.EResult.Fail
                self.app.launch()
                client.get_product_info.assert_not_called()
                client.disconnect.assert_called_once()
        self.app.show_error.assert_called_once_with('Steam connection failed (Fail). Please try again later.')
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_steam_product_info_timeout(self):
        self.app.layout.ids['addr_input'].text = ''
        self.app.layout.ids['name_input'].text = 'Example'
        with patch.object(steam_catalog.requests, 'get') as request:
            request.return_value.json.return_value = {'items': [{'id': 123, 'name': 'Example'}]}
            with patch.object(main, 'SteamClient') as steam:
                client = steam.return_value
                client.anonymous_login.return_value = main.EResult.OK
                client.get_product_info.side_effect = main.Timeout(15)
                self.app.launch()
                client.disconnect.assert_called_once()
        self.app.show_error.assert_called_once_with('Steam did not respond in time. Please try again later.')
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_local_game_uses_manifest_library_and_install_dir(self):
        library = self.root / 'Secondary Library'
        apps = library / 'steamapps'
        apps.mkdir(parents=True)
        (apps / 'appmanifest_123.acf').write_text(
            '"AppState"\n{\n"appid" "123"\n"name" "Example"\n"installdir" "ActualFolder"\n}\n',
            encoding='utf-8',
        )
        with patch.object(steam_catalog, 'find_library_folders', return_value=[library]):
            with patch.object(steam_catalog.requests, 'get') as request:
                with patch.object(main, 'SteamClient') as steam:
                    request.return_value.json.side_effect = [{'items': []}, {'data': {'123': {'config': {
                        'installdir': 'DefaultFolder', 'launch': {'0': {'executable': 'game.exe'}},
                    }}}}]
                    result = main.get_game_path_by_name('Example')
                    request.assert_called_with('https://api.steamcmd.net/v1/info/123', timeout=15)
                    steam.assert_not_called()
        self.assertEqual(Path(result['full_path']), apps / 'common' / 'ActualFolder' / 'game.exe')

    def test_public_metadata_launches_without_anonymous_login(self):
        target = self.root / 'ExampleFolder' / 'bin' / 'game.exe'
        self.app.layout.ids['addr_input'].text = ''
        self.app.layout.ids['name_input'].text = 'Example'
        with patch.object(main, 'search_catalog', return_value=[steam_catalog.CatalogEntry(123, 'Example', 'public store')]):
            with patch.object(main.requests, 'get') as request:
                request.return_value.json.return_value = {'data': {'123': {'config': {
                    'installdir': 'ExampleFolder', 'launch': {
                        '0': {'executable': 'linux/game', 'config': {'oslist': 'linux'}, 'type': 'default'},
                        '1': {'executable': 'launcher.exe'},
                        '2': {'executable': 'bin/game.exe', 'config': {'oslist': 'windows'}, 'type': 'default'},
                    },
                }}}}
                with patch.object(main, 'SteamClient') as steam, patch.object(main.subprocess, 'run') as run:
                    self.app.launch()
                    self.finish()
                    steam.assert_not_called()
                    run.assert_called_once_with([str(target), '5000'], check=True)
        self.app.show_error.assert_not_called()
        self.assertFalse(target.exists())

    def test_public_metadata_failure_falls_back_to_steam_client(self):
        with patch.object(main, 'search_catalog', return_value=[steam_catalog.CatalogEntry(123, 'Example', 'public store')]):
            with patch.object(main.requests, 'get', side_effect=main.requests.Timeout):
                with patch.object(main, 'SteamClient') as steam:
                    client = steam.return_value
                    client.anonymous_login.return_value = main.EResult.OK
                    client.get_product_info.return_value = {'apps': {123: {'config': {
                        'installdir': 'ExampleFolder', 'launch': {'0': {'executable': 'game.exe'}},
                    }}}}
                    result = main.get_game_path_by_name('Example')
                    client.disconnect.assert_called_once()
        self.assertEqual(Path(result['full_path']), self.root / 'ExampleFolder' / 'game.exe')

    def test_unsafe_metadata_paths_rejected(self):
        for path in ('../game.exe', 'C:/game.exe', '/game.exe', 'game.exe:stream', 'folder/../game.exe'):
            self.assertIsNone(main.windows_executable({'launch': {'0': {'executable': path}}}))

    def test_wiki_existing_executable_used_before_anonymous_login(self):
        game = steam_catalog.CatalogEntry(3230960, 'EXODUS', 'public store')
        target = self.root / 'EXODUS Demo' / 'Exodus.exe'
        target.parent.mkdir()
        target.touch()
        main.wiki_catalog.installed_paths.return_value = [target]
        with patch.object(main, 'get_public_steam_config', return_value={}), \
             patch.object(main, 'get_steam_client_config') as anonymous:
            result = main.get_game_path(game)
            self.assertEqual(Path(result['full_path']), target)
            anonymous.assert_not_called()

    def test_wiki_uninstalled_game_creates_and_cleans_up_executable(self):
        game = steam_catalog.CatalogEntry(3230960, 'EXODUS', 'public store')
        target = self.root / 'EXODUS Demo' / 'Exodus.exe'
        seed = Path(main.__file__).with_name('wiki_paths_seed.csv')
        catalog = wiki_catalog.WikiCatalog(self.root / 'wiki-cache.json', seed)
        self.app.layout.ids['addr_input'].text = ''
        self.app.layout.ids['name_input'].text = 'EXODUS'

        def verify_launch(command, check):
            self.assertEqual(command, [str(target), '5000'])
            self.assertTrue(check)
            self.assertEqual(target.read_bytes(), self.source.read_bytes())

        with patch.object(main, 'get_public_steam_config', return_value={}), \
             patch.object(main, 'get_steam_client_config') as anonymous, \
             patch.object(main, 'search_catalog', return_value=[game]), \
             patch.object(main, 'wiki_catalog', catalog), \
             patch.object(wiki_catalog, 'fetch_wiki_entries', side_effect=main.requests.Timeout), \
             patch.object(main.subprocess, 'run', side_effect=verify_launch) as run:
            self.assertFalse(target.exists())
            self.app.launch()
            self.finish()
            run.assert_called_once()
            anonymous.assert_not_called()
        self.app.show_error.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_relative_address_finds_secondary_library(self):
        primary = self.root / 'Primary'
        secondary = self.root / 'Secondary'
        target = secondary / 'steamapps' / 'common' / 'Example' / 'game.exe'
        target.parent.mkdir(parents=True)
        target.touch()
        with patch.object(main, 'find_library_folders', return_value=[primary, secondary]):
            self.assertEqual(main.resolve_manual_address('Example/game.exe'), target)
            self.assertEqual(main.resolve_manual_address('Other/game.exe'),
                             primary / 'steamapps' / 'common' / 'Other' / 'game.exe')

    def test_existing_original_restored(self):
        target = self.root / 'game.exe'
        target.write_bytes(b'original')
        old = self.root / 'old_game_file.exe'
        old.write_bytes(b'other')
        with patch.object(main.subprocess, 'run') as run:
            self.app.launch()
            self.finish()
            run.assert_called_once()
        self.assertEqual(target.read_bytes(), b'original')
        self.assertEqual(old.read_bytes(), b'other')
        self.assertEqual(set(self.root.iterdir()), {target, old, self.source})
        self.app.show_error.assert_not_called()

    def test_failed_copy(self):
        target = self.root / 'game.exe'
        target.write_bytes(b'original')

        def bad_copy(source, destination):
            destination.write_bytes(b'partial')
            raise OSError('copy failed')

        with patch.object(main.shutil, 'copy', side_effect=bad_copy) as copy:
            self.app.launch()
            copy.assert_called_once()
        self.assertEqual(target.read_bytes(), b'original')
        self.app.show_error.assert_called_once()
        self.assertEqual(set(self.root.iterdir()), {target, self.source})

    def test_process_failure(self):
        target = self.root / 'game.exe'
        target.write_bytes(b'original')
        with patch.object(main.subprocess, 'run', side_effect=OSError('launch failed')):
            with patch.object(main.Clock, 'schedule_once') as notify:
                self.app.launch()
                self.finish()
                notify.assert_called_once()
        self.assertEqual(target.read_bytes(), b'original')

    def test_preserve_other_files(self):
        self.app.layout.ids['addr_input'].text = 'new/game.exe'

        def run(*args, **kwargs):
            (self.root / 'new' / 'unrelated.txt').write_text('keep')

        with patch.object(main.subprocess, 'run', side_effect=run):
            self.app.launch()
            self.finish()
        self.assertEqual((self.root / 'new' / 'unrelated.txt').read_text(), 'keep')
        self.assertFalse((self.root / 'new' / 'game.exe').exists())

    def test_timer_clamps(self):
        app = dqc.dqcApp()
        app.wait_time = 1000
        app.start_time = 10
        app.progress_bar = SimpleNamespace()
        app.time_label = SimpleNamespace()
        app.progress_label = SimpleNamespace()
        with patch.object(dqc.time, 'monotonic', return_value=12):
            app.update_loading_bar(0)
        self.assertEqual(app.progress_bar.value, 1000)
        self.assertEqual(app.time_label.text, '(0 secs left)')


if __name__ == '__main__':
    unittest.main()
