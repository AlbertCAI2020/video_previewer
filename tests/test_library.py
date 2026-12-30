"""Isolated migration, cache, file matching and queue tests."""
import base64
from contextlib import chdir, closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from database.repository import Repository, SCHEMA
from services.cache import PendingCache, cache_files, read_cache_frames, write_cache
from services.scanner import discover, inspect_paths, moved_files
from services.tasks import DecodeQueue


class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(tmp))

    def test_upgrade_and_reopen(self):
        path = str(Path('素材.avi').absolute())
        with closing(sqlite3.connect('old.db')) as db:
            db.execute('CREATE TABLE videos(uuid TEXT PRIMARY KEY,path TEXT UNIQUE,score INTEGER DEFAULT 0)')
            db.execute('CREATE TABLE favorites(uuid TEXT PRIMARY KEY)')
            db.execute('INSERT INTO favorites VALUES ("legacy")')
            db.execute('INSERT INTO videos VALUES ("legacy",?,88)', (base64.b64encode(path.encode()).decode(),))
            db.commit()
        for _ in range(2):
            with closing(Repository('old.db')) as repo:
                self.assertEqual(repo.conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA)
                self.assertEqual(repo.find_by_path(path)['score'], 88)
                self.assertEqual(repo.conn.execute('SELECT uuid FROM favorites').fetchone()[0], 'legacy')
                self.assertEqual(repo.register([path, path])[0]['uuid'], 'legacy')
                self.assertEqual(len(repo.find_all()), 1)

        with closing(sqlite3.connect('old.db.v0.bak')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT score FROM videos').fetchone()[0], 88)

    def test_relink_rollback(self):
        with closing(Repository('test.db')) as repo:
            a, b, _ = repo.register(['a', 'b', 'c'])
            with self.assertRaises(ValueError):
                repo.relink({a['uuid']: 'new', b['uuid']: 'c'})
            self.assertIsNotNone(repo.find_by_path('a'))
            self.assertIsNone(repo.find_by_path('new'))

    def test_atomic_cache(self):
        uid = 'f98d2201-5183-49ee-9fed-8690479c2c97'
        write_cache(uid, [b'original'])
        pending = PendingCache(uid, [b'changed'])
        self.assertEqual(read_cache_frames(uid), [b'original'])
        pending.publish()
        self.assertEqual(read_cache_frames(uid), [b'changed'])
        Path('cache/notes.txt').touch()
        self.assertEqual(list(cache_files()), [Path('cache') / uid])

    def test_matching_and_content(self):
        root = Path('new').absolute()
        root.mkdir()
        for filename, data in [('a.mp4', b'one'), ('b.avi', b'two'), ('c.mkv', b'one'), ('other.txt', b'one')]:
            (root / filename).write_bytes(data)
        paths, errors = discover([root, root / 'a.mp4'], lambda: False, Mock())
        self.assertEqual((len(paths), errors), (3, 0))
        availability, duplicates = inspect_paths(paths + ['missing'], lambda: False, Mock(), True)
        self.assertFalse(availability['missing'])
        self.assertEqual(duplicates, {str(root / 'a.mp4'), str(root / 'c.mkv')})
        old = Path('gone').absolute()
        rows = [{'uuid': 'x', 'path': str(old / 'a.mp4')}, {'uuid': 'y', 'path': str(old / 'missing.avi')}]
        self.assertEqual(moved_files(rows, old, root, lambda: False, Mock()), {'x': str(root / 'a.mp4')})
        self.assertEqual(discover([root], lambda: True, Mock())[0], [])

    def test_queue_order_and_cancellation(self):
        results = Mock()
        results.stopped.is_set.return_value = False
        queue = DecodeQueue(Mock(), results)
        for name, priority in [('cold', 0), ('visible', 0), ('selected', 2), ('manual', 3), ('manual', 3)]:
            queue.submit({'path': name}, 12, priority)
        self.assertEqual(len(queue.pending), 4)
        for expected in ['manual', 'selected', 'visible', 'cold']:
            queue.dispatch(['visible'])
            self.assertEqual(queue.running.path, expected)
            queue.cancel(expected)
            self.assertTrue(queue.running.stop.is_set())
            queue.running = None
