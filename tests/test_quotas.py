"""Contract tests for the three command protocols, using isolated executables only."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from greenlight import agents
from greenlight.agents import discover, read_agent
from greenlight.config import Agent, Config, validate_config_data
from greenlight.manifest import read_manifest_version
from greenlight.process import CommandResult, ProcessTracker
from greenlight.quotas import (
    DAY,
    SESSION,
    WEEK,
    Answer,
    Window,
    agy_auth,
    agy_reset,
    claude_reset,
    codex_reply,
    decode,
    parse_agy,
    parse_claude,
    restore,
    window_label,
)
from test_pty_prs import _write_exe

PREFIX = "You are currently using your subscription.\n"
NO_QUOTA = "No subscription quota. Sign in with ChatGPT."


def epoch(text):
    return int(datetime.fromisoformat(text + "+00:00").timestamp())


def run(env, kind, body, *, command=None):
    command = command or kind
    path = _write_exe(Path(env["PATH"]) / command, body)
    return read_agent(
        Agent(kind, command),
        str(path),
        ProcessTracker(kill_grace_s=0.1),
        env,
        Path(env["HERDR_PLUGIN_STATE_DIR"]),
        timeout=3,
    )


def test_claude_subscription_slots_and_command(isolated_env, monkeypatch):
    now = epoch("2026-11-12T13:00")
    monkeypatch.setattr("greenlight.agents.time.time", lambda: now)
    answer = {
        "result": PREFIX + "Current week (all models): 80.5% used · day 5 of 7 · resets Nov 16, 6:59am (Europe/Paris)\n"
        "Current week (Fable): 24% used\nCurrent session: 38% used · resets 3pm (Europe/Paris)\n"
        "Current session: 50% used"
    }
    body = f"""
import os,sys,json
assert os.getcwd()==os.environ["HOME"]
bin_dir={isolated_env["PATH"]!r}
assert os.environ["PATH"].split(os.pathsep)==[bin_dir,os.getcwd()+"/.local/bin",bin_dir]
assert sys.argv[1:]==["-p","/usage","--no-session-persistence","--output-format","json",
                      "--settings",'{{"disableAllHooks":true}}']
print(json.dumps({answer!r}))
"""
    assert run(isolated_env, "claude", body) == Answer(
        "ok",
        windows=(
            Window("session", 38, SESSION, epoch("2026-11-12T14:00")),
            Window("week", 80.5, WEEK, epoch("2026-11-16T05:59")),
        ),
    )
    assert parse_claude(
        {"result": PREFIX + "Current week (all models): 110% used · day 1 of 7"}, 0, now, {}
    ).windows == (Window("week", 100, WEEK, None),)


def test_resets_midnight_new_year_and_clock_change():
    zones = {name: ZoneInfo(name) for name in ("Europe/Paris", "UTC")}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "America/New_York")
        time.tzset()
        try:
            now = epoch("2026-12-31T23:59:30")
            for text, expected in [
                ("12am (UTC)", "2027-01-01T00:00"),
                ("11:59pm (UTC)", "2026-12-31T23:59"),
                ("1pm (Europe/Paris)", "2027-01-01T12:00"),
                ("Jan 2, 9am (UTC)", "2027-01-02T09:00"),
                ("Jul 3, 9am (Europe/Paris)", "2027-07-03T07:00"),
                ("Dec 31, 11pm (UTC)", "2026-12-31T23:00"),
            ]:
                assert claude_reset(text, now, zones) == epoch(expected)
            for bad in (
                "13pm (UTC)",
                "Nov 31, 9am (UTC)",
                "Feb 29, 9am (UTC)",
                "soon",
                "1am (Bad/Zone)",
                "24:00 (UTC)",
            ):
                assert claude_reset(bad, now, zones) is None
            assert claude_reset("Feb 29, 9am (UTC)", epoch("2027-12-31T10:00"), zones) == epoch("2028-02-29T09:00")
            assert claude_reset("2:30am (Europe/Paris)", epoch("2026-10-25T00:45"), zones) == epoch("2026-10-25T01:30")
            reset = epoch("2026-03-08T07:30")
            w = Window("week", 0, WEEK, reset)
            assert w.reset_text(reset - DAY) == "resets Sun 03:30"
            assert w.reset_text(reset - 3600) == "resets in 1 h"
        finally:
            patch.undo()
            time.tzset()


def test_codex_open_input_protocol_and_windows(isolated_env):
    expected = [
        {
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {"name": "herdr-greenlight", "version": read_manifest_version()}},
        },
        {"method": "initialized"},
        {"id": 2, "method": "account/rateLimits/read"},
    ]
    body = f"""
import json,sys,signal,select
assert sys.argv[1:]==["app-server"]
lines=[json.loads(sys.stdin.readline()) for _ in range(3)]
assert all(line.pop("jsonrpc")=="2.0" for line in lines)
assert lines=={expected!r}
assert not select.select([sys.stdin],[],[],0)[0]
print("not json")
print(json.dumps({{"id":1,"result":{{}}}}))
print(json.dumps({{"id":7,"error":{{"message":"skip"}}}}))
print(json.dumps({{"id":2,"result":{{"rateLimits":{{"primary":{{"usedPercent":90}}}},
 "rateLimitsByLimitId":{{"codex":{{"secondary":{{"usedPercent":-1,"windowDurationMins":300}},
 "primary":{{"usedPercent":16,"windowDurationMins":10080,"resetsAt":1795007850.9}}}}}}}}}}),flush=True)
signal.pause()
"""
    assert run(isolated_env, "codex", body) == Answer(
        "ok", windows=(Window("primary", 16, WEEK, 1795007850), Window("secondary", 0, SESSION, None))
    )
    bucket = {"primary": {"usedPercent": 125, "windowDurationMins": -1, "resetsAt": 1e300}}

    def reply(**fields):
        return codex_reply(json.dumps({"id": 2, "result": fields}))

    assert reply(rateLimits=bucket).windows == (Window("primary", 100, None, None),)
    assert reply(rateLimits=bucket, rateLimitsByLimitId={"other": bucket}).message == NO_QUOTA
    for bad in (False, None, "2", [], {}, float("nan"), float("inf"), 10**500):
        assert reply(rateLimits={"primary": {"usedPercent": bad}}).message == NO_QUOTA


def test_agy_slots_and_iso_time(isolated_env):
    groups = [
        {
            "buckets": [
                {"id": "other", "remaining_fraction": 0},
                {"id": "gemini-5h", "remaining_fraction": False},
                {"id": "gemini-weekly", "remaining_fraction": -1, "reset_time": "2028-02-29T12:00:00+02:00"},
            ]
        },
        {
            "buckets": [
                {"id": "gemini-5h", "remaining_fraction": 0.195, "reset_time": "2026-11-12T15:48:40.12345Z"},
                {"id": "gemini-5h", "remaining_fraction": 1},
            ]
        },
    ]
    data = {"status": "SUCCESS", "command": {"data": {"groups": groups}}}
    body = f"""
import sys,json
assert sys.argv[1:]==["-p","/usage","--output-format","json"]
assert sys.stdin.read()==""
print(json.dumps({data!r}))
"""
    assert run(isolated_env, "agy", body) == Answer(
        "ok",
        windows=(
            Window("gemini-5h", 80.5, SESSION, epoch("2026-11-12T15:48:40")),
            Window("gemini-weekly", 100, WEEK, epoch("2028-02-29T10:00")),
        ),
    )
    for bad in (
        "soon",
        12,
        "2026-02-30T10:00:00Z",
        "2026-11-12T25:00:00Z",
        "2026-11-12T09:00:00",
        "2026-01-01T00:00:00+24:00",
        "9999-12-31T23:59:59-12:00",
    ):
        assert agy_reset(bad) is None


@pytest.mark.parametrize(
    ("kind", "data", "code", "status", "message"),
    [
        ("claude", {"result": "costs"}, 0, "unavailable", "Not signed in with a subscription. Run work, then /login."),
        (
            "claude",
            {"result": PREFIX + "Current week (Fable): 5% used"},
            0,
            "unavailable",
            "Unknown answer. Update work.",
        ),
        ("claude", {"is_error": True, "result": " busy\nagain"}, 3, "failed", "busy"),
        ("claude", {"is_error": True}, 1, "failed", "reported an error"),
        ("claude", {"result": PREFIX + "Current session: 2% used"}, 5, "failed", "exited with code 5"),
        ("claude", "oops", 0, "failed", "answered with something that is not JSON"),
        ("codex", {"id": 1, "error": {"message": "login"}}, 1, "failed", "login"),
        (
            "codex",
            {"id": 2, "error": {"message": "authentication required"}},
            1,
            "unavailable",
            "Not signed in. Run work login.",
        ),
        ("codex", {"id": 2, "error": {"code": -32601}}, 1, "unavailable", "Cannot report its quota. Update Codex."),
        (
            "codex",
            {"id": 2, "error": {"message": "unknown variant"}},
            0,
            "unavailable",
            "Cannot report its quota. Update Codex.",
        ),
        ("codex", {"id": 2, "result": {}}, 0, "unavailable", NO_QUOTA),
        ("codex", {"id": 2, "error": {}}, 0, "failed", "reported an error"),
        (
            "codex",
            {"id": 2, "error": {"message": "session ended\nplease sign in"}},
            1,
            "unavailable",
            "Not signed in. Run work login.",
        ),
        ("codex", {"id": 2, "error": {"message": "busy\nagain"}}, 2, "failed", "busy"),
        ("codex", "oops", 0, "failed", "answered with something that is not JSON"),
        ("agy", "oops", 0, "unavailable", "Unknown answer. Update work."),
        ("agy", "oops", 2, "failed", "exited with code 2"),
        ("agy", {"status": "SUCCESS"}, 0, "unavailable", "Unknown answer. Update work."),
        (
            "agy",
            {"status": "SUCCESS", "command": {"data": {"groups": []}}},
            0,
            "unavailable",
            "No Gemini quota for this account.",
        ),
        ("agy", {"status": "ERROR", "error": "busy\nmore", "response": "other"}, 1, "failed", "busy"),
        ("agy", {"status": "ERROR", "response": "busy\nunauthorized"}, 1, "failed", "busy"),
        ("agy", {"status": "ERROR"}, 1, "failed", "ERROR"),
        (
            "agy",
            {"status": "ERROR", "error": "bad\nunauthorised"},
            1,
            "unavailable",
            "Not signed in. Run work and sign in.",
        ),
    ],
)
def test_agent_answer_and_error_lines(isolated_env, kind, data, code, status, message):
    raw = data if isinstance(data, str) else json.dumps(data)
    assert run(isolated_env, kind, f"print({raw!r})\nraise SystemExit({code})", command="work") == Answer(
        status, message
    )


@pytest.mark.parametrize("kind", ["claude", "codex", "agy"])
def test_agent_signal_and_start_failure(isolated_env, kind):
    assert run(isolated_env, kind, "import os,signal\nos.kill(os.getpid(),signal.SIGTERM)") == Answer(
        "failed", "killed by signal 15"
    )
    path = Path(isolated_env["PATH"]) / kind
    path.chmod(0o600)
    answer = read_agent(Agent(kind, kind), str(path), ProcessTracker(), isolated_env, None)
    assert answer.status == "failed" and answer.message.startswith("could not start: ")


def test_pace_labels_half_up_and_reset_age():
    assert [window_label(n) for n in (SESSION, WEEK, DAY * 30, 3600, 2700, None)] == [
        "5 h",
        "Week",
        "30 d",
        "1 h",
        "45 min",
        "Quota",
    ]
    w = Window("session", 80.5, SESSION, 100000)
    assert (w.percent, w.tone(81), w.tone(82)) == (81, "warning", "normal")
    assert Window("session", 99.5, SESSION, None).tone(100) == "full"
    assert w.pace(100000 - SESSION * 2) == 0 and w.pace(100001) == 1 and w.pace(91000) == 0.5
    assert Window("week", 30, None, 90000).pace(0) is None
    assert Window("week", 30, WEEK, None).pace(0) is None
    assert w.reset_text(99980) == "resets in 1 min" and w.reset_text(92200) == "resets in 2 h 10 min"
    assert w.reset_text(100000) == "reset · waiting for a new reading"


def test_agent_settings_validation_and_order():
    def extra(command, kind="agy"):
        return {"command": command, "type": kind}

    for bad in (None, True, 49, 101, 80.5, "80", float("nan")):
        result = validate_config_data({"threshold": bad, "hide_agents": [None], "agents": [{}]})
        assert result.config == Config() and not result.blocks_prs
        assert (
            result.invalid_keys == {"threshold", "hide_agents", "agents"}
            and result.error == "config.json: threshold is not valid."
        )
    for bad in (
        None,
        {},
        [extra("x")] * 2,
        [extra("x"), extra("~/X", "codex")],
        [extra("a", "other")],
        [extra(str(n)) for n in range(6)],
        *[
            [extra(c)]
            for c in (
                "Claude",
                "~/CoDex",
                "/Antigravity",
                "",
                1,
                "x/y",
                "~other/z",
                "a b",
                "a:",
                "/x:y",
                "~/a\n",
                "/x/\ud800",
                "/x/",
            )
        ],
    ):
        assert validate_config_data({"agents": bad}).invalid_keys == {"agents"}
    assert validate_config_data({"hide_agents": ["other"]}).error == "config.json: hide_agents is not valid."
    added = validate_config_data({"agents": [extra("agy")]}).config.agents[0]
    assert added.name == "agy" and added == Agent("agy", "agy")
    for threshold in (50, 100):
        good = validate_config_data(
            {
                "threshold": threshold,
                "hide_agents": ["AGY", "agy"],
                "agents": [extra("a_1+.-"), extra("~/x y"), extra("/b")],
            }
        )
        assert not good.error and good.config.threshold == threshold and good.config.hide_agents == ("agy",)
        assert [a.name for a in good.config.agents] == ["a_1+.-", "x y", "b"]


def test_discovery_home_path_aliases_and_missing(isolated_env):
    path = Path(isolated_env["PATH"])
    local = Path(isolated_env["HOME"]) / ".local/bin"
    builtin = _write_exe(path / "claude", "")
    _write_exe(local / "claude", "")
    _write_exe(local / "codex", "")
    _write_exe(local / "agy", "")
    (path / "alias").symlink_to(builtin)
    os.link(builtin, path / "linked")
    _write_exe(local / "work", "")
    extra = tuple(Agent("claude", name) for name in ("alias", "linked", "~/.local/bin/work", "absent"))
    found = discover(Config(agents=extra, hide_agents=("agy",)), isolated_env)
    assert list(found.values()) == [str(builtin), str(local / "codex"), str(local / "work"), None]
    assert list(found) == [Agent("claude", "claude"), Agent("codex", "codex"), *extra[2:]]
    assert read_agent(extra[-1], None, ProcessTracker(), isolated_env, None) == Answer(
        "unavailable", "absent was not found."
    )


def test_added_command_disappears_after_discovery(isolated_env):
    path = _write_exe(Path(isolated_env["PATH"]) / "work", "")
    config = validate_config_data({"agents": [{"type": "claude", "command": "work"}]}).config
    (agent,) = config.agents
    resolved = discover(config, isolated_env)[agent]
    assert resolved == str(path)
    path.chmod(0o600)
    assert read_agent(agent, resolved, ProcessTracker(), isolated_env, None) == Answer(
        "unavailable", "work was not found."
    )


def test_hostile_agent_data_is_bounded_and_safe(isolated_env):
    assert decode("[" * 3000 + "]" * 3000) is None
    assert parse_claude({"is_error": True, "result": "\x1b[2J\ud800\u009b"}, 1, 0, {}).message == "[2J"
    assert (
        parse_agy({"status": "SUCCESS", "command": {"data": {"groups": [None, {"buckets": [{"id": []}]}]}}}, 0).status
        == "unavailable"
    )
    assert run(isolated_env, "claude", "print('x'*3000000)") == Answer("failed", "reported an error")
    for phrase in (
        "authentication required",
        "authentication failed",
        "unauthorized",
        "unauthorised",
        "unauthenticated",
        "not logged in",
        "not signed in",
    ):
        assert agy_auth("Warning: " + phrase.upper() + "!")
    for benign in ("preunauthorized", "not signed into", "authentication requirements", "Authenticated successfully"):
        assert not agy_auth(benign)


def test_claude_text_between_share_and_reset():
    zones = {"UTC": ZoneInfo("UTC")}
    now = epoch("2026-12-25T10:00")
    for between in (" · ", " ", " · day 4 of 7, ", " · 2 resets left · "):
        answer = parse_claude({"result": PREFIX + f"Current session: 42% used{between}resets 3pm (UTC)"}, 0, now, zones)
        assert answer.windows == (Window("session", 42, SESSION, epoch("2026-12-25T15:00")),)


def test_codex_null_map_is_absent_and_map_without_codex_has_no_quota():
    limits = {"primary": {"usedPercent": 42, "windowDurationMins": 300}}
    for result, status in (
        ({"rateLimitsByLimitId": None, "rateLimits": limits}, "ok"),
        ({"rateLimitsByLimitId": {}, "rateLimits": limits}, "unavailable"),
        ({"rateLimitsByLimitId": {"other": limits}, "rateLimits": limits}, "unavailable"),
    ):
        assert codex_reply(json.dumps({"id": 2, "result": result})).status == status


def test_agy_share_keeps_its_half_percent():
    bucket = {"id": "gemini-5h", "remaining_fraction": 0.425}
    data = {"status": "SUCCESS", "command": {"data": {"groups": [{"buckets": [bucket]}]}}}
    assert parse_agy(data, 0).windows[0].percent == 58


def test_time_skipped_by_a_clock_change_is_the_next_day():
    zones = {"Europe/Paris": ZoneInfo("Europe/Paris")}
    now = epoch("2026-03-28T23:30")
    assert claude_reset("2:30am (Europe/Paris)", now, zones) == epoch("2026-03-30T00:30")
    assert claude_reset("3:30am (Europe/Paris)", now, zones) == epoch("2026-03-29T01:30")


def test_kept_reading_from_the_future_is_rejected():
    now = 1_800_000_000
    window = {"slot": "week", "used": 10, "length": WEEK, "reset": now + DAY}
    kept = {"tried": now, "read_at": now, "answer": {"status": "ok", "message": "", "windows": [window]}}
    assert restore("claude", kept, now)
    assert restore("claude", {**kept, "tried": now + 1}, now) is None
    assert restore("claude", {**kept, "tried": now - 1}, now) is None


def test_very_short_window_reads_one_minute():
    assert window_label(24) == "1 min"


def test_no_home_never_searches_the_root_directory(isolated_env):
    body = "import json,os; print(json.dumps({'is_error': True, 'result': os.getcwd()}))"
    path = _write_exe(Path(isolated_env["PATH"]) / "claude", body)
    for home in ({}, {"HOME": ""}):
        env = {"PATH": isolated_env["PATH"], **home}
        added = Agent("claude", "~/bin/sh")
        assert discover(Config(agents=(added,)), env)[added] is None
        answer = read_agent(Agent("claude", "claude"), str(path), ProcessTracker(kill_grace_s=0.1), env, None)
        # Never the directory Greenlight was opened in, which can hold a project's settings.
        assert answer == Answer("failed", "/")


@pytest.mark.parametrize(("kind", "seconds"), [("claude", 30), ("codex", 15), ("agy", 30)])
def test_time_given_to_each_agent(isolated_env, monkeypatch, kind, seconds):
    given = []

    def fake(self, argv, *, timeout, **kwargs):
        given.append(timeout)
        return CommandResult(None, timed_out=True)

    monkeypatch.setattr(agents.ProcessTracker, "run", fake)
    path = str(_write_exe(Path(isolated_env["PATH"]) / kind, ""))
    assert read_agent(Agent(kind, kind), path, ProcessTracker(), isolated_env, None) == Answer("failed", "timed out")
    assert given == [seconds]


@pytest.mark.parametrize(
    ("chunks", "stops", "signed_out"),
    [
        ([b"authentication ", b"required\n"], [False, True], True),
        ([b"x" * 300 + b" not signed", b" in\n"], [False, True], True),
        ([b"unauthorized", b" now"], [False, True], True),
        ([b"Not signed in"], [False], True),
        ([b"not signed in", b"to remote server\n"], [False, False], False),
        ([b"preunauthorized " + b"x" * 115, b"done\n"], [False, False], False),
        ([b"x" * 129, b"unauthorized\n"], [False, False], False),
        (["éunauthorized ".encode() + b"x" * 115, b"done\n"], [False, False], False),
        (["éunauthorized ".encode() + b"x" * 114, b"done\n"], [False, False], False),
        ([b"unauthorized\xc3", b"\xa9\n"], [False, False], False),
        (["—authentication".encode() + b" " * 114, b"required\n"], [False, True], True),
    ],
)
def test_agy_sign_in_line_split_between_reads(isolated_env, monkeypatch, chunks, stops, signed_out):
    stopped = []

    def fake(self, argv, *, receive, **kwargs):
        stopped.extend(receive(True, chunk) for chunk in chunks)
        return CommandResult(None, timed_out=True)

    monkeypatch.setattr(agents.ProcessTracker, "run", fake)
    path = str(_write_exe(Path(isolated_env["PATH"]) / "agy", ""))
    answer = read_agent(Agent("agy", "agy"), path, ProcessTracker(), isolated_env, None)
    assert stopped == stops
    assert answer.message == ("Not signed in. Run agy and sign in." if signed_out else "timed out")


def test_agy_line_cut_by_the_output_limit_is_a_failure(isolated_env, monkeypatch):
    def fake(self, argv, *, receive, **kwargs):
        receive(True, b"not signed in")
        return CommandResult(None, oversized=True)

    monkeypatch.setattr(agents.ProcessTracker, "run", fake)
    path = str(_write_exe(Path(isolated_env["PATH"]) / "agy", ""))
    answer = read_agent(Agent("agy", "agy"), path, ProcessTracker(), isolated_env, None)
    assert answer == Answer("failed", "reported an error")
