"""Settings controls and edits. Each edit describes what the user saw and requested."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any, Literal

from greenlight.config import MAX_EXCLUDE, Config, ConfigResult, is_valid_exclude_entry, validate_config_data
from greenlight.prs import sorted_owners

LIMIT_MESSAGE = "100 are left out already. Edit config.json to change more."
WRITE_ERROR = "config.json could not be written."


@dataclass(frozen=True)
class Change:
    key: Literal["threshold", "order", "hide_agents", "exclude"]
    name: str = ""
    include: bool = True
    order: tuple[str, ...] = ()
    percent: int = 0
    swap: tuple[int, int] | None = None

    def value(self, current, exclude=()):
        if self.key == "threshold":
            return self.percent
        if self.key == "order":
            order = list(self.order)
            if self.swap:
                i, j = self.swap
                order[i], order[j] = order[j], order[i]
            shown = {name.lower() for name in order}
            for entry in (*current, *exclude):
                owner = entry.partition("/")[0]
                if owner.lower() not in shown:
                    order.append(owner)
                    shown.add(owner.lower())
            return order
        matches = self.name.lower()
        if self.include:
            return [name for name in current if name.lower() != matches]
        if any(name.lower() == matches for name in current):
            return list(current)
        return [*current, self.name]

    def apply(self, data: dict[str, Any]) -> dict[str, Any]:
        before = validate_config_data(data)
        if self.key in before.invalid_keys or (self.key in ("order", "exclude") and before.blocks_prs):
            raise ValueError(WRITE_ERROR)
        value = self.value(data.get(self.key, []), before.config.exclude)
        if self.key == "exclude" and len({name.lower() for name in value}) > MAX_EXCLUDE:
            raise ValueError(LIMIT_MESSAGE)
        return {**data, self.key: value}

    def preview(self, config: Config) -> Config:
        value = self.value(getattr(config, self.key), config.exclude)
        if self.key == "exclude" and len(value) > MAX_EXCLUDE:
            return config
        return replace(config, **{self.key: value if self.key == "threshold" else tuple(value)})


@dataclass(frozen=True)
class Control:
    kind: Literal["agent", "threshold", "account", "repository"]
    name: str
    checked: bool = True
    less: Change | None = None
    more: Change | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.name.lower()}"

    def change(self, action: str) -> Change | None:
        if action == "-":
            return self.less
        if action == "+":
            return self.more
        if action in ("enter", "space") and self.kind != "threshold":
            return Change("hide_agents" if self.kind == "agent" else "exclude", self.name, not self.checked)
        return None


def controls(result: ConfigResult, agents: Iterable[str], repositories: Iterable[str], viewer: str) -> list[Control]:
    cfg = result.config
    invalid = result.invalid_keys
    rows = []
    if result.error and not invalid:
        return rows
    if "hide_agents" not in invalid:
        rows.extend(Control("agent", name, name not in cfg.hide_agents) for name in agents)
    if "threshold" not in invalid:
        n = cfg.threshold
        rows.append(
            Control(
                "threshold",
                "",
                less=Change("threshold", percent=(n - 1) // 5 * 5) if n > 50 else None,
                more=Change("threshold", percent=(n // 5 + 1) * 5) if n < 100 else None,
            )
        )
    if result.blocks_prs:
        return rows

    names: dict[str, str] = {}
    repos: dict[str, dict[str, str]] = {}
    for entry in (*repositories, *cfg.order, *cfg.exclude):
        if not is_valid_exclude_entry(entry):
            continue
        owner, _, repo = entry.partition("/")
        login = owner.lower()
        names.setdefault(login, owner)
        if repo:
            repos.setdefault(login, {}).setdefault(repo.lower(), repo)
    keys = sorted_owners(names, viewer, cfg.order)
    owners = tuple(names[key] for key in keys)
    excluded = {entry.lower() for entry in cfg.exclude}

    def move(i: int, j: int) -> Change | None:
        if "order" in invalid or not 0 <= j < len(owners):
            return None
        # Share the displayed order across rows. Only the chosen arrow needs a copy.
        return Change("order", order=owners, swap=(i, j))

    for i, key in enumerate(keys):
        owner = names[key]
        rows.append(Control("account", owner, key not in excluded, move(i, i - 1), move(i, i + 1)))
        if key not in excluded:
            for repo in sorted(repos.get(key, {}).values(), key=str.lower):
                name = f"{owner}/{repo}"
                rows.append(Control("repository", name, name.lower() not in excluded))
    return rows
