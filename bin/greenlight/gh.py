"""Thin `gh` CLI wrapper for GraphQL pull request fetches and active account checks."""

from __future__ import annotations

import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from greenlight.process import ProcessTracker
from greenlight.prs import (
    PrSnapshot,
    build_pr_graphql_args,
    describe_gh_failure,
    parse_graphql_response,
)

GH_TIMEOUT_S = 30.0
GH_CONFIG_TIMEOUT_S = 3.0


@dataclass(frozen=True)
class FetchResult:
    """Outcome of a single pull request refresh through `gh`."""

    snapshot: PrSnapshot | None = None
    error: str | None = None
    cancelled: bool = False


def active_gh_user(
    tracker: ProcessTracker,
    *,
    env: Mapping[str, str] | None = None,
    timeout: float = GH_CONFIG_TIMEOUT_S,
) -> str | None:
    """Return active github.com login from local `gh` config, or None when env token overrides or unavailable."""
    mapping = os.environ if env is None else env
    # MON §8: when GH_TOKEN or GITHUB_TOKEN is set, gh uses that account instead of hosts.yml.
    if mapping.get("GH_TOKEN") or mapping.get("GITHUB_TOKEN"):
        return None
    res = tracker.run(
        ["gh", "config", "get", "user", "--host", "github.com"],
        timeout=timeout,
        env=mapping,
    )
    if res.cancelled or res.timed_out or res.not_found or res.exit_code != 0:
        return None
    login = res.stdout.strip().splitlines()[0].strip() if res.stdout.strip() else ""
    return login or None


def fetch_pull_requests(
    tracker: ProcessTracker,
    *,
    author: str,
    exclude: Sequence[str],
    env: Mapping[str, str] | None = None,
    timeout: float = GH_TIMEOUT_S,
    now: float | None = None,
) -> FetchResult:
    """Fetch open pull requests in one `gh api graphql` call (MON §5, §10)."""
    argv = build_pr_graphql_args(author, exclude)
    res = tracker.run(argv, timeout=timeout, env=env)
    if res.cancelled:
        return FetchResult(cancelled=True)

    fetched_at = time.time() if now is None else now
    # MON §5: an answer that holds the list is read even when gh exits with an error.
    if not res.not_found and not res.timed_out and res.os_error is None:
        snapshot = parse_graphql_response(
            res.stdout,
            author=author,
            exclude=exclude,
            fetched_at=fetched_at,
        )
        if snapshot is not None:
            return FetchResult(snapshot=snapshot)

    error = describe_gh_failure(
        exit_code=res.exit_code,
        stderr=res.stderr,
        stdout=res.stdout,
        timed_out=res.timed_out,
        not_found=res.not_found,
        os_error=res.os_error,
    )
    return FetchResult(error=error)
