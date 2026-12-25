"""Cell-by-cell screen tests (characters, styles, colors, OSC 8 links) for every MON-P2 state."""

from __future__ import annotations

import re

from greenlight.ui import Grid, Heading, PullRequestItem, ScrollState, Viewport, tokens
from screen_dump import build_state_app, render_state
from test_kit_rules import (
    assert_narrow_targets_valid,
    assert_only_theme_role_colors,
    assert_visible_text_present,
    assert_whole_cell_values,
)

SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")


def _assert_span(
    grid: Grid,
    row: int,
    col: int,
    text: str,
    *,
    style: tokens.Style | None = None,
    link: str | None = None,
) -> None:
    """Assert exact characters, styles, and OSC 8 links cell by cell starting at `(row, col)`."""
    x = col
    for ch in text:
        cell = grid.cells[row][x]
        assert cell.char == ch, (
            f"row {row} col {x}: expected {ch!r}, got {cell.char!r} (row={grid.plain_rows()[row]!r})"
        )
        if style is not None:
            assert cell.style == style, f"row {row} col {x} ({ch!r}): expected style {style}, got {cell.style}"
        if link is not None:
            assert cell.link == link, f"row {row} col {x} ({ch!r}): expected link {link!r}, got {cell.link!r}"
        x += cell.width


def _assert_header_home(grid: Grid, *, age: str, action: str, wide: bool) -> None:
    _assert_span(grid, 1, 2, "Greenlight", style=tokens.style_for("accent_strong"))
    if age:
        age_col = 2 + len("Greenlight") + (tokens.AGE_GAP_WIDE if wide else tokens.AGE_GAP_NARROW)
        _assert_span(grid, 1, age_col, age, style=tokens.style_for("muted"))
    act_col = grid.cols - tokens.INSET_X - len(action)
    _assert_span(grid, 1, act_col, action, style=tokens.style_for("accent_strong"))
    _assert_span(grid, 2, 0, "─" * grid.cols, style=tokens.style_for("muted"))
    assert "Settings" not in grid.plain_rows()[1]


def _assert_header_detail(grid: Grid, repo_num: str) -> None:
    _assert_span(grid, 1, 2, "Back", style=tokens.style_for("accent_strong"))
    _assert_span(grid, 1, 16, repo_num, style=tokens.style_for("strong"))
    _assert_span(grid, 2, 0, "─" * grid.cols, style=tokens.style_for("muted"))


def _assert_open_button(grid: Grid, top_row: int, left_col: int, url: str) -> None:
    accent = tokens.style_for("accent")
    fill = tokens.style_for("primary_button")
    _assert_span(grid, top_row, left_col, "▄" * 24, style=accent, link=url)
    for c in range(left_col, left_col + 24):
        assert grid.cells[top_row + 1][c].style == fill
        assert grid.cells[top_row + 1][c].link == url
    assert "Open on GitHub" in "".join(grid.cells[top_row + 1][c].char for c in range(left_col, left_col + 24))
    _assert_span(grid, top_row + 2, left_col, "▀" * 24, style=accent, link=url)


def test_screen_home_48x40():
    grid, _ = render_state("HOME")
    assert (grid.cols, grid.rows) == (48, 40)
    _assert_header_home(grid, age="2 min ago", action="Refresh", wide=False)
    assert_narrow_targets_valid(grid.targets)

    # Row 4: group heading `avery · 5` + dim rule.
    _assert_span(grid, 4, 2, "avery · 5", style=tokens.style_for("accent_strong"))
    _assert_span(grid, 4, 12, "─" * 34, style=tokens.style_for("muted"))

    # Row 5-6: PR #284 failed, truncated title, 3 RGB labels + `+1`, no selection bar yet in narrow.
    _assert_span(grid, 5, 0, "  ", style=tokens.DEFAULT_STYLE)
    _assert_span(grid, 5, 2, "✗", style=tokens.style_for("danger_strong"))
    _assert_span(grid, 5, 4, "#284", style=tokens.style_for("strong"))
    _assert_span(grid, 5, 9, "Restore the cursor after a split pan…", style=tokens.style_for("fg"))

    _assert_span(grid, 6, 4, "reed", style=tokens.style_for("muted"))
    _assert_span(grid, 6, 10, "CI 6/9", style=tokens.style_for("danger_strong"))
    _assert_span(grid, 6, 18, "2 min", style=tokens.style_for("muted"))
    _assert_span(grid, 6, 25, " fix ", style=tokens.label_style("ffd0c9"))
    _assert_span(grid, 6, 31, " ui ", style=tokens.label_style("50389b"))
    _assert_span(grid, 6, 36, " tests ", style=tokens.label_style("b8e4ff"))
    _assert_span(grid, 6, 44, "+1", style=tokens.style_for("muted"))

    # Wide character `雪` on PR #76 row 11 takes 2 cells cleanly.
    _assert_span(grid, 11, 2, "●", style=tokens.style_for("warning_strong"))
    _assert_span(grid, 11, 4, "#76", style=tokens.style_for("strong"))
    assert grid.cells[11][14].char == "雪"
    assert grid.cells[11][14].width == 2
    assert grid.cells[11][15].width == 0
    _assert_span(grid, 12, 12, "Draft", style=tokens.style_for("draft"))

    # PR #69 (`none` status -> `No checks`) and PR #909 (`unavailable` -> `CI ?`).
    _assert_span(grid, 17, 2, "·", style=tokens.style_for("muted_strong"))
    _assert_span(grid, 18, 12, "No checks", style=tokens.style_for("muted_strong"))
    _assert_span(grid, 20, 2, "acme · 6", style=tokens.style_for("accent_strong"))
    _assert_span(grid, 21, 2, "\u2013", style=tokens.style_for("muted_strong"))
    _assert_span(grid, 24, 2, "?", style=tokens.style_for("muted_strong"))
    _assert_span(grid, 25, 18, "CI ?", style=tokens.style_for("muted_strong"))


def test_screen_home_loading_48x40():
    grid, _ = render_state("HOME-LOADING")
    _assert_header_home(grid, age="", action="Refreshing…", wide=False)
    _assert_span(grid, 4, 2, "Loading…", style=tokens.style_for("muted"))
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_empty_48x40():
    grid, _ = render_state("HOME-EMPTY")
    _assert_header_home(grid, age="2 min ago", action="Refresh", wide=False)
    _assert_span(grid, 4, 2, "No open pull request.", style=tokens.style_for("muted"))
    assert_narrow_targets_valid(grid.targets)


def test_screen_home_offline_48x40():
    grid, frame = render_state("HOME-OFFLINE")
    _assert_header_home(grid, age="18 min ago", action="Refresh", wide=False)
    _assert_span(grid, 4, 2, "Could not reach GitHub.", style=tokens.style_for("danger"))
    assert grid.plain_rows()[5].strip() == ""
    _assert_span(grid, 6, 2, "avery · 5", style=tokens.style_for("accent_strong"))
    _assert_span(grid, 7, 2, "✗", style=tokens.style_for("danger_strong"))
    assert_narrow_targets_valid(grid.targets, regions=frame.regions)


def test_screen_home_config_48x40():
    grid, _ = render_state("HOME-CONFIG")
    _assert_header_home(grid, age="", action="Refresh", wide=False)
    _assert_span(grid, 4, 2, "config.json: exclude is not valid.", style=tokens.style_for("warning"))
    assert grid.plain_rows()[5].strip() == ""
    _assert_span(grid, 6, 2, "Pull requests are not read. Fix config.json,", style=tokens.style_for("muted"))
    _assert_span(grid, 7, 2, "then open Greenlight again.", style=tokens.style_for("muted"))
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_48x40():
    grid, _ = render_state("DETAIL")
    _assert_header_detail(grid, "reed #284")
    _assert_span(grid, 4, 2, "Restore the cursor after a split pane closes", style=tokens.style_for("strong"))
    _assert_span(grid, 5, 2, "Open", style=tokens.style_for("success_strong"))
    _assert_span(grid, 5, 6, " · avery · 2 min", style=tokens.style_for("muted"))
    _assert_span(grid, 6, 2, "fix/split-cursor → main", style=tokens.style_for("branch"))
    _assert_span(grid, 6, 27, "+86", style=tokens.style_for("added_strong"))
    _assert_span(grid, 6, 31, "\u221221", style=tokens.style_for("removed"))

    # Labels row 7.
    _assert_span(grid, 7, 2, " fix ", style=tokens.label_style("ffd0c9"))
    _assert_span(grid, 7, 8, " ui ", style=tokens.label_style("50389b"))
    _assert_span(grid, 7, 13, " tests ", style=tokens.label_style("b8e4ff"))
    _assert_span(grid, 7, 21, " docs ", style=tokens.label_style("21594b"))

    # Checks section rows 9..13 (row 8 blank, row 14 blank).
    _assert_span(grid, 9, 2, "✗ Checks failed", style=tokens.style_for("danger_strong"))
    _assert_span(grid, 10, 2, "▅" * 29, style=tokens.style_for("success"))
    _assert_span(grid, 10, 31, "▅" * 5, style=tokens.style_for("danger"))
    _assert_span(grid, 10, 36, "▅" * 5, style=tokens.style_for("warning"))
    _assert_span(grid, 10, 41, "▁" * 5, style=tokens.style_for("muted"))
    _assert_span(grid, 11, 2, "6 passed · 1 failed · 1 pending · 1 skipped", style=tokens.style_for("fg"))
    _assert_span(grid, 12, 2, "✗", style=tokens.style_for("danger_strong"))
    _assert_span(grid, 12, 4, "test / split panes", style=tokens.style_for("fg"))
    _assert_span(grid, 13, 2, "●", style=tokens.style_for("warning_strong"))
    _assert_span(grid, 13, 4, "build / macOS", style=tokens.style_for("fg"))

    # Open on GitHub button rows 15..17 with OSC 8 link on every cell.
    _assert_open_button(grid, 15, 2, "https://github.com/avery/reed/pull/284")

    # Markdown description styling.
    _assert_span(grid, 19, 2, "What changed", style=tokens.style_for("accent_strong"))
    _assert_span(grid, 22, 26, "surviving", style=tokens.style_for("italic"))
    _assert_span(grid, 23, 12, "last cursor position", style=tokens.style_for("strong"))
    _assert_span(grid, 28, 9, ":split", style=tokens.style_for("code"))
    _assert_span(grid, 31, 2, "│ Also try a file with folded lines.", style=tokens.style_for("muted"))
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_green_48x40():
    grid, _ = render_state("DETAIL-GREEN")
    _assert_header_detail(grid, "reed #281")
    _assert_span(grid, 4, 2, "Keep search history across tabs", style=tokens.style_for("strong"))
    _assert_span(grid, 9, 2, "✓ Checks green", style=tokens.style_for("success_strong"))
    _assert_span(grid, 10, 2, "▅" * 44, style=tokens.style_for("success"))
    _assert_span(grid, 11, 2, "8 passed", style=tokens.style_for("fg"))
    _assert_open_button(grid, 13, 2, "https://github.com/avery/reed/pull/281")
    _assert_span(grid, 22, 2, "─" * 44, style=tokens.style_for("muted"))
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_unavailable_48x40():
    grid, _ = render_state("DETAIL-UNAVAILABLE")
    _assert_header_detail(grid, "twill #909")
    _assert_span(grid, 5, 2, "Draft", style=tokens.style_for("draft_strong"))
    _assert_span(grid, 9, 2, "? Checks unavailable", style=tokens.style_for("muted_strong"))
    # No bar and no count between `? Checks unavailable` and the button.
    assert grid.plain_rows()[10].strip() == ""
    _assert_open_button(grid, 11, 2, "https://github.com/acme/twill/pull/909")
    _assert_span(grid, 15, 2, "No description.", style=tokens.style_for("fg"))
    assert_narrow_targets_valid(grid.targets)


def test_screen_detail_gone_48x40():
    grid, _ = render_state("DETAIL-GONE")
    _assert_header_detail(grid, "reed #284")
    _assert_span(grid, 4, 2, "No longer in the list: merged, closed or", style=tokens.style_for("warning"))
    _assert_span(grid, 5, 2, "filtered out.", style=tokens.style_for("warning"))
    assert grid.plain_rows()[6].strip() == ""
    _assert_span(grid, 7, 2, "Restore the cursor after a split pane closes", style=tokens.style_for("strong"))
    assert_narrow_targets_valid(grid.targets)


def test_screen_wide_home_120x40():
    grid, _ = render_state("WIDE-HOME")
    assert (grid.cols, grid.rows) == (120, 40)
    _assert_header_home(grid, age="updated 2 min ago", action="Refresh", wide=True)

    # Active list focus: `▌` on first PR rows 5..6, dim `│` divider at col 59 across body rows.
    _assert_span(grid, 5, 0, "▌", style=tokens.style_for("accent"))
    _assert_span(grid, 6, 0, "▌", style=tokens.style_for("accent"))
    for r in range(4, 40):
        _assert_span(grid, r, 59, "│", style=tokens.style_for("muted"))

    # Full title + all 4 labels fit in 60-col left column.
    _assert_span(grid, 5, 9, "Restore the cursor after a split pane closes", style=tokens.style_for("fg"))
    _assert_span(grid, 6, 44, " docs ", style=tokens.label_style("21594b"))

    # Right column starts with `reed #284` heading at col 62, bar width 56 = 37+6+6+7.
    _assert_span(grid, 4, 62, "reed #284", style=tokens.style_for("accent_strong"))
    _assert_span(grid, 5, 62, "Restore the cursor after a split pane closes", style=tokens.style_for("strong"))
    _assert_span(grid, 11, 62, "▅" * 37, style=tokens.style_for("success"))
    _assert_span(grid, 11, 99, "▅" * 6, style=tokens.style_for("danger"))
    _assert_span(grid, 11, 105, "▅" * 6, style=tokens.style_for("warning"))
    _assert_span(grid, 11, 111, "▁" * 7, style=tokens.style_for("muted"))
    _assert_open_button(grid, 16, 62, "https://github.com/avery/reed/pull/284")


def test_screen_wide_detail_120x40():
    grid, _ = render_state("WIDE-DETAIL")
    # Inactive `│` on selected PR in left column; active `┃` accent divider at col 59.
    _assert_span(grid, 5, 0, "│", style=tokens.style_for("muted"))
    _assert_span(grid, 6, 0, "│", style=tokens.style_for("muted"))
    for r in range(4, 40):
        _assert_span(grid, r, 59, "┃", style=tokens.style_for("accent"))
    # Right column scrolled down 4 rows, revealing the bottom of the description including the OSC 8 link.
    right_text = "\n".join(row[60:] for row in grid.plain_rows()[4:])
    assert "cursor guide" in right_text
    link_targets = [t for t in grid.targets if t.kind == "inline_link"]
    assert len(link_targets) == 1
    lt = link_targets[0]
    assert lt.link == "https://example.com/cursor-guide"
    _assert_span(
        grid, lt.row, lt.col, "cursor guide", style=tokens.style_for("link"), link="https://example.com/cursor-guide"
    )


def test_screen_wide_no_browser_120x40():
    grid, _ = render_state("WIDE-NO-BROWSER")
    # Divider stops above footer row 39.
    for r in range(4, 39):
        _assert_span(grid, r, 59, "│", style=tokens.style_for("muted"))
    _assert_span(grid, 39, 2, "No browser on this host. Ctrl+click the button.", style=tokens.style_for("warning"))


def test_screen_30_prs_scrolled_to_end():
    grid_n, frame_n = render_state("LIST-30-END", cols=48, rows=40)
    assert_narrow_targets_valid(grid_n.targets, regions=frame_n.regions)
    # Last PR (#271) is selected with active bar, followed by the 30-of-35 cap message.
    _assert_span(grid_n, 36, 0, "▌", style=tokens.style_for("accent"))
    _assert_span(grid_n, 36, 4, "#271", style=tokens.style_for("strong"))
    _assert_span(grid_n, 39, 2, "Showing the 30 most recently updated of 35.", style=tokens.style_for("muted"))

    grid_w, _ = render_state("LIST-30-END", cols=120, rows=40)
    assert "Showing the 30 most recently updated of 35." in grid_w.plain_rows()[39][:60]


def test_screen_detail_compact_36_and_47_cols():
    for state_name, expected_cols in (("DETAIL-COMPACT-36", 36), ("DETAIL-COMPACT-47", 47)):
        grid, _ = render_state(state_name)
        assert grid.cols == expected_cols
        assert_narrow_targets_valid(grid.targets)
        rows = grid.plain_rows()
        joined = "\n".join(rows)
        # All 6 labels plus +2 overflow, both diff numbers, status, and button are present with zero overlap.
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
        # At 47 cols (43 usable), the full 39-char author fits untruncated.
        if expected_cols == 47:
            assert "a" * 39 in joined
        else:
            # At 36 cols (32 usable), 39-char author is cleanly truncated on its own line without overlapping Open/age.
            assert "a" * 31 + "…" in joined
            assert "Open" in rows[6]
            assert "2 min" in rows[8]


def test_kit_rules_p2_screens():
    # Rule 1: narrow tap targets valid on every narrow P2 screen (36, 47, 48 cols).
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
        # Rule 4: whole-cell geometry on all targets and regions.
        for t in grid.targets:
            assert_whole_cell_values({"row": t.row, "col": t.col, "rows": t.rows, "cols": t.cols})
        for r in frame.regions:
            assert_whole_cell_values({"row": r.row, "col": r.col, "rows": r.rows, "cols": r.cols})

    # Rule 2 & 3: non-label screen (`HOME-OFFLINE` error + empty/loading) uses theme 16 colors only;
    # under NO_COLOR, labels emit NO RGB/color codes and draw in reverse instead.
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
    # Scroll so PR B (row 4) is at top of viewport.
    state.scroll_to(4, region)
    g1 = Grid(48, 6)
    Viewport(children=children1, scroll=state).draw(g1, 0, 0, 6, 48)
    assert "#2 PR B" in g1.plain_rows()[0]

    # Insert PR NEW above PR A: PR B stays pinned at row 0 of the viewport!
    children2 = [Heading("a · 5", scroll_key="heading:a"), pr_new, pr_a, pr_b, pr_c, pr_d]
    g2 = Grid(48, 6)
    Viewport(children=children2, scroll=state).draw(g2, 0, 0, 6, 48)
    assert "#2 PR B" in g2.plain_rows()[0]

    # Reorder so PR B moves down further: PR B still stays at row 0!
    children3 = [Heading("a · 5", scroll_key="heading:a"), pr_new, pr_a, pr_c, pr_b, pr_d]
    g3 = Grid(48, 6)
    Viewport(children=children3, scroll=state).draw(g3, 0, 0, 6, 48)
    assert "#2 PR B" in g3.plain_rows()[0]

    # Keep build_state_app import exercised directly.
    app, cols, rows = build_state_app("HOME")
    assert (cols, rows) == (48, 40) and len(app._ordered_prs) == 11
