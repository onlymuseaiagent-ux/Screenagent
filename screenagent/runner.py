"""One execution at a time. All decisions and transitions run on the Qt thread."""

from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from .actions import FullScreenNeeded, VISUAL, local_steps, Kind, Review, Step, Takeover, plan, read_screen
from .desktop import WindowsDesktop, input_stamp
from .direct_actions import DirectAction, RISK
from .flashpath import match_command
from .direct_input import WindowsInput
from .guide import Mark, scene_changed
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
        self._local = False
        self._before_press = None
        self._unverified_frame = None
        self._direct_snapshot = None
        self._flash = None
        self._flash_before = None
        self._outcome = None
        self._direct_only = False
        self._pending = False
        self._dispatched = set()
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
            if not undo:
                if self.settings.value("flashpath/enabled", True, type=bool):
                    flash = match_command(goal, self.settings.value("flashpath/file", ""))
                    if flash:
                        self._start_flash(flash)
                        return
                if self.guide.local_only:
                    raise ProviderError("등록된 FlashPath 명령을 말해 주세요. 예를 들어 “아래로 스크롤”이 있습니다.")
                self._steps = local_steps(goal)
                if (self._steps and any(step.kind in VISUAL for step in self._steps)
                        and self.settings.value("screen/send", False, type=bool)
                        and self.settings.value("screen/direct", True, type=bool)):
                    self._steps = []
                self._local = bool(self._steps)
                self._plan_needed = not self._local
                if self._local:
                    self.progress = " → ".join(step.label for step in self._steps)
                elif not self.settings.value("screen/send", False, type=bool):
                    raise ProviderError("기본 명령으로 인식하지 못했습니다. 복잡한 요청은 화면 모델 연결이 필요합니다.")
        except (ProviderError, OSError) as error:
            self._finish(str(error))
            return
        self._tick.start()
        self.changed.emit()

    def follow_up(self, goal: str) -> None:
        if self._flash or self.guide.local_only:
            self.progress = "현재 FlashPath 동작이 끝나면 다음 명령을 말해 주세요."
            self.changed.emit()
            return
        if len(self._goal) + len(goal) > 4000:
            self._finish("명령이 너무 길어 중지했습니다. 더 짧은 지시로 다시 시작하세요.")
            return
        if self._local and not self.review and not self._approved:
            try:
                more = local_steps(goal)
            except ProviderError as error:
                self._finish(str(error))
                return
            if more and len(self.history) + len(self._steps) + len(more) <= 10:
                self._steps.extend(more)
                self._goal += "\n추가 지시 · " + goal
                self.progress = "진행 중인 작업 뒤에 새 지시를 추가했습니다."
                self.changed.emit()
                return
        self._goal += "\n추가 지시 · " + goal
        self._local = False
        self._plan_needed = True
        self._approved = self.review = None
        self._direct_snapshot = None
        self.jobs.cancel("plan", "reading", "probe")
        self._steps.clear()
        if self.phase == Phase.REVIEW:
            self.guide.watch_execution(True)
            self.phase = Phase.WORKING
        self.progress = "완료된 단계에 이어 새 지시를 반영합니다."
        self.changed.emit()

    def stop(self) -> None:
        self._generation += 1
        self._dispatched.clear()
        self._tick.stop()
        self.jobs.cancel("plan", "desktop", "reading", "probe")
        self.desktop.paused.clear()
        self.review = self._approved = None
        self._local = False
        self._before_press = None
        self._unverified_frame = None
        self._direct_snapshot = None
        self._flash = None
        self._flash_before = None
        self._outcome = None
        self._direct_only = False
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
        self.jobs.cancel("plan", "reading", "probe")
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
        self.guide.watch_execution(not self._flash)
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
            step = self._steps[0]
            if (not step.direct and step.kind not in (Kind.PRESS, Kind.FILL)
                    and self.desktop.review(step) != expected):
                raise ProviderError("대상이나 내용이 달라져 승인을 취소했습니다.")
            self._takeover = Takeover(input_stamp())
        except RuntimeError as error:
            self._finish(str(error))
            return
        self._approved, self.review = self.review, None
        if step.direct:
            # Give the approve button and mouse button release time to settle.
            self._ready_at = monotonic() + 0.25
        self.guide.watch_execution(not self._flash)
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
            if self._direct_snapshot is not None and self.jobs.active("desktop"):
                return
            if self._takeover.update(input_stamp(), now) == "pause":
                self.pause(automatic=True)
                return
            if (now < self._ready_at or self.jobs.in_flight("desktop") or
                    any(self.jobs.active(k) for k in ("plan", "reading", "desktop", "audio", "probe"))):
                return
            if self._pending:
                frame = self._snapshot()
                if self._flash_before is not None:
                    if frame.jpeg(640) == self._flash_before:
                        summary = "입력을 보냈습니다. 화면 변화는 확인되지 않았습니다."
                    else:
                        summary = "입력을 보냈고 화면 변화를 확인했습니다."
                    self.history[-1] += " · " + summary
                    self._flash_before = None
                if self._unverified_frame is not None:
                    if frame.jpeg(640) == self._unverified_frame:
                        raise ProviderError("직접 입력 뒤 화면이 바뀌지 않아 결과를 확인할 수 없습니다. 자동 재시도하지 않습니다.")
                    self._unverified_frame = None
                if self._before_press is not None:
                    if frame.jpeg(640) == self._before_press:
                        raise ProviderError("버튼 요청 뒤 화면 변화를 확인하지 못했습니다. 자동 재시도하지 않습니다.")
                    self._before_press = None
                if not self._plan_needed and not self._flash:
                    self.guide.observe(frame, now, after_step=True)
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
        if self.guide.local_only or not self.settings.value("screen/send", False, type=bool):
            raise ProviderError("화면 요청을 보내려면 명령 실행 모드에서 화면 전송을 켜세요.")
        choice = self.choice()
        jpeg = self._snapshot().jpeg(1600)
        self.jobs.start(label, lambda cancel: work(choice.vision(cancel), jpeg), complete)

    def _request_plan(self) -> None:
        goal, history = self._goal, self.history.copy()
        direct_allowed = (self.settings.value("screen/direct", True, type=bool)
                          and self.settings.value("screen/control", True, type=bool))
        outcome = self._outcome
        only = self._direct_only
        if self.desktop.note is not None:
            history.append("The note created in this session is available for appending.")
        self.progress = "화면을 보고 남은 작업을 계획하고 있습니다."

        def receive(steps, error):
            if error:
                self._finish(error)
                return
            if len(self.history) + len(steps) > 10:
                self._finish("10단계에 도달하여 멈췄습니다. 진행 상황을 확인하세요.")
                return
            if outcome and self.history and self.history[-1].endswith(" (화면 확인 대기)"):
                self.history[-1] = self.history[-1].removesuffix(" (화면 확인 대기)") + " (화면 확인)"
            self._outcome = None
            self._direct_only = False
            if steps[0].kind == Kind.DONE:
                self._finish(steps[0].value if self.history else "실행할 동작을 확인하지 못했습니다.")
                return
            if any(step.kind in VISUAL or step.direct for step in steps) and len(steps) != 1:
                self._finish("화면을 조작할 때는 한 번에 한 단계씩만 요청할 수 있습니다.")
                return
            if steps[0].kind in VISUAL and steps[0].kind != Kind.SCROLL and self.history:
                label = steps[0].value.partition("\n")[0]
                if self.history[-1] == f"{steps[0].label} · {label}":
                    self._finish("같은 조작이 반복되어 중단했습니다. 화면을 확인하세요.")
                    return
            if steps[0].direct:
                try:
                    operation = steps[0].direct
                    native = WindowsInput(self.desktop)
                    bound = native.target(operation, display, size)
                    if steps[0].window and steps[0].window != (bound.window, bound.process, bound.title):
                        raise ProviderError("잘라 보낸 화면의 대상 창이 바뀌었습니다.")
                    self._direct_snapshot = (native, frame, bound, focus, captured_at)
                except (RuntimeError, OSError) as error:
                    self._finish(str(error))
                    return
            self._steps = steps.copy()
            self._plan_needed = False
            self.progress = " → ".join(step.label for step in steps)
            self._ready_at = monotonic() + 0.45
            self.changed.emit()

        display = self._screen.name()
        desktop = self.desktop

        def propose(cancel):
            identity, controls = desktop.inspect_window(display, cancel)
            client = choice.vision(cancel)
            flags = {"direct": direct_allowed, "outcome": outcome, "direct_only": only} if direct_allowed else {}
            if controls:
                flags["controls"] = controls
            if region:
                try:
                    steps = plan(client, goal, history, image, cropped=True, **flags)
                except FullScreenNeeded:
                    steps = plan(client, goal, history, frame.jpeg(1600), **flags)
                else:
                    left, top, width, height = region
                    steps = [
                        replace(step, window=region_window, direct=replace(step.direct,
                            x=(left * 1000 + step.direct.x * width) // size[0],
                            y=(top * 1000 + step.direct.y * height) // size[1]))
                        if step.direct else step for step in steps
                    ]
            else:
                steps = plan(client, goal, history, image, **flags)
            if identity:
                steps = [replace(step, window=identity) if step.kind in VISUAL and step.kind != Kind.SWITCH
                         else step for step in steps]
            return steps

        if self.guide.local_only or not self.settings.value("screen/send", False, type=bool):
            raise ProviderError("화면 요청을 보내려면 명령 실행 모드에서 화면 전송을 켜세요.")
        choice = self.choice()
        frame = self._snapshot()
        size = frame.image.width(), frame.image.height()
        captured_at = monotonic()
        focus = None
        region = None
        region_window = None
        if self.desktop._editor._api is not None:
            native = WindowsInput(desktop)
            focus = native.focus()
            if not only:
                try:
                    region = native.window_region(display, focus, size)
                except (ProviderError, OSError):
                    region = None  # Optional optimization, preserve the full-frame path.
                if region:
                    hwnd = focus[0]
                    region_window = (hwnd, desktop._pid(hwnd), desktop.title(hwnd))
        image = frame.jpeg(1280 if region else 1600, region=region) if region else frame.jpeg(1600)
        self.jobs.start("plan", propose, receive)

    def _execute_next(self) -> None:
        step = self._steps[0]
        if step.kind != Kind.READ and not self.settings.value("screen/control", True, type=bool):
            raise ProviderError("읽기 전용입니다. 설정에서 Windows 앱 조작을 허용해야 합니다.")
        if step.direct:
            self._execute_direct(step)
            return
        if self.desktop.navigation_needs_approval(step) and not self._approved:
            name = self._screen.name()
            desktop = self.desktop
            self.progress = "실제 창에서 대상과 위치를 확인하고 있습니다."

            def ready(review, error):
                if error:
                    if (self.settings.value("screen/direct", True, type=bool)
                            and self.settings.value("screen/send", False, type=bool)):
                        self._plan_needed = self._direct_only = True
                        self._steps.clear()
                        self.progress = "접근성으로 찾지 못한 대상을 화면에서 다시 찾습니다."
                        self.changed.emit()
                    else:
                        self._finish(error)
                    return
                self.guide.watch_execution(False)
                self.review = review
                self.progress = "아래 창과 작업 내용을 확인하세요."
                self.phase = Phase.REVIEW
                self.changed.emit()
                self.review_requested.emit()

            self.jobs.start("probe", lambda cancel: desktop.prepare_button(step, name, cancel), ready)
            return
        review = self.desktop.review(step)
        if review and review != self._approved:
            self.guide.watch_execution(False)
            self.review = review
            self.progress = "아래 대상과 내용을 확인해 주세요."
            self.phase = Phase.REVIEW
            self.changed.emit()
            self.review_requested.emit()
            return
        before = self._snapshot()
        if step.kind == Kind.PRESS:
            self._before_press = before.jpeg(640)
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
                if step.kind in VISUAL and not self._local:
                    self._plan_needed = True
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
        identity = step.window
        if not identity and step.kind in VISUAL - {Kind.SWITCH}:
            identity = (name,)
        self._dispatch(step, identity, lambda cancel: desktop.perform(step, name, cancel, approved), receive)

    def _dispatch(self, step, identity, work, complete):
        """Serialize mutations and remember issued operations, including uncertain ones."""
        if self.jobs.active("desktop") or self.jobs.in_flight("desktop"):
            return
        if step.direct:
            action = step.direct
            key = (step.kind, identity[:3], action.argument)
            if step.kind == Kind.MOUSE_CLICK:
                x, y = identity[3:]
                if any(old[:3] == key and abs(old[3] - x) <= 12 and abs(old[4] - y) <= 12
                       for old in self._dispatched if len(old) == 5):
                    raise ProviderError("같은 위치에서 이미 클릭을 시도했습니다. 화면을 확인하세요.")
                key = (*key, x, y)
        else:
            key = (step.kind, identity, step.value)
        # Scrolling is intentionally repeatable, under the existing per-goal step limit.
        tracked = step.kind not in (Kind.SCROLL, Kind.MOUSE_SCROLL)
        # Reusing the same text in distinct, newly opened notes is legitimate.
        if step.kind == Kind.APPEND and self.desktop.note is not None:
            key = (step.kind, self.desktop.note.window, self.desktop.note.text, step.value)
        if tracked and key in self._dispatched:
            raise ProviderError("이 작업에서 이미 시도한 입력입니다. 결과를 확인하고 다시 요청하세요.")
        if self.jobs.start("desktop", work, complete) and tracked:
            self._dispatched.add(key)


    def _start_flash(self, command):
        if not self.settings.value("screen/control", True, type=bool):
            raise ProviderError("읽기 전용입니다. Windows 앱 조작을 먼저 허용하세요.")
        self.guide.watch_execution(False)
        self._flash = command
        self._local = True
        self._plan_needed = False
        frame = self._snapshot()
        native = WindowsInput(self.desktop)
        target, focus = native.flash_target(command.kind, self._screen.name())
        role = native.flash_role(command.kind, target)
        expected = {"mouse_scroll": "포인터 위치에서 스크롤",
                    "mouse_click": "포인터 위치의 컨트롤 조작",
                    "keyboard_text": "현재 활성 입력란에 입력"}[command.kind]
        action = DirectAction(0, 0, command.label, role, "ordinary", expected, command.argument, command.ticks)
        self._steps = [Step(Kind(command.kind), command.label, direct=action)]
        self._direct_snapshot = (native, frame, target, focus, monotonic())
        self.progress = f"FlashPath · {command.label}"
        self._tick.start()
        self.changed.emit()

    def _execute_direct(self, step):
        native, original, bound, focus, captured_at = self._direct_snapshot
        operation = step.direct
        now = monotonic()
        if now - captured_at > 70:
            raise ProviderError("계획을 세운 지 오래되었습니다. 화면을 확인하고 다시 요청하세요.")
        latest = self._snapshot()
        size = latest.image.width(), latest.image.height()
        current = (native.target_at(bound.x, bound.y) if self._flash else
                   native.target(operation, self._screen.name(), size))
        if bound != current or original.image.size() != latest.image.size():
            raise ProviderError("계획 시점의 대상 창, 제목 또는 화면 크기가 바뀌었습니다.")
        mark = Mark(max(0, operation.y - 45), max(0, operation.x - 45),
                    min(1000, operation.y + 45), min(1000, operation.x + 45))
        risk = operation.needs_approval(step.kind) or (
            step.kind in (Kind.MOUSE_CLICK, Kind.TYPE) and bool(RISK.search(current.title))
        )
        if self._flash:
            # For a direct local command, the original pointer/focus and native child are the target.
            if not self._approved and step.kind in (Kind.MOUSE_CLICK, Kind.MOUSE_SCROLL):
                cursor_target, _ = native.flash_target(step.kind, self._screen.name())
                if bound != cursor_target:
                    raise ProviderError("마우스 입력 전에 포인터가 움직였습니다. 위치를 다시 지정해 주세요.")
            if risk and original.fingerprint != latest.fingerprint:
                raise ProviderError("승인할 화면이 바뀌었습니다. FlashPath 명령을 다시 요청하세요.")
        elif (original.patch(mark) != latest.patch(mark)
                or scene_changed(original.fingerprint, latest.fingerprint)
                or (risk and original.fingerprint != latest.fingerprint)):
            raise ProviderError("조작 위치의 화면이 달라졌습니다. 결과를 확인하고 다시 요청하세요.")
        review = None
        if risk:
            detail = (f"{operation.target} · {operation.argument}\n예상 결과 · {operation.expected}\n"
                      f"요청 · {self._goal[-620:]}")
            review = Review(step.label, current.title, detail,
                            binding=repr((current, step.kind, operation, captured_at)))
            if self._approved != review:
                self.guide.watch_execution(False)
                self.review = review
                self.phase = Phase.REVIEW
                self.progress = "이 화면 조작의 대상과 예상 결과를 확인하세요."
                self.changed.emit()
                self.review_requested.emit()
                return
        elif self._approved is not None:
            raise ProviderError("승인한 화면 동작이 바뀌었습니다.")
        generation = self._generation
        self._approved = None
        self.progress = f"FlashPath · {operation.target}" if self._flash else f"{step.label} · {operation.target}"
        local_flash = self._flash is not None
        before = latest.jpeg(640)

        def execute(cancel):
            prior = native.edit_value(current, focus) if step.kind == Kind.TYPE else None
            native.perform(step.kind, operation, current, focus, risk, cancel)
            stamp = input_stamp()
            verified = False
            if prior is not None:
                text, start, end = prior
                expected = text[:start * 2] + operation.argument.encode("utf-16-le") + text[end * 2:]
                for _ in range(8):
                    if cancel.is_set():
                        break
                    after = native.edit_value(current, focus)
                    if after is not None and after[0] == expected:
                        verified = True
                        break
                    if cancel.wait(0.035):
                        break
            return stamp, verified

        def receive(result, error):
            if generation != self._generation:
                return
            if error:
                self._finish(error)
                return
            stamp, verified = result
            if stamp is not None:
                self._takeover.last = stamp
            if local_flash:
                self.history.append(f"FlashPath · {operation.target}")
                self._steps.clear()
                self._direct_snapshot = None
                if verified:
                    self.history[-1] += " · Windows에서 입력값을 확인했습니다."
                    self._finish(self.history[-1])
                    return
                self._flash_before = before
                self._pending = True
                self._ready_at = monotonic() + 0.18
                self.changed.emit()
                return
            if not verified:
                self._unverified_frame = before
            status = "Windows 입력값 확인" if verified else "화면 확인 대기"
            self.history.append(f"{step.label} · {operation.target} ({status})")
            self._outcome = None if verified else {"action": step.kind.value, "target": operation.target,
                                                  "expected": operation.expected}
            self._ready_at = monotonic() if verified else monotonic() + 0.65
            self._steps.clear()
            self._direct_snapshot = None
            self._plan_needed = self._pending = True
            self.progress = ("Windows에서 입력값을 확인했습니다." if verified else
                             "새 화면에서 실행 결과를 확인하는 중입니다.")
            self.changed.emit()

        self._dispatch(step, (current.window, current.process, current.child, current.x, current.y),
                       execute, receive)
