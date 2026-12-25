"""Design tokens: roles, 16-color styles, label contrast, breakpoints, dimensions, gaps, and glyphs."""

from __future__ import annotations

import re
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
MIN_TAP_ROWS = 3
MIN_SETTINGS_TAP_ROWS = 2
SETTINGS_WIDTH = 60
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

# Pull request list and detail dimensions (whole cells).
PR_ROW_HEIGHT = 3
GUTTER_WIDTH = 2
SIGN_WIDTH = 2
LABEL_PAD_X = 1
LABEL_GAP = 1
FIELD_GAP = 2
DETAIL_BLOCK_GAP = 1
QUOTE_PREFIX_WIDTH = 2
LIST_INDENT_STEP = 2
MAX_LIST_DEPTH = 4
TABLE_COL_GAP = 2
MIN_TABLE_COLUMN = 12
TABLE_LIST_HEADER_DIVISOR = 3
QUOTA_LABEL_WIDTH = 6
QUOTA_BAR_CELLS = 12
QUOTA_BAR_MIN_CELLS = 5
QUOTA_PERCENT_WIDTH = 6
LABEL_BRIGHTNESS_THRESHOLD = 150000

# Presentation glyphs owned by the design system.
RULE_CHAR = "─"
DIVIDER_CHAR = "│"
DIVIDER_ACTIVE_CHAR = "┃"
SELECTION_ACTIVE_CHAR = "▌"
SELECTION_INACTIVE_CHAR = "│"
HALF_BOTTOM_CHAR = "▄"
HALF_TOP_CHAR = "▀"
BAR_FILLED_CHAR = "▅"
BAR_EMPTY_CHAR = "▁"
BADGE_LEFT_CHAR = "▐"
BADGE_RIGHT_CHAR = "▌"
ELLIPSIS = "…"
MIDDLE_DOT = " · "
ARROW_RIGHT = " → "
MINUS_SIGN = "\u2212"
BULLET_CHAR = "•"
TASK_CHECKED_MARKER = "[x]"
TASK_UNCHECKED_MARKER = "[ ]"
ORDERED_LIST_PUNCT = "."

# Normal 16-color ANSI foreground codes (never bright 90-97).
ANSI_RED = 31
ANSI_GREEN = 32
ANSI_YELLOW = 33
ANSI_BLUE = 34
ANSI_MAGENTA = 35
ANSI_CYAN = 36

# Label ink tokens (MON §5, ITU-R BT.601 brightness > 150 -> dark ink).
LABEL_DARK_RGB: tuple[int, int, int] = (0x10, 0x15, 0x1D)
LABEL_LIGHT_RGB: tuple[int, int, int] = (0xFF, 0xFF, 0xFF)

# Sample GitHub label colors matching docs/specs/mockups/kit.js.
LABEL_SAMPLE_COLORS: dict[str, str] = {
    "fix": "ffd0c9",
    "ui": "50389b",
    "tests": "b8e4ff",
    "docs": "21594b",
    "build": "ffe099",
}

# Badge fills and status signs keep the GNOME extension's colors in every theme (MON §3).
BADGE_COLORS: dict[str, str] = {
    "number": "3c5268",
    "ready": "315b7e",
    "neutral": "55565e",
    "success": "276746",
    "warning": "805d0c",
    "danger": "922c31",
}
SIGN_COLORS: dict[str, str] = {
    "success": "26a269",
    "warning": "e5a50a",
    "danger": "e01b24",
    "neutral": "77767b",
}

_HEX6_RE = re.compile(r"[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class Style:
    """Cell presentation style. RGB fields are reserved for labels, badges and status signs in ui/."""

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
    "italic": Style(italic=True),
    "muted": Style(dim=True),
    "muted_strong": Style(dim=True, bold=True),
    "accent": Style(fg=ANSI_CYAN),
    "accent_strong": Style(fg=ANSI_CYAN, bold=True),
    "primary_button": Style(fg=ANSI_GREEN, bold=True, reverse=True),
    "success": Style(fg=ANSI_GREEN),
    "success_strong": Style(fg=ANSI_GREEN, bold=True),
    "added": Style(fg=ANSI_GREEN),
    "added_strong": Style(fg=ANSI_GREEN, bold=True),
    "warning": Style(fg=ANSI_YELLOW),
    "warning_strong": Style(fg=ANSI_YELLOW, bold=True),
    "draft_strong": Style(fg=ANSI_YELLOW, bold=True),
    "pending": Style(fg=ANSI_YELLOW),
    "danger": Style(fg=ANSI_RED),
    "danger_strong": Style(fg=ANSI_RED, bold=True),
    "removed": Style(fg=ANSI_RED),
    "branch": Style(fg=ANSI_MAGENTA),
    "code": Style(fg=ANSI_MAGENTA),
    "link": Style(fg=ANSI_BLUE, underline=True),
    "neutral_label": Style(dim=True, reverse=True),
}

# Check status metadata: `(sign, bold_role, words, color)`, `color` naming its badge and sign (MON §5, §6).
STATUS_META: dict[str, tuple[str, str, str, str]] = {
    "failed": ("●", "danger_strong", "Checks failed", "danger"),
    "pending": ("●", "warning_strong", "Checks in progress", "warning"),
    "cancelled": ("⊘", "muted_strong", "Checks cancelled", "neutral"),
    "passed": ("●", "success_strong", "Checks green", "success"),
    "skipped": ("\u2013", "muted_strong", "Checks skipped", "neutral"),
    "unavailable": ("?", "muted_strong", "Checks unavailable", "neutral"),
    "none": ("●", "muted_strong", "No checks", "neutral"),
}

# Signs of one check's name in a detail, which no word names: their shape tells them apart (MON §6).
CHECK_SIGNS: dict[str, str] = {"failed": "✗", "pending": "●"}


def style_for(role: str) -> Style:
    """Look up a Style by semantic role name."""
    return ROLE_STYLES[role]


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)


def badge_style(color: str) -> Style:
    """Return the white-on-color Style of a badge by its semantic color name."""
    return Style(bold=True, rgb_fg=LABEL_LIGHT_RGB, rgb_bg=_rgb(BADGE_COLORS[color]))


def badge_edge_style(style: Style) -> Style:
    """Return the Style of the half cells that end a badge or label filled with `style`."""
    return Style(dim=style.dim) if style.rgb_bg is None else Style(rgb_fg=style.rgb_bg)


def status_sign_style(status: str) -> Style:
    """Return the Style of a check status sign, in its own color."""
    return Style(bold=True, rgb_fg=_rgb(SIGN_COLORS[STATUS_META[status][3]]))


def label_style(hex_color: str | None) -> Style:
    """Return RGB label Style from a 6-digit GitHub hex color, or neutral badge when malformed."""
    if not hex_color or not _HEX6_RE.fullmatch(hex_color):
        return ROLE_STYLES["neutral_label"]
    r, g, b = _rgb(hex_color)
    brightness = 299 * r + 587 * g + 114 * b
    fg = LABEL_DARK_RGB if brightness > LABEL_BRIGHTNESS_THRESHOLD else LABEL_LIGHT_RGB
    return Style(rgb_fg=fg, rgb_bg=(r, g, b))
