"""App preferences. Credentials go to memory or Windows Credential Manager only."""

import random
import sys

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from .jobs import Jobs
from .flashpath import load_commands
from .login import SERVICES
from .local_voice import LOCAL, LocalVoice, default_voice
from .account_page import LoginPage
from .cloud_models import LoginChoice
from .models import DEFAULTS, NAMES, OPENAI_AUDIO, ModelChoice, check_image, check_key, check_model, list_models
from .transport import ProviderError, usage
from .windows_data import store_key


def test_pattern():
    colors = random.sample(["red", "blue", "green", "yellow"], 3)
    image = QImage(384, 128, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    for i, color in enumerate(colors):
        painter.fillRect(i * 128, 0, 128, 128, QColor(color))
    painter.end()
    data = QByteArray()
    device = QBuffer(data)
    device.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(device, "PNG"):
        raise ProviderError("시험 이미지를 만들 수 없습니다.")
    return bytes(data), colors


class Account(QWidget):
    def __init__(self, provider, settings, key):
        super().__init__()
        self.provider = provider
        self.current_key = key
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model.setMaxVisibleItems(10)
        self.model.lineEdit().setPlaceholderText("모델 목록에서 선택하거나 ID 입력")
        self.model.setEditText(settings.value(f"{provider}/model", DEFAULTS[provider]))
        self.new_key = QLineEdit()
        self.new_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_key.setPlaceholderText("연결된 키 있음 · 교체할 때만 입력" if key else "API 키 입력")
        self.persist = QCheckBox("새 키를 Windows 자격 증명 저장소에 보관")
        self.persist.setEnabled(sys.platform == "win32")
        self.erase = QCheckBox("연결된 키 삭제")
        self.erase.setEnabled(bool(key))
        self.audio = None
        form = QFormLayout(self)
        form.addRow(f"{NAMES[provider]} 키", self.new_key)
        form.addRow("", self.persist)
        form.addRow("", self.erase)
        form.addRow("화면·음성 모델 ID" if provider == "gemini" else "화면 모델 ID", self.model)
        if provider == "openai":
            self.audio = QLineEdit(settings.value("openai/audio", OPENAI_AUDIO))
            form.addRow("음성 모델 ID", self.audio)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        form.addRow(self.status)

    def key(self):
        added = self.new_key.text().strip()
        if self.erase.isChecked():
            if added:
                raise ProviderError("새 키 입력과 키 삭제 중 하나를 선택하세요.")
            return ""
        if added:
            check_key(self.provider, added)
        return added or self.current_key

    def choice(self):
        return ModelChoice(self.provider, self.model.currentText().strip(), self.key())


class PreferencesDialog(QDialog):
    def __init__(self, parent, settings, keys: dict[str, str], verified: set[ModelChoice]):
        super().__init__(parent)
        self.setWindowTitle("Screenagent 설정")
        self.setMinimumWidth(480)
        self.settings = settings
        self.keys = keys.copy()
        self.verified = verified.copy()
        self.jobs = Jobs(self._busy, self)
        self.tabs = QTabWidget()
        self.accounts = {}
        self.account_pages = QStackedWidget()
        self.account_selector = QComboBox()
        self.screen_provider = QComboBox()
        for name, label in NAMES.items():
            self.screen_provider.addItem(label, name)
            self.account_selector.addItem(label, name)
            page = Account(name, settings, keys.get(name, ""))
            self.accounts[name] = page
            self.account_pages.addWidget(page)
        self.login_pages = {}
        account_tab = QWidget()
        account_layout = QVBoxLayout(account_tab)
        self.login_tabs = QTabWidget()
        for name, label in SERVICES.items():
            self.screen_provider.addItem(label, name)
            page = LoginPage(name, settings, parent.logins, self.jobs)
            self.login_pages[name] = page
            self.login_tabs.addTab(page, label)
            page.use.clicked.connect(lambda checked=False, p=page: self._use_login(p))
            page.probe.clicked.connect(lambda checked=False, p=page: self._probe_login(p))
            page.changed.connect(lambda p: self._erase_changed(p, True))
        account_layout.addWidget(self.login_tabs)
        warning = QLabel("시험 이미지는 색상 도형 한 장입니다. 요청은 플랜 한도나 사용료에 반영됩니다.")
        warning.setWordWrap(True)
        account_layout.addWidget(warning)
        account_layout.addStretch()
        self.tabs.addTab(account_tab, "계정 연결")
        index = self.screen_provider.findData(settings.value("screen/provider", "gemini"))
        self.screen_provider.setCurrentIndex(max(index, 0))
        self.account_selector.currentIndexChanged.connect(self.account_pages.setCurrentIndex)
        self.account_selector.setCurrentIndex(max(0, self.account_selector.findData(self.screen_provider.currentData())))
        if self.screen_provider.currentData() in SERVICES:
            self.login_tabs.setCurrentWidget(self.login_pages[self.screen_provider.currentData()])
        self.fetch = QPushButton("모델 목록 조회")
        self.test = QPushButton("시험 이미지 전송")
        self.fetch.clicked.connect(lambda: self._check(False))
        self.test.clicked.connect(lambda: self._check(True))
        actions = QHBoxLayout()
        actions.addWidget(self.fetch)
        actions.addWidget(self.test)
        service_tab = QWidget()
        service_layout = QVBoxLayout(service_tab)
        service_layout.addWidget(self.account_selector)
        service_layout.addWidget(self.account_pages)
        service_layout.addLayout(actions)
        hint = QLabel("시험은 색상 도형 한 장을 선택한 서비스로 보냅니다. API 요금이 발생할 수 있습니다.")
        hint.setWordWrap(True)
        service_layout.addWidget(hint)
        service_layout.addStretch()
        self.tabs.addTab(service_tab, "API 연결")

        self.provider = QComboBox()
        for name, label in LOCAL.items():
            self.provider.addItem(label, name)
        self.provider.addItem("오프라인 예시", "demo")
        self.provider.addItem("Gemini", "gemini")
        self.provider.addItem("OpenAI", "openai")
        self.provider.addItem("Gemini · Google Cloud", "vertex")
        self.provider.setCurrentIndex(max(0, self.provider.findData(settings.value("voice/provider", default_voice()))))
        self.send_audio = self._option("voice/send", "받아쓰기와 음성 명령 전송", False)
        self.auto_insert = self._option("voice/auto_insert", "입력란이 그대로면 자동 삽입", True)
        self.hold = self._option("voice/hold", "키를 누르는 동안 녹음", False)
        self.auto_listen = self._option("screen/listen", "화면 관찰 중 계속 듣기", True)
        self.wake = QLineEdit(settings.value("screen/wake", ""))
        self.wake.setMaxLength(20)
        self.wake.setPlaceholderText("비우면 호출어 없이 듣기")
        self.speak_guide = self._option("screen/voice", "안내와 결과를 시스템 음성으로 읽기", True)
        voice_tab = QWidget()
        voice_form = QFormLayout(voice_tab)
        voice_form.addRow("음성 인식", self.provider)
        self.whisper_files = QWidget()
        files = QVBoxLayout(self.whisper_files)
        files.setContentsMargins(0, 0, 0, 0)
        self.file_paths = {}
        for key, mask in (("binary", "whisper-cli.exe"), ("model", "*.bin")):
            self.file_paths[key] = settings.value("voice/" + key, "")
            button = QPushButton(mask + (" · 선택됨" if self.file_paths[key] else " 선택"))
            button.clicked.connect(lambda _, k=key, m=mask, b=button: self._choose(k, m, b))
            files.addWidget(button)
        voice_form.addRow("", self.whisper_files)
        for option in (self.send_audio, self.auto_insert, self.hold, self.auto_listen):
            voice_form.addRow("", option)
        voice_form.addRow("호출어", self.wake)
        voice_form.addRow("", self.speak_guide)
        note = QLabel()
        def update_audio():
            provider = self.provider.currentData()
            local = provider in LOCAL
            self.whisper_files.setVisible(provider == "whisper")
            self.send_audio.setEnabled(not local and provider != "demo")
            if not self.send_audio.isEnabled():
                self.send_audio.setChecked(False)
            if provider in ("whisper-ko", "whisper-auto"):
                note.setText("Whisper Tiny는 CPU에서 실행되며 음성을 보내지 않습니다. 파일이 없으면 Setup-Whisper.cmd로 설치하세요.")
                return
            note.setText("로컬 인식은 음성 파일을 보내지 않습니다. 화면 AI를 켜면 명령문은 전송될 수 있습니다."
                         if local else "클라우드 인식은 발화마다 음성을 전송한 후 호출어를 확인합니다.")

        self.provider.currentIndexChanged.connect(update_audio)
        update_audio()
        note.setWordWrap(True)
        voice_form.addRow(note)
        self.voice_tab = voice_tab
        self.tabs.addTab(voice_tab, "음성과 받아쓰기")

        self.display = QComboBox()
        self.display.addItem("주 모니터", "")
        for screen in QGuiApplication.screens():
            bounds = screen.geometry()
            self.display.addItem(f"{screen.name()} · {bounds.width()} × {bounds.height()}", screen.name())
        selected = settings.value("screen/display", "")
        if self.display.findData(selected) < 0:
            self.display.addItem(f"연결 안 됨 · {selected}", selected)
        self.display.setCurrentIndex(self.display.findData(selected))
        self.send_screen = self._option("screen/send", "화면 이미지와 요청 전송", False)
        self.screen_provider.currentIndexChanged.connect(lambda: self.send_screen.setChecked(False))
        self.provider.currentIndexChanged.connect(lambda: self.send_audio.setChecked(False))
        self.continuous = self._option("screen/continuous", "계속 캡처 (끄면 요청 및 단계 확인 시만)", True)
        self.control = self._option("screen/control", "명령 실행에서 Windows 앱 조작 허용", True)
        self.direct = self._option("screen/direct", "접근성 기능 대신 화면 좌표로 마우스·키보드 조작", True)
        self.control.toggled.connect(self.direct.setEnabled)
        self.direct.setEnabled(self.control.isChecked())
        for name, page in self.accounts.items():
            page.erase.toggled.connect(lambda checked, p=name: self._erase_changed(p, checked))
        self.background = self._option("screen/background", "대기 중에도 화면 요약 요청", True)
        self.fast = self._option("screen/fast", "실행 중에도 화면 요약 요청 (추가 요금 가능)",
                                 not self.send_screen.isChecked())
        self.auto_resume = self._option("screen/resume", "사용자 조작이 끝나면 자동 재개", True)
        screen_tab = QWidget()
        form = QFormLayout(screen_tab)
        form.addRow("관찰 모니터", self.display)
        form.addRow("화면 분석 · 계획", self.screen_provider)
        self.backup = QComboBox()
        self.backup.addItem("사용 안 함", "")
        for name, label in {**NAMES, **SERVICES}.items():
            self.backup.addItem(label, name)
        self.backup.setCurrentIndex(max(0, self.backup.findData(settings.value("screen/backup", ""))))
        form.addRow("한도 도달 시 제안", self.backup)
        form.addRow("", self.continuous)
        form.addRow("", self.control)
        form.addRow("", self.direct)
        form.addRow("", self.auto_resume)
        self.continuous.toggled.connect(self.fast.setEnabled)
        self.fast.setEnabled(self.continuous.isChecked())
        self.continuous.toggled.connect(self.background.setEnabled)
        self.background.setEnabled(self.continuous.isChecked())
        form.addRow("", self.send_screen)
        form.addRow("", self.background)
        form.addRow("", self.fast)
        form.addRow(QLabel("이번 실행의 요청 시도 · 본문 크기"))
        counts = usage.snapshot()
        summary = QLabel("   /   ".join(f"{name} {calls}회 · {size / 1024:.1f} KiB"
                                     for name, (calls, size) in counts.items()) or "아직 요청이 없습니다.")
        summary.setWordWrap(True)
        form.addRow(summary)
        self.screen_tab = screen_tab
        self.tabs.addTab(screen_tab, "화면과 전송")
        flash_tab = QWidget()
        flash_form = QFormLayout(flash_tab)
        self.flash = self._option("flashpath/enabled", "FlashPath 사용", True)
        flash_form.addRow(self.flash)
        self.flash_file = QLineEdit(settings.value("flashpath/file", ""))
        self.flash_file.setPlaceholderText("기본 명령만 사용")
        file_controls = QHBoxLayout()
        file_controls.addWidget(self.flash_file, 1)
        browse = QPushButton("선택")
        browse.clicked.connect(self._choose_flash)
        file_controls.addWidget(browse)
        clear = QPushButton("기본값")
        clear.clicked.connect(self.flash_file.clear)
        file_controls.addWidget(clear)
        flash_form.addRow("추가 명령 JSON", file_controls)
        flash_note = QLabel("스크롤과 클릭은 현재 포인터, 타이핑은 활성 입력란을 대상으로 합니다. "
                            "FlashPath · 로컬 모드에서는 등록되지 않은 명령도 외부로 보내지 않습니다.")
        flash_note.setWordWrap(True)
        flash_form.addRow(flash_note)
        self.tabs.addTab(flash_tab, "FlashPath")
        self.error = QLabel()
        self.error.setObjectName("warning")
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox()
        self.save = buttons.addButton("저장", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("취소", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(lambda _: self.jobs.close())

    def _choose_flash(self):
        path, _ = QFileDialog.getOpenFileName(self, "FlashPath 추가 명령", "", "JSON (*.json)")
        if path:
            self.flash_file.setText(path)

    def _choose(self, key, mask, button):
        path, _ = QFileDialog.getOpenFileName(self, "이미 설치한 whisper.cpp 파일 선택", "", f"파일 ({mask})")
        if path:
            self.file_paths[key] = path
            button.setText(mask + " · 선택됨")
            button.setToolTip(path)

    def _erase_changed(self, provider, checked):
        if checked and provider == self.screen_provider.currentData():
            self.send_screen.setChecked(False)
        if checked and provider == self.provider.currentData():
            self.send_audio.setChecked(False)

    def _option(self, name, text, default):
        checkbox = QCheckBox(text)
        checkbox.setChecked(self.settings.value(name, default, type=bool))
        return checkbox

    def _busy(self):
        busy = self.jobs.active("check")
        for control in (self.login_tabs, self.test, self.fetch, self.account_pages, self.save, self.account_selector):
            control.setEnabled(not busy)

    def _use_login(self, page):
        try:
            choice = page.choice()
        except ProviderError as error:
            page.status.setText(str(error))
            return
        if choice not in self.verified:
            page.status.setText("시험 이미지 전송을 눌러 이 모델의 이미지 지원을 먼저 확인하세요.")
            return
        self.screen_provider.setCurrentIndex(self.screen_provider.findData(choice.provider))
        self.send_screen.setChecked(False)
        self.tabs.setCurrentWidget(self.screen_tab)
        self.error.setText("화면 이미지와 요청 전송을 켜고, 자동 요약 여부를 확인한 뒤 저장하세요.")
        self.send_screen.setFocus()

    def _probe_login(self, page):
        try:
            choice = page.choice()
            png, expected = test_pattern()
        except ProviderError as error:
            page.status.setText(str(error))
            return
        self.verified.discard(choice)
        page.status.setText("시험 이미지 전송 중…")

        def complete(result, error):
            if not error:
                self.verified.add(choice)
            page.status.setText(error or "시험 이미지와 JSON 응답 확인")

        self.jobs.start("check", lambda cancel: check_image(choice, png, expected, cancel), complete)

    def _check(self, image: bool):
        page = self.account_pages.currentWidget()
        try:
            provider, key = page.provider, page.key()
            check_key(provider, key)
            if image:
                choice = page.choice()
                png, expected = test_pattern()
                self.verified.discard(choice)
        except ProviderError as error:
            page.status.setText(str(error))
            return

        def complete(result, error):
            if error:
                page.status.setText(error)
            elif image:
                self.verified.add(choice)
                page.status.setText(f"{choice.model} · 이미지와 JSON 응답 확인")
            else:
                selected = page.model.currentText().strip()
                page.model.clear()
                page.model.addItems(result)
                if selected:
                    page.model.setCurrentText(selected)
                page.status.setText(f"{len(result)}개 조회 · 화면용 모델은 시험 이미지로 확인하세요.")

        page.status.setText(f"{NAMES[provider]}에 요청 중…")
        if image:
            work = lambda cancel: check_image(choice, png, expected, cancel)
        else:
            work = lambda cancel: list_models(provider, key, cancel)
        self.jobs.start("check", work, complete)

    def _save(self):
        if self.jobs.active("check"):
            return
        screen, speech = self.screen_provider.currentData(), self.provider.currentData()
        try:
            flash_file = self.flash_file.text().strip()
            if self.flash.isChecked():
                load_commands(flash_file)
            keys = {provider: page.key() for provider, page in self.accounts.items()}
            for name, page in self.accounts.items():
                for model in [page.model.currentText().strip(), page.audio.text().strip() if page.audio else ""]:
                    if model:
                        if model in keys.values():
                            raise ProviderError("모델 ID와 API 키는 다른 값이어야 합니다.")
                        check_model(name, model)
            self.login_pages["vertex"].model_id()
            if self.send_screen.isChecked():
                for name in filter(None, (screen, self.backup.currentData())):
                    page = self.login_pages[name] if name in SERVICES else self.accounts[name]
                    choice = page.choice()
                    if name != "gemini" and choice not in self.verified:
                        raise ProviderError("선택한 화면 모델과 예비 모델에 시험 이미지를 먼저 보내세요.")
            if speech in LOCAL:
                LocalVoice(speech, self.file_paths["binary"], self.file_paths["model"])
            if self.send_audio.isChecked():
                if speech == "demo":
                    raise ProviderError("음성 전송을 사용하려면 음성 인식 서비스를 선택하세요.")
                if speech == "vertex":
                    self.login_pages[speech].choice()
                else:
                    page = self.accounts[speech]
                    ModelChoice(speech, (page.audio.text() if page.audio else page.model.currentText()).strip(),
                                keys[speech])
            for name, page in self.accounts.items():
                if sys.platform == "win32" and (page.erase.isChecked() or (
                        page.persist.isChecked() and page.new_key.text().strip())):
                    store_key(name, keys[name])
        except RuntimeError as error:
            self.error.setText(str(error))
            return
        self.keys = keys
        self.verified = {choice for choice in self.verified if isinstance(choice, LoginChoice)
                         or keys[choice.provider] == choice.key}
        for name, page in self.login_pages.items():
            self.settings.setValue(name + "/pid", page.pid)
            self.settings.setValue(name + "/model", page.model_id())
            match = any(isinstance(c, LoginChoice) and c.provider == name and c.pid == page.pid
                        and c.model == page.model_id() for c in self.verified)
            self.settings.setValue(name + "/tested", [page.pid, page.model_id()]
                                   if match and page.pid in page.connected else [])
        self.settings.setValue("screen/backup", self.backup.currentData())
        self.settings.setValue("flashpath/file", flash_file)
        self.settings.setValue("flashpath/enabled", self.flash.isChecked())
        for name, page in self.accounts.items():
            self.settings.setValue(f"{name}/model", page.model.currentText().strip())
            page.new_key.clear()
        self.settings.setValue("openai/audio", self.accounts["openai"].audio.text().strip())
        for key, path in self.file_paths.items():
            self.settings.setValue("voice/" + key, path)
        self.settings.setValue("voice/provider", speech)
        self.settings.setValue("screen/provider", screen)
        self.settings.setValue("screen/display", self.display.currentData())
        self.settings.setValue("screen/wake", self.wake.text().strip())
        for name, control in (
            ("voice/auto_insert", self.auto_insert), ("voice/hold", self.hold),
            ("voice/send", self.send_audio), ("screen/send", self.send_screen),
            ("screen/background", self.background), ("screen/voice", self.speak_guide),
            ("screen/listen", self.auto_listen), ("screen/control", self.control),
            ("screen/direct", self.direct),
            ("screen/continuous", self.continuous), ("screen/fast", self.fast),
            ("screen/resume", self.auto_resume),
        ):
            self.settings.setValue(name, control.isChecked())
        self.settings.sync()
        self.accept()
