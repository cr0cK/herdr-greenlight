"""Configuration file validation and loading for config.json (MON §9)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_AUTHOR = "@me"
MAX_EXCLUDE = 100

# MON §9: letters, digits and single `-` inside, 39 characters at most.
_ACCOUNT_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
# MON §9: letters, digits, `.`, `_` and `-`.
_REPO_RE = re.compile(r"[A-Za-z0-9._-]+")

ERR_INVALID_JSON = "config.json is not valid JSON."
ERR_UNREADABLE = "config.json could not be read."
PRS_BLOCKED_MESSAGE = "Pull requests are not read. Fix config.json, then open Greenlight again."


def is_valid_account(name: str) -> bool:
    """Return True if `name` is a valid GitHub account or organization login."""
    return bool(_ACCOUNT_RE.fullmatch(name))


def is_valid_author(value: Any) -> bool:
    """Return True if `value` is `@me` or a valid GitHub account login."""
    if not isinstance(value, str):
        return False
    return value == DEFAULT_AUTHOR or is_valid_account(value)


def is_valid_exclude_entry(value: Any) -> bool:
    """Return True if `value` is a valid `owner` or `owner/name` exclusion."""
    if not isinstance(value, str):
        return False
    if "/" not in value:
        return is_valid_account(value)
    parts = value.split("/")
    if len(parts) != 2:
        return False
    owner, repo = parts
    return is_valid_account(owner) and bool(_REPO_RE.fullmatch(repo)) and repo not in (".", "..")


def _dedupe_case_insensitive(items: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return tuple(out)


@dataclass(frozen=True)
class Config:
    """Validated user settings for the current plan (P3/P4 extend with quota/settings keys)."""

    author: str = DEFAULT_AUTHOR
    order: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConfigResult:
    """Outcome of parsing config.json, with first validation error and PR read gate."""

    config: Config = Config()
    error: str | None = None
    blocks_prs: bool = False
    invalid_keys: frozenset[str] = frozenset()


def validate_config_data(data: Any) -> ConfigResult:
    """Validate a decoded JSON value against MON §9 rules (table order: author, order, exclude)."""
    if not isinstance(data, dict):
        return ConfigResult(config=Config(), error=ERR_INVALID_JSON, blocks_prs=True)

    invalid: list[str] = []
    author = DEFAULT_AUTHOR
    order: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    if "author" in data:
        raw_author = data["author"]
        if is_valid_author(raw_author):
            author = raw_author
        else:
            invalid.append("author")

    if "order" in data:
        raw_order = data["order"]
        if isinstance(raw_order, list) and all(isinstance(v, str) and is_valid_account(v) for v in raw_order):
            order = _dedupe_case_insensitive(raw_order)
        else:
            invalid.append("order")

    if "exclude" in data:
        raw_exclude = data["exclude"]
        if isinstance(raw_exclude, list) and all(is_valid_exclude_entry(v) for v in raw_exclude):
            deduped = _dedupe_case_insensitive(raw_exclude)
            if len(deduped) <= MAX_EXCLUDE:
                exclude = deduped
            else:
                invalid.append("exclude")
        else:
            invalid.append("exclude")

    invalid_set = frozenset(invalid)
    blocks_prs = bool(invalid_set & {"author", "exclude"})
    error = f"config.json: {invalid[0]} is not valid." if invalid else None
    return ConfigResult(
        config=Config(author=author, order=order, exclude=exclude),
        error=error,
        blocks_prs=blocks_prs,
        invalid_keys=invalid_set,
    )


def parse_config_text(text: str) -> ConfigResult:
    """Parse and validate raw JSON text from config.json."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return ConfigResult(config=Config(), error=ERR_INVALID_JSON, blocks_prs=True)
    return validate_config_data(data)


def config_path_from_env(env: dict[str, str] | os._Environ[str] | None = None) -> Path | None:
    """Return `<HERDR_PLUGIN_CONFIG_DIR>/config.json` or None when unset."""
    mapping = os.environ if env is None else env
    raw = mapping.get("HERDR_PLUGIN_CONFIG_DIR", "").strip()
    if not raw:
        return None
    return Path(raw) / "config.json"


def load_config(path: Path | None) -> ConfigResult:
    """Read and validate `config.json`; missing file or unset dir yields defaults."""
    if path is None:
        return ConfigResult()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ConfigResult()
    except UnicodeDecodeError:
        return ConfigResult(config=Config(), error=ERR_INVALID_JSON, blocks_prs=True)
    except OSError:
        return ConfigResult(config=Config(), error=ERR_UNREADABLE, blocks_prs=True)
    return parse_config_text(text)
