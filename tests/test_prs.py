"""Pure unit tests for GraphQL parsing, §5 statuses, reruns, totals, grouping, labels, and ages."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from greenlight.prs import (
    CheckSummary,
    PrSnapshot,
    PullRequest,
    build_pr_graphql_args,
    build_search_query,
    describe_gh_failure,
    format_activity_age,
    format_header_age,
    group_pull_requests,
    parse_graphql_response,
    parse_iso_timestamp,
    snapshot_from_dict,
    snapshot_to_dict,
    summarize_checks,
)
from greenlight.ui.tokens import LABEL_DARK_RGB, LABEL_LIGHT_RGB, ROLE_STYLES, label_style


def _check_run(
    name: str,
    *,
    status: str = "COMPLETED",
    conclusion: str | None = "SUCCESS",
    started_at: str | None = "2026-12-24T11:00:00Z",
    workflow_id: str | None = "WF_1",
    event: str | None = "pull_request",
) -> dict:
    wf_run: dict | None = None
    if workflow_id is not None or event is not None:
        wf_run = {}
        if event is not None:
            wf_run["event"] = event
        if workflow_id is not None:
            wf_run["workflow"] = {"id": workflow_id}
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "startedAt": started_at,
        "checkSuite": {"workflowRun": wf_run} if wf_run is not None else None,
    }


def _status_ctx(context: str, state: str, created_at: str = "2026-12-24T11:00:00Z") -> dict:
    return {
        "__typename": "StatusContext",
        "context": context,
        "state": state,
        "createdAt": created_at,
    }


def _pr_node(
    owner: str,
    repo: str,
    number: int,
    *,
    title: str = "Title",
    body: str = "Body",
    updated_at: str = "2026-12-24T11:58:00Z",
    contexts: dict | None = None,
    labels: list[dict] | None = None,
    total_labels: int | None = None,
) -> dict:
    lbls = labels or []
    return {
        "__typename": "PullRequest",
        "number": number,
        "title": title,
        "url": f"https://github.com/{owner}/{repo}/pull/{number}",
        "isDraft": False,
        "updatedAt": updated_at,
        "body": body,
        "headRefName": "feat/x",
        "baseRefName": "main",
        "additions": 5,
        "deletions": 2,
        "author": {"login": "avery"},
        "repository": {"name": repo, "nameWithOwner": f"{owner}/{repo}", "owner": {"login": owner}},
        "labels": {"totalCount": len(lbls) if total_labels is None else total_labels, "nodes": lbls},
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "statusCheckRollup": None if contexts is None else {"contexts": contexts},
                    }
                }
            ]
        },
    }


def test_pr_status_all_seven_variants():
    # 1. failed (CheckRun conclusions and StatusContext states)
    for conclusion in ("FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"):
        res = summarize_checks({"totalCount": 2, "nodes": [_check_run("ok"), _check_run("bad", conclusion=conclusion)]})
        assert res.status == "failed"
        assert res.failed == 1 and res.passed == 1 and res.total == 2
        assert res.failed_names == ("bad",)
    for state in ("FAILURE", "ERROR"):
        res = summarize_checks({"totalCount": 1, "nodes": [_status_ctx("ci/lint", state)]})
        assert res.status == "failed"

    # 2. pending (non-COMPLETED, unknown conclusion, StatusContext PENDING/unknown)
    res_pend = summarize_checks(
        {
            "totalCount": 2,
            "nodes": [_check_run("ok"), _check_run("run", status="IN_PROGRESS", conclusion=None)],
        }
    )
    assert res_pend.status == "pending"
    assert res_pend.pending_names == ("run",)

    res_unk = summarize_checks(
        {"totalCount": 1, "nodes": [_check_run("weird", status="COMPLETED", conclusion="MYSTERY")]}
    )
    assert res_unk.status == "pending"

    # 3. cancelled (CANCELLED and STALE)
    for concl in ("CANCELLED", "STALE"):
        res_can = summarize_checks({"totalCount": 2, "nodes": [_check_run("ok"), _check_run("stop", conclusion=concl)]})
        assert res_can.status == "cancelled"

    # 4. passed (at least one passed, skipped/neutral allowed and counted in total)
    res_ok = summarize_checks(
        {
            "totalCount": 3,
            "nodes": [
                _check_run("a", conclusion="SUCCESS"),
                _check_run("b", conclusion="SKIPPED"),
                _check_run("c", conclusion="NEUTRAL"),
            ],
        }
    )
    assert res_ok.status == "passed"
    assert res_ok.passed == 1 and res_ok.skipped == 2 and res_ok.total == 3
    assert res_ok.ci_count_text == "1/3"

    # 5. skipped (every check skipped/neutral)
    res_skip = summarize_checks(
        {"totalCount": 2, "nodes": [_check_run("s1", conclusion="SKIPPED"), _check_run("s2", conclusion="NEUTRAL")]}
    )
    assert res_skip.status == "skipped"
    assert res_skip.ci_count_text == "0/2"

    # 6. none (no rollup or empty contexts)
    assert summarize_checks(None).status == "none"
    assert summarize_checks(None).ci_count_text == ""
    assert summarize_checks({"totalCount": 0, "nodes": []}).status == "none"

    # 7. unavailable (before any other when error present)
    res_err = summarize_checks({"totalCount": 1, "nodes": [_check_run("bad", conclusion="FAILURE")]}, has_error=True)
    assert res_err.status == "unavailable"
    assert res_err.ci_count_text == "?"


def test_check_run_twice_keeps_latest():
    # Same (name, workflow id, event): later startedAt wins.
    nodes = [
        _check_run(
            "pytest", conclusion="FAILURE", started_at="2026-12-24T10:00:00Z", workflow_id="W1", event="pull_request"
        ),
        _check_run(
            "pytest", conclusion="SUCCESS", started_at="2026-12-24T10:05:00Z", workflow_id="W1", event="pull_request"
        ),
        # Different workflow id -> distinct check run.
        _check_run(
            "pytest", conclusion="SUCCESS", started_at="2026-12-24T10:01:00Z", workflow_id="W2", event="pull_request"
        ),
        # Missing workflow and event equal missing workflow and event.
        _check_run("ext", conclusion="FAILURE", started_at="2026-12-24T10:00:00Z", workflow_id=None, event=None),
        _check_run("ext", conclusion="SUCCESS", started_at="2026-12-24T10:02:00Z", workflow_id=None, event=None),
    ]
    res = summarize_checks({"totalCount": len(nodes), "nodes": nodes})
    assert res.status == "passed"
    assert res.total == 3 and res.passed == 3 and res.failed == 0


def test_rerun_not_started_yet_after_success():
    # Rerun with startedAt=None beats an earlier SUCCESS, regardless of list order.
    nodes_after = [
        _check_run("build", conclusion="SUCCESS", started_at="2026-12-24T10:00:00Z"),
        _check_run("build", status="QUEUED", conclusion=None, started_at=None),
    ]
    res1 = summarize_checks({"totalCount": 2, "nodes": nodes_after})
    assert res1.status == "pending"
    assert res1.total == 1 and res1.pending == 1 and res1.passed == 0

    nodes_before = [
        _check_run("build", status="QUEUED", conclusion=None, started_at=None),
        _check_run("build", conclusion="SUCCESS", started_at="2026-12-24T10:00:00Z"),
    ]
    res2 = summarize_checks({"totalCount": 2, "nodes": nodes_before})
    assert res2.status == "pending"
    assert res2.total == 1 and res2.pending == 1

    # Between two that have not started, the last listed wins.
    two_unstarted = [
        _check_run("build", status="COMPLETED", conclusion="FAILURE", started_at=None),
        _check_run("build", status="QUEUED", conclusion=None, started_at=None),
    ]
    res3 = summarize_checks({"totalCount": 2, "nodes": two_unstarted})
    assert res3.status == "pending"


def test_commit_statuses_same_and_different_contexts():
    nodes = [
        _status_ctx("ci/deploy", "FAILURE", "2026-12-24T10:00:00Z"),
        _status_ctx("ci/deploy", "SUCCESS", "2026-12-24T10:05:00Z"),
        _status_ctx("ci/lint", "SUCCESS", "2026-12-24T10:01:00Z"),
    ]
    res = summarize_checks({"totalCount": 3, "nodes": nodes})
    assert res.status == "passed"
    assert res.total == 2 and res.passed == 2 and res.failed == 0


def test_more_than_100_checks_uses_totals_and_never_false_green():
    # Totals add up to 150 -> uses GitHub's state totals.
    green_nodes = [_check_run(f"job-{i}") for i in range(100)]
    res = summarize_checks(
        {
            "totalCount": 150,
            "checkRunCountsByState": [{"state": "SUCCESS", "count": 140}, {"state": "SKIPPED", "count": 5}],
            "statusContextCountsByState": [{"state": "SUCCESS", "count": 5}],
            "nodes": green_nodes,
        }
    )
    assert res.status == "passed"
    assert res.total == 150 and res.passed == 145 and res.skipped == 5 and res.pending == 0

    # Totals do NOT add up to totalCount (148 < 150) -> remainder 2 is pending, never green.
    short = summarize_checks(
        {
            "totalCount": 150,
            "checkRunCountsByState": [{"state": "SUCCESS", "count": 148}],
            "statusContextCountsByState": [],
            "nodes": green_nodes,
        }
    )
    assert short.status == "pending"
    assert short.total == 150 and short.passed == 148 and short.pending == 2


def test_inconsistent_check_totals_never_produce_false_green():
    # 100 successful nodes, totalCount=101, 102 successes in state totals -> must NOT be green.
    green_nodes = [_check_run(f"job-{i}") for i in range(100)]
    over = summarize_checks(
        {
            "totalCount": 101,
            "checkRunCount": 101,
            "statusContextCount": 0,
            "checkRunCountsByState": [{"state": "SUCCESS", "count": 102}],
            "statusContextCountsByState": [],
            "nodes": green_nodes,
        }
    )
    assert over.status == "pending"
    assert over.total == 101
    assert over.pending >= 1
    assert over.passed + over.failed + over.pending + over.cancelled + over.skipped == over.total

    # Sub-total mismatch: checkRunCount=100, statusContextCount=1, checkRunCountsByState=101, status=0.
    sub_mismatch = summarize_checks(
        {
            "totalCount": 101,
            "checkRunCount": 100,
            "statusContextCount": 1,
            "checkRunCountsByState": [{"state": "SUCCESS", "count": 101}],
            "statusContextCountsByState": [],
            "nodes": green_nodes,
        }
    )
    assert sub_mismatch.status == "pending"
    assert sub_mismatch.total == 101
    assert sub_mismatch.pending >= 1

    # checkRunCount + statusContextCount != totalCount -> unresolved checks pending.
    bucket_mismatch = summarize_checks(
        {
            "totalCount": 102,
            "checkRunCount": 100,
            "statusContextCount": 0,
            "checkRunCountsByState": [{"state": "SUCCESS", "count": 100}],
            "statusContextCountsByState": [],
            "nodes": green_nodes,
        }
    )
    assert bucket_mismatch.status == "pending"
    assert bucket_mismatch.total == 102
    assert bucket_mismatch.pending == 2

    # A failure in state totals is never hidden even when totals are inconsistent.
    over_with_fail = summarize_checks(
        {
            "totalCount": 101,
            "checkRunCountsByState": [{"state": "SUCCESS", "count": 101}, {"state": "FAILURE", "count": 1}],
            "statusContextCountsByState": [],
            "nodes": green_nodes,
        }
    )
    assert over_with_fail.status == "failed"
    assert over_with_fail.failed >= 1


def test_snapshot_from_dict_rejects_malformed_types_without_raising():
    # malformed cache fields (including unhashable checks.status=[]) return None cleanly.
    base = snapshot_to_dict(
        PrSnapshot(
            viewer_login="avery",
            author="@me",
            exclude=(),
            fetched_at=1000.0,
            total_count=1,
            prs=(
                PullRequest(
                    "avery",
                    "reed",
                    1,
                    "Title",
                    "https://github.com/avery/reed/pull/1",
                    False,
                    "2026-12-24T10:00:00Z",
                    "avery",
                    "h",
                    "main",
                    1,
                    2,
                    (),
                    0,
                    CheckSummary("passed", total=1, passed=1),
                    "body",
                ),
            ),
        )
    )
    assert snapshot_from_dict(base) is not None

    bad_status_list = json.loads(json.dumps(base))
    bad_status_list["prs"][0]["checks"]["status"] = []
    assert snapshot_from_dict(bad_status_list) is None

    bad_status_dict = json.loads(json.dumps(base))
    bad_status_dict["prs"][0]["checks"]["status"] = {"x": 1}
    assert snapshot_from_dict(bad_status_dict) is None

    bad_bool_count = json.loads(json.dumps(base))
    bad_bool_count["prs"][0]["checks"]["passed"] = True
    assert snapshot_from_dict(bad_bool_count) is None

    bad_failed_names = json.loads(json.dumps(base))
    bad_failed_names["prs"][0]["checks"]["failed_names"] = "not-a-list"
    assert snapshot_from_dict(bad_failed_names) is None

    bad_title = json.loads(json.dumps(base))
    bad_title["prs"][0]["title"] = ["not", "a", "str"]
    assert snapshot_from_dict(bad_title) is None

    bad_fetched = json.loads(json.dumps(base))
    bad_fetched["fetched_at"] = float("nan")
    assert snapshot_from_dict(bad_fetched) is None


def test_snapshot_from_dict_rejects_unencodable_strings_and_unsupported_timestamps():
    base = snapshot_to_dict(
        PrSnapshot(
            viewer_login="avery",
            author="@me",
            exclude=(),
            fetched_at=1_700_000_000.0,
            total_count=1,
            prs=(
                PullRequest(
                    "avery",
                    "reed",
                    1,
                    "Title",
                    "https://github.com/avery/reed/pull/1",
                    False,
                    "2026-12-24T10:00:00Z",
                    "avery",
                    "h",
                    "main",
                    1,
                    2,
                    (),
                    0,
                    CheckSummary("passed", total=1, passed=1),
                    "body",
                ),
            ),
        )
    )
    assert snapshot_from_dict(base) is not None

    # Lone UTF-16 surrogates round-trip through JSON but fail UTF-8 encoding during rendering.
    surrogate_mutations = [
        lambda d: d["prs"][0].__setitem__("title", "\ud800"),
        lambda d: d["prs"][0].__setitem__("body", "bad \udfff text"),
        lambda d: d["prs"][0].__setitem__("owner", "\ud800"),
        lambda d: d["prs"][0].__setitem__("labels", [{"name": "\ud800", "swatch_hex": None}]),
        lambda d: d["prs"][0]["checks"].__setitem__("failed_names", ["\ud800"]),
        lambda d: d.__setitem__("viewer_login", "\ud800"),
        lambda d: d.__setitem__("exclude", ["\ud800"]),
    ]
    for mutate in surrogate_mutations:
        raw = json.loads(json.dumps(base))
        mutate(raw)
        round_tripped = json.loads(json.dumps(raw))
        assert snapshot_from_dict(round_tripped) is None

    # Out-of-range or unparsable timestamps must be rejected before rendering local dates.
    for bad_updated in ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", "not-a-timestamp"):
        raw = json.loads(json.dumps(base))
        raw["prs"][0]["updated_at"] = bad_updated
        assert snapshot_from_dict(raw) is None
        assert format_activity_age(bad_updated, 1_700_000_000.0) == ""

    for bad_fetched in (-62_135_596_800.0, -1.0, 1e20):
        raw = json.loads(json.dumps(base))
        raw["fetched_at"] = bad_fetched
        assert snapshot_from_dict(raw) is None

    # GraphQL answers containing a lone surrogate are sanitized so rendering never raises.
    gql = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 1,
                "nodes": [
                    _pr_node(
                        "avery", "reed", 9, title="bad \ud800 title", body="\ud800", updated_at="0001-01-01T00:00:00Z"
                    )
                ],
            },
        }
    }
    snap = parse_graphql_response(json.dumps(gql), author="@me", exclude=(), fetched_at=1_700_000_000.0)
    assert snap is not None
    snap.prs[0].body.encode("utf-8")
    snap.prs[0].title.encode("utf-8")
    assert format_activity_age(snap.prs[0].updated_at, 1_700_000_000.0) == ""
    # What a refresh shows can always be read back at the next opening.
    assert snapshot_from_dict(json.loads(json.dumps(snapshot_to_dict(snap)))) == snap


def test_failure_past_first_100_checks():
    green_nodes = [_check_run(f"job-{i}") for i in range(100)]
    res = summarize_checks(
        {
            "totalCount": 120,
            "checkRunCountsByState": [{"state": "SUCCESS", "count": 119}, {"state": "FAILURE", "count": 1}],
            "statusContextCountsByState": [],
            "nodes": green_nodes,
        }
    )
    assert res.status == "failed"
    assert res.total == 120 and res.passed == 119 and res.failed == 1
    assert res.failed_names == ()
    assert res.failed_more == 1


def test_checks_in_error_marks_unavailable():
    payload = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 2,
                "nodes": [
                    _pr_node("avery", "reed", 1, contexts={"totalCount": 1, "nodes": [_check_run("ok")]}),
                    _pr_node(
                        "acme",
                        "twill",
                        2,
                        contexts={"totalCount": 1, "nodes": [_check_run("bad", conclusion="FAILURE")]},
                    ),
                ],
            },
        },
        "errors": [
            {
                "type": "FORBIDDEN",
                "path": ["search", "nodes", 1, "commits", "nodes", 0, "commit", "statusCheckRollup"],
                "message": "Resource not accessible",
            }
        ],
    }
    snap = parse_graphql_response(json.dumps(payload), author="@me", exclude=(), fetched_at=1000.0)
    assert snap is not None
    assert len(snap.prs) == 2
    assert snap.prs[0].checks.status == "passed"
    assert snap.prs[1].checks.status == "unavailable"
    assert snap.prs[1].checks.ci_count_text == "?"


def test_label_contrast_and_overflow():
    # Light background (ffd0c9 -> brightness ~224 > 150) -> dark ink.
    light = label_style("ffd0c9")
    assert light.rgb_bg == (0xFF, 0xD0, 0xC9)
    assert light.rgb_fg == LABEL_DARK_RGB

    # Dark background (50389b -> brightness ~75 <= 150) -> light ink.
    dark = label_style("50389b")
    assert dark.rgb_bg == (0x50, 0x38, 0x9B)
    assert dark.rgb_fg == LABEL_LIGHT_RGB

    # Boundary check: 150*1000 = 150000 is NOT > 150000 -> light ink; 151 -> dark ink.
    assert label_style("969696").rgb_fg == LABEL_LIGHT_RGB  # 0x96 == 150
    assert label_style("979797").rgb_fg == LABEL_DARK_RGB  # 0x97 == 151

    # Missing or malformed color -> neutral badge.
    for bad in (None, "", "#ffd0c9", "zzz", "12345", "1234567"):
        assert label_style(bad) == ROLE_STYLES["neutral_label"]

    # GraphQL parses up to 6 labels and preserves totalCount.
    raw_labels = [{"name": f"l{i}", "color": "ffd0c9"} for i in range(8)]
    payload = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 1,
                "nodes": [_pr_node("avery", "reed", 10, labels=raw_labels, total_labels=8)],
            },
        }
    }
    snap = parse_graphql_response(json.dumps(payload), author="@me", exclude=(), fetched_at=1000.0)
    assert snap is not None
    assert len(snap.prs[0].labels) == 6
    assert snap.prs[0].total_labels == 8


def test_groups_and_order():
    prs = [
        PullRequest(
            "zeta",
            "r1",
            1,
            "z",
            "u",
            False,
            "2026-12-24T10:00:00Z",
            "a",
            "h",
            "m",
            0,
            0,
            (),
            0,
            CheckSummary("none"),
            "",
        ),
        PullRequest(
            "Avery",
            "r1",
            2,
            "old",
            "u",
            False,
            "2026-12-24T09:00:00Z",
            "a",
            "h",
            "m",
            0,
            0,
            (),
            0,
            CheckSummary("none"),
            "",
        ),
        PullRequest(
            "Avery",
            "r2",
            3,
            "new",
            "u",
            False,
            "2026-12-24T11:00:00Z",
            "a",
            "h",
            "m",
            0,
            0,
            (),
            0,
            CheckSummary("none"),
            "",
        ),
        PullRequest(
            "acme",
            "r1",
            4,
            "a",
            "u",
            False,
            "2026-12-24T10:00:00Z",
            "a",
            "h",
            "m",
            0,
            0,
            (),
            0,
            CheckSummary("none"),
            "",
        ),
        PullRequest(
            "beta",
            "r1",
            5,
            "b",
            "u",
            False,
            "2026-12-24T10:00:00Z",
            "a",
            "h",
            "m",
            0,
            0,
            (),
            0,
            CheckSummary("none"),
            "",
        ),
    ]
    # Default order: viewer account first, then alphabetical.
    default_groups = group_pull_requests(prs, viewer_login="avery", order=())
    assert [g.owner for g in default_groups] == ["Avery", "acme", "beta", "zeta"]
    # Within group: sorted by last update descending.
    assert [p.number for p in default_groups[0].prs] == [3, 2]

    # Explicit order comes before viewer and alphabetical, case-insensitively.
    custom = group_pull_requests(prs, viewer_login="avery", order=("ZETA", "beta"))
    assert [g.owner for g in custom] == ["zeta", "beta", "Avery", "acme"]


def test_31_results_shows_cap_footer():
    nodes = [_pr_node("avery", "reed", i) for i in range(1, 31)]
    payload = {"data": {"viewer": {"login": "avery"}, "search": {"issueCount": 31, "nodes": nodes}}}
    snap = parse_graphql_response(json.dumps(payload), author="@me", exclude=(), fetched_at=1000.0)
    assert snap is not None
    assert len(snap.prs) == 30
    assert snap.total_count == 31


def test_partial_data_with_exit_code_1():
    # One refused PR comes back as null alongside an error; the remaining PR is still parsed.
    payload = {
        "data": {
            "viewer": {"login": "avery"},
            "search": {
                "issueCount": 2,
                "nodes": [None, _pr_node("avery", "reed", 42, title="Kept PR")],
            },
        },
        "errors": [{"type": "FORBIDDEN", "path": ["search", "nodes", 0], "message": "SAML enforcement"}],
    }
    snap = parse_graphql_response(json.dumps(payload), author="@me", exclude=(), fetched_at=1000.0)
    assert snap is not None
    assert [pr.number for pr in snap.prs] == [42]


def test_excluded_account_and_repository():
    q = build_search_query("avery", ("orbit", "acme/noisy"))
    assert q == "is:pr is:open archived:false author:avery sort:updated-desc -user:orbit -repo:acme/noisy"

    argv = build_pr_graphql_args("avery", ("orbit", "acme/noisy"))
    assert argv[:5] == ["gh", "api", "graphql", "--hostname", "github.com"]
    assert f"q={q}" in argv

    # independently validate the submitted GraphQL query text, not against PR_LIST_QUERY.
    query_args = [arg[len("query=") :] for arg in argv if arg.startswith("query=")]
    assert len(query_args) == 1
    submitted_query = query_args[0]
    assert "query($q: String!)" in submitted_query
    assert "search(query: $q, type: ISSUE, first: 30)" in submitted_query
    assert "viewer {" in submitted_query
    assert "commits(last: 1)" in submitted_query
    assert "commits(first:" not in submitted_query
    assert "contexts(first: 100)" in submitted_query
    assert "checkRunCountsByState" in submitted_query
    assert "statusContextCountsByState" in submitted_query
    assert "labels(first: 6)" in submitted_query
    # Values travel strictly as variables, never inside the GraphQL query text.
    assert "orbit" not in submitted_query
    assert "acme/noisy" not in submitted_query
    assert "avery" not in submitted_query


def test_gh_failure_messages_table():
    assert describe_gh_failure(exit_code=None, stderr="", not_found=True) == (
        "gh was not found. Install GitHub CLI on this host."
    )
    assert describe_gh_failure(exit_code=4, stderr="any") == ("gh is not signed in. Run gh auth login on this host.")
    for auth_err in ("Please run gh auth login", "HTTP 401: Unauthorized", "Bad credentials"):
        assert describe_gh_failure(exit_code=1, stderr=auth_err) == (
            "gh is not signed in. Run gh auth login on this host."
        )
    assert describe_gh_failure(exit_code=1, stderr="API rate limit exceeded for user") == (
        "GitHub rate limit reached. Trying again at the next refresh."
    )
    assert describe_gh_failure(exit_code=None, stderr="", timed_out=True) == "Could not reach GitHub."
    assert describe_gh_failure(exit_code=1, stderr="dial tcp: lookup api.github.com: no such host") == (
        "Could not reach GitHub."
    )
    assert describe_gh_failure(exit_code=1, stderr="\nfirst error line\nsecond line\n") == (
        "gh failed: first error line"
    )


def test_ages_formatting_and_iso_z_on_py310():
    now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    assert parse_iso_timestamp("2026-12-24T11:58:00Z") == now - 120
    assert parse_iso_timestamp("2026-12-24T11:58:00.1234567Z") is not None
    assert format_activity_age("2026-12-24T11:59:30Z", now) == "now"
    assert format_activity_age("2026-12-24T11:58:00Z", now) == "2 min"
    assert format_activity_age("2026-12-24T09:00:00Z", now) == "3 h"
    assert format_activity_age("2026-12-22T12:00:00Z", now) == "2 d"

    assert format_header_age(now - 20, now, wide=False) == "just now"
    assert format_header_age(now - 20, now, wide=True) == "updated just now"
    assert format_header_age(now - 120, now, wide=False) == "2 min ago"
    assert format_header_age(now - 120, now, wide=True) == "updated 2 min ago"
