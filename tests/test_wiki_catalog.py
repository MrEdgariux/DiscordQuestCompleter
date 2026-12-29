import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

import wiki_catalog


class WikiCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.seed = self.root / 'seed.csv'
        self.seed.write_text('game_name,exe_path\nEXODUS,..\\EXODUS Demo\\Exodus.exe\n', encoding='utf-8')
        self.cache = self.root / 'cache.json'
        self.catalog = wiki_catalog.WikiCatalog(self.cache, self.seed)

    def test_parser_handles_links_and_multiple_paths(self):
        result = wiki_catalog.parse_wiki_markdown(
            '## [Example](https://example.com)\n`..\\Example\\game.exe`\n'
            '`..\\Example\\bin\\game.exe`\n\n**Other**\n`..\\Other\\other.exe`'
        )
        self.assertEqual(result, {
            'example': ['Example\\game.exe', 'Example\\bin\\game.exe'],
            'other': ['Other\\other.exe'],
        })

    def test_refresh_persists_and_respects_interval(self):
        entries = {'exodus': ['Demo\\game.exe']}
        with patch.object(wiki_catalog, 'fetch_wiki_entries', return_value=entries) as fetch:
            self.catalog.refresh()
            self.catalog.refresh()
            fetch.assert_called_once()
        self.assertEqual(json.loads(self.cache.read_text(encoding='utf-8'))['entries'], entries)
        reloaded = wiki_catalog.WikiCatalog(self.cache, self.seed)
        with patch.object(wiki_catalog, 'fetch_wiki_entries') as fetch:
            self.assertEqual(reloaded.reported_paths('EXODUS'), ('Demo\\game.exe',))
            fetch.assert_not_called()

    def test_stale_catalog_kept_when_refresh_fails(self):
        with patch.object(wiki_catalog, 'fetch_wiki_entries', side_effect=requests.HTTPError('403')) as fetch:
            self.assertEqual(self.catalog.reported_paths('EXODUS'), ('EXODUS Demo\\Exodus.exe',))
            self.catalog.refresh()
            fetch.assert_called_once()
        self.assertFalse(self.cache.exists())

    def test_reports_only_existing_local_files(self):
        primary = self.root / 'primary'
        secondary = self.root / 'secondary'
        target = secondary / 'EXODUS Demo' / 'Exodus.exe'
        target.parent.mkdir(parents=True)
        with patch.object(wiki_catalog, 'fetch_wiki_entries', side_effect=requests.Timeout):
            self.assertEqual(self.catalog.installed_paths('EXODUS', [primary, secondary]), [])
            self.assertEqual(self.catalog.paths_in_library('EXODUS', primary),
                             [primary / 'EXODUS Demo' / 'Exodus.exe'])
            target.touch()
            self.assertEqual(self.catalog.installed_paths('EXODUS', [primary, secondary]), [target])
            self.assertEqual(self.catalog.installed_paths('Metro Exodus', [primary, secondary]), [])

    def test_unsafe_wiki_paths_rejected(self):
        for path in ('C:\\Windows\\cmd.exe', '..\\..\\cmd.exe', '\\cmd.exe', 'foo.exe:stream', 'foo.txt'):
            self.assertIsNone(wiki_catalog.wiki_relative_path(path))


if __name__ == '__main__':
    unittest.main()
