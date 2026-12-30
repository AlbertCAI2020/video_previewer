"""SQLite library. Each owner keeps one connection on its own thread."""
import base64
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import uuid

CACHE_DB = 'cache.db'
SCHEMA = 1
MEDIA = ('file_size', 'mtime_ns', 'duration', 'width', 'height', 'fps', 'codec',
         'cache_version', 'snapshot_count')


def path_key(path):
    return os.path.normcase(os.path.abspath(path))


def encode(path):
    return base64.b64encode(str(path).encode('utf-8')).decode('ascii')


def decode(value):
    return base64.b64decode(value).decode('utf-8')


def record(row):
    if row is None:
        return None
    data = dict(row)
    data['path'] = decode(data['path'])
    return data


class Repository:
    def __init__(self, repo_file):
        self.conn = sqlite3.connect(repo_file)
        self.conn.row_factory = sqlite3.Row
        try:
            self.migrate()
        except Exception:
            self.close()
            raise

    def migrate(self):
        version = self.conn.execute('PRAGMA user_version').fetchone()[0]
        if version > SCHEMA:
            raise RuntimeError('视频库版本较新，请使用新版映格打开。')
        if version == SCHEMA:
            return
        filename = self.conn.execute('PRAGMA database_list').fetchone()[2]
        if filename and self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='videos'").fetchone():
            backup = Path(filename + '.v0.bak')
            if not backup.exists():
                with closing(sqlite3.connect(':memory:')) as copy:
                    self.conn.backup(copy)
                    with backup.open('xb') as output:
                        output.write(copy.serialize())
        with self.conn as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('PRAGMA user_version').fetchone()[0] == SCHEMA:
                return
            db.execute('''CREATE TABLE IF NOT EXISTS videos (
                uuid TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, score INTEGER DEFAULT 0)''')
            db.execute('CREATE TABLE IF NOT EXISTS favorites (uuid TEXT PRIMARY KEY)')
            db.execute('ALTER TABLE videos ADD COLUMN path_key TEXT')
            db.execute('ALTER TABLE videos ADD COLUMN position INTEGER DEFAULT 0')
            for name in MEDIA:
                kind = {'fps': 'REAL', 'codec': 'TEXT'}.get(name, 'INTEGER')
                db.execute(f'ALTER TABLE videos ADD COLUMN {name} {kind}')
            # Keep all pre-existing aliases and their ratings. New imports reuse the first.
            rows = db.execute('SELECT path, uuid FROM videos').fetchall()
            db.executemany('UPDATE videos SET path_key=? WHERE uuid=?',
                           ((encode(path_key(decode(p))), uid) for p, uid in rows))
            db.execute('CREATE INDEX videos_path_key ON videos(path_key)')
            db.execute(f'PRAGMA user_version={SCHEMA}')

    def close(self):
        self.conn.close()

    def find_by_uuid(self, uid):
        return record(self.conn.execute('SELECT * FROM videos WHERE uuid=?', (uid,)).fetchone())

    def find_by_path(self, path):
        return record(self.conn.execute(
            'SELECT * FROM videos WHERE path_key=? ORDER BY path=? DESC LIMIT 1',
            (encode(path_key(path)), encode(path))).fetchone())

    def history_page(self, after, limit):
        rows = self.conn.execute('SELECT rowid AS sequence, * FROM videos WHERE rowid>? ORDER BY rowid LIMIT ?',
                                 (after, limit))
        return [record(row) for row in rows]

    def find_all(self):
        return [record(row) for row in self.conn.execute('SELECT * FROM videos ORDER BY rowid')]

    def register(self, paths):
        rows, seen = [], set()
        with self.conn as db:
            db.execute('BEGIN IMMEDIATE')
            for path in paths:
                key = path_key(path)
                if key in seen:
                    continue
                seen.add(key)
                row = self.find_by_path(path)
                if row is None:
                    uid = str(uuid.uuid4())
                    db.execute('INSERT INTO videos(uuid,path,path_key) VALUES(?,?,?)',
                               (uid, encode(path), encode(key)))
                    row = self.find_by_uuid(uid)
                rows.append(row)
        return rows

    def update_score(self, uid, score):
        with self.conn as db:
            db.execute('UPDATE videos SET score=? WHERE uuid=?', (score, uid))

    def update_position(self, uid, position):
        with self.conn as db:
            db.execute('UPDATE videos SET position=? WHERE uuid=?', (position, uid))

    def update_media(self, uid, path, metadata):
        assignments = ','.join(f'{field}=?' for field in MEDIA)
        with self.conn as db:
            return db.execute(f'UPDATE videos SET {assignments} WHERE uuid=? AND path=?',
                              [metadata[k] for k in MEDIA] + [uid, encode(path)]).rowcount

    def invalidate(self, uid):
        with self.conn as db:
            self.clear_metadata(db, uid)

    @staticmethod
    def clear_metadata(db, uid):
        clear = ','.join(f'{key}=NULL' for key in MEDIA if key != 'cache_version')
        db.execute(f'UPDATE videos SET position=0,{clear},cache_version=-1 WHERE uuid=?', (uid,))

    def relink(self, changes):
        with self.conn as db:
            db.execute('BEGIN IMMEDIATE')
            for uid, path in changes.items():
                other = self.find_by_path(path)
                if other and other['uuid'] != uid:
                    raise ValueError(f'目标路径已在视频库中：{path}')
                self.clear_metadata(db, uid)
                db.execute('UPDATE videos SET path=?,path_key=? WHERE uuid=?',
                           (encode(path), encode(path_key(path)), uid))

    def delete(self, uid):
        with self.conn as db:
            db.execute('DELETE FROM favorites WHERE uuid=?', (uid,))
            db.execute('DELETE FROM videos WHERE uuid=?', (uid,))
