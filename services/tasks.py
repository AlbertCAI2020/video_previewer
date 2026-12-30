"""Cancellable jobs. Workers never create library records or touch widgets."""
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event

import cv2
from PySide6.QtCore import QObject, QRunnable, Signal, Qt, QSize
from PySide6.QtGui import QImage

from services.cache import VERSION, read_cache_frames, PendingCache
from video_file import VideoFile

COVER_SIZE = QSize(92, 56)


class Results(QObject):
    ready = Signal(object, object)
    covers = Signal(object)
    checked = Signal(int, object)
    cached = Signal(int, object)
    progress = Signal(object, str)
    finished = Signal(object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.stopped = Event()


class Work(QRunnable):
    def __init__(self, results, token, action):
        super().__init__()
        self.results, self.token, self.action = results, token, action

    def run(self):
        def cancelled():
            return self.token.is_set() or self.results.stopped.is_set()

        def report(text):
            if not cancelled():
                self.results.progress.emit(self.token, text)
        try:
            result = self.action(cancelled, report)
        except Exception as exc:
            result = exc
        if not cancelled():
            self.results.finished.emit(self.token, result)


class ReadSnapshots(QRunnable):
    def __init__(self, results, selection, uid):
        super().__init__()
        self.results, self.selection, self.uid = results, selection, uid

    def run(self):
        frames = read_cache_frames(self.uid) or []
        images = [QImage.fromData(frame) for frame in frames]
        if not self.results.stopped.is_set():
            self.results.cached.emit(self.selection, [] if any(i.isNull() for i in images) else images)


class ReadCovers(QRunnable):
    def __init__(self, results, rows):
        super().__init__()
        self.results, self.rows = results, rows

    def run(self):
        covers = []
        for path, uid in self.rows:
            if self.results.stopped.is_set():
                return
            frames = read_cache_frames(uid, first_only=True)
            image = QImage.fromData(frames[0]) if frames else QImage()
            if not image.isNull():
                image = image.scaled(COVER_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            covers.append((path, uid, image))
        self.results.covers.emit(covers)


def signature(path):
    info = Path(path).stat()
    return info.st_size, info.st_mtime_ns


class CheckSource(QRunnable):
    def __init__(self, results, selection, path):
        super().__init__()
        self.results, self.selection, self.path = results, selection, path

    def run(self):
        try:
            info = signature(self.path)
        except OSError:
            info = None
        if not self.results.stopped.is_set():
            self.results.checked.emit(self.selection, info)


@dataclass
class Request:
    row: dict
    count: int
    priority: int
    stop: Event = field(default_factory=Event)

    @property
    def path(self):
        return self.row['path']


def fresh(row, info, count):
    return (row['cache_version'] == VERSION and row['snapshot_count'] == count
            and (row['file_size'], row['mtime_ns']) == info)


class ReadVideo(QRunnable):
    def __init__(self, results, request):
        super().__init__()
        self.results, self.request = results, request

    def cancelled(self):
        return self.results.stopped.is_set() or self.request.stop.is_set()

    def run(self):
        try:
            result = None if self.cancelled() else self.decode()
        except Exception as exc:
            result = str(exc)
        if not self.results.stopped.is_set():
            self.results.ready.emit(self.request, result)

    def decode(self):
        job = self.request
        video = VideoFile(job.path, row=job.row)
        info = signature(job.path)
        if job.priority < 3 and fresh(job.row, info, job.count):
            if video.load_cache() and video.small_frames:
                images = [QImage.fromData(frame) for frame in video.small_frames]
                if all(not image.isNull() for image in images):
                    return None, images, None
        try:
            frames = video.grab_small_frames(self.cancelled, job.count)
            if self.cancelled():
                return None
            if not frames:
                raise ValueError('无法提取快照')
            cap = video.screenshot.cap
            fps = cap.get(cv2.CAP_PROP_FPS)
            duration = int(1000 * cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps) if fps else 0
            code = int(cap.get(cv2.CAP_PROP_FOURCC))
            codec = ''.join(chr((code >> i) & 255) for i in range(0, 32, 8)).strip('\0')
            metadata = dict(file_size=info[0], mtime_ns=info[1], duration=duration,
                            width=int(cap.get(3)), height=int(cap.get(4)), fps=fps,
                            codec=codec, cache_version=VERSION, snapshot_count=job.count)
            if signature(job.path) != info:
                raise ValueError('文件已变化，请重新生成快照')
            return metadata, [QImage.fromData(f) for f in frames], PendingCache(video.uid, frames)
        finally:
            if video.screenshot:
                video.screenshot.cap.release()


class DecodeQueue:
    """One active decoder, with at most one pending request per library entry."""
    def __init__(self, pool, results):
        self.pool, self.results = pool, results
        self.pending = {}
        self.running = None
        self.urgent = {}
        self.selected = None

    def submit(self, row, count, priority=0):
        path = row['path']
        if priority == 2:
            self.selected = path
        active = self.running
        if active and active.path == path and not active.stop.is_set():
            if priority < 3 and count == active.count:
                return
            active.stop.set()
        old = self.pending.get(path)
        if old is None or old.priority <= priority or old.count != count:
            self.pending[path] = Request(row.copy(), count, priority)
            if priority == 3:
                self.urgent[path] = True

    def dispatch(self, visible):
        if self.running or not self.pending or self.results.stopped.is_set():
            return
        path = next(iter(self.urgent), None)
        if path:
            del self.urgent[path]
        elif self.selected in self.pending:
            path = self.selected
        path = path or next((p for p in visible if p in self.pending), None)
        self.running = self.pending.pop(path or next(iter(self.pending)))
        self.pool.start(ReadVideo(self.results, self.running))

    def cancel(self, path):
        self.urgent.pop(path, None)
        self.pending.pop(path, None)
        if self.running and self.running.path == path:
            self.running.stop.set()

    def clear(self):
        self.urgent.clear()
        self.pending.clear()
        if self.running:
            self.running.stop.set()
