"""Read-only community path catalog for resolving executable paths."""

import csv
import json
import logging
import os
import re
import sys
import threading
import time
import unicodedata
from pathlib import Path, PureWindowsPath

import requests


WIKI_URL = 'https://www.reddit.com/r/DiscordQuests/wiki/game-index/'
REFRESH_INTERVAL = 6 * 60 * 60
LOGGER = logging.getLogger(__name__)


def title_key(title):
    title = title.replace('™', '').replace('®', '')
    return ' '.join(unicodedata.normalize('NFKC', title).casefold().split())


def wiki_relative_path(value):
    if not isinstance(value, str):
        return None
    path = PureWindowsPath(value.strip())
    parts = path.parts[1:] if path.parts[:1] == ('..',) else path.parts
    if not parts or path.anchor or '..' in parts or path.suffix.casefold() != '.exe':
        return None
    if any(':' in part or part.endswith(('.', ' ')) or PureWindowsPath(part).is_reserved()
           for part in parts):
        return None
    return str(PureWindowsPath(*parts))


def add_entry(entries, title, raw_path):
    path = wiki_relative_path(raw_path)
    key = title_key(title)
    if path and key:
        paths = entries.setdefault(key, [])
        if path not in paths:
            paths.append(path)


def parse_wiki_markdown(markdown):
    entries = {}
    title = ''
    for line in markdown.splitlines():
        line = line.strip()
        if not line:
            continue
        paths = re.findall(r'`([^`]+)`', line)
        heading = line.split('`', 1)[0].strip('#* ')
        if heading:
            title = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', heading).strip('* ')
        if paths:
            for path in paths:
                add_entry(entries, title, path)
    if not entries:
        raise ValueError('The Reddit wiki did not contain recognizable path entries.')
    return entries


def read_seed(path):
    entries = {}
    try:
        with path.open(encoding='utf-8-sig', newline='') as file:
            for row in csv.DictReader(file):
                add_entry(entries, row['game_name'], row['exe_path'])
    except (OSError, KeyError, UnicodeError, csv.Error) as error:
        LOGGER.warning('Could not read the wiki snapshot: %s', error)
    return entries


def fetch_wiki_entries():
    headers = {'User-Agent': 'DiscordQuestCompleter/1.0 (read-only wiki catalog)'}
    token = os.environ.get('DQC_REDDIT_ACCESS_TOKEN')
    if token:
        url = 'https://oauth.reddit.com/r/DiscordQuests/wiki/game-index'
        headers['Authorization'] = f'Bearer {token}'
    else:
        url = WIKI_URL.rstrip('/') + '.json'
    response = requests.get(url, headers=headers, params={'raw_json': 1}, timeout=15)
    response.raise_for_status()
    markdown = response.json().get('data', {}).get('content_md')
    if not isinstance(markdown, str):
        raise ValueError('Reddit returned no wiki Markdown.')
    return parse_wiki_markdown(markdown)


class WikiCatalog:
    def __init__(self, cache_path, seed_path):
        self.cache_path = Path(cache_path)
        self.entries = read_seed(Path(seed_path))
        self.last_attempt = 0
        self.lock = threading.Lock()
        try:
            with self.cache_path.open(encoding='utf-8') as file:
                cache = json.load(file)
            cached = {}
            for title, paths in cache['entries'].items():
                for path in paths:
                    add_entry(cached, title, path)
            if cached:
                self.entries = cached
                self.last_attempt = float(cache['refreshed_at'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def refresh(self):
        with self.lock:
            now = time.time()
            if now - self.last_attempt < REFRESH_INTERVAL:
                return
            self.last_attempt = now
            try:
                entries = fetch_wiki_entries()
            except (requests.RequestException, ValueError, TypeError, AttributeError) as error:
                LOGGER.warning('Wiki refresh failed; retaining previous catalog: %s', error)
                return

            self.entries = entries
            try:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self.cache_path.with_suffix('.tmp')
                temporary.write_text(json.dumps({'refreshed_at': now, 'entries': entries}, ensure_ascii=False), encoding='utf-8')
                temporary.replace(self.cache_path)
            except OSError as error:
                LOGGER.warning('Could not save refreshed wiki catalog: %s', error)

    def reported_paths(self, title):
        self.refresh()
        return tuple(self.entries.get(title_key(title), ()))

    def paths_in_library(self, title, common_folder, install_dir=None):
        candidates = []
        root = common_folder.resolve()
        locations = [root]
        if install_dir:
            locations.append(root / install_dir)
        for raw_path in self.reported_paths(title):
            relative = wiki_relative_path(raw_path)
            if not relative:
                continue
            parts = PureWindowsPath(relative).parts
            for location in locations:
                try:
                    path = location.joinpath(*parts).resolve()
                    if path.is_relative_to(root) and path not in candidates:
                        candidates.append(path)
                except (OSError, RuntimeError, ValueError):
                    continue
        return candidates

    def installed_paths(self, title, common_folders, install_dir=None):
        candidates = []
        for folder in common_folders:
            for path in self.paths_in_library(title, folder, install_dir):
                try:
                    if path.is_file() and path not in candidates:
                        candidates.append(path)
                except OSError:
                    continue
        return candidates


def default_catalog():
    cache_root = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'DiscordQuestCompleter'
    resource_root = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))
    return WikiCatalog(cache_root / 'wiki-paths.json', resource_root / 'wiki_paths_seed.csv')
