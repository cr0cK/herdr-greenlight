"""Design system components: Page, Header, Button, Columns, Viewport, Heading, Message."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from greenlight.ui.grid import Grid, HitTarget, ScrollAnchor, ViewportRegion
from greenlight.ui.text import display_width, truncate_visible, wrap_text
from greenlight.ui.tokens import (
    ACTION_GAP,
    AGE_GAP_NARROW,
    AGE_GAP_WIDE,
    BACK_BUTTON_WIDTH,
    BACK_MIN_WIDTH,
    COMPACT_ACTION_GAP,
    COMPACT_MAX_WIDTH,
    DIVIDER_ACTIVE_CHAR,
    DIVIDER_CHAR,
    DIVIDER_WIDTH,
    GAP_NONE,
    GAP_ROW,
    HALF_BOTTOM_CHAR,
    HALF_TOP_CHAR,
    HEADER_GAP,
    HEADER_ROWS,
    HEADING_GAP,
    INSET_X,
    LAST_ACTION_WIDTH,
    MIN_COLS,
    MIN_ROWS,
    MIN_TAP_COLS,
    MIN_TAP_ROWS,
    PRIMARY_BUTTON_ROWS,
    PRIMARY_BUTTON_WIDTH,
    RULE_CHAR,
    WIDE_BREAKPOINT,
    style_for,
)

LayoutMode = Literal["too_small", "narrow", "wide"]
ButtonVariant = Literal["primary", "secondary"]
FocusSide = Literal["list", "detail"]
MessageTone = Literal["muted", "warning", "danger"]
MessageGap = Literal["none", "row"]


def layout_for(cols: int, rows: int) -> LayoutMode:
    """Return the active layout mode for a terminal size."""
    if cols < MIN_COLS or rows < MIN_ROWS:
        return "too_small"
    if cols >= WIDE_BREAKPOINT:
        return "wide"
    return "narrow"


class Component(Protocol):
    """Vertical flow component rendered inside a Viewport."""

    def measure(self, width: int) -> int: ...

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int: ...


@dataclass(frozen=True)
class FrameInfo:
    """Layout summary returned after rendering a Page onto a Grid."""

    layout: LayoutMode
    regions: tuple[ViewportRegion, ...]

    def region(self, region_id: str) -> ViewportRegion | None:
        for item in self.regions:
            if item.id == region_id:
                return item
        return None


def _semantic_key(value: Any) -> str:
    if isinstance(value, dict):
        items = ", ".join(f"{k!r}: {_semantic_key(v)}" for k, v in sorted(value.items(), key=lambda kv: repr(kv[0])))
        return "{" + items + "}"
    return repr(value)


@dataclass(frozen=True)
class Button:
    """Interactive control: primary (3-row Open on GitHub) or secondary (header/action)."""

    label: str
    action: str
    variant: ButtonVariant = "primary"
    url: str = ""
    payload: Any = None
    target_id: str | None = None

    def _id(self) -> str:
        if self.target_id is not None:
            return self.target_id
        if self.payload is None and not self.url:
            return f"button:{self.action}"
        return f"button:{self.action!r}:payload={_semantic_key(self.payload)}:url={self.url!r}"

    def measure(self, width: int) -> int:
        if self.variant == "primary":
            return PRIMARY_BUTTON_ROWS
        return MIN_TAP_ROWS

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        if self.variant == "primary":
            usable = max(MIN_TAP_COLS, width - 2 * INSET_X)
            btn_w = min(PRIMARY_BUTTON_WIDTH, usable)
            btn_col = col + INSET_X
            accent = style_for("accent")
            fill = style_for("primary_button")
            text = truncate_visible(self.label, max(1, btn_w - 2))
            pad_total = max(0, btn_w - display_width(text))
            pad_left = pad_total // 2
            grid.fill_rect(row, btn_col, 1, btn_w, HALF_BOTTOM_CHAR, style=accent, link=self.url)
            grid.fill_rect(row + 1, btn_col, 1, btn_w, " ", style=fill, link=self.url)
            grid.put_text(row + 1, btn_col + pad_left, text, style=fill, link=self.url, max_width=btn_w)
            grid.fill_rect(row + 2, btn_col, 1, btn_w, HALF_TOP_CHAR, style=accent, link=self.url)
            grid.register_target(
                HitTarget(
                    id=self._id(),
                    row=row,
                    col=btn_col,
                    rows=PRIMARY_BUTTON_ROWS,
                    cols=btn_w,
                    action=self.action,
                    payload=self.payload,
                    link=self.url,
                )
            )
            return PRIMARY_BUTTON_ROWS

        btn_w = min(width, max(MIN_TAP_COLS, display_width(self.label) + 2 * INSET_X))
        text = truncate_visible(self.label, max(1, btn_w - 2 * INSET_X))
        accent_bold = style_for("accent_strong")
        grid.fill_rect(row, col, MIN_TAP_ROWS, btn_w, " ", style=accent_bold, link=self.url)
        grid.put_text(row + 1, col + INSET_X, text, style=accent_bold, link=self.url, max_width=btn_w - INSET_X)
        grid.register_target(
            HitTarget(
                id=self._id(),
                row=row,
                col=col,
                rows=MIN_TAP_ROWS,
                cols=btn_w,
                action=self.action,
                payload=self.payload,
                link=self.url,
            )
        )
        return MIN_TAP_ROWS


@dataclass(frozen=True)
class Header:
    """Fixed 3-row header: brand + age + actions, or Back + repository/page + version."""

    title: str = "Greenlight"
    age: str = ""
    repository: str = ""
    page: str = ""
    version: str = ""
    back: Button | None = None
    actions: Sequence[Button] = ()

    def draw(self, grid: Grid, width: int) -> int:
        muted = style_for("muted")
        accent_bold = style_for("accent_strong")
        strong = style_for("strong")
        grid.fill_rect(HEADER_ROWS - 1, 0, 1, width, RULE_CHAR, style=muted)

        sub_title = self.repository or self.page
        if sub_title:
            self._draw_subpage(grid, width, sub_title, accent_bold, strong, muted)
        else:
            self._draw_home(grid, width, accent_bold, muted)
        return HEADER_ROWS

    def _draw_subpage(self, grid: Grid, width: int, sub_title: str, accent_bold, strong, muted) -> None:
        title_col = INSET_X
        if self.back is not None:
            min_back = max(MIN_TAP_COLS, BACK_MIN_WIDTH, INSET_X + display_width(self.back.label) + INSET_X)
            back_w = BACK_BUTTON_WIDTH
            ver_need = (INSET_X + display_width(self.version)) if self.version else 0
            if width <= COMPACT_MAX_WIDTH and back_w + INSET_X + display_width(sub_title) + ver_need + INSET_X > width:
                back_w = min_back
            back_w = min(back_w, width)
            label = truncate_visible(self.back.label, max(1, back_w - INSET_X))
            grid.put_text(1, INSET_X, label, style=accent_bold, link=self.back.url, max_width=back_w - INSET_X)
            grid.register_target(
                HitTarget(
                    id=self.back._id(),
                    row=0,
                    col=0,
                    rows=HEADER_ROWS,
                    cols=back_w,
                    action=self.back.action,
                    payload=self.back.payload,
                    link=self.back.url,
                )
            )
            title_col = back_w + INSET_X

        show_version = bool(self.version)
        ver_w = display_width(self.version) if show_version else 0
        if show_version and width <= COMPACT_MAX_WIDTH:
            needed = title_col + display_width(sub_title) + INSET_X + ver_w + INSET_X
            if needed > width:
                show_version = False

        if show_version:
            ver_col = max(title_col, width - INSET_X - ver_w)
            grid.put_text(1, ver_col, self.version, style=muted, max_width=width - ver_col)
            title_max = max(0, ver_col - INSET_X - title_col)
        else:
            title_max = max(0, width - INSET_X - title_col)

        if title_max > 0:
            grid.put_text(1, title_col, truncate_visible(sub_title, title_max), style=strong, max_width=title_max)

    def _draw_home(self, grid: Grid, width: int, accent_bold, muted) -> None:
        brand = truncate_visible(self.title, max(1, width - 2 * INSET_X))
        brand_w = grid.put_text(1, INSET_X, brand, style=accent_bold, max_width=width - INSET_X)
        brand_end = INSET_X + brand_w

        actions = list(self.actions)
        if not actions:
            if self.age:
                gap = AGE_GAP_WIDE if width >= WIDE_BREAKPOINT else AGE_GAP_NARROW
                avail = width - brand_end - gap - INSET_X
                if display_width(self.age) <= avail:
                    grid.put_text(1, brand_end + gap, self.age, style=muted, max_width=avail)
            return

        # Compute right-aligned action slots; the last action reserves LAST_ACTION_WIDTH so
        # Refresh <-> Refreshing… never shifts any preceding action.
        slots: list[tuple[Button, int, int]] = []
        for idx, act in enumerate(actions):
            is_last = idx == len(actions) - 1
            label_w = display_width(act.label)
            if is_last:
                slot_w = max(LAST_ACTION_WIDTH, label_w + INSET_X, MIN_TAP_COLS)
                trail = INSET_X
            else:
                slot_w = max(MIN_TAP_COLS, label_w + ACTION_GAP)
                trail = ACTION_GAP
            slots.append((act, slot_w, trail))

        actions_total = sum(slot_w for _, slot_w, _ in slots)
        age_gap = AGE_GAP_WIDE if width >= WIDE_BREAKPOINT else AGE_GAP_NARROW
        show_age = False
        if self.age:
            age_w = display_width(self.age)
            # Keep at least one blank cell between the age and the first action.
            if brand_end + age_gap + age_w + 1 + actions_total <= width:
                show_age = True

        # Compact degradation: after dropping age, drop one blank cell before Refresh if still tight.
        if not show_age and brand_end + actions_total > width and len(slots) >= 2:
            prev_act, prev_w, prev_trail = slots[-2]
            if prev_trail > COMPACT_ACTION_GAP and prev_w - 1 >= MIN_TAP_COLS:
                slots[-2] = (prev_act, prev_w - 1, prev_trail - 1)
                actions_total -= 1

        cursor = width
        for act, slot_w, trail in reversed(slots):
            start_col = max(0, cursor - slot_w)
            actual_w = cursor - start_col
            label_w = display_width(act.label)
            label_col = max(start_col, cursor - trail - label_w)
            grid.put_text(
                1,
                label_col,
                truncate_visible(act.label, max(1, actual_w)),
                style=accent_bold,
                link=act.url,
                max_width=cursor - label_col,
            )
            grid.register_target(
                HitTarget(
                    id=act._id(),
                    row=0,
                    col=start_col,
                    rows=HEADER_ROWS,
                    cols=actual_w,
                    action=act.action,
                    payload=act.payload,
                    link=act.url,
                )
            )
            cursor = start_col

        if show_age:
            grid.put_text(1, brand_end + age_gap, self.age, style=muted, max_width=max(0, cursor - brand_end - age_gap))


@dataclass(frozen=True)
class Heading:
    """Section heading: bold accent label followed by a dim horizontal rule."""

    text: str

    def measure(self, width: int) -> int:
        return 1

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = max(0, width - 2 * INSET_X)
        if usable <= 0:
            return 1
        label = truncate_visible(self.text, usable)
        written = grid.put_text(row, col + INSET_X, label, style=style_for("accent_strong"), max_width=usable)
        rule_start = col + INSET_X + written + HEADING_GAP
        rule_end = col + width - INSET_X
        if rule_end > rule_start:
            grid.fill_rect(row, rule_start, 1, rule_end - rule_start, RULE_CHAR, style=style_for("muted"))
        return 1


@dataclass(frozen=True)
class Message:
    """Wrapped status, empty-state, or error message with semantic tone and optional trailing gap."""

    text: str
    tone: MessageTone = "muted"
    gap: MessageGap = "none"

    def _lines(self, width: int) -> list[str]:
        usable = max(1, width - 2 * INSET_X)
        return wrap_text(self.text, usable)

    def measure(self, width: int) -> int:
        extra = GAP_ROW if self.gap == "row" else GAP_NONE
        return len(self._lines(width)) + extra

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        style = style_for(self.tone)
        lines = self._lines(width)
        for idx, line in enumerate(lines):
            grid.put_text(row + idx, col + INSET_X, line, style=style, max_width=usable)
        extra = GAP_ROW if self.gap == "row" else GAP_NONE
        return len(lines) + extra


def _anchor_for_offset(heights: Sequence[int], offset: int) -> ScrollAnchor:
    y = 0
    for idx, h in enumerate(heights):
        if h <= 0:
            continue
        if offset < y + h:
            return ScrollAnchor(child=idx, row=offset - y, rows=h)
        y += h
    if heights:
        last = len(heights) - 1
        return ScrollAnchor(child=last, row=max(0, heights[last] - 1), rows=max(1, heights[last]))
    return ScrollAnchor()


class ScrollState:
    """Track scroll offset and content anchor for a scrollable column across resizes."""

    def __init__(self) -> None:
        self.offset: int = 0
        self.anchor: ScrollAnchor = ScrollAnchor()
        self._use_anchor: bool = False
        self._moved: bool = False

    def step(self, delta: int, region: ViewportRegion | None) -> bool:
        if region is None:
            return False
        base = min(self.offset, region.max_scroll)
        return self.scroll_to(base + delta, region)

    def page(self, direction: int, region: ViewportRegion | None) -> bool:
        if region is None:
            return False
        return self.step(direction * max(1, region.rows), region)

    def to_start(self) -> bool:
        changed = self.offset != 0 or self._use_anchor
        self.offset = 0
        self.anchor = ScrollAnchor()
        self._use_anchor = False
        return changed

    def to_end(self, region: ViewportRegion | None) -> bool:
        if region is None:
            return False
        return self.scroll_to(region.max_scroll, region)

    def scroll_to(self, target: int, region: ViewportRegion | None) -> bool:
        if region is None:
            return False
        clamped = max(0, min(target, region.max_scroll))
        changed = clamped != self.offset or self._use_anchor
        self.offset = clamped
        self._use_anchor = False
        self._moved = True
        return changed

    def on_resize(self) -> None:
        """Restore the first visible child and row on the next layout pass."""
        # A scroll not drawn yet is newer than the anchor of the last frame.
        self._use_anchor = not self._moved

    def sync(self, region: ViewportRegion | None) -> None:
        """Reconcile stored scroll state with what the viewport clamped."""
        if region is None:
            return
        self.offset = region.scroll
        self.anchor = region.anchor
        self._use_anchor = False
        self._moved = False


@dataclass(frozen=True)
class Viewport:
    """Vertically scrollable region clipping children and offsetting hit targets."""

    children: Sequence[Component] = ()
    offset: int = 0
    anchor: ScrollAnchor | None = None
    scroll: ScrollState | None = None
    region_id: str = "main"

    def draw(self, grid: Grid, row: int, col: int, height: int, width: int) -> ViewportRegion:
        if height <= 0 or width <= 0:
            region = ViewportRegion(self.region_id, row, col, max(0, height), max(0, width), 0, 0, 0)
            grid.register_region(region)
            return region

        heights = [child.measure(width) for child in self.children]
        content_height = sum(heights)
        max_scroll = max(0, content_height - height)

        active_anchor = self.scroll.anchor if (self.scroll is not None and self.scroll._use_anchor) else self.anchor
        if active_anchor is not None and heights:
            idx = max(0, min(active_anchor.child, len(heights) - 1))
            child_start = sum(heights[:idx])
            # A text that wraps otherwise keeps its place in proportion.
            in_child = min(active_anchor.row * heights[idx] // active_anchor.rows, max(0, heights[idx] - 1))
            requested = child_start + in_child
        elif self.scroll is not None:
            requested = self.scroll.offset
        else:
            requested = self.offset

        scroll_pos = max(0, min(requested, max_scroll))
        resolved_anchor = _anchor_for_offset(heights, scroll_pos)

        if content_height > 0:
            virtual = Grid(width, content_height)
            y = 0
            for child in self.children:
                y += child.draw(virtual, y, 0, width)
            visible_rows = min(height, content_height - scroll_pos)
            grid.blit(virtual, row, col, src_row=scroll_pos, src_col=0, rows=visible_rows, cols=width)

        region = ViewportRegion(
            id=self.region_id,
            row=row,
            col=col,
            rows=height,
            cols=width,
            content_height=content_height,
            scroll=scroll_pos,
            max_scroll=max_scroll,
            anchor=resolved_anchor,
        )
        grid.register_region(region)
        if self.scroll is not None:
            self.scroll.sync(region)
        return region


@dataclass(frozen=True)
class Columns:
    """Two equal columns separated by a focus-aware vertical divider."""

    left: Viewport
    right: Viewport
    focus: FocusSide = "list"

    def draw(self, grid: Grid, row: int, col: int, height: int, width: int) -> None:
        left_width = width // 2
        right_width = width - left_width
        self.left.draw(grid, row, col, height, left_width)
        # Draw the divider on the last cell of the list's 2-cell trailing padding.
        divider_col = col + left_width - DIVIDER_WIDTH
        if self.focus == "detail":
            grid.fill_rect(row, divider_col, height, DIVIDER_WIDTH, DIVIDER_ACTIVE_CHAR, style=style_for("accent"))
        else:
            grid.fill_rect(row, divider_col, height, DIVIDER_WIDTH, DIVIDER_CHAR, style=style_for("muted"))
        self.right.draw(grid, row, col + left_width, height, right_width)


@dataclass(frozen=True)
class Page:
    """Root screen layout handling Too small, narrow/wide breakpoints, header, body, and footer."""

    header: Header
    narrow: Viewport | None = None
    wide: Columns | None = None
    body: Viewport | None = None
    footer: Message | None = None

    def render(self, grid: Grid) -> FrameInfo:
        layout = layout_for(grid.cols, grid.rows)
        if layout == "too_small":
            label = "Too small"
            if grid.rows >= 3 and grid.cols >= display_width(label) + 2 * INSET_X:
                grid.put_text(1, INSET_X, label, style=style_for("muted"))
            elif grid.rows > 0 and grid.cols > 0:
                grid.put_text(0, 0, truncate_visible(label, grid.cols), style=style_for("muted"))
            return FrameInfo(layout="too_small", regions=())

        self.header.draw(grid, grid.cols)
        body_top = HEADER_ROWS + HEADER_GAP
        avail_rows = max(0, grid.rows - body_top)
        footer_h = min(avail_rows, self.footer.measure(grid.cols)) if self.footer is not None else 0
        body_height = max(0, avail_rows - footer_h)

        if layout == "wide" and self.wide is not None:
            self.wide.draw(grid, body_top, 0, body_height, grid.cols)
        else:
            viewport = self.narrow if self.narrow is not None else self.body
            if viewport is not None:
                viewport.draw(grid, body_top, 0, body_height, grid.cols)

        if self.footer is not None and footer_h > 0:
            self.footer.draw(grid, body_top + body_height, 0, grid.cols)

        return FrameInfo(layout=layout, regions=tuple(grid.regions))
