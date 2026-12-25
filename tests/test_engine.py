"""Unit tests for text widths, grid diffing, OSC 8, NO_COLOR, input parsing, and loop services."""

from __future__ import annotations

import os
import re
import threading

from greenlight.events import (
    Event,
    InputParser,
    KeyEvent,
    MouseEvent,
    TargetEvent,
    TargetTracker,
    TaskResult,
    TimerEvent,
)
from greenlight.loop import LoopContext, run_loop
from greenlight.terminal import Terminal
from greenlight.ui import (
    Button,
    Grid,
    Header,
    HitTarget,
    Message,
    Page,
    Viewport,
    display_width,
    sanitize,
    truncate_visible,
    wrap_text,
)


def test_grapheme_widths_and_target_alignment():
    # Combining mark (width 1), joined emoji (2), variation selector emoji (2), flag (2), CJK (2).
    cases = [
        ("e\u0301", 1, True),
        ("👨‍👩‍👧", 2, True),
        ("🏳️‍🌈", 2, True),
        ("⚠️", 2, True),
        ("❤️", 2, True),
        ("🇫🇷", 2, True),
        ("雪", 2, True),
        ("a\u0301b", 2, False),
    ]
    for sample, expected_width, single_cluster in cases:
        assert display_width(sample) == expected_width, f"wrong width for {sample!r}"
        grid = Grid(20, 3)
        used = grid.put_text(0, 0, sample)
        assert used == expected_width
        target = HitTarget("btn", row=0, col=used, rows=3, cols=6, action="tap")
        grid.register_target(target)
        grid.put_text(0, used, "TARGET")
        # Cell directly after the grapheme belongs to the target.
        assert grid.target_at(0, expected_width) == target
        assert grid.target_at(0, expected_width - 1) is None
        if single_cluster and expected_width == 2:
            assert grid.cells[0][0].char == sample
            assert grid.cells[0][0].width == 2
            assert grid.cells[0][1].width == 0
        assert grid.cells[0][expected_width].char == "T"


def test_sanitize_and_truncate_wide_char_at_edge():
    assert sanitize("\x1b[31mred\x1b[0m") == "[31mred[0m"
    assert sanitize("\x1b]8;;https://evil\x07click\x1b]8;;\x07") == "]8;;https://evilclick]8;;"
    assert sanitize("line1\nline2\r\nline3\tend") == "line1 line2 line3 end"
    assert sanitize("line1\r\nline2\x1b[2J", multiline=True) == "line1\nline2[2J"

    assert truncate_visible("ab雪cd", 4) == "ab…"
    assert truncate_visible("雪雪", 3) == "雪…"
    assert truncate_visible("雪", 1) == "…"
    assert truncate_visible("👨‍👩‍👧abc", 3) == "👨‍👩‍👧…"
    assert truncate_visible("short", 10) == "short"

    assert wrap_text("hello world again", 11) == ["hello world", "again"]
    assert wrap_text("supercalifragilistic", 8) == ["superca…"]


def test_grid_diff_minimal_and_empty_when_unchanged():
    g1 = Grid(20, 5)
    g1.put_text(0, 0, "hello")
    first = g1.render_diff(None)
    assert b"hello" in first

    g2 = Grid(20, 5)
    g2.put_text(0, 0, "hello")
    assert g2.render_diff(g1) == b""

    g3 = Grid(20, 5)
    g3.put_text(0, 0, "hell!")
    diff = g3.render_diff(g2)
    assert diff != b""
    assert b"\x1b[1;5H" in diff
    assert b"!" in diff
    assert b"hell" not in diff


def test_primary_button_osc8_on_every_cell_and_no_color():
    url = "https://github.com/cr0cK/herdr-greenlight/pull/42"
    grid = Grid(40, 5)
    btn = Button("Open on GitHub", action="open", variant="primary", url=url)
    btn.draw(grid, 0, 0, 40)

    for r in range(3):
        for c in range(2, 26):
            assert grid.cells[r][c].link == url

    colored = grid.render_diff(None, no_color=False).decode("utf-8")
    assert f"\x1b]8;;{url}\x1b\\" in colored
    assert "\x1b]8;;\x1b\\" in colored

    no_color = grid.render_diff(None, no_color=True).decode("utf-8")
    assert f"\x1b]8;;{url}\x1b\\" in no_color
    # No foreground/background ANSI color codes in NO_COLOR mode, but bold/reverse stay.
    for m in re.finditer(r"\x1b\[([0-9;]*)m", no_color):
        codes = {int(c) for c in m.group(1).split(";") if c}
        assert not (codes & set(range(30, 39)) | codes & set(range(40, 49)))
    assert ";1;" in no_color or ";7m" in no_color


def test_input_parser_arrows_lone_esc_and_split_reads():
    p = InputParser(esc_timeout=0.05)

    # Both CSI and SS3 arrow forms.
    assert p.feed(b"\x1b[A\x1b[B\x1b[C\x1b[D", 1.0) == [
        KeyEvent("up"),
        KeyEvent("down"),
        KeyEvent("right"),
        KeyEvent("left"),
    ]
    assert p.feed(b"\x1bOA\x1bOB\x1bOC\x1bOD", 1.0) == [
        KeyEvent("up"),
        KeyEvent("down"),
        KeyEvent("right"),
        KeyEvent("left"),
    ]
    assert p.feed(b"\x1b[5~\x1b[6~\x1b[H\x1b[F", 1.0) == [
        KeyEvent("page_up"),
        KeyEvent("page_down"),
        KeyEvent("home"),
        KeyEvent("end"),
    ]

    # Split sequence across reads does not misfire as Esc.
    assert p.feed(b"\x1b", 2.0) == []
    assert p.flush_expired(2.02) == []
    assert p.feed(b"[", 2.02) == []
    assert p.feed(b"A", 2.03) == [KeyEvent("up")]
    assert p.next_deadline() is None

    # Lone Esc fires after 50 ms.
    assert p.feed(b"\x1b", 3.0) == []
    assert p.flush_expired(3.04) == []
    assert p.flush_expired(3.05) == [KeyEvent("esc")]


def test_input_parser_sgr_mouse_wheel_and_target_tracker():
    p = InputParser()
    # Split SGR press & release + wheel.
    assert p.feed(b"\x1b[<0;12", 1.0) == []
    events = p.feed(b";2M\x1b[<0;12;2m\x1b[<64;5;5M\x1b[<65;5;5M", 1.01)
    assert events == [
        MouseEvent("press", row=1, col=11, button=0),
        MouseEvent("release", row=1, col=11, button=0),
        MouseEvent("wheel_up", row=4, col=4, button=0),
        MouseEvent("wheel_down", row=4, col=4, button=0),
    ]

    tracker = TargetTracker()
    btn_a = HitTarget("a", row=0, col=0, rows=3, cols=6, action="a")
    btn_b = HitTarget("b", row=0, col=10, rows=3, cols=6, action="b")

    # Press on A, release on A -> fires.
    assert tracker.handle_mouse(MouseEvent("press", 1, 1, 0), btn_a) is None
    fired = tracker.handle_mouse(MouseEvent("release", 1, 2, 0), btn_a)
    assert fired == TargetEvent(btn_a, row=1, col=2)

    # Press on A, release on B -> does nothing.
    assert tracker.handle_mouse(MouseEvent("press", 1, 1, 0), btn_a) is None
    assert tracker.handle_mouse(MouseEvent("release", 1, 11, 0), btn_b) is None

    # Press on empty space, release on A -> does nothing.
    assert tracker.handle_mouse(MouseEvent("press", 5, 5, 0), None) is None
    assert tracker.handle_mouse(MouseEvent("release", 1, 1, 0), btn_a) is None


def test_loop_background_work_and_timers_wake_loop():
    in_r, in_w = os.pipe()
    out_r, out_w = os.pipe()
    os.set_blocking(in_r, False)
    os.set_blocking(out_r, False)
    seen: list[str] = []
    gate = threading.Event()

    class ProbeApp:
        def on_start(self, ctx: LoopContext) -> None:
            ctx.set_timer("tick", 0.02)
            ctx.submit("bg", lambda: (gate.wait(2.0), "payload")[1])

        def on_event(self, event: Event, ctx: LoopContext) -> None:
            if isinstance(event, TimerEvent):
                seen.append(f"timer:{event.name}")
                gate.set()
            elif isinstance(event, TaskResult):
                seen.append(f"task:{event.key}:{event.value}")
                ctx.quit(0)

        def view(self, ctx: LoopContext) -> Page:
            return Page(header=Header(), narrow=Viewport(children=[Message("probe")]))

        def on_stop(self) -> None:
            seen.append("stopped")

    try:
        term = Terminal(in_fd=in_r, out_fd=out_w)
        code = run_loop(ProbeApp(), terminal=term)
        assert code == 0
        assert seen == ["timer:tick", "task:bg:payload", "stopped"]
    finally:
        for fd in (in_r, in_w, out_r, out_w):
            os.close(fd)
