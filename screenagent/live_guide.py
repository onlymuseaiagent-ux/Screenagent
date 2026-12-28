"""Coordinate capture, the optional remote guide, and the overlay lifetime."""

from collections.abc import Callable
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from .models import ModelChoice
from .guide import ScreenGuide, Guidance, ObservationRate, scene_changed
from .screen_view import GuideOverlay, SystemVoice, WindowAnchor, capture, exclude_from_capture


class LiveGuide(QObject):
    lost = Signal(str)

    def __init__(self, parent, app, settings, jobs, choice: Callable[[], ModelChoice],
                 changed: Callable[[], None], notice: Callable[[str], None]) -> None:
        super().__init__(parent)
        self.parent_bar = parent
        self.app = app
        app.screenRemoved.connect(self._screen_removed)
        self.settings = settings
        self.jobs = jobs
        self.choice = choice
        self.changed = changed
        self.notice = notice
        self.overlay = GuideOverlay(parent)
        self.overlay.cleared.connect(changed)
        self.voice = SystemVoice(parent)
        self.anchor = WindowAnchor()
        self.screen = None
        self._rate = ObservationRate()
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self._tick)
        self._anchor = ()
        self._geometry = None
        self._presented_fingerprint = b""
        self._patch = b""
        self._watch_execution = False
        self.continuous = True
        self.local_only = False
        self._goal_busy = False
        self._paused = False
        self.context = ""
        self.error = ""

    @property
    def active(self) -> bool:
        return self.screen is not None

    @property
    def capturing(self) -> bool:
        return self.active and (self.continuous or self._goal_busy) and not self._paused and (
            not self.overlay.isVisible() or self.overlay.excluded
        )

    def start(self, *, local_only=False) -> None:
        name = self.settings.value("screen/display", "")
        selected = (next((screen for screen in self.app.screens() if screen.name() == name), None)
                    if name else self.app.primaryScreen())
        if selected is None:
            raise RuntimeError("선택한 모니터를 찾을 수 없습니다. 설정에서 다시 선택하세요.")
        if not local_only and self.settings.value("screen/send", False, type=bool):
            self.choice()
        self.local_only = local_only
        self.continuous = not local_only and self.settings.value("screen/continuous", True, type=bool)
        self._geometry = capture(selected).geometry if self.continuous else selected.geometry().getRect()
        self.screen = selected
        self._rate = ObservationRate()
        self._paused = False
        self.context = self.error = ""
        exclude_from_capture(self.parent_bar, True)
        self._timer.start(500)
        self.changed()

    def stop(self) -> None:
        self._timer.stop()
        if self.active:
            exclude_from_capture(self.parent_bar, False)
        self.jobs.cancel("guide", "screen")
        self.clear_annotation()
        self.screen = None
        self._geometry = None
        self.local_only = False
        self._goal_busy = self._paused = self._watch_execution = False
        self.context = self.error = ""
        self.changed()

    def clear_annotation(self) -> None:
        self.overlay.clear()
        self.voice.stop()
        self._anchor = ()
        self._presented_fingerprint = b""
        self._patch = b""

    def pause(self) -> None:
        self._paused = True
        self._goal_busy = False
        self.jobs.cancel("guide", "screen")
        self.clear_annotation()
        self.changed()

    def resume(self) -> None:
        self._paused = False

    def watch_execution(self, active: bool) -> None:
        self._watch_execution = active and self.settings.value("screen/fast", False, type=bool)
        if not active:
            self.jobs.cancel("screen")

    def executing(self, active: bool) -> None:
        if not self.active:
            return
        self._goal_busy = active
        if active:
            self.watch_execution(True)
            self.jobs.cancel("screen")
            self._timer.start(100)
        else:
            self._watch_execution = False
            self._rate.finish_goal(monotonic())
            self._timer.start(250)

    def ask(self, goal: str, complete: Callable[[Guidance | None, str], bool]) -> None:
        self.clear_annotation()
        if not self.active or self._paused or self.local_only or not self.settings.value("screen/send", False, type=bool):
            complete(None, "화면 관찰을 시작하고 설정에서 화면 전송을 켜세요.")
            return
        if self.jobs.active("guide"):
            complete(None, "이전 화면 요청이 끝난 뒤 다시 시도하세요.")
            return
        if self.screen not in self.app.screens():
            self._lost_screen()
            complete(None, "선택한 모니터가 연결 해제되었습니다.")
            return
        try:
            choice = self.choice()
            frame = capture(self.screen)
            jpeg = frame.jpeg(1920)
        except RuntimeError as error:
            complete(None, str(error))
            return
        self.jobs.cancel("screen")
        origin = self.screen
        foreground = self.anchor.current()
        self._goal_busy = True
        self._timer.start(100)
        self._rate.sent(monotonic(), frame.fingerprint)

        def receive(result, error):
            self._goal_busy = False
            if self.screen is not origin or origin not in self.app.screens():
                complete(None, "선택한 모니터가 변경되었습니다.")
                return
            self._rate.finish_goal(monotonic())
            self._timer.start(250)
            if frame.geometry != origin.geometry().getRect() or foreground != self.anchor.current():
                complete(None, "안내를 요청한 뒤 화면 위치가 바뀌었습니다. 다시 요청하세요.")
                return
            try:
                latest = capture(origin)
            except RuntimeError as problem:
                complete(None, str(problem))
                return
            mark = result.mark if result else None
            if (scene_changed(frame.fingerprint, latest.fingerprint)
                    or (mark and scene_changed(frame.patch(mark), latest.patch(mark)))):
                complete(None, "안내를 요청한 화면의 내용이 달라졌습니다. 다시 요청하세요.")
                return
            if complete(result, error) and result is not None:
                self._anchor = foreground
                self._presented_fingerprint = latest.fingerprint
                self._patch = latest.patch(mark) if mark else b''
                self.overlay.show_guidance(origin, result)
                self.changed()
                if self.settings.value("screen/voice", True, type=bool):
                    try:
                        spoken = self.voice.speak(result.caption)
                    except (ModuleNotFoundError, RuntimeError):
                        spoken = False
                    if not spoken:
                        self.notice("이 언어의 시스템 음성을 찾지 못해 텍스트로 안내합니다.")

        self.jobs.start("guide", lambda cancel: ScreenGuide(choice.vision(cancel)).point(goal, jpeg), receive)

    def _tick(self) -> None:
        if self.screen is None:
            return
        if self.screen not in self.app.screens():
            self._lost_screen()
            return
        geometry = self.screen.geometry().getRect()
        if (geometry != self._geometry or
                (self.overlay.isVisible() and self._anchor != self.anchor.current())):
            self.clear_annotation()
            self.changed()
        self._geometry = geometry
        now = monotonic()
        interval = 100 if self._goal_busy else 250 if now < self._rate.fast_until else 500
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)
        if not self.continuous or not self.capturing:
            return
        try:
            frame = capture(self.screen)
        except RuntimeError:
            self._lost_screen("선택한 화면을 확인하지 못해 관찰을 중지했습니다.")
            return
        if self.overlay.mark and (
            scene_changed(self._presented_fingerprint, frame.fingerprint)
            or scene_changed(self._patch, frame.patch(self.overlay.mark))
        ):
            self.clear_annotation()
        self.observe(frame, now)

    def observe(self, frame, now: float, after_step=False) -> None:
        # Never enqueue a backlog, including after the user cancelled a slow request.
        if (self.local_only or not self.continuous or not self.capturing
                or not self.settings.value("screen/send", False, type=bool)
                or self.jobs.in_flight("screen", "guide", "plan", "reading")
                or self.jobs.active("screen") or now < self._rate.retry_after):
            return
        if self._goal_busy:
            if not self._watch_execution or (not after_step and now < self._rate.sent_at + 0.5):
                return
        elif (not self.settings.value("screen/background", True, type=bool)
              or not self._rate.due(now, frame.fingerprint)):
            return
        try:
            jpeg = frame.jpeg(1024)
        except RuntimeError as error:
            self.error = str(error)
            self._rate.failure(now)
            self.changed()
            return
        try:
            choice = self.choice()
        except RuntimeError as error:
            self._lost_screen(str(error))
            return
        self._rate.sent(now, frame.fingerprint)

        def receive(summary, error):
            if not self.active:
                return
            self.error = error
            if error:
                self._rate.failure(monotonic())
            elif summary:
                self.context = summary
            self.changed()

        self.jobs.start("screen", lambda cancel: ScreenGuide(choice.vision(cancel)).observe(jpeg), receive)

    def _lost_screen(self, message: str = "선택한 모니터가 연결 해제되어 관찰을 중지했습니다.") -> None:
        self.stop()
        self.lost.emit(message)

    def _screen_removed(self, screen) -> None:
        if self.screen is screen:
            self._lost_screen()
