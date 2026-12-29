"""
Where MAGPIE keeps its files, and the settings file.

App data lives in %LOCALAPPDATA%\\MAGPIE (like an installed app), not next to the
code; the portable version (a "portable.txt" next to MAGPIE.exe) keeps it in its own folder, in
data\\. The environment variable MAGPIE_DATA_DIR overrides it (tests and throw-away UI checks
use that). The first start after the move copies settings, history and the archive from the
old <project>\\data folder (migrate_legacy_data); the old folder is kept as a backup.

Everything the app writes for itself lives in that folder:
    settings.json   user settings
    history.db      download history (SQLite, history.py)
    archive.txt     already-downloaded videos (yt-dlp --download-archive format)
    logs/           redacted logs
    tmp/            in-progress downloads (only finished files leave this folder);
                    tmp/ripper/<scan>/ is the Image Ripper's and Design Ripper's scan cache (deleted on exit)
    ytdlp-cache/    yt-dlp's own cache (e.g. solved YouTube player challenges)
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Any

APP_NAME = "MAGPIE"

# backend/magpie/config.py -> project root is two levels above "backend"; in the installed
# program (packaged.py) the folder with its bundled files.
ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
LEGACY_DATA_DIR = ROOT / "data"     # where data lived before 0.12.0


def portable_dir(exe: Path) -> Path | None:
    """The data folder of the portable version, None for the installed one."""
    return exe.parent / "data" if exe.with_name("portable.txt").is_file() else None


_portable = portable_dir(Path(sys.executable)) if getattr(sys, "frozen", False) else None
PORTABLE = _portable is not None


def data_dir_from_env(environ: dict[str, str] | None = None) -> Path:
    """MAGPIE_DATA_DIR if set, else the portable version's own folder, else %LOCALAPPDATA%\\MAGPIE (else the old project folder)."""
    env = os.environ if environ is None else environ
    override = env.get("MAGPIE_DATA_DIR")
    if override:
        return Path(override)
    if _portable:
        return _portable
    local = env.get("LOCALAPPDATA")
    return Path(local) / APP_NAME if local else LEGACY_DATA_DIR


DATA_DIR = data_dir_from_env()
TMP_DIR = DATA_DIR / "tmp"
LOG_DIR = DATA_DIR / "logs"
YTDLP_CACHE_DIR = DATA_DIR / "ytdlp-cache"
SETTINGS_FILE = DATA_DIR / "settings.json"


def ensure_dirs() -> None:
    for d in (DATA_DIR, TMP_DIR, LOG_DIR, YTDLP_CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def display_data_dir() -> str:
    """The data folder as the user would type it: %LOCALAPPDATA%\\MAGPIE when it is there."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        try:
            rel = DATA_DIR.resolve().relative_to(Path(local).resolve())
            return "%LOCALAPPDATA%\\" + str(rel)
        except (OSError, ValueError):
            pass
    return str(DATA_DIR)


def default_download_dir() -> Path:
    """Suggested default: <user>\\Videos\\MAGPIE (a folder the user already chose is kept)."""
    return Path(os.path.expanduser("~")) / "Videos" / APP_NAME


# What migrate_legacy_data copies: the user's choices and records. Logs, temp files and
# yt-dlp's cache are left behind (they rebuild themselves).
LEGACY_FILES = ("settings.json", "archive.txt", "archive.txt.bak")


def migrate_legacy_data(legacy: Path | None = None, target: Path | None = None) -> list[str]:
    """
    Copy the pre-Phase-12 data folder into the new one, once: only when the new folder has
    no settings.json and no history.db yet. history.db goes through SQLite's backup API (so
    a WAL file is folded in); the rest are plain copies. The old folder only gains a
    MOVED.txt note. Returns the names copied (empty = nothing to do).
    """
    legacy = legacy or LEGACY_DATA_DIR
    target = target or DATA_DIR
    try:
        if not legacy.is_dir() or legacy.resolve() == target.resolve():
            return []
    except OSError:
        return []
    if (target / "settings.json").exists() or (target / "history.db").exists():
        return []
    target.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in LEGACY_FILES:
        src = legacy / name
        if src.is_file():
            shutil.copy2(src, target / name)
            copied.append(name)
    db = legacy / "history.db"
    if db.is_file():
        src_con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        dst_con = sqlite3.connect(str(target / "history.db"))
        try:
            src_con.backup(dst_con)
        finally:
            src_con.close()
            dst_con.close()
        copied.append("history.db")
    if copied:
        note = (f"{APP_NAME} now keeps its data in {target}\n"
                f"Copied there: {', '.join(copied)}.\n"
                "This folder is an untouched backup. You can delete it once everything looks right.\n")
        try:
            (legacy / "MOVED.txt").write_text(note, encoding="utf-8")
        except OSError:
            pass
    return copied


DEFAULT_SETTINGS: dict[str, Any] = {
    # Output folder. None until the user picks one on first run.
    "download_dir": None,
    "recent_dirs": [],              # last 5 folders used
    "ask_every_time": False,
    "platform_dirs": {},            # e.g. {"tiktok": "D:\\Clips\\TikTok"}
    "subfolder_template": "",       # e.g. "{platform}/{uploader}"
    "filename_template": "{title}.{ext}",
    # Output defaults: Purpose first, then the format and quality for it.
    "purpose": "watch",             # watch | discord | audio | custom (engine/presets.py PURPOSES)
    "audio_preset": "wav",
    "quality": "best",              # Watch quality
    "discord_mb": 10,               # Discord ready: the size target in MB
    "join_segments": False,         # Several segments -> one joined clip (else separate files)
    "custom_preset": "h264_pcm",    # Custom export: h264_pcm | dnxhr_sq | dnxhr_hq | original
    "custom_quality": "1080",       # Custom export quality (Resolve formats: 1080p by default)
    "advanced_open": False,         # the tools' "Advanced options" section is unfolded
    "magpie_folders": True,         # the one-time move of LocalClip folder choices is done (_leave_localclip)
    "trim_mode": "precise",         # precise | fast (only changes the Original preset)
    "youtube_ipv4": True,           # which way to YouTube is tried first (ytdl.open_url switches by itself)
    # Window only (never touches the files you download):
    "preview_volume": 0.4,          # preview player volume, 0..1
    "preview_muted": False,
    "downloads_height": 220,        # height of the Downloads panel in pixels (draggable)
    # Metadata: title + artist always; the thumbnail as cover art on
    # MP3 / M4A / MP4 / Original when this is on. Never on the Resolve .mov presets or WAV.
    "embed_thumbnail": True,
    # Batch / politeness
    "concurrency": 2,
    "batch_delay_seconds": 3,
    "use_archive": True,            # skip + record already-downloaded videos (data/archive.txt)
    "batch_playlist_subfolder": True,   # playlist batches: save into a folder named after the playlist
    "batch_index_prefix": False,        # name files "01 - Title ..."
    "batch_keep_order": True,           # download in playlist order (numbers = playlist positions)
    # Per-platform cookies: {"instagram": {"mode": "firefox"} | {"mode": "file", "path": "..."}}
    # Only the choice and the file path are stored. Cookie contents are never read by MAGPIE.
    "cookies": {},
    # Engine (updater.py)
    "update_channel": "stable",     # stable | nightly
    "update_check": True,           # ask PyPI at startup, at most once a day (never installs by itself)
    "last_update_check": 0,
    "app_update_check": True,       # ask GitHub at startup for a newer MAGPIE, at most once a day (only a banner)
    "last_app_check": 0,
    "app_latest": "",               # the newest MAGPIE seen on GitHub
    # Optional manual tool paths (normally auto-detected)
    "ffmpeg_path": None,
    "deno_path": None,
    # Window
    "window": {"width": 1280, "height": 720, "x": None, "y": None, "maximized": False},
    "watch_clipboard": False,       # offer to load supported links you copy (clipboard.py)
    # Toolkit tabs
    "last_tab": "downloader",       # downloader | converter | trimmer | ripper | design
    "welcome_message": True,        # The welcome pop-up when MAGPIE opens; False after "Don't show again"
    "welcome_done": False,          # The first-run welcome on Home was closed
    "start_on": "home",             # What MAGPIE shows at start: home | last (the last tab used)
    # File Converter: last target per kind of file, options per target group, where to save
    "converter": {"targets": {"image": "png", "video": "mp4", "audio": "mp3"}, "options": {},
                  "dest_mode": "next", "dest": None},
    # Clip Trimmer: the last preset and its choices, where to save, the name template
    # "fast" = the Fast export card's size, "audio" = the Audio only card's format,
    # "more" = the Custom export card's format (engine/trim_local.py TRIM_PRESETS groups).
    "trimmer": {"preset": "fit", "fast": "fast_1080", "audio": "mp3", "more": "h264_pcm", "size_mb": 10,
                "hq_gpu": False, "join": False, "merge": False, "dest_mode": "next", "dest": None},
    "trim_template": "{name} (trim {in}-{out}).{ext}",
    # Image Ripper: limits per scan, the full-size helper, how to save, the grid's filters
    "ripper": {"max_image_mb": 25, "max_images": 500, "max_total_mb": 1000, "full_size": True,
               "save_as": "original", "dest_mode": "site", "dest": None, "hide_tiny": True, "min_width": 0,
               "sort": "page"},
    # Design Ripper: the export formats ticked, where to save, font preview on/off
    "design": {"formats": ["ase", "css", "json", "png"], "dest_mode": "site", "dest": None, "font_preview": False},
    # Touch Up: export choices, where to save, how transparency is shown, tolerances
    "touchup": {"format": "png", "quality": 90, "lossless": False, "jpg_background": "#ffffff",
                "size_mode": "as_is", "size_value": 1920, "dest_mode": "next", "dest": None,
                "view_bg": "checker", "tolerance": 18, "wand_tolerance": 20,
                "color": "#000000", "color2": "#ffffff", "recent_colors": []},    # The Brush
}

_lock = threading.Lock()


def load_settings() -> dict[str, Any]:
    """Read settings.json, filling in defaults for any missing keys."""
    ensure_dirs()
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy
    if SETTINGS_FILE.exists():
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                settings.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
                migrate_export_choices(stored, settings)
                if "welcome_done" not in stored:
                    settings["welcome_done"] = True   # People who already use MAGPIE skip the welcome
                if "magpie_folders" not in stored:
                    _leave_localclip(settings)
        except (OSError, ValueError):
            pass  # corrupt file: fall back to defaults rather than refusing to start
    _forget_old_svg_default(settings)
    return settings


def migrate_export_choices(stored: dict[str, Any], settings: dict[str, Any]) -> None:
    """
    The export choices redesign (0.10.0), once, from a settings file written before it:
      purpose "resolve"                -> "watch"; its format + quality are kept as the
                                          Custom export choice (custom_preset / custom_quality)
      Watch with video_preset original -> purpose "custom" with Original (and the Watch quality)
      trimmer.more "wav" / "mp3"        -> the Audio only card's format; Custom export gets H.264 + PCM
      trimmer.preset fast_720           -> the Fast export card remembers 720p
    The old keys (video_preset, resolve_preset, resolve_quality) are dropped on the next save.
    """
    if "custom_preset" not in stored:
        if stored.get("resolve_preset") in ("h264_pcm", "dnxhr_sq", "dnxhr_hq"):
            settings["custom_preset"] = stored["resolve_preset"]
        if stored.get("resolve_quality") in ("best", "2160", "1440", "1080", "720", "480"):
            settings["custom_quality"] = stored["resolve_quality"]
        if stored.get("purpose") == "resolve":
            settings["purpose"] = "watch"
        elif stored.get("purpose") == "watch" and stored.get("video_preset") == "original":
            settings["purpose"] = "custom"
            settings["custom_preset"] = "original"
            if stored.get("quality") in ("best", "2160", "1440", "1080", "720", "480"):
                settings["custom_quality"] = stored["quality"]
    if settings.get("purpose") not in ("watch", "discord", "audio", "custom"):
        settings["purpose"] = "watch"
    tr = stored.get("trimmer")
    if isinstance(tr, dict) and "audio" not in tr:
        new = {**DEFAULT_SETTINGS["trimmer"], **tr}
        if tr.get("more") in ("wav", "mp3"):
            new["audio"] = tr["more"]
            new["more"] = DEFAULT_SETTINGS["trimmer"]["more"]
        if tr.get("preset") in ("wav", "mp3"):
            new["audio"] = tr["preset"]
        if tr.get("preset") == "fast_720":
            new["fast"] = "fast_720"
        settings["trimmer"] = new


OLD_FILENAME_TEMPLATE = "{title} [{in}-{out}] ({platform}).{ext}"


def _leave_localclip(settings: dict[str, Any]) -> None:
    """
    Once, for settings from before the rename: new files go to Videos\\MAGPIE instead of
    Videos\\LocalClip (files already saved stay where they are, so History keeps working),
    and the old default name pattern becomes the plain title. Other choices are kept.
    """
    old = str(default_download_dir().with_name("LocalClip")).lower()

    def moved(folder: Any) -> Any:
        if isinstance(folder, str) and folder.rstrip("\\/").lower() == old:
            return str(default_download_dir())
        return folder

    settings["download_dir"] = moved(settings.get("download_dir"))
    settings["platform_dirs"] = {k: moved(v) for k, v in (settings.get("platform_dirs") or {}).items()}
    for tool in ("converter", "trimmer", "ripper", "design", "touchup"):
        if isinstance(settings.get(tool), dict) and settings[tool].get("dest"):
            settings[tool]["dest"] = moved(settings[tool]["dest"])
    settings["recent_dirs"] = [d for d in settings.get("recent_dirs") or [] if moved(d) == d]
    if settings.get("filename_template") == OLD_FILENAME_TEMPLATE:
        settings["filename_template"] = DEFAULT_SETTINGS["filename_template"]


def _forget_old_svg_default(settings: dict[str, Any]) -> None:
    """Version 0.6 first saved the converter's svg_width default (1024) as if chosen; it now means
    "the SVG's own width", so a stored 1024 is dropped (a 1024 px or smaller SVG still gets 1024)."""
    image = ((settings.get("converter") or {}).get("options") or {}).get("image")
    if isinstance(image, dict) and image.get("svg_width") == 1024:
        image.pop("svg_width")


def save_settings(settings: dict[str, Any]) -> None:
    """Write settings atomically (write temp file, then replace)."""
    ensure_dirs()
    clean = {k: v for k, v in settings.items() if k in DEFAULT_SETTINGS}
    with _lock:
        tmp = SETTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(clean, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS_FILE)
