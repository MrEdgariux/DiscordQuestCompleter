# -*- coding: utf-8 -*-
"""
Created on Wed Feb 11 18:10:20 2026

@author: ketch
"""

from kivy.app import App
from kivy.core.window import Window
from kivy.lang.builder import Builder

from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.scrollview import ScrollView
from kivy.clock import Clock
from kivy.logger import Logger
from kivy.metrics import dp

from pathlib import Path, PureWindowsPath
from gevent import Timeout
from steam.client import SteamClient
from steam.enums import EResult
import shutil, os, subprocess, threading, sys, requests
import ast
import math
import operator
import uuid

from steam_catalog import search_catalog
from steam_libraries import find_library_folders
from wiki_catalog import default_catalog, REFRESH_INTERVAL

wiki_catalog = default_catalog()

def resource_path(relative):
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), relative)


common_folder_addr = r'C:\Program Files (x86)\Steam\steamapps\common'


def steam_common_folders():
    return [library / 'steamapps' / 'common' for library in find_library_folders()] or [Path(common_folder_addr)]


def resolve_manual_address(address):
    path = Path(address)
    if path.is_absolute():
        return path.resolve()
    folders = steam_common_folders()
    for folder in folders:
        candidate = folder / path
        if candidate.is_file():
            return candidate.resolve()
    return (folders[0] / path).resolve()

app_kv = \
'''
AnchorLayout:
    anchor_x: 'center'
    anchor_y: 'center'
    size_hint: 1, 1
    
    BoxLayout:
        orientation: 'vertical'
        size_hint: 0.5, 0.4
        spacing: '10dp'
        
        BoxLayout:
            orientation: 'horizontal'
            size_hint: 1, None
            
            Label:
                text: 'Game Name: '
                size_hint: 0.2, 0.5
            TextInput:
                id: name_input
                size_hint: 0.7, 0.5
                multiline: False
                font_size: '18sp'
        
        BoxLayout:
            orientation: 'horizontal'
            size_hint: 1, None
            
            Label:
                text: 'Address: '
                size_hint: 0.2, 0.5
            TextInput:
                id: addr_input
                size_hint: 0.7, 0.5
                multiline: False
                font_size: '18sp'
        
        BoxLayout:
            orientation: 'horizontal'
            size_hint: 1, None
            
            Label:
                text: 'Time(in secs): '
                size_hint: 0.2, 0.5
            TextInput:
                id: time_input
                size_hint: 0.7, 0.5
                multiline: False
                font_size: '18sp'
        
        AnchorLayout:
            size_hint: 1, None
            anchor_x: 'center'
            anchor_y: 'top'
            
            Button:
                id: launch_btn
                text: 'Launch'
                size_hint: None, 0.5
'''

def mkdir_track(path):
    p = Path(path)
    created = []
    try:
        for directory in [*reversed(p.parents), p]:
            if directory.is_dir():
                continue
            try:
                directory.mkdir()
                created.append(directory)
            except FileExistsError:
                if not directory.is_dir():
                    raise
    except OSError:
        remove_created_dirs(created)
        raise
    return created


def remove_created_dirs(created):
    for directory in reversed(created):
        try:
            directory.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            Logger.warning(f'Cleanup: Could not remove directory {directory}')


def parse_duration(value):
    if not value.strip():
        return 990000

    operations = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
    }

    def evaluate(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in operations:
            return operations[type(node.op)](evaluate(node.left), evaluate(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        raise ValueError('Enter a number of seconds or a simple arithmetic expression.')

    try:
        if len(value) > 100:
            raise ValueError()
        seconds = evaluate(ast.parse(value.strip(), mode='eval').body)
        milliseconds = seconds * 1000
        if not math.isfinite(milliseconds) or milliseconds < 1:
            raise ValueError()
        return int(milliseconds)
    except (SyntaxError, ValueError, ArithmeticError, RecursionError):
        raise ValueError('Enter a positive duration in seconds (for example, 300 or 5 * 60).') from None


def restore_files(target, backup, created_dirs):
    try:
        target.unlink(missing_ok=True)
        if backup is not None:
            backup.rename(target)
    finally:
        remove_created_dirs(created_dirs)

def get_steam_client_config(app_id):
    client = SteamClient()
    try:
        login_result = client.anonymous_login()
        if login_result != EResult.OK:
            raise RuntimeError(f'Steam connection failed ({login_result.name}). Please try again later.')
        product_info = client.get_product_info(apps=[app_id]) or {}
        return product_info.get('apps', {}).get(app_id, {}).get('config', {})
    except Timeout:
        raise RuntimeError('Steam did not respond in time. Please try again later.') from None
    finally:
        client.disconnect()


def get_public_steam_config(app_id):
    response = requests.get(f'https://api.steamcmd.net/v1/info/{app_id}', timeout=15)
    response.raise_for_status()
    data = response.json()
    try:
        config = data['data'][str(app_id)]['config']
    except (KeyError, TypeError):
        return {}
    return config if isinstance(config, dict) else {}


def windows_executable(config):
    launch_data = config.get('launch', {})
    if not isinstance(launch_data, dict):
        return None
    candidates = []
    for launch in launch_data.values():
        if not isinstance(launch, dict):
            continue
        platform = launch.get('config', {})
        os_list = platform.get('oslist', '') if isinstance(platform, dict) else ''
        exe = launch.get('executable')
        if not isinstance(os_list, str) or (os_list and 'windows' not in os_list.lower().split(',')):
            continue
        if safe_relative_path(exe) and PureWindowsPath(exe).suffix.lower() == '.exe':
            candidates.append((launch.get('type') != 'default', exe))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def safe_relative_path(value):
    if not isinstance(value, str) or not value.strip():
        return False
    path = PureWindowsPath(value)
    return bool(path.parts) and not path.anchor and '..' not in path.parts and all(
        ':' not in part and not part.endswith(('.', ' ')) and not PureWindowsPath(part).is_reserved()
        for part in path.parts
    )


def get_game_path_by_name(game_query):
    matches = search_catalog(game_query)
    if not matches:
        return
    if len(matches) > 1:
        raise ValueError('Multiple games matched. Select a Steam app ID first.')
    return get_game_path(matches[0])


def get_game_path(game):
    try:
        config = get_public_steam_config(game.app_id)
    except (requests.RequestException, ValueError) as error:
        Logger.warning(f'Steam: Public metadata lookup failed: {error}')
        config = {}
    exe_rel_path = windows_executable(config)
    if not exe_rel_path:
        folders = steam_common_folders()
        installed = wiki_catalog.installed_paths(game.name, folders, game.install_dir)
        if len(installed) > 1:
            raise ValueError(f'Multiple installed executables match the wiki entry for {game.name}. Enter the intended executable address.')
        if installed:
            path = installed[0]
            return {
                'official_name': game.name,
                'app_id': game.app_id,
                'install_dir': path.parent.name,
                'exe_rel_path': path.name,
                'full_path': str(path),
            }
        try:
            config = get_steam_client_config(game.app_id)
        except RuntimeError as error:
            if wiki_catalog.reported_paths(game.name):
                raise ValueError(f'The community wiki lists an executable for {game.name}, but it was not found in your Steam libraries.') from error
            raise
        exe_rel_path = windows_executable(config)
    if not exe_rel_path:
        if wiki_catalog.reported_paths(game.name):
            raise ValueError(f'The community wiki lists an executable for {game.name}, but it was not found in your Steam libraries.')
        raise ValueError(f'No Windows executable metadata found for {game.name}. Enter an executable address.')

    install_dir = game.install_dir or config.get('installdir') or game.name
    if not safe_relative_path(install_dir):
        raise ValueError('Steam returned an invalid installation directory.')
    common_folder = (game.library / 'steamapps' / 'common'
                     if game.library else steam_common_folders()[0])
    full_path = (common_folder / install_dir / exe_rel_path).resolve()
    if not full_path.is_relative_to(common_folder.resolve()):
        raise ValueError('Steam returned an executable outside the detected library.')
    return {
        'official_name': game.name,
        'app_id': game.app_id,
        'install_dir': install_dir,
        'exe_rel_path': exe_rel_path,
        'full_path': str(full_path),
    }

class DiscordGameQuestCompletionApp(App) :
    
    def on_start(self) :
        Window.set_title('Discord Quest Completer')
        # Window.set_icon(resource_path('icon.png')) # uncomment when compiling to .exe
        self.game_threads = {}
        self.refresh_wiki_catalog()
        self.wiki_refresh_event = Clock.schedule_interval(self.refresh_wiki_catalog, REFRESH_INTERVAL)
        return

    def refresh_wiki_catalog(self, dt=0):
        threading.Thread(target=wiki_catalog.refresh, daemon=True).start()
    
    def build(self) :
        self.layout = Builder.load_string(app_kv)
        self.layout.ids['launch_btn'].bind(on_press = self.launch)
        return self.layout
    
    def show_error(self, message):
        Popup(
            title='Launch Failed',
            content=Label(text=message, text_size=(350, None), halign='center'),
            size=(400, 300),
            size_hint=(None, None),
        ).open()

    def show_game_selection(self, matches, duration, source):
        content = BoxLayout(orientation='vertical', spacing=dp(8), padding=dp(8))
        content.add_widget(Label(text='Select the game you meant to launch.', size_hint_y=None, height=dp(32)))
        scroll = ScrollView(do_scroll_x=False)
        options = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(5))
        options.bind(minimum_height=options.setter('height'))
        scroll.add_widget(options)
        content.add_widget(scroll)
        popup = Popup(title='Choose a Steam game', content=content, size_hint=(0.9, 0.85))

        def select_game(game):
            popup.dismiss()
            self.launch_selected_game(game, duration, source)

        for game in matches:
            location = 'Local library' if game.library else 'Steam store'
            button = Button(
                text=f'{game.name}\nApp ID {game.app_id}  |  {location}',
                size_hint_y=None, height=dp(64), halign='left', valign='middle',
                padding=(dp(10), dp(6)),
            )
            button.bind(size=lambda widget, size: setattr(widget, 'text_size', size))
            button.bind(on_release=lambda widget, entry=game: select_game(entry))
            options.add_widget(button)

        cancel = Button(text='Cancel', size_hint_y=None, height=dp(40))
        cancel.bind(on_release=lambda widget: popup.dismiss())
        content.add_widget(cancel)
        popup.open()

    def launch_selected_game(self, game, duration, source):
        try:
            result = get_game_path(game)
            self.launch_target(Path(result['full_path']).resolve(), duration, source)
        except Exception as error:
            Logger.exception('Launch: Could not start selected game')
            self.show_error(str(error))

    def _launch_app(self, command, created_dirs, found_addr, backup):
        try:
            try:
                subprocess.run(command, check=True)
            finally:
                restore_files(found_addr, backup, created_dirs)
        except (OSError, subprocess.SubprocessError) as error:
            Logger.exception('Launch: Game process or cleanup failed')
            message = str(error)
            Clock.schedule_once(lambda dt: self.show_error(message))

    def launch(self, e=None):
        name = self.layout.ids['name_input'].text.strip()
        address = self.layout.ids['addr_input'].text.strip()
        if not name and not address:
            self.show_error('Enter a game name or executable address.')
            return

        try:
            duration = parse_duration(self.layout.ids['time_input'].text)
            source = Path(resource_path('dqc.exe'))
            if not source.is_file():
                raise FileNotFoundError('The required dqc.exe file is missing.')

            if address:
                target = resolve_manual_address(address)
                self.launch_target(target, duration, source)
            else:
                matches = search_catalog(name)
                if not matches:
                    raise ValueError(f'Could not find "{name}" in the Steam database.')
                if len(matches) == 1:
                    self.launch_selected_game(matches[0], duration, source)
                else:
                    self.show_game_selection(matches, duration, source)
        except Exception as error:
            Logger.exception('Launch: Could not start game process')
            self.show_error(str(error))

    def launch_target(self, target, duration, source):
        if target.suffix.lower() != '.exe' or target.is_dir():
            raise ValueError('Enter a valid executable (.exe) address.')
        if target.exists() and target.samefile(source):
            raise ValueError('Choose an executable address other than dqc.exe.')

        self.game_threads = {
            path: thread for path, thread in self.game_threads.items()
            if thread.is_alive()
        }
        if target in self.game_threads:
            raise ValueError('This executable is already running.')

        created_dirs = mkdir_track(target.parent)
        backup = None
        prepared = False
        try:
            if target.exists():
                candidate = target.with_name(f'{target.stem}.{uuid.uuid4().hex}.backup.exe')
                target.rename(candidate)
                backup = candidate
            prepared = True
            shutil.copy(source, target)
            command = [str(target), str(duration)]
            thread = threading.Thread(
                target=self._launch_app,
                args=(command, created_dirs, target, backup),
            )
            thread.start()
            self.game_threads[target] = thread
        except Exception:
            if prepared:
                restore_files(target, backup, created_dirs)
            else:
                remove_created_dirs(created_dirs)
            raise
    
    def on_stop(self) :
        self.wiki_refresh_event.cancel()
        print('Joining all threads back to main thread...')
        for thread in self.game_threads.values():
            thread.join()
        return
    
    pass


if __name__ == '__main__' :
    app = DiscordGameQuestCompletionApp()
    app.run()
