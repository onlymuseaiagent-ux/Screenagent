"""Account picker. Account authorization is separate from capture permissions."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
)

from .cloud_models import LoginChoice, catalog
from .gemini import configured_model
from .login import SERVICES, google_config
from .transport import ProviderError


class LoginPage(QWidget):
    changed = Signal(str)

    def __init__(self, provider, settings, accounts, jobs):
        super().__init__()
        self.accounts = accounts
        self.jobs = jobs
        self.provider = provider
        self.settings = settings
        self.picker = QComboBox()
        self.picker.setMinimumContentsLength(25)
        self.picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.connect_button = QPushButton("Continue with ChatGPT" if provider == "chatgpt" else "Google 계정으로 로그인")
        self.disconnect_button = QPushButton("로그아웃")
        self.fetch = QPushButton("모델 새로고침")
        self.fetch.setVisible(provider == "chatgpt")
        self.model = QComboBox()
        self.model.setEditable(provider == "vertex")
        if provider == "vertex":
            self.model.setEditText(settings.value("vertex/model", "gemini-2.5-flash"))
        self.probe = QPushButton("시험 이미지 전송")
        self.use = QPushButton("이 계정으로 화면 분석 설정")
        self.use.setObjectName("primary")
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout = QFormLayout(self)
        layout.addRow("계정", self.picker)
        buttons = QHBoxLayout()
        buttons.addWidget(self.connect_button)
        buttons.addWidget(self.disconnect_button)
        layout.addRow(buttons)
        layout.addRow("모델", self.model)
        checks = QHBoxLayout()
        checks.addWidget(self.fetch)
        checks.addWidget(self.probe)
        layout.addRow(checks)
        layout.addRow(self.use)
        text = ("ChatGPT 플랜 한도를 사용합니다. 이미지·텍스트만 지원합니다."
                if provider == "chatgpt" else
                "Google Cloud 데스크톱 OAuth JSON이 필요합니다. 프로젝트의 Gemini 사용료가 발생할 수 있습니다.")
        note = QLabel(text + " 로그인·로그아웃은 즉시 적용됩니다. 토큰은 이 PC에서 Windows가 암호화합니다.")
        note.setWordWrap(True)
        layout.addRow(note)
        layout.addRow(self.status)
        self._populate(settings.value(provider + "/pid", ""))
        self.connect_button.clicked.connect(self._login)
        self.disconnect_button.clicked.connect(self._logout)
        self.picker.currentIndexChanged.connect(self._changed)
        self.fetch.clicked.connect(self.load_models)

    def _populate(self, selected):
        self.picker.blockSignals(True)
        self.picker.clear()
        self.picker.addItem("새 계정 추가", "")
        self.connected = set()
        try:
            for pid, label, active in self.accounts.profiles(self.provider):
                self.picker.addItem(label + ("" if active else " · 로그아웃"), pid)
                if active:
                    self.connected.add(pid)
        except ProviderError as error:
            self.status.setText(str(error))
        self.picker.setCurrentIndex(max(0, self.picker.findData(selected)))
        self.picker.blockSignals(False)
        self.disconnect_button.setEnabled(self.pid in self.connected)
        if self.provider == "chatgpt":
            self.model.clear()
            saved = self.settings.value("chatgpt/model", "")
            if saved and self.pid and self.pid == self.settings.value("chatgpt/pid", ""):
                self.model.addItem(saved, saved)

    @property
    def pid(self):
        return self.picker.currentData()

    def model_id(self):
        if self.provider == "vertex":
            return configured_model(self.model.currentText())
        return self.model.currentData() or ""

    def choice(self):
        if self.pid not in self.connected:
            raise ProviderError(f"{SERVICES[self.provider]} 로그인이 필요합니다.")
        return LoginChoice(self.provider, self.model_id(), self.pid, self.accounts)

    def _changed(self):
        self.changed.emit(self.provider)
        self.disconnect_button.setEnabled(self.pid in self.connected)
        if self.provider == "chatgpt":
            self.model.clear()
            if self.pid in self.connected:
                self.load_models()

    def _login(self):
        pid = self.pid
        config = {}
        if not pid and self.provider == "vertex":
            path, _ = QFileDialog.getOpenFileName(self, "데스크톱 OAuth 설정", "", "JSON (*.json)")
            if not path:
                return
            try:
                config = google_config(path)
            except ProviderError as error:
                self.status.setText(str(error))
                return
        self.status.setText("기본 브라우저에서 로그인하고 권한을 확인하세요.")

        def complete(new_id, error):
            if error:
                self.status.setText(error)
                return
            self._populate(new_id)
            self.status.setText("연결됨 · 전송 설정을 확인하고 저장하세요.")
            self._changed()

        self.jobs.start("check", lambda cancel: self.accounts.login(self.provider, pid, config, cancel), complete)

    def _logout(self):
        pid = self.pid
        self.status.setText("로그아웃 중…")

        def complete(ok, error):
            self._populate(pid)
            self.changed.emit(self.provider)
            self.status.setText(error or ("로그아웃했습니다." if ok else
                                "로컬 로그아웃 완료 · 원격 해제는 계정 설정에서 확인하세요."))

        self.jobs.start("check", lambda cancel: self.accounts.logout(pid, cancel), complete)

    def load_models(self):
        pid = self.pid
        if pid not in self.connected:
            self.status.setText("먼저 로그인하세요.")
            return
        self.status.setText("ChatGPT 모델 조회 중…")

        def complete(rows, error):
            if error:
                self.status.setText(error)
                return
            saved = self.settings.value("chatgpt/model", "")
            self.model.clear()
            for label, slug in rows:
                self.model.addItem(label, slug)
            self.model.setCurrentIndex(max(0, self.model.findData(saved)))
            self.status.setText(f"모델 {len(rows)}개 · 화면용 모델은 시험 이미지를 확인하세요.")

        self.jobs.start("check", lambda cancel: catalog(self.accounts, pid, cancel), complete)
