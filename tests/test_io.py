"""I/O integration tests with stub gh, stub browser, private store, and process groups."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

from greenlight.app import MonitorApp, _CachePayload, _FetchPayload
from greenlight.browser import open_url
from greenlight.config import Config, ConfigResult
from greenlight.events import KeyEvent, MouseEvent, ResizeEvent, TargetEvent, TaskResult
from greenlight.gh import FetchResult, active_gh_user, fetch_pull_requests
from greenlight.loop import LoopContext
from greenlight.process import ProcessTracker
from greenlight.prs import CheckSummary, PrSnapshot, PullRequest
from greenlight.store import SnapshotWriter, load_pr_snapshot, save_pr_snapshot
from greenlight.ui import Grid, HitTarget
from screen_dump import MOCK_NOW, sample_snapshot


def _write_exe(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_gh_stub(bin_dir: Path, script_body: str) -> dict[str, str]:
    _write_exe(bin_dir / "gh", script_body)
    return {"PATH": str(bin_dir)}


class _StubTerm:
    no_color = False

    def wake(self) -> None:
        pass


class _RecordingCtx(LoopContext):
    def __init__(self, cols: int = 48, rows: int = 40) -> None:
        super().__init__(_StubTerm(), cols, rows)  # type: ignore[arg-type]
        self.submitted: list[tuple[str, object]] = []

    def submit(self, key: str, fn) -> None:  # type: ignore[override]
        self.submitted.append((key, fn))


def _pid_is_live(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat_file = Path(f"/proc/{pid}/stat")
    try:
        # macOS has no /proc.
        text = stat_file.read_text(encoding="utf-8", errors="ignore") if stat_file.is_file() else ""
    except (FileNotFoundError, ProcessLookupError):
        # The process was reaped since the check above.
        return False
    # Format: "<pid> (<comm>) <state> ..."; Z means dead zombie waiting for PID 1 reap.
    rparen = text.rfind(")")
    return not (rparen >= 0 and text[rparen + 2 : rparen + 3] == "Z")


def test_gh_timeout_kills_process_group(tmp_path: Path):
    pid_file = tmp_path / "grandchild.pid"
    # Grandchild ignores SIGTERM to verify SIGKILL follows after the grace period.
    env = _make_gh_stub(
        tmp_path / "bin",
        f"""
import subprocess, sys, time
child = subprocess.Popen(
    [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"]
)
with open({str(pid_file)!r}, "w") as fh:
    fh.write(str(child.pid))
time.sleep(60)
""",
    )
    tracker = ProcessTracker(kill_grace_s=0.25)
    res = fetch_pull_requests(tracker, author="@me", exclude=(), env=env, timeout=0.35)
    assert res.snapshot is None
    assert res.error == "Could not reach GitHub."

    assert pid_file.is_file()
    gc_pid = int(pid_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 2.0
    while _pid_is_live(gc_pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not _pid_is_live(gc_pid), f"grandchild {gc_pid} survived timeout"


def test_partial_data_with_exit_code_1_via_stub_gh(tmp_path: Path):
    payload = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 2,
                "nodes": [
                    None,
                    {
                        "__typename": "PullRequest",
                        "number": 77,
                        "title": "Surviving PR",
                        "url": "https://github.com/avery/reed/pull/77",
                        "isDraft": False,
                        "updatedAt": "2026-12-24T11:50:00Z",
                        "body": "Hello",
                        "headRefName": "feat/ok",
                        "baseRefName": "main",
                        "additions": 3,
                        "deletions": 1,
                        "author": {"login": "avery"},
                        "repository": {"name": "reed", "nameWithOwner": "avery/reed", "owner": {"login": "avery"}},
                        "labels": {"totalCount": 0, "nodes": []},
                        "commits": {"nodes": [{"commit": {"statusCheckRollup": None}}]},
                    },
                ],
            },
        },
        "errors": [{"type": "FORBIDDEN", "path": ["search", "nodes", 0], "message": "Repository refused"}],
    }
    env = _make_gh_stub(
        tmp_path / "bin",
        f"import json, sys\nprint(json.dumps({payload!r}))\nprint('GraphQL error', file=sys.stderr)\nsys.exit(1)\n",
    )
    tracker = ProcessTracker()
    res = fetch_pull_requests(tracker, author="@me", exclude=(), env=env, now=MOCK_NOW)
    assert res.error is None
    assert res.snapshot is not None
    assert [p.number for p in res.snapshot.prs] == [77]


def test_answer_without_list_keeps_previous(tmp_path: Path):
    env = _make_gh_stub(
        tmp_path / "bin",
        'import sys\nprint(\'{"errors":[{"message":"Something broke"}]}\')\nsys.exit(1)\n',
    )
    app = MonitorApp(env=env, now_fn=lambda: MOCK_NOW, initial_snapshot=sample_snapshot(), auto_fetch=False)
    ctx = _RecordingCtx(48, 40)
    app.request_refresh(ctx)
    assert len(ctx.submitted) == 1
    _, fn = ctx.submitted[0]
    payload = fn()  # type: ignore[operator]
    app.on_event(TaskResult(key="pr_fetch", value=payload), ctx)
    # Previous list stays while error message is shown above it.
    assert len(app._ordered_prs) == 11
    assert app._pr_error == "gh failed: Something broke"


def test_other_gh_account_ignores_kept_list(tmp_path: Path):
    state_dir = tmp_path / "state"
    snap = sample_snapshot()
    assert save_pr_snapshot(state_dir, snap) is True

    env = _make_gh_stub(
        tmp_path / "bin",
        "import sys\nif sys.argv[1:3] == ['config', 'get']:\n    print('blair')\n    sys.exit(0)\nsys.exit(1)\n",
    )
    tracker = ProcessTracker()
    assert active_gh_user(tracker, env=env) == "blair"
    assert load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="blair") is None
    assert load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery") is not None


def test_gh_token_ignores_kept_list(tmp_path: Path):
    env_gh = _make_gh_stub(
        tmp_path / "bin",
        "import sys\nprint('avery')\nsys.exit(0)\n",
    )
    tracker = ProcessTracker()
    assert active_gh_user(tracker, env={**env_gh, "GH_TOKEN": "tok-1"}) is None
    assert active_gh_user(tracker, env={**env_gh, "GITHUB_TOKEN": "tok-2"}) is None
    assert active_gh_user(tracker, env=env_gh) == "avery"


def test_kept_list_shown_before_answer_and_dropped_when_exclude_changes(tmp_path: Path):
    state_dir = tmp_path / "state"
    snap = sample_snapshot()
    assert save_pr_snapshot(state_dir, snap) is True

    env = {
        **_make_gh_stub(
            tmp_path / "bin",
            "import sys\nif sys.argv[1:3] == ['config', 'get']:\n    print('avery')\n    sys.exit(0)\nsys.exit(1)\n",
        ),
        "HERDR_PLUGIN_STATE_DIR": str(state_dir),
    }

    app = MonitorApp(env=env, now_fn=lambda: MOCK_NOW, auto_fetch=True)
    ctx = _RecordingCtx(48, 40)
    app.on_start(ctx)
    # Cache read runs in the background so on_start never blocks; delivering it shows the kept list
    # before the GraphQL fetch returns.
    cache_tasks = [(k, fn) for k, fn in ctx.submitted if k.startswith("load_cache:")]
    fetch_tasks = [(k, fn) for k, fn in ctx.submitted if k.startswith("pr_fetch:")]
    assert len(cache_tasks) == 1 and len(fetch_tasks) == 1
    cache_key, cache_fn = cache_tasks[0]
    app.on_event(TaskResult(key=cache_key, value=cache_fn()), ctx)  # type: ignore[operator]
    assert len(app._ordered_prs) == 11
    assert app.is_refreshing is True

    # Asking for another refresh while one with same author/exclude is running joins it.
    app.request_refresh(ctx)
    assert len([k for k, _ in ctx.submitted if k.startswith("pr_fetch:")]) == 1
    assert app._fetch_in_flight is not None
    old_token = app._fetch_in_flight[0]

    # Changing exclude drops the in-flight read and starts a fresh one.
    new_cfg = ConfigResult(config=Config(author="@me", exclude=("acme",)))
    app.apply_config(new_cfg, ctx)
    assert len([k for k, _ in ctx.submitted if k.startswith("pr_fetch:")]) == 2
    assert app._ordered_prs == []

    # Arriving answer from the dropped read is neither shown nor kept.
    stale_snap = sample_snapshot()
    app.on_event(
        TaskResult(
            key=f"pr_fetch:{old_token}",
            value=_FetchPayload(token=old_token, result=FetchResult(snapshot=stale_snap)),
        ),
        ctx,
    )
    assert app._ordered_prs == []
    app.on_stop()


def test_detail_gone_on_refresh():
    snap = sample_snapshot()
    app = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx = _RecordingCtx(48, 40)
    ctx.frame = app.view(ctx).render(Grid(48, 40))

    # Open detail of PR #284 and scroll down.
    app._narrow_page = "detail"
    app._detail_pr = app._pr_by_id["avery/reed#284"]
    ctx.frame = app.view(ctx).render(Grid(48, 40))
    app._detail_scroll.step(3, ctx.frame.region("detail"))
    scroll_before = app._detail_scroll.offset
    assert scroll_before == 3

    # Refresh arrives without PR #284: detail stays on #284 with gone warning and same scroll.
    without_284 = PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW,
        total_count=len(snap.prs) - 1,
        prs=tuple(pr for pr in snap.prs if pr.id != "avery/reed#284"),
    )
    app._apply_snapshot(without_284, layout="narrow")
    assert app._detail_gone is True
    assert app._detail_pr is not None and app._detail_pr.id == "avery/reed#284"
    assert app._selected_id == "avery/reed#281"
    assert app._detail_scroll.offset == scroll_before


def test_store_files_readable_by_user_alone(tmp_path: Path):
    state_dir = tmp_path / "state"
    assert save_pr_snapshot(state_dir, sample_snapshot()) is True
    dir_mode = stat.S_IMODE(state_dir.stat().st_mode)
    file_mode = stat.S_IMODE((state_dir / "prs.json").stat().st_mode)
    assert dir_mode == 0o700
    assert file_mode == 0o600


def test_store_two_writers_at_once(tmp_path: Path):
    state_dir = tmp_path / "state"
    snap_a = sample_snapshot()
    snap_b = PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW + 10,
        total_count=1,
        prs=(
            PullRequest(
                owner="avery",
                repo="reed",
                number=999,
                title="Writer B",
                url="https://github.com/avery/reed/pull/999",
                is_draft=False,
                updated_at="2026-12-24T12:00:00Z",
                author="avery",
                head_ref="b",
                base_ref="main",
                additions=1,
                deletions=0,
                labels=(),
                total_labels=0,
                checks=CheckSummary("none"),
                body="B" * 4000,
            ),
        ),
    )

    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def _writer(snap: PrSnapshot) -> None:
        try:
            barrier.wait(timeout=2.0)
            for _ in range(25):
                assert save_pr_snapshot(state_dir, snap) is True
                loaded = load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery")
                assert loaded is not None
                assert loaded.total_count in (1, 11)
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_writer, args=(snap_a,))
    t2 = threading.Thread(target=_writer, args=(snap_b,))
    t1.start()
    t2.start()
    t1.join(timeout=10.0)
    t2.join(timeout=10.0)
    assert errors == []

    # Final file is valid JSON, owner-only, with no leftover temp files.
    files = sorted(p.name for p in state_dir.iterdir())
    assert files == ["prs.json"]
    raw = json.loads((state_dir / "prs.json").read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert stat.S_IMODE((state_dir / "prs.json").stat().st_mode) == 0o600


def test_browser_launcher_linux_and_macos(tmp_path: Path):
    log = tmp_path / "opened.txt"
    bin_dir = tmp_path / "bin"
    _write_exe(
        bin_dir / "xdg-open",
        f"import sys\nopen({str(log)!r}, 'a').write(sys.argv[1] + '\\n')\nsys.exit(0)\n",
    )
    _write_exe(
        bin_dir / "open",
        f"import sys\nopen({str(log)!r}, 'a').write('MAC:' + sys.argv[1] + '\\n')\nsys.exit(0)\n",
    )

    url = "https://github.com/avery/reed/pull/284"
    # Linux with DISPLAY succeeds.
    assert open_url(url, env={"PATH": str(bin_dir), "DISPLAY": ":0"}, platform="linux") is True
    # Linux with WAYLAND_DISPLAY succeeds.
    assert open_url(url, env={"PATH": str(bin_dir), "WAYLAND_DISPLAY": "wayland-0"}, platform="linux") is True
    # Linux without display fails.
    assert open_url(url, env={"PATH": str(bin_dir)}, platform="linux") is False
    # Missing binary fails.
    assert open_url(url, env={"PATH": str(tmp_path / "empty"), "DISPLAY": ":0"}, platform="linux") is False
    # Non-http(s) scheme rejected.
    assert open_url("javascript:alert(1)", env={"PATH": str(bin_dir), "DISPLAY": ":0"}, platform="linux") is False
    # macOS uses `open` even without DISPLAY.
    assert open_url(url, env={"PATH": str(bin_dir)}, platform="darwin") is True

    # Failing launcher returns False.
    fail_bin = tmp_path / "fail-bin"
    _write_exe(fail_bin / "xdg-open", "import sys\nsys.exit(3)\n")
    assert open_url(url, env={"PATH": str(fail_bin), "DISPLAY": ":0"}, platform="linux") is False

    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines == [url, url, f"MAC:{url}"]


def test_process_tracker_stop_all_waits_for_in_flight_spawn_no_orphan(monkeypatch):
    # closing during process creation must never return before the spawned process is terminated.
    tracker = ProcessTracker(kill_grace_s=0.2)
    real_popen = subprocess.Popen
    spawned: list[subprocess.Popen[bytes]] = []
    spawn_started = threading.Event()
    allow_popen_return = threading.Event()
    stop_finished = threading.Event()
    order: list[str] = []

    def _slow_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        spawned.append(proc)
        order.append("child_started")
        spawn_started.set()
        allow_popen_return.wait(timeout=5.0)
        return proc

    monkeypatch.setattr("greenlight.process.subprocess.Popen", _slow_popen)

    run_result: list[object] = []
    worker = threading.Thread(
        target=lambda: run_result.append(
            tracker.run([sys.executable, "-c", "import time; time.sleep(60)"], timeout=10)
        ),
        daemon=True,
    )
    try:
        worker.start()
        assert spawn_started.wait(timeout=2.0)

        def _do_stop() -> None:
            tracker.stop_all()
            order.append("stop_all_returned")
            stop_finished.set()

        stopper = threading.Thread(target=_do_stop, daemon=True)
        stopper.start()

        # Wait until stop_all has marked stopped (proving stop_all is executing concurrently with Popen).
        deadline = time.monotonic() + 2.0
        while not tracker._stopped and time.monotonic() < deadline:
            time.sleep(0.005)
        assert tracker._stopped

        # stop_all must wait for the in-flight Popen to register and die rather than returning early.
        assert not stop_finished.is_set()
        allow_popen_return.set()

        assert stop_finished.wait(timeout=3.0)
        worker.join(timeout=3.0)
        assert len(spawned) == 1
        proc = spawned[0]
        assert not _pid_is_live(proc.pid), f"spawned child {proc.pid} was still alive after stop_all returned"
        assert order == ["child_started", "stop_all_returned"]
    finally:
        allow_popen_return.set()
        for proc in spawned:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=1.0)


def test_process_tracker_never_holds_lock_during_termination(tmp_path: Path):
    # A second run() call must not block for the kill_grace_s termination window.
    tracker = ProcessTracker(kill_grace_s=1.5)
    ready_file = tmp_path / "child-ready"
    ready_tmp = tmp_path / "child-ready.tmp"

    def _run_ignorer() -> None:
        script = (
            "import os, signal, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"open({str(ready_tmp)!r}, 'w').write('ok'); "
            f"os.replace({str(ready_tmp)!r}, {str(ready_file)!r}); "
            "time.sleep(60)"
        )
        tracker.run([sys.executable, "-c", script], timeout=10.0)

    # Wait until the child has installed its SIGTERM-ignore handler and signaled readiness.
    worker = threading.Thread(target=_run_ignorer, daemon=True)
    worker.start()
    deadline = time.monotonic() + 5.0
    while (not ready_file.is_file() or not tracker._active) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready_file.is_file() and tracker._active

    stop_done = threading.Event()

    def _do_stop() -> None:
        tracker.stop_all()
        stop_done.set()

    stopper = threading.Thread(target=_do_stop, daemon=True)
    stopper.start()
    deadline = time.monotonic() + 2.0
    while not tracker._stopped and time.monotonic() < deadline:
        time.sleep(0.005)
    assert tracker._stopped

    t0 = time.monotonic()
    res = tracker.run([sys.executable, "-c", "pass"], timeout=1.0)
    elapsed = time.monotonic() - t0
    assert res.cancelled is True
    assert not stop_done.is_set(), "termination finished before grace period; test did not exercise lock contention"
    assert elapsed < 0.3, f"run() blocked for {elapsed:.3f}s while stop_all was terminating"
    assert stop_done.wait(timeout=4.0)
    stopper.join(timeout=4.0)
    worker.join(timeout=4.0)


def test_store_malformed_cache_file_returns_none(tmp_path: Path):
    # Malformed prs.json on disk (unhashable status, lone surrogate, unsupported timestamp, bad JSON) counts as absent.
    state_dir = tmp_path / "state"
    assert save_pr_snapshot(state_dir, sample_snapshot()) is True
    base = json.loads((state_dir / "prs.json").read_text(encoding="utf-8"))

    for mutate in (
        lambda d: d["prs"][0]["checks"].__setitem__("status", []),
        lambda d: d["prs"][0].__setitem__("title", "\ud800"),
        lambda d: d["prs"][0].__setitem__("updated_at", "0001-01-01T00:00:00Z"),
    ):
        corrupt = json.loads(json.dumps(base))
        mutate(corrupt)
        (state_dir / "prs.json").write_text(json.dumps(corrupt), encoding="utf-8")
        assert load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery") is None

    (state_dir / "prs.json").write_text("{corrupt", encoding="utf-8")
    assert load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery") is None


def test_snapshot_writer_close_never_waits_for_a_stuck_disk(tmp_path: Path, monkeypatch):
    # With the disk stuck in fsync(), closing makes no disk call of its own, which could be stuck as well.
    import greenlight.store as store_mod

    state_dir = tmp_path / "state"
    snap_old = sample_snapshot(fetched_ago_s=300)
    assert save_pr_snapshot(state_dir, snap_old) is True

    in_fsync = threading.Event()
    release_fsync = threading.Event()
    unlinked_by: list[threading.Thread] = []
    real_unlink = Path.unlink

    def _stuck_fsync(fd: int) -> None:
        in_fsync.set()
        release_fsync.wait(timeout=10.0)

    def _recorded_unlink(self: Path, missing_ok: bool = False) -> None:
        unlinked_by.append(threading.current_thread())
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(store_mod.os, "fsync", _stuck_fsync)
    monkeypatch.setattr(Path, "unlink", _recorded_unlink)
    writer = SnapshotWriter(state_dir, close_timeout_s=0.05)
    try:
        writer.schedule(sample_snapshot(fetched_ago_s=10))
        assert in_fsync.wait(timeout=5.0)
        writer.close()
        assert not release_fsync.is_set() and writer._thread is not None and writer._thread.is_alive()
        assert threading.current_thread() not in unlinked_by
        loaded = load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery")
        assert loaded is not None and loaded.fetched_at == snap_old.fetched_at
    finally:
        release_fsync.set()
        if writer._thread is not None:
            writer._thread.join(timeout=5.0)


def test_store_write_removes_temporary_files_of_a_process_that_ended(tmp_path: Path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    stale, recent, other = (state_dir / n for n in (".prs.json.aa.tmp", ".prs.json.bb.tmp", ".notes.json.cc.tmp"))
    for path in (stale, recent, other):
        path.write_text("{", encoding="utf-8")
    for path in (stale, other):
        os.utime(path, (time.time() - 3600, time.time() - 3600))

    assert save_pr_snapshot(state_dir, sample_snapshot(fetched_ago_s=10)) is True
    # The recent one can belong to a second screen that is writing now.
    assert sorted(p.name for p in state_dir.iterdir()) == [".notes.json.cc.tmp", ".prs.json.bb.tmp", "prs.json"]


def test_snapshot_writer_async_coalescing_last_write_wins_and_close(tmp_path: Path):
    # schedule returns immediately, newer snapshots supersede pending ones, close finishes cleanly.
    state_dir = tmp_path / "state"
    snap1 = sample_snapshot(fetched_ago_s=300)
    snap2 = sample_snapshot(fetched_ago_s=200)
    snap3 = sample_snapshot(fetched_ago_s=100)

    first_started = threading.Event()
    release_first = threading.Event()
    written_ts: list[float] = []

    def _slow_writer(directory: Path | None, snapshot: PrSnapshot) -> bool:
        if not first_started.is_set():
            first_started.set()
            release_first.wait(timeout=5.0)
        written_ts.append(snapshot.fetched_at)
        return save_pr_snapshot(directory, snapshot)

    writer = SnapshotWriter(state_dir, writer=_slow_writer)
    t0 = time.monotonic()
    writer.schedule(snap1)
    assert time.monotonic() - t0 < 1.0
    assert first_started.wait(timeout=2.0)

    # While snap1 is writing, schedule snap2 and snap3 -> snap2 is superseded, snap3 wins.
    writer.schedule(snap2)
    writer.schedule(snap3)
    release_first.set()

    # Closing waits for the in-flight and final pending write to finish cleanly.
    writer.close(timeout=3.0)
    assert written_ts == [snap1.fetched_at, snap3.fetched_at]
    loaded = load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery")
    assert loaded is not None and loaded.fetched_at == snap3.fetched_at

    # If a write is still blocked when close times out, the previous file on disk remains whole.
    stuck_started = threading.Event()
    release_stuck = threading.Event()

    def _stuck_writer(directory: Path | None, snapshot: PrSnapshot) -> bool:
        stuck_started.set()
        release_stuck.wait(timeout=5.0)
        return save_pr_snapshot(directory, snapshot)

    writer2 = SnapshotWriter(state_dir, writer=_stuck_writer, close_timeout_s=0.05)
    writer2.schedule(sample_snapshot(fetched_ago_s=10))
    assert stuck_started.wait(timeout=2.0)
    writer2.close()
    try:
        still_whole = load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery")
        assert still_whole is not None and still_whole.fetched_at == snap3.fetched_at
    finally:
        release_stuck.set()


def test_app_reuses_parsed_markdown_across_redraws(monkeypatch):
    # MonitorApp must parse each PR body once, not on every redraw.
    import greenlight.app as app_mod

    parse_calls = 0
    real_parse = app_mod.parse_markdown

    def _counting_parse(body, *args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return real_parse(body, *args, **kwargs)

    monkeypatch.setattr(app_mod, "parse_markdown", _counting_parse)
    app = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=sample_snapshot(), auto_fetch=False)
    ctx = _RecordingCtx(120, 40)
    for _ in range(5):
        ctx.frame = app.view(ctx).render(Grid(120, 40))
    assert parse_calls == 1


def test_app_refresh_during_too_small_preserves_open_detail_and_wide_focus_pins_first():
    # refresh during Too small must keep open narrow detail intact.
    snap = sample_snapshot()
    app = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx = _RecordingCtx(48, 14)
    app.on_start(ctx)
    ctx.frame = app.view(ctx).render(Grid(48, 14))
    app.on_event(KeyEvent("enter"), ctx)
    assert app._narrow_page == "detail" and app._detail_pr is not None and app._detail_pr.number == 284

    ctx.cols, ctx.rows = 35, 14
    app.on_event(ResizeEvent(35, 14), ctx)
    app._apply_snapshot(snap, layout="too_small")

    ctx.cols, ctx.rows = 48, 14
    app.on_event(ResizeEvent(48, 14), ctx)
    g = Grid(48, 14)
    ctx.frame = app.view(ctx).render(g)
    assert app._narrow_page == "detail"
    assert app._detail_pr is not None and app._detail_pr.number == 284
    assert "reed #284" in g.plain_rows()[1]

    # wide detail focused before first result pins first PR once it arrives.
    app2 = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, auto_fetch=False)
    ctx2 = _RecordingCtx(120, 20)
    app2.on_start(ctx2)
    ctx2.frame = app2.view(ctx2).render(Grid(120, 20))
    app2.on_event(KeyEvent("enter"), ctx2)
    assert app2._wide_focus == "detail" and app2._detail_pr is None

    app2._apply_snapshot(snap, layout="wide")
    assert app2._detail_pr is not None and app2._detail_pr.number == 284

    # Removing #284 on the next refresh keeps #284 pinned under gone warning instead of switching to #281.
    without_284 = PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW,
        total_count=len(snap.prs) - 1,
        prs=tuple(pr for pr in snap.prs if pr.id != "avery/reed#284"),
    )
    app2._apply_snapshot(without_284, layout="wide")
    assert app2._detail_pr is not None and app2._detail_pr.number == 284
    assert app2._detail_gone is True


def test_app_stale_fetch_exception_does_not_cancel_current_fetch():
    # exception from a superseded worker must not cancel the active fetch or set _pr_error.
    app = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, auto_fetch=True)
    ctx = _RecordingCtx(48, 40)
    app.on_start(ctx)
    discovery = ctx.submitted.pop(0)[0]
    assert discovery.startswith("discover:") and len(ctx.submitted) == 1
    old_key, _ = ctx.submitted[0]

    # Change exclude -> supersedes first fetch and starts second fetch.
    app.apply_config(ConfigResult(config=Config(author="@me", exclude=("acme",))), ctx)
    assert len(ctx.submitted) == 2
    new_key, _ = ctx.submitted[1]
    assert app._fetch_in_flight is not None
    new_token = app._fetch_in_flight[0]

    # Deliver old worker's exception -> must be ignored completely!
    app.on_event(TaskResult(key=old_key, error=ValueError("old")), ctx)
    assert app._pr_error is None
    assert app._fetch_in_flight is not None and app._fetch_in_flight[0] == new_token

    # Deliver new worker's snapshot -> applied cleanly!
    snap = sample_snapshot()
    app.on_event(TaskResult(key=new_key, value=_FetchPayload(token=new_token, result=FetchResult(snapshot=snap))), ctx)
    assert app._pr_error is None
    assert len(app._ordered_prs) == 11


def test_app_refresh_applies_before_slow_disk_write(tmp_path: Path, monkeypatch):
    # refresh displays snapshot immediately off the event loop even when disk write blocks.
    state_dir = tmp_path / "state"
    write_started = threading.Event()
    allow_write = threading.Event()

    def _blocking_save(directory: Path | None, snapshot: PrSnapshot) -> bool:
        write_started.set()
        allow_write.wait(timeout=5.0)
        return save_pr_snapshot(directory, snapshot)

    monkeypatch.setattr("greenlight.store.save_pr_snapshot", _blocking_save)
    app = MonitorApp(
        env={"HERDR_PLUGIN_STATE_DIR": str(state_dir)},
        now_fn=lambda: MOCK_NOW,
        auto_fetch=True,
    )
    ctx = _RecordingCtx(48, 40)
    app.on_start(ctx)
    fetch_key, _ = next((k, fn) for k, fn in ctx.submitted if k.startswith("pr_fetch"))
    assert app._fetch_in_flight is not None
    token = app._fetch_in_flight[0]

    t0 = time.monotonic()
    app.on_event(
        TaskResult(key=fetch_key, value=_FetchPayload(token=token, result=FetchResult(snapshot=sample_snapshot()))),
        ctx,
    )
    elapsed = time.monotonic() - t0
    try:
        assert elapsed < 1.0, f"event loop blocked for {elapsed:.3f}s on snapshot write"
        assert len(app._ordered_prs) == 11
        assert write_started.wait(timeout=2.0)
    finally:
        allow_write.set()
        app.on_stop()
    assert load_pr_snapshot(state_dir, author="@me", exclude=(), active_login="avery") is not None


def test_app_detail_scroll_survives_resize_and_gone_warning_and_resets_on_new_pr():
    # scrolling to `2. Run :split` at 48x14 keeps it at row 4 on 120x14 resize and gone warning.
    snap = sample_snapshot()
    app = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx = _RecordingCtx(48, 14)
    app.on_start(ctx)
    ctx.frame = app.view(ctx).render(Grid(48, 14))
    app.on_event(KeyEvent("enter"), ctx)
    ctx.frame = app.view(ctx).render(Grid(48, 14))

    # Scroll down until "2. Run :split" is the top row of the detail viewport (row 4 of grid).
    for _ in range(40):
        g = Grid(48, 14)
        ctx.frame = app.view(ctx).render(g)
        if "2. Run :split" in g.plain_rows()[4]:
            break
        app.on_event(KeyEvent("down"), ctx)
    assert "2. Run :split" in g.plain_rows()[4]

    # Resize 48x14 -> 120x14 (inserts wide Heading + reflows earlier paragraph).
    ctx.cols, ctx.rows = 120, 14
    app.on_event(ResizeEvent(120, 14), ctx)
    g_wide = Grid(120, 14)
    ctx.frame = app.view(ctx).render(g_wide)
    assert "2. Run :split" in g_wide.plain_rows()[4][60:]

    # Refresh removes #284 (inserts gone warning above Title) -> keeps exact line!
    without_284 = PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW,
        total_count=len(snap.prs) - 1,
        prs=tuple(pr for pr in snap.prs if pr.id != "avery/reed#284"),
    )
    app._apply_snapshot(without_284, layout="wide")
    g_gone = Grid(120, 14)
    ctx.frame = app.view(ctx).render(g_gone)
    assert "2. Run :split" in g_gone.plain_rows()[4][60:]

    # at 48x14, open #284, End, Left, Down (#281), widen to 120x14 -> #281 starts at offset 0.
    app2 = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx2 = _RecordingCtx(48, 14)
    app2.on_start(ctx2)
    ctx2.frame = app2.view(ctx2).render(Grid(48, 14))
    app2.on_event(KeyEvent("enter"), ctx2)
    ctx2.frame = app2.view(ctx2).render(Grid(48, 14))
    app2.on_event(KeyEvent("end"), ctx2)
    ctx2.frame = app2.view(ctx2).render(Grid(48, 14))
    assert app2._detail_scroll.offset > 0
    app2.on_event(KeyEvent("left"), ctx2)
    app2.on_event(KeyEvent("down"), ctx2)
    ctx2.cols, ctx2.rows = 120, 14
    app2.on_event(ResizeEvent(120, 14), ctx2)
    g_new = Grid(120, 14)
    ctx2.frame = app2.view(ctx2).render(g_new)
    assert app2._selected_id == "avery/reed#281"
    assert app2._detail_scroll.offset == 0
    assert "reed #281" in g_new.plain_rows()[4][60:]


def test_app_selection_independent_of_repaint_timing():
    # 4 Down events together at 48x10 must select the exact same PR (#69) as repainting between them.
    snap = sample_snapshot()
    app_batch = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx_batch = _RecordingCtx(48, 10)
    app_batch.on_start(ctx_batch)
    ctx_batch.frame = app_batch.view(ctx_batch).render(Grid(48, 10))
    for _ in range(4):
        app_batch.on_event(KeyEvent("down"), ctx_batch)

    app_paint = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx_paint = _RecordingCtx(48, 10)
    app_paint.on_start(ctx_paint)
    ctx_paint.frame = app_paint.view(ctx_paint).render(Grid(48, 10))
    for _ in range(4):
        app_paint.on_event(KeyEvent("down"), ctx_paint)
        ctx_paint.frame = app_paint.view(ctx_paint).render(Grid(48, 10))

    assert app_batch._selected_id == "avery/icebox#69"
    assert app_batch._selected_id == app_paint._selected_id
    assert app_batch._list_scroll.offset == app_paint._list_scroll.offset

    # Also verify Enter + Down + Down without repainting between them acts on the detail page!
    app_seq = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx_seq = _RecordingCtx(48, 14)
    app_seq.on_start(ctx_seq)
    ctx_seq.frame = app_seq.view(ctx_seq).render(Grid(48, 14))
    app_seq.on_event(KeyEvent("enter"), ctx_seq)
    app_seq.on_event(KeyEvent("down"), ctx_seq)
    app_seq.on_event(KeyEvent("down"), ctx_seq)
    assert app_seq._narrow_page == "detail"
    assert app_seq._detail_scroll.offset == 2


def test_app_on_start_never_blocks_on_active_gh_user_and_live_answer_wins(tmp_path: Path):
    # active_gh_user runs in background; on_start returns immediately with Loading…,
    # kept list shows when cache task finishes unless live GitHub answer already arrived.
    state_dir = tmp_path / "state"
    kept_snap = sample_snapshot(fetched_ago_s=300)
    assert save_pr_snapshot(state_dir, kept_snap) is True

    env = {
        **_make_gh_stub(tmp_path / "bin", "import sys, time\ntime.sleep(5)\nprint('avery')\n"),
        "HERDR_PLUGIN_STATE_DIR": str(state_dir),
    }

    app = MonitorApp(env=env, now_fn=lambda: MOCK_NOW, auto_fetch=True)
    ctx = _RecordingCtx(48, 40)
    t0 = time.monotonic()
    app.on_start(ctx)
    assert time.monotonic() - t0 < 1.0, "on_start blocked waiting for active_gh_user"

    # First frame shows Loading… while cache check & fetch are in flight.
    g0 = Grid(48, 40)
    app.view(ctx).render(g0)
    assert "Loading…" in g0.plain_rows()[4]
    keys = [k for k, _ in ctx.submitted]
    assert any(k.startswith("load_cache") for k in keys)
    assert any(k.startswith("pr_fetch") for k in keys)

    # If live GitHub answer arrives first, a subsequent kept snapshot must NOT overwrite it.
    live_snap = PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW,
        total_count=1,
        prs=(kept_snap.prs[0],),
    )
    fetch_key = next(k for k in keys if k.startswith("pr_fetch"))
    cache_key = next(k for k in keys if k.startswith("load_cache"))
    assert app._fetch_in_flight is not None
    app.on_event(
        TaskResult(
            key=fetch_key, value=_FetchPayload(token=app._fetch_in_flight[0], result=FetchResult(snapshot=live_snap))
        ),
        ctx,
    )
    assert len(app._ordered_prs) == 1

    # Deliver late cache payload -> ignored because live answer already loaded!
    app.on_event(
        TaskResult(
            key=cache_key,
            value=_CachePayload(token=app._cache_token, filter_key=("@me", frozenset()), snapshot=kept_snap),
        ),
        ctx,
    )
    assert len(app._ordered_prs) == 1
    app.on_stop()


def test_app_on_start_defers_cache_existence_check_and_ignores_fs_errors(tmp_path: Path, monkeypatch):
    # on_start must not touch the state directory synchronously, and filesystem errors count as an absent cache.
    state_dir = tmp_path / "state"
    calls: list[Path] = []

    def _failing_is_file(path: Path) -> bool:
        calls.append(path)
        raise PermissionError("state dir unreadable")

    monkeypatch.setattr(Path, "is_file", _failing_is_file)
    app = MonitorApp(env={"HERDR_PLUGIN_STATE_DIR": str(state_dir)}, now_fn=lambda: MOCK_NOW, auto_fetch=False)
    ctx = _RecordingCtx(48, 40)
    app.on_start(ctx)
    assert calls == [], "on_start performed a synchronous Path.is_file() check"
    cache_tasks = [(k, fn) for k, fn in ctx.submitted if k.startswith("load_cache:")]
    assert len(cache_tasks) == 1

    cache_key, cache_fn = cache_tasks[0]
    payload = cache_fn()  # type: ignore[operator]
    assert isinstance(payload, _CachePayload) and payload.snapshot is None
    assert len(calls) == 1
    app.on_event(TaskResult(key=cache_key, value=payload), ctx)
    assert app._ordered_prs == []
    app.on_stop()


def test_app_events_act_on_latest_state_without_intervening_render():
    # Wheel and key events resolve against the state left by preceding events without requiring a repaint.
    snap = sample_snapshot()

    # 1. Narrow 48x14: Enter opens detail, immediate wheel_down at (6, 8) scrolls detail by 1 row.
    app_n = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx_n = _RecordingCtx(48, 14)
    app_n.on_start(ctx_n)
    grid_n = Grid(48, 14)
    ctx_n.frame = app_n.view(ctx_n).render(grid_n)
    ctx_n._grid = grid_n
    app_n.on_event(KeyEvent("enter"), ctx_n)
    app_n.on_event(MouseEvent("wheel_down", row=6, col=8, button=0), ctx_n)
    assert app_n._narrow_page == "detail"
    assert app_n._detail_scroll.offset == 1

    # 2. Narrow 48x14: tap select_pr opens detail, immediate wheel_down at (6, 8) scrolls detail by 1 row.
    app_nt = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx_nt = _RecordingCtx(48, 14)
    app_nt.on_start(ctx_nt)
    grid_nt = Grid(48, 14)
    ctx_nt.frame = app_nt.view(ctx_nt).render(grid_nt)
    ctx_nt._grid = grid_nt
    pr_target = HitTarget("pr:avery/reed#284", 5, 0, 3, 48, "select_pr", "avery/reed#284")
    app_nt.on_event(TargetEvent(pr_target, row=6, col=8), ctx_nt)
    app_nt.on_event(MouseEvent("wheel_down", row=6, col=8, button=0), ctx_nt)
    assert app_nt._narrow_page == "detail"
    assert app_nt._detail_scroll.offset == 1

    # 3. Wide 120x30: Down from a short PR to a long PR followed by wheel_down over detail scrolls by 1 row.
    short_pr = PullRequest(
        owner="avery",
        repo="reed",
        number=10,
        title="Short PR",
        url="https://github.com/avery/reed/pull/10",
        is_draft=False,
        updated_at="2026-12-24T11:59:00Z",
        author="avery",
        head_ref="short",
        base_ref="main",
        additions=1,
        deletions=0,
        labels=(),
        total_labels=0,
        checks=CheckSummary("none"),
        body="One short line.",
    )
    long_pr = PullRequest(
        owner="avery",
        repo="reed",
        number=11,
        title="Long PR",
        url="https://github.com/avery/reed/pull/11",
        is_draft=False,
        updated_at="2026-12-24T11:58:00Z",
        author="avery",
        head_ref="long",
        base_ref="main",
        additions=50,
        deletions=10,
        labels=(),
        total_labels=0,
        checks=CheckSummary("none"),
        body="\n\n".join(f"Paragraph line {i} with enough text to scroll." for i in range(40)),
    )
    two_snap = PrSnapshot(
        viewer_login="avery",
        author="@me",
        exclude=(),
        fetched_at=MOCK_NOW,
        total_count=2,
        prs=(short_pr, long_pr),
    )
    app_w = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=two_snap, auto_fetch=False)
    ctx_w = _RecordingCtx(120, 30)
    app_w.on_start(ctx_w)
    grid_w = Grid(120, 30)
    ctx_w.frame = app_w.view(ctx_w).render(grid_w)
    ctx_w._grid = grid_w
    assert app_w._selected_id == "avery/reed#10"
    app_w.on_event(KeyEvent("down"), ctx_w)
    app_w.on_event(MouseEvent("wheel_down", row=10, col=80, button=0), ctx_w)
    assert app_w._selected_id == "avery/reed#11"
    assert app_w._detail_scroll.offset == 1


def test_app_detail_scroll_survives_resizes_while_list_focused_and_resets_when_reopened():
    # Scrolling the right column while list has focus survives wide -> narrow -> too_small -> wide resizes,
    # and resets when another PR is selected or detail is explicitly reopened from the narrow list.
    snap = sample_snapshot()
    app = MonitorApp(env={}, now_fn=lambda: MOCK_NOW, initial_snapshot=snap, auto_fetch=False)
    ctx = _RecordingCtx(120, 14)
    app.on_start(ctx)
    g0 = Grid(120, 14)
    ctx.frame = app.view(ctx).render(g0)
    ctx._grid = g0
    assert app._wide_focus == "list"

    for _ in range(8):
        app.on_event(MouseEvent("wheel_down", row=6, col=80, button=0), ctx)
    g_scrolled = Grid(120, 14)
    ctx.frame = app.view(ctx).render(g_scrolled)
    assert app._detail_scroll.offset == 8
    first_detail_row = g_scrolled.plain_rows()[4][60:]

    # Resize wide -> narrow (list keeps focus, detail temporarily hidden) -> too_small -> narrow -> wide.
    for cols, rows in ((48, 14), (30, 8), (48, 14), (120, 14)):
        ctx.cols, ctx.rows = cols, rows
        app.on_event(ResizeEvent(cols, rows), ctx)
        g_step = Grid(cols, rows)
        ctx.frame = app.view(ctx).render(g_step)

    assert app._selected_id == "avery/reed#284"
    assert app._detail_scroll.offset == 8
    assert g_step.plain_rows()[4][60:] == first_detail_row

    # Opening detail again from the narrow list resets the reading position to 0.
    ctx.cols, ctx.rows = 48, 14
    app.on_event(ResizeEvent(48, 14), ctx)
    ctx.frame = app.view(ctx).render(Grid(48, 14))
    app.on_event(KeyEvent("enter"), ctx)
    ctx.frame = app.view(ctx).render(Grid(48, 14))
    assert app._narrow_page == "detail"
    assert app._detail_scroll.offset == 0

    # Selecting another PR while narrow home is shown also resets the reading position when widened again.
    app.on_event(KeyEvent("left"), ctx)
    ctx.cols, ctx.rows = 120, 14
    app.on_event(ResizeEvent(120, 14), ctx)
    ctx.frame = app.view(ctx).render(Grid(120, 14))
    for _ in range(8):
        app.on_event(MouseEvent("wheel_down", row=6, col=80, button=0), ctx)
    assert app._detail_scroll.offset == 8
    ctx.cols, ctx.rows = 48, 14
    app.on_event(ResizeEvent(48, 14), ctx)
    ctx.frame = app.view(ctx).render(Grid(48, 14))
    app.on_event(KeyEvent("down"), ctx)
    ctx.cols, ctx.rows = 120, 14
    app.on_event(ResizeEvent(120, 14), ctx)
    ctx.frame = app.view(ctx).render(Grid(120, 14))
    assert app._selected_id == "avery/reed#281"
    assert app._detail_scroll.offset == 0


def test_monitor_app_has_no_test_only_static_items_mode():
    # MonitorApp must not accept items=... / detail_items=... test-only parameters.
    import inspect

    sig = inspect.signature(MonitorApp.__init__)
    assert "items" not in sig.parameters
    assert "detail_items" not in sig.parameters
