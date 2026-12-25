"""Design system components: layout, chrome, pull request rows, and detail views."""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar, Literal, Protocol

from greenlight.markdown import (
    CodeBlock,
    HeadingBlock,
    InlineSpan,
    ListItemBlock,
    MarkdownBlock,
    ParagraphBlock,
    QuoteBlock,
    RuleBlock,
    TableAlign,
    TableBlock,
    TruncatedBlock,
)
from greenlight.ui.grid import Grid, HitTarget, ScrollAnchor, ViewportRegion
from greenlight.ui.text import display_width, sanitize, truncate_visible, wrap_text
from greenlight.ui.tokens import (
    ACTION_GAP,
    AGE_GAP_NARROW,
    AGE_GAP_WIDE,
    ARROW_RIGHT,
    BACK_BUTTON_WIDTH,
    BACK_MIN_WIDTH,
    BADGE_LEFT_CHAR,
    BADGE_RIGHT_CHAR,
    BAR_EMPTY_CHAR,
    BAR_FILLED_CHAR,
    BULLET_CHAR,
    CHECK_SIGNS,
    COMPACT_ACTION_GAP,
    COMPACT_MAX_WIDTH,
    DETAIL_BLOCK_GAP,
    DIVIDER_ACTIVE_CHAR,
    DIVIDER_CHAR,
    DIVIDER_WIDTH,
    FIELD_GAP,
    GAP_NONE,
    GAP_ROW,
    GUTTER_WIDTH,
    HALF_BOTTOM_CHAR,
    HALF_TOP_CHAR,
    HEADER_GAP,
    HEADER_ROWS,
    HEADING_GAP,
    INSET_X,
    LABEL_GAP,
    LABEL_PAD_X,
    LAST_ACTION_WIDTH,
    LIST_INDENT_STEP,
    MAX_LIST_DEPTH,
    MIDDLE_DOT,
    MIN_COLS,
    MIN_ROWS,
    MIN_SETTINGS_TAP_ROWS,
    MIN_TABLE_COLUMN,
    MIN_TAP_COLS,
    MIN_TAP_ROWS,
    MINUS_SIGN,
    ORDERED_LIST_PUNCT,
    PR_ROW_HEIGHT,
    PRIMARY_BUTTON_ROWS,
    PRIMARY_BUTTON_WIDTH,
    QUOTA_BAR_CELLS,
    QUOTA_BAR_MIN_CELLS,
    QUOTA_LABEL_WIDTH,
    QUOTA_PERCENT_WIDTH,
    QUOTE_PREFIX_WIDTH,
    RULE_CHAR,
    SELECTION_ACTIVE_CHAR,
    SELECTION_INACTIVE_CHAR,
    SETTINGS_WIDTH,
    SIGN_WIDTH,
    STATUS_META,
    TABLE_COL_GAP,
    TABLE_LIST_HEADER_DIVISOR,
    TASK_CHECKED_MARKER,
    TASK_UNCHECKED_MARKER,
    WIDE_BREAKPOINT,
    Style,
    badge_edge_style,
    badge_style,
    label_style,
    status_sign_style,
    style_for,
)

LayoutMode = Literal["too_small", "narrow", "wide"]
ButtonVariant = Literal["primary", "secondary"]
FocusSide = Literal["list", "detail"]
MessageTone = Literal["muted", "warning", "danger"]
MessageGap = Literal["none", "row"]
QuotaTone = Literal["normal", "warning", "full", "stale"]
SelectionState = Literal["off", "active", "inactive"]
CheckStatus = Literal["failed", "pending", "cancelled", "passed", "skipped", "unavailable", "none"]
CheckItemStatus = Literal["failed", "pending"]
DetailState = Literal["Open", "Draft"]
TextVariant = Literal["plain", "heading", "bold", "italic", "quote", "code", "link", "rule"]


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

    def region_at(self, row: int, col: int) -> ViewportRegion | None:
        for item in reversed(self.regions):
            if item.contains(row, col):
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
    scroll_key: str | None = None

    size: Literal["standard", "adjustment"] = "standard"

    def _id(self) -> str:
        if self.target_id is not None:
            return self.target_id
        if self.payload is None and not self.url:
            return f"button:{self.action}"
        return f"button:{self.action!r}:payload={_semantic_key(self.payload)}:url={self.url!r}"

    def measure(self, width: int) -> int:
        if self.size == "adjustment":
            return MIN_SETTINGS_TAP_ROWS
        if self.variant == "primary":
            return PRIMARY_BUTTON_ROWS
        return MIN_TAP_ROWS

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        if self.size == "adjustment":
            grid.put_text(row, col + width - INSET_X - 1, self.label, style=style_for("accent_strong"))
            grid.register_target(
                HitTarget(self._id(), row, col, MIN_SETTINGS_TAP_ROWS, width, self.action, self.payload)
            )
            return MIN_SETTINGS_TAP_ROWS
        if self.variant == "primary":
            usable = max(MIN_TAP_COLS, width - 2 * INSET_X)
            btn_w = min(PRIMARY_BUTTON_WIDTH, usable)
            btn_col = col + INSET_X
            edge = style_for("success")
            fill = style_for("primary_button")
            text = truncate_visible(self.label, max(1, btn_w - 2))
            pad_total = max(0, btn_w - display_width(text))
            pad_left = pad_total // 2
            grid.fill_rect(row, btn_col, 1, btn_w, HALF_BOTTOM_CHAR, style=edge, link=self.url)
            grid.fill_rect(row + 1, btn_col, 1, btn_w, " ", style=fill, link=self.url)
            grid.put_text(row + 1, btn_col + pad_left, text, style=fill, link=self.url, max_width=btn_w)
            grid.fill_rect(row + 2, btn_col, 1, btn_w, HALF_TOP_CHAR, style=edge, link=self.url)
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
    scroll_key: str | None = None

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
    scroll_key: str | None = None

    indent: Literal["normal", "agent"] = "normal"

    def _inset(self) -> int:
        return 2 * INSET_X if self.indent == "agent" else INSET_X

    def _lines(self, width: int) -> list[str]:
        usable = max(1, width - self._inset() - INSET_X)
        return wrap_text(self.text, usable)

    def measure(self, width: int) -> int:
        extra = GAP_ROW if self.gap == "row" else GAP_NONE
        return len(self._lines(width)) + extra

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = max(1, width - self._inset() - INSET_X)
        style = style_for(self.tone)
        lines = self._lines(width)
        for idx, line in enumerate(lines):
            grid.put_text(row + idx, col + self._inset(), line, style=style, max_width=usable)
        extra = GAP_ROW if self.gap == "row" else GAP_NONE
        return len(lines) + extra


@dataclass(frozen=True)
class AgentName:
    name: str
    scroll_key: str

    def measure(self, width: int) -> int:
        return 1

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = width - 2 * INSET_X
        grid.put_text(
            row, col + INSET_X, truncate_visible(self.name, usable), style=style_for("strong"), max_width=usable
        )
        return 1


@dataclass(frozen=True)
class QuotaGauge:
    label: str
    used: float
    percent: int
    pace: float | None
    reset: str
    tone: QuotaTone
    expired: bool
    scroll_key: str
    gap: MessageGap = "none"

    def _layout(self, width: int) -> tuple[int, int, list[str]]:
        start = 2 * INSET_X + max(QUOTA_LABEL_WIDTH, display_width(self.label) + 1)
        if self.expired:
            return start, 0, wrap_text(self.reset, width - start)
        cells = QUOTA_BAR_CELLS
        reset = self.reset
        room = width - start - QUOTA_PERCENT_WIDTH - FIELD_GAP
        if cells + len(reset) > room:
            reset = reset.removeprefix("resets ")
            cells = max(QUOTA_BAR_MIN_CELLS, min(cells, room - len(reset)))
            if cells + len(reset) > room:
                reset = reset.removeprefix("in ")
        # A long, nonstandard duration can leave too little room even at minimum width.
        return start, cells, ([reset] if cells + len(reset) <= room else ["", reset])

    def measure(self, width: int) -> int:
        return len(self._layout(width)[2]) + (GAP_ROW if self.gap == "row" else GAP_NONE)

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        start, cells, lines = self._layout(width)
        muted = style_for("muted")
        grid.put_text(row, col + 2 * INSET_X, self.label, style=muted)
        if cells:
            color = style_for(
                {
                    "normal": "success_strong",
                    "warning": "warning_strong",
                    "full": "danger_strong",
                    "stale": "muted_strong",
                }[self.tone]
            )
            filled = int(self.used * cells / 100 + 0.5)
            mark = min(cells - 1, int(self.pace * cells + 0.5)) if self.pace is not None else None
            for index in range(cells):
                glyph = DIVIDER_CHAR if index == mark else BAR_FILLED_CHAR if index < filled else BAR_EMPTY_CHAR
                grid.put_text(
                    row, col + start + index, glyph, style=color if index < filled else style_for("muted_strong")
                )
            percent = f"{self.percent} %"
            grid.put_text(row, col + start + cells + QUOTA_PERCENT_WIDTH - len(percent), percent, style=color)
        for i, line in enumerate(lines):
            x = start + cells + QUOTA_PERCENT_WIDTH + FIELD_GAP if cells and not i else start
            grid.put_text(row + i, col + x, line, style=muted, max_width=width - x)
        return self.measure(width)


def quota_section(rows: Sequence[AgentName | QuotaGauge | Message]) -> list[Component]:
    """Keep the rows separate so each window can anchor a scrolling page, with a gap after the last."""
    return [*rows[:-1], replace(rows[-1], gap="row")]


def _draw_filled(grid: Grid, row: int, col: int, text: str, style: Style, max_width: int) -> int:
    """Draw `text` on a filled background that ends in half cells, and return the cells it took."""
    if max_width <= 0:
        return 0
    if max_width <= 2 * LABEL_PAD_X:
        return grid.put_text(row, col, truncate_visible(text, max_width), style=style, max_width=max_width)
    text = truncate_visible(text, max_width - 2 * LABEL_PAD_X)
    edge = badge_edge_style(style)
    cursor = col + grid.put_text(row, col, BADGE_LEFT_CHAR, style=edge)
    cursor += grid.put_text(row, cursor, text, style=style)
    cursor += grid.put_text(row, cursor, BADGE_RIGHT_CHAR, style=edge)
    return cursor - col


@dataclass(frozen=True)
class Label:
    """GitHub label badge with ITU-R BT.601 brightness-based ink (MON §5)."""

    name: str
    swatch_hex: str | None = None

    def cell_width(self) -> int:
        return display_width(sanitize(self.name)) + 2 * LABEL_PAD_X

    def draw_inline(self, grid: Grid, row: int, col: int, max_width: int) -> int:
        return _draw_filled(grid, row, col, sanitize(self.name), label_style(self.swatch_hex), max_width)


@dataclass(frozen=True)
class Badge:
    """Short state or count on a filled background, in a color of the design system (MON §5)."""

    text: str
    color: str

    def cell_width(self) -> int:
        return display_width(self.text) + 2 * LABEL_PAD_X

    def draw_inline(self, grid: Grid, row: int, col: int, max_width: int) -> int:
        return _draw_filled(grid, row, col, self.text, badge_style(self.color), max_width)


@dataclass(frozen=True)
class PullRequestItem:
    """Three-row pull request list target with status sign, badges, labels, and selection bar."""

    status: CheckStatus
    number: int
    title: str
    repo: str
    ci_count: str
    age: str
    failed: int = 0
    pending: int = 0
    skipped: int = 0
    cancelled: int = 0
    labels: Sequence[Label] = ()
    total_labels: int = 0
    scroll_key: str | None = None
    draft: bool = False
    selection: SelectionState = "off"
    action: str = "select_pr"
    payload: Any = None

    def _id(self) -> str:
        if self.scroll_key is not None:
            return self.scroll_key
        return f"pr:{_semantic_key(self.payload)}:{self.number}"

    def measure(self, width: int) -> int:
        return PR_ROW_HEIGHT

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        sign, _, _, status_color = STATUS_META[self.status]
        muted = style_for("muted")

        # Selection bar occupies col 0 on rows 0 and 1 (MON §4).
        if self.selection == "active":
            accent = style_for("accent")
            grid.put_text(row, col, SELECTION_ACTIVE_CHAR, style=accent, max_width=1)
            grid.put_text(row + 1, col, SELECTION_ACTIVE_CHAR, style=accent, max_width=1)
        elif self.selection == "inactive":
            grid.put_text(row, col, SELECTION_INACTIVE_CHAR, style=muted, max_width=1)
            grid.put_text(row + 1, col, SELECTION_INACTIVE_CHAR, style=muted, max_width=1)

        right_edge = col + max(0, width - INSET_X)
        # Row 0: status sign, `#<number>` badge, title, and the CI badge at the right edge.
        sign_col = col + GUTTER_WIDTH
        if sign_col < right_edge:
            grid.put_text(row, sign_col, sign, style=status_sign_style(self.status), max_width=right_edge - sign_col)

        start = sign_col + SIGN_WIDTH
        number = Badge(f"#{self.number}", "number")
        cursor = start + number.draw_inline(grid, row, start, right_edge - start) + LABEL_GAP
        ci = Badge("No CI" if self.status == "none" else f"CI {self.ci_count}", status_color)
        ci_col = right_edge - ci.cell_width()
        if ci_col >= cursor:
            ci.draw_inline(grid, row, ci_col, right_edge - ci_col)
            title_avail = ci_col - LABEL_GAP - cursor
            if title_avail > 0:
                title = truncate_visible(sanitize(self.title), title_avail)
                grid.put_text(row, cursor, title, style=style_for("strong"), max_width=title_avail)

        # Row 1: repository, state, check counts and labels, and the age at the right edge.
        if right_edge > start:
            self._draw_second_row(grid, row + 1, start, right_edge, width)

        grid.register_target(
            HitTarget(
                id=self._id(),
                row=row,
                col=col,
                rows=PR_ROW_HEIGHT,
                cols=max(0, width),
                action=self.action,
                payload=self.payload,
            )
        )
        return PR_ROW_HEIGHT

    def _count_badges(self) -> list[Badge]:
        counts = (
            (self.failed, "failed", "danger"),
            (self.pending, "pending", "warning"),
            (self.skipped, "skipped", "neutral"),
            (self.cancelled, "cancelled", "neutral"),
        )
        return [Badge(f"{count} {word}", color) for count, word, color in counts if count > 0]

    def _draw_second_row(self, grid: Grid, row: int, start_col: int, right_edge: int, total_width: int) -> None:
        muted = style_for("muted")
        clean_age = sanitize(self.age)
        if clean_age:
            age_col = max(start_col, right_edge - display_width(clean_age))
            grid.put_text(row, age_col, clean_age, style=muted, max_width=right_edge - age_col)
            right_edge = age_col - FIELD_GAP
        avail = right_edge - start_col
        if avail <= 0:
            return

        # MON §3: a line too short drops the labels, then the counts from the last, then cuts the repository,
        # then drops the state. The count that names a failed or pending status stays: its sign only has a color.
        clean_repo = sanitize(self.repo)
        badges = [Badge("Draft", "neutral") if self.draft else Badge("Ready", "ready"), *self._count_badges()]
        all_badges = len(badges)
        kept = 2 if self.status in ("failed", "pending") else 1
        repo_w = display_width(clean_repo)
        while len(badges) > kept and repo_w + _badges_width(badges) > avail:
            badges.pop()
        if len(badges) > 1 and _badges_width(badges) > avail:
            del badges[0]
        repo_budget = avail - _badges_width(badges)
        cursor = start_col
        if repo_budget > 0:
            cursor += grid.put_text(
                row, cursor, truncate_visible(clean_repo, repo_budget), style=muted, max_width=repo_budget
            )
        for badge in badges:
            cursor += LABEL_GAP
            cursor += badge.draw_inline(grid, row, cursor, right_edge - cursor)
        if len(badges) == all_badges:
            self._draw_labels(grid, row, cursor, right_edge, total_width)

    def _draw_labels(self, grid: Grid, row: int, cursor: int, right_edge: int, total_width: int) -> None:
        total = max(self.total_labels, len(self.labels))
        for shown in range(len(self.labels), -1, -1):
            overflow = f"+{total - shown}" if total > shown else ""
            # A compact width shows no lone `+N` (MON §3).
            if (not overflow and not shown) or (not shown and total_width <= COMPACT_MAX_WIDTH):
                return
            labels = self.labels[:shown]
            needed = _badges_width(labels) + (LABEL_GAP + display_width(overflow) if overflow else 0)
            if needed > right_edge - cursor:
                continue
            for label in labels:
                cursor += LABEL_GAP
                cursor += label.draw_inline(grid, row, cursor, right_edge - cursor)
            if overflow:
                grid.put_text(row, cursor + LABEL_GAP, overflow, style=style_for("muted"))
            return


def _badges_width(badges: Sequence[Badge | Label]) -> int:
    """Cells the badges take, each after its gap."""
    return sum(LABEL_GAP + badge.cell_width() for badge in badges)


@dataclass(frozen=True)
class Title:
    """Complete pull request title wrapped across as many lines as needed (MON §6)."""

    text: str
    scroll_key: str | None = None

    def _lines(self, width: int) -> list[str]:
        usable = max(1, width - 2 * INSET_X)
        return wrap_text(self.text, usable)

    def measure(self, width: int) -> int:
        return len(self._lines(width))

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        strong = style_for("strong")
        lines = self._lines(width)
        for idx, line in enumerate(lines):
            grid.put_text(row + idx, col + INSET_X, line, style=strong, max_width=usable)
        return len(lines)


def _flow_runs(
    pieces: Sequence[Sequence[tuple[str, Style]]],
    sep: tuple[str, Style],
    usable: int,
) -> list[list[tuple[str, Style]]]:
    """Flow multi-part pieces onto lines, keeping each piece whole unless wider than `usable`."""
    sep_text, sep_style = sep
    sep_w = display_width(sep_text)
    lines: list[list[tuple[str, Style]]] = []
    cur: list[tuple[str, Style]] = []
    cur_w = 0

    for piece in pieces:
        piece_w = sum(display_width(t) for t, _ in piece)
        if cur and cur_w + sep_w + piece_w <= usable:
            if sep_text:
                cur.append((sep_text, sep_style))
                cur_w += sep_w
            cur.extend(piece)
            cur_w += piece_w
            continue
        if cur:
            lines.append(cur)
            cur = []
            cur_w = 0
        if piece_w <= usable:
            cur = list(piece)
            cur_w = piece_w
        else:
            # Cut only a single piece longer than the line (MON §3).
            rem = usable
            clipped: list[tuple[str, Style]] = []
            for t, st in piece:
                if rem <= 0:
                    break
                tw = display_width(t)
                if tw <= rem:
                    clipped.append((t, st))
                    rem -= tw
                else:
                    clipped.append((truncate_visible(t, rem), st))
                    rem = 0
            lines.append(clipped)
    if cur:
        lines.append(cur)
    return lines or [[]]


@dataclass(frozen=True)
class Metadata:
    """Pull request state, author, age, branches, diff stats, and labels (MON §6)."""

    state: DetailState
    author: str
    age: str
    head: str
    base: str
    additions: int
    deletions: int
    labels: Sequence[Label] = ()
    total_labels: int = 0
    scroll_key: str | None = None

    def _state_lines(self, usable: int) -> list[list[tuple[str, Style]]]:
        muted = style_for("muted")
        state_style = style_for("draft_strong") if self.state == "Draft" else style_for("success_strong")
        pieces: list[list[tuple[str, Style]]] = [
            [(self.state, state_style)],
            [(sanitize(self.author), muted)],
        ]
        clean_age = sanitize(self.age)
        if clean_age:
            pieces.append([(clean_age, muted)])
        return _flow_runs(pieces, (MIDDLE_DOT, muted), usable)

    def _branch_lines(self, usable: int) -> list[list[tuple[str, Style]]]:
        branch = style_for("branch")
        added_st = style_for("added_strong")
        removed_st = style_for("removed")
        head = sanitize(self.head)
        base = sanitize(self.base)
        added = f"+{self.additions}"
        removed = f"{MINUS_SIGN}{self.deletions}"

        full_branch = f"{head}{ARROW_RIGHT}{base}"
        if display_width(full_branch) <= usable:
            branch_pieces: list[list[tuple[str, Style]]] = [[(full_branch, branch)]]
        else:
            # Break between head and `→ base` before ever truncating a branch name.
            branch_pieces = [
                [(head, branch)],
                [(f"{ARROW_RIGHT.lstrip()}{base}", branch)],
            ]

        diff_w = display_width(added) + 1 + display_width(removed)
        if diff_w <= usable:
            diff_pieces: list[list[tuple[str, Style]]] = [
                [(added, added_st), (" ", style_for("fg")), (removed, removed_st)]
            ]
        else:
            diff_pieces = [[(added, added_st)], [(removed, removed_st)]]

        lines: list[list[tuple[str, Style]]] = []
        # Flow branch lines first, then attach diff stats to the last branch line when it fits.
        for bp in branch_pieces:
            lines.extend(_flow_runs([bp], ("", style_for("fg")), usable))
        last_line = lines[-1]
        last_w = sum(display_width(t) for t, _ in last_line)
        first_diff_w = sum(display_width(t) for t, _ in diff_pieces[0])
        if len(diff_pieces) == 1 and last_w + FIELD_GAP + first_diff_w <= usable:
            last_line.append((" " * FIELD_GAP, style_for("fg")))
            last_line.extend(diff_pieces[0])
        else:
            lines.extend(_flow_runs(diff_pieces, (" ", style_for("fg")), usable))
        return lines

    def _label_rows(self, usable: int) -> list[list[Label | str]]:
        total_lbls = max(self.total_labels, len(self.labels))
        if not self.labels and total_lbls <= 0:
            return []
        items: list[Label | str] = list(self.labels)
        overflow = total_lbls - len(self.labels)
        if overflow > 0:
            items.append(f"+{overflow}")

        rows: list[list[Label | str]] = []
        cur: list[Label | str] = []
        cur_w = 0
        for item in items:
            item_w = item.cell_width() if isinstance(item, Label) else display_width(item)
            need = item_w if not cur else LABEL_GAP + item_w
            if cur and cur_w + need > usable:
                rows.append(cur)
                cur = [item]
                cur_w = min(item_w, usable)
            else:
                cur.append(item)
                cur_w += need
        if cur:
            rows.append(cur)
        return rows

    def measure(self, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        return len(self._state_lines(usable)) + len(self._branch_lines(usable)) + len(self._label_rows(usable))

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        y = row
        for runs in (*self._state_lines(usable), *self._branch_lines(usable)):
            x = col + INSET_X
            limit = col + INSET_X + usable
            for text, st in runs:
                if x >= limit:
                    break
                x += grid.put_text(y, x, text, style=st, max_width=limit - x)
            y += 1

        muted = style_for("muted")
        for lbl_row in self._label_rows(usable):
            x = col + INSET_X
            limit = col + INSET_X + usable
            for idx, item in enumerate(lbl_row):
                if idx > 0:
                    x += LABEL_GAP
                if x >= limit:
                    break
                if isinstance(item, Label):
                    x += item.draw_inline(grid, y, x, limit - x)
                else:
                    x += grid.put_text(y, x, item, style=muted, max_width=limit - x)
            y += 1
        return y - row


@dataclass(frozen=True)
class CheckItem:
    """Single failed or pending check name in the detail view."""

    status: CheckItemStatus
    name: str

    def _lines(self, width: int) -> list[str]:
        usable = max(1, width - 2 * INSET_X - SIGN_WIDTH)
        return wrap_text(sanitize(self.name), usable)

    def measure(self, width: int) -> int:
        return len(self._lines(width))

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        sign = CHECK_SIGNS[self.status]
        usable = max(1, width - 2 * INSET_X - SIGN_WIDTH)
        lines = self._lines(width)
        grid.put_text(row, col + INSET_X, sign, style=status_sign_style(self.status), max_width=SIGN_WIDTH)
        for idx, line in enumerate(lines):
            grid.put_text(row + idx, col + INSET_X + SIGN_WIDTH, line, style=style_for("fg"), max_width=usable)
        return len(lines)


def _compute_bar_segments(
    bar_width: int, passed: int, failed: int, pending: int, rest: int
) -> tuple[int, int, int, int]:
    total = passed + failed + pending + rest
    if bar_width <= 0 or total <= 0:
        return (0, 0, 0, 0)
    counts = [passed, failed, pending, rest]
    nonzero = [i for i, c in enumerate(counts) if c > 0]
    if len(nonzero) == 1:
        seg = [0, 0, 0, 0]
        seg[nonzero[0]] = bar_width
        return (seg[0], seg[1], seg[2], seg[3])

    if rest > 0:
        seg = [0, 0, 0, 0]
        for i in range(3):
            if counts[i] > 0:
                seg[i] = max(1, int(counts[i] * bar_width / total + 0.5))
        used = seg[0] + seg[1] + seg[2]
        if used >= bar_width:
            target_used = max(0, bar_width - 1)
            while used > target_used:
                cands = [i for i in range(3) if seg[i] > 1] or [i for i in range(3) if seg[i] > 0]
                if not cands:
                    break
                best = max(cands, key=lambda i: seg[i])
                seg[best] -= 1
                used -= 1
        seg[3] = bar_width - (seg[0] + seg[1] + seg[2])
        return (seg[0], seg[1], seg[2], seg[3])

    exact = [c * bar_width / total for c in counts]
    seg = [int(x) for x in exact]
    for i in nonzero:
        if seg[i] == 0 and sum(seg) < bar_width:
            seg[i] = 1
    rem = bar_width - sum(seg)
    if rem > 0:
        order = sorted(nonzero, key=lambda i: (exact[i] - int(exact[i]), counts[i]), reverse=True)
        for i in range(rem):
            seg[order[i % len(order)]] += 1
    elif rem < 0:
        for _ in range(-rem):
            cands = [i for i in nonzero if seg[i] > 1] or [i for i in nonzero if seg[i] > 0]
            best = max(cands, key=lambda i: seg[i])
            seg[best] -= 1
    return (seg[0], seg[1], seg[2], seg[3])


@dataclass(frozen=True)
class Checks:
    """CI summary: status label, proportional bar, non-zero counts, and failed/pending check names."""

    status: CheckStatus
    passed: int = 0
    failed: int = 0
    pending: int = 0
    cancelled: int = 0
    skipped: int = 0
    failed_checks: Sequence[CheckItem] = ()
    failed_more: int = 0
    pending_checks: Sequence[CheckItem] = ()
    pending_more: int = 0
    scroll_key: str | None = None

    def _has_details(self) -> bool:
        total = self.passed + self.failed + self.pending + self.cancelled + self.skipped
        return self.status not in ("unavailable", "none") and total > 0

    def _count_lines(self, usable: int) -> list[list[tuple[str, Style]]]:
        fg = style_for("fg")
        raw = [
            (self.passed, "passed"),
            (self.failed, "failed"),
            (self.pending, "pending"),
            (self.cancelled, "cancelled"),
            (self.skipped, "skipped"),
        ]
        pieces = [[(f"{n} {word}", fg)] for n, word in raw if n > 0]
        if not pieces:
            return []
        return _flow_runs(pieces, (MIDDLE_DOT, fg), usable)

    def measure(self, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        rows = DETAIL_BLOCK_GAP + 1 + DETAIL_BLOCK_GAP
        if not self._has_details():
            return rows
        rows += 1  # bar
        rows += len(self._count_lines(usable))
        for item in self.failed_checks:
            rows += item.measure(width)
        if self.failed_more > 0:
            rows += 1
        for item in self.pending_checks:
            rows += item.measure(width)
        if self.pending_more > 0:
            rows += 1
        return rows

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        y = row + DETAIL_BLOCK_GAP
        sign, role, words, _ = STATUS_META[self.status]
        words_col = col + INSET_X + SIGN_WIDTH
        words_max = usable - SIGN_WIDTH
        grid.put_text(y, col + INSET_X, sign, style=status_sign_style(self.status), max_width=usable)
        if words_max > 0:
            grid.put_text(y, words_col, truncate_visible(words, words_max), style=style_for(role), max_width=words_max)
        y += 1

        if self._has_details():
            rest = self.cancelled + self.skipped
            p_w, f_w, pe_w, r_w = _compute_bar_segments(usable, self.passed, self.failed, self.pending, rest)
            x = col + INSET_X
            if p_w > 0:
                grid.fill_rect(y, x, 1, p_w, BAR_FILLED_CHAR, style=style_for("success"))
                x += p_w
            if f_w > 0:
                grid.fill_rect(y, x, 1, f_w, BAR_FILLED_CHAR, style=style_for("danger"))
                x += f_w
            if pe_w > 0:
                grid.fill_rect(y, x, 1, pe_w, BAR_FILLED_CHAR, style=style_for("warning"))
                x += pe_w
            if r_w > 0:
                grid.fill_rect(y, x, 1, r_w, BAR_EMPTY_CHAR, style=style_for("muted"))
            y += 1

            for runs in self._count_lines(usable):
                cx = col + INSET_X
                limit = col + INSET_X + usable
                for text, st in runs:
                    if cx >= limit:
                        break
                    cx += grid.put_text(y, cx, text, style=st, max_width=limit - cx)
                y += 1

            muted = style_for("muted")
            for item in self.failed_checks:
                y += item.draw(grid, y, col, width)
            if self.failed_more > 0:
                grid.put_text(
                    y,
                    col + INSET_X + SIGN_WIDTH,
                    truncate_visible(f"+{self.failed_more} more", max(1, usable - SIGN_WIDTH)),
                    style=muted,
                    max_width=max(1, usable - SIGN_WIDTH),
                )
                y += 1
            for item in self.pending_checks:
                y += item.draw(grid, y, col, width)
            if self.pending_more > 0:
                grid.put_text(
                    y,
                    col + INSET_X + SIGN_WIDTH,
                    truncate_visible(f"+{self.pending_more} more", max(1, usable - SIGN_WIDTH)),
                    style=muted,
                    max_width=max(1, usable - SIGN_WIDTH),
                )
                y += 1

        y += DETAIL_BLOCK_GAP
        return y - row


@dataclass(frozen=True)
class TextSpan:
    """Styled inline text segment mapping to x-text variants."""

    text: str
    variant: TextVariant = "plain"
    url: str = ""

    def style(self) -> Style:
        if self.variant == "heading":
            return style_for("accent_strong")
        if self.variant == "bold":
            return style_for("strong")
        if self.variant == "italic":
            return style_for("italic")
        if self.variant in ("quote", "rule"):
            return style_for("muted")
        if self.variant == "code":
            return style_for("code")
        if self.variant == "link":
            return style_for("link")
        return style_for("fg")


def _wrap_styled_spans(
    spans: Sequence[TextSpan],
    first_width: int,
    cont_width: int,
) -> list[tuple[list[TextSpan], int]]:
    """Word-wrap styled spans preserving newlines, styles, links, and per-line character offsets."""
    first_w = max(1, first_width)
    cont_w = max(1, cont_width)

    # Split spans into hard-break paragraphs while tracking character offset from block start.
    paragraphs: list[tuple[list[TextSpan], int]] = [([], 0)]
    char_cursor = 0
    for span in spans:
        parts = sanitize(span.text, multiline=True).split("\n")
        for idx, part in enumerate(parts):
            if idx > 0:
                char_cursor += 1
                paragraphs.append(([], char_cursor))
            if part:
                paragraphs[-1][0].append(TextSpan(part, span.variant, span.url))
                char_cursor += len(part)

    lines: list[tuple[list[TextSpan], int]] = []
    for para, para_start in paragraphs:
        # Tokenize into `(word_spans, word_char_start)` units separated by single spaces.
        words: list[tuple[list[TextSpan], int]] = []
        cur_word: list[TextSpan] = []
        word_start = para_start
        pos = para_start
        for span in para:
            chunks = span.text.split(" ")
            for idx, chunk in enumerate(chunks):
                if idx > 0:
                    if cur_word:
                        words.append((cur_word, word_start))
                        cur_word = []
                    pos += 1
                if chunk:
                    if not cur_word:
                        word_start = pos
                    cur_word.append(TextSpan(chunk, span.variant, span.url))
                    pos += len(chunk)
        if cur_word:
            words.append((cur_word, word_start))

        if not words:
            lines.append(([], para_start))
            continue

        cur_line: list[TextSpan] = []
        cur_line_start = words[0][1]
        cur_w = 0
        line_limit = first_w if not lines else cont_w

        for word, w_start in words:
            word_w = sum(display_width(s.text) for s in word)
            if word_w > line_limit:
                if cur_line:
                    lines.append((cur_line, cur_line_start))
                    cur_line = []
                    cur_w = 0
                    line_limit = cont_w
                # Cut only a single word wider than the line (MON §3).
                rem = line_limit
                clipped: list[TextSpan] = []
                for s in word:
                    if rem <= 0:
                        break
                    sw = display_width(s.text)
                    if sw <= rem:
                        clipped.append(s)
                        rem -= sw
                    else:
                        clipped.append(TextSpan(truncate_visible(s.text, rem), s.variant, s.url))
                        rem = 0
                lines.append((clipped, w_start))
                line_limit = cont_w
                continue

            if not cur_line:
                cur_line = list(word)
                cur_line_start = w_start
                cur_w = word_w
            elif cur_w + 1 + word_w <= line_limit:
                # Preserve styling and link continuity across spaces between adjacent same-styled words.
                prev_span = cur_line[-1]
                next_span = word[0]
                if prev_span.url and prev_span.url == next_span.url:
                    cur_line.append(TextSpan(" ", "link", prev_span.url))
                elif prev_span.variant == next_span.variant and not prev_span.url and not next_span.url:
                    cur_line.append(TextSpan(" ", prev_span.variant))
                else:
                    cur_line.append(TextSpan(" ", "quote" if prev_span.variant == "quote" else "plain"))
                cur_line.extend(word)
                cur_w += 1 + word_w
            else:
                lines.append((cur_line, cur_line_start))
                cur_line = list(word)
                cur_line_start = w_start
                cur_w = word_w
                line_limit = cont_w

        if cur_line:
            lines.append((cur_line, cur_line_start))
    return lines or [([], 0)]


def _to_text_spans(spans: Sequence[InlineSpan], safe_urls: dict[str, str]) -> list[TextSpan]:
    out: list[TextSpan] = []
    for s in spans:
        url = ""
        if s.url:
            cached = safe_urls.get(s.url)
            if cached is None:
                cached = sanitize(s.url, multiline=False)
                safe_urls[s.url] = cached
            url = cached
        out.append(TextSpan(text=s.text, variant=s.variant, url=url))
    return out


_DescRow = tuple[int, str, Style, list[TextSpan]]
_DescAnchor = tuple[str, int, int]
_TABLE_ROW_ANCHOR_STRIDE = 100_000


def _text_width(text: str) -> int:
    return len(text) if text.isascii() and text.isprintable() else display_width(text)


def _header_text_spans(spans: Sequence[InlineSpan], safe_urls: dict[str, str]) -> list[TextSpan]:
    return [
        TextSpan(s.text, s.variant if s.variant in ("code", "link") else "bold", s.url)
        for s in _to_text_spans(spans, safe_urls)
    ]


def _cell_is_nonempty(cell: Sequence[InlineSpan]) -> bool:
    for s in cell:
        t = s.text
        if t.isascii() and t.isprintable():
            if t.strip():
                return True
        elif sanitize(t, multiline=True).strip():
            return True
    return False


def _cell_widths(spans: Sequence[InlineSpan]) -> tuple[int, int]:
    """The widths of a cell's widest line and of the narrowest column it wraps in without cutting a word."""
    text = "".join(span.text for span in spans)
    if not text.isascii() or not text.isprintable():
        text = sanitize(text, multiline=True)
    natural = max((_text_width(line.strip(" ")) for line in text.split("\n")), default=0)
    if natural <= MIN_TABLE_COLUMN:
        return natural, natural
    return natural, max(
        MIN_TABLE_COLUMN, max((_text_width(word) for line in text.split("\n") for word in line.split(" ")), default=0)
    )


def _fit_column_widths(natural: list[int], floors: list[int], budget: int) -> list[int]:
    """Narrow the widest columns evenly until they fit `budget`, none under its floor (`sum(floors) <= budget`)."""

    def capped(cap: int) -> list[int]:
        return [min(width, max(floor, cap)) for width, floor in zip(natural, floors, strict=True)]

    low, high = 0, max(natural)
    while low < high:
        cap = (low + high + 1) // 2
        if sum(capped(cap)) <= budget:
            low = cap
        else:
            high = cap - 1
    widths = capped(low)
    spare = budget - sum(widths)
    for idx, width in enumerate(widths):
        if spare and width == low and width < natural[idx]:
            widths[idx] += 1
            spare -= 1
    return widths


def _wrap_table_cell(spans: list[TextSpan], col_w: int) -> list[list[TextSpan]]:
    if not spans or col_w <= 0:
        return [[]]
    if len(spans) == 1:
        s0 = spans[0]
        text = s0.text
        if (
            text
            and text.isascii()
            and text.isprintable()
            and len(text) <= col_w
            and "  " not in text
            and text.strip() == text
            and not (s0.url and " " in text)
        ):
            return [spans]
    return [line for line, _ in _wrap_styled_spans(spans, col_w, col_w)]


def _assemble_table_row(
    cell_lines: list[list[list[TextSpan]]],
    col_widths: list[int],
    aligns: Sequence[TableAlign],
    indent: int,
    fg: Style,
) -> list[_DescRow]:
    row_height = max((len(lines) for lines in cell_lines), default=1)
    out: list[_DescRow] = []
    for r_line in range(row_height):
        row_spans: list[TextSpan] = []
        pending_spaces = 0
        for c, col_w in enumerate(col_widths):
            if c > 0:
                pending_spaces += TABLE_COL_GAP
            lines = cell_lines[c]
            spans = lines[r_line] if r_line < len(lines) else []
            if not spans:
                pending_spaces += col_w
                continue
            line_w = sum(_text_width(s.text) for s in spans)
            pad = max(0, col_w - line_w)
            align = aligns[c] if c < len(aligns) else "left"
            if align == "right":
                left_pad, right_pad = pad, 0
            elif align == "center":
                left_pad = pad // 2
                right_pad = pad - left_pad
            else:
                left_pad, right_pad = 0, pad
            pending_spaces += left_pad
            if pending_spaces > 0:
                row_spans.append(TextSpan(" " * pending_spaces, "plain"))
                pending_spaces = 0
            row_spans.extend(spans)
            pending_spaces += right_pad
        out.append((indent, "", fg, row_spans))
    return out


def _layout_table_block(
    block: TableBlock,
    block_idx: int,
    usable: int,
    safe_urls: dict[str, str],
) -> tuple[list[_DescRow], list[_DescAnchor]]:
    fg = style_for("fg")
    muted = style_for("muted")
    indent = min(max(0, block.depth), MAX_LIST_DEPTH) * LIST_INDENT_STEP
    inner_w = max(1, usable - indent)
    ncols = len(block.header)
    if ncols == 0:
        return [], []

    gaps = TABLE_COL_GAP * (ncols - 1)
    col_ids = tuple(range(ncols))

    sizes = [_cell_widths(cell) for cell in block.header]
    natural, floors = [size[0] for size in sizes], [size[1] for size in sizes]
    can_columns = sum(floors) + gaps <= inner_w
    if can_columns:
        for row in block.rows:
            for c in itertools.compress(col_ids, row):
                width, floor = _cell_widths(row[c])
                natural[c] = max(natural[c], width)
                floors[c] = max(floors[c], floor)
        can_columns = sum(floors) + gaps <= inner_w

    out: list[_DescRow] = []
    anchors: list[_DescAnchor] = []

    if can_columns:
        col_widths = _fit_column_widths(natural, floors, inner_w - gaps)
        header_lines = [
            _wrap_table_cell(_header_text_spans(block.header[c], safe_urls), col_widths[c]) for c in range(ncols)
        ]
        h_rows = _assemble_table_row(header_lines, col_widths, block.aligns, indent, fg)
        for k, desc_row in enumerate(h_rows):
            out.append(desc_row)
            anchors.append(("block", block_idx, min(k, _TABLE_ROW_ANCHOR_STRIDE - 2)))
        table_w = sum(col_widths) + gaps
        if table_w > 0:
            out.append((indent, "", muted, [TextSpan(RULE_CHAR * table_w, "rule")]))
            anchors.append(("block", block_idx, min(len(h_rows), _TABLE_ROW_ANCHOR_STRIDE - 1)))

        for r_idx, row in enumerate(block.rows):
            base = (r_idx + 1) * _TABLE_ROW_ANCHOR_STRIDE
            cell_lines = [
                _wrap_table_cell(_to_text_spans(row[c], safe_urls), col_widths[c]) if c < len(row) and row[c] else [[]]
                for c in range(ncols)
            ]
            b_rows = _assemble_table_row(cell_lines, col_widths, block.aligns, indent, fg)
            for k, desc_row in enumerate(b_rows):
                out.append(desc_row)
                anchors.append(("block", block_idx, base + min(k, _TABLE_ROW_ANCHOR_STRIDE - 2)))
        return out, anchors

    if not any(_cell_is_nonempty(cell) for row in block.rows for cell in row):
        for c, h_cell in enumerate(block.header):
            h_spans = _header_text_spans(h_cell, safe_urls)
            wrapped = _wrap_styled_spans(h_spans, inner_w, inner_w)
            base = c * _TABLE_ROW_ANCHOR_STRIDE
            for k, (line, _) in enumerate(wrapped):
                out.append((indent, "", fg, line))
                anchors.append(("block", block_idx, base + min(k, _TABLE_ROW_ANCHOR_STRIDE - 2)))
        return out, anchors

    header_labels = [sanitize("".join(s.text for s in cell), multiline=False).strip() for cell in block.header]
    raw_max_label = max((_text_width(lbl) for lbl in header_labels), default=0)
    if raw_max_label > 0 and inner_w > TABLE_COL_GAP + 1:
        label_cap = min(max(1, inner_w // TABLE_LIST_HEADER_DIVISOR), inner_w - TABLE_COL_GAP - 1)
        label_col_w = min(raw_max_label, label_cap)
        prefix_w = label_col_w + TABLE_COL_GAP
        val_w = max(1, inner_w - prefix_w)
        header_prefixes = [
            (shown := truncate_visible(lbl, label_col_w))
            + " " * (max(0, label_col_w - _text_width(shown)) + TABLE_COL_GAP)
            for lbl in header_labels
        ]
    else:
        prefix_w = 0
        val_w = inner_w
        header_prefixes = [""] * ncols

    cont_indent = indent + prefix_w
    emitted_row = False
    last_row_base = 0
    for r_idx, row in enumerate(block.rows):
        base = (r_idx + 1) * _TABLE_ROW_ANCHOR_STRIDE
        row_lines: list[_DescRow] = []
        row_anchors: list[_DescAnchor] = []
        sub = 0
        for c in itertools.compress(col_ids, row):
            cell = row[c]
            if not _cell_is_nonempty(cell):
                continue
            cell_spans = _to_text_spans(cell, safe_urls)
            wrapped = _wrap_table_cell(cell_spans, val_w)
            prefix = header_prefixes[c]
            for line_idx, line in enumerate(wrapped):
                if line_idx == 0 and prefix:
                    row_lines.append((indent, prefix, muted, line))
                else:
                    row_lines.append((cont_indent, "", fg, line))
                row_anchors.append(("block", block_idx, base + min(sub, _TABLE_ROW_ANCHOR_STRIDE - 2)))
                sub += 1
        if not row_lines:
            continue
        if emitted_row:
            out.append((indent, "", fg, []))
            anchors.append(("block", block_idx, last_row_base + _TABLE_ROW_ANCHOR_STRIDE - 1))
        out.extend(row_lines)
        anchors.extend(row_anchors)
        emitted_row = True
        last_row_base = base
    return out, anchors


@dataclass(frozen=True)
class Description:
    """Rendered Markdown pull request description with width-cached layout and visible-only drawing (MON §6)."""

    blocks: Sequence[MarkdownBlock]
    scroll_key: str | None = None
    _layout_cache: dict[int, tuple[list[_DescRow | None], list[_DescAnchor]]] = field(
        default_factory=dict, init=False, repr=False, compare=False, hash=False
    )

    def _layout_block(
        self,
        block: MarkdownBlock,
        block_idx: int,
        usable: int,
        safe_urls: dict[str, str],
    ) -> tuple[list[_DescRow], list[_DescAnchor]]:
        """Return rendered rows and logical `(kind, block_idx, char_offset)` anchors."""
        fg = style_for("fg")
        muted = style_for("muted")
        code_st = style_for("code")

        if isinstance(block, HeadingBlock):
            indent = min(max(0, block.depth), MAX_LIST_DEPTH) * LIST_INDENT_STEP
            inner_w = max(1, usable - indent)
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans, safe_urls), inner_w, inner_w)
            return (
                [(indent, "", fg, line) for line, _ in wrapped],
                [("block", block_idx, off) for _, off in wrapped],
            )

        if isinstance(block, ParagraphBlock):
            indent = min(max(0, block.depth), MAX_LIST_DEPTH) * LIST_INDENT_STEP
            inner_w = max(1, usable - indent)
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans, safe_urls), inner_w, inner_w)
            return (
                [(indent, "", fg, line) for line, _ in wrapped],
                [("block", block_idx, off) for _, off in wrapped],
            )

        if isinstance(block, ListItemBlock):
            depth = min(max(0, block.depth), MAX_LIST_DEPTH)
            indent = depth * LIST_INDENT_STEP
            if block.kind == "task":
                marker = TASK_CHECKED_MARKER if block.checked else TASK_UNCHECKED_MARKER
            elif block.kind == "ordered":
                marker = f"{block.number if block.number is not None else 1}{ORDERED_LIST_PUNCT}"
            else:
                marker = BULLET_CHAR
            prefix = f"{marker} "
            prefix_w = display_width(prefix)
            first_w = max(1, usable - indent - prefix_w)
            cont_indent = min(usable - 1, indent + prefix_w)
            cont_w = max(1, usable - cont_indent)
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans, safe_urls), first_w, cont_w)
            out: list[_DescRow] = []
            anchors: list[_DescAnchor] = []
            for idx, (line, off) in enumerate(wrapped):
                if idx == 0:
                    out.append((indent, prefix, fg, line))
                else:
                    out.append((cont_indent, "", fg, line))
                anchors.append(("block", block_idx, off))
            return out, anchors

        if isinstance(block, QuoteBlock):
            indent = min(max(0, block.depth), MAX_LIST_DEPTH) * LIST_INDENT_STEP
            inner_w = max(1, usable - indent - QUOTE_PREFIX_WIDTH)
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans, safe_urls), inner_w, inner_w)
            return (
                [(indent, f"{DIVIDER_CHAR} ", muted, line) for line, _ in wrapped],
                [("block", block_idx, off) for _, off in wrapped],
            )

        if isinstance(block, CodeBlock):
            indent = min(max(0, block.depth), MAX_LIST_DEPTH) * LIST_INDENT_STEP
            inner_w = max(1, usable - indent)
            out = []
            anchors = []
            for line_idx, raw_line in enumerate(block.lines or ("",)):
                clean = sanitize(raw_line)
                if display_width(clean) <= inner_w:
                    out.append((indent, "", code_st, [TextSpan(clean, "code")]))
                else:
                    out.append((indent, "", code_st, [TextSpan(truncate_visible(clean, inner_w), "code")]))
                anchors.append(("block", block_idx, line_idx))
            return out, anchors

        if isinstance(block, TableBlock):
            return _layout_table_block(block, block_idx, usable, safe_urls)

        if isinstance(block, RuleBlock):
            indent = min(max(0, block.depth), MAX_LIST_DEPTH) * LIST_INDENT_STEP
            inner_w = max(1, usable - indent)
            return [(indent, "", muted, [TextSpan(RULE_CHAR * inner_w, "rule")])], [("block", block_idx, 0)]

        if isinstance(block, TruncatedBlock):
            wrapped = _wrap_styled_spans([TextSpan(block.text, "quote")], usable, usable)
            return (
                [(0, "", muted, line) for line, _ in wrapped],
                [("block", block_idx, off) for _, off in wrapped],
            )

        return [], []

    def _layout_for_width(self, width: int) -> tuple[list[_DescRow | None], list[_DescAnchor]]:
        usable = max(1, width - 2 * INSET_X)
        cached = self._layout_cache.get(usable)
        if cached is not None:
            return cached

        safe_urls: dict[str, str] = {}
        rows: list[_DescRow | None] = [None] * DETAIL_BLOCK_GAP
        anchors: list[_DescAnchor] = [("top", 0, idx) for idx in range(DETAIL_BLOCK_GAP)]
        prev_block: MarkdownBlock | None = None
        for block_idx, block in enumerate(self.blocks):
            if prev_block is not None and not (
                isinstance(prev_block, ListItemBlock) and isinstance(block, ListItemBlock)
            ):
                rows.append(None)
                anchors.append(("gap", block_idx - 1, 0))
            b_rows, b_anchors = self._layout_block(block, block_idx, usable, safe_urls)
            rows.extend(b_rows)
            anchors.extend(b_anchors)
            prev_block = block
        for idx in range(DETAIL_BLOCK_GAP):
            rows.append(None)
            anchors.append(("bottom", 0, idx))

        # Keep cache bounded to the most recent widths (narrow / wide / compact).
        if len(self._layout_cache) >= 4:
            self._layout_cache.clear()
        result = (rows, anchors)
        self._layout_cache[usable] = result
        return result

    def anchor_for_row(self, width: int, local_row: int) -> _DescAnchor:
        """Return a width-independent logical position for `local_row`."""
        _, anchors = self._layout_for_width(width)
        if not anchors:
            return ("top", 0, 0)
        return anchors[max(0, min(local_row, len(anchors) - 1))]

    def row_for_anchor(self, width: int, sub_anchor: Any) -> int:
        """Map a logical anchor back to the matching rendered row at `width`."""
        _, anchors = self._layout_for_width(width)
        if not anchors or not isinstance(sub_anchor, tuple) or len(sub_anchor) != 3:
            return 0
        kind, blk, off = sub_anchor
        if kind == "top":
            return max(0, min(off, len(anchors) - 1))
        if kind == "bottom":
            return len(anchors) - 1
        if kind == "gap":
            for idx, entry_anchor in enumerate(anchors):
                if entry_anchor == ("gap", blk, 0):
                    return idx
            last_of_blk = -1
            for idx, entry_anchor in enumerate(anchors):
                if entry_anchor[0] == "block" and entry_anchor[1] == blk:
                    last_of_blk = idx
            if last_of_blk >= 0:
                return min(last_of_blk + 1, len(anchors) - 1)
            return len(anchors) - 1
        if kind == "block":
            matched_rows = [
                (idx, entry_anchor[2])
                for idx, entry_anchor in enumerate(anchors)
                if entry_anchor[0] == "block" and entry_anchor[1] == blk
            ]
            if matched_rows:
                chosen = matched_rows[0][0]
                for idx, row_off in matched_rows:
                    if row_off <= off:
                        chosen = idx
                    else:
                        break
                return chosen
            # Fallback if body shrank and `blk` no longer exists.
            last_before = 0
            for idx, entry_anchor in enumerate(anchors):
                if entry_anchor[0] == "block" and entry_anchor[1] < blk:
                    last_before = idx
            return last_before
        return 0

    def measure(self, width: int) -> int:
        rows, _ = self._layout_for_width(width)
        return len(rows)

    def draw_visible(
        self,
        grid: Grid,
        dest_row: int,
        col: int,
        width: int,
        start_row: int,
        row_count: int,
    ) -> int:
        """Draw only the visible slice `[start_row, start_row + row_count)` directly onto `grid`."""
        rows, _ = self._layout_for_width(width)
        usable = max(1, width - 2 * INSET_X)
        limit = min(grid.cols, col + INSET_X + usable)
        end_row = min(len(rows), start_row + max(0, row_count))
        begin_row = max(0, start_row)

        for idx in range(begin_row, end_row):
            entry = rows[idx]
            if entry is None:
                continue
            y = dest_row + (idx - start_row)
            if y < 0 or y >= grid.rows:
                continue
            indent, prefix, prefix_style, spans = entry
            x = col + INSET_X + indent
            if prefix and x < limit:
                x += grid._put_text_clean(y, x, prefix, style=prefix_style, max_width=limit - x)
            # Group contiguous spans with the same sanitized URL on this line into one inline_link target.
            run_url = ""
            run_start = x
            for span in spans:
                if x >= limit:
                    break
                if span.url != run_url:
                    if run_url and x > run_start:
                        grid.register_target(
                            HitTarget(
                                id=f"link:{idx}:{run_start}:{run_url}",
                                row=y,
                                col=run_start,
                                rows=1,
                                cols=x - run_start,
                                action="open_url",
                                payload=run_url,
                                link=run_url,
                                kind="inline_link",
                            )
                        )
                    run_url = span.url
                    run_start = x
                written = grid._put_text_clean(
                    y, x, span.text, style=span.style(), safe_link=span.url, max_width=limit - x
                )
                x += written
            if run_url and x > run_start:
                grid.register_target(
                    HitTarget(
                        id=f"link:{idx}:{run_start}:{run_url}",
                        row=y,
                        col=run_start,
                        rows=1,
                        cols=x - run_start,
                        action="open_url",
                        payload=run_url,
                        link=run_url,
                        kind="inline_link",
                    )
                )
        return len(rows)

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        rows, _ = self._layout_for_width(width)
        vis_start = max(0, -row)
        vis_end = min(len(rows), grid.rows - row)
        if vis_end > vis_start:
            self.draw_visible(grid, row + vis_start, col, width, vis_start, vis_end - vis_start)
        return len(rows)


def _anchor_for_offset(
    heights: Sequence[int],
    keys: Sequence[str | None],
    offset: int,
    *,
    children: Sequence[Component] = (),
    width: int = 0,
) -> ScrollAnchor:
    y = 0
    for idx, h in enumerate(heights):
        if offset < y + h:
            local_row = offset - y
            key = keys[idx] if idx < len(keys) else None
            sub: Any = None
            if idx < len(children) and width > 0 and hasattr(children[idx], "anchor_for_row"):
                sub = children[idx].anchor_for_row(width, local_row)
            return ScrollAnchor(child=idx, row=local_row, rows=h, key=key, sub=sub)
        y += h
    return ScrollAnchor()


def _offset_for_anchor(
    heights: Sequence[int],
    keys: Sequence[str | None],
    anchor: ScrollAnchor,
    *,
    children: Sequence[Component] = (),
    width: int = 0,
) -> int:
    if anchor.key is not None and anchor.key in keys:
        idx = keys.index(anchor.key)
    elif anchor.child < len(heights):
        idx = anchor.child
    else:
        return sum(heights)

    if anchor.sub is not None and idx < len(children) and width > 0 and hasattr(children[idx], "row_for_anchor"):
        local_row = children[idx].row_for_anchor(width, anchor.sub)
        local_row = max(0, min(local_row, max(0, heights[idx] - 1)))
        return sum(heights[:idx]) + local_row
    # A text that wraps otherwise keeps its place in proportion.
    return sum(heights[:idx]) + anchor.row * heights[idx] // max(1, anchor.rows)


class ScrollState:
    """Scroll offset of a column, keeping the first visible child (by identity or index) in view."""

    def __init__(self) -> None:
        self.offset: int = 0
        self.anchor: ScrollAnchor = ScrollAnchor()
        self._heights: tuple[int, ...] = ()
        self._keys: tuple[str | None, ...] = ()
        self._children: tuple[Component, ...] = ()
        self._width: int = 0
        self._viewport_rows: int = 0
        self._max_scroll: int = 0
        self._pending_reveal: tuple[str, str | None] | None = None

    def step(self, delta: int, region: ViewportRegion | None) -> bool:
        return self.scroll_to(self.offset + delta, region)

    def page(self, direction: int, region: ViewportRegion | None) -> bool:
        return region is not None and self.step(direction * max(1, region.rows), region)

    def page_item_step(self, region: ViewportRegion | None, *, item_rows: int = PR_ROW_HEIGHT) -> int:
        rows = region.rows if region is not None else self._viewport_rows
        return max(1, rows // item_rows)

    def to_start(self) -> bool:
        changed = self.offset != 0
        self._pending_reveal = None
        self._place(0)
        return changed

    def to_end(self, region: ViewportRegion | None) -> bool:
        self._pending_reveal = None
        return region is not None and self.scroll_to(region.max_scroll, region)

    def scroll_to(self, target: int, region: ViewportRegion | None) -> bool:
        self._pending_reveal = None
        if region is None:
            return False
        clamped = max(0, min(target, region.max_scroll))
        if clamped == self.offset:
            return False
        self._place(clamped)
        return True

    def _apply_reveal(self, target_key: str, include_above: str | None) -> bool:
        if target_key not in self._keys:
            return False
        idx = self._keys.index(target_key)
        top = sum(self._heights[:idx])
        bottom = top + self._heights[idx]
        reveal_top = top
        if include_above is not None and include_above in self._keys:
            inc_idx = self._keys.index(include_above)
            inc_top = sum(self._heights[:inc_idx])
            if inc_top < top and (self._viewport_rows <= 0 or bottom - inc_top <= self._viewport_rows):
                reveal_top = inc_top

        if reveal_top < self.offset:
            self._place(max(0, min(reveal_top, self._max_scroll)))
        elif self._viewport_rows > 0 and bottom > self.offset + self._viewport_rows:
            self._place(max(0, min(bottom - self._viewport_rows, self._max_scroll)))
        return True

    def reveal(self, key: str, *, include_above: str | None = None) -> None:
        """Bring `key` into view immediately against known bounds and again on the next layout pass."""
        self._pending_reveal = (key, include_above)
        self._apply_reveal(key, include_above)

    def is_key_below_viewport(self, key: str) -> bool:
        """Return True if child `key` lies below the currently visible rows."""
        if self._viewport_rows <= 0 or key not in self._keys:
            return False
        idx = self._keys.index(key)
        top = sum(self._heights[:idx])
        bottom = top + self._heights[idx]
        return bottom > self.offset + self._viewport_rows

    def lay_out(
        self,
        heights: Sequence[int],
        max_scroll: int,
        *,
        keys: Sequence[str | None] | None = None,
        viewport_rows: int = 0,
        children: Sequence[Component] = (),
        width: int = 0,
    ) -> int:
        """Return the offset for this layout. Only a scroll, reveal, or clamp moves the anchor."""
        norm_keys = tuple(keys) if keys is not None else (None,) * len(heights)
        norm_heights = tuple(heights)
        self._viewport_rows = max(0, viewport_rows)
        self._max_scroll = max(0, max_scroll)
        self._children = tuple(children)
        layout_changed = norm_heights != self._heights or norm_keys != self._keys or width != self._width
        self._width = width
        if layout_changed:
            self._heights = norm_heights
            self._keys = norm_keys
            self.offset = _offset_for_anchor(norm_heights, norm_keys, self.anchor, children=self._children, width=width)

        if self._pending_reveal is not None:
            target_key, include_above = self._pending_reveal
            self._pending_reveal = None
            self._apply_reveal(target_key, include_above)

        if self.offset > self._max_scroll:
            self._place(self._max_scroll)
        return self.offset

    def _place(self, offset: int) -> None:
        self.offset = offset
        if offset == 0:
            self.anchor = ScrollAnchor(child=0, row=0, rows=1, key=None, sub=None)
        else:
            self.anchor = _anchor_for_offset(
                self._heights, self._keys, offset, children=self._children, width=self._width
            )


@dataclass(frozen=True)
class Viewport:
    """Vertically scrollable region clipping children and offsetting hit targets."""

    children: Sequence[Component] = ()
    offset: int = 0
    scroll: ScrollState | None = None
    region_id: str = "main"

    def _content_width(self, width: int) -> int:
        return width

    def _layout(self, row: int, col: int, height: int, width: int) -> tuple[list[int], int, ViewportRegion]:
        if height <= 0 or width <= 0:
            region = ViewportRegion(self.region_id, row, col, max(0, height), max(0, width), 0, 0, 0)
            return [], 0, region

        content_width = self._content_width(width)
        heights = [child.measure(content_width) for child in self.children]
        keys = [getattr(child, "scroll_key", None) for child in self.children]
        content_height = sum(heights)
        max_scroll = max(0, content_height - height)

        if self.scroll is not None:
            scroll_pos = self.scroll.lay_out(
                heights,
                max_scroll,
                keys=keys,
                viewport_rows=height,
                children=self.children,
                width=content_width,
            )
        else:
            scroll_pos = max(0, min(self.offset, max_scroll))

        region = ViewportRegion(
            id=self.region_id,
            row=row,
            col=col,
            rows=height,
            cols=width,
            content_height=content_height,
            scroll=scroll_pos,
            max_scroll=max_scroll,
        )
        return heights, scroll_pos, region

    def measure_region(self, row: int, col: int, height: int, width: int) -> ViewportRegion:
        """Compute scroll state and ViewportRegion without drawing any cells."""
        _, _, region = self._layout(row, col, height, width)
        return region

    def draw(self, grid: Grid, row: int, col: int, height: int, width: int) -> ViewportRegion:
        heights, scroll_pos, region = self._layout(row, col, height, width)
        if height <= 0 or width <= 0:
            grid.register_region(region)
            return region

        width = self._content_width(width)
        view_end = scroll_pos + height
        y = 0
        for child, child_h in zip(self.children, heights, strict=True):
            if child_h <= 0:
                continue
            child_end = y + child_h
            if child_end <= scroll_pos:
                y = child_end
                continue
            if y >= view_end:
                break

            vis_start = max(0, scroll_pos - y)
            vis_end = min(child_h, view_end - y)
            vis_count = vis_end - vis_start
            dest_row = row + (y + vis_start - scroll_pos)

            if hasattr(child, "draw_visible"):
                child.draw_visible(grid, dest_row, col, width, vis_start, vis_count)
            else:
                child_grid = Grid(width, child_h)
                child.draw(child_grid, 0, 0, width)
                grid.blit(child_grid, dest_row, col, src_row=vis_start, src_col=0, rows=vis_count, cols=width)
            y = child_end

        grid.register_region(region)
        return region


@dataclass(frozen=True)
class Columns:
    """Two equal columns separated by a focus-aware vertical divider."""

    left: Viewport
    right: Viewport
    focus: FocusSide = "list"
    # Fixed at the top of the right column, which scrolls under it.
    right_banner: Message | None = None

    def _banner_rows(self, height: int, right_width: int) -> int:
        return min(height, self.right_banner.measure(right_width)) if self.right_banner else 0

    def measure_regions(self, row: int, col: int, height: int, width: int) -> tuple[ViewportRegion, ViewportRegion]:
        left_width = width // 2
        right_width = width - left_width
        banner = self._banner_rows(height, right_width)
        return (
            self.left.measure_region(row, col, height, left_width),
            self.right.measure_region(row + banner, col + left_width, height - banner, right_width),
        )

    def draw(self, grid: Grid, row: int, col: int, height: int, width: int) -> None:
        left_width = width // 2
        right_width = width - left_width
        if height > 0:
            # Lowest-priority targets so tapping non-interactive text switches pane focus (MON §4).
            grid.register_target(
                HitTarget(
                    id="pane:list",
                    row=row,
                    col=col,
                    rows=height,
                    cols=left_width,
                    action="focus_pane",
                    payload="list",
                    kind="pane",
                )
            )
            grid.register_target(
                HitTarget(
                    id="pane:detail",
                    row=row,
                    col=col + left_width,
                    rows=height,
                    cols=right_width,
                    action="focus_pane",
                    payload="detail",
                    kind="pane",
                )
            )
        self.left.draw(grid, row, col, height, left_width)
        # Draw the divider on the last cell of the list's 2-cell trailing padding.
        divider_col = col + left_width - DIVIDER_WIDTH
        if self.focus == "detail":
            grid.fill_rect(row, divider_col, height, DIVIDER_WIDTH, DIVIDER_ACTIVE_CHAR, style=style_for("accent"))
        else:
            grid.fill_rect(row, divider_col, height, DIVIDER_WIDTH, DIVIDER_CHAR, style=style_for("muted"))
        banner = self._banner_rows(height, right_width)
        if self.right_banner and banner:
            self.right_banner.draw(grid, row, col + left_width, right_width)
        self.right.draw(grid, row + banner, col + left_width, height - banner, right_width)


@dataclass(frozen=True)
class Page:
    """Root screen layout handling Too small, narrow/wide breakpoints, header, banner, body, and footer."""

    header: Header
    # In the wide layout, drawn over the right column, in place of the header's own right half.
    right_header: Header | None = None
    narrow: Viewport | None = None
    wide: Columns | None = None
    body: Viewport | None = None
    banner: Message | None = None
    footer: Message | None = None

    def _body_geometry(self, cols: int, rows: int) -> tuple[int, int, int, int]:
        body_top = HEADER_ROWS + HEADER_GAP
        banner_h = 0
        if self.banner is not None and body_top < rows:
            banner_h = min(rows - body_top, self.banner.measure(cols))
            body_top += banner_h
        avail_rows = max(0, rows - body_top)
        footer_h = min(avail_rows, self.footer.measure(cols)) if self.footer is not None else 0
        body_height = max(0, avail_rows - footer_h)
        return body_top, banner_h, body_height, footer_h

    def measure_frame(self, cols: int, rows: int) -> FrameInfo:
        """Compute layout mode, ScrollState reconciliation, and regions without drawing cells."""
        layout = layout_for(cols, rows)
        if layout == "too_small":
            return FrameInfo(layout="too_small", regions=())

        body_top, _, body_height, _ = self._body_geometry(cols, rows)
        if layout == "wide" and self.wide is not None:
            left_reg, right_reg = self.wide.measure_regions(body_top, 0, body_height, cols)
            return FrameInfo(layout=layout, regions=(left_reg, right_reg))
        viewport = self.narrow if self.narrow is not None else self.body
        if viewport is not None:
            reg = viewport.measure_region(body_top, 0, body_height, cols)
            return FrameInfo(layout=layout, regions=(reg,))
        return FrameInfo(layout=layout, regions=())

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
        if layout == "wide" and self.right_header is not None:
            left_width = grid.cols // 2
            right = Grid(grid.cols - left_width, HEADER_ROWS)
            self.right_header.draw(right, right.cols)
            grid.blit(right, 0, left_width)
        body_top, banner_h, body_height, footer_h = self._body_geometry(grid.cols, grid.rows)
        if self.banner is not None and banner_h > 0:
            self.banner.draw(grid, HEADER_ROWS + HEADER_GAP, 0, grid.cols)

        if layout == "wide" and self.wide is not None:
            self.wide.draw(grid, body_top, 0, body_height, grid.cols)
        else:
            viewport = self.narrow if self.narrow is not None else self.body
            if viewport is not None:
                viewport.draw(grid, body_top, 0, body_height, grid.cols)

        if self.footer is not None and footer_h > 0:
            self.footer.draw(grid, body_top + body_height, 0, grid.cols)

        return FrameInfo(layout=layout, regions=tuple(grid.regions))


@dataclass(frozen=True)
class Settings(Viewport):
    """Keep adjustments near their labels in a wide column, which scrolls over its whole width."""

    def _content_width(self, width: int) -> int:
        return min(width, SETTINGS_WIDTH)


@dataclass(frozen=True)
class Toggle:
    label: str
    kind: Literal["agent", "account", "repository"]
    checked: bool
    action: str = "toggle"

    def draw(self, grid: Grid, row: int, col: int, width: int) -> None:
        inset = INSET_X * (2 if self.kind == "repository" else 1)
        marker = "[x]" if self.checked else "[ ]"
        style = style_for("success_strong" if self.checked else "muted_strong")
        start = inset + grid.put_text(row, col + inset, marker, style=style) + 1
        grid.put_text(
            row,
            col + start,
            # Configured names are ASCII and may be much longer than a terminal line.
            truncate_visible(self.label[:width], width - start - INSET_X),
            style=style_for("strong" if self.kind == "account" else "fg"),
        )


@dataclass(frozen=True)
class Threshold:
    percent: int

    def draw(self, grid: Grid, row: int, col: int, width: int) -> None:
        start = col + INSET_X
        start += grid.put_text(row, start, "Yellow from ", style=style_for("fg"))
        grid.put_text(row, start, f"{self.percent} %", style=style_for("warning_strong"))


@dataclass(frozen=True)
class Setting:
    ROWS: ClassVar[int] = MIN_SETTINGS_TAP_ROWS

    control: Toggle | Threshold
    scroll_key: str
    selected: bool = False
    first: Button | None = None
    second: Button | None = None

    def measure(self, width: int) -> int:
        return self.ROWS

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        if self.selected:
            grid.put_text(row, col, SELECTION_ACTIVE_CHAR, style=style_for("accent"))
        limit = width
        for slot, button in enumerate((self.first, self.second)):
            if button:
                start = width - (2 - slot) * MIN_TAP_COLS
                limit = min(limit, start)
                button.draw(grid, row, col + start, MIN_TAP_COLS)
        self.control.draw(grid, row, col, limit)
        if isinstance(self.control, Toggle):
            grid.register_target(
                HitTarget(self.scroll_key, row, col, self.ROWS, limit, self.control.action, self.scroll_key)
            )
        return self.ROWS
