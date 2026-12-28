"""Current-user key storage and focused, native Windows text editing."""

import ctypes as C
import os
import sys
from ctypes import wintypes as W
from dataclasses import dataclass

_CREDENTIALS = {
    "gemini": "Screenagent/Gemini", "nvidia": "Screenagent/NVIDIA",
    "openai": "Screenagent/OpenAI", "claude": "Screenagent/Claude",
}
_ERROR_NOT_FOUND = 1168


class _Credential(C.Structure):
    _fields_ = [
        ("Flags", W.DWORD), ("Type", W.DWORD), ("TargetName", W.LPWSTR),
        ("Comment", W.LPWSTR), ("LastWritten", W.FILETIME), ("CredentialBlobSize", W.DWORD),
        ("CredentialBlob", C.POINTER(C.c_ubyte)), ("Persist", W.DWORD),
        ("AttributeCount", W.DWORD), ("Attributes", C.c_void_p),
        ("TargetAlias", W.LPWSTR), ("UserName", W.LPWSTR),
    ]


def read_key(provider: str) -> str:
    if sys.platform != "win32":
        return ""
    api = C.WinDLL("advapi32", use_last_error=True)
    pointer = C.POINTER(_Credential)()
    api.CredReadW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(C.POINTER(_Credential))]
    api.CredReadW.restype = W.BOOL
    api.CredFree.argtypes = [C.c_void_p]
    api.CredFree.restype = None
    if not api.CredReadW(_CREDENTIALS[provider], 1, 0, C.byref(pointer)):
        if C.get_last_error() == _ERROR_NOT_FOUND:
            return ""
        raise RuntimeError("Windows 자격 증명 저장소를 읽을 수 없습니다.")
    try:
        record = pointer.contents
        return C.string_at(record.CredentialBlob, record.CredentialBlobSize).decode("utf-8")
    finally:
        api.CredFree(pointer)


def store_key(provider: str, key: str) -> None:
    if sys.platform != "win32":
        raise RuntimeError("Windows에서만 API 키를 저장할 수 있습니다.")
    api = C.WinDLL("advapi32", use_last_error=True)
    if not key:
        api.CredDeleteW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD]
        api.CredDeleteW.restype = W.BOOL
        if not api.CredDeleteW(_CREDENTIALS[provider], 1, 0) and C.get_last_error() != _ERROR_NOT_FOUND:
            raise RuntimeError("Windows 자격 증명을 삭제할 수 없습니다.")
        return
    blob = bytearray(key.encode("utf-8"))
    buffer = (C.c_ubyte * len(blob)).from_buffer(blob)
    record = _Credential()
    record.Type = 1  # CRED_TYPE_GENERIC
    record.TargetName = _CREDENTIALS[provider]
    record.CredentialBlobSize = len(blob)
    record.CredentialBlob = buffer
    record.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE, for this user
    record.UserName = "Screenagent"
    api.CredWriteW.argtypes = [C.POINTER(_Credential), W.DWORD]
    api.CredWriteW.restype = W.BOOL
    try:
        if not api.CredWriteW(C.byref(record), 0):
            raise RuntimeError("Windows 자격 증명을 저장할 수 없습니다.")
    finally:
        blob[:] = bytes(len(blob))


class _GuiThreadInfo(C.Structure):
    _fields_ = [
        ("cbSize", W.DWORD), ("flags", W.DWORD), ("active", W.HWND), ("focus", W.HWND),
        ("capture", W.HWND), ("menu", W.HWND), ("size", W.HWND), ("caret", W.HWND),
        ("caretRect", W.RECT),
    ]


@dataclass(frozen=True)
class EditTarget:
    window: int
    field: int
    thread: int
    process: int
    selection: tuple[int, int]


class FocusedEditor:
    """Insert text only into a verified, writable Win32 edit control."""

    def __init__(self) -> None:
        self._api = None
        if sys.platform != "win32":
            return
        api = self._api = C.WinDLL("user32", use_last_error=True)
        api.GetForegroundWindow.restype = W.HWND
        api.GetGUIThreadInfo.argtypes = [W.DWORD, C.POINTER(_GuiThreadInfo)]
        api.GetGUIThreadInfo.restype = W.BOOL
        api.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
        api.GetWindowThreadProcessId.restype = W.DWORD
        api.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
        api.GetClassNameW.restype = C.c_int
        api.GetWindowLongW.argtypes = [W.HWND, C.c_int]
        api.GetWindowLongW.restype = W.LONG
        api.SendMessageTimeoutW.argtypes = [
            W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, C.POINTER(C.c_size_t),
        ]
        api.SendMessageTimeoutW.restype = C.c_ssize_t

    def current(self) -> EditTarget | None:
        api = self._api
        if api is None:
            return None
        window = api.GetForegroundWindow()
        info = _GuiThreadInfo(cbSize=C.sizeof(_GuiThreadInfo))
        if not window or not api.GetGUIThreadInfo(0, C.byref(info)) or info.active != window:
            return None
        field = info.focus
        if not field:
            return None
        process = W.DWORD()
        thread = api.GetWindowThreadProcessId(field, C.byref(process))
        if not thread or process.value == os.getpid():
            return None
        name = C.create_unicode_buffer(128)
        api.GetClassNameW(field, name, len(name))
        kind = name.value.casefold()
        if kind != "edit" and not kind.startswith("richedit"):
            return None
        style = api.GetWindowLongW(field, -16)  # GWL_STYLE
        if style & (0x0020 | 0x0800):  # ES_PASSWORD | ES_READONLY
            return None
        if self._send(field, 0x00D2) != 0:  # EM_GETPASSWORDCHAR
            return None
        start = W.DWORD()
        end = W.DWORD()
        if self._send(field, 0x00B0, C.addressof(start), C.addressof(end)) is None:  # EM_GETSEL
            return None
        if api.GetForegroundWindow() != window:
            return None
        return EditTarget(window, field, thread, process.value, (start.value, end.value))

    def insert(self, target: EditTarget | None, text: str) -> bool:
        if (target is None or target.selection[0] != target.selection[1]
                or not text.strip() or "\0" in text or self.current() != target):
            return False
        value = C.create_unicode_buffer(text)
        return self._send(target.field, 0x00C2, 1, C.addressof(value)) is not None  # EM_REPLACESEL

    def _send(self, window: int, message: int, wparam: int = 0, lparam: int = 0) -> int | None:
        result = C.c_size_t()
        status = self._api.SendMessageTimeoutW(
            window, message, wparam, lparam, 0x0002 | 0x0020, 100, C.byref(result)
        )
        return result.value if status else None
