"""Open http/https links in the host's browser without a shell (MON §4)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping

NO_BROWSER_MESSAGE = "No browser opened on this host. The link was sent to your clipboard."
# No blank nor control character: the link may end up pasted in a shell.
_HTTP_URL_RE = re.compile(r"https?://[^\s\x00-\x1f\x7f-\x9f]+", re.IGNORECASE)
_LAUNCH_CHECK_TIMEOUT_S = 1.5


def browser_command(*, platform: str | None = None) -> str:
    """Return the host browser launcher binary name (`open` on macOS, `xdg-open` elsewhere)."""
    plat = sys.platform if platform is None else platform
    return "open" if plat == "darwin" else "xdg-open"


def has_host_display(*, env: Mapping[str, str] | None = None, platform: str | None = None) -> bool:
    """Return True if a graphical display is available (always True on macOS)."""
    plat = sys.platform if platform is None else platform
    if plat == "darwin":
        return True
    mapping = os.environ if env is None else env
    return bool(mapping.get("DISPLAY") or mapping.get("WAYLAND_DISPLAY"))


def find_browser(*, env: Mapping[str, str] | None = None, platform: str | None = None) -> str | None:
    """Locate the host browser launcher if both display and executable are available."""
    mapping = os.environ if env is None else env
    if not has_host_display(env=mapping, platform=platform):
        return None
    cmd = browser_command(platform=platform)
    return shutil.which(cmd, path=mapping.get("PATH"))


def is_web_url(url: str) -> bool:
    """Return True for a whole http/https address, the only kind opened or copied."""
    return bool(_HTTP_URL_RE.fullmatch(url))


def open_url(
    url: str,
    *,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    wait_timeout: float = _LAUNCH_CHECK_TIMEOUT_S,
) -> bool:
    """Launch `url` in the host's browser; return True on success, False when unavailable or failing."""
    if not is_web_url(url):
        return False
    mapping = os.environ if env is None else env
    binary = find_browser(env=mapping, platform=platform)
    if binary is None:
        return False
    try:
        proc = subprocess.Popen(
            [binary, url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=dict(mapping),
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False

    try:
        code = proc.wait(timeout=wait_timeout)
    except subprocess.TimeoutExpired:
        # Launcher stayed open running the browser: treat as launched and do not kill it.
        return True
    return code == 0
