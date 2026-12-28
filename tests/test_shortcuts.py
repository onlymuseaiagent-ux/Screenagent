import unittest

from screenagent.shortcuts import KEYS, Modifier, Shortcut, TapTracker, ensure_distinct


class ShortcutTests(unittest.TestCase):
    def test_double_tap_requires_two_separate_taps_within_window(self) -> None:
        tracker = TapTracker({100: Shortcut("Space", taps=2)})
        key = KEYS["Space"]

        self.assertIsNone(tracker.key_event(key, True, 0.0))
        self.assertIsNone(tracker.key_event(key, True, 0.01))
        self.assertIsNone(tracker.key_event(key, False, 0.05))
        self.assertIsNone(tracker.key_event(key, True, 0.15))
        self.assertEqual(tracker.key_event(key, False, 0.20), 100)
        self.assertIsNone(tracker.key_event(key, True, 1.0))
        self.assertIsNone(tracker.key_event(key, False, 1.1))
        self.assertIsNone(tracker.key_event(key, True, 1.6))
        self.assertIsNone(tracker.key_event(key, False, 1.7))

    def test_typing_between_space_taps_cancels_pending_tap(self) -> None:
        tracker = TapTracker({100: Shortcut("Space", taps=2)})
        space = KEYS["Space"]
        tracker.key_event(space, True, 0.0)
        tracker.key_event(space, False, 0.05)
        tracker.key_event(ord("A"), True, 0.1)
        tracker.key_event(ord("A"), False, 0.13)
        tracker.key_event(space, True, 0.15)
        self.assertIsNone(tracker.key_event(space, False, 0.2))

    def test_modifier_triggers_only_when_used_alone(self) -> None:
        tracker = TapTracker({101: Shortcut("Ctrl"), 102: Shortcut("Shift")})
        left_ctrl, right_shift = 0xA2, 0xA1
        tracker.key_event(left_ctrl, True, 0.0)
        tracker.key_event(ord("A"), True, 0.05)
        tracker.key_event(ord("A"), False, 0.08)
        self.assertIsNone(tracker.key_event(left_ctrl, False, 0.1))

        tracker.key_event(left_ctrl, True, 0.2)
        self.assertEqual(tracker.key_event(left_ctrl, False, 0.3), 101)
        tracker.key_event(right_shift, True, 0.4)
        self.assertEqual(tracker.key_event(right_shift, False, 0.5), 102)

    def test_binding_rules(self) -> None:
        with self.assertRaises(ValueError):
            ensure_distinct(Shortcut("Caps Lock"), Shortcut("Caps Lock", taps=2))
        with self.assertRaises(ValueError):
            Shortcut("F12", Modifier.CTRL)
        with self.assertRaises(ValueError):
            Shortcut("A")
        self.assertEqual(Shortcut("Space", Modifier.CTRL).label, "Ctrl+Space")


class HoldShortcutTests(unittest.TestCase):
    def test_hold_ends_when_the_required_modifier_is_released(self):
        from screenagent.shortcuts import HoldTracker

        tracker = HoldTracker(Shortcut("Space", Modifier.CTRL))
        self.assertIsNone(tracker.key_event(0xA2, True))
        self.assertTrue(tracker.key_event(KEYS["Space"], True))
        self.assertIsNone(tracker.key_event(KEYS["Space"], True))
        self.assertFalse(tracker.key_event(0xA2, False))
        self.assertIsNone(tracker.key_event(KEYS["Space"], False))

    def test_using_a_solo_modifier_in_a_chord_cancels_the_hold(self):
        from screenagent.shortcuts import HoldTracker

        tracker = HoldTracker(Shortcut("Ctrl"))
        self.assertTrue(tracker.key_event(0xA2, True))
        self.assertFalse(tracker.key_event(ord("C"), True))
        self.assertIsNone(tracker.key_event(0xA2, False))


if __name__ == "__main__":
    unittest.main()
