import io
import json
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from screenagent.models import ChatVision, ModelChoice, check_image, list_models, media_part
from screenagent.providers import AudioClip
from screenagent.transport import ProviderError


def response(obj):
    return io.BytesIO(json.dumps(obj).encode())


class ProviderTests(TestCase):
    def test_each_adapter_routes_image_and_key_to_its_own_service(self):
        for name, domain in (("openai", "api.openai.com"), ("nvidia", "integrate.api.nvidia.com"),
                             ("claude", "api.anthropic.com")):
            with self.subTest(name):
                key = name + "_key_fixture"
                choice = ModelChoice(name, "test/vision" if name == "nvidia" else "model", key)
                self.assertNotIn(key, repr(choice))
                text = '{"summary":"설정"}'
                reply = ({"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
                         if name == "claude" else {"choices": [
                             {"finish_reason": "stop", "message": {"content": text}}
                         ]})
                opener = Mock(return_value=response(reply))
                client = ChatVision(choice, opener=opener)
                self.assertEqual(client.structured("test", media_part(b"fixture", "image/jpeg")),
                                 {"summary": "설정"})
                request = opener.call_args.args[0]
                self.assertEqual(request.host, domain)
                self.assertNotIn(key, request.full_url)
                self.assertNotIn(key.encode(), request.data)
                body = json.loads(request.data)
                image = body["messages"][0]["content"][1]
                if name == "claude":
                    self.assertEqual(request.get_header("X-api-key"), key)
                    self.assertEqual(image["source"]["media_type"], "image/jpeg")
                else:
                    self.assertEqual(request.get_header("Authorization"), "Bearer " + key)
                    self.assertTrue(image["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_catalog_filters_invalid_ids_and_does_not_change_origin(self):
        opener = Mock(return_value=response({"data": [
            {"id": "acme/vision-1"}, {"id": "https://bad.invalid/test"}, {"id": "acme/vision-1"},
        ]}))
        models = list_models("nvidia", "test_key_fixture", Event(), opener)
        self.assertEqual(models, ["acme/vision-1"])
        self.assertEqual(opener.call_args.args[0].full_url, "https://integrate.api.nvidia.com/v1/models")

    def test_bad_response_and_cancelled_call_never_produce_a_plan(self):
        choice = ModelChoice("openai", "test-model", "test_key_fixture")
        opener = Mock(return_value=response({"choices": [{"finish_reason": "length",
                                                          "message": {"content": "{}"}}]}))
        with self.assertRaises(ProviderError):
            ChatVision(choice, opener=opener).structured("test")
        cancel = Event()
        cancel.set()
        with self.assertRaises(ProviderError):
            ChatVision(choice, cancel, opener).structured("test")
        self.assertEqual(opener.call_count, 1)

    def test_failed_auth_does_not_echo_response_or_key(self):
        opener = Mock(side_effect=HTTPError("url", 401, "test_key_fixture", {}, None))
        with self.assertRaises(ProviderError) as raised:
            list_models("claude", "test_key_fixture", Event(), opener)
        self.assertNotIn("test_key_fixture", str(raised.exception))

    def test_probe_requires_correct_colors(self):
        choice = ModelChoice("nvidia", "test/vision", "test_key_fixture")
        with patch.object(ChatVision, "structured", return_value={"colors": ["red", "blue", "green"]}):
            with self.assertRaises(ProviderError):
                check_image(choice, b"test", ["green", "blue", "red"], Event())

    def test_openai_audio_is_a_separate_multipart_request(self):
        choice = ModelChoice("openai", "whisper-1", "test_key_fixture")
        opener = Mock(return_value=response({"text": "음 Hello 123"}))
        result = choice.transcribe(AudioClip(b"sample-wave", "audio/wav"), Event(), opener)
        self.assertEqual((result.raw, result.cleaned), ("음 Hello 123", "Hello 123."))
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/audio/transcriptions")
        self.assertIn(b"sample-wave", request.data)
        self.assertIn(b"whisper-1", request.data)
        self.assertNotIn(b"test_key_fixture", request.data)
