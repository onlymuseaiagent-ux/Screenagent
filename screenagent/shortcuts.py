"""User-configurable bindings and side-effect-free recognition of solo key taps."""

from dataclasses import dataclass
from enum import IntFlag


class Modifier(IntFlag):
    NONE = 0
    ALT = 0x0001
    CTRL = 0x0002
    SHIFT = 0x0004


KEYS = {
    "Space": 0x20,
    "Caps Lock": 0x14,
    "Shift": 0x10,
    "Ctrl": 0x11,
    **{f"F{number}": 0x6F + number for number in range(1, 12)},
    **{letter: ord(letter) for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
}
SOLO_KEYS = {"Space", "Caps Lock", "Shift", "Ctrl"}
SIDE_KEYS = {0xA0: 0x10, 0xA1: 0x10, 0xA2: 0x11, 0xA3: 0x11}
_MODIFIER_KEYS = {
    0x10: Modifier.SHIFT, 0xA0: Modifier.SHIFT, 0xA1: Modifier.SHIFT,
    0x11: Modifier.CTRL, 0xA2: Modifier.CTRL, 0xA3: Modifier.CTRL,
    0x12: Modifier.ALT, 0xA4: Modifier.ALT, 0xA5: Modifier.ALT,
}


@dataclass(frozen=True)
class Shortcut:
    key: str
    modifiers: Modifier = Modifier.NONE
    taps: int = 1

    def __post_init__(self) -> None:
        if self.key not in KEYS or int(self.modifiers) & ~0x7:
            raise ValueError("지원되는 키와 조합키를 선택하세요.")
        if self.taps not in (1, 2):
            raise ValueError("키를 한 번 또는 두 번 누르는 방식을 선택하세요.")
        if not self.modifiers and self.key not in SOLO_KEYS:
            raise ValueError("이 키는 Ctrl, Shift 또는 Alt와 조합해서 사용하세요.")
        if self.modifiers and (self.key in {"Shift", "Ctrl"} or self.taps != 1):
            raise ValueError("조합 단축키에는 Shift·Ctrl 단독 키나 두 번 누르기를 사용할 수 없습니다.")

    @property
    def virtual_key(self) -> int:
        return KEYS[self.key]

    @property
    def combination(self) -> tuple[int, int]:
        return self.virtual_key, int(self.modifiers)

    @property
    def label(self) -> str:
        parts = [label for flag, label in (
            (Modifier.CTRL, "Ctrl"), (Modifier.SHIFT, "Shift"), (Modifier.ALT, "Alt")
        ) if flag in self.modifiers]
        parts.append(self.key)
        return "+".join(parts) + (" 두 번" if self.taps == 2 else "")


DEFAULT_DICTATION = Shortcut("Caps Lock", taps=2)
DEFAULT_STOP = Shortcut("F10", Modifier.CTRL)


def ensure_distinct(first: Shortcut, second: Shortcut) -> None:
    if first.combination == second.combination:
        raise ValueError("받아쓰기와 즉시 중단에 서로 다른 키를 지정하세요.")


class TapTracker:
    """Recognize isolated taps without consuming events or retaining key history."""

    MAX_HOLD = 0.45
    DOUBLE_WINDOW = 0.35

    def __init__(self, bindings: dict[int, Shortcut]) -> None:
        self._by_key = {binding.virtual_key: (token, binding.taps)
                        for token, binding in bindings.items() if not binding.modifiers}
        self._held: set[int] = set()
        self._candidate: tuple[int, float] | None = None
        self._pending: tuple[int, float] | None = None

    def key_event(self, key: int, down: bool, now: float) -> int | None:
        canonical = SIDE_KEYS.get(key, key)
        if down:
            if key in self._held:
                return None
            solo = not self._held and canonical in self._by_key
            self._held.add(key)
            self._candidate = (key, now) if solo else None
            if not solo or (self._pending and self._pending[0] != canonical):
                self._pending = None
            return None

        self._held.discard(key)
        if self._candidate is None or self._candidate[0] != key:
            return None
        _, started = self._candidate
        self._candidate = None
        if now - started > self.MAX_HOLD:
            self._pending = None
            return None

        token, taps = self._by_key[canonical]
        if taps == 1:
            return token
        if (self._pending and self._pending[0] == canonical
                and now - self._pending[1] <= self.DOUBLE_WINDOW):
            self._pending = None
            return token
        self._pending = (canonical, now)
        return None


class HoldTracker:
    def __init__(self, binding: Shortcut) -> None:
        self._binding = binding
        self._held: set[int] = set()
        self._trigger: int | None = None

    def key_event(self, key: int, down: bool) -> bool | None:
        if not down:
            self._held.discard(key)
            if self._trigger == key or (
                self._trigger is not None and self._modifiers(self._trigger) != self._binding.modifiers
            ):
                self._trigger = None
                return False
            return None
        if key in self._held:
            return None
        canonical = SIDE_KEYS.get(key, key)
        if self._trigger is not None:
            self._trigger = None
            self._held.add(key)
            return False
        self._held.add(key)
        if (canonical == self._binding.virtual_key
                and self._modifiers(key) == self._binding.modifiers
                and all(other in _MODIFIER_KEYS for other in self._held if other != key)):
            self._trigger = key
            return True
        return None

    def _modifiers(self, trigger: int) -> Modifier:
        result = Modifier.NONE
        for key in self._held:
            if key != trigger:
                result |= _MODIFIER_KEYS.get(key, Modifier.NONE)
        return result
