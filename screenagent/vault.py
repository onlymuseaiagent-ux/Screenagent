"""Local per-user Windows DPAPI account storage and Windows signature verification."""

import base64
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from threading import Lock
import uuid

from .transport import ProviderError


class Blob(C.Structure):
    _fields_ = [("size", C.c_uint32), ("data", C.c_void_p)]


def protect(data: bytes, decrypt=False) -> bytes:
    if sys.platform != "win32":
        raise ProviderError("계정 보관은 Windows에서만 지원합니다.")
    crypt = C.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [C.POINTER(Blob), C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p,
                   C.c_uint32, C.POINTER(Blob)]
    buf = C.create_string_buffer(data)
    source, target = Blob(len(data), C.addressof(buf)), Blob()
    try:
        if not fn(C.byref(source), None, None, None, None, 1, C.byref(target)):
            raise ProviderError("현재 Windows 사용자로 로그인 정보를 보호하거나 열 수 없습니다.")
        return C.string_at(target.data, target.size)
    finally:
        C.memset(buf, 0, len(data))
        if target.data:
            C.memset(target.data, 0, target.size)
            C.windll.kernel32.LocalFree(C.c_void_p(target.data))


class Vault:
    def __init__(self):
        self.lock = Lock()

    @contextmanager
    def edit(self):
        if sys.platform != "win32":
            raise ProviderError("계정 로그인은 Windows에서 실행하세요.")
        import msvcrt

        root = Path(os.environ["LOCALAPPDATA"]) / "Screenagent"
        path = root / "accounts.dpapi"
        try:
            root.mkdir(parents=True, exist_ok=True)
            with self.lock, (root / "accounts.lock").open("a+b") as guard:
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    old = protect(path.read_bytes(), True) if path.exists() else b""
                    db = json.loads(old) if old else {"host": uuid.uuid4().urn, "profiles": {}}
                    yield db
                    data = json.dumps(db).encode()
                    if data != old:
                        with tempfile.NamedTemporaryFile(dir=root, delete=False) as f:
                            temp = Path(f.name)
                            f.write(protect(data))
                            f.flush()
                            os.fsync(f.fileno())
                        try:
                            temp.replace(path)
                        finally:
                            temp.unlink(missing_ok=True)
                finally:
                    guard.seek(0)
                    msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
        except (OSError, ValueError):
            raise ProviderError("Windows 계정 저장소를 읽거나 갱신하지 못했습니다.") from None


# Windows PowerShell 5.1 runs fixed code. Only the public key, signed digest and
# signature go through stdin. No user data is interpolated into this program.
_VERIFY = r"""
$ErrorActionPreference = 'Stop'
$d = [Console]::ReadLine() | ConvertFrom-Json
$p = New-Object System.Security.Cryptography.RSAParameters
$p.Modulus = [Convert]::FromBase64String($d.n)
$p.Exponent = [Convert]::FromBase64String($d.e)
$r = [System.Security.Cryptography.RSA]::Create()
try {
    $r.ImportParameters($p)
    if ($r.VerifyHash([Convert]::FromBase64String($d.digest),
        [Convert]::FromBase64String($d.sig),
        [System.Security.Cryptography.HashAlgorithmName]::SHA256,
        [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)) { exit 0 }
    exit 1
} finally { $r.Dispose() }
"""


def verify_signature(n, e, digest, sig):
    if sys.platform != "win32":
        return False
    body = {name: base64.b64encode(value).decode("ascii")
            for name, value in (("n", n), ("e", e), ("digest", digest), ("sig", sig))}
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        return subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", _VERIFY],
            input=(json.dumps(body) + "\n").encode("ascii"), timeout=12,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
