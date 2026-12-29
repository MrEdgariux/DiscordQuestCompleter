"""Read-only Steam catalog search using local manifests and the public store."""

import argparse
from dataclasses import dataclass
from pathlib import Path

import requests
import vdf

from steam_libraries import find_library_folders


@dataclass(frozen=True)
class CatalogEntry:
    app_id: int
    name: str
    source: str
    library: Path | None = None
    install_dir: str | None = None


def search_local_catalog(query):
    matches = {}
    for library in find_library_folders():
        for manifest in (library / 'steamapps').glob('appmanifest_*.acf'):
            try:
                with manifest.open(encoding='utf-8-sig') as file:
                    state = vdf.load(file).get('AppState', {})
                if not isinstance(state, dict):
                    continue
                app_id = int(state['appid'])
                name = state['name']
                install_dir = state.get('installdir')
            except (OSError, UnicodeError, SyntaxError, KeyError, TypeError, ValueError):
                continue
            if app_id > 0 and isinstance(name, str) and query.casefold() in name.casefold():
                matches.setdefault(app_id, CatalogEntry(
                    app_id, name, 'local manifest', library,
                    install_dir if isinstance(install_dir, str) and install_dir.strip() else None,
                ))
    return sorted(matches.values(), key=lambda entry: (entry.name.casefold() != query.casefold(), entry.name.casefold()))


def search_public_catalog(query):
    response = requests.get(
        'https://store.steampowered.com/api/storesearch/',
        params={'term': query, 'l': 'english', 'cc': 'US'},
        timeout=15,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not isinstance(data.get('items'), list):
        raise ValueError('Unexpected response from the Steam store catalog.')

    entries = []
    for item in data['items']:
        if not isinstance(item, dict):
            continue
        app_id = item.get('id')
        name = item.get('name')
        if type(app_id) is int and app_id > 0 and isinstance(name, str) and name.strip():
            entries.append(CatalogEntry(app_id, name, 'public store'))
    return entries


def search_catalog(query):
    """Combine local and public matches, retaining local installation details."""
    query = query.strip()
    if not query:
        raise ValueError('Enter a game name to search for.')
    local_entries = search_local_catalog(query)
    try:
        public_entries = search_public_catalog(query)
    except (requests.RequestException, ValueError):
        if not local_entries:
            raise
        return local_entries

    matches = {entry.app_id: entry for entry in local_entries}
    for entry in public_entries:
        matches.setdefault(entry.app_id, entry)
    return sorted(matches.values(), key=lambda entry: entry.name.casefold() != query.casefold())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('query', help='Game name or part of a game name')
    args = parser.parse_args()
    try:
        entries = search_catalog(args.query)
    except (requests.RequestException, ValueError) as error:
        parser.exit(1, f'Steam catalog lookup failed: {error}\n')
    if not entries:
        print('No matching games found.')
    for entry in entries:
        print(f'{entry.app_id}: {entry.name} ({entry.source})')


if __name__ == '__main__':
    main()
