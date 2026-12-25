"""Pseudo-terminal acceptance tests running the real script and engine."""

from __future__ import annotations

import re
import signal
import sys

from conftest import BIN_DIR, GL_SCRIPT
from greenlight.ui.grid import ENTER_SCREEN, EXIT_SCREEN

SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")


def test_pty_restore_after_q(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    out = pty.wait_for(lambda b: b"Nothing to show yet." in b)
    assert ENTER_SCREEN in out
    assert b"Greenlight" in out
    assert b"Refresh" in out
    assert b"Settings" not in out

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert EXIT_SCREEN in bytes(pty.buf)


def test_pty_restore_after_ctrl_c(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"Nothing to show yet." in b)

    pty.send(b"\x03")
    assert pty.wait_exit() == 0
    assert EXIT_SCREEN in bytes(pty.buf)


def test_pty_restore_after_sigterm(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"Nothing to show yet." in b)

    pty.send_signal(signal.SIGTERM)
    assert pty.wait_exit() == 128 + signal.SIGTERM
    assert EXIT_SCREEN in bytes(pty.buf)


def test_pty_restore_after_sighup(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"Nothing to show yet." in b)

    pty.send_signal(signal.SIGHUP)
    assert pty.wait_exit() == 128 + signal.SIGHUP
    assert EXIT_SCREEN in bytes(pty.buf)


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
    pty.send(b" ")
    assert pty.wait_exit() == 1


def test_pty_both_arrow_forms_and_wheel_scroll(spawn_pty):
    script = (
        f"import sys\nsys.path.insert(0, {str(BIN_DIR)!r})\n"
        "from greenlight.events import KeyEvent, MouseEvent\n"
        "from greenlight.loop import run_loop\n"
        "from greenlight.ui import Header, Message, Page, Viewport\n"
        "class ScrollApp:\n"
        "    def __init__(self): self.off = 0\n"
        "    def on_start(self, ctx): pass\n"
        "    def on_stop(self): pass\n"
        "    def on_event(self, ev, ctx):\n"
        "        if isinstance(ev, KeyEvent):\n"
        "            if ev.key == 'q': ctx.quit(0)\n"
        "            elif ev.key == 'down': self.off += 1\n"
        "            elif ev.key == 'up': self.off = max(0, self.off - 1)\n"
        "        elif isinstance(ev, MouseEvent) and ev.kind == 'wheel_down': self.off += 1\n"
        "    def view(self, ctx):\n"
        "        items = [Message(f'{chr(65 + i % 26) * 4}{i:02d}') for i in range(30)]\n"
        "        return Page(header=Header(), narrow=Viewport(children=items, offset=self.off))\n"
        "sys.exit(run_loop(ScrollApp()))\n"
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


def test_pty_lone_esc_closes_plugin(spawn_pty):
    pty = spawn_pty(cols=48, rows=40)
    pty.wait_for(lambda b: b"Nothing to show yet." in b)

    pty.send(b"\x1b")
    assert pty.wait_exit() == 0
    assert EXIT_SCREEN in bytes(pty.buf)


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
    pty.wait_for(lambda b: b"IDLE" in b)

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


def test_pty_resize_across_100_columns(spawn_pty):
    pty = spawn_pty(cols=48, rows=20)
    narrow = pty.wait_for(lambda b: b"Nothing to show yet." in b)
    assert "│".encode() not in narrow

    pty.clear_buffer()
    pty.resize(120, 20)
    wide = pty.wait_for(lambda b: "│".encode() in b)
    assert b"Nothing to show yet." in wide

    pty.clear_buffer()
    pty.resize(48, 20)
    back = pty.wait_for(lambda b: b"Nothing to show yet." in b)
    assert "│".encode() not in back

    pty.send(b"q")
    assert pty.wait_exit() == 0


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
    min_ok = pty.wait_for(lambda b: b"Greenlight" in b and b"Refresh" in b and b"Nothing to show yet." in b)
    assert b"Too small" not in min_ok

    pty.send(b"q")
    assert pty.wait_exit() == 0


def test_pty_no_color(spawn_pty):
    pty = spawn_pty(cols=48, rows=20, extra_env={"NO_COLOR": "1"})
    out = pty.wait_for(lambda b: b"Nothing to show yet." in b).decode("utf-8", errors="replace")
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


def test_pty_no_byte_written_when_nothing_changed(spawn_pty):
    pty = spawn_pty(cols=48, rows=20)
    pty.wait_for(lambda b: b"Nothing to show yet." in b)
    pty.clear_buffer()

    # Pressing 'r' is a no-op in P1, so the cell diff is empty and zero bytes are written.
    pty.send(b"r")
    assert pty.collect_for(0.15) == b""

    pty.send(b"q")
    assert pty.wait_exit() == 0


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
    pty.send(b"q")
    assert pty.wait_exit() == 1
