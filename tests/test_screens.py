"""Full cell-matrix screen tests (char, width, style, OSC 8 link) for every MON-P2 state."""

from __future__ import annotations

import re

from greenlight.events import KeyEvent
from greenlight.ui import Grid, Heading, PullRequestItem, ScrollState, Viewport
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
S_PRIMARY_BTN = Style(fg=36, bold=True, reverse=True)
S_SUCCESS = Style(fg=32)
S_SUCCESS_B = Style(fg=32, bold=True)
S_WARNING = Style(fg=33)
S_WARNING_B = Style(fg=33, bold=True)
S_DANGER = Style(fg=31)
S_DANGER_B = Style(fg=31, bold=True)
S_BRANCH = Style(fg=35)
S_CODE = Style(fg=35)
S_LINK = Style(fg=34, underline=True)

# Independent label styles from docs/specs/mockups/kit.js sample colors & ITU-R BT.601 brightness > 150.
L_FIX = Style(rgb_fg=(0x10, 0x15, 0x1D), rgb_bg=(0xFF, 0xD0, 0xC9))
L_UI = Style(rgb_fg=(0xFF, 0xFF, 0xFF), rgb_bg=(0x50, 0x38, 0x9B))
L_TESTS = Style(rgb_fg=(0x10, 0x15, 0x1D), rgb_bg=(0xB8, 0xE4, 0xFF))
L_DOCS = Style(rgb_fg=(0xFF, 0xFF, 0xFF), rgb_bg=(0x21, 0x59, 0x4B))
L_BUILD = Style(rgb_fg=(0x10, 0x15, 0x1D), rgb_bg=(0xFF, 0xE0, 0x99))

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
        if age:
            self.put(1, 2 + len("Greenlight") + (2 if wide else 1), age, S_MUTED)
        self.put(1, self.cols - 2 - len(action), action, S_ACCENT_B)
        self.put(2, 0, "─" * self.cols, S_MUTED)

    def header_detail(self, repo_num: str) -> None:
        self.put(1, 2, "Back", S_ACCENT_B)
        self.put(1, 16, repo_num, S_STRONG)
        self.put(2, 0, "─" * self.cols, S_MUTED)

    def heading(self, row: int, col: int, width: int, text: str) -> None:
        end = self.put(row, col + 2, text, S_ACCENT_B)
        rule_start = end + 1
        rule_len = (col + width - 2) - rule_start
        if rule_len > 0:
            self.put(row, rule_start, "─" * rule_len, S_MUTED)

    def open_button(self, top_row: int, left_col: int, url: str) -> None:
        self.put(top_row, left_col, "▄" * 24, S_ACCENT, url)
        self.put(top_row + 1, left_col, " " * 24, S_PRIMARY_BTN, url)
        self.put(top_row + 1, left_col + 5, "Open on GitHub", S_PRIMARY_BTN, url)
        self.put(top_row + 2, left_col, "▀" * 24, S_ACCENT, url)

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


def _fill_sample_pr_list(
    exp: ExpectedScreen,
    *,
    start_row: int,
    width: int,
    max_row: int,
    first_selection: str = "off",
) -> None:
    """Populate the 11 fictional PRs from docs/specs/mockups/MON.html onto `exp`."""
    wide = width >= 60

    def _pr(
        r: int,
        sign: str,
        sign_st: Style,
        num: str,
        title: str,
        row2_runs: list[tuple[str, Style] | tuple[str, Style, str]],
        sel: str = "off",
    ) -> None:
        if r < max_row:
            if sel == "active":
                exp.put(r, 0, "▌", S_ACCENT)
            elif sel == "inactive":
                exp.put(r, 0, "│", S_MUTED)
            exp.put(r, 2, sign, sign_st)
            x = exp.put(r, 4, num, S_STRONG)
            exp.put(r, x + 1, title, S_FG)
        if r + 1 < max_row:
            if sel == "active":
                exp.put(r + 1, 0, "▌", S_ACCENT)
            elif sel == "inactive":
                exp.put(r + 1, 0, "│", S_MUTED)
            exp.put_runs(r + 1, 4, row2_runs)

    r = start_row
    if r < max_row:
        exp.heading(r, 0, width, "avery · 5")
    r += 1
    _pr(
        r,
        "✗",
        S_DANGER_B,
        "#284",
        "Restore the cursor after a split pane closes" if wide else "Restore the cursor after a split pan…",
        [
            ("reed", S_MUTED),
            ("  ", S_FG),
            ("CI 6/9", S_DANGER_B),
            ("  ", S_FG),
            ("2 min", S_MUTED),
            ("  ", S_FG),
            (" fix ", L_FIX),
            (" ", S_FG),
            (" ui ", L_UI),
            (" ", S_FG),
            (" tests ", L_TESTS),
            (" ", S_FG),
            (" docs ", L_DOCS) if wide else ("+1", S_MUTED),
        ],
        sel=first_selection,
    )
    r += 3
    _pr(
        r,
        "✓",
        S_SUCCESS_B,
        "#281",
        "Keep search history across tabs",
        [
            ("reed", S_MUTED),
            ("  ", S_FG),
            ("CI 8/8", S_SUCCESS_B),
            ("  ", S_FG),
            ("14 min", S_MUTED),
            ("  ", S_FG),
            (" ui ", L_UI),
        ],
    )
    r += 3
    _pr(
        r,
        "●",
        S_WARNING_B,
        "#76",
        "Align 雪 in the preview column",
        [
            ("icebox", S_MUTED),
            ("  ", S_FG),
            ("Draft", S_WARNING),
            ("  ", S_FG),
            ("CI 3/5", S_WARNING_B),
            ("  ", S_FG),
            ("38 min", S_MUTED),
            ("  ", S_FG),
            (" tests ", L_TESTS),
        ],
    )
    r += 3
    _pr(
        r,
        "⊘",
        S_MUTED_B,
        "#275",
        "Rebuild the release archive",
        [
            ("reed", S_MUTED),
            ("  ", S_FG),
            ("CI 1/4", S_MUTED_B),
            ("  ", S_FG),
            ("1 h", S_MUTED),
            ("  ", S_FG),
            (" build ", L_BUILD),
        ],
    )
    r += 3
    _pr(
        r,
        "·",
        S_MUTED_B,
        "#69",
        "Document the key bindings",
        [
            ("icebox", S_MUTED),
            ("  ", S_FG),
            ("No checks", S_MUTED_B),
            ("  ", S_FG),
            ("3 h", S_MUTED),
            ("  ", S_FG),
            (" docs ", L_DOCS),
        ],
    )
    r += 3
    if r < max_row:
        exp.heading(r, 0, width, "acme · 6")
    r += 1
    _pr(
        r,
        "\u2013",
        S_MUTED_B,
        "#912",
        "Update the sample workspace",
        [
            ("twill", S_MUTED),
            ("  ", S_FG),
            ("CI 0/2", S_MUTED_B),
            ("  ", S_FG),
            ("4 h", S_MUTED),
            ("  ", S_FG),
            (" docs ", L_DOCS),
        ],
    )
    r += 3
    _pr(
        r,
        "?",
        S_MUTED_B,
        "#909",
        "Keep filters on refresh",
        [
            ("twill", S_MUTED),
            ("  ", S_FG),
            ("Draft", S_WARNING),
            ("  ", S_FG),
            ("CI ?", S_MUTED_B),
            ("  ", S_FG),
            ("6 h", S_MUTED),
            ("  ", S_FG),
            (" ui ", L_UI),
            (" ", S_FG),
            (" tests ", L_TESTS),
        ],
    )
    r += 3
    _pr(
        r,
        "●",
        S_WARNING_B,
        "#128",
        "Cache the file index",
        [
            ("sprig", S_MUTED),
            ("  ", S_FG),
            ("CI 2/4", S_WARNING_B),
            ("  ", S_FG),
            ("8 h", S_MUTED),
            ("  ", S_FG),
            (" build ", L_BUILD),
        ],
    )
    r += 3
    _pr(
        r,
        "✗",
        S_DANGER_B,
        "#903",
        "Retry interrupted uploads",
        [
            ("twill", S_MUTED),
            ("  ", S_FG),
            ("CI 4/5", S_DANGER_B),
            ("  ", S_FG),
            ("1 d", S_MUTED),
            ("  ", S_FG),
            (" fix ", L_FIX),
        ],
    )
    r += 3
    _pr(
        r,
        "·",
        S_MUTED_B,
        "#121",
        "Describe the import format",
        [
            ("sprig", S_MUTED),
            ("  ", S_FG),
            ("No checks", S_MUTED_B),
            ("  ", S_FG),
            ("2 d", S_MUTED),
            ("  ", S_FG),
            (" docs ", L_DOCS),
        ],
    )
    r += 3
    _pr(
        r,
        "✓",
        S_SUCCESS_B,
        "#118",
        "Sort folders by name",
        [
            ("sprig", S_MUTED),
            ("  ", S_FG),
            ("CI 4/4", S_SUCCESS_B),
            ("  ", S_FG),
            ("3 d", S_MUTED),
            ("  ", S_FG),
            (" ui ", L_UI),
        ],
    )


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
            (" fix ", L_FIX),
            (" ", S_FG),
            (" ui ", L_UI),
            (" ", S_FG),
            (" tests ", L_TESTS),
            (" ", S_FG),
            (" docs ", L_DOCS),
        ],
    )
    r += 5  # row +4 is blank gap above Checks

    _put_if(r, [("✗ Checks failed", S_DANGER_B)])
    if wide:
        _put_if(r + 1, [("▅" * 37, S_SUCCESS), ("▅" * 6, S_DANGER), ("▅" * 6, S_WARNING), ("▁" * 7, S_MUTED)])
    else:
        _put_if(r + 1, [("▅" * 29, S_SUCCESS), ("▅" * 5, S_DANGER), ("▅" * 5, S_WARNING), ("▁" * 5, S_MUTED)])
    _put_if(r + 2, [("6 passed · 1 failed · 1 pending · 1 skipped", S_FG)])
    _put_if(r + 3, [("✗", S_DANGER_B), (" test / split panes", S_FG)])
    _put_if(r + 4, [("●", S_WARNING_B), (" build / macOS", S_FG)])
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


def test_screen_home_48x40():
    grid, _ = render_state("HOME")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="2 min ago", action="Refresh", wide=False)
    _fill_sample_pr_list(exp, start_row=4, width=48, max_row=40)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_loading_48x40():
    grid, _ = render_state("HOME-LOADING")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="", action="Refreshing…", wide=False)
    exp.put(4, 2, "Loading…", S_MUTED)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_empty_48x40():
    grid, _ = render_state("HOME-EMPTY")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="2 min ago", action="Refresh", wide=False)
    exp.put(4, 2, "No open pull request.", S_MUTED)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_offline_48x40():
    grid, frame = render_state("HOME-OFFLINE")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="18 min ago", action="Refresh", wide=False)
    exp.put(4, 2, "Could not reach GitHub.", S_DANGER)
    _fill_sample_pr_list(exp, start_row=6, width=48, max_row=40)
    exp.assert_matches(grid)
    assert_narrow_targets_valid(grid.targets, regions=frame.regions)


def test_screen_home_config_48x40():
    grid, _ = render_state("HOME-CONFIG")
    exp = ExpectedScreen(48, 40)
    exp.header_home(age="", action="Refresh", wide=False)
    exp.put(4, 2, "config.json: exclude is not valid.", S_WARNING)
    exp.put(6, 2, "Pull requests are not read. Fix config.json,", S_MUTED)
    exp.put(7, 2, "then open Greenlight again.", S_MUTED)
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
    exp.put(7, 2, " ui ", L_UI)
    exp.put(9, 2, "✓ Checks green", S_SUCCESS_B)
    exp.put(10, 2, "▅" * 44, S_SUCCESS)
    exp.put(11, 2, "8 passed", S_FG)
    exp.open_button(13, 2, URL_281)
    exp.put(17, 2, "Search history", S_ACCENT_B)
    exp.put(19, 2, "Reuse the last query when opening a tab.", S_FG)
    exp.put(20, 2, "Keep each workspace\u2019s history separate.", S_FG)
    exp.put(22, 2, "─" * 44, S_MUTED)
    exp.put(24, 2, "The history is lost when herdr stops.", S_FG)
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
    exp.put_runs(7, 2, [(" ui ", L_UI), (" ", S_FG), (" tests ", L_TESTS)])
    exp.put(9, 2, "? Checks unavailable", S_MUTED_B)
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
    _fill_detail_284(exp, col=60, width=60, start_row=4, max_row=40, wide=True, gone=False)
    exp.assert_matches(grid)


def test_screen_wide_detail_120x40():
    # without quotas, WIDE-DETAIL is the wide screen with detail focused and `reed #284` first.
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
    _fill_detail_284(exp, col=60, width=60, start_row=4, max_row=39, wide=True, gone=False)
    exp.put(39, 2, "No browser on this host. Ctrl+click the button.", S_WARNING)
    exp.assert_matches(grid)


def test_screen_30_prs_scrolled_to_end():
    grid_n, frame_n = render_state("LIST-30-END", cols=48, rows=40)
    assert_narrow_targets_valid(grid_n.targets, regions=frame_n.regions)
    # Verify complete visible tail: PRs #282..#271 plus the 30-of-35 cap message.
    assert grid_n.cells[36][0].char == "▌" and grid_n.cells[36][0].style == S_ACCENT
    assert grid_n.cells[37][0].char == "▌" and grid_n.cells[37][0].style == S_ACCENT
    assert "#271 Pull request number 30" in grid_n.plain_rows()[36]
    assert grid_n.plain_rows()[39].strip() == "Showing the 30 most recently updated of 35."
    assert grid_n.cells[39][2].style == S_MUTED

    grid_w, _ = render_state("LIST-30-END", cols=120, rows=40)
    assert "Showing the 30 most recently updated of 35." in grid_w.plain_rows()[39][:60]


def test_screen_detail_compact_36_and_47_cols():
    for state_name, expected_cols in (("DETAIL-COMPACT-36", 36), ("DETAIL-COMPACT-47", 47)):
        grid, _ = render_state(state_name)
        assert grid.cols == expected_cols
        assert_narrow_targets_valid(grid.targets)
        rows = grid.plain_rows()
        joined = "\n".join(rows)
        for token in (
            "Open",
            "2 min",
            "+1234",
            "\u2212567",
            "fix",
            "ui",
            "tests",
            "docs",
            "build",
            "security",
            "+2",
            "Open on GitHub",
        ):
            assert token in joined, f"{token!r} missing at {expected_cols} cols"
        if expected_cols == 47:
            assert "a" * 39 in joined
        else:
            assert "a" * 31 + "…" in joined
            assert "Open" in rows[6]
            assert "2 min" in rows[8]


def test_kit_rules_p2_screens():
    for state in (
        "HOME",
        "HOME-LOADING",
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
    assert_visible_text_present(grid_loading.plain_rows()[4:5], "Loading message")

    grid_home, _ = render_state("HOME")
    no_color_out = grid_home.render_diff(None, no_color=True).decode("utf-8")
    for m in SGR_RE.finditer(no_color_out):
        codes = {int(c) for c in m.group(1).split(";") if c}
        assert not (codes & set(range(30, 39)) | codes & set(range(40, 49)))
    assert ";7m" in no_color_out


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
    assert "#2 PR B" in g1.plain_rows()[0]

    children2 = [Heading("a · 5", scroll_key="heading:a"), pr_new, pr_a, pr_b, pr_c, pr_d]
    g2 = Grid(48, 6)
    Viewport(children=children2, scroll=state).draw(g2, 0, 0, 6, 48)
    assert "#2 PR B" in g2.plain_rows()[0]

    children3 = [Heading("a · 5", scroll_key="heading:a"), pr_new, pr_a, pr_c, pr_b, pr_d]
    g3 = Grid(48, 6)
    Viewport(children=children3, scroll=state).draw(g3, 0, 0, 6, 48)
    assert "#2 PR B" in g3.plain_rows()[0]

    app, cols, rows = build_state_app("HOME")
    assert (cols, rows) == (48, 40) and len(app._ordered_prs) == 11
