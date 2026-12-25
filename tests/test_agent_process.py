"""Isolated group shutdown and sign-in detection."""

from __future__ import annotations

import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from conftest import GL_SCRIPT
from greenlight import process
from greenlight.agents import read_agent
from greenlight.config import Agent
from greenlight.process import ProcessTracker
from greenlight.quotas import Answer
from test_io import _pid_is_live
from test_pty_prs import _write_exe
from test_quotas import run


@pytest.mark.parametrize("fallback", [True, False])
@pytest.mark.parametrize("stream", ["stderr", "stdout"])
def test_signed_out_agy_blocks_both_openers(isolated_env, tmp_path, fallback, stream):
    path = Path(isolated_env["PATH"])
    for name in ("open", "xdg-open"):
        _write_exe(path / name, "open('launched','w').close()")
    state = Path(isolated_env["HERDR_PLUGIN_STATE_DIR"])
    if fallback:
        state.touch()
    body = f"""
import json,os,signal,subprocess,sys
guard=os.environ["PATH"].split(os.pathsep)[0]
assert os.path.dirname(guard){"!=" if fallback else "=="}{str(state)!r}
open('guard','w').write(guard)
for name in ('open','xdg-open'):
    subprocess.run([name,'about:blank'],check=True)
if {stream!r}=='stderr':
    print('waiting...',file=sys.stderr)
    print('Authentication REQUIRED!',file=sys.stderr,flush=True)
else:
    print(json.dumps({{'status':'ERROR','error':'not signed in'}}),flush=True)
signal.pause()
"""
    assert run(isolated_env, "agy", body) == Answer("unavailable", "Not signed in. Run agy and sign in.")
    home = Path(isolated_env["HOME"])
    assert not (home / "launched").exists()
    assert not Path((home / "guard").read_text()).exists()


def test_agy_never_starts_without_guard(monkeypatch, isolated_env):
    def denied(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr("greenlight.agents.tempfile.TemporaryDirectory", denied)
    assert run(isolated_env, "agy", "open('ran','w').close()") == Answer("failed", "could not start: denied")
    assert not (Path(isolated_env["HOME"]) / "ran").exists()


def group(env, kind, *, exit_parent=False):
    return _write_exe(
        Path(env["PATH"]) / kind,
        f"""
import os,signal,sys,json
reader,writer=os.pipe()
if os.fork()==0:
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
    with open('child','w') as f:
        print(os.getpid(),file=f)
    os.write(writer,b'1')
    signal.pause()
os.read(reader,1)
with open('parent','w') as f:
    print(os.getpid(),file=f)
if {exit_parent!r}:
    print(json.dumps({{"is_error":True,"result":"done"}}))
else:
    signal.pause()
""",
    )


def assert_dead(home):
    for name in ("parent", "child"):
        pid = int((home / name).read_text())
        deadline = time.monotonic() + 3
        while _pid_is_live(pid) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not _pid_is_live(pid)


@pytest.mark.parametrize("kind", ["claude", "codex", "agy"])
def test_agent_timeout_stops_grandchild(kind, isolated_env, monkeypatch):
    path = group(isolated_env, kind)
    exchange = process._exchange

    def when_ready(*args):
        # Start the timeout only once the grandchild is ignoring SIGTERM.
        ready = Path(isolated_env["HOME"]) / "parent"
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists()
        return exchange(*args)

    monkeypatch.setattr(process, "_exchange", when_ready)
    answer = read_agent(Agent(kind, kind), str(path), ProcessTracker(kill_grace_s=0.1), isolated_env, None, timeout=0.1)
    assert answer == Answer("failed", "timed out")
    assert_dead(Path(isolated_env["HOME"]))


def test_exited_parent_with_inherited_pipes(isolated_env):
    path = group(isolated_env, "claude", exit_parent=True)
    answer = read_agent(
        Agent("claude", "claude"), str(path), ProcessTracker(kill_grace_s=0.15), isolated_env, None, timeout=3
    )
    assert answer == Answer("failed", "done")
    assert_dead(Path(isolated_env["HOME"]))


@pytest.mark.parametrize("close", ["q", "hangup"])
def test_agent_group_on_quit_and_tab_close(spawn_pty, isolated_env, close):
    home = Path(isolated_env["HOME"])
    group(isolated_env, "agy")
    pty = spawn_pty([sys.executable, str(GL_SCRIPT), "monitor"], cols=48, rows=30)
    pty.wait_for(
        lambda data: (
            b"Antigravity" in data
            and all((home / name).exists() and (home / name).stat().st_size for name in ("parent", "child"))
        )
    )
    if close == "q":
        pty.send(b"q")
        assert pty.wait_exit() == 0
    else:
        pty.close_master()
        assert pty.proc.wait(timeout=8) in (0, 128 + signal.SIGHUP)
    assert_dead(home)
    assert not list(Path(isolated_env["HERDR_PLUGIN_STATE_DIR"]).glob("greenlight-*"))


def test_guard_stays_until_late_spawn_is_reaped(monkeypatch, isolated_env):
    tracker = ProcessTracker(kill_grace_s=0.1)
    original = subprocess.Popen
    guards = []
    stopping = threading.Event()
    spawned = threading.Event()
    seen = []

    def delayed(*args, **kwargs):
        proc = original(*args, **kwargs)
        processes.append(proc)
        guards.append(Path(kwargs["env"]["PATH"].split(":")[0]))
        spawned.set()
        assert stopping.wait(5)
        return proc

    def stop():
        assert spawned.wait(5)
        tracker.stop_all()

    wait = tracker._cond.wait
    cleanup = tempfile.TemporaryDirectory.cleanup

    def waiting(timeout=None):
        if tracker._stopped and tracker._spawning:
            stopping.set()
        return wait(timeout)

    def cleaned(directory):
        seen.append(processes[0].poll() is not None)
        cleanup(directory)

    processes = []
    monkeypatch.setattr("greenlight.process.subprocess.Popen", delayed)
    monkeypatch.setattr(tracker._cond, "wait", waiting)
    monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", cleaned)
    path = _write_exe(Path(isolated_env["PATH"]) / "agy", "import signal\nsignal.pause()")
    worker = threading.Thread(target=read_agent, args=(Agent("agy", "agy"), str(path), tracker, isolated_env, None))
    closer = threading.Thread(target=stop)
    worker.start()
    closer.start()
    closer.join(5)
    worker.join(5)
    assert not closer.is_alive() and not worker.is_alive()
    assert seen == [True] and not guards[0].exists()
