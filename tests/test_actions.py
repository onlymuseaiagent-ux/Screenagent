from decimal import Decimal
from threading import Event
from unittest import TestCase
from unittest.mock import Mock

from screenagent.actions import Kind, Step, Takeover, calculation, control_word, parse_steps
from screenagent.desktop import Note, WindowsDesktop, matches_result
from screenagent.gemini import ProviderError


class ActionTests(TestCase):
    def test_invalid_later_step_rejects_the_whole_plan(self):
        for invalid in [
            {"kind": "click", "value": "Send"},
            {"kind": "append", "value": "text", "target": "different app"},
            {"kind": "edge", "value": "https://example.org"},
            {"kind": "edge", "value": "file:///C:/test"},
            {"kind": "calculate", "value": "1/0"},
            {"kind": "undo", "value": ""},
        ]:
            with self.subTest(step=invalid), self.assertRaises(ProviderError):
                parse_steps({"steps": [{"kind": "new_note", "value": ""}, invalid]}, "메모장 열기")

    def test_explicit_address_still_needs_review(self):
        url = "https://example.org/help"
        step, = parse_steps({"steps": [{"kind": "edge", "value": url}]}, f"열어줘 {url}")
        self.assertEqual(WindowsDesktop().review(step).content, url)

    def test_edge_requires_the_complete_address_supplied_by_the_user(self):
        for goal in ("https://example.org.other.com", "https://example.org/full",
                     "https://example.org?query=1"):
            with self.subTest(goal=goal), self.assertRaises(ProviderError):
                parse_steps({"steps": [{"kind": "edge", "value": "https://example.org"}]}, goal)
        plan = parse_steps({"steps": [{"kind": "edge", "value": "https://example.org/"}]},
                           "Edge로 https://example.org/ 열어줘")
        self.assertEqual(plan[0].kind, Kind.EDGE)

    def test_verifies_calculator_display_and_control_words(self):
        *_, expected = calculation("124 * 10")
        self.assertTrue(matches_result("표시 값 1,240", expected))
        self.assertTrue(matches_result("Display is −2", Decimal("-2")))
        self.assertFalse(matches_result("표시 값 0", expected))
        self.assertEqual(control_word("하지 마!"), "stop")
        self.assertEqual(control_word("일시 정지해."), "pause")
        self.assertEqual(control_word("메모장에 멈춰 라고 적어줘"), "")

    def test_takeover_uses_first_event_then_quiet_period(self):
        gate = Takeover(10)
        self.assertEqual(gate.update(11, 1), "")
        self.assertEqual(gate.update(12, 2.99), "")
        self.assertEqual(gate.update(13, 3), "pause")
        self.assertEqual(gate.update(14, 3.7), "")
        self.assertEqual(gate.update(14, 4.6), "")
        self.assertEqual(gate.update(14, 4.8), "resume")

    def test_changed_document_blocks_undo_before_any_write(self):
        device = WindowsDesktop()
        device.note = Note(101, 102, 103, "old text\nnew text", "old text")
        undo = Step(Kind.UNDO)
        self.assertEqual(device.review(undo).content, "\nnew text")
        device._read_note = Mock(return_value="another edit")
        device._editor = Mock()
        with self.assertRaises(ProviderError):
            device._edit_note(undo, "display", Event())
        device._editor._send.assert_not_called()

    def test_append_and_undo_confirm_the_text_and_the_exact_range(self):
        import ctypes as C
        from ctypes import wintypes as W

        device = WindowsDesktop()
        device.note = Note(101, 102, 103, "")
        device._class = lambda handle: "edit"
        document = ""
        selection = (0, 0)

        def send(field, message, first=0, second=0):
            nonlocal document, selection
            self.assertEqual(field, 102)
            if message == 0x00B1:
                selection = (first, second)
            elif message == 0x00B0:
                W.DWORD.from_address(first).value = selection[0]
                W.DWORD.from_address(second).value = selection[1]
            elif message == 0x00C2:
                data = document.encode("utf-16-le")
                insert = C.wstring_at(second).encode("utf-16-le")
                document = (data[:2 * selection[0]] + insert + data[2 * selection[1]:]).decode("utf-16-le")
            return 0

        device._read_note = lambda *_: document.replace("\r\n", "\n")
        device._editor._send = send
        device._edit_note(Step(Kind.APPEND, "메모 ✨\n🎨"), "display", Event())
        device._edit_note(Step(Kind.APPEND, "\n추가"), "display", Event())
        self.assertEqual(document, "메모 ✨\r\n🎨\r\n추가")
        device._edit_note(Step(Kind.UNDO), "display", Event())
        self.assertEqual(document, "메모 ✨\r\n🎨")
        with self.assertRaises(ProviderError):
            device.review(Step(Kind.UNDO))

    def test_dictation_never_replaces_existing_selection(self):
        from screenagent.windows_data import EditTarget, FocusedEditor
        editor = FocusedEditor()
        target = EditTarget(1, 2, 3, 4, (10, 18))
        editor.current = Mock(return_value=target)
        editor._send = Mock()
        self.assertFalse(editor.insert(target, "new"))
        editor._send.assert_not_called()
