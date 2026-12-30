"""Isolated GUI smoke test. Set YINGGE_PREVIEW to an output folder for screenshots."""
import os
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from threading import Event
from unittest.mock import patch

import cv2
import numpy as np
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from video_file import VideoFile
from yingge import Player


class WindowTest(unittest.TestCase):
    def wait_for(self, ready, timeout=6000):
        """Run the same event loop as the GUI while the Python worker reads frames."""
        loop = QEventLoop()
        poll = QTimer()
        poll.timeout.connect(lambda: loop.quit() if ready() else None)
        poll.start(20)
        limit = QTimer()
        limit.setSingleShot(True)
        limit.timeout.connect(loop.quit)
        limit.start(timeout)
        loop.exec()
        poll.stop()
        limit.stop()
        self.assertTrue(ready(), 'Timed out waiting for video previews')

    def test_history_offline_previews(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder, chdir(folder):
            frame = np.full((64, 96, 3), 160, np.uint8)
            png = cv2.imencode('.png', frame)[1].tobytes()
            offline = [VideoFile(str(Path(folder) / f'offline-{i}.avi')) for i in range(27)]
            for video in offline:
                video.small_frames = [png] * 12
                video.save_cache()
            empty = VideoFile(str(Path(folder) / 'empty.avi'))
            empty.save_cache()
            online = VideoFile(str(Path(folder) / 'new.avi'))
            writer = cv2.VideoWriter(online.path, cv2.VideoWriter_fourcc(*'MJPG'), 10, (96, 64))
            self.assertTrue(writer.isOpened())
            for _ in range(30):
                writer.write(frame)
            writer.release()
            window = Player()
            try:
                window.show()
                with patch('ui.main_window.CheckSource') as check, patch('services.tasks.ReadVideo') as decode:
                    window.history()
                    self.wait_for(lambda: len(window.snaps.tiles) == 12)
                    self.assertEqual(len(window.snaps.tiles), 12)
                    self.assertNotIn('加载中', window.caption.text())
                    self.wait_for(lambda: not window.items[offline[-1].path].icon().isNull())
                    check.assert_not_called()
                    decode.assert_not_called()
                for video in offline:
                    self.assertFalse(window.items[video.path].icon().isNull())
                self.assertTrue(window.items[empty.path].icon().isNull())
                self.assertFalse(online.is_cache_exist())
                self.assertFalse(window.snaps.tiles[0].image.isNull())
                self.assertEqual(window.snaps.tiles[0].stamp, '8%')
                window.list.setCurrentItem(window.items[offline[-1].path])
                self.wait_for(lambda: len(window.snaps.tiles) == 12)
                self.wait_for(lambda: not window.play_button.isEnabled())
                self.capture(window, 'offline')
                window.list.setCurrentItem(window.items[empty.path])
                self.wait_for(lambda: '暂无缓存' in window.caption.text())
                window.list.setCurrentItem(window.items[online.path])
                self.wait_for(lambda: not window.items[online.path].icon().isNull())
                self.assertTrue(online.is_cache_exist())
            finally:
                window.close()
                for pool in window.pools:
                    pool.waitForDone(3000)
                app.processEvents()

    def test_history_while_decoder_and_source_are_busy(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder, chdir(folder):
            for i in range(2):
                video = VideoFile(str(Path(folder) / f'preview-{i}.avi'))
                video.small_frames = [
                    cv2.imencode('.png', np.full((32, 64, 3), i * 80 + j, np.uint8))[1].tobytes()
                    for j in range(12)]
                video.save_cache()
            window = Player()
            started, checking, release = Event(), Event(), Event()

            def hold(event):
                event.set()
                release.wait(5)

            original_stat = Path.stat

            def slow_stat(path, *args, **kwargs):
                if str(path) == video.path:
                    hold(checking)
                return original_stat(path, *args, **kwargs)

            try:
                window.show()
                window.pool.start(lambda: hold(started))
                self.assertTrue(started.wait(2))
                window.history()
                self.wait_for(lambda: len(window.snaps.tiles) == 12)
                self.assertEqual(len(window.snaps.tiles), 12)
                self.wait_for(lambda: not window.list.item(1).icon().isNull(), timeout=1500)
                with patch.object(Path, 'stat', slow_stat):
                    window.list.setCurrentRow(1)
                    self.assertTrue(checking.wait(2))
                    self.wait_for(lambda: len(window.snaps.tiles) == 12)
                    self.assertFalse(release.is_set())
                    self.assertEqual(len(window.snaps.tiles), 12)
                    self.assertNotIn('加载中', window.caption.text())
                    window.snaps.tiles[3].clicked.emit()
                    self.assertEqual(window.picture.image.pixelColor(0, 0).red(), 83)
            finally:
                release.set()
                window.close()
                for pool in window.pools:
                    pool.waitForDone(3000)
                app.processEvents()

    def test_close_without_last_window_signal(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder, chdir(folder):
            window = Player()
            # Reproduce a hidden main window without Qt's lastWindowClosed notification.
            window.setAttribute(Qt.WA_QuitOnClose, False)
            watchdog = QTimer()
            watchdog.timeout.connect(lambda: app.exit(1))
            watchdog.start(3000)
            QTimer.singleShot(50, window.close)
            try:
                self.assertEqual(window.run(), 0)
                self.assertFalse(window.isVisible())
            finally:
                watchdog.stop()
                window.close()

    def test_close_while_grabbing(self):
        app = QApplication.instance() or QApplication([])
        started, release = Event(), Event()
        timed_out = []

        def slow_grab(*args):
            started.set()
            if not release.wait(2):
                timed_out.append(True)
                release.set()
            return frame

        with tempfile.TemporaryDirectory() as folder, chdir(folder):
            path = str(Path(folder) / 'playing.avi')
            frame = np.zeros((64, 96, 3), np.uint8)
            writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*'MJPG'), 10, (96, 64))
            self.assertTrue(writer.isOpened())
            for _ in range(80):
                writer.write(frame)
            writer.release()
            window = Player()
            watchdog = QTimer()
            watchdog.timeout.connect(lambda: app.exit(1))
            try:
                window.show()
                with patch('video_file.VideoScreenshot.grab', side_effect=slow_grab) as grab:
                    window.add([path])
                    window.play()
                    self.wait_for(started.is_set)
                    window.refresh()  # A queued job must also be cancelled.
                    QTest.qWait(200)
                    self.assertTrue(window.player.isPlaying())

                    def close():
                        window.close()
                        # The event loop must remain responsive during the in-flight read.
                        QTimer.singleShot(30, release.set)

                    watchdog.start(5000)
                    QTimer.singleShot(0, close)
                    self.assertEqual(window.run(), 0)
                    self.assertFalse(timed_out)
                    self.assertFalse(window.isVisible())
                    self.assertTrue(window.player.source().isEmpty())
                    self.assertEqual(window.pool.activeThreadCount(), 0)
                    self.assertEqual(grab.call_count, 1)
                    self.assertFalse(VideoFile(path).is_cache_exist())
            finally:
                watchdog.stop()
                release.set()
                window.close()
                for pool in window.pools:
                    pool.waitForDone(3000)

    def test_browser(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            home = os.getcwd()
            os.chdir(folder)
            window = Player()
            try:
                window.show()
                QTest.qWait(100)
                self.capture(window, 'empty')
                paths = []
                video_dir = Path(folder) / ('LongFolderName' * 4) / '旅行素材'
                video_dir.mkdir(parents=True)
                for index in range(2):
                    path = str(video_dir / f'测试片段 {index+1}.avi')
                    paths.append(path)
                    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*'MJPG'), 10, (640, 360))
                    self.assertTrue(writer.isOpened())
                    for n in range(100):
                        frame = np.zeros((360, 640, 3), np.uint8)
                        frame[:] = (88, 40 + n, 36)
                        cv2.circle(frame, (80 + 5*n, 180), 70, (188, 192, 255), -1)
                        cv2.putText(frame, f'FRAME {n:02}', (30, 325), 0, 1, (255, 255, 255), 2)
                        writer.write(frame)
                    writer.release()
                window.add(paths)
                self.wait_for(lambda: window.snaps.tiles and window.player.duration()
                              and not window.picture.image.isNull())
                self.assertEqual(len(window.snaps.tiles), 12)
                self.assertEqual(window.player.duration(), 10000)
                window.rating.setValue(86)
                window.favorite.click()
                self.assertEqual(VideoFile(paths[0]).score, 86)
                window.snaps.tiles[4].clicked.emit()
                QTest.qWait(200)
                self.assertAlmostEqual(window.player.position(), 4000, delta=150)
                window.play_button.click()
                QTest.qWait(400)
                self.assertGreater(window.player.position(), 4100)
                window.play_button.click()
                for w, h in [(1280, 780), (860, 560), (640, 440), (1360, 820)]:
                    window.resize(w, h)
                    QTest.qWait(140)
                    print('layout', window.size(), window.center.size(), window.snaps.columns)
                    self.capture(window, str(w))
                    self.assertEqual(window.width(), w)
                    self.assertEqual(window.info.isVisible(), w >= 1020)
                    self.assertEqual(window.lib.isVisible(), w >= 760)
                    self.assertGreaterEqual(window.stage.height(), 100)
                    self.assertLessEqual(window.snaps.widget().width(), window.snaps.viewport().width())
                    rects = [tile.geometry() for tile in window.snaps.tiles]
                    for i, rect in enumerate(rects):
                        self.assertTrue(window.snaps.widget().rect().contains(rect))
                        self.assertFalse(any(rect.intersects(other) for other in rects[:i]))
                    if w == 640:
                        window.right.click()
                        QTest.qWait(100)
                        self.assertTrue(window.info.isVisible())
                        self.assertEqual(window.width(), w)
                        self.capture(window, 'narrow')
                    if window.info.isVisible():
                        field = window.full_path
                        self.assertEqual(field.toPlainText(), paths[0])
                        self.assertGreater(field.document().firstBlock().layout().lineCount(), 1)
                        self.assertEqual(field.horizontalScrollBar().maximum(), 0)
                        self.assertEqual(field.verticalScrollBar().maximum(), 0)
                        self.assertEqual(window.info.horizontalScrollBar().maximum(), 0)
                window.showMaximized()
                QTest.qWait(160)
                self.assertTrue(window.isMaximized())
                window.fullscreen()
                QTest.qWait(160)
                self.assertTrue(window.isFullScreen())
                window.fullscreen()
                QTest.qWait(160)
                self.assertTrue(window.isMaximized())
                window.showNormal()
                QTest.qWait(160)
                self.assertEqual(window.width(), 1360)
                window.step(1)
                self.assertEqual(window.current.path, paths[1])
                self.assertEqual(window.full_path.toPlainText(), paths[1])
                copy_button = next(b for b in window.info.findChildren(QPushButton)
                                   if b.accessibleName() == '复制完整路径')
                with patch('ui.inspector.QApplication') as qt:
                    copy_button.click()
                    qt.clipboard.return_value.setText.assert_called_once_with(paths[1])
                window.mode.setCurrentIndex(1)
                self.assertEqual(window.current.path, paths[0])
                window.search.setText('no match')
                self.assertIsNone(window.current)
                self.assertEqual(window.full_path.toPlainText(), '—')
            finally:
                window.close()
                for pool in window.pools:
                    pool.waitForDone(3000)
                app.processEvents()
                os.chdir(home)

    def capture(self, window, name):
        if target := os.getenv('YINGGE_PREVIEW'):
            window.grab().save(str(Path(target) / f'yingge-{name}.png'))


if __name__ == '__main__':
    unittest.main()
