"""Read-only discovery of local Steam installations and library folders."""

import os
from pathlib import Path

import vdf

try:
    import winreg
except ImportError:
    winreg = None


def registry_steam_paths():
    if winreg is None:
        return

    locations = [(winreg.HKEY_CURRENT_USER, 0, 'SteamPath')]
    locations.extend(
        (winreg.HKEY_LOCAL_MACHINE, view, 'InstallPath')
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY)
    )
    for hive, view, name in locations:
        try:
            with winreg.OpenKey(hive, r'Software\Valve\Steam', 0,
                                winreg.KEY_READ | view) as key:
                value, _ = winreg.QueryValueEx(key, name)
        except OSError:
            continue
        if isinstance(value, str) and value.strip():
            yield Path(os.path.expandvars(value))


def find_steam_installation():
    """Return the first valid Steam installation, or None."""
    candidates = list(registry_steam_paths())
    for variable in ('ProgramFiles(x86)', 'ProgramFiles'):
        if directory := os.environ.get(variable):
            candidates.append(Path(directory) / 'Steam')

    for candidate in candidates:
        if candidate.is_absolute() and (candidate / 'steam.exe').is_file():
            return candidate.resolve()
    return None


def find_library_folders(installation=None):
    """Return existing Steam library roots, with the primary library first."""
    if installation is None:
        installation = find_steam_installation()
    if installation is None:
        return []

    installation = Path(installation).resolve()
    candidates = [installation]
    config = installation / 'steamapps' / 'libraryfolders.vdf'
    try:
        with config.open(encoding='utf-8-sig') as file:
            data = vdf.load(file)
    except (OSError, UnicodeError, SyntaxError):
        data = {}

    libraries = data.get('libraryfolders', data.get('LibraryFolders', {}))
    if isinstance(libraries, dict):
        for index, entry in libraries.items():
            if not index.isdecimal():
                continue
            path = entry.get('path') if isinstance(entry, dict) else entry
            if isinstance(path, str) and path.strip():
                candidate = Path(path)
                if candidate.is_absolute():
                    candidates.append(candidate)

    result = []
    for candidate in candidates:
        try:
            candidate = candidate.resolve()
            if (candidate / 'steamapps').is_dir() and candidate not in result:
                result.append(candidate)
        except (OSError, ValueError, RuntimeError):
            continue
    return result


if __name__ == '__main__':
    installation = find_steam_installation()
    if installation is None:
        print('Steam installation not found.')
    else:
        print(f'Steam installation: {installation}')
        print('Steam libraries:')
        for library in find_library_folders(installation):
            print(f'  {library}')
