"""Windows hotkeys. Solo taps are observed and never swallowed."""

import ctypes
import sys
import time
from collections.abc import Callable
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter

from .shortcuts import HoldTracker, Shortcut, TapTracker

WM_HOTKEY = 0x0312
WM_SOLO_TAP = 0x8000 + 0x5A
MOD_NOREPEAT = 0x4000
WH_KEYBOARD_LL = 13
KEY_DOWN_MESSAGES = (0x0100, 0x0104)
KEY_UP_MESSAGES = (0x0101, 0x0105)
LLKHF_INJECTED = 0x10


class KeyEvent(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class WindowsHotkeys(QAbstractNativeEventFilter):
    def __init__(self, window: int) -> None:
        super().__init__()
        self.window = window
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._combinations: list[int] = []
        self._next_id = 0x100
        self._hook = None
        self._tracker = TapTracker({})
        self._hold: tuple[HoldTracker, int, int] | None = None
        self._user32 = None
        if sys.platform == "win32":
            self._load_windows_api()

    def _load_windows_api(self) -> None:
        self._user32 = user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        hook_proc = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
        )
        user32.RegisterHotKey.argtypes = (
            wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT
        )
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.UnregisterHotKey.restype = wintypes.BOOL
        user32.SetWindowsHookExW.argtypes = (
            ctypes.c_int, hook_proc, wintypes.HINSTANCE, wintypes.DWORD
        )
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.UnhookWindowsHookEx.argtypes = (wintypes.HANDLE,)
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.CallNextHookEx.argtypes = (
            wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
        )
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.PostMessageW.argtypes = (
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        )
        user32.PostMessageW.restype = wintypes.BOOL
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        self._module = kernel32.GetModuleHandleW(None)
        self._hook_proc = hook_proc(self._keyboard_hook)

    def configure(
        self, bindings: list[tuple[Shortcut, Callable[[], None]]],
        hold: tuple[Shortcut, Callable[[], None], Callable[[], None]] | None = None,
    ) -> list[str]:
        self.clear()
        if self._user32 is None:
            return ["전역 단축키는 Windows에서만 작동합니다. 이 창의 버튼을 사용할 수 있습니다."]

        issues = []
        solo = {}
        for shortcut, callback in bindings:
            token = self._next_id
            self._next_id += 1
            if not shortcut.modifiers:
                solo[token] = shortcut
            elif self._user32.RegisterHotKey(
                self.window, token, int(shortcut.modifiers) | MOD_NOREPEAT, shortcut.virtual_key
            ):
                self._combinations.append(token)
            else:
                issues.append(f"{shortcut.label} 등록 실패 · 다른 단축키를 선택하세요.")
                continue
            self._callbacks[token] = callback

        if hold:
            binding, pressed, released = hold
            start, end = self._next_id, self._next_id + 1
            self._next_id += 2
            self._callbacks.update({start: pressed, end: released})
            self._hold = HoldTracker(binding), start, end
        if solo or hold:
            self._tracker = TapTracker(solo)
            self._hook = self._user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, self._hook_proc, self._module, 0
            )
            if not self._hook:
                for token in solo:
                    self._callbacks.pop(token, None)
                if self._hold is not None:
                    _, start, end = self._hold
                    self._callbacks.pop(start, None)
                    self._callbacks.pop(end, None)
                    self._hold = None
                issues.append("단독 키 또는 누르고 있기 등록 실패 · 조합키 토글이나 화면 버튼을 사용하세요.")
        return issues

    def clear(self) -> None:
        self._callbacks.clear()
        self._hold = None
        if self._user32 is None:
            return
        if self._hook:
            self._user32.UnhookWindowsHookEx(self._hook)
            self._hook = None
        for token in self._combinations:
            self._user32.UnregisterHotKey(self.window, token)
        self._combinations.clear()
        self._tracker = TapTracker({})

    def nativeEventFilter(self, event_type, message):
        if self._user32 is None or event_type not in (
            b"windows_generic_MSG", b"windows_dispatcher_MSG"
        ):
            return False, 0
        event = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
        if event.hwnd == self.window and event.message in (WM_HOTKEY, WM_SOLO_TAP):
            callback = self._callbacks.get(int(event.wParam))
            if callback is not None:
                callback()
                return True, 0
        return False, 0

    def _keyboard_hook(self, code: int, event_type: int, address: int) -> int:
        if code >= 0 and event_type in KEY_DOWN_MESSAGES + KEY_UP_MESSAGES:
            event = ctypes.cast(address, ctypes.POINTER(KeyEvent)).contents
            if not event.flags & LLKHF_INJECTED:
                down = event_type in KEY_DOWN_MESSAGES
                token = self._tracker.key_event(
                    event.vkCode, down, time.monotonic()
                )
                if token is not None:
                    self._user32.PostMessageW(self.window, WM_SOLO_TAP, token, 0)
                if self._hold:
                    hold, start, end = self._hold
                    transition = hold.key_event(event.vkCode, down)
                    if transition is not None:
                        self._user32.PostMessageW(self.window, WM_SOLO_TAP, start if transition else end, 0)
        return self._user32.CallNextHookEx(None, code, event_type, address)
