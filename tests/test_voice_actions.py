from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from screenagent.actions import Kind, Step, local_steps, parse_steps
from screenagent.desktop import WindowsDesktop
from screenagent.navigation import button_review
from screenagent.transport import ProviderError


class VoiceActions(TestCase):
    def test_offline_commands_are_narrow_and_complete(self):
        for text, steps in [
                ("메모장 열어 줘.", [Step(Kind.NOTE)]),
                ("새 메모장에 회의는 세 시라고 써 줘", [Step(Kind.NOTE), Step(Kind.APPEND, "회의는 세 시")]),
                ("계산기에서 123 곱하기 45를 계산해 줘.", [Step(Kind.CALCULATE, "123*45")]),
                ("scroll down", [Step(Kind.SCROLL, "down")]),
                ("위로 올려 줘", [Step(Kind.SCROLL, "up")]),
                ("메일 탭 선택해", [Step(Kind.TAB, "메일")]),
                ("뉴스로 창 전환해 줘", [Step(Kind.SWITCH, "뉴스")]),
                ("설정 메뉴 펼쳐줘", [Step(Kind.EXPAND, "설정")]),
                ("닫기 버튼 눌러 줘", [Step(Kind.PRESS, "닫기")]),
                ("메모장 열어 줘라고 말하지 마", []),
                ("메모장 열지 마", [])]:
            with self.subTest(text=text):
                self.assertEqual(local_steps(text), steps)

    def test_unsafe_or_invalid_ui_operations_never_become_steps(self):
        for action, value in [("scroll", "left"), ("press_button", "전송"), ("press_button", "Delete"),
                              ("select_tab", "new\nline"), ("click", "100,100")]:
            with self.subTest(action=action), self.assertRaises(ProviderError):
                parse_steps({"steps": [dict(kind=action, value=value)]}, value)

    @patch("screenagent.desktop._run_uia")
    @patch("screenagent.desktop.target")
    def test_recheck_exact_button_and_window_after_approval(self, target, run):
        driver = WindowsDesktop()
        driver._system = "mock"
        step = Step(Kind.PRESS, "찾기")
        request = dict(hwnd=10, owner=20, title="문서", value="찾기")
        review = button_review(request, "button.1")
        target.return_value = dict(request, hwnd=11)
        for approval in (None, review):
            with self.assertRaises(ProviderError):
                driver._navigate(step, "DISPLAY1", Event(), approval)
        run.assert_not_called()
        target.return_value = request.copy()
        run.return_value = "invoked"
        driver._navigate(step, "DISPLAY1", Event(), review)
        self.assertEqual(run.call_args.args[1]["identity"], "button.1")
        run.assert_called_once()

    def test_input_requires_user_literal_and_non_password_label(self):
        steps = local_steps("검색어 입력란에 가을 여행이라고 입력해 줘")
        self.assertEqual(steps, [Step(Kind.FILL, "검색어\n가을 여행")])
        for text in ("비밀번호\n가을 여행", "검색어\n다른 내용", "검색어\n가을\n여행"):
            with self.assertRaises(ProviderError):
                parse_steps({"steps": [dict(kind="fill_empty", value=text)]}, "가을 여행")

    def test_follow_up_append_without_creating_a_new_document(self):
        self.assertEqual(local_steps("거기에 내일 회의라고 적어 줘"), [Step(Kind.APPEND, "내일 회의")])
        self.assertEqual(local_steps("메모장 열고 안녕하세요라고 적어 줘"),
                         [Step(Kind.NOTE), Step(Kind.APPEND, "안녕하세요")])


    @patch("screenagent.desktop._run_uia")
    @patch("screenagent.desktop.target", return_value={"hwnd": 17, "owner": 23, "title": "바뀐 창"})
    def test_old_window_binding_stops_navigation(self, target, run):
        driver = WindowsDesktop()
        step = Step(Kind.SELECT, "문서", window=(17, 23, "이전 창"))
        with self.assertRaisesRegex(ProviderError, "바뀌었습니다"):
            driver._navigate(step, "DISPLAY1", Event(), None)
        run.assert_not_called()

    def test_ambiguous_input_prefix_does_not_turn_an_instruction_into_typing(self):
        from screenagent.flashpath import match_command

        self.assertIsNone(match_command("입력 상태를 확인해 줘"))
        self.assertEqual(match_command("입력: 안녕하세요").argument, "안녕하세요")
        self.assertEqual(match_command('입력 "안녕하세요"').argument, "안녕하세요")

    def test_voice_cancel_interrupts_a_blocked_process_pipe(self):
        from threading import Event, Thread
        from unittest.mock import Mock
        from screenagent.local_voice import _read_voice_process

        cancel = Event()
        writing, released = Event(), Event()
        proc = Mock()
        proc.poll.return_value = None
        proc.kill.side_effect = released.set

        def blocked(input):
            writing.set()
            if not released.wait(2):
                raise OSError("test pipe timeout")
            return b"", None

        def stop():
            if writing.wait(1):
                cancel.set()

        proc.communicate.side_effect = blocked
        stopper = Thread(target=stop, daemon=True)
        stopper.start()
        with self.assertRaisesRegex(ProviderError, "중단"):
            _read_voice_process(proc, b"test audio", cancel)
        stopper.join(1)
        proc.kill.assert_called_once()
        proc.communicate.assert_called_once_with(input=b"test audio")
