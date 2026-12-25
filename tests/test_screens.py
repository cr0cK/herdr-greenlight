"""Full cell-matrix screen tests (char, width, style, OSC 8 link) for every implemented monitor state."""

from __future__ import annotations

import re
import time

import pytest
from greenlight.events import KeyEvent, MouseEvent
from greenlight.ui import Grid, Heading, Label, PullRequestItem, ScrollState, Viewport
from greenlight.ui.tokens import Style
from screen_dump import _make_ctx, build_state_app, render_state
from test_kit_rules import (
    assert_narrow_targets_valid,
    assert_only_theme_role_colors,
    assert_visible_text_present,
    assert_whole_cell_values,
)

SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")

# Independent style definitions from MON §3 / §5 (not computed via components.py).
S_FG = Style()
S_STRONG = Style(bold=True)
S_ITALIC = Style(italic=True)
S_MUTED = Style(dim=True)
S_MUTED_B = Style(dim=True, bold=True)
S_ACCENT = Style(fg=36)
S_ACCENT_B = Style(fg=36, bold=True)
S_PRIMARY_BTN = Style(fg=32, bold=True, reverse=True)
S_SUCCESS = Style(fg=32)
S_SUCCESS_B = Style(fg=32, bold=True)
S_WARNING = Style(fg=33)
S_WARNING_B = Style(fg=33, bold=True)
S_DANGER = Style(fg=31)
S_DANGER_B = Style(fg=31, bold=True)
S_BRANCH = Style(fg=35)
S_CODE = Style(fg=35)
S_LINK = Style(fg=34, underline=True)

# Status signs and badges keep the GNOME extension's colors.
G_GREEN = Style(bold=True, rgb_fg=(0x26, 0xA2, 0x69))
G_YELLOW = Style(bold=True, rgb_fg=(0xE5, 0xA5, 0x0A))
G_RED = Style(bold=True, rgb_fg=(0xE0, 0x1B, 0x24))
G_GREY = Style(bold=True, rgb_fg=(0x77, 0x76, 0x7B))
_WHITE = (0xFF, 0xFF, 0xFF)
B_NUMBER = Style(bold=True, rgb_fg=_WHITE, rgb_bg=(0x3C, 0x52, 0x68))
B_READY = Style(bold=True, rgb_fg=_WHITE, rgb_bg=(0x31, 0x5B, 0x7E))
B_GREY = Style(bold=True, rgb_fg=_WHITE, rgb_bg=(0x55, 0x56, 0x5E))
B_GREEN = Style(bold=True, rgb_fg=_WHITE, rgb_bg=(0x27, 0x67, 0x46))
B_YELLOW = Style(bold=True, rgb_fg=_WHITE, rgb_bg=(0x80, 0x5D, 0x0C))
B_RED = Style(bold=True, rgb_fg=_WHITE, rgb_bg=(0x92, 0x2C, 0x31))

# Independent label styles from docs/specs/mockups/kit.js sample colors & ITU-R BT.601 brightness > 150.
L_FIX = Style(rgb_fg=(0x10, 0x15, 0x1D), rgb_bg=(0xFF, 0xD0, 0xC9))
L_UI = Style(rgb_fg=(0xFF, 0xFF, 0xFF), rgb_bg=(0x50, 0x38, 0x9B))
L_TESTS = Style(rgb_fg=(0x10, 0x15, 0x1D), rgb_bg=(0xB8, 0xE4, 0xFF))
L_DOCS = Style(rgb_fg=(0xFF, 0xFF, 0xFF), rgb_bg=(0x21, 0x59, 0x4B))
L_BUILD = Style(rgb_fg=(0x10, 0x15, 0x1D), rgb_bg=(0xFF, 0xE0, 0x99))
L_SECURITY = Style(rgb_fg=(0xFF, 0xFF, 0xFF), rgb_bg=(0xD9, 0x3F, 0x0B))

URL_284 = "https://github.com/avery/reed/pull/284"
URL_281 = "https://github.com/avery/reed/pull/281"
URL_909 = "https://github.com/acme/twill/pull/909"
URL_GUIDE = "https://example.com/cursor-guide"

_WIDE_CHARS = frozenset({"雪"})


class ExpectedScreen:
    """Independent (rows x cols) cell matrix for exact (char, width, style, link) verification."""

    def __init__(self, cols: int, rows: int) -> None:
        self.cols = cols
        self.rows = rows
        self.cells: list[list[tuple[str, int, Style, str]]] = [
            [(" ", 1, S_FG, "") for _ in range(cols)] for _ in range(rows)
        ]

    def put(self, row: int, col: int, text: str, style: Style = S_FG, link: str = "") -> int:
        x = col
        for ch in text:
            w = 2 if ch in _WIDE_CHARS else 1
            if 0 <= row < self.rows and 0 <= x < self.cols:
                self.cells[row][x] = (ch, w, style, link)
                if w == 2 and x + 1 < self.cols:
                    self.cells[row][x + 1] = ("", 0, style, link)
            x += w
        return x

    def put_runs(self, row: int, col: int, runs: list[tuple[str, Style] | tuple[str, Style, str]]) -> int:
        x = col
        for run in runs:
            if len(run) == 2:
                text, st = run
                x = self.put(row, x, text, st)
            else:
                text, st, link = run
                x = self.put(row, x, text, st, link)
        return x

    def header_home(self, *, age: str = "", action: str = "Refresh", wide: bool = False) -> None:
        self.put(1, 2, "Greenlight", S_ACCENT_B)
        self.put(1, self.cols - 23, "Settings", S_ACCENT_B)
        if age and self.cols >= 46:
            self.put(1, 2 + len("Greenlight") + (2 if wide else 1), age, S_MUTED)
        self.put(1, self.cols - 2 - len(action), action, S_ACCENT_B)
        self.put(2, 0, "─" * self.cols, S_MUTED)

    def header_detail(self, repo_num: str, col: int = 0) -> None:
        self.put(1, col + 2, "Back", S_ACCENT_B)
        self.put(1, col + 16, repo_num, S_STRONG)
        self.put(2, 0, "─" * self.cols, S_MUTED)

    def badge(self, row: int, col: int, text: str, style: Style) -> int:
        edge = Style(rgb_fg=style.rgb_bg)
        return self.put_runs(row, col, [("▐", edge), (text, style), ("▌", edge)])

    def pull_request(
        self, row: int, width: int, number: int, title: str, status: str, ci: str, line: str, age: str, sel: str = "off"
    ) -> None:
        """Put a list row: `title` and `line` as they are cut at this width, `line`'s badges in brackets."""
        sign, sign_st, ci_st = _STATUSES[status]
        if sel != "off":
            bar, bar_st = ("▌", S_ACCENT) if sel == "active" else ("│", S_MUTED)
            self.put(row, 0, bar, bar_st)
            self.put(row + 1, 0, bar, bar_st)
        self.put(row, 2, sign, sign_st)
        x = self.badge(row, 4, f"#{number}", B_NUMBER)
        self.put(row, x + 1, title, S_STRONG)
        self.badge(row, width - 2 - len(ci) - 2, ci, ci_st)
        x = 4
        for piece in re.findall(r"\[[^]]+\]|\S+", line):
            text = piece.strip("[]")
            x = (
                self.badge(row + 1, x, text, _BADGES[text.split()[-1]])
                if piece[0] == "["
                else self.put(row + 1, x, text, S_MUTED)
            )
            x += 1
        self.put(row + 1, width - 2 - len(age), age, S_MUTED)

    def heading(self, row: int, col: int, width: int, text: str) -> None:
        end = self.put(row, col + 2, text, S_ACCENT_B)
        rule_start = end + 1
        rule_len = (col + width - 2) - rule_start
        if rule_len > 0:
            self.put(row, rule_start, "─" * rule_len, S_MUTED)

    def open_button(self, top_row: int, left_col: int, url: str) -> None:
        self.put(top_row, left_col, "▄" * 24, S_SUCCESS, url)
        self.put(top_row + 1, left_col, " " * 24, S_PRIMARY_BTN, url)
        self.put(top_row + 1, left_col + 5, "Open on GitHub", S_PRIMARY_BTN, url)
        self.put(top_row + 2, left_col, "▀" * 24, S_SUCCESS, url)

    def assert_matches(self, grid: Grid) -> None:
        assert (grid.cols, grid.rows) == (self.cols, self.rows)
        for r in range(self.rows):
            for c in range(self.cols):
                actual = grid.cells[r][c]
                exp_ch, exp_w, exp_st, exp_link = self.cells[r][c]
                assert (actual.char, actual.width, actual.style, actual.link) == (
                    exp_ch,
                    exp_w,
                    exp_st,
                    exp_link,
                ), (
                    f"cell mismatch at row {r} col {c}:\n"
                    f"  actual:   char={actual.char!r} w={actual.width} style={actual.style} link={actual.link!r}\n"
                    f"  expected: char={exp_ch!r} w={exp_w} style={exp_st} link={exp_link!r}\n"
                    f"  actual row:   {grid.plain_rows()[r]!r}\n"
                    f"  expected row: {''.join(ch for ch, w, _, _ in self.cells[r] if w > 0)!r}"
                )


_BADGES = {
    "Ready": B_READY,
    "Draft": B_GREY,
    "failed": B_RED,
    "pending": B_YELLOW,
    "skipped": B_GREY,
    "cancelled": B_GREY,
    "fix": L_FIX,
    "ui": L_UI,
    "tests": L_TESTS,
    "docs": L_DOCS,
    "build": L_BUILD,
}
_STATUSES = {
    "passed": ("●", G_GREEN, B_GREEN),
    "pending": ("●", G_YELLOW, B_YELLOW),
    "failed": ("●", G_RED, B_RED),
    "none": ("●", G_GREY, B_GREY),
    "cancelled": ("⊘", G_GREY, B_GREY),
    "skipped": ("\u2013", G_GREY, B_GREY),
    "unavailable": ("?", G_GREY, B_GREY),
}

# Each sample pull request: its status, its CI, its age, then its title and second line as each list width cuts them.
_SAMPLE_ROWS = {
    284: (
        "failed",
        "CI 6/9",
        "2 min",
        {
            36: ("Restore the c…", "reed [Ready] [1 failed]"),
            47: ("Restore the cursor after…", "reed [Ready] [1 failed]"),
            48: ("Restore the cursor after …", "reed [Ready] [1 failed] [1 pending]"),
            50: ("Restore the cursor after a …", "reed [Ready] [1 failed] [1 pending]"),
            60: ("Restore the cursor after a split pane…", "reed [Ready] [1 failed] [1 pending] [1 skipped]"),
        },
    ),
    281: (
        "passed",
        "CI 8/8",
        "14 min",
        {
            36: ("Keep search h…", "reed [Ready] [ui]"),
            47: ("Keep search history acro…", "reed [Ready] [ui]"),
            48: ("Keep search history acros…", "reed [Ready] [ui]"),
            50: ("Keep search history across …", "reed [Ready] [ui]"),
            60: ("Keep search history across tabs", "reed [Ready] [ui]"),
        },
    ),
    76: (
        "pending",
        "CI 3/5",
        "38 min",
        {
            36: ("Align 雪 in th…", "i… [Draft] [2 pending]"),
            47: ("Align 雪 in the preview c…", "icebox [Draft] [2 pending]"),
            48: ("Align 雪 in the preview co…", "icebox [Draft] [2 pending] [tests]"),
            60: ("Align 雪 in the preview column", "icebox [Draft] [2 pending] [tests]"),
        },
    ),
    275: (
        "cancelled",
        "CI 1/4",
        "1 h",
        {
            36: ("Rebuild the r…", "reed [Ready]"),
            47: ("Rebuild the release arch…", "reed [Ready] [3 cancelled] [build]"),
            48: ("Rebuild the release archi…", "reed [Ready] [3 cancelled] [build]"),
            60: ("Rebuild the release archive", "reed [Ready] [3 cancelled] [build]"),
        },
    ),
    69: (
        "none",
        "No CI",
        "3 h",
        {
            36: ("Document the ke…", "icebox [Ready] [docs]"),
            47: ("Document the key bindings", "icebox [Ready] [docs]"),
            48: ("Document the key bindings", "icebox [Ready] [docs]"),
            60: ("Document the key bindings", "icebox [Ready] [docs]"),
        },
    ),
    912: (
        "skipped",
        "CI 0/2",
        "4 h",
        {
            36: ("Update the sa…", "twill [Ready] [2 skipped]"),
            47: ("Update the sample worksp…", "twill [Ready] [2 skipped] [docs]"),
            48: ("Update the sample workspa…", "twill [Ready] [2 skipped] [docs]"),
            60: ("Update the sample workspace", "twill [Ready] [2 skipped] [docs]"),
        },
    ),
    909: (
        "unavailable",
        "CI ?",
        "6 h",
        {
            36: ("Keep filters on…", "twill [Draft] [ui] +1"),
            47: ("Keep filters on refresh", "twill [Draft] [ui] [tests]"),
            48: ("Keep filters on refresh", "twill [Draft] [ui] [tests]"),
            60: ("Keep filters on refresh", "twill [Draft] [ui] [tests]"),
        },
    ),
    128: (
        "pending",
        "CI 2/4",
        "8 h",
        {
            36: ("Cache the fil…", "sprig [Ready] [2 pending]"),
            47: ("Cache the file index", "sprig [Ready] [2 pending] [build]"),
            48: ("Cache the file index", "sprig [Ready] [2 pending] [build]"),
            60: ("Cache the file index", "sprig [Ready] [2 pending] [build]"),
        },
    ),
    903: (
        "failed",
        "CI 4/5",
        "1 d",
        {
            36: ("Retry interru…", "twill [Ready] [1 failed]"),
            47: ("Retry interrupted uploads", "twill [Ready] [1 failed] [fix]"),
            48: ("Retry interrupted uploads", "twill [Ready] [1 failed] [fix]"),
            60: ("Retry interrupted uploads", "twill [Ready] [1 failed] [fix]"),
        },
    ),
    121: (
        "none",
        "No CI",
        "2 d",
        {
            36: ("Describe the i…", "sprig [Ready] [docs]"),
            47: ("Describe the import format", "sprig [Ready] [docs]"),
            48: ("Describe the import format", "sprig [Ready] [docs]"),
            60: ("Describe the import format", "sprig [Ready] [docs]"),
        },
    ),
    118: (
        "passed",
        "CI 4/4",
        "3 d",
        {
            36: ("Sort folders …", "sprig [Ready] [ui]"),
            47: ("Sort folders by name", "sprig [Ready] [ui]"),
            48: ("Sort folders by name", "sprig [Ready] [ui]"),
            60: ("Sort folders by name", "sprig [Ready] [ui]"),
        },
    ),
}
_SAMPLE_GROUPS = (("avery", (284, 281, 76, 275, 69)), ("acme", (912, 909, 128, 903, 121, 118)))
_ICEBOX = (76, 69)


def _fill_sample_pr_list(
    exp: ExpectedScreen,
    *,
    start_row: int,
    width: int,
    max_row: int,
    first_selection: str = "off",
    without: str = "",
) -> None:
    """Populate the 11 fictional PRs from docs/specs/mockups/MON.html onto `exp`, but those of repository `without`."""
    page = ExpectedScreen(width, 40)
    row = start_row
    for owner, numbers in _SAMPLE_GROUPS:
        kept = [n for n in numbers if without != "icebox" or n not in _ICEBOX]
        page.heading(row, 0, width, f"{owner} · {len(kept)}")
        row += 1
        for number in kept:
            if row >= max_row:
                break
            status, ci, age, cuts = _SAMPLE_ROWS[number]
            title, line = cuts[width]
            sel = first_selection if number == 284 else "off"
            page.pull_request(row, width, number, title, status, ci, line, age, sel)
            row += 3
    for r in range(start_row, max_row):
        exp.cells[r][:width] = page.cells[r]


def _label(name: str, style: Style) -> list[tuple[str, Style]]:
    edge = Style(rgb_fg=style.rgb_bg)
    return [("▐", edge), (name, style), ("▌", edge)]


def _fill_detail_284(
    exp: ExpectedScreen,
    *,
    col: int,
    width: int,
    start_row: int,
    max_row: int,
    wide: bool,
    gone: bool = False,
) -> None:
    """Populate PR #284's detail from docs/specs/mockups/MON.html onto `exp`."""
    r = start_row
    x0 = col + 2

    def _put_if(row: int, runs: list[tuple[str, Style] | tuple[str, Style, str]]) -> None:
        if row < max_row:
            exp.put_runs(row, x0, runs)

    if wide:
        if r < max_row:
            exp.heading(r, col, width, "reed #284")
        r += 1
    if gone:
        _put_if(r, [("No longer in the list: merged, closed or", S_WARNING)])
        _put_if(r + 1, [("filtered out.", S_WARNING)])
        r += 3

    _put_if(r, [("Restore the cursor after a split pane closes", S_STRONG)])
    _put_if(r + 1, [("Open", S_SUCCESS_B), (" · avery · 2 min", S_MUTED)])
    _put_if(
        r + 2,
        [
            ("fix/split-cursor → main", S_BRANCH),
            ("  ", S_FG),
            ("+86", S_SUCCESS_B),
            (" ", S_FG),
            ("\u221221", S_DANGER),
        ],
    )
    _put_if(
        r + 3,
        [
            *_label("fix", L_FIX),
            (" ", S_FG),
            *_label("ui", L_UI),
            (" ", S_FG),
            *_label("tests", L_TESTS),
            (" ", S_FG),
            *_label("docs", L_DOCS),
        ],
    )
    r += 5  # row +4 is blank gap above Checks

    _put_if(r, [("●", G_RED), (" ", S_FG), ("Checks failed", S_DANGER_B)])
    if wide:
        _put_if(r + 1, [("▅" * 37, S_SUCCESS), ("▅" * 6, S_DANGER), ("▅" * 6, S_WARNING), ("▁" * 7, S_MUTED)])
    else:
        _put_if(r + 1, [("▅" * 29, S_SUCCESS), ("▅" * 5, S_DANGER), ("▅" * 5, S_WARNING), ("▁" * 5, S_MUTED)])
    _put_if(r + 2, [("6 passed · 1 failed · 1 pending · 1 skipped", S_FG)])
    _put_if(r + 3, [("✗", G_RED), (" test / split panes", S_FG)])
    _put_if(r + 4, [("●", G_YELLOW), (" build / macOS", S_FG)])
    r += 6  # blank gap below Checks

    if r + 2 < max_row:
        exp.open_button(r, x0, URL_284)
    r += 4  # 3-row button + 1 blank gap at top of Description

    desc_lines: list[list[tuple[str, Style] | tuple[str, Style, str]] | None] = [
        [("What changed", S_ACCENT_B)],
        None,
        [("Closing a split used to send the cursor to", S_FG)],
        [("the first line. Now the ", S_FG), ("surviving", S_ITALIC), (" pane", S_FG)],
        [("keeps its ", S_FG), ("last cursor position", S_STRONG), (".", S_FG)],
        None,
        [("How to test", S_ACCENT_B)],
        None,
        [("1. Open a file and jump to line 24.", S_FG)],
        [("2. Run ", S_FG), (":split", S_CODE), (" and close the new pane.", S_FG)],
        [("3. Check that the cursor stays on line 24.", S_FG)],
        None,
        [("│ Also try a file with folded lines.", S_MUTED)],
        None,
        [("Coverage", S_ACCENT_B)],
        None,
        [("[x] Horizontal and vertical splits", S_FG)],
        [("[x] Nested panes", S_FG)],
        [("[ ] Restore after reopening a session", S_FG)],
        None,
        [("Implementation notes", S_ACCENT_B)],
    ]
    for offset, runs in enumerate(desc_lines):
        if r + offset >= max_row:
            break
        if runs is not None:
            exp.put_runs(r + offset, x0, runs)


@pytest.fixture(autouse=True)
def _utc():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "UTC")
        time.tzset()
        yield
    time.tzset()


def _quota_rows(exp, row=4, col=0, *, problems=False, eight=False):
    compact = exp.cols == 36
    wide = exp.cols >= 100

    def gauge(y, label, percent, cells, filled, mark, reset, style):
        exp.put(y, col + 4, label, S_MUTED)
        for i in range(cells):
            exp.put(
                y, col + 10 + i, "│" if i == mark else "▅" if i < filled else "▁", style if i < filled else S_MUTED_B
            )
        exp.put(y, col + 16 + cells - len(percent), percent, style)
        exp.put(y, col + 18 + cells, reset, S_MUTED)

    def claude(y, name):
        exp.put(y, col + 2, name, S_STRONG)
        gauge(y + 1, "5 h", "42 %", 12, 5, 7, "in 2 h" if compact else "resets in 2 h", S_SUCCESS_B)
        gauge(
            y + 2,
            "Week",
            "70 %",
            9 if compact else 12,
            6 if compact else 8,
            4 if compact else 6,
            "Mon 07:00" if compact else "resets Mon 07:00",
            S_SUCCESS_B,
        )

    if problems:
        exp.put(row, 2, "Claude", S_STRONG)
        gauge(row + 1, "Week", "70 %", 12, 8, 6, "resets Mon 07:00", S_MUTED_B)
        exp.put(row + 2, 4, "timed out · last reading 2 h ago", S_MUTED)
        exp.put(row + 3, 2, "Codex", S_STRONG)
        exp.put(row + 4, 4, "Not signed in. Run codex login.", S_MUTED)
        exp.put(row + 5, 2, "Antigravity", S_STRONG)
        exp.put(row + 6, 4, "5 h", S_MUTED)
        exp.put(row + 6, 10, "reset · waiting for a new reading", S_MUTED)
        row -= 1
    else:
        claude(row, "Claude")
        exp.put(row + 3, col + 2, "Codex", S_STRONG)
        gauge(
            row + 4,
            "5 h",
            "86 %",
            5 if compact else 12,
            4 if compact else 10,
            3 if compact else 7,
            "resets in 1 h 55 min" if wide else "in 1 h 55 min",
            S_WARNING_B,
        )
        gauge(
            row + 5,
            "Week",
            "53 %",
            9 if compact else 12,
            5 if compact else 6,
            4 if compact else 5,
            "Mon 09:00" if compact else "resets Mon 09:00",
            S_SUCCESS_B,
        )
        exp.put(row + 6, col + 2, "Antigravity", S_STRONG)
        gauge(
            row + 7,
            "5 h",
            "18 %",
            5 if compact else 12,
            1 if compact else 2,
            4 if compact else 9,
            "resets in 1 h 17 min" if wide else "in 1 h 17 min",
            S_SUCCESS_B,
        )
    gauge(
        row + 8,
        "Week",
        "100 %",
        9 if compact else 12,
        9 if compact else 12,
        5 if compact else 6,
        "Sun 18:42" if compact else "resets Sun 18:42",
        S_DANGER_B,
    )
    if eight:
        for i in range(5):
            claude(row + 9 + i * 3, f"work-{i + 1}")


def test_screen_home_scrolled_and_quota_problems():
    for key in ("HOME-SCROLLED", "HOME-QUOTA-PROBLEMS"):
        grid, frame = render_state(key)
        exp = ExpectedScreen(48, 40)
        exp.header_home(age="2 min ago")
        if key == "HOME-SCROLLED":
            assert frame.region("main").scroll == 9
            start = 5
        else:
            _quota_rows(exp, problems=True)
            start = 13
        _fill_sample_pr_list(exp, start_row=start, width=48, max_row=40)
        exp.assert_matches(grid)


@pytest.mark.parametrize("refreshing", [False, True])
def test_screen_home_compact_36_and_47(refreshing):
    for width in (36, 47):
        app, _, _ = build_state_app("HOME")
        app._forced_refreshing = refreshing
        grid = Grid(width, 40)
        app.view(_make_ctx(width, 40)).render(grid)
        exp = ExpectedScreen(width, 40)
        exp.header_home(age="2 min ago", action="Refreshing…" if refreshing else "Refresh")
        _quota_rows(exp)
        _fill_sample_pr_list(exp, start_row=14, width=width, max_row=40)
        exp.assert_matches(grid)


def test_screen_wide_100x10_eight_agents_keys_and_wheel():
    for empty in (True, False):
        for wheel in (True, False):
            app, cols, rows = build_state_app("WIDE-EIGHT-EMPTY" if empty else "WIDE-EIGHT")
            ctx = _make_ctx(cols, rows)
            ctx.frame = app.view(ctx).measure_frame(cols, rows)
            if not wheel:
                app.on_event(KeyEvent("right"), ctx)
            page = ExpectedScreen(100, 30)
            _quota_rows(page, col=50, eight=True)
            for offset in range(20):
                exp = ExpectedScreen(100, 10)
                exp.header_home(age="updated 2 min ago", wide=True)
                if empty:
                    exp.put(4, 2, "No open pull request.", S_MUTED)
                else:
                    _fill_sample_pr_list(
                        exp, start_row=4, width=50, max_row=10, first_selection="active" if wheel else "inactive"
                    )
                for r in range(4, 10):
                    exp.put(r, 49, "│" if wheel else "┃", S_MUTED if wheel else S_ACCENT)
                    exp.cells[r][50:] = page.cells[r + offset][50:]
                grid = Grid(cols, rows)
                ctx.frame = app.view(ctx).render(grid)
                exp.assert_matches(grid)
                app.on_event(MouseEvent("wheel_down", 5, 70) if wheel else KeyEvent("down"), ctx)
            last = ctx.frame.region("detail").max_scroll
            assert last == 19 if empty else last > 25
            for _ in range(last):
                app.on_event(MouseEvent("wheel_down", 5, 70) if wheel else KeyEvent("down"), ctx)
            assert app._detail_scroll.offset == last
            assert app._list_scroll.offset == 0
            if not empty:
                grid = Grid(cols, rows)
                app.view(ctx).render(grid)
                assert any(t.link == URL_GUIDE for t in grid.targets)
            for _ in range(last):
                app.on_event(MouseEvent("wheel_up", 5, 70) if wheel else KeyEvent("up"), ctx)
            assert app._detail_scroll.offset == 0


def test_screen_home_48x40():
    grid, _ = render_state("HOME")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="2 min ago", action="Refresh", wide=False)
    _quota_rows(exp)
    _fill_sample_pr_list(exp, start_row=14, width=48, max_row=40)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_loading_48x40():
    grid, _ = render_state("HOME-LOADING")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="", action="Refreshing…", wide=False)
    for i, name in enumerate(("Claude", "Codex", "Antigravity")):
        exp.put(4 + i * 2, 2, name, S_STRONG)
        exp.put(5 + i * 2, 4, "Loading…", S_MUTED)
    exp.put(11, 2, "Loading…", S_MUTED)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_empty_48x40():
    grid, _ = render_state("HOME-EMPTY")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="2 min ago", action="Refresh", wide=False)
    _quota_rows(exp)
    exp.put(14, 2, "No open pull request.", S_MUTED)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_offline_48x40():
    grid, frame = render_state("HOME-OFFLINE")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="18 min ago", action="Refresh", wide=False)
    _quota_rows(exp)
    exp.put(14, 2, "Could not reach GitHub.", S_DANGER)
    _fill_sample_pr_list(exp, start_row=16, width=48, max_row=40)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets, regions=frame.regions)


def test_screen_home_config_48x40():
    grid, _ = render_state("HOME-CONFIG")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="", action="Refresh", wide=False)
    exp.put(4, 2, "config.json: exclude is not valid.", S_WARNING)
    _quota_rows(exp, row=6)
    exp.put(16, 2, "Pull requests are not read. Fix config.json,", S_MUTED)
    exp.put(17, 2, "then open Greenlight again.", S_MUTED)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_48x40():
    grid, _ = render_state("DETAIL")
    exp = ExpectedScreen(48, 40)
    exp.header_detail("reed #284")
    _fill_detail_284(exp, col=0, width=48, start_row=4, max_row=40, wide=False, gone=False)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_green_48x40():
    grid, _ = render_state("DETAIL-GREEN")
    exp = ExpectedScreen(48, 40)
    exp.header_detail("reed #281")
    exp.put(4, 2, "Keep search history across tabs", S_STRONG)
    exp.put_runs(5, 2, [("Open", S_SUCCESS_B), (" · avery · 14 min", S_MUTED)])
    exp.put_runs(
        6,
        2,
        [("search/history → main", S_BRANCH), ("  ", S_FG), ("+18", S_SUCCESS_B), (" ", S_FG), ("\u22123", S_DANGER)],
    )
    exp.badge(7, 2, "ui", L_UI)
    exp.put_runs(9, 2, [("●", G_GREEN), (" ", S_FG), ("Checks green", S_SUCCESS_B)])
    exp.put(10, 2, "▅" * 44, S_SUCCESS)
    exp.put(11, 2, "8 passed", S_FG)
    exp.open_button(13, 2, URL_281)
    exp.put(17, 2, "Search history", S_ACCENT_B)
    exp.put(19, 2, "Reuse the last query when opening a tab.", S_FG)
    exp.put(20, 2, "Keep each workspace\u2019s history separate.", S_FG)
    exp.put(22, 2, "─" * 44, S_MUTED)
    exp.put(24, 2, "The history is lost when herdr stops.", S_FG)
    exp.put_runs(26, 2, [("Tab", S_STRONG), ("     ", S_FG), ("Kept", S_STRONG), ("  ", S_FG), ("Notes", S_STRONG)])
    exp.put(27, 2, "─" * 44, S_MUTED)
    exp.put(28, 2, "Search    50  ", S_FG)
    exp.put(28, 16, "Shared query", S_LINK, "https://example.com/shared-query")
    exp.put(29, 2, "Files    200  One list for each workspace,", S_FG)
    exp.put(30, 16, "oldest first", S_FG)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_unavailable_48x40():
    grid, _ = render_state("DETAIL-UNAVAILABLE")
    exp = ExpectedScreen(48, 40)
    exp.header_detail("twill #909")
    exp.put(4, 2, "Keep filters on refresh", S_STRONG)
    exp.put_runs(5, 2, [("Draft", S_WARNING_B), (" · avery · 6 h", S_MUTED)])
    exp.put_runs(
        6, 2, [("fix/filters → main", S_BRANCH), ("  ", S_FG), ("+34", S_SUCCESS_B), (" ", S_FG), ("\u22128", S_DANGER)]
    )
    exp.put_runs(7, 2, [*_label("ui", L_UI), (" ", S_FG), *_label("tests", L_TESTS)])
    exp.put_runs(9, 2, [("?", G_GREY), (" ", S_FG), ("Checks unavailable", S_MUTED_B)])
    exp.open_button(11, 2, URL_909)
    exp.put(15, 2, "No description.", S_FG)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_gone_48x40():
    grid, _ = render_state("DETAIL-GONE")
    exp = ExpectedScreen(48, 40)
    exp.header_detail("reed #284")
    _fill_detail_284(exp, col=0, width=48, start_row=4, max_row=40, wide=False, gone=True)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_wide_home_120x40():
    grid, _ = render_state("WIDE-HOME")
    exp = ExpectedScreen(120, 40)
    exp.header_home(age="updated 2 min ago", action="Refresh", wide=True)
    _fill_sample_pr_list(exp, start_row=4, width=60, max_row=40, first_selection="active")
    for r in range(4, 40):
        exp.put(r, 59, "│", S_MUTED)
    _quota_rows(exp, col=60)
    _fill_detail_284(exp, col=60, width=60, start_row=14, max_row=40, wide=True, gone=False)
    exp.assert_matches(grid)


def test_screen_wide_detail_120x40():
    grid, _ = render_state("WIDE-DETAIL")
    exp = ExpectedScreen(120, 40)
    exp.header_home(age="updated 2 min ago", action="Refresh", wide=True)
    _fill_sample_pr_list(exp, start_row=4, width=60, max_row=40, first_selection="inactive")
    for r in range(4, 40):
        exp.put(r, 59, "┃", S_ACCENT)
    _fill_detail_284(exp, col=60, width=60, start_row=4, max_row=40, wide=True, gone=False)
    exp.assert_matches(grid)


def test_screen_wide_detail_scroll_reveals_inline_link():
    # Separate test for scrolling WIDE-DETAIL down to reveal the bottom description link and its OSC 8 target.
    app, cols, rows = build_state_app("WIDE-DETAIL")
    ctx = _make_ctx(cols, rows)
    ctx.frame = app.view(ctx).render(Grid(cols, rows))
    app.on_event(KeyEvent("end"), ctx)
    grid = Grid(cols, rows)
    app.view(ctx).render(grid)

    link_targets = [t for t in grid.targets if t.kind == "inline_link"]
    assert len(link_targets) == 1
    lt = link_targets[0]
    assert lt.link == URL_GUIDE
    assert lt.rows == 1 and lt.cols == len("cursor guide")
    for offset, ch in enumerate("cursor guide"):
        cell = grid.cells[lt.row][lt.col + offset]
        assert (cell.char, cell.style, cell.link) == (ch, S_LINK, URL_GUIDE)


def test_screen_wide_no_browser_120x40():
    grid, _ = render_state("WIDE-NO-BROWSER")
    exp = ExpectedScreen(120, 40)
    exp.header_home(age="updated 2 min ago", action="Refresh", wide=True)
    _fill_sample_pr_list(exp, start_row=4, width=60, max_row=39, first_selection="active")
    for r in range(4, 39):
        exp.put(r, 59, "│", S_MUTED)
    _quota_rows(exp, col=60)
    _fill_detail_284(exp, col=60, width=60, start_row=14, max_row=39, wide=True, gone=False)
    exp.put(39, 2, "No browser opened on this host. The link was sent to your clipboard.", S_WARNING)
    exp.assert_matches(grid)


def _fill_list_30_end_column(exp: ExpectedScreen, *, width: int) -> None:
    """Populate the visible tail of the 30-PR list scrolled to its end (PR #282 row 2 through cap message)."""
    page = ExpectedScreen(width, 40)
    for i in range(18, 30):
        state = "Draft" if i % 7 == 0 else "Ready"
        page.pull_request(
            3 + (i - 18) * 3,
            width,
            300 - i,
            f"Pull request number {i + 1:02d}",
            "passed",
            "CI 4/4",
            f"twill [{state}] [ui]",
            f"{i + 1} min",
            sel="active" if i == 29 else "off",
        )
    # Row 4 shows the second line of PR #282 (19th PR, index 18).
    for r in range(4, 39):
        exp.cells[r][:width] = page.cells[r]
    exp.put(39, 2, "Showing the 30 most recently updated of 35.", S_MUTED)


def test_screen_30_prs_scrolled_to_end():
    grid_n, frame_n = render_state("LIST-30-END", cols=48, rows=40)
    exp_n = ExpectedScreen(48, 40)
    exp_n.header_home(age="2 min ago", action="Refresh", wide=False)
    _fill_list_30_end_column(exp_n, width=48)
    exp_n.assert_matches(grid_n)
    assert_narrow_targets_valid(grid_n.targets, regions=frame_n.regions)

    grid_w, _ = render_state("LIST-30-END", cols=120, rows=40)
    exp_w = ExpectedScreen(120, 40)
    exp_w.header_home(age="updated 2 min ago", action="Refresh", wide=True)
    _fill_list_30_end_column(exp_w, width=60)
    for r in range(4, 40):
        exp_w.put(r, 59, "│", S_MUTED)
    url_271 = "https://github.com/acme/twill/pull/271"
    exp_w.heading(4, 60, 60, "twill #271")
    exp_w.put(5, 62, "Pull request number 30", S_STRONG)
    exp_w.put_runs(6, 62, [("Open", S_SUCCESS_B), (" · avery · 30 min", S_MUTED)])
    exp_w.put_runs(
        7,
        62,
        [("feat/pr-30 → main", S_BRANCH), ("  ", S_FG), ("+39", S_SUCCESS_B), (" ", S_FG), ("\u22122", S_DANGER)],
    )
    exp_w.badge(8, 62, "ui", L_UI)
    exp_w.put_runs(10, 62, [("●", G_GREEN), (" ", S_FG), ("Checks green", S_SUCCESS_B)])
    exp_w.put(11, 62, "▅" * 56, S_SUCCESS)
    exp_w.put(12, 62, "4 passed", S_FG)
    exp_w.open_button(14, 62, url_271)
    exp_w.put(18, 62, "Body text.", S_FG)
    exp_w.assert_matches(grid_w)


def test_screen_detail_compact_36_and_47_cols():
    grid_36, _ = render_state("DETAIL-COMPACT-36")
    exp_36 = ExpectedScreen(36, 40)
    exp_36.header_detail("reed #284")
    exp_36.put(4, 2, "Restore the cursor after a split", S_STRONG)
    exp_36.put(5, 2, "pane closes", S_STRONG)
    exp_36.put(6, 2, "Open", S_SUCCESS_B)
    exp_36.put(7, 2, "a" * 31 + "…", S_MUTED)
    exp_36.put(8, 2, "2 min", S_MUTED)
    exp_36.put(9, 2, "feature/very-long-branch-name-f…", S_BRANCH)
    exp_36.put(10, 2, "→ release/v2026-mainline-integr…", S_BRANCH)
    exp_36.put_runs(11, 2, [("+1234", S_SUCCESS_B), (" ", S_FG), ("\u2212567", S_DANGER)])
    exp_36.put_runs(
        12,
        2,
        [
            *_label("fix", L_FIX),
            (" ", S_FG),
            *_label("ui", L_UI),
            (" ", S_FG),
            *_label("tests", L_TESTS),
            (" ", S_FG),
            *_label("docs", L_DOCS),
        ],
    )
    exp_36.put_runs(
        13, 2, [*_label("build", L_BUILD), (" ", S_FG), *_label("security", L_SECURITY), (" ", S_FG), ("+2", S_MUTED)]
    )
    exp_36.put_runs(15, 2, [("●", G_RED), (" ", S_FG), ("Checks failed", S_DANGER_B)])
    exp_36.put_runs(16, 2, [("▅" * 21, S_SUCCESS), ("▅" * 4, S_DANGER), ("▅" * 4, S_WARNING), ("▁" * 3, S_MUTED)])
    exp_36.put(17, 2, "6 passed · 1 failed · 1 pending", S_FG)
    exp_36.put(18, 2, "1 skipped", S_FG)
    exp_36.put_runs(19, 2, [("✗", G_RED), (" test / split panes", S_FG)])
    exp_36.put_runs(20, 2, [("●", G_YELLOW), (" build / macOS", S_FG)])
    exp_36.open_button(22, 2, URL_284)
    exp_36.put(26, 2, "What changed", S_ACCENT_B)
    exp_36.put(28, 2, "Closing a split used to send the", S_FG)
    exp_36.put(29, 2, "cursor to", S_FG)
    exp_36.put(30, 2, "the first line. Now the", S_FG)
    exp_36.put_runs(31, 2, [("surviving", S_ITALIC), (" pane", S_FG)])
    exp_36.put_runs(32, 2, [("keeps its ", S_FG), ("last cursor position", S_STRONG), (".", S_FG)])
    exp_36.put(34, 2, "How to test", S_ACCENT_B)
    exp_36.put(36, 2, "1. Open a file and jump to line", S_FG)
    exp_36.put(37, 5, "24.", S_FG)
    exp_36.put_runs(38, 2, [("2. Run ", S_FG), (":split", S_CODE), (" and close the new", S_FG)])
    exp_36.put(39, 5, "pane.", S_FG)
    exp_36.assert_matches(grid_36)
    assert_narrow_targets_valid(grid_36.targets)

    grid_47, _ = render_state("DETAIL-COMPACT-47")
    exp_47 = ExpectedScreen(47, 40)
    exp_47.header_detail("reed #284")
    exp_47.put(4, 2, "Restore the cursor after a split pane", S_STRONG)
    exp_47.put(5, 2, "closes", S_STRONG)
    exp_47.put(6, 2, "Open", S_SUCCESS_B)
    exp_47.put(7, 2, "a" * 39, S_MUTED)
    exp_47.put(8, 2, "2 min", S_MUTED)
    exp_47.put(9, 2, "feature/very-long-branch-name-for-cursor-r…", S_BRANCH)
    exp_47.put(10, 2, "→ release/v2026-mainline-integration", S_BRANCH)
    exp_47.put_runs(11, 2, [("+1234", S_SUCCESS_B), (" ", S_FG), ("\u2212567", S_DANGER)])
    exp_47.put_runs(
        12,
        2,
        [
            *_label("fix", L_FIX),
            (" ", S_FG),
            *_label("ui", L_UI),
            (" ", S_FG),
            *_label("tests", L_TESTS),
            (" ", S_FG),
            *_label("docs", L_DOCS),
            (" ", S_FG),
            *_label("build", L_BUILD),
        ],
    )
    exp_47.put_runs(13, 2, [*_label("security", L_SECURITY), (" ", S_FG), ("+2", S_MUTED)])
    exp_47.put_runs(15, 2, [("●", G_RED), (" ", S_FG), ("Checks failed", S_DANGER_B)])
    exp_47.put_runs(16, 2, [("▅" * 29, S_SUCCESS), ("▅" * 5, S_DANGER), ("▅" * 5, S_WARNING), ("▁" * 4, S_MUTED)])
    exp_47.put(17, 2, "6 passed · 1 failed · 1 pending · 1 skipped", S_FG)
    exp_47.put_runs(18, 2, [("✗", G_RED), (" test / split panes", S_FG)])
    exp_47.put_runs(19, 2, [("●", G_YELLOW), (" build / macOS", S_FG)])
    exp_47.open_button(21, 2, URL_284)
    exp_47.put(25, 2, "What changed", S_ACCENT_B)
    exp_47.put(27, 2, "Closing a split used to send the cursor to", S_FG)
    exp_47.put_runs(28, 2, [("the first line. Now the ", S_FG), ("surviving", S_ITALIC), (" pane", S_FG)])
    exp_47.put_runs(29, 2, [("keeps its ", S_FG), ("last cursor position", S_STRONG), (".", S_FG)])
    exp_47.put(31, 2, "How to test", S_ACCENT_B)
    exp_47.put(33, 2, "1. Open a file and jump to line 24.", S_FG)
    exp_47.put_runs(34, 2, [("2. Run ", S_FG), (":split", S_CODE), (" and close the new pane.", S_FG)])
    exp_47.put(35, 2, "3. Check that the cursor stays on line 24.", S_FG)
    exp_47.put(37, 2, "│ Also try a file with folded lines.", S_MUTED)
    exp_47.put(39, 2, "Coverage", S_ACCENT_B)
    exp_47.assert_matches(grid_47)
    assert_narrow_targets_valid(grid_47.targets)


def test_kit_rules_p2_screens():
    for state in (
        "HOME",
        "HOME-LOADING",
        "HOME-QUOTA-PROBLEMS",
        "HOME-SCROLLED",
        "HOME-EMPTY",
        "HOME-OFFLINE",
        "HOME-CONFIG",
        "DETAIL",
        "DETAIL-GREEN",
        "DETAIL-UNAVAILABLE",
        "DETAIL-GONE",
        "DETAIL-COMPACT-36",
        "DETAIL-COMPACT-47",
    ):
        grid, frame = render_state(state)
        assert_narrow_targets_valid(grid.targets, regions=frame.regions)
        for t in grid.targets:
            assert_whole_cell_values({"row": t.row, "col": t.col, "rows": t.rows, "cols": t.cols})
        for r in frame.regions:
            assert_whole_cell_values({"row": r.row, "col": r.col, "rows": r.rows, "cols": r.cols})

    grid_loading, _ = render_state("HOME-LOADING")
    assert_only_theme_role_colors(grid_loading.render_diff(None, no_color=False))
    assert_visible_text_present(grid_loading.plain_rows()[5:6], "Loading message")

    grid_home, _ = render_state("HOME")
    no_color_out = grid_home.render_diff(None, no_color=True).decode("utf-8")
    for m in SGR_RE.finditer(no_color_out):
        codes = {int(c) for c in m.group(1).split(";") if c}
        assert not (codes & set(range(30, 39)) | codes & set(range(40, 49)))
    assert ";7m" in no_color_out


def test_pull_request_line_keeps_the_count_that_names_its_status():
    def second_line(width: int, status: str, **counts: int) -> str:
        grid = Grid(width, 3)
        PullRequestItem(status, 3209, "Title", "a-long-repository", "18/54", "3 min", **counts).draw(grid, 0, 0, width)
        return grid.plain_rows()[1].rstrip()

    counts = {"failed": 2, "pending": 18, "skipped": 33}
    assert second_line(80, "failed", **counts).split() == [
        "a-long-repository",
        *("▐Ready▌", "▐2", "failed▌", "▐18", "pending▌", "▐33", "skipped▌", "3", "min"),
    ]
    assert second_line(48, "failed", **counts) == second_line(48, "failed", failed=2)
    assert second_line(48, "pending", pending=18, skipped=33) == second_line(48, "pending", pending=18)
    assert "▐18 pending▌" in second_line(36, "pending", pending=18)
    assert "skipped" not in second_line(36, "passed", skipped=33)

    # An old pull request's long age leaves no room for the state beside the count.
    grid = Grid(36, 3)
    PullRequestItem("failed", 9, "Title", "reed", "1/2", "Dec 24, 2025", failed=1).draw(grid, 0, 0, 36)
    assert grid.plain_rows()[1] == "    reed ▐1 failed▌   Dec 24, 2025  "


def test_label_is_drawn_in_reverse_without_color():
    for swatch in ("ffd0c9", None):
        grid = Grid(10, 1)
        assert Label("fix", swatch).draw_inline(grid, 0, 0, 10) == 5
        assert re.search(r"\x1b\[0;(2;)?7mfix", grid.render_diff(None, no_color=True).decode("utf-8"))


def test_scroll_state_keeps_pr_identity_across_add_remove_reorder():
    state = ScrollState()
    pr_a = PullRequestItem("passed", 1, "PR A", "r", "1/1", "1 min", scroll_key="pr:a/r#1")
    pr_b = PullRequestItem("passed", 2, "PR B", "r", "1/1", "2 min", scroll_key="pr:a/r#2")
    pr_c = PullRequestItem("passed", 3, "PR C", "r", "1/1", "3 min", scroll_key="pr:a/r#3")
    pr_d = PullRequestItem("passed", 4, "PR D", "r", "1/1", "4 min", scroll_key="pr:a/r#4")
    pr_new = PullRequestItem("passed", 5, "PR NEW", "r", "1/1", "now", scroll_key="pr:a/r#5")

    children1 = [Heading("a · 4", scroll_key="heading:a"), pr_a, pr_b, pr_c, pr_d]
    region = Viewport(children=children1, scroll=state).draw(Grid(48, 6), 0, 0, 6, 48)
    state.scroll_to(4, region)
    g1 = Grid(48, 6)
    Viewport(children=children1, scroll=state).draw(g1, 0, 0, 6, 48)
    assert "▐#2▌ PR B" in g1.plain_rows()[0]

    children2 = [Heading("a · 5", scroll_key="heading:a"), pr_new, pr_a, pr_b, pr_c, pr_d]
    g2 = Grid(48, 6)
    Viewport(children=children2, scroll=state).draw(g2, 0, 0, 6, 48)
    assert "▐#2▌ PR B" in g2.plain_rows()[0]

    children3 = [Heading("a · 5", scroll_key="heading:a"), pr_new, pr_a, pr_c, pr_b, pr_d]
    g3 = Grid(48, 6)
    Viewport(children=children3, scroll=state).draw(g3, 0, 0, 6, 48)
    assert "▐#2▌ PR B" in g3.plain_rows()[0]

    app, cols, rows = build_state_app("HOME")
    assert (cols, rows) == (48, 40) and len(app._ordered_prs) == 11


def test_long_quota_label_minimum_bar_and_wrapped_expiry():
    from greenlight.ui import QuotaGauge

    grid = Grid(36, 5)
    gauge = QuotaGauge("45 min", 80.5, 81, None, "resets in 23 h 59 min", "warning", False, "quota:short")
    expired = QuotaGauge("Week", 90, 90, 1, "reset · waiting for a new reading", "normal", True, "quota:old")
    assert gauge.measure(36) == gauge.draw(grid, 0, 0, 36) == 1
    assert expired.measure(36) == expired.draw(grid, 1, 0, 36) == 2
    exp = ExpectedScreen(36, 5)
    exp.put(0, 4, "45 min", S_MUTED)
    exp.put(0, 11, "▅▅▅▅", S_WARNING_B)
    exp.put(0, 15, "▁", S_MUTED_B)
    exp.put(0, 18, "81 %", S_WARNING_B)
    exp.put(0, 24, "23 h 59 min", S_MUTED)
    exp.put(1, 4, "Week", S_MUTED)
    exp.put(1, 10, "reset · waiting for a new", S_MUTED)
    exp.put(2, 10, "reading", S_MUTED)
    exp.assert_matches(grid)


@pytest.mark.parametrize(
    ("state", "width"),
    [("SETTINGS", 48), ("SETTINGS-ERROR", 48), ("WIDE-SETTINGS", 120), ("SETTINGS", 36), ("SETTINGS", 47)],
)
def test_screen_settings(state, width):
    app, _, rows = build_state_app(state)
    version = "v0.10.0" if width < 48 else "v0.1.0"
    app.settings.version = version
    grid = Grid(width, rows)
    frame = app.view(_make_ctx(width, rows)).render(grid)
    exp = ExpectedScreen(width, rows)
    wide = state == "WIDE-SETTINGS"
    left = 60 if wide else 0
    w = width - left
    if wide:
        exp.put(1, 2, "Greenlight", S_ACCENT_B)
        exp.put(1, 14, "updated 2 min ago", S_MUTED)
        _fill_sample_pr_list(exp, start_row=4, width=60, max_row=40, first_selection="inactive", without="icebox")
        for r in range(4, 40):
            exp.put(r, 59, "┃", S_ACCENT)
    exp.header_detail("Settings", left)
    exp.put(1, width - 2 - len(version), version, S_MUTED)
    exp.heading(4, left, w, "Agents")

    def box(y, label, kind="agent", checked=True, arrows=""):
        x = left + (4 if kind == "repository" else 2)
        exp.put(y, x, "[x]" if checked else "[ ]", S_SUCCESS_B if checked else S_MUTED_B)
        exp.put(y, x + 4, label, S_STRONG if kind == "account" else S_FG)
        if "↑" in arrows:
            exp.put(y, width - 9, "↑", S_ACCENT_B)
        if "↓" in arrows:
            exp.put(y, width - 3, "↓", S_ACCENT_B)

    box(5, "Claude")
    box(7, "Codex")
    box(9, "Antigravity", checked=False)
    exp.heading(13, left, w, "Accounts and repositories")
    box(14, "avery", "account", arrows="↓")
    if state == "SETTINGS-ERROR":
        exp.put(11, 2, "config.json: threshold is not valid.", S_WARNING)
        box(16, "acme", "account", arrows="↑")
        exp.put(18, 2, "Could not reach GitHub.", S_DANGER)
    else:
        exp.put(11, left + 2, "Yellow from ", S_FG)
        exp.put(11, left + 14, "80 %", S_WARNING_B)
        exp.put(11, width - 9, "\u2212", S_ACCENT_B)
        exp.put(11, width - 3, "+", S_ACCENT_B)
        box(16, "icebox", "repository", False)
        box(18, "reed", "repository")
        box(20, "acme", "account", arrows="↑↓")
        box(22, "sprig", "repository")
        box(24, "twill", "repository")
        box(26, "orbit", "account", False, "↑")
        if wide:
            exp.put(20, left, "▌", S_ACCENT)
    exp.assert_matches(grid)
    assert frame.region("settings").cols == w
    assert_narrow_targets_valid(grid.targets, settings_page=True, regions=frame.regions)


def test_settings_header_leaves_out_a_version_too_long_for_a_phone():
    app, _, rows = build_state_app("SETTINGS")
    app.settings.version = "v0.10.0-alpha.1"
    for width, shown in ((36, False), (37, True), (48, True)):
        grid = Grid(width, rows)
        app.view(_make_ctx(width, rows)).render(grid)
        header = grid.plain_rows()[1]
        assert "Settings" in header and ("v0" in header) == shown and ("alpha.1" in header) == shown


@pytest.mark.parametrize("state", ["SETTINGS", "SETTINGS-ERROR"])
def test_settings_use_the_theme_alone_and_no_color_when_asked(state):
    grid, _ = render_state(state)
    assert_only_theme_role_colors(grid.render_diff(None, no_color=False))
    codes = {
        int(c) for m in SGR_RE.finditer(grid.render_diff(None, no_color=True).decode()) for c in m[1].split(";") if c
    }
    assert codes == {0, 1, 2}
