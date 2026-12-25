"""Greenlight monitor application composing the design system for pull requests (MON-P2)."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from greenlight.browser import NO_BROWSER_MESSAGE, find_browser, open_url
from greenlight.config import (
    PRS_BLOCKED_MESSAGE,
    Config,
    ConfigResult,
    config_path_from_env,
    load_config,
)
from greenlight.events import (
    Event,
    KeyEvent,
    MouseEvent,
    ResizeEvent,
    TargetEvent,
    TaskResult,
    TimerEvent,
)
from greenlight.gh import GH_TIMEOUT_S, FetchResult, active_gh_user, fetch_pull_requests
from greenlight.loop import LoopContext, run_loop
from greenlight.markdown import parse_markdown
from greenlight.process import ProcessTracker
from greenlight.prs import (
    PR_LIMIT,
    PrGroup,
    PrSnapshot,
    PullRequest,
    format_activity_age,
    format_header_age,
    group_pull_requests,
)
from greenlight.store import load_pr_snapshot, save_pr_snapshot, state_dir_from_env
from greenlight.ui import (
    Button,
    CheckItem,
    Checks,
    Columns,
    Component,
    Description,
    FocusSide,
    Header,
    Heading,
    Label,
    LayoutMode,
    Message,
    Metadata,
    Page,
    PullRequestItem,
    ScrollState,
    SelectionState,
    Title,
    Viewport,
    layout_for,
)

EMPTY_MESSAGE = "No open pull request."
LOADING_MESSAGE = "Loading…"
DETAIL_GONE_MESSAGE = "No longer in the list: merged, closed or filtered out."

PR_REFRESH_INTERVAL_S = 120.0
AGE_TICK_INTERVAL_S = 30.0
FOOTER_DURATION_S = 5.0


@dataclass(frozen=True)
class _FetchPayload:
    token: int
    result: FetchResult


def _filter_key(config: Config) -> tuple[str, frozenset[str]]:
    return (config.author.lower(), frozenset(item.lower() for item in config.exclude))


def _pr_scroll_key(pr_id: str) -> str:
    return f"pr:{pr_id}"


class MonitorApp:
    """Greenlight monitor screen showing open pull requests, detail view, and refresh timers."""

    def __init__(
        self,
        *,
        items: Sequence[Component] | None = None,
        detail_items: Sequence[Component] = (),
        env: Mapping[str, str] | None = None,
        now_fn: Callable[[], float] | None = None,
        config_result: ConfigResult | None = None,
        initial_snapshot: PrSnapshot | None = None,
        initial_error: str | None = None,
        refreshing: bool = False,
        detail_gone: bool = False,
        footer_message: str | None = None,
        auto_fetch: bool = True,
        gh_timeout: float = GH_TIMEOUT_S,
        refresh_interval_s: float = PR_REFRESH_INTERVAL_S,
        age_interval_s: float = AGE_TICK_INTERVAL_S,
        footer_duration_s: float = FOOTER_DURATION_S,
    ) -> None:
        # Static-items mode preserved for P1 foundations tests.
        self._static_items: Sequence[Component] | None = items
        self._static_detail_items: Sequence[Component] = detail_items

        self._env: Mapping[str, str] = os.environ if env is None else env
        self._now_fn: Callable[[], float] = time.time if now_fn is None else now_fn
        self._auto_fetch = auto_fetch
        self._gh_timeout = gh_timeout
        self._refresh_interval_s = refresh_interval_s
        self._age_interval_s = age_interval_s
        self._footer_duration_s = footer_duration_s

        self.process_tracker = ProcessTracker()
        self._state_dir = state_dir_from_env(self._env)
        self._config_result: ConfigResult = (
            config_result if config_result is not None else load_config(config_path_from_env(self._env))
        )

        self._list_scroll = ScrollState()
        self._detail_scroll = ScrollState()
        self._last_layout: LayoutMode = "narrow"
        self._last_non_small: Literal["narrow", "wide"] | None = None

        self._narrow_page: Literal["home", "detail"] = "home"
        self._wide_focus: FocusSide = "list"
        self._narrow_selection_shown = False

        self._viewer_login = ""
        self._fetched_at: float | None = None
        self._total_count = 0
        self._raw_prs: tuple[PullRequest, ...] = ()
        self._groups: tuple[PrGroup, ...] = ()
        self._ordered_prs: list[PullRequest] = []
        self._pr_by_id: dict[str, PullRequest] = {}
        self._has_loaded = False
        self._pr_error: str | None = initial_error
        self._footer_message: str | None = footer_message

        self._selected_id: str | None = None
        self._detail_pr: PullRequest | None = None
        self._detail_gone = detail_gone

        self._fetch_seq = 0
        self._fetch_in_flight: tuple[int, tuple[str, frozenset[str]]] | None = None
        self._forced_refreshing = refreshing

        if initial_snapshot is not None:
            self._apply_snapshot(initial_snapshot, layout="narrow")

    def on_start(self, ctx: LoopContext) -> None:
        layout = layout_for(ctx.cols, ctx.rows)
        self._last_layout = layout
        if layout in ("narrow", "wide"):
            self._last_non_small = layout
        if self._static_items is not None:
            return

        cfg = self._config_result.config
        if (
            not self._config_result.blocks_prs
            and not self._has_loaded
            and self._state_dir is not None
            and (self._state_dir / "prs.json").is_file()
        ):
            # Only probe `gh config get user` when a cache file actually exists.
            login = active_gh_user(self.process_tracker, env=self._env)
            kept = load_pr_snapshot(
                self._state_dir,
                author=cfg.author,
                exclude=cfg.exclude,
                active_login=login,
            )
            if kept is not None:
                self._apply_snapshot(kept, layout=layout)

        ctx.set_timer("age_tick", self._age_interval_s, repeat=True)
        if not self._config_result.blocks_prs and self._auto_fetch:
            ctx.set_timer("pr_refresh", self._refresh_interval_s, repeat=True)
            self.request_refresh(ctx)

    def on_stop(self) -> None:
        self.process_tracker.stop_all()

    @property
    def is_refreshing(self) -> bool:
        return self._forced_refreshing or self._fetch_in_flight is not None

    def apply_config(self, config_result: ConfigResult, ctx: LoopContext) -> None:
        """Apply newly loaded settings; re-sort in place or drop/restart PR fetch when filters changed."""
        prev_cfg = self._config_result.config
        prev_blocked = self._config_result.blocks_prs
        self._config_result = config_result

        if config_result.blocks_prs:
            self._fetch_in_flight = None
            ctx.cancel_timer("pr_refresh")
            return

        new_cfg = config_result.config
        filter_changed = _filter_key(prev_cfg) != _filter_key(new_cfg)
        if filter_changed or prev_blocked:
            # Drop any in-flight read started under previous author/exclude and clear stale PRs.
            self._fetch_in_flight = None
            self._clear_pr_list()
            if self._auto_fetch:
                ctx.set_timer("pr_refresh", self._refresh_interval_s, repeat=True)
                self.request_refresh(ctx)
        elif prev_cfg.order != new_cfg.order and self._raw_prs:
            self._regroup(layout=layout_for(ctx.cols, ctx.rows))

    def request_refresh(self, ctx: LoopContext) -> None:
        """Start a PR fetch or join one already running with the same author and exclude."""
        if self._static_items is not None or self._config_result.blocks_prs:
            return
        cfg = self._config_result.config
        key = _filter_key(cfg)
        if self._fetch_in_flight is not None:
            if self._fetch_in_flight[1] == key:
                return
            # Filter changed: supersede the older read so its result will be dropped.
            self._fetch_in_flight = None

        self._fetch_seq += 1
        token = self._fetch_seq
        self._fetch_in_flight = (token, key)
        author = cfg.author
        exclude = cfg.exclude
        timeout = self._gh_timeout

        def _run() -> _FetchPayload:
            res = fetch_pull_requests(
                self.process_tracker,
                author=author,
                exclude=exclude,
                env=self._env,
                timeout=timeout,
                now=self._now_fn(),
            )
            return _FetchPayload(token=token, result=res)

        ctx.submit("pr_fetch", _run)

    def _clear_pr_list(self) -> None:
        self._raw_prs = ()
        self._groups = ()
        self._ordered_prs = []
        self._pr_by_id = {}
        self._total_count = 0
        self._fetched_at = None
        self._has_loaded = False
        self._pr_error = None
        self._selected_id = None
        self._detail_pr = None
        self._detail_gone = False
        self._list_scroll.to_start()
        self._detail_scroll.to_start()

    def _is_reading_detail(self, layout: LayoutMode) -> bool:
        if layout == "narrow":
            return self._narrow_page == "detail"
        if layout == "wide":
            return self._wide_focus == "detail"
        return False

    def _selected_pr(self) -> PullRequest | None:
        if self._selected_id is None:
            return self._ordered_prs[0] if self._ordered_prs else None
        return self._pr_by_id.get(self._selected_id)

    def _shown_detail_pr(self) -> PullRequest | None:
        if self._detail_pr is not None:
            return self._detail_pr
        return self._selected_pr()

    def _selected_index(self) -> int:
        if not self._ordered_prs:
            return -1
        if self._selected_id is not None:
            for idx, pr in enumerate(self._ordered_prs):
                if pr.id == self._selected_id:
                    return idx
        return 0

    def _regroup(self, *, layout: LayoutMode) -> None:
        old_index = self._selected_index()
        old_selected = self._selected_id
        reading_detail = self._is_reading_detail(layout)
        pinned_detail = self._detail_pr

        groups = group_pull_requests(
            self._raw_prs,
            viewer_login=self._viewer_login,
            order=self._config_result.config.order,
        )
        ordered = [pr for group in groups for pr in group.prs]
        by_id = {pr.id: pr for pr in ordered}

        self._groups = groups
        self._ordered_prs = ordered
        self._pr_by_id = by_id

        # Reconcile list selection (MON §4): follow PR by id, else replacement at same index, else last.
        if not ordered:
            self._selected_id = None
        elif old_selected is not None and old_selected in by_id:
            self._selected_id = old_selected
        elif old_index >= 0:
            self._selected_id = ordered[min(old_index, len(ordered) - 1)].id
        else:
            self._selected_id = ordered[0].id

        # Reconcile detail view (MON §4, §6).
        if reading_detail and pinned_detail is not None:
            fresh = by_id.get(pinned_detail.id)
            if fresh is not None:
                self._detail_pr = fresh
                self._detail_gone = False
            else:
                # Keep showing the removed PR under the gone warning until user leaves detail.
                self._detail_gone = True
        else:
            self._detail_pr = None
            self._detail_gone = False
            if old_selected is not None and self._selected_id != old_selected:
                self._detail_scroll.to_start()

    def _apply_snapshot(self, snapshot: PrSnapshot, *, layout: LayoutMode) -> None:
        self._viewer_login = snapshot.viewer_login
        self._fetched_at = snapshot.fetched_at
        self._total_count = snapshot.total_count
        self._raw_prs = snapshot.prs
        self._has_loaded = True
        self._pr_error = None
        self._regroup(layout=layout)

    def _scroll_for(self, region_id: str) -> ScrollState | None:
        if region_id in ("main", "list"):
            return self._list_scroll
        if region_id == "detail":
            return self._detail_scroll
        return None

    def _open_url(self, url: str, ctx: LoopContext) -> None:
        if not url:
            return
        if find_browser(env=self._env) is None:
            self._show_no_browser_footer(ctx)
            return
        env = self._env
        ctx.submit("open_browser", lambda: open_url(url, env=env))

    def _show_no_browser_footer(self, ctx: LoopContext) -> None:
        self._footer_message = NO_BROWSER_MESSAGE
        ctx.set_timer("clear_footer", self._footer_duration_s, repeat=False)

    def _select_index(self, new_index: int, *, layout: LayoutMode, mark_narrow_key: bool = True) -> None:
        if not self._ordered_prs:
            return
        clamped = max(0, min(new_index, len(self._ordered_prs) - 1))
        new_pr = self._ordered_prs[clamped]
        changed = new_pr.id != self._selected_id
        self._selected_id = new_pr.id
        if layout == "narrow" and mark_narrow_key:
            self._narrow_selection_shown = True
        self._list_scroll.reveal(_pr_scroll_key(new_pr.id))
        if layout == "wide" and changed:
            self._detail_pr = None
            self._detail_gone = False
            self._detail_scroll.to_start()

    def _handle_resize(self, cols: int, rows: int) -> None:
        new_layout = layout_for(cols, rows)
        prev_layout = self._last_layout
        self._last_layout = new_layout
        if new_layout not in ("narrow", "wide"):
            return
        prev_non_small = self._last_non_small
        self._last_non_small = new_layout
        if prev_non_small is None or prev_non_small == new_layout:
            return

        if prev_non_small == "wide" and new_layout == "narrow":
            # MON §3: going wide -> narrow shows detail when it had focus and there is one.
            shown = self._shown_detail_pr()
            if self._wide_focus == "detail" and shown is not None:
                self._narrow_page = "detail"
                self._detail_pr = shown
            else:
                self._narrow_page = "home"
                self._detail_pr = None
                self._detail_gone = False
        elif prev_non_small == "narrow" and new_layout == "wide":
            if self._narrow_page == "detail" and self._detail_pr is not None:
                self._wide_focus = "detail"
            else:
                self._wide_focus = "list"
                if prev_layout == "narrow":
                    self._detail_pr = None
                    self._detail_gone = False

    def _on_static_event(self, event: Event, ctx: LoopContext) -> None:
        if isinstance(event, KeyEvent):
            if event.key in ("q", "ctrl+c", "esc"):
                ctx.quit(0)
                return
            if event.key == "r":
                return
            region_id = "list" if ctx.frame.layout == "wide" else "main"
            state = self._scroll_for(region_id)
            region = ctx.frame.region(region_id)
            if state is None or region is None:
                return
            if event.key == "up":
                state.step(-1, region)
            elif event.key == "down":
                state.step(1, region)
            elif event.key == "page_up":
                state.page(-1, region)
            elif event.key == "page_down":
                state.page(1, region)
            elif event.key == "home":
                state.to_start()
            elif event.key == "end":
                state.to_end(region)
        elif isinstance(event, MouseEvent) and event.kind in ("wheel_up", "wheel_down"):
            region = ctx.region_at(event.row, event.col)
            if region is not None:
                state = self._scroll_for(region.id)
                if state is not None:
                    state.step(-1 if event.kind == "wheel_up" else 1, region)

    def on_event(self, event: Event, ctx: LoopContext) -> None:
        if self._static_items is not None:
            self._on_static_event(event, ctx)
            return

        if isinstance(event, ResizeEvent):
            self._handle_resize(event.cols, event.rows)
            return

        if isinstance(event, TimerEvent):
            if event.name == "pr_refresh":
                self.request_refresh(ctx)
            elif event.name == "clear_footer":
                self._footer_message = None
            elif event.name == "age_tick":
                # Dirty flag triggers redraw; Grid.render_diff writes nothing if unchanged.
                pass
            return

        if isinstance(event, TaskResult):
            self._handle_task_result(event, ctx)
            return

        if isinstance(event, MouseEvent):
            if event.kind in ("wheel_up", "wheel_down"):
                region = ctx.region_at(event.row, event.col)
                if region is not None:
                    state = self._scroll_for(region.id)
                    if state is not None:
                        state.step(-1 if event.kind == "wheel_up" else 1, region)
            return

        if isinstance(event, TargetEvent):
            self._handle_target(event, ctx)
            return

        if isinstance(event, KeyEvent):
            self._handle_key(event.key, ctx)

    def _handle_task_result(self, event: TaskResult, ctx: LoopContext) -> None:
        if event.key == "open_browser":
            if event.error is not None or event.value is False:
                self._show_no_browser_footer(ctx)
            return

        if event.key != "pr_fetch":
            return

        if event.error is not None:
            self._fetch_in_flight = None
            self._pr_error = f"gh failed: {event.error}"
            return

        payload = event.value
        if not isinstance(payload, _FetchPayload):
            return
        # Drop stale reads superseded by a change to author or exclude (MON §8).
        if self._fetch_in_flight is None or payload.token != self._fetch_in_flight[0]:
            return
        self._fetch_in_flight = None

        res = payload.result
        if res.cancelled:
            return
        if res.snapshot is not None:
            save_pr_snapshot(self._state_dir, res.snapshot)
            self._apply_snapshot(res.snapshot, layout=layout_for(ctx.cols, ctx.rows))
        elif res.error is not None:
            self._pr_error = res.error

    def _handle_target(self, event: TargetEvent, ctx: LoopContext) -> None:
        action = event.target.action
        layout = layout_for(ctx.cols, ctx.rows)

        if action == "refresh":
            self.request_refresh(ctx)
            return
        if action == "back":
            self._narrow_page = "home"
            self._detail_pr = None
            self._detail_gone = False
            return
        if action == "open_url":
            url = event.target.link or (event.target.payload if isinstance(event.target.payload, str) else "")
            self._open_url(url, ctx)
            return
        if action == "focus_pane" and layout == "wide":
            side = event.target.payload
            if side == "detail":
                self._wide_focus = "detail"
                if self._detail_pr is None:
                    self._detail_pr = self._selected_pr()
            elif side == "list":
                self._leave_wide_detail()
            return
        if action == "select_pr":
            pr_id = event.target.payload
            if isinstance(pr_id, str) and pr_id in self._pr_by_id:
                pr = self._pr_by_id[pr_id]
                changed = pr_id != self._selected_id
                self._selected_id = pr_id
                if layout == "narrow":
                    self._narrow_page = "detail"
                    self._detail_pr = pr
                    self._detail_gone = False
                    self._detail_scroll.to_start()
                elif layout == "wide":
                    self._wide_focus = "list"
                    self._detail_pr = None
                    self._detail_gone = False
                    if changed:
                        self._detail_scroll.to_start()

    def _leave_wide_detail(self) -> None:
        self._wide_focus = "list"
        if self._detail_gone:
            self._detail_gone = False
            self._detail_pr = None
            self._detail_scroll.to_start()
        else:
            self._detail_pr = None

    def _handle_key(self, key: str, ctx: LoopContext) -> None:
        if key in ("q", "ctrl+c"):
            ctx.quit(0)
            return
        if key == "r":
            self.request_refresh(ctx)
            return

        layout = layout_for(ctx.cols, ctx.rows)
        if layout == "too_small":
            if key == "esc":
                ctx.quit(0)
            return

        on_detail = self._is_reading_detail(layout)
        if key == "o":
            target_pr = self._shown_detail_pr() if (on_detail or layout == "wide") else self._selected_pr()
            if target_pr is not None:
                self._open_url(target_pr.url, ctx)
            return

        if on_detail:
            self._handle_detail_key(key, layout, ctx)
        else:
            self._handle_list_key(key, layout, ctx)

    def _handle_detail_key(self, key: str, layout: LayoutMode, ctx: LoopContext) -> None:
        if key in ("esc", "left"):
            if layout == "narrow":
                self._narrow_page = "home"
                self._detail_pr = None
                self._detail_gone = False
            else:
                self._leave_wide_detail()
            return

        region = ctx.frame.region("detail")
        if key == "up":
            self._detail_scroll.step(-1, region)
        elif key == "down":
            self._detail_scroll.step(1, region)
        elif key == "page_up":
            self._detail_scroll.page(-1, region)
        elif key == "page_down":
            self._detail_scroll.page(1, region)
        elif key == "home":
            self._detail_scroll.to_start()
        elif key == "end":
            self._detail_scroll.to_end(region)

    def _handle_list_key(self, key: str, layout: LayoutMode, ctx: LoopContext) -> None:
        if key == "esc":
            ctx.quit(0)
            return

        region_id = "list" if layout == "wide" else "main"
        region = ctx.frame.region(region_id)

        if key in ("enter", "right"):
            if layout == "narrow":
                pr = self._selected_pr()
                if pr is not None:
                    self._narrow_page = "detail"
                    self._detail_pr = pr
                    self._detail_gone = False
                    self._detail_scroll.to_start()
            else:
                # MON §4: right column takes focus even with no PR (for quotas in P3).
                self._wide_focus = "detail"
                self._detail_pr = self._selected_pr()
                self._detail_gone = False
            return

        if not self._ordered_prs:
            if key == "up":
                self._list_scroll.step(-1, region)
            elif key == "down":
                self._list_scroll.step(1, region)
            elif key == "page_up":
                self._list_scroll.page(-1, region)
            elif key == "page_down":
                self._list_scroll.page(1, region)
            elif key == "home":
                self._list_scroll.to_start()
            elif key == "end":
                self._list_scroll.to_end(region)
            return

        cur_idx = self._selected_index()
        if key == "up":
            if cur_idx > 0:
                self._select_index(cur_idx - 1, layout=layout)
            elif layout == "narrow":
                # MON §4: Up on the first PR scrolls up toward quotas/banners one row at a time.
                self._list_scroll.step(-1, region)
        elif key == "down":
            cur_key = _pr_scroll_key(self._ordered_prs[cur_idx].id)
            if layout == "narrow" and self._list_scroll.is_key_below_viewport(cur_key):
                self._list_scroll.step(1, region)
            elif cur_idx < len(self._ordered_prs) - 1:
                self._select_index(cur_idx + 1, layout=layout)
            elif layout == "narrow":
                # Reveal trailing list note (e.g. "Showing the 30 most recently updated…") at end.
                self._list_scroll.step(1, region)
        elif key == "page_up":
            step = self._list_scroll.page_item_step(region)
            self._select_index(cur_idx - step, layout=layout)
        elif key == "page_down":
            step = self._list_scroll.page_item_step(region)
            self._select_index(cur_idx + step, layout=layout)
        elif key == "home":
            self._select_index(0, layout=layout)
            self._list_scroll.to_start()
        elif key == "end":
            self._select_index(len(self._ordered_prs) - 1, layout=layout)
            self._list_scroll.to_end(region)

    def build_pr_list_components(self, *, wide: bool, now: float) -> list[Component]:
        """Build the pull request list components (reused by P3 below quotas)."""
        if self._config_result.blocks_prs:
            return [Message(PRS_BLOCKED_MESSAGE)]

        items: list[Component] = []
        if self._pr_error is not None:
            gap = "row" if self._ordered_prs else "none"
            items.append(Message(self._pr_error, tone="danger", gap=gap, scroll_key="msg:pr_error"))

        if not self._ordered_prs:
            if self._pr_error is None:
                items.append(Message(EMPTY_MESSAGE if self._has_loaded else LOADING_MESSAGE))
            return items

        for group in self._groups:
            items.append(Heading(f"{group.owner} · {len(group.prs)}", scroll_key=f"heading:{group.owner.lower()}"))
            for pr in group.prs:
                selection: SelectionState = "off"
                if pr.id == self._selected_id:
                    if wide:
                        selection = "active" if self._wide_focus == "list" else "inactive"
                    elif self._narrow_selection_shown:
                        selection = "active"
                items.append(
                    PullRequestItem(
                        status=pr.checks.status,
                        number=pr.number,
                        title=pr.title,
                        repo=pr.repo,
                        ci_count=pr.checks.ci_count_text,
                        age=format_activity_age(pr.updated_at, now),
                        labels=tuple(Label(lbl.name, lbl.swatch_hex) for lbl in pr.labels),
                        total_labels=pr.total_labels,
                        draft=pr.is_draft,
                        selection=selection,
                        action="select_pr",
                        payload=pr.id,
                        scroll_key=_pr_scroll_key(pr.id),
                    )
                )

        if self._total_count > PR_LIMIT:
            items.append(
                Message(
                    f"Showing the {PR_LIMIT} most recently updated of {self._total_count}.",
                    scroll_key="msg:pr_cap",
                )
            )
        return items

    def build_detail_components(self, pr: PullRequest, *, wide: bool, gone: bool, now: float) -> list[Component]:
        """Build the pull request detail components (reused by P3 below quotas)."""
        items: list[Component] = []
        if wide:
            items.append(Heading(pr.repo_with_number, scroll_key=f"detail:heading:{pr.id}"))
        if gone:
            items.append(Message(DETAIL_GONE_MESSAGE, tone="warning", gap="row", scroll_key="detail:gone"))
        items.append(Title(pr.title))
        items.append(
            Metadata(
                state="Draft" if pr.is_draft else "Open",
                author=pr.author,
                age=format_activity_age(pr.updated_at, now),
                head=pr.head_ref,
                base=pr.base_ref,
                additions=pr.additions,
                deletions=pr.deletions,
                labels=tuple(Label(lbl.name, lbl.swatch_hex) for lbl in pr.labels),
                total_labels=pr.total_labels,
            )
        )
        items.append(
            Checks(
                status=pr.checks.status,
                passed=pr.checks.passed,
                failed=pr.checks.failed,
                pending=pr.checks.pending,
                cancelled=pr.checks.cancelled,
                skipped=pr.checks.skipped,
                failed_checks=tuple(CheckItem("failed", name) for name in pr.checks.failed_names),
                failed_more=pr.checks.failed_more,
                pending_checks=tuple(CheckItem("pending", name) for name in pr.checks.pending_names),
                pending_more=pr.checks.pending_more,
            )
        )
        items.append(Button("Open on GitHub", action="open_url", variant="primary", url=pr.url, payload=pr.url))
        items.append(Description(parse_markdown(pr.body)))
        return items

    def view(self, ctx: LoopContext) -> Page:
        if self._static_items is not None:
            return Page(
                header=Header(actions=[Button("Refresh", action="refresh", variant="secondary")]),
                narrow=Viewport(children=self._static_items, scroll=self._list_scroll, region_id="main"),
                wide=Columns(
                    left=Viewport(children=self._static_items, scroll=self._list_scroll, region_id="list"),
                    right=Viewport(children=self._static_detail_items, scroll=self._detail_scroll, region_id="detail"),
                    focus="list",
                ),
            )

        now = self._now_fn()
        layout = layout_for(ctx.cols, ctx.rows)
        is_wide = layout == "wide"
        banner = (
            Message(self._config_result.error, tone="warning", gap="row")
            if self._config_result.error is not None
            else None
        )
        footer = Message(self._footer_message, tone="warning") if self._footer_message else None

        if not is_wide and self._narrow_page == "detail" and self._detail_pr is not None:
            pr = self._detail_pr
            header = Header(
                repository=pr.repo_with_number,
                back=Button("Back", action="back", variant="secondary"),
            )
            detail_children = self.build_detail_components(pr, wide=False, gone=self._detail_gone, now=now)
            return Page(
                header=header,
                narrow=Viewport(children=detail_children, scroll=self._detail_scroll, region_id="detail"),
                footer=footer,
            )

        refresh_label = "Refreshing…" if self.is_refreshing else "Refresh"
        age_text = "" if self._config_result.blocks_prs else format_header_age(self._fetched_at, now, wide=is_wide)
        header = Header(
            age=age_text,
            actions=[Button(refresh_label, action="refresh", variant="secondary")],
        )

        if is_wide:
            left_children = self.build_pr_list_components(wide=True, now=now)
            shown_pr = self._shown_detail_pr()
            right_children = (
                self.build_detail_components(shown_pr, wide=True, gone=self._detail_gone, now=now)
                if shown_pr is not None
                else []
            )
            return Page(
                header=header,
                banner=banner,
                wide=Columns(
                    left=Viewport(children=left_children, scroll=self._list_scroll, region_id="list"),
                    right=Viewport(children=right_children, scroll=self._detail_scroll, region_id="detail"),
                    focus=self._wide_focus,
                ),
                footer=footer,
            )

        narrow_children = self.build_pr_list_components(wide=False, now=now)
        return Page(
            header=header,
            banner=banner,
            narrow=Viewport(children=narrow_children, scroll=self._list_scroll, region_id="main"),
            footer=footer,
        )


def run_monitor(*, wait_for_key: Callable[[], None] | None = None) -> int:
    """Start the Greenlight monitor screen."""
    return run_loop(MonitorApp(), wait_for_key=wait_for_key)
