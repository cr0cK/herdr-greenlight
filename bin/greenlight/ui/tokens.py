"""Design tokens: roles, 16-color styles, breakpoints, dimensions, gaps, and glyphs."""

from __future__ import annotations

from dataclasses import dataclass

# Layout breakpoints and minimum viewport bounds (cells).
WIDE_BREAKPOINT = 100
COMPACT_MAX_WIDTH = 47
MIN_COLS = 36
MIN_ROWS = 10

# Spacing, chrome, and tap-target dimensions (whole cells).
INSET_X = 2
HEADER_ROWS = 3
HEADER_GAP = 1
FOOTER_ROWS = 1
MIN_TAP_ROWS = 3
MIN_SETTINGS_TAP_ROWS = 2
MIN_TAP_COLS = 6
PRIMARY_BUTTON_WIDTH = 24
PRIMARY_BUTTON_ROWS = 3
LAST_ACTION_WIDTH = 13
BACK_BUTTON_WIDTH = 14
BACK_MIN_WIDTH = 8
ACTION_GAP = 2
COMPACT_ACTION_GAP = 1
AGE_GAP_NARROW = 1
AGE_GAP_WIDE = 2
HEADING_GAP = 1
DIVIDER_WIDTH = 1
GAP_NONE = 0
GAP_ROW = 1

# Presentation glyphs owned by the design system.
RULE_CHAR = "─"
DIVIDER_CHAR = "│"
DIVIDER_ACTIVE_CHAR = "┃"
HALF_BOTTOM_CHAR = "▄"
HALF_TOP_CHAR = "▀"
ELLIPSIS = "…"

# Normal 16-color ANSI foreground codes (never bright 90-97).
ANSI_RED = 31
ANSI_GREEN = 32
ANSI_YELLOW = 33
ANSI_BLUE = 34
ANSI_MAGENTA = 35
ANSI_CYAN = 36


@dataclass(frozen=True)
class Style:
    """Cell presentation style. RGB fields are reserved for GitHub labels in ui/."""

    fg: int | None = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False
    rgb_fg: tuple[int, int, int] | None = None
    rgb_bg: tuple[int, int, int] | None = None


DEFAULT_STYLE = Style()

# Semantic roles mapped to normal terminal 16-color attributes (MON §3).
ROLE_STYLES: dict[str, Style] = {
    "fg": DEFAULT_STYLE,
    "strong": Style(bold=True),
    "muted": Style(dim=True),
    "accent": Style(fg=ANSI_CYAN),
    "accent_strong": Style(fg=ANSI_CYAN, bold=True),
    "primary_button": Style(fg=ANSI_CYAN, bold=True, reverse=True),
    "success": Style(fg=ANSI_GREEN),
    "added": Style(fg=ANSI_GREEN),
    "warning": Style(fg=ANSI_YELLOW),
    "draft": Style(fg=ANSI_YELLOW),
    "pending": Style(fg=ANSI_YELLOW),
    "danger": Style(fg=ANSI_RED),
    "removed": Style(fg=ANSI_RED),
    "branch": Style(fg=ANSI_MAGENTA),
    "code": Style(fg=ANSI_MAGENTA),
    "link": Style(fg=ANSI_BLUE, underline=True),
}


def style_for(role: str) -> Style:
    """Look up a Style by semantic role name."""
    return ROLE_STYLES[role]
