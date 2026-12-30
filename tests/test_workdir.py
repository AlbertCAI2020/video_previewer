"""Exercise startup and directory selection without touching user settings."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox

import yingge
from services.cache import write_cache
from services.workdir import DEFAULT_WORKDIR, configured_workdir, save_workdir


class WorkdirTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / '我的 视频库'
        self.folder.mkdir()
        self.enterContext(patch('yingge.create_application', return_value=self.app))
        def settings():
            return QSettings(str(self.root / 'launcher.ini'), QSettings.IniFormat)

        self.enterContext(patch('services.workdir.launcher_settings', side_effect=settings))

    def test_choose_and_reset(self):
        self.assertEqual(configured_workdir(), DEFAULT_WORKDIR)
        start = Path.cwd()
        def choose(window):
            menu = QMenu(window)
            window.workdir_menu(menu)
            actions = {action.text(): action for action in menu.actions()}
            self.assertFalse(actions['恢复默认目录'].isEnabled())
            actions['选择文件夹…'].trigger()
            self.assertEqual(Path.cwd(), self.root)
            window.close()
            return 0

        with (patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.folder)),
              patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes),
              patch.object(yingge.Player, 'run', choose)):
            self.assertEqual(yingge.main(self.root), 0)
        self.assertEqual(Path.cwd(), start)
        self.assertEqual(configured_workdir(), self.folder)
        self.assertFalse((self.folder / 'cache.db').exists())

        def use_library(window):
            write_cache('sample', [b'frame'])
            menu = QMenu(window)
            window.workdir_menu(menu)
            reset = next(action for action in menu.actions() if action.text() == '恢复默认目录')
            self.assertTrue(reset.isEnabled())
            reset.trigger()
            window.close()
            return 0

        with (patch.object(yingge.Player, 'run', use_library),
              patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes)):
            self.assertEqual(yingge.main(), 0)
        for name in ('cache.db', 'cache/sample', 'yingge.ini'):
            self.assertTrue((self.folder / name).is_file(), name)
        self.assertEqual(configured_workdir(), DEFAULT_WORKDIR)

    def test_saved_directory_unavailable(self):
        save_workdir(self.folder)
        self.folder.rmdir()
        self.folder.touch()
        fallback = self.root / 'default'
        with (patch('yingge.DEFAULT_WORKDIR', fallback),
              patch.object(QMessageBox, 'question', side_effect=[QMessageBox.No, QMessageBox.Yes]),
              patch('yingge.Player') as player):
            self.assertEqual(yingge.main(), 1)
            self.assertFalse(fallback.exists())
            player.return_value.run.side_effect = Path.cwd
            self.assertEqual(yingge.main(), fallback)
        self.assertEqual(configured_workdir(), self.folder)

    def test_override_is_temporary(self):
        save_workdir(self.folder)
        other = self.root / 'new' / 'library'
        with patch.object(sys, 'argv', ['yingge.py', '--workdir', str(other), '--diagnose', '-platform', 'windows']):
            args = yingge.parse_args()
            self.assertTrue(args.diagnose)
            self.assertEqual(sys.argv, ['yingge.py', '-platform', 'windows'])
        with patch('yingge.Player') as player:
            player.return_value.run.side_effect = Path.cwd
            self.assertEqual(yingge.main(args.workdir), other)
        self.assertEqual(configured_workdir(), self.folder)

    def test_invalid_folder_does_not_replace_preference(self):
        save_workdir(self.folder)
        file = self.root / 'file'
        file.touch()
        with self.assertRaises(OSError):
            save_workdir(file)
        with patch.object(QMessageBox, 'critical') as error, patch('yingge.Player') as player:
            self.assertEqual(yingge.main(file), 1)
            error.assert_called_once()
            player.assert_not_called()
        self.assertEqual(configured_workdir(), self.folder)
