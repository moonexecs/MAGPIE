"""
Diagnostics: versions of everything MAGPIE depends on, and whether the pieces
that commonly break are working (JS runtime for YouTube, NVENC, required encoders).
"""
from __future__ import annotations

import platform
import re
import sys
from importlib import metadata
from typing import Any

from . import __version__, config, cookies
from .engine import tools as toolmod
from .redact import redact

# Settings that may appear in the debug log (no folders, no cookie paths, no window position).
SAFE_SETTINGS = ("purpose", "audio_preset", "quality", "discord_mb", "join_segments", "custom_preset", "custom_quality",
                 "trim_mode", "embed_thumbnail", "youtube_ipv4", "concurrency", "batch_delay_seconds",
                 "use_archive", "batch_playlist_subfolder", "batch_index_prefix", "batch_keep_order",
                 "update_channel", "update_check", "watch_clipboard", "ask_every_time", "start_on")
LOG_TAIL_LINES = 400


def _pkg_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _webview2_version() -> str | None:
    """Edge WebView2 runtime version from the registry (it ships with Windows 11)."""
    if sys.platform != "win32":
        return None
    import winreg

    guid = r"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    candidates = [
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}"),
    ]
    for hive, key in candidates:
        try:
            with winreg.OpenKey(hive, key) as k:
                v, _ = winreg.QueryValueEx(k, "pv")
                if v and v != "0.0.0.0":
                    return str(v)
        except OSError:
            continue
    return None


def ytdlp_debug_header(tools: toolmod.Tools) -> dict[str, Any]:
    """
    Ask yt-dlp to print its verbose debug header (same as 'yt-dlp -v') and pick
    out the lines that show whether the YouTube JS challenge solver is usable:
      [debug] JS runtimes: deno-2.9.9
      [debug] Optional libraries: ..., yt_dlp_ejs-0.9.0
    """
    import yt_dlp

    from .engine.ytdl import YtdlLogger, base_options

    lines: list[str] = []
    opts = base_options(tools, logger=YtdlLogger(keep=lines))
    opts["verbose"] = True
    opts["quiet"] = False
    with yt_dlp.YoutubeDL(opts):
        pass  # the constructor prints the header when verbose=True

    runtimes = next((ln.split(":", 1)[1].strip() for ln in lines if "JS runtimes:" in ln), None)
    libs = next((ln.split(":", 1)[1].strip() for ln in lines if "Optional libraries:" in ln), "")
    ejs = re.search(r"yt_dlp_ejs-([\w.]+)", libs)
    runtime_ok = bool(runtimes) and "none" not in runtimes and "unknown" not in runtimes \
        and "unsupported" not in runtimes
    return {
        "js_runtimes_line": runtimes,
        "js_runtime_detected": runtime_ok,
        "ejs_detected": bool(ejs),
        "ejs_version_loaded": ejs.group(1) if ejs else None,
        "header": [redact(ln) for ln in lines if ln.startswith("[debug]")],
    }


def collect(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or config.load_settings()
    t = toolmod.find_tools(settings.get("ffmpeg_path"), settings.get("deno_path"))
    enc = toolmod.encoders(t.ffmpeg) if t.ffmpeg else frozenset()

    try:
        header = ytdlp_debug_header(t)
    except Exception as e:  # diagnostics must never crash
        header = {"error": redact(str(e)), "js_runtime_detected": False, "ejs_detected": False}

    import yt_dlp.version as ytv

    return {
        "magpie": __version__,
        "python": platform.python_version(),
        "os": platform.platform(),
        "yt_dlp": ytv.__version__,
        "yt_dlp_channel": getattr(ytv, "CHANNEL", None),
        "yt_dlp_ejs": _pkg_version("yt-dlp-ejs"),
        "starlette": _pkg_version("starlette"),
        "uvicorn": _pkg_version("uvicorn"),
        "pywebview": _pkg_version("pywebview"),
        "ffmpeg": toolmod.tool_version(t.ffmpeg),
        "ffprobe": toolmod.tool_version(t.ffprobe),
        "deno": toolmod.tool_version(t.deno, "--version"),
        "ffmpeg_path": redact(t.ffmpeg or ""),
        "deno_path": redact(t.deno or ""),
        "webview2": _webview2_version(),
        "nvenc_h264": toolmod.nvenc_available(t.ffmpeg) if t.ffmpeg else False,
        "encoders": {name: name in enc for name in ("dnxhd", "libx264", "h264_nvenc", "pcm_s24le", "libmp3lame", "aac")},
        **{k: v for k, v in header.items() if k != "header"},
        "ytdlp_header": header.get("header", []),
    }


def as_text(d: dict[str, Any]) -> str:
    """Human-readable report (used by the CLI and the 'copy debug log' button)."""
    ok = lambda b: "yes" if b else "NO"  # noqa: E731
    rows = [
        ("MAGPIE", d["magpie"]),
        ("Python", d["python"]),
        ("OS", d["os"]),
        ("yt-dlp", f'{d["yt_dlp"]} ({d.get("yt_dlp_channel") or "?"})'),
        ("yt-dlp-ejs", d["yt_dlp_ejs"] or "NOT INSTALLED"),
        ("ffmpeg", d["ffmpeg"] or "NOT FOUND"),
        ("ffprobe", d["ffprobe"] or "NOT FOUND"),
        ("Deno", d["deno"] or "NOT FOUND"),
        ("WebView2", d["webview2"] or "NOT FOUND"),
        ("Starlette / uvicorn / pywebview", f'{d["starlette"]} / {d["uvicorn"]} / {d["pywebview"]}'),
        ("JS runtime detected by yt-dlp", f'{ok(d.get("js_runtime_detected"))} ({d.get("js_runtimes_line")})'),
        ("EJS challenge solver loaded", f'{ok(d.get("ejs_detected"))} ({d.get("ejs_version_loaded")})'),
        ("NVENC (h264_nvenc) works", ok(d["nvenc_h264"])),
        ("Encoders", ", ".join(f"{k}={ok(v)}" for k, v in d["encoders"].items())),
        ("ffmpeg path", d.get("ffmpeg_path") or "-"),
        ("deno path", d.get("deno_path") or "-"),
    ]
    width = max(len(r[0]) for r in rows)
    return "\n".join(f"  {k.ljust(width)}  {v}" for k, v in rows)


def log_tail(lines: int = LOG_TAIL_LINES) -> list[str]:
    """The last lines of data/logs/magpie.log (already redacted when written)."""
    f = config.LOG_DIR / "magpie.log"
    try:
        with open(f, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 512 * 1024))
            text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


def debug_log_text(report: dict[str, Any], settings: dict[str, Any], extra: dict[str, Any] | None = None) -> str:
    """
    The "Copy debug log" text: the diagnostics report, the non-personal settings,
    which login mode each platform uses (never cookie paths or contents), and the
    end of the log. Everything goes through redact(paths=True) once more.
    """
    parts = ["MAGPIE debug log", "=" * 16, "", as_text(report), "", "Settings:"]
    for k in SAFE_SETTINGS:
        if k in settings:
            parts.append(f"  {k} = {settings[k]!r}")
    parts.append("  download folder set = " + ("yes" if settings.get("download_dir") else "no"))
    parts.append("  per-platform folders = " + (", ".join(sorted(settings.get("platform_dirs") or {})) or "none"))
    parts += ["", "Login (cookies) per platform: " + ", ".join(f"{k}={v}" for k, v in cookies.summary(settings).items())]
    for k, v in (extra or {}).items():
        parts.append(f"{k}: {v}")
    parts += ["", "yt-dlp debug header:", *("  " + ln for ln in report.get("ytdlp_header") or [])]
    parts += ["", f"Last {LOG_TAIL_LINES} log lines (data\\logs\\magpie.log):", *log_tail()]
    return redact("\n".join(parts), paths=True)
