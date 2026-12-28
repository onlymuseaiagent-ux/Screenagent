"""Local WAV recognizers. Both receive audio only on stdin."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Event, Thread
from time import monotonic

from .providers import Transcript
from .transport import ProviderError
from .whisper_setup import ROOT, MODEL, ready

BUNDLED = {"whisper-ko": "ko", "whisper-auto": "auto"}
LOCAL = {"whisper-ko": "Whisper Tiny · 한국어", "whisper-auto": "Whisper Tiny · 언어 자동 감지",
         "ko-KR": "Windows 한국어", "en-US": "Windows 영어", "whisper": "직접 지정한 whisper.cpp"}


def default_voice():
    return "whisper-ko" if sys.platform == "win32" and ready() else "ko-KR"

_SPEECH = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$info = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
    Where-Object { $_.Culture.Name -eq '__CULTURE__' } | Select-Object -First 1
if ($null -eq $info) { exit 12 }
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($info)
$audio = [IO.MemoryStream]::new()
try {
    [Console]::OpenStandardInput().CopyTo($audio)
    $audio.Position = 0
    $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    $engine.SetInputToWaveStream($audio)
    while ($null -ne ($result = $engine.Recognize())) {
        if ($result.Confidence -lt 0.35) { exit 13 }
        [Console]::WriteLine($result.Text)
    }
} finally {
    $engine.Dispose()
    $audio.Dispose()
}
"""


@dataclass(frozen=True)
class LocalVoice:
    provider: str
    executable: str = ""
    model: str = ""

    def __post_init__(self):
        if self.provider not in LOCAL:
            raise ProviderError("로컬 음성 인식 언어를 선택하세요.")
        if self.provider in BUNDLED:
            if not ready():
                raise ProviderError("Whisper Tiny 파일이 없습니다. Setup-Whisper.cmd로 설치하세요.")
        if self.provider == "whisper":
            binary, model = Path(self.executable), Path(self.model)
            if (binary.name.lower() != "whisper-cli.exe" or not binary.is_absolute() or not binary.is_file()
                    or not model.is_absolute() or model.suffix != ".bin" or not model.is_file()):
                raise ProviderError("설정에서 whisper-cli.exe와 다국어 모델 .bin을 선택하세요.")

    def transcribe(self, clip, cancel):
        if sys.platform != "win32" or clip.media_type != "audio/wav":
            raise ProviderError("이 음성 인식기는 Windows에서 WAV 음성을 사용합니다.")
        if self.provider in BUNDLED:
            args = [str(ROOT / "whisper-cli.exe"), "-m", str(ROOT / MODEL),
                    "-l", BUNDLED[self.provider], "-t", str(min(2, os.cpu_count() or 1)),
                    "-ng", "-nf", "-bo", "1", "-bs", "1", "-nt", "-np", "-f", "-"]
            audio = _mono16(clip.data)
        elif self.provider == "whisper":
            args = [self.executable, "-m", self.model, "-l", "auto", "-nt", "-np", "-f", "-"]
            audio = _mono16(clip.data)
        else:
            shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            args = [str(shell), "-NoProfile", "-NonInteractive", "-Command",
                    _SPEECH.replace("__CULTURE__", self.provider)]
            audio = clip.data
        if cancel.is_set():
            raise ProviderError("음성 인식이 취소되었습니다.")
        try:
            worker = subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            raise ProviderError("음성 인식기를 시작하지 못했습니다. Windows용 파일과 실행 환경을 확인하세요.") from None
        with worker as proc:
            result = _read_voice_process(proc, audio, cancel)
        if proc.returncode & 0xffffffff == 0xc0000135:
            raise ProviderError("Whisper를 실행할 DLL이 없습니다. Microsoft Visual C++ x64 런타임을 확인하세요.")
        if proc.returncode & 0xffffffff == 0xc000001d:
            raise ProviderError("이 PC에서 Whisper 배포본의 CPU 명령을 실행할 수 없습니다. 음성 설정에서 인식기를 바꾸세요.")
        if proc.returncode == 12 and self.provider in ("ko-KR", "en-US"):
            raise ProviderError(f"{LOCAL[self.provider]} 받아쓰기 엔진이 없습니다. 설정에서 Gemini 또는 whisper.cpp를 선택하세요.")
        if proc.returncode == 13:
            raise ProviderError("잘 들리지 않았어요. 다시 말씀해 주세요.")
        if proc.returncode:
            raise ProviderError("로컬 음성 인식 실패 · 언어와 모델을 확인하세요.")
        raw = " ".join(result.decode("utf-8-sig", errors="replace").split())
        if raw in ("[BLANK_AUDIO]", "[Silence]", "(silence)"):
            raw = ""
        clean = re.sub(r"(?i)(?<!\w)(음+|어+|um+|uh+)[,，]?\s+", "", raw).strip()
        if clean and clean[-1].isalnum():
            clean += "."
        return Transcript(raw, clean or raw)



def _read_voice_process(proc, audio, cancel):
    # Popen.communicate writes stdin synchronously on Windows, even with a timeout.
    done = Event()
    outputs = []

    def exchange():
        try:
            output, _ = proc.communicate(input=audio)
            outputs.append(output)
        except (OSError, ValueError):
            pass
        finally:
            done.set()

    thread = Thread(target=exchange, daemon=True)
    thread.start()
    deadline = monotonic() + 75
    while not cancel.is_set() and monotonic() < deadline:
        if done.wait(0.05):
            break
    if cancel.is_set() or not done.is_set():
        if proc.poll() is None:
            proc.kill()
        thread.join(1)
        raise ProviderError("음성 인식이 중단되었거나 대기 시간을 초과했습니다.")
    if not outputs:
        raise ProviderError("음성 인식기에서 녹음 데이터를 처리하지 못했습니다.")
    return outputs[0]

def _mono16(data):
    # The Windows build targets Python 3.12, which includes audioop.
    import audioop
    from io import BytesIO
    import wave
    from .voice_gate import wav_clip

    with wave.open(BytesIO(data), "rb") as stream:
        rate = stream.getframerate()
        channels = stream.getnchannels()
        pcm = stream.readframes(stream.getnframes())
        if channels not in (1, 2) or stream.getsampwidth() != 2:
            raise ProviderError("마이크의 모노 또는 스테레오 16비트 입력이 필요합니다.")
        if channels == 2:
            pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
        if rate != 16000:
            pcm, _ = audioop.ratecv(pcm, 2, 1, rate, 16000, None)
        return wav_clip(pcm, 16000, 1).data
