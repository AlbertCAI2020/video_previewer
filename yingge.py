"""映格 — Windows desktop video browser."""
import argparse
import os
import sqlite3
import sys
from contextlib import ExitStack, chdir
from pathlib import Path


def parse_args():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--diagnose', action='store_true', help='开启 Qt 多媒体日志')
    parser.add_argument('--workdir', type=Path, help='仅本次启动使用的工作目录')
    args, qt_args = parser.parse_known_args()
    sys.argv[1:] = qt_args
    return args


if __name__ == '__main__':
    args = parse_args()
    if args.diagnose:
        os.environ['QT_LOGGING_RULES'] = 'qt.multimedia.*=true'

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from services.workdir import DEFAULT_WORKDIR, configured_workdir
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


def main(workdir=None):
    app = create_application()
    folder = workdir or configured_workdir()
    while True:
        with ExitStack() as stack:
            try:
                folder.mkdir(parents=True, exist_ok=True)
                stack.enter_context(chdir(folder))
                window = Player()
            except (OSError, sqlite3.Error, RuntimeError) as exc:
                message = f'工作目录：{folder}\n{exc}'
                if workdir is not None or folder == DEFAULT_WORKDIR:
                    QMessageBox.critical(None, '无法打开视频库', message)
                    return 1
                message += f'\n\n本次使用默认目录打开？\n{DEFAULT_WORKDIR}\n已保存的目录不会改变。'
                if QMessageBox.question(None, '无法打开视频库', message) != QMessageBox.Yes:
                    return 1
                folder = DEFAULT_WORKDIR
                continue
            return window.run()


if __name__ == '__main__':
    sys.exit(main(args.workdir))
