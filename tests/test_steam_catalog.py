import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests
import vdf

import steam_catalog as catalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.library = Path(temporary.name)
        (self.library / 'steamapps').mkdir()
        libraries = patch.object(catalog, 'find_library_folders', return_value=[self.library])
        libraries.start()
        self.addCleanup(libraries.stop)

    def manifest(self, app_id, name, install_dir=None):
        path = self.library / 'steamapps' / f'appmanifest_{app_id}.acf'
        state = {'appid': str(app_id), 'name': name}
        if install_dir is not None:
            state['installdir'] = install_dir
        path.write_text(vdf.dumps({'AppState': state}, pretty=True), encoding='utf-8')

    def test_exact_local_match_first(self):
        self.manifest(123, 'Example Adventure')
        self.manifest(456, 'Example', 'ExampleFolder')
        with patch.object(catalog.requests, 'get') as request:
            request.return_value.json.return_value = {'items': [
                {'id': 456, 'name': 'Example'},
                {'id': 789, 'name': 'Example Online'},
            ]}
            matches = catalog.search_catalog('  eXample  ')
            request.assert_called_once()
        self.assertEqual(matches, [
            catalog.CatalogEntry(456, 'Example', 'local manifest', self.library, 'ExampleFolder'),
            catalog.CatalogEntry(123, 'Example Adventure', 'local manifest', self.library),
            catalog.CatalogEntry(789, 'Example Online', 'public store'),
        ])

    def test_local_matches_available_when_public_store_unavailable(self):
        self.manifest(123, 'Example')
        with patch.object(catalog.requests, 'get', side_effect=requests.Timeout):
            self.assertEqual(catalog.search_catalog('Example'), [
                catalog.CatalogEntry(123, 'Example', 'local manifest', self.library),
            ])

    def test_invalid_manifests_are_skipped(self):
        (self.library / 'steamapps' / 'appmanifest_9.acf').write_text('"AppState"\n{', encoding='utf-8')
        self.manifest(10, 'Example')
        self.assertEqual(catalog.search_local_catalog('Example'), [catalog.CatalogEntry(10, 'Example', 'local manifest', self.library)])

    def test_public_fallback_uses_encoded_query(self):
        with patch.object(catalog.requests, 'get') as request:
            request.return_value.json.return_value = {'items': [
                {'id': 123, 'name': 'Example & Co'},
                {'id': 456},
                None,
            ]}
            matches = catalog.search_catalog('Example & Co')
            request.assert_called_once_with(
                'https://store.steampowered.com/api/storesearch/',
                params={'term': 'Example & Co', 'l': 'english', 'cc': 'US'},
                timeout=15,
            )
            request.return_value.raise_for_status.assert_called_once()
        self.assertEqual(matches, [catalog.CatalogEntry(123, 'Example & Co', 'public store')])

    def test_no_matches(self):
        with patch.object(catalog.requests, 'get') as request:
            request.return_value.json.return_value = {'items': []}
            self.assertEqual(catalog.search_catalog('Missing'), [])

    def test_blank_query(self):
        with patch.object(catalog.requests, 'get') as request:
            with self.assertRaises(ValueError):
                catalog.search_catalog('  ')
            request.assert_not_called()

    def test_public_store_unavailable(self):
        with patch.object(catalog.requests, 'get', side_effect=requests.Timeout):
            with self.assertRaises(requests.Timeout):
                catalog.search_catalog('Missing')

    def test_malformed_store_response(self):
        with patch.object(catalog.requests, 'get') as request:
            request.return_value.json.return_value = {'items': None}
            with self.assertRaises(ValueError):
                catalog.search_catalog('Missing')
