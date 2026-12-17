"""Build and read the versioned, bundled Arena catalog without a network dependency."""

from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3


SCHEMA = 1


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def build_catalog(source, output):
    """Convert the verified source snapshot into a SQLite release resource."""
    source, output = Path(source), Path(output)
    with gzip.open(source, 'rt', encoding='utf-8') as stream:
        snapshot = json.load(stream)
    temporary = output.with_suffix('.build.sqlite3')
    temporary.unlink(missing_ok=True)
    try:
        with closing(sqlite3.connect(temporary)) as db, db:
            db.executescript('''
                CREATE TABLE metadata (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE cards (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, name_en TEXT, cost INTEGER, payload TEXT NOT NULL
                );
                CREATE INDEX cards_name ON cards(name);
                CREATE INDEX cards_name_en ON cards(name_en);
                CREATE TABLE stats (
                    card_id TEXT NOT NULL, class_name TEXT, mode TEXT, source TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE INDEX stats_context ON stats(card_id, class_name, mode);
            ''')
            db.execute(f'PRAGMA user_version = {SCHEMA}')
            db.executemany('INSERT INTO metadata VALUES (?, ?)',
                           [(key, _encode(value)) for key, value in snapshot['metadata'].items()])
            db.executemany('INSERT INTO cards VALUES (?, ?, ?, ?, ?)',
                           [(card['id'], card['name'], card.get('name_en'), card.get('cost'), _encode(card))
                            for card in snapshot['cards']])
            db.executemany('INSERT INTO stats VALUES (?, ?, ?, ?, ?)',
                           [(row['id'], row.get('class_name'), row.get('mode'), row['source'], _encode(row))
                            for row in snapshot['stats']])
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def read_catalog(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA:
            raise ValueError('离线卡牌数据库版本与助手不匹配。')
        return {
            'metadata': {key: json.loads(payload) for key, payload in db.execute('SELECT key, payload FROM metadata')},
            'cards': [json.loads(row[0]) for row in db.execute('SELECT payload FROM cards ORDER BY rowid')],
            'stats': [json.loads(row[0]) for row in db.execute('SELECT payload FROM stats ORDER BY rowid')],
        }


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='构建竞技场助手的离线卡牌与评分数据库')
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build_catalog(args.source, args.output)
