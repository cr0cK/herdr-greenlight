"""Full-screen Settings over an isolated terminal with stub commands."""

import json
from pathlib import Path

import pytest
from greenlight.config import config_path_from_env
from greenlight.manifest import read_manifest_version
from test_pty_prs import _write_exe
from test_settings_monitor import install_search

DOWN = b"\x1b[B"
LEFT = b"\x1b[D"
END = b"\x1b[F"


def click(x, y):
    return f"\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m".encode()


@pytest.mark.parametrize("pointer", [True, False])
def test_pty_settings_all_controls_and_back(spawn_pty, isolated_env, pointer):
    home = install_search(isolated_env)
    _write_exe(Path(isolated_env["PATH"]) / "claude", """print('{"result":"signed out"}')""")
    path = config_path_from_env(isolated_env)
    term = spawn_pty()
    term.wait_for(lambda b: b"River" in b and b"subscription" in b)
    term.clear_buffer()
    term.send(click(29, 2) if pointer else b"s")
    out = term.wait_for(lambda b: b"frost" in b)
    assert ("v" + read_manifest_version()).encode() in out

    def edit(key, value, keyboard, x, y):
        term.clear_buffer()
        term.send(click(x, y) if pointer else keyboard)
        term.wait_for(lambda _: path.exists() and json.loads(path.read_text()).get(key) == value)

    edit("hide_agents", ["claude"], b" ", 46, 7)
    edit("hide_agents", [], b"\r", 2, 6)
    edit("threshold", 85, DOWN + b"+", 48, 9)
    edit("threshold", 80, b"-", 37, 8)
    edit("order", ["acme", "avery"], DOWN + b"+", 45, 12)
    edit("order", ["avery", "acme"], b"-", 40, 15)
    edit("exclude", ["avery"], b" ", 20, 12)
    edit("exclude", [], b"\r", 6, 11)
    edit("exclude", ["avery/reed"], DOWN * 2 + b" ", 47, 16)
    term.clear_buffer()
    term.send(click(4, 2) if pointer else LEFT)
    out = term.wait_for(lambda b: b"Weave" in b)
    assert b"River" not in out
    assert (home / "log").read_text().count("list q=") == 2
    term.send(b"q")
    assert term.wait_exit() == 0


@pytest.mark.parametrize("pointer", [True, False])
def test_pty_settings_resize_restore_detail_or_empty_it(spawn_pty, isolated_env, pointer):
    install_search(isolated_env)
    path = config_path_from_env(isolated_env)
    term = spawn_pty(cols=48, rows=22)
    term.wait_for(lambda b: b"River" in b and b"agent found" in b)
    term.clear_buffer()
    term.send(click(6, 8) if pointer else b"\r")
    term.wait_for(lambda b: b"Open on GitHub" in b)
    term.clear_buffer()
    term.send(END)
    term.wait_for(lambda b: b"Finishing" in b)
    term.clear_buffer()
    term.send(b"s")
    term.wait_for(lambda b: b"frost" in b)
    term.clear_buffer()
    term.resize(120, 22)
    term.wait_for(lambda b: b"frost" in b and b"repositories" in b)
    term.clear_buffer()
    term.resize(48, 22)
    term.wait_for(lambda b: b"frost" in b)
    term.clear_buffer()
    term.send(click(4, 2) if pointer else b"\x1b")
    out = term.wait_for(lambda b: b"Finishing" in b)
    assert b"Open on GitHub" not in out
    term.clear_buffer()
    term.send(b"s")
    term.wait_for(lambda b: b"frost" in b)
    term.send(click(10, 11) if pointer else DOWN + b" ")
    term.wait_for(lambda _: path.exists() and json.loads(path.read_text())["exclude"] == ["avery"])
    term.clear_buffer()
    term.send(click(3, 2) if pointer else LEFT)
    out = term.wait_for(lambda b: b"Weave" in b)
    assert b"Description line" not in out and b"River" not in out
    term.send(b"\x03")
    assert term.wait_exit() == 0
