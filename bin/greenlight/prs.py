"""Pure pull request model, GraphQL query/parsing, §5 check statuses, grouping, and ages."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

CheckStatus = Literal["failed", "pending", "cancelled", "passed", "skipped", "unavailable", "none"]

PR_LIMIT = 30
MAX_FETCHED_CHECKS = 100
MAX_SHOWN_CHECK_NAMES = 5
MAX_SHOWN_LABELS = 6

_FAILED_CONCLUSIONS = frozenset({"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"})
_SKIPPED_CONCLUSIONS = frozenset({"SKIPPED", "NEUTRAL"})
_CANCELLED_CONCLUSIONS = frozenset({"CANCELLED", "STALE"})
_FAILED_STATUS_STATES = frozenset({"FAILURE", "ERROR"})

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_AUTH_ERROR_RE = re.compile(r"gh auth login|HTTP 401|bad credentials", re.IGNORECASE)
_RATE_LIMIT_RE = re.compile(r"rate limit", re.IGNORECASE)
_NETWORK_ERROR_RE = re.compile(
    r"could not resolve|no such host|dial tcp|connection refused|network is unreachable|"
    r"timeout|timed out|TLS|i/o timeout|connection reset|temporary failure in name resolution|"
    r"no route to host|unexpected EOF|context deadline exceeded",
    re.IGNORECASE,
)

# One GraphQL request returns viewer login, matching open PRs, labels, bodies, and head commit checks.
PR_LIST_QUERY = """
query($q: String!) {
  viewer {
    login
  }
  search(query: $q, type: ISSUE, first: 30) {
    issueCount
    nodes {
      __typename
      ... on PullRequest {
        number
        title
        url
        isDraft
        updatedAt
        body
        headRefName
        baseRefName
        additions
        deletions
        author {
          login
        }
        repository {
          name
          nameWithOwner
          owner {
            login
          }
        }
        labels(first: 6) {
          totalCount
          nodes {
            name
            color
          }
        }
        commits(last: 1) {
          nodes {
            commit {
              statusCheckRollup {
                contexts(first: 100) {
                  totalCount
                  checkRunCount
                  checkRunCountsByState {
                    state
                    count
                  }
                  statusContextCount
                  statusContextCountsByState {
                    state
                    count
                  }
                  nodes {
                    __typename
                    ... on CheckRun {
                      name
                      status
                      conclusion
                      startedAt
                      checkSuite {
                        workflowRun {
                          event
                          workflow {
                            id
                          }
                        }
                      }
                    }
                    ... on StatusContext {
                      context
                      state
                      createdAt
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
""".strip()


@dataclass(frozen=True)
class PullRequestLabel:
    name: str
    swatch_hex: str | None = None


@dataclass(frozen=True)
class CheckSummary:
    status: CheckStatus
    total: int = 0
    passed: int = 0
    failed: int = 0
    pending: int = 0
    cancelled: int = 0
    skipped: int = 0
    failed_names: tuple[str, ...] = ()
    pending_names: tuple[str, ...] = ()

    @property
    def ci_count_text(self) -> str:
        if self.status == "unavailable":
            return "?"
        if self.status == "none":
            return ""
        return f"{self.passed}/{self.total}"

    @property
    def failed_more(self) -> int:
        return max(0, self.failed - len(self.failed_names))

    @property
    def pending_more(self) -> int:
        return max(0, self.pending - len(self.pending_names))


@dataclass(frozen=True)
class PullRequest:
    owner: str
    repo: str
    number: int
    title: str
    url: str
    is_draft: bool
    updated_at: str
    author: str
    head_ref: str
    base_ref: str
    additions: int
    deletions: int
    labels: tuple[PullRequestLabel, ...]
    total_labels: int
    checks: CheckSummary
    body: str

    @property
    def id(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"

    @property
    def repo_with_number(self) -> str:
        return f"{self.repo} #{self.number}"


@dataclass(frozen=True)
class PrGroup:
    owner: str
    prs: tuple[PullRequest, ...]


@dataclass(frozen=True)
class PrSnapshot:
    viewer_login: str
    author: str
    exclude: tuple[str, ...]
    fetched_at: float
    total_count: int
    prs: tuple[PullRequest, ...]


# Epoch 0 (1970-01-01T00:00:00Z) through 9999-12-30T00:00:00Z avoids year 0 / year 10000
# overflow across every timezone offset when converting to local time.
_MIN_TIMESTAMP = 0.0
_MAX_TIMESTAMP = 253_402_214_400.0


def _is_valid_utf8_str(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _clean_utf8_str(value: Any) -> str:
    text = str(value or "")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return text.encode("utf-8", errors="replace").decode("utf-8")
    return text


def _is_supported_timestamp(ts: Any) -> bool:
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
        return False
    if ts < _MIN_TIMESTAMP or ts > _MAX_TIMESTAMP:
        return False
    try:
        datetime.fromtimestamp(ts).astimezone()
    except (ValueError, OverflowError, OSError):
        return False
    return True


def parse_iso_timestamp(value: str | None) -> float | None:
    """Parse an ISO-8601 timestamp (including trailing Z on Python 3.10) to epoch seconds."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # Python 3.10 fromisoformat only accepts 0, 3, or 6 fractional digits.
    match = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})\.(\d+)([+-]\d{2}:\d{2})?$", text)
    if match:
        base, frac, tz = match.groups()
        frac6 = (frac + "000000")[:6]
        text = f"{base}.{frac6}{tz or ''}"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ts = dt.timestamp()
    if not _is_supported_timestamp(ts):
        return None
    return ts


def format_activity_age(updated_at: str | None, now: float) -> str:
    """Format a PR's last-update age: `now`, `<n> min`, `<n> h`, `<n> d`, or local date."""
    ts = parse_iso_timestamp(updated_at)
    if ts is None:
        return ""
    elapsed = max(0.0, now - ts)
    if elapsed < 60:
        return "now"
    if elapsed < 3600:
        return f"{int(elapsed // 60)} min"
    if elapsed < 86400:
        return f"{int(elapsed // 3600)} h"
    if elapsed < 30 * 86400:
        return f"{int(elapsed // 86400)} d"
    try:
        dt = datetime.fromtimestamp(ts).astimezone()
        now_dt = datetime.fromtimestamp(now).astimezone()
    except (ValueError, OverflowError, OSError):
        return ""
    day = f"{_MONTHS[dt.month - 1]} {dt.day}"
    return day if dt.year == now_dt.year else f"{day}, {dt.year}"


def format_header_age(fetched_at: float | None, now: float, *, wide: bool) -> str:
    """Format the header's age text (`updated 2 min ago` wide, `2 min ago` narrow)."""
    if fetched_at is None:
        return ""
    elapsed = max(0.0, now - fetched_at)
    if elapsed < 60:
        core = "just now"
    elif elapsed < 3600:
        core = f"{int(elapsed // 60)} min ago"
    elif elapsed < 86400:
        core = f"{int(elapsed // 3600)} h ago"
    else:
        core = f"{int(elapsed // 86400)} d ago"
    return f"updated {core}" if wide else core


def build_search_query(author: str, exclude: Sequence[str]) -> str:
    """Build the GitHub search query string passed as a GraphQL variable."""
    terms = ["is:pr", "is:open", "archived:false", f"author:{author}", "sort:updated-desc"]
    for entry in exclude:
        if "/" in entry:
            terms.append(f"-repo:{entry}")
        else:
            terms.append(f"-user:{entry}")
    return " ".join(terms)


def build_pr_graphql_args(author: str, exclude: Sequence[str], query: str = PR_LIST_QUERY) -> list[str]:
    """Return `gh` CLI argv; values travel as GraphQL variables, never in the query text."""
    return [
        "gh",
        "api",
        "graphql",
        "--hostname",
        "github.com",
        "-f",
        f"query={query}",
        "-f",
        f"q={build_search_query(author, exclude)}",
    ]


def _classify_check_run(status: Any, conclusion: Any) -> str:
    if status != "COMPLETED":
        return "pending"
    if conclusion in _FAILED_CONCLUSIONS:
        return "failed"
    if conclusion == "SUCCESS":
        return "passed"
    if conclusion in _SKIPPED_CONCLUSIONS:
        return "skipped"
    if conclusion in _CANCELLED_CONCLUSIONS:
        return "cancelled"
    return "pending"


def _classify_status_context(state: Any) -> str:
    if state in _FAILED_STATUS_STATES:
        return "failed"
    if state == "SUCCESS":
        return "passed"
    return "pending"


def _classify_check_run_state_count(state: Any) -> str:
    if state in _FAILED_CONCLUSIONS:
        return "failed"
    if state == "SUCCESS":
        return "passed"
    if state in _SKIPPED_CONCLUSIONS:
        return "skipped"
    if state in _CANCELLED_CONCLUSIONS:
        return "cancelled"
    return "pending"


def _status_from_counts(
    *, total: int, passed: int, failed: int, pending: int, cancelled: int, skipped: int
) -> CheckStatus:
    if total == 0:
        return "none"
    if failed > 0:
        return "failed"
    if pending > 0:
        return "pending"
    if cancelled > 0:
        return "cancelled"
    if passed > 0:
        return "passed"
    if skipped > 0:
        return "skipped"
    return "pending"


def _dedupe_contexts(nodes: Sequence[Any]) -> list[tuple[str, str]]:
    """Deduplicate CheckRuns and StatusContexts per MON §5, returning `(bucket, name)` pairs."""
    check_runs: dict[tuple[str, str | None, str | None], tuple[float | None, int, str, str]] = {}
    status_contexts: dict[str, tuple[float, int, str, str]] = {}
    order_keys: list[tuple[str, Any]] = []

    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        typename = node.get("__typename")
        if typename == "StatusContext":
            ctx_name = str(node.get("context") or "")
            created_ts = parse_iso_timestamp(node.get("createdAt"))
            rank_ts = created_ts if created_ts is not None else float("-inf")
            bucket = _classify_status_context(node.get("state"))
            prev = status_contexts.get(ctx_name)
            if prev is None:
                order_keys.append(("status", ctx_name))
                status_contexts[ctx_name] = (rank_ts, idx, bucket, ctx_name or "Unnamed check")
            elif rank_ts >= prev[0]:
                status_contexts[ctx_name] = (rank_ts, idx, bucket, ctx_name or "Unnamed check")
        elif typename == "CheckRun":
            name = str(node.get("name") or "")
            check_suite = node.get("checkSuite") if isinstance(node.get("checkSuite"), dict) else None
            wf_run = (
                check_suite.get("workflowRun")
                if check_suite and isinstance(check_suite.get("workflowRun"), dict)
                else None
            )
            wf = wf_run.get("workflow") if wf_run and isinstance(wf_run.get("workflow"), dict) else None
            workflow_id = str(wf["id"]) if wf and wf.get("id") is not None else None
            event = str(wf_run["event"]) if wf_run and wf_run.get("event") is not None else None
            key = (name, workflow_id, event)
            raw_started = node.get("startedAt")
            started_ts = parse_iso_timestamp(raw_started) if raw_started else None
            bucket = _classify_check_run(node.get("status"), node.get("conclusion"))
            display_name = name or "Unnamed check"
            prev = check_runs.get(key)
            if prev is None:
                order_keys.append(("check", key))
                check_runs[key] = (started_ts, idx, bucket, display_name)
            else:
                prev_started = prev[0]
                # MON §5: not started yet is latest; between two not started, last listed wins.
                if started_ts is None or (prev_started is not None and started_ts >= prev_started):
                    check_runs[key] = (started_ts, idx, bucket, display_name)

    resolved: list[tuple[str, str]] = []
    for kind, key in order_keys:
        if kind == "status":
            _, _, bucket, display_name = status_contexts[key]
        else:
            _, _, bucket, display_name = check_runs[key]
        resolved.append((bucket, display_name))
    return resolved


def _is_nonneg_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _accumulate_state_counts(
    raw_entries: Any,
    classifier: Any,
) -> tuple[dict[str, int], bool]:
    """Sum GraphQL `*CountsByState` entries; returns `(counts, valid)`."""
    counts = {"passed": 0, "failed": 0, "pending": 0, "cancelled": 0, "skipped": 0}
    if raw_entries is None:
        return counts, True
    if not isinstance(raw_entries, list):
        return counts, False
    for entry in raw_entries:
        if not isinstance(entry, dict):
            return counts, False
        cnt = entry.get("count")
        if not _is_nonneg_int(cnt):
            return counts, False
        if cnt > 0:
            counts[classifier(entry.get("state"))] += cnt
    return counts, True


def summarize_checks(contexts: dict[str, Any] | None, *, has_error: bool = False) -> CheckSummary:
    """Compute §5 check status, counts, and failed/pending names from a rollup contexts object."""
    if has_error:
        return CheckSummary(status="unavailable")
    if contexts is None:
        return CheckSummary(status="none")

    raw_nodes = contexts.get("nodes")
    nodes = [n for n in raw_nodes if isinstance(n, dict)] if isinstance(raw_nodes, list) else []
    raw_total = contexts.get("totalCount")
    total_count = raw_total if _is_nonneg_int(raw_total) else len(nodes)

    deduped = _dedupe_contexts(nodes)
    failed_names = tuple(name for bucket, name in deduped if bucket == "failed")[:MAX_SHOWN_CHECK_NAMES]
    pending_names = tuple(name for bucket, name in deduped if bucket == "pending")[:MAX_SHOWN_CHECK_NAMES]

    if total_count > MAX_FETCHED_CHECKS or total_count > len(nodes):
        cr_counts, cr_valid = _accumulate_state_counts(
            contexts.get("checkRunCountsByState"), _classify_check_run_state_count
        )
        sc_counts, sc_valid = _accumulate_state_counts(
            contexts.get("statusContextCountsByState"), _classify_status_context
        )

        raw_cr_total = contexts.get("checkRunCount")
        raw_sc_total = contexts.get("statusContextCount")
        cr_total = raw_cr_total if _is_nonneg_int(raw_cr_total) else None
        sc_total = raw_sc_total if _is_nonneg_int(raw_sc_total) else None

        inconsistent = not cr_valid or not sc_valid
        if raw_cr_total is not None and cr_total is None:
            inconsistent = True
        if raw_sc_total is not None and sc_total is None:
            inconsistent = True

        cr_sum = sum(cr_counts.values())
        sc_sum = sum(sc_counts.values())
        if cr_total is not None:
            if cr_sum > cr_total:
                inconsistent = True
            elif cr_sum < cr_total:
                cr_counts["pending"] += cr_total - cr_sum
        if sc_total is not None:
            if sc_sum > sc_total:
                inconsistent = True
            elif sc_sum < sc_total:
                sc_counts["pending"] += sc_total - sc_sum
        if cr_total is not None and sc_total is not None and cr_total + sc_total != total_count:
            inconsistent = True

        counts = {k: cr_counts[k] + sc_counts[k] for k in cr_counts}
        accounted = sum(counts.values())
        if accounted > total_count:
            inconsistent = True

        if inconsistent:
            # Totals disagree with totalCount or sub-totals: never report a false green.
            # Keep confirmed per-node outcomes, preserve any failure reported in totals,
            # and classify all unresolved checks as pending (MON §5).
            node_counts = {"passed": 0, "failed": 0, "pending": 0, "cancelled": 0, "skipped": 0}
            for bucket, _ in deduped:
                node_counts[bucket] += 1
            reported_failed = max(node_counts["failed"], min(counts["failed"], total_count))
            node_counts["failed"] = reported_failed
            while sum(node_counts.values()) > total_count:
                for key in ("passed", "skipped", "cancelled", "pending"):
                    if node_counts[key] > 0:
                        node_counts[key] -= 1
                        break
                else:
                    break
            remaining = total_count - sum(node_counts.values())
            if remaining > 0:
                node_counts["pending"] += remaining
            elif node_counts["failed"] == 0 and node_counts["pending"] == 0 and total_count > 0:
                for key in ("passed", "skipped", "cancelled"):
                    if node_counts[key] > 0:
                        node_counts[key] -= 1
                        node_counts["pending"] += 1
                        break
            counts = node_counts
        elif accounted < total_count:
            # MON §5: totals that do not add up to all checks never make a PR green; the rest is pending.
            counts["pending"] += total_count - accounted

        status = _status_from_counts(total=total_count, **counts)
        return CheckSummary(
            status=status,
            total=total_count,
            passed=counts["passed"],
            failed=counts["failed"],
            pending=counts["pending"],
            cancelled=counts["cancelled"],
            skipped=counts["skipped"],
            failed_names=failed_names,
            pending_names=pending_names,
        )

    counts = {"passed": 0, "failed": 0, "pending": 0, "cancelled": 0, "skipped": 0}
    for bucket, _ in deduped:
        counts[bucket] += 1
    total = len(deduped)
    status = _status_from_counts(total=total, **counts)
    return CheckSummary(
        status=status,
        total=total,
        passed=counts["passed"],
        failed=counts["failed"],
        pending=counts["pending"],
        cancelled=counts["cancelled"],
        skipped=counts["skipped"],
        failed_names=failed_names,
        pending_names=pending_names,
    )


def _check_error_indices(errors: Any) -> set[int]:
    """Return indices of `search.nodes` whose checks reported a GraphQL error."""
    bad: set[int] = set()
    if not isinstance(errors, list):
        return bad
    for err in errors:
        if not isinstance(err, dict):
            continue
        path = err.get("path")
        if (
            isinstance(path, list)
            and len(path) >= 4
            and path[0] == "search"
            and path[1] == "nodes"
            and isinstance(path[2], int)
            and any(seg in ("commits", "statusCheckRollup", "contexts") for seg in path[3:])
        ):
            bad.add(path[2])
    return bad


def parse_graphql_response(
    stdout: str,
    *,
    author: str,
    exclude: Sequence[str],
    fetched_at: float,
) -> PrSnapshot | None:
    """Parse `gh api graphql` JSON into a PrSnapshot, or return None if the list is absent."""
    if not stdout or not stdout.strip():
        return None
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    search = data.get("search")
    if not isinstance(search, dict):
        return None
    nodes = search.get("nodes")
    if not isinstance(nodes, list):
        return None

    viewer = data.get("viewer")
    viewer_login = str(viewer.get("login") or "") if isinstance(viewer, dict) else ""
    raw_issue_count = search.get("issueCount")
    check_err_indices = _check_error_indices(payload.get("errors"))

    prs: list[PullRequest] = []
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        if node.get("__typename") not in (None, "PullRequest"):
            continue
        repo_obj = node.get("repository")
        if not isinstance(repo_obj, dict):
            continue
        owner_obj = repo_obj.get("owner")
        owner = str(owner_obj.get("login") or "") if isinstance(owner_obj, dict) else ""
        repo_name = str(repo_obj.get("name") or "")
        number = node.get("number")
        if not owner or not repo_name or not isinstance(number, int):
            continue

        author_obj = node.get("author")
        pr_author = str(author_obj.get("login") or "") if isinstance(author_obj, dict) else ""

        labels_obj = node.get("labels") if isinstance(node.get("labels"), dict) else {}
        label_nodes = labels_obj.get("nodes") if isinstance(labels_obj.get("nodes"), list) else []
        parsed_labels: list[PullRequestLabel] = []
        for lbl in label_nodes[:MAX_SHOWN_LABELS]:
            if isinstance(lbl, dict) and lbl.get("name"):
                raw_swatch = lbl.get("color")
                swatch_hex = raw_swatch if isinstance(raw_swatch, str) else None
                parsed_labels.append(PullRequestLabel(name=str(lbl["name"]), swatch_hex=swatch_hex))
        raw_lbl_total = labels_obj.get("totalCount")
        total_labels = (
            raw_lbl_total
            if isinstance(raw_lbl_total, int) and raw_lbl_total >= len(parsed_labels)
            else len(parsed_labels)
        )

        has_check_err = idx in check_err_indices
        contexts: dict[str, Any] | None = None
        if not has_check_err:
            commits = node.get("commits")
            commit_nodes = (
                commits.get("nodes") if isinstance(commits, dict) and isinstance(commits.get("nodes"), list) else []
            )
            if commit_nodes and isinstance(commit_nodes[0], dict):
                commit = commit_nodes[0].get("commit")
                rollup = commit.get("statusCheckRollup") if isinstance(commit, dict) else None
                if isinstance(rollup, dict):
                    raw_ctx = rollup.get("contexts")
                    contexts = raw_ctx if isinstance(raw_ctx, dict) else None
        checks = summarize_checks(contexts, has_error=has_check_err)

        # An impossible date counts as none: `snapshot_from_dict` would refuse the whole kept list for it.
        updated_at = _clean_utf8_str(node.get("updatedAt"))
        prs.append(
            PullRequest(
                owner=_clean_utf8_str(owner),
                repo=_clean_utf8_str(repo_name),
                number=number,
                title=_clean_utf8_str(node.get("title")),
                url=_clean_utf8_str(node.get("url")),
                is_draft=bool(node.get("isDraft")),
                updated_at=updated_at if parse_iso_timestamp(updated_at) is not None else "",
                author=_clean_utf8_str(pr_author or "ghost"),
                head_ref=_clean_utf8_str(node.get("headRefName")),
                base_ref=_clean_utf8_str(node.get("baseRefName")),
                additions=int(node.get("additions") or 0),
                deletions=int(node.get("deletions") or 0),
                labels=tuple(
                    PullRequestLabel(
                        name=_clean_utf8_str(lbl.name),
                        swatch_hex=_clean_utf8_str(lbl.swatch_hex) if lbl.swatch_hex is not None else None,
                    )
                    for lbl in parsed_labels
                ),
                total_labels=total_labels,
                checks=CheckSummary(
                    status=checks.status,
                    total=checks.total,
                    passed=checks.passed,
                    failed=checks.failed,
                    pending=checks.pending,
                    cancelled=checks.cancelled,
                    skipped=checks.skipped,
                    failed_names=tuple(_clean_utf8_str(n) for n in checks.failed_names),
                    pending_names=tuple(_clean_utf8_str(n) for n in checks.pending_names),
                ),
                body=_clean_utf8_str(node.get("body")),
            )
        )

    total_count = raw_issue_count if isinstance(raw_issue_count, int) and raw_issue_count >= len(prs) else len(prs)
    return PrSnapshot(
        viewer_login=viewer_login,
        author=author,
        exclude=tuple(exclude),
        fetched_at=fetched_at,
        total_count=total_count,
        prs=tuple(prs),
    )


def first_graphql_error(stdout: str) -> str | None:
    """Extract the first error message from a GraphQL JSON payload, if present."""
    if not stdout or not stdout.strip():
        return None
    try:
        payload = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    errors = payload.get("errors")
    if isinstance(errors, list):
        for err in errors:
            if isinstance(err, dict) and isinstance(err.get("message"), str) and err["message"].strip():
                return err["message"].strip().splitlines()[0].strip()
    msg = payload.get("message")
    if isinstance(msg, str) and msg.strip():
        return msg.strip().splitlines()[0].strip()
    return None


def describe_gh_failure(
    *,
    exit_code: int | None,
    stderr: str,
    stdout: str = "",
    timed_out: bool = False,
    not_found: bool = False,
    os_error: str | None = None,
) -> str:
    """Map a failed `gh` call to the exact user message in MON §10's first table."""
    if not_found:
        return "gh was not found. Install GitHub CLI on this host."
    if timed_out:
        return "Could not reach GitHub."
    if os_error:
        return f"gh failed: {os_error}"

    gql_error = first_graphql_error(stdout) or ""
    combined = f"{stderr}\n{gql_error}"
    first_stderr_line = next((line.strip() for line in stderr.splitlines() if line.strip()), "")
    detail = first_stderr_line or gql_error

    if exit_code == 4 or _AUTH_ERROR_RE.search(combined):
        return "gh is not signed in. Run gh auth login on this host."
    if _RATE_LIMIT_RE.search(combined):
        return "GitHub rate limit reached. Trying again at the next refresh."
    if _NETWORK_ERROR_RE.search(combined):
        return "Could not reach GitHub."
    if detail:
        return f"gh failed: {detail}"
    if exit_code is not None and exit_code < 0:
        return f"gh failed: killed by signal {-exit_code}"
    if exit_code is not None:
        return f"gh failed: exited with code {exit_code}"
    return "gh failed: unexpected response"


def sorted_owners(owners: Iterable[str], viewer_login: str, order: Sequence[str]) -> list[str]:
    """Sort lower-case logins in the order shared by the list and Settings."""
    order_rank = {name.lower(): idx for idx, name in enumerate(order)}
    viewer_key = viewer_login.lower() if viewer_login else ""

    def _group_sort_key(owner_key: str) -> tuple[int, int, str]:
        if owner_key in order_rank:
            return (0, order_rank[owner_key], owner_key)
        if viewer_key and owner_key == viewer_key:
            return (1, 0, owner_key)
        return (2, 0, owner_key)

    return sorted(owners, key=_group_sort_key)


def group_pull_requests(
    prs: Sequence[PullRequest],
    *,
    viewer_login: str = "",
    order: Sequence[str] = (),
) -> tuple[PrGroup, ...]:
    """Group PRs by owner in MON §5 order (`order`, viewer account, then alphabetical)."""
    by_owner: dict[str, list[PullRequest]] = {}
    display_owner: dict[str, str] = {}
    for pr in prs:
        key = pr.owner.lower()
        if key not in by_owner:
            by_owner[key] = []
            display_owner[key] = pr.owner
        by_owner[key].append(pr)

    def _pr_sort_key(pr: PullRequest) -> tuple[float, str, int]:
        ts = parse_iso_timestamp(pr.updated_at)
        return (-(ts if ts is not None else float("-inf")), pr.repo.lower(), -pr.number)

    groups: list[PrGroup] = []
    for owner_key in sorted_owners(by_owner, viewer_login, order):
        sorted_prs = tuple(sorted(by_owner[owner_key], key=_pr_sort_key))
        groups.append(PrGroup(owner=display_owner[owner_key], prs=sorted_prs))
    return tuple(groups)


def snapshot_to_dict(snapshot: PrSnapshot) -> dict[str, Any]:
    """Serialize a PrSnapshot to a JSON-compatible dict for disk persistence."""
    return {
        "version": 1,
        "viewer_login": snapshot.viewer_login,
        "author": snapshot.author,
        "exclude": list(snapshot.exclude),
        "fetched_at": snapshot.fetched_at,
        "total_count": snapshot.total_count,
        "prs": [
            {
                "owner": pr.owner,
                "repo": pr.repo,
                "number": pr.number,
                "title": pr.title,
                "url": pr.url,
                "is_draft": pr.is_draft,
                "updated_at": pr.updated_at,
                "author": pr.author,
                "head_ref": pr.head_ref,
                "base_ref": pr.base_ref,
                "additions": pr.additions,
                "deletions": pr.deletions,
                "labels": [{"name": lbl.name, "swatch_hex": lbl.swatch_hex} for lbl in pr.labels],
                "total_labels": pr.total_labels,
                "checks": {
                    "status": pr.checks.status,
                    "total": pr.checks.total,
                    "passed": pr.checks.passed,
                    "failed": pr.checks.failed,
                    "pending": pr.checks.pending,
                    "cancelled": pr.checks.cancelled,
                    "skipped": pr.checks.skipped,
                    "failed_names": list(pr.checks.failed_names),
                    "pending_names": list(pr.checks.pending_names),
                },
                "body": pr.body,
            }
            for pr in snapshot.prs
        ],
    }


def snapshot_from_dict(data: Any) -> PrSnapshot | None:
    """Deserialize a persisted PrSnapshot dict; returns None if malformed."""
    if not isinstance(data, dict) or type(data.get("version")) is not int or data.get("version") != 1:
        return None
    viewer_login = data.get("viewer_login")
    author = data.get("author")
    exclude = data.get("exclude")
    fetched_at = data.get("fetched_at")
    total_count = data.get("total_count")
    raw_prs = data.get("prs")
    if (
        not _is_valid_utf8_str(viewer_login)
        or not _is_valid_utf8_str(author)
        or not isinstance(exclude, list)
        or not all(_is_valid_utf8_str(e) for e in exclude)
        or not _is_supported_timestamp(fetched_at)
        or not _is_nonneg_int(total_count)
        or not isinstance(raw_prs, list)
    ):
        return None

    valid_statuses = frozenset({"failed", "pending", "cancelled", "passed", "skipped", "unavailable", "none"})
    prs: list[PullRequest] = []
    for item in raw_prs:
        if not isinstance(item, dict):
            return None
        chk = item.get("checks")
        if not isinstance(chk, dict):
            return None
        chk_status = chk.get("status")
        if not isinstance(chk_status, str) or chk_status not in valid_statuses:
            return None
        raw_labels = item.get("labels")
        if not isinstance(raw_labels, list):
            return None
        labels: list[PullRequestLabel] = []
        for lbl in raw_labels:
            if not isinstance(lbl, dict) or not _is_valid_utf8_str(lbl.get("name")):
                return None
            swatch = lbl.get("swatch_hex")
            if swatch is not None and not _is_valid_utf8_str(swatch):
                return None
            labels.append(PullRequestLabel(name=lbl["name"], swatch_hex=swatch))

        str_fields = ("owner", "repo", "title", "url", "updated_at", "author", "head_ref", "base_ref")
        if any(not _is_valid_utf8_str(item.get(f)) for f in str_fields):
            return None
        if item["updated_at"] and parse_iso_timestamp(item["updated_at"]) is None:
            return None
        body = item.get("body", "")
        if not _is_valid_utf8_str(body):
            return None
        if not isinstance(item.get("is_draft"), bool):
            return None
        int_fields = ("number", "additions", "deletions", "total_labels")
        if any(not _is_nonneg_int(item.get(f)) for f in int_fields):
            return None
        chk_int_fields = ("total", "passed", "failed", "pending", "cancelled", "skipped")
        chk_ints: dict[str, int] = {}
        for f in chk_int_fields:
            val = chk.get(f, 0)
            if not _is_nonneg_int(val):
                return None
            chk_ints[f] = val
        raw_failed_names = chk.get("failed_names", [])
        raw_pending_names = chk.get("pending_names", [])
        if (
            not isinstance(raw_failed_names, list)
            or not all(_is_valid_utf8_str(n) for n in raw_failed_names)
            or not isinstance(raw_pending_names, list)
            or not all(_is_valid_utf8_str(n) for n in raw_pending_names)
        ):
            return None

        prs.append(
            PullRequest(
                owner=item["owner"],
                repo=item["repo"],
                number=item["number"],
                title=item["title"],
                url=item["url"],
                is_draft=item["is_draft"],
                updated_at=item["updated_at"],
                author=item["author"],
                head_ref=item["head_ref"],
                base_ref=item["base_ref"],
                additions=item["additions"],
                deletions=item["deletions"],
                labels=tuple(labels),
                total_labels=item["total_labels"],
                checks=CheckSummary(
                    status=chk_status,  # type: ignore[arg-type]
                    total=chk_ints["total"],
                    passed=chk_ints["passed"],
                    failed=chk_ints["failed"],
                    pending=chk_ints["pending"],
                    cancelled=chk_ints["cancelled"],
                    skipped=chk_ints["skipped"],
                    failed_names=tuple(raw_failed_names),
                    pending_names=tuple(raw_pending_names),
                ),
                body=body,
            )
        )

    return PrSnapshot(
        viewer_login=viewer_login,
        author=author,
        exclude=tuple(exclude),
        fetched_at=float(fetched_at),
        total_count=total_count,
        prs=tuple(prs),
    )
