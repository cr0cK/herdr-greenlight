"""Drive the actual settings workers in a controlled completion order."""

import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from greenlight.app import MonitorApp
from greenlight.config import ConfigResult, config_path_from_env, load_config, validate_config_data
from greenlight.events import KeyEvent, MouseEvent, ResizeEvent, TargetEvent, TaskResult, TimerEvent
from greenlight.gh import fetch_repositories
from greenlight.process import ProcessTracker
from greenlight.quota_monitor import FILENAME as QUOTAS_FILENAME
from greenlight.store import PRS_FILENAME, save_pr_snapshot
from screen_dump import _render_app, sample_snapshot
from test_io import _RecordingCtx
from test_pty_prs import _make_pr_node, _write_exe
from test_quota_monitor import finish, screen


def install_search(env):
    home = Path(env["HOME"])
    nodes = [
        _make_pr_node(
            owner,
            name,
            i,
            title,
            "2026-12-24T11:58:00Z",
            "\n\n".join(f"Description line {line}" for line in range(59)) + "\n\nFinishing",
        )
        for i, (owner, name, title) in enumerate(
            [("avery", "reed", "River change"), ("acme", "twill", "Weave change")], 1
        )
    ]
    (home / "nodes").write_text(json.dumps(nodes))
    _write_exe(
        Path(env["PATH"]) / "gh",
        """
import json,sys,os
from pathlib import Path
home = Path(os.environ["HOME"])
if sys.argv[1:3] == ["config","get"]:
    print("avery")
    sys.exit()
assert sys.argv[1:5] == ["api","graphql","--hostname","github.com"]
query = sys.argv[-3]
terms = sys.argv[-1]
settings = "type: ISSUE, first: 100" in query
kind = "settings" if settings else "list"
with (home/"log").open("a") as log:
    print(kind,terms,file=log)
if (home/kind).exists():
    print("dial tcp: offline",file=sys.stderr)
    sys.exit(1)
nodes = json.loads((home/"nodes").read_text())
if settings:
    assert "-user:" not in terms and "-repo:" not in terms and "sort:updated-desc" in terms
    nodes += [{"repository":{"nameWithOwner":"avery/frost"}}]
else:
    assert "first: 30" in query
    nodes = [n for n in nodes if "-repo:"+n["repository"]["nameWithOwner"].lower() not in terms.lower()
             and "-user:"+n["repository"]["owner"]["login"].lower() not in terms.lower()]
print(json.dumps({"data":{"viewer":{"login":"avery"},"search":{"issueCount":len(nodes),"nodes":nodes}}}))
""",
    )
    return home


def task(app, ctx, kind):
    index = next(i for i, (key, _) in enumerate(ctx.submitted) if key.startswith(kind + ":"))
    return finish(app, ctx, index=index)


def keys(app, ctx, *names):
    for name in names:
        app.on_event(KeyEvent(name), ctx)


def launch(env, data):
    home = install_search(env)
    path = config_path_from_env(env)
    path.parent.mkdir()
    path.write_text(json.dumps(data))
    app = MonitorApp(env=env, config_result=load_config(path), initial_snapshot=sample_snapshot())
    ctx = _RecordingCtx()
    app.quotas.found = ()
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    return app, ctx, path, home


def tap(app, ctx, key, action="space"):
    grid, _ = _render_app(app, ctx.cols, ctx.rows)
    target = next(t for t in grid.targets if t.payload == key and t.action == action)
    app.on_event(TargetEvent(target, target.row, target.col), ctx)


def test_search_toggle_account_preserves_repos_one_read_after_back(isolated_env):
    app, ctx, path, home = launch(
        isolated_env, {"exclude": ["AVERY/FROST", "avery/Frost", "Orbit"], "order": ["Empty"]}
    )
    assert "Loading…" in screen(app) and "reed" in screen(app) and "Empty" in screen(app)
    task(app, ctx, "repositories")
    view = screen(app)
    assert view.index("Empty") < view.index("avery") < view.index("frost") < view.index("reed") < view.index("acme")
    assert "[ ] frost" in view and "[ ] Orbit" in view and "Loading…" not in view
    tap(app, ctx, "account:avery")
    assert "frost" not in screen(app) and "reed" not in screen(app)
    task(app, ctx, "settings")
    assert not app._ordered_prs and not ctx.submitted
    tap(app, ctx, "account:avery")
    assert "[ ] frost" in screen(app) and "[x] reed" in screen(app)
    tap(app, ctx, "repository:avery/frost")
    tap(app, ctx, "repository:avery/reed")
    app.on_event(TimerEvent("pr_refresh"), ctx)
    keys(app, ctx, "left")
    for _ in range(3):
        assert len(ctx.submitted) == 1
        task(app, ctx, "settings")
    assert json.loads(path.read_text())["exclude"] == ["Orbit", "avery/reed"]
    assert len(ctx.submitted) == 1 and "Loading…" in screen(app)
    task(app, ctx, "pr_fetch")
    assert "Weave change" in screen(app) and "River change" not in screen(app)
    assert (home / "log").read_text().splitlines() == [
        "settings q=is:pr is:open archived:false author:@me sort:updated-desc",
        "list q=is:pr is:open archived:false author:@me sort:updated-desc -user:Orbit -repo:avery/reed",
    ]
    app.on_stop()


def test_order_follows_selection_resorts_list_without_fetch(isolated_env):
    app, ctx, path, _home = launch(isolated_env, {})
    task(app, ctx, "repositories")
    path.write_text('{"order":["Late","ACME"]}')
    keys(app, ctx, "down", "+")
    assert app.settings.selected == "account:avery"
    assert screen(app).index("acme") < screen(app).index("avery")
    task(app, ctx, "settings")
    assert json.loads(path.read_text())["order"] == ["acme", "avery", "Late"]
    assert app._groups[0].owner == "acme" and app._selected_pr().owner == "avery"
    keys(app, ctx, "-")
    task(app, ctx, "settings")
    keys(app, ctx, "esc")
    assert app._groups[0].owner == "avery" and not ctx.submitted
    app.on_stop()


def test_search_offline_closed_and_reopened_answers_ignored(isolated_env):
    app, ctx, _path, home = launch(isolated_env, {"order": ["Only"]})
    (home / "nodes").write_text(json.dumps([{"repository": {"nameWithOwner": "Late/arrival"}}]))
    key, work = ctx.submitted.pop()
    answer = TaskResult(key, work())
    assert "Late/arrival" in answer.value.names
    keys(app, ctx, "esc")
    app.on_event(answer, ctx)
    assert app.settings is None and "arrival" not in screen(app)
    (home / "settings").touch()
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    task(app, ctx, "repositories")
    app.on_event(answer, ctx)
    assert "Only" in screen(app) and "Could not reach GitHub." in screen(app) and "arrival" not in screen(app)
    assert "reed" in screen(app)
    app.on_stop()


def test_exclusion_drops_inflight_and_kept_list_even_if_new_read_fails(isolated_env):
    app, ctx, _path, home = launch(isolated_env, {})
    state = Path(isolated_env["HERDR_PLUGIN_STATE_DIR"])
    assert save_pr_snapshot(state, sample_snapshot())
    task(app, ctx, "repositories")
    keys(app, ctx, "esc", "enter", "r")
    old_key, work = ctx.submitted.pop()
    old = TaskResult(old_key, work())
    assert old.value.result.snapshot
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    task(app, ctx, "repositories")
    tap(app, ctx, "repository:avery/reed")
    task(app, ctx, "settings")
    assert app._snapshot_writer.flush() and not (state / PRS_FILENAME).exists()
    assert app._detail_pr is None and not app._ordered_prs and app._wide_focus == "list"
    app.on_event(old, ctx)
    assert not app._ordered_prs and app._snapshot_writer.flush() and not (state / PRS_FILENAME).exists()
    (home / "list").touch()
    keys(app, ctx, "esc")
    assert "Loading…" in screen(app) and "#284" not in screen(app)
    app.on_event(old, ctx)
    assert not app._ordered_prs
    task(app, ctx, "pr_fetch")
    assert "Could not reach GitHub." in screen(app) and "Loading…" not in screen(app)
    assert "River change" not in screen(app) and "#284" not in screen(app)
    app.on_stop()
    assert not (state / PRS_FILENAME).exists()


@pytest.mark.parametrize("initial", [["acme/twill"], False])
def test_editor_changes_or_repairs_exclude_on_open(isolated_env, initial):
    install_search(isolated_env)
    path = config_path_from_env(isolated_env)
    path.parent.mkdir()
    path.write_text('{"exclude":["avery/reed"]}')
    app = MonitorApp(
        env=isolated_env,
        config_result=validate_config_data({"exclude": initial}),
        initial_snapshot=sample_snapshot() if initial else None,
    )
    ctx = _RecordingCtx()
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    assert not app._config_result.error and not app._ordered_prs
    assert "[ ] reed" in screen(app) and len(ctx.submitted) == 1
    keys(app, ctx, "esc")
    task(app, ctx, "pr_fetch")
    assert "Weave change" in screen(app) and "River change" not in screen(app)
    app.on_stop()


def test_editor_changes_filters_before_threshold_save(isolated_env):
    app, ctx, path, home = launch(isolated_env, {})
    old_key, work = ctx.submitted.pop()
    old = TaskResult(old_key, work())
    path.write_text('{"author":"Robin","exclude":["avery/reed"]}')
    keys(app, ctx, "+")
    task(app, ctx, "settings")
    app.on_event(old, ctx)
    assert "frost" not in screen(app) and "[ ] reed" in screen(app)
    assert not app._ordered_prs and json.loads(path.read_text())["threshold"] == 85
    task(app, ctx, "repositories")
    keys(app, ctx, "esc")
    task(app, ctx, "pr_fetch")
    assert "River change" not in screen(app)
    assert (home / "log").read_text().count("author:Robin") == 2
    app.on_stop()


def test_hidden_running_agent_terminated_then_read_immediately(isolated_env):
    home = install_search(isolated_env)
    _write_exe(
        Path(isolated_env["PATH"]) / "claude",
        """
import os,signal
from pathlib import Path
home=Path(os.environ["HOME"])
if not (home/"started").exists():
    def stop(*args):
        (home/"stopped").touch()
        raise SystemExit
    signal.signal(signal.SIGTERM,stop)
    (home/"started").touch()
    signal.pause()
print('{"result":"signed out"}')
""",
    )
    ctx = _RecordingCtx()
    app = MonitorApp(env=isolated_env, config_result=ConfigResult(), initial_snapshot=sample_snapshot())
    app.on_start(ctx)
    task(app, ctx, "discover")
    index = next(i for i, (key, _) in enumerate(ctx.submitted) if key.startswith("quota:"))
    key, work = ctx.submitted.pop(index)
    results = []
    worker = threading.Thread(target=lambda: results.append(TaskResult(key, work())))
    worker.start()
    try:
        for _ in range(500):
            if (home / "started").exists():
                break
            threading.Event().wait(0.01)
        assert (home / "started").exists()
        keys(app, ctx, "s")
        task(app, ctx, "settings")
        keys(app, ctx, "space")
        task(app, ctx, "settings")
        task(app, ctx, "discover")
        worker.join(5)
        assert (home / "stopped").exists() and not worker.is_alive()
        assert not app.quotas.agents and not app.quotas.readings and "[ ] Claude" in screen(app)
        keys(app, ctx, "space")
        task(app, ctx, "settings")
        task(app, ctx, "discover")
        task(app, ctx, "quota")
        app.on_event(results[0], ctx)
        assert next(iter(app.quotas.readings.values())).answer.status == "unavailable"
    finally:
        app.on_stop()
        worker.join(5)


def test_settings_scroll_selection_and_resize_before_redraw(isolated_env):
    app, ctx, _path, _home = launch(isolated_env, {"order": [f"Team{i}" for i in range(20)]})
    ctx.rows = 12
    app.on_event(ResizeEvent(ctx.cols, ctx.rows), ctx)
    keys(app, ctx, "page_down")
    assert app.settings.selected == "account:team3"
    app.on_event(MouseEvent("wheel_down", 6, 4), ctx)
    offset = app.settings.scroll.offset
    assert offset > 1
    ctx.cols = 120
    app.on_event(ResizeEvent(ctx.cols, ctx.rows), ctx)
    grid, _ = _render_app(app, 120, 12)
    assert app.settings.scroll.offset == offset and "▌" in "".join(grid.plain_rows())
    app.on_event(MouseEvent("wheel_up", 6, 64), ctx)
    assert app.settings.scroll.offset == offset - 1
    task(app, ctx, "repositories")
    assert app.settings.selected == "account:team3"
    keys(app, ctx, "end")
    assert app.settings.selected == "repository:acme/twill"
    keys(app, ctx, "page_up")
    assert app.settings.selected == "account:avery"
    keys(app, ctx, "home")
    assert app.settings.scroll.offset == 0 and app.settings.selected == "threshold:"
    app.on_stop()


@pytest.mark.parametrize(
    "body",
    [
        'print("["*5000)',
        """print(' ' * 1100000 + '{"data":{"viewer":{"login":"oak"},"search":{"nodes":[]}}}')""",
        "print(1e9999)",
        'print(\'{"data":{"viewer":{"login":"oak"},"search":{"nodes":[null,{},{"repository":{"nameWithOwner":false}}]}}}\')',
        r"""print('{"errors":[{"message":"\\ud800\\u001b[0m"}]}')""",
    ],
)
def test_hostile_repository_search_is_bounded(isolated_env, body):
    _write_exe(Path(isolated_env["PATH"]) / "gh", body)
    answer = fetch_repositories(ProcessTracker(), "@me", isolated_env, 5)
    assert answer.error and len(answer.error.encode()) < 1024 and not answer.names


@pytest.mark.parametrize("cols", [48, 120])
def test_back_before_filter_save_hides_pr_but_failure_restores_detail(isolated_env, cols):
    app, ctx, path, _ = launch(isolated_env, {})
    task(app, ctx, "repositories")
    keys(app, ctx, "esc")
    ctx.cols = cols
    app.on_event(ResizeEvent(cols, ctx.rows), ctx)
    keys(app, ctx, "enter", "s")
    task(app, ctx, "settings")
    task(app, ctx, "repositories")
    tap(app, ctx, "repository:avery/reed")
    keys(app, ctx, "esc", "o")
    grid, _ = _render_app(app, cols, ctx.rows)
    view = " ".join(grid.plain_rows())
    assert "Loading…" in view and "#284" not in view and "Open on GitHub" not in view
    assert len(ctx.submitted) == 1
    path.write_text("[]")
    task(app, ctx, "settings")
    grid, _ = _render_app(app, cols, ctx.rows)
    assert "#284" in " ".join(grid.plain_rows())
    assert app._is_reading_detail("wide" if cols == 120 else "narrow")
    app.on_stop()


def test_shutdown_after_filter_save_drops_cache_before_notification(isolated_env):
    app, ctx, path, _ = launch(isolated_env, {})
    state = Path(isolated_env["HERDR_PLUGIN_STATE_DIR"])
    assert save_pr_snapshot(state, sample_snapshot())
    task(app, ctx, "repositories")
    tap(app, ctx, "account:avery")
    _, work = ctx.submitted.pop()
    assert work().result.config.exclude == ("avery",)
    app.on_stop()
    assert json.loads(path.read_text())["exclude"] == ["avery"]
    assert not (state / PRS_FILENAME).exists()


def test_only_first_hundred_and_empty_results(isolated_env):
    path = Path(isolated_env["PATH"]) / "gh"
    _write_exe(
        path,
        """
import json
nodes = [{"repository":{"nameWithOwner":f"Team/repo{i}"}} for i in range(101)]
print(json.dumps({"data":{"viewer":{"login":"Team"},"search":{"nodes":nodes}}}))
""",
    )
    answer = fetch_repositories(ProcessTracker(), "@me", isolated_env, 5)
    assert answer.names == tuple(f"Team/repo{i}" for i in range(100))
    _write_exe(path, """print('{"data":{"viewer":{"login":"Team"},"search":{"nodes":[]}}}')""")
    app = MonitorApp(env=isolated_env, config_result=ConfigResult())
    ctx = _RecordingCtx()
    app.quotas.found = ()
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    assert "No agent found on this host." in screen(app) and "Loading…" in screen(app)
    task(app, ctx, "repositories")
    assert "No open pull request." in screen(app) and "Loading…" not in screen(app)
    app.on_stop()


def test_known_list_arrives_during_search_and_file_only_toggle_can_be_undone(isolated_env):
    app, ctx, path, _ = launch(isolated_env, {"exclude": ["Oak/Blue"]})
    task(app, ctx, "repositories")
    keys(app, ctx, "esc", "r", "s")
    task(app, ctx, "settings")
    tap(app, ctx, "repository:oak/blue")
    task(app, ctx, "pr_fetch")
    assert "twill" in screen(app) and "Loading…" in screen(app)
    task(app, ctx, "settings")
    task(app, ctx, "repositories")
    assert "[x] Blue" in screen(app)
    tap(app, ctx, "repository:oak/blue")
    task(app, ctx, "settings")
    assert json.loads(path.read_text())["exclude"] == ["Oak/Blue"]
    app.on_stop()


def test_settings_during_startup_wins_over_old_config_and_keeps_keyboard_selection(isolated_env):
    install_search(isolated_env)
    _write_exe(Path(isolated_env["PATH"]) / "claude", "raise SystemExit")
    app = MonitorApp(env=isolated_env)
    ctx = _RecordingCtx()
    app.on_start(ctx)
    old_key, work = ctx.submitted.pop()
    old = TaskResult(old_key, work())
    path = config_path_from_env(isolated_env)
    path.parent.mkdir()
    path.write_text('{"threshold":95,"hide_agents":["Claude"]}')
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    keys(app, ctx, "home")
    app.on_event(old, ctx)
    task(app, ctx, "discover")
    assert app.settings.selected == "threshold:" and "95 %" in screen(app) and "[ ] Claude" in screen(app)
    assert not app.quotas.agents and not any(k.startswith(("pr_fetch:", "quota:")) for k, _ in ctx.submitted)
    keys(app, ctx, "esc")
    task(app, ctx, "pr_fetch")
    assert "River change" in screen(app)
    app.on_stop()


def test_wide_settings_restores_both_columns_and_focus(isolated_env):
    app, ctx, _, _ = launch(isolated_env, {})
    task(app, ctx, "repositories")
    keys(app, ctx, "esc")
    ctx.cols, ctx.rows = 120, 12
    app.on_event(ResizeEvent(ctx.cols, ctx.rows), ctx)
    keys(app, ctx, "down", "right", "end")
    app.on_event(MouseEvent("wheel_down", 5, 5), ctx)
    before, _ = _render_app(app, ctx.cols, ctx.rows)
    assert app._list_scroll.offset and app._detail_scroll.offset
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    task(app, ctx, "repositories")
    keys(app, ctx, "end", "left")
    after, _ = _render_app(app, ctx.cols, ctx.rows)
    assert app._wide_focus == "detail" and after.cells == before.cells
    app.on_stop()


def test_selection_bar_always_in_wide_and_after_a_key_on_a_phone(isolated_env):
    app, ctx, _, _ = launch(isolated_env, {"order": ["Oak"]})
    assert "▌" not in screen(app)
    assert "▌ Yellow from 80 %" in "\n".join(_render_app(app, 120, 40)[0].plain_rows())
    keys(app, ctx, "down")
    assert "▌ [x] Oak" in screen(app)
    app.on_stop()


def resize(app, ctx, cols, rows):
    ctx.cols, ctx.rows = cols, rows
    app.on_event(ResizeEvent(cols, rows), ctx)


def test_too_small_settings_change_nothing(isolated_env):
    app, ctx, path, _ = launch(isolated_env, {"order": ["Oak"]})
    task(app, ctx, "repositories")
    keys(app, ctx, "down")
    resize(app, ctx, 30, 8)
    keys(app, ctx, "space", "+", "s")
    assert not app._settings_queue.pending and json.loads(path.read_text()) == {"order": ["Oak"]}
    keys(app, ctx, "esc")
    assert not ctx._running
    app.on_stop()


def test_too_small_home_opens_and_reads_nothing(isolated_env):
    app = MonitorApp(env=isolated_env, config_result=ConfigResult(), initial_snapshot=sample_snapshot())
    ctx = _RecordingCtx()
    resize(app, ctx, 30, 8)
    keys(app, ctx, "s", "r")
    assert app.settings is None and not ctx.submitted
    app.on_stop()


@pytest.mark.parametrize(("nodes", "listed"), [("[null]", True), ("[null,{}]", False)])
def test_search_with_only_refused_pull_requests_is_an_empty_list(isolated_env, nodes, listed):
    _write_exe(
        Path(isolated_env["PATH"]) / "gh",
        'print(\'{"data":{"viewer":{"login":"oak"},"search":{"nodes":'
        + nodes
        + '}},"errors":[{"message":"SAML"}]}\')\nraise SystemExit(1)',
    )
    answer = fetch_repositories(ProcessTracker(), "@me", isolated_env, 5)
    assert not answer.names and (answer.error is None) == listed and (answer.viewer == "oak") == listed


def test_wheel_scrolls_the_column_under_it_beside_wide_settings(isolated_env):
    app, ctx, _, _ = launch(isolated_env, {"order": [f"Team{i}" for i in range(20)]})
    # Opened in the wide layout, it scrolls the list itself, which stays there after Back.
    keys(app, ctx, "esc")
    resize(app, ctx, 120, 12)
    _render_app(app, 120, 12)
    keys(app, ctx, "s")
    app.on_event(MouseEvent("wheel_down", 6, 5), ctx)
    keys(app, ctx, "esc")
    assert app._list_scroll.offset == 1
    keys(app, ctx, "s")
    while any(key.startswith("settings:") for key, _ in ctx.submitted):
        task(app, ctx, "settings")
    # Past 120 columns, the settings stay 60 wide, and the rest of their column scrolls them too.
    for cols, over in ((100, 50), (101, 50), (120, 100), (200, 190)):
        resize(app, ctx, cols, 12)
        settings, listed = app.settings.scroll.offset, app._shown_list_scroll().offset
        app.on_event(MouseEvent("wheel_down", 6, over), ctx)
        assert (app.settings.scroll.offset, app._shown_list_scroll().offset) == (settings + 1, listed)
        app.on_event(MouseEvent("wheel_down", 6, 5), ctx)
        assert (app.settings.scroll.offset, app._shown_list_scroll().offset) == (settings + 1, listed + 1)
        grid, _ = _render_app(app, cols, 12)
        boxes = [t for t in grid.targets if t.action in ("space", "+", "-")]
        assert boxes and all(cols // 2 <= t.col and t.col + t.cols <= cols // 2 + 60 for t in boxes)
    app.on_stop()


def test_tap_on_the_list_beside_wide_settings(isolated_env):
    app, ctx, path, _ = launch(isolated_env, {"order": ["avery"]})
    task(app, ctx, "repositories")
    resize(app, ctx, 120, 40)
    grid, _ = _render_app(app, 120, 40)
    back = next(t for t in grid.targets if t.action == "back")
    assert (back.row, back.col, back.rows) == (0, 60, 3)
    # Text that is not a control does nothing.
    for pane in [t for t in grid.targets if t.action == "focus_pane"]:
        app.on_event(TargetEvent(pane, pane.row, pane.col), ctx)
    assert app.settings and json.loads(path.read_text()) == {"order": ["avery"]}
    target = [t for t in grid.targets if t.action == "select_pr"][1]
    assert target.payload != app._selected_id and target.col + target.cols <= 60
    app.on_event(TargetEvent(target, target.row, target.col), ctx)
    assert app.settings is None and app._selected_id == target.payload and app._wide_focus == "list"
    app.on_stop()


def test_pending_filter_change_hides_the_list_and_a_failed_save_restores_it(isolated_env):
    app, ctx, path, _ = launch(isolated_env, {})
    task(app, ctx, "repositories")
    keys(app, ctx, "esc")
    resize(app, ctx, 120, 12)
    _render_app(app, 120, 12)
    keys(app, ctx, "down", "down", "down", "enter", "down")
    before, _ = _render_app(app, 120, 12)
    places = app._list_scroll.offset, app._detail_scroll.offset
    assert all(places)
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    task(app, ctx, "repositories")
    app.settings.selected = "repository:avery/reed"
    keys(app, ctx, "space")
    grid, _ = _render_app(app, 120, 12)
    rows = grid.plain_rows()
    assert "Pull requests are read when Settings closes." in rows[4][:60] and "updated" not in rows[1]
    assert not [t for t in grid.targets if t.action == "select_pr"]
    path.write_text("[]")
    task(app, ctx, "settings")
    # The warning is in the settings' column, and the list's one does not move.
    rows = _render_app(app, 120, 12)[0].plain_rows()
    assert "config.json could not be written." in rows[4][60:] and rows[4][:59] == before.plain_rows()[4][:59]
    path.write_text("{}")
    keys(app, ctx, "esc")
    assert _render_app(app, 120, 12)[0].cells == before.cells
    assert (app._list_scroll.offset, app._detail_scroll.offset) == places
    app.on_stop()


@pytest.mark.parametrize("url", ["", "file:///etc/passwd", "https://a.example/1\nrm x", "https://a.example/\x1b]0;x"])
def test_only_a_whole_web_address_is_opened_or_copied(isolated_env, url):
    app, ctx = MonitorApp(env=isolated_env, config_result=ConfigResult(), auto_fetch=False), _RecordingCtx()
    copied = []
    ctx.copy = copied.append
    app._open_url(url, ctx)
    assert not copied and not ctx.submitted and app._footer_message is None
    app._open_url("https://a.example/1", ctx)
    assert copied == ["https://a.example/1"]


def test_list_beside_settings_is_loading_while_it_is_read(isolated_env):
    app, ctx, _, _ = launch(isolated_env, {})
    keys(app, ctx, "esc")
    app._clear_pr_list()
    keys(app, ctx, "r", "s")
    resize(app, ctx, 120, 20)
    app.on_event(TimerEvent("pr_refresh"), ctx)
    assert "Loading…" in _render_app(app, 120, 20)[0].plain_rows()[4][:60]
    task(app, ctx, "pr_fetch")
    assert "River change" in "\n".join(_render_app(app, 120, 20)[0].plain_rows())
    app.on_stop()


def test_list_beside_settings_opened_on_a_phone_leaves_its_place_there(isolated_env):
    app, ctx, _, _ = launch(isolated_env, {})
    task(app, ctx, "repositories")
    keys(app, ctx, "esc")
    resize(app, ctx, 48, 12)
    _render_app(app, 48, 12)
    for _ in range(9):
        app.on_event(MouseEvent("wheel_down", 6, 5), ctx)
    before, _ = _render_app(app, 48, 12)
    for tapped in (False, True):
        keys(app, ctx, "s")
        task(app, ctx, "settings")
        resize(app, ctx, 120, 12)
        # The first pull request in view stays in view.
        first = next(row for row in before.plain_rows()[4:] if "#" in row).split()[1]
        assert first in "\n".join(row[:60] for row in _render_app(app, 120, 12)[0].plain_rows()[4:7])
        for _ in range(4):
            app.on_event(MouseEvent("wheel_down", 6, 5), ctx)
            shown, _ = _render_app(app, 120, 12)
        if tapped:
            target = [t for t in shown.targets if t.action == "select_pr"][-1]
            app.on_event(TargetEvent(target, target.row, target.col), ctx)
            after, _ = _render_app(app, 120, 12)
            # The same rows in view, but for the selection's bar and the divider.
            assert app._selected_id == target.payload
            assert [row[1:59] for row in after.cells[4:]] == [row[1:59] for row in shown.cells[4:]]
        else:
            resize(app, ctx, 48, 12)
            keys(app, ctx, "esc")
            assert _render_app(app, 48, 12)[0].cells == before.cells
    app.on_stop()


def test_list_beside_wide_settings_says_when_it_is_read_again(isolated_env):
    app, ctx, _, _ = launch(isolated_env, {})
    task(app, ctx, "repositories")
    resize(app, ctx, 120, 40)
    tap(app, ctx, "repository:avery/reed")
    task(app, ctx, "settings")
    rows = _render_app(app, 120, 40)[0].plain_rows()
    assert "Pull requests are read when Settings closes." in rows[4][:60]
    assert "updated" not in rows[1]
    keys(app, ctx, "esc")
    rows = _render_app(app, 120, 40)[0].plain_rows()
    assert rows[4][:60].strip(" │") == "Loading…"
    task(app, ctx, "pr_fetch")
    assert "Weave change" in "\n".join(_render_app(app, 120, 40)[0].plain_rows())
    app.on_stop()


@pytest.mark.parametrize("cols", [48, 120])
def test_loading_after_filter_change_has_no_old_age_and_keeps_the_warning(isolated_env, cols):
    app, ctx, _, _ = launch(isolated_env, {"order": ["avery"], "threshold": "bad"})
    app._now_fn = lambda: app._fetched_at + 5
    resize(app, ctx, cols, 40)
    tap(app, ctx, "account:avery")
    keys(app, ctx, "esc")
    app._footer_message = "Footer line"
    rows = _render_app(app, cols, 40)[0].plain_rows()
    view = "\n".join(rows)
    assert "Loading…" in view and rows[1].split() == ["Greenlight", "Settings", "Refreshing…"]
    assert "config.json: threshold is not valid." in view and "Footer line" in view
    app.on_stop()


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize(("before", "after"), [(120, 48), (48, 120)])
def test_back_after_a_resize_across_layouts_keeps_the_detail_read(isolated_env, before, after, gone):
    app, ctx, _, _ = launch(isolated_env, {})
    task(app, ctx, "repositories")
    keys(app, ctx, "esc")
    resize(app, ctx, before, 12)
    keys(app, ctx, "enter", "down", "down", "down")
    _render_app(app, before, 12)
    read, place = app._shown_detail_pr(), app._detail_scroll.anchor.key
    assert place and place.startswith("detail:")
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    resize(app, ctx, after, 12)
    if gone:
        left = tuple(pr for pr in sample_snapshot().prs if pr != read)
        app._apply_snapshot(replace(sample_snapshot(), prs=left), layout=app._last_layout)
    keys(app, ctx, "esc")
    _render_app(app, after, 12)
    assert app._shown_detail_pr() == read and app._detail_gone == gone
    assert app._detail_scroll.anchor.key == place
    assert app._is_reading_detail("wide" if after == 120 else "narrow")
    assert (app._wide_focus if after == 120 else app._narrow_page) == "detail"
    app.on_stop()


def launch_with_claude(env):
    _write_exe(Path(env["PATH"]) / "claude", """print('{"result":"signed out"}')""")
    ctx = _RecordingCtx()
    app = MonitorApp(env=env, config_result=ConfigResult(), initial_snapshot=sample_snapshot())
    app.on_start(ctx)
    task(app, ctx, "discover")
    task(app, ctx, "quota")
    assert app.quotas.writer.flush()
    kept = app.quotas.state / QUOTAS_FILENAME
    assert "claude" in kept.read_text()
    keys(app, ctx, "s")
    task(app, ctx, "settings")
    return app, ctx, kept


def test_agent_shown_again_is_read_whatever_the_file_still_holds(isolated_env):
    app, ctx, kept = launch_with_claude(isolated_env)
    saved = kept.read_text()
    keys(app, ctx, "space")
    task(app, ctx, "settings")
    task(app, ctx, "discover")
    assert app.quotas.writer.flush() and "claude" not in kept.read_text()
    kept.write_text(saved)
    keys(app, ctx, "space")
    task(app, ctx, "settings")
    task(app, ctx, "discover")
    task(app, ctx, "quota")
    app.on_stop()


def test_quit_before_the_page_knows_an_agent_is_hidden_forgets_its_quota(isolated_env):
    app, ctx, kept = launch_with_claude(isolated_env)
    keys(app, ctx, "space")
    app.on_stop()
    assert "claude" not in kept.read_text()
