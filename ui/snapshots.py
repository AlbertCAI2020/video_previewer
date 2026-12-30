from PySide6.QtCore import Qt, QRect, QTimer, Signal
from PySide6.QtGui import QImage, QColor, QPainter, QPixmap
from PySide6.QtWidgets import QWidget, QLabel, QScrollArea, QSizePolicy

from ui.common import clock


class Picture(QWidget):
    clicked = Signal()

    def __init__(self, stamp=''):
        super().__init__()
        self.image = QImage()
        self.stamp = stamp
        self.popup = None
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

    def display(self, image):
        if not image.isNull():
            self.image = image
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#090a0e'))
        if not self.image.isNull():
            bounds = QRect(self.image.rect())
            bounds.setSize(bounds.size().scaled(self.size(), Qt.KeepAspectRatio))
            bounds.moveCenter(self.rect().center())
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(bounds, self.image)
        if self.stamp:
            box = QRect(self.width()-76, self.height()-24, 74, 22)
            painter.fillRect(box, QColor(0, 0, 0, 165))
            painter.setPen(Qt.white)
            painter.drawText(box, Qt.AlignCenter, self.stamp)
            if self.underMouse():
                painter.setPen(QColor('#bb99ff'))
                painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.stamp and not self.image.isNull():
            self.update()
            QTimer.singleShot(320, self, self.enlarge)

    def enlarge(self):
        if not self.underMouse() or not self.isVisible() or self.popup:
            return
        self.popup = QLabel(self, Qt.ToolTip)
        self.popup.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.popup.setPixmap(QPixmap.fromImage(self.image).scaled(
            460, 300, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.popup.adjustSize()
        rect = self.screen().availableGeometry()
        pos = self.mapToGlobal(self.rect().topLeft())
        x = min(pos.x(), rect.right() - self.popup.width())
        y = pos.y() - self.popup.height() - 4
        if y < rect.top():
            y = pos.y() + self.height() + 4
        self.popup.move(max(rect.left(), x), y)
        self.popup.show()

    def leaveEvent(self, event):
        self.dismiss()
        self.update()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.dismiss()
        super().hideEvent(event)

    def dismiss(self):
        if self.popup:
            self.popup.hide()
            self.popup.deleteLater()
            self.popup = None

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()


class Snapshots(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setWidget(QWidget())
        self.tiles = []
        self.duration = 0
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setMinimumHeight(80)

    def fill(self, frames, seek, count=12):
        self.step = 96 / count
        for tile in self.tiles:
            tile.hide()
            tile.deleteLater()
        self.tiles.clear()
        for i, frame in enumerate(frames, 1):
            tile = Picture(f'{int(round(i * self.step))}%')
            tile.setParent(self.widget())
            tile.display(frame)
            tile.clicked.connect(lambda percent=int(round(i * self.step)), image=tile.image: seek(percent, image))
            self.tiles.append(tile)
            tile.show()
        self.set_duration(self.duration)
        self.arrange()
        self.verticalScrollBar().setValue(0)

    def set_duration(self, duration):
        self.duration = duration
        for i, tile in enumerate(self.tiles, 1):
            tile.stamp = clock(duration * int(round(i * self.step)) // 100) if duration else f'{int(round(i * self.step))}%'
            tile.update()

    def arrange(self):
        width = self.viewport().width()
        self.columns = max(1, min(6, width // 155))
        stride = (width + 6) // self.columns
        height = max(64, int((stride - 6) * 9 / 16))
        rows = (len(self.tiles) + self.columns - 1) // self.columns
        self.widget().setMinimumHeight(max(0, rows * (height + 6) - 6))
        for i, tile in enumerate(self.tiles):
            row, col = divmod(i, self.columns)
            tile.setGeometry(col * stride, row * (height + 6), stride - 6, height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()
