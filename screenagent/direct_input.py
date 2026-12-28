"""Send a single bounded input operation to a current, visible Windows target."""

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import os
import sys

from .direct_actions import KEYS, UNSUPPORTED_TARGET
from .transport import ProviderError
from .windows_data import _GuiThreadInfo


class MonitorInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("rect", W.RECT), ("work", W.RECT),
                ("flags", W.DWORD), ("device", W.WCHAR * 32)]


class MouseInput(C.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG), ("data", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class KeyInput(C.Structure):
    _fields_ = [("key", W.WORD), ("scan", W.WORD), ("flags", W.DWORD), ("time", W.DWORD),
                ("extra", C.c_size_t)]


class InputData(C.Union):
    _fields_ = [("mouse", MouseInput), ("keyboard", KeyInput)]


class Input(C.Structure):
    _fields_ = [("kind", W.DWORD), ("data", InputData)]


@dataclass(frozen=True)
class Target:
    x: int
    y: int
    window: int
    process: int
    title: str
    child: int


_BLOCKED = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe",
    "conhost.exe", "mmc.exe", "regedit.exe", "taskmgr.exe", "credentialuibroker.exe", "consent.exe",
}


class WindowsInput:
    def __init__(self, desktop):
        if sys.platform != "win32":
            raise ProviderError("마우스·키보드 직접 조작은 Windows에서 실행하세요.")
        self.desktop = desktop
        self.api = api = desktop._api
        self.kernel = kernel = C.WinDLL("kernel32", use_last_error=True)
        api.WindowFromPoint.argtypes = [W.POINT]
        api.WindowFromPoint.restype = W.HWND
        api.GetCursorPos.argtypes = [C.POINTER(W.POINT)]
        api.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
        api.GetAncestor.argtypes = [W.HWND, W.UINT]
        api.GetAncestor.restype = W.HWND
        api.SetForegroundWindow.argtypes = [W.HWND]
        api.SetForegroundWindow.restype = W.BOOL
        api.SetCursorPos.argtypes = [C.c_int, C.c_int]
        api.GetAsyncKeyState.argtypes = [C.c_int]
        api.GetAsyncKeyState.restype = C.c_short
        api.SendInput.argtypes = [W.UINT, C.POINTER(Input), C.c_int]
        api.SendInput.restype = W.UINT
        kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        kernel.OpenProcess.restype = W.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
        kernel.CloseHandle.argtypes = [W.HANDLE]

    def _monitor(self, name):
        if name.upper().startswith("DISPLAY"):
            name = "\\\\.\\" + name
        found = []
        callback = C.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, C.POINTER(W.RECT), W.LPARAM)

        @callback
        def find(handle, _, rect, data):
            monitor = MonitorInfo(size=C.sizeof(MonitorInfo))
            if self.api.GetMonitorInfoW(handle, C.byref(monitor)) and monitor.device.casefold() == name.casefold():
                found.append(monitor.rect)
            return True

        self.api.EnumDisplayMonitors(None, None, find, 0)
        if len(found) != 1:
            raise ProviderError("선택한 화면의 실제 픽셀 범위를 확인할 수 없습니다.")
        return found[0]

    def _process_name(self, pid):
        handle = self.kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            raise ProviderError("조작할 앱의 프로세스를 읽을 수 없습니다.")
        try:
            buf = C.create_unicode_buffer(32768)
            length = W.DWORD(len(buf))
            if not self.kernel.QueryFullProcessImageNameW(handle, 0, buf, C.byref(length)):
                raise ProviderError("조작할 앱의 실행 파일을 확인할 수 없습니다.")
            return os.path.basename(buf.value).casefold()
        finally:
            self.kernel.CloseHandle(handle)

    def target(self, action, display, size):
        rect = self._monitor(display)
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if (width, height) != size:
            raise ProviderError("캡처 크기와 Windows 화면 크기가 다릅니다. 위치 안내를 사용하세요.")
        x = rect.left + action.x * width // 1000
        y = rect.top + action.y * height // 1000
        return self.target_at(x, y)

    def target_at(self, x, y):
        child = self.api.WindowFromPoint(W.POINT(x, y))
        window = self.api.GetAncestor(child, 2) if child else None
        if not window:
            raise ProviderError("해당 위치에서 조작할 창을 찾지 못했습니다.")
        pid, title = self.desktop._pid(window), self.desktop.title(window)
        if (not pid or pid == os.getpid() or not title or UNSUPPORTED_TARGET.search(title)
                or self.desktop._class(window).casefold() in ("shell_traywnd", "shell_secondarytraywnd")
                or self._process_name(pid) in _BLOCKED):
            raise ProviderError("이 창에는 직접 마우스·키보드 입력을 보낼 수 없습니다.")
        return Target(x, y, window, pid, title, child)

    def flash_target(self, kind, display):
        focus = self.focus()
        point = W.POINT()
        if kind == "keyboard_text":
            bounds = W.RECT()
            if not focus or not focus[1] or not self.api.GetWindowRect(focus[1], C.byref(bounds)):
                raise ProviderError("입력란에 커서를 둔 채 타이핑을 요청하세요.")
            point.x, point.y = (bounds.left + bounds.right) // 2, (bounds.top + bounds.bottom) // 2
        elif not self.api.GetCursorPos(C.byref(point)):
            raise ProviderError("마우스 포인터 위치를 확인할 수 없습니다.")
        screen = self._monitor(display)
        if not (screen.left <= point.x < screen.right and screen.top <= point.y < screen.bottom):
            raise ProviderError("FlashPath 조작 지점이 관찰 중인 모니터 밖에 있습니다.")
        target = self.target_at(point.x, point.y)
        if kind == "keyboard_text" and (focus[0] != target.window or focus[1] != target.child):
            raise ProviderError("현재 활성 입력 위치를 확인할 수 없습니다.")
        return target, focus

    def flash_role(self, kind, target):
        field = target.child
        name = self.desktop._class(field)
        if name == "edit" or name.startswith("richedit"):
            style = self.api.GetWindowLongW(field, -16)
            if style & 0x20 or self.desktop._editor._send(field, 0x00D2) != 0:
                raise ProviderError("암호 입력란에서는 FlashPath를 사용할 수 없습니다.")
            if kind == "keyboard_text" and style & 0x800:
                raise ProviderError("읽기 전용 입력란에는 타이핑할 수 없습니다.")
            return "field"
        if name in ("systabcontrol32", "scrollbar"):
            return "tab" if name == "systabcontrol32" else "scrollbar"
        return "other"

    def focus(self):
        info = _GuiThreadInfo(cbSize=C.sizeof(_GuiThreadInfo))
        if self.api.GetGUIThreadInfo(0, C.byref(info)):
            return info.active, info.focus
        return None

    def _keyboard_input(self, target, kind, argument, focus, approved):
        current = self.focus()
        if approved and current and current[0] and self.desktop._pid(current[0]) == os.getpid():
            self.api.SetForegroundWindow(target.window)
            current = self.focus()
        if not focus or current != focus or current[0] != target.window or not current[1]:
            raise ProviderError("키보드 입력 전에 활성 창이나 입력 위치가 바뀌었습니다.")
        field = current[1]
        style = self.api.GetWindowLongW(field, -16)
        field_class = self.desktop._class(field)
        if (field_class == "edit" or field_class.startswith("richedit")) and (
                style & 0x20 or self.desktop._editor._send(field, 0x00D2) != 0):
            raise ProviderError("암호 입력란에는 직접 입력할 수 없습니다.")
        if kind == "keyboard_key":
            key = KEYS[argument]
            extended = 1 if 0x21 <= key <= 0x2E else 0
            return [Input(1, InputData(keyboard=KeyInput(key, 0, flags, 0, 0)))
                    for flags in (extended, extended | 2)]
        values = argument.encode("utf-16-le")
        return [Input(1, InputData(keyboard=KeyInput(0, values[i] | values[i + 1] << 8, flags, 0, 0)))
                for i in range(0, len(values), 2) for flags in (4, 6)]

    def edit_value(self, target, focus):
        """Read only an identified, writable native text field for local verification."""
        if not focus or focus != self.focus() or focus != (target.window, target.child):
            return None
        field = target.child
        if self.flash_role("keyboard_text", target) != "field":
            return None
        editor = self.desktop._editor
        length = editor._send(field, 0x000E)
        if length is None or length > 4096:
            return None
        text = C.create_unicode_buffer(length + 1)
        if editor._send(field, 0x000D, len(text), C.addressof(text)) != length:
            return None
        start, end = W.DWORD(), W.DWORD()
        if editor._send(field, 0x00B0, C.addressof(start), C.addressof(end)) is None:
            return None
        return C.string_at(C.addressof(text), length * 2), start.value, end.value

    def window_region(self, display, focused, size):
        if not focused or not focused[0]:
            return None
        hwnd = focused[0]
        pid = self.desktop._pid(hwnd)
        if not pid or pid == os.getpid():
            return None
        screen = self._monitor(display)
        rect = W.RECT()
        if (size != (screen.right - screen.left, screen.bottom - screen.top)
                or not self.api.GetWindowRect(hwnd, C.byref(rect))):
            return None
        left, top = max(rect.left, screen.left), max(rect.top, screen.top)
        right, bottom = min(rect.right, screen.right), min(rect.bottom, screen.bottom)
        w, h = right - left, bottom - top
        if w < 120 or h < 80 or w * h >= 0.80 * size[0] * size[1]:
            return None
        return left - screen.left, top - screen.top, w, h

    def perform(self, kind, action, target, focus, approved, cancel):
        if self.target_at(target.x, target.y) != target:
            raise ProviderError("마우스·키보드 입력 직전에 대상 창이 바뀌었습니다.")
        if any(self.api.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4, 0x10, 0x11, 0x12, 0x5B, 0x5C)):
            raise ProviderError("입력 장치를 조작 중이어서 직접 입력을 멈췄습니다.")
        if kind.startswith("keyboard_"):
            inputs = self._keyboard_input(target, kind, action.argument, focus, approved)
        else:
            if not self.api.SetCursorPos(target.x, target.y):
                raise ProviderError("대상 위치로 마우스를 이동할 수 없습니다.")
            if self.target_at(target.x, target.y) != target:
                raise ProviderError("마우스 이동 후 대상 위치가 바뀌었습니다.")
            if kind == "mouse_scroll":
                events = [(0x0800, (120 if action.argument == "up" else -120) * action.ticks)]
            else:
                flags = (0x08, 0x10) if action.argument == "right" else (0x02, 0x04)
                events = [(flag, 0) for flag in flags] * (2 if action.argument == "double" else 1)
            inputs = [Input(0, InputData(mouse=MouseInput(0, 0, data & 0xffffffff, flag, 0, 0)))
                      for flag, data in events]
        if cancel.is_set() or self.desktop.paused.is_set():
            raise ProviderError("직접 입력이 취소되었습니다.")
        events = (Input * len(inputs))(*inputs)
        if self.api.SendInput(len(events), events, C.sizeof(Input)) != len(events):
            raise ProviderError("Windows에서 직접 입력을 완료하지 못했습니다. 화면을 확인하세요.")
