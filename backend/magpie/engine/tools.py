"""
Find and run the external tools MAGPIE needs: ffmpeg, ffprobe and deno.

Lookup order for each tool:
  1. A manual path from settings (ffmpeg_path / deno_path), if set.
  1b. In the installed MAGPIE: the copy that came with it (packaged.py).
  2. The current PATH (shutil.which).
  3. The PATH stored in the registry (user + machine). winget updates this, but a
     process started before the install won't see it in its own environment.
  4. winget's package folder (%LOCALAPPDATA%\\Microsoft\\WinGet\\Packages\\...).

All subprocesses are started with CREATE_NO_WINDOW so that, when MAGPIE runs
under pythonw (no console), no black console windows flash up.
"""
from __future__ import annotations

import functools
import glob
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from .. import packaged

# Flag that stops Windows from opening a console window for child processes.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

# winget package folders for the approved tools (glob patterns).
_WINGET_GLOBS = {
    "ffmpeg": ["Gyan.FFmpeg*/*/bin/ffmpeg.exe"],
    "ffprobe": ["Gyan.FFmpeg*/*/bin/ffprobe.exe"],
    "deno": ["DenoLand.Deno*/deno.exe"],
}


def _registry_path_dirs() -> list[str]:
    """PATH entries from the registry (user first, then machine)."""
    if sys.platform != "win32":
        return []
    import winreg

    dirs: list[str] = []
    keys = [
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]
    for hive, sub in keys:
        try:
            with winreg.OpenKey(hive, sub) as k:
                value, _ = winreg.QueryValueEx(k, "Path")
                dirs += [os.path.expandvars(p) for p in str(value).split(";") if p.strip()]
        except OSError:
            continue
    return dirs


def _find(name: str, manual: str | None = None) -> str | None:
    exe = name + (".exe" if sys.platform == "win32" else "")
    # 1. manual path (file, or folder containing the exe)
    if manual:
        p = Path(manual)
        if p.is_dir():
            p = p / exe
        if p.is_file():
            return str(p)
    if packaged.FROZEN and (own := packaged.BUNDLE / "tools" / exe).is_file():
        return str(own)
    # 2. current PATH
    found = shutil.which(name)
    if found:
        return found
    # 3. registry PATH
    for d in _registry_path_dirs():
        candidate = Path(d) / exe
        if candidate.is_file():
            return str(candidate)
    # 4. winget package folder
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local) / "Microsoft" / "WinGet"
        link = base / "Links" / exe
        if link.is_file():
            return str(link)
        for pattern in _WINGET_GLOBS.get(name, []):
            hits = sorted(glob.glob(str(base / "Packages" / pattern)), reverse=True)  # newest version first
            if hits:
                return hits[0]
    return None


@dataclass(frozen=True)
class Tools:
    ffmpeg: str | None
    ffprobe: str | None
    deno: str | None

    @property
    def ffmpeg_dir(self) -> str | None:
        """yt-dlp's ffmpeg_location accepts the folder holding ffmpeg + ffprobe."""
        return str(Path(self.ffmpeg).parent) if self.ffmpeg else None


def find_tools(ffmpeg_path: str | None = None, deno_path: str | None = None) -> Tools:
    ffmpeg = _find("ffmpeg", ffmpeg_path)
    # Look for ffprobe next to ffmpeg first, so the two always match.
    ffprobe = None
    if ffmpeg:
        sibling = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
        if sibling.is_file():
            ffprobe = str(sibling)
    ffprobe = ffprobe or _find("ffprobe", ffmpeg_path)
    return Tools(ffmpeg=ffmpeg, ffprobe=ffprobe, deno=_find("deno", deno_path))


def run(args: list[str], timeout: float = 30) -> subprocess.CompletedProcess:
    """Run a tool with an argument list (never a shell string) and capture its output."""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=NO_WINDOW,
        stdin=subprocess.DEVNULL,
    )


def tool_version(path: str | None, flag: str = "-version") -> str | None:
    """First line of '<tool> -version', trimmed to the version string where possible."""
    if not path:
        return None
    try:
        out = run([path, flag], timeout=15).stdout.strip().splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    if not out:
        return None
    line = out[0]
    m = re.search(r"version\s+(\S+)", line)  # "ffmpeg version 9.1-full_build-www.gyan.dev ..."
    if m:
        return m.group(1)
    m = re.match(r"deno\s+(\S+)", line)  # "deno 2.9.9 (stable, ...)"
    return m.group(1) if m else line


def _once(fn):
    """
    Remember fn's answer per ffmpeg path, and run it only once even when several threads
    ask at the same moment (lru_cache alone would run it once per waiting thread): the
    others wait for the first one's answer.
    """
    cached = functools.lru_cache(maxsize=4)(fn)
    lock = threading.Lock()

    @functools.wraps(fn)
    def once(ffmpeg: str):
        with lock:
            return cached(ffmpeg)

    once.cache_clear = cached.cache_clear
    return once


@_once
def encoders(ffmpeg: str) -> frozenset[str]:
    """Names of the encoders this ffmpeg build has (from 'ffmpeg -encoders')."""
    try:
        out = run([ffmpeg, "-hide_banner", "-encoders"], timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    names = set()
    for line in out.splitlines():
        # lines look like: " V....D h264_nvenc           NVIDIA NVENC H.264 encoder"
        m = re.match(r"\s*[VAS][A-Z.]{5}\s+(\S+)", line)
        if m:
            names.add(m.group(1))
    return frozenset(names)


@_once
def nvenc_available(ffmpeg: str) -> bool:
    """
    True if h264_nvenc actually works on this machine.

    Being listed in 'ffmpeg -encoders' isn't enough: it can still fail at runtime
    (no NVIDIA GPU, or a driver too old for this ffmpeg build). So we encode a few
    frames of a black test image to the null muxer and check the exit code.
    """
    if "h264_nvenc" not in encoders(ffmpeg):
        return False
    try:
        r = run(
            [ffmpeg, "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:s=256x256:r=30",
             "-frames:v", "5", "-c:v", "h264_nvenc", "-f", "null", "-"],
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0
