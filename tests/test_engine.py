"""Unit tests for text widths, grid diffing, OSC 8, NO_COLOR, input parsing, and loop services."""

from __future__ import annotations

import contextlib
import errno
import io
import os
import pty
import re
import signal
import termios
import threading
import time

import pytest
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
    Columns,
    Grid,
    Header,
    Heading,
    HitTarget,
    Message,
    Page,
    ScrollState,
    Viewport,
    display_width,
    sanitize,
    truncate_visible,
    wrap_text,
)
from greenlight.ui.text import iter_graphemes


def test_grapheme_widths_and_target_alignment():
    # Combining mark (1), joined emoji (2), variation selector emoji (2), flag (2),
    # lone regional indicator (2), wide emoji + U+FE0E (1), soft hyphen (1), CJK (2),
    # and Cf characters like ZWSP/RLM staying 0.
    cases = [
        ("e\u0301", 1, True),
        ("👨‍👩‍👧", 2, True),
        ("🏳️‍🌈", 2, True),
        ("⚠️", 2, True),
        ("❤️", 2, True),
        ("🇫🇷", 2, True),
        ("🇫", 2, True),
        ("⌚\ufe0e", 1, True),
        ("\u00ad", 1, True),
        ("雪", 2, True),
        ("a\u0301b", 2, False),
        ("a\u200bb", 2, False),
        ("a\u200fb", 2, False),
    ]
    assert display_width("\u200b") == 0
    assert display_width("\u200f") == 0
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
        rendered = grid.render_diff(None).decode("utf-8")
        # Every multi-codepoint grapheme must appear intact in the emitted stream.
        for grapheme, _ in iter_graphemes(sample):
            assert grapheme in rendered, f"complete grapheme {grapheme!r} missing from rendered stream"
        if single_cluster:
            assert f"\x1b[1;{expected_width + 1}HTARGET" in rendered


def test_zwj_only_joins_valid_emoji_sequences():
    assert display_width("A\u200d雪") == 3
    assert display_width("👨\u200dA") == 3
    assert display_width("A\u200d👨") == 3
    assert display_width("A\u200dB") == 2

    grid = Grid(20, 3)
    used = grid.put_text(0, 0, "A\u200d雪")
    assert used == 3
    target = HitTarget("adj", row=0, col=used, rows=3, cols=6, action="tap")
    grid.register_target(target)
    grid.put_text(0, used, "TARGET")

    assert grid.target_at(0, 3) == target
    assert grid.target_at(0, 2) is None
    rendered = grid.render_diff(None).decode("utf-8")
    assert "A\u200d" in rendered
    assert "雪" in rendered
    assert "\x1b[1;4HTARGET" in rendered


def test_renderer_resyncs_cursor_after_non_plain_ascii():
    ascii_grid = Grid(10, 1)
    ascii_grid.put_text(0, 0, "hello")
    ascii_out = ascii_grid.render_diff(None).decode("utf-8")
    assert "hello" in ascii_out
    assert "\x1b[1;2H" not in ascii_out

    for sample, expected_col in [("\u00ad", 2), ("🇫", 3), ("⌚\ufe0e", 2), ("e\u0301", 2), ("雪", 3)]:
        grid = Grid(10, 1)
        used = grid.put_text(0, 0, sample)
        grid.put_text(0, used, "X")
        out = grid.render_diff(None).decode("utf-8")
        assert f"\x1b[1;{expected_col}HX" in out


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


def test_repeated_action_buttons_have_distinct_stable_identities():
    b1 = Button("Open PR 1", action="open", variant="primary", url="https://github.com/a/b/pull/1")
    b2 = Button("Open PR 2", action="open", variant="primary", url="https://github.com/a/b/pull/2")
    p1 = Button("Item 1", action="select", variant="secondary", payload=("owner/repo", 1))
    p2 = Button("Item 2", action="select", variant="secondary", payload=("owner/repo", 2))

    g1 = Grid(40, 20)
    Viewport(children=[b1, b2, p1, p2]).draw(g1, 0, 0, 20, 40)
    t_b1 = g1.target_at(1, 5)
    t_b2 = g1.target_at(4, 5)
    t_p1 = g1.target_at(7, 3)
    t_p2 = g1.target_at(10, 3)
    assert t_b1 is not None and t_b2 is not None and t_b1.id != t_b2.id
    assert t_p1 is not None and t_p2 is not None and t_p1.id != t_p2.id

    # Redraw with buttons shifted down by a Message; semantic IDs remain identical.
    g2 = Grid(40, 20)
    Viewport(children=[Message("inserted"), b1, b2]).draw(g2, 0, 0, 20, 40)
    t_b1_shifted = g2.target_at(2, 5)
    t_b2_shifted = g2.target_at(5, 5)
    assert t_b1_shifted is not None and t_b2_shifted is not None
    assert t_b1_shifted.id == t_b1.id
    assert t_b2_shifted.id == t_b2.id

    tracker = TargetTracker()
    # Press on b1, redraw, release on b2 -> must NOT activate b2.
    assert tracker.handle_mouse(MouseEvent("press", 1, 5, 0), t_b1) is None
    assert tracker.handle_mouse(MouseEvent("release", 5, 5, 0), t_b2_shifted) is None

    # Press on b1, redraw, release on b1 -> activates b1.
    assert tracker.handle_mouse(MouseEvent("press", 1, 5, 0), t_b1) is None
    fired = tracker.handle_mouse(MouseEvent("release", 2, 5, 0), t_b1_shifted)
    assert fired is not None and fired.target.link == "https://github.com/a/b/pull/1"


def test_input_parser_expires_buffered_esc_before_new_bytes():
    p = InputParser(esc_timeout=0.05)

    # Arrival past the 50 ms deadline expires the lone Esc first, then parses 'r'.
    assert p.feed(b"\x1b", 2.0) == []
    assert p.feed(b"r", 2.1) == [KeyEvent("esc"), KeyEvent("r")]

    # Arrival right at the deadline also expires the lone Esc first.
    assert p.feed(b"\x1b", 3.0) == []
    assert p.feed(b"r", 3.05) == [KeyEvent("esc"), KeyEvent("r")]

    # Arrival before the 50 ms deadline joins the escape sequence.
    assert p.feed(b"\x1b", 4.0) == []
    assert p.feed(b"r", 4.04) == []
    assert p.feed(b"\x1b", 5.0) == []
    assert p.feed(b"[A", 5.04) == [KeyEvent("up")]


def test_input_parser_malformed_utf8_preserves_subsequent_keys():
    p = InputParser()

    assert p.feed(b"\xf0q\x03", 1.0) == [KeyEvent("q"), KeyEvent("ctrl+c")]
    assert p.next_deadline() is None

    # Partial valid 4-byte prefix interrupted by ASCII key discards only the bad prefix.
    assert p.feed(b"\xf0\x9f", 1.0) == []
    assert p.feed(b"q", 1.01) == [KeyEvent("q")]

    # Overlong prefix and invalid lead byte do not swallow following valid UTF-8 or keys.
    assert p.feed(b"\xf0\x80q", 1.0) == [KeyEvent("q")]
    assert p.feed(b"\xff\xe2\x9c\x93q", 1.0) == [KeyEvent("✓"), KeyEvent("q")]

    # Valid split multi-byte UTF-8 still decodes intact.
    assert p.feed(b"\xe2\x9c", 1.0) == []
    assert p.feed(b"\x93", 1.01) == [KeyEvent("✓")]


def test_viewport_scroll_anchor_preserves_wrapped_child_and_clamps():
    state = ScrollState()
    children = [
        Message("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda"),
        Message("ANCHOR-HERE"),
        *[Message(f"row-{i:02d}") for i in range(20)],
    ]
    # At width 48 (usable 44), child 0 wraps to 2 rows, so ANCHOR-HERE is at row 2.
    g_narrow = Grid(48, 6)
    r_narrow = Viewport(children=children, scroll=state).draw(g_narrow, 0, 0, 6, 48)
    assert children[0].measure(48) == 2
    state.scroll_to(2, r_narrow)
    g_narrow2 = Grid(48, 6)
    Viewport(children=children, scroll=state).draw(g_narrow2, 0, 0, 6, 48)
    assert "ANCHOR-HERE" in g_narrow2.plain_rows()[0]

    # Resize to width 100 where child 0 wraps to 1 row: anchor keeps ANCHOR-HERE on row 0.
    assert children[0].measure(100) == 1
    g_wide = Grid(100, 6)
    r_wide = Viewport(children=children, scroll=state).draw(g_wide, 0, 0, 6, 100)
    assert "ANCHOR-HERE" in g_wide.plain_rows()[0]
    assert state.offset == 1

    # Scroll to bottom, grow height, verify stored offset is reconciled so Up moves immediately.
    state.to_end(r_wide)
    g_bottom = Grid(100, 6)
    Viewport(children=children, scroll=state).draw(g_bottom, 0, 0, 6, 100)
    assert state.offset == r_wide.max_scroll

    g_tall = Grid(100, 16)
    r_tall = Viewport(children=children, scroll=state).draw(g_tall, 0, 0, 16, 100)
    assert state.offset == r_tall.max_scroll
    assert state.step(-1, r_tall) is True
    assert state.offset == r_tall.max_scroll - 1


def test_page_footer_wraps_and_reserves_rows():
    footer_text = "No browser opened on this host. The link was sent to your clipboard."
    for cols, expected_footer_rows in ((36, 3), (48, 2), (120, 1)):
        grid = Grid(cols, 12)
        body_items = [Message(f"body-{i}") for i in range(10)]
        page = Page(
            header=Header(actions=[Button("Refresh", action="refresh", variant="secondary")]),
            narrow=Viewport(children=body_items, region_id="main"),
            wide=Columns(
                left=Viewport(children=body_items, region_id="list"),
                right=Viewport(children=[], region_id="detail"),
            ),
            footer=Message(footer_text, tone="warning"),
        )
        info = page.render(grid)
        region = info.region("list" if cols >= 100 else "main")
        assert region is not None
        # Header (3) + gap (1) = 4 rows above body; footer reserves expected_footer_rows at bottom.
        assert region.rows == 12 - 4 - expected_footer_rows
        footer_slice = grid.plain_rows()[12 - expected_footer_rows :]
        joined = " ".join(line.strip() for line in footer_slice)
        assert joined == footer_text
        assert "…" not in joined


def test_columns_equal_half_width_and_divider_in_trailing_padding():
    heading = "A" * 56
    for focus, expected_div in (("list", "│"), ("detail", "┃")):
        grid = Grid(120, 12)
        page = Page(
            header=Header(),
            wide=Columns(
                left=Viewport(children=[Heading(heading)], region_id="list"),
                right=Viewport(children=[Heading(heading)], region_id="detail"),
                focus=focus,
            ),
        )
        info = page.render(grid)
        left_reg = info.region("list")
        right_reg = info.region("detail")
        assert left_reg is not None and right_reg is not None
        assert left_reg.cols == 60
        assert right_reg.cols == 60
        row = grid.plain_rows()[4]
        # Left heading occupies cols 2..57, col 58 is padding, col 59 is divider, right occupies 62..117.
        assert row[2:58] == heading
        assert row[58] == " "
        assert row[59] == expected_div
        assert row[62:118] == heading
        assert "…" not in row


def test_terminal_failed_enter_rolls_back_tty_blocking_and_signals():
    master, slave = pty.openpty()
    try:
        saved_termios = termios.tcgetattr(slave)
        assert os.get_blocking(slave) is True
        saved_term = signal.getsignal(signal.SIGTERM)

        # Case 1: invalid output descriptor (EBADF). Create Terminal before closing
        # out_fd so Terminal's own wake pipe cannot reuse the closed fd number.
        temp_r, temp_w = os.pipe()
        term = Terminal(in_fd=slave, out_fd=temp_w)
        os.close(temp_r)
        os.close(temp_w)
        with pytest.raises(OSError) as exc_info, term:
            pass
        assert exc_info.value.errno == errno.EBADF
        assert termios.tcgetattr(slave) == saved_termios
        assert os.get_blocking(slave) is True
        assert signal.getsignal(signal.SIGTERM) == saved_term
        assert term._wake_r == -1 and term._wake_w == -1

        # Case 2: valid out_fd that fails during ENTER_SCREEN write (BrokenPipeError).
        pipe_r, pipe_w = os.pipe()
        os.close(pipe_r)
        try:
            term2 = Terminal(in_fd=slave, out_fd=pipe_w)
            with pytest.raises(BrokenPipeError), term2:
                pass
            assert termios.tcgetattr(slave) == saved_termios
            assert os.get_blocking(slave) is True
            assert signal.getsignal(signal.SIGTERM) == saved_term
            assert term2._wake_r == -1 and term2._wake_w == -1
        finally:
            os.close(pipe_w)
    finally:
        os.close(master)
        os.close(slave)


def test_terminal_restore_after_master_close_cleans_signals_and_wake_pipe():
    master, slave = pty.openpty()
    saved_signals = {
        sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGWINCH)
    }
    try:
        term = Terminal(in_fd=slave, out_fd=slave)
        term.enter()
        assert signal.getsignal(signal.SIGTERM) != saved_signals[signal.SIGTERM]
        # Closing the PTY master causes tcsetattr to raise termios.error(5, EIO).
        os.close(master)
        master = -1

        term.restore()
        for sig, prev in saved_signals.items():
            assert signal.getsignal(sig) == prev
        assert term._wake_r == -1 and term._wake_w == -1
    finally:
        if master >= 0:
            os.close(master)
        os.close(slave)


def test_terminal_restore_write_is_bounded_and_restores_blocking():
    master, slave = pty.openpty()
    pipe_r, pipe_w = os.pipe()
    os.set_blocking(pipe_w, False)
    try:
        saved_termios = termios.tcgetattr(slave)
        term = Terminal(in_fd=slave, out_fd=pipe_w)
        term.enter()
        assert os.get_blocking(slave) is False

        # Fill the output pipe after entry so EXIT_SCREEN hits BlockingIOError during restore.
        with contextlib.suppress(BlockingIOError):
            while True:
                os.write(pipe_w, b"x" * 4096)

        t0 = time.monotonic()
        term.restore()
        elapsed = time.monotonic() - t0
        assert elapsed < 1.0
        assert termios.tcgetattr(slave) == saved_termios
        assert os.get_blocking(slave) is True

        # Shared terminal fd (in_fd == out_fd) also restores its original blocking mode.
        assert os.get_blocking(slave) is True
        shared = Terminal(in_fd=slave, out_fd=slave)
        with shared:
            assert os.get_blocking(slave) is False
        assert os.get_blocking(slave) is True
        assert termios.tcgetattr(slave) == saved_termios
    finally:
        os.close(master)
        os.close(slave)
        os.close(pipe_r)
        os.close(pipe_w)


def test_loop_runs_on_stop_once_before_traceback_and_key_wait(monkeypatch):
    in_r, in_w = os.pipe()
    out_r, out_w = os.pipe()
    os.set_blocking(in_r, False)
    os.set_blocking(out_r, False)

    order: list[str] = []
    cancel = threading.Event()
    worker_started = threading.Event()
    stop_calls = 0
    stderr_buf = io.StringIO()
    monkeypatch.setattr("sys.stderr", stderr_buf)

    class FailingApp:
        def __init__(self) -> None:
            self.worker: threading.Thread | None = None

        def on_start(self, ctx: LoopContext) -> None:
            def _run() -> None:
                worker_started.set()
                cancel.wait(5.0)

            self.worker = threading.Thread(target=_run, daemon=True)
            self.worker.start()
            assert worker_started.wait(2.0)

        def on_event(self, event: Event, ctx: LoopContext) -> None:
            pass

        def view(self, ctx: LoopContext) -> Page:
            raise RuntimeError("boom-view")

        def on_stop(self) -> None:
            nonlocal stop_calls
            stop_calls += 1
            cancel.set()
            if self.worker is not None:
                self.worker.join(timeout=2.0)
            # Traceback must not have been printed yet when on_stop runs.
            assert "boom-view" not in stderr_buf.getvalue()
            order.append("on_stop")

    app = FailingApp()

    def _wait_key() -> None:
        assert app.worker is not None and not app.worker.is_alive()
        assert stop_calls == 1
        assert "RuntimeError: boom-view" in stderr_buf.getvalue()
        order.append("wait_for_key")

    try:
        term = Terminal(in_fd=in_r, out_fd=out_w)
        code = run_loop(app, terminal=term, wait_for_key=_wait_key)
        assert code == 1
        assert stop_calls == 1
        assert order == ["on_stop", "wait_for_key"]
    finally:
        for fd in (in_r, in_w, out_r, out_w):
            os.close(fd)


def test_scroll_then_resize_in_the_same_frame_keeps_the_scroll():
    state = ScrollState()
    children = [Message(f"row-{i:02d}") for i in range(20)]
    region = Viewport(children=children, scroll=state).draw(Grid(48, 6), 0, 0, 6, 48)
    state.step(1, region)
    grid = Grid(100, 6)
    Viewport(children=children, scroll=state).draw(grid, 0, 0, 6, 100)
    assert "row-01" in grid.plain_rows()[0]


def test_resize_keeps_the_place_inside_a_wrapped_text():
    state = ScrollState()
    children = [Message(" ".join(f"w{i:03d}" for i in range(400)))]
    region = Viewport(children=children, scroll=state).draw(Grid(48, 6), 0, 0, 6, 48)
    state.scroll_to(9, region)
    before = Grid(48, 6)
    Viewport(children=children, scroll=state).draw(before, 0, 0, 6, 48)
    after = Grid(160, 6)
    Viewport(children=children, scroll=state).draw(after, 0, 0, 6, 160)
    assert before.plain_rows()[0].split()[0] in after.plain_rows()[0]


def test_only_emoji_join_or_change_width_with_a_selector():
    # Widths measured in herdr 0.9.5.
    assert [display_width(f"👩\u200d{ch}") for ch in ("𠮷", "\u2f00", "a")] == [4, 4, 3]
    assert [display_width(f"{ch}\ufe0e") for ch in ("𠮷", "\u2f00")] == [2, 2]
    assert [display_width(f"{ch}\ufe0f") for ch in ("é", "→", "⊘", "☇")] == [1, 1, 1, 1]
    assert [display_width(f"{ch}\ufe0f") for ch in ("☎", "↕", "©")] == [2, 2, 2]


@pytest.fixture
def pty_terminal():
    master, slave = pty.openpty()
    term = Terminal(in_fd=slave, out_fd=slave)
    yield master, slave, term
    term.restore()
    os.close(master)
    os.close(slave)


def test_restore_goes_on_when_the_exit_write_raises(pty_terminal, monkeypatch):
    _, slave, term = pty_terminal
    saved, handler = termios.tcgetattr(slave), signal.getsignal(signal.SIGTERM)
    term.enter()

    def _refuse(*_args) -> None:
        raise ValueError("filedescriptor out of range in select()")

    monkeypatch.setattr(term, "_write_bounded", _refuse)
    term.restore()
    assert termios.tcgetattr(slave) == saved
    assert os.get_blocking(slave)
    assert signal.getsignal(signal.SIGTERM) is handler


def test_pending_wake_does_not_hide_a_key(pty_terminal):
    master, _, term = pty_terminal
    term.enter()
    os.write(master, b"q")
    term._wake_pending = True
    deadline = time.monotonic() + 2
    while not (ready := term.wait_readable(None))[0] and time.monotonic() < deadline:
        time.sleep(0.001)
    assert ready == (True, True)


def test_signal_landing_just_before_the_wait_still_ends_it(pty_terminal, monkeypatch):
    _, _, term = pty_terminal
    monkeypatch.setattr(term, "wake", lambda: None)  # Python has not run the handler yet.
    before = signal.set_wakeup_fd(-1)
    signal.set_wakeup_fd(before)
    term.enter()
    os.kill(os.getpid(), signal.SIGWINCH)
    assert term.wait_readable(1.0) == (False, True)
    term.restore()
    after = signal.set_wakeup_fd(before)
    assert after == before


def test_signal_during_the_cleanup_does_not_cut_it_short(pty_terminal, monkeypatch):
    _, _, term = pty_terminal
    default = signal.getsignal(signal.SIGHUP)
    handlers: list[object] = []

    class SlowStop:
        def on_start(self, ctx: LoopContext) -> None:
            ctx.quit(0)

        def on_stop(self) -> None:
            handlers.append(signal.getsignal(signal.SIGHUP))

    assert run_loop(SlowStop(), terminal=term) == 0
    assert handlers == [term._on_stop_signal]
    assert signal.getsignal(signal.SIGHUP) == default


def test_stop_signal_during_a_failing_cleanup_waits_for_no_key(pty_terminal, monkeypatch):
    _, _, term = pty_terminal
    monkeypatch.setattr("sys.stderr", io.StringIO())
    waited: list[bool] = []

    class FailingStop:
        def on_start(self, ctx: LoopContext) -> None:
            signal.raise_signal(signal.SIGTERM)

        def on_stop(self) -> None:
            raise RuntimeError("boom-stop")

    code = run_loop(FailingStop(), terminal=term, wait_for_key=lambda: waited.append(True))
    assert code == 128 + signal.SIGTERM
    assert waited == []


def test_terminal_closed_during_a_draw_ends_without_a_crash(monkeypatch):
    master, slave = pty.openpty()
    stderr = io.StringIO()
    monkeypatch.setattr("sys.stderr", stderr)
    calls: list[str] = []

    class ClosedWhileDrawing:
        def on_start(self, ctx: LoopContext) -> None:
            pass

        def view(self, ctx: LoopContext) -> Page:
            os.close(master)
            return Page(header=Header(), narrow=Viewport())

        def on_stop(self) -> None:
            calls.append("on_stop")

    try:
        term = Terminal(in_fd=slave, out_fd=slave)
        code = run_loop(ClosedWhileDrawing(), terminal=term, wait_for_key=lambda: calls.append("wait"))
    finally:
        os.close(slave)
    assert (code, calls, stderr.getvalue()) == (0, ["on_stop"], "")


def _first_row(state: ScrollState, children: list[Message], width: int, rows: int = 6) -> str:
    grid = Grid(width, rows)
    Viewport(children=children, scroll=state).draw(grid, 0, 0, rows, width)
    return grid.plain_rows()[0].strip()


def test_scroll_then_reflow_in_the_same_frame_keeps_the_scroll():
    state = ScrollState()
    intro = Message("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda")
    children = [intro, *[Message(f"row-{i:02d}") for i in range(20)]]
    region = Viewport(children=children, scroll=state).draw(Grid(100, 6), 0, 0, 6, 100)
    state.scroll_to(8, region)
    assert _first_row(state, children, 100) == "row-07"
    state.step(1, region)
    assert _first_row(state, children, 48) == "row-08"

    # At the bottom, a Down that cannot move changes nothing when the text wraps otherwise.
    region = Viewport(children=children, scroll=state).draw(Grid(100, 6), 0, 0, 6, 100)
    state.to_end(region)
    bottom = _first_row(state, children, 100)
    assert state.step(1, region) is False
    assert _first_row(state, children, 48) == bottom


def test_resizing_back_and_forth_does_not_move_the_text():
    state = ScrollState()
    children = [Message(" ".join(f"w{i:03d}" for i in range(400)))]
    region = Viewport(children=children, scroll=state).draw(Grid(52, 6), 0, 0, 6, 52)
    state.scroll_to(8, region)
    before = _first_row(state, children, 52)
    for _ in range(8):
        _first_row(state, children, 53)
        assert _first_row(state, children, 52) == before


def test_error_on_a_closed_terminal_still_returns(pty_terminal, monkeypatch):
    _, _, term = pty_terminal

    class DeadTerminal(io.StringIO):
        def write(self, _text: str) -> int:
            raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr("sys.stderr", DeadTerminal())

    class Failing:
        def __init__(self, stop: bool) -> None:
            self.stop = stop

        def on_start(self, ctx: LoopContext) -> None:
            if self.stop:
                signal.raise_signal(signal.SIGTERM)
            raise RuntimeError("boom-start")

        def on_stop(self) -> None:
            pass

    assert run_loop(Failing(stop=True), terminal=term) == 128 + signal.SIGTERM
    assert run_loop(Failing(stop=False), terminal=Terminal(in_fd=term._in_fd, out_fd=term._out_fd)) == 1


def test_stop_signal_wins_over_writing_the_error(pty_terminal, monkeypatch):
    _, _, term = pty_terminal
    stderr = io.StringIO()
    monkeypatch.setattr("sys.stderr", stderr)

    class Failing:
        def on_start(self, ctx: LoopContext) -> None:
            signal.raise_signal(signal.SIGTERM)
            raise RuntimeError("boom-start")

        def on_stop(self) -> None:
            pass

    assert run_loop(Failing(), terminal=term) == 128 + signal.SIGTERM
    assert stderr.getvalue() == ""


def test_scroll_state_generic_reveal_include_above_and_immediate_bounds():
    # ScrollState.reveal accepts a generic include_above key instead of hardcoding index 1 / "heading:".
    # reveal updates offset immediately so subsequent is_key_below_viewport calls see new bounds.
    state = ScrollState()
    children = [
        Message("banner", scroll_key="banner"),
        Message("section-header", scroll_key="sec:one"),
        Message("row-a\nrow-a2\nrow-a3", scroll_key="item:a"),
        Message("row-b\nrow-b2\nrow-b3", scroll_key="item:b"),
        Message("row-c\nrow-c2\nrow-c3", scroll_key="item:c"),
        Message("row-d\nrow-d2\nrow-d3", scroll_key="item:d"),
    ]
    # Viewport height 6: banner(1) + sec(1) + item:a(3) + 1 row of item:b(3).
    Viewport(children=children, scroll=state).draw(Grid(48, 6), 0, 0, 6, 48)
    assert state.is_key_below_viewport("item:b") is True

    # Calling reveal("item:b") updates logical offset immediately without waiting for a repaint.
    state.reveal("item:b")
    assert state.is_key_below_viewport("item:b") is False

    # Scroll further down, then reveal item:a with include_above="sec:one" -> brings sec:one into view, not banner.
    state.reveal("item:d")
    assert state.offset > 2
    state.reveal("item:a", include_above="sec:one")
    g = Grid(48, 6)
    Viewport(children=children, scroll=state).draw(g, 0, 0, 6, 48)
    assert g.plain_rows()[0].strip() == "section-header"


def test_description_scroll_anchor_survives_reflow_and_inserted_siblings():
    # scrolling to a specific item inside Description keeps that exact line on resize and sibling insert.
    from greenlight.markdown import parse_markdown
    from greenlight.ui import Description

    body = (
        "## What changed\n\n"
        "Closing a split used to send the cursor to the first line. "
        "Now the *surviving* pane keeps its **last cursor position**.\n\n"
        "## How to test\n\n"
        "1. Open a file and jump to line 24.\n"
        "2. Run `:split` and close the new pane.\n"
        "3. Check that the cursor stays on line 24.\n\n"
        "## Coverage\n\n"
        "- [x] Horizontal and vertical splits\n"
        "- [x] Nested panes\n"
        "- [ ] Restore after reopening a session\n\n"
        "## Notes\n\n"
        "Line one.\n\nLine two.\n\nLine three.\n"
    )
    desc = Description(parse_markdown(body), scroll_key="detail:desc")
    state = ScrollState()
    narrow_children = [Message("Title", scroll_key="detail:title"), desc]

    # Measure at 48x8 and find the exact row containing "2. Run :split".
    full_h = sum(c.measure(48) for c in narrow_children)
    probe = Grid(48, full_h)
    Viewport(children=narrow_children).draw(probe, 0, 0, full_h, 48)
    target_row = next(i for i, line in enumerate(probe.plain_rows()) if "2. Run :split" in line)

    reg = Viewport(children=narrow_children, scroll=state).draw(Grid(48, 8), 0, 0, 8, 48)
    state.scroll_to(target_row, reg)
    g_before = Grid(48, 8)
    Viewport(children=narrow_children, scroll=state).draw(g_before, 0, 0, 8, 48)
    assert "2. Run :split" in g_before.plain_rows()[0]

    # Insert a heading AND warning before Title and widen to 60 cols (reflowing paragraph 1).
    wide_children = [
        Heading("reed #284", scroll_key="detail:heading"),
        Message(
            "No longer in the list: merged, closed or filtered out.",
            tone="warning",
            gap="row",
            scroll_key="detail:gone",
        ),
        Message("Title", scroll_key="detail:title"),
        desc,
    ]
    g_after = Grid(60, 8)
    Viewport(children=wide_children, scroll=state).draw(g_after, 0, 0, 8, 60)
    assert "2. Run :split" in g_after.plain_rows()[0]


def _replay_osc8_stream(data: bytes, cols: int, rows: int, screen: list[list[tuple[str, str]]] | None = None):
    """Apply ANSI cursor moves, clear, and OSC 8 hyperlinks onto a `(char, link)` screen."""
    text = data.decode("utf-8")
    if screen is None:
        screen = [[(" ", "") for _ in range(cols)] for _ in range(rows)]
    cur_r = 0
    cur_c = 0
    cur_link = ""
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\x1b":
            if i + 1 < n and text[i + 1] == "[":
                end = i + 2
                while end < n and not ("@" <= text[end] <= "~"):
                    end += 1
                params = text[i + 2 : end]
                final = text[end] if end < n else ""
                if final == "H":
                    parts = params.split(";") if params else []
                    cur_r = (int(parts[0]) - 1) if len(parts) >= 1 and parts[0] else 0
                    cur_c = (int(parts[1]) - 1) if len(parts) >= 2 and parts[1] else 0
                elif final == "J":
                    screen = [[(" ", "") for _ in range(cols)] for _ in range(rows)]
                i = end + 1
                continue
            if i + 1 < n and text[i + 1] == "]":
                st = text.find("\x1b\\", i + 2)
                assert st != -1, "unterminated OSC sequence"
                payload = text[i + 2 : st]
                if payload.startswith("8;;"):
                    cur_link = payload[3:]
                i = st + 2
                continue
        ch = text[i]
        w = display_width(ch)
        if 0 <= cur_r < rows and 0 <= cur_c < cols:
            screen[cur_r][cur_c] = (ch, cur_link)
            if w == 2 and cur_c + 1 < cols:
                screen[cur_r][cur_c + 1] = ("", cur_link)
        cur_c += max(1, w)
        i += 1
    assert cur_link == "", "OSC 8 link must be closed before the end of the frame"
    return screen


def test_grid_render_diff_preserves_link_across_cursor_moves_without_leaking():
    url = "https://example.com/" + ("x" * 200)
    g1 = Grid(24, 4)
    g1.put_text(1, 2, "雪 雪 ", link=url)
    g1.put_text(1, 14, "right")
    g1.put_text(2, 2, "below")

    full_out = g1.render_diff(None)
    # Cursor resync moves after wide glyphs must not reopen the same OSC 8 destination.
    assert full_out.count(url.encode("utf-8")) == 1
    screen = _replay_osc8_stream(full_out, 24, 4)
    for r in range(4):
        for c in range(24):
            expected_link = url if (r == 1 and 2 <= c < 8) else ""
            assert screen[r][c][1] == expected_link, f"unexpected link at row {r} col {c}: {screen[r][c]}"

    # Incremental diff: change another wide-glyph link cell and an unrelated non-link cell on the next row.
    g2 = Grid(24, 4)
    g2.put_text(1, 2, "雪 雪 雪", link=url)
    g2.put_text(1, 14, "right")
    g2.put_text(2, 2, "below!")
    diff_out = g2.render_diff(g1)
    assert diff_out.count(url.encode("utf-8")) == 1
    screen2 = _replay_osc8_stream(diff_out, 24, 4, screen=screen)
    for r in range(4):
        for c in range(24):
            expected_link = url if (r == 1 and 2 <= c < 10) else ""
            assert screen2[r][c][1] == expected_link, f"diff leaked link at row {r} col {c}: {screen2[r][c]}"


def test_loop_restores_all_signal_handlers_when_on_stop_raises(pty_terminal, monkeypatch):
    _, _, term = pty_terminal
    monkeypatch.setattr("sys.stderr", io.StringIO())
    tracked = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGWINCH)
    saved = {sig: signal.getsignal(sig) for sig in tracked}
    during_stop: dict[int, object] = {}

    class FailingStopApp:
        def on_start(self, ctx: LoopContext) -> None:
            ctx.quit(0)

        def on_event(self, event: Event, ctx: LoopContext) -> None:
            pass

        def view(self, ctx: LoopContext) -> Page:
            return Page(header=Header(), narrow=Viewport())

        def on_stop(self) -> None:
            for sig in tracked:
                during_stop[sig] = signal.getsignal(sig)
            raise RuntimeError("boom-stop")

    code = run_loop(FailingStopApp(), terminal=term)
    assert code == 1
    assert during_stop[signal.SIGINT] == term._on_stop_signal
    assert during_stop[signal.SIGTERM] == term._on_stop_signal
    assert during_stop[signal.SIGHUP] == term._on_stop_signal
    assert during_stop[signal.SIGWINCH] == term._on_sigwinch
    for sig in tracked:
        assert signal.getsignal(sig) == saved[sig], f"handler for {sig} was not restored"


def test_loop_tap_after_key_or_wheel_in_same_read_hits_updated_layout():
    in_r, in_w = os.pipe()
    out_r, out_w = os.pipe()
    os.set_blocking(in_r, False)
    os.set_blocking(out_r, False)
    actions: list[str] = []

    class SequenceApp:
        def __init__(self) -> None:
            self.page_name = "home"
            self.scroll = ScrollState()

        def on_start(self, ctx: LoopContext) -> None:
            ctx.cols, ctx.rows = 48, 14

        def on_event(self, event: Event, ctx: LoopContext) -> None:
            if isinstance(event, KeyEvent):
                if event.key == "enter":
                    self.page_name = "detail"
                    actions.append("enter")
                elif event.key == "q":
                    ctx.quit(0)
            elif isinstance(event, MouseEvent) and event.kind == "wheel_down":
                region = ctx.region_at(event.row, event.col)
                if region is not None:
                    self.scroll.step(1, region)
                    actions.append(f"wheel:{self.scroll.offset}")
            elif isinstance(event, TargetEvent):
                actions.append(f"tap:{event.target.action}:{event.target.payload}")
                if event.target.action == "back":
                    self.page_name = "home"

        def view(self, ctx: LoopContext) -> Page:
            if self.page_name == "detail":
                return Page(
                    header=Header(repository="reed #1", back=Button("Back", action="back", variant="secondary")),
                    narrow=Viewport(children=[Message("Detail")], region_id="detail"),
                )
            buttons = [Button(f"Item {i}", action="pick", variant="secondary", payload=i) for i in range(6)]
            return Page(
                header=Header(),
                narrow=Viewport(children=buttons, scroll=self.scroll, region_id="main"),
            )

        def on_stop(self) -> None:
            pass

    try:
        term = Terminal(in_fd=in_r, out_fd=out_w)
        # Single chunk: Enter opens detail, tap (row 2 col 4 in 1-based) hits Back,
        # wheel_down scrolls list by 1 row so Item 1 moves into row 6 (1-based row 7), tap hits Item 1, then q quits.
        payload = b"\r\x1b[<0;4;2M\x1b[<0;4;2m\x1b[<65;4;6M\x1b[<0;4;7M\x1b[<0;4;7mq"
        os.write(in_w, payload)
        code = run_loop(SequenceApp(), terminal=term)
        assert code == 0
        assert actions == ["enter", "tap:back:None", "wheel:1", "tap:pick:1"]
    finally:
        for fd in (in_r, in_w, out_r, out_w):
            os.close(fd)
