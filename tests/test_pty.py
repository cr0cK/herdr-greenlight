"""Pseudo-terminal acceptance tests running the real script and engine."""

from __future__ import annotations

import re
import select
import signal
import sys
import time
from pathlib import Path

from conftest import BIN_DIR, GL_SCRIPT
from greenlight.ui.grid import ENTER_SCREEN, EXIT_SCREEN

SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")


def test_pty_restore_after_q(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    out = pty.wait_for(lambda b: b"gh was not found." in b)
    assert ENTER_SCREEN in out
    assert b"Greenlight" in out
    assert b"Refresh" in out
    assert b"Settings" in out
    assert pty.is_raw()

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert EXIT_SCREEN in bytes(pty.buf)
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_restore_after_ctrl_c(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"gh was not found." in b)
    assert pty.is_raw()

    pty.send(b"\x03")
    assert pty.wait_exit() == 0
    assert EXIT_SCREEN in bytes(pty.buf)
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_restore_after_sigterm(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"gh was not found." in b)
    assert pty.is_raw()

    pty.send_signal(signal.SIGTERM)
    assert pty.wait_exit() == 128 + signal.SIGTERM
    assert EXIT_SCREEN in bytes(pty.buf)
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_restore_after_sighup(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"gh was not found." in b)
    assert pty.is_raw()

    pty.send_signal(signal.SIGHUP)
    assert pty.wait_exit() == 128 + signal.SIGHUP
    assert EXIT_SCREEN in bytes(pty.buf)
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_restore_after_master_close(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"gh was not found." in b)
    assert pty.is_raw()

    pty.close_master()
    code = pty.proc.wait(timeout=3.0)
    assert code in (0, 128 + signal.SIGHUP)


def test_pty_sigterm_with_full_output_buffer_exits_and_restores(spawn_pty, tmp_path: Path):
    flood_flag = tmp_path / "flood.flag"
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        "from greenlight.events import ResizeEvent, TimerEvent\n"
        "from greenlight.loop import run_loop\n"
        "from greenlight.ui import Header, Message, Page, Viewport\n"
        "class FloodApp:\n"
        "    def __init__(self): self.tick = 0\n"
        "    def on_start(self, ctx): pass\n"
        "    def on_stop(self): pass\n"
        "    def on_event(self, ev, ctx):\n"
        "        if isinstance(ev, ResizeEvent) and ev.cols >= 300:\n"
        "            self.tick = 1\n"
        "            ctx.set_timer('flood', 0.002, repeat=True)\n"
        "        elif isinstance(ev, TimerEvent):\n"
        "            self.tick += 1\n"
        "    def view(self, ctx):\n"
        "        if self.tick == 0:\n"
        "            return Page(header=Header(), narrow=Viewport(children=[Message('READY')]))\n"
        f"        if self.tick == 1: open({str(flood_flag)!r}, 'w').write('1')\n"
        "        ch = chr(65 + (self.tick % 26))\n"
        "        line = (ch * 140) + (' ' + ch * 140)\n"
        "        items = [Message(line) for _ in range(116)]\n"
        "        return Page(header=Header(), narrow=Viewport(children=items))\n"
        "sys.exit(run_loop(FloodApp()))\n"
    )
    # Start small so Frame 0 drains cleanly, then stop reading and flood at 300x120.
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=10)
    pty.wait_for(lambda b: b"READY" in b)
    assert pty.is_raw()

    pty.resize(300, 120)
    deadline = time.monotonic() + 3.0
    while not flood_flag.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert flood_flag.exists()
    ready, _, _ = select.select([pty.master_fd], [], [], 2.0)
    assert ready, "expected unread output backed up in PTY buffer"

    t0 = time.monotonic()
    pty.send_signal(signal.SIGTERM)
    code = pty.proc.wait(timeout=3.0)
    assert time.monotonic() - t0 < 2.0
    assert code == 128 + signal.SIGTERM
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_restore_after_exception(spawn_pty):
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        "import importlib.util\n"
        f"spec = importlib.util.spec_from_file_location('gl', {str(GL_SCRIPT)!r})\n"
        "gl = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(gl)\n"
        "from greenlight.events import KeyEvent\n"
        "from greenlight.loop import run_loop\n"
        "from greenlight.ui import Header, Message, Page, Viewport\n"
        "class CrashApp:\n"
        "    def on_start(self, ctx): pass\n"
        "    def on_stop(self): pass\n"
        "    def on_event(self, ev, ctx):\n"
        "        if isinstance(ev, KeyEvent) and ev.key == 'x': raise RuntimeError('boom-test')\n"
        "    def view(self, ctx):\n"
        "        return Page(header=Header(), narrow=Viewport(children=[Message('ready')]))\n"
        "sys.exit(run_loop(CrashApp(), wait_for_key=gl.wait_for_key))\n"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=20)
    pty.wait_for(lambda b: b"ready" in b)
    pty.send(b"x")
    out = pty.wait_for(lambda b: b"RuntimeError: boom-test" in b)
    assert EXIT_SCREEN in out
    assert out.index(EXIT_SCREEN) < out.index(b"RuntimeError: boom-test")
    # Process stays open waiting for a key so a popup does not vanish with the error.
    assert pty.proc.poll() is None
    pty.wait_raw()
    pty.send(b" ")
    assert pty.wait_exit() == 1
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_sigterm_during_exception_wait_for_key_restores_tty_and_ran_on_stop(spawn_pty, tmp_path: Path):
    stop_log = tmp_path / "stop.log"
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        "import importlib.util\n"
        f"spec = importlib.util.spec_from_file_location('gl', {str(GL_SCRIPT)!r})\n"
        "gl = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(gl)\n"
        "from greenlight.events import KeyEvent\n"
        "from greenlight.loop import run_loop\n"
        "from greenlight.ui import Header, Message, Page, Viewport\n"
        "class CrashApp:\n"
        "    def on_start(self, ctx): pass\n"
        "    def on_stop(self):\n"
        f"        open({str(stop_log)!r}, 'a').write('stopped\\n')\n"
        "    def on_event(self, ev, ctx):\n"
        "        if isinstance(ev, KeyEvent) and ev.key == 'x': raise RuntimeError('boom-sigterm')\n"
        "    def view(self, ctx):\n"
        "        return Page(header=Header(), narrow=Viewport(children=[Message('ready')]))\n"
        "sys.exit(run_loop(CrashApp(), wait_for_key=gl.wait_for_key))\n"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=20)
    pty.wait_for(lambda b: b"ready" in b)
    pty.send(b"x")
    pty.wait_for(lambda b: b"RuntimeError: boom-sigterm" in b)
    # on_stop must already have run once before the error prompt waits for a key.
    assert stop_log.read_text(encoding="utf-8") == "stopped\n"
    pty.wait_raw()

    pty.send_signal(signal.SIGTERM)
    assert pty.wait_exit() == 1
    assert pty.termios_attrs() == pty.initial_termios
    assert stop_log.read_text(encoding="utf-8") == "stopped\n"


_PLAIN_SCROLL_APP_SNIPPET = """
from greenlight.events import KeyEvent, MouseEvent
from greenlight.loop import run_loop
from greenlight.ui import Button, Columns, Header, Message, Page, ScrollState, Viewport

class PlainScrollApp:
    def __init__(self, items):
        self.items = items
        self.scroll = ScrollState()
    def on_start(self, ctx): pass
    def on_stop(self): pass
    def on_event(self, ev, ctx):
        if isinstance(ev, KeyEvent):
            if ev.key in ('q', 'ctrl+c', 'esc'):
                ctx.quit(0)
                return
            region = ctx.frame.region('list' if ctx.frame.layout == 'wide' else 'main')
            if ev.key == 'up': self.scroll.step(-1, region)
            elif ev.key == 'down': self.scroll.step(1, region)
            elif ev.key == 'page_up': self.scroll.page(-1, region)
            elif ev.key == 'page_down': self.scroll.page(1, region)
            elif ev.key == 'home': self.scroll.to_start()
            elif ev.key == 'end': self.scroll.to_end(region)
        elif isinstance(ev, MouseEvent) and ev.kind in ('wheel_up', 'wheel_down'):
            region = ctx.region_at(ev.row, ev.col)
            if region is not None:
                self.scroll.step(-1 if ev.kind == 'wheel_up' else 1, region)
    def view(self, ctx):
        return Page(
            header=Header(actions=[Button('Refresh', action='refresh', variant='secondary')]),
            narrow=Viewport(children=self.items, scroll=self.scroll, region_id='main'),
            wide=Columns(
                left=Viewport(children=self.items, scroll=self.scroll, region_id='list'),
                right=Viewport(children=[], region_id='detail'),
                focus='list',
            ),
        )
"""


def test_pty_both_arrow_forms_and_wheel_scroll(spawn_pty):
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        + _PLAIN_SCROLL_APP_SNIPPET
        + "items = [Message(f'{chr(65 + i % 26) * 4}{i:02d}') for i in range(30)]\n"
        + "sys.exit(run_loop(PlainScrollApp(items)))\n"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=12)
    pty.wait_for(lambda b: b"AAAA00" in b and b"HHHH07" in b)

    # CSI down arrow scrolls to reveal row 8.
    pty.clear_buffer()
    pty.send(b"\x1b[B")
    pty.wait_for(lambda b: b"IIII" in b)

    # SS3 down arrow scrolls to reveal row 9.
    pty.clear_buffer()
    pty.send(b"\x1bOB")
    pty.wait_for(lambda b: b"JJJJ" in b)

    # Wheel down scrolls to reveal row 10.
    pty.clear_buffer()
    pty.send(b"\x1b[<65;5;6M")
    pty.wait_for(lambda b: b"KKKK" in b)

    # SS3 up + CSI up scrolls back to row 0.
    pty.clear_buffer()
    pty.send(b"\x1bOA\x1b[A\x1b[A")
    pty.wait_for(lambda b: b"AAAA" in b)

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_resize_keeps_anchor_and_clamps_offset(spawn_pty):
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        + _PLAIN_SCROLL_APP_SNIPPET
        + "items = [\n"
        + "    Message('alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi'),\n"
        + "    *[Message(f'ITEM-{i:02d}') for i in range(1, 26)],\n"
        + "]\n"
        + "sys.exit(run_loop(PlainScrollApp(items)))\n"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=10)
    # At 48x10, body is 6 rows; child 0 wraps to 2 rows, so ITEM-01..ITEM-04 show initially.
    pty.wait_for(lambda b: b"ITEM-04" in b)

    # Scroll down 9 rows: row 0 becomes ITEM-08 (child 8), revealing through ITEM-13.
    pty.clear_buffer()
    pty.send(b"\x1b[B" * 9)
    pty.wait_for(lambda b: b"ITEM-08" in b and b"13" in b)

    # At 160 columns child 0 takes one row, not two: only the anchor keeps ITEM-08 first, on row 5.
    pty.clear_buffer()
    pty.resize(160, 10)
    wide = pty.wait_for(lambda b: "│".encode() in b and b"ITEM-08" in b)
    assert b"\x1b[5;1H  \x1b[0;2mITEM-08" in wide

    # Jump to End (max_scroll at 160x10), then grow height to 160x20.
    pty.clear_buffer()
    pty.send(b"\x1b[F")
    pty.wait_for(lambda b: b"25" in b)

    pty.clear_buffer()
    pty.resize(160, 20)
    # At 160x20, body is 16 rows; max_scroll shows ITEM-10..ITEM-25.
    grown = pty.wait_for(lambda b: b"ITEM-10" in b and b"ITEM-25" in b)
    assert b"ITEM-09" not in grown

    # A single Up must immediately reveal ITEM-09 (stored offset was clamped on resize).
    pty.clear_buffer()
    pty.send(b"\x1b[A")
    pty.wait_for(lambda b: b"09" in b)

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_lone_esc_closes_plugin(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"gh was not found." in b)

    pty.send(b"\x1b")
    assert pty.wait_exit() == 0
    assert EXIT_SCREEN in bytes(pty.buf)
    assert pty.termios_attrs() == pty.initial_termios


def frame_ended(data: bytes, *, rows: int) -> bool:
    """Whether the first frame came down to its last row: macOS delivers it in several reads."""
    return b"\x1b[%d;1H" % rows in data and data.endswith(b"\x1b[0m")


def test_pty_press_released_elsewhere_does_nothing(spawn_pty):
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        "from greenlight.events import KeyEvent, TargetEvent\n"
        "from greenlight.loop import run_loop\n"
        "from greenlight.ui import Button, Header, Message, Page, Viewport\n"
        "class TapApp:\n"
        "    def __init__(self): self.clicks = 0\n"
        "    def on_start(self, ctx): pass\n"
        "    def on_stop(self): pass\n"
        "    def on_event(self, ev, ctx):\n"
        "        if isinstance(ev, KeyEvent) and ev.key == 'q': ctx.quit(0)\n"
        "        elif isinstance(ev, TargetEvent) and ev.target.action == 'act': self.clicks += 1\n"
        "    def view(self, ctx):\n"
        "        label = 'IDLE' if self.clicks == 0 else f'TAPPED-{self.clicks}'\n"
        "        return Page(\n"
        "            header=Header(actions=[Button('Refresh', action='act', variant='secondary')]),\n"
        "            narrow=Viewport(children=[Message(label)]),\n"
        "        )\n"
        "sys.exit(run_loop(TapApp()))\n"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=20)
    pty.wait_for(lambda b: b"IDLE" in b and frame_ended(b, rows=20))

    # Refresh button occupies right 13 cols (1-based cols 36..48), rows 1..3.
    # Press on Refresh (42, 2) and release at (5, 10) -> must NOT fire.
    pty.clear_buffer()
    pty.send(b"\x1b[<0;42;2M\x1b[<0;5;10m")
    assert pty.collect_for(0.12) == b""

    # Press and release on Refresh (42, 2) -> fires once.
    pty.send(b"\x1b[<0;42;2M\x1b[<0;42;2m")
    pty.wait_for(lambda b: b"TAPPED-1" in b)

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_resize_across_100_columns(spawn_pty):
    pty = spawn_pty(cols=48, rows=20)
    narrow = pty.wait_for(lambda b: b"gh was not found." in b and b"Install GitHub CLI" in b)
    assert "│".encode() not in narrow

    pty.clear_buffer()
    pty.resize(120, 20)
    # Wait for the divider of all 16 body rows, so none is left to read after the next resize.
    wide = pty.wait_for(lambda b: b.count("│".encode()) == 16)
    assert b"gh was not found." in wide

    pty.clear_buffer()
    pty.resize(48, 20)
    back = pty.wait_for(lambda b: b"gh was not found." in b)
    assert "│".encode() not in back

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_too_small_and_36_columns(spawn_pty):
    pty = spawn_pty(cols=35, rows=10)
    small = pty.wait_for(lambda b: b"Too small" in b)
    assert b"Greenlight" not in small

    pty.clear_buffer()
    pty.resize(36, 9)
    small_h = pty.wait_for(lambda b: b"Too small" in b)
    assert b"Greenlight" not in small_h

    pty.clear_buffer()
    pty.resize(36, 10)
    min_ok = pty.wait_for(lambda b: b"Greenlight" in b and b"Refresh" in b and b"gh was not found." in b)
    assert b"Too small" not in min_ok

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_no_color(spawn_pty):
    pty = spawn_pty(cols=48, rows=20, extra_env={"NO_COLOR": "1"})
    out = pty.wait_for(lambda b: b"gh was not found." in b).decode("utf-8", errors="replace")
    sgr_codes: set[int] = set()
    for match in SGR_RE.finditer(out):
        for part in match.group(1).split(";"):
            if part:
                sgr_codes.add(int(part))
    # Bold (1) and dim (2) remain; no foreground/background color codes appear.
    assert 1 in sgr_codes
    assert 2 in sgr_codes
    forbidden = set(range(30, 39)) | set(range(40, 49)) | set(range(90, 98)) | set(range(100, 108))
    assert not (sgr_codes & forbidden)

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_wide_char_cut_at_edge_and_escape_in_text_as_plain(spawn_pty):
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        "from greenlight.events import KeyEvent\n"
        "from greenlight.loop import run_loop\n"
        "from greenlight.ui import Header, Heading, Message, Page, Viewport\n"
        "class EdgeApp:\n"
        "    def on_start(self, ctx): pass\n"
        "    def on_stop(self): pass\n"
        "    def on_event(self, ev, ctx):\n"
        "        if isinstance(ev, KeyEvent) and ev.key == 'q': ctx.quit(0)\n"
        "    def view(self, ctx):\n"
        "        long_wide = 'A' * 31 + '雪' + 'Z'\n"
        "        return Page(\n"
        "            header=Header(),\n"
        "            narrow=Viewport(children=[Heading(long_wide), Message('\\x1b[31mINJECTED\\x1b[0m')]),\n"
        "        )\n"
        "sys.exit(run_loop(EdgeApp()))\n"
    )
    # 36 cols -> usable width inside Heading is 32 cells -> 31 'A's + '雪'(2) overflows -> 31 'A's + '…'.
    pty = spawn_pty([sys.executable, "-c", script], cols=36, rows=12)
    out = pty.wait_for(lambda b: b"INJECTED" in b).decode("utf-8", errors="replace")
    assert ("A" * 31 + "…") in out
    assert "雪" not in out
    # Escape sequence in text is rendered as plain characters, never as red ANSI SGR 31.
    assert "[31mINJECTED[0m" in out
    assert "\x1b[31m" not in out

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_no_byte_written_when_nothing_changed(spawn_pty):
    pty = spawn_pty(cols=48, rows=20)
    pty.wait_for(
        lambda b: (
            b"gh was not found." in b
            and b"Install GitHub CLI" in b
            and b"agent found on this host." in b
            and frame_ended(b, rows=20)
        )
    )
    pty.clear_buffer()

    # Left arrow on the home list changes nothing, so the cell diff is empty and zero bytes are written.
    pty.send(b"\x1b[D")
    assert pty.collect_for(0.15) == b""

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_old_python_notice_waits_for_key(spawn_pty):
    script = (
        "import importlib.util, sys; "
        f"spec = importlib.util.spec_from_file_location('gl', {str(GL_SCRIPT)!r}); "
        "gl = importlib.util.module_from_spec(spec); spec.loader.exec_module(gl); "
        "sys.exit(0 if gl.check_python_version((3, 9)) else 1)"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=12)
    pty.wait_for(lambda b: b"Greenlight needs Python 3.10 or later." in b)
    assert pty.proc.poll() is None
    pty.wait_raw()
    pty.send(b"q")
    assert pty.wait_exit() == 1
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_sigterm_during_old_python_wait_for_key_restores_tty(spawn_pty):
    script = (
        "import importlib.util, sys; "
        f"spec = importlib.util.spec_from_file_location('gl', {str(GL_SCRIPT)!r}); "
        "gl = importlib.util.module_from_spec(spec); spec.loader.exec_module(gl); "
        "sys.exit(0 if gl.check_python_version((3, 9)) else 1)"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=12)
    pty.wait_for(lambda b: b"Greenlight needs Python 3.10 or later." in b)
    pty.wait_raw()

    pty.send_signal(signal.SIGTERM)
    assert pty.wait_exit() == 1
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_key_flushed_before_its_read_does_not_block_the_wait(spawn_pty):
    # select says ready, then the key is gone: the first read finds nothing.
    script = (
        "import importlib.util, os, select, termios; "
        f"spec = importlib.util.spec_from_file_location('gl', {str(GL_SCRIPT)!r}); "
        "gl = importlib.util.module_from_spec(spec); spec.loader.exec_module(gl); "
        "real = select.select\n"
        "def flushed(r, w, x, *t):\n"
        "    out = real(r, w, x, *t)\n"
        "    if out[0] == [0]:\n"
        "        select.select = real; termios.tcflush(0, termios.TCIFLUSH); os.write(1, b'FLUSHED')\n"
        "    return out\n"
        "select.select = flushed\n"
        "gl.wait_for_key()\n"
        "print('DONE')\n"
    )
    pty = spawn_pty([sys.executable, "-c", script], cols=48, rows=12)
    pty.wait_raw()
    pty.send(b"a")
    pty.wait_for(lambda b: b"FLUSHED" in b)
    pty.send_signal(signal.SIGTERM)
    pty.wait_for(lambda b: b"DONE" in b)
    assert pty.wait_exit() == 0
