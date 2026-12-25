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
    """Wait for a single key press when attached to a terminal."""
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return
    if not os.isatty(fd):
        return
    try:
        import termios
        import tty
    except ImportError:
        sys.stdin.read(1)
        return
    saved = termios.tcgetattr(fd)
    try:
        tty.setraw(fd, termios.TCSADRAIN)
        os.read(fd, 1)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)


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
    if not check_python_version():
        return 1
    cmd = args[0] if args else "monitor"
    if cmd == "open":
        return cmd_open()
    if cmd == "monitor":
        bin_dir = os.path.dirname(os.path.abspath(__file__))
        if bin_dir not in sys.path:
            sys.path.insert(0, bin_dir)
        from greenlight.app import run_monitor

        return run_monitor(wait_for_key=wait_for_key)
    sys.stderr.write("Unknown command: " + cmd + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
