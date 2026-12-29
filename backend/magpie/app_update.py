"""
"MAGPIE 1.2 is available": tells people when a newer MAGPIE is on GitHub.

Once a day at most, at startup (setting "app_update_check", on by default), MAGPIE asks GitHub for the
latest release of REPO. If it is newer, the window shows a banner; its button opens the release page in
the browser. Nothing is downloaded or installed by MAGPIE itself.

The request says nothing about the user (GitHub sees an IP address, as for any page visit). From the
answer only the version number is used, and only if it looks like one: the page that opens is always
the fixed address below, never a link from the answer.

For a new release: raise __version__, build the installer, and publish a GitHub release whose tag is
the version ("v1.2.0") with MAGPIE-Setup.exe and MAGPIE-Portable.zip attached. Drafts and pre-releases are not announced.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from . import __version__, config
from .redact import redact

log = logging.getLogger("magpie.app_update")

REPO = "moonexecs/MAGPIE"          # "owner/name" on GitHub; empty = no check at all
CHANNEL = "https://www.youtube.com/@moonexe"      # the link in the welcome message
CHECK_EVERY = 24 * 3600
_TAG = re.compile(r"^v?(\d{1,4}(?:\.\d{1,4}){1,3})$")


def page() -> str:
    return f"https://github.com/{REPO}/releases/latest"


def issues_page() -> str:
    return f"https://github.com/{REPO}/issues"


def numbers(version: str) -> tuple[int, ...]:
    """'1.10.0' -> (1, 10); trailing zeros don't count, so 1.2 and 1.2.0 are the same."""
    nums = [int(n) for n in version.split(".")] if re.fullmatch(r"\d+(\.\d+)*", version or "") else []
    while nums and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


def version_from(release: Any) -> str | None:
    """The version of a GitHub release ('v1.2.0' -> '1.2.0'), None if its tag isn't a plain version."""
    tag = release.get("tag_name") if isinstance(release, dict) else None
    m = _TAG.match(tag) if isinstance(tag, str) else None
    return m.group(1) if m else None


def fetch_latest(timeout: float = 15.0) -> Any:
    """GitHub's answer for the latest release; None when there is no release yet."""
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "MAGPIE-update-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - fixed https URL
            return json.loads(r.read(2 << 20))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


class AppUpdate:
    def __init__(self, settings: dict[str, Any], save: Callable[[], None], publish: Callable[[dict], None]):
        self.settings, self.save, self.publish = settings, save, publish

    def state(self) -> dict[str, Any] | None:
        """None = no address to check. "latest" is set only when it is newer than this MAGPIE; it is
        remembered, so the banner is there on every start until the new version is installed."""
        if not REPO:
            return None
        seen = self.settings.get("app_latest")
        newer = isinstance(seen, str) and numbers(seen) > numbers(__version__)
        return {"current": __version__, "latest": seen if newer else None, "portable": config.PORTABLE}

    def due(self, now: float | None = None) -> bool:
        if not REPO or not self.settings.get("app_update_check", True):
            return False
        return (time.time() if now is None else now) - float(self.settings.get("last_app_check") or 0) >= CHECK_EVERY

    def check(self) -> None:
        """Ask GitHub (blocking). A failure stays quiet and is tried again at the next start."""
        try:
            latest = version_from(fetch_latest())
        except (OSError, ValueError) as e:
            log.warning("MAGPIE update check failed: %s", redact(str(e)))
            return
        self.settings["last_app_check"] = time.time()
        self.settings["app_latest"] = latest or ""
        try:
            self.save()
        except OSError:
            pass
        self.publish({"type": "app_update", "app_update": self.state()})

    def check_if_due(self) -> None:
        if self.due():
            threading.Thread(target=self.check, daemon=True, name="app-update-check").start()
