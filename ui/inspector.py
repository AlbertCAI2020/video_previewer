import math
import os

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QTextOption, QDesktopServices
from PySide6.QtWidgets import (QScrollArea, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                               QTextEdit, QSlider, QApplication)

from ui.common import button, label


class Inspector:
    def inspector(self):
        panel = QScrollArea()
        panel.setMinimumWidth(210)
        panel.setWidgetResizable(True)
        side = QWidget()
        side.setObjectName('side')
        panel.setWidget(side)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(15, 16, 15, 16)
        layout.setSpacing(14)
        heading = QHBoxLayout()
        heading.addWidget(label('视频信息', 'heading'))
        heading.addStretch()
        heading.addWidget(button('\ue8c8', self.copy_path, 'icon', '复制完整路径'))
        layout.addLayout(heading)
        self.full_path = QTextEdit()
        self.full_path.setAccessibleName('视频完整路径')
        self.full_path.setReadOnly(True)
        self.full_path.setWordWrapMode(QTextOption.WrapAnywhere)
        self.full_path.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.full_path.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.full_path.setStyleSheet('border: none; background: transparent;')
        self.full_path.document().setDocumentMargin(0)
        # Let the inspector scroll as one panel, even for paths without spaces.
        self.full_path.document().documentLayout().documentSizeChanged.connect(
            lambda size: self.full_path.setFixedHeight(math.ceil(size.height())))
        layout.addWidget(self.full_path)
        self.fields = []
        grid = QGridLayout()
        for i, key in enumerate(('分辨率', '时长', '帧率', '大小', '编码')):
            grid.addWidget(label(key, 'muted'), i, 0)
            value = label('—')
            grid.addWidget(value, i, 1, Qt.AlignRight)
            self.fields.append(value)
        layout.addLayout(grid)
        layout.addSpacing(16)
        layout.addWidget(label('我的评分', 'heading'))
        self.score = label('0', 'value')
        layout.addWidget(self.score)
        self.rating = QSlider(Qt.Horizontal)
        self.rating.setRange(0, 100)
        self.rating.valueChanged.connect(self.rate)
        self.rating.sliderReleased.connect(self.commit_rating)
        layout.addWidget(self.rating)
        self.favorite = button('♡  收藏', self.star)
        self.favorite.setCheckable(True)
        layout.addWidget(self.favorite)
        layout.addSpacing(16)
        layout.addWidget(label('快捷操作', 'heading'))
        layout.addWidget(button('打开所在文件夹', lambda: self.open_path(True)))
        layout.addWidget(button('重新生成快照', self.refresh))
        layout.addWidget(button('修改路径', self.relink))
        layout.addWidget(button('使用系统播放器', lambda: self.open_path(False)))
        layout.addStretch()
        return panel

    def show_star(self):
        on = self.current.uid in self.favorites
        self.favorite.setChecked(on)
        self.favorite.setText('♥  已收藏' if on else '♡  收藏')

    def star(self):
        uid = self.current.uid
        with self.repo.conn as db:
            if uid in self.favorites:
                db.execute('DELETE FROM favorites WHERE uuid=?', (uid,))
                self.favorites.remove(uid)
            else:
                db.execute('INSERT OR IGNORE INTO favorites VALUES (?)', (uid,))
                self.favorites.add(uid)
        self.show_star()
        if self.mode.currentIndex() == 1:
            self.filter()

    def copy_path(self):
        QApplication.clipboard().setText(self.full_path.toPlainText())

    def open_path(self, folder):
        path = self.current.path
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path) if folder else path))

    def rate(self, score):
        self.score.setText(f'{score} / 100')
        if not self.rating.isSliderDown():
            self.commit_rating()

    def commit_rating(self):
        score = self.rating.value()
        if self.current and self.current.score != score:
            self.repo.update_score(self.current.uid, score)
            self.current.score = score
            self.rows[self.current.path]['score'] = score
            if self.mode.currentIndex() == 2:
                self.filter()
            if self.order.currentIndex() == 1:
                self.sort_items()
