"""Legacy binary snapshots. Write complete replacements on the same volume."""
import os
import tempfile
from pathlib import Path

VERSION = 1
cache_dir = 'cache'


def cache_path(uid):
    if not uid or Path(uid).name != uid or uid in ('.', '..'):
        raise ValueError('无效的缓存编号')
    return Path(cache_dir) / uid


def read_cache_frames(uid, *, first_only=False):
    """Read a cache by library ID without opening the original video."""
    frames = []
    try:
        with open(cache_path(uid), 'rb') as file:
            size = os.fstat(file.fileno()).st_size
            while True:
                magic = file.read(2)
                if magic == b'\xff\xff':
                    return frames
                if magic != b'\xbc\xac':
                    return None
                length = int.from_bytes(file.read(4), 'little')
                if len(frames) >= 100 or not length or length > 8_388_608 or length > size - file.tell():
                    return None
                frame = file.read(length)
                if len(frame) != length:
                    return None
                frames.append(frame)
                if first_only:
                    return frames
    except OSError:
        return None


class PendingCache:
    """The UI publishes only results still owned by the current record."""
    def __init__(self, uid, frames):
        self.target = cache_path(uid)
        self.target.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.target.parent, delete=False, suffix='.tmp') as file:
            self.temp = Path(file.name)
            for frame in frames:
                file.write(b'\xbc\xac')
                file.write(len(frame).to_bytes(4, 'little'))
                file.write(frame)
            file.write(b'\xff\xff')

    def publish(self):
        os.replace(self.temp, self.target)
        self.temp = None

    def __del__(self):
        if getattr(self, 'temp', None):
            self.temp.unlink(missing_ok=True)


def write_cache(uid, frames):
    PendingCache(uid, frames).publish()


def cache_files():
    from uuid import UUID
    folder = Path(cache_dir)
    if folder.is_dir():
        for path in folder.iterdir():
            try:
                if str(UUID(path.name)) == path.name and path.is_file() and not path.is_symlink():
                    yield path
            except ValueError:
                continue
