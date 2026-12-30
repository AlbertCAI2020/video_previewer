"""Exercise actual Qt signal delivery and Windows video I/O in temporary libraries."""
from contextlib import chdir
from pathlib import Path
from threading import Event
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PySide6.QtCore import QEventLoop, QTimer, Qt, QMimeData, QUrl, QPointF
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from yingge import Player


def clip(name, color=80):
    path = str(Path(name).absolute())
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*'MJPG'), 10, (96, 64))
    assert writer.isOpened()
    for _ in range(80):
        writer.write(np.full((64, 96, 3), color, np.uint8))
    writer.release()
    return path


class Workflows(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(tmp))
        self.window()

    def window(self):
        self.w = Player()
        self.w.show()
        self.addCleanup(self.shutdown, self.w)

    def shutdown(self, window):
        window.close()
        for pool in window.pools:
            self.assertTrue(pool.waitForDone(5000))
        self.app.processEvents()

    def wait(self, condition, timeout=6500):
        if condition():
            return
        loop = QEventLoop()
        poll = QTimer()
        poll.timeout.connect(lambda: loop.quit() if condition() else None)
        poll.start(20)
        QTimer.singleShot(timeout, loop, loop.quit)
        loop.exec()
        poll.stop()
        self.assertTrue(condition(), 'Timed out waiting for Qt job')

    def test_progress_only_visible_during_work(self):
        w = self.w
        QTest.qWait(5000)  # Wait beyond Qt's default four-second auto-show delay.
        self.assertFalse(w.progress.isVisible())
        w.scan([clip('progress.avi')])
        self.assertTrue(w.progress.isVisible())
        self.assertTrue(w.progress.labelText())
        self.wait(lambda: w.operation is None and len(w.items) == 1)
        self.assertFalse(w.progress.isVisible())

    def test_import_case_rating_sort_remove(self):
        w = self.w
        path = clip('Zulu.avi')
        other = clip('Alpha.avi')
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(Path.cwd())), QUrl.fromLocalFile(path)])
        args = (QPointF(30, 30), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
        enter = QDragEnterEvent(*args)
        self.app.sendEvent(w, enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(*args)
        self.app.sendEvent(w, drop)
        self.assertTrue(drop.isAccepted())
        self.wait(lambda: w.operation is None and len(w.items) == 2)
        w.add([path, path.upper()])
        self.assertEqual(len(w.repo.find_all()), 2)
        w.list.setCurrentItem(w.items[path])
        with patch.object(w.repo, 'update_score', wraps=w.repo.update_score) as update:
            w.rating.setSliderDown(True)
            for value in range(90):
                w.rating.setValue(value)
            w.rating.setSliderDown(False)
            self.assertEqual(update.call_count, 1)
        w.order.setCurrentIndex(1)
        self.assertIs(w.list.item(0), w.items[path])
        w.order.setCurrentIndex(4)
        self.assertIs(w.list.item(0), w.items[other])
        w.mode.setCurrentIndex(2)
        w.rating.setValue(0)
        self.assertEqual(w.count.text(), '0')
        w.mode.setCurrentIndex(0)
        w.list.setCurrentItem(w.items[path])
        w.star()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            w.remove_current()
        self.assertTrue(Path(path).exists())
        self.assertIsNone(w.repo.find_by_path(path))
        self.assertFalse(w.favorites)
        self.assertEqual(w.current.path, other)

    def test_relink_queued_work_and_missing_filter(self):
        w = self.w
        old = str(Path('old.avi').absolute())
        new = clip('new.avi')
        release = Event()
        w.pool.start(lambda: release.wait(5))
        try:
            w.add([clip('first.avi'), old])
            w.list.setCurrentItem(w.items[old])
            w.rating.setValue(77)
            uid = w.current.uid
            w.mode.setCurrentIndex(3)
            self.wait(lambda: w.operation is None and w.count.text() == '1')
            w.apply_changes({uid: new})
            self.assertEqual(w.count.text(), '0')
        finally:
            release.set()
        w.mode.setCurrentIndex(0)
        w.list.setCurrentItem(w.items[new])
        self.wait(lambda: w.queue.running is None and len(w.snaps.tiles) == 12)
        self.assertIsNone(w.repo.find_by_path(old))
        self.assertEqual(w.repo.find_by_path(new)['score'], 77)
        self.assertEqual(len(w.repo.find_all()), 2)

    def test_refresh_changed_file_and_cache_cleanup(self):
        w = self.w
        path = clip('same.avi', 40)
        w.add([path])
        self.wait(lambda: len(w.snaps.tiles) == 12)
        self.assertEqual(w.snaps.tiles[0].image.pixelColor(0, 0).red(), 40)
        w.list.setCurrentItem(None)
        QTest.qWait(100)
        clip('same.avi', 200)
        w.list.setCurrentItem(w.items[path])
        self.wait(lambda: w.snaps.tiles and w.snaps.tiles[0].image.pixelColor(0, 0).red() == 200)
        with patch('ui.library.QInputDialog.getItem', return_value=('6', True)):
            w.choose_count()
        self.wait(lambda: len(w.snaps.tiles) == 6)
        self.assertEqual(w.repo.find_by_path(path)['snapshot_count'], 6)
        Path('cache/keep.txt').touch()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            w.cache_usage()
            self.wait(lambda: w.operation is None and not w.snaps.tiles)
        self.assertTrue(Path(path).exists())
        self.assertEqual(list(Path('cache').iterdir()), [Path('cache/keep.txt')])

    def test_playback_and_preferences(self):
        w = self.w
        path = clip('video.avi')
        w.add([path])
        self.wait(lambda: w.player.duration() and w.sink.videoFrame().isValid())
        self.assertTrue(w.video.isVisible())
        w.speed.setCurrentText('1.5×')
        self.assertEqual(w.player.playbackRate(), 1.5)
        w.list.setFocus()
        QTest.keyClick(w.list, Qt.Key_Right)
        self.wait(lambda: w.player.position() >= 4900)
        QTest.keyClick(w.list, Qt.Key_Space)
        self.wait(w.player.isPlaying)
        QTest.keyClick(w.list, Qt.Key_Space)
        self.wait(lambda: not w.player.isPlaying())
        QTest.mouseDClick(w.video, Qt.LeftButton)
        self.wait(w.isFullScreen)
        w.fullscreen()
        w.volume.setValue(33)
        w.player.setPosition(2300)
        self.wait(lambda: abs(w.player.position() - 2300) < 150)
        self.shutdown(w)
        self.window()
        w = self.w
        self.assertEqual(w.volume.value(), 33)
        w.history()
        w.activate_selection()
        self.wait(lambda: abs(w.player.position() - 2300) < 150)
        QTest.qWait(150)
        self.assertAlmostEqual(w.player.position(), 2300, delta=150)

    def test_large_history_is_cache_only(self):
        w = self.w
        w.repo.register([str(Path(f'{i}.avi').absolute()) for i in range(500)])
        with patch('ui.main_window.CheckSource') as check, patch('services.tasks.ReadVideo') as decode:
            w.history()
            self.assertEqual(w.list.count(), 200)
            self.wait(lambda: w.operation is None)
            self.assertEqual(w.list.count(), 500)
            self.assertEqual(w.count.text(), '500')
            check.assert_not_called()
            decode.assert_not_called()
        w.search.setFocus()
        QTest.keyClicks(w.search, '499.avi')
        self.assertEqual(w.count.text(), '500')
        self.wait(lambda: w.count.text() == '1')

    def test_cancel_import(self):
        w = self.w
        paths = [str(Path(f'{i}.avi').absolute()) for i in range(230)]
        w.begin_import((paths, 0))
        w.stop_jobs()
        QTest.qWait(50)
        self.assertEqual(len(w.items), 100)
        self.assertEqual(len(w.repo.find_all()), 100)
