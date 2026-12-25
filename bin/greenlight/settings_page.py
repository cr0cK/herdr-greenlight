"""One opening of Settings, with its own selection, scroll and repository search."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from greenlight.config import BUILTINS, ConfigResult
from greenlight.gh import Repositories
from greenlight.settings import Change, Control, controls
from greenlight.ui import (
    MINUS_SIGN,
    Button,
    Columns,
    Component,
    Header,
    Heading,
    Message,
    Page,
    ScrollState,
    Setting,
    Settings,
    Threshold,
    Toggle,
    Viewport,
    ViewportRegion,
)


@dataclass
class SettingsPage:
    opening: str
    version: str = ""
    result: ConfigResult | None = None
    repositories: Repositories = field(default_factory=Repositories)
    search: str | None = None
    restored: set[str] = field(default_factory=set)
    message: str | None = None
    scroll: ScrollState = field(default_factory=ScrollState)
    list_scroll: ScrollState = field(default_factory=ScrollState)
    selected: str | None = None
    keyboard: bool = False
    rows: list[Control] = field(default_factory=list)
    found: tuple[str, ...] | None = None

    def update(self, result: ConfigResult, found: tuple[str, ...] | None) -> None:
        first_discovery = self.found is None and found is not None
        self.result = result
        self.found = found
        previous = next((i for i, row in enumerate(self.rows) if row.key == self.selected), 0)
        self.rows = controls(
            result, found or (), (*self.repositories.names, *sorted(self.restored)), self.repositories.viewer
        )
        if not self.rows:
            self.selected = None
        elif not self.keyboard and (self.selected is None or first_discovery):
            self.selected = self.rows[0].key
        elif not any(row.key == self.selected for row in self.rows):
            self.selected = self.rows[min(previous, len(self.rows) - 1)].key

    def act(self, key: str, region: ViewportRegion | None, target: str | None = None) -> Change | None:
        if key not in ("up", "down", "page_up", "page_down", "home", "end", "enter", "space", "+", "-"):
            return None
        if not self.rows:
            if key == "home":
                self.scroll.to_start()
            elif key == "end":
                self.scroll.to_end(region)
            elif key in ("page_up", "page_down"):
                self.scroll.page(-1 if key == "page_up" else 1, region)
            elif key in ("up", "down"):
                self.scroll.step(-1 if key == "up" else 1, region)
            return None

        keys = [row.key for row in self.rows]
        if target is not None and target not in keys:
            return None
        self.keyboard = target is None
        index = keys.index(target or self.selected)
        step = self.scroll.page_item_step(region, item_rows=Setting.ROWS)
        last = len(keys) - 1
        if key in ("up", "down", "page_up", "page_down", "home", "end"):
            if key == "down" and (index == last or self.scroll.is_key_below_viewport(keys[index])):
                self.scroll.step(1, region)
                return None
            if key == "up" and not index:
                self.scroll.step(-1, region)
                return None
            destination = {
                "up": index - 1,
                "down": index + 1,
                "page_up": index - step,
                "page_down": index + step,
                "home": 0,
                "end": last,
            }[key]
            index = max(0, min(last, destination))
        row = self.rows[index]
        self.selected = row.key
        if key == "home":
            self.scroll.to_start()
        elif key == "end":
            self.scroll.to_end(region)
        elif self.keyboard or key in ("+", "-"):
            self.scroll.reveal(row.key)
        change = row.change(key)
        if change and self.result:
            self.message = None
            # Keep even a file-only name available for a second tap to undo the first.
            if change.key == "exclude" and change.include:
                self.restored.add(row.name)
            self.update(replace(self.result, config=change.preview(self.result.config)), self.found)
        return change

    def _children(self, *, wide: bool) -> list[Component]:
        if not self.result:
            return [Message("Loading…")]
        invalid = self.result.invalid_keys
        if self.result.error and not invalid:
            return [Message(self.result.error, tone="warning")]

        children: list[Component] = [Heading("Agents", scroll_key="agents")]

        def warning(key: str) -> None:
            children.append(
                Message(f"config.json: {key} is not valid.", tone="warning", gap="row", scroll_key=f"invalid:{key}")
            )

        def setting(row: Control) -> Setting:
            def adjustment(label: str, action: str, change: Change | None) -> Button | None:
                if change is None:
                    return None
                return Button(label, action, variant="secondary", size="adjustment", payload=row.key)

            if row.kind == "threshold":
                less, more = MINUS_SIGN, "+"
                control = Threshold(self.result.config.threshold)
            else:
                less, more = "↑", "↓"
                label = BUILTINS[row.name] if row.kind == "agent" else row.name.split("/")[-1]
                control = Toggle(label, row.kind, row.checked, action="space")
            selected = row.key == self.selected and (wide or self.keyboard)
            return Setting(control, row.key, selected, adjustment(less, "-", row.less), adjustment(more, "+", row.more))

        if "hide_agents" in invalid:
            warning("hide_agents")
        elif not self.found:
            children.append(Message("Loading…" if self.found is None else "No agent found on this host.", gap="row"))
        children.extend(setting(row) for row in self.rows if row.kind in ("agent", "threshold"))
        if "threshold" in invalid:
            warning("threshold")
        if "agents" in invalid:
            warning("agents")

        children.append(Heading("Accounts and repositories", scroll_key="accounts"))
        if self.result.blocks_prs:
            warning("author" if "author" in invalid else "exclude")
            return children
        if "order" in invalid:
            warning("order")
        accounts = [setting(row) for row in self.rows if row.kind in ("account", "repository")]
        children.extend(accounts)
        if self.search:
            children.append(Message("Loading…"))
        elif self.repositories.error:
            children.append(Message(self.repositories.error, tone="danger"))
        elif not accounts:
            children.append(Message("No open pull request."))
        return children

    def view(self, beside: tuple[Header, Viewport] | None = None) -> Page:
        """Draw the page alone, or in the right column with the list's header and viewport beside it."""
        header = Header(page="Settings", version=self.version, back=Button("Back", action="back", variant="secondary"))
        banner = Message(self.message, tone="warning", gap="row") if self.message else None
        body = Settings(children=self._children(wide=beside is not None), scroll=self.scroll, region_id="settings")
        if beside is None:
            return Page(header=header, banner=banner, body=body)
        left_header, left = beside
        return Page(
            header=left_header,
            right_header=header,
            banner=banner,
            wide=Columns(left=left, right=body, focus="detail"),
        )
