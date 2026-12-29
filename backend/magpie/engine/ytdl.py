"""
yt-dlp, used as a Python library.

  base_options()   the options every yt-dlp call shares (JS runtime, ffmpeg, cache, cookies)
  open_url()       extraction that switches to another YouTube route when one is refused
  extract()        info extraction only (no download)
  summarize()      the parts of an info dict the UI shows
  friendly_error() turns yt-dlp's error text into a plain-English message
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

import yt_dlp
from yt_dlp.utils import DownloadError, ExtractorError

from .. import config
from ..redact import redact
from .platforms import detect_platform, start_time_from_url
from .tools import Tools

log = logging.getLogger("magpie.engine")


class YtdlLogger:
    """
    Routes yt-dlp's messages into Python logging (redacted), and optionally keeps
    them in a list so callers can inspect them (diagnostics uses the debug header).
    """

    def __init__(self, keep: list[str] | None = None):
        self.keep = keep

    def _store(self, msg: str) -> None:
        if self.keep is not None:
            self.keep.append(msg)

    def debug(self, msg: str) -> None:
        self._store(msg)
        log.debug(redact(msg))

    def info(self, msg: str) -> None:
        self._store(msg)
        log.info(redact(msg))

    def warning(self, msg: str) -> None:
        self._store(msg)
        log.warning(redact(msg))

    def error(self, msg: str) -> None:
        self._store(msg)
        log.error(redact(msg))


def cookie_options(platform_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    """
    Per-platform login choice -> yt-dlp options.
    MAGPIE never opens or copies the cookies itself; yt-dlp reads them directly.
    """
    choice = (settings.get("cookies") or {}).get(platform_id) or {}
    mode = choice.get("mode")
    if mode == "firefox":
        return {"cookiesfrombrowser": ("firefox",)}
    if mode == "file" and choice.get("path"):
        return {"cookiefile": choice["path"]}
    return {}


def base_options(
    tools: Tools,
    settings: dict[str, Any] | None = None,
    url: str | None = None,
    logger: YtdlLogger | None = None,
) -> dict[str, Any]:
    settings = settings or {}
    config.ensure_dirs()
    opts: dict[str, Any] = {
        # Deno is yt-dlp's default JS runtime; we pass the exact path we found so it
        # works even if PATH hasn't been refreshed since Deno was installed.
        "js_runtimes": {"deno": {"path": tools.deno} if tools.deno else {}},
        # Never let yt-dlp fetch JavaScript components from npm/GitHub at runtime.
        # The challenge solver comes from the pinned yt-dlp-ejs package instead.
        "remote_components": [],
        "ffmpeg_location": tools.ffmpeg_dir,
        "cachedir": str(config.YTDLP_CACHE_DIR),
        "logger": logger or YtdlLogger(),
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "noplaylist": True,          # a single-video link with &list= stays a single video
        "socket_timeout": 30,
        "retries": 5,
        "fragment_retries": 10,
        "windowsfilenames": True,
    }
    if url:
        platform_id = detect_platform(url).id
        opts.update(cookie_options(platform_id, settings))
        opts.update(network_options(platform_id, settings))
    return opts


# ---------------------------------------------------------------------------
# YouTube routes
#
# YouTube answers some connections with "Sign in to confirm you're not a bot", and which
# ones changes without notice: the same connection can be refused over IPv6 and fine
# over IPv4 one week, and exactly the other way round the next. So no route is
# trusted for good: open_url() tries the next one when YouTube refuses, and remembers the
# one that worked (each download is its own process, hence a file).
#
#   ipv4 / ipv6   what yt-dlp's --force-ipv4 / --force-ipv6 do
#   embedded      YouTube's embedded player over IPv4: for connections without IPv6. Last,
#                 because videos whose owner forbids embedding don't work there.

YOUTUBE_ROUTES: dict[str, dict[str, Any]] = {
    "ipv4": {"source_address": "0.0.0.0"},
    "ipv6": {"source_address": "::"},
    "embedded": {"source_address": "0.0.0.0",
                 "extractor_args": {"youtube": {"player_client": ["web_embedded"]}}},
}
EMBEDDED_FOR = 6 * 3600        # seconds before the full routes get another chance


def _route_file():
    return config.DATA_DIR / "youtube-route.json"


def youtube_routes(settings: dict[str, Any], now: float | None = None) -> list[str]:
    """The routes in the order to try them: the remembered one first, then the setting's order."""
    ipv4_first = bool(settings.get("youtube_ipv4", True))
    order = ["ipv4", "ipv6", "embedded"] if ipv4_first else ["ipv6", "ipv4", "embedded"]
    try:
        saved = json.loads(_route_file().read_text(encoding="utf-8"))
        route, at = saved["route"], float(saved["at"])
        # Changing the setting starts over; "embedded" is only a stopgap.
        usable = route in order and saved["ipv4_first"] == ipv4_first and not (
            route == "embedded" and (time.time() if now is None else now) - at > EMBEDDED_FOR)
    except (OSError, ValueError, KeyError, TypeError):
        return order
    return [route] + [r for r in order if r != route] if usable else order


def _remember_route(route: str, settings: dict[str, Any]) -> None:
    try:
        _route_file().write_text(json.dumps({
            "route": route, "at": time.time(), "ipv4_first": bool(settings.get("youtube_ipv4", True))}),
            encoding="utf-8")
    except OSError as e:
        log.debug("couldn't remember the YouTube route: %s", e)


def network_options(platform_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The yt-dlp options of the first route to try (nothing for other sites)."""
    return dict(YOUTUBE_ROUTES[youtube_routes(settings)[0]]) if platform_id == "youtube" else {}


# The connection has no such route at all (no IPv6, or no IPv4), as opposed to being offline.
_NO_ROUTE = ("source address", "unreachable", "winerror 10049", "winerror 10051", "winerror 10065")


def _try_next_route(route: str, message: str) -> bool:
    text = message.lower()
    if "not a bot" in text or any(n in text for n in _NO_ROUTE):
        return True
    # A half-working IPv6 connection is common; IPv4 failing like this means "offline".
    return route == "ipv6" and friendly_error(message).code == "network"


def open_url(opts: dict[str, Any], url: str, settings: dict[str, Any] | None = None,
             **kwargs: Any) -> tuple[yt_dlp.YoutubeDL, dict[str, Any]]:
    """
    YoutubeDL(opts).extract_info(url, **kwargs), going through the YouTube routes when
    YouTube refuses one. Returns (ydl, info); the caller closes ydl. Use that ydl for
    everything that follows: stream URLs belong to the route that asked for them.
    On failure ydl is closed and yt-dlp's error is raised as it is.
    """
    settings = settings or {}
    routes = youtube_routes(settings) if detect_platform(url).id == "youtube" else [None]
    first_error: Exception | None = None
    for n, route in enumerate(routes):
        route_opts = {k: v for k, v in opts.items() if k not in ("source_address", "extractor_args")} \
            | YOUTUBE_ROUTES[route] if route else opts
        ydl = yt_dlp.YoutubeDL(route_opts)
        try:
            info = ydl.extract_info(url, **kwargs)
        except (DownloadError, ExtractorError) as e:
            ydl.close()
            if route is None:
                raise
            if not _try_next_route(route, str(e)):
                # The embedded player's own complaints ("can't be embedded") say nothing
                # about the video, so there the first refusal is the honest answer.
                if route == "embedded" and first_error:
                    raise first_error
                raise
            # Prefer reporting the bot check over "this connection has no IPv6".
            if first_error is None or ("not a bot" in str(e).lower() and "not a bot" not in str(first_error).lower()):
                first_error = e
            if n + 1 < len(routes):
                log.warning("YouTube refused the %s route; trying %s", route, routes[n + 1])
            continue
        except BaseException:
            ydl.close()
            raise
        if n:
            log.warning("YouTube works over the %s route; using it from now on", route)
            _remember_route(route, settings)
        return ydl, info
    assert first_error is not None
    raise first_error


# Longest wait we accept for a stream to become available (YouTube asks for a few seconds).
MAX_AVAILABLE_WAIT = 30.0


def seconds_until_available(formats: list[dict[str, Any]], now: float | None = None) -> float:
    """
    YouTube's stream URLs (Dec 2026) only work a few seconds after they were
    handed out: the player response says when, and yt-dlp puts that on each
    format as "available_at" (a Unix time). Asking earlier gets 403 Forbidden.
    yt-dlp's own downloader waits for it ("Sleeping N seconds as required by
    the site"); anything that reads the URLs itself (ffmpeg, the preview proxy)
    must wait too. Returns the seconds left (0 if none), capped.
    """
    at = max((f.get("available_at") or 0 for f in formats if f), default=0)
    left = at - (time.time() if now is None else now)
    return min(max(left, 0.0), MAX_AVAILABLE_WAIT)


def wait_until_available(formats: list[dict[str, Any]], cancel: threading.Event | None = None) -> float:
    """Sleep until the formats' URLs work (see above). Returns how long it waited."""
    left = seconds_until_available(formats)
    if left > 0:
        log.debug("waiting %.1f s for the site's stream URLs to become available", left)
        if cancel is not None:
            cancel.wait(left)
        else:
            time.sleep(left)
    return left


def extract(url: str, tools: Tools, settings: dict[str, Any] | None = None,
            flat_playlist: bool = False, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Info extraction only. Raises EngineError with a friendly message on failure."""
    opts = base_options(tools, settings, url)
    if flat_playlist:
        # List playlist entries without resolving every video (fast for big playlists).
        opts.update({"extract_flat": "in_playlist", "noplaylist": False})
    if extra:
        opts.update(extra)
    try:
        ydl, info = open_url(opts, url, settings, download=False)
        with ydl:
            return ydl.sanitize_info(info)
    except (DownloadError, ExtractorError) as e:
        raise EngineError(friendly_error(str(e))) from e


# ---------------------------------------------------------------------------
# Summaries for the UI

def codec_family(vcodec: str | None) -> str | None:
    v = (vcodec or "").lower()
    if not v or v == "none":
        return None
    if v.startswith(("avc", "h264")):
        return "H.264"
    if v.startswith(("vp09", "vp9")):
        return "VP9"
    if v.startswith(("av01", "av1")):
        return "AV1"
    if v.startswith(("hev", "hvc", "h265", "hevc")):
        return "H.265"
    if v.startswith("vp8"):
        return "VP8"
    return vcodec


def quality_p(width: int | None, height: int | None) -> int | None:
    """
    The "p" number people use for a resolution: the SHORT side. A vertical
    2160x3840 Short is "2160p", the same as a 3840x2160 landscape video.
    """
    if width and height:
        return min(width, height)
    return height or width


def summarize(info: dict[str, Any], url: str) -> dict[str, Any]:
    """Thumbnail, title, uploader, duration, and the available video variants."""
    platform = detect_platform(url)
    variants: dict[tuple, dict[str, Any]] = {}
    has_audio = False
    for f in info.get("formats") or []:
        # yt-dlp uses "none" for "this format definitely has no audio/video" and
        # None for "unknown". Muxed progressive files (Twitch clips, X's MP4s,
        # Instagram's numbered formats) report None, so None counts as "probably".
        if f.get("acodec") != "none":
            has_audio = True
        if f.get("vcodec") == "none" or not (f.get("height") or f.get("width")):
            continue
        p = quality_p(f.get("width"), f.get("height"))
        key = (p, round(f.get("fps") or 0, 2), codec_family(f.get("vcodec")))
        v = variants.setdefault(key, {
            "p": p, "height": f.get("height"), "width": f.get("width"),
            "fps": f.get("fps") or None, "codec": key[2],  # codec None = unknown until downloaded
        })
        # Keep the largest known bitrate for size estimates.
        tbr = f.get("tbr") or f.get("vbr")
        if tbr and tbr > (v.get("tbr") or 0):
            v["tbr"] = tbr
    return {
        "id": info.get("id"),
        "url": url,
        "webpage_url": info.get("webpage_url") or url,
        "platform": asdict(platform),
        "extractor": info.get("extractor_key"),
        "title": info.get("title") or info.get("id") or "untitled",
        "uploader": info.get("uploader") or info.get("channel") or info.get("uploader_id"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "upload_date": info.get("upload_date"),
        "is_live": bool(info.get("is_live")),
        "width": info.get("width"),
        "height": info.get("height"),
        "fps": info.get("fps"),
        "has_audio": has_audio,
        "variants": sorted(variants.values(), key=lambda v: (-(v["p"] or 0), -(v["fps"] or 0))),
        "start_time": start_time_from_url(url),
    }


# ---------------------------------------------------------------------------
# Errors in plain English

@dataclass
class FriendlyError:
    code: str            # private | login | age | blocked | region | unavailable | unsupported | network | live | engine | unknown
    message: str         # plain English, shown in the UI
    detail: str          # yt-dlp's original message (redacted)
    suggest_update: bool # True => show "Update engine" next to the error


class EngineError(Exception):
    def __init__(self, err: FriendlyError):
        super().__init__(err.message)
        self.err = err


# (substring to look for, lower-case) -> (code, message, suggest_update). First match wins.
_ERROR_RULES: list[tuple[tuple[str, ...], str, str, bool]] = [
    (("private video", "this video is private", "this account is private", "is a private"),
     "private", "This video is private. Only the uploader (or approved accounts) can see it.", False),
    (("sign in to confirm your age", "age-restricted", "age restricted", "inappropriate for some users"),
     "age", "This video is age-restricted. It needs a logged-in account: set Login for this platform to Firefox cookies or a cookies.txt file in Settings.", False),
    (("sign in to confirm you", "not a bot"),
     "login", "YouTube is asking to confirm you're not a bot, on every route MAGPIE knows. Wait a while and retry, or set Login for YouTube to Firefox cookies in Settings.", False),
    (("login required", "rate-limit reached or login required", "requires login", "log in", "login to",
      "use --cookies", "cookies-from-browser", "authentication", "you need to log in", "members-only", "subscriber"),
     "login", "This needs a logged-in account. In Settings, set Login for this platform to Firefox cookies or a cookies.txt file (a secondary account is safer).", False),
    (("ip address is blocked", "your ip is blocked", "blocked from accessing"),
     "blocked", "The site refused this video for your connection. Usually it was deleted or isn't available in your region; it can also mean the site is limiting you, so wait a while before retrying.", False),
    (("not available in your country", "geo restrict", "georestrict", "not available from your location",
      "blocked it in your country", "uploader has not made this video available in your country"),
     "region", "This video is region-locked and isn't available in your country.", False),
    (("is not a valid url", "unsupported url"),
     "unsupported", "This link isn't supported. Check it's a link to a video, clip, post or playlist.", False),
    (("this live event will begin", "premieres in", "is_live", "live stream", "currently live"),
     "live", "This is a live stream or an upcoming premiere. Recording live streams isn't supported; try again once it has finished.", False),
    (("video unavailable", "has been removed", "no longer available", "does not exist", "deleted",
      "page not found", "http error 404", "status code 404", "this post is unavailable", "account suspended"),
     "unavailable", "This video is unavailable. It may have been deleted, or the link is wrong.", False),
    (("getaddrinfo failed", "timed out", "connection refused", "network is unreachable",
      "connection reset", "temporary failure in name resolution", "no route to host", "ssl:"),
     "network", "Couldn't reach the site. Check your internet connection and try again.", False),
    (("unable to extract", "unable to download", "nsig", "signature", "requested format is not available",
      "http error 403", "status code 403", "challenge", "no video formats found", "please report this issue",
      "unexpected", "keyerror", "json", "extractor"),
     "engine", "The site seems to have changed and the download engine can't read it. Click \"Update engine\" and try again.", True),
]


def friendly_error(raw: str) -> FriendlyError:
    text = (raw or "").lower()
    for needles, code, message, upd in _ERROR_RULES:
        if any(n in text for n in needles):
            return FriendlyError(code, message, redact(raw), upd)
    return FriendlyError(
        "unknown",
        "The download engine reported an error. If this keeps happening, click \"Update engine\" and try again.",
        redact(raw), True,
    )


ProgressFn = Callable[[dict[str, Any]], None]
