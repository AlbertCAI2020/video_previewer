"""Keep the startup directory preference outside the individual video libraries."""
from pathlib import Path
from tempfile import TemporaryFile

from PySide6.QtCore import QSettings


DEFAULT_WORKDIR = Path(__file__).resolve().parents[2] / 'workdir'


def launcher_settings():
    return QSettings(QSettings.IniFormat, QSettings.UserScope, 'Yingge', 'launcher')


def configured_workdir():
    saved = launcher_settings().value('workdir', '', str)
    return Path(saved) if saved else DEFAULT_WORKDIR


def save_workdir(path):
    settings = launcher_settings()
    if path == DEFAULT_WORKDIR:
        settings.remove('workdir')
    else:
        # Check write access without creating a database or touching an existing one.
        with TemporaryFile(dir=path):
            pass
        settings.setValue('workdir', str(path))
    settings.sync()
    if settings.status() != QSettings.NoError:
        raise OSError(f'无法保存工作目录设置到 {settings.fileName()}')
