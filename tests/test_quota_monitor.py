"""Drive the real monitor one worker result at a time, with an explicit clock."""

import json
import threading
from pathlib import Path

import pytest
from greenlight.app import MonitorApp
from greenlight.config import Agent, Config, ConfigResult
from greenlight.events import KeyEvent, MouseEvent, ResizeEvent, TargetEvent, TaskResult, TimerEvent
from greenlight.quotas import SESSION, Answer, Window
from screen_dump import MOCK_NOW, _render_app, build_state_app, sample_snapshot
from test_io import _RecordingCtx
from test_pty_prs import _write_exe

CLAUDE = Agent("claude", "claude")
CODEX = Agent("codex", "codex")
OK = Answer("ok", windows=(Window("session", 80.5, SESSION, int(MOCK_NOW + 120)),))


def finish(app, ctx, value=None, index=0):
    key, work = ctx.submitted.pop(index)
    result = TaskResult(key, work() if value is None else value)
    app.on_event(result, ctx)
    return result


def launch(env, clock, config=None):
    app = MonitorApp(env=env, config_result=ConfigResult(config or Config(), blocks_prs=True), now_fn=lambda: clock[0])
    ctx = _RecordingCtx()
    app.on_start(ctx)
    assert app.is_refreshing and len(ctx.submitted) == 1
    assert finish(app, ctx).key.startswith("discover:")
    return app, ctx


def screen(app):
    return "\n".join(_render_app(app, 48, 40)[0].plain_rows())


def test_unavailable_next_open_five_minutes_and_one_hour(isolated_env):
    _write_exe(Path(isolated_env["PATH"]) / "claude", """print('{"result":"signed out"}')""")
    clock = [MOCK_NOW]
    app, ctx = launch(isolated_env, clock)
    assert "Loading…" in screen(app)
    finish(app, ctx)
    assert "Not signed in with a subscription" in screen(app)
    assert not app.is_refreshing
    app.on_stop()
    path = Path(isolated_env["HERDR_PLUGIN_STATE_DIR"]) / "quotas.json"
    assert path.stat().st_mode & 0o777 == 0o600 and list(path.parent.iterdir()) == [path]

    clock[0] += 300
    app, ctx = launch(isolated_env, clock)
    assert not ctx.submitted and not app.is_refreshing
    assert "Not signed in with a subscription" in screen(app) and "Loading…" not in screen(app)
    (retry,) = (k for k in ctx._timers if k.startswith("retry:"))
    assert ctx._timers[retry].delay_s == 3300
    app.on_stop()

    clock[0] += 1
    app, ctx = launch(isolated_env, clock)
    assert len(ctx.submitted) == 1 and "Not signed in" in screen(app)
    finish(app, ctx)
    (retry,) = (k for k in ctx._timers if k.startswith("retry:"))
    assert ctx._timers[retry].delay_s == 3600 and not ctx._timers[retry].repeat
    clock[0] += 3600
    app.on_event(TimerEvent(retry), ctx)
    assert len(ctx.submitted) == 1
    finish(app, ctx)
    app.on_event(TimerEvent(retry), ctx)
    assert not ctx.submitted
    app.on_stop()


def test_stale_windows_age_expiry_and_unavailable_forgets(isolated_env):
    clock = [MOCK_NOW]
    _write_exe(Path(isolated_env["PATH"]) / "claude", "")
    app, ctx = launch(isolated_env, clock)
    finish(app, ctx, OK)
    assert "resets in 2 h" not in screen(app) and "resets in 2 min" in screen(app)
    assert ctx._timers["age_tick"].delay_s == 30 and ctx._timers["age_tick"].repeat
    clock[0] += 30
    app.on_event(KeyEvent("r"), ctx)
    finish(app, ctx, Answer("failed", "timed out"))
    assert "timed out · last reading just now" in screen(app)
    app.on_stop()
    clock[0] += 30
    app, ctx = launch(isolated_env, clock)
    assert not ctx.submitted
    assert "timed out · last reading 1 min ago" in screen(app)
    assert "81 %" in screen(app) and "resets in 1 min" in screen(app)
    before, _ = _render_app(app, 48, 40)
    app.on_event(TimerEvent("age_tick"), ctx)
    assert _render_app(app, 48, 40)[0].render_diff(before) == b""
    clock[0] += 60
    app.on_event(TimerEvent("age_tick"), ctx)
    assert "reset · waiting for a new reading" in screen(app) and "81 %" not in screen(app)
    assert "last reading 2 min ago" in screen(app)
    app.request_refresh(ctx)
    finish(app, ctx, Answer("unavailable", "No quota"))
    assert app.quotas.readings[CLAUDE].read_at is None and "waiting" not in screen(app)
    app.request_refresh(ctx)
    finish(app, ctx, Answer("failed", "broken"))
    assert "broken" in screen(app) and "last reading" not in screen(app)
    app.on_stop()


def test_manual_refresh_joins_each_pending_read_and_stale_answers_lose(isolated_env):
    for name in ("claude", "codex"):
        _write_exe(Path(isolated_env["PATH"]) / name, "")
    app, ctx = launch(isolated_env, [MOCK_NOW])
    assert len(ctx.submitted) == 2
    old = finish(app, ctx, OK)
    assert "81 %" in screen(app) and "Loading…" in screen(app) and app.is_refreshing
    app.on_event(KeyEvent("r"), ctx)
    assert len(ctx.submitted) == 2
    finish(app, ctx, Answer("failed", "offline"), index=1)
    grid, _ = _render_app(app, 48, 40)
    target = next(t for t in grid.targets if t.action == "refresh")
    app.on_event(TargetEvent(target, target.row, target.col), ctx)
    assert len(ctx.submitted) == 2
    finish(app, ctx, Answer("failed", "no response"))
    finish(app, ctx, Answer("unavailable", "newest"))
    app.on_event(old, ctx)
    assert not app.is_refreshing and "newest" in screen(app) and "81 %" not in screen(app)
    assert app.quotas.readings[CODEX].answer.message == "no response"
    app.on_stop()


def test_changed_agent_identity_drops_reading_pending_reply_and_discovery(isolated_env):
    old = Agent("claude", "work")
    new = Agent("codex", "work")
    app, ctx = launch(isolated_env, [MOCK_NOW], Config(agents=(old,)))
    finish(app, ctx, OK)
    app.request_refresh(ctx)
    stale_key, _ = ctx.submitted.pop()
    app.apply_config(ConfigResult(Config(), blocks_prs=True), ctx)
    assert old not in app.quotas.readings
    app.apply_config(ConfigResult(Config(agents=(new,)), blocks_prs=True), ctx)
    finish(app, ctx, index=1)
    finish(app, ctx)
    app.on_event(TaskResult(stale_key, OK), ctx)
    assert list(app.quotas.agents) == [new] and not app.quotas.readings
    assert len(ctx.submitted) == 1
    finish(app, ctx)
    assert "work was not found." in screen(app)
    app.on_stop()
    app, ctx = launch(isolated_env, [MOCK_NOW], Config(agents=(old,)))
    assert not app.quotas.readings and len(ctx.submitted) == 1
    app.on_stop()
    assert json.loads((Path(isolated_env["HERDR_PLUGIN_STATE_DIR"]) / "quotas.json").read_text()) == []


def test_unwritable_quota_state_does_not_change_screen(isolated_env):
    _write_exe(Path(isolated_env["PATH"]) / "claude", "")
    state = Path(isolated_env["HERDR_PLUGIN_STATE_DIR"])
    state.touch()
    app, ctx = launch(isolated_env, [MOCK_NOW])
    finish(app, ctx, OK)
    assert app.quotas.writer.flush() and "81 %" in screen(app)
    app.on_stop()
    assert state.read_bytes() == b""


def test_quota_writer_coalesces_off_loop(monkeypatch, isolated_env):
    _write_exe(Path(isolated_env["PATH"]) / "claude", "")
    entered, release = threading.Event(), threading.Event()
    calls = []

    def save(path, data):
        calls.append((threading.current_thread(), data[0]["answer"]["message"]))
        entered.set()
        return release.wait(5)

    monkeypatch.setattr("greenlight.quota_monitor.write_private_json", save)
    app, ctx = launch(isolated_env, [MOCK_NOW])
    finish(app, ctx, OK)
    assert entered.wait(5)
    for reason in ("second", "last"):
        app.request_refresh(ctx)
        finish(app, ctx, Answer("failed", reason))
    assert "last · last reading" in screen(app)
    release.set()
    app.on_stop()
    worker = calls[0][0]
    assert worker is not threading.current_thread() and calls == [(worker, ""), (worker, "last")]


@pytest.mark.parametrize("bad", ["[" * 3000, "null", "1e999", "NaN", "true", "1" + "0" * 5000, r'"\ud800"', "[{}]"])
def test_bad_quota_file_never_defers_read(isolated_env, bad):
    _write_exe(Path(isolated_env["PATH"]) / "claude", "")
    state = Path(isolated_env["HERDR_PLUGIN_STATE_DIR"])
    state.mkdir()
    raw = (
        '{"type":"claude","command":"claude","tried":100,"read_at":100,"answer":{"status":"ok","message":"","windows":[{"slot":"session","used":'
        + bad
        + ',"reset":null,"length":18000}]}}'
    )
    (state / "quotas.json").write_text("[" + raw + "]")
    app, ctx = launch(isolated_env, [101])
    assert not app.quotas.readings and len(ctx.submitted) == 1
    app.on_stop()


def test_config_discovery_deferred_and_opening_refresh(isolated_env, monkeypatch):
    cfg = Path(isolated_env["HERDR_PLUGIN_CONFIG_DIR"]) / "config.json"
    cfg.parent.mkdir()
    cfg.write_text('{"author":false,"threshold":81,"agents":[{"type":"codex","command":"work"}]}')
    with monkeypatch.context() as patch:

        def forbidden(*args, **kwargs):
            pytest.fail("disk access before the first frame")

        patch.setattr(Path, "read_text", forbidden)
        patch.setattr(Path, "is_file", forbidden)
        patch.setattr("greenlight.agents.shutil.which", forbidden)
        app = MonitorApp(env=isolated_env)
        ctx = _RecordingCtx()
        app.on_start(ctx)
        app.on_event(KeyEvent("r"), ctx)
        assert [k for k, _ in ctx.submitted] == ["config"] and "Loading…" in screen(app)
    finish(app, ctx)
    assert len(ctx.submitted) == 1
    finish(app, ctx)
    finish(app, ctx)
    assert "work was not found." in screen(app) and "Pull requests are not read" in screen(app)
    assert app._config_result.config.threshold == 81
    app.on_stop()
    app = MonitorApp(env=isolated_env)
    app.on_start(ctx)
    app.apply_config(ConfigResult(blocks_prs=True), ctx)
    finish(app, ctx)
    finish(app, ctx)
    assert not ctx.submitted and "No agent found on this host." in screen(app)
    app.on_stop()


@pytest.mark.parametrize("cols", [36, 47, 100])
def test_incoming_quota_preserves_first_row_and_selection_before_wheel(cols):
    app, _, _ = build_state_app("HOME")
    ctx = _RecordingCtx(cols, 10)
    app.quotas.readings.pop(CLAUDE)
    app.quotas.refresh(ctx)
    ctx.frame = app.view(ctx).measure_frame(cols, 10)
    if cols == 100:
        for _ in range(3):
            app.on_event(MouseEvent("wheel_down", 5, 2), ctx)
    for _ in range(10):
        app.on_event(MouseEvent("wheel_down", 5, cols - 2), ctx)
    before = _render_app(app, cols, 10)[0].plain_rows()
    selected = app._selected_id
    scroll = app._detail_scroll if cols == 100 else app._list_scroll
    assert scroll.offset == 10
    answer = Answer("ok", windows=(*OK.windows, Window("week", 30, 604800, None)))
    finish(app, ctx, answer)
    app.on_event(MouseEvent("wheel_down", 5, cols - 2), ctx)
    assert scroll.offset == 12 and app._selected_id == selected
    after = _render_app(app, cols, 10)[0].plain_rows()
    start = 50 if cols == 100 else 0
    assert after[4][start:] == before[5][start:]
    if cols == 100:
        assert app._list_scroll.offset == 3 and before[4][:50] == after[4][:50]
    app.on_stop()


def test_narrow_selection_and_quota_resize_without_redraw():
    app, _, _ = build_state_app("HOME")
    ctx = _RecordingCtx(36, 10)
    app.on_start(ctx)
    ctx.frame = app.view(ctx).measure_frame(36, 10)
    first = app._selected_id
    for _ in range(3):
        app.on_event(KeyEvent("down"), ctx)
    assert app._list_scroll.offset == 3 and app._selected_id == first
    for cols in (100, 47):
        ctx.cols = cols
        app.on_event(ResizeEvent(cols, 10), ctx)
        app.on_event(MouseEvent("wheel_down", 5, cols - 2), ctx)
        scroll = app._detail_scroll if cols == 100 else app._list_scroll
        assert scroll.offset == (4 if cols == 100 else 5) and "codex" in scroll.anchor.key
    for _ in range(3):
        app.on_event(KeyEvent("down"), ctx)
    assert app._selected_id == first and app._list_scroll.offset == 8
    app.on_event(KeyEvent("down"), ctx)
    assert app._selected_id != first
    app.on_event(KeyEvent("up"), ctx)
    assert app._selected_id == first
    previous = app._list_scroll.offset
    app.on_event(KeyEvent("up"), ctx)
    assert app._list_scroll.offset == previous - 1
    app.on_stop()


def test_no_pr_scrolling_and_first_arrival():
    app, _, _ = build_state_app("WIDE-EIGHT-EMPTY")
    ctx = _RecordingCtx(36, 10)
    app.on_start(ctx)
    for _ in range(4):
        app.on_event(KeyEvent("down"), ctx)
    assert app._list_scroll.offset == 4
    ctx.cols = 100
    app.on_event(ResizeEvent(100, 10), ctx)
    app.on_event(KeyEvent("right"), ctx)
    app.on_event(KeyEvent("up"), ctx)
    assert app._detail_scroll.offset == 3
    app._apply_snapshot(sample_snapshot(), layout="wide")
    app.on_event(KeyEvent("down"), ctx)
    assert app._detail_scroll.offset == 4
    app.on_event(KeyEvent("left"), ctx)
    app.on_event(KeyEvent("down"), ctx)
    assert app._detail_scroll.offset == 0
    app.on_stop()


def test_pr_timer_skips_agents_but_manual_refresh_reads_both(isolated_env):
    _write_exe(Path(isolated_env["PATH"]) / "claude", """print('{"result":"signed out"}')""")
    app = MonitorApp(env=isolated_env, config_result=ConfigResult(), now_fn=lambda: MOCK_NOW)
    ctx = _RecordingCtx()
    app.on_start(ctx)

    def tasks():
        return [k.split(":")[0] for k, _ in ctx.submitted]

    assert tasks() == ["discover", "load_cache", "pr_fetch"]
    finish(app, ctx)
    assert tasks() == ["load_cache", "pr_fetch", "quota"]
    finish(app, ctx, index=2)
    assert "Not signed in" in screen(app) and "Refreshing…" in screen(app)
    finish(app, ctx)
    finish(app, ctx)
    assert not app.is_refreshing
    app.on_event(TimerEvent("pr_refresh"), ctx)
    assert tasks() == ["pr_fetch"]
    app.on_event(KeyEvent("r"), ctx)
    assert tasks() == ["pr_fetch", "quota"]
    finish(app, ctx)
    finish(app, ctx)
    assert not app.is_refreshing
    app.on_stop()


def test_refresh_during_config_bypasses_fresh_cache(isolated_env):
    _write_exe(Path(isolated_env["PATH"]) / "claude", "")
    app, ctx = launch(isolated_env, [MOCK_NOW])
    finish(app, ctx, OK)
    app.on_stop()
    app = MonitorApp(env=isolated_env, now_fn=lambda: MOCK_NOW)
    app.on_start(ctx)
    app.request_refresh(ctx)
    assert finish(app, ctx).key == "config"
    assert finish(app, ctx).key.startswith("discover:")
    assert "81 %" in screen(app)
    assert sum(k.startswith("quota:") for k, _ in ctx.submitted) == 1
    app.on_stop()


def test_quota_permission_error_and_hidden_cleanup(monkeypatch, isolated_env):
    _write_exe(Path(isolated_env["PATH"]) / "claude", "")
    app, ctx = launch(isolated_env, [MOCK_NOW])
    finish(app, ctx, OK)
    app.on_stop()
    path = Path(isolated_env["HERDR_PLUGIN_STATE_DIR"]) / "quotas.json"
    with monkeypatch.context() as patch:

        def denied(*args, **kwargs):
            raise PermissionError

        patch.setattr(Path, "read_text", denied)
        app, ctx = launch(isolated_env, [MOCK_NOW])
        assert not app.quotas.readings and len(ctx.submitted) == 1
        app.on_stop()
    app, ctx = launch(isolated_env, [MOCK_NOW], Config(hide_agents=("claude",)))
    assert not ctx.submitted and not app.quotas.readings
    app.on_stop()
    assert json.loads(path.read_text()) == []


def test_clock_moved_back_reads_again_instead_of_waiting(isolated_env):
    _write_exe(Path(isolated_env["PATH"]) / "claude", """print('{"result":"signed out"}')""")
    clock = [MOCK_NOW]
    app, ctx = launch(isolated_env, clock)
    finish(app, ctx, OK)
    app.on_stop()
    app = MonitorApp(env=isolated_env, config_result=ConfigResult(blocks_prs=True), now_fn=lambda: clock[0])
    ctx = _RecordingCtx()
    app.on_start(ctx)
    key, work = ctx.submitted.pop(0)
    loaded = work()
    clock[0] -= 86400
    app.on_event(TaskResult(key, loaded), ctx)
    assert app.is_refreshing and len(ctx.submitted) == 1
    assert "Loading…" in screen(app) and "%" not in screen(app)
    app.on_stop()


def test_one_retry_timer_per_agent_and_none_once_hidden(isolated_env):
    for name in ("claude", "codex"):
        _write_exe(Path(isolated_env["PATH"]) / name, "raise SystemExit(1)")
    clock = [MOCK_NOW]
    app, ctx = launch(isolated_env, clock)

    def retries():
        return [k for k in ctx._timers if k.startswith("retry:")]

    for _ in range(3):
        app.request_refresh(ctx)
        while ctx.submitted:
            finish(app, ctx, Answer("failed", "timed out"))
        assert len(retries()) == 2
    app.apply_config(ConfigResult(Config(hide_agents=("codex",)), blocks_prs=True), ctx)
    (retry,) = retries()
    app.on_event(TimerEvent(retry), ctx)
    assert list(app.quotas._pending.values()) == [CLAUDE]
    app.on_stop()


def test_no_agent_line_without_home_or_path():
    app, _ = launch({}, [MOCK_NOW])
    assert "No agent found on this host." in screen(app)
    app.on_stop()


def test_quota_row_read_on_the_phone_goes_on_in_the_right_column():
    app, _, _ = build_state_app("HOME")
    ctx = _RecordingCtx(100, 10)
    app.on_start(ctx)

    def frame():
        ctx.frame = app.view(ctx).measure_frame(ctx.cols, ctx.rows)

    def resize(cols):
        ctx.cols = cols
        app.on_event(ResizeEvent(cols, 10), ctx)
        frame()

    frame()
    for col, steps in ((5, 4), (95, 5)):
        for _ in range(steps):
            app.on_event(MouseEvent("wheel_down", 5, col), ctx)
            frame()
    assert app._list_scroll.offset and app._detail_scroll.offset
    resize(48)
    while not (app._list_scroll.anchor.key or "").startswith("quota:claude"):
        app.on_event(MouseEvent("wheel_up", 5, 5), ctx)
        frame()
    reading = app._list_scroll.anchor.key
    resize(100)
    assert app._detail_scroll.anchor.key == reading and app._list_scroll.offset == 0
    app.on_stop()


@pytest.mark.parametrize("moved", [True, False])
def test_top_of_the_phone_page_goes_on_in_the_right_column(moved):
    app, _, _ = build_state_app("HOME")
    ctx = _RecordingCtx(100, 10)
    app.on_start(ctx)

    def frame():
        ctx.frame = app.view(ctx).measure_frame(ctx.cols, ctx.rows)

    def resize(cols):
        ctx.cols = cols
        app.on_event(ResizeEvent(cols, 10), ctx)
        frame()

    frame()
    for col, steps in ((5, 4 if moved else 0), (95, 12)):
        for _ in range(steps):
            app.on_event(MouseEvent("wheel_down", 5, col), ctx)
            frame()
    place = app._detail_scroll.offset
    assert place and not app._on_quota(app._detail_scroll)
    resize(48)
    while app._list_scroll.offset:
        app.on_event(MouseEvent("wheel_up", 5, 5), ctx)
        frame()
    resize(100)
    # A page the reader never scrolled gives the right column its place back.
    assert app._detail_scroll.offset == (0 if moved else place)
    app.on_stop()
