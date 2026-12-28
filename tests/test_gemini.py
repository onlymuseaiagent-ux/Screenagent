import io
import json
from threading import Event
from unittest import TestCase
from unittest.mock import Mock

from screenagent.gemini import Gemini, ProviderError
from screenagent.providers import AudioClip


class GeminiTests(TestCase):
    def test_transcript_keeps_original_and_uses_header_for_key(self):
        payload = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"thought": True, "text": "ignore"},
            {"text": json.dumps({"raw": "음 10개 아니야", "cleaned": "10개 아니야."})},
        ]}}]}
        opener = Mock(return_value=io.BytesIO(json.dumps(payload).encode()))
        provider = Gemini("test_key_fixture", "models/gemini-flash-latest", open_request=opener)
        result = provider.transcribe(AudioClip(b"fixture audio", "audio/wav"))
        self.assertEqual((result.raw, result.cleaned), ("음 10개 아니야", "10개 아니야."))
        request = opener.call_args.args[0]
        self.assertTrue(request.full_url.startswith("https://generativelanguage.googleapis.com/"))
        self.assertNotIn("test_key_fixture", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "test_key_fixture")
        self.assertEqual(
            json.loads(request.data)["contents"][0]["parts"][1]["inlineData"]["mimeType"], "audio/wav"
        )

    def test_cancelled_request_never_sends_audio(self):
        flag = Event()
        flag.set()
        opener = Mock()
        provider = Gemini("test_key_fixture", "gemini-flash-latest", flag, opener)
        with self.assertRaisesRegex(ProviderError, "취소"):
            provider.transcribe(AudioClip(b"fixture", "audio/wav"))
        opener.assert_not_called()

    def test_incomplete_reply_does_not_become_a_transcript(self):
        reply = io.BytesIO(b'{"candidates":[{"finishReason":"MAX_TOKENS"}]}')
        provider = Gemini("test_key_fixture", "gemini-flash-latest", open_request=lambda *a, **kw: reply)
        with self.assertRaises(ProviderError):
            provider.transcribe(AudioClip(b"fixture", "audio/wav"))
