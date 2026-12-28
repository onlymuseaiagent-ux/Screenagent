import io
import struct
import wave
from unittest import TestCase

from screenagent.gemini import ProviderError
from screenagent.guide import ObservationRate, guidance_from_response, scene_changed
from screenagent.voice_gate import SpeechGate


class GuideTests(TestCase):
    def test_overlay_position_uses_normalized_coordinates_not_global_pixels(self):
        result = guidance_from_response({
            "found": True, "caption": " 저장을 누르세요. ", "box": [100, 200, 300, 400],
        })
        self.assertEqual(result.caption, "저장을 누르세요.")
        self.assertEqual(result.mark.rect(1500, 800), (300, 80, 300, 160))
        for box in ([100, 200, 100, 400], [100, 200, 300, 1400], [True, 200, 300, 400]):
            with self.assertRaises(ProviderError):
                guidance_from_response({"found": True, "caption": "위치", "box": box})
        self.assertIsNone(guidance_from_response({"found": False, "caption": "보이지 않습니다."}).mark)

    def test_display_scene_changes_ignore_small_differences(self):
        before = bytes(100)
        self.assertFalse(scene_changed(before, bytes([8] * 5) + bytes(95)))
        self.assertTrue(scene_changed(before, bytes([8] * 30) + bytes(70)))

    def test_background_frames_throttle_and_temporarily_speed_up(self):
        rate = ObservationRate()
        self.assertTrue(rate.due(0, b"a"))
        rate.sent(0, b"a")
        self.assertFalse(rate.due(1, b"b"))
        self.assertTrue(rate.due(2, b"b"))
        self.assertFalse(rate.due(29, b"a"))
        self.assertTrue(rate.due(30, b"a"))
        rate.sent(30, b"a")
        rate.finish_goal(30.5)
        self.assertTrue(rate.due(31, b"a"))
        rate.sent(40, b"a")
        self.assertFalse(rate.due(40.6, b"a"))
        rate.failure(41)
        self.assertFalse(rate.due(70, b"b"))
        self.assertTrue(rate.due(71, b"b"))


class VoiceGateTests(TestCase):
    def test_onset_stays_local_until_a_complete_phrase(self):
        gate = SpeechGate(16000, 1)
        quiet = bytes(640)
        voiced = struct.pack("<h", 1800) * 320
        self.assertEqual(gate.feed(quiet * 20), (False, None))
        started, clip = gate.feed(voiced * 3)
        self.assertTrue(started)
        self.assertIsNone(clip)
        self.assertEqual(gate.feed(voiced * 10), (False, None))
        started, clip = gate.feed(quiet * 33)
        self.assertFalse(started)
        with wave.open(io.BytesIO(clip.data), "rb") as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels()), (16000, 1))
            self.assertGreater(wav.getnframes(), 3200)

    def test_short_noise_does_not_submit_a_clip(self):
        gate = SpeechGate(16000, 1)
        voiced = struct.pack("<h", 1800) * 320
        self.assertEqual(gate.feed(voiced * 3 + bytes(640 * 33)), (True, None))
