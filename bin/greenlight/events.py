"""Input byte-stream parser (keys, SGR mouse, lone Esc) and press/release target tracker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from greenlight.ui.grid import HitTarget

ESC_BYTE = 0x1B
CTRL_C_BYTE = 0x03
CR_BYTE = 0x0D
LF_BYTE = 0x0A
SPACE_BYTE = 0x20
LBRACKET_BYTE = ord("[")
UPPER_O_BYTE = ord("O")
LT_BYTE = ord("<")
TILDE_BYTE = ord("~")
UPPER_M_BYTE = ord("M")
LOWER_M_BYTE = ord("m")

# MON §4: a lone Esc acts after 50 ms without a following byte.
ESC_TIMEOUT_S = 0.05

MouseKind = Literal["press", "release", "wheel_up", "wheel_down", "move"]

_CURSOR_KEYS: dict[int, str] = {
    ord("A"): "up",
    ord("B"): "down",
    ord("C"): "right",
    ord("D"): "left",
    ord("H"): "home",
    ord("F"): "end",
}

_TILDE_KEYS: dict[int, str] = {
    1: "home",
    4: "end",
    5: "page_up",
    6: "page_down",
    7: "home",
    8: "end",
}


@dataclass(frozen=True)
class KeyEvent:
    key: str


@dataclass(frozen=True)
class MouseEvent:
    kind: MouseKind
    row: int
    col: int
    button: int = 0


@dataclass(frozen=True)
class TargetEvent:
    target: HitTarget
    row: int
    col: int


@dataclass(frozen=True)
class ResizeEvent:
    cols: int
    rows: int


@dataclass(frozen=True)
class TimerEvent:
    name: str


@dataclass(frozen=True)
class TaskResult:
    key: str
    value: Any = None
    error: BaseException | None = None


Event = KeyEvent | MouseEvent | TargetEvent | ResizeEvent | TimerEvent | TaskResult


def _utf8_seq_len(lead: int) -> int:
    if lead < 0x80:
        return 1
    if 0xC2 <= lead <= 0xDF:
        return 2
    if 0xE0 <= lead <= 0xEF:
        return 3
    if 0xF0 <= lead <= 0xF4:
        return 4
    return 0


def _valid_utf8_continuation(lead: int, index: int, byte: int) -> bool:
    if index == 1:
        if lead == 0xE0:
            return 0xA0 <= byte <= 0xBF
        if lead == 0xED:
            return 0x80 <= byte <= 0x9F
        if lead == 0xF0:
            return 0x90 <= byte <= 0xBF
        if lead == 0xF4:
            return 0x80 <= byte <= 0x8F
    return 0x80 <= byte <= 0xBF


def _parse_sgr_mouse(params: bytes, final: int) -> MouseEvent | None:
    try:
        parts = params.decode("ascii").split(";")
        if len(parts) != 3:
            return None
        cb = int(parts[0])
        cx = int(parts[1])
        cy = int(parts[2])
    except (UnicodeDecodeError, ValueError):
        return None
    col = max(0, cx - 1)
    row = max(0, cy - 1)
    if cb & 64:
        if final != UPPER_M_BYTE:
            return None
        code = cb & 3
        if code == 0:
            return MouseEvent("wheel_up", row, col)
        if code == 1:
            return MouseEvent("wheel_down", row, col)
        return None
    if cb & 32:
        return MouseEvent("move", row, col, button=cb & 3)
    kind: MouseKind = "press" if final == UPPER_M_BYTE else "release"
    return MouseEvent(kind, row, col, button=cb & 3)


def _parse_csi(params: bytes, final: int) -> KeyEvent | MouseEvent | None:
    if params.startswith(bytes([LT_BYTE])) and final in (UPPER_M_BYTE, LOWER_M_BYTE):
        return _parse_sgr_mouse(params[1:], final)
    if final in _CURSOR_KEYS:
        return KeyEvent(_CURSOR_KEYS[final])
    if final == TILDE_BYTE:
        try:
            first = int(params.split(b";", 1)[0])
        except ValueError:
            return None
        key = _TILDE_KEYS.get(first)
        return KeyEvent(key) if key is not None else None
    return None


class InputParser:
    """Incremental parser for terminal input bytes supporting split reads and lone Esc."""

    def __init__(self, *, esc_timeout: float = ESC_TIMEOUT_S) -> None:
        self._esc_timeout = esc_timeout
        self._buf = bytearray()
        self._esc_deadline: float | None = None

    def next_deadline(self) -> float | None:
        return self._esc_deadline

    def flush_expired(self, now: float) -> list[KeyEvent]:
        if self._esc_deadline is None or now < self._esc_deadline:
            return []
        self._esc_deadline = None
        if len(self._buf) == 1 and self._buf[0] == ESC_BYTE:
            self._buf.clear()
            return [KeyEvent("esc")]
        # Drop any stalled partial escape sequence so the parser cannot wedge.
        self._buf.clear()
        return []

    def feed(self, data: bytes, now: float) -> list[KeyEvent | MouseEvent]:
        events: list[KeyEvent | MouseEvent] = []
        # Expire any pending escape sequence before appending newly arrived bytes.
        if self._esc_deadline is not None and now >= self._esc_deadline:
            events.extend(self.flush_expired(now))
        if not data:
            return events
        self._buf.extend(data)
        self._esc_deadline = None

        while self._buf:
            b0 = self._buf[0]
            if b0 == ESC_BYTE:
                if len(self._buf) == 1:
                    self._esc_deadline = now + self._esc_timeout
                    break
                b1 = self._buf[1]
                if b1 == ESC_BYTE:
                    del self._buf[0]
                    events.append(KeyEvent("esc"))
                    continue
                if b1 == UPPER_O_BYTE:
                    if len(self._buf) < 3:
                        self._esc_deadline = now + self._esc_timeout
                        break
                    b2 = self._buf[2]
                    del self._buf[:3]
                    key = _CURSOR_KEYS.get(b2)
                    if key is not None:
                        events.append(KeyEvent(key))
                    continue
                if b1 == LBRACKET_BYTE:
                    # Scan until a CSI final byte (0x40..0x7E).
                    end_idx = -1
                    for i in range(2, len(self._buf)):
                        if 0x40 <= self._buf[i] <= 0x7E:
                            end_idx = i
                            break
                    if end_idx < 0:
                        self._esc_deadline = now + self._esc_timeout
                        break
                    params = bytes(self._buf[2:end_idx])
                    final = self._buf[end_idx]
                    del self._buf[: end_idx + 1]
                    parsed = _parse_csi(params, final)
                    if parsed is not None:
                        events.append(parsed)
                    continue
                # Unknown 2-byte escape (e.g. Alt+key): consume both bytes cleanly.
                del self._buf[:2]
                continue

            if b0 == CTRL_C_BYTE:
                del self._buf[0]
                events.append(KeyEvent("ctrl+c"))
                continue
            if b0 in (CR_BYTE, LF_BYTE):
                del self._buf[0]
                events.append(KeyEvent("enter"))
                continue
            if b0 == SPACE_BYTE:
                del self._buf[0]
                events.append(KeyEvent("space"))
                continue
            if b0 < SPACE_BYTE or b0 == 0x7F:
                del self._buf[0]
                continue

            seq_len = _utf8_seq_len(b0)
            if seq_len == 0:
                del self._buf[0]
                continue
            if seq_len > 1:
                invalid_at = -1
                limit = min(len(self._buf), seq_len)
                for idx in range(1, limit):
                    if not _valid_utf8_continuation(b0, idx, self._buf[idx]):
                        invalid_at = idx
                        break
                if invalid_at >= 0:
                    # Drop only the malformed prefix so following keys are still parsed.
                    del self._buf[:invalid_at]
                    continue
                if len(self._buf) < seq_len:
                    break
            chunk = bytes(self._buf[:seq_len])
            del self._buf[:seq_len]
            try:
                ch = chunk.decode("utf-8")
            except UnicodeDecodeError:
                continue
            events.append(KeyEvent(ch))

        return events


class TargetTracker:
    """Fire a target only when the primary press began and ended on the same target."""

    def __init__(self) -> None:
        self._pressed_id: str | None = None

    def handle_mouse(self, event: MouseEvent, target: HitTarget | None) -> TargetEvent | None:
        if event.button != 0:
            return None
        if event.kind == "press":
            self._pressed_id = target.id if target is not None else None
            return None
        if event.kind == "release":
            pressed = self._pressed_id
            self._pressed_id = None
            if pressed is not None and target is not None and target.id == pressed:
                return TargetEvent(target=target, row=event.row, col=event.col)
        return None
