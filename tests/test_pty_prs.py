"""Pseudo-terminal interaction tests for MON-P2 (keys, pointer, layouts, selection, browser)."""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path

from conftest import GL_SCRIPT
from greenlight.browser import browser_command
from greenlight.store import save_pr_snapshot
from screen_dump import sample_snapshot


def _write_exe(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_pr_node(owner: str, repo: str, number: int, title: str, updated_at: str, body: str = "") -> dict:
    return {
        "__typename": "PullRequest",
        "number": number,
        "title": title,
        "url": f"https://github.com/{owner}/{repo}/pull/{number}",
        "isDraft": False,
        "updatedAt": updated_at,
        "body": body or f"Description for #{number}.",
        "headRefName": f"feat/pr-{number}",
        "baseRefName": "main",
        "additions": 10,
        "deletions": 2,
        "author": {"login": "avery"},
        "repository": {"name": repo, "nameWithOwner": f"{owner}/{repo}", "owner": {"login": owner}},
        "labels": {"totalCount": 1, "nodes": [{"name": "ui", "color": "50389b"}]},
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "statusCheckRollup": {
                            "contexts": {
                                "totalCount": 1,
                                "nodes": [
                                    {
                                        "__typename": "CheckRun",
                                        "name": "old-commit-check",
                                        "status": "COMPLETED",
                                        "conclusion": "FAILURE",
                                        "startedAt": updated_at,
                                    }
                                ],
                            }
                        }
                    }
                },
                {
                    "commit": {
                        "statusCheckRollup": {
                            "contexts": {
                                "totalCount": 1,
                                "nodes": [
                                    {
                                        "__typename": "CheckRun",
                                        "name": "pytest",
                                        "status": "COMPLETED",
                                        "conclusion": "SUCCESS",
                                        "startedAt": updated_at,
                                    }
                                ],
                            }
                        }
                    }
                },
            ]
        },
    }


def _install_gh_sequence(bin_dir: Path, state_file: Path, responses: list[dict], *, user: str = "avery") -> None:
    counter = state_file.parent / "gh-call-count.txt"
    responses_file = state_file.parent / "gh-responses.json"
    responses_file.write_text(json.dumps(responses), encoding="utf-8")
    counter.write_text("0", encoding="utf-8")
    _write_exe(
        bin_dir / "gh",
        f"""
import json, re, sys
from pathlib import Path
if sys.argv[1:3] == ["config", "get"]:
    print({user!r})
    sys.exit(0)
query = ""
for arg in sys.argv[1:]:
    if arg.startswith("query="):
        query = arg[len("query="):]
        break
m = re.search(r"commits\\s*\\(\\s*(first|last)\\s*:\\s*(\\d+)\\s*\\)", query)
if not m:
    print("missing commits selector in query", file=sys.stderr)
    sys.exit(1)
direction, count = m.group(1), int(m.group(2))
counter = Path({str(counter)!r})
idx = int(counter.read_text(encoding="utf-8").strip())
data = json.loads(Path({str(responses_file)!r}).read_text(encoding="utf-8"))
payload = data[min(idx, len(data) - 1)]
for node in payload.get("data", {{}}).get("search", {{}}).get("nodes", []):
    if isinstance(node, dict) and isinstance(node.get("commits"), dict):
        cnodes = node["commits"].get("nodes", [])
        if direction == "last":
            node["commits"]["nodes"] = cnodes[-count:]
        else:
            node["commits"]["nodes"] = cnodes[:count]
counter.write_text(str(idx + 1), encoding="utf-8")
print(json.dumps(payload))
""",
    )


def test_pty_open_detail_and_back_keys_and_pointer(spawn_pty, tmp_path: Path):
    bin_dir = tmp_path / "bin"
    payload = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 2,
                "nodes": [
                    _make_pr_node("avery", "reed", 101, "Alpha change", "2026-12-24T11:58:00Z", "Alpha body text."),
                    _make_pr_node("avery", "reed", 102, "Beta change", "2026-12-24T11:50:00Z", "Beta body text."),
                ],
            },
        }
    }
    _install_gh_sequence(bin_dir, tmp_path / "s", [payload])

    pty = spawn_pty([sys.executable, str(GL_SCRIPT), "monitor"], cols=48, rows=30, extra_env={"PATH": str(bin_dir)})
    # Wait for full frame including head-commit green check (CI 1/1, not old commit's CI 0/1).
    out = pty.wait_for(
        lambda b: b"#101" in b and b"#102" in b and b"Beta" in b and b"Refresh" in b and b"just now" in b
    )
    assert b"CI 1/1" in out
    assert b"CI 0/1" not in out

    # Move selection down to #102 and open detail with Enter.
    pty.clear_buffer()
    pty.send(b"\x1b[B")
    pty.wait_for(lambda b: "▌".encode() in b)

    pty.clear_buffer()
    pty.send(b"\r")
    pty.wait_for(lambda b: b"Back" in b and b"reed #102" in b and b"Beta" in b and b"body" in b)

    # Return to home via Left arrow.
    pty.clear_buffer()
    pty.send(b"\x1b[D")
    pty.wait_for(lambda b: b"Greenlight" in b and b"#101" in b and b"#102" in b)

    # Open #101 via pointer tap (press + release on 1-based row 8, col 10).
    pty.clear_buffer()
    pty.send(b"\x1b[<0;10;8M\x1b[<0;10;8m")
    pty.wait_for(lambda b: b"Back" in b and b"reed #101" in b and b"Alpha" in b and b"body" in b)

    # Return via pointer tap on Back button (1-based col 4, row 2).
    pty.clear_buffer()
    pty.send(b"\x1b[<0;4;2M\x1b[<0;4;2m")
    pty.wait_for(lambda b: b"Greenlight" in b and b"#102" in b)

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_both_layouts_and_resize_between_them(spawn_pty, tmp_path: Path):
    bin_dir = tmp_path / "bin"
    payload = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 2,
                "nodes": [
                    _make_pr_node("avery", "reed", 201, "First wide PR", "2026-12-24T11:58:00Z", "Wide body 201."),
                    _make_pr_node("avery", "reed", 202, "Second wide PR", "2026-12-24T11:50:00Z", "Wide body 202."),
                ],
            },
        }
    }
    _install_gh_sequence(bin_dir, tmp_path / "s", [payload])

    pty = spawn_pty([sys.executable, str(GL_SCRIPT), "monitor"], cols=120, rows=24, extra_env={"PATH": str(bin_dir)})
    # Wait for full wide frame (left list, divider, and right detail body).
    pty.wait_for(lambda b: b"#201" in b and b"201." in b and "│".encode() in b)

    # Tap on right detail column (1-based col 80, row 8) to focus detail -> divider turns `┃`.
    pty.clear_buffer()
    pty.send(b"\x1b[<0;80;8M\x1b[<0;80;8m")
    pty.wait_for(lambda b: b.count("┃".encode()) == 20)

    # Resize wide -> narrow while detail has focus -> shows narrow detail page for #201!
    pty.clear_buffer()
    pty.resize(48, 24)
    narrow_detail = pty.wait_for(lambda b: b"Back" in b and b"reed #201" in b and b"201." in b)
    assert "┃".encode() not in narrow_detail

    # Resize narrow (detail open) -> wide -> detail keeps focus (`┃`).
    pty.clear_buffer()
    pty.resize(120, 24)
    pty.wait_for(lambda b: b.count("┃".encode()) == 20 and b"201." in b and b.endswith(b"\x1b[0m"))

    # Press Esc in wide detail -> focus returns to list (`│`), plugin stays open.
    pty.clear_buffer()
    pty.send(b"\x1b")
    pty.wait_for(lambda b: "▌".encode() in b and b.count("│".encode()) >= 20 and b.endswith(b"\x1b[0m"))
    assert pty.proc.poll() is None

    # Resize wide (list focused) -> narrow -> shows narrow home page (not detail).
    pty.clear_buffer()
    pty.resize(48, 24)
    narrow_home = pty.wait_for(
        lambda b: b"Greenlight" in b and b"#201" in b and b"#202" in b and b.endswith(b"\x1b[0m")
    )
    assert b"Wide body 201." not in narrow_home

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_selection_moves_and_leaves_with_detail_open_and_closed(spawn_pty, tmp_path: Path):
    bin_dir = tmp_path / "bin"
    pr_a = _make_pr_node("avery", "reed", 301, "Item Alpha", "2026-12-24T11:58:00Z", "Body Alpha.")
    pr_b = _make_pr_node("avery", "reed", 302, "Item Beta", "2026-12-24T11:55:00Z", "Body Beta.")
    pr_c = _make_pr_node("avery", "reed", 303, "Item Gamma", "2026-12-24T11:50:00Z", "Body Gamma.")
    # Refresh 1: [A, B, C]
    r1 = {"data": {"viewer": {"login": "avery"}, "search": {"issueCount": 3, "nodes": [pr_a, pr_b, pr_c]}}}
    # Refresh 2: C becomes newest -> [C, A, B]; selection on B follows B to index 2!
    pr_c_new = _make_pr_node("avery", "reed", 303, "Item Gamma", "2026-12-24T11:59:00Z", "Body Gamma.")
    r2 = {"data": {"viewer": {"login": "avery"}, "search": {"issueCount": 3, "nodes": [pr_c_new, pr_a, pr_b]}}}
    # Refresh 3: B leaves the list -> [C, A]; when detail has focus, B stays shown under gone warning!
    r3 = {"data": {"viewer": {"login": "avery"}, "search": {"issueCount": 2, "nodes": [pr_c_new, pr_a]}}}
    # Refresh 4: A also leaves the list -> [C]; with list focused on A, replacement C shows immediately!
    r4 = {"data": {"viewer": {"login": "avery"}, "search": {"issueCount": 1, "nodes": [pr_c_new]}}}
    _install_gh_sequence(bin_dir, tmp_path / "s", [r1, r2, r3, r4])

    pty = spawn_pty([sys.executable, str(GL_SCRIPT), "monitor"], cols=120, rows=24, extra_env={"PATH": str(bin_dir)})
    pty.wait_for(lambda b: b"#303" in b and b"Alpha." in b)

    # Select B (#302) with Down arrow.
    pty.clear_buffer()
    pty.send(b"\x1b[B")
    pty.wait_for(lambda b: b"302" in b and b"Beta." in b)

    # Refresh 2 reorders C to top: selection follows B to rows 12-13, while right pane keeps Body Beta!
    pty.clear_buffer()
    pty.send(b"r")
    pty.wait_for(lambda b: b"Gamm" in b and b"Beta" in b and b"\x1b[13;1H\x1b[0;36m" + "▌".encode() in b)
    # Focus detail on B, then trigger Refresh 3 where B leaves the list.
    pty.clear_buffer()
    pty.send(b"\r")
    pty.wait_for(lambda b: b.count("┃".encode()) == 20)

    pty.clear_buffer()
    pty.send(b"r")
    pty.wait_for(lambda b: b"longer" in b and b"filtered" in b)
    # Still showing B's detail while focused on detail; press Esc to return to list -> switches to replacement A!
    pty.clear_buffer()
    pty.send(b"\x1b")
    pty.wait_for(lambda b: b"301" in b and b"Alpha." in b)

    # Now list is focused on A (detail closed/unfocused). Refresh 4 removes A -> switches at once to C!
    pty.clear_buffer()
    pty.send(b"r")
    pty.wait_for(lambda b: b"https://github.com/avery/reed/pull/303" in b and b"Gamm" in b and b.endswith(b"\x1b[0m"))

    pty.send(b"q")
    assert pty.wait_exit() == 0
    assert pty.termios_attrs() == pty.initial_termios


def test_pty_open_browser_present_missing_failing_and_no_display(spawn_pty, tmp_path: Path):
    copied = b"\x1b]52;c;" + base64.b64encode(b"https://github.com/avery/reed/pull/401") + b"\x07"
    said = b"No browser opened on this host. The link was sent to your clipboard."
    payload = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 1,
                "nodes": [_make_pr_node("avery", "reed", 401, "Browser test PR", "2026-12-24T11:58:00Z")],
            },
        }
    }

    # 1. With working browser stub and DISPLAY: `o` and clicking Open on GitHub both launch the URL.
    bin_ok = tmp_path / "bin-ok"
    opened_log = tmp_path / "opened.log"
    _install_gh_sequence(bin_ok, tmp_path / "s1", [payload])
    _write_exe(
        bin_ok / browser_command(),
        f"import sys\nopen({str(opened_log)!r}, 'a').write(sys.argv[1] + '\\n')\nsys.exit(0)\n",
    )
    pty1 = spawn_pty(
        [sys.executable, str(GL_SCRIPT), "monitor"],
        cols=120,
        rows=24,
        extra_env={"PATH": str(bin_ok), "DISPLAY": ":0"},
    )
    pty1.wait_for(lambda b: b"Browser test PR" in b and b"Open on GitHub" in b)
    pty1.send(b"o")
    # The empty quota section occupies two rows above the detail.
    pty1.send(b"\x1b[<0;70;18M\x1b[<0;70;18m")
    # Wait for both launches to be logged without fixed sleep.
    pty1.wait_for(lambda _b: opened_log.is_file() and len(opened_log.read_text(encoding="utf-8").splitlines()) >= 2)
    assert opened_log.read_text(encoding="utf-8").splitlines() == [
        "https://github.com/avery/reed/pull/401",
        "https://github.com/avery/reed/pull/401",
    ]
    # Long enough for the loop to take both answers.
    time.sleep(0.3)
    pty1.send(b"q")
    assert pty1.wait_exit() == 0
    assert copied not in bytes(pty1.buf)

    # 2. Without browser binary (DISPLAY set, no launcher): `o` shows footer message.
    bin_no_browser = tmp_path / "bin-no-browser"
    _install_gh_sequence(bin_no_browser, tmp_path / "s2", [payload])
    pty2 = spawn_pty(
        [sys.executable, str(GL_SCRIPT), "monitor"],
        cols=120,
        rows=24,
        extra_env={"PATH": str(bin_no_browser), "DISPLAY": ":0"},
    )
    pty2.wait_for(lambda b: b"Browser test PR" in b and b"Open on GitHub" in b)
    pty2.clear_buffer()
    pty2.send(b"o")
    pty2.wait_for(lambda b: said in b and copied in b)
    pty2.send(b"q")
    assert pty2.wait_exit() == 0

    # 3. With browser binary present but NO display on Linux (macOS always has one): click shows footer message.
    if sys.platform != "darwin":
        pty3 = spawn_pty(
            [sys.executable, str(GL_SCRIPT), "monitor"],
            cols=120,
            rows=24,
            extra_env={"PATH": str(bin_ok), "DISPLAY": "", "WAYLAND_DISPLAY": ""},
        )
        pty3.wait_for(lambda b: b"Browser test PR" in b and b"Open on GitHub" in b)
        pty3.clear_buffer()
        pty3.send(b"\x1b[<0;70;18M\x1b[<0;70;18m")
        pty3.wait_for(lambda b: said in b and copied in b)
        pty3.send(b"q")
        assert pty3.wait_exit() == 0

    # 4. With a browser that fails: the same, once it has failed.
    bin_fails = tmp_path / "bin-fails"
    _install_gh_sequence(bin_fails, tmp_path / "s4", [payload])
    _write_exe(bin_fails / browser_command(), "import sys\nsys.exit(3)\n")
    pty4 = spawn_pty(
        [sys.executable, str(GL_SCRIPT), "monitor"],
        cols=120,
        rows=24,
        extra_env={"PATH": str(bin_fails), "DISPLAY": ":0"},
    )
    pty4.wait_for(lambda b: b"Browser test PR" in b and b"Open on GitHub" in b)
    pty4.clear_buffer()
    pty4.send(b"o")
    pty4.wait_for(lambda b: said in b and copied in b)
    pty4.send(b"q")
    assert pty4.wait_exit() == 0


def test_pty_kept_list_never_waits_for_github_and_slow_gh_config_never_blocks_first_frame(spawn_pty, tmp_path: Path):
    # normal `gh config get user` renders the kept list while GraphQL is still running;
    # a stalled `gh config get user` renders `Loading…` immediately and lets `q` exit without waiting.
    state_dir = tmp_path / "state"
    assert save_pr_snapshot(state_dir, sample_snapshot()) is True

    # 1. Normal `gh config get user`, slow GraphQL -> the kept list appears first.
    bin_fast_user = tmp_path / "bin-fast-user"
    _write_exe(
        bin_fast_user / "gh",
        """
import sys, time
if sys.argv[1:3] == ["config", "get"]:
    print("avery")
    sys.exit(0)
time.sleep(10)
""",
    )
    t0 = time.monotonic()
    pty1 = spawn_pty(
        [sys.executable, str(GL_SCRIPT), "monitor"],
        cols=48,
        rows=24,
        extra_env={"PATH": str(bin_fast_user), "HERDR_PLUGIN_STATE_DIR": str(state_dir)},
    )
    pty1.wait_for(lambda b: b"#284" in b and b"Refreshing" in b)
    elapsed_fast = time.monotonic() - t0
    assert elapsed_fast < 2.0, f"kept list waited {elapsed_fast:.3f}s for GitHub's answer"
    pty1.send(b"q")
    assert pty1.wait_exit() == 0

    # 2. Slow `gh config get user` (5s) -> `Loading…` appears immediately without waiting 3s!
    bin_slow_user = tmp_path / "bin-slow-user"
    _write_exe(
        bin_slow_user / "gh",
        "import time\ntime.sleep(5)\n",
    )
    t1 = time.monotonic()
    pty2 = spawn_pty(
        [sys.executable, str(GL_SCRIPT), "monitor"],
        cols=48,
        rows=24,
        extra_env={"PATH": str(bin_slow_user), "HERDR_PLUGIN_STATE_DIR": str(state_dir)},
    )
    pty2.wait_for(lambda b: b"Loading" in b and b"Refreshing" in b)
    elapsed_loading = time.monotonic() - t1
    assert elapsed_loading < 2.0, f"first frame blocked for {elapsed_loading:.3f}s"
    pty2.send(b"q")
    assert pty2.wait_exit() == 0
