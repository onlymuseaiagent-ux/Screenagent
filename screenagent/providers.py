"""Boundaries for replaceable providers and the offline demonstration."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ScreenFrame:
    source: str
    pixels: bytes


@dataclass(frozen=True)
class AudioClip:
    data: bytes
    media_type: str


@dataclass(frozen=True)
class Transcript:
    raw: str
    cleaned: str


@dataclass(frozen=True)
class Action:
    kind: str
    target: str
    content: str


class ScreenCapture(Protocol):
    def capture(self) -> ScreenFrame: ...


class SpeechRecognizer(Protocol):
    def transcribe(self, clip: AudioClip) -> Transcript: ...


class AgentModel(Protocol):
    def propose(self, goal: str, screen: ScreenFrame) -> Action: ...


class DesktopControl(Protocol):
    def execute(self, action: Action) -> str: ...


class SpeechOutput(Protocol):
    def speak(self, text: str) -> None: ...


class DemoScreenCapture:
    def capture(self) -> ScreenFrame:
        return ScreenFrame("가상 화면", b"")


class DemoSpeechRecognizer:
    def transcribe(self, clip: AudioClip) -> Transcript:
        return Transcript("음 오늘 할 일 정리해 줘", "오늘 할 일 정리해 줘.")


class DemoAgentModel:
    def propose(self, goal: str, screen: ScreenFrame) -> Action:
        return Action("preview", screen.source, goal)


class DemoDesktopControl:
    def execute(self, action: Action) -> str:
        if action.kind != "preview":
            raise ValueError("데모 제어기는 미리 보기만 지원합니다.")
        return f"{action.target} 작업 예시 · {action.content}"


class DemoSpeechOutput:
    def __init__(self) -> None:
        self.last_text = ""

    def speak(self, text: str) -> None:
        self.last_text = text


@dataclass(frozen=True)
class DemoProviders:
    screen: ScreenCapture
    recognizer: SpeechRecognizer
    model: AgentModel
    desktop: DesktopControl
    voice: SpeechOutput


def demo_providers() -> DemoProviders:
    return DemoProviders(
        screen=DemoScreenCapture(),
        recognizer=DemoSpeechRecognizer(),
        model=DemoAgentModel(),
        desktop=DemoDesktopControl(),
        voice=DemoSpeechOutput(),
    )
