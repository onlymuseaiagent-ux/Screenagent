"""Interactive local checks. No provider, account, network or settings access."""

from array import array
from io import BytesIO
import platform
import wave

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QGridLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from .actions import Kind, Step
from .audio import Microphone
from .desktop import WindowsDesktop, input_stamp
from .guide import Guidance, Mark
from .jobs import Jobs
from .local_voice import LocalVoice, default_voice
from .appearance import STYLE
from .screen_view import GuideOverlay, SystemVoice, capture
from .shortcuts import DEFAULT_DICTATION, DEFAULT_STOP
from .win_hotkeys import WindowsHotkeys


class Diagnostics(QWidget):
    def __init__(self, app):
        super().__init__()
        self.setWindowTitle("Screenagent · Windows 기기 점검")
        self.resize(560, 440)
        self.app = app
        self.jobs = Jobs(self._refresh, self)
        self.overlay = GuideOverlay(self)
        self.voice = SystemVoice(self)
        self.hotkeys = None
        self.culture = ""
        self.mic = Microphone(self)
        self.mic.failed.connect(self._mic_error)
        self.timer = QTimer(self, interval=3000, singleShot=True)
        self.timer.timeout.connect(self._end_recording)
        self.indicator = QLabel()
        self.display = QComboBox()
        for monitor in app.screens():
            self.display.addItem(monitor.name() or "기본 화면", monitor)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(100)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("API 키와 인터넷이 필요 없습니다. 원하는 검사만 선택하세요.\n"
                                "화면과 녹음은 메모리에서 확인한 뒤 버립니다. 새 앱 창은 직접 닫아 주세요."))
        layout.addWidget(self.display)
        grid = QGridLayout()
        layout.addLayout(grid)
        self.buttons = []
        for index, (title, check) in enumerate((
            ("화면 1장 캡처 · 중앙 표시", self._screen),
            ("한국어 안내 듣기", self._speak),
            ("마이크 3초 녹음", self._record),
            ("기본 단축키 등록 · 입력 감지", self._keys),
            ("새 메모장에 시험 문장 쓰기", lambda: self._desktop(Kind.NOTE)),
            ("새 계산기에서 123 × 45", lambda: self._desktop(Kind.CALCULATE)),
            ("기본 한국어 인식 · 3초", lambda: self._record(default_voice())),
            ("Windows 영어 인식 · 3초", lambda: self._record("en-US")),
        )):
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, fn=check: self._check(fn))
            grid.addWidget(button, index // 2, index % 2)
            self.buttons.append(button)
        layout.addWidget(self.indicator)
        layout.addWidget(self.log)
        stop = QPushButton("검사 중단 · 단축키 해제")
        stop.clicked.connect(self._stop)
        layout.addWidget(stop)
        self._log(f"{platform.system()} {platform.version()} · {platform.machine()} · Python {platform.python_version()}")
        self._refresh()

    def _log(self, message):
        self.log.appendPlainText(message)

    def _refresh(self):
        running = self.jobs.in_flight("desktop", "recognize")
        for item in [self.display, *self.buttons]:
            item.setEnabled(not running and not self.mic.active)
        state = "녹음 중 · 지금 말하세요" if self.mic.active else "마이크 꺼짐"
        if running:
            state += " · 음성 인식 중" if self.jobs.active("recognize") else " · 검사 중"
        if self.hotkeys:
            state += " · 단축키 검사 중"
        self.indicator.setText(state + " · 외부 전송 없음")

    def _check(self, fn):
        try:
            fn()
        except (OSError, RuntimeError, ImportError) as error:
            self._log(f"확인 필요 · {error}")
        self._refresh()

    def _monitor(self):
        screen = self.display.currentData()
        if screen is None or screen not in self.app.screens():
            raise RuntimeError("모니터 구성이 변경됐습니다. 검사를 다시 여세요.")
        return screen

    def _screen(self):
        screen = self._monitor()
        frame = capture(screen)
        if not frame.jpeg().startswith(b"\xff\xd8"):
            raise RuntimeError("JPEG 변환에 실패했습니다.")
        self._log(f"캡처 성공 · {frame.image.width()} × {frame.image.height()} · "
                  f"배율 {screen.devicePixelRatio():.2f} · 가운데 표시를 확인하세요.")
        self.overlay.show_guidance(screen, Guidance("이곳이 화면 중앙입니다.", Mark(450, 450, 550, 550)))

    def _speak(self):
        if not self.voice.speak("한국어 음성 안내를 확인합니다."):
            raise RuntimeError("한국어 시스템 음성을 사용할 수 없습니다.")
        self._log("시스템에 재생을 요청했습니다. 스피커에서 안내가 들리는지 확인하세요.")

    def _record(self, culture=""):
        self.culture = culture
        self.voice.stop()
        self.mic.start()
        self.timer.start()

    def _mic_error(self, message):
        self.timer.stop()
        self.mic.cancel()
        self._log("마이크 확인 필요 · " + message)
        self._refresh()

    def _end_recording(self):
        try:
            clip = self.mic.finish()
            with wave.open(BytesIO(clip.data), "rb") as sound:
                peak = max(map(abs, array("h", sound.readframes(sound.getnframes()))), default=0)
                if peak < 100:
                    raise RuntimeError("입력 신호가 약합니다. 음소거와 마이크를 확인하세요.")
                self._log(f"마이크 신호 확인 · {sound.getframerate()} Hz · 최대 {peak / 32768:.1%}")
            if self.culture:
                voice = LocalVoice(self.culture)
                self.jobs.start("recognize", lambda cancel: voice.transcribe(clip, cancel),
                                lambda result, error: self._log(error or ("인식 결과 · " +
                                                               (result.raw or "들린 말이 없습니다."))))
        except (RuntimeError, wave.Error) as error:
            self._mic_error(str(error))
        self._refresh()

    def _keys(self):
        self._release_keys()
        if input_stamp() is None:
            raise RuntimeError("Windows 사용자 입력 정보를 확인할 수 없습니다.")
        self.hotkeys = WindowsHotkeys(int(self.winId()))
        self.app.installNativeEventFilter(self.hotkeys)
        issues = self.hotkeys.configure([
            (DEFAULT_DICTATION, lambda: self._log("Caps Lock 두 번 감지")),
            (DEFAULT_STOP, lambda: self._stop(True)),
        ])
        self._log("사용자 입력 시각 확인 · Caps Lock을 두 번 누르고 Ctrl+F10으로 중단하세요.")
        for issue in issues:
            self._log(issue)

    def _desktop(self, kind):
        name = self._monitor().name()
        steps = ([Step(Kind.NOTE), Step(Kind.APPEND, "Screenagent 한글 입력 확인 123")]
                 if kind == Kind.NOTE else [Step(Kind.CALCULATE, "123*45")])
        driver = WindowsDesktop()

        def work(cancel):
            for step in steps:
                if cancel.is_set():
                    return ""
                message = driver.perform(step, name, cancel, None)
            return message

        self.jobs.start("desktop", work, lambda result, error: self._log(
            "확인 필요 · " + error if error else "성공 · " + result
        ))

    def _release_keys(self):
        if self.hotkeys:
            self.hotkeys.clear()
            self.app.removeNativeEventFilter(self.hotkeys)
            self.hotkeys = None

    def _stop(self, hotkey=False):
        self._release_keys()
        self.timer.stop()
        self.mic.cancel()
        self.voice.stop()
        self.overlay.clear()
        self.jobs.cancel()
        self._log(("Ctrl+F10 감지 · " if hotkey else "") + "검사 중단 · 단축키 해제")
        self._refresh()

    def closeEvent(self, event):
        self._stop()
        self.jobs.close()
        super().closeEvent(event)


def run() -> int:
    app = QApplication([])
    app.setStyleSheet(STYLE)
    window = Diagnostics(app)
    window.show()
    return app.exec()
