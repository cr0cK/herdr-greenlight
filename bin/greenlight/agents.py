"""Find and run the quota commands in workers."""

from __future__ import annotations

import codecs
import json
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Mapping
from contextlib import ExitStack, suppress
from pathlib import Path
from zoneinfo import ZoneInfo

from greenlight.config import BUILTINS, Agent, Config
from greenlight.process import ProcessTracker
from greenlight.quotas import (
    REPORTED,
    Answer,
    agy_auth,
    claude_windows,
    codex_reply,
    decode,
    exit_failure,
    first_line,
    parse_agy,
    parse_claude,
    signed_out,
)

ARGS = {
    "claude": (
        "-p",
        "/usage",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--settings",
        '{"disableAllHooks":true}',
    ),
    "codex": ("app-server",),
    "agy": ("-p", "/usage", "--output-format", "json"),
}


def _find(command: str, env: Mapping[str, str]) -> str | None:
    home = env.get("HOME", "")
    if command.startswith("~/"):
        if not home:
            return None
        command = home + command[1:]
    search = os.pathsep.join(filter(None, (env.get("PATH"), home + "/.local/bin" if home else "")))
    path = shutil.which(command, path=search)
    return os.path.abspath(path) if path and os.path.isfile(path) else None


def discover(config: Config, env: Mapping[str, str]) -> dict[Agent, str | None]:
    builtins = {kind: _find(kind, env) for kind in BUILTINS}
    found = {Agent(k, k): p for k, p in builtins.items() if p and k not in config.hide_agents}
    for agent in config.agents:
        path = _find(agent.command, env)
        builtin = builtins[agent.type]
        if path and builtin:
            try:
                if os.path.samefile(path, builtin):
                    continue
            except OSError:
                pass
        found[agent] = path
    return found


def _guard(stack: ExitStack, state: Path | None) -> str:
    # Private per-run directories avoid trusting a pre-existing launcher or
    # racing another screen rewriting it. Never fall through to a real opener.
    for base in (state, None):
        try:
            if base is not None:
                base.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory = stack.enter_context(tempfile.TemporaryDirectory(dir=base, prefix="greenlight-"))
            directory = os.path.abspath(directory)
            if os.pathsep in directory:
                raise OSError("invalid launcher directory")
            for name in ("open", "xdg-open"):
                path = Path(directory) / name
                path.write_bytes(b"#!/bin/sh\nexit 0\n")
                path.chmod(0o700)
                if not os.access(path, os.X_OK):
                    raise OSError("launcher is not executable")
            return directory
        except OSError:
            if base is None:
                raise
    raise AssertionError


def _requests() -> bytes:
    from greenlight.manifest import read_manifest_version

    info = {"name": "herdr-greenlight", "version": read_manifest_version()}
    lines = [
        {"id": 1, "method": "initialize", "params": {"clientInfo": info}},
        {"method": "initialized"},
        {"id": 2, "method": "account/rateLimits/read"},
    ]
    return b"".join((json.dumps({"jsonrpc": "2.0", **line}) + "\n").encode() for line in lines)


def _zones(data: dict | None) -> dict[str, ZoneInfo]:
    result = (data or {}).get("result")
    zones = {}
    if isinstance(result, str):
        for _, _, reset in claude_windows(result).values():
            match = re.search(r"\(([^()]{1,128})\)$", reset)
            if match:
                with suppress(KeyError, ValueError, OSError):
                    zones[match[1]] = ZoneInfo(match[1])
    return zones


def read_agent(
    agent: Agent,
    path: str | None,
    tracker: ProcessTracker,
    env: Mapping[str, str],
    state: Path | None,
    *,
    timeout: float | None = None,
    cancel: threading.Event | None = None,
) -> Answer:
    kind, command = agent.type, agent.command
    if not path or agent.added:
        path = _find(command, env)
    if not path:
        return Answer("unavailable", f"{command} was not found.")
    reply = None
    pending = bytearray()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    errors = ""

    def receive(stderr: bool, chunk: bytes) -> bool:
        nonlocal errors, reply
        if kind == "codex" and not stderr:
            pending.extend(chunk)
            if b"\n" not in chunk:
                return False
            *lines, pending_tail = pending.split(b"\n")
            pending[:] = pending_tail
            for line in lines:
                reply = codex_reply(line.decode("utf-8", "replace"), command)
                if reply:
                    return True
        if kind == "agy":
            if stderr:
                *lines, tail = (errors + decoder.decode(chunk)).split("\n")
                # The last word of an unfinished line can still grow into another one.
                if any(agy_auth(line) for line in (*lines, re.sub(r"\b\w+$", "", tail))):
                    reply = signed_out(command)
                # Enough for a phrase split between reads. A word cut there still counts as its end, not as a whole.
                if len(tail) > 128:
                    tail = ("_" if re.match(r"\w", tail[-129]) else " ") + tail[-128:]
                errors = tail
            else:
                pending.extend(chunk)
                if chunk.rstrip().endswith(b"}"):
                    data = decode(pending.decode("utf-8", "replace"))
                    if data and parse_agy(data, 0, command) == signed_out(command):
                        reply = signed_out(command)
        return reply is not None

    try:
        with ExitStack() as stack:
            home = env.get("HOME")
            search = [os.path.dirname(path)]
            if home:
                search.append(home + "/.local/bin")
            if env.get("PATH"):
                search.append(env["PATH"])
            if kind == "agy":
                search.insert(0, _guard(stack, state))
            run = tracker.run(
                [path, *ARGS[kind]],
                cwd=home or "/",
                env={**env, "PATH": os.pathsep.join(search)},
                timeout=timeout if timeout is not None else (15 if kind == "codex" else 30),
                request=_requests() if kind == "codex" else None,
                receive=receive,
                cancel=cancel,
            )
    except (OSError, ValueError) as exc:
        return Answer("failed", f"could not start: {first_line(str(exc))}")
    if not reply and not run.oversized and agy_auth(errors + decoder.decode(b"", final=True)):
        reply = signed_out(command)
    if reply:
        return reply
    if run.timed_out:
        return Answer("failed", "timed out")
    if run.oversized:
        return Answer("failed", REPORTED)
    if run.os_error or run.not_found:
        return Answer("failed", f"could not start: {first_line(run.os_error) or 'file not found'}")
    if kind == "codex":
        return codex_reply(pending.decode("utf-8", "replace"), command) or exit_failure(run.exit_code)
    data = decode(run.stdout)
    if kind == "agy":
        return parse_agy(data, run.exit_code or 0, command)
    return parse_claude(data, run.exit_code or 0, time.time(), _zones(data), command)
