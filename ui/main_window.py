from pathlib import Path
import os

from PySide6.QtCore import (Qt, QUrl, QTimer, QSettings, QThreadPool, Signal, QEvent)
from PySide6.QtGui import QIcon, QImage, QPixmap, QShortcut
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtWidgets import (QMainWindow, QApplication, QWidget, QVBoxLayout, QSplitter,
                               QLineEdit, QTextEdit)

from database.repository import CACHE_DB, Repository
from services.tasks import Results, CheckSource, DecodeQueue, ReadSnapshots, fresh
from services.playback import Playback
from ui.common import clock
from ui.inspector import Inspector
from ui.library import Library
from ui.preview import Preview
from video_file import VideoFile

ROOT = Path(__file__).resolve().parents[1]


class Player(QMainWindow, Library, Preview, Inspector, Playback):
    closed = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle('映格 · 本地视频库')
        self.setMinimumSize(640, 440)
        self.resize(1360, 860)
        self.setStyleSheet((ROOT / 'yingge.qss').read_text(encoding='utf-8'))
        self.repo = Repository(CACHE_DB)
        self.settings = QSettings(str(Path('yingge.ini').absolute()), QSettings.IniFormat)
        self.snapshot_count = self.settings.value('snapshots', 12, int)
        if self.snapshot_count not in (6, 8, 12, 16, 24, 32):
            self.snapshot_count = 12
        self.favorites = {r[0] for r in self.repo.conn.execute('SELECT uuid FROM favorites')}
        self.current = None
        self.selection = 0
        self.items = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.cover_pool = QThreadPool(self)
        self.cover_pool.setMaxThreadCount(1)
        self.source_pool = QThreadPool(self)
        self.source_pool.setMaxThreadCount(2)
        self.snapshot_pool = QThreadPool(self)
        self.snapshot_pool.setMaxThreadCount(1)
        self.work_pool = QThreadPool(self)
        self.work_pool.setMaxThreadCount(2)
        self.pools = (self.pool, self.cover_pool, self.source_pool, self.work_pool, self.snapshot_pool)
        self.results = Results(self)
        self.results.cached.connect(self.cached)
        self.results.ready.connect(self.loaded)
        self.results.covers.connect(self.show_covers)
        self.results.checked.connect(self.source_checked)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.audio.setVolume(.65)
        self.queue = DecodeQueue(self.pool, self.results)
        self.init_library()
        self.setCentralWidget(QWidget())
        layout = QVBoxLayout(self.centralWidget())
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(3)
        self.lib = self.library()
        self.center = self.preview()
        self.info = self.inspector()
        self.bar = self.toolbar()
        layout.addWidget(self.bar)
        layout.addWidget(self.split, 1)
        for panel in (self.lib, self.center, self.info):
            self.split.addWidget(panel)
        self.split.setSizes([275, 840, 245])
        self.split.setStretchFactor(1, 1)
        self.compact = None
        self.init_playback()
        for name, widget in [('split', self.split), ('vertical', self.vertical)]:
            if self.settings.contains(name):
                widget.restoreState(self.settings.value(name))
        if self.settings.contains('geometry'):
            self.restoreGeometry(self.settings.value('geometry'))
            self.compact = 2 if self.width() < 760 else 1 if self.width() < 1020 else 0
            self.panels(self.settings.value('left', True, bool), self.settings.value('right', True, bool))
        self.player.positionChanged.connect(self.position)
        self.player.durationChanged.connect(self.duration)
        self.player.metaDataChanged.connect(self.update_metadata)
        self.player.playbackStateChanged.connect(self.play_state)
        self.player.errorOccurred.connect(self.play_error)
        QShortcut('F11', self, activated=self.fullscreen)
        QShortcut('Escape', self, activated=lambda: self.fullscreen() if self.isFullScreen() else None)
        self.select(None)

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.scan(paths)

    def eventFilter(self, obj, event):
        if obj is getattr(self, 'list', None):
            if event.type() == QEvent.KeyPress and not event.modifiers() and event.key() in (
                    Qt.Key_Space, Qt.Key_Left, Qt.Key_Right):
                self.keyPressEvent(event)
                return True
            return super().eventFilter(obj, event)
        if event.type() == QEvent.Wheel and event.angleDelta().y():
            self.volume.setValue(self.volume.value() + (5 if event.angleDelta().y() > 0 else -5))
            return True
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            if event.type() == QEvent.MouseButtonDblClick:
                self.click_timer.stop()
                self.fullscreen()
            else:
                self.click_timer.start()
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)) and not event.modifiers():
            if event.key() == Qt.Key_Space:
                if not event.isAutoRepeat():
                    self.play()
                return
            if event.key() in (Qt.Key_Left, Qt.Key_Right):
                self.skip(-5000 if event.key() == Qt.Key_Left else 5000)
                return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        size = event.size()
        mode = 2 if size.width() < 760 else 1 if size.width() < 1020 else 0
        if not self.isFullScreen() and mode != self.compact:
            self.compact = mode
            self.panels(mode < 2, mode == 0)

    def panels(self, left, right):
        self.lib.setVisible(left)
        self.info.setVisible(right)
        self.left.setChecked(left)
        self.right.setChecked(right)

    def toggle(self, panel):
        left, right = self.left.isChecked(), self.right.isChecked()
        if left and right and self.width() < 1020:
            left, right = panel is self.lib, panel is self.info
        self.panels(left, right)

    def fullscreen(self):
        if self.isFullScreen():
            self.bar.show()
            self.bottom.show()
            self.showMaximized() if self.was_max else self.showNormal()
            self.panels(*self.previous)
        else:
            self.was_max = self.isMaximized()
            self.previous = self.lib.isVisible(), self.info.isVisible()
            self.bar.hide()
            self.bottom.hide()
            self.panels(False, False)
            self.showFullScreen()

    def select(self, item, *, cache_only=False):
        self.save_position()
        self.click_timer.stop()
        self.reset_stats()
        self.resume = None
        self.selection += 1
        self.source_pool.clear()
        self.snapshot_pool.clear()
        self.queue.selected = None
        self.loading_cache = False
        self.waiting_info = None
        self.deferred = False
        self.skip_generation = False
        self.pending_play = False
        self.pending_seek = None
        self.current = None
        self.player.setSource(QUrl())
        self.picture.image = QImage()
        self.stage.setCurrentIndex(0)
        self.message.setText('选择视频开始预览')
        self.snaps.fill([], self.seek_snapshot)
        self.caption.setText('视频快照')
        self.caption.setToolTip('')
        self.info.setEnabled(item is not None)
        self.play_button.setEnabled(item is not None)
        self.full_path.setPlainText('—')
        self.rating.setValue(0)
        self.score.setText('0 / 100')
        self.favorite.setChecked(False)
        self.favorite.setText('♡  收藏')
        self.duration(0)
        for field in self.fields:
            field.setText('—')
        if item is None:
            return
        path = item.data(Qt.UserRole)
        row = self.rows[path]
        self.current = VideoFile(path, row=row)
        self.resume = row['position'] or None
        if row['width']:
            self.display_metadata(row)
        self.full_path.setPlainText(os.path.abspath(path))
        self.rating.setValue(self.current.score)
        self.show_star()
        self.deferred = True
        if row['cache_version'] != -1:
            self.loading_cache = True
            self.snapshot_pool.start(ReadSnapshots(self.results, self.selection, row['uuid']))
        else:
            self.cached(self.selection, [])
        if not cache_only:
            self.activate_selection()

    def cached(self, selection, images):
        if self.results.stopped.is_set() or selection != self.selection or not self.current:
            return
        self.loading_cache = False
        if not self.snaps.tiles:
            if images:
                self.show_snapshots(images, cached=True)
                self.items[self.current.path].setIcon(QIcon(QPixmap.fromImage(images[0])))
            else:
                self.caption.setText('视频快照  ·  暂无缓存')
                self.message.setText('点击视频读取原文件')
        if self.waiting_info is not None:
            info, = self.waiting_info
            self.waiting_info = None
            self.source_checked(selection, info)

    def activate_selection(self):
        if not self.deferred:
            return
        self.deferred = False
        self.skip_generation = False
        self.source_pool.start(CheckSource(self.results, self.selection, self.current.path))

    def source_checked(self, selection, info):
        if self.results.stopped.is_set() or selection != self.selection or not self.current:
            return
        if self.loading_cache:
            self.waiting_info = (info,)
            return
        path = self.current.path
        self.available[path] = info is not None
        if self.mode.currentIndex() == 3 and info is not None:
            self.filter()
            return
        if info is None:
            self.play_button.setEnabled(False)
            self.message.setText('原视频不可用，请在视频信息中修改路径')
            if self.snaps.tiles:
                self.caption.setText(f'视频快照  ·  {len(self.snaps.tiles)}（原视频不可用）')
            else:
                self.stage.setCurrentIndex(0)
            return
        self.fields[3].setText(f'{info[0] / 1048576:.1f} MB')
        row = self.rows[path]
        if not self.snaps.tiles or not fresh(row, info, self.snapshot_count):
            if row['mtime_ns'] and (row['file_size'], row['mtime_ns']) != info:
                self.resume = None
                self.repo.invalidate(row['uuid'])
                row.update(self.repo.find_by_uuid(row['uuid']))
                for field in self.fields:
                    field.setText('—')
                self.snaps.fill([], self.seek_snapshot)
                self.picture.image = QImage()
                self.stage.setCurrentIndex(0)
                self.items[path].setIcon(QIcon())
            if not self.skip_generation:
                self.caption.setText('视频快照  ·  生成中')
                self.queue.submit(row, self.snapshot_count, 2)
                self.dispatch()
        self.message.setText('正在加载视频…')
        self.stage.setCurrentWidget(self.video)
        self.player.setSource(QUrl.fromLocalFile(path))
        if self.pending_play:
            self.player.play()
        else:
            self.player.pause()

    def show_snapshots(self, frames, *, cached):
        suffix = '（本地缓存）' if cached else ''
        self.caption.setText(f'视频快照  ·  {len(frames)}{suffix}')
        self.caption.setToolTip('')
        count = self.rows[self.current.path]['snapshot_count'] or 12
        self.snaps.fill(frames, self.seek_snapshot, count)
        if self.picture.image.isNull():
            self.picture.display(self.snaps.tiles[0].image)
            if self.stage.currentWidget() is not self.video:
                self.stage.setCurrentIndex(1)

    def refresh(self):
        self.skip_generation = False
        self.caption.setText('视频快照  ·  生成中')
        if self.current:
            self.queue.submit(self.rows[self.current.path], self.snapshot_count, 3)
            self.dispatch()

    def display_metadata(self, row):
        values = [f'{row["width"]} × {row["height"]}', clock(row['duration']),
                  f'{row["fps"]:.2f} fps', f'{row["file_size"] / 1048576:.1f} MB',
                  row['codec'] or '—']
        for field, value in zip(self.fields, values):
            field.setText(value)

    def loaded(self, job, result):
        self.queue.running = None
        if self.results.stopped.is_set():
            return
        path = job.path
        row = self.rows.get(path)
        active = self.current and self.current.path == path
        if not job.stop.is_set() and row and row['uuid'] == job.row['uuid']:
            if isinstance(result, str):
                if active:
                    self.caption.setText('视频快照  ·  暂不可用')
                    self.caption.setToolTip(result)
            elif result:
                metadata, frames, pending_cache = result
                if pending_cache:
                    try:
                        pending_cache.publish()
                    except OSError as exc:
                        if active:
                            self.caption.setText('视频快照  ·  写入失败')
                            self.caption.setToolTip(str(exc))
                        self.dispatch()
                        return
                item = self.items[path]
                if metadata and self.repo.update_media(row['uuid'], path, metadata):
                    row.update(metadata)
                    item.setText(f'{Path(path).name}\n{clock(row["duration"])}')
                    if self.order.currentIndex() in (2, 3):
                        self.resort.start()
                    if active:
                        self.display_metadata(row)
                item.setIcon(QIcon(QPixmap.fromImage(frames[0])))
                if active:
                    self.show_snapshots(frames, cached=not metadata)
        self.dispatch()

    def closeEvent(self, event):
        if self.results.stopped.is_set():
            event.accept()
            return
        self.save_position()
        self.checkpoint.stop()
        self.search_timer.stop()
        self.click_timer.stop()
        self.resort.stop()
        if self.isFullScreen():
            self.fullscreen()
        self.settings.setValue('left', self.left.isChecked())
        self.settings.setValue('right', self.right.isChecked())
        self.settings.setValue('volume', self.volume.value())
        self.settings.setValue('geometry', self.saveGeometry())
        self.settings.setValue('split', self.split.saveState())
        self.settings.setValue('vertical', self.vertical.saveState())
        self.settings.sync()
        self.results.stopped.set()
        self.cancel_operation()
        self.queue.clear()
        for pool in self.pools:
            pool.clear()
        self.current = None
        self.player.setVideoOutput(None)
        self.player.setSource(QUrl())
        self.repo.conn.close()
        super().closeEvent(event)
        self.closed.emit()

    def quit_when_idle(self):
        if any(pool.activeThreadCount() for pool in self.pools):
            QTimer.singleShot(25, self.quit_when_idle)
        else:
            QApplication.exit(0)

    def run(self):
        app = QApplication.instance()
        # Closing this window owns shutdown, even when Qt still counts another window.
        auto_quit = app.quitOnLastWindowClosed()
        app.setQuitOnLastWindowClosed(False)
        self.closed.connect(self.quit_when_idle, Qt.QueuedConnection)
        self.show()
        try:
            return app.exec()
        finally:
            self.closed.disconnect(self.quit_when_idle)
            app.setQuitOnLastWindowClosed(auto_quit)
