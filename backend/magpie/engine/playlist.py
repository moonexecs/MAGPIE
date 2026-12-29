"""
Listing a playlist (or a pasted list of links) for the batch view, without
downloading anything.

  playlist_url()    the URL to list for a link (a YouTube video with &list= -> its playlist page)
  list_page()       one page of entries via yt-dlp FLAT extraction ("extract_flat": "in_playlist"):
                    titles, durations and thumbnails straight from the playlist page, without
                    resolving every video. Big playlists are listed page by page (lazy loading).
  resolve_link()    one pasted link, extracted on its own (title, duration, thumbnail), for the
                    multi-URL batch; the window asks for these one or two at a time.
  normalize_entry() the row the window shows for an entry (title, uploader, duration,
                    availability, whether it can be selected)
"""
from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from yt_dlp.utils import DownloadError, ExtractorError

from .archive import key_from_info
from .platforms import UNSUPPORTED_NOTE, detect_platform, is_http_url, is_supported
from .tools import Tools
from .ytdl import EngineError, base_options, friendly_error, open_url

PAGE_SIZE = 100            # entries per page of a playlist listing
MAX_PAGE = 500

# What YouTube's playlist page calls entries that can't be watched.
class NotAPlaylist(Exception):
    """The link turned out to be a single video (open it in the trim view instead)."""


_UNAVAILABLE_TITLES = {
    "[private video]": ("private", "Private video"),
    "[deleted video]": ("deleted", "Deleted video"),
    "[unavailable video]": ("deleted", "Unavailable video"),
}


def playlist_url(url: str) -> str:
    """
    The link to list. A YouTube video link that also carries &list= becomes the
    playlist page itself (https://www.youtube.com/playlist?list=...), which
    lists the same entries in a stable order. YouTube "Mix" lists (list=RD...)
    only exist next to their video, so those keep the original link.
    """
    p = urlparse(url.strip())
    if detect_platform(url).id == "youtube":
        lid = (parse_qs(p.query).get("list") or [""])[0]
        if lid and not lid.startswith("RD") and p.path.rstrip("/").lower() != "/playlist":
            return "https://www.youtube.com/playlist?" + urlencode({"list": lid})
    return url.strip()


def _thumbnail(entry: dict[str, Any], want_width: int = 240) -> str | None:
    """A small thumbnail URL (the one closest to ~240 px wide)."""
    thumbs = [t for t in entry.get("thumbnails") or [] if is_http_url(str(t.get("url") or ""))]
    if thumbs:
        best = min(thumbs, key=lambda t: abs((t.get("width") or want_width * 2) - want_width))
        return best["url"]
    t = entry.get("thumbnail")
    return t if isinstance(t, str) and is_http_url(t) else None


def _entry_url(entry: dict[str, Any]) -> str | None:
    for key in ("webpage_url", "url", "original_url"):
        v = entry.get(key)
        if isinstance(v, str) and is_http_url(v):
            return v
    # Some extractors give only an id plus the extractor (e.g. "Youtube").
    if (entry.get("ie_key") or "").lower() == "youtube" and entry.get("id"):
        return f"https://www.youtube.com/watch?v={entry['id']}"
    return None


def availability(entry: dict[str, Any]) -> tuple[str, str, bool]:
    """
    (status, note, selectable). status: ok | private | deleted | login | live | upcoming | nolink |
    unsupported (an entry that lives on another site).
    Private and deleted entries (and live/upcoming streams) can't be selected.
    Login-only entries can (they work once a login is set up in Settings).
    """
    title = str(entry.get("title") or "").strip().lower()
    if title in _UNAVAILABLE_TITLES:
        status, note = _UNAVAILABLE_TITLES[title]
        return status, note, False
    avail = entry.get("availability")
    if avail == "private":
        return "private", "Private video", False
    if avail in ("needs_auth", "subscriber_only", "premium_only"):
        return "login", {"needs_auth": "Needs a login", "subscriber_only": "Members only",
                         "premium_only": "Premium only"}[avail], True
    live = entry.get("live_status")
    if live == "is_live":
        return "live", "Live now (can't record live streams)", False
    if live == "is_upcoming":
        return "upcoming", "Upcoming premiere", False
    if not _entry_url(entry):
        return "nolink", "No link for this entry", False
    if not is_supported(_entry_url(entry) or ""):
        return "unsupported", UNSUPPORTED_NOTE, False
    return "ok", "", True


def normalize_entry(entry: dict[str, Any], index: int, archive=None) -> dict[str, Any]:
    """One row of the batch view (all plain JSON)."""
    status, note, selectable = availability(entry)
    key = key_from_info(entry)
    platform = detect_platform(_entry_url(entry) or "")
    dur = entry.get("duration")
    return {
        "index": index,                                   # position in the playlist, from 1
        "url": _entry_url(entry),
        "id": entry.get("id"),
        "extractor": entry.get("ie_key") or entry.get("extractor_key"),
        "archive_key": key,
        "archived": bool(archive is not None and key and key in archive),
        "title": str(entry.get("title") or entry.get("id") or "untitled"),
        "uploader": entry.get("uploader") or entry.get("channel") or entry.get("uploader_id"),
        "duration": float(dur) if isinstance(dur, (int, float)) and dur > 0 else None,
        "thumbnail_url": _thumbnail(entry),               # the site's URL; app.py swaps in a proxied one
        "platform": platform.id,
        "status": status,
        "note": note,
        "selectable": selectable,
    }


def list_page(url: str, tools: Tools, settings: dict[str, Any], start: int = 1, count: int = PAGE_SIZE,
              archive=None) -> tuple[dict[str, Any], Any]:
    """
    Entries start..start+count-1 of a playlist (flat). Returns (listing, ydl):
    the YoutubeDL stays open so the caller can fetch thumbnails through it.
    """
    start = max(1, int(start))
    count = max(1, min(MAX_PAGE, int(count)))
    opts = base_options(tools, settings, url)
    opts.update({"extract_flat": "in_playlist", "noplaylist": False,
                 "playliststart": start, "playlistend": start + count - 1})
    try:
        ydl, info = open_url(opts, url, settings, download=False)
    except (DownloadError, ExtractorError) as e:
        raise EngineError(friendly_error(str(e))) from e
    if info.get("_type") not in ("playlist", "multi_video"):
        ydl.close()
        raise NotAPlaylist(url)
    entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
    rows = [normalize_entry(e, start + i, archive) for i, e in enumerate(entries)]
    total = info.get("playlist_count")
    total = int(total) if isinstance(total, int) and total >= 0 else None
    more = len(entries) >= count and (total is None or start + count - 1 < total)
    listing = {
        "title": str(info.get("title") or info.get("id") or "Playlist"),
        "uploader": info.get("uploader") or info.get("channel"),
        "platform": detect_platform(url).id,
        "url": url,
        "total": total,
        "start": start,
        "entries": rows,
        "more": bool(more),
    }
    return listing, ydl


def resolve_link(url: str, tools: Tools, settings: dict[str, Any], archive=None) -> tuple[dict[str, Any], Any]:
    """
    One pasted link, extracted on its own. Returns (row, ydl). A link that turns
    out to be a playlist is returned as a row that can't be selected (open it
    on its own instead).
    """
    ydl = None
    try:
        # process=False: no format sorting, and a link that is a playlist isn't expanded.
        ydl, info = open_url(base_options(tools, settings, url), url, settings, download=False, process=False)
        if info.get("_type") in ("url", "url_transparent"):      # a redirect (short link): follow it
            info = ydl.extract_info(url, download=False)
    except (DownloadError, ExtractorError) as e:
        if ydl:
            ydl.close()
        raise EngineError(friendly_error(str(e))) from e
    except Exception:
        if ydl:
            ydl.close()
        raise
    if info.get("_type") in ("playlist", "multi_video"):
        row = normalize_entry({**info, "webpage_url": url, "entries": None}, 0, archive)
        row.update({"status": "playlist", "note": "This link is a playlist: open it on its own",
                    "selectable": False})
        return row, ydl
    row = normalize_entry({**info, "webpage_url": url}, 0, archive)
    if info.get("is_live"):
        row.update({"status": "live", "note": "Live now (can't record live streams)", "selectable": False})
    return row, ydl
