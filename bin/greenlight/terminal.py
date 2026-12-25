"""Unix terminal setup, raw mode, signal handling, wakeup pipe, and guaranteed restoration."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import select
import signal
import struct
import sys
import termios
import time
import tty
from typing import Any

from greenlight.ui.grid import ENTER_SCREEN, EXIT_SCREEN

# Bound best-effort restoration writes so a stalled reader cannot wedge exit.
RESTORE_WRITE_TIMEOUT_S = 0.2


class TerminalClosed(EOFError):
    """The tab or popup is gone: a normal end, not a crash."""


class Terminal:
    """Own raw TTY state, alternate screen lifecycle, and signal wakeups."""

    def __init__(self, *, in_fd: int | None = None, out_fd: int | None = None) -> None:
        self._in_fd = sys.stdin.fileno() if in_fd is None else in_fd
        self._out_fd = sys.stdout.fileno() if out_fd is None else out_fd
        self._saved_termios: list[Any] | None = None
        self._saved_in_blocking: bool | None = None
        self._saved_out_blocking: bool | None = None
        self._entered = False
        self._screen_entered = False
        self._restored = False
        self._prev_signals: dict[int, Any] = {}
        self._prev_wakeup_fd: int | None = None
        self._resized = False
        self._stop_signal: int | None = None
        self._wake_pending = False

        r_fd, w_fd = os.pipe()
        os.set_blocking(r_fd, False)
        os.set_blocking(w_fd, False)
        self._wake_r = r_fd
        self._wake_w = w_fd

    @property
    def no_color(self) -> bool:
        return bool(os.environ.get("NO_COLOR"))

    @property
    def stop_signal(self) -> int | None:
        return self._stop_signal

    def consume_resized(self) -> bool:
        was = self._resized
        self._resized = False
        return was

    def size(self) -> tuple[int, int]:
        """Return `(cols, rows)` from the terminal."""
        for fd in (self._out_fd, self._in_fd):
            try:
                packed = fcntl.ioctl(fd, termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0))
                raw_rows, raw_cols, _, _ = struct.unpack("HHHH", packed)
                if raw_cols and raw_rows:
                    return (raw_cols, raw_rows)
            except OSError:
                pass
        try:
            sz = os.get_terminal_size(self._out_fd)
            if sz.columns and sz.lines:
                return (sz.columns, sz.lines)
        except OSError:
            pass
        return (0, 0)

    def _on_sigwinch(self, _signum: int, _frame: Any) -> None:
        self._resized = True
        self.wake()

    def _on_stop_signal(self, signum: int, _frame: Any) -> None:
        self._stop_signal = signum
        self.wake()

    def enter(self) -> None:
        if self._entered:
            return
        self._entered = True
        self._restored = False
        try:
            # A signal can land just before select() blocks, where Python runs its handler only once
            # select() returns: the pipe is written at once, by the interpreter itself.
            with contextlib.suppress(ValueError):
                self._prev_wakeup_fd = signal.set_wakeup_fd(self._wake_w, warn_on_full_buffer=False)

            # Install handlers before touching TTY state so signals never leave raw mode behind.
            for sig, handler in (
                (signal.SIGWINCH, self._on_sigwinch),
                (signal.SIGTERM, self._on_stop_signal),
                (signal.SIGHUP, self._on_stop_signal),
                (signal.SIGINT, self._on_stop_signal),
            ):
                try:
                    prev = signal.getsignal(sig)
                    signal.signal(sig, handler)
                    self._prev_signals[sig] = prev
                except (OSError, ValueError):
                    pass

            # Save both original blocking modes before altering either fd: O_NONBLOCK is
            # shared across descriptors referring to the same terminal open file description.
            with contextlib.suppress(OSError):
                self._saved_in_blocking = os.get_blocking(self._in_fd)
            with contextlib.suppress(OSError):
                self._saved_out_blocking = os.get_blocking(self._out_fd)

            if os.isatty(self._in_fd):
                self._saved_termios = termios.tcgetattr(self._in_fd)
                tty.setraw(self._in_fd, termios.TCSANOW)
                os.set_blocking(self._in_fd, False)

            os.set_blocking(self._out_fd, False)

            self._screen_entered = True
            self.write(ENTER_SCREEN)
        except BaseException:
            self.restore()
            raise

    def restore(self, *, signals: bool = True) -> None:
        """Restore terminal screen, raw mode, blocking flags, signals, and wake pipe.

        Every cleanup step is independent so a dead PTY master or stalled reader
        never skips subsequent steps. With `signals=False` the handlers stay until
        `restore_signals()`, so closing the tab cannot cut the caller's own cleanup short.
        """
        if self._restored:
            return
        self._restored = True

        if self._screen_entered:
            self._screen_entered = False
            with contextlib.suppress(OSError, ValueError):
                self._write_bounded(EXIT_SCREEN, RESTORE_WRITE_TIMEOUT_S)

        if self._saved_termios is not None:
            saved = self._saved_termios
            self._saved_termios = None
            # TCSANOW avoids blocking on an undrained output buffer if the reader stopped.
            with contextlib.suppress(OSError, termios.error):
                termios.tcsetattr(self._in_fd, termios.TCSANOW, saved)

        if self._saved_out_blocking is not None:
            out_blocking = self._saved_out_blocking
            self._saved_out_blocking = None
            with contextlib.suppress(OSError):
                os.set_blocking(self._out_fd, out_blocking)

        if self._saved_in_blocking is not None:
            in_blocking = self._saved_in_blocking
            self._saved_in_blocking = None
            with contextlib.suppress(OSError):
                os.set_blocking(self._in_fd, in_blocking)

        if signals:
            self.restore_signals()

        if self._prev_wakeup_fd is not None:
            wakeup_fd = self._prev_wakeup_fd
            self._prev_wakeup_fd = None
            with contextlib.suppress(OSError, ValueError):
                signal.set_wakeup_fd(wakeup_fd)

        for fd_attr in ("_wake_r", "_wake_w"):
            fd = getattr(self, fd_attr, -1)
            if fd >= 0:
                setattr(self, fd_attr, -1)
                with contextlib.suppress(OSError):
                    os.close(fd)

    def restore_signals(self) -> None:
        for sig, prev in list(self._prev_signals.items()):
            with contextlib.suppress(OSError, ValueError):
                signal.signal(sig, prev)
        self._prev_signals.clear()

    def __enter__(self) -> Terminal:
        self.enter()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.restore()

    def write(self, data: bytes) -> None:
        if not data or self._stop_signal is not None:
            return
        view = memoryview(data)
        total = 0
        while total < len(view):
            if self._stop_signal is not None:
                return
            try:
                written = os.write(self._out_fd, view[total:])
            except InterruptedError:
                continue
            except BlockingIOError:
                if self._stop_signal is not None:
                    return
                rlist = [self._wake_r] if self._wake_r >= 0 else []
                try:
                    ready_r, _, _ = select.select(rlist, [self._out_fd], [], 0.05)
                except InterruptedError:
                    continue
                except OSError:
                    return
                if self._wake_r in ready_r:
                    self._drain_wake_pipe()
                    self._wake_pending = True
                    if self._stop_signal is not None:
                        return
                continue
            except OSError as exc:
                if exc.errno == errno.EIO:
                    raise TerminalClosed from exc
                raise
            if written == 0:
                break
            total += written

    def _write_bounded(self, data: bytes, timeout: float) -> None:
        if not data:
            return
        view = memoryview(data)
        total = 0
        deadline = time.monotonic() + max(0.0, timeout)
        while total < len(view):
            try:
                written = os.write(self._out_fd, view[total:])
            except InterruptedError:
                if time.monotonic() >= deadline:
                    return
                continue
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                try:
                    select.select([], [self._out_fd], [], remaining)
                except InterruptedError:
                    continue
                except OSError:
                    return
                continue
            except OSError:
                return
            if written == 0:
                break
            total += written

    def wake(self) -> None:
        fd = self._wake_w
        if fd < 0:
            return
        with contextlib.suppress(OSError):
            os.write(fd, b"\x00")

    def _drain_wake_pipe(self) -> None:
        fd = self._wake_r
        if fd < 0:
            return
        while True:
            try:
                chunk = os.read(fd, 256)
                if not chunk:
                    break
            except BlockingIOError:
                break
            except OSError:
                break

    def drain_wake(self) -> None:
        self._wake_pending = False
        self._drain_wake_pipe()

    def read_input(self) -> bytes:
        try:
            chunk = os.read(self._in_fd, 4096)
        except BlockingIOError:
            return b""
        except OSError as exc:
            if exc.errno == errno.EIO:
                raise TerminalClosed from exc
            raise
        if chunk == b"":
            raise TerminalClosed
        return chunk

    def wait_readable(self, timeout: float | None) -> tuple[bool, bool]:
        if self._stop_signal is not None:
            return (False, True)
        if self._wake_pending:
            # Look at the input all the same: steady background results must not starve a key.
            timeout = 0.0
        if timeout is not None and timeout < 0:
            timeout = 0.0
        fds = [self._in_fd]
        if self._wake_r >= 0:
            fds.append(self._wake_r)
        try:
            ready, _, _ = select.select(fds, [], [], timeout)
        except InterruptedError:
            return (False, True)
        except OSError:
            return (False, True)
        return (self._in_fd in ready, self._wake_pending or self._wake_r in ready)
