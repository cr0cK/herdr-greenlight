"""Subprocess runner isolating each command in its own process group with clean termination."""

from __future__ import annotations

import contextlib
import errno
import os
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# MON §7 / §10: SIGTERM then SIGKILL 2 seconds later.
KILL_GRACE_S = 2.0


@dataclass(frozen=True)
class CommandResult:
    """Outcome of running a subprocess command in its own process group."""

    exit_code: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    not_found: bool = False
    os_error: str | None = None
    cancelled: bool = False


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH
    return True


def _signal_group(pgid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(pgid, sig)


def terminate_process_group(proc: subprocess.Popen[bytes], *, grace_s: float = KILL_GRACE_S) -> None:
    """Stop `proc` and every descendant in its process group: SIGTERM, then SIGKILL after `grace_s`."""
    pgid = proc.pid
    _signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + max(0.0, grace_s)
    while time.monotonic() < deadline:
        proc.poll()
        if proc.returncode is not None and not _group_alive(pgid):
            return
        time.sleep(0.02)
    if _group_alive(pgid) or proc.poll() is None:
        _signal_group(pgid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            proc.wait(timeout=1.0)


class ProcessTracker:
    """Track active child process groups so timeouts and plugin shutdown leave no orphans."""

    def __init__(self, *, kill_grace_s: float = KILL_GRACE_S) -> None:
        self._lock = threading.Lock()
        self._active: dict[int, subprocess.Popen[bytes]] = {}
        self._stopped = False
        self._kill_grace_s = kill_grace_s

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        env: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        """Run `argv` in a new session/process group without a shell."""
        with self._lock:
            if self._stopped:
                return CommandResult(exit_code=None, cancelled=True)

        try:
            proc = subprocess.Popen(
                list(argv),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=None if env is None else dict(env),
                cwd=cwd,
                start_new_session=True,
                close_fds=True,
            )
        except FileNotFoundError:
            return CommandResult(exit_code=None, not_found=True)
        except OSError as exc:
            return CommandResult(exit_code=None, os_error=exc.strerror or str(exc))

        with self._lock:
            if self._stopped:
                terminate_process_group(proc, grace_s=self._kill_grace_s)
                self._close_pipes(proc)
                return CommandResult(exit_code=None, cancelled=True)
            self._active[proc.pid] = proc

        try:
            out_bytes, err_bytes = proc.communicate(timeout=timeout)
            with self._lock:
                was_stopped = self._stopped
            return CommandResult(
                exit_code=proc.returncode,
                stdout=out_bytes.decode("utf-8", errors="replace"),
                stderr=err_bytes.decode("utf-8", errors="replace"),
                cancelled=was_stopped,
            )
        except subprocess.TimeoutExpired:
            terminate_process_group(proc, grace_s=self._kill_grace_s)
            self._close_pipes(proc)
            with self._lock:
                was_stopped = self._stopped
            return CommandResult(exit_code=None, timed_out=not was_stopped, cancelled=was_stopped)
        finally:
            with self._lock:
                self._active.pop(proc.pid, None)
            self._close_pipes(proc)

    def stop_all(self) -> None:
        """Terminate all tracked process groups concurrently on plugin shutdown."""
        with self._lock:
            self._stopped = True
            procs = list(self._active.values())

        if not procs:
            return

        for proc in procs:
            _signal_group(proc.pid, signal.SIGTERM)

        deadline = time.monotonic() + max(0.0, self._kill_grace_s)
        while time.monotonic() < deadline:
            still_alive = False
            for proc in procs:
                proc.poll()
                if proc.returncode is None or _group_alive(proc.pid):
                    still_alive = True
            if not still_alive:
                return
            time.sleep(0.02)

        for proc in procs:
            if _group_alive(proc.pid) or proc.poll() is None:
                _signal_group(proc.pid, signal.SIGKILL)
        for proc in procs:
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=1.0)

    @staticmethod
    def _close_pipes(proc: subprocess.Popen[bytes]) -> None:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
