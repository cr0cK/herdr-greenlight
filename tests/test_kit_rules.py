"""Twin code tests for every design rule in docs/specs/mockups/kit.js."""

from __future__ import annotations

import re
from collections.abc import Sequence

import pytest
from greenlight.ui import (
    Button,
    Columns,
    Grid,
    Header,
    Heading,
    HitTarget,
    Message,
    Page,
    QuotaGauge,
    Viewport,
    ViewportRegion,
    tokens,
)

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b\]8;;[^\x1b]*\x1b\\")
SGR_SEQ_RE = re.compile(r"\x1b\[([0-9;]*)m")
ALLOWED_THEME_SGR = frozenset({0, 1, 2, 3, 4, 7, 31, 32, 33, 34, 35, 36, 39, 49})


def _is_viewport_edge_clipped(target: HitTarget, regions: Sequence[ViewportRegion]) -> bool:
    for region in regions:
        if region.max_scroll <= 0:
            continue
        if not (region.col <= target.col < region.col + region.cols):
            continue
        if target.row == region.row or target.row + target.rows == region.row + region.rows:
            return True
    return False


def assert_narrow_targets_valid(
    targets: Sequence[HitTarget],
    *,
    settings_page: bool = False,
    regions: Sequence[ViewportRegion] = (),
) -> None:
    """Enforce kit rule 1: narrow controls are at least 3x6 cells (2x6 on settings page).

    Reusable by MON-P2, MON-P3, and MON-P4 tests on every narrow screen.
    """
    min_rows = tokens.MIN_SETTINGS_TAP_ROWS if settings_page else tokens.MIN_TAP_ROWS
    min_cols = tokens.MIN_TAP_COLS
    for target in targets:
        if target.kind == "inline_link":
            continue
        assert target.cols >= min_cols, f"Target {target.id!r} too narrow: {target.cols} < {min_cols}"
        if _is_viewport_edge_clipped(target, regions):
            assert target.rows >= 1
            continue
        assert target.rows >= min_rows, f"Target {target.id!r} too short: {target.rows} < {min_rows}"


def assert_visible_text_present(component_rows: Sequence[str], label: str) -> None:
    """Enforce kit rule 2: color never conveys meaning alone without a sign or word."""
    visible = "".join(ANSI_ESCAPE_RE.sub("", line).strip() for line in component_rows)
    assert visible, f"{label} has no visible text or sign"


def assert_only_theme_role_colors(ansi_bytes: bytes) -> None:
    """Enforce kit rule 3: non-label output uses only normal 16-color theme roles."""
    text = ansi_bytes.decode("utf-8")
    for match in SGR_SEQ_RE.finditer(text):
        raw_codes = [int(part) for part in match.group(1).split(";") if part]
        i = 0
        while i < len(raw_codes):
            code = raw_codes[i]
            assert code not in (38, 48), f"Custom RGB/256 color sequence found: {match.group(0)!r}"
            assert code in ALLOWED_THEME_SGR, f"Disallowed/bright SGR code {code} in {match.group(0)!r}"
            i += 1


def assert_whole_cell_values(values: dict[str, object]) -> None:
    """Enforce kit rule 4: every size and position is a whole number of cells."""
    for name, value in values.items():
        assert type(value) is int, f"{name} must be an int number of cells, got {value!r} ({type(value).__name__})"


# --- Rule 1: narrow tap target minimum dimensions ---


def test_rule1_narrow_targets_meet_minimum_size():
    for cols in (36, 48, 99):
        grid = Grid(cols, 40)
        page = Page(
            header=Header(actions=[Button("Refresh", action="refresh", variant="secondary")]),
            narrow=Viewport(
                children=[
                    Heading("Section"),
                    Message("Nothing to show yet."),
                    Button("Open on GitHub", action="open", variant="primary", url="https://github.com/a/b/pull/1"),
                ]
            ),
        )
        page.render(grid)
        assert len(grid.targets) == 2
        assert_narrow_targets_valid(grid.targets)

    # Sub-page header with Back button at compact 36-col width.
    detail_grid = Grid(36, 20)
    detail_page = Page(
        header=Header(
            repository="reed #284",
            back=Button("Back", action="back", variant="secondary"),
        ),
        body=Viewport(children=[Message("Detail")]),
    )
    detail_page.render(detail_grid)
    assert len(detail_grid.targets) == 1
    assert_narrow_targets_valid(detail_grid.targets)


def test_rule1_fails_on_undersized_narrow_target():
    too_short = [HitTarget("bad", row=0, col=0, rows=2, cols=6, action="x")]
    with pytest.raises(AssertionError, match="too short"):
        assert_narrow_targets_valid(too_short, settings_page=False)

    # 2x6 is valid on settings page, but 1x6 and 2x5 fail.
    assert_narrow_targets_valid(too_short, settings_page=True)
    with pytest.raises(AssertionError, match="too short"):
        assert_narrow_targets_valid([HitTarget("bad", row=0, col=0, rows=1, cols=6, action="x")], settings_page=True)
    with pytest.raises(AssertionError, match="too narrow"):
        assert_narrow_targets_valid([HitTarget("bad", row=0, col=0, rows=3, cols=5, action="x")], settings_page=False)
    with pytest.raises(AssertionError, match="too narrow"):
        assert_narrow_targets_valid([HitTarget("bad", row=0, col=0, rows=2, cols=5, action="x")], settings_page=True)

    # Inline description links may be as small as their text (MON §4).
    assert_narrow_targets_valid([HitTarget("url", row=5, col=2, rows=1, cols=4, action="open", kind="inline_link")])


# --- Rule 2: color never says something alone ---


def test_rule2_messages_and_controls_keep_text_without_color():
    for tone in ("muted", "warning", "danger"):
        expected = f"State: {tone}"
        grid = Grid(48, 20)
        page = Page(
            header=Header(actions=[Button("Refresh", action="refresh", variant="secondary")]),
            narrow=Viewport(children=[Heading("Status"), Message(expected, tone=tone)]),
        )
        page.render(grid)
        # Body starts at row 4 (3-row header + 1 blank gap); row 4 is Heading, row 5 is Message.
        message_rows = grid.plain_rows()[5:6]
        assert_visible_text_present(message_rows, f"Message({tone})")
        assert expected in message_rows[0]

        colored_plain = ANSI_ESCAPE_RE.sub("", grid.render_diff(None, no_color=False).decode("utf-8"))
        plain_no_color = ANSI_ESCAPE_RE.sub("", grid.render_diff(None, no_color=True).decode("utf-8"))
        assert expected in colored_plain
        assert expected in plain_no_color
        assert colored_plain == plain_no_color


def test_rule2_fails_on_blank_message():
    grid = Grid(48, 4)
    Message("   ", tone="danger").draw(grid, 0, 0, 48)
    with pytest.raises(AssertionError, match="no visible text"):
        assert_visible_text_present(grid.plain_rows(), "blank Message")


# --- Rule 3: only a label has a color of its own ---


def test_rule3_p1_components_use_only_theme_16_colors():
    grid = Grid(120, 40)
    page = Page(
        header=Header(age="updated 2 min ago", actions=[Button("Refresh", action="refresh", variant="secondary")]),
        wide=Columns(
            left=Viewport(
                children=[
                    Heading("owner · 1"),
                    Message("Muted info", tone="muted", gap="row"),
                    Message("Warning info", tone="warning", gap="row"),
                    Message("Error info", tone="danger"),
                ],
                region_id="list",
            ),
            right=Viewport(
                children=[Button("Open on GitHub", action="open", variant="primary", url="https://github.com/a/b")],
                region_id="detail",
            ),
            focus="detail",
        ),
        footer=Message("No browser opened on this host. The link was sent to your clipboard.", tone="warning"),
    )
    page.render(grid)
    assert_only_theme_role_colors(grid.render_diff(None, no_color=False))


@pytest.mark.parametrize("tone", ["normal", "warning", "full", "stale"])
def test_rule3_quota_gauges_use_only_theme_16_colors(tone):
    grid = Grid(48, 1)
    QuotaGauge("5 h", 42, 42, 0.5, "resets in 2 h", tone, False, "quota:x").draw(grid, 0, 0, 48)
    assert_only_theme_role_colors(grid.render_diff(None, no_color=False))


def test_rule3_fails_on_custom_rgb_or_bright_color():
    with pytest.raises(AssertionError, match="Custom RGB/256"):
        assert_only_theme_role_colors(b"\x1b[0;38;2;255;0;0mhi\x1b[0m")
    with pytest.raises(AssertionError, match="Disallowed/bright"):
        assert_only_theme_role_colors(b"\x1b[0;91mhi\x1b[0m")


# --- Rule 4: every size and position is a whole number of cells ---


def test_rule4_all_tokens_and_rendered_geometry_are_whole_cells():
    numeric_tokens = {
        name: getattr(tokens, name)
        for name in dir(tokens)
        if name.isupper() and isinstance(getattr(tokens, name), (int, float))
    }
    assert numeric_tokens
    assert_whole_cell_values(numeric_tokens)

    grid = Grid(120, 40)
    page = Page(
        header=Header(actions=[Button("Refresh", action="refresh", variant="secondary")]),
        wide=Columns(
            left=Viewport(children=[Message("Nothing to show yet.")], region_id="list"),
            right=Viewport(children=[], region_id="detail"),
        ),
    )
    info = page.render(grid)
    for target in grid.targets:
        assert_whole_cell_values({"row": target.row, "col": target.col, "rows": target.rows, "cols": target.cols})
    for region in info.regions:
        assert_whole_cell_values({"row": region.row, "col": region.col, "rows": region.rows, "cols": region.cols})


def test_rule4_fails_on_fractional_cell_value():
    with pytest.raises(AssertionError, match="must be an int"):
        assert_whole_cell_values({"width": 12.5})
