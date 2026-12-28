"""Logged-in providers. API-key requests never enter this module."""

from dataclasses import dataclass
import json
import re
from urllib.request import Request

from .gemini import Gemini, configured_model
from .login import Accounts, RESOURCE, SERVICES
from .transport import LimitError, ProviderError, send


def _stream(response, cancel):
    parts, size = [], 0
    while True:
        if cancel.is_set():
            raise ProviderError("ChatGPT 응답 대기를 중단했습니다.")
        line = response.readline(1_000_001)
        size += len(line)
        if not line or size > 4_000_000 or len(line) > 1_000_000:
            break
        if not line.startswith(b"data:"):
            continue
        try:
            event = json.loads(line[5:])
            kind = event["type"]
            if kind == "response.output_text.delta":
                parts.append(event["delta"])
            elif kind == "response.completed":
                if event.get("response", {}).get("status", "completed") != "completed":
                    break
                content = "".join(parts).strip()
                if content.startswith("```json") and content.endswith("```"):
                    content = content[7:-3]
                obj = json.loads(content)
                if isinstance(obj, dict):
                    return obj
                break
            elif kind in ("response.failed", "response.incomplete", "error"):
                code = (event.get("response", {}).get("error") or {}).get("code", event.get("code"))
                if code in ("subscription_sharing_usage_limit_exceeded",
                            "subscription_sharing_usage_unavailable", "rate_limit_exceeded"):
                    raise LimitError("ChatGPT 사용 한도 또는 플랜 권한을 확인하세요.")
                break
        except (KeyError, AttributeError, TypeError, ValueError):
            break
    raise ProviderError("ChatGPT에서 완료된 JSON 응답을 받지 못했습니다.")


def _valid_slug(name):
    return isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", name)


def catalog(accounts, pid, cancel):
    access, _ = accounts.access("chatgpt", pid, cancel)
    request = Request(RESOURCE + "/models", headers={"Authorization": "Bearer " + access})
    result = send("ChatGPT", request, cancel)
    models = [(str(row.get("display_name") or row["slug"]), row["slug"])
              for row in result.get("models", []) if isinstance(row, dict)
              and row.get("visibility") == "list" and _valid_slug(row.get("slug"))]
    if not models:
        raise ProviderError("이 ChatGPT 계정에서 사용할 수 있는 모델이 없습니다.")
    return models


@dataclass(frozen=True)
class LoginChoice:
    provider: str
    model: str
    pid: str
    accounts: Accounts

    def __post_init__(self):
        if not self.pid or self.provider not in SERVICES:
            raise ProviderError("계정 연결에서 로그인한 계정을 선택하세요.")
        if self.provider == "vertex":
            configured_model(self.model)
        elif not _valid_slug(self.model):
            raise ProviderError("ChatGPT 계정의 모델을 선택하세요.")

    def vision(self, cancel):
        if self.provider == "vertex":
            return Vertex(self, cancel)
        return Responses(self, cancel)

    def transcribe(self, clip, cancel):
        if self.provider != "vertex":
            raise ProviderError("ChatGPT 로그인은 받아쓰기를 지원하지 않습니다.")
        return self.vision(cancel).transcribe(clip)


class Responses:
    def __init__(self, choice, cancel):
        self.choice = choice
        self.cancel = cancel

    def structured(self, instruction, *parts, max_tokens=2048):
        content = [{"type": "input_text", "text": instruction + "\nReturn only a JSON object."}]
        for part in parts:
            image = part["inlineData"]
            if image["mimeType"] not in ("image/jpeg", "image/png"):
                raise ProviderError("ChatGPT에는 화면 이미지만 전송할 수 있습니다.")
            content.append({"type": "input_image",
                            "image_url": f"data:{image['mimeType']};base64,{image['data']}"})
        access, _ = self.choice.accounts.access("chatgpt", self.choice.pid, self.cancel)
        body = dict(model=self.choice.model, input=[dict(role="user", content=content)],
                    stream=True, store=False)
        req = Request(RESOURCE + "/responses", data=json.dumps(body).encode(),
                      headers={"Authorization": "Bearer " + access, "Content-Type": "application/json",
                               "Accept": "text/event-stream"})
        return send("ChatGPT", req, self.cancel, reader=_stream)


class Vertex(Gemini):
    def __init__(self, choice, cancel):
        self.choice = choice
        self._cancel = cancel
        self._model = configured_model(choice.model)

    def _generate(self, body):
        access, project = self.choice.accounts.access("vertex", self.choice.pid, self._cancel)
        url = (f"https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/"
               f"publishers/google/models/{self._model}:generateContent")
        req = Request(url, data=body, headers={"Authorization": "Bearer " + access,
                                              "Content-Type": "application/json"})
        return send("Google Cloud", req, self._cancel)
