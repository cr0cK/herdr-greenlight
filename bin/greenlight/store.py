"""Private whole-file state persistence in HERDR_PLUGIN_STATE_DIR (MON §8)."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from greenlight.prs import PrSnapshot, snapshot_from_dict, snapshot_to_dict

PRS_FILENAME = "prs.json"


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
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def write_private_json(path: Path, data: Any) -> bool:
    """Atomically write JSON to `path` with mode 0o600 (readable by owner alone)."""
    tmp_path: Path | None = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(path.parent, 0o700)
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
