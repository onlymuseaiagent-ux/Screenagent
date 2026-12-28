"""One execution at a time. All decisions and transitions run on the Qt thread."""

from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from .actions import Kind, Review, Step, Takeover, plan, read_screen
from .desktop import WindowsDesktop, input_stamp
from .transport import ProviderError
from .screen_view import capture
from .session import Phase


class CommandRunner(QObject):
    changed = Signal()
    finished = Signal(str)
    review_requested = Signal()

    def __init__(self, parent, guide, jobs, settings, choice):
        super().__init__(parent)
        self.guide = guide
        self.jobs = jobs
        self.settings = settings
        self.choice = choice
        self.desktop = WindowsDesktop()
        self.phase = Phase.IDLE
        self.review: Review | None = None
        self._approved: Review | None = None
        self.progress = ""
        self.history: list[str] = []
        self._goal = ""
        self._steps: list[Step] = []
        self._takeover = Takeover(None)
        self._automatic = False
        self._plan_needed = False
        self._generation = 0
        self._screen = None
        self._geometry = None
        self._pending = False
        self._tick = QTimer(self, interval=80)
        self._tick.timeout.connect(self.advance)
        self._ready_at = 0.0

    @property
    def busy(self):
        return self.phase != Phase.IDLE

    def start(self, goal: str, undo=False) -> None:
        if not self.guide.active:
            self.finished.emit("화면 관찰을 먼저 시작하세요.")
            return
        if self.review and self.review.simulation:
            self.stop()
        if self.busy and not undo:
            self.follow_up(goal)
            return
        self.stop()
        self._screen = self.guide.screen
        self._geometry = (self._screen.geometry(), self._screen.devicePixelRatio())
        self._goal = goal
        self.history.clear()
        self.guide.clear_annotation()
        self.guide.executing(True)
        self.phase = Phase.WORKING
        self._plan_needed = not undo
        self._steps = [Step(Kind.UNDO)] if undo else []
        self.progress = "현재 화면과 명령을 확인하고 있습니다."
        try:
            self._takeover = Takeover(input_stamp())
        except ProviderError as error:
            self._finish(str(error))
            return
        self._tick.start()
        self.changed.emit()

    def follow_up(self, goal: str) -> None:
        if len(self._goal) + len(goal) > 4000:
            self._finish("명령이 너무 길어 중지했습니다. 더 짧은 지시로 다시 시작하세요.")
            return
        self._goal += "\n추가 지시 · " + goal
        self._plan_needed = True
        self._approved = self.review = None
        self.jobs.cancel("plan", "reading")
        self._steps.clear()
        if self.phase == Phase.REVIEW:
            self.guide.watch_execution(True)
            self.phase = Phase.WORKING
        self.progress = "완료된 단계에 이어 새 지시를 반영합니다."
        self.changed.emit()

    def stop(self) -> None:
        self._generation += 1
        self._tick.stop()
        self.jobs.cancel("plan", "desktop", "reading")
        self.desktop.paused.clear()
        self.review = self._approved = None
        self._pending = False
        self._goal = ""
        self._steps.clear()
        self._plan_needed = self._automatic = False
        self._screen = self._geometry = None
        self._ready_at = 0
        self.phase = Phase.IDLE
        self.guide.executing(False)
        self.progress = ""

    def end_session(self) -> None:
        self.stop()
        self.history.clear()
        self.desktop = WindowsDesktop()

    def _finish(self, message: str) -> None:
        self.stop()
        self.finished.emit(message)
        self.changed.emit()

    def pause(self, automatic=False) -> None:
        if self.review and self.review.simulation:
            self.stop()
            self.changed.emit()
            return
        if self.phase not in (Phase.WORKING, Phase.REVIEW):
            if self.phase == Phase.PAUSED and not automatic:
                self._automatic = False
            return
        self.desktop.paused.set()
        self.guide.watch_execution(False)
        self._automatic = automatic and self.settings.value("screen/resume", True, type=bool)
        self.phase = Phase.PAUSED
        self.jobs.cancel("plan", "reading")
        self.review = self._approved = None
        self.progress = "사용자 조작이 끝나기를 기다립니다." if self._automatic else "작업을 일시정지했습니다."
        self.changed.emit()

    def resume(self) -> None:
        if self.phase != Phase.PAUSED:
            return
        try:
            self._takeover = Takeover(input_stamp())
            self._snapshot()
        except RuntimeError as error:
            self._finish(str(error))
            return
        self._automatic = False
        self.desktop.paused.clear()
        self.guide.watch_execution(True)
        self.phase = Phase.WORKING
        self.progress = "화면을 다시 확인했습니다. 이어서 진행합니다."
        self.changed.emit()

    def preview_review(self, review: Review) -> None:
        if self.busy or not review.simulation:
            return
        self.review = review
        self.progress = "승인 연습 · 실제 앱이나 계정에 영향을 주지 않습니다."
        self.phase = Phase.REVIEW
        self.changed.emit()

    def decide(self, expected: Review, allow: bool) -> None:
        if self.phase != Phase.REVIEW or expected is not self.review:
            return
        if not allow:
            self._finish("승인을 거절해 작업을 중지했습니다.")
            return
        if expected.simulation:
            self._finish(f"승인 연습 완료 · {expected.action} · {expected.target}")
            return
        try:
            if self.desktop.review(self._steps[0]) != expected:
                raise ProviderError("대상이나 내용이 달라져 승인을 취소했습니다.")
            self._takeover = Takeover(input_stamp())
        except RuntimeError as error:
            self._finish(str(error))
            return
        self._approved, self.review = self.review, None
        self.guide.watch_execution(True)
        self.phase = Phase.WORKING
        self.changed.emit()

    def _snapshot(self):
        if (self.guide.screen is not self._screen or self._screen not in self.guide.app.screens()
                or (self._screen.geometry(), self._screen.devicePixelRatio()) != self._geometry):
            raise ProviderError("선택한 모니터나 배율이 바뀌어 실행을 중단했습니다.")
        return capture(self._screen)

    def advance(self) -> None:
        if self.phase == Phase.REVIEW or not self.busy:
            return
        try:
            now = monotonic()
            if self.phase == Phase.PAUSED:
                if self._automatic and self._takeover.update(input_stamp(), now) == "resume":
                    self.resume()
                return
            if self._takeover.update(input_stamp(), now) == "pause":
                self.pause(automatic=True)
                return
            if (now < self._ready_at or self.jobs.in_flight("desktop") or
                    any(self.jobs.active(k) for k in ("plan", "reading", "desktop", "audio"))):
                return
            if self._pending:
                self.guide.observe(self._snapshot(), now, after_step=True)
                self._pending = False
            if self._plan_needed:
                self._request_plan()
            elif self._steps:
                self._execute_next()
            else:
                self._finish(self.history[-1] if self.history else "작업을 완료했습니다.")
        except RuntimeError as error:
            self._finish(str(error))

    def _cloud(self, label, work, complete) -> None:
        if not self.settings.value("screen/send", False, type=bool):
            raise ProviderError("설정에서 화면 전송을 켜세요.")
        choice = self.choice()
        jpeg = self._snapshot().jpeg(1600)
        self.jobs.start(label, lambda cancel: work(choice.vision(cancel), jpeg), complete)

    def _request_plan(self) -> None:
        goal, history = self._goal, self.history.copy()
        if self.desktop.note is not None:
            history.append("The note created in this session is available for appending.")
        self.progress = "화면을 보고 남은 작업을 계획하고 있습니다."

        def receive(steps, error):
            if error:
                self._finish(error)
                return
            self._steps = steps.copy()
            self._plan_needed = False
            self.progress = " → ".join(step.label for step in steps)
            self._ready_at = monotonic() + 0.45
            self.changed.emit()

        self._cloud("plan", lambda client, image: plan(client, goal, history, image), receive)

    def _execute_next(self) -> None:
        step = self._steps[0]
        if step.kind != Kind.READ and not self.settings.value("screen/control", True, type=bool):
            raise ProviderError("읽기 전용입니다. 설정에서 Windows 앱 조작을 허용해야 합니다.")
        review = self.desktop.review(step)
        if review and review != self._approved:
            self.guide.watch_execution(False)
            self.review = review
            self.progress = "아래 대상과 내용을 확인해 주세요."
            self.phase = Phase.REVIEW
            self.changed.emit()
            self.review_requested.emit()
            return
        self._snapshot()
        approved, self._approved = self._approved, None
        number = len(self.history) + 1
        self.progress = f"{number}단계 · {step.label} 확인 중"
        generation = self._generation

        def receive(result, error):
            if generation != self._generation:
                return
            if error:
                self._finish(error)
                return
            self.history.append(result)
            if not self._plan_needed:
                self._steps.pop(0)
            self._pending = True
            self._ready_at = monotonic() + 0.25
            if self.phase == Phase.WORKING:
                self.progress = f"{number}단계 완료 · {result}"
            self.changed.emit()

        if step.kind == Kind.READ:
            self._cloud("reading", lambda client, image: read_screen(client, step.value, image), receive)
            return
        name = self._screen.name()
        desktop = self.desktop
        self.jobs.start("desktop", lambda cancel: desktop.perform(step, name, cancel, approved), receive)
