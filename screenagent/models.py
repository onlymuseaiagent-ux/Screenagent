"""Screen and speech providers selected independently. Only fixed HTTPS origins are used."""

import json
import re
import uuid
from dataclasses import dataclass, field
from threading import Event
from typing import Protocol
from urllib.request import Request

from .gemini import DEFAULT_MODEL, Gemini, configured_model, media_part
from .providers import AudioClip, Transcript
from .transport import ProviderError, send

NAMES = {"gemini": "Gemini", "nvidia": "NVIDIA Build", "openai": "OpenAI", "claude": "Claude"}
ORIGINS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "openai": "https://api.openai.com/v1",
    "claude": "https://api.anthropic.com/v1",
}
DEFAULTS = {"gemini": DEFAULT_MODEL, "nvidia": "", "openai": "gpt-4o-mini", "claude": ""}
OPENAI_AUDIO = "gpt-4o-mini-transcribe"


class Vision(Protocol):
    def structured(self, instruction: str, *parts: dict, max_tokens: int = 2048) -> dict: ...


def check_key(provider: str, key: str) -> None:
    if provider not in NAMES or not re.fullmatch(r"[a-zA-Z0-9._-]{10,1024}", key):
        raise ProviderError("선택한 서비스의 API 키를 확인하세요.")


def check_model(provider: str, name: str) -> str:
    if name.lower().startswith(("sk-", "nvapi-", "aiza", "aq.")):
        raise ProviderError("모델 ID 입력란에 API 키를 입력하지 마세요.")
    if provider == "gemini":
        return configured_model(name)
    if provider not in NAMES or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)?", name, re.ASCII):
        raise ProviderError("선택한 서비스의 모델 ID를 확인하세요.")
    return name


def headers(provider: str, key: str) -> dict:
    check_key(provider, key)
    if provider == "gemini":
        return {"x-goog-api-key": key}
    if provider == "claude":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return {"Authorization": "Bearer " + key}


def list_models(provider: str, key: str, cancel: Event, opener=None) -> list[str]:
    request = Request(ORIGINS[provider] + "/models", headers=headers(provider, key))
    response = send(NAMES[provider], request, cancel, opener)
    rows = response.get("models" if provider == "gemini" else "data")
    if not isinstance(rows, list):
        raise ProviderError("모델 목록을 읽을 수 없습니다. 모델 ID를 직접 입력하세요.")
    result = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = row.get("name" if provider == "gemini" else "id")
        if isinstance(model, str):
            try:
                result.add(check_model(provider, model))
            except ProviderError:
                continue
    if not result:
        raise ProviderError("모델 목록이 비어 있습니다. 모델 ID를 직접 입력하세요.")
    return sorted(result)


@dataclass(frozen=True)
class ModelChoice:
    provider: str
    model: str
    key: str = field(repr=False)

    def __post_init__(self):
        check_key(self.provider, self.key)
        check_model(self.provider, self.model)

    def vision(self, cancel: Event | None = None) -> Vision:
        if self.provider == "gemini":
            return Gemini(self.key, self.model, cancel)
        return ChatVision(self, cancel)

    def transcribe(self, clip: AudioClip, cancel: Event, opener=None) -> Transcript:
        if self.provider == "gemini":
            return Gemini(self.key, self.model, cancel, opener).transcribe(clip)
        if self.provider != "openai" or clip.media_type != "audio/wav":
            raise ProviderError("선택한 서비스의 음성 형식을 확인하세요.")
        boundary = uuid.uuid4().hex
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{self.model}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
            'Content-Type: audio/wav\r\n\r\n'
        ).encode() + clip.data + f"\r\n--{boundary}--\r\n".encode()
        request = Request(ORIGINS["openai"] + "/audio/transcriptions", data=body, headers={
            **headers("openai", self.key), "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
        raw = send("OpenAI", request, cancel, opener).get("text")
        if not isinstance(raw, str):
            raise ProviderError("OpenAI 음성 인식 결과를 읽지 못했습니다.")
        cleaned = re.sub(r"(?i)(?<!\w)(?:음+|어+|uh+|um+)(?=[,，\s])[,，]?\s*", "", raw).strip()
        if cleaned and cleaned[-1].isalnum():
            cleaned += "."
        return Transcript(raw.strip(), cleaned or raw.strip())


class ChatVision:
    def __init__(self, choice: ModelChoice, cancel: Event | None = None, opener=None):
        self.choice = choice
        self.cancel = cancel
        self.opener = opener

    def structured(self, instruction: str, *parts: dict, max_tokens: int = 2048) -> dict:
        provider = self.choice.provider
        claude = provider == "claude"
        content = [{"type": "text", "text": instruction + "\nReturn only a valid JSON object."}]
        for part in parts:
            image = part["inlineData"]
            if image["mimeType"] not in ("image/jpeg", "image/png"):
                raise ProviderError("화면 모델에는 이미지만 전송할 수 있습니다.")
            if claude:
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": image["mimeType"], "data": image["data"],
                }})
            else:
                data_url = f"data:{image['mimeType']};base64,{image['data']}"
                content.append({"type": "image_url", "image_url": {"url": data_url}})
        body = {
            "model": self.choice.model,
            "messages": [{"role": "user", "content": content}],
            "max_completion_tokens" if provider == "openai" else "max_tokens": max_tokens,
        }
        path = "/messages" if claude else "/chat/completions"
        request = Request(ORIGINS[provider] + path, data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", **headers(provider, self.choice.key),
        })
        response = send(NAMES[provider], request, self.cancel, self.opener)
        try:
            if claude:
                if response["stop_reason"] != "end_turn":
                    raise ValueError
                text = "".join(p["text"] for p in response["content"] if p["type"] == "text")
            else:
                answer = response["choices"][0]
                if answer["finish_reason"] != "stop":
                    raise ValueError
                text = answer["message"]["content"]
            text = text.strip()
            if text.startswith('```json') and text.endswith('```'):
                text = text[7:-3]
            obj = json.loads(text)
            if not isinstance(obj, dict):
                raise ValueError
            return obj
        except (KeyError, TypeError, IndexError, ValueError, AttributeError):
            raise ProviderError(f"{NAMES[provider]}에서 완전한 JSON 응답을 받지 못했습니다.") from None


def check_image(choice: ModelChoice, png: bytes, expected: list[str], cancel: Event) -> None:
    result = choice.vision(cancel).structured(
        'Identify the three colored rectangles from left to right. Return {"colors":[...]} '
        'with three lowercase English names chosen from red, green, blue, yellow.',
        media_part(png, "image/png"),
    )
    if result.get("colors") != expected:
        raise ProviderError("시험 이미지의 색상 순서가 다릅니다. 이미지 지원 모델을 선택하세요.")
