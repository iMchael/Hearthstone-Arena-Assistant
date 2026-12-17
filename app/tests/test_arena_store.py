import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena_store import build_catalog, read_catalog


class CatalogTests(unittest.TestCase):
    def test_bundled_snapshot_round_trip_preserves_every_field(self):
        root = Path(__file__).resolve().parents[1]
        source = root / 'data' / 'snapshot.json.gz'
        with gzip.open(source, 'rt', encoding='utf-8') as file:
            original = json.load(file)
        with TemporaryDirectory() as folder:
            catalog = Path(folder) / '离线数据 #1.sqlite3'
            build_catalog(source, catalog)
            self.assertEqual(read_catalog(catalog), original)
