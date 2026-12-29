"""
Preview before download: pick a small stream to watch, and proxy it.

The window can't play the site's stream directly: the URLs need the HTTP
headers and cookies yt-dlp found (TikTok, Instagram), YouTube's URLs are tied
to the extraction, and a page at 127.0.0.1 can't send those itself. So:

  1. /api/info extracts the video once (yt-dlp, no download) and creates an
     "item": the info, a living YoutubeDL (its cookie jar holds the site's
     cookies), and a table of *routes*.
  2. A route maps an opaque random id to one URL yt-dlp resolved (the low-res
     preview stream, its thumbnail), plus the headers to send with it.
  3. GET /preview/<id> looks the id up and fetches that URL through yt-dlp's
     own networking (headers + cookies), passing the browser's Range header
     through so the <video> element can seek.
  4. HLS playlists (Twitch VODs, some X videos) are rewritten: every playlist,
     segment, key and init-segment URI in them becomes another registered id.

This is NOT an open proxy: there is no way to ask for an arbitrary URL. Only
ids registered for one of the last few items work; older items are dropped
(and their ids with them).

Fallbacks, chosen by the window when this fails:
  - YouTube: the official IFrame player (its JS API reports the current time).
  - Otherwise: the thumbnail + typed timestamps.
"""
from __future__ import annotations

import logging
import re
import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Iterator
from urllib.parse import urljoin, urlparse

from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError, RequestError
from yt_dlp.utils import DownloadError, ExtractorError

from .engine.platforms import detect_platform
from .engine.tools import Tools
from .engine.ytdl import (EngineError, base_options, codec_family, friendly_error, open_url, quality_p,
                          wait_until_available)

log = logging.getLogger("magpie.preview")

MAX_ITEMS = 8                    # items (opened links, batch listings) kept; older ones are forgotten
MAX_ROUTES_PER_ITEM = 50_000     # a 5-hour Twitch VOD has ~1900 segments per variant
MAX_PLAYLIST_BYTES = 8 << 20
# Open-ended "bytes=N-" requests are turned into bounded ones: some sites
# (YouTube) throttle open-ended ranges to playback speed. The browser simply
# asks for the next piece.
RANGE_CHUNK = 4 << 20
READ_BLOCK = 256 << 10

# Response headers passed back to the window (never Set-Cookie or the like).
_PASS_HEADERS = ("content-type", "content-length", "content-range", "accept-ranges", "last-modified")

# Codecs Edge WebView2 plays without extra Windows extensions (H.265 needs one).
_PLAYABLE = {None, "H.264", "VP9", "VP8", "AV1"}


@dataclass
class Route:
    url: str
    kind: str                        # "media" (passthrough) | "playlist" (HLS, rewritten) | "image"
    headers: dict[str, str]


@dataclass
class Item:
    id: str
    url: str
    ydl: Any                         # yt_dlp.YoutubeDL kept open for its cookies/headers
    info: dict[str, Any]
    available_at: float = 0.0        # the stream URLs work from this Unix time (YouTube; 0 = now)
    routes: dict[str, Route] = field(default_factory=dict)
    by_url: dict[str, str] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def register(self, url: str, kind: str, headers: dict[str, str] | None = None) -> str:
        """Give a URL an opaque id (the same id again for the same URL). Returns /preview/<id>."""
        if not re.match(r"https?://", url or ""):
            raise ValueError("only http(s) URLs can be previewed")
        with self.lock:
            rid = self.by_url.get(url)
            if rid is None:
                if len(self.routes) >= MAX_ROUTES_PER_ITEM:
                    raise ValueError("too many preview routes for one item")
                rid = secrets.token_urlsafe(12)
                self.routes[rid] = Route(url, kind, dict(headers or {}))
                self.by_url[url] = rid
        return f"/preview/{rid}"


class PreviewRegistry:
    """The active items and their routes (thread-safe)."""

    def __init__(self, max_items: int = MAX_ITEMS):
        self.max_items = max_items
        self._items: OrderedDict[str, Item] = OrderedDict()
        self._route_owner: dict[str, str] = {}       # route id -> item id
        self._lock = threading.Lock()

    def add(self, item: Item) -> None:
        with self._lock:
            self._items[item.id] = item
            while len(self._items) > self.max_items:
                _, old = self._items.popitem(last=False)
                self._forget(old)

    def _forget(self, item: Item) -> None:
        for rid in list(item.routes):
            self._route_owner.pop(rid, None)
        try:
            item.ydl.close()
        except Exception:
            pass

    def item(self, item_id: str) -> Item | None:
        with self._lock:
            it = self._items.get(item_id)
            if it:
                self._items.move_to_end(item_id)          # recently used
            return it

    def register(self, item: Item, url: str, kind: str, headers: dict[str, str] | None = None) -> str:
        path = item.register(url, kind, headers)
        with self._lock:
            if item.id in self._items:
                self._route_owner[path.rsplit("/", 1)[1]] = item.id
        return path

    def lookup(self, route_id: str) -> tuple[Item, Route] | None:
        """The route for an id, only if it belongs to an active item."""
        with self._lock:
            item_id = self._route_owner.get(route_id)
            item = self._items.get(item_id) if item_id else None
        if not item:
            return None
        route = item.routes.get(route_id)
        return (item, route) if route else None

    def close(self) -> None:
        with self._lock:
            for it in self._items.values():
                self._forget(it)
            self._items.clear()


# ---------------------------------------------------------------------------
# Opening a link


def open_item(registry: PreviewRegistry, url: str, tools: Tools, settings: dict[str, Any]) -> tuple[Item, dict]:
    """Extract the video (no download), register its preview routes. Returns (item, preview descriptor)."""
    opts = base_options(tools, settings, url)
    try:
        ydl, info = open_url(opts, url, settings, download=False)
    except (DownloadError, ExtractorError) as e:
        raise EngineError(friendly_error(str(e))) from e
    item = Item(id=secrets.token_urlsafe(9), url=url, ydl=ydl, info=info)
    registry.add(item)
    return item, describe_preview(registry, item)


def _fmt_headers(fmt: dict[str, Any], info: dict[str, Any]) -> dict[str, str]:
    return dict(fmt.get("http_headers") or info.get("http_headers") or {})


def choose_preview_format(info: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """
    ("file", fmt) for a small muxed MP4/WebM, or ("hls", fmt) for a muxed HLS
    stream, or None. Prefers H.264 around 360-480p (quick to load and seek).
    """
    fmts = [f for f in info.get("formats") or [] if not f.get("is_live")]

    def muxed(f: dict) -> bool:
        return f.get("vcodec") != "none" and f.get("acodec") != "none"

    def score(f: dict) -> tuple:
        p = quality_p(f.get("width"), f.get("height")) or 480
        fam = codec_family(f.get("vcodec"))
        return (0 if fam in ("H.264", None) else 1, abs(p - 420), f.get("filesize") or f.get("tbr") or 0)

    files = [f for f in fmts if muxed(f) and (f.get("protocol") in ("http", "https"))
             and (f.get("ext") in ("mp4", "webm", "mov", "m4v")) and codec_family(f.get("vcodec")) in _PLAYABLE
             and re.match(r"https?://", f.get("url") or "")]
    if files:
        return "file", min(files, key=score)
    hls = [f for f in fmts if (f.get("protocol") or "").startswith("m3u8")
           and codec_family(f.get("vcodec")) in _PLAYABLE and (muxed(f) or f.get("manifest_url"))]
    if hls:
        return "hls", min(hls, key=lambda f: (0 if muxed(f) else 1, *score(f)))
    if not any(f.get("vcodec") != "none" and (f.get("height") or f.get("width")) for f in fmts):
        # A song (SoundCloud): listen to the smallest stream the window can play.
        songs = [f for f in fmts if f.get("acodec") != "none" and re.match(r"https?://", f.get("url") or "")]
        plain = [f for f in songs if f.get("protocol") in ("http", "https") and f.get("ext") in ("mp3", "m4a", "ogg", "opus")]
        streams = [f for f in songs if (f.get("protocol") or "").startswith("m3u8")]
        if plain or streams:
            return ("file" if plain else "hls"), min(plain or streams, key=lambda f: f.get("abr") or 999)
    return None


def describe_preview(registry: PreviewRegistry, item: Item) -> dict[str, Any]:
    """What the window should play, plus the fallbacks it can switch to."""
    info = item.info
    platform = detect_platform(item.url).id
    out: dict[str, Any] = {"kind": "none", "src": None, "thumbnail": None, "embed": None}
    if info.get("thumbnail"):
        try:
            out["thumbnail"] = registry.register(item, info["thumbnail"], "image")
        except ValueError:
            pass
    if platform == "youtube" and info.get("id"):
        out["embed"] = {"provider": "youtube", "video_id": info["id"]}
    chosen = choose_preview_format(info)
    if chosen:
        kind, fmt = chosen
        headers = _fmt_headers(fmt, info)
        item.available_at = float(fmt.get("available_at") or 0)
        if kind == "hls":
            # The master playlist (all variants + audio) if yt-dlp kept it,
            # else this muxed variant on its own.
            src = fmt.get("manifest_url") if not (fmt.get("vcodec") != "none" and fmt.get("acodec") != "none") \
                and fmt.get("height") else fmt.get("url")
            src = src or fmt.get("url")
            out["src"] = registry.register(item, src, "playlist", headers)
        else:
            out["src"] = registry.register(item, fmt["url"], "media", headers)
        out["kind"] = kind
        out["format_id"] = fmt.get("format_id")
        out["height"] = fmt.get("height")
    elif out["embed"]:
        out["kind"] = "embed"
    return out


# ---------------------------------------------------------------------------
# Proxying


def bounded_range(range_header: str | None, chunk: int = RANGE_CHUNK) -> str | None:
    """
    'bytes=100-' -> 'bytes=100-4194403'; a bounded or suffix range is kept as it is.
    None stays None (whole file).
    """
    if not range_header:
        return None
    m = re.fullmatch(r"\s*bytes=(\d+)-\s*", range_header)
    if m:
        start = int(m.group(1))
        return f"bytes={start}-{start + chunk - 1}"
    if re.fullmatch(r"\s*bytes=(\d+-\d+|-\d+)\s*", range_header):
        return range_header.strip()
    return None          # multi-range or junk: ask for the whole thing


def rewrite_playlist(text: str, base_url: str, register) -> str:
    """
    Rewrite an HLS playlist so every URI points back at our proxy.
    `register(url, kind)` returns the proxied path. In a master playlist the
    URIs are other playlists; in a media playlist they are segments/keys/maps.
    """
    master = "#EXT-X-STREAM-INF" in text or "#EXT-X-MEDIA:" in text
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            out.append("")
            continue
        if s.startswith("#"):
            tag = s.split(":", 1)[0]
            playlist_tag = tag in ("#EXT-X-MEDIA", "#EXT-X-I-FRAME-STREAM-INF")

            def sub(m: re.Match) -> str:
                kind = "playlist" if playlist_tag else "media"
                return f'URI="{register(urljoin(base_url, m.group(1)), kind)}"'

            out.append(re.sub(r'URI="([^"]+)"', sub, line))
        else:
            out.append(register(urljoin(base_url, s), "playlist" if master else "media"))
    return "\n".join(out) + "\n"


@dataclass
class Upstream:
    status: int
    headers: dict[str, str]
    body: Iterator[bytes] | None = None
    text: str | None = None


def fetch(registry: PreviewRegistry, item: Item, route: Route, range_header: str | None) -> Upstream:
    """Open the upstream URL for a route (blocking; call from a worker thread)."""
    # YouTube's stream URLs answer 403 for the first few seconds (see
    # engine.ytdl.seconds_until_available); hold the request until they work.
    if route.kind != "image":
        wait_until_available([{"available_at": item.available_at}])
    headers = dict(route.headers)
    headers["Accept-Encoding"] = "identity"          # byte ranges must match the bytes we pass on
    if route.kind == "media":
        rng = bounded_range(range_header)
        if rng:
            headers["Range"] = rng
    try:
        resp = item.ydl.urlopen(Request(route.url, headers=headers))
    except HTTPError as e:
        status = e.status
        e.close()
        return Upstream(status if status in (403, 404, 410, 416) else 502, {})
    except (RequestError, OSError) as e:
        log.warning("preview fetch failed: %s", type(e).__name__)
        return Upstream(502, {})
    ctype = (resp.headers.get("Content-Type") or "").lower()
    path = urlparse(resp.url or route.url).path.lower()
    if route.kind == "playlist" or "mpegurl" in ctype or path.endswith(".m3u8"):
        try:
            raw = resp.read(MAX_PLAYLIST_BYTES + 1)
        finally:
            resp.close()
        if len(raw) > MAX_PLAYLIST_BYTES:
            return Upstream(502, {})
        text = raw.decode("utf-8", errors="replace")
        if not text.lstrip().startswith("#EXTM3U"):
            return Upstream(502, {})
        base = resp.url or route.url

        def reg(u: str, kind: str) -> str:
            return registry.register(item, u, kind, route.headers)

        return Upstream(200, {"content-type": "application/vnd.apple.mpegurl"},
                        text=rewrite_playlist(text, base, reg))
    out_headers = {k: v for k in _PASS_HEADERS if (v := resp.headers.get(k))}
    if route.kind == "image" and not out_headers.get("content-type", "").startswith("image/"):
        out_headers["content-type"] = "image/jpeg"
    if route.kind == "media":
        out_headers.setdefault("accept-ranges", "bytes")

    def body() -> Iterator[bytes]:
        try:
            while True:
                block = resp.read(READ_BLOCK)
                if not block:
                    break
                yield block
        except (RequestError, OSError):
            pass        # the window seeked away; normal
        finally:
            resp.close()

    return Upstream(resp.status, out_headers, body=body())
