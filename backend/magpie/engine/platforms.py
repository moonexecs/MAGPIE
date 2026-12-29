"""
URL helpers that need no network access:
  - which platform a link belongs to
  - a start timestamp embedded in the link (?t=90, &t=1m30s, Twitch ?t=1h2m3s)
  - whether the link is (or contains) a playlist
  - splitting a pasted block of text into URLs
  - parsing timecodes typed by the user (83.5, 1:23, 1:23:45.250)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse


@dataclass(frozen=True)
class Platform:
    id: str        # youtube | twitch | tiktok | x | instagram | soundcloud | other
    name: str      # display name
    supported: bool   # False => the Downloader refuses the link


PLATFORMS = {
    "youtube": Platform("youtube", "YouTube", True),
    "twitch": Platform("twitch", "Twitch", True),
    "tiktok": Platform("tiktok", "TikTok", True),
    "x": Platform("x", "X / Twitter", True),
    "instagram": Platform("instagram", "Instagram", True),
    "soundcloud": Platform("soundcloud", "SoundCloud", True),     # sound only
    "other": Platform("other", "Other site", False),
}

# Registered domains per platform. A host matches if it IS the domain or ends with ".<domain>".
_DOMAINS = {
    "youtube": ["youtube.com", "youtu.be", "youtube-nocookie.com"],
    "twitch": ["twitch.tv"],
    "tiktok": ["tiktok.com"],
    "x": ["x.com", "twitter.com"],
    "instagram": ["instagram.com"],
    "soundcloud": ["soundcloud.com"],
}


def _host(url: str) -> str:
    try:
        return (urlparse(url.strip()).hostname or "").lower()
    except ValueError:
        return ""


def detect_platform(url: str) -> Platform:
    host = _host(url)
    for pid, domains in _DOMAINS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return PLATFORMS[pid]
    return PLATFORMS["other"]


# The Downloader takes these six sites only. The window shows the same words
# before it asks the server (frontend/src/linkLogic.ts; a test keeps the two in step).
UNSUPPORTED_NOTE = "MAGPIE can't download from this site yet."
UNSUPPORTED_MESSAGE = (UNSUPPORTED_NOTE + " Please use a YouTube, Twitch, TikTok, X, Instagram or SoundCloud link.")

# Sites that only have sound: a video format makes no sense for their links.
AUDIO_ONLY = {"soundcloud"}

SPOTIFY_MESSAGE = ("Spotify songs are copy-protected, so MAGPIE can't download them. "
                   "Try the same song on YouTube or SoundCloud.")


def refusal(url: str) -> str:
    """Why a link is refused (is_supported said no)."""
    host = _host(url)
    return SPOTIFY_MESSAGE if host == "spotify.com" or host.endswith(".spotify.com") or host == "spotify.link" \
        else UNSUPPORTED_MESSAGE


def is_supported(url: str) -> bool:
    """Is this a link the Downloader accepts? (YouTube, Twitch, TikTok, X/Twitter, Instagram)"""
    return detect_platform(url).supported


def is_http_url(text: str) -> bool:
    try:
        p = urlparse(text.strip())
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.hostname)


def split_urls(text: str) -> list[str]:
    """
    Pull every http(s) URL out of a pasted block (one per line, or separated by
    spaces/commas). Keeps order, drops duplicates.
    """
    seen: set[str] = set()
    urls: list[str] = []
    for token in re.split(r"[\s,]+", text or ""):
        token = token.strip().strip("<>\"'")
        if is_http_url(token) and token not in seen:
            seen.add(token)
            urls.append(token)
    return urls


# ---------------------------------------------------------------------------
# Timestamps embedded in URLs

_HMS = re.compile(r"^(?:(?P<h>\d+)h)?(?:(?P<m>\d+)m)?(?:(?P<s>\d+(?:\.\d+)?)s?)?$", re.I)


def parse_url_time(value: str) -> float | None:
    """'90' -> 90, '90s' -> 90, '1m30s' -> 90, '1h2m3s' -> 3723, '01h02m03s' -> 3723, '1:30' -> 90."""
    value = (value or "").strip()
    if not value:
        return None
    if ":" in value:
        return parse_timecode(value)
    m = _HMS.match(value)
    if not m or not any(m.groupdict().values()):
        return None
    h = int(m.group("h") or 0)
    mi = int(m.group("m") or 0)
    s = float(m.group("s") or 0)
    return h * 3600 + mi * 60 + s


def start_time_from_url(url: str) -> float | None:
    """Start time encoded in a link, if any. Looks at t=, start=, time_continue= and #t=."""
    try:
        p = urlparse(url.strip())
    except ValueError:
        return None
    query = parse_qs(p.query)
    for key in ("t", "start", "time_continue"):
        if key in query:
            t = parse_url_time(query[key][0])
            if t is not None:
                return t
    # Fragment form: https://youtu.be/xyz#t=1m5s
    if p.fragment.startswith("t="):
        return parse_url_time(p.fragment[2:])
    return None


# ---------------------------------------------------------------------------
# Playlists

@dataclass(frozen=True)
class PlaylistKind:
    is_playlist: bool       # the link is a playlist page
    video_with_list: bool   # the link is a single video that ALSO carries a playlist (&list=)


def playlist_kind(url: str) -> PlaylistKind:
    try:
        p = urlparse(url.strip())
    except ValueError:
        return PlaylistKind(False, False)
    platform = detect_platform(url).id
    query = parse_qs(p.query)
    path = p.path.rstrip("/").lower()

    if platform == "youtube":
        has_list = "list" in query
        has_video = "v" in query or p.hostname == "youtu.be" or path.startswith("/shorts/")
        if path == "/playlist" and has_list:
            return PlaylistKind(True, False)
        if has_list and has_video:
            return PlaylistKind(False, True)
        # Channel pages like /@name/videos are also lists of videos.
        if re.match(r"^/(@[^/]+|c/[^/]+|channel/[^/]+|user/[^/]+)(/(videos|shorts|streams))?$", path):
            return PlaylistKind(True, False)
        return PlaylistKind(False, False)

    if platform == "twitch":
        # Collections, and channel video lists (twitch.tv/<channel>/videos)
        if "/collections/" in path or path.endswith("/videos") or path.endswith("/clips"):
            return PlaylistKind(True, False)
        return PlaylistKind(False, False)

    if platform == "soundcloud":
        # /user, /user/tracks, /user/sets/name ... are lists; /user/track is one song.
        parts = [x for x in path.split("/") if x]
        lists = ("tracks", "albums", "sets", "reposts", "likes", "spotlight")
        if (p.hostname or "").startswith("on."):            # a share link: only known once opened
            return PlaylistKind(False, False)
        return PlaylistKind(len(parts) == 1 or (len(parts) >= 2 and parts[1] in lists), False)

    return PlaylistKind(False, False)


# ---------------------------------------------------------------------------
# Timecodes typed by the user

def parse_timecode(text: str) -> float | None:
    """
    Accepts:  83.5   1:23   1:23.5   1:23:45.250   (and 1h2m3s style)
    Returns seconds as float, or None if it can't be parsed.
    """
    text = (text or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    parts = text.split(":")
    if 2 <= len(parts) <= 3 and all(re.fullmatch(r"\d+(\.\d+)?", x) for x in parts):
        # Only the last part may have a fraction.
        if any("." in x for x in parts[:-1]):
            return None
        nums = [float(x) for x in parts]
        if any(n >= 60 for n in nums[1:]):
            return None
        total = 0.0
        for n in nums:
            total = total * 60 + n
        return total
    if re.search(r"[hms]", text, re.I):
        return parse_url_time(text)
    return None


def format_timecode(seconds: float, ms: bool = True) -> str:
    """3723.25 -> '1:02:03.250' ; 83.5 -> '1:23.500'. Used in UI and filenames."""
    if seconds < 0:
        seconds = 0
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, msec = divmod(rem, 1000)
    base = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
    return f"{base}.{msec:03d}" if ms else base
