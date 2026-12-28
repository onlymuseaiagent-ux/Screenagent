"""Compact desktop bar and keyboard settings."""

from collections.abc import Callable

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .session import AgentRequest, Mode, Phase, Session
from .shortcuts import DEFAULT_DICTATION, DEFAULT_STOP, KEYS, Modifier, Shortcut, ensure_distinct
from .win_hotkeys import WindowsHotkeys

STYLE = """
QWidget { background: #142321; color: #eef7f3; font-size: 13px; }
QLabel#name { font-size: 19px; font-weight: bold; }
QLabel#phase { color: #b5f4d4; font-weight: bold; }
QLabel#privacy, QLabel#hint { color: #acd0c3; }
QLabel#warning { color: #ffd8a0; }
QPushButton, QComboBox, QLineEdit {
    border: 1px solid #52776c; border-radius: 6px; padding: 6px 10px; background: #203731;
}
QPushButton:checked, QPushButton#primary {
    background: #aff4d5; color: #10251d; border-color: #aff4d5; font-weight: bold;
}
QPushButton#stop { border-color: #ec9f92; color: #ffd5cc; }
QPushButton:disabled { color: #a1b4ac; background: #22312e; border-color: #43564e; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus { border-color: #b5f4d4; }
"""

MODIFIER_OPTIONS = (
    ("단독 키", Modifier.NONE),
    ("Ctrl+", Modifier.CTRL),
    ("Shift+", Modifier.SHIFT),
    ("Alt+", Modifier.ALT),
    ("Ctrl+Shift+", Modifier.CTRL | Modifier.SHIFT),
    ("Ctrl+Alt+", Modifier.CTRL | Modifier.ALT),
    ("Shift+Alt+", Modifier.SHIFT | Modifier.ALT),
    ("Ctrl+Shift+Alt+", Modifier.CTRL | Modifier.SHIFT | Modifier.ALT),
)


def load_shortcut(settings: QSettings, name: str, default: Shortcut) -> Shortcut:
    try:
        return Shortcut(
            str(settings.value(f"{name}/key", default.key)),
            Modifier(int(settings.value(f"{name}/modifiers", int(default.modifiers)))),
            int(settings.value(f"{name}/taps", default.taps)),
        )
    except (TypeError, ValueError):
        return default


def save_shortcut(settings: QSettings, name: str, shortcut: Shortcut) -> None:
    settings.setValue(f"{name}/key", shortcut.key)
    settings.setValue(f"{name}/modifiers", int(shortcut.modifiers))
    settings.setValue(f"{name}/taps", shortcut.taps)


class ShortcutPicker(QWidget):
    def __init__(self, shortcut: Shortcut) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.modifiers = QComboBox()
        self.key = QComboBox()
        self.taps = QComboBox()
        self.modifiers.setAccessibleName("조합키")
        self.key.setAccessibleName("기본 키")
        self.taps.setAccessibleName("누르는 횟수")
        for label, modifier in MODIFIER_OPTIONS:
            self.modifiers.addItem(label, int(modifier))
        self.modifiers.setCurrentIndex(self.modifiers.findData(int(shortcut.modifiers)))
        self.key.addItems(list(KEYS))
        self.key.setCurrentText(shortcut.key)
        self.taps.addItem("한 번", 1)
        self.taps.addItem("두 번", 2)
        self.taps.setCurrentIndex(shortcut.taps - 1)
        for widget in (self.modifiers, self.key, self.taps):
            row.addWidget(widget)
        self.modifiers.currentIndexChanged.connect(self._update_taps)
        self._update_taps()

    def _update_taps(self) -> None:
        self.taps.setEnabled(self.modifiers.currentData() == 0)

    def binding(self) -> Shortcut:
        modifiers = Modifier(self.modifiers.currentData())
        taps = 1 if modifiers else self.taps.currentData()
        return Shortcut(self.key.currentText(), modifiers, taps)


class ShortcutDialog(QDialog):
    def __init__(self, parent: QWidget, dictation: Shortcut, stop: Shortcut) -> None:
        super().__init__(parent)
        self.setWindowTitle("Screenagent 단축키")
        self.dictation = ShortcutPicker(dictation)
        self.stop = ShortcutPicker(stop)
        self.error = QLabel()
        self.error.setObjectName("warning")
        self.error.setWordWrap(True)
        self.bindings = (dictation, stop)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("받아쓰기", self.dictation)
        form.addRow("즉시 중단", self.stop)
        layout.addLayout(form)
        note = QLabel("단독 키는 Windows에도 전달됩니다. Space가 타이핑 중 작동하는 것을 줄이려면 두 번을 선택하세요.")
        note.setWordWrap(True)
        note.setObjectName("hint")
        layout.addWidget(note)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox()
        save = buttons.addButton("저장", QDialogButtonBox.ButtonRole.AcceptRole)
        cancel = buttons.addButton("취소", QDialogButtonBox.ButtonRole.RejectRole)
        save.clicked.connect(self._save)
        cancel.clicked.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self) -> None:
        try:
            self.bindings = self.dictation.binding(), self.stop.binding()
            ensure_distinct(*self.bindings)
        except ValueError as error:
            self.error.setText(str(error))
            return
        self.accept()


class ControlBar(QWidget):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.session = Session()
        self.settings = QSettings("Screenagent", "Screenagent")
        self.dictation_key = load_shortcut(self.settings, "dictation", DEFAULT_DICTATION)
        self.stop_key = load_shortcut(self.settings, "stop", DEFAULT_STOP)
        try:
            ensure_distinct(self.dictation_key, self.stop_key)
        except ValueError:
            self.dictation_key, self.stop_key = DEFAULT_DICTATION, DEFAULT_STOP
        self.hotkeys: WindowsHotkeys | None = None

        self.setWindowTitle("Screenagent")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        name = QLabel("Screenagent")
        name.setObjectName("name")
        header.addWidget(name)
        header.addStretch()
        self.phase = QLabel()
        self.phase.setObjectName("phase")
        header.addWidget(self.phase)
        header.addWidget(self._button("단축키 설정", self._edit_shortcuts))
        layout.addLayout(header)

        modes = QHBoxLayout()
        self.modes = QButtonGroup(self)
        self.dictation_mode = self._mode_button(Mode.DICTATION)
        self.agent_mode = self._mode_button(Mode.AGENT)
        modes.addWidget(self.dictation_mode)
        modes.addWidget(self.agent_mode)
        modes.addStretch()
        self.stop_button = self._button("즉시 중단", self._stop)
        self.stop_button.setObjectName("stop")
        modes.addWidget(self.stop_button)
        layout.addLayout(modes)

        self.privacy = QLabel("데모 · 마이크 꺼짐 · 화면 수집 꺼짐 · 외부 전송 없음")
        self.privacy.setObjectName("privacy")
        layout.addWidget(self.privacy)

        self.dictation_button = self._button("받아쓰기 예시 시작", self._toggle_dictation)
        self.dictation_button.setObjectName("primary")
        layout.addWidget(self.dictation_button)

        self.agent_controls = QWidget()
        agent_row = QHBoxLayout(self.agent_controls)
        agent_row.setContentsMargins(0, 0, 0, 0)
        self.command = QLineEdit()
        self.command.setPlaceholderText("예: 메모장에 오늘 할 일 정리해 줘")
        self.command.setAccessibleName("에이전트 명령")
        self.command.returnPressed.connect(self._start_agent)
        agent_row.addWidget(self.command, 1)
        self.run_button = self._button("실행 예시", self._start_agent)
        self.run_button.setObjectName("primary")
        agent_row.addWidget(self.run_button)
        self.pause_button = self._button("일시정지", self._pause_or_resume)
        agent_row.addWidget(self.pause_button)
        layout.addWidget(self.agent_controls)

        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.feedback)

        self.shortcut_hint = QLabel()
        self.shortcut_hint.setObjectName("hint")
        self.shortcut_hint.setWordWrap(True)
        layout.addWidget(self.shortcut_hint)
        self.shortcut_issue = QLabel()
        self.shortcut_issue.setObjectName("warning")
        self.shortcut_issue.setWordWrap(True)
        self.shortcut_issue.hide()
        layout.addWidget(self.shortcut_issue)
        self._render()

    def install_shortcuts(self) -> None:
        self.hotkeys = WindowsHotkeys(int(self.winId()))
        self.app.installNativeEventFilter(self.hotkeys)
        self._apply_shortcuts()

    def _apply_shortcuts(self) -> None:
        self.shortcut_hint.setText(
            f"받아쓰기  {self.dictation_key.label}    ·    즉시 중단  {self.stop_key.label}"
        )
        self.stop_button.setToolTip(self.stop_key.label)
        if self.hotkeys is not None:
            issues = self.hotkeys.configure([
                (self.dictation_key, self._toggle_dictation), (self.stop_key, self._stop)
            ])
            self.shortcut_issue.setText("\n".join(issues))
            self.shortcut_issue.setVisible(bool(issues))

    def _edit_shortcuts(self) -> None:
        dialog = ShortcutDialog(self, self.dictation_key, self.stop_key)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.dictation_key, self.stop_key = dialog.bindings
        save_shortcut(self.settings, "dictation", self.dictation_key)
        save_shortcut(self.settings, "stop", self.stop_key)
        self.settings.sync()
        self._apply_shortcuts()

    def _mode_button(self, mode: Mode) -> QPushButton:
        button = self._button(mode.value, lambda: self._select_mode(mode))
        button.setCheckable(True)
        self.modes.addButton(button)
        return button

    def _button(self, text: str, callback: Callable[[], None]) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(callback)
        return button

    def _select_mode(self, mode: Mode) -> None:
        self.session.select(mode)
        self._render()

    def _toggle_dictation(self) -> None:
        self.session.toggle_dictation()
        self._render()

    def _stop(self) -> None:
        self.session.stop()
        self._render()

    def _start_agent(self) -> None:
        request = self.session.start_agent(self.command.text())
        if request is not None:
            self._schedule_preview(request)
        self._render()

    def _pause_or_resume(self) -> None:
        if self.session.phase == Phase.PAUSED:
            request = self.session.resume()
            if request is not None:
                self._schedule_preview(request)
        else:
            self.session.pause()
        self._render()

    def _schedule_preview(self, request: AgentRequest) -> None:
        QTimer.singleShot(1200, self, lambda: self._show_preview(request))

    def _show_preview(self, request: AgentRequest) -> None:
        if not self.session.is_current(request):
            return
        providers = self.session.providers
        action = providers.model.propose(request.goal, providers.screen.capture())
        self.session.accept_plan(request, action)
        self._render()

    def _render(self) -> None:
        agent = self.session.mode == Mode.AGENT
        phase = self.session.phase
        self.phase.setText(phase.value)
        self.agent_mode.setChecked(agent)
        self.dictation_mode.setChecked(not agent)
        self.agent_controls.setVisible(agent)
        self.dictation_button.setVisible(not agent)
        self.dictation_button.setText(
            "받아쓰기 예시 종료" if phase == Phase.RECORDING else "받아쓰기 예시 시작"
        )
        self.run_button.setEnabled(phase == Phase.IDLE)
        self.pause_button.setEnabled(phase in (Phase.WORKING, Phase.PAUSED))
        self.pause_button.setText("재개" if phase == Phase.PAUSED else "일시정지")
        self.feedback.setText(self.session.feedback)
        self.feedback.setVisible(bool(self.session.feedback))

    def closeEvent(self, event) -> None:
        self.session.stop()
        if self.hotkeys is not None:
            self.hotkeys.clear()
            self.app.removeNativeEventFilter(self.hotkeys)
            self.hotkeys = None
        super().closeEvent(event)


def run() -> int:
    app = QApplication([])
    app.setApplicationName("Screenagent")
    app.setStyleSheet(STYLE)
    bar = ControlBar(app)
    bar.show()
    bar.install_shortcuts()
    return app.exec()
