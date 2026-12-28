"""Model-proposed mouse and keyboard actions anchored to one screenshot."""

from dataclasses import dataclass
import re

from .transport import ProviderError

DIRECT = {"mouse_click", "mouse_scroll", "keyboard_key", "keyboard_text"}
KEYS = {"tab": 0x09, "escape": 0x1B, "page_up": 0x21, "page_down": 0x22,
        "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27,
        "down": 0x28, "enter": 0x0D, "backspace": 0x08, "delete": 0x2E}
RISK = re.compile(r"삭제|휴지통|지우기|제거|결제|구매|송금|발송|보내|전송|제출|공유|"
                  r"승인|허용|인증|암호|비밀번호|로그인|저장|계정|서명|계약|"
                  r"\b(delete|remove|erase|trash|pay|purchase|buy|send|submit|share|approve|"
                  r"allow|password|pin|secret|token|login|sign in|save|account)\b", re.I)
SENSITIVE_FIELD = re.compile(r"암호|비밀번호|인증번호|주민등록|카드번호|보안\s*코드|"
                             r"\b(password|pin|otp|secret|token|cvv|verification code|credit card)\b", re.I)
UNSUPPORTED_TARGET = re.compile(r"개발자\s*도구|명령\s*프롬프트|터미널|\b(devtools|powershell|"
                                r"command prompt|terminal|console|debugger)\b", re.I)


@dataclass(frozen=True)
class DirectAction:
    x: int
    y: int
    target: str
    role: str
    effect: str
    expected: str
    argument: str
    ticks: int = 1

    def needs_approval(self, kind):
        if self.effect != "ordinary" or RISK.search(self.target) or RISK.search(self.expected):
            return True
        if kind == "mouse_click":
            if self.argument == "double":
                return True
            if self.argument == "right":
                return False
            return self.role not in ("tab", "menu", "list", "scrollbar", "field") and not ordinary_button(self.target)
        if kind == "keyboard_key":
            return self.argument in ("enter", "backspace", "delete")
        return kind == "keyboard_text" and self.role != "field"


def ordinary_button(label):
    return not RISK.search(label) and bool(re.fullmatch(
        r"뒤로|앞으로|다음 페이지|이전 페이지|확대|축소|접기|펼치기|설정|도움말|상세 보기|미리 보기|"
        r"back|forward|next page|previous page|zoom in|zoom out|collapse|expand|settings|help|details|preview",
        label.strip(), re.I))


def ordinary_field(label, value):
    return not RISK.search(value) and bool(re.fullmatch(
        r"검색|검색어|찾기|필터|search|search query|find|filter", label.strip(), re.I))


def parse_direct(kind, value, goal):
    fields = {"x", "y", "target", "role", "effect", "expected", "argument"}
    if not isinstance(value, dict) or value.keys() != fields:
        raise ProviderError("화면 직접 조작의 대상과 예상 결과를 확인할 수 없습니다.")
    for axis in ("x", "y"):
        if type(value[axis]) is not int or not 0 <= value[axis] < 1000:
            raise ProviderError("대상 좌표가 캡처한 화면을 벗어났습니다.")
    for name in ("target", "expected"):
        text = value[name]
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 200 or not text.isprintable():
            raise ProviderError("대상 이름과 예상 화면 변화를 확인하세요.")
    if (value["role"] not in ("tab", "menu", "list", "scrollbar", "field", "button", "other")
            or value["effect"] not in ("ordinary", "delete", "send", "pay", "disclose", "unknown")):
        raise ProviderError("동작의 효과를 확인할 수 없습니다.")
    argument = value["argument"]
    if not isinstance(argument, str):
        raise ProviderError("마우스 또는 키보드 입력의 형식이 올바르지 않습니다.")
    if UNSUPPORTED_TARGET.search(value["target"]):
        raise ProviderError("이 창에는 직접 입력할 수 없습니다.")
    if kind == "keyboard_text":
        if (not 1 <= len(argument) <= 240 or not argument.isprintable() or argument not in goal
                or SENSITIVE_FIELD.search(value["target"])):
            raise ProviderError("일반 입력란에 사용자 요청에 포함된 한 줄만 직접 입력할 수 있습니다.")
    elif ((kind == "keyboard_key" and argument not in KEYS)
          or (kind == "mouse_click" and argument not in ("left", "double", "right"))
          or (kind == "mouse_scroll" and argument not in ("up", "down"))):
        raise ProviderError("지원하는 입력으로 대상 위치를 다시 요청하세요.")
    return DirectAction(**value)
