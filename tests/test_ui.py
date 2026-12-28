"""Exercise the desktop bar without a display when the optional Qt dependency is available."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch


@skipUnless(find_spec("PySide6") is not None, "optional PySide6 GUI dependency is absent")
class ControlBarTests(TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        with patch.dict("os.environ", {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import QSettings
        from screenagent.ui import ControlBar

        directory = self.enterContext(TemporaryDirectory())
        settings_path = str(Path(directory) / "settings.ini")
        self.enterContext(
            patch("screenagent.ui.QSettings", lambda *_: QSettings(
                settings_path, QSettings.Format.IniFormat
            ))
        )
        self.enterContext(patch("screenagent.ui.read_key", return_value=""))
        self.enterContext(patch("screenagent.ui.Accounts.profiles", return_value=[]))
        self.bar = ControlBar(self.app)
        self.bar.settings.setValue("voice/provider", "demo")
        self.bar.dictation_mode.click()
        self.bar.intent.setCurrentIndex(self.bar.intent.findData("guide"))
        self.addCleanup(self.bar.close)
        self.bar.show()
        self.app.processEvents()

    def test_modes_and_cancelled_work_through_bar(self):
        from PySide6.QtTest import QTest
        from screenagent.session import Phase

        self.assertTrue(self.bar.isVisible())
        self.assertIn("외부 전송 없음", self.bar.privacy.text())
        self.bar.dictation_button.click()
        self.assertEqual(self.bar.session.phase, Phase.RECORDING)
        self.bar.dictation_button.click()
        self.assertIn("정리 결과", self.bar.feedback.text())

        self.bar.agent_mode.click()
        self.bar.command.setText("테스트 명령")
        self.bar.run_button.click()
        self.bar.pause_button.click()
        self.assertEqual(self.bar.session.phase, Phase.PAUSED)
        self.bar.pause_button.click()
        self.assertEqual(self.bar.session.phase, Phase.WORKING)
        self.bar.stop_button.click()
        QTest.qWait(1300)
        self.assertEqual(self.bar.feedback.text(), "중단됨")

        self.bar.run_button.click()
        QTest.qWait(1500)
        self.assertIn("가상 화면 작업 예시", self.bar.feedback.text())

    def test_shortcut_change_is_saved_for_next_bar(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton
        from screenagent.shortcuts import Shortcut
        from screenagent.ui import ControlBar

        def choose_space():
            dialog = self.app.activeModalWidget()
            dialog.dictation.key.setCurrentText("Space")
            dialog.dictation.taps.setCurrentIndex(1)
            dialog._save()

        settings_button = next(
            button for button in self.bar.findChildren(QPushButton)
            if button.text() == "단축키 설정"
        )
        QTimer.singleShot(0, choose_space)
        settings_button.click()
        self.assertIn("Space 두 번", self.bar.shortcut_hint.text())
        another_bar = ControlBar(self.app)
        self.addCleanup(another_bar.close)
        self.assertEqual(another_bar.dictation_key, Shortcut("Space", taps=2))

    def test_real_dictation_routes_only_to_the_requested_edit_target(self):
        from unittest.mock import Mock

        from screenagent.providers import Transcript

        self.bar.settings.setValue("voice/provider", "gemini")
        self.bar.editor = Mock()
        original = object()
        self.bar.editor.insert.return_value = False
        self.bar.session.begin_recording()
        token = self.bar.session.end_recording()
        self.bar._receive_transcript(token, original, Transcript("음 오늘", "오늘."), "")
        self.bar.editor.insert.assert_called_once_with(original, "오늘.")
        self.assertEqual(self.bar.raw_text.toPlainText(), "음 오늘")
        self.assertEqual(self.bar.cleaned_text.toPlainText(), "오늘.")

        self.bar.cleaned_text.setPlainText("오늘 할 일.")
        self.bar._arm_insertion()
        current = object()
        self.bar.editor.current.return_value = current
        self.bar.editor.insert.return_value = True
        self.bar._dictation_hotkey()
        self.bar.editor.insert.assert_called_with(current, "오늘 할 일.")

        self.bar.session.begin_recording()
        token = self.bar.session.end_recording()
        self.bar._stop()
        self.bar._receive_transcript(token, current, Transcript("취소", "취소"), "")
        self.assertEqual(self.bar.editor.insert.call_count, 2)
        self.assertEqual(self.bar.cleaned_text.toPlainText(), "오늘 할 일.")

    def test_selected_screen_guidance_is_click_through_and_hides_on_speech(self):
        import struct
        from unittest.mock import Mock

        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from screenagent.guide import Guidance, Mark
        from screenagent.screen_view import CapturedScreen

        image = QImage(300, 240, QImage.Format.Format_RGB32)
        image.fill(0xFF142321)
        geometry = self.app.primaryScreen().geometry().getRect()
        frame = CapturedScreen(image, bytes(240), geometry)
        guide_api = Mock()
        guide_api.point.return_value = Guidance("저장 버튼입니다.", Mark(100, 100, 200, 200))
        guide_api.observe.return_value = "테스트 화면"
        self.enterContext(patch("screenagent.live_guide.capture", return_value=frame))
        self.enterContext(patch("screenagent.live_guide.ScreenGuide", return_value=guide_api))
        self.bar.keys["gemini"] = "test_key_fixture"
        self.bar.settings.setValue("screen/send", True)
        self.bar.settings.setValue("screen/voice", False)
        self.bar.settings.setValue("screen/listen", False)
        self.bar.agent_mode.click()
        self.bar.screen_button.click()
        self.bar.command.setText("저장 버튼은 어디에 있어?")
        self.bar.run_button.click()
        overlay = self.bar.guide.overlay
        for _ in range(30):
            if overlay.isVisible():
                break
            QTest.qWait(30)
        self.assertTrue(overlay.isVisible())
        self.assertEqual(overlay.geometry().getRect(), geometry)
        self.assertTrue(overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertEqual(overlay._timer.interval(), 30000)
        self.assertIn("저장 버튼입니다.", self.bar.feedback.text())
        self.assertFalse(overlay.grab().isNull())
        guide_api.point.assert_called_once()

        self.bar._listening = True
        voiced = struct.pack("<h", 1800) * 320
        self.bar._voice_samples(voiced * 3, 16000, 1)
        self.assertFalse(overlay.isVisible())
        self.assertFalse(self.bar.jobs.active("audio"))

    def test_unplug_during_voice_request_cancels_audio_and_session(self):
        from screenagent.session import Phase

        self.bar.agent_mode.click()
        self.bar.guide.screen = self.app.primaryScreen()
        self.bar.session.start_agent("저장 위치")
        self.bar._voice_goal = True
        self.bar.guide._screen_removed(self.app.primaryScreen())
        self.assertFalse(self.bar._voice_goal)
        self.assertFalse(self.bar.guide.active)
        self.assertEqual(self.bar.session.phase, Phase.IDLE)
        self.assertIn("연결 해제", self.bar.feedback.text())

    def test_cancelled_guide_can_be_replaced_immediately(self):
        from threading import Event
        from PySide6.QtTest import QTest

        release = Event()
        replies = []
        jobs = self.bar.jobs
        try:
            jobs.start("guide", lambda cancel: release.wait(2), lambda *_: replies.append("old"))
            jobs.cancel("guide")
            self.assertFalse(jobs.active("guide"))
            self.assertTrue(jobs.start("guide", lambda cancel: "new", lambda r, e: replies.append(r)))
        finally:
            release.set()
        for _ in range(30):
            QTest.qWait(20)
            if replies:
                break
        self.assertEqual(replies, ["new"])

    def test_small_target_disappearing_invalidates_overlay(self):
        from PySide6.QtGui import QImage
        from screenagent.guide import Mark, scene_changed
        from screenagent.screen_view import CapturedScreen

        image = QImage(1000, 500, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        mark = Mark(100, 100, 140, 120)
        frame = CapturedScreen(image, b"", (0, 0, 1000, 500))
        before = frame.patch(mark)
        for x in range(100, 120):
            for y in range(50, 70):
                image.setPixel(x, y, 0xff000000)
        self.assertTrue(scene_changed(before, frame.patch(mark)))

    def _execution_mode(self, steps):
        from unittest.mock import Mock
        from PySide6.QtGui import QImage
        from screenagent.screen_view import CapturedScreen

        self.bar.keys["gemini"] = "test_key_fixture"
        self.bar.settings.setValue("screen/send", True)
        self.bar.settings.setValue("screen/voice", False)
        self.bar.settings.setValue("screen/listen", False)
        image = QImage(300, 240, QImage.Format.Format_RGB32)
        image.fill(0xff142321)
        geometry = self.app.primaryScreen().geometry().getRect()
        frame = CapturedScreen(image, bytes(240), geometry)
        self.enterContext(patch("screenagent.live_guide.capture", return_value=frame))
        self.enterContext(patch("screenagent.runner.capture", return_value=frame))
        self.enterContext(patch("screenagent.live_guide.ScreenGuide.observe", return_value="sample"))
        planner = self.enterContext(patch("screenagent.runner.plan", return_value=steps))
        self.enterContext(patch("screenagent.runner.input_stamp", return_value=42))
        self.bar.agent_mode.click()
        self.bar.intent.setCurrentIndex(self.bar.intent.findData("execute"))
        self.bar.screen_button.click()
        driver = self.bar.runner.desktop
        driver.inspect_window = Mock(return_value=(None, None))
        driver._editor._api = None
        driver.perform = Mock(side_effect=lambda step, *_: step.label + " 확인")
        self.bar.command.setText("명령")
        self.bar.run_button.click()
        return planner, driver

    def _wait_for(self, condition):
        from PySide6.QtTest import QTest

        for _ in range(150):
            if condition():
                return
            QTest.qWait(25)
        self.fail("시간 초과 · " + self.bar.feedback.text())

    def test_execution_replans_only_remaining_work(self):
        from screenagent.actions import Kind, Step

        planner, driver = self._execution_mode([Step(Kind.NOTE), Step(Kind.APPEND, "old")])
        self._wait_for(lambda: bool(self.bar.runner.history))
        planner.return_value = [Step(Kind.APPEND, "new")]
        self.bar.command.setText("대신 new를 써줘")
        self.bar.run_button.click()
        self._wait_for(lambda: not self.bar.runner.busy)
        self.assertEqual([call.args[0].value for call in driver.perform.call_args_list], ["", "new"])
        self.assertIn("빈 메모장 열기 확인", planner.call_args.args[2])
        self.assertIn("2. 메모장에 추가 확인", self.bar.log.toPlainText())

    def test_review_rejection_and_changed_target_block_dispatch(self):
        from screenagent.actions import Kind, Step, Review

        _, driver = self._execution_mode([Step(Kind.EDGE, "https://example.org/")])
        self._wait_for(lambda: self.bar.review_panel.isVisible())
        self.assertIn("https://example.org/", self.bar.details.toPlainText())
        self.bar.reject.click()
        driver.perform.assert_not_called()
        self.bar.run_button.click()
        self._wait_for(lambda: self.bar.review_panel.isVisible())
        driver.review = lambda step: Review("open", "Edge", "https://example.com/")
        self.bar.allow.click()
        self.assertIn("달라져", self.bar.feedback.text())
        driver.perform.assert_not_called()

    def test_approved_step_executes_once_and_stale_approval_has_no_effect(self):
        from screenagent.actions import Kind, Step

        _, driver = self._execution_mode([Step(Kind.EDGE, "https://example.org/")])
        self._wait_for(lambda: self.bar.review_panel.isVisible())
        review = self.bar.runner.review
        self.bar.allow.click()
        self.bar.runner.decide(review, True)
        self._wait_for(lambda: not self.bar.runner.busy)
        driver.perform.assert_called_once()
        self.assertIs(driver.perform.call_args.args[3], review)

    def test_approval_practice_changes_cancel_and_never_execute(self):
        perform = self.enterContext(patch("screenagent.runner.WindowsDesktop.perform"))
        self.bar.settings.setValue("screen/voice", False)
        self.bar.agent_mode.click()
        self.bar.intent.setCurrentIndex(self.bar.intent.findData("practice"))
        self.bar.run_button.click()
        self.assertTrue(self.bar.review_panel.isVisible())
        self.bar.scenarios.setCurrentIndex(2)
        self.assertFalse(self.bar.review_panel.isVisible())
        self.bar.run_button.click()
        self.assertIn("12,000원", self.bar.details.toPlainText())
        self.bar.allow.click()
        self.assertIn("연습 완료", self.bar.feedback.text())
        perform.assert_not_called()

    def test_paused_and_stopped_plan_cannot_execute(self):
        from PySide6.QtTest import QTest
        from screenagent.actions import Kind, Step
        from screenagent.session import Phase

        planner, driver = self._execution_mode([Step(Kind.NOTE)])
        self._wait_for(lambda: planner.called)
        self.bar.pause_button.click()
        self.assertEqual(self.bar.runner.phase, Phase.PAUSED)
        QTest.qWait(600)
        driver.perform.assert_not_called()
        self.bar.pause_button.click()
        self.bar.stop_button.click()
        QTest.qWait(600)
        driver.perform.assert_not_called()
        self.assertFalse(self.bar.guide.active)

    def test_separate_screen_and_audio_keys_and_required_image_check(self):
        from screenagent.preferences import PreferencesDialog

        dialog = PreferencesDialog(self.bar, self.bar.settings, self.bar.keys, set())
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.accounts["gemini"].new_key.setText("dummy_voice_fixture")
        dialog.provider.setCurrentIndex(dialog.provider.findData("gemini"))
        dialog.send_audio.setChecked(True)
        dialog.account_selector.setCurrentIndex(dialog.account_selector.findData("nvidia"))
        screen = dialog.accounts["nvidia"]
        screen.new_key.setText("dummy_screen_fixture")
        screen.model.setEditText("acme/vision")
        dialog.screen_provider.setCurrentIndex(dialog.screen_provider.findData("nvidia"))
        dialog.send_screen.setChecked(True)
        dialog.save.click()
        self.assertIn("시험 이미지", dialog.error.text())
        self.assertFalse(dialog.settings.contains("screen/provider"))
        with patch("screenagent.preferences.check_image") as probe:
            dialog.test.click()
            self._wait_for(lambda: not dialog.jobs.active("check"))
            self.assertTrue(probe.call_args.args[1].startswith(b"\x89PNG"))
            self.assertEqual(probe.call_args.args[0].key, "dummy_screen_fixture")
        dialog.save.click()
        self.bar.keys = dialog.keys
        self.bar.verified = dialog.verified
        self.assertEqual(self.bar._speech_model().provider, "gemini")
        self.assertEqual(self.bar._screen_model().provider, "nvidia")
        self.assertNotIn("fixture", Path(dialog.settings.fileName()).read_text())
        self.bar.keys["nvidia"] = "other_key_fixture"
        with self.assertRaisesRegex(RuntimeError, "시험 이미지"):
            self.bar._screen_model()

    def test_on_demand_skips_idle_capture_and_read_only_blocks_desktop_steps(self):
        from screenagent.actions import Kind, Step
        self.bar.settings.setValue("screen/control", False)
        self.bar.settings.setValue("screen/continuous", False)
        with patch("screenagent.live_guide.capture") as idle:
            self.bar.agent_mode.click()
            self.bar.screen_button.click()
            self.bar.guide._tick()
            idle.assert_not_called()
            self.assertFalse(self.bar.guide.capturing)
            self.bar.stop_button.click()
        planner, driver = self._execution_mode([Step(Kind.NOTE)])
        self._wait_for(lambda: not self.bar.runner.busy)
        planner.assert_called_once()
        self.assertIn("읽기 전용", self.bar.feedback.text())
        driver.perform.assert_not_called()

    def test_removing_linked_key_turns_off_both_transfers(self):
        from screenagent.preferences import PreferencesDialog
        settings = self.bar.settings
        for key in ("voice/send", "screen/send"):
            settings.setValue(key, True)
        settings.setValue("voice/provider", "gemini")
        dialog = PreferencesDialog(self.bar, settings, {"gemini": "dummy_key_fixture"}, set())
        self.addCleanup(dialog.close)
        dialog.accounts["gemini"].erase.setChecked(True)
        with patch("screenagent.preferences.store_key"):
            dialog.save.click()
        self.assertFalse(settings.value("screen/send", type=bool))
        self.assertFalse(settings.value("voice/send", type=bool))
        self.assertEqual(dialog.keys["gemini"], "")

    def test_key_pasted_in_model_field_is_not_saved(self):
        from screenagent.preferences import PreferencesDialog
        dialog = PreferencesDialog(self.bar, self.bar.settings, {}, set())
        self.addCleanup(dialog.close)
        dialog.accounts["nvidia"].model.setEditText("nvapi-test-placeholder")
        dialog.save.click()
        self.assertIn("API 키", dialog.error.text())
        self.assertFalse(dialog.settings.contains("nvidia/model"))

    def test_offline_diagnostics_launch_only_selected_checks_and_release(self):
        from unittest.mock import Mock
        from PySide6.QtGui import QImage
        from screenagent.actions import Kind
        from screenagent.diagnostics import Diagnostics
        from screenagent.screen_view import CapturedScreen
        from screenagent.voice_gate import wav_clip

        service = self.enterContext(patch("screenagent.transport.build_opener"))
        driver = self.enterContext(patch("screenagent.diagnostics.WindowsDesktop")).return_value
        driver.perform.return_value = "검증 완료"
        window = Diagnostics(self.app)
        self.addCleanup(window.close)
        window.show()
        window.mic = Mock(active=False)
        window.mic.start.assert_not_called()
        driver.perform.assert_not_called()
        frame = CapturedScreen(QImage(100, 100, QImage.Format.Format_RGB32), bytes(240), (0, 0, 100, 100))
        frame.image.fill(0xffcc0011)
        with patch("screenagent.diagnostics.capture", return_value=frame):
            window.buttons[0].click()
            self.assertIn("캡처 성공", window.log.toPlainText())
            self.assertTrue(window.overlay.isVisible())
        window.buttons[2].click()
        self.assertTrue(window.timer.isActive())
        window._stop()
        window.mic.cancel.assert_called()
        self.assertFalse(window.overlay.isVisible())
        self.assertFalse(window.timer.isActive())
        window.mic.finish.return_value = wav_clip(b"\x00\x10" * 4000, 16000, 1)
        window._end_recording()
        self.assertIn("마이크 신호 확인", window.log.toPlainText())
        window.buttons[4].click()
        self._wait_for(lambda: not window.jobs.active("desktop"))
        self.assertEqual([args.args[0].kind for args in driver.perform.call_args_list], [Kind.NOTE, Kind.APPEND])
        window.buttons[5].click()
        self._wait_for(lambda: not window.jobs.active("desktop"))
        self.assertEqual(driver.perform.call_args.args[0].value, "123*45")
        service.assert_not_called()

    def test_execution_observation_is_opt_in_and_suspended_for_review(self):
        from screenagent.actions import Kind, Step
        self.bar.settings.setValue("screen/fast", True)
        self.bar.settings.setValue("screen/background", False)
        self.bar.settings.setValue("screen/resume", False)
        _, driver = self._execution_mode([Step(Kind.EDGE, "https://example.org/")])
        guide = self.bar.guide
        self.assertTrue(guide._watch_execution)
        self.bar.runner.pause(automatic=True)
        self.assertFalse(guide._watch_execution)
        self.assertFalse(self.bar.runner._automatic)
        self.bar.runner.resume()
        self.assertTrue(guide._watch_execution)
        self._wait_for(lambda: self.bar.review_panel.isVisible())
        self.assertFalse(guide._watch_execution)
        self.bar.reject.click()
        driver.perform.assert_not_called()

    def test_speech_from_new_home_runs_without_keys_text_or_cloud(self):
        import struct
        from unittest.mock import Mock
        from screenagent.actions import Kind, Step
        from screenagent.providers import Transcript
        from screenagent.ui import ControlBar
        from screenagent.session import Mode

        self.bar.settings.clear()
        home = ControlBar(self.app)
        self.addCleanup(home.close)
        home.show()
        self.assertEqual(home.session.mode, Mode.AGENT)
        self.assertEqual(home.intent.currentData(), "execute")
        self.assertTrue(home.talk.isVisible())
        self.assertEqual(home.command.text(), "")
        mic = Mock(active=False)
        mic.start.side_effect = lambda **kw: setattr(mic, "active", True)
        mic.cancel.side_effect = lambda: setattr(mic, "active", False)
        home.mic = mic
        invoke = Mock(return_value="새 메모장 확인")
        home.runner.desktop.perform = invoke
        self.enterContext(patch("screenagent.runner.input_stamp", return_value=12))
        self.enterContext(patch.object(home.guide.voice, "speak", return_value=True))
        frame = Mock(geometry=self.app.primaryScreen().geometry().getRect())
        self.enterContext(patch("screenagent.live_guide.capture", return_value=frame))
        self.enterContext(patch("screenagent.runner.capture", return_value=frame))
        network = self.enterContext(patch("screenagent.transport.build_opener"))
        recognition = self.enterContext(patch("screenagent.local_voice.LocalVoice.transcribe", side_effect=[
            Transcript("메모장 열어 줘", "메모장 열어 줘."), Transcript("하지 마", "하지 마.")]))
        home.talk.click()
        self.assertTrue(home._listening)
        mic.start.assert_called_once_with(streaming=True)
        sound = struct.pack("<h", 1800) * 320 * 20 + bytes(640 * 34)
        home._voice_samples(sound, 16000, 1)
        self._wait_for(lambda: bool(invoke.called and not home.runner.busy))
        self.assertEqual(invoke.call_args.args[0], Step(Kind.NOTE))
        self.assertEqual(home.command.text(), "메모장 열어 줘.")
        self.assertIn("새 메모장 확인", home.feedback.text())
        self.assertTrue(home._listening)
        home._voice_samples(sound, 16000, 1)
        self._wait_for(lambda: not home.guide.active)
        self.assertFalse(home.mic.active)
        self.assertEqual(recognition.call_count, 2)
        network.assert_not_called()

    def test_screen_action_replans_after_observation(self):
        from screenagent.actions import Kind, Step

        planner, driver = self._execution_mode([Step(Kind.TAB, "문서")])
        self._wait_for(lambda: driver.perform.called)
        planner.return_value = [Step(Kind.DONE, "문서 탭을 열었습니다.")]
        self._wait_for(lambda: not self.bar.runner.busy)
        self.assertEqual(planner.call_count, 2)
        self.assertIn("탭 선택 확인", planner.call_args.args[2])
        self.assertEqual(self.bar.feedback.text(), "문서 탭을 열었습니다.")
        driver.perform.assert_called_once()

    def test_voice_cannot_approve_generic_button(self):
        from unittest.mock import Mock
        from screenagent.actions import Kind, Review, Step

        _, driver = self._execution_mode([Step(Kind.PRESS, "찾기")])
        driver.prepare_button = Mock(return_value=Review("버튼 누르기", "문서", "찾기", binding="fixture"))
        self._wait_for(lambda: self.bar.review_panel.isVisible())
        self.assertIn("문서", self.bar.details.toPlainText())
        self.bar.reject.click()
        driver.perform.assert_not_called()

    def test_local_speech_does_not_enable_remote_transfers(self):
        from screenagent.preferences import PreferencesDialog
        dialog = PreferencesDialog(self.bar, self.bar.settings, {}, set())
        self.addCleanup(dialog.close)
        dialog.provider.setCurrentIndex(dialog.provider.findData("ko-KR"))
        self.assertFalse(dialog.send_audio.isEnabled())
        dialog.save.click()
        self.assertFalse(self.bar.settings.value("voice/send", type=bool))
        self.assertFalse(self.bar.settings.value("screen/send", type=bool))
        self.assertEqual(self.bar._speech_model().provider, "ko-KR")

    def test_login_screen_choice_requires_consent_and_remembers_exact_tested_profile(self):
        from screenagent.preferences import PreferencesDialog
        from screenagent.ui import ControlBar

        self.bar.logins.profiles.return_value = [("one", "Account 1", True), ("two", "Account 2", True)]
        dialog = PreferencesDialog(self.bar, self.bar.settings, {}, set())
        self.addCleanup(dialog.close)
        page = dialog.login_pages["chatgpt"]
        with patch("screenagent.account_page.catalog", return_value=[("Model", "model")]):
            page.picker.setCurrentIndex(page.picker.findData("one"))
            self._wait_for(lambda: not dialog.jobs.active("check"))
        self.assertEqual(page.model_id(), "model")
        page.use.click()
        self.assertIn("시험 이미지", page.status.text())
        with patch("screenagent.preferences.check_image"):
            page.probe.click()
            self._wait_for(lambda: not dialog.jobs.active("check"))
        page.use.click()
        self.assertEqual(dialog.screen_provider.currentData(), "chatgpt")
        self.assertFalse(dialog.send_screen.isChecked())
        dialog.send_screen.setChecked(True)
        dialog.save.click()
        other = ControlBar(self.app)
        self.addCleanup(other.close)
        self.assertEqual(other._screen_model().pid, "one")
        other.settings.setValue("chatgpt/pid", "two")
        with self.assertRaisesRegex(RuntimeError, "시험 이미지"):
            other._screen_model()

    def test_voice_position_request_stays_in_execution_mode(self):
        self.bar.agent_mode.click()
        self.bar.intent.setCurrentIndex(self.bar.intent.findData("execute"))
        self.bar.guide.screen = self.app.primaryScreen()
        with patch.object(self.bar.guide, "ask") as ask, patch.object(self.bar.runner, "start") as start:
            self.bar.command.setText("설정 버튼 어디 있어?")
            self.bar.run_button.click()
            ask.assert_called_once()
            start.assert_not_called()
            self.assertEqual(self.bar.intent.currentData(), "execute")


    def test_model_uses_observed_control_name_and_keeps_window_binding(self):
        from unittest.mock import Mock
        from screenagent.actions import Kind, Step

        planner, driver = self._execution_mode([Step(Kind.SELECT, "개인 설정")])
        context = {"title": "Windows 설정", "controls": [{"role": "ListItem", "name": "개인 설정"}]}
        driver.inspect_window = Mock(return_value=((5, 10, "Windows 설정"), context))
        self._wait_for(lambda: driver.perform.called)
        invoked = driver.perform.call_args.args[0]
        self.assertEqual(invoked.window, (5, 10, "Windows 설정"))
        self.assertEqual(planner.call_args.kwargs["controls"], context)

    def test_flashpath_speech_scroll_uses_shared_executor_without_network(self):
        import struct
        from unittest.mock import Mock
        from PySide6.QtGui import QImage
        from screenagent.direct_input import Target
        from screenagent.providers import Transcript
        from screenagent.screen_view import CapturedScreen

        self.bar.settings.setValue("voice/provider", "ko-KR")
        self.bar.settings.setValue("screen/send", True)
        self.bar.settings.setValue("screen/voice", False)
        self.bar.agent_mode.click()
        self.bar.intent.setCurrentIndex(self.bar.intent.findData("flash"))
        screen = self.app.primaryScreen()
        frame = CapturedScreen(QImage(320, 200, QImage.Format.Format_RGB32), bytes(240), screen.geometry().getRect())
        frame.image.fill(0xff142321)
        self.enterContext(patch("screenagent.runner.capture", return_value=frame))
        self.enterContext(patch("screenagent.runner.input_stamp", return_value=42))
        network = self.enterContext(patch("screenagent.transport.build_opener"))
        mic = Mock(active=False)
        mic.start.side_effect = lambda **options: setattr(mic, "active", True)
        mic.cancel.side_effect = lambda: setattr(mic, "active", False)
        self.bar.mic = mic
        recognition = self.enterContext(patch("screenagent.local_voice.LocalVoice.transcribe",
            return_value=Transcript("위로 두 칸 더 스크롤", "위로 두 칸 더 스크롤.")))
        target = Target(50, 50, 10, 22, "문서", 11)
        native = self.enterContext(patch("screenagent.runner.WindowsInput")).return_value
        native.flash_target.return_value = (target, (10, 11))
        native.flash_role.return_value = "other"
        native.target_at.return_value = target

        self.bar.talk.click()
        self.assertTrue(self.bar.guide.local_only)
        sound = struct.pack("<h", 1800) * 320 * 20 + bytes(640 * 23)
        self.bar._voice_samples(sound, 16000, 1)
        self._wait_for(lambda: native.perform.called and not self.bar.runner.busy)
        self.assertEqual(native.perform.call_args.args[0], "mouse_scroll")
        self.assertEqual(native.perform.call_args.args[1].ticks, 2)
        self.assertEqual(native.perform.call_args.args[1].argument, "up")
        self.assertIn("화면 변화는 확인되지 않았습니다", self.bar.feedback.text())
        recognition.assert_called_once()
        native.perform.assert_called_once()
        network.assert_not_called()

    def test_direct_click_cannot_replan_without_visible_result(self):
        from screenagent.actions import Kind, Step
        from screenagent.direct_actions import DirectAction
        from screenagent.direct_input import Target

        target = Target(100, 100, 10, 22, "문서", 11)
        native = self.enterContext(patch("screenagent.runner.WindowsInput")).return_value
        native.target.return_value = target
        action = DirectAction(330, 500, "보기 탭", "tab", "ordinary", "보기 탭 표시", "left")
        planner, driver = self._execution_mode([Step(Kind.MOUSE_CLICK, "보기 탭", direct=action)])
        self._wait_for(lambda: native.perform.called and not self.bar.runner.busy)
        self.assertIn("자동 재시도하지 않습니다", self.bar.feedback.text())
        native.perform.assert_called_once()
        planner.assert_called_once()
        driver.perform.assert_not_called()

    def test_direct_text_uses_local_value_and_deduplicates_same_control(self):
        from screenagent.actions import Kind, Step
        from screenagent.direct_actions import DirectAction
        from screenagent.direct_input import Target

        target = Target(100, 100, 10, 22, "문서", 11)
        native = self.enterContext(patch("screenagent.runner.WindowsInput")).return_value
        native.target.return_value = target
        native.edit_value.side_effect = [(b"", 0, 0), ("안녕".encode("utf-16-le"), 2, 2)]
        action = DirectAction(330, 500, "검색어", "field", "ordinary", "입력란에 안녕 표시", "안녕")
        step = Step(Kind.TYPE, "검색어", direct=action)
        planner, _ = self._execution_mode([step])
        self._wait_for(lambda: native.perform.called and not self.bar.runner.busy)
        self.assertIn("이미 시도한 입력", self.bar.feedback.text())
        native.perform.assert_called_once()
        self.assertIsNone(planner.call_args.kwargs["outcome"])
        self.assertIn("Windows 입력값 확인", planner.call_args.args[2][0])


    def test_cropped_plan_maps_coordinates_back_to_monitor(self):
        from screenagent.actions import Kind, Step
        from screenagent.direct_actions import DirectAction
        from screenagent.direct_input import Target

        native = self.enterContext(patch("screenagent.runner.WindowsInput")).return_value
        native.focus.return_value = (10, 11)
        native.window_region.return_value = (60, 24, 180, 120)
        native.target.return_value = Target(150, 84, 10, 22, "문서", 11)
        action = DirectAction(500, 500, "보기 탭", "tab", "ordinary", "보기 탭 표시", "left")
        planner, desktop = self._execution_mode([Step(Kind.MOUSE_CLICK, "보기 탭", direct=action)])
        desktop._editor._api = object()
        desktop._pid = lambda hwnd: 22
        desktop.title = lambda hwnd: "문서"
        desktop.inspect_window = lambda display, cancel: ((10, 22, "문서"), None)
        self._wait_for(lambda: native.perform.called and not self.bar.runner.busy)
        self.assertTrue(planner.call_args.kwargs["cropped"])
        dispatched = native.perform.call_args.args[1]
        self.assertEqual((dispatched.x, dispatched.y), (500, 350))

    def test_direct_review_is_invalidated_when_window_changes(self):
        from screenagent.actions import Kind, Step
        from screenagent.direct_actions import DirectAction
        from screenagent.direct_input import Target

        native = self.enterContext(patch("screenagent.runner.WindowsInput")).return_value
        native.target.return_value = Target(100, 100, 10, 22, "문서", 11)
        action = DirectAction(330, 500, "제출", "button", "send", "제출 완료 안내", "left")
        self._execution_mode([Step(Kind.MOUSE_CLICK, "제출", direct=action)])
        self._wait_for(lambda: self.bar.review_panel.isVisible())
        native.target.return_value = Target(100, 100, 12, 23, "다른 문서", 14)
        self.bar.allow.click()
        self._wait_for(lambda: not self.bar.runner.busy)
        self.assertIn("대상 창", self.bar.feedback.text())
        native.perform.assert_not_called()

    def test_stop_cancels_in_flight_direct_input_and_blocks_next_plan(self):
        from threading import Event
        from PySide6.QtTest import QTest
        from screenagent.actions import Kind, Step
        from screenagent.direct_actions import DirectAction
        from screenagent.direct_input import Target

        started, cancelled = Event(), Event()
        native = self.enterContext(patch("screenagent.runner.WindowsInput")).return_value
        native.target.return_value = Target(100, 100, 10, 22, "문서", 11)

        def wait_for_stop(*args):
            started.set()
            if args[-1].wait(2):
                cancelled.set()

        native.perform.side_effect = wait_for_stop
        action = DirectAction(330, 500, "보기 탭", "tab", "ordinary", "보기 탭 표시", "left")
        planner, _ = self._execution_mode([Step(Kind.MOUSE_CLICK, "보기 탭", direct=action)])
        self._wait_for(started.is_set)
        self.bar.stop_button.click()
        self._wait_for(cancelled.is_set)
        QTest.qWait(120)
        self.assertFalse(self.bar.guide.active)
        self.assertFalse(self.bar.runner.busy)
        planner.assert_called_once()
