"""Design system components: layout, chrome, pull request rows, and detail views."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from greenlight.markdown import (
    CodeBlock,
    HeadingBlock,
    InlineSpan,
    ListItemBlock,
    MarkdownBlock,
    ParagraphBlock,
    QuoteBlock,
    RuleBlock,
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
    BAR_EMPTY_CHAR,
    BAR_FILLED_CHAR,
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
    MIN_TAP_COLS,
    MIN_TAP_ROWS,
    MINUS_SIGN,
    PR_ROW_HEIGHT,
    PRIMARY_BUTTON_ROWS,
    PRIMARY_BUTTON_WIDTH,
    QUOTE_PREFIX_WIDTH,
    RULE_CHAR,
    SELECTION_ACTIVE_CHAR,
    SELECTION_INACTIVE_CHAR,
    SIGN_WIDTH,
    STATUS_META,
    WIDE_BREAKPOINT,
    Style,
    label_style,
    style_for,
)

LayoutMode = Literal["too_small", "narrow", "wide"]
ButtonVariant = Literal["primary", "secondary"]
FocusSide = Literal["list", "detail"]
MessageTone = Literal["muted", "warning", "danger"]
MessageGap = Literal["none", "row"]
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


@dataclass(frozen=True)
class Label:
    """GitHub label badge with ITU-R BT.601 brightness-based ink (MON §5)."""

    name: str
    swatch_hex: str | None = None

    def cell_width(self) -> int:
        return display_width(sanitize(self.name)) + 2 * LABEL_PAD_X

    def draw_inline(self, grid: Grid, row: int, col: int, max_width: int) -> int:
        if max_width <= 0:
            return 0
        clean = sanitize(self.name)
        style = label_style(self.swatch_hex)
        if max_width <= 2 * LABEL_PAD_X:
            text = truncate_visible(clean, max_width)
            return grid.put_text(row, col, text, style=style, max_width=max_width)
        inner_max = max_width - 2 * LABEL_PAD_X
        text = truncate_visible(clean, inner_max)
        total_w = display_width(text) + 2 * LABEL_PAD_X
        grid.fill_rect(row, col, 1, total_w, " ", style=style)
        grid.put_text(row, col + LABEL_PAD_X, text, style=style, max_width=inner_max)
        return total_w


@dataclass(frozen=True)
class PullRequestItem:
    """Three-row pull request list target with status sign, metadata, labels, and selection bar."""

    status: CheckStatus
    number: int
    title: str
    repo: str
    ci_count: str
    age: str
    labels: Sequence[Label] = ()
    total_labels: int = 0
    draft: bool = False
    selection: SelectionState = "off"
    action: str = "select_pr"
    payload: Any = None
    scroll_key: str | None = None

    def _id(self) -> str:
        if self.scroll_key is not None:
            return self.scroll_key
        return f"pr:{_semantic_key(self.payload)}:{self.number}"

    def measure(self, width: int) -> int:
        return PR_ROW_HEIGHT

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        sign, role, _ = STATUS_META[self.status]
        status_style = style_for(role)
        strong = style_for("strong")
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
        # Row 0: status sign + `#<number> <title>`.
        sign_col = col + GUTTER_WIDTH
        if sign_col < right_edge:
            grid.put_text(row, sign_col, sign, style=status_style, max_width=right_edge - sign_col)

        cursor = col + GUTTER_WIDTH + SIGN_WIDTH
        num_str = f"#{self.number}"
        if cursor < right_edge:
            num_w = grid.put_text(row, cursor, num_str, style=strong, max_width=right_edge - cursor)
            cursor += num_w + 1
        if cursor < right_edge:
            title_avail = right_edge - cursor
            clean_title = truncate_visible(sanitize(self.title), title_avail)
            grid.put_text(row, cursor, clean_title, style=style_for("fg"), max_width=title_avail)

        # Row 1: `<repo>  [Draft  ]<CI>  <age>  [labels +N]`.
        row2_start = col + GUTTER_WIDTH + SIGN_WIDTH
        avail = max(0, right_edge - row2_start)
        if avail > 0:
            self._draw_second_row(grid, row + 1, row2_start, avail, width, status_style, muted)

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

    def _draw_second_row(
        self,
        grid: Grid,
        row: int,
        start_col: int,
        avail: int,
        total_width: int,
        status_style: Style,
        muted: Style,
    ) -> None:
        clean_repo = sanitize(self.repo)
        ci_text = "No checks" if self.status == "none" else f"CI {self.ci_count}"
        clean_age = sanitize(self.age)

        suffix_w = 0
        if self.draft:
            suffix_w += FIELD_GAP + display_width("Draft")
        suffix_w += FIELD_GAP + display_width(ci_text)
        if clean_age:
            suffix_w += FIELD_GAP + display_width(clean_age)

        repo_w = display_width(clean_repo)
        cursor = start_col
        right_edge = start_col + avail

        # MON §3: compact widths drop labels first, then truncate the end of the repository name.
        if repo_w + suffix_w > avail:
            repo_budget = max(0, avail - suffix_w)
            if repo_budget > 0:
                repo_str = truncate_visible(clean_repo, repo_budget)
                cursor += grid.put_text(row, cursor, repo_str, style=muted, max_width=right_edge - cursor)
            self._draw_row2_suffix(grid, row, cursor, right_edge, ci_text, clean_age, status_style, muted)
            return

        cursor += grid.put_text(row, cursor, clean_repo, style=muted, max_width=right_edge - cursor)
        cursor = self._draw_row2_suffix(grid, row, cursor, right_edge, ci_text, clean_age, status_style, muted)

        total_lbls = max(self.total_labels, len(self.labels))
        rem_w = right_edge - cursor - FIELD_GAP
        if total_lbls <= 0 or rem_w <= 0:
            return

        best_k = 0
        for k in range(len(self.labels), 0, -1):
            needed = sum(lbl.cell_width() for lbl in self.labels[:k]) + LABEL_GAP * (k - 1)
            overflow = total_lbls - k
            if overflow > 0:
                needed += LABEL_GAP + display_width(f"+{overflow}")
            if needed <= rem_w:
                best_k = k
                break

        if best_k > 0:
            cursor += FIELD_GAP
            for idx, lbl in enumerate(self.labels[:best_k]):
                if idx > 0:
                    cursor += LABEL_GAP
                cursor += lbl.draw_inline(grid, row, cursor, right_edge - cursor)
            overflow = total_lbls - best_k
            if overflow > 0 and cursor + LABEL_GAP < right_edge:
                cursor += LABEL_GAP
                grid.put_text(row, cursor, f"+{overflow}", style=muted, max_width=right_edge - cursor)
        elif total_width > COMPACT_MAX_WIDTH:
            overflow_str = f"+{total_lbls}"
            if display_width(overflow_str) <= rem_w:
                grid.put_text(
                    row, cursor + FIELD_GAP, overflow_str, style=muted, max_width=right_edge - cursor - FIELD_GAP
                )

    def _draw_row2_suffix(
        self,
        grid: Grid,
        row: int,
        cursor: int,
        right_edge: int,
        ci_text: str,
        clean_age: str,
        status_style: Style,
        muted: Style,
    ) -> int:
        if self.draft and cursor + FIELD_GAP < right_edge:
            cursor += FIELD_GAP
            cursor += grid.put_text(
                row,
                cursor,
                truncate_visible("Draft", right_edge - cursor),
                style=style_for("draft"),
                max_width=right_edge - cursor,
            )
        if cursor + FIELD_GAP < right_edge:
            cursor += FIELD_GAP
            cursor += grid.put_text(
                row,
                cursor,
                truncate_visible(ci_text, right_edge - cursor),
                style=status_style,
                max_width=right_edge - cursor,
            )
        if clean_age and cursor + FIELD_GAP < right_edge:
            cursor += FIELD_GAP
            cursor += grid.put_text(
                row,
                cursor,
                truncate_visible(clean_age, right_edge - cursor),
                style=muted,
                max_width=right_edge - cursor,
            )
        return cursor


@dataclass(frozen=True)
class Title:
    """Complete pull request title wrapped across as many lines as needed (MON §6)."""

    text: str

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
        sign, role, _ = STATUS_META[self.status]
        usable = max(1, width - 2 * INSET_X - SIGN_WIDTH)
        lines = self._lines(width)
        grid.put_text(row, col + INSET_X, sign, style=style_for(role), max_width=SIGN_WIDTH)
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
        sign, role, words = STATUS_META[self.status]
        grid.put_text(
            y, col + INSET_X, truncate_visible(f"{sign} {words}", usable), style=style_for(role), max_width=usable
        )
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
) -> list[list[TextSpan]]:
    """Word-wrap styled spans preserving explicit newlines, styles, and link URLs."""
    first_w = max(1, first_width)
    cont_w = max(1, cont_width)

    # Split spans into hard-break paragraphs first.
    paragraphs: list[list[TextSpan]] = [[]]
    for span in spans:
        parts = sanitize(span.text, multiline=True).split("\n")
        for idx, part in enumerate(parts):
            if idx > 0:
                paragraphs.append([])
            if part:
                paragraphs[-1].append(TextSpan(part, span.variant, span.url))

    lines: list[list[TextSpan]] = []
    for para in paragraphs:
        # Tokenize into word units separated by single spaces; adjacent non-space runs stay together.
        words: list[list[TextSpan]] = []
        cur_word: list[TextSpan] = []
        for span in para:
            chunks = span.text.split(" ")
            for idx, chunk in enumerate(chunks):
                if idx > 0 and cur_word:
                    words.append(cur_word)
                    cur_word = []
                if chunk:
                    cur_word.append(TextSpan(chunk, span.variant, span.url))
        if cur_word:
            words.append(cur_word)

        if not words:
            lines.append([])
            continue

        cur_line: list[TextSpan] = []
        cur_w = 0
        line_limit = first_w if not lines else cont_w

        for word in words:
            word_w = sum(display_width(s.text) for s in word)
            if word_w > line_limit:
                if cur_line:
                    lines.append(cur_line)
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
                lines.append(clipped)
                line_limit = cont_w
                continue

            if not cur_line:
                cur_line = list(word)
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
                lines.append(cur_line)
                cur_line = list(word)
                cur_w = word_w
                line_limit = cont_w

        if cur_line:
            lines.append(cur_line)
    return lines or [[]]


def _to_text_spans(spans: Sequence[InlineSpan]) -> list[TextSpan]:
    return [TextSpan(text=s.text, variant=s.variant, url=s.url) for s in spans]


@dataclass(frozen=True)
class Description:
    """Rendered Markdown pull request description (MON §6)."""

    blocks: Sequence[MarkdownBlock]

    def _layout_block(
        self,
        block: MarkdownBlock,
        usable: int,
    ) -> list[tuple[int, str, Style, list[TextSpan]]]:
        """Return rendered rows as `(indent, prefix, prefix_style, spans)`."""
        fg = style_for("fg")
        muted = style_for("muted")
        code_st = style_for("code")

        if isinstance(block, HeadingBlock):
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans), usable, usable)
            return [(0, "", fg, line) for line in wrapped]

        if isinstance(block, ParagraphBlock):
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans), usable, usable)
            return [(0, "", fg, line) for line in wrapped]

        if isinstance(block, ListItemBlock):
            depth = min(max(0, block.depth), MAX_LIST_DEPTH)
            indent = depth * LIST_INDENT_STEP
            prefix = f"{block.marker} "
            prefix_w = display_width(prefix)
            first_w = max(1, usable - indent - prefix_w)
            cont_indent = min(usable - 1, indent + prefix_w)
            cont_w = max(1, usable - cont_indent)
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans), first_w, cont_w)
            out: list[tuple[int, str, Style, list[TextSpan]]] = []
            for idx, line in enumerate(wrapped):
                if idx == 0:
                    out.append((indent, prefix, fg, line))
                else:
                    out.append((cont_indent, "", fg, line))
            return out

        if isinstance(block, QuoteBlock):
            inner_w = max(1, usable - QUOTE_PREFIX_WIDTH)
            wrapped = _wrap_styled_spans(_to_text_spans(block.spans), inner_w, inner_w)
            return [(0, f"{DIVIDER_CHAR} ", muted, line) for line in wrapped]

        if isinstance(block, CodeBlock):
            out = []
            for raw_line in block.lines or ("",):
                clean = sanitize(raw_line)
                if display_width(clean) <= usable:
                    out.append((0, "", code_st, [TextSpan(clean, "code")]))
                else:
                    out.append((0, "", code_st, [TextSpan(truncate_visible(clean, usable), "code")]))
            return out

        if isinstance(block, TableBlock):
            out = []
            for raw_line in block.lines:
                clean = sanitize(raw_line)
                out.append((0, "", fg, [TextSpan(truncate_visible(clean, usable), "plain")]))
            return out

        if isinstance(block, RuleBlock):
            return [(0, "", muted, [TextSpan(RULE_CHAR * usable, "rule")])]

        if isinstance(block, TruncatedBlock):
            wrapped = _wrap_styled_spans([TextSpan(block.text, "quote")], usable, usable)
            return [(0, "", muted, line) for line in wrapped]

        return []

    def _all_rows(self, usable: int) -> list[tuple[int, str, Style, list[TextSpan]] | None]:
        rows: list[tuple[int, str, Style, list[TextSpan]] | None] = [None] * DETAIL_BLOCK_GAP
        prev_block: MarkdownBlock | None = None
        for block in self.blocks:
            if prev_block is not None and not (
                isinstance(prev_block, ListItemBlock) and isinstance(block, ListItemBlock)
            ):
                rows.append(None)
            rows.extend(self._layout_block(block, usable))
            prev_block = block
        rows.extend([None] * DETAIL_BLOCK_GAP)
        return rows

    def measure(self, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        return len(self._all_rows(usable))

    def draw(self, grid: Grid, row: int, col: int, width: int) -> int:
        usable = max(1, width - 2 * INSET_X)
        rows = self._all_rows(usable)
        limit = col + INSET_X + usable
        link_seq = 0
        for idx, entry in enumerate(rows):
            if entry is None:
                continue
            y = row + idx
            indent, prefix, prefix_style, spans = entry
            x = col + INSET_X + indent
            if prefix and x < limit:
                x += grid.put_text(y, x, prefix, style=prefix_style, max_width=limit - x)
            # Group contiguous spans with the same URL on this line into one inline_link target.
            run_url = ""
            run_start = x
            for span in spans:
                if x >= limit:
                    break
                if span.url != run_url:
                    if run_url and x > run_start:
                        grid.register_target(
                            HitTarget(
                                id=f"link:{link_seq}:{run_url}",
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
                        link_seq += 1
                    run_url = span.url
                    run_start = x
                written = grid.put_text(y, x, span.text, style=span.style(), link=span.url, max_width=limit - x)
                x += written
            if run_url and x > run_start:
                grid.register_target(
                    HitTarget(
                        id=f"link:{link_seq}:{run_url}",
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
                link_seq += 1
        return len(rows)


def _anchor_for_offset(heights: Sequence[int], keys: Sequence[str | None], offset: int) -> ScrollAnchor:
    y = 0
    for idx, h in enumerate(heights):
        if offset < y + h:
            key = keys[idx] if idx < len(keys) else None
            return ScrollAnchor(child=idx, row=offset - y, rows=h, key=key)
        y += h
    return ScrollAnchor()


def _offset_for_anchor(heights: Sequence[int], keys: Sequence[str | None], anchor: ScrollAnchor) -> int:
    if anchor.key is not None and anchor.key in keys:
        idx = keys.index(anchor.key)
        return sum(heights[:idx]) + anchor.row * heights[idx] // max(1, anchor.rows)
    if anchor.child >= len(heights):
        return sum(heights)
    # A text that wraps otherwise keeps its place in proportion.
    return sum(heights[: anchor.child]) + anchor.row * heights[anchor.child] // max(1, anchor.rows)


class ScrollState:
    """Scroll offset of a column, keeping the first visible child (by identity or index) in view."""

    def __init__(self) -> None:
        self.offset: int = 0
        self.anchor: ScrollAnchor = ScrollAnchor()
        self._heights: tuple[int, ...] = ()
        self._keys: tuple[str | None, ...] = ()
        self._viewport_rows: int = 0
        self._pending_reveal: str | None = None

    def step(self, delta: int, region: ViewportRegion | None) -> bool:
        return self.scroll_to(self.offset + delta, region)

    def page(self, direction: int, region: ViewportRegion | None) -> bool:
        return region is not None and self.step(direction * max(1, region.rows), region)

    def page_item_step(self, region: ViewportRegion | None) -> int:
        rows = region.rows if region is not None else self._viewport_rows
        return max(1, rows // PR_ROW_HEIGHT)

    def to_start(self) -> bool:
        changed = self.offset != 0
        self._pending_reveal = None
        self._place(0)
        return changed

    def to_end(self, region: ViewportRegion | None) -> bool:
        self._pending_reveal = None
        return region is not None and self.scroll_to(region.max_scroll, region)

    def scroll_to(self, target: int, region: ViewportRegion | None) -> bool:
        if region is None:
            return False
        clamped = max(0, min(target, region.max_scroll))
        if clamped == self.offset:
            return False
        self._place(clamped)
        return True

    def reveal(self, key: str) -> None:
        """Bring the child identified by `key` into view on the next layout pass."""
        self._pending_reveal = key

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
    ) -> int:
        """Return the offset for this layout. Only a scroll, reveal, or clamp moves the anchor."""
        norm_keys = tuple(keys) if keys is not None else (None,) * len(heights)
        self._viewport_rows = max(0, viewport_rows)
        if tuple(heights) != self._heights or norm_keys != self._keys:
            self._heights = tuple(heights)
            self._keys = norm_keys
            self.offset = _offset_for_anchor(heights, norm_keys, self.anchor)

        if self._pending_reveal is not None:
            target_key = self._pending_reveal
            self._pending_reveal = None
            if target_key in norm_keys:
                idx = norm_keys.index(target_key)
                top = sum(heights[:idx])
                bottom = top + heights[idx]
                if top < self.offset:
                    # Include the heading directly above the very first pull request.
                    new_off = 0 if idx == 1 and norm_keys[0] and norm_keys[0].startswith("heading:") else top
                    self._place(max(0, min(new_off, max_scroll)))
                elif viewport_rows > 0 and bottom > self.offset + viewport_rows:
                    self._place(max(0, min(bottom - viewport_rows, max_scroll)))

        if self.offset > max_scroll:
            self._place(max_scroll)
        return self.offset

    def _place(self, offset: int) -> None:
        self.offset = offset
        if offset == 0:
            self.anchor = ScrollAnchor(child=0, row=0, rows=1, key=None)
        else:
            self.anchor = _anchor_for_offset(self._heights, self._keys, offset)


@dataclass(frozen=True)
class Viewport:
    """Vertically scrollable region clipping children and offsetting hit targets."""

    children: Sequence[Component] = ()
    offset: int = 0
    scroll: ScrollState | None = None
    region_id: str = "main"

    def draw(self, grid: Grid, row: int, col: int, height: int, width: int) -> ViewportRegion:
        if height <= 0 or width <= 0:
            region = ViewportRegion(self.region_id, row, col, max(0, height), max(0, width), 0, 0, 0)
            grid.register_region(region)
            return region

        heights = [child.measure(width) for child in self.children]
        keys = [getattr(child, "scroll_key", None) for child in self.children]
        content_height = sum(heights)
        max_scroll = max(0, content_height - height)

        if self.scroll is not None:
            scroll_pos = self.scroll.lay_out(heights, max_scroll, keys=keys, viewport_rows=height)
        else:
            scroll_pos = max(0, min(self.offset, max_scroll))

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
        )
        grid.register_region(region)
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
        self.right.draw(grid, row, col + left_width, height, right_width)


@dataclass(frozen=True)
class Page:
    """Root screen layout handling Too small, narrow/wide breakpoints, header, banner, body, and footer."""

    header: Header
    narrow: Viewport | None = None
    wide: Columns | None = None
    body: Viewport | None = None
    banner: Message | None = None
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
        if self.banner is not None and body_top < grid.rows:
            banner_h = min(grid.rows - body_top, self.banner.measure(grid.cols))
            if banner_h > 0:
                self.banner.draw(grid, body_top, 0, grid.cols)
                body_top += banner_h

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
