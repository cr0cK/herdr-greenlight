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
