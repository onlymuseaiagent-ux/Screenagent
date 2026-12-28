"""Bounded, in-memory PCM capture using Qt's existing microphone support."""

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSource, QMediaDevices

from .providers import AudioClip
from .voice_gate import wav_clip


class Microphone(QObject):
    limit_reached = Signal()
    failed = Signal(str)
    samples = Signal(bytes, int, int)
    MAX_SECONDS = 60

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._source = None
        self._device = None
        self._format = None
        self._buffer = bytearray()
        self._maximum = 0
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.limit_reached)
        self._limit_queued = False
        self._streaming = False

    @property
    def active(self) -> bool:
        return self._source is not None

    def start(self, streaming: bool = False) -> None:
        if self.active:
            raise RuntimeError("마이크를 사용 중입니다.")
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise RuntimeError("사용할 마이크를 찾지 못했습니다.")
        preferred = device.preferredFormat()
        result = QAudioFormat()
        result.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        for rate, channels in dict.fromkeys([
            (16000, 1), (preferred.sampleRate(), 1),
            (preferred.sampleRate(), preferred.channelCount()),
        ]):
            result.setSampleRate(rate)
            result.setChannelCount(channels)
            if device.isFormatSupported(result):
                break
        else:
            raise RuntimeError("이 마이크의 녹음 형식을 사용할 수 없습니다.")

        self._format = result
        self._streaming = streaming
        self._maximum = result.sampleRate() * result.bytesPerFrame() * self.MAX_SECONDS
        self._limit_queued = False
        source = QAudioSource(device, result, self)
        self._source = source
        self._device = source.start()
        if self._device is None or source.error() != QAudio.Error.NoError:
            self.cancel()
            raise RuntimeError("마이크를 열 수 없습니다. Windows의 마이크 권한을 확인하세요.")
        self._device.readyRead.connect(self._drain)
        source.stateChanged.connect(self._state_changed)
        if not streaming:
            self._timer.start(self.MAX_SECONDS * 1000)

    def _drain(self) -> None:
        if self._device is None:
            return
        chunk = self._device.readAll()
        if self._streaming:
            self.samples.emit(bytes(chunk), self._format.sampleRate(), self._format.channelCount())
            return
        remaining = self._maximum - len(self._buffer)
        self._buffer.extend(bytes(chunk[:remaining]))
        if len(self._buffer) >= self._maximum and not self._limit_queued:
            self._limit_queued = True
            QTimer.singleShot(0, self, self._notify_limit)

    def _notify_limit(self) -> None:
        if self.active and self._limit_queued:
            self.limit_reached.emit()

    def _state_changed(self, state) -> None:
        if (state == QAudio.State.StoppedState and self._source is not None
                and self._source.error() != QAudio.Error.NoError):
            self.cancel()
            self.failed.emit("녹음 장치가 중단되었습니다.")

    def finish(self) -> AudioClip:
        if not self.active:
            raise RuntimeError("녹음 중인 음성이 없습니다.")
        self._drain()
        fmt = self._format
        size = len(self._buffer) // fmt.bytesPerFrame() * fmt.bytesPerFrame()
        pcm = bytes(self._buffer[:size])
        self.cancel()
        if len(pcm) < fmt.sampleRate() * fmt.bytesPerFrame() // 8:
            raise RuntimeError("녹음이 너무 짧습니다.")
        return wav_clip(pcm, fmt.sampleRate(), fmt.channelCount())

    def cancel(self) -> None:
        self._timer.stop()
        source, self._source = self._source, None
        self._device = None
        self._format = None
        self._streaming = False
        self._buffer.clear()
        self._limit_queued = False
        if source is not None:
            source.stop()
            source.deleteLater()
