from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton


def clock(ms):
    minutes, seconds = divmod(max(0, int(ms)) // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    return (f'{hours}:' if hours else '') + f'{minutes:02}:{seconds:02}'


def label(text, style=''):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(style)
    return widget


def button(text, action, style='', tip=''):
    widget = QPushButton(text)
    widget.setObjectName(style)
    widget.setToolTip(tip)
    widget.setAccessibleName(tip or text)
    widget.setCursor(Qt.PointingHandCursor)
    widget.clicked.connect(action)
    return widget
