"""Native video presentation, playback controls and session persistence."""
import os
import subprocess
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtMultimedia import QMediaPlayer, QMediaMetaData
from PySide6.QtWidgets import QMessageBox

from ui.common import clock


def gpu_decode_status():
    """Query only this process. GPU texture storage alone does not prove hardware decoding."""
    if os.name != 'nt':
        return '此平台无法读取 Windows GPU 计数器'
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    command = ('Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine '
               f'-Filter "Name LIKE \'pid_{os.getpid()}[_]%engtype_VideoDecode%\'" '
               '| Select-Object -ExpandProperty UtilizationPercentage')
    try:
        result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', command],
                                capture_output=True, timeout=6, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        values = [int(value) for value in result.stdout.split()]
        if values:
            return f'GPU 视频解码引擎利用率 {max(values)}%' if max(values) else '本次采样未观察到 GPU 解码活动'
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return '无法获取 GPU 解码活动'


class Playback:
    def init_playback(self):
        self.player.setVideoOutput(self.video)
        self.player.mediaStatusChanged.connect(self.restore_position)
        self.sink = self.video.videoSink()
        self.sink.videoFrameChanged.connect(self.frame)
        self.click_timer = QTimer(self, singleShot=True, interval=250)
        self.click_timer.timeout.connect(self.play)
        self.checkpoint = QTimer(self, interval=15000)
        self.checkpoint.timeout.connect(self.save_position)
        self.checkpoint.start()
        self.volume.setValue(self.settings.value('volume', 65, int))
        self.reset_stats()

    def reset_stats(self):
        self.frame_format = '等待视频帧'
        self.fps = 0
        self.frames = 0
        self.sample = monotonic()

    def frame(self, frame):
        if not self.current or self.player.source().isEmpty() or not frame.isValid():
            return
        if self.stage.currentWidget() is not self.video:
            self.stage.setCurrentWidget(self.video)
        self.frames += 1
        elapsed = monotonic() - self.sample
        if elapsed >= 1 or self.frames == 1:
            self.frame_format = f'{frame.handleType().name} · {frame.pixelFormat().name}'
        if elapsed >= 1:
            self.fps = self.frames / elapsed
            self.frames = 0
            self.sample = monotonic()

    def diagnostics(self):
        self.work('正在读取当前进程的 GPU 解码活动…',
                  lambda stop, report: gpu_decode_status(), self.show_diagnostics)

    def show_diagnostics(self, gpu):
        info = (f'{gpu}\nQt 原生视频输出 · {self.frame_format}\n'
                f'最近采样 {self.fps:.1f} 帧/秒 · 缓冲 {self.player.bufferProgress():.0%}\n'
                f'播放状态 {self.player.mediaStatus().name}\n'
                '硬件解码器请通过 ./yingge.sh diagnose 查看 Qt 后端日志。'
                '\n帧存储类型不能单独确定解码方式。')
        QMessageBox.information(self, '播放诊断', info)

    def save_position(self):
        if not self.current or not self.player.duration() or self.resume is not None:
            return
        position = self.player.position()
        if self.player.mediaStatus() == QMediaPlayer.EndOfMedia:
            position = 0
        row = self.rows[self.current.path]
        if row['position'] != position:
            self.repo.update_position(self.current.uid, position)
            row['position'] = position

    def preview_seek(self, value):
        self.time.setText(f'{clock(value)} / {clock(self.seek.maximum())}')

    def commit_seek(self):
        self.player.setPosition(self.seek.sliderPosition())

    def seek_action(self, action):
        if not self.seek.isSliderDown():
            self.commit_seek()

    def skip(self, delta):
        if self.current and self.player.duration():
            self.player.setPosition(max(0, min(self.player.duration(), self.player.position() + delta)))

    def update_metadata(self):
        if not self.current or self.player.source().isEmpty():
            return
        meta = self.player.metaData()
        resolution = meta.value(QMediaMetaData.Resolution)
        fps = meta.value(QMediaMetaData.VideoFrameRate)
        codec = meta.stringValue(QMediaMetaData.VideoCodec)
        if resolution and resolution.isValid():
            self.fields[0].setText(f'{resolution.width()} × {resolution.height()}')
        if fps:
            self.fields[2].setText(f'{fps:.2f} fps')
        if codec:
            self.fields[4].setText(codec)

    def play_error(self, error, message):
        self.message.setText('无法播放，可尝试系统播放器')
        self.message.setToolTip(message)
        self.stage.setCurrentIndex(0)

    def duration(self, ms):
        self.seek.setRange(0, ms)
        self.snaps.set_duration(ms)
        if ms > 0 and self.current:
            self.fields[1].setText(clock(ms))
            path = self.current.path
            self.items[path].setText(f'{Path(path).name}\n{clock(ms)}')
        self.position(self.player.position())

    def restore_position(self, status):
        if status not in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            return
        ms = self.player.duration()
        if not self.current or not ms:
            return
        if self.pending_seek is not None:
            percent, self.pending_seek = self.pending_seek, None
            self.resume = None
            self.player.setPosition(ms * percent // 100)
        elif self.resume is not None:
            position, self.resume = self.resume, None
            if position < ms:
                self.player.setPosition(position)

    def seek_snapshot(self, percent, image):
        if self.player.duration() > 0:
            self.player.setPosition(self.player.duration() * percent // 100)
        else:
            self.picture.display(image)
            self.stage.setCurrentIndex(1)
            self.pending_seek = percent
            self.activate_selection()

    def position(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
            self.time.setText(f'{clock(ms)} / {clock(self.seek.maximum())}')

    def play(self):
        if self.player.isPlaying():
            self.player.pause()
        elif self.current and self.player.source().isEmpty():
            self.pending_play = True
            self.activate_selection()
        elif self.current:
            self.player.play()

    def play_state(self, state):
        self.play_button.setText('\ue769' if self.player.isPlaying() else '\ue768')

    def mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.sound.setText('\ue74f' if self.audio.isMuted() else '\ue767')

    def step(self, direction):
        for offset in range(1, self.list.count()+1):
            index = (self.list.currentRow() + offset * direction) % self.list.count()
            if not self.list.item(index).isHidden():
                self.list.setCurrentRow(index)
                break
