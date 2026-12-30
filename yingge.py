"""映格 — Windows desktop video browser."""
import os
import sys
from pathlib import Path

if __name__ == "__main__" and "--diagnose" in sys.argv:
    os.environ["QT_LOGGING_RULES"] = "qt.multimedia.*=true"
    sys.argv.remove("--diagnose")

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from ui.main_window import Player

ROOT = Path(__file__).resolve().parent


def create_application():
    if sys.platform == 'win32':
        from ctypes import windll
        # Give the taskbar its own group instead of sharing Python's icon.
        windll.shell32.SetCurrentProcessExplicitAppUserModelID('Yingge.VideoLibrary.Desktop')
    app = QApplication(sys.argv)
    app.setApplicationName('映格')
    app.setWindowIcon(QIcon(str(ROOT / 'assets' / 'yingge.ico')))
    return app


if __name__ == '__main__':
    workdir = ROOT.parent / 'workdir'
    workdir.mkdir(exist_ok=True)
    os.chdir(workdir)
    app = create_application()
    window = Player()
    sys.exit(window.run())
