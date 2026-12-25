"""Settings edits and the file queue, using only private temporary files."""

import json
import threading
from pathlib import Path

import pytest
from greenlight import settings_io
from greenlight.app import MonitorApp
from greenlight.config import ConfigResult, config_path_from_env, validate_config_data
from greenlight.events import KeyEvent
from greenlight.settings import LIMIT_MESSAGE, WRITE_ERROR, Change, controls
from greenlight.settings_io import save
from test_io import _RecordingCtx
from test_quota_monitor import finish, screen


def test_new_private_file_missing_directory_and_links(tmp_path):
    path = tmp_path / "new" / "config.json"
    assert save(path, Change("threshold", percent=85)).result.config.threshold == 85
    assert path.stat().st_mode & 0o777 == 0o600
    for target in ("new/config.json", "other/missing.json"):
        link = tmp_path / target.split("/")[0]
        alias = tmp_path / (link.name + ".json")
        alias.symlink_to(target)
        front = tmp_path / ("link-" + alias.name)
        front.symlink_to(alias.name)
        assert not save(front, Change("exclude", "Oak", False)).message
        assert front.is_symlink() and alias.is_symlink()
        assert json.loads((tmp_path / target).read_text())["exclude"] == ["Oak"]
        assert front.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text())["threshold"] == 85
    assert save(None, Change("threshold", percent=80)).message == WRITE_ERROR


def test_two_screens_merge_each_edit_and_preserve_unknown_keys(tmp_path):
    path = tmp_path / "config.json"
    extra = {"other": ["\ud800", {"flag": True}]}
    path.write_text(json.dumps({**extra, "exclude": ["Oak", "OAK", "Elm/Blue"]}))
    first = Change("exclude", "oak", True)
    second = Change("exclude", "Fir", False)
    assert save(path, second).result.config.exclude == ("Oak", "Elm/Blue", "Fir")
    assert save(path, first).result.config.exclude == ("Elm/Blue", "Fir")
    assert json.loads(path.read_text()) == {**extra, "exclude": ["Elm/Blue", "Fir"]}
    data = {
        "order": ["Other", "Oak", "Extra", "EXTRA"],
        "exclude": ["Elm/Blue", "ELM", "Birch"],
        "hide_agents": ["AGY", "agy", "CODEX"],
    }
    edited = Change("order", order=("oak", "Birch")).apply(data)
    assert edited["order"] == ["oak", "Birch", "Other", "Extra", "Elm"]
    assert Change("hide_agents", "agy").apply(edited)["hide_agents"] == ["CODEX"]
    assert data["order"] == ["Other", "Oak", "Extra", "EXTRA"]


@pytest.mark.parametrize(("percent", "less", "more"), [(50, None, 55), (82, 80, 85), (100, 95, None)])
def test_threshold_steps_and_limits(percent, less, more):
    (row,) = controls(validate_config_data({"threshold": percent}), (), (), "")
    for key, expected in (("-", less), ("+", more)):
        change = row.change(key)
        assert (change.apply({})["threshold"] if change else None) == expected
    assert row.change("space") is None


def opened(env, data=None):
    path = config_path_from_env(env)
    if path and data is not None:
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data))
    app = MonitorApp(env=env, config_result=ConfigResult(), auto_fetch=False)
    app.quotas.found = ("claude",)
    ctx = _RecordingCtx()
    app.on_event(KeyEvent("s"), ctx)
    assert len(ctx.submitted) == 1 and app.settings.result is None
    finish(app, ctx)
    return app, ctx, path


@pytest.mark.parametrize("key", ["author", "exclude", "order", "threshold", "hide_agents", "agents"])
def test_invalid_key_disables_only_its_controls(isolated_env, key):
    app, ctx, path = opened(isolated_env, {"exclude": ["Oak/Blue", "Elm/Green"], key: False})
    view = screen(app)
    assert f"config.json: {key} is not valid." in view
    assert ("Claude" in view) == (key != "hide_agents")
    assert ("Yellow from" in view) == (key != "threshold")
    assert ("Oak" in view) == (key not in ("exclude", "author"))
    if key in ("exclude", "author"):
        assert not ctx.submitted
    if key == "order":
        assert "↑" not in view and "↓" not in view and "Blue" in view
    before = path.read_bytes()
    if key != "agents":
        edit = Change("exclude", "Oak", False) if key == "author" else Change(key)
        assert save(path, edit).message == WRITE_ERROR
        assert path.read_bytes() == before
    app.on_stop()


@pytest.mark.parametrize("raw", ["[]", '{"threshold":', '["\\ud800"]', "[" * 2000, '{"x":1e9999}', '{"x":NaN}'])
def test_broken_file_before_save_rolls_back_until_next_change(isolated_env, raw):
    app, ctx, path = opened(isolated_env, {})
    path.write_text(raw)
    app.on_event(KeyEvent("space"), ctx)
    assert "[ ] Claude" in screen(app)
    finish(app, ctx, index=-1)
    assert WRITE_ERROR in screen(app) and "[x] Claude" in screen(app)
    assert path.read_text() == raw
    app.on_event(KeyEvent("down"), ctx)
    assert WRITE_ERROR in screen(app)
    path.write_text('{"order":["Fir"]}')
    app.on_event(KeyEvent("+"), ctx)
    assert WRITE_ERROR not in screen(app)
    finish(app, ctx, index=-1)
    assert "Fir" in screen(app) and json.loads(path.read_text())["threshold"] == 85
    app.on_stop()


def test_non_object_and_unreadable_replace_both_sections(isolated_env, monkeypatch):
    app, ctx, path = opened(isolated_env, [])
    assert "config.json is not valid JSON." in screen(app) and "Agents" not in screen(app)
    assert not app.settings.rows and not ctx.submitted
    app.on_event(KeyEvent("esc"), ctx)

    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(Path, "read_text", denied)
    app.on_event(KeyEvent("s"), ctx)
    finish(app, ctx)
    assert "config.json could not be read." in screen(app) and "Accounts" not in screen(app)
    assert save(path, Change("threshold", percent=90)).message == WRITE_ERROR
    app.on_stop()


def test_write_denied_preserves_original_and_control(isolated_env, monkeypatch):
    app, ctx, path = opened(isolated_env, {"threshold": 82})

    attempts = []

    def denied(source, dest):
        attempts.append((source, dest, json.loads(source.read_text())))
        raise PermissionError

    monkeypatch.setattr("os.replace", denied)
    for key in ("down", "+"):
        app.on_event(KeyEvent(key), ctx)
    assert "85 %" in screen(app)
    finish(app, ctx, index=-1)
    assert WRITE_ERROR in screen(app) and "82 %" in screen(app)
    [(source, dest, data)] = attempts
    assert source.parent == path.parent and source != path == dest and data == {"threshold": 85}
    assert list(path.parent.iterdir()) == [path] and json.loads(path.read_text()) == {"threshold": 82}
    app.on_stop()


def test_101st_exclusion_refused_then_one_removed(isolated_env):
    entries = [f"Oak/r{i}" for i in range(100)]
    app, ctx, path = opened(isolated_env, {"exclude": entries})
    for key in ("down", "down", "enter"):
        app.on_event(KeyEvent(key), ctx)
    finish(app, ctx, index=-1)
    assert LIMIT_MESSAGE in " ".join(screen(app).split())
    assert "[x] Oak" in screen(app) and json.loads(path.read_text())["exclude"] == entries
    for key in ("down", "space"):
        app.on_event(KeyEvent(key), ctx)
    finish(app, ctx, index=-1)
    assert app.settings.message is None and json.loads(path.read_text())["exclude"] == entries[1:]
    app.on_stop()


def test_queued_taps_and_shutdown_drain_once(isolated_env, monkeypatch):
    app, ctx, path = opened(isolated_env, {"threshold": 82})
    started, release = threading.Event(), threading.Event()
    calls = []

    def slow(path, change):
        calls.append(change)
        started.set()
        assert release.wait(5)
        return save(path, change)

    monkeypatch.setattr(settings_io, "save", slow)
    app.on_event(KeyEvent("space"), ctx)
    _, work = ctx.submitted.pop()
    worker = threading.Thread(target=work)
    worker.start()
    try:
        assert started.wait(5)
        for key in ("enter", "down", "+", "+"):
            app.on_event(KeyEvent(key), ctx)
        assert len(ctx.submitted) == 1 and ctx.submitted[0][0].startswith("repositories:")
        assert "[x] Claude" in screen(app) and "90 %" in screen(app)
        assert len(calls) == 1
    finally:
        release.set()
        app.on_stop()
        worker.join(5)
    assert [c.include for c in calls[:2]] == [False, True]
    assert [c.percent for c in calls[2:]] == [85, 90]
    assert json.loads(path.read_text()) == {"hide_agents": [], "threshold": 90}


def test_pending_changes_rebased_over_editor_fix_and_break(isolated_env):
    app, ctx, path = opened(isolated_env, {"threshold": False})
    path.write_text('{"threshold":82,"exclude":["Oak/Blue"]}')
    for key in ("space", "space"):
        app.on_event(KeyEvent(key), ctx)
    finish(app, ctx, index=-1)
    assert "[x] Claude" in screen(app) and "82 %" in screen(app) and "Blue" in screen(app)
    assert json.loads(path.read_text())["hide_agents"] == ["claude"]
    path.write_text('{"hide_agents":null,"threshold":90}')
    finish(app, ctx, index=-1)
    assert "hide_agents is not valid." in screen(app) and "90 %" in screen(app)
    assert json.loads(path.read_text())["hide_agents"] is None
    app.on_stop()
