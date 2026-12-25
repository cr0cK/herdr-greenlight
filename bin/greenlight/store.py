"""Private whole-file state persistence in HERDR_PLUGIN_STATE_DIR (MON §8)."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from greenlight.prs import PrSnapshot, snapshot_from_dict, snapshot_to_dict

PRS_FILENAME = "prs.json"
DEFAULT_CLOSE_TIMEOUT_S = 5.0

_ACTIVE_GUARD = threading.local()


class _WriteGuard:
    """Coordinate temp-file tracking, timeout cancellation, and cleanup across threads."""

    def __init__(self, lock: threading.Condition) -> None:
        self._lock = lock
        self._aborted = False
        self._active_tmp: Path | None = None

    def is_aborted(self) -> bool:
        with self._lock:
            return self._aborted

    def register_tmp(self, tmp_path: Path) -> bool:
        with self._lock:
            if self._aborted:
                return False
            self._active_tmp = tmp_path
            return True

    def can_commit(self, tmp_path: Path) -> bool:
        with self._lock:
            return not self._aborted and self._active_tmp == tmp_path

    def clear_tmp(self, tmp_path: Path) -> None:
        with self._lock:
            if self._active_tmp == tmp_path:
                self._active_tmp = None

    def abort_and_take_tmp(self) -> Path | None:
        with self._lock:
            self._aborted = True
            tmp_path = self._active_tmp
            self._active_tmp = None
            return tmp_path


def state_dir_from_env(env: Mapping[str, str] | None = None) -> Path | None:
    """Return HERDR_PLUGIN_STATE_DIR as a Path, or None when unset."""
    mapping = os.environ if env is None else env
    raw = mapping.get("HERDR_PLUGIN_STATE_DIR", "").strip()
    if not raw:
        return None
    return Path(raw)


def read_json_file(path: Path) -> Any | None:
    """Read and decode a JSON file; any error counts as absent."""
    try:
        text = path.read_text(encoding="utf-8")
        return json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None


def write_private_json(path: Path, data: Any) -> bool:
    """Atomically write JSON to `path` with mode 0o600 (readable by owner alone)."""
    guard: _WriteGuard | None = getattr(_ACTIVE_GUARD, "guard", None)
    tmp_path: Path | None = None
    try:
        if guard is not None and guard.is_aborted():
            return False
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(path.parent, 0o700)
        encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if guard is not None and guard.is_aborted():
            return False
        fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        tmp_path = Path(raw_tmp)
        if guard is not None and not guard.register_tmp(tmp_path):
            with contextlib.suppress(OSError):
                os.close(fd)
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            tmp_path = None
            return False
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_path, 0o600)
            if guard is not None and not guard.can_commit(tmp_path):
                with contextlib.suppress(OSError):
                    tmp_path.unlink()
                tmp_path = None
                return False
            os.replace(tmp_path, path)
            if guard is not None:
                guard.clear_tmp(tmp_path)
            tmp_path = None
            return True
        except BaseException:
            if guard is not None and tmp_path is not None:
                guard.clear_tmp(tmp_path)
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    tmp_path.unlink()
            raise
    except OSError:
        return False


def snapshot_matches_context(
    snapshot: PrSnapshot,
    *,
    author: str,
    exclude: Sequence[str],
    active_login: str | None,
) -> bool:
    """Return True if a kept PR snapshot matches the current author, exclude set, and gh account."""
    if not active_login or not snapshot.viewer_login:
        return False
    if snapshot.viewer_login.lower() != active_login.lower():
        return False
    if snapshot.author.lower() != author.lower():
        return False
    saved_exclude = {item.lower() for item in snapshot.exclude}
    cur_exclude = {item.lower() for item in exclude}
    return saved_exclude == cur_exclude


def load_pr_snapshot(
    state_dir: Path | None,
    *,
    author: str,
    exclude: Sequence[str],
    active_login: str | None,
) -> PrSnapshot | None:
    """Load the kept PR list if present, valid, and matching author, exclude, and account."""
    if state_dir is None:
        return None
    raw = read_json_file(state_dir / PRS_FILENAME)
    snapshot = snapshot_from_dict(raw)
    if snapshot is None:
        return None
    if not snapshot_matches_context(snapshot, author=author, exclude=exclude, active_login=active_login):
        return None
    return snapshot


def save_pr_snapshot(state_dir: Path | None, snapshot: PrSnapshot) -> bool:
    """Persist the latest PR list atomically with owner-only permissions."""
    if state_dir is None:
        return False
    return write_private_json(state_dir / PRS_FILENAME, snapshot_to_dict(snapshot))


def clear_pr_snapshot(state_dir: Path | None) -> None:
    """Delete the persisted PR list when settings invalidate it (used by P4)."""
    if state_dir is None:
        return
    with contextlib.suppress(OSError):
        (state_dir / PRS_FILENAME).unlink()


class SnapshotWriter:
    """Single-worker background writer: off the event loop, last write wins, clean shutdown."""

    def __init__(
        self,
        state_dir: Path | None,
        *,
        writer: Callable[[Path | None, PrSnapshot], bool] | None = None,
        close_timeout_s: float = DEFAULT_CLOSE_TIMEOUT_S,
    ) -> None:
        self._state_dir = state_dir
        self._writer = writer
        self._close_timeout_s = close_timeout_s
        self._cond = threading.Condition()
        self._guard = _WriteGuard(self._cond)
        self._pending: PrSnapshot | None = None
        self._in_flight = False
        self._closed = False
        self._thread: threading.Thread | None = None

    def schedule(self, snapshot: PrSnapshot) -> None:
        """Queue `snapshot` for background persistence; newer snapshots supersede pending ones."""
        if self._state_dir is None:
            return
        with self._cond:
            if self._closed:
                return
            self._pending = snapshot
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="greenlight-store", daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def cancel_pending(self) -> None:
        """Drop any queued snapshot not yet started (e.g. after filter change)."""
        with self._cond:
            self._pending = None
            self._cond.notify_all()

    def flush(self, timeout: float = DEFAULT_CLOSE_TIMEOUT_S) -> bool:
        """Wait until all scheduled writes finish, returning True when idle."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            while self._pending is not None or self._in_flight:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True

    def close(self, timeout: float | None = None) -> None:
        """Stop accepting writes and wait up to `timeout` for any in-flight write to finish."""
        wait_s = self._close_timeout_s if timeout is None else timeout
        with self._cond:
            self._closed = True
            self._cond.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.0, wait_s))
            if thread.is_alive():
                with self._cond:
                    self._pending = None
                    self._cond.notify_all()
                tmp_path = self._guard.abort_and_take_tmp()
                if tmp_path is not None:
                    with contextlib.suppress(OSError):
                        tmp_path.unlink()

    def _run(self) -> None:
        _ACTIVE_GUARD.guard = self._guard
        try:
            while True:
                with self._cond:
                    while self._pending is None and not self._closed:
                        self._cond.wait()
                    if self._pending is None and self._closed:
                        return
                    snapshot = self._pending
                    self._pending = None
                    self._in_flight = True

                try:
                    fn = save_pr_snapshot if self._writer is None else self._writer
                    fn(self._state_dir, snapshot)
                except Exception:
                    pass
                finally:
                    with self._cond:
                        self._in_flight = False
                        self._cond.notify_all()
        finally:
            _ACTIVE_GUARD.guard = None
