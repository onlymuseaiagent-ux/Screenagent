"""Detect speech onset and split locally; only completed speech segments leave the app."""

import io
import math
import struct
import wave
from collections import deque

from .providers import AudioClip


def wav_clip(pcm: bytes, rate: int, channels: int) -> AudioClip:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return AudioClip(output.getvalue(), "audio/wav")


class SpeechGate:
    def __init__(self, rate: int, channels: int, silence_frames: int = 33) -> None:
        self.silence_frames = silence_frames
        self.rate = rate
        self.channels = channels
        self._size = rate // 50 * channels * 2
        self._noise = 90.0
        self._remainder = bytearray()
        self._reset_segment()

    def _reset_segment(self) -> None:
        self._prefix: deque[bytes] = deque(maxlen=12)
        self._recorded: list[bytes] = []
        self._streak = self._silence = self._voiced = 0

    def reset(self) -> None:
        self._remainder.clear()
        self._reset_segment()

    def feed(self, chunk: bytes) -> tuple[bool, AudioClip | None]:
        self._remainder.extend(chunk)
        began = False
        offset = 0
        while len(self._remainder) - offset >= self._size:
            block = bytes(self._remainder[offset:offset + self._size])
            offset += self._size
            samples = struct.iter_unpack("<h", block)
            rms = math.sqrt(sum(value * value for (value,) in samples) / (self._size // 2))
            loud = rms > max(360, self._noise * 3.5)
            if not self._recorded:
                self._prefix.append(block)
                if not loud:
                    self._noise = 0.97 * self._noise + 0.03 * rms
                self._streak = self._streak + 1 if loud else 0
                if self._streak >= 3:
                    self._recorded.extend(self._prefix)
                    self._voiced = self._streak
                    began = True
                continue

            self._recorded.append(block)
            self._silence = 0 if loud else self._silence + 1
            self._voiced += loud
            if self._silence >= self.silence_frames or len(self._recorded) >= 750:
                utterance = wav_clip(b"".join(self._recorded), self.rate, self.channels) if self._voiced >= 9 else None
                self._reset_segment()
                if utterance is not None:
                    del self._remainder[:offset]
                    return began, utterance

        del self._remainder[:offset]
        return began, None
