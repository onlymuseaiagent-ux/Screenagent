"""Bounded provider requests. Never put credentials in logs, URLs or error messages."""

import json
from threading import Event, Lock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ProviderError(RuntimeError):
    pass


class LimitError(ProviderError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


class Usage:
    def __init__(self):
        self._lock = Lock()
        self._counts = {}

    def record(self, service: str, size: int):
        with self._lock:
            calls, total = self._counts.get(service, (0, 0))
            self._counts[service] = calls + 1, total + size

    def snapshot(self):
        with self._lock:
            return self._counts.copy()


usage = Usage()


def send(service: str, request: Request, cancel: Event | None = None, opener=None, *, reader=None, empty=False) -> dict:
    open_request = opener or build_opener(_NoRedirect()).open
    if cancel is not None and cancel.is_set():
        raise ProviderError("전송이 취소되었습니다.")
    limit = 2_000_000
    usage.record(service, len(request.data or b""))
    try:
        with open_request(request, timeout=25) as response:
            if reader:
                return reader(response, cancel)
            body = response.read(limit + 1)
            if empty and not body and response.status == 200:
                return {}
    except HTTPError as error:
        hint = {
            400: "모델의 입력 형식과 키를 확인하세요.",
            401: "API 키를 확인하세요.",
            403: "이 키의 사용 권한을 확인하세요.",
            404: "계정에서 사용할 수 있는 모델 ID로 바꾸세요.",
            413: "전송할 데이터가 너무 큽니다.",
            429: "요청 한도에 도달했습니다. 잠시 뒤 다시 시도하세요.",
        }.get(error.code, "잠시 뒤 다시 시도하세요.")
        if error.code == 429:
            raise LimitError(f"{service} 요청 한도에 도달했습니다. 설정에서 계정이나 모델을 바꾸세요.") from None
        if service in ("ChatGPT", "Google Cloud") and error.code in (400, 401, 403):
            hint = "로그인 상태, 사용 권한과 모델을 확인하세요."
        raise ProviderError(f"{service} 요청 실패 ({error.code}) · {hint}") from None
    except (URLError, OSError):
        raise ProviderError(f"{service} 연결 실패 · 네트워크를 확인하세요.") from None
    try:
        if len(body) <= limit:
            payload = json.loads(body)
            if isinstance(payload, dict):
                return payload
    except ValueError:
        pass
    raise ProviderError(f"{service} 응답 형식이나 크기를 확인하세요.")
