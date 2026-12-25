"""Independent quota reads and private snapshots, keyed by agent type and command."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import asdict, replace
from pathlib import Path

from greenlight.agents import discover, read_agent
from greenlight.config import BUILTINS, Agent, Config
from greenlight.events import TaskResult
from greenlight.loop import LoopContext
from greenlight.process import ProcessTracker
from greenlight.quotas import Answer, Reading, restore
from greenlight.store import BackgroundWriter, read_json_file, write_private_json

FILENAME = "quotas.json"
OPEN_AGE = 300
INTERVAL = 3600


def _save(state: Path | None, readings: dict[Agent, Reading]) -> bool:
    if state is None:
        return False
    return write_private_json(
        state / FILENAME,
        [{"type": agent.type, "command": agent.command, **asdict(reading)} for agent, reading in readings.items()],
    )


def _load(state: Path | None, agents: dict[Agent, str | None], now: float) -> tuple[dict[Agent, Reading], bool]:
    raw = read_json_file(state / FILENAME) if state else None
    kept = {}
    if not isinstance(raw, list):
        return kept, False
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind, command = item.get("type"), item.get("command")
        if not isinstance(kind, str) or not isinstance(command, str):
            continue
        agent = Agent(kind, command)
        if agent in agents and (reading := restore(kind, item, now)):
            kept[agent] = reading
    return kept, len(raw) != len(kept)


class QuotaMonitor:
    def __init__(self, env: Mapping[str, str], state: Path | None, tracker: ProcessTracker, now: Callable[[], float]):
        self.env, self.state, self.tracker, self.now = env, state, tracker, now
        self.writer = BackgroundWriter(state, writer=_save)
        self.agents: dict[Agent, str | None] | None = None
        self.readings: dict[Agent, Reading] = {}
        self.found: tuple[str, ...] | None = None
        self._cancel: dict[str, threading.Event] = {}
        self._pending: dict[str, Agent] = {}
        self._timers: dict[str, Agent] = {}
        self._workers = threading.Condition()
        self._running = 0
        self._closed = False
        self._sequence = 0
        self._opening: str | None = None
        self._manual = False

    @property
    def busy(self) -> bool:
        return bool(self._opening or self._pending)

    def configure(self, config: Config, ctx: LoopContext) -> None:
        self._sequence += 1
        self._opening = f"discover:{self._sequence}"
        initial = self.agents is None
        self.retain_config(config, ctx)

        def load():
            all_agents = discover(replace(config, hide_agents=()), self.env)
            found = tuple(a.type for a in all_agents if not a.added)
            agents = {a: p for a, p in all_agents.items() if a.added or a.type not in config.hide_agents}
            saved, dirty = _load(self.state, agents, self.now()) if initial else ({}, False)
            return agents, saved, dirty, found

        ctx.submit(self._opening, load)

    def retain_config(self, config: Config, ctx: LoopContext | None = None) -> None:
        if self.agents is not None:
            # Forget removed identities before any queued result can arrive.
            allowed = {Agent(k, k) for k in BUILTINS if k not in config.hide_agents}
            self._retain(allowed.union(config.agents), ctx)

    def _retain(self, allowed: set[Agent], ctx: LoopContext | None) -> None:
        for key, agent in list(self._timers.items()):
            if agent not in allowed:
                if ctx is not None:
                    ctx.cancel_timer(key)
                del self._timers[key]
        for key, agent in self._pending.items():
            if agent not in allowed:
                self._cancel.pop(key).set()
        self._pending = {k: a for k, a in self._pending.items() if a in allowed}
        if self.agents is not None:
            self.agents = {a: p for a, p in self.agents.items() if a in allowed}
        if self.readings.keys() - allowed:
            self.readings = {a: r for a, r in self.readings.items() if a in allowed}
            self.writer.schedule(self.readings.copy())

    def refresh(self, ctx: LoopContext) -> None:
        if self._opening:
            self._manual = True
            return
        for agent in self.agents or ():
            self._start(agent, ctx)

    def _start(self, agent: Agent, ctx: LoopContext) -> None:
        if agent in self._pending.values() or self.agents is None:
            return
        self._sequence += 1
        key = f"quota:{self._sequence}"
        self._pending[key] = agent
        cancel = self._cancel[key] = threading.Event()
        path = self.agents[agent]

        def read():
            with self._workers:
                if self._closed:
                    return None
                self._running += 1
            try:
                return read_agent(agent, path, self.tracker, self.env, self.state, cancel=cancel)
            finally:
                with self._workers:
                    self._running -= 1
                    self._workers.notify_all()

        ctx.submit(key, read)

    def close(self) -> None:
        # After stop_all, let workers remove their private opener directories.
        with self._workers:
            self._closed = True
            self._workers.wait_for(lambda: not self._running, timeout=5)
        self.writer.close()

    def _schedule(self, agent: Agent, ctx: LoopContext, delay: float) -> None:
        for key, value in list(self._timers.items()):
            if agent == value:
                ctx.cancel_timer(key)
                del self._timers[key]
        self._sequence += 1
        key = f"retry:{self._sequence}"
        self._timers[key] = agent
        ctx.set_timer(key, delay)

    def timer(self, name: str, ctx: LoopContext) -> None:
        if agent := self._timers.pop(name, None):
            self._start(agent, ctx)

    def result(self, event: TaskResult, ctx: LoopContext) -> None:
        now = self.now()
        if event.key == self._opening:
            self._opening = None
            if event.error:
                return
            agents, loaded, dirty, self.found = event.value
            # The clock can move back after the file was read.
            saved = {agent: reading for agent, reading in loaded.items() if reading.tried <= now}
            previous = set(self.agents or ())
            self._retain(set(agents), ctx)
            self.agents = agents
            self.readings.update(saved)
            if dirty:
                self.writer.schedule(self.readings.copy())
            for agent in agents:
                if self._manual:
                    self._start(agent, ctx)
                elif agent not in previous:
                    reading = saved.get(agent)
                    if not reading or now - reading.tried > OPEN_AGE:
                        self._start(agent, ctx)
                    else:
                        self._schedule(agent, ctx, INTERVAL - (now - reading.tried))
            self._manual = False
        elif agent := self._pending.pop(event.key, None):
            del self._cancel[event.key]
            answer = event.value if isinstance(event.value, Answer) else Answer("failed", "reported an error")
            self.readings[agent] = Reading.update(now, answer, self.readings.get(agent))
            self.writer.schedule(self.readings.copy())
            self._schedule(agent, ctx, INTERVAL)
