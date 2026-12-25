"""Event loop coordinating terminal I/O, timers, background work, and diff rendering."""

from __future__ import annotations

import contextlib
import queue
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from greenlight.events import (
    Event,
    InputParser,
    MouseEvent,
    ResizeEvent,
    TargetTracker,
    TaskResult,
    TimerEvent,
)
from greenlight.terminal import Terminal, TerminalClosed
from greenlight.ui.components import FrameInfo, Page
from greenlight.ui.grid import Grid, ViewportRegion, copy_sequence


class App(Protocol):
    """Screen controller driven by `run_loop`."""

    def on_start(self, ctx: LoopContext) -> None: ...

    def on_event(self, event: Event, ctx: LoopContext) -> None: ...

    def view(self, ctx: LoopContext) -> Page: ...

    def on_stop(self) -> None: ...


@dataclass
class _Timer:
    name: str
    delay_s: float
    deadline: float
    repeat: bool


class LoopContext:
    """Services exposed by the event loop to the application."""

    def __init__(self, terminal: Terminal, cols: int, rows: int) -> None:
        self._terminal = terminal
        self.cols = cols
        self.rows = rows
        self.frame = FrameInfo(layout="too_small", regions=())
        self._grid: Grid | None = None
        self._tasks: queue.Queue[TaskResult] = queue.Queue()
        self._timers: dict[str, _Timer] = {}
        self._running = True
        self._exit_code = 0
        self._dirty = True
        self._layout_stale = True

    def quit(self, exit_code: int = 0) -> None:
        self._running = False
        self._exit_code = exit_code

    def invalidate(self) -> None:
        self._dirty = True
        self._layout_stale = True

    def region_at(self, row: int, col: int) -> ViewportRegion | None:
        region = self.frame.region_at(row, col)
        if region is not None:
            return region
        if self._grid is None:
            return None
        return self._grid.region_at(row, col)

    def submit(self, key: str, fn: Callable[[], Any]) -> None:
        """Run `fn` in a background daemon thread and wake the loop with its TaskResult."""

        def _worker() -> None:
            try:
                value = fn()
            except BaseException as exc:
                self._tasks.put(TaskResult(key=key, error=exc))
            else:
                self._tasks.put(TaskResult(key=key, value=value))
            self._terminal.wake()

        thread = threading.Thread(target=_worker, name=f"greenlight-{key}", daemon=True)
        thread.start()

    def copy(self, text: str) -> None:
        """Send `text` to the clipboard of the user's terminal, which never says whether it took it."""
        self._terminal.write(copy_sequence(text))

    def set_timer(self, name: str, delay_s: float, *, repeat: bool = False) -> None:
        """Schedule or replace a named timer firing a TimerEvent after `delay_s` seconds."""
        now = time.monotonic()
        delay = max(0.0, delay_s)
        self._timers[name] = _Timer(name=name, delay_s=delay, deadline=now + delay, repeat=repeat)

    def cancel_timer(self, name: str) -> None:
        self._timers.pop(name, None)

    def _next_timer_deadline(self) -> float | None:
        if not self._timers:
            return None
        return min(timer.deadline for timer in self._timers.values())

    def _pop_expired_timers(self, now: float) -> list[TimerEvent]:
        fired: list[TimerEvent] = []
        for name in list(self._timers):
            timer = self._timers.get(name)
            if timer is None or now < timer.deadline:
                continue
            fired.append(TimerEvent(name=timer.name))
            if timer.repeat:
                timer.deadline = now + timer.delay_s
            else:
                self._timers.pop(name, None)
        return fired

    def _pop_task_results(self) -> list[TaskResult]:
        results: list[TaskResult] = []
        while True:
            try:
                results.append(self._tasks.get_nowait())
            except queue.Empty:
                break
        return results


def run_loop(
    app: App,
    *,
    terminal: Terminal | None = None,
    wait_for_key: Callable[[], None] | None = None,
) -> int:
    """Run an App on the alternate screen, restoring the terminal on every exit path."""
    term = Terminal() if terminal is None else terminal
    parser = InputParser()
    tracker = TargetTracker()
    prev_grid: Grid | None = None
    stopped = False

    def _stop_once() -> None:
        nonlocal stopped
        if not stopped:
            stopped = True
            app.on_stop()

    try:
        try:
            term.enter()
            try:
                cols, rows = term.size()
                ctx = LoopContext(term, cols, rows)
                app.on_start(ctx)

                def _sync_grid() -> Grid:
                    grid = Grid(ctx.cols, ctx.rows)
                    page = app.view(ctx)
                    ctx.frame = page.render(grid)
                    ctx._grid = grid
                    ctx._layout_stale = False
                    return grid

                while ctx._running:
                    if term.stop_signal is not None:
                        ctx.quit(128 + term.stop_signal)
                        break

                    if term.consume_resized():
                        new_cols, new_rows = term.size()
                        if (new_cols, new_rows) != (ctx.cols, ctx.rows):
                            ctx.cols, ctx.rows = new_cols, new_rows
                            ctx._dirty = True
                            ctx._layout_stale = True
                            app.on_event(ResizeEvent(cols=new_cols, rows=new_rows), ctx)

                    for result in ctx._pop_task_results():
                        ctx._dirty = True
                        ctx._layout_stale = True
                        app.on_event(result, ctx)
                        if not ctx._running:
                            break
                    if not ctx._running:
                        break

                    now = time.monotonic()
                    for timer_event in ctx._pop_expired_timers(now):
                        ctx._dirty = True
                        ctx._layout_stale = True
                        app.on_event(timer_event, ctx)
                        if not ctx._running:
                            break
                    if not ctx._running:
                        break

                    for esc_event in parser.flush_expired(now):
                        ctx._dirty = True
                        ctx._layout_stale = True
                        app.on_event(esc_event, ctx)
                        if not ctx._running:
                            break
                    if not ctx._running:
                        break

                    if ctx._dirty:
                        ctx._dirty = False
                        grid = _sync_grid() if (ctx._layout_stale or ctx._grid is None) else ctx._grid
                        diff = grid.render_diff(prev_grid, no_color=term.no_color)
                        if diff:
                            term.write(diff)
                        prev_grid = grid

                    if term.stop_signal is not None:
                        ctx.quit(128 + term.stop_signal)
                        break

                    deadlines = [d for d in (parser.next_deadline(), ctx._next_timer_deadline()) if d is not None]
                    timeout = None if not deadlines else max(0.0, min(deadlines) - time.monotonic())
                    input_ready, wake_ready = term.wait_readable(timeout)
                    if wake_ready:
                        term.drain_wake()
                    if input_ready:
                        raw = term.read_input()
                        if raw:
                            now = time.monotonic()
                            for parsed in parser.feed(raw, now):
                                if isinstance(parsed, MouseEvent) and parsed.kind in ("press", "release"):
                                    if ctx._layout_stale or ctx._grid is None:
                                        _sync_grid()
                                    hit = ctx._grid.target_at(parsed.row, parsed.col) if ctx._grid is not None else None
                                    target_ev = tracker.handle_mouse(parsed, hit)
                                    if target_ev is not None:
                                        ctx._dirty = True
                                        ctx._layout_stale = True
                                        app.on_event(target_ev, ctx)
                                else:
                                    if (
                                        isinstance(parsed, MouseEvent)
                                        and parsed.kind in ("wheel_up", "wheel_down")
                                        and ctx._layout_stale
                                    ):
                                        ctx.frame = app.view(ctx).measure_frame(ctx.cols, ctx.rows)
                                    ctx._dirty = True
                                    ctx._layout_stale = True
                                    app.on_event(parsed, ctx)
                                if not ctx._running:
                                    break

                return ctx._exit_code
            finally:
                term.restore(signals=False)
        finally:
            # Run application cleanup before printing a traceback or waiting for a key, and before a
            # second signal can end the process with its children still running.
            try:
                _stop_once()
            finally:
                term.restore_signals()
    except TerminalClosed:
        return 0 if term.stop_signal is None else 128 + term.stop_signal
    except Exception:
        # A stop signal wins: writing the error could block on a terminal nobody reads.
        if term.stop_signal is not None:
            return 128 + term.stop_signal
        # Terminal and app cleanup have already run before printing the error.
        with contextlib.suppress(OSError):
            traceback.print_exc(file=sys.stderr)
            sys.stderr.flush()
        if wait_for_key is not None:
            wait_for_key()
        return 1
