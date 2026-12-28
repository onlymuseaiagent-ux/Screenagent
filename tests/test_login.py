import base64
from contextlib import contextmanager
from io import BytesIO
import json
from threading import Event
from time import time
from unittest import TestCase
from unittest.mock import Mock, patch

from screenagent.cloud_models import LoginChoice, _stream, catalog
from screenagent.login import Accounts, DYNAMIC, PLAN, callback, identity
from screenagent.transport import LimitError, ProviderError


class Memory:
    def __init__(self):
        self.db = {"host": "local", "profiles": {}}

    @contextmanager
    def edit(self):
        yield self.db


def encode(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


class LoginTests(TestCase):
    def test_callback_is_bound_to_request_and_registration(self):
        self.assertIsNone(callback("state=x&code=y", "expected", DYNAMIC))
        for query in ("error=access_denied", "code=x", "code=x&client_id=other", "code=x&code=y"):
            with self.assertRaises(ProviderError):
                callback("state=s&" + query, "s", DYNAMIC if query == "code=x" else "client")
        self.assertEqual(callback("state=s&code=c&client_id=issued", "s", DYNAMIC), ("c", "issued"))
        self.assertEqual(callback("state=s&code=c", "s", "issued"), ("c", "issued"))

    @patch("screenagent.login.send")
    @patch("screenagent.login.verify_signature")
    def test_invalid_oidc_claims_and_bad_signatures_are_rejected(self, verify, send):
        send.return_value = {"keys": [dict(kid="k", kty="RSA", n="AQAB", e="AQAB")]}
        header = encode(dict(alg="RS256", kid="k"))
        info = dict(exp=int(time()) + 100, iss="https://auth.openai.com", aud="client", nonce="abc", sub="user")

        def check(**overrides):
            token = ".".join((header, encode({**info, **overrides}), "AQAB"))
            return identity("chatgpt", token, "client", "abc", Event())

        self.assertEqual(check()[0], "user")
        for bad in (dict(exp=1), dict(iss="other"), dict(nonce="x"), dict(aud="other")):
            with self.assertRaises(ProviderError):
                check(**bad)
        verify.return_value = False
        with self.assertRaises(ProviderError):
            check()

    @patch("screenagent.login.authorize", return_value=("issued", "nonce", {}))
    @patch("screenagent.login.identity", return_value=("subject", "name"))
    @patch("screenagent.login.send")
    def test_scopes_refresh_and_logout(self, send, verify, authorize):
        store = Memory()
        accounts = Accounts(store)
        reply = dict(access_token="one", refresh_token="r1", id_token="identity",
                     expires_in=1, scope="openid", token_type="Bearer")
        send.return_value = reply
        with self.assertRaises(ProviderError):
            accounts.login("chatgpt", "", {}, Event())
        self.assertFalse(store.db["profiles"])
        reply.update(scope=PLAN)
        pid = accounts.login("chatgpt", "", {}, Event())
        send.return_value = dict(access_token="two", refresh_token="r2", expires_in=3600, token_type="Bearer")
        self.assertEqual(accounts.access("chatgpt", pid, Event())[0], "two")
        self.assertEqual(accounts.access("chatgpt", pid, Event())[0], "two")
        self.assertEqual(send.call_count, 3)
        self.assertIn(b"client_id=issued", send.call_args.args[1].data)
        with self.assertRaises(ProviderError):
            accounts.access("vertex", pid, Event())
        self.assertTrue(accounts.logout(pid, Event()))
        self.assertIn(b"token=r2", send.call_args.args[1].data)
        self.assertFalse(accounts.profiles("chatgpt")[0][2])

    def test_stream_requires_completion_and_obeys_usage_and_cancel(self):
        chunk = b'data: {"type":"response.output_text.delta","delta":"{}"}\n'
        end = b'data: {"type":"response.completed"}\n'
        self.assertEqual(_stream(BytesIO(chunk + end), Event()), {})
        with self.assertRaises(ProviderError):
            _stream(BytesIO(chunk), Event())
        with self.assertRaises(LimitError):
            _stream(BytesIO(chunk + b'data: {"type":"error","code":"rate_limit_exceeded"}\n'), Event())
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(ProviderError):
            _stream(BytesIO(chunk + end), cancelled)

    @patch("screenagent.cloud_models.send")
    def test_catalog_and_plan_request_use_selected_account(self, send):
        accounts = Mock()
        accounts.access.return_value = ("fixture", None)
        send.return_value = {"models": [dict(slug="model", visibility="list", display_name="Display"),
                                       dict(slug="hidden", visibility="hide")]}
        self.assertEqual(catalog(accounts, "profile", Event()), [("Display", "model")])
        choice = LoginChoice("chatgpt", "model", "profile", accounts)
        choice.vision(Event()).structured("describe")
        request = send.call_args.args[1]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
        body = json.loads(request.data)
        self.assertTrue(body["stream"])
        self.assertFalse(body["store"])
        self.assertNotIn("max_output_tokens", body)
        with self.assertRaises(ProviderError):
            choice.transcribe(None, Event())
