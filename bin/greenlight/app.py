"""Greenlight monitor application composing the design system for pull requests and quotas."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from copy import copy
from dataclasses import dataclass, replace
from typing import Literal

from greenlight.browser import NO_BROWSER_MESSAGE, find_browser, is_web_url, open_url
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
from greenlight.gh import (
    GH_TIMEOUT_S,
    FetchResult,
    Repositories,
    active_gh_user,
    fetch_pull_requests,
    fetch_repositories,
)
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
from greenlight.quota_monitor import QuotaMonitor
from greenlight.quotas import EXPIRED, window_label
from greenlight.settings_io import SettingsQueue
from greenlight.settings_page import SettingsPage
from greenlight.store import PRS_FILENAME, SnapshotWriter, load_pr_snapshot, state_dir_from_env
from greenlight.ui import (
    AgentName,
    Button,
    CheckItem,
    Checks,
    Columns,
    Component,
    Description,
    FocusSide,
    FrameInfo,
    Header,
    Heading,
    Label,
    LayoutMode,
    Message,
    Metadata,
    Page,
    PullRequestItem,
    QuotaGauge,
    ScrollState,
    SelectionState,
    Title,
    Viewport,
    ViewportRegion,
    layout_for,
    quota_section,
)

EMPTY_MESSAGE = "No open pull request."
NO_AGENT_MESSAGE = "No agent found on this host."
LOADING_MESSAGE = "Loading…"
READ_AFTER_SETTINGS_MESSAGE = "Pull requests are read when Settings closes."
DETAIL_GONE_MESSAGE = "No longer in the list: merged, closed or filtered out."

PR_REFRESH_INTERVAL_S = 120.0
AGE_TICK_INTERVAL_S = 30.0
FOOTER_DURATION_S = 5.0


@dataclass(frozen=True)
class _FetchPayload:
    token: int
    result: FetchResult | None = None
    error: BaseException | None = None


@dataclass(frozen=True)
class _CachePayload:
    token: int
    filter_key: tuple[str, frozenset[str]]
    snapshot: PrSnapshot | None


def _filter_key(config: Config) -> tuple[str, frozenset[str]]:
    return (config.author.lower(), frozenset(item.lower() for item in config.exclude))


def _pr_scroll_key(pr_id: str) -> str:
    return f"pr:{pr_id}"


def _parse_task_token(key: str, prefix: str) -> int | None:
    if not key.startswith(prefix):
        return None
    suffix = key[len(prefix) :]
    if suffix.isdigit():
        return int(suffix)
    return None


class MonitorApp:
    """Greenlight monitor screen showing open pull requests, detail view, and refresh timers."""

    def __init__(
        self,
        *,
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
        self._env: Mapping[str, str] = os.environ if env is None else env
        self._now_fn: Callable[[], float] = time.time if now_fn is None else now_fn
        self._auto_fetch = auto_fetch
        self._gh_timeout = gh_timeout
        self._refresh_interval_s = refresh_interval_s
        self._age_interval_s = age_interval_s
        self._footer_duration_s = footer_duration_s

        self.process_tracker = ProcessTracker()
        self._state_dir = state_dir_from_env(self._env)
        self._snapshot_writer = SnapshotWriter(self._state_dir)
        self.quotas = QuotaMonitor(self._env, self._state_dir, self.process_tracker, self._now_fn)
        self._config_path = config_path_from_env(self._env) if config_result is None else None
        self._config_result = config_result or ConfigResult()
        self._refresh_on_open = False
        self._settings_queue = SettingsQueue(config_path_from_env(self._env))
        self.settings: SettingsPage | None = None
        self._deferred_refresh = False
        self._search_seq = 0

        self._list_scroll = ScrollState()
        self._detail_scroll = ScrollState()
        self._home_offset = 0
        self._detail_scroll_pr_id: str | None = None
        self._last_layout: LayoutMode = "narrow"
        self._last_non_small: Literal["narrow", "wide"] | None = None
        self._layout_dirty = True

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
        self._cache_token = 0
        self._forced_refreshing = refreshing
        self._description_cache: dict[str, tuple[str, Description]] = {}

        if initial_snapshot is not None:
            self._apply_snapshot(initial_snapshot, layout="narrow")
            if initial_error is not None:
                self._pr_error = initial_error

    def on_start(self, ctx: LoopContext) -> None:
        layout = layout_for(ctx.cols, ctx.rows)
        self._last_layout = layout
        if layout in ("narrow", "wide"):
            self._last_non_small = layout

        ctx.set_timer("age_tick", self._age_interval_s, repeat=True)
        if self._config_path is not None:
            path = self._config_path
            ctx.submit("config", lambda: load_config(path))
            return
        self._start_reads(ctx)

    def _start_reads(self, ctx: LoopContext) -> None:
        cfg = self._config_result.config
        if self._auto_fetch:
            self.quotas.configure(cfg, ctx)
        if self._refresh_on_open:
            self.quotas.refresh(ctx)
        if (
            not self._config_result.blocks_prs
            and not self._has_loaded
            and self._state_dir is not None
            and not self._env.get("GH_TOKEN")
            and not self._env.get("GITHUB_TOKEN")
        ):
            # Never hold the first frame for filesystem checks or `gh config get user` (MON §8).
            self._cache_token += 1
            cache_token = self._cache_token
            key = _filter_key(cfg)
            state_dir = self._state_dir
            author = cfg.author
            exclude = cfg.exclude
            env = self._env

            def _load_cache() -> _CachePayload:
                try:
                    has_cache = (state_dir / PRS_FILENAME).is_file()
                except OSError:
                    return _CachePayload(token=cache_token, filter_key=key, snapshot=None)
                if not has_cache:
                    return _CachePayload(token=cache_token, filter_key=key, snapshot=None)
                login = active_gh_user(self.process_tracker, env=env)
                kept = load_pr_snapshot(state_dir, author=author, exclude=exclude, active_login=login)
                return _CachePayload(token=cache_token, filter_key=key, snapshot=kept)

            ctx.submit(f"load_cache:{cache_token}", _load_cache)

        if not self._config_result.blocks_prs and self._auto_fetch:
            ctx.set_timer("pr_refresh", self._refresh_interval_s, repeat=True)
            self._refresh_prs(ctx)

    def on_stop(self) -> None:
        self.process_tracker.stop_all()
        previous = self._config_result
        for result in self._settings_queue.close():
            # A quit can overtake a successful save's notification.
            if result.blocks_prs or _filter_key(previous.config) != _filter_key(result.config):
                self._snapshot_writer.clear()
            self.quotas.retain_config(result.config)
            previous = result
        self._snapshot_writer.close()
        self.quotas.close()

    @property
    def is_refreshing(self) -> bool:
        return (
            self._config_path is not None
            or bool(self._settings_queue.pending)
            or self.quotas.busy
            or self._forced_refreshing
            or self._fetch_in_flight is not None
        )

    def apply_config(self, config_result: ConfigResult, ctx: LoopContext) -> None:
        """Apply newly loaded settings; re-sort in place or drop/restart PR fetch when filters changed."""
        prev_cfg = self._config_result.config
        prev_blocked = self._config_result.blocks_prs
        opening = self._config_path is not None
        self._config_path = None
        self._config_result = config_result
        if opening:
            self._layout_dirty = True
            self._start_reads(ctx)
            return
        new_cfg = config_result.config
        if self._auto_fetch and (prev_cfg.agents, prev_cfg.hide_agents) != (new_cfg.agents, new_cfg.hide_agents):
            self.quotas.configure(new_cfg, ctx)
        self._layout_dirty = True

        if config_result.blocks_prs:
            self._fetch_in_flight = None
            self._cache_token += 1
            self._clear_pr_list()
            self._deferred_refresh = False
            ctx.cancel_timer("pr_refresh")
            return

        filter_changed = _filter_key(prev_cfg) != _filter_key(new_cfg)
        if filter_changed or prev_blocked:
            # Drop any in-flight read or cache load started under previous author/exclude.
            self._fetch_in_flight = None
            self._cache_token += 1
            self._clear_pr_list()
            if self._auto_fetch:
                ctx.set_timer("pr_refresh", self._refresh_interval_s, repeat=True)
                self._refresh_prs(ctx)
        elif prev_cfg.order != new_cfg.order and self._raw_prs:
            self._regroup(layout=self._last_layout)

    def request_refresh(self, ctx: LoopContext) -> None:
        if self._config_path is not None:
            self._refresh_on_open = True
            return
        self.quotas.refresh(ctx)
        self._refresh_prs(ctx)

    def _refresh_prs(self, ctx: LoopContext) -> None:
        """Start a PR fetch or join one already running with the same author and exclude."""
        if self._config_result.blocks_prs:
            return
        if self.settings or self._settings_queue.pending:
            self._deferred_refresh = True
            return
        self._deferred_refresh = False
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
            try:
                res = fetch_pull_requests(
                    self.process_tracker,
                    author=author,
                    exclude=exclude,
                    env=self._env,
                    timeout=timeout,
                    now=self._now_fn(),
                )
            except Exception as exc:
                return _FetchPayload(token=token, error=exc)
            return _FetchPayload(token=token, result=res)

        ctx.submit(f"pr_fetch:{token}", _run)

    def _clear_pr_list(self) -> None:
        self._snapshot_writer.clear()
        self._wide_focus = "list"
        self._raw_prs = ()
        self._groups = ()
        self._ordered_prs = []
        self._pr_by_id = {}
        self._description_cache.clear()
        self._total_count = 0
        self._fetched_at = None
        self._has_loaded = False
        self._pr_error = None
        self._selected_id = None
        self._detail_pr = None
        self._detail_gone = False
        self._narrow_page = "home"
        self._detail_scroll_pr_id = None
        self._list_scroll.to_start()
        self._detail_scroll.to_start()
        self._layout_dirty = True

    def _effective_layout(self, layout: LayoutMode | None = None) -> Literal["narrow", "wide"]:
        if layout == "narrow" or layout == "wide":
            return layout
        return self._last_non_small or "narrow"

    def _is_reading_detail(self, layout: LayoutMode) -> bool:
        eff = self._effective_layout(layout)
        if eff == "narrow":
            return self._narrow_page == "detail" and self._detail_pr is not None
        return self._wide_focus == "detail"

    def _selected_pr(self) -> PullRequest | None:
        if self._selected_id is None:
            return self._ordered_prs[0] if self._ordered_prs else None
        return self._pr_by_id.get(self._selected_id)

    def _shown_detail_pr(self) -> PullRequest | None:
        if self._detail_pr is not None:
            return self._detail_pr
        return self._selected_pr()

    def _sync_detail_scroll_owner(self, pr: PullRequest | None) -> None:
        """Reset detail scroll whenever the displayed PR changes (MON §3, §4)."""
        new_id = pr.id if pr is not None else None
        if new_id != self._detail_scroll_pr_id:
            if self._detail_scroll_pr_id is not None or not self._on_quota(self._detail_scroll):
                self._detail_scroll.to_start()
            self._detail_scroll_pr_id = new_id

    @staticmethod
    def _on_quota(scroll: ScrollState) -> bool:
        return (scroll.anchor.key or "").startswith("quota:")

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

        # Reconcile detail view against the last usable layout (MON §4, §6).
        if reading_detail:
            if pinned_detail is not None:
                fresh = by_id.get(pinned_detail.id)
                if fresh is not None:
                    self._detail_pr = fresh
                    self._detail_gone = False
                else:
                    # Keep showing the removed PR under the gone warning until user leaves detail.
                    self._detail_gone = True
            else:
                # Wide detail already had focus before any PR arrived: pin the first available PR now.
                self._detail_pr = self._selected_pr()
                self._detail_gone = False
        else:
            self._detail_pr = None
            self._detail_gone = False

        # Prune cached descriptions for PRs no longer present or pinned.
        keep_ids = set(by_id)
        if self._detail_pr is not None:
            keep_ids.add(self._detail_pr.id)
        for cached_id in list(self._description_cache):
            if cached_id not in keep_ids:
                self._description_cache.pop(cached_id, None)

        self._sync_detail_scroll_owner(self._shown_detail_pr())
        self._layout_dirty = True

    def _apply_snapshot(self, snapshot: PrSnapshot, *, layout: LayoutMode, clear_error: bool = True) -> None:
        self._viewer_login = snapshot.viewer_login
        self._fetched_at = snapshot.fetched_at
        self._total_count = snapshot.total_count
        self._raw_prs = snapshot.prs
        self._has_loaded = True
        if clear_error:
            self._pr_error = None
        self._regroup(layout=layout)
        page = self.settings
        if page and (page.result is None or page.search or page.repositories.error):
            page.repositories = replace(page.repositories, names=self._known_repositories(), viewer=self._viewer_login)
            self._sync_settings()

    def _known_repositories(self) -> tuple[str, ...]:
        return tuple(f"{pr.owner}/{pr.repo}" for pr in self._raw_prs)

    def _scroll_for(self, region_id: str) -> ScrollState | None:
        if region_id == "settings" and self.settings:
            return self.settings.scroll
        if region_id in ("main", "list"):
            return self._shown_list_scroll()
        if region_id == "detail":
            return self._detail_scroll
        return None

    def _shown_list_scroll(self) -> ScrollState:
        """The list's scroll, but its own beside settings opened in the narrow layout, whose place Back restores."""
        if self.settings and self._last_non_small != "wide":
            return self.settings.list_scroll
        return self._list_scroll

    def _ensure_frame(self, ctx: LoopContext) -> FrameInfo:
        expected_layout = layout_for(ctx.cols, ctx.rows)
        if (
            self._layout_dirty
            or ctx.frame.layout != expected_layout
            or (expected_layout != "too_small" and not ctx.frame.regions)
        ):
            ctx.frame = self.view(ctx).measure_frame(ctx.cols, ctx.rows)
            self._layout_dirty = False
        return ctx.frame

    def _ensure_region(self, ctx: LoopContext, region_id: str) -> ViewportRegion | None:
        frame = self._ensure_frame(ctx)
        region = frame.region(region_id)
        if region is None:
            ctx.frame = self.view(ctx).measure_frame(ctx.cols, ctx.rows)
            self._layout_dirty = False
            region = ctx.frame.region(region_id)
        return region

    def _open_url(self, url: str, ctx: LoopContext) -> None:
        if not is_web_url(url):
            return
        if find_browser(env=self._env) is None:
            self._copy_instead(url, ctx)
            return
        env = self._env
        ctx.submit(f"open_browser:{url}", lambda: open_url(url, env=env))

    def _copy_instead(self, url: str, ctx: LoopContext) -> None:
        """No browser opened: a popup's links cannot be Ctrl+clicked in herdr, so give the link another way."""
        ctx.copy(url)
        self._footer_message = NO_BROWSER_MESSAGE
        self._layout_dirty = True
        ctx.set_timer("clear_footer", self._footer_duration_s, repeat=False)

    def _heading_for_first_in_group(self, pr: PullRequest) -> str | None:
        for group in self._groups:
            if group.prs and group.prs[0].id == pr.id:
                return f"heading:{group.owner.lower()}"
        return None

    def _select_index(self, new_index: int, *, layout: LayoutMode, mark_narrow_key: bool = True) -> None:
        if not self._ordered_prs:
            return
        clamped = max(0, min(new_index, len(self._ordered_prs) - 1))
        new_pr = self._ordered_prs[clamped]
        changed = new_pr.id != self._selected_id
        self._selected_id = new_pr.id
        if layout == "narrow" and mark_narrow_key:
            self._narrow_selection_shown = True
        self._list_scroll.reveal(_pr_scroll_key(new_pr.id), include_above=self._heading_for_first_in_group(new_pr))
        if changed:
            self._detail_pr = None
            self._detail_gone = False
            self._sync_detail_scroll_owner(new_pr)
        self._layout_dirty = True

    def _handle_resize(self, cols: int, rows: int) -> None:
        new_layout = layout_for(cols, rows)
        self._last_layout = new_layout
        self._layout_dirty = True
        if new_layout not in ("narrow", "wide"):
            return
        prev_non_small = self._last_non_small
        self._last_non_small = new_layout
        if prev_non_small is None or prev_non_small == new_layout:
            return

        if prev_non_small == "wide" and new_layout == "narrow":
            if self._on_quota(self._detail_scroll):
                if self._shown_detail_pr() is None or (self._wide_focus == "list" and not self._list_scroll.offset):
                    self._list_scroll, self._detail_scroll = self._detail_scroll, self._list_scroll
                elif self._wide_focus == "detail":
                    self._detail_scroll.to_start()
            # MON §3: going wide -> narrow shows detail when it had focus and there is one.
            shown = self._shown_detail_pr()
            if self._wide_focus == "detail" and shown is not None:
                self._narrow_page = "detail"
                self._detail_pr = shown
                self._sync_detail_scroll_owner(shown)
            else:
                self._narrow_page = "home"
                self._home_offset = self._list_scroll.offset
                self._detail_pr = None
                self._detail_gone = False
        elif prev_non_small == "narrow" and new_layout == "wide":
            if self._on_quota(self._list_scroll):
                if self._narrow_page == "home":
                    # The quota row being read goes on in the right column, whatever was read there before.
                    self._list_scroll, self._detail_scroll = self._detail_scroll, self._list_scroll
                self._list_scroll.to_start()
            elif self._narrow_page == "home" and self._home_offset and not self._list_scroll.offset:
                # Scrolled back up to the first quota, which has no row above it to anchor on.
                self._detail_scroll.to_start()
            if self._narrow_page == "detail" and self._detail_pr is not None:
                self._wide_focus = "detail"
                self._sync_detail_scroll_owner(self._detail_pr)
            else:
                self._wide_focus = "list"
                self._detail_pr = None
                self._detail_gone = False
                self._sync_detail_scroll_owner(self._shown_detail_pr())

    def on_event(self, event: Event, ctx: LoopContext) -> None:
        if isinstance(event, ResizeEvent):
            self._layout_dirty = True
            if not self.settings:
                self._handle_resize(event.cols, event.rows)
            return

        if isinstance(event, TimerEvent):
            if event.name.startswith("retry:"):
                self.quotas.timer(event.name, ctx)
            elif event.name == "pr_refresh":
                self._refresh_prs(ctx)
            elif event.name == "clear_footer":
                self._footer_message = None
                self._layout_dirty = True
            elif event.name == "age_tick":
                self._layout_dirty = True
            return

        if isinstance(event, TaskResult):
            self._handle_task_result(event, ctx)
            return

        if isinstance(event, MouseEvent):
            if event.kind in ("wheel_up", "wheel_down"):
                frame = self._ensure_frame(ctx)
                region = frame.region_at(event.row, event.col)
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

    def _sync_settings(self) -> None:
        page = self.settings
        if not page or page.result is None:
            return
        # A completed write may have picked up other edits. Replay only outstanding
        # intents over that new baseline, including a second tap on the same row.
        result = self._config_result
        for job in self._settings_queue.pending:
            if job.change and job.change.key not in result.invalid_keys:
                result = replace(result, config=job.change.preview(result.config))
        page.update(result, self.quotas.found)
        self._layout_dirty = True

    def _search_repositories(self, ctx: LoopContext) -> None:
        page = self.settings
        if not page or self._config_result.blocks_prs:
            return
        author = self._config_result.config.author
        self._search_seq += 1
        page.search = f"repositories:{self._search_seq}"
        ctx.submit(page.search, lambda: fetch_repositories(self.process_tracker, author, self._env, self._gh_timeout))

    def _settings_result(self, key: str, ctx: LoopContext) -> None:
        outcome = self._settings_queue.finish(key, ctx)
        if not outcome:
            return
        page = self.settings
        previous = self._config_result
        if outcome.result:
            self.apply_config(outcome.result, ctx)
        if page and (page.opening == key or page.result is not None):
            opening = page.opening == key
            if opening:
                page.version = outcome.version
                page.result = self._config_result
            if not self._settings_queue.pending:
                page.message = outcome.message
            author_changed = previous.config.author.lower() != self._config_result.config.author.lower()
            if opening or author_changed or previous.blocks_prs != self._config_result.blocks_prs:
                page.search = None
                if author_changed or previous.blocks_prs:
                    page.repositories = Repositories()
                    page.restored.clear()
                self._search_repositories(ctx)
            self._sync_settings()
        if self._deferred_refresh and not self.settings and not self._settings_queue.pending:
            self._refresh_prs(ctx)
        self._layout_dirty = True

    def _settings_action(self, key: str, ctx: LoopContext, target: str | None = None) -> None:
        if not self.settings:
            return
        if key in ("esc", "left", "back"):
            self.settings = None
            self._handle_resize(ctx.cols, ctx.rows)
            if self._deferred_refresh:
                self._refresh_prs(ctx)
            return
        region = self._ensure_region(ctx, "settings")
        change = self.settings.act(key, region, target)
        if change:
            self._settings_queue.submit(ctx, change)
        self._layout_dirty = True

    def _handle_task_result(self, event: TaskResult, ctx: LoopContext) -> None:
        if event.key.startswith("settings:"):
            self._settings_result(event.key, ctx)
            return
        if event.key.startswith("repositories:"):
            page = self.settings
            if page and page.search == event.key:
                page.search = None
                answer = event.value if not event.error else Repositories(error="gh failed: unexpected response")
                page.repositories = replace(page.repositories, error=answer.error) if answer.error else answer
                self._sync_settings()
            return
        if event.key == "config" and self._config_path is not None and not self._settings_queue.pending:
            self._config_path = None
            self._config_result = (
                event.value
                if not event.error
                else ConfigResult(error="config.json could not be read.", blocks_prs=True)
            )
            self._layout_dirty = True
            self._start_reads(ctx)
            return
        if event.key.startswith(("discover:", "quota:")):
            self.quotas.result(event, ctx)
            if event.key.startswith("discover:"):
                self._sync_settings()
            self._layout_dirty = True
            return
        if event.key.startswith("open_browser:"):
            if event.error is not None or event.value is False:
                self._copy_instead(event.key.removeprefix("open_browser:"), ctx)
            return

        if event.key == "load_cache" or event.key.startswith("load_cache:"):
            if event.error is not None or self._has_loaded or self._config_result.blocks_prs:
                return
            payload = event.value
            if not isinstance(payload, _CachePayload):
                return
            if payload.token != self._cache_token:
                return
            if payload.filter_key != _filter_key(self._config_result.config):
                return
            if payload.snapshot is not None:
                self._apply_snapshot(payload.snapshot, layout=self._last_layout, clear_error=False)
            return

        if event.key != "pr_fetch" and not event.key.startswith("pr_fetch:"):
            return

        key_token = _parse_task_token(event.key, "pr_fetch:")
        payload = event.value if isinstance(event.value, _FetchPayload) else None
        token = payload.token if payload is not None else key_token

        # Reject stale outcomes (including worker exceptions) before mutating any state (MON §8).
        if token is None or self._fetch_in_flight is None or token != self._fetch_in_flight[0]:
            return
        self._fetch_in_flight = None

        err = event.error if event.error is not None else (payload.error if payload is not None else None)
        if err is not None:
            self._pr_error = f"gh failed: {err}"
            self._layout_dirty = True
            return

        if payload is None or payload.result is None:
            return
        res = payload.result
        if res.cancelled:
            return
        if res.snapshot is not None:
            # Show immediately on the event loop; persist asynchronously off-thread (MON §8).
            self._apply_snapshot(res.snapshot, layout=self._last_layout)
            self._snapshot_writer.schedule(res.snapshot)
        elif res.error is not None:
            self._pr_error = res.error
            self._layout_dirty = True

    def _handle_target(self, event: TargetEvent, ctx: LoopContext) -> None:
        action = event.target.action
        layout = layout_for(ctx.cols, ctx.rows)

        if self.settings and action != "select_pr":
            self._settings_action(action, ctx, event.target.payload)
            return
        if self.settings:
            # A pull request of the list beside the settings: close them, then show it.
            shown = self._shown_list_scroll()
            self._settings_action("back", ctx)
            self._list_scroll = shown
        if action == "settings":
            self._handle_key("s", ctx)
            return
        if action == "refresh":
            self.request_refresh(ctx)
            return
        if action == "back":
            self._leave_narrow_detail()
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
                self._sync_detail_scroll_owner(self._detail_pr)
                self._layout_dirty = True
            elif side == "list":
                self._leave_wide_detail()
            return
        if action == "select_pr":
            pr_id = event.target.payload
            if isinstance(pr_id, str) and pr_id in self._pr_by_id:
                pr = self._pr_by_id[pr_id]
                self._selected_id = pr_id
                if layout == "narrow":
                    self._narrow_page = "detail"
                    self._detail_pr = pr
                    self._detail_gone = False
                    self._detail_scroll.to_start()
                    self._detail_scroll_pr_id = pr.id
                    self._layout_dirty = True
                elif layout == "wide":
                    self._wide_focus = "list"
                    self._detail_pr = None
                    self._detail_gone = False
                    self._sync_detail_scroll_owner(pr)
                    self._layout_dirty = True

    def _leave_narrow_detail(self) -> None:
        self._narrow_page = "home"
        self._detail_pr = None
        self._detail_gone = False
        self._sync_detail_scroll_owner(None)
        self._layout_dirty = True

    def _leave_wide_detail(self) -> None:
        self._wide_focus = "list"
        self._detail_gone = False
        self._detail_pr = None
        self._sync_detail_scroll_owner(self._shown_detail_pr())
        self._layout_dirty = True

    def _handle_key(self, key: str, ctx: LoopContext) -> None:
        if key in ("q", "ctrl+c"):
            ctx.quit(0)
            return
        layout = layout_for(ctx.cols, ctx.rows)
        if layout == "too_small":
            if key == "esc":
                ctx.quit(0)
            return
        if self.settings:
            self._settings_action(key, ctx)
            return
        if key == "s":
            opening = self._settings_queue.submit(ctx)
            known = self._known_repositories()
            self.settings = SettingsPage(opening, repositories=Repositories(known, self._viewer_login))
            if not self._on_quota(self._list_scroll):
                self.settings.list_scroll = copy(self._list_scroll)
            self._layout_dirty = True
            return
        if key == "r":
            self.request_refresh(ctx)
            return

        if self._settings_queue.changing_filters:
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
                self._leave_narrow_detail()
            else:
                self._leave_wide_detail()
            return

        region = self._ensure_region(ctx, "detail")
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

        if key in ("enter", "right"):
            if layout == "narrow":
                pr = self._selected_pr()
                if pr is not None:
                    self._narrow_page = "detail"
                    self._detail_pr = pr
                    self._detail_gone = False
                    self._detail_scroll.to_start()
                    self._detail_scroll_pr_id = pr.id
                    self._layout_dirty = True
            else:
                # MON §4: right column takes focus even with no PR (for quotas).
                self._wide_focus = "detail"
                self._detail_pr = self._selected_pr()
                self._detail_gone = False
                self._sync_detail_scroll_owner(self._detail_pr)
                self._layout_dirty = True
            return

        region_id = "list" if layout == "wide" else "main"
        region = self._ensure_region(ctx, region_id)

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

    def _description_for(self, pr: PullRequest) -> Description:
        cached = self._description_cache.get(pr.id)
        if cached is not None and cached[0] == pr.body:
            return cached[1]
        desc = Description(parse_markdown(pr.body), scroll_key=f"detail:{pr.id}:description")
        self._description_cache[pr.id] = (pr.body, desc)
        return desc

    def build_pr_list_components(self, *, wide: bool, now: float) -> list[Component]:
        """Build the pull request list components."""
        if self._config_result.blocks_prs:
            return [Message(PRS_BLOCKED_MESSAGE)]

        items: list[Component] = []
        if self._pr_error is not None:
            gap = "row" if self._ordered_prs else "none"
            items.append(Message(self._pr_error, tone="danger", gap=gap, scroll_key="msg:pr_error"))

        if not self._ordered_prs:
            if self._pr_error is None:
                deferred = self.settings and self._deferred_refresh and self._fetch_in_flight is None
                waiting = READ_AFTER_SETTINGS_MESSAGE if deferred else LOADING_MESSAGE
                items.append(Message(EMPTY_MESSAGE if self._has_loaded else waiting))
            return items

        for group in self._groups:
            items.append(Heading(f"{group.owner} · {len(group.prs)}", scroll_key=f"heading:{group.owner.lower()}"))
            for pr in group.prs:
                selection: SelectionState = "off"
                if pr.id == self._selected_id:
                    if wide:
                        selection = "active" if self._wide_focus == "list" and not self.settings else "inactive"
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
                        failed=pr.checks.failed,
                        pending=pr.checks.pending,
                        skipped=pr.checks.skipped,
                        cancelled=pr.checks.cancelled,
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
        """Build the pull request detail components with stable section keys."""
        items: list[Component] = []
        if wide:
            items.append(Heading(pr.repo_with_number, scroll_key=f"detail:{pr.id}:heading"))
        if gone:
            items.append(Message(DETAIL_GONE_MESSAGE, tone="warning", gap="row", scroll_key=f"detail:{pr.id}:gone"))
        items.append(Title(pr.title, scroll_key=f"detail:{pr.id}:title"))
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
                scroll_key=f"detail:{pr.id}:metadata",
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
                scroll_key=f"detail:{pr.id}:checks",
            )
        )
        items.append(
            Button(
                "Open on GitHub",
                action="open_url",
                variant="primary",
                url=pr.url,
                payload=pr.url,
                scroll_key=f"detail:{pr.id}:button",
            )
        )
        items.append(self._description_for(pr))
        return items

    def build_quota_components(self, now: float) -> list[Component]:
        if self.quotas.agents is None:
            return []
        rows: list[AgentName | QuotaGauge | Message] = []
        for agent in self.quotas.agents:
            key = f"quota:{agent.type}:{agent.command}"
            rows.append(AgentName(agent.name, key))
            reading = self.quotas.readings.get(agent)
            message = LOADING_MESSAGE
            if reading:
                answer = reading.answer
                message = answer.message
                if answer.status == "failed" and reading.read_at is not None:
                    message += " · last reading " + format_header_age(reading.read_at, now, wide=False)
                for window in answer.windows:
                    reset = window.reset_text(now)
                    tone = "stale" if answer.status == "failed" else window.tone(self._config_result.config.threshold)
                    rows.append(
                        QuotaGauge(
                            window_label(window.length),
                            window.used,
                            window.percent,
                            window.pace(now),
                            reset,
                            tone,
                            reset == EXPIRED,
                            f"{key}:{window.slot}",
                        )
                    )
            if message:
                rows.append(Message(message, indent="agent", scroll_key=f"{key}:message"))
        return quota_section(rows or [Message(NO_AGENT_MESSAGE, scroll_key="quota:empty")])

    def view(self, ctx: LoopContext) -> Page:
        now = self._now_fn()
        layout = layout_for(ctx.cols, ctx.rows)
        if self.settings:
            self._layout_dirty = False
            if layout != "wide":
                return self.settings.view()
            if self._settings_queue.changing_filters:
                # Not the old list, whose pull requests could be tapped: a failed save brings it back as it was.
                waiting = Viewport(children=[Message(READ_AFTER_SETTINGS_MESSAGE)], region_id="loading")
                return self.settings.view((Header(), waiting))
            header = Header(age=format_header_age(self._fetched_at, now, wide=True))
            children = self.build_pr_list_components(wide=True, now=now)
            left = Viewport(children=children, scroll=self._shown_list_scroll(), region_id="list")
            return self.settings.view((header, left))
        if layout in ("narrow", "wide"):
            self._last_non_small = layout
        self._layout_dirty = False
        is_wide = layout == "wide"
        banner = (
            Message(self._config_result.error, tone="warning", gap="row")
            if self._config_result.error is not None
            else None
        )
        footer = Message(self._footer_message, tone="warning") if self._footer_message else None

        changing_filters = self._settings_queue.changing_filters
        if not changing_filters and not is_wide and self._narrow_page == "detail" and self._detail_pr is not None:
            pr = self._detail_pr
            self._sync_detail_scroll_owner(pr)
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
        hide_age = changing_filters or self._config_result.blocks_prs
        age_text = "" if hide_age else format_header_age(self._fetched_at, now, wide=is_wide)
        header = Header(
            age=age_text,
            actions=[
                Button("Settings", action="settings", variant="secondary"),
                Button(refresh_label, action="refresh", variant="secondary"),
            ],
        )

        if changing_filters:
            # Back can beat the save notification. Keep the old scroll and detail
            # untouched for a failed save, but never flash a newly excluded PR.
            loading = Viewport(children=[Message(LOADING_MESSAGE)], region_id="loading")
            quotas = Viewport(children=self.build_quota_components(now), region_id="quotas")
            if is_wide:
                wide = Columns(left=loading, right=quotas, focus="list")
                return Page(header=header, banner=banner, wide=wide, footer=footer)
            narrow = Viewport(children=[*quotas.children, *loading.children], region_id="loading")
            return Page(header=header, banner=banner, narrow=narrow, footer=footer)

        if is_wide:
            left_children = self.build_pr_list_components(wide=True, now=now)
            shown_pr = self._shown_detail_pr()
            self._sync_detail_scroll_owner(shown_pr)
            right_children = self.build_quota_components(now) + (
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

        narrow_children = self.build_quota_components(now) + self.build_pr_list_components(wide=False, now=now)
        return Page(
            header=header,
            banner=banner,
            narrow=Viewport(children=narrow_children, scroll=self._list_scroll, region_id="main"),
            footer=footer,
        )


def run_monitor(*, wait_for_key: Callable[[], None] | None = None) -> int:
    """Start the Greenlight monitor screen."""
    return run_loop(MonitorApp(), wait_for_key=wait_for_key)
