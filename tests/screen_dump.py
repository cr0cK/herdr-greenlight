#!/usr/bin/env python3
"""Render any MON screen state onto a Grid and print it as plain text.

Usage:
    uv run --locked python tests/screen_dump.py [STATE ...] [--cols N] [--rows N] [--links]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from greenlight.app import MonitorApp  # noqa: E402
from greenlight.config import Agent, Config, ConfigResult, validate_config_data  # noqa: E402
from greenlight.events import KeyEvent  # noqa: E402
from greenlight.gh import Repositories  # noqa: E402
from greenlight.loop import LoopContext  # noqa: E402
from greenlight.prs import CheckSummary, PrSnapshot, PullRequest, PullRequestLabel  # noqa: E402
from greenlight.quotas import SESSION, SLOTS, WEEK, Answer, Reading, Window  # noqa: E402
from greenlight.settings_page import SettingsPage  # noqa: E402
from greenlight.ui import FrameInfo, Grid, tokens  # noqa: E402

# Fixed reference clock for deterministic age rendering matching MON.html.
MOCK_NOW = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc).timestamp()

DETAIL_BODY_284 = """## What changed

Closing a split used to send the cursor to
the first line. Now the *surviving* pane
keeps its **last cursor position**.

## How to test

1. Open a file and jump to line 24.
2. Run `:split` and close the new pane.
3. Check that the cursor stays on line 24.

> Also try a file with folded lines.

## Coverage

- [x] Horizontal and vertical splits
- [x] Nested panes
- [ ] Restore after reopening a session

## Implementation notes

Save the active line before changing focus.
Clamp it to the new buffer length on restore.

- Preserve the column when possible.
  - Count wide characters as two cells.
  - Keep tabs aligned with the gutter.
- Skip panes that have already closed.

See the [cursor guide](https://example.com/cursor-guide) for more examples.
"""

DETAIL_BODY_281 = """## Search history

Reuse the last query when opening a tab.
Keep each workspace\u2019s history separate.

---

The history is lost when herdr stops.

| Tab | Kept | Notes |
|---|--:|---|
| Search | 50 | [Shared query](https://example.com/shared-query) |
| Files | 200 | One list for each workspace, oldest first |
"""


def _iso_ago(seconds: int) -> str:
    return datetime.fromtimestamp(MOCK_NOW - seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lbl(name: str) -> PullRequestLabel:
    return PullRequestLabel(name=name, swatch_hex=tokens.LABEL_SAMPLE_COLORS[name])


def sample_prs() -> tuple[PullRequest, ...]:
    """Fictional PR dataset matching docs/specs/mockups/MON.html."""
    return (
        PullRequest(
            owner="avery",
            repo="reed",
            number=284,
            title="Restore the cursor after a split pane closes",
            url="https://github.com/avery/reed/pull/284",
            is_draft=False,
            updated_at=_iso_ago(2 * 60),
            author="avery",
            head_ref="fix/split-cursor",
            base_ref="main",
            additions=86,
            deletions=21,
            labels=(_lbl("fix"), _lbl("ui"), _lbl("tests"), _lbl("docs")),
            total_labels=4,
            checks=CheckSummary(
                status="failed",
                total=9,
                passed=6,
                failed=1,
                pending=1,
                skipped=1,
                failed_names=("test / split panes",),
                pending_names=("build / macOS",),
            ),
            body=DETAIL_BODY_284,
        ),
        PullRequest(
            owner="avery",
            repo="reed",
            number=281,
            title="Keep search history across tabs",
            url="https://github.com/avery/reed/pull/281",
            is_draft=False,
            updated_at=_iso_ago(14 * 60),
            author="avery",
            head_ref="search/history",
            base_ref="main",
            additions=18,
            deletions=3,
            labels=(_lbl("ui"),),
            total_labels=1,
            checks=CheckSummary(status="passed", total=8, passed=8),
            body=DETAIL_BODY_281,
        ),
        PullRequest(
            owner="avery",
            repo="icebox",
            number=76,
            title="Align 雪 in the preview column",
            url="https://github.com/avery/icebox/pull/76",
            is_draft=True,
            updated_at=_iso_ago(38 * 60),
            author="avery",
            head_ref="preview/wide-glyph",
            base_ref="main",
            additions=12,
            deletions=4,
            labels=(_lbl("tests"),),
            total_labels=1,
            checks=CheckSummary(status="pending", total=5, passed=3, pending=2, pending_names=("ci / preview",)),
            body="",
        ),
        PullRequest(
            owner="avery",
            repo="reed",
            number=275,
            title="Rebuild the release archive",
            url="https://github.com/avery/reed/pull/275",
            is_draft=False,
            updated_at=_iso_ago(60 * 60),
            author="avery",
            head_ref="release/archive",
            base_ref="main",
            additions=9,
            deletions=2,
            labels=(_lbl("build"),),
            total_labels=1,
            checks=CheckSummary(status="cancelled", total=4, passed=1, cancelled=3),
            body="",
        ),
        PullRequest(
            owner="avery",
            repo="icebox",
            number=69,
            title="Document the key bindings",
            url="https://github.com/avery/icebox/pull/69",
            is_draft=False,
            updated_at=_iso_ago(3 * 3600),
            author="avery",
            head_ref="docs/keys",
            base_ref="main",
            additions=20,
            deletions=0,
            labels=(_lbl("docs"),),
            total_labels=1,
            checks=CheckSummary(status="none"),
            body="",
        ),
        PullRequest(
            owner="acme",
            repo="twill",
            number=912,
            title="Update the sample workspace",
            url="https://github.com/acme/twill/pull/912",
            is_draft=False,
            updated_at=_iso_ago(4 * 3600),
            author="avery",
            head_ref="chore/sample",
            base_ref="main",
            additions=4,
            deletions=4,
            labels=(_lbl("docs"),),
            total_labels=1,
            checks=CheckSummary(status="skipped", total=2, skipped=2),
            body="",
        ),
        PullRequest(
            owner="acme",
            repo="twill",
            number=909,
            title="Keep filters on refresh",
            url="https://github.com/acme/twill/pull/909",
            is_draft=True,
            updated_at=_iso_ago(6 * 3600),
            author="avery",
            head_ref="fix/filters",
            base_ref="main",
            additions=34,
            deletions=8,
            labels=(_lbl("ui"), _lbl("tests")),
            total_labels=2,
            checks=CheckSummary(status="unavailable"),
            body="",
        ),
        PullRequest(
            owner="acme",
            repo="sprig",
            number=128,
            title="Cache the file index",
            url="https://github.com/acme/sprig/pull/128",
            is_draft=False,
            updated_at=_iso_ago(8 * 3600),
            author="avery",
            head_ref="perf/index",
            base_ref="main",
            additions=51,
            deletions=11,
            labels=(_lbl("build"),),
            total_labels=1,
            checks=CheckSummary(status="pending", total=4, passed=2, pending=2),
            body="",
        ),
        PullRequest(
            owner="acme",
            repo="twill",
            number=903,
            title="Retry interrupted uploads",
            url="https://github.com/acme/twill/pull/903",
            is_draft=False,
            updated_at=_iso_ago(24 * 3600),
            author="avery",
            head_ref="fix/uploads",
            base_ref="main",
            additions=27,
            deletions=5,
            labels=(_lbl("fix"),),
            total_labels=1,
            checks=CheckSummary(status="failed", total=5, passed=4, failed=1, failed_names=("upload / retry",)),
            body="",
        ),
        PullRequest(
            owner="acme",
            repo="sprig",
            number=121,
            title="Describe the import format",
            url="https://github.com/acme/sprig/pull/121",
            is_draft=False,
            updated_at=_iso_ago(2 * 24 * 3600),
            author="avery",
            head_ref="docs/import",
            base_ref="main",
            additions=15,
            deletions=1,
            labels=(_lbl("docs"),),
            total_labels=1,
            checks=CheckSummary(status="none"),
            body="",
        ),
        PullRequest(
            owner="acme",
            repo="sprig",
            number=118,
            title="Sort folders by name",
            url="https://github.com/acme/sprig/pull/118",
            is_draft=False,
            updated_at=_iso_ago(3 * 24 * 3600),
            author="avery",
            head_ref="ui/sort",
            base_ref="main",
            additions=11,
            deletions=3,
            labels=(_lbl("ui"),),
            total_labels=1,
            checks=CheckSummary(status="passed", total=4, passed=4),
            body="",
        ),
    )


def sample_snapshot(*, fetched_ago_s: int = 2 * 60) -> PrSnapshot:
    prs = sample_prs()
    return PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW - fetched_ago_s,
        total_count=len(prs),
        prs=prs,
    )


def compact_detail_pr() -> PullRequest:
    """PR with 39-char author, 6 labels, and long branches for 36/47-col tests."""
    return PullRequest(
        owner="avery",
        repo="reed",
        number=284,
        title="Restore the cursor after a split pane closes",
        url="https://github.com/avery/reed/pull/284",
        is_draft=False,
        updated_at=_iso_ago(2 * 60),
        author="a" * 39,
        head_ref="feature/very-long-branch-name-for-cursor-restore",
        base_ref="release/v2026-mainline-integration",
        additions=1234,
        deletions=567,
        labels=(
            _lbl("fix"),
            _lbl("ui"),
            _lbl("tests"),
            _lbl("docs"),
            _lbl("build"),
            PullRequestLabel("security", "d93f0b"),
        ),
        total_labels=8,
        checks=CheckSummary(
            status="failed",
            total=9,
            passed=6,
            failed=1,
            pending=1,
            skipped=1,
            failed_names=("test / split panes",),
            pending_names=("build / macOS",),
        ),
        body=DETAIL_BODY_284,
    )


def thirty_prs_snapshot() -> PrSnapshot:
    prs = tuple(
        PullRequest(
            owner="avery" if i < 15 else "acme",
            repo="reed" if i < 15 else "twill",
            number=300 - i,
            title=f"Pull request number {i + 1:02d}",
            url=f"https://github.com/{'avery/reed' if i < 15 else 'acme/twill'}/pull/{300 - i}",
            is_draft=(i % 7 == 0),
            updated_at=_iso_ago((i + 1) * 60),
            author="avery",
            head_ref=f"feat/pr-{i + 1:02d}",
            base_ref="main",
            additions=10 + i,
            deletions=2,
            labels=(_lbl("ui"),),
            total_labels=1,
            checks=CheckSummary(status="passed", total=4, passed=4),
            body="Body text.",
        )
        for i in range(30)
    )
    return PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW - 120,
        total_count=35,
        prs=prs,
    )


class _DummyTerm:
    no_color = False

    def wake(self) -> None:
        pass


def _make_ctx(cols: int, rows: int) -> LoopContext:
    return LoopContext(_DummyTerm(), cols, rows)  # type: ignore[arg-type]


def _render_app(app: MonitorApp, cols: int, rows: int) -> tuple[Grid, FrameInfo]:
    ctx = _make_ctx(cols, rows)
    grid = Grid(cols, rows)
    frame = app.view(ctx).render(grid)
    ctx.frame = frame
    return grid, frame


STATE_DEFAULTS: dict[str, tuple[int, int]] = {
    "SETTINGS": (48, 40),
    "WIDE-SETTINGS": (120, 40),
    "SETTINGS-ERROR": (48, 40),
    "HOME": (48, 40),
    "HOME-SCROLLED": (48, 40),
    "HOME-QUOTA-PROBLEMS": (48, 40),
    "WIDE-EIGHT": (100, 10),
    "WIDE-EIGHT-EMPTY": (100, 10),
    "HOME-LOADING": (48, 40),
    "HOME-EMPTY": (48, 40),
    "HOME-OFFLINE": (48, 40),
    "HOME-CONFIG": (48, 40),
    "DETAIL": (48, 40),
    "DETAIL-GREEN": (48, 40),
    "DETAIL-UNAVAILABLE": (48, 40),
    "DETAIL-GONE": (48, 40),
    "WIDE-HOME": (120, 40),
    "WIDE-DETAIL": (120, 40),
    "WIDE-NO-BROWSER": (120, 40),
    "LIST-30-END": (48, 40),
    "DETAIL-COMPACT-36": (36, 40),
    "DETAIL-COMPACT-47": (47, 40),
}


def build_state_app(name: str) -> tuple[MonitorApp, int, int]:
    key = name.upper()
    if key in ("SETTINGS", "WIDE-SETTINGS", "SETTINGS-ERROR"):
        error = key == "SETTINGS-ERROR"
        result = validate_config_data(
            {
                "hide_agents": ["agy"],
                "order": ["avery", "acme"],
                "exclude": [] if error else ["avery/icebox", "orbit"],
                "threshold": 40 if error else 80,
            }
        )
        snapshot = sample_snapshot()
        kept = tuple(pr for pr in snapshot.prs if pr.repo != "icebox")
        app = MonitorApp(
            env={},
            config_result=result,
            now_fn=lambda: MOCK_NOW,
            initial_snapshot=replace(snapshot, prs=kept, total_count=len(kept)),
            auto_fetch=False,
        )
        page = app.settings = SettingsPage("fixture", version="v0.1.0")
        page.repositories = (
            Repositories(error="Could not reach GitHub.")
            if error
            else Repositories(("avery/reed", "acme/twill", "acme/sprig", "orbit/flight"), "avery")
        )
        page.update(result, ("claude", "codex", "agy"))
        if key == "WIDE-SETTINGS":
            page.selected, page.keyboard = "account:acme", True
        return app, *STATE_DEFAULTS[key]
    base = {
        "HOME-SCROLLED": "HOME",
        "HOME-QUOTA-PROBLEMS": "HOME",
        "WIDE-EIGHT": "HOME",
        "WIDE-EIGHT-EMPTY": "HOME-EMPTY",
    }.get(key, key)
    app, cols, rows = _base_app(base)
    if not key.startswith(("HOME", "WIDE")):
        return app, cols, rows
    cols, rows = STATE_DEFAULTS[key]
    agents = [Agent(k, k) for k in ("claude", "codex", "agy")]
    if key.startswith("WIDE-EIGHT"):
        agents.extend(Agent("claude", f"work-{i}") for i in range(1, 6))
    app.quotas.agents = dict.fromkeys(agents)
    if key != "HOME-LOADING":
        for agent in agents:
            short, weekly, minutes, day, hour, minute = {
                "claude": (42, 70, 120, 28, 7, 0),
                "codex": (86, 53, 115, 28, 9, 0),
                "agy": (18, 100, 77, 27, 18, 42),
            }[agent.type]
            first, second = SLOTS[agent.type]
            session = Window(first, short, SESSION, int(MOCK_NOW + minutes * 60))
            week = Window(second, weekly, WEEK, int(datetime(2026, 12, day, hour, minute).timestamp()))
            reading = Reading(MOCK_NOW, Answer("ok", windows=(session, week)), MOCK_NOW)
            if key == "HOME-QUOTA-PROBLEMS":
                if agent.type == "claude":
                    reading = Reading(MOCK_NOW, Answer("failed", "timed out", (week,)), MOCK_NOW - 7200)
                elif agent.type == "codex":
                    reading = Reading(MOCK_NOW, Answer("unavailable", "Not signed in. Run codex login."))
                else:
                    expired = Window(first, short, SESSION, int(MOCK_NOW))
                    reading = Reading(MOCK_NOW, Answer("ok", windows=(expired, week)), MOCK_NOW)
            app.quotas.readings[agent] = reading
    if key in ("HOME-SCROLLED", "WIDE-DETAIL"):
        ctx = _make_ctx(cols, rows)
        ctx.frame = app.view(ctx).measure_frame(cols, rows)
        if key == "HOME-SCROLLED":
            app._list_scroll.to_end(ctx.frame.region("main"))
        else:
            app._detail_scroll.scroll_to(10, ctx.frame.region("detail"))
    return app, cols, rows


def _base_app(name: str) -> tuple[MonitorApp, int, int]:
    """Build a MonitorApp configured for the named MON screen state."""
    key = name.upper()
    if key not in STATE_DEFAULTS:
        raise ValueError(f"Unknown state {name!r}; choose from {', '.join(STATE_DEFAULTS)}")
    cols, rows = STATE_DEFAULTS[key]
    env: dict[str, str] = {}
    now_fn = lambda: MOCK_NOW  # noqa: E731

    if key == "HOME":
        app = MonitorApp(env=env, now_fn=now_fn, initial_snapshot=sample_snapshot(), auto_fetch=False)
        return app, cols, rows

    if key == "HOME-LOADING":
        app = MonitorApp(env=env, now_fn=now_fn, refreshing=True, auto_fetch=False)
        return app, cols, rows

    if key == "HOME-EMPTY":
        empty = PrSnapshot(
            viewer_login="avery",
            author="@me",
            exclude=(),
            fetched_at=MOCK_NOW - 120,
            total_count=0,
            prs=(),
        )
        app = MonitorApp(env=env, now_fn=now_fn, initial_snapshot=empty, auto_fetch=False)
        return app, cols, rows

    if key == "HOME-OFFLINE":
        app = MonitorApp(
            env=env,
            now_fn=now_fn,
            initial_snapshot=sample_snapshot(fetched_ago_s=18 * 60),
            initial_error="Could not reach GitHub.",
            auto_fetch=False,
        )
        app._pr_error = "Could not reach GitHub."
        return app, cols, rows

    if key == "HOME-CONFIG":
        bad_cfg = ConfigResult(
            config=Config(),
            error="config.json: exclude is not valid.",
            blocks_prs=True,
            invalid_keys=frozenset({"exclude"}),
        )
        app = MonitorApp(env=env, now_fn=now_fn, config_result=bad_cfg, auto_fetch=False)
        return app, cols, rows

    if key in ("DETAIL", "DETAIL-GREEN", "DETAIL-UNAVAILABLE", "DETAIL-GONE"):
        snap = sample_snapshot()
        app = MonitorApp(env=env, now_fn=now_fn, initial_snapshot=snap, auto_fetch=False)
        pr_map = {
            "DETAIL": "avery/reed#284",
            "DETAIL-GREEN": "avery/reed#281",
            "DETAIL-UNAVAILABLE": "acme/twill#909",
            "DETAIL-GONE": "avery/reed#284",
        }
        pr = app._pr_by_id[pr_map[key]]
        app._selected_id = pr.id
        app._narrow_page = "detail"
        app._detail_pr = pr
        app._detail_gone = key == "DETAIL-GONE"
        return app, cols, rows

    if key == "WIDE-HOME":
        app = MonitorApp(env=env, now_fn=now_fn, initial_snapshot=sample_snapshot(), auto_fetch=False)
        return app, cols, rows

    if key == "WIDE-DETAIL":
        app = MonitorApp(env=env, now_fn=now_fn, initial_snapshot=sample_snapshot(), auto_fetch=False)
        ctx = _make_ctx(cols, rows)
        grid = Grid(cols, rows)
        ctx.frame = app.view(ctx).render(grid)
        app.on_event(KeyEvent("enter"), ctx)
        return app, cols, rows

    if key == "WIDE-NO-BROWSER":
        app = MonitorApp(
            env=env,
            now_fn=now_fn,
            initial_snapshot=sample_snapshot(),
            footer_message="No browser opened on this host. The link was sent to your clipboard.",
            auto_fetch=False,
        )
        return app, cols, rows

    if key == "LIST-30-END":
        app = MonitorApp(env=env, now_fn=now_fn, initial_snapshot=thirty_prs_snapshot(), auto_fetch=False)
        ctx = _make_ctx(cols, rows)
        ctx.frame = app.view(ctx).render(Grid(cols, rows))
        app.on_event(KeyEvent("end"), ctx)
        return app, cols, rows

    if key in ("DETAIL-COMPACT-36", "DETAIL-COMPACT-47"):
        pr = compact_detail_pr()
        snap = PrSnapshot(
            viewer_login="avery",
            author="@me",
            exclude=(),
            fetched_at=MOCK_NOW - 120,
            total_count=1,
            prs=(pr,),
        )
        app = MonitorApp(env=env, now_fn=now_fn, initial_snapshot=snap, auto_fetch=False)
        app._narrow_page = "detail"
        app._detail_pr = pr
        return app, cols, rows

    raise AssertionError(key)


def render_state(name: str, *, cols: int | None = None, rows: int | None = None) -> tuple[Grid, FrameInfo]:
    """Render the named state onto a Grid of `(cols, rows)` and return `(grid, frame)`."""
    app, default_cols, default_rows = build_state_app(name)
    return _render_app(app, default_cols if cols is None else cols, default_rows if rows is None else rows)


def format_grid(grid: Grid, *, title: str = "", show_links: bool = False) -> str:
    """Format a Grid as a bordered plain-text block for inspection."""
    top = f"+{'-' * grid.cols}+"
    lines: list[str] = []
    if title:
        lines.append(f"=== {title} ({grid.cols}x{grid.rows}) ===")
    lines.append(top)
    for row in grid.plain_rows():
        lines.append(f"|{row}|")
    lines.append(top)
    if show_links:
        links = sorted({(t.row, t.col, t.rows, t.cols, t.action, t.link) for t in grid.targets})
        lines.append(f"Targets ({len(links)}):")
        for item in links:
            lines.append(f"  row={item[0]} col={item[1]} {item[2]}x{item[3]} action={item[4]} link={item[5]!r}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print rendered MON screen states as text.")
    parser.add_argument("states", nargs="*", help=f"State names ({', '.join(STATE_DEFAULTS)}); empty prints all.")
    parser.add_argument("--cols", type=int, default=None, help="Override terminal columns")
    parser.add_argument("--rows", type=int, default=None, help="Override terminal rows")
    parser.add_argument("--links", action="store_true", help="Also list hit targets and links")
    args = parser.parse_args(argv)

    names = args.states or list(STATE_DEFAULTS)
    for idx, name in enumerate(names):
        if idx > 0:
            print()
        grid, _ = render_state(name, cols=args.cols, rows=args.rows)
        print(format_grid(grid, title=name.upper(), show_links=args.links))
    return 0


if __name__ == "__main__":
    sys.exit(main())
