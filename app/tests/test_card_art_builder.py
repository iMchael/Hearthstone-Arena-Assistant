from contextlib import closing
from io import BytesIO
import sqlite3
import unittest
from unittest.mock import Mock

from PIL import Image

from build_card_strips import Download, _initialize, _payload, _save, build, coverage, equivalent_reprints, select_cards


def picture(size, image_format, color):
    output = BytesIO()
    Image.new('RGBA', size, color).save(output, image_format)
    return output.getvalue()


class CardArtBuilderTests(unittest.TestCase):
    def test_catalog_keeps_historical_cards_and_current_classes(self):
        old = [
            {'id': 'OLD', 'name': 'Historical', 'type': 'MINION', 'collectible': True},
            {'id': 'TOKEN', 'name': 'Created', 'type': 'SPELL'},
            {'id': 'BG', 'name': 'Battlegrounds', 'type': 'MINION', 'set': 'BATTLEGROUNDS'},
        ]
        current = [
            {'id': 'DK', 'name': 'Death Knight', 'type': 'WEAPON', 'collectible': True},
            {'id': 'DH', 'name': 'Demon Hunter', 'type': 'LOCATION', 'collectible': True},
            {'id': 'ENTITY', 'name': 'Entity', 'type': 'ENCHANTMENT', 'collectible': True},
        ]
        self.assertEqual(select_cards([old, current]), {'OLD': 'MINION', 'DK': 'WEAPON', 'DH': 'LOCATION'})
        self.assertEqual(set(select_cards([old, current], include_noncollectible=True)), {'OLD', 'DK', 'DH', 'TOKEN'})

    def test_exact_payload_validates_content_and_keeps_transparency(self):
        full = _payload(picture((256, 384), 'PNG', (88, 43, 128, 192)), 'renders_zhcn')
        with Image.open(BytesIO(full)) as image:
            self.assertEqual(image.size, (256, 384))
            self.assertEqual(image.getpixel((0, 0))[3], 192)
        self.assertIsNone(_payload(picture((256, 384), 'PNG', (0, 0, 0, 0)), 'renders_zhcn'))
        self.assertIsNone(_payload(picture((256, 59), 'WEBP', 'white'), 'strips'))
        self.assertIsNone(_payload(picture((64, 38), 'WEBP', 'purple'), 'strips'))

    def test_missing_strip_uses_same_cards_exact_render_and_resume_skips_downloads(self):
        source = Mock()
        source.fetch.side_effect = lambda _, kind: (
            Download(picture((256, 384), 'WEBP', 'purple'), 'exact') if kind == 'renders_zhcn'
            else Download(None, 'http_404')
        )
        with closing(sqlite3.connect(':memory:')) as database:
            _initialize(database)
            cards, kinds = {'EXAMPLE': 'MINION'}, ('renders_zhcn', 'strips')
            build(database, cards, kinds, source, workers=1)
            report = coverage(database, cards, kinds)
            self.assertEqual(report['gaps'], [])
            self.assertEqual(report['available'], {'renders_zhcn': 1, 'strips': 1, 'strip_fallback': 1})
            self.assertEqual(source.fetch.call_count, 2)
            build(database, cards, kinds, source, workers=1)
            self.assertEqual(source.fetch.call_count, 2)

    def test_missing_images_are_reported_with_no_substituted_full_render(self):
        source = Mock()
        source.fetch.return_value = Download(None, 'http_404')
        with closing(sqlite3.connect(':memory:')) as database:
            _initialize(database)
            cards, kinds = {'UNKNOWN': 'SPELL'}, ('renders_zhcn', 'strips')
            build(database, cards, kinds, source, workers=1)
            self.assertEqual(coverage(database, cards, kinds)['gaps'], [{
                'id': 'UNKNOWN', 'type': 'SPELL',
                'missing': {'renders_zhcn': 'http_404', 'strips': 'http_404'},
            }])
            self.assertEqual(source.fetch.call_count, 3)
            build(database, cards, kinds, source, workers=1)
            self.assertEqual(source.fetch.call_count, 3)

    def test_only_confirmed_equivalent_reprint_can_borrow_a_missing_render(self):
        base = {'id': 'X', 'dbfId': 1, 'name': 'Same card', 'text': 'Card effect', 'type': 'SPELL',
                'cost': 1, 'set': 'FIRST'}
        core = {**base, 'id': 'CORE_X', 'dbfId': 2, 'set': 'CORE_HIDDEN', 'howToEarn': 'Reach a level'}
        changed = {**base, 'id': 'VAN_X', 'dbfId': 3, 'cost': 2}
        cards = {core['id']: 'SPELL', changed['id']: 'SPELL'}
        reprints = equivalent_reprints([[base, core, changed]], cards)
        self.assertEqual(reprints, {'CORE_X': 'X'})
        with closing(sqlite3.connect(':memory:')) as database:
            _initialize(database)
            kinds = ('renders_zhcn', 'strips')
            for kind, size in zip(kinds, ((256, 388), (256, 59))):
                _save(database, 'X', kind, Download(picture(size, 'WEBP', 'blue'), 'exact'))
                _save(database, 'CORE_X', kind, Download(None, 'http_404'))
                _save(database, 'VAN_X', kind, Download(None, 'http_404'))
            original_strip = picture((256, 59), 'WEBP', 'purple')
            _save(database, 'CORE_X', 'strips', Download(original_strip, 'exact'))
            source = Mock()
            build(database, cards, kinds, source, workers=1, offline=True, reprints=reprints)
            report = coverage(database, cards, kinds)
            self.assertEqual(report['equivalent_reprints'], [
                {'id': 'CORE_X', 'source_id': 'X', 'variant': 'renders_zhcn'}
            ])
            self.assertEqual([row['id'] for row in report['gaps']], ['VAN_X'])
            self.assertEqual(database.execute('SELECT image FROM strips WHERE card_id=?', ('CORE_X',)).fetchone(),
                             (original_strip,))
            source.fetch.assert_not_called()

    def test_missing_render_requests_larger_exact_illustration_even_with_a_strip(self):
        source = Mock()
        source.fetch.side_effect = lambda _, kind: (Download(None, 'http_404') if kind == 'renders_zhcn'
                                                   else Download(picture((256, 256), 'WEBP', 'blue'), 'exact'))
        with closing(sqlite3.connect(':memory:')) as database:
            _initialize(database)
            _save(database, 'SKIN', 'strips', Download(picture((256, 59), 'WEBP', 'blue'), 'exact'))
            build(database, {'SKIN': 'HERO'}, ('renders_zhcn', 'strips'), source, workers=1)
            self.assertEqual(database.execute('SELECT card_id FROM portraits').fetchone(), ('SKIN',))
            self.assertEqual(database.execute('SELECT card_id FROM renders_zhcn').fetchall(), [])


if __name__ == '__main__':
    unittest.main()
