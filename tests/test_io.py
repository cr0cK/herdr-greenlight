"""I/O integration tests with stub gh, stub browser, private store, and process groups."""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

from greenlight.app import MonitorApp, _FetchPayload
from greenlight.browser import open_url
from greenlight.config import Config, ConfigResult
from greenlight.events import TaskResult
from greenlight.gh import FetchResult, active_gh_user, fetch_pull_requests
from greenlight.loop import LoopContext
from greenlight.process import ProcessTracker
from greenlight.prs import CheckSummary, PrSnapshot, PullRequest
from greenlight.store import load_pr_snapshot, save_pr_snapshot
from greenlight.ui import Grid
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
    if stat_file.is_file():
        text = stat_file.read_text(encoding="utf-8", errors="ignore")
        # Format: "<pid> (<comm>) <state> ..."; Z means dead zombie waiting for PID 1 reap.
        rparen = text.rfind(")")
        if rparen >= 0 and text[rparen + 2 : rparen + 3] == "Z":
            return False
    return True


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
    # Kept list is shown immediately before the GraphQL fetch returns.
    assert len(app._ordered_prs) == 11
    assert app.is_refreshing is True
    assert len(ctx.submitted) == 1

    # Asking for another refresh while one with same author/exclude is running joins it.
    app.request_refresh(ctx)
    assert len(ctx.submitted) == 1
    old_token = app._fetch_in_flight[0]

    # Changing exclude drops the in-flight read and starts a fresh one.
    new_cfg = ConfigResult(config=Config(author="@me", exclude=("acme",)))
    app.apply_config(new_cfg, ctx)
    assert len(ctx.submitted) == 2
    assert app._ordered_prs == []

    # Arriving answer from the dropped read is neither shown nor kept.
    stale_snap = sample_snapshot()
    app.on_event(
        TaskResult(key="pr_fetch", value=_FetchPayload(token=old_token, result=FetchResult(snapshot=stale_snap))), ctx
    )
    assert app._ordered_prs == []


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
