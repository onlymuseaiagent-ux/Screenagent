"""Capture and provider preferences. Credentials are handled separately."""

import sys

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout,
)

from .gemini import DEFAULT_MODEL, Gemini, ProviderError, configured_model
from .windows_data import store_gemini_key


class PreferencesDialog(QDialog):
    def __init__(self, parent, settings, key: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Screenagent 설정")
        self.settings = settings
        self.current_key = key
        self.key = key
        self.provider = QComboBox()
        self.provider.addItem("오프라인 예시", "demo")
        self.provider.addItem("Gemini 음성 인식", "gemini")
        index = self.provider.findData(settings.value("voice/provider", "demo"))
        self.provider.setCurrentIndex(max(0, index))
        self.auto_insert = QCheckBox("처음 입력란이 그대로 열려 있으면 자동 삽입")
        self.auto_insert.setChecked(settings.value("voice/auto_insert", True, type=bool))
        self.hold = QCheckBox("키를 누르는 동안 녹음")
        self.hold.setChecked(settings.value("voice/hold", False, type=bool))
        self.send_audio = QCheckBox("녹음이 끝나면 음성을 Gemini로 전송")
        self.send_audio.setChecked(settings.value("voice/send", False, type=bool))
        self.model = QLineEdit(str(settings.value("gemini/model", DEFAULT_MODEL)))
        self.new_key = QLineEdit()
        self.new_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_key.setPlaceholderText("연결된 키 있음 · 새 키만 입력" if key else "API 키 입력")
        self.persist = QCheckBox("새 키를 Windows 자격 증명 저장소에 보관")
        self.persist.setEnabled(sys.platform == "win32")
        self.erase = QCheckBox("연결된 키 삭제")
        self.erase.setEnabled(bool(key))
        self.error = QLabel()
        self.error.setObjectName("warning")
        self.error.setWordWrap(True)
        form = QFormLayout()
        form.addRow("음성 인식", self.provider)
        form.addRow("", self.auto_insert)
        form.addRow("", self.hold)
        form.addRow("", self.send_audio)
        form.addRow("Gemini 모델 ID", self.model)
        form.addRow("Gemini API 키", self.new_key)
        form.addRow("", self.persist)
        form.addRow("", self.erase)
        self.display = QComboBox()
        self.display.addItem("주 모니터", "")
        for screen in QGuiApplication.screens():
            bounds = screen.geometry()
            self.display.addItem(f"{screen.name()} · {bounds.width()} × {bounds.height()}", screen.name())
        selected = settings.value("screen/display", "")
        if self.display.findData(selected) < 0:
            self.display.addItem(f"연결 안 됨 · {selected}", selected)
        self.display.setCurrentIndex(self.display.findData(selected))
        self.send_screen = QCheckBox("관찰한 화면을 Gemini로 전송")
        self.send_screen.setChecked(settings.value("screen/send", False, type=bool))
        self.speak_guide = QCheckBox("안내와 실행 결과를 음성으로 읽기")
        self.speak_guide.setChecked(settings.value("screen/voice", True, type=bool))
        self.auto_listen = QCheckBox("관찰 중 계속 듣기 (발화별 Gemini 전송)")
        self.auto_listen.setChecked(settings.value("screen/listen", True, type=bool))
        self.wake = QLineEdit(str(settings.value("screen/wake", "")))
        self.wake.setMaxLength(20)
        self.wake.setPlaceholderText("비우면 호출어 없이 듣기")
        form.addRow("관찰 모니터", self.display)
        form.addRow("", self.send_screen)
        form.addRow("", self.speak_guide)
        form.addRow("", self.auto_listen)
        form.addRow("호출어", self.wake)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox()
        buttons.addButton("저장", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("취소", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self) -> None:
        added_key = self.new_key.text().strip()
        try:
            model = configured_model(self.model.text())
            if self.erase.isChecked() and added_key:
                raise ProviderError("키를 교체하려면 새 키를 입력하고 삭제 선택을 해제하세요.")
            if added_key:
                Gemini(added_key, model)
                if self.persist.isChecked():
                    store_gemini_key(added_key)
            if self.erase.isChecked() and sys.platform == "win32":
                store_gemini_key("")
        except (ProviderError, RuntimeError) as error:
            self.error.setText(str(error))
            return
        self.key = "" if self.erase.isChecked() else added_key or self.current_key
        if self.key != self.current_key:
            self.new_key.clear()
        self.settings.setValue("voice/provider", self.provider.currentData())
        self.settings.setValue("voice/auto_insert", self.auto_insert.isChecked())
        self.settings.setValue("voice/hold", self.hold.isChecked())
        self.settings.setValue("voice/send", self.send_audio.isChecked())
        self.settings.setValue("gemini/model", model)
        self.settings.setValue("screen/display", self.display.currentData())
        self.settings.setValue("screen/send", self.send_screen.isChecked())
        self.settings.setValue("screen/voice", self.speak_guide.isChecked())
        self.settings.setValue("screen/listen", self.auto_listen.isChecked())
        self.settings.setValue("screen/wake", self.wake.text().strip())
        self.settings.sync()
        self.accept()
