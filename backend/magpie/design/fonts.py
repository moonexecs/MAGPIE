"""
Fonts for the Design Ripper: weight names, where a font comes from, official links,
and which font each text role really uses.

Where a font comes from (in this order):
  google     its files come from fonts.gstatic.com / a fonts.googleapis.com stylesheet, or
             its name (or the real name inside the file) is in google_fonts.json
  adobe      loaded from use.typekit.net / p.typekit.net (Adobe Fonts)
  fontshare  loaded from api.fontshare.com / cdn.fontshare.com
  self       the site serves the file itself (@font-face on its own host or a CDN)
  system     a font that comes with Windows / macOS (Arial, Segoe UI, Helvetica...)
  generic    serif, sans-serif, system-ui...: whatever the computer picks

Links are built HERE from fixed templates (never a URL from the page or the font file),
and only for google / adobe / fontshare. Everything else is shown as text only.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

GOOGLE_FILE = Path(__file__).with_name("google_fonts.json")

WEIGHT_NAMES = {100: "Thin", 200: "Extra Light", 300: "Light", 400: "Regular", 500: "Medium", 600: "Semi Bold",
                700: "Bold", 800: "Extra Bold", 900: "Black"}
GENERIC = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif",
           "ui-monospace", "ui-rounded", "emoji", "math", "fangsong", "-apple-system", "blinkmacsystemfont",
           "inherit", "initial", "unset"}
# Fonts that come with Windows or macOS (lower case). Names that are ALSO Google Fonts (Roboto, Ubuntu...)
# are matched against Google's list first.
SYSTEM = {s.lower() for s in (
    "Arial", "Arial Black", "Arial Narrow", "Helvetica", "Helvetica Neue", "Segoe UI", "Segoe UI Variable",
    "Segoe UI Emoji", "Segoe UI Symbol", "Segoe Print", "Segoe Script", "Tahoma", "Verdana", "Georgia",
    "Times New Roman", "Times", "Courier New", "Courier", "Trebuchet MS", "Impact", "Comic Sans MS", "Calibri",
    "Calibri Light", "Cambria", "Cambria Math", "Consolas", "Candara", "Constantia", "Corbel", "Franklin Gothic Medium",
    "Lucida Grande", "Lucida Sans Unicode", "Lucida Sans", "Lucida Console", "Palatino Linotype", "Palatino",
    "Book Antiqua", "Garamond", "Gill Sans", "Gill Sans MT", "Futura", "Optima", "Avenir", "Avenir Next", "Menlo",
    "Monaco", "SF Pro", "SF Pro Text", "SF Pro Display", "SF Mono", "San Francisco", "Apple Color Emoji",
    "Apple SD Gothic Neo", "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Meiryo", "Yu Gothic", "Microsoft YaHei",
    "PingFang SC", "Malgun Gothic", "MS Gothic", "Century Gothic", "Baskerville", "Didot", "American Typewriter",
    "Bahnschrift", "Sitka", "Ebrima", "Gadugi", "Leelawadee UI", "Nirmala UI", "Sylfaen", "Symbol", "Webdings",
    "Wingdings", "Marlett", "Liberation Sans", "Liberation Serif", "DejaVu Sans", "DejaVu Serif", "Noto Color Emoji")}
_STYLE_WORDS = re.compile(r"[\s_-]*(thin|hairline|extra ?light|ultra ?light|light|book|regular|normal|medium|"
                          r"semi ?bold|demi ?bold|bold|extra ?bold|ultra ?bold|heavy|black|italic|oblique|"
                          r"variable|vf|web|webfont|text|display|pro)$", re.I)


def key(name: str) -> str:
    """Matching key: case, spaces, hyphens and underscores ignored."""
    return re.sub(r"[\s_\-'\"]+", "", (name or "").lower())


def parse_weight(v: Any) -> int | None:
    """'700' / 'bold' / 'normal' / 650.5 -> an int weight; None if unreadable."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(round(v)) if 1 <= v <= 1000 else None
    s = str(v or "").strip().lower()
    if s in ("normal", "regular", ""):
        return 400
    if s == "bold":
        return 700
    if s in ("lighter",):
        return 300
    if s in ("bolder",):
        return 800
    try:
        w = float(s.split()[0])
    except (ValueError, IndexError):
        return None
    return int(round(w)) if 1 <= w <= 1000 else None


def weight_range(v: str) -> tuple[int, int] | None:
    """An @font-face font-weight descriptor '300 800' -> (300, 800); a single weight -> None."""
    parts = str(v or "").split()
    if len(parts) == 2:
        lo, hi = parse_weight(parts[0]), parse_weight(parts[1])
        if lo and hi and lo < hi:
            return lo, hi
    return None


def weight_name(w: int | None) -> str:
    """700 -> 'Bold'; 650 -> 'Semi Bold' (the nearest name)."""
    if not w:
        return ""
    near = min(WEIGHT_NAMES, key=lambda k: (abs(k - w), k))
    return WEIGHT_NAMES[near]


def weight_label(w: int | None) -> str:
    """700 -> 'Bold (700)'."""
    return f"{weight_name(w)} ({w})" if w else ""


@lru_cache(maxsize=1)
def _google() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(GOOGLE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {key(f["family"]): f for f in data.get("families", []) if isinstance(f, dict) and f.get("family")}


def google_lookup(name: str) -> dict[str, Any] | None:
    """The Google Fonts entry for a family name (exact key first, then without style words like 'Bold')."""
    g = _google()
    k = key(name)
    if not k:
        return None
    if k in g:
        return g[k]
    base = name
    for _ in range(3):
        nb = _STYLE_WORDS.sub("", base).strip()
        if nb == base or not nb:
            break
        base = nb
        if key(base) in g:
            return g[key(base)]
    return None


def is_generic(name: str) -> bool:
    return (name or "").strip().lower() in GENERIC


def is_system(name: str) -> bool:
    n = (name or "").strip().lower()
    return n in SYSTEM or _STYLE_WORDS.sub("", n).strip() in SYSTEM


def host_source(url: str) -> str | None:
    """google | adobe | fontshare from where a font file or stylesheet is loaded; None for anything else."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return None
    if host in ("fonts.gstatic.com", "fonts.googleapis.com"):
        return "google"
    if host in ("use.typekit.net", "p.typekit.net", "use.typekit.com"):
        return "adobe"
    if host in ("api.fontshare.com", "cdn.fontshare.com"):
        return "fontshare"
    return None


def fontshare_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def official_link(family: str, source: str) -> tuple[str, str] | None:
    """(url, label) for google / adobe / fontshare, built from fixed templates; None otherwise."""
    if source == "google":
        g = google_lookup(family)
        name = g["family"] if g else family
        return "https://fonts.google.com/specimen/" + quote(name.replace(" ", "+"), safe="+"), "Google Fonts"
    if source == "adobe":
        return "https://fonts.adobe.com/search?query=" + quote(family, safe=""), "Adobe Fonts (search)"
    if source == "fontshare":
        slug = fontshare_slug(family)
        return ("https://www.fontshare.com/fonts/" + slug, "Fontshare") if slug else None
    return None


# The only links "Open font page" may open (checked again by the server before opening one).
LINK_PREFIXES = ("https://fonts.google.com/specimen/", "https://fonts.adobe.com/search?query=",
                 "https://www.fontshare.com/fonts/")


def link_allowed(url: Any) -> bool:
    return isinstance(url, str) and len(url) < 400 and url.startswith(LINK_PREFIXES) and \
        not any(c in url for c in " \t\r\n\"'<>\\")


# The only links "Open font page" may open (checked again by the server before opening one).
LINK_PREFIXES = ("https://fonts.google.com/specimen/", "https://fonts.adobe.com/search?query=",
                 "https://www.fontshare.com/fonts/")


def link_allowed(url: Any) -> bool:
    return isinstance(url, str) and len(url) < 400 and url.startswith(LINK_PREFIXES) and \
        not any(c in url for c in " \t\r\n\"'<>\\")


SOURCE_LABELS = {"google": "Google Fonts", "adobe": "Adobe Fonts", "fontshare": "Fontshare",
                 "self": "Self-hosted by the site", "system": "System font (comes with Windows/macOS)",
                 "generic": "The computer's default", "unknown": "Not found"}


def classify(family: str, hosts: set[str], has_face: bool) -> str:
    """Where a family comes from (see the module docstring). `hosts` = sources of its files/stylesheets."""
    for s in ("google", "adobe", "fontshare"):
        if s in hosts:
            return s
    if is_generic(family):
        return "generic"
    if google_lookup(family):
        return "google"
    if has_face:
        return "self"
    if is_system(family):
        return "system"
    return "unknown"


def first_real(stack: list[str]) -> str:
    """The first family in a stack that isn't a generic keyword ('' if none)."""
    return next((f for f in stack if not is_generic(f)), stack[0] if stack else "")


ROLE_LABELS = {"h1": "Heading 1", "h2": "Heading 2", "h3": "Heading 3", "h4": "Heading 4", "h5": "Heading 5",
               "h6": "Heading 6", "body": "Body text", "link": "Links", "button": "Buttons", "nav": "Navigation",
               "input": "Inputs", "small": "Small print", "quote": "Quotes", "code": "Code"}
ROLE_ORDER = list(ROLE_LABELS)
