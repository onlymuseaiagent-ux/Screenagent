"""Local command aliases. Data files select built-in operations and never supply code."""

from dataclasses import dataclass
import json
from pathlib import Path
import re

from .transport import ProviderError

DEFAULT = Path(__file__).parent / "data" / "flashpath.json"
LIMIT = 65_536


@dataclass(frozen=True)
class FlashCommand:
    kind: str
    argument: str
    label: str
    ticks: int = 1


def _normalized(phrase: str) -> str:
    return " ".join(phrase.strip().rstrip(".!?。！？").split()).casefold()


def _one_line(text, limit):
    return isinstance(text, str) and 0 < len(text.strip()) <= limit and text.isprintable()


def _rows(path: Path):
    try:
        with path.open("rb") as file:
            raw = file.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError
        document = json.loads(raw.decode("utf-8-sig"))
        if (not isinstance(document, dict) or set(document) != {"version", "commands"}
                or type(document["version"]) is not int or document["version"] != 1
                or not isinstance(document["commands"], list) or len(document["commands"]) > 100):
            raise ValueError
        return document["commands"]
    except (OSError, ValueError):
        raise ProviderError("FlashPath 명령 파일을 열 수 없거나 버전이 올바르지 않습니다.") from None


def load_commands(extension=""):
    commands = {}
    rows = _rows(DEFAULT)
    bundled_count = len(rows)
    if extension:
        rows += _rows(Path(extension))
    bundled = {}
    extension_phrases = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ProviderError("FlashPath 명령 항목을 확인하세요.")
        aliases = row.get("phrases")
        if not isinstance(aliases, list) or not 1 <= len(aliases) <= 20:
            raise ProviderError("각 FlashPath 명령에 표현을 1~20개 등록하세요.")
        action = row.get("action")
        if (action == "scroll" and set(row) == {"action", "phrases", "direction", "ticks"}
                and row["direction"] in ("up", "down")
                and type(row["ticks"]) is int and 1 <= row["ticks"] <= 5):
            label = "위로 스크롤" if row["direction"] == "up" else "아래로 스크롤"
            command = FlashCommand("mouse_scroll", row["direction"], label, row["ticks"])
        elif (action == "click" and set(row) == {"action", "phrases", "button"}
              and row["button"] in ("left", "right", "double")):
            label = {"left": "좌클릭", "right": "우클릭", "double": "더블 클릭"}[row["button"]]
            command = FlashCommand("mouse_click", row["button"], label)
        elif action == "type" and set(row) == {"action", "phrases", "source"} and row["source"] == "spoken":
            command = FlashCommand("keyboard_text", "", "한 줄 입력")
        elif action == "type" and set(row) == {"action", "phrases", "text"} and _one_line(row["text"], 240):
            command = FlashCommand("keyboard_text", row["text"], "저장한 한 줄 입력")
        else:
            raise ProviderError("지원하는 FlashPath 동작은 스크롤, 클릭, 한 줄 입력입니다.")
        for alias in aliases:
            if not _one_line(alias, 60):
                raise ProviderError("FlashPath 명령 표현은 60자 이내의 한 줄이어야 합니다.")
            phrase = _normalized(alias)
            if index >= bundled_count:
                if phrase in extension_phrases:
                    raise ProviderError(f"추가 JSON에 중복된 FlashPath 표현입니다 · {alias}")
                extension_phrases.add(phrase)
                if phrase in bundled and bundled[phrase] == command:
                    continue
            if not phrase or phrase in commands:
                raise ProviderError(f"이미 있거나 비어 있는 FlashPath 명령 표현입니다 · {alias}")
            commands[phrase] = command
            if index < bundled_count:
                bundled[phrase] = command
    return commands


def _spoken(command, literal):
    literal = literal.strip()
    if literal[:1] in ('"', "“", "'", "‘"):
        closing = {'"': '"', "“": "”", "'": "'", "‘": "’"}[literal[0]]
        end = literal.rfind(closing)
        if end > 0 and not literal[end + 1:].strip(" .!?。！？"):
            literal = literal[1:end]
    if not _one_line(literal, 240):
        raise ProviderError("FlashPath에 입력할 문구를 240자 이내의 한 줄로 말해 주세요.")
    return FlashCommand(command.kind, literal, command.label)


def match_command(text, extension=""):
    commands = load_commands(extension)
    phrase = _normalized(text)
    exact = commands.get(phrase)
    if exact:
        if exact.kind == "keyboard_text" and not exact.argument:
            raise ProviderError('입력할 말도 함께 알려 주세요. 예를 들어 “타이핑 안녕하세요”라고 말하세요.')
        return exact
    quoted = re.fullmatch(r'[“"](.+?)[”"](?:이?라고)?\s*(?:입력해|타이핑해)(?:\s*줘)?[.!?。]?', text.strip())
    if quoted:
        return _spoken(FlashCommand("keyboard_text", "", "한 줄 입력"), quoted[1])
    for alias, command in sorted(commands.items(), key=lambda item: -len(item[0])):
        if command.kind == "keyboard_text" and not command.argument:
            words = r"\s+".join(re.escape(word) for word in alias.split())
            match = re.fullmatch(words + r"[\s:]+\s*(.+)", text.strip(), re.IGNORECASE)
            if match:
                # Bare "입력" is also a noun in ordinary requests such as "입력 상태를 확인해 줘".
                if alias == "입력" and not re.match(words + r'\s*[:“"‘\']', text.strip()):
                    continue
                return _spoken(command, match[1])
    return None
