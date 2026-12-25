"""MON-P1 monitor application composing the design system."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from greenlight.events import Event, KeyEvent, MouseEvent, ResizeEvent, TargetEvent
from greenlight.loop import LoopContext, run_loop
from greenlight.ui import Button, Columns, Component, Header, Message, Page, ScrollState, Viewport

EMPTY_MESSAGE = "Nothing to show yet."


class MonitorApp:
    """Foundations screen showing the header and scrollable page content."""

    def __init__(
        self,
        *,
        items: Sequence[Component] | None = None,
        detail_items: Sequence[Component] = (),
    ) -> None:
        self._items: Sequence[Component] = [Message(EMPTY_MESSAGE)] if items is None else items
        self._detail_items: Sequence[Component] = detail_items
        self._list_scroll = ScrollState()
        self._detail_scroll = ScrollState()

    def on_start(self, ctx: LoopContext) -> None:
        pass

    def on_stop(self) -> None:
        pass

    def _active_region_id(self, ctx: LoopContext) -> str:
        return "list" if ctx.frame.layout == "wide" else "main"

    def _scroll_for(self, region_id: str) -> ScrollState | None:
        if region_id in ("main", "list"):
            return self._list_scroll
        if region_id == "detail":
            return self._detail_scroll
        return None

    def on_event(self, event: Event, ctx: LoopContext) -> None:
        if isinstance(event, ResizeEvent):
            self._list_scroll.on_resize()
            self._detail_scroll.on_resize()
            return
        if isinstance(event, KeyEvent):
            if event.key in ("q", "ctrl+c", "esc"):
                ctx.quit(0)
                return
            if event.key == "r":
                return
            region_id = self._active_region_id(ctx)
            state = self._scroll_for(region_id)
            region = ctx.frame.region(region_id)
            if state is None or region is None:
                return
            if event.key == "up":
                state.step(-1, region)
            elif event.key == "down":
                state.step(1, region)
            elif event.key == "page_up":
                state.page(-1, region)
            elif event.key == "page_down":
                state.page(1, region)
            elif event.key == "home":
                state.to_start()
            elif event.key == "end":
                state.to_end(region)
        elif isinstance(event, MouseEvent):
            if event.kind in ("wheel_up", "wheel_down"):
                region = ctx.region_at(event.row, event.col)
                if region is not None:
                    state = self._scroll_for(region.id)
                    if state is not None:
                        state.step(-1 if event.kind == "wheel_up" else 1, region)
        elif isinstance(event, TargetEvent) and event.target.action == "refresh":
            return

    def view(self, ctx: LoopContext) -> Page:
        header = Header(actions=[Button("Refresh", action="refresh", variant="secondary")])
        narrow = Viewport(
            children=self._items,
            scroll=self._list_scroll,
            region_id="main",
        )
        wide = Columns(
            left=Viewport(
                children=self._items,
                scroll=self._list_scroll,
                region_id="list",
            ),
            right=Viewport(
                children=self._detail_items,
                scroll=self._detail_scroll,
                region_id="detail",
            ),
            focus="list",
        )
        return Page(header=header, narrow=narrow, wide=wide)


def run_monitor(*, wait_for_key: Callable[[], None] | None = None) -> int:
    """Start the P1 Greenlight monitor screen."""
    return run_loop(MonitorApp(), wait_for_key=wait_for_key)
