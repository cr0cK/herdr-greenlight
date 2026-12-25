"""MON-P1 monitor application composing the design system."""

from __future__ import annotations

from collections.abc import Callable

from greenlight.events import Event, KeyEvent, MouseEvent, TargetEvent
from greenlight.loop import LoopContext, run_loop
from greenlight.ui import Button, Columns, Header, Message, Page, Viewport

EMPTY_MESSAGE = "Nothing to show yet."


class MonitorApp:
    """Foundations screen showing the header and empty placeholder message."""

    def __init__(self) -> None:
        self._scroll_by_region: dict[str, int] = {}

    def on_start(self, ctx: LoopContext) -> None:
        pass

    def on_stop(self) -> None:
        pass

    def _active_region_id(self, ctx: LoopContext) -> str:
        return "list" if ctx.frame.layout == "wide" else "main"

    def _scroll_region(
        self, ctx: LoopContext, region_id: str, delta: int | None, *, absolute: int | None = None
    ) -> None:
        region = ctx.frame.region(region_id)
        if region is None:
            return
        current = self._scroll_by_region.get(region_id, region.scroll)
        target = absolute if absolute is not None else current + (delta or 0)
        self._scroll_by_region[region_id] = max(0, min(target, region.max_scroll))

    def on_event(self, event: Event, ctx: LoopContext) -> None:
        if isinstance(event, KeyEvent):
            if event.key in ("q", "ctrl+c", "esc"):
                ctx.quit(0)
                return
            if event.key == "r":
                return
            region_id = self._active_region_id(ctx)
            region = ctx.frame.region(region_id)
            if region is None:
                return
            if event.key == "up":
                self._scroll_region(ctx, region_id, -1)
            elif event.key == "down":
                self._scroll_region(ctx, region_id, 1)
            elif event.key == "page_up":
                self._scroll_region(ctx, region_id, -max(1, region.rows))
            elif event.key == "page_down":
                self._scroll_region(ctx, region_id, max(1, region.rows))
            elif event.key == "home":
                self._scroll_region(ctx, region_id, None, absolute=0)
            elif event.key == "end":
                self._scroll_region(ctx, region_id, None, absolute=region.max_scroll)
        elif isinstance(event, MouseEvent):
            if event.kind in ("wheel_up", "wheel_down"):
                region = ctx.region_at(event.row, event.col)
                if region is not None:
                    self._scroll_region(ctx, region.id, -1 if event.kind == "wheel_up" else 1)
        elif isinstance(event, TargetEvent) and event.target.action == "refresh":
            return

    def view(self, ctx: LoopContext) -> Page:
        header = Header(actions=[Button("Refresh", action="refresh", variant="secondary")])
        narrow = Viewport(
            children=[Message(EMPTY_MESSAGE)],
            offset=self._scroll_by_region.get("main", 0),
            region_id="main",
        )
        wide = Columns(
            left=Viewport(
                children=[Message(EMPTY_MESSAGE)],
                offset=self._scroll_by_region.get("list", 0),
                region_id="list",
            ),
            right=Viewport(
                children=[],
                offset=self._scroll_by_region.get("detail", 0),
                region_id="detail",
            ),
            focus="list",
        )
        return Page(header=header, narrow=narrow, wide=wide)


def run_monitor(*, wait_for_key: Callable[[], None] | None = None) -> int:
    """Start the P1 Greenlight monitor screen."""
    return run_loop(MonitorApp(), wait_for_key=wait_for_key)
