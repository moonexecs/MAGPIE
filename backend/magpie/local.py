"""
Local files the user chose (the Trimmer and Image Ripper reuse it).

The window never sends a file path to read. A file becomes known to MAGPIE only
when the user picks it in the native Open dialog, drops it from Explorer (the
desktop window gives Python the full path), or types/pastes its path (the
browser-pane test mode). Each one is checked, then given a random opaque id:

  register(path)        -> LocalFile (absolute, not a network share, an existing
                           regular file; folders expand to the media files in them)
  get(id)               -> LocalFile or None (ids are the only handle the page has)
  thumbnail(id, ffmpeg) -> a small JPEG in data/tmp/thumbs (served at /local-thumb/<id>)
  public(f)             -> what the page may see: id, name, folder, size, the probe

Routes that serve file bytes (/local/<id>, /local-thumb/<id>) look files up by
id only: there is no ?path= anywhere. Thumbnails and SVG rasters live in
data/tmp and are deleted on exit (close()).
"""
from __future__ import annotations

import logging
import secrets
import shutil
import struct
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config
from .engine import convert
from .engine.tools import NO_WINDOW

log = logging.getLogger("magpie.local")

MAX_FILES = 5000                 # registered per run
MAX_FOLDER_FILES = 500           # taken from one dropped/picked folder
MAX_RASTER_BYTES = 200 * 1024 * 1024

MEDIA_EXTS = {
    # images
    ".png", ".jpg", ".jpeg", ".jfif", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif", ".heic", ".heif",
    ".svg", ".apng", ".ico",
    # video
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".flv", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg",
    ".3gp", ".ogv",
    # audio
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff", ".alac", ".mka",
}

# Content types for /local/<id> (the page shows these; anything else isn't served).
CONTENT_TYPES = {
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".jfif": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif", ".bmp": "image/bmp",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg",
    ".flac": "audio/flac",
}


class LocalPathError(ValueError):
    """A path MAGPIE won't read (with a message for the window)."""


@dataclass
class LocalFile:
    id: str
    path: Path
    size: int
    mtime: float
    info: dict[str, Any] | None = None
    error: str | None = None
    rasters: dict[int, Path] = field(default_factory=dict)   # SVG drawn by the window, by width

    @property
    def name(self) -> str:
        return self.path.name


def check_path(raw: Any) -> Path:
    """A path the user typed/dropped/picked -> a resolved, existing path (file or folder). Raises LocalPathError."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 2000 or "\0" in raw:
        raise LocalPathError("That isn't a file path.")
    text = raw.strip().strip('"')
    if text.startswith(("\\\\", "//")):
        raise LocalPathError("Files on network shares aren't supported. Copy the file to this computer first.")
    p = Path(text)
    if not p.is_absolute():
        raise LocalPathError("Use the file's full path, like D:\\Videos\\clip.mkv.")
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise LocalPathError(f"{p.name or text} isn't there (moved or deleted?).") from None
    if str(p).startswith("\\\\"):
        raise LocalPathError("Files on network shares aren't supported. Copy the file to this computer first.")
    if not (p.is_file() or p.is_dir()):
        raise LocalPathError(f"{p.name} isn't a normal file.")
    return p


class LocalFiles:
    def __init__(self, tmp_dir: Path | None = None):
        self._files: dict[str, LocalFile] = {}
        self._by_path: dict[str, str] = {}
        self._lock = threading.Lock()
        self._thumb_locks: dict[str, threading.Lock] = {}
        self.tmp_dir = tmp_dir

    @property
    def thumbs_dir(self) -> Path:
        return (self.tmp_dir or config.TMP_DIR) / "thumbs"

    @property
    def raster_dir(self) -> Path:
        return (self.tmp_dir or config.TMP_DIR) / "raster"

    # --- registering ---------------------------------------------------------------

    def register(self, raw: Any) -> LocalFile:
        p = check_path(raw)
        if p.is_dir():
            raise LocalPathError(f"{p.name} is a folder.")
        key = str(p).lower()
        with self._lock:
            fid = self._by_path.get(key)
            if fid and fid in self._files:
                f = self._files[fid]
                st = p.stat()
                if st.st_size != f.size or st.st_mtime != f.mtime:      # changed on disk: probe again
                    f.size, f.mtime, f.info, f.error = st.st_size, st.st_mtime, None, None
                return f
            if len(self._files) >= MAX_FILES:
                raise LocalPathError("Too many files open in MAGPIE. Restart it to start fresh.")
            st = p.stat()
            f = LocalFile(id=secrets.token_urlsafe(12), path=p, size=st.st_size, mtime=st.st_mtime)
            self._files[f.id] = f
            self._by_path[key] = f.id
            return f

    def register_many(self, paths: list[Any]) -> tuple[list[LocalFile], list[str]]:
        """Files and folders (a folder adds the media files directly inside it). Returns (files, problems)."""
        files: list[LocalFile] = []
        problems: list[str] = []
        for raw in paths:
            try:
                p = check_path(raw)
                if p.is_dir():
                    kids = sorted((c for c in p.iterdir() if c.is_file() and c.suffix.lower() in MEDIA_EXTS),
                                  key=lambda c: c.name.lower())
                    if not kids:
                        problems.append(f"{p.name}: no media files in this folder.")
                    if len(kids) > MAX_FOLDER_FILES:
                        problems.append(f"{p.name}: only the first {MAX_FOLDER_FILES} files were added.")
                    for c in kids[:MAX_FOLDER_FILES]:
                        files.append(self.register(str(c)))
                else:
                    files.append(self.register(str(p)))
            except LocalPathError as e:
                problems.append(str(e))
            except OSError as e:
                problems.append(f"Couldn't read that: {e.strerror or e}")
        seen: set[str] = set()
        unique = [f for f in files if not (f.id in seen or seen.add(f.id))]
        return unique, problems

    def get(self, fid: Any) -> LocalFile | None:
        if not isinstance(fid, str) or len(fid) > 64:
            return None
        return self._files.get(fid)

    def forget(self, ids: list[Any]) -> int:
        n = 0
        with self._lock:
            for fid in ids:
                f = self._files.pop(fid, None) if isinstance(fid, str) else None
                if f:
                    self._by_path.pop(str(f.path).lower(), None)
                    n += 1
                    for p in [self.thumbs_dir / f"{f.id}.jpg", *f.rasters.values()]:
                        p.unlink(missing_ok=True)
        return n

    # --- facts -------------------------------------------------------------------------

    def ensure_probe(self, f: LocalFile, ffprobe: str | None) -> LocalFile:
        if f.info is None and f.error is None:
            if not ffprobe:
                f.error = "ffprobe wasn't found. Check the Engine page."
            else:
                try:
                    f.info = convert.probe(ffprobe, f.path)
                except (OSError, subprocess.SubprocessError) as e:
                    f.error = f"Couldn't read the file ({type(e).__name__})."
            if f.info and f.info.get("kind") == "unknown":
                f.error = "MAGPIE can't read this file: no picture or sound found in it."
        return f

    def public(self, f: LocalFile) -> dict[str, Any]:
        info = f.info or {}
        groups = convert.groups_for(info) if info else []
        return {
            "id": f.id, "name": f.name, "folder": str(f.path.parent), "size": f.size,
            "kind": info.get("kind") or "unknown", "groups": groups, "error": f.error,
            "info": info or None,
            "thumb": f"/local-thumb/{f.id}" if self._thumbable(f) else None,
            "src": f"/local/{f.id}" if f.path.suffix.lower() in CONTENT_TYPES else None,
            "exists": f.path.is_file(),
        }

    @staticmethod
    def _thumbable(f: LocalFile) -> bool:
        info = f.info or {}
        if info.get("kind") in ("image", "video"):
            return True
        return bool(info.get("cover"))

    # --- thumbnails and SVG rasters ----------------------------------------------------------

    def thumbnail(self, f: LocalFile, ffmpeg: str | None) -> Path | None:
        """A JPEG of at most 240x160 (a frame 10 % in for videos, the cover art for songs). Cached."""
        info = f.info or {}
        if info.get("svg"):
            return f.path                                      # served as SVG in an <img>
        if not ffmpeg or not self._thumbable(f):
            return None
        out = self.thumbs_dir / f"{f.id}.jpg"
        lock = self._thumb_locks.setdefault(f.id, threading.Lock())
        with lock:
            if out.is_file():
                return out
            self.thumbs_dir.mkdir(parents=True, exist_ok=True)
            v = info.get("video") or {}
            seek: list[str] = []
            if info.get("kind") == "video" and info.get("duration"):
                seek = ["-ss", f"{min(info['duration'] * 0.1, 30):.2f}"]
            if info.get("kind") == "audio":
                src = f"0:{info['cover']['index']}"
            else:
                src = v.get("input") or f"0:{v.get('index') or 0}"
            graph = (f"[{src}]scale=240:160:force_original_aspect_ratio=decrease:flags=bilinear,"
                     "format=rgba,split[a][b];[a]drawbox=x=0:y=0:w=iw:h=ih:color=0x2b2f35:t=fill:replace=1[bg];"
                     "[bg][b]overlay=format=auto,format=yuvj420p[t]")
            tmp = out.with_suffix(".part.jpg")
            try:
                r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", *seek,
                                    "-i", str(f.path), "-filter_complex", graph, "-map", "[t]", "-frames:v", "1",
                                    "-q:v", "4", "-f", "image2", "-update", "1", str(tmp)],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   creationflags=NO_WINDOW, timeout=60)
            except (OSError, subprocess.SubprocessError):
                return None
            if r.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
                tmp.unlink(missing_ok=True)
                return None
            tmp.replace(out)
            return out

    def save_raster(self, f: LocalFile, data: bytes) -> tuple[Path, int, int]:
        """A PNG the window drew from an SVG -> data/tmp/raster/<id>-<w>.png. Returns (path, w, h)."""
        if not (f.info or {}).get("svg"):
            raise LocalPathError("Only SVG files are drawn by the window.")
        if len(data) > MAX_RASTER_BYTES:
            raise LocalPathError("That drawing is too big.")
        w, h = png_size(data)
        self.raster_dir.mkdir(parents=True, exist_ok=True)
        out = self.raster_dir / f"{f.id}-{w}.png"
        out.write_bytes(data)
        f.rasters[w] = out
        return out, w, h

    def close(self) -> None:
        """Delete thumbnails and SVG rasters (they only live for this run)."""
        for d in (self.thumbs_dir, self.raster_dir):
            shutil.rmtree(d, ignore_errors=True)


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_size(data: bytes) -> tuple[int, int]:
    """Width/height from a PNG's IHDR. Raises LocalPathError if it isn't a PNG."""
    if len(data) < 24 or data[:8] != PNG_SIGNATURE or data[12:16] != b"IHDR":
        raise LocalPathError("That isn't a PNG image.")
    w, h = struct.unpack(">II", data[16:24])
    if not (0 < w <= 16384 and 0 < h <= 16384):
        raise LocalPathError("That image size isn't allowed.")
    return w, h
