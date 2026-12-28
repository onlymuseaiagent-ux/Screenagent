"""Restricted Windows operations. Only fixed programs and typed parameters are used."""

import ctypes as C
import json
import os
import re
import subprocess
import sys
from ctypes import wintypes as W
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic

from .direct_actions import ordinary_button, ordinary_field
from .navigation import NAVIGATE, button_review, target, window_key
from .actions import VISUAL, Kind, Review, Step, calculation, validate_address
from .transport import ProviderError
from .windows_data import FocusedEditor


class _LastInput(C.Structure):
    _fields_ = [("size", W.UINT), ("stamp", W.DWORD)]


def input_stamp() -> int | None:
    if sys.platform != "win32":
        return None
    data = _LastInput(C.sizeof(_LastInput), 0)
    if not C.windll.user32.GetLastInputInfo(C.byref(data)):
        raise ProviderError("사용자 조작 감지를 시작할 수 없습니다.")
    return data.stamp


@dataclass(frozen=True)
class Note:
    window: int
    field: int
    pid: int
    text: str
    previous: str | None = None


def _check(cancel: Event) -> None:
    if cancel.is_set():
        raise ProviderError("작업을 중단했습니다.")


# This fixed UI Automation client receives only data via stdin. No generated code,
# keystrokes to the active application, or user-supplied PowerShell commands.
_UIA = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
$req = [Console]::ReadLine() | ConvertFrom-Json
$root = [System.Windows.Automation.AutomationElement]::RootElement
$scope = [System.Windows.Automation.TreeScope]
$element = [System.Windows.Automation.AutomationElement]
$all = [System.Windows.Automation.Condition]::TrueCondition
function Find-ControlById($parent, $id) {
    $match = [System.Windows.Automation.PropertyCondition]::new($element::AutomationIdProperty, $id)
    return $parent.FindFirst($scope::Descendants, $match)
}
function Test-Display($item) {
    $h = [IntPtr]$item.Current.NativeWindowHandle
    return ($h -ne [IntPtr]::Zero -and
        [System.Windows.Forms.Screen]::FromHandle($h).DeviceName -eq $req.display -and
        -not $item.Current.IsOffscreen)
}
$deadline = [DateTime]::UtcNow.AddSeconds(8)
do {
    foreach ($win in $root.FindAll($scope::Children, $all)) {
        try {
            if (-not (Test-Display $win)) { continue }
            $proc = Get-Process -Id $win.Current.ProcessId
            if ($req.mode -eq 'edge') {
                if ($proc.ProcessName -ne 'msedge' -or $req.old -contains $win.Current.NativeWindowHandle) { continue }
                $type = [System.Windows.Automation.ControlType]::Edit
                $condition = [System.Windows.Automation.PropertyCondition]::new($element::ControlTypeProperty, $type)
                foreach ($edit in $win.FindAll($scope::Descendants, $condition)) {
                    if ($edit.Current.ClassName -ne 'OmniboxViewViews') { continue }
                    $value = $edit.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value
                    if ($value.TrimEnd('/') -ceq $req.url.TrimEnd('/') -or
                        $value.TrimEnd('/') -ceq $req.url.Substring(8).TrimEnd('/')) {
                        [Console]::WriteLine('edge-ok')
                        exit 0
                    }
                }
            } elseif ($proc.ProcessName -in @('CalculatorApp','Calculator','ApplicationFrameHost')) {
                if ($req.old -contains $win.Current.NativeWindowHandle) { continue }
                $display = Find-ControlById $win 'CalculatorResults'
                if ($null -eq $display) { continue }
                $owner = Get-Process -Id $display.Current.ProcessId
                if ($owner.ProcessName -notin @('CalculatorApp','Calculator')) { continue }
                $target = $win
                break
            }
        } catch { continue }
    }
    if ($null -ne $target) { break }
    Start-Sleep -Milliseconds 120
} while ([DateTime]::UtcNow -lt $deadline)
if ($null -eq $target) { exit 2 }
foreach ($id in $req.buttons) {
    [Console]::WriteLine('ready')
    if ([Console]::ReadLine() -ne 'next') { exit 6 }
    if (-not (Test-Display $target)) { exit 3 }
    $button = Find-ControlById $target $id
    if ($null -eq $button -or -not $button.Current.IsEnabled -or $button.Current.IsOffscreen) { exit 4 }
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Start-Sleep -Milliseconds 90
}
Start-Sleep -Milliseconds 180
if (-not (Test-Display $target)) { exit 5 }
[Console]::WriteLine((Find-ControlById $target 'CalculatorResults').Current.Name)
"""


def _run_uia(system: Path, request: dict, cancel: Event, paused: Event, script=_UIA,
             timeout=20) -> str:
    _check(cancel)
    shell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    with subprocess.Popen(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        replies = Queue()

        def read_output():
            for line in process.stdout:
                replies.put(line.decode("utf-8-sig", errors="replace").strip())
            replies.put(None)

        reader = Thread(target=read_output, daemon=True)
        reader.start()
        result = ""
        deadline = monotonic() + timeout
        try:
            process.stdin.write((json.dumps(request) + "\n").encode("ascii"))
            process.stdin.flush()
            while True:
                _check(cancel)
                if paused.is_set():
                    deadline = monotonic() + timeout
                    cancel.wait(0.05)
                    continue
                if monotonic() >= deadline:
                    raise ProviderError("Windows 앱의 응답이 늦어 작업 확인을 중단했습니다.")
                try:
                    line = replies.get(timeout=0.05)
                except Empty:
                    continue
                if line is None:
                    break
                if line == "ready":
                    while paused.is_set() and not cancel.wait(0.05):
                        deadline = monotonic() + timeout
                    _check(cancel)
                    process.stdin.write(b"next\n")
                    process.stdin.flush()
                else:
                    result = line
            if process.wait(timeout=1):
                if script == NAVIGATE:
                    raise ProviderError("대상 창이나 요소를 확인하지 못했습니다. 이름, 위치와 접근성 지원을 확인하세요.")
                raise ProviderError("선택한 모니터에서 새 창과 접근성 요소를 확인할 수 없습니다.")
            return result
        finally:
            if process.poll() is None:
                process.kill()
            reader.join(timeout=1)


def matches_result(text: str, expected: Decimal) -> bool:
    number = re.search(r"[-−]?\d[\d.,\s]*$", text.strip())
    if not number:
        return False
    try:
        actual = Decimal(number.group().replace(",", "").replace(" ", "").replace("−", "-"))
        return abs(actual - expected) <= max(abs(expected), Decimal(1)) * Decimal("1e-12")
    except InvalidOperation:
        return False


class WindowsDesktop:
    def __init__(self) -> None:
        self.note: Note | None = None
        self.paused = Event()
        self._editor = FocusedEditor()
        if sys.platform != "win32":
            return
        self._system = Path(os.environ["SystemRoot"]) / "System32"
        self._api = api = self._editor._api
        api.IsWindowVisible.argtypes = [W.HWND]
        api.IsWindowVisible.restype = W.BOOL
        api.IsIconic.argtypes = [W.HWND]
        api.GetWindow.argtypes = [W.HWND, W.UINT]
        api.GetWindow.restype = W.HWND
        api.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
        api.GetParent.argtypes = [W.HWND]
        api.GetParent.restype = W.HWND
        api.IsChild.argtypes = [W.HWND, W.HWND]
        api.IsChild.restype = W.BOOL
        api.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
        api.MonitorFromWindow.restype = W.HANDLE
        api.GetMonitorInfoW.argtypes = [W.HANDLE, C.c_void_p]
        api.GetMonitorInfoW.restype = W.BOOL

    def _before_action(self, cancel: Event) -> None:
        while self.paused.is_set():
            if cancel.wait(0.05):
                break
        _check(cancel)

    def _windows(self, parent=None) -> list[int]:
        result = []
        callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

        @callback
        def append(handle, _):
            if self._api.IsWindowVisible(handle):
                result.append(handle)
            return True

        if parent:
            self._api.EnumChildWindows(W.HWND(parent), append, 0)
        else:
            self._api.EnumWindows(append, 0)
        return result

    def _display(self, window: int) -> str:
        class Info(C.Structure):
            _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT),
                        ("flags", W.DWORD), ("device", W.WCHAR * 32)]
        info = Info(size=C.sizeof(Info))
        monitor = self._api.MonitorFromWindow(window, 0)
        if not monitor or not self._api.GetMonitorInfoW(monitor, C.byref(info)):
            raise ProviderError("대상 창의 모니터를 확인하지 못했습니다.")
        return info.device

    def _pid(self, handle: int) -> int:
        pid = W.DWORD()
        self._api.GetWindowThreadProcessId(handle, C.byref(pid))
        return pid.value

    def title(self, handle):
        buf = C.create_unicode_buffer(1024)
        self._api.GetWindowTextW(handle, buf, len(buf))
        return buf.value

    def _class(self, handle: int) -> str:
        buffer = C.create_unicode_buffer(128)
        self._api.GetClassNameW(handle, buffer, len(buffer))
        return buffer.value.casefold()

    def _read_note(self, note: Note, display: str) -> str:
        if (self._pid(note.window) != note.pid or self._pid(note.field) != note.pid
                or not self._api.IsChild(note.window, note.field)
                or not self._api.IsWindowVisible(note.field)
                or self._display(note.window).casefold() != display.casefold()
                or self._api.GetWindowLongW(note.field, -16) & (0x20 | 0x800)):
            raise ProviderError("처음 연 메모장과 모니터를 확인할 수 없습니다.")
        size = self._editor._send(note.field, 0x000E)  # WM_GETTEXTLENGTH
        if size is None or size > 64000:
            raise ProviderError("메모장 내용을 확인할 수 없습니다.")
        buf = C.create_unicode_buffer(size + 2)
        length = self._editor._send(note.field, 0x000D, len(buf), C.addressof(buf))
        if length is None or length != size:
            raise ProviderError("메모장 읽기 중 내용이 변경되었습니다.")
        return buf.value.replace("\r\n", "\n").replace("\r", "\n")

    def _open_note(self, display: str, cancel: Event) -> str:
        self._before_action(cancel)
        process = subprocess.Popen([str(self._system / "notepad.exe")])
        deadline = monotonic() + 6
        while monotonic() < deadline:
            self._before_action(cancel)
            for window in self._windows():
                if self._pid(window) != process.pid or self._class(window) != "notepad":
                    continue
                for field in self._windows(window):
                    if self._class(field) not in ("edit", "richeditd2dpt", "richedit50w"):
                        continue
                    note = Note(window, field, process.pid, "")
                    if self._read_note(note, display) == "":
                        self.note = note
                        return "새 빈 메모장을 확인했습니다."
            cancel.wait(0.1)
        raise ProviderError("새 메모장의 빈 입력란을 확인하지 못했습니다. 기존 문서는 그대로 두었습니다.")

    def _edit_note(self, step: Step, display: str, cancel: Event) -> str:
        note = self.note
        if note is None:
            raise ProviderError("이 세션에서 연 메모장이 없거나 내용이 달라졌습니다.")
        undo = step.kind == Kind.UNDO
        if undo and note.previous is None:
            raise ProviderError("이 메모장에서 되돌릴 수 있는 입력이 없습니다.")
        addition = step.value.replace("\r\n", "\n").replace("\r", "\n")
        expected = note.previous if undo else note.text + addition
        if len(expected.encode("utf-16-le")) > 60000:
            raise ProviderError("이 메모는 자동으로 편집하기에 너무 깁니다.")
        self._before_action(cancel)
        if self._read_note(note, display) != note.text:
            raise ProviderError("대기 중에 문서가 변경되었습니다.")
        newline = "\r\n" if self._class(note.field) == "edit" else "\r"
        end = len(note.text.replace("\n", newline).encode("utf-16-le")) // 2
        start = len(expected.replace("\n", newline).encode("utf-16-le")) // 2 if undo else end
        if self._editor._send(note.field, 0x00B1, start, end) is None:  # EM_SETSEL
            raise ProviderError("메모장 입력 위치를 확인할 수 없습니다.")
        if self._read_note(note, display) != note.text:
            raise ProviderError("입력 직전에 문서가 변경되었습니다.")
        left, right = W.DWORD(), W.DWORD()
        if (self._editor._send(note.field, 0x00B0, C.addressof(left), C.addressof(right)) is None
                or (left.value, right.value) != (start, end)):
            raise ProviderError("메모장의 선택 범위가 바뀌어 입력을 중지했습니다.")
        _check(cancel)
        if self.paused.is_set():
            raise ProviderError("입력 직전에 일시정지되어 문서를 다시 확인해야 합니다.")
        text = C.create_unicode_buffer("" if undo else addition.replace("\n", "\r\n"))
        sent = self._editor._send(note.field, 0x00C2, 1, C.addressof(text))
        if sent is None or self._read_note(note, display) != expected:
            raise ProviderError("입력 결과를 확인하지 못했습니다. 메모장을 확인하세요.")
        self.note = Note(note.window, note.field, note.pid, expected, None if undo else note.text)
        return "마지막 메모 입력을 되돌렸습니다." if undo else "메모장에 추가한 내용을 확인했습니다."

    def inspect_window(self, display, cancel):
        if sys.platform != "win32":
            return None, None
        try:
            request = target(self, Step(Kind.READ), display)
        except ProviderError:
            return None, None
        try:
            data = _run_uia(self._system, dict(request, mode="inspect"), cancel,
                            self.paused, NAVIGATE, timeout=4)
            rows = json.loads(data)
        except (ProviderError, OSError, ValueError):
            rows = []
        return window_key(request), {"title": request["title"], "controls": rows}

    def _navigation_target(self, step, display):
        request = target(self, step, display)
        if step.window is not None and step.window != window_key(request):
            raise ProviderError("계획을 세운 뒤 대상 창이 바뀌었습니다. 화면을 확인하고 다시 요청하세요.")
        return request

    def navigation_needs_approval(self, step):
        if step.kind == Kind.PRESS:
            return not ordinary_button(step.value)
        if step.kind == Kind.FILL:
            label, _, text = step.value.partition("\n")
            return not ordinary_field(label, text)
        return False

    def prepare_button(self, step, display, cancel):
        if sys.platform != "win32" or step.kind not in (Kind.PRESS, Kind.FILL):
            raise ProviderError("Windows에서만 버튼을 확인할 수 있습니다.")
        request = self._navigation_target(step, display)
        key = _run_uia(self._system, dict(request, probe=True), cancel, self.paused, NAVIGATE)
        return button_review(request, key)

    def _navigate(self, step, display, cancel, approved):
        request = self._navigation_target(step, display)
        if step.kind in (Kind.PRESS, Kind.FILL) and not self.navigation_needs_approval(step):
            request["ordinary"] = True
        elif step.kind in (Kind.PRESS, Kind.FILL):
            if not approved or not approved.binding:
                raise ProviderError("화면을 조작하려면 먼저 승인하세요.")
            _, key = json.loads(approved.binding)
            if approved != button_review(request, key):
                raise ProviderError("승인한 창 또는 요소가 바뀌었습니다.")
            request["identity"] = key
        self._before_action(cancel)
        outcome = _run_uia(self._system, request, cancel, self.paused, NAVIGATE)
        expected = {Kind.SWITCH: "focused", Kind.TAB: "selected", Kind.SELECT: "selected", Kind.EXPAND: "expanded",
                    Kind.SCROLL: "scrolled", Kind.PRESS: "invoked", Kind.FILL: "filled"}
        if outcome != expected[step.kind] or (
                step.kind == Kind.SWITCH and self._api.GetForegroundWindow() != request["hwnd"]):
            raise ProviderError("Windows에서 조작 결과를 확인할 수 없습니다.")
        if step.kind == Kind.FILL:
            return f"{step.label} · {request['value']}"
        label = {"up": "위로", "down": "아래로"}.get(step.value, step.value)
        return f"{step.label} · {label}"

    def review(self, step: Step) -> Review | None:
        if step.kind == Kind.EDGE:
            validate_address(step.value)
            return Review("웹 주소 전송 및 열기", "Microsoft Edge", step.value)
        if step.kind == Kind.UNDO:
            note = self.note
            if note is None or note.previous is None:
                raise ProviderError("되돌릴 수 있는 마지막 메모 입력이 없습니다.")
            return Review("마지막 추가 내용 제거", f"메모장 창 {note.window}", note.text[len(note.previous):])
        return None

    def perform(self, step: Step, display: str, cancel: Event, approved: Review | None) -> str:
        if sys.platform != "win32":
            raise ProviderError("Windows 10·11에서 데스크톱 명령을 실행할 수 있습니다.")
        if not display:
            raise ProviderError("선택한 Windows 모니터의 이름을 확인할 수 없습니다.")
        if re.fullmatch(r"DISPLAY[0-9]+", display, re.I):
            display = "\\\\.\\" + display
        if step.kind in VISUAL:
            return self._navigate(step, display, cancel, approved)
        if self.review(step) != approved:
            raise ProviderError("승인한 대상이나 내용이 달라졌습니다.")
        self._before_action(cancel)
        if step.kind == Kind.NOTE:
            return self._open_note(display, cancel)
        if step.kind in (Kind.APPEND, Kind.UNDO):
            return self._edit_note(step, display, cancel)
        request = {"old": self._windows(), "display": display}
        if step.kind == Kind.CALCULATE:
            left, op, right, expected = calculation(step.value)
            ids = {"+": "plusButton", "-": "minusButton", "*": "multiplyButton", "/": "divideButton"}
            buttons = ["clearButton", *("num" + c + "Button" for c in left), ids[op],
                       *("num" + c + "Button" for c in right), "equalButton"]
            request.update(mode="calc", buttons=buttons)
            self._before_action(cancel)
            subprocess.Popen([str(self._system / "calc.exe")])
            text = _run_uia(self._system, request, cancel, self.paused)
            if not matches_result(text, expected):
                raise ProviderError("계산기 표시값을 검증하지 못했습니다.")
            return f"{step.value} = {expected}"
        if step.kind == Kind.EDGE:
            for name in ("ProgramFiles(x86)", "ProgramFiles"):
                if name not in os.environ:
                    continue
                binary = Path(os.environ[name]) / "Microsoft/Edge/Application/msedge.exe"
                if binary.is_file():
                    request.update(mode="edge", url=step.value)
                    self._before_action(cancel)
                    subprocess.Popen([str(binary), "--new-window", step.value])
                    if _run_uia(self._system, request, cancel, self.paused) == "edge-ok":
                        return "Edge 주소 표시줄에서 요청한 주소를 확인했습니다."
                    break
            raise ProviderError("Edge 설치 위치 또는 새 창의 주소를 확인하지 못했습니다.")
        raise ProviderError("지원되지 않는 작업입니다.")
