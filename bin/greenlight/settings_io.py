"""One ordered stream of config reads and read-modify-replace operations."""

from __future__ import annotations

import json
import threading
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from greenlight.config import ERR_UNREADABLE, ConfigResult, load_config, validate_config_data
from greenlight.loop import LoopContext
from greenlight.settings import WRITE_ERROR, Change
from greenlight.store import DEFAULT_CLOSE_TIMEOUT_S, write_private_json


@dataclass(frozen=True)
class Outcome:
    result: ConfigResult | None = None
    message: str | None = None
    version: str = ""


def save(path: Path | None, change: Change) -> Outcome:
    if path is None:
        return Outcome(message=WRITE_ERROR)
    try:
        target = path.resolve()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        if isinstance(data, dict):
            try:
                updated = change.apply(data)
            except ValueError as exc:
                return Outcome(validate_config_data(data), str(exc))
            if write_private_json(target, updated, config=True):
                return Outcome(validate_config_data(updated))
    except (OSError, ValueError, RuntimeError, OverflowError):
        pass
    return Outcome(message=WRITE_ERROR)


def open_settings(path: Path | None) -> Outcome:
    try:
        from greenlight.manifest import read_manifest_version

        raw = read_manifest_version()
        version = "v" + raw if len(raw) <= 64 and raw.isprintable() else ""
    except (OSError, ValueError, RuntimeError):
        version = ""
    return Outcome(load_config(path), version=version)


@dataclass
class Job:
    key: str
    path: Path | None
    change: Change | None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    outcome: Outcome | None = None

    def run(self) -> Outcome:
        # Shutdown can take over a submitted job before its worker starts.
        with self._lock:
            if self.outcome is None:
                self.outcome = open_settings(self.path) if self.change is None else save(self.path, self.change)
            return self.outcome


class SettingsQueue:
    def __init__(self, path: Path | None):
        self.path = path
        self.pending: deque[Job] = deque()
        self._sequence = 0

    @property
    def changing_filters(self) -> bool:
        return any(job.change and job.change.key == "exclude" for job in self.pending)

    def submit(self, ctx: LoopContext, change: Change | None = None) -> str:
        self._sequence += 1
        job = Job(f"settings:{self._sequence}", self.path, change)
        self.pending.append(job)
        if len(self.pending) == 1:
            ctx.submit(job.key, job.run)
        return job.key

    def finish(self, key: str, ctx: LoopContext) -> Outcome | None:
        if not self.pending or self.pending[0].key != key:
            return None
        job = self.pending.popleft()
        if self.pending:
            head = self.pending[0]
            ctx.submit(head.key, head.run)
        if job.outcome is not None:
            return job.outcome
        if job.change is None:
            return Outcome(ConfigResult(error=ERR_UNREADABLE, blocks_prs=True))
        return Outcome(message=WRITE_ERROR)

    def close(self) -> list[ConfigResult]:
        if not self.pending:
            return []

        def drain() -> None:
            for job in self.pending:
                job.run()

        worker = threading.Thread(target=drain, daemon=True)
        worker.start()
        worker.join(timeout=DEFAULT_CLOSE_TIMEOUT_S)
        return [job.outcome.result for job in self.pending if job.outcome and job.outcome.result]
