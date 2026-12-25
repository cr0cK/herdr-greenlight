"""Tests for config.json parsing and validation rules (MON §9)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from greenlight.config import (
    DEFAULT_AUTHOR,
    ERR_INVALID_JSON,
    ERR_UNREADABLE,
    load_config,
    parse_config_text,
)


def test_config_invalid_json(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text("{not valid json", encoding="utf-8")
    res = load_config(path)
    assert res.error == ERR_INVALID_JSON
    assert res.blocks_prs is True


def test_config_json_list(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text('["avery", "acme"]', encoding="utf-8")
    res = load_config(path)
    assert res.error == ERR_INVALID_JSON
    assert res.blocks_prs is True

    scalar = parse_config_text("42")
    assert scalar.error == ERR_INVALID_JSON
    assert scalar.blocks_prs is True


def test_config_unreadable_file(tmp_path: Path):
    as_dir = tmp_path / "config.json"
    as_dir.mkdir()
    res = load_config(as_dir)
    assert res.error == ERR_UNREADABLE
    assert res.blocks_prs is True

    if os.geteuid() != 0:
        unreadable = tmp_path / "locked.json"
        unreadable.write_text("{}", encoding="utf-8")
        unreadable.chmod(0o000)
        try:
            res2 = load_config(unreadable)
            assert res2.error == ERR_UNREADABLE
            assert res2.blocks_prs is True
        finally:
            unreadable.chmod(0o600)


def test_config_defaults_and_unknown_keys_ignored(tmp_path: Path):
    assert load_config(None).error is None
    assert load_config(tmp_path / "missing.json").config.author == DEFAULT_AUTHOR

    res = parse_config_text(json.dumps({"future_key": 123, "another": ["x"]}))
    assert res.error is None
    assert res.blocks_prs is False
    assert res.config.author == "@me"
    assert res.config.order == ()
    assert res.config.exclude == ()


def test_config_author_validation():
    assert parse_config_text(json.dumps({"author": "@me"})).error is None
    assert parse_config_text(json.dumps({"author": "a"})).error is None
    assert parse_config_text(json.dumps({"author": "a" * 39})).error is None
    assert parse_config_text(json.dumps({"author": "avery-dev-1"})).error is None

    for bad in ("", "a" * 40, "-avery", "avery-", "a--b", "avery/reed", "av ery", "@other", 42, None, []):
        res = parse_config_text(json.dumps({"author": bad}))
        assert res.error == "config.json: author is not valid.", f"expected invalid for {bad!r}"
        assert res.blocks_prs is True


def test_config_order_validation_and_dedupe():
    res = parse_config_text(json.dumps({"order": ["Acme", "avery", "acme", "AVERY"]}))
    assert res.error is None
    assert res.blocks_prs is False
    assert res.config.order == ("Acme", "avery")

    # Invalid order falls back to default and does NOT block PR reading.
    for bad in ("acme", ["@me"], ["acme/twill"], ["bad--name"], [123]):
        res = parse_config_text(json.dumps({"order": bad}))
        assert res.error == "config.json: order is not valid.", f"expected invalid for {bad!r}"
        assert res.blocks_prs is False
        assert res.config.order == ()

    # First invalid key in table order (author, order, exclude) wins.
    both = parse_config_text(json.dumps({"exclude": "bad", "order": "bad"}))
    assert both.error == "config.json: order is not valid."
    assert both.blocks_prs is True


def test_config_exclude_validation_and_limit():
    res = parse_config_text(json.dumps({"exclude": ["Orbit", "avery/reed.py", "orbit", "AVERY/REED.PY"]}))
    assert res.error is None
    assert res.blocks_prs is False
    assert res.config.exclude == ("Orbit", "avery/reed.py")

    # 100 unique entries are valid; 101st fails and blocks PR reading.
    hundred = [f"acme/repo-{i}" for i in range(100)]
    assert parse_config_text(json.dumps({"exclude": hundred})).error is None
    over = parse_config_text(json.dumps({"exclude": [*hundred, "acme/repo-100"]}))
    assert over.error == "config.json: exclude is not valid."
    assert over.blocks_prs is True

    for bad in (
        "orbit",
        ["@me"],
        ["acme/"],
        ["/repo"],
        ["acme/a/b"],
        ["acme/.."],
        ["bad--owner/r"],
        ["acme/bad space"],
        ["orbit\n"],
        ["acme/repo\n"],
    ):
        res = parse_config_text(json.dumps({"exclude": bad}))
        assert res.error == "config.json: exclude is not valid.", f"expected invalid for {bad!r}"
        assert res.blocks_prs is True


def test_config_rejects_trailing_newlines():
    # regexes must use fullmatch so a final newline is never accepted.
    res_author = parse_config_text(json.dumps({"author": "avery\n"}))
    assert res_author.error == "config.json: author is not valid."
    assert res_author.blocks_prs is True

    res_order = parse_config_text(json.dumps({"order": ["acme\n"]}))
    assert res_order.error == "config.json: order is not valid."
    assert res_order.blocks_prs is False

    res_exclude_owner = parse_config_text(json.dumps({"exclude": ["acme\n"]}))
    assert res_exclude_owner.error == "config.json: exclude is not valid."
    assert res_exclude_owner.blocks_prs is True

    res_exclude_repo = parse_config_text(json.dumps({"exclude": ["acme/reed\n"]}))
    assert res_exclude_repo.error == "config.json: exclude is not valid."
    assert res_exclude_repo.blocks_prs is True
