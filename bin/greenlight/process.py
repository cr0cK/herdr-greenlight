"""Subprocess runner isolating each command in its own process group with clean termination."""

from __future__ import annotations

import contextlib
import errno
import os
import selectors
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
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
    oversized: bool = False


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


# The app server stays alive after replying. A wrapper can also exit while its
# descendants still hold both pipes. Neither protocol can use communicate().
OutputHandler = Callable[[bool, bytes], bool]
OUTPUT_LIMIT = 1024 * 1024


def _exchange(
    proc: subprocess.Popen[bytes],
    timeout: float,
    request: bytes | None,
    receive: OutputHandler,
    cancel: threading.Event | None,
) -> CommandResult:
    deadline = time.monotonic() + timeout
    buffers = (bytearray(), bytearray())
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ, False)
        selector.register(proc.stderr, selectors.EVENT_READ, True)
        if proc.stdin is not None and request:
            # One small batch, leaving stdin open until the reply.
            with contextlib.suppress(BrokenPipeError):
                proc.stdin.write(request)
                proc.stdin.flush()
        while True:
            if cancel and cancel.is_set():
                return CommandResult(None, cancelled=True)
            left = deadline - time.monotonic()
            if left <= 0:
                return CommandResult(None, timed_out=True)
            exited = proc.poll() is not None
            ready = selector.select(0 if exited else min(left, 0.05))
            if exited and not ready:
                break
            for key, _ in ready:
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                buffer = buffers[key.data]
                if len(buffer) + len(chunk) > OUTPUT_LIMIT:
                    return CommandResult(None, oversized=True)
                buffer.extend(chunk)
                if receive(key.data, chunk):
                    return CommandResult(proc.poll())
    return CommandResult(proc.returncode, *(b.decode("utf-8", "replace") for b in buffers))


class ProcessTracker:
    """Track active child process groups so timeouts and plugin shutdown leave no orphans."""

    def __init__(self, *, kill_grace_s: float = KILL_GRACE_S) -> None:
        self._cond = threading.Condition()
        self._active: dict[int, subprocess.Popen[bytes]] = {}
        self._to_terminate: list[subprocess.Popen[bytes]] = []
        self._spawning = 0
        self._terminating = 0
        self._stopped = False
        self._kill_grace_s = kill_grace_s

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        env: Mapping[str, str] | None = None,
        cwd: str | None = None,
        request: bytes | None = None,
        receive: OutputHandler | None = None,
        cancel: threading.Event | None = None,
    ) -> CommandResult:
        """Run `argv` in a new session/process group without a shell."""
        with self._cond:
            if self._stopped or (cancel and cancel.is_set()):
                return CommandResult(exit_code=None, cancelled=True)
            self._spawning += 1

        try:
            proc = subprocess.Popen(
                list(argv),
                stdin=subprocess.PIPE if request is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=None if env is None else dict(env),
                cwd=cwd,
                start_new_session=True,
                close_fds=True,
            )
        except FileNotFoundError:
            with self._cond:
                self._spawning -= 1
                self._cond.notify_all()
            return CommandResult(exit_code=None, not_found=True)
        except OSError as exc:
            with self._cond:
                self._spawning -= 1
                self._cond.notify_all()
            return CommandResult(exit_code=None, os_error=exc.strerror or str(exc))
        except BaseException:
            with self._cond:
                self._spawning -= 1
                self._cond.notify_all()
            raise

        with self._cond:
            self._spawning -= 1
            if self._stopped:
                # Hand the freshly spawned process to stop_all() so it terminates outside the lock
                # before stop_all() can return.
                self._to_terminate.append(proc)
                self._cond.notify_all()
                # Keep the caller's temporary launchers alive until the group is gone.
                self._cond.wait_for(lambda: not self._terminating)
                return CommandResult(exit_code=None, cancelled=True)
            self._active[proc.pid] = proc
            self._cond.notify_all()

        try:
            if receive is not None:
                try:
                    return _exchange(proc, timeout, request, receive, cancel)
                finally:
                    self._close_pipes(proc)
                    if proc.poll() is None or _group_alive(proc.pid):
                        terminate_process_group(proc, grace_s=self._kill_grace_s)
            out_bytes, err_bytes = proc.communicate(timeout=timeout)
            with self._cond:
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
            with self._cond:
                was_stopped = self._stopped
            return CommandResult(exit_code=None, timed_out=not was_stopped, cancelled=was_stopped)
        finally:
            with self._cond:
                self._active.pop(proc.pid, None)
                self._cond.notify_all()
            self._close_pipes(proc)

    def stop_all(self) -> None:
        """Terminate all tracked and mid-spawn process groups concurrently without holding the lock."""
        procs: dict[int, subprocess.Popen[bytes]] = {}
        owned_pipes: list[subprocess.Popen[bytes]] = []

        with self._cond:
            self._stopped = True
            self._terminating += 1

        try:
            while True:
                newly_discovered: list[subprocess.Popen[bytes]] = []
                with self._cond:
                    for pid, proc in list(self._active.items()):
                        if pid not in procs:
                            procs[pid] = proc
                            newly_discovered.append(proc)
                    while self._to_terminate:
                        proc = self._to_terminate.pop()
                        owned_pipes.append(proc)
                        if proc.pid not in procs:
                            procs[proc.pid] = proc
                            newly_discovered.append(proc)

                    if not newly_discovered:
                        if self._spawning == 0:
                            break
                        self._cond.wait()
                        continue

                # Signal newly seen process groups immediately without holding self._cond.
                for proc in newly_discovered:
                    _signal_group(proc.pid, signal.SIGTERM)

            if procs:
                deadline = time.monotonic() + max(0.0, self._kill_grace_s)
                while time.monotonic() < deadline:
                    still_alive = False
                    for proc in procs.values():
                        proc.poll()
                        if proc.returncode is None or _group_alive(proc.pid):
                            still_alive = True
                    if not still_alive:
                        break
                    time.sleep(0.02)

                for proc in procs.values():
                    if _group_alive(proc.pid) or proc.poll() is None:
                        _signal_group(proc.pid, signal.SIGKILL)
                for proc in procs.values():
                    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                        proc.wait(timeout=1.0)

            for proc in owned_pipes:
                self._close_pipes(proc)
        finally:
            with self._cond:
                self._terminating -= 1
                self._cond.notify_all()
                while self._terminating > 0:
                    self._cond.wait()

    @staticmethod
    def _close_pipes(proc: subprocess.Popen[bytes]) -> None:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
