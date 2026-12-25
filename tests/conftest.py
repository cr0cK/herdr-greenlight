"""Shared pytest fixtures and PTY test harness for herdr-greenlight."""

from __future__ import annotations

import contextlib
import fcntl
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
SCRIPTS_DIR = ROOT / "scripts"
GL_SCRIPT = BIN_DIR / "gl.py"

for _p in (str(BIN_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _set_winsize(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def tty_attrs(fd: int) -> list:
    """Terminal attributes, without PENDIN: macOS sets it on leaving raw mode, until the next read."""
    attrs = termios.tcgetattr(fd)
    attrs[3] &= ~termios.PENDIN
    return attrs


class PtySession:
    """Managed subprocess running inside a real Unix pseudo-terminal."""

    def __init__(
        self,
        argv: list[str],
        *,
        cols: int,
        rows: int,
        env: dict[str, str],
    ) -> None:
        self.master_fd, slave_fd = pty.openpty()
        _set_winsize(slave_fd, cols, rows)
        _set_winsize(self.master_fd, cols, rows)
        self.initial_termios = tty_attrs(self.master_fd)
        os.set_blocking(self.master_fd, False)
        self.buf = bytearray()
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                cwd=str(ROOT),
                start_new_session=True,
                close_fds=True,
            )
        finally:
            os.close(slave_fd)

    def read_chunk(self, timeout: float = 0.05) -> bytes:
        ready, _, _ = select.select([self.master_fd], [], [], max(0.0, timeout))
        if not ready:
            return b""
        try:
            data = os.read(self.master_fd, 65536)
        except OSError:
            return b""
        if data:
            self.buf.extend(data)
        return data

    def wait_for(self, predicate: Callable[[bytes], bool], *, timeout: float = 5.0) -> bytes:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate(bytes(self.buf)):
                return bytes(self.buf)
            remaining = max(0.0, deadline - time.monotonic())
            chunk = self.read_chunk(min(0.05, remaining))
            if not chunk and self.proc.poll() is not None:
                # Drain any remaining bytes buffered in the pty after exit.
                while self.read_chunk(0.01):
                    pass
                break
        data = bytes(self.buf)
        assert predicate(data), f"Condition not met within {timeout}s; captured={data!r}"
        return data

    def clear_buffer(self) -> None:
        self.buf.clear()

    def send(self, data: bytes) -> None:
        os.write(self.master_fd, data)

    def resize(self, cols: int, rows: int) -> None:
        _set_winsize(self.master_fd, cols, rows)
        if self.proc.poll() is None:
            os.killpg(os.getpgid(self.proc.pid), signal.SIGWINCH)

    def send_signal(self, sig: int) -> None:
        if self.proc.poll() is None:
            self.proc.send_signal(sig)

    def wait_exit(self, *, timeout: float = 5.0) -> int:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.read_chunk(0.02)
            code = self.proc.poll()
            if code is not None:
                while self.read_chunk(0.01):
                    pass
                return code
        raise TimeoutError(f"Process did not exit within {timeout}s; captured={bytes(self.buf)!r}")

    def collect_for(self, duration: float = 0.15) -> bytes:
        start_len = len(self.buf)
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            self.read_chunk(max(0.0, deadline - time.monotonic()))
        return bytes(self.buf[start_len:])

    def settle(self) -> None:
        """Read until the screen goes quiet: macOS delivers one frame in several reads."""
        deadline = time.monotonic() + 5.0
        while self.collect_for(0.2):
            assert time.monotonic() < deadline, "the screen never went quiet"

    def termios_attrs(self) -> list:
        return tty_attrs(self.master_fd)

    def is_raw(self) -> bool:
        return not (self.termios_attrs()[3] & termios.ICANON)

    def wait_raw(self, *, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.is_raw():
                return
            self.read_chunk(0.01)
            if self.proc.poll() is not None:
                break
        assert self.is_raw(), f"PTY never entered raw mode; captured={bytes(self.buf)!r}"

    def close_master(self) -> None:
        if self.master_fd >= 0:
            fd = self.master_fd
            self.master_fd = -1
            with contextlib.suppress(OSError):
                os.close(fd)

    def close(self) -> None:
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                self.proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=2)
        self.close_master()


@pytest.fixture
def isolated_env(tmp_path: Path) -> dict[str, str]:
    """Environment isolated from the real home, herdr, gh, and agent CLIs."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    cfg_dir = tmp_path / "config"
    state_dir = tmp_path / "state"
    env = {
        "HOME": str(fake_home),
        "PATH": str(tmp_path / "empty-bin"),
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HERDR_PLUGIN_CONFIG_DIR": str(cfg_dir),
        "HERDR_PLUGIN_STATE_DIR": str(state_dir),
        "NO_COLOR": "",
    }
    return env


@pytest.fixture
def spawn_pty(isolated_env: dict[str, str]):
    sessions: list[PtySession] = []

    def _spawn(
        argv: list[str] | None = None,
        *,
        cols: int = 48,
        rows: int = 40,
        extra_env: dict[str, str] | None = None,
    ) -> PtySession:
        cmd = [sys.executable, str(GL_SCRIPT), "monitor"] if argv is None else argv
        env = dict(isolated_env)
        if extra_env:
            env.update(extra_env)
        session = PtySession(cmd, cols=cols, rows=rows, env=env)
        sessions.append(session)
        return session

    yield _spawn
    for session in sessions:
        session.close()
