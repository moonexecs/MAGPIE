"""
Metadata carried into the output file.

  tags_from_info()   title / artist (+ album / date for music) from yt-dlp's info
  metadata_args()    the "-metadata key=value" arguments for ffmpeg
  fetch_cover()      download the thumbnail and convert it to JPEG
  wants_cover()      whether a preset gets cover art (setting + container rules)

Rules:
  - every output: title = video title, artist = creator/uploader
  - MP3, M4A, MP4 (H.264), Original: + the thumbnail as cover art (JPEG)
  - Resolve presets (.mov): tags only, no cover (an extra picture stream can
    confuse Resolve's import)
  - WAV: title + artist as RIFF INFO tags (ffmpeg writes INAM / IART), no cover
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .ffmpeg import convert_image_to_jpeg
from .presets import Preset

log = logging.getLogger("magpie.metadata")

MAX_THUMBNAIL_BYTES = 15 * 1024 * 1024


def tags_from_info(info: dict[str, Any]) -> dict[str, str]:
    """Pick the tags. Music sites (e.g. YouTube Music) also give album / artist / release year."""
    tags: dict[str, str] = {}
    title = info.get("title") or info.get("track") or info.get("id")
    if title:
        tags["title"] = str(title)
    artists = info.get("artists") or ([info["artist"]] if info.get("artist") else None)
    artist = ", ".join(str(a) for a in artists) if artists else (
        info.get("uploader") or info.get("channel") or info.get("creator") or info.get("uploader_id"))
    if artist:
        tags["artist"] = str(artist)
    if info.get("album"):
        tags["album"] = str(info["album"])
    year = info.get("release_year") or str(info.get("release_date") or "")[:4]
    if year:
        tags["date"] = str(year)
    return tags


def metadata_args(tags: dict[str, str], strip_source: bool = True) -> list[str]:
    """
    ffmpeg arguments that set the tags. With strip_source, the source's own
    global tags (encoder strings, site junk) are dropped first.
    """
    args = ["-map_metadata", "-1"] if strip_source else []
    for k, v in tags.items():
        # Newlines confuse some taggers; keep each value on one line.
        args += ["-metadata", f"{k}={' '.join(str(v).split())}"]
    return args


def wants_cover(preset: Preset, settings: dict[str, Any], ext: str | None = None) -> bool:
    """Cover art only where it is allowed, if the setting is on (default on)."""
    if not settings.get("embed_thumbnail", True) or not preset.cover_art:
        return False
    if preset.id == "original":
        # WebM (and anything unusual) has no standard cover-art slot.
        return (ext or "").lower() in ("mp4", "m4a", "mov", "mkv", "mp3")
    return True


def _best_thumbnail_url(info: dict[str, Any]) -> str | None:
    """yt-dlp sorts info['thumbnails'] worst->best and puts the best in info['thumbnail']."""
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = [t for t in info.get("thumbnails") or [] if t.get("url")]
    return thumbs[-1]["url"] if thumbs else None


def fetch_cover(ydl, info: dict[str, Any], ffmpeg: str, work_dir: Path) -> Path | None:
    """
    Download the thumbnail through yt-dlp's own HTTP stack (same headers and
    cookies as the video) and convert it to JPEG. Returns None on any problem:
    cover art is a nice-to-have, never a reason to fail a download.
    """
    url = _best_thumbnail_url(info)
    if not url or not url.startswith(("http://", "https://")):
        return None
    raw = work_dir / "thumb.src"
    try:
        from yt_dlp.networking import Request

        with ydl.urlopen(Request(url, headers=info.get("http_headers") or {})) as resp:
            data = resp.read(MAX_THUMBNAIL_BYTES + 1)
        if not data or len(data) > MAX_THUMBNAIL_BYTES:
            return None
        raw.write_bytes(data)
    except Exception as e:  # network errors, 404s: just skip the cover
        log.info("cover art skipped (thumbnail download failed: %s)", type(e).__name__)
        return None
    jpg = work_dir / "cover.jpg"
    if not convert_image_to_jpeg(ffmpeg, raw, jpg):
        log.info("cover art skipped (thumbnail could not be converted)")
        return None
    return jpg
