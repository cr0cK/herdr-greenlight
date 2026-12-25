"""Manifest, entry-script Python compatibility, and release-please configuration tests."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import re
from pathlib import Path

from conftest import GL_SCRIPT, ROOT
from greenlight.manifest import read_manifest_version

MANIFEST_TEXT = (ROOT / "herdr-plugin.toml").read_text(encoding="utf-8")


def _load_gl_module():
    spec = importlib.util.spec_from_file_location("gl_entry", GL_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_manifest_version_matches_reader(tmp_path: Path):
    match = re.search(r'^version\s*=\s*"([^"]+)"', MANIFEST_TEXT, re.MULTILINE)
    assert match is not None
    assert read_manifest_version() == match.group(1)

    custom = tmp_path / "herdr-plugin.toml"
    custom.write_text('id = "demo"\nversion = "1.2.3"\n', encoding="utf-8")
    assert read_manifest_version(custom) == "1.2.3"


def test_manifest_metadata_and_entrypoints():
    assert 'id = "cr0ck.greenlight"' in MANIFEST_TEXT
    assert 'name = "Greenlight"' in MANIFEST_TEXT
    assert 'min_herdr_version = "0.9.5"' in MANIFEST_TEXT
    assert 'platforms = ["linux", "macos"]' in MANIFEST_TEXT
    assert 'command = ["python3", "bin/gl.py", "open"]' in MANIFEST_TEXT
    assert 'command = ["python3", "bin/gl.py", "monitor"]' in MANIFEST_TEXT
    assert GL_SCRIPT.is_file()


def test_entry_script_parses_on_old_python3_and_warns(monkeypatch):
    source = GL_SCRIPT.read_text(encoding="utf-8")
    ast.parse(source, filename=str(GL_SCRIPT), feature_version=(3, 5))

    gl = _load_gl_module()
    buf = io.StringIO()
    waited = []
    monkeypatch.setattr(gl.sys, "stdout", buf)
    monkeypatch.setattr(gl, "wait_for_key", lambda: waited.append(True))

    assert gl.check_python_version((3, 9, 18)) is False
    assert buf.getvalue() == "Greenlight needs Python 3.10 or later.\n"
    assert waited == [True]
    assert gl.check_python_version((3, 10, 0)) is True


def test_gl_main_dispatches_open_before_version_check(tmp_path: Path, monkeypatch):
    gl = _load_gl_module()
    record = tmp_path / "argv.json"
    stub = tmp_path / "herdr-stub"
    stub.write_text(
        f"#!/usr/bin/env python3\nimport json, sys\nopen({str(record)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)

    buf = io.StringIO()
    waited: list[bool] = []
    monkeypatch.setattr(gl.sys, "version_info", (3, 9, 18))
    monkeypatch.setattr(gl.sys, "stdout", buf)
    monkeypatch.setattr(gl, "wait_for_key", lambda: waited.append(True))
    monkeypatch.setenv("HERDR_BIN_PATH", str(stub))
    monkeypatch.setenv("HERDR_PLUGIN_ID", "cr0ck.greenlight")

    # `open` runs on Python 3.9 without tripping the monitor version notice.
    assert gl.main(["open"]) == 0
    assert json.loads(record.read_text(encoding="utf-8")) == [
        "plugin",
        "pane",
        "open",
        "--plugin",
        "cr0ck.greenlight",
        "--entrypoint",
        "monitor",
        "--placement",
        "popup",
        "--width",
        "100%",
        "--height",
        "100%",
    ]
    assert buf.getvalue() == ""
    assert waited == []

    # `monitor` performs the compatibility check before importing the 3.10+ engine.
    monkeypatch.setitem(gl.sys.modules, "greenlight.app", None)
    assert gl.main(["monitor"]) == 1
    assert buf.getvalue() == "Greenlight needs Python 3.10 or later.\n"
    assert waited == [True]


def test_readme_links_herdr_dev():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "[herdr](https://herdr.dev)" in readme
    assert "https://github.com/cr0cK/herdr)" not in readme


def test_all_python_files_parse_on_python_310():
    for folder in ("bin", "scripts", "tests"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 10))


def test_release_please_tracks_manifest_and_lockfile_in_package_block():
    config = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
    assert "extra-files" not in config
    pkg = config["packages"]["."]
    extra = {(entry["path"], entry["jsonpath"]) for entry in pkg["extra-files"]}
    assert ("herdr-plugin.toml", "$.version") in extra
    assert ("uv.lock", "$.package[?(@.source.virtual)].version") in extra
