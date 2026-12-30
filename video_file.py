"""Video records and snapshot extraction for Yingge."""
from contextlib import closing

import cv2

from database.repository import CACHE_DB, Repository
from services.cache import cache_path, read_cache_frames, write_cache
from utils.screen_shot import VideoScreenshot

SMALL_FRAME_SIZE = (240, 160)


class VideoFile:
    def __init__(self, path, *, row=None):
        if row is None:
            with closing(Repository(CACHE_DB)) as repo:
                row = repo.register([path])[0]
        self.path = row['path']
        self.uid = row['uuid']
        self.score = row['score']
        self.screenshot = None
        self.small_frames = []

    def grab_small_frames(self, cancelled=None, count=12):
        if self.screenshot is None:
            self.screenshot = VideoScreenshot(self.path)
        self.small_frames.clear()
        for i in range(1, count + 1):
            if cancelled and cancelled():
                return []
            frame = self.screenshot.grab(96 * i / count, SMALL_FRAME_SIZE)
            if frame is None:
                break
            if cancelled and cancelled():
                return []
            img_bytes = cv2.imencode('.png', frame)[1].tobytes()
            self.small_frames.append(img_bytes)
        return self.small_frames

    def is_cache_exist(self):
        return cache_path(self.uid).is_file()

    def load_cache(self):
        frames = read_cache_frames(self.uid)
        self.small_frames = frames or []
        return frames is not None

    def save_cache(self):
        write_cache(self.uid, self.small_frames)
