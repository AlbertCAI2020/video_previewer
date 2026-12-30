import os
from collections import Counter
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, QSize, QTimer, QSignalBlocker, QPoint
from PySide6.QtGui import QPixmap, QIcon, QCursor, QImage
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLineEdit, QComboBox,
                               QListWidget, QListWidgetItem, QFileDialog, QMessageBox, QMenu,
                               QInputDialog, QProgressDialog)

from database.repository import path_key
from services.cache import cache_path, cache_files
from services.scanner import FORMATS, discover, inspect_paths, moved_files
from services.tasks import Work, ReadCovers, COVER_SIZE
from services.workdir import DEFAULT_WORKDIR, configured_workdir, save_workdir
from ui.common import button, label, clock


class LibraryItem(QListWidgetItem):
    def __lt__(self, other):
        return self.sort_key < other.sort_key


class Library:
    def toolbar(self):
        bar = QWidget()
        bar.setObjectName('bar')
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 9, 14, 9)
        row.addWidget(label('映格', 'brand'))
        self.left = button('\ue8fd', lambda: self.toggle(self.lib), 'icon', '视频列表')
        self.right = button('\ue946', lambda: self.toggle(self.info), 'icon', '视频信息')
        for control in (self.left, self.right):
            control.setCheckable(True)
        row.addWidget(self.left)
        row.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索视频或路径')
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(500)
        self.search.setMinimumWidth(130)
        self.search_timer = QTimer(self, singleShot=True, interval=200)
        self.search_timer.timeout.connect(self.filter)
        self.search.textEdited.connect(lambda: self.search_timer.start())
        self.search.textChanged.connect(self.search_changed)
        row.addWidget(self.search, 3)
        row.addStretch()
        row.addWidget(button('＋ 添加文件夹', self.folder, 'primary'))
        tools = button('更多', self.show_tools, tip='视频库和播放设置')
        row.addWidget(tools)
        row.addWidget(self.right)
        return bar

    def library(self):
        panel = QWidget()
        panel.setObjectName('side')
        panel.setMinimumWidth(180)
        layout = QVBoxLayout(panel)
        row = QHBoxLayout()
        row.addWidget(label('视频列表', 'heading'))
        self.count = label('0', 'muted')
        row.addWidget(self.count)
        row.addStretch()
        row.addWidget(button('\ue81c', self.history, 'icon', '加载全部历史'))
        layout.addLayout(row)
        self.mode = QComboBox()
        self.mode.addItems(['全部视频', '我的收藏', '已评分', '文件不存在', '同名文件', '内容重复', '路径重复'])
        self.mode.currentIndexChanged.connect(self.mode_changed)
        layout.addWidget(self.mode)
        self.order = QComboBox()
        self.order.addItems(['导入顺序', '评分 ↓', '时长 ↓', '大小 ↓', '名称 ↑'])
        self.order.currentIndexChanged.connect(self.sort_items)
        layout.addWidget(self.order)
        self.list = QListWidget()
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.context_menu)
        self.list.installEventFilter(self)
        self.list.setIconSize(COVER_SIZE)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.currentItemChanged.connect(self.select)
        self.list.itemClicked.connect(self.activate_selection)
        layout.addWidget(self.list)
        layout.addWidget(button('加载历史记录', self.history))
        return panel

    def init_library(self):
        self.rows = {}
        self.available = {}
        self.duplicates = set()
        self.next_ordinal = 0
        self.operation = None
        self.progress = QProgressDialog('', '取消', 0, 0, self)
        self.progress.setWindowTitle('映格')
        self.progress.setMinimumDuration(400)
        self.progress.setAutoClose(False)
        # Stop Qt's initial auto-show timer until a task explicitly shows the dialog.
        self.progress.reset()
        self.progress.canceled.connect(self.cancel_operation)
        self.results.progress.connect(self.report)
        self.results.finished.connect(self.finished)
        self.setAcceptDrops(True)
        self.resort = QTimer(self, singleShot=True, interval=350)
        self.resort.timeout.connect(self.sort_items)

    def cancel_operation(self):
        if self.operation:
            self.operation.set()
            self.operation = None
            self.progress.hide()
            self.finish_import()

    def work(self, title, action, done):
        self.cancel_operation()
        self.operation = Event()
        self.done = done
        self.progress.reset()
        self.progress.setRange(0, 0)
        self.progress.setLabelText(title)
        self.progress.show()
        self.work_pool.start(Work(self.results, self.operation, action))

    def report(self, token, text):
        if token is self.operation:
            self.progress.setLabelText(text)

    def finished(self, token, value):
        if token is not self.operation or self.results.stopped.is_set():
            return
        self.operation = None
        self.progress.hide()
        done, self.done = self.done, None
        if isinstance(value, Exception):
            QMessageBox.warning(self, '操作未完成', str(value))
        else:
            done(value)

    def folder(self):
        folder = QFileDialog.getExistingDirectory(self, '选择视频文件夹')
        if folder:
            self.scan([folder])

    def scan(self, roots):
        self.work('正在扫描文件夹…', lambda stop, report: discover(roots, stop, report),
                  self.begin_import)

    def begin_import(self, result):
        paths, errors = result
        if errors:
            QMessageBox.warning(self, '扫描文件夹', f'{errors} 个目录无法访问。')
        if not paths:
            QMessageBox.information(self, '映格', '没有找到支持的视频。')
            return
        token = self.operation = Event()
        self.progress.reset()
        self.progress.setRange(0, len(paths))
        self.progress.setLabelText('正在导入，取消后保留已添加的视频')
        self.progress.show()
        self.reset_filter()

        def batch(index=0):
            if token is not self.operation or self.results.stopped.is_set():
                return
            end = min(index + 100, len(paths))
            self.add(paths[index:end], batch=True)
            self.progress.setValue(end)
            if end < len(paths):
                QTimer.singleShot(1, self, lambda: batch(end))
            else:
                self.operation = None
                self.progress.hide()
                self.finish_import()
        batch()

    def finish_import(self):
        if not self.results.stopped.is_set():
            if self.order.currentIndex():
                self.sort_items()
            self.filter()

    def reset_filter(self):
        self.search_timer.stop()
        with QSignalBlocker(self.search), QSignalBlocker(self.mode):
            self.search.clear()
            self.mode.setCurrentIndex(0)

    def history(self):
        self.cancel_operation()
        self.cover_pool.clear()
        self.reset_filter()
        token = self.operation = Event()

        def page(after=0):
            if self.operation is not token or self.results.stopped.is_set():
                return
            rows = self.repo.history_page(after, 200)
            previous = self.list.currentItem()
            with QSignalBlocker(self.list):
                self.insert_rows(rows)
                if after == 0:
                    self.filter()
            if self.list.currentItem() is not previous:
                self.select(self.list.currentItem(), cache_only=True)
            pending = [(r['path'], r['uuid']) for r in rows if r['cache_version'] != -1
                       and self.items[r['path']].icon().isNull()
                       and self.items[r['path']] is not self.list.currentItem()]
            for i in range(0, len(pending), 24):
                self.cover_pool.start(ReadCovers(self.results, pending[i:i+24]))
            if len(rows) == 200:
                QTimer.singleShot(1, self, lambda: page(rows[-1]['sequence']))
            else:
                self.operation = None
                self.finish_import()
        page()

    def insert_rows(self, rows):
        for row in rows:
            path = row['path']
            if path in self.items:
                continue
            item = LibraryItem(Path(path).name)
            item.setToolTip(path)
            item.setData(Qt.UserRole, path)
            item.setSizeHint(QSize(0, 76))
            item.ordinal = self.next_ordinal
            self.next_ordinal += 1
            self.items[path] = item
            self.rows[path] = row
            self.list.addItem(item)
            if row['duration']:
                item.setText(f'{Path(path).name}\n{clock(row["duration"])}')
        self.count.setText(str(len(self.items)))

    def add(self, paths, batch=False):
        if not batch:
            self.reset_filter()
        rows = self.repo.register(paths)
        self.insert_rows(rows)
        if not batch:
            self.finish_import()
        elif self.list.currentRow() < 0:
            self.list.setCurrentRow(0)
        for row in rows:
            if self.current and row['path'] == self.current.path:
                self.activate_selection()
            else:
                self.queue.submit(row, self.snapshot_count)
        self.dispatch()

    def dispatch(self):
        if self.queue.running or not self.queue.pending:
            return
        viewport = self.list.viewport()
        visible = []
        step = max(1, self.list.sizeHintForRow(0)) if self.list.count() else 76
        for y in range(0, viewport.height(), step):
            item = self.list.itemAt(QPoint(5, y))
            if item:
                visible.append(item.data(Qt.UserRole))
        self.queue.dispatch(visible)

    def show_covers(self, covers):
        if self.results.stopped.is_set():
            return
        for path, uid, image in covers:
            item = self.items.get(path)
            if (not item or self.rows[path]['uuid'] != uid or self.rows[path]['cache_version'] == -1
                    or not item.icon().isNull()):
                continue
            if not image.isNull():
                item.setIcon(QIcon(QPixmap.fromImage(image)))
            else:
                item.setText(f'{Path(path).name}\n暂无缓存')

    def sort_items(self):
        mode = self.order.currentIndex()
        for path, item in self.items.items():
            r = self.rows[path]
            item.sort_key = (item.ordinal, -r['score'], -(r['duration'] or 0),
                             -(r['file_size'] or 0), Path(path).name.casefold())[mode]
        self.list.sortItems()
        if self.list.currentItem():
            self.list.scrollToItem(self.list.currentItem())

    def search_changed(self):
        if not self.search_timer.isActive():
            self.filter()

    def mode_changed(self):
        mode = self.mode.currentIndex()
        self.filter()
        if mode in (3, 5):
            self.check_files()

    def check_files(self):
        duplicate = self.mode.currentIndex() == 5
        paths = list(self.items) if duplicate else [p for p in self.items if p not in self.available]
        if not paths:
            return

        def apply(result):
            availability, matches = result
            self.available.update({p: v for p, v in availability.items() if p in self.rows})
            if duplicate:
                self.duplicates = matches
            self.filter()
        self.work('正在检查文件…',
                  lambda stop, report: inspect_paths(paths, stop, report, duplicate), apply)

    def filter(self):
        text = self.search.text().casefold()
        mode = self.mode.currentIndex()
        names = Counter(Path(p).name.casefold() for p in self.items) if mode == 4 else {}
        aliases = Counter(row['path_key'] for row in self.rows.values()) if mode == 6 else {}
        count = 0
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            path = item.data(Qt.UserRole)
            row = self.rows[path]
            show = text in path.casefold() and (
                mode == 0 or (mode == 1 and row['uuid'] in self.favorites)
                or (mode == 2 and row['score'] > 0)
                or (mode == 3 and self.available.get(path) is False)
                or (mode == 4 and names[Path(path).name.casefold()] > 1)
                or (mode == 5 and path in self.duplicates)
                or (mode == 6 and aliases[row['path_key']] > 1))
            if item.isHidden() == show:
                item.setHidden(not show)
            if show:
                count += 1
                if first is None:
                    first = item
        self.count.setText(str(count))
        current = self.list.currentItem()
        if not current or current.isHidden():
            self.list.setCurrentItem(first)

    def context_menu(self, pos):
        item = self.list.itemAt(pos)
        if not item:
            return
        self.list.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction('播放 / 暂停', self.play)
        menu.addAction('收藏 / 取消收藏', self.star)
        menu.addAction('复制完整路径', self.copy_path)
        menu.addAction('打开所在文件夹', lambda: self.open_path(True))
        menu.addAction('重新生成快照', self.refresh)
        menu.addAction('修改路径', self.relink)
        menu.addSeparator()
        menu.addAction('从视频库移除…', self.remove_current)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def show_tools(self):
        menu = QMenu(self)
        menu.addAction('批量修复路径…', self.repair_paths)
        menu.addAction('重新检查文件', self.recheck)
        menu.addAction('快照数量…', self.choose_count)
        menu.addAction('缓存占用与清理…', self.cache_usage)
        self.workdir_menu(menu.addMenu('工作目录'))
        menu.addAction('播放诊断…', self.diagnostics)
        menu.addAction('取消后台任务', self.stop_jobs)
        menu.exec(QCursor.pos())
        menu.deleteLater()

    def workdir_menu(self, menu):
        current, saved = Path.cwd(), configured_workdir()
        menu.addAction(f'当前：{current}'.replace('&', '&&')).setEnabled(False)
        if saved != current:
            menu.addAction(f'下次启动：{saved}'.replace('&', '&&')).setEnabled(False)
        menu.addSeparator()
        menu.addAction('选择文件夹…', self.choose_workdir)
        reset = menu.addAction('恢复默认目录', lambda: self.change_workdir(DEFAULT_WORKDIR))
        reset.setEnabled(saved != DEFAULT_WORKDIR)

    def choose_workdir(self):
        folder = QFileDialog.getExistingDirectory(self, '选择工作目录', str(Path.cwd()))
        if folder:
            self.change_workdir(Path(folder))

    def change_workdir(self, path):
        if path == configured_workdir():
            return
        message = (f'下次启动时使用以下工作目录？\n{path}\n\n'
                   '视频库、快照和偏好设置将从该目录读取。空目录会创建新库，原数据不会自动迁移。')
        if QMessageBox.question(self, '更改工作目录', message) != QMessageBox.Yes:
            return
        try:
            save_workdir(path)
        except OSError as exc:
            QMessageBox.warning(self, '无法设置工作目录', str(exc))

    def stop_jobs(self):
        self.cancel_operation()
        self.queue.clear()
        self.cover_pool.clear()
        self.skip_generation = True
        if '生成中' in self.caption.text():
            self.caption.setText('视频快照  ·  已取消')

    def recheck(self):
        self.available.clear()
        self.check_files()

    def remove_current(self):
        if not self.current:
            return
        path, uid = self.current.path, self.current.uid
        if QMessageBox.question(self, '移除视频', f'从库中移除「{Path(path).name}」及其评分、收藏和快照？原文件会保留。') != QMessageBox.Yes:
            return
        self.queue.cancel(path)
        self.select(None)
        self.repo.delete(uid)
        self.favorites.discard(uid)
        self.available.pop(path, None)
        self.rows.pop(path)
        with QSignalBlocker(self.list):
            self.list.takeItem(self.list.row(self.items.pop(path)))
            self.list.setCurrentItem(None)
        self.filter()
        try:
            cache_path(uid).unlink(missing_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, '快照未删除', str(exc))
        if self.mode.currentIndex() == 5:
            self.check_files()

    def relink(self):
        if not self.current:
            return
        path, _ = QFileDialog.getOpenFileName(self, '重新定位视频', os.path.dirname(self.current.path),
                                              '视频 (' + ' '.join('*'+s for s in FORMATS) + ')')
        if path and path_key(path) != path_key(self.current.path):
            self.apply_changes({self.current.uid: os.path.normpath(path)})

    def repair_paths(self):
        prompt = '输入旧盘符或旧目录，例如 D:\\视频'
        source, ok = QInputDialog.getText(self, '批量修复路径', prompt)
        if not ok or not source:
            return
        if len(source) == 2 and source.endswith(':'):
            source += os.sep
        if not os.path.isabs(source):
            QMessageBox.warning(self, '批量修复路径', '请输入绝对路径。')
            return
        target = QFileDialog.getExistingDirectory(self, '选择对应的新目录')
        if not target:
            return
        rows = self.repo.find_all()

        def confirm(changes):
            if not changes:
                QMessageBox.information(self, '批量修复路径', '未找到可修复的路径。')
            elif QMessageBox.question(self, '批量修复路径',
                    f'将 {len(changes)} 条失效路径从 {source} 更新到 {target}？不会移动文件。') == QMessageBox.Yes:
                self.apply_changes(changes)
        self.work('正在查找文件…',
                  lambda stop, report: moved_files(rows, source, target, stop, report), confirm)

    def apply_changes(self, changes):
        try:
            self.repo.relink(changes)
        except ValueError as exc:
            QMessageBox.warning(self, '修改路径', str(exc))
            return
        active = self.current and self.current.uid in changes
        if active:
            self.current = None
        for old, row in list(self.rows.items()):
            uid = row['uuid']
            if uid not in changes:
                continue
            self.queue.cancel(old)
            path = changes[uid]
            self.available.pop(old, None)
            self.available[path] = True
            self.rows.pop(old)
            self.rows[path] = self.repo.find_by_uuid(uid)
            item = self.items.pop(old)
            self.items[path] = item
            item.setData(Qt.UserRole, path)
            item.setToolTip(path)
            item.setText(Path(path).name)
            item.setIcon(QIcon())
        if active:
            self.select(self.list.currentItem())
        self.finish_import()
        if self.mode.currentIndex() == 5:
            self.check_files()

    def choose_count(self):
        choices = ['6', '8', '12', '16', '24', '32']
        text, ok = QInputDialog.getItem(self, '快照数量', '每个视频的快照数', choices,
                                        choices.index(str(self.snapshot_count)), False)
        if ok and int(text) != self.snapshot_count:
            self.snapshot_count = int(text)
            self.settings.setValue('snapshots', self.snapshot_count)
            for request in self.queue.pending.values():
                request.count = self.snapshot_count
            if self.current:
                self.refresh()

    def cache_usage(self):
        def measure(stop, report):
            files = []
            for path in cache_files():
                if stop():
                    break
                files.append((path, path.stat().st_size))
            return files

        def confirm(files):
            total = sum(size for _, size in files) / 1048576
            if QMessageBox.question(self, '缓存占用',
                    f'{len(files)} 份快照，共 {total:.1f} MB。清理全部快照？离线视频在原文件恢复前将无法预览。评分、收藏和原视频会保留。',
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            self.stop_jobs()
            self.work('正在清理快照…', clean, clear_icons)

        def clean(stop, report):
            for path in cache_files():
                if stop():
                    break
                path.unlink(missing_ok=True)

        def clear_icons(_):
            for path, item in self.items.items():
                item.setIcon(QIcon())
            if self.current:
                self.picture.image = QImage()
                if self.stage.currentWidget() is self.picture:
                    self.stage.setCurrentIndex(0)
                self.snaps.fill([], self.seek_snapshot)
                self.caption.setText('视频快照  ·  暂无缓存')

        self.work('正在统计缓存…', measure, confirm)
