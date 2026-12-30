"""Manual comparison of the two display paths using a temporary 4K/60 MJPEG clip."""
from pathlib import Path
import tempfile
from time import perf_counter, process_time

import cv2
import numpy as np
from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QApplication

from ui.snapshots import Picture


def measure(path, native):
    widget = QVideoWidget() if native else Picture()
    widget.resize(960, 540)
    widget.show()
    player = QMediaPlayer()
    if native:
        player.setVideoOutput(widget)
        sink = widget.videoSink()
    else:
        sink = QVideoSink()
        player.setVideoSink(sink)
    loop = QEventLoop()
    samples = []

    def receive(frame):
        if frame.isValid():
            if not native:
                widget.display(frame.toImage())
            samples.append(perf_counter())

    sink.videoFrameChanged.connect(receive)
    player.mediaStatusChanged.connect(lambda status: loop.quit() if status in (
        QMediaPlayer.EndOfMedia, QMediaPlayer.InvalidMedia) else None)
    QTimer.singleShot(15000, loop, loop.quit)
    start, cpu = perf_counter(), process_time()
    player.setSource(QUrl.fromLocalFile(str(path)))
    player.play()
    loop.exec()
    print('native' if native else 'image', 'frames', len(samples), 'wall', round(perf_counter()-start, 3),
          'process CPU', round(process_time()-cpu, 3), 'status', player.mediaStatus().name, flush=True)
    player.setSource(QUrl())
    widget.close()


if __name__ == '__main__':
    app = QApplication([])
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / '4k.avi'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 60, (3840, 2160))
        if not writer.isOpened():
            raise RuntimeError('MJPEG unavailable')
        frame = np.full((2160, 3840, 3), (85, 35, 30), np.uint8)
        for i in range(120):
            frame[:] = (85, 35, 30)
            cv2.circle(frame, (150 + i * 29, 1080), 130, (150, 158, 247), -1)
            writer.write(frame)
        writer.release()
        for use_native in (False, True, True, False):
            measure(path, use_native)
