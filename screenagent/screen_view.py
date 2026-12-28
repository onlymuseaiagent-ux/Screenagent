"""Selected-display capture and a noninteractive guidance overlay."""

import ctypes as C
import sys
from ctypes import wintypes as W
from dataclasses import dataclass
from math import atan2, cos, hypot, sin

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QLocale, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF, QScreen
from PySide6.QtWidgets import QWidget

from .guide import Guidance, Mark


def exclude_from_capture(window: QWidget, exclude: bool = True) -> bool:
    if sys.platform != "win32":
        return False
    api = C.WinDLL("user32", use_last_error=True)
    api.SetWindowDisplayAffinity.argtypes = [W.HWND, W.DWORD]
    api.SetWindowDisplayAffinity.restype = W.BOOL
    return bool(api.SetWindowDisplayAffinity(int(window.winId()), 0x11 if exclude else 0))


class WindowAnchor:
    def __init__(self) -> None:
        self._api = None
        if sys.platform == "win32":
            self._api = api = C.WinDLL("user32", use_last_error=True)
            api.GetForegroundWindow.restype = W.HWND
            api.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
            api.GetWindowRect.restype = W.BOOL

    def current(self) -> tuple:
        api = self._api
        if api is None:
            return ()
        window = api.GetForegroundWindow()
        bounds = W.RECT()
        if window and api.GetWindowRect(window, C.byref(bounds)):
            return window, bounds.left, bounds.top, bounds.right, bounds.bottom
        return ()


@dataclass(frozen=True)
class CapturedScreen:
    image: QImage
    fingerprint: bytes
    geometry: tuple[int, int, int, int]

    def patch(self, mark: Mark) -> bytes:
        x, y, width, height = mark.rect(self.image.width(), self.image.height())
        region = self.image.copy(int(x), int(y), max(1, int(width)), max(1, int(height)))
        return _fingerprint(region)

    def jpeg(self, size: int = 1440, region=None) -> bytes:
        image = self.image.copy(*region) if region else self.image
        if max(image.width(), image.height()) > size:
            image = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "JPEG", 81):
            raise RuntimeError("화면 이미지를 변환할 수 없습니다.")
        return bytes(data)


def _fingerprint(image: QImage) -> bytes:
    tiny = image.scaled(20, 12).convertToFormat(QImage.Format.Format_Grayscale8)
    return bytes(value >> 4 for value in tiny.constBits())


def capture(screen: QScreen) -> CapturedScreen:
    image = screen.grabWindow(0).toImage()
    if image.isNull():
        raise RuntimeError("선택한 화면을 캡처할 수 없습니다.")
    return CapturedScreen(image, _fingerprint(image), screen.geometry().getRect())


def _callout_position(screen: QRectF, target: QRectF, width: float, height: float) -> QRectF:
    margin = 14.0
    if target.right() + 44 + width <= screen.right() - margin:
        x, y = target.right() + 44, target.center().y() - height / 2
    elif target.left() - 44 - width >= screen.left() + margin:
        x, y = target.left() - 44 - width, target.center().y() - height / 2
    else:
        x = target.center().x() - width / 2
        y = target.bottom() + 34 if target.bottom() + 34 + height <= screen.bottom() else target.top() - 34 - height
    x = max(margin, min(screen.right() - width - margin, x))
    y = max(margin, min(screen.bottom() - height - margin, y))
    return QRectF(x, y, width, height)


class GuideOverlay(QWidget):
    cleared = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, (
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
        ))
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.mark: Mark | None = None
        self.caption = ""
        self.excluded = False
        self._timer = QTimer(self, interval=30000, singleShot=True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self.clear)

    def show_guidance(self, screen: QScreen, guidance: Guidance) -> None:
        self.clear()
        if guidance.mark is None:
            return
        self.mark, self.caption = guidance.mark, guidance.caption
        self.setGeometry(screen.geometry())
        self.excluded = exclude_from_capture(self)
        self.show()
        self.raise_()
        self._timer.start()

    def clear(self) -> None:
        visible = self.mark is not None
        self._timer.stop()
        self.mark = None
        self.caption = ""
        self.hide()
        if visible:
            self.cleared.emit()

    def paintEvent(self, event) -> None:
        if not self.mark:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(*self.mark.rect(self.width(), self.height())).adjusted(-5, -5, 5, 5)
        screen = QRectF(self.rect())
        painter.setFont(QFont("Segoe UI", 12))
        width = min(350, max(1, self.width() - 28))
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap
        measured = painter.boundingRect(QRectF(0, 0, width - 28, 1000), int(flags), self.caption)
        height = min(max(62, measured.height() + 24), self.height() - 28)
        card = _callout_position(screen, box, width, height)
        accent = QColor("#6cf2d4")
        small_target = (0.5 <= box.width() / box.height() <= 2.0 and box.width() < 160)
        painter.setPen(QPen(QColor("#102a25"), 9))
        if small_target:
            painter.drawEllipse(box)
        else:
            painter.drawRoundedRect(box, 12, 12)
        painter.setPen(QPen(accent, 3))
        if small_target:
            painter.drawEllipse(box)
        else:
            painter.drawRoundedRect(box, 12, 12)
        self._arrow(painter, box, card, accent)
        painter.setBrush(QColor("#142321"))
        painter.drawRoundedRect(card, 12, 12)
        painter.setPen(QColor("#eef7f3"))
        painter.drawText(card.adjusted(14, 12, -14, -12), int(flags), self.caption)

    @staticmethod
    def _arrow(painter: QPainter, target: QRectF, card: QRectF, accent: QColor) -> None:
        start, end = card.center(), target.center()
        if card.intersects(target):
            return
        dx, dy = end.x() - start.x(), end.y() - start.y()
        scale = min(target.width() / 2 / max(abs(dx), 1), target.height() / 2 / max(abs(dy), 1))
        tip = QPointF(end.x() - scale * dx, end.y() - scale * dy)
        if hypot(dx, dy) < 1:
            return
        angle = atan2(dy, dx)
        painter.setPen(QPen(accent, 3))
        painter.drawLine(start, tip)
        painter.setBrush(accent)
        painter.drawPolygon(QPolygonF([
            tip, QPointF(tip.x() - 12 * cos(angle - 0.5), tip.y() - 12 * sin(angle - 0.5)),
            QPointF(tip.x() - 12 * cos(angle + 0.5), tip.y() - 12 * sin(angle + 0.5)),
        ]))


class SystemVoice:
    """Use installed Windows/Qt voices. No network voice service is selected."""

    def __init__(self, parent: QWidget) -> None:
        self.parent = parent
        self._voice = None
        self._locales = {}

    def speak(self, text: str) -> bool:
        from PySide6.QtTextToSpeech import QTextToSpeech

        if self._voice is None:
            engines = QTextToSpeech.availableEngines()
            if not engines:
                return False
            engine = next((name for name in ("sapi", "winrt") if name in engines), engines[0])
            self._voice = QTextToSpeech(engine, self.parent)
        voice = self._voice
        lang = QLocale.Language.Korean if any("\uac00" <= char <= "\ud7a3" for char in text) else QLocale.Language.English
        locale = self._locales.get(lang)
        if locale is None:
            locale = next((item for item in voice.availableLocales() if item.language() == lang), None)
            if locale is None:
                return False
            self._locales[lang] = locale
        if voice.locale() != locale:
            voice.setLocale(locale)
        if not voice.availableVoices():
            return False
        voice.say(text)
        return True

    def stop(self) -> None:
        if self._voice is not None:
            self._voice.stop()

    def speaking(self) -> bool:
        return self._voice is not None and self._voice.state().name in ("Speaking", "Synthesizing")
