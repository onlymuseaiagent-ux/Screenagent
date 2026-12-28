"""Mode and cancellation rules shared by the desktop bar and the CLI demo."""

from dataclasses import dataclass
from enum import StrEnum

from .providers import Action, AudioClip, DemoProviders, demo_providers


class Mode(StrEnum):
    DICTATION = "받아쓰기"
    AGENT = "에이전트"


class Phase(StrEnum):
    IDLE = "대기"
    RECORDING = "녹음 중"
    WORKING = "처리 중"
    PAUSED = "일시정지"
    REVIEW = "승인 대기"


@dataclass(frozen=True)
class AgentRequest:
    revision: int
    goal: str


class Session:
    """Drive the demo from a single event loop; stale replies have no effects."""

    def __init__(self, providers: DemoProviders | None = None) -> None:
        self.providers = providers if providers is not None else demo_providers()
        self.mode = Mode.DICTATION
        self.phase = Phase.IDLE
        self.feedback = ""
        self._revision = 0
        self._goal = ""

    def select(self, mode: Mode) -> None:
        if self.mode == mode:
            return
        self.stop()
        self.mode = mode
        self.feedback = ""

    def toggle_dictation(self) -> None:
        self.select(Mode.DICTATION)
        if self.phase == Phase.RECORDING:
            transcript = self.providers.recognizer.transcribe(AudioClip(b"", "audio/wav"))
            self.phase = Phase.IDLE
            self.feedback = f"원문 예시 · {transcript.raw}\n정리 결과 · {transcript.cleaned}"
        else:
            self.phase = Phase.RECORDING
            self.feedback = "단축키를 다시 누르거나 종료 버튼으로 결과를 확인하세요."

    def begin_recording(self) -> None:
        self.select(Mode.DICTATION)
        self._revision += 1
        self.phase = Phase.RECORDING
        self.feedback = "음성을 녹음하는 중입니다."

    def end_recording(self) -> int:
        self.phase = Phase.WORKING
        self.feedback = "음성을 텍스트로 변환하는 중입니다."
        return self._revision

    def complete_dictation(self, revision: int, feedback: str) -> bool:
        if self.mode != Mode.DICTATION or self.phase != Phase.WORKING or revision != self._revision:
            return False
        self._revision += 1
        self.phase = Phase.IDLE
        self.feedback = feedback
        return True

    def start_agent(self, goal: str) -> AgentRequest | None:
        goal = goal.strip()
        if self.mode != Mode.AGENT or self.phase != Phase.IDLE or not goal:
            return None
        self._goal = goal
        return self._start_request()

    def pause(self) -> None:
        if self.phase != Phase.WORKING:
            return
        self._revision += 1
        self.phase = Phase.PAUSED
        self.feedback = "재개하면 현재 명령을 다시 확인합니다."

    def resume(self) -> AgentRequest | None:
        if self.phase != Phase.PAUSED:
            return None
        return self._start_request()

    def stop(self) -> None:
        self._revision += 1
        self._goal = ""
        self.phase = Phase.IDLE
        self.feedback = "중단됨"

    def is_current(self, request: AgentRequest) -> bool:
        return (
            self.mode == Mode.AGENT
            and self.phase == Phase.WORKING
            and request.revision == self._revision
        )

    def accept_plan(self, request: AgentRequest, action: Action) -> bool:
        if not self.is_current(request):
            return False
        self._revision += 1
        self._goal = ""
        self.phase = Phase.IDLE
        if action.kind != "preview":
            self.feedback = "데모에서 실행할 수 없는 동작입니다."
            return False
        self.feedback = self.providers.desktop.execute(action)
        self.providers.voice.speak(self.feedback)
        return True

    def complete_guide(self, request: AgentRequest, feedback: str) -> bool:
        if not self.is_current(request):
            return False
        self._revision += 1
        self._goal = ""
        self.phase = Phase.IDLE
        self.feedback = feedback
        return True

    def _start_request(self) -> AgentRequest:
        self._revision += 1
        self.phase = Phase.WORKING
        self.feedback = f"가상 화면에서 확인 중 · {self._goal}"
        return AgentRequest(self._revision, self._goal)
