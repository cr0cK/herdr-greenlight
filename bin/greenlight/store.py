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
from typing import Any, Generic, Literal, TypeVar

from greenlight.prs import PrSnapshot, snapshot_from_dict, snapshot_to_dict

PRS_FILENAME = "prs.json"
DEFAULT_CLOSE_TIMEOUT_S = 5.0

# A temporary file this old was left by a process that ended in the middle of its write.
STALE_TMP_S = 60.0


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


def _remove_stale_tmp_files(path: Path) -> None:
    with contextlib.suppress(OSError):
        for tmp_path in path.parent.glob(f".{path.name}.*.tmp"):
            with contextlib.suppress(OSError):
                if time.time() - tmp_path.stat().st_mtime > STALE_TMP_S:
                    tmp_path.unlink()


def write_private_json(path: Path, data: Any, *, config: bool = False) -> bool:
    """Atomically write JSON to `path` with mode 0o600 (readable by owner alone)."""
    tmp_path: Path | None = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if config:
            # The target of a link can live in a directory shared with unrelated files.
            encoded = (json.dumps(data, indent=2, allow_nan=False) + "\n").encode()
        else:
            with contextlib.suppress(OSError):
                os.chmod(path.parent, 0o700)
            _remove_stale_tmp_files(path)
            encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        tmp_path = Path(raw_tmp)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
            tmp_path = None
            return True
        except BaseException:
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


T = TypeVar("T")


class BackgroundWriter(Generic[T]):
    """Single-worker background writer: off the event loop, last write wins, clean shutdown."""

    def __init__(
        self,
        state_dir: Path | None,
        *,
        writer: Callable[[Path | None, T], bool],
        close_timeout_s: float = DEFAULT_CLOSE_TIMEOUT_S,
    ) -> None:
        self._state_dir = state_dir
        self._writer = writer
        self._close_timeout_s = close_timeout_s
        self._cond = threading.Condition()
        self._pending: T | None = None
        self._in_flight = False
        self._closed = False
        self._thread: threading.Thread | None = None

    def schedule(self, snapshot: T) -> None:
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
            # A write stuck on a slow disk is left behind: touching the disk here could block the closing
            # too, and the next write removes its temporary file.
            with self._cond:
                self._pending = None

    def _run(self) -> None:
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
                self._writer(self._state_dir, snapshot)
            except Exception:
                pass
            finally:
                with self._cond:
                    self._in_flight = False
                    self._cond.notify_all()


class SnapshotWriter(BackgroundWriter[PrSnapshot | Literal[False]]):
    def __init__(
        self,
        state_dir: Path | None,
        *,
        writer: Callable[[Path | None, PrSnapshot], bool] | None = None,
        close_timeout_s: float = DEFAULT_CLOSE_TIMEOUT_S,
    ) -> None:
        def persist(state: Path | None, snapshot: PrSnapshot | Literal[False]) -> bool:
            if isinstance(snapshot, PrSnapshot):
                return (writer or save_pr_snapshot)(state, snapshot)
            clear_pr_snapshot(state)
            return True

        super().__init__(state_dir, writer=persist, close_timeout_s=close_timeout_s)

    def clear(self) -> None:
        # Serialize deletion behind any replacement that has already started.
        self.schedule(False)
