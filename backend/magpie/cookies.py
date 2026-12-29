"""
Per-platform login settings: None (default) / Firefox / a cookies.txt file.

What MAGPIE stores, in data/settings.json, is only the CHOICE and, for a file,
its PATH:   {"instagram": {"mode": "firefox"}, "x": {"mode": "file", "path": "D:\\keys\\x.txt"}}

MAGPIE itself never opens, reads, copies, uploads or logs cookie contents.
yt-dlp reads them directly when it talks to that one site (engine/ytdl.cookie_options):
  Firefox   cookiesfrombrowser=("firefox",)  -> yt-dlp reads Firefox's cookie database
  file      cookiefile=<path>                -> yt-dlp reads (and refreshes) that file

Chrome / Edge: on Windows, yt-dlp generally can't read their cookies any more
(Chrome's app-bound encryption, 2024+), so they aren't offered. Firefox works.
The settings page also suggests a secondary account: automated downloading on
your main account can get it flagged.

Checking a cookies.txt path only asks Windows whether the file exists; it is not opened.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

PLATFORMS = ("youtube", "twitch", "tiktok", "x", "instagram", "soundcloud")
MODES = ("none", "firefox", "file")


class CookieSettingError(ValueError):
    """A plain-English reason the cookie setting was refused."""


def validate(value: Any) -> dict[str, dict[str, str]]:
    """The cookies setting from the window -> the cleaned dict to store (raises CookieSettingError)."""
    if not isinstance(value, dict):
        raise CookieSettingError("Bad login settings.")
    out: dict[str, dict[str, str]] = {}
    for pid, choice in value.items():
        if pid not in PLATFORMS:
            raise CookieSettingError(f"Unknown platform {pid!r}.")
        if choice is None:
            continue
        if not isinstance(choice, dict):
            raise CookieSettingError("Bad login setting.")
        mode = choice.get("mode") or "none"
        if mode not in MODES:
            raise CookieSettingError(f"Unknown login choice {mode!r}.")
        if mode == "none":
            continue
        if mode == "firefox":
            out[pid] = {"mode": "firefox"}
            continue
        raw = choice.get("path")
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 1000:
            raise CookieSettingError("Choose the cookies.txt file.")
        p = Path(raw.strip().strip('"')).expanduser()
        if not p.is_absolute() or str(p).startswith("\\\\"):
            raise CookieSettingError("Use the full path of a file on this computer, like D:\\Keys\\cookies.txt.")
        if p.suffix.lower() != ".txt":
            raise CookieSettingError("A cookies file is a .txt file (Netscape cookies.txt format).")
        if not p.is_file():                                     # existence only: the file isn't opened
            raise CookieSettingError("That file doesn't exist.")
        out[pid] = {"mode": "file", "path": str(p)}
    return out


def summary(settings: dict[str, Any]) -> dict[str, str]:
    """platform -> 'none' | 'firefox' | 'file' | 'file (missing)'. No paths (for diagnostics/debug logs)."""
    stored = settings.get("cookies") or {}
    out = {}
    for pid in PLATFORMS:
        c = stored.get(pid) or {}
        mode = c.get("mode") if c.get("mode") in MODES else "none"
        if mode == "file" and not (c.get("path") and Path(c["path"]).is_file()):
            mode = "file (missing)"
        out[pid] = mode
    return out


def firefox_profile_found() -> bool:
    """Is there a Firefox profile folder? (Only checks the folder exists; nothing inside is read.)"""
    appdata = os.environ.get("APPDATA")
    return bool(appdata) and (Path(appdata) / "Mozilla" / "Firefox" / "Profiles").is_dir()
