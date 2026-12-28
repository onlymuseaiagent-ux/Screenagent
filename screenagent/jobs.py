"""Worker requests with main-thread delivery and cancellation before transmission."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

from PySide6.QtCore import QObject, QTimer, Signal

from .transport import ProviderError, LimitError


class Jobs(QObject):
    limited = Signal(str)

    def __init__(self, changed: Callable[[], None], parent: QObject) -> None:
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="screenagent")
        self._jobs: dict[Future, tuple[str, Event, Callable]] = {}
        self._changed = changed
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._poll)

    def active(self, kind: str) -> bool:
        return any(label == kind and not cancel.is_set()
                   for label, cancel, _ in self._jobs.values())

    def in_flight(self, *labels: str) -> bool:
        # An already sent HTTP request can outlive cancellation.
        return any(label in labels and not future.done()
                   for future, (label, _, _) in self._jobs.items())

    def start(self, label: str, work: Callable, complete: Callable) -> bool:
        if self.active(label):
            return False
        cancel = Event()
        future = self._pool.submit(work, cancel)
        self._jobs[future] = (label, cancel, complete)
        self._timer.start()
        self._changed()
        return True

    def cancel(self, *labels: str) -> None:
        for future, (label, cancel, _) in self._jobs.items():
            if not labels or label in labels:
                cancel.set()
                future.cancel()

    def _poll(self) -> None:
        for future in tuple(self._jobs):
            if not future.done():
                continue
            entry = self._jobs.pop(future, None)
            if entry is None:
                continue
            label, cancel, complete = entry
            if cancel.is_set() or future.cancelled():
                continue
            try:
                result = future.result()
            except ProviderError as error:
                complete(None, str(error))
                if isinstance(error, LimitError):
                    self.limited.emit(label)
            except Exception:
                complete(None, "요청을 처리할 수 없습니다.")
            else:
                complete(result, "")
        if not self._jobs:
            self._timer.stop()
        self._changed()

    def close(self) -> None:
        self.cancel()
        self._timer.stop()
        self._jobs.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)
