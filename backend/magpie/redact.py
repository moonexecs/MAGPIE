"""
Redaction for anything that goes into a log or the "copy debug log" text.

Removes:
  - your Windows user folder (C:\\Users\\<you> -> %USERPROFILE%) and user name
  - Cookie / Authorization / token header values
  - query strings of URLs (signed media URLs contain session tokens and your IP)
  - e-mail addresses and IP addresses (not 127.0.0.1 / 0.0.0.0)
  - with paths=True (the debug log you export): the folders of every Windows path
"""
from __future__ import annotations

import os
import re

_HOME = os.path.expanduser("~")
_USER = os.environ.get("USERNAME") or os.path.basename(_HOME)

_HEADER_RE = re.compile(r"(?i)\b(cookie|set-cookie|authorization|x-csrf-token|x-guest-token)(\"?\s*[:=]\s*)[^\r\n]+")
_URL_QUERY_RE = re.compile(r"(https?://[^\s?#\"']+)\?[^\s\"']*")
_COOKIE_FILE_RE = re.compile(r"(?i)(cookiefile['\"]?\s*[:=]\s*)['\"][^'\"]+['\"]")


_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6_RE = re.compile(r"(?i)(?<![\w:])(?:(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}"
                      r"|[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*::(?:[0-9a-f]{1,4}:)*[0-9a-f]{1,4})(?![\w:])")
_KEEP_IPS = {"127.0.0.1", "0.0.0.0"}
# A Windows path: drive, then folders, then a last part. Used by redact(paths=True).
# Folders may be split by one backslash or two (a path printed as a Python string).
# The last part stops at a space or a quote (a file name with spaces keeps its words
# after the first).
_WIN_PATH_RE = re.compile(r"(?i)\b([a-z]):\\\\?((?:[^\\/:*?\"<>|\r\n]+\\\\?)+)([^\\/:*?\"'<>|\s]*)")


def _ip(m: re.Match) -> str:
    ip = m.group(0)
    if ip in _KEEP_IPS:
        return ip
    if "." in ip and any(int(p) > 255 for p in ip.split(".")):
        return ip                                   # not an address (e.g. a version number)
    return "<ip>"


def redact(text: str, paths: bool = False) -> str:
    """
    paths=True (the debug log you copy or save) also shortens every Windows path to
    its drive and last part (D:\\…\\clip.mp4), so folder names don't travel with it.
    """
    if not text:
        return text
    out = text
    for variant in {_HOME, _HOME.replace("\\", "/"), _HOME.replace("\\", "\\\\")}:
        if variant:
            out = re.sub(re.escape(variant), "%USERPROFILE%", out, flags=re.I)
    out = _HEADER_RE.sub(r"\1\2<redacted>", out)
    out = _COOKIE_FILE_RE.sub(r"\1'<redacted>'", out)
    out = _URL_QUERY_RE.sub(r"\1?<redacted>", out)
    out = _EMAIL_RE.sub("<email>", out)
    out = _IPV4_RE.sub(_ip, out)
    out = _IPV6_RE.sub("<ip>", out)
    if _USER and len(_USER) >= 3:
        out = re.sub(rf"(?i)\b{re.escape(_USER)}\b", "<user>", out)
    if paths:
        out = _WIN_PATH_RE.sub(lambda m: f"{m.group(1).upper()}:\\…\\{m.group(3)}", out)
    return out
