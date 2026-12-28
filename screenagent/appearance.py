"""Screenagent's compact voice panel and live audio level."""

from array import array
from collections import deque
from time import monotonic

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QIcon, QPixmap
from PySide6.QtWidgets import QWidget


STYLE = """
QWidget { color: #20283e; font-size: 13px; font-family: "Malgun Gothic","Noto Sans CJK KR","Segoe UI"; }
QDialog, QWidget#bar, QTabWidget::pane { background: #f5f7fb; }
QLabel#name { font-size: 19px; font-weight: bold; letter-spacing: -0.5px; }
QLabel#phase { color: #4755b9; background: #e4e8ff; border-radius: 10px; padding: 3px 10px; font-weight: bold; }
QLabel#privacy, QLabel#hint { color: #515e77; font-size: 12px; }
QLabel#privacy { background: #e8edf6; padding: 8px 10px; border-radius: 8px; }
QLabel#warning { color: #90401a; }
QLabel#answer { background: #e9edff; color: #303c83; padding: 10px; border-radius: 9px; }
QWidget#voice { background: #202b50; border-radius: 15px; }
QWidget#voice QLabel { color: #c5cee9; font-size: 12px; }
QWidget#voice QLabel#headline { font-size: 18px; font-weight: bold; color: #ffffff; }
QPushButton, QComboBox, QLineEdit, QPlainTextEdit {
    border: 1px solid #d1d8e8; border-radius: 8px; padding: 7px 10px; background: white;
    selection-background-color: #4a59bc; selection-color: white;
}
QPushButton:hover, QComboBox:hover { background: #edf1ff; border-color: #9dabea; }
QPushButton:checked, QPushButton#primary {
    background: #4857c8; color: white; border-color: #4857c8; font-weight: bold;
}
QDialogButtonBox QPushButton:default { background: #4857c8; color: white; }
QPushButton#primary:hover, QPushButton:checked:hover { background: #3648b8; }
QPushButton#talk { background: #a5f0d6; color: #154538; border: none; padding: 10px 18px;
    font-weight: bold; font-size: 14px; border-radius: 11px; }
QPushButton#talk:hover { background: #c0ffe8; }
QPushButton#stop { background: #fff2f2; border-color: #ffcdcd; color: #af2738; font-weight: bold; }
QPushButton#stop:hover { background: #ffe0e2; }
QPushButton:disabled, QPushButton#primary:disabled, QComboBox:disabled {
    color: #8490a8; background: #edf0f6; border-color: #e2e6f0;
}
QPushButton:focus, QLineEdit:focus, QComboBox:focus { border-color: #4857c8; }
QTabWidget::pane { border: 1px solid #d7dfed; border-radius: 8px; }
QTabBar::tab { padding: 9px; color: #536181; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #3545ba; border-color: #4857c8; font-weight: bold; }
QCheckBox { spacing: 8px; padding: 3px 0; }
QComboBox QAbstractItemView { background: white; selection-background-color: #4857c8; selection-color: white; }
"""


def mic_icon():
    image = QPixmap(64, 64)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#164639"), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawRoundedRect(QRectF(23, 7, 18, 30), 9, 9)
    painter.drawArc(QRectF(14, 11, 36, 36), 180 * 16, 180 * 16)
    painter.drawLine(32, 47, 32, 57)
    painter.drawLine(24, 57, 40, 57)
    painter.end()
    return QIcon(image)


class Level(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(80, 32)
        self.levels = deque([0] * 16, maxlen=16)
        self.last = 0

    def feed(self, pcm):
        now = monotonic()
        if now - self.last < 0.045:
            return
        self.last = now
        values = array("h", pcm[:len(pcm) // 2 * 2])
        self.levels.append(min(1, (max(map(abs, values), default=0) / 10000) ** 0.6))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, v in enumerate(self.levels):
            painter.setPen(QPen(QColor("#a5f0d6" if v > 0.06 else "#7888b1"), 3,
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            y = 1 + 12 * v
            painter.drawLine(QPointF(2 + i * 5, 16 - y), QPointF(2 + i * 5, 16 + y))
        painter.end()
