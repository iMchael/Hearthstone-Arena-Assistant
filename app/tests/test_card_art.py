import sqlite3
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import arena_card_art as art


def png(color, size):
    image = Image.new('RGBA', size, color)
    buffer = BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


class PackPathTests(unittest.TestCase):
    def test_release_source_and_executable_share_one_art_pack(self):
        with TemporaryDirectory() as temp:
            release = Path(temp)
            bundled = release / 'app' / 'data' / 'card-strips.sqlite3'
            shared = release / 'release' / 'data' / 'card-art.sqlite3'
            executable = str(release / 'release' / 'ArenaDraftCompanion.exe')
            with (patch.object(art, 'PACKAGED', bundled),
                  patch.object(sys, 'frozen', False, create=True)):
                self.assertEqual(art._art_paths(), (bundled.with_name('card-art.sqlite3'), shared, bundled))
            with (patch.object(art, 'PACKAGED', bundled),
                  patch.object(sys, 'frozen', True, create=True),
                  patch.object(sys, 'executable', executable)):
                self.assertEqual(art._art_paths(), (shared, bundled.with_name('card-art.sqlite3'), bundled))


class CardArtTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.primary, self.bundled = (Path(temporary.name) / filename for filename in
                                      ('card-art.sqlite3', 'card-strips.sqlite3'))
        self.enterContext(patch.object(art, '_art_paths', return_value=(self.primary, self.bundled)))
        for loader in (art.load_strip, art.load_card, art.load_card_render):
            loader.cache_clear()
            self.addCleanup(loader.cache_clear)
        self.addCleanup(self.close_catalogs)

    def close_catalogs(self):
        for path in (self.primary, self.bundled):
            if catalog := art._catalog(path):
                catalog[0].close()
        art._catalog.cache_clear()

    @staticmethod
    def write(path, **tables):
        with closing(sqlite3.connect(path)) as connection, connection:
            for name, rows in tables.items():
                value_column = 'target_id TEXT' if name == 'asset_aliases' else 'image BLOB'
                connection.execute(f'CREATE TABLE {name} (card_id TEXT PRIMARY KEY, {value_column})')
                connection.executemany(f'INSERT INTO {name} VALUES (?, ?)', rows)

    def test_external_pack_enriches_bundled_catalog_and_survives_a_corrupt_image(self):
        self.write(self.primary, strips=[('both', b'damaged'), ('portrait', png('white', (70, 20)))],
                   portraits=[('portrait', png('green', (48, 48)))])
        self.write(self.bundled, strips=[('both', png('blue', (72, 19)))])
        self.assertEqual((0, 0, 255, 255), art.load_strip('both').getpixel((2, 3)))
        self.assertEqual((48, 48), art.load_strip('portrait').size)
        self.assertIsNone(art.load_strip('missing'))
        self.assertIsNone(art.load_card_render('missing'))

    def test_strip_can_be_generated_from_an_exact_render(self):
        image = Image.new('RGBA', (100, 150), 'red')
        ImageDraw.Draw(image).rectangle((20, 22, 80, 73), fill='navy')
        buffer = BytesIO()
        image.save(buffer, 'PNG')
        self.write(self.primary, renders_zhcn=[('render', buffer.getvalue())])
        self.assertEqual((100, 150), art.load_card_render('render').size)
        strip = art.load_strip('render')
        self.assertEqual((56, 46), strip.size)
        self.assertEqual((0, 0, 128, 255), strip.getpixel((20, 20)))
        self.assertEqual(strip.tobytes(), art.load_card('render').tobytes())

    def test_aliases_fill_illustrations_but_keep_printed_card_details_exact(self):
        self.write(self.primary, asset_aliases=[('duplicate', 'original')],
                   strips=[('original', png('red', (72, 19)))],
                   portraits=[('CORE_original', png('purple', (64, 64)))],
                   renders_zhcn=[('original', png('navy', (80, 120)))])
        self.assertEqual((72, 19), art.load_strip('duplicate').size)
        self.assertEqual((64, 64), art.load_strip('CORE_original').size)
        self.assertEqual((72, 19), art.load_strip('VAN_original').size)
        self.assertIsNotNone(art.load_card('duplicate'))
        self.assertIsNotNone(art.load_card_render('original'))
        self.assertIsNone(art.load_card_render('duplicate'))
        self.assertIsNone(art.load_card_render('CORE_original'))
