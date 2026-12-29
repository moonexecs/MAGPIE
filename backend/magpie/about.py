"""
The About page: MAGPIE's version, release notes and the open-source parts it is
built from, with their licences.

NOTICES is the single list of components. THIRD-PARTY-NOTICES.txt in the project root is
written from it by `python scripts/write_notices.py` (a test fails if the two drift apart).
Versions are read from the installed packages at run time where possible, so the page never
shows a stale number; the table only fixes the licence, the link and what the part is for.
"""
from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path

from . import __version__, config, packaged

# --- Release notes: newest first. One line per change, in plain words. ---
RELEASES: list[dict] = [
    {"version": "1.1.1", "title": "Portable fix", "notes": [
        "The portable version starts again after a normal download and unzip. Windows marks downloaded files, and that "
        "stopped the window from opening.",
    ]},
    {"version": "1.1.0", "title": "Your feedback", "notes": [
        "Saving is the same in every tool: a name, the folder and one big button with the size on it, always in view. "
        "MAGPIE keeps the folder you picked last.",
        "The finer controls moved to Advanced options, so they are there when you want them.",
        "Drag files onto a tool's name at the top to open them right there. Pictures dragged from Google, Discord or any "
        "web page open too.",
        "GIFs: shorten the clip, change its speed, crop it and pick any width.",
        "SoundCloud songs, sets and artists can be downloaded.",
        "YouTube: when it asks for the \"not a bot\" check, MAGPIE tries other ways in by itself.",
        "There is a portable version now: a zip to unpack and run, with nothing to install. The installer lets you pick the folder.",
        "MAGPIE tells you when a newer version of itself is out, with a button to the download page. Nothing installs by itself.",
        "A cleaner player bar, timeline and parts row in the Downloader and the Trimmer.",
        "New downloads go to Videos\\MAGPIE. Files you already saved stay where they are.",
    ]},
    {"version": "DEMO v1.0", "title": "The demo", "notes": [
        "The first public demo. A short welcome shows each time MAGPIE opens, and the version stands at the bottom of the window.",
        "Website Ripper: every image has an Edit button that opens it in Touch Up. Before, it was only in the big view.",
        "Touch Up: dragging a corner of a layer resizes it around its middle, so it stays in place.",
        "The logo on this page is no longer squashed.",
    ]},
    {"version": "0.18.0", "title": "Layers", "notes": [
        "Touch Up has layers. Drop or paste a picture while one is open and it lands on top as its own layer; the "
        "Layers panel shows, hides, renames, reorders, fades, duplicates and deletes them.",
        "The Move tool (V) drags a layer, resizes it at the corners and turns it at the round handle, as often as "
        "you like without it getting blurrier. Arrow keys nudge it.",
        "Every tool works on the layer you picked, the Image menu on the whole picture, and Save & Export makes one "
        "flat picture of what you see. With one layer, Touch Up works as before.",
        "Opening another picture is in the Image menu (Ctrl+O). MAGPIE asks before layers are lost.",
    ]},
    {"version": "0.17.0", "title": "Draw, erase, restore", "notes": [
        "Touch Up's brush is now three tools. The Brush (B) paints with a colour, with size, hardness and opacity. "
        "The Eraser (E) only erases. The Restore brush (R) brings erased parts of the picture back.",
        "A colour panel for the Brush: a colour square with a hue strip, a hex box, two colours to swap (X), the last "
        "ones you used, and picking from the picture (Alt+click). MAGPIE remembers your colours.",
        "With a selection, all three stay inside it. [ and ] change the brush size.",
        "Every tab stays in view in narrow windows, and History offers the saved picture for pictures you had pasted.",
    ]},
    {"version": "0.16.0", "title": "A calmer Touch Up", "notes": [
        "Touch Up has a new layout: tools as icons on the left, menus for Image, Adjust and Effects at the top, and a "
        "panel on the right that shows only what you need for what you're doing. Everything it could do is still there.",
        "Remove background has its own icon, the three lassos share one, and pictures open with the common jobs one click away.",
        "Save & Export is one button at the top right (or Ctrl+S) with format, size, folder and copy together.",
        "A video link pasted on Home now shows in the Downloader's link bar, with a moving bar while it is being read.",
    ]},
    {"version": "0.15.0", "title": "Faster start, clearer links", "notes": [
        "Home shows at once when MAGPIE opens. The graphics card check that used to hold it up for about two "
        "seconds now runs in the background.",
        "The Downloader takes YouTube, Twitch, TikTok, X and Instagram links only. A link from another site says so "
        "right away instead of opening a video that can't be previewed. More platforms are coming later.",
        "In a pasted list, links from other sites are marked and skipped; the rest download as usual.",
        "Any other web page can still go to the Website Ripper for its images or design.",
    ]},
    {"version": "0.14.1", "title": "Website Ripper", "notes": [
        "The Image Ripper and the Design Ripper are now one tool, the Website Ripper, with two sides: Images and "
        "Design. The five tools fit on one row on Home and in the top bar.",
        "\"Are you sure?\" questions (discarding Touch Up edits, forgetting the history, emptying the archive) "
        "now open in MAGPIE's own window instead of a browser pop-up.",
    ]},
    {"version": "0.14.0", "title": "Touch Up", "notes": [
        "A sixth tool, Touch Up: the small image fixes that used to mean opening Photoshop. Open, drop or paste "
        "(Ctrl+V) a picture.",
        "Remove a solid background in one click, with clean edges (no dark fringe) and the holes inside letters; "
        "or click it away with the magic wand and touch up with a brush.",
        "Make a logo one colour (red to white), replace a colour, adjust hue, saturation, brightness and contrast.",
        "Rotate, flip and trim the empty edges, then save as PNG, WebP or JPG. History lists every edit with Edit again.",
        "Everything happens on this computer: nothing is uploaded, and no AI is used.",
    ]},
    {"version": "0.13.0", "title": "Design Ripper", "notes": [
        "A fifth tool, the Design Ripper: paste a web page and get its colours (hex, RGB, HSL), its fonts by role "
        "with links to their official pages, type sizes, contrast, CSS variables, shadows, gradients, spacing and breakpoints.",
        "Deep scan measures what the page really shows; Browse it yourself works here too.",
        "Export the palette for Photoshop/Illustrator (.ase), GIMP/Krita (.gpl), CSS, JSON or as a picture, or copy it all as text.",
        "Home offers Get its design for any web page; History lists exports with Scan again.",
    ]},
    {"version": "0.12.0", "title": "First-run welcome and About", "notes": [
        "A first-run welcome on Home: what each tool does, where files go, and a folder picker.",
        "This About page: version, privacy, your data folder, open-source licences and these notes.",
        "App data moved to %LOCALAPPDATA%\\MAGPIE (your settings, history and archive were copied over).",
        "New installs save to Videos\\MAGPIE; the launcher is MAGPIE.bat.",
        "Clearer error messages and better screen-reader labels.",
    ]},
    {"version": "0.11.0", "title": "Merging clips", "notes": [
        "Downloader: several segments of one video can be joined into one clip.",
        "Trimmer: merge clips from different files into one video, in the order of the strip (drag to reorder).",
    ]},
    {"version": "0.10.0", "title": "Export choices", "notes": [
        "Watch · Discord ready · Audio only · Custom export in the Downloader; Resolve formats moved into Custom export.",
        "Discord ready (fit under 10/25/50 MB) in the Downloader too.",
        "Trimmer cards regrouped, with Audio only one click away. A Close button for the Downloader.",
    ]},
    {"version": "0.9.0", "title": "New look and Home", "notes": [
        "Magpie blue instead of yellow, a Home screen with a smart paste box and recent activity.",
        "Sharper SVG → PNG in the Converter; the Image Ripper's folder picker fixed.",
    ]},
    {"version": "0.8.0", "title": "Image Ripper", "notes": ["Save every image of a web page; Deep scan and Browse it yourself."]},
    {"version": "0.7.0", "title": "Clip Trimmer", "notes": ["Trim your own files: Discord ready, fast exports, several segments."]},
    {"version": "0.6.0", "title": "File Converter", "notes": ["Convert videos, audio and pictures (including SVG and HEIC)."]},
    {"version": "0.5.0", "title": "History and settings", "notes": ["History, logins, Update engine, settings, desktop shortcut."]},
    {"version": "0.4.0", "title": "Playlists and batches", "notes": ["Pick videos from a playlist or paste many links at once."]},
    {"version": "0.3.0", "title": "The window", "notes": ["Preview a video and mark the part you want before downloading."]},
    {"version": "0.2.0", "title": "Sections", "notes": ["Download only the part you need, in formats that drop into DaVinci Resolve."]},
    {"version": "0.1.0", "title": "First engine", "notes": ["Whole videos and audio from YouTube, Twitch, TikTok, X and Instagram."]},
]

# --- Open-source parts. kind: "program" (a separate exe MAGPIE runs), "python", "web" (in the window). ---
NOTICES: list[dict] = [
    {"name": "yt-dlp", "kind": "python", "package": "yt-dlp", "license": "Unlicense (public domain)",
     "url": "https://github.com/yt-dlp/yt-dlp", "use": "finds and downloads the videos"},
    {"name": "yt-dlp-ejs", "kind": "python", "package": "yt-dlp-ejs", "license": "Unlicense, MIT and ISC",
     "url": "https://github.com/yt-dlp/ejs", "use": "YouTube's JavaScript challenge solver"},
    {"name": "FFmpeg + ffprobe", "kind": "program", "license": "GPL v3 (Gyan.dev full build)",
     "url": "https://ffmpeg.org", "use": "cutting, converting and joining media; run as a separate program",
     "note": "The unchanged build from gyan.dev. Source code: https://ffmpeg.org/download.html"},
    {"name": "Deno", "kind": "program", "license": "MIT", "url": "https://deno.com",
     "use": "runs YouTube's challenge script for yt-dlp; a separate program"},
    {"name": "Python", "kind": "program", "license": "PSF License", "url": "https://www.python.org",
     "use": "the language MAGPIE's engine is written in"},
    {"name": "Microsoft Edge WebView2", "kind": "program", "license": "Microsoft software licence (part of Windows 11)",
     "url": "https://developer.microsoft.com/microsoft-edge/webview2/", "use": "draws the window"},
    {"name": "Starlette", "kind": "python", "package": "starlette", "license": "BSD-3-Clause",
     "url": "https://www.starlette.io", "use": "the local server between the window and the engine"},
    {"name": "Uvicorn", "kind": "python", "package": "uvicorn", "license": "BSD-3-Clause",
     "url": "https://www.uvicorn.org", "use": "runs the local server (127.0.0.1 only)"},
    {"name": "pywebview", "kind": "python", "package": "pywebview", "license": "BSD-3-Clause",
     "url": "https://pywebview.flowrl.com", "use": "the desktop window"},
    {"name": "pythonnet", "kind": "python", "package": "pythonnet", "license": "MIT",
     "url": "https://github.com/pythonnet/pythonnet", "use": "lets pywebview talk to WebView2"},
    {"name": "clr_loader", "kind": "python", "package": "clr_loader", "license": "MIT",
     "url": "https://github.com/pythonnet/clr-loader", "use": "part of pythonnet"},
    {"name": "proxy_tools", "kind": "python", "package": "proxy_tools", "license": "MIT",
     "url": "https://github.com/jtushman/proxy_tools", "use": "used by pywebview"},
    {"name": "bottle", "kind": "python", "package": "bottle", "license": "MIT",
     "url": "https://bottlepy.org", "use": "used by pywebview"},
    {"name": "AnyIO", "kind": "python", "package": "anyio", "license": "MIT",
     "url": "https://github.com/agronholm/anyio", "use": "used by Starlette"},
    {"name": "h11", "kind": "python", "package": "h11", "license": "MIT",
     "url": "https://github.com/python-hyper/h11", "use": "used by Uvicorn"},
    {"name": "click", "kind": "python", "package": "click", "license": "BSD-3-Clause",
     "url": "https://palletsprojects.com/p/click/", "use": "used by Uvicorn"},
    {"name": "typing_extensions", "kind": "python", "package": "typing_extensions", "license": "PSF-2.0",
     "url": "https://github.com/python/typing_extensions", "use": "used by several packages"},
    {"name": "cffi", "kind": "python", "package": "cffi", "license": "MIT-0",
     "url": "https://cffi.readthedocs.io", "use": "used by pythonnet"},
    {"name": "pycparser", "kind": "python", "package": "pycparser", "license": "BSD-3-Clause",
     "url": "https://github.com/eliben/pycparser", "use": "used by cffi"},
    {"name": "Requests", "kind": "python", "package": "requests", "license": "Apache-2.0",
     "url": "https://requests.readthedocs.io", "use": "used by yt-dlp"},
    {"name": "urllib3", "kind": "python", "package": "urllib3", "license": "MIT",
     "url": "https://urllib3.readthedocs.io", "use": "used by yt-dlp"},
    {"name": "charset-normalizer", "kind": "python", "package": "charset-normalizer", "license": "MIT",
     "url": "https://github.com/jawah/charset_normalizer", "use": "used by Requests"},
    {"name": "idna", "kind": "python", "package": "idna", "license": "BSD-3-Clause",
     "url": "https://github.com/kjd/idna", "use": "used by Requests"},
    {"name": "certifi", "kind": "python", "package": "certifi", "license": "MPL-2.0",
     "url": "https://github.com/certifi/python-certifi", "use": "trusted certificates for yt-dlp"},
    {"name": "Brotli", "kind": "python", "package": "brotli", "license": "MIT",
     "url": "https://github.com/google/brotli", "use": "used by yt-dlp"},
    {"name": "websockets", "kind": "python", "package": "websockets", "license": "BSD-3-Clause",
     "url": "https://github.com/python-websockets/websockets", "use": "used by yt-dlp"},
    {"name": "PyCryptodomex", "kind": "python", "package": "pycryptodomex", "license": "BSD-2-Clause and public domain",
     "url": "https://www.pycryptodome.org", "use": "used by yt-dlp"},
    {"name": "Mutagen", "kind": "python", "package": "mutagen", "license": "GPL-2.0-or-later",
     "url": "https://github.com/quodlibet/mutagen", "use": "installed with yt-dlp (MAGPIE tags files with FFmpeg)"},
    {"name": "React", "kind": "web", "npm": "react", "license": "MIT", "url": "https://react.dev",
     "use": "the window's interface"},
    {"name": "React DOM", "kind": "web", "npm": "react-dom", "license": "MIT", "url": "https://react.dev",
     "use": "the window's interface"},
    {"name": "hls.js", "kind": "web", "npm": "hls.js", "license": "Apache-2.0",
     "url": "https://github.com/video-dev/hls.js", "use": "plays HLS previews (Twitch, some YouTube)"},
]

PACKAGE_JSON = config.ROOT / "frontend" / "package.json"
NOTICES_FILE = config.ROOT / "THIRD-PARTY-NOTICES.txt"
KIND_TITLES = {"program": "Programs MAGPIE runs", "python": "Python packages", "web": "In the window"}


def _npm_versions(path: Path = PACKAGE_JSON) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {**data.get("devDependencies", {}), **data.get("dependencies", {})}
    except (OSError, ValueError):
        return {}


def notices() -> list[dict]:
    """NOTICES with a version filled in where one can be found (else "")."""
    npm = _npm_versions()
    out = []
    for n in NOTICES:
        version = ""
        if n.get("package"):
            try:
                version = importlib.metadata.version(n["package"])
            except importlib.metadata.PackageNotFoundError:
                if packaged.FROZEN:
                    continue                             # not part of the installed program (Mutagen)
        elif n.get("npm"):
            version = npm.get(n["npm"], "")
        out.append({k: v for k, v in n.items() if k not in ("package", "npm")} | {"version": version})
    return out


def info() -> dict:
    """What /api/about returns."""
    return {
        "version": __version__,
        "data_dir": str(config.DATA_DIR),
        "releases": RELEASES,
        "notices": notices(),
    }


def notices_text(without: tuple[str, ...] = ()) -> str:
    """The THIRD-PARTY-NOTICES.txt text (no versions: they change with every update).
    `without`: names that aren't in the installed program (installer/build.py)."""
    lines = [
        "MAGPIE: third-party notices",
        "",
        "MAGPIE is built from the open-source parts below. Each keeps its own licence;",
        "follow the link for its full licence text and source code.",
        "FFmpeg and Deno are separate programs that MAGPIE starts; they are not part of MAGPIE's code.",
        "",
    ]
    for kind, title in KIND_TITLES.items():
        lines += [title, "-" * len(title)]
        for n in NOTICES:
            if n["kind"] != kind or n["name"] in without:
                continue
            lines.append(f"{n['name']}: {n['license']}")
            lines.append(f"    {n['url']}")
            lines.append(f"    {n['use']}")
            if n.get("note"):
                lines.append(f"    {n['note']}")
        lines.append("")
    return "\n".join(lines)


def known_url(url: str) -> bool:
    """Only links from this file may be opened from the About page."""
    return any(url == n["url"] for n in NOTICES) or url == "https://ffmpeg.org/download.html"
