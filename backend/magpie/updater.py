"""
"Update engine": keep yt-dlp current, from PyPI, inside MAGPIE's own venv.

Sites change all the time and a stale yt-dlp is what kills downloaders. This module:

  check()   asks PyPI which yt-dlp is newest on your channel (stable or nightly).
            At startup this runs at most once a day (setting "update_check", on by
            default), and only shows a banner: nothing is ever installed without a click.
  start()   runs pip in the background, then reports old -> new version.

The only network traffic is to pypi.org (the JSON API for the check, then pip
itself). The command is an argument list, never a shell string:

  <venv>\\python.exe -m pip install --disable-pip-version-check --no-input
                     --only-binary=:all: "yt-dlp[default]==<version>"

  - "==<version>" instead of "-U": it installs exactly the version the check found,
    and also works for going back from a nightly to the latest stable (pip -U won't
    downgrade). yt-dlp's own pins pull the matching yt-dlp-ejs along.
  - --only-binary: wheels only, so no package can run build code on your computer.
  - Nightly builds are yt-dlp's official pre-releases on PyPI ("pip install -U --pre").

New downloads use the new version at once (every download is a new worker
process). The window's own info/preview lookups keep the old one until MAGPIE
is restarted, so the UI says "restart MAGPIE to finish".

The installed MAGPIE has no pip: packaged.install_engine() does the same job there.

Note: setup.ps1 reinstalls the version pinned in requirements.txt; press Update
engine again after re-running it.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import packaged
from .engine.tools import NO_WINDOW
from .redact import redact

log = logging.getLogger("magpie.updater")

PYPI_JSON = "https://pypi.org/pypi/yt-dlp/json"
PACKAGE = "yt-dlp"
CHECK_EVERY = 24 * 3600            # the startup check runs at most once a day
CHANNELS = ("stable", "nightly")
_VERSION_OK = re.compile(r"^\d{4}\.\d{1,2}\.\d{1,2}(\.\d+)?(\.dev\d+)?$")


def venv_python() -> str:
    """python.exe of the venv we run in (pythonw.exe has no usable console for pip)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        return str(exe.with_name("python.exe"))
    return str(exe)


def parse_version(v: str) -> tuple:
    """
    '2026.12.12' -> ((2026, 12, 12), 1, 0); '2026.12.18.232920.dev0' -> ((2026, 12, 18, 232920), 0, 0).
    A pre-release (.devN) sorts before the same numbers without it, like PEP 440.
    """
    v = (v or "").strip()
    dev = re.search(r"\.?dev(\d*)$", v)
    nums = tuple(int(x) for x in re.findall(r"\d+", v[:dev.start()] if dev else v))
    return (nums, 0 if dev else 1, int(dev.group(1) or 0) if dev else 0)


def same_version(a: str | None, b: str | None) -> bool:
    """
    Equal versions, however they are spelled: PyPI lists a nightly as
    '2026.12.18.232715.dev0', and the installed package reports '2026.12.18.232715dev'.
    """
    return bool(a) and bool(b) and parse_version(a) == parse_version(b)


def is_prerelease(v: str) -> bool:
    return bool(re.search(r"(dev|a|b|rc)\d*$", v or ""))


def valid_version(v: Any) -> bool:
    return isinstance(v, str) and bool(_VERSION_OK.match(v))


def latest_from_pypi(data: dict[str, Any], channel: str) -> str | None:
    """The newest installable version on a channel, from PyPI's JSON for yt-dlp."""
    releases = data.get("releases") or {}
    usable = [v for v, files in releases.items()
              if valid_version(v) and files and not all(f.get("yanked") for f in files)]
    if channel == "nightly":
        return max(usable, key=parse_version, default=None)
    stable = [v for v in usable if not is_prerelease(v)]
    best = max(stable, key=parse_version, default=None)
    info_v = (data.get("info") or {}).get("version")
    if valid_version(info_v) and not is_prerelease(info_v) and (best is None or parse_version(info_v) > parse_version(best)):
        best = info_v
    return best


def fetch_pypi(timeout: float = 20.0) -> dict[str, Any]:
    """GET https://pypi.org/pypi/yt-dlp/json (no cookies, nothing about you but an IP)."""
    req = urllib.request.Request(PYPI_JSON, headers={"Accept": "application/json", "User-Agent": "MAGPIE-update-check"})
    with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - fixed https URL
        if r.status != 200:
            raise OSError(f"PyPI answered {r.status}")
        return json.loads(r.read(8 << 20))


def installed_version(python: str | None = None) -> str | None:
    """The yt-dlp version installed in the venv right now (asked in a fresh process: no stale import)."""
    if packaged.FROZEN and python is None:
        return packaged.engine_version()
    code = "import importlib.metadata as m; print(m.version('yt-dlp'))"
    try:
        out = subprocess.run([python or venv_python(), "-c", code], capture_output=True, text=True, timeout=60,
                             creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    v = out.stdout.strip()
    return v if out.returncode == 0 and v else None


def engine_version() -> str | None:
    """The installed yt-dlp version, read cheaply in this process (the Home screen's status line).
    importlib.metadata reads the dist-info on disk each time, so it changes after Update engine."""
    if packaged.FROZEN:
        return packaged.engine_version()
    import importlib.metadata as m
    try:
        return m.version("yt-dlp")
    except m.PackageNotFoundError:
        return None


def update_command(version: str, python: str | None = None) -> list[str]:
    """The pip command that installs exactly yt-dlp[default]==version (see the module docstring)."""
    if not valid_version(version):
        raise ValueError(f"not a yt-dlp version: {version!r}")
    return [python or venv_python(), "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
            "--only-binary=:all:", f"{PACKAGE}[default]=={version}"]


class Updater:
    """
    State shown in the window (published as {"type": "update", "update": state()}):
      status   idle | checking | available | current | updating | done | error
      current  installed version     latest  newest on the channel
      old/new  versions before/after the last update     message  plain English
    """

    def __init__(self, settings: dict[str, Any], save: Callable[[], None], publish: Callable[[dict], None],
                 busy: Callable[[], bool] = lambda: False, fetch: Callable[[], dict] | None = None,
                 runner: Callable[..., subprocess.CompletedProcess] | None = None,
                 version_of: Callable[[], str | None] | None = None):
        self.settings, self.save, self.publish, self.busy = settings, save, publish, busy
        # None = the module's own functions, looked up when used (tests replace them).
        self._fetch, self._runner, self._version_of = fetch, runner, version_of
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.status = "idle"
        self.current: str | None = None
        self.latest: str | None = None
        self.old: str | None = None
        self.new: str | None = None
        self.message = ""
        self.output: list[str] = []
        self.checked: float | None = None

    def fetch(self) -> dict[str, Any]:
        return (self._fetch or fetch_pypi)()

    def runner(self, *args, **kw) -> subprocess.CompletedProcess:
        return (self._runner or subprocess.run)(*args, **kw)

    def version_of(self) -> str | None:
        return (self._version_of or installed_version)()

    @property
    def channel(self) -> str:
        c = self.settings.get("update_channel")
        return c if c in CHANNELS else "stable"

    def state(self) -> dict[str, Any]:
        return {"status": self.status, "channel": self.channel, "current": self.current, "latest": self.latest,
                "old": self.old, "new": self.new, "message": self.message, "output": self.output[-40:],
                "checked": self.checked, "last_check": self.settings.get("last_update_check") or 0,
                "daily_check": bool(self.settings.get("update_check", True))}

    def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self, k, v)
        self.publish({"type": "update", "update": self.state()})

    def reset(self) -> None:
        """Forget the last check (the channel changed)."""
        self._set(status="idle", latest=None, message="")

    # --- checking ------------------------------------------------------------------

    def due(self, now: float | None = None) -> bool:
        """Is the once-a-day startup check due?"""
        if not self.settings.get("update_check", True):
            return False
        last = self.settings.get("last_update_check") or 0
        return (time.time() if now is None else now) - float(last) >= CHECK_EVERY

    def check(self) -> dict[str, Any]:
        """Ask PyPI (blocking). Never installs anything."""
        if self.status == "updating":
            return self.state()
        self._set(status="checking", message="Checking PyPI for a newer yt-dlp…")
        try:
            current = self.version_of()
            latest = latest_from_pypi(self.fetch(), self.channel)
        except (OSError, ValueError) as e:
            log.warning("update check failed: %s", redact(str(e)))
            self._set(status="error", message="Couldn't reach PyPI to check for updates. Check your internet "
                                              "connection and try again.")
            return self.state()
        now = time.time()
        self.settings["last_update_check"] = now
        try:
            self.save()
        except OSError:
            pass
        if not latest:
            self._set(status="error", current=current, checked=now, message="PyPI listed no usable yt-dlp version.")
        elif same_version(current, latest):
            self._set(status="current", current=current, latest=latest, checked=now,
                      message=f"yt-dlp {current} is the newest {self.channel} version.")
        else:
            newer = not current or parse_version(latest) > parse_version(current)
            what = "is available" if newer else f"is the latest {self.channel} version (you have {current})"
            self._set(status="available", current=current, latest=latest, checked=now,
                      message=f"yt-dlp {latest} {what}.")
        return self.state()

    def check_if_due(self) -> None:
        """The startup check: in the background, at most once a day."""
        if self.due():
            threading.Thread(target=self.check, daemon=True, name="update-check").start()

    # --- updating ------------------------------------------------------------------

    def start(self) -> tuple[bool, str]:
        """Start the update in the background. Returns (started, message)."""
        with self._lock:
            if self.status == "updating":
                return False, "An update is already running."
            if self.busy():
                return False, "Wait for the running downloads to finish (or cancel them), then update."
            self.status = "updating"
        self._thread = threading.Thread(target=self._run, daemon=True, name="update-engine")
        self._thread.start()
        return True, "Updating…"

    def _run(self) -> None:
        self._set(status="updating", message="Checking PyPI…", output=[], new=None)
        try:
            old = self.version_of()
            listing = self.fetch()
            target = latest_from_pypi(listing, self.channel)
            if not target:
                raise ValueError("no usable version on PyPI")
        except (OSError, ValueError) as e:
            log.warning("update failed: %s", redact(str(e)))
            self._set(status="error", message="Couldn't reach PyPI. Check your internet connection and try again.")
            return
        if same_version(old, target):
            self._set(status="current", current=old, latest=target, old=old, new=old,
                      message=f"Already up to date: yt-dlp {old} ({self.channel}).")
            return
        self._set(old=old, latest=target, message=f"Installing yt-dlp {target} from PyPI…")
        if packaged.FROZEN and self._runner is None:
            return self._run_packaged(old, target, listing)
        cmd = update_command(target)
        log.info("update engine: %s", redact(" ".join(cmd)))
        try:
            proc = self.runner(cmd, capture_output=True, text=True, timeout=600, creationflags=NO_WINDOW,
                               stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError) as e:
            self._set(status="error", message="pip couldn't run.", output=[redact(str(e))])
            return
        lines = [redact(ln) for ln in ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines() if ln.strip()]
        for ln in lines[-60:]:
            log.info("pip: %s", ln)
        new = self.version_of()
        if proc.returncode != 0 or not same_version(new, target):
            self._set(status="error", current=new, output=lines,
                      message=f"The update didn't finish (pip exit code {proc.returncode}). You still have "
                              f"yt-dlp {new or old or '?'}. The details are below and in the log.")
            return
        self._done(old, new, lines)

    def _run_packaged(self, old: str | None, target: str, listing: dict[str, Any]) -> None:
        try:
            lines = packaged.install_engine(target, listing)
        except (OSError, ValueError) as e:
            log.warning("update failed: %s", redact(str(e)))
            self._set(status="error", current=self.version_of(), output=[redact(str(e))],
                      message=f"The update didn't finish. You still have yt-dlp {old or '?'}.")
            return
        self._done(old, self.version_of(), lines)

    def _done(self, old: str | None, new: str | None, lines: list[str]) -> None:
        self._set(status="done", current=new, new=new, output=lines,
                  message=f"Updated yt-dlp {old or '?'} → {new}. New downloads use it now; restart MAGPIE "
                          f"to use it for previews too.")
