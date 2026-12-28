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
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .actions import Review, control_word, asks_for_position
from .appearance import Level, STYLE, mic_icon
from .local_voice import LocalVoice, LOCAL, default_voice
from .runner import CommandRunner
from .audio import Microphone
from .login import Accounts, SERVICES
from .cloud_models import LoginChoice
from .models import DEFAULTS, NAMES, OPENAI_AUDIO, ModelChoice
from .transport import ProviderError
from .guide import Guidance
from .jobs import Jobs
from .live_guide import LiveGuide
from .preferences import PreferencesDialog
from .providers import AudioClip, Transcript
from .session import AgentRequest, Mode, Phase, Session
from .shortcuts import DEFAULT_DICTATION, DEFAULT_STOP, KEYS, Modifier, Shortcut, ensure_distinct
from .voice_gate import SpeechGate
from .win_hotkeys import WindowsHotkeys
from .windows_data import FocusedEditor, read_key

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
        self.editor = FocusedEditor()
        self.mic = Microphone(self)
        self.mic.limit_reached.connect(self._finish_capture)
        self.mic.failed.connect(self._mic_failed)
        self.mic.samples.connect(self._voice_samples)
        self.jobs = Jobs(self._render, self)
        self._record_target = None
        self._voice_goal = False
        self._listening = False
        self._speech_gate: SpeechGate | None = None
        self._insertion_armed = False
        self._hold_recording = False
        self._hold_delay = QTimer(self, singleShot=True, interval=225)
        self._hold_delay.timeout.connect(self._begin_hold)
        self.logins = Accounts()
        self._temporary_provider = ""
        self.keys = {}
        self.verified: set[ModelChoice | LoginChoice] = set()
        for name in SERVICES:
            try:
                choice = self._login_choice(name)
                if self.settings.value(name + "/tested") == [choice.pid, choice.model]:
                    self.verified.add(choice)
            except ProviderError:
                pass
        for provider, label in NAMES.items():
            try:
                self.keys[provider] = read_key(provider)
            except (RuntimeError, UnicodeError):
                self.keys[provider] = ""
                self.session.feedback = f"저장된 {label} 키를 읽을 수 없습니다. 설정에서 다시 연결하세요."
        self.guide = LiveGuide(self, app, self.settings, self.jobs, self._screen_model,
                               self._render, self._show_notice)
        self.guide.lost.connect(self._screen_lost)
        self.runner = CommandRunner(self, self.guide, self.jobs, self.settings, self._screen_model)
        self.runner.changed.connect(self._render)
        self.runner.finished.connect(self._report)
        self.runner.review_requested.connect(self._announce_review)
        self._review: Review | None = None
        self.dictation_key = load_shortcut(self.settings, "dictation", DEFAULT_DICTATION)
        self.stop_key = load_shortcut(self.settings, "stop", DEFAULT_STOP)
        try:
            ensure_distinct(self.dictation_key, self.stop_key)
        except ValueError:
            self.dictation_key, self.stop_key = DEFAULT_DICTATION, DEFAULT_STOP
        self.hotkeys: WindowsHotkeys | None = None

        self.setObjectName("bar")
        self.setWindowTitle("Screenagent")
        self.setWindowIcon(mic_icon())
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(510)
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
        header.addWidget(self._button("설정", self._edit_preferences))
        layout.addLayout(header)

        modes = QHBoxLayout()
        self.modes = QButtonGroup(self)
        self.dictation_mode = self._mode_button(Mode.DICTATION)
        self.agent_mode = self._mode_button(Mode.AGENT)
        modes.addWidget(self.agent_mode)
        modes.addWidget(self.dictation_mode)
        modes.addStretch()
        self.stop_button = self._button("즉시 중단", self._stop)
        self.stop_button.setObjectName("stop")
        modes.addWidget(self.stop_button)
        layout.addLayout(modes)

        self.privacy = QLabel("데모 · 마이크 꺼짐 · 화면 수집 꺼짐 · 외부 전송 없음")
        self.privacy.setObjectName("privacy")
        self.voice_panel = QWidget()
        self.voice_panel.setObjectName("voice")
        panel = QHBoxLayout(self.voice_panel)
        panel.setContentsMargins(16, 14, 16, 14)
        labels = QVBoxLayout()
        self.headline = QLabel()
        self.headline.setObjectName("headline")
        self.example = QLabel()
        self.example.setTextFormat(Qt.TextFormat.PlainText)
        self.example.setWordWrap(True)
        labels.addWidget(self.headline)
        labels.addWidget(self.example)
        panel.addLayout(labels, 1)
        self.level = Level()
        panel.addWidget(self.level)
        self.talk = self._button("말로 시작", self._talk)
        self.talk.setObjectName("talk")
        self.talk.setIcon(mic_icon())
        panel.addWidget(self.talk)
        layout.addWidget(self.voice_panel)
        layout.addWidget(self.privacy)
        self.switch = self._button("", self._switch_provider)
        self.switch.hide()
        layout.addWidget(self.switch)
        self.jobs.limited.connect(self._limit)

        self.dictation_button = self._button("받아쓰기 예시 시작", self._toggle_dictation)
        self.dictation_button.setObjectName("primary")
        layout.addWidget(self.dictation_button)

        self.results = QWidget()
        results_layout = QFormLayout(self.results)
        results_layout.setContentsMargins(0, 0, 0, 0)
        self.raw_text = QPlainTextEdit(readOnly=True)
        self.cleaned_text = QPlainTextEdit()
        for editor in (self.raw_text, self.cleaned_text):
            editor.setFixedHeight(64)
        results_layout.addRow("원문", self.raw_text)
        results_layout.addRow("정리 결과", self.cleaned_text)
        results_layout.addRow("", self._button("다음 단축키로 삽입", self._arm_insertion))
        layout.addWidget(self.results)

        self.agent_controls = QWidget()
        agent_layout = QVBoxLayout(self.agent_controls)
        agent_layout.setContentsMargins(0, 0, 0, 0)
        guide_row = QHBoxLayout()
        self.screen_button = self._button("화면 관찰 시작", self._toggle_screen)
        self.voice_goal_button = self._button("음성으로 요청", self._toggle_voice_goal)
        self.intent = QComboBox()
        self.intent.setAccessibleName("에이전트 동작")
        self.intent.addItem("위치 안내", "guide")
        self.intent.addItem("명령 실행", "execute")
        self.intent.addItem("FlashPath · 로컬", "flash")
        self.intent.addItem("승인 연습", "practice")
        self.intent.currentIndexChanged.connect(self._change_intent)
        guide_row.addWidget(self.intent)
        guide_row.addWidget(self.screen_button)
        guide_row.addWidget(self.voice_goal_button)
        guide_row.addStretch()
        self.audio_settings = self._button("음성 설정", lambda: self._edit_preferences(voice=True))
        guide_row.addWidget(self.audio_settings)
        agent_layout.addLayout(guide_row)
        self.scenarios = QComboBox()
        self.scenarios.setAccessibleName("연습할 중요 행동")
        for case in (
            Review("파일 삭제", "예시 문서.txt", "휴지통으로 이동", True),
            Review("메일 발송", "example@example.com", "내일 오전에 뵙겠습니다.", True),
            Review("결제", "예시 상점", "도서 한 권 · 12,000원", True),
            Review("민감정보 제공", "예시 신청서", "연락처 · 010-0000-0000", True),
        ):
            self.scenarios.addItem(case.action, case)
        self.scenarios.currentIndexChanged.connect(self._invalidate_practice)
        agent_layout.addWidget(self.scenarios)
        agent_row = QHBoxLayout()
        agent_layout.addLayout(agent_row)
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
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumHeight(95)
        self.log.setAccessibleName("완료한 단계")
        agent_layout.addWidget(self.log)
        self.review_panel = QWidget()
        review_layout = QVBoxLayout(self.review_panel)
        review_layout.setContentsMargins(0, 0, 0, 0)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setMaximumHeight(115)
        self.details.setAccessibleName("승인할 대상과 내용")
        review_layout.addWidget(self.details)
        choices = QHBoxLayout()
        self.reject = self._button("거절", lambda: self._decide(False))
        self.allow = self._button("이번 한 번 승인", lambda: self._decide(True))
        choices.addWidget(self.reject)
        choices.addWidget(self.allow)
        review_layout.addLayout(choices)
        agent_layout.addWidget(self.review_panel)
        layout.addWidget(self.agent_controls)

        self.screen_context = QLabel()
        self.screen_context.setObjectName("hint")
        self.screen_context.setWordWrap(True)
        self.screen_context.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.screen_context)

        self.feedback = QLabel()
        self.feedback.setObjectName("answer")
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
        startup_notice = self.session.feedback
        self.session.select(Mode.AGENT)
        self.intent.setCurrentIndex(self.intent.findData("execute"))
        self.session.feedback = startup_notice
        self.talk.setFocus()
        self._render()

    def install_shortcuts(self) -> None:
        self.hotkeys = WindowsHotkeys(int(self.winId()))
        self.app.installNativeEventFilter(self.hotkeys)
        self._apply_shortcuts()

    def _apply_shortcuts(self) -> None:
        hold = self.settings.value("voice/hold", False, type=bool)
        self.shortcut_hint.setText(
            f"받아쓰기  {self._dictation_label()}    ·    즉시 중단  {self.stop_key.label}"
        )
        self.stop_button.setToolTip(self.stop_key.label)
        if self.hotkeys is not None:
            bindings = [(self.stop_key, self._stop)]
            hold_binding = None
            if hold:
                hold_binding = (self.dictation_key, self._hold_delay.start, self._end_hold)
            else:
                bindings.append((self.dictation_key, self._dictation_hotkey))
            issues = self.hotkeys.configure(bindings, hold_binding)
            self.shortcut_issue.setText("\n".join(issues))
            self.shortcut_issue.setVisible(bool(issues))

    def _edit_shortcuts(self) -> None:
        self._hold_delay.stop()
        if self._hold_recording:
            self._end_hold()
        if self.guide.active:
            self._stop()
        dialog = ShortcutDialog(self, self.dictation_key, self.stop_key)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.dictation_key, self.stop_key = dialog.bindings
        save_shortcut(self.settings, "dictation", self.dictation_key)
        save_shortcut(self.settings, "stop", self.stop_key)
        self.settings.sync()
        self._apply_shortcuts()

    def _login_choice(self, name):
        return LoginChoice(name, self.settings.value(name + "/model", ""),
                           self.settings.value(name + "/pid", ""), self.logins)

    def _screen_model(self) -> ModelChoice | LoginChoice:
        name = self._temporary_provider or self.settings.value("screen/provider", "gemini")
        model = self.settings.value(f"{name}/model", DEFAULTS.get(name, ""))
        choice = (self._login_choice(name) if name in SERVICES
                  else ModelChoice(name, model, self.keys.get(name, "")))
        if name != "gemini" and choice not in self.verified:
            raise ProviderError("설정에서 화면 모델에 시험 이미지를 보내고 저장하세요.")
        return choice

    def _speech_name(self):
        name = self.settings.value("voice/provider", default_voice())
        if self.session.mode == Mode.AGENT and self.intent.currentData() == "flash" and name not in LOCAL:
            return default_voice()
        return name

    def _local_voice(self):
        return self._speech_name() in LOCAL

    def _speech_model(self) -> ModelChoice | LoginChoice | LocalVoice:
        name = self._speech_name()
        if name in LOCAL:
            return LocalVoice(name, self.settings.value("voice/binary", ""), self.settings.value("voice/model", ""))
        if name == "vertex":
            return self._login_choice(name)
        if name not in ("gemini", "openai"):
            raise ProviderError("설정에서 음성 인식 서비스를 선택하세요.")
        model = (self.settings.value("openai/audio", OPENAI_AUDIO) if name == "openai"
                 else self.settings.value("gemini/model", DEFAULTS["gemini"]))
        return ModelChoice(name, model, self.keys.get(name, ""))

    def _edit_preferences(self, checked=False, *, voice=False) -> None:
        self._stop()
        self.session.feedback = ""
        dialog = PreferencesDialog(self, self.settings, self.keys, self.verified)
        if voice:
            dialog.tabs.setCurrentWidget(dialog.voice_tab)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.keys = dialog.keys
            self.verified = dialog.verified
            self._apply_shortcuts()
        dialog.deleteLater()
        self._render()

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
        if mode != self.session.mode:
            self._stop()
        self.session.select(mode)
        self._render()

    def _toggle_dictation(self) -> None:
        if self.session.mode == Mode.AGENT:
            self._stop()
        if self.settings.value("voice/provider", default_voice()) == "demo":
            self.session.toggle_dictation()
        elif self.mic.active:
            self._finish_capture()
        else:
            self._begin_capture()
        self._render()

    def _dictation_label(self) -> str:
        if self.settings.value("voice/hold", False, type=bool):
            return f"{self.dictation_key.label.removesuffix(' 두 번')} 길게 누르기"
        return self.dictation_key.label

    def _dictation_hotkey(self) -> None:
        if self.app.activeModalWidget() is not None:
            return
        if self._insertion_armed:
            self._try_armed_insertion()
        else:
            self._toggle_dictation()

    def _begin_hold(self) -> None:
        if self.app.activeModalWidget() is not None:
            return
        if self._insertion_armed:
            self._try_armed_insertion()
            return
        if self.session.phase != Phase.RECORDING:
            self._toggle_dictation()
            self._hold_recording = self.session.phase == Phase.RECORDING

    def _end_hold(self) -> None:
        self._hold_delay.stop()
        if self._hold_recording and self.session.phase == Phase.RECORDING:
            self._toggle_dictation()
        self._hold_recording = False

    def _begin_capture(self) -> None:
        self.session.select(Mode.DICTATION)
        if self.session.phase == Phase.WORKING or self.jobs.active("audio"):
            return
        if not self._local_voice() and not self.settings.value("voice/send", False, type=bool):
            self.session.feedback = "설정에서 음성 전송을 켜세요."
            return
        try:
            self._speech_model()
            self._record_target = self.editor.current()
            self.mic.start()
        except (ProviderError, RuntimeError) as error:
            self.session.feedback = str(error)
            return
        self._insertion_armed = False
        self.session.begin_recording()

    def _finish_capture(self) -> None:
        if self._voice_goal:
            self._finish_voice_goal()
            return
        if not self.mic.active or self.session.mode != Mode.DICTATION:
            return
        try:
            clip = self.mic.finish()
        except RuntimeError as error:
            self._mic_failed(str(error))
            return
        revision = self.session.end_recording()
        target = self._record_target
        self._record_target = None
        try:
            choice = self._speech_model()
        except ProviderError as error:
            self._mic_failed(str(error))
            return
        self.jobs.start(
            "audio", lambda cancel: choice.transcribe(clip, cancel),
            lambda result, error: self._receive_transcript(revision, target, result, error),
        )
        self._render()

    def _receive_transcript(self, revision, target, result: Transcript | None, error: str) -> None:
        if not self.session.complete_dictation(revision, error or "받아쓰기를 완료했습니다."):
            return
        if result is not None and result.cleaned:
            self.raw_text.setPlainText(result.raw)
            self.cleaned_text.setPlainText(result.cleaned)
            if self.settings.value("voice/auto_insert", True, type=bool) and self.editor.insert(target, result.cleaned):
                self.session.feedback = "받아쓴 내용을 입력했습니다. 아래에서 원문을 확인할 수 있습니다."
            else:
                self.session.feedback = "결과를 확인하고 삽입하려면 아래 버튼을 사용하세요."
        elif not error:
            self.session.feedback = "인식할 음성을 찾지 못했습니다."
        self._render()

    def _arm_insertion(self) -> None:
        if self.session.phase != Phase.IDLE or not self.cleaned_text.toPlainText().strip():
            return
        self._insertion_armed = True
        self.session.feedback = f"입력란에 포커스를 둔 뒤 {self._dictation_label()} 단축키를 사용하세요."
        self._render()

    def _try_armed_insertion(self) -> None:
        self._insertion_armed = False
        edited = self.cleaned_text.toPlainText()
        if self.editor.insert(self.editor.current(), edited):
            self.session.feedback = "수정한 내용을 입력했습니다."
        else:
            self.session.feedback = "현재 입력란에 삽입할 수 없습니다. 정리 결과를 복사할 수 있습니다."
        self._render()

    def _mic_failed(self, error: str) -> None:
        self._stop()
        self.session.feedback = error
        self._render()

    def _cancel_capture(self) -> None:
        self._hold_delay.stop()
        self._hold_recording = False
        self._record_target = None
        self._voice_goal = False
        self._listening = False
        self._speech_gate = None
        self._insertion_armed = False
        self.mic.cancel()
        self.jobs.cancel("audio")

    def _limit(self, label):
        if label not in ("guide", "screen", "plan", "reading") or not self.guide.active:
            return
        other = self.settings.value("screen/backup", "")
        if self._temporary_provider or not other or other == self.settings.value("screen/provider", "gemini"):
            return
        name = {**NAMES, **SERVICES}.get(other, "")
        self.switch.setText(f"한도 도달 · 이번 관찰부터 {name}에 화면 전송")
        self.switch.show()

    def _switch_provider(self):
        other = self.settings.value("screen/backup", "")
        if not self.guide.active or not other:
            return
        self._stop()
        self._temporary_provider = other
        self._toggle_screen()
        if self.guide.active:
            self._show_notice("예비 서비스로 전환했습니다. 진행 중이던 작업은 확인 후 다시 요청하세요.")
        else:
            self._temporary_provider = ""

    def _stop(self) -> None:
        self.switch.hide()
        self._temporary_provider = ""
        self.runner.end_session()
        self._cancel_capture()
        self.guide.stop()
        self.session.stop()
        self._render()

    def _invalidate_practice(self) -> None:
        if self.runner.review and self.runner.review.simulation:
            self.runner.stop()
            self.session.feedback = "연습 대상이 바뀌어 이전 승인을 취소했습니다."
            self._render()

    def _change_intent(self) -> None:
        self.runner.stop()
        self.runner.history.clear()
        self.session.stop()
        self._cancel_capture()
        if self.intent.currentData() in ("practice", "flash") or self.guide.local_only:
            self._stop()
        elif self.guide.active:
            self.guide.pause()
            self.guide.resume()
            self._start_listener()
        self.session.feedback = ""
        self._render()

    def _speak(self, text: str) -> None:
        if self.settings.value("screen/voice", True, type=bool):
            try:
                self.guide.voice.speak(text)
            except (ImportError, RuntimeError):
                self._show_notice("시스템 음성을 사용할 수 없습니다.")

    def _report(self, text: str) -> None:
        self.session.feedback = text
        self._render()
        self._speak(text)

    def _announce_review(self) -> None:
        self._speak("작업 대상과 내용을 확인하고 화면에서 승인하거나 거절하세요.")

    def _decide(self, allow: bool) -> None:
        if self._review is not None:
            self.guide.voice.stop()
            self.runner.decide(self._review, allow)

    def _start_agent(self) -> None:
        if self._voice_goal or self.jobs.active("audio"):
            return
        if self.intent.currentData() == "practice":
            self.runner.preview_review(self.scenarios.currentData())
            return
        goal = self.command.text().strip()
        if not goal or self.session.mode != Mode.AGENT:
            return
        control = control_word(goal)
        if control == "stop":
            self._stop()
            return
        if self.runner.review and not control:
            self.runner.progress = "승인 대기 중입니다. 화면에서 승인하거나 거절하세요."
            self._render()
            return
        if (self.intent.currentData() == "flash" or
                (self.intent.currentData() == "execute" and not (
                    self.guide.active and not self.runner.busy and asks_for_position(goal)))):
            if not self.guide.active and not control:
                self._toggle_screen()
                if not self.guide.active:
                    return
            if control == "pause":
                self.runner.pause()
            elif control == "resume":
                self.runner.resume()
            else:
                self.guide.voice.stop()
                self.session.feedback = ""
                self.runner.start(goal, undo=control == "undo")
            self._render()
            return
        request = self.session.start_agent(goal)
        if request is not None:
            self._run_agent_request(request)
        self._render()

    def _pause_or_resume(self) -> None:
        if self.runner.busy:
            if self.runner.phase == Phase.PAUSED:
                self.runner.resume()
            else:
                self.runner.pause()
            return
        if self.session.phase == Phase.PAUSED:
            request = self.session.resume()
            if request is not None:
                self.guide.resume()
                self._run_agent_request(request)
                self._start_listener()
        else:
            self.session.pause()
            if self.guide.active:
                self.guide.pause()
                self._stop_listener()
        self._render()

    def _run_agent_request(self, request: AgentRequest) -> None:
        if self.guide.active:
            self.session.feedback = "선택한 모니터에서 안내할 위치를 확인하는 중입니다."
            self.guide.ask(request.goal, lambda result, error: self._receive_guidance(request, result, error))
        else:
            self._schedule_preview(request)

    def _receive_guidance(self, request: AgentRequest, result: Guidance | None, error: str) -> bool:
        accepted = self.session.complete_guide(request, error or (result.caption if result else "안내를 완료했습니다."))
        self._render()
        return accepted

    def _screen_lost(self, message: str) -> None:
        self.switch.hide()
        self._temporary_provider = ""
        self.runner.end_session()
        self._cancel_capture()
        self.session.stop()
        self.session.feedback = message
        self._render()

    def _show_notice(self, message: str) -> None:
        if not self.guide.active:
            self._stop_listener()
        self.session.feedback = f"{self.session.feedback}\n{message}" if self.session.feedback else message
        self._render()

    def _talk(self):
        if self._listening or self._voice_goal:
            if self._voice_goal:
                self._finish_voice_goal()
            else:
                self._stop()
            return
        if not self._local_voice() and not self.settings.value("voice/send", False, type=bool):
            self.session.feedback = "설정 → 음성과 받아쓰기에서 Windows 로컬 인식 또는 음성 전송을 선택하세요."
            self._render()
            return
        if not self.guide.active:
            self._toggle_screen()
        elif not self._listening and self.settings.value("screen/listen", True, type=bool):
            self._start_listener()
        if self.guide.active and not self._listening:
            if self.settings.value("screen/listen", True, type=bool):
                message = self.session.feedback
                self._stop()
                self.session.feedback = message
            else:
                self._toggle_voice_goal()
        self._render()

    def _toggle_screen(self) -> None:
        if self.guide.active:
            self._stop()
        else:
            self.session.select(Mode.AGENT)
            try:
                if self.intent.currentData() == "flash":
                    if not self.settings.value("flashpath/enabled", True, type=bool):
                        raise ProviderError("설정에서 FlashPath를 먼저 켜세요.")
                    self.guide.start(local_only=True)
                    self.session.feedback = "FlashPath가 준비됐습니다. 화면과 음성은 PC에서 처리합니다."
                else:
                    self.guide.start()
                    self.session.feedback = "선택한 모니터를 관찰 중입니다."
                self._start_listener()
            except RuntimeError as error:
                self.session.feedback = str(error)
            self._render()

    def _toggle_voice_goal(self) -> None:
        if self._voice_goal:
            self._finish_voice_goal()
            return
        if not self.guide.active or self.session.phase != Phase.IDLE or self.jobs.active("audio"):
            return
        self.guide.clear_annotation()
        if not self._local_voice() and not self.settings.value("voice/send", False, type=bool):
            self._show_notice("설정에서 음성 전송을 켜세요.")
            return
        try:
            self._speech_model()
            self._stop_listener()
            self.mic.start()
        except RuntimeError as error:
            self._show_notice(str(error))
            return
        self._voice_goal = True
        self.session.feedback = "요청을 말한 뒤 음성 요청 종료를 누르세요."
        self._render()

    def _finish_voice_goal(self) -> None:
        if not self._voice_goal:
            return
        self._voice_goal = False
        try:
            clip = self.mic.finish()
        except RuntimeError as error:
            self._mic_failed(str(error))
            return
        self._send_voice_goal(clip)

    def _start_listener(self) -> None:
        if (not self.guide.active or self.mic.active
                or not self.settings.value("screen/listen", True, type=bool)
                or not (self._local_voice() or self.settings.value("voice/send", False, type=bool))):
            return
        try:
            self._speech_model()
            self.mic.start(streaming=True)
        except RuntimeError as error:
            self._show_notice(str(error))
            return
        self._listening = True
        self._speech_gate = None

    def _stop_listener(self) -> None:
        if self._listening:
            self._listening = False
            self._speech_gate = None
            self.mic.cancel()

    def _voice_samples(self, samples: bytes, rate: int, channels: int) -> None:
        if not self._listening or not self.guide.active:
            return
        self.level.feed(samples)
        if self.session.phase != Phase.IDLE or self.jobs.active("audio") or self.guide.voice.speaking():
            if self._speech_gate is not None:
                self._speech_gate.reset()
            return
        if self._speech_gate is None:
            # Short literal commands in offline mode can end with less silence.
            quiet = 23 if self.guide.local_only else 33
            self._speech_gate = SpeechGate(rate, channels, silence_frames=quiet)
        began, clip = self._speech_gate.feed(samples)
        if began:
            self.guide.clear_annotation()
        if clip is not None:
            self._send_voice_goal(clip)

    def _send_voice_goal(self, clip: AudioClip) -> None:
        wake = self.settings.value("screen/wake", "").strip() if self._listening else ""
        try:
            choice = self._speech_model()
        except ProviderError as error:
            self._mic_failed(str(error))
            return
        self.session.feedback = "음성 요청을 인식하는 중입니다."

        def receive(result, error):
            if error or not result or not result.cleaned:
                if error and "엔진이 없습니다" in error:
                    self._stop()
                    self.session.feedback = error
                    self._render()
                    return
                self.session.feedback = error or "인식할 음성이 없습니다."
            elif self.session.mode == Mode.AGENT and self.guide.active:
                text = result.cleaned.strip()
                if wake and not control_word(text):
                    if not text.casefold().startswith(wake.casefold()):
                        self.session.feedback = "호출어를 기다립니다."
                        return
                    text = text[len(wake):].lstrip(" ,.!?:")
                if text:
                    self.command.setText(text)
                    self._start_agent()
            self._start_listener()

        self.jobs.start("audio", lambda cancel: choice.transcribe(clip, cancel), receive)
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
        phase = self.runner.phase if self.runner.busy else self.session.phase
        self.phase.setText(phase.value)
        self.agent_mode.setChecked(agent)
        self.dictation_mode.setChecked(not agent)
        self.agent_controls.setVisible(agent)
        self.dictation_button.setVisible(not agent)
        demo = self.settings.value("voice/provider", default_voice()) == "demo"
        prefix = "받아쓰기 예시" if demo else "녹음"
        self.dictation_button.setText(
            f"{prefix} 종료" if phase == Phase.RECORDING else f"{prefix} 시작"
        )
        self.dictation_button.setEnabled(phase != Phase.WORKING)
        self.results.setVisible(not agent and bool(self.cleaned_text.toPlainText()))
        mic = "마이크 발화 대기" if self._listening else "마이크 녹음 중" if self.mic.active else "마이크 꺼짐"
        labels = {**NAMES, **SERVICES, **LOCAL}
        screen_service = labels.get(self._temporary_provider or self.settings.value("screen/provider", "gemini"), "")
        speech_service = labels.get(self._speech_name(), "")
        sends = []
        if self.jobs.in_flight("audio") and not self._local_voice():
            sends.append(f"{speech_service} 음성" if self.jobs.active("audio") else "이전 음성")
        if self.jobs.in_flight("guide", "screen", "plan", "reading"):
            current = any(self.jobs.active(k) for k in ("guide", "screen", "plan", "reading"))
            sends.append(f"{screen_service} 화면" if current else "이전 화면")
        sending = " · ".join(sends) + " 전송 요청 중" if sends else "외부 전송 없음"
        screen_status = "화면 관찰 중" if self.guide.capturing else (
            "화면 관찰 대기" if self.guide.active else "화면 수집 꺼짐"
        )
        if self.guide.active and not self.guide.local_only and self.settings.value("screen/send", False, type=bool):
            screen_status += f" ({screen_service})"
        if agent and not self.settings.value("screen/control", True, type=bool):
            screen_status += " · 읽기 전용"
        if self.mic.active:
            mic += f" ({speech_service})"
        self.privacy.setWordWrap(True)
        self.privacy.setText(f"{mic} · {screen_status} · {sending} · 원본 저장 안 함")
        self.screen_button.setText("화면 관찰 종료" if self.guide.active else "화면 관찰 시작")
        self.screen_button.setEnabled(self.guide.active or phase == Phase.IDLE)
        self.voice_goal_button.setText("음성 요청 종료" if self._voice_goal else "음성으로 요청")
        self.voice_goal_button.setEnabled(self.guide.active and self.session.phase == Phase.IDLE
                                         and not self.jobs.active("audio"))
        flash = self.intent.currentData() == "flash"
        execute = flash or self.intent.currentData() == "execute"
        practice = self.intent.currentData() == "practice"
        self.voice_panel.setVisible(agent and not practice)
        self.level.setVisible(self._listening)
        self.talk.setText("듣기 종료" if self._listening else "녹음 끝내기" if self._voice_goal else "말로 시작")
        self.talk.setEnabled(self._listening or self._voice_goal or not self.jobs.active("audio"))
        listening = self._listening or self._voice_goal
        if self.jobs.active("audio"):
            self.headline.setText("말씀을 확인하고 있어요")
        elif listening:
            self.headline.setText("듣고 있어요" if not self.guide.voice.speaking() else "안내 중")
        else:
            self.headline.setText("어떤 작업을 할까요?" if execute else "어디를 찾을까요?")
        if self._voice_goal:
            self.example.setText("말을 마치면 녹음 끝내기를 누르세요.")
        elif self._listening:
            wake = self.settings.value("screen/wake", "").strip()
            self.example.setText(("호출어 · " + wake if wake else "그대로 말씀하세요") + "   /   “하지 마”로 중단")
        elif flash:
            self.example.setText("“아래로 스크롤”   ·   “우클릭”   ·   “타이핑 안녕하세요”")
        elif not execute:
            self.example.setText("“저장 버튼이 어디 있어?”")
        else:
            self.example.setText("“메모장 열어 줘”   ·   “아래로 스크롤”")
        if not self.guide.active and agent and not practice:
            env = screen_service if not flash and self.settings.value("screen/send", False, type=bool) else "로컬"
            if not sends:
                self.privacy.setText(f"시작 시  {speech_service or '예시'} 음성 · 화면 {env} 관찰  /  마이크 꺼짐 · 외부 전송 없음")
        self.screen_button.setVisible(not practice)
        self.voice_goal_button.setVisible(not practice and self.guide.active and not self._listening)
        self.scenarios.setVisible(practice)
        self.command.setVisible(not practice)
        if practice:
            self.run_button.setText("검토 요청")
        elif flash:
            self.run_button.setText("로컬 실행")
            self.command.setPlaceholderText("예: 아래로 스크롤")
        elif execute:
            self.run_button.setText("추가 지시" if self.runner.busy else
                                    "명령 실행" if self.guide.active else "관찰 후 실행")
            self.command.setPlaceholderText("말하거나 여기에 명령 입력")
        else:
            self.run_button.setText("위치 안내" if self.guide.active else "실행 예시")
            self.command.setPlaceholderText(
                "예: 저장 버튼이 어디 있어?" if self.guide.active else "예: 메모장에 오늘 할 일 정리해 줘"
            )
        self.run_button.setEnabled(self.runner.review is None and self.session.phase == Phase.IDLE and not self._voice_goal
                                   and not self.jobs.active("audio"))
        self._review = self.runner.review
        if not self._review and not self.details.document().isEmpty():
            self.details.clear()
        if self._review:
            review = self._review
            self.allow.setText("연습 승인" if review.simulation else "이번 한 번 승인")
            details = f"{review.action}\n대상 · {review.target}\n{review.content}"
            if details != self.details.toPlainText():
                self.details.setPlainText(details)
        self.review_panel.setVisible(self._review is not None)
        self.log.setVisible(execute and bool(self.runner.history))
        history = "\n".join(f"{i}. {item}" for i, item in enumerate(self.runner.history, 1))
        if history != self.log.toPlainText():
            self.log.setPlainText(history)
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        context = self.guide.error or self.guide.context
        self.screen_context.setText(context)
        self.screen_context.setVisible(agent and bool(context))
        self.pause_button.setEnabled(phase in (Phase.WORKING, Phase.PAUSED))
        self.pause_button.setText("재개" if phase == Phase.PAUSED else "일시정지")
        message = self.runner.progress or self.session.feedback
        self.feedback.setText(message)
        self.feedback.setVisible(bool(message))

    def closeEvent(self, event) -> None:
        self.runner.end_session()
        self._cancel_capture()
        self.guide.stop()
        self.jobs.close()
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
