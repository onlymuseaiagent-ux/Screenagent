import unittest
from dataclasses import replace
from unittest.mock import Mock

from screenagent.providers import Action, demo_providers
from screenagent.session import Mode, Phase, Session


class SessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.desktop = Mock()
        self.desktop.execute.return_value = "preview result"
        self.voice = Mock()
        self.session = Session(replace(demo_providers(), desktop=self.desktop, voice=self.voice))
        self.action = Action("preview", "sample screen", "sample goal")
        self.session.select(Mode.AGENT)

    def test_stopped_work_cannot_affect_new_command(self) -> None:
        first = self.session.start_agent("first")
        self.session.stop()
        second = self.session.start_agent("second")

        self.assertFalse(self.session.accept_plan(first, self.action))
        self.assertEqual(self.session.phase, Phase.WORKING)
        self.desktop.execute.assert_not_called()
        self.voice.speak.assert_not_called()
        self.assertTrue(self.session.accept_plan(second, self.action))
        self.assertFalse(self.session.accept_plan(second, self.action))
        self.desktop.execute.assert_called_once_with(self.action)
        self.voice.speak.assert_called_once_with("preview result")

    def test_pause_invalidates_response_and_resumes_same_goal(self) -> None:
        request = self.session.start_agent("the current goal")
        self.session.pause()

        self.assertFalse(self.session.accept_plan(request, self.action))
        self.assertEqual(self.session.phase, Phase.PAUSED)
        resumed = self.session.resume()
        self.assertEqual(resumed.goal, request.goal)
        self.assertNotEqual(resumed.revision, request.revision)
        self.assertTrue(self.session.accept_plan(resumed, self.action))

    def test_dictation_hotkey_stops_agent_and_never_executes_action(self) -> None:
        request = self.session.start_agent("the current goal")
        self.session.toggle_dictation()
        self.assertEqual(self.session.mode, Mode.DICTATION)
        self.assertEqual(self.session.phase, Phase.RECORDING)

        self.assertFalse(self.session.accept_plan(request, self.action))
        self.assertIsNone(self.session.start_agent("a later goal"))
        self.session.toggle_dictation()
        self.assertIn("정리 결과", self.session.feedback)
        self.assertEqual(self.session.phase, Phase.IDLE)
        self.desktop.execute.assert_not_called()
        self.voice.speak.assert_not_called()

    def test_demo_does_not_dispatch_a_real_action(self) -> None:
        request = self.session.start_agent("an example")
        self.assertFalse(self.session.accept_plan(request, Action("click", "button", "")))
        self.desktop.execute.assert_not_called()
        self.voice.speak.assert_not_called()

    def test_switching_away_from_dictation_discards_pending_sample(self) -> None:
        self.session.toggle_dictation()
        self.session.select(Mode.AGENT)
        self.assertEqual(self.session.phase, Phase.IDLE)
        self.assertEqual(self.session.feedback, "")
        self.session.toggle_dictation()
        self.assertEqual(self.session.phase, Phase.RECORDING)


if __name__ == "__main__":
    unittest.main()
