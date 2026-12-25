#!/usr/bin/env python3
"""Entry point for the herdr-greenlight plugin.

Kept compatible with older Python 3 releases so an unsupported runtime still
prints the version requirement and waits for a key before closing the popup.
"""

import contextlib
import os
import subprocess
import sys

MIN_PYTHON = (3, 10)
OLD_PYTHON_MESSAGE = "Greenlight needs Python 3.10 or later."


def wait_for_key():
    """Wait for a single key press when attached to a terminal.

    Installs temporary stop-signal handlers before entering raw mode so SIGTERM,
    SIGHUP, or SIGINT interrupts the wait and restores terminal state.
    """
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return
    if not os.isatty(fd):
        return
    try:
        import select
        import signal
        import termios
        import tty
    except ImportError:
        sys.stdin.read(1)
        return

    wake_r = -1
    wake_w = -1
    prev_signals = {}
    saved_termios = None
    saved_blocking = None
    stopped = [False]

    def _on_stop(_signum, _frame):
        stopped[0] = True
        if wake_w >= 0:
            with contextlib.suppress(OSError):
                os.write(wake_w, b"\x00")

    try:
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_r, False)
        os.set_blocking(wake_w, False)

        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            try:
                prev = signal.getsignal(sig)
                signal.signal(sig, _on_stop)
                prev_signals[sig] = prev
            except (OSError, ValueError):
                pass

        with contextlib.suppress(OSError):
            saved_blocking = os.get_blocking(fd)

        try:
            saved_termios = termios.tcgetattr(fd)
            tty.setraw(fd, termios.TCSANOW)
            # The key can be flushed between select and read, which must not block then.
            os.set_blocking(fd, False)
        except (OSError, termios.error):
            return

        while not stopped[0]:
            try:
                ready, _, _ = select.select([fd, wake_r], [], [])
            except InterruptedError:
                continue
            except OSError:
                break
            if wake_r in ready or stopped[0]:
                break
            if fd in ready:
                try:
                    os.read(fd, 1)
                except BlockingIOError:
                    continue
                except OSError:
                    pass
                break
    finally:
        if saved_termios is not None:
            with contextlib.suppress(OSError, termios.error):
                termios.tcsetattr(fd, termios.TCSANOW, saved_termios)
        if saved_blocking is not None:
            with contextlib.suppress(OSError):
                os.set_blocking(fd, saved_blocking)
        for sig, prev in prev_signals.items():
            with contextlib.suppress(OSError, ValueError):
                signal.signal(sig, prev)
        for pipe_fd in (wake_r, wake_w):
            if pipe_fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(pipe_fd)


def check_python_version(version_info=None):
    """Return True if Python is supported, else print the notice and wait."""
    current = sys.version_info if version_info is None else version_info
    if tuple(current[:2]) >= MIN_PYTHON:
        return True
    sys.stdout.write(OLD_PYTHON_MESSAGE + "\n")
    sys.stdout.flush()
    wait_for_key()
    return False


def cmd_open():
    """Open the monitor popup pane via herdr."""
    plugin = os.environ.get("HERDR_PLUGIN_ID", "cr0ck.greenlight")
    argv = [
        os.environ.get("HERDR_BIN_PATH", "herdr"),
        "plugin",
        "pane",
        "open",
        "--plugin",
        plugin,
        "--entrypoint",
        "monitor",
        "--placement",
        "popup",
        "--width",
        "100%",
        "--height",
        "100%",
    ]
    return subprocess.run(argv).returncode


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    cmd = args[0] if args else "monitor"
    if cmd == "open":
        return cmd_open()
    if cmd == "monitor":
        # Check Python compatibility inside the popup TTY before importing the 3.10+ engine.
        if not check_python_version():
            return 1
        bin_dir = os.path.dirname(os.path.abspath(__file__))
        if bin_dir not in sys.path:
            sys.path.insert(0, bin_dir)
        from greenlight.app import run_monitor

        return run_monitor(wait_for_key=wait_for_key)
    sys.stderr.write("Unknown command: " + cmd + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
