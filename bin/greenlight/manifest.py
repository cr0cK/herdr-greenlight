"""Read plugin metadata from herdr-plugin.toml without requiring tomllib."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
MANIFEST_PATH = ROOT / "herdr-plugin.toml"
_VERSION_RE = re.compile(r'^\s*version\s*=\s*"([^"]+)"\s*$', re.MULTILINE)


def read_manifest_version(path: Path | None = None) -> str:
    """Return the version string declared in herdr-plugin.toml."""
    target = MANIFEST_PATH if path is None else path
    text = target.read_text(encoding="utf-8")
    match = _VERSION_RE.search(text)
    if match is None:
        raise ValueError(f"version not found in {target}")
    return match.group(1)
