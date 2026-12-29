"""
MAGPIE's local web server (Starlette): the window's only backend.

  /auth?t=...            one-time start link -> session cookie (security.py)
  /                      the built React app (frontend/dist), with the API token in a <meta> tag
  /preview/<id>          preview proxy (preview.py): only ids registered for an active item
  /api/state             settings + the preset/purpose catalog + tool status (tools.nvenc is null until
                         the background check is done; then SSE {"type": "tools", "nvenc": bool})
  /api/settings          POST: change settings (only known keys, validated)
  /api/info              POST {url}: video info + preview + size rates (or "this is a playlist")
  /api/filename          POST: live preview of the output file name
  /api/free-space        POST {path}: free space on that folder's drive
  /api/fit-estimate      POST {item_id, size_mb, lengths}: Discord ready, before downloading
  /api/pick-folder       POST: native folder dialog (desktop window only)
  /api/jobs              GET: list   POST: start one job per segment
  /api/jobs/<id>/cancel  POST
  /api/jobs/<id>/remove  POST (finished jobs only)
  /api/jobs/<id>/open    POST {action: open | reveal | copy}  (the job's own output file only)
  /api/events            SSE stream of job + batch updates
  Batches (batch.py):
  /api/playlist          POST {url, start, count, list_id}: one page of a playlist (flat listing)
  /api/resolve           POST {url, list_id}: one pasted link, for the multi-URL batch view
  /api/batches           GET: list   POST: start a batch download
  /api/batches/<id>/<action>               pause | resume | cancel | retry | remove | export
  /api/batches/<id>/items/<item>/<action>  pause | resume | cancel | retry
  History, settings and the engine:
  /api/jobs/<id>/retry   POST: start a failed/cancelled download again
  /api/history           GET ?kind=downloads|batches&q=&offset=&status=: the SQLite history (history.py)
  /api/history/downloads/<id>/<action>   open | reveal | copy | copy_link | remove
  /api/pick-cookie-file  POST: native Open dialog for a cookies.txt (returns the path only)
  /api/history/batches/<id>              GET: a past batch with its items and reasons
  /api/history/batches/<id>/<action>     remove | copy_failed
  /api/history/clear     POST: forget all history (files stay)
  /api/archive           GET: data/archive.txt (count + lines)    /api/archive/clear  POST
  /api/update            GET: engine update state   /api/update/check  POST   /api/update/start  POST
  /api/diagnostics       GET: versions, JS runtime, NVENC, logins (modes only)
  /api/diagnostics/log   POST {action: text | copy | save}: the redacted debug log
  File Converter (local.py, engine/convert.py):
  /api/local/pick        POST: native Open dialog (multi-select) -> registered files (opaque ids)
  /api/local/probe       POST {paths}: typed/pasted paths -> registered files (browser-pane testing too)
  /api/local/forget      POST {ids}
  /api/local/<id>/raster POST image/png body: an SVG the window drew at the chosen size
  /local/<id>            GET: a registered file's bytes (Range), known media types only
  /local-thumb/<id>      GET: a small JPEG of a registered file
  /api/convert/plan      POST {items: [{file_id, target, options}], dest_mode, dest}: what each would do
  /api/convert           POST (same body): one job per file in the shared queue
  Dropped files arrive from the window's drop handler (__main__.py), not over HTTP,
  and are announced with the SSE event {"type": "local_files"}.
  Clip Trimmer (trim.py, engine/trim_local.py):
  /api/trim/preview      POST {file_id}: play it directly (/local/<id>) or start a 540p proxy
                         (progress: SSE {"type": "trim_preview"})
  /local-preview/<id>    GET: the finished proxy of a registered file (Range)
  /api/trim/plan         POST {items: [{file_id, segments, preset, options}], dest_mode, dest}: what each
                         would make (sizes, times, the real keyframe cut for Original, the names)
  /api/trim              POST (same body): one job per output file in the shared queue
                         With "merge": true (2+ items, in the strip's order) the plan
                         also has {merge: {plan, name, dest}} and /api/trim makes ONE job that
                         merges every clip's segments into one video
  /api/clipboard/file    POST {job_id} | {history_id}: put a file MAGPIE made on the clipboard (CF_HDROP),
                         so Ctrl+V in Discord attaches it
  Image Ripper (ripper/):
  /api/ripper/scan       POST {url, mode: quick|deep|browse} -> a new scan; {scan_id, mode: deep|browse} adds
                         a deep scan / a browse window to one (progress: SSE {"type": "ripper"})
  /api/ripper/<scan>     GET: the scan with its images   DELETE: forget it and delete its cache
  /api/ripper/<scan>/stop POST (in browse mode: closes the window, keeps what was collected)
  /api/ripper/<scan>/collect POST: browse mode, collect what the visible window shows now
  /ripper/<image id>     GET: one cached image (opaque id; only images of the user's own scans, never a URL)
  /api/ripper/raster/<image id>?w=  POST image/png: an SVG the window drew (for Save as PNG/JPG)
  /api/ripper/download   POST {scan_id, ids, save_as, dest_mode, dest}: one job that saves the selection
                         from the cache (nothing is fetched again)
  /api/ripper/copy       POST {id, what: url | file}: the image's link, or the cached file, on the clipboard
  Design Ripper (design/, scans of kind "design" in the same ScanManager):
  /api/design/scan       POST {url, mode} | {scan_id, mode: deep|browse} (progress: SSE {"type": "design"})
  /api/design/<scan>     GET: the scan with its report   DELETE: forget it
  /api/design/<scan>/stop | /collect   POST, as for the Image Ripper
  /api/design/<scan>/png POST image/png: palette.png, drawn by the window
  /design/img/<image id> GET: a brand image (logo, icon, share image, hero) of a design scan
  /api/design/font/<id>  GET: a cached font file's bytes for the preview (never offered for saving)
  /api/design/export     POST {scan_id, formats, dest_mode, dest}: one job that saves the chosen files
  /api/design/open-font  POST {scan_id, font_id}: open the family's official page (the server's own link)
  /api/design/copy       POST {scan_id, what: text | css}: the report on the clipboard
  Touch Up (touchup.py; the pixels are edited in the window):
  /api/touchup/decode/<file id>  POST: a registered picture the window can't show, as a PNG (FFmpeg)
  /api/touchup/save      POST image/png + query {format, quality, lossless, background, dest_mode, dest, file_id}:
                         one job that saves the edited picture (PNG copied, WebP/JPG through FFmpeg)

Every request first passes security.GuardMiddleware (Host, Origin, cookie, token).
Request bodies are validated by hand (no FastAPI).
"""
from __future__ import annotations

import asyncio
import contextlib
import html
import json
import logging
import re
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import __version__, about, app_update, config, cookies, desktop, diagnostics
from . import trim as trimmod
from .batch import BatchManager, failed_list_text
from .clipboard import ClipboardWatcher
from .history import History, failed_text
from .engine import convert, paths, presets
from .engine import trim_local
from .engine import tools as toolmod
from .engine.archive import Archive, archive_key, key_from_info
from .engine.playlist import NotAPlaylist, list_page, playlist_url, resolve_link
from .engine.platforms import (AUDIO_ONLY, UNSUPPORTED_NOTE, refusal, detect_platform, is_http_url, is_supported,
                               playlist_kind, split_urls)
from .engine.ytdl import EngineError, summarize
from .events import Broker
from .jobs import JobManager, clean_stale_temp
from .local import CONTENT_TYPES, LocalFiles, LocalPathError
from .preview import Item, PreviewRegistry, fetch, open_item
from .ripper import fetch as ripfetch
from .ripper import sniff
from .ripper.scan import ScanManager, file_names
from .design import export as dexport
from .design import fonts as dfonts
from .design import scan as dscan
from . import touchup, webdrop
from .security import Guard, GuardMiddleware
from .app_update import AppUpdate
from .updater import Updater, engine_version

log = logging.getLogger("magpie.app")

DIST = config.ROOT / "frontend" / "dist"
MAX_BODY = 64 * 1024
MAX_SEGMENTS = 50
MAX_BATCH_ITEMS = 2000
MAX_BODY_BATCH = 4 * 1024 * 1024        # a 2000-item batch is a big JSON body
MAX_LOCAL_PATHS = 2000
MAX_CONVERT_ITEMS = 2000


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, detail: str = "", suggest_update: bool = False):
        super().__init__(message)
        self.status, self.code, self.message, self.detail, self.suggest_update = (
            status, code, message, detail, suggest_update)


class Context:
    """Everything the routes share."""

    def __init__(self, guard: Guard, dist: Path = DIST, worker_command: list[str] | None = None):
        self.guard = guard
        self.dist = dist
        self.settings = config.load_settings()
        self.tools = toolmod.find_tools(self.settings.get("ffmpeg_path"), self.settings.get("deno_path"))
        self.broker = Broker()
        self.jobs = JobManager(self.broker.publish, self.settings.get("concurrency") or 2, worker_command)
        self.previews = PreviewRegistry()
        self.archive = Archive()
        self.history = History()
        self.batches = BatchManager(self.jobs, self.broker.publish, self.settings, self.archive,
                                    on_change=self.history.record_batch)
        self.jobs.add_listener(self._record_in_archive)
        self.jobs.add_listener(self.history.record_job)
        self.updater = Updater(self.settings, self.save_settings, self.broker.publish, busy=self._downloading)
        self.app_update = AppUpdate(self.settings, self.save_settings, self.broker.publish)
        self.clipboard = ClipboardWatcher(self.settings, self.broker.publish)
        self.local = LocalFiles()
        self._nvenc: bool | None = None
        self.keyframes = trimmod.KeyframeCache()
        self.proxies = trimmod.PreviewProxies(lambda: self.tools.ffmpeg, lambda: self.nvenc, self.broker.publish)
        self.ripper = ScanManager(self.broker.publish, self.settings)
        self.ripper.ffmpeg = lambda: self.tools.ffmpeg      # Design Ripper: logo / hero colours
        self.jobs.add_listener(self.ripper.job_finished)

    def add_local(self, paths_in: list[Any]) -> dict[str, Any]:
        """Register + probe files the user chose (dialog, drop, typed). Returns {files, problems}."""
        files, problems = self.local.register_many(paths_in)
        for f in files:
            self.local.ensure_probe(f, self.tools.ffprobe)
        return {"files": [self.local.public(f) for f in files], "problems": problems}

    def drop_files(self, paths_in: list[str]) -> None:
        """Called by the window's drop handler (its own thread) with Explorer's full paths."""
        if not paths_in:
            return
        self.broker.publish({"type": "local_drop_start", "count": len(paths_in)})
        try:
            r = self.add_local(paths_in[:MAX_LOCAL_PATHS])
        except Exception:                                   # never let a drop kill the window thread
            log.exception("drop failed")
            r = {"files": [], "problems": ["MAGPIE couldn't read the dropped files."]}
        self.broker.publish({"type": "local_files", "source": "drop", **r})

    def _downloading(self) -> bool:
        return any(j.status in ("queued", "running") for j in self.jobs.jobs.values())

    def _record_in_archive(self, job) -> None:
        """A finished download goes into the archive (when "Skip duplicates" is on)."""
        if job.status == "done" and job.request.get("archive_key") and self.settings.get("use_archive", True):
            try:
                self.archive.add(job.request["archive_key"])
            except OSError:
                log.warning("couldn't write the download archive")

    @property
    def nvenc(self) -> bool:
        """Does the graphics card encoder work? Waits for the check (about 2 s) if it isn't done yet."""
        if self._nvenc is None:
            self._nvenc = bool(self.tools.ffmpeg and toolmod.nvenc_available(self.tools.ffmpeg))
        return self._nvenc

    @property
    def nvenc_known(self) -> bool | None:
        """The answer if the check is done, else None. Never waits (the window's start)."""
        return self._nvenc

    def tools_event(self) -> dict[str, Any]:
        return {"type": "tools", "nvenc": self.nvenc_known}

    def start_nvenc_check(self) -> threading.Thread:
        """Run the check in the background and tell the window (SSE "tools") when it is done."""
        def work() -> None:
            try:
                self.nvenc                              # noqa: B018 - runs the check, or waits for it
            except Exception:
                log.exception("the graphics card check failed")
                self._nvenc = False
            self.broker.publish(self.tools_event())
        t = threading.Thread(target=work, daemon=True, name="nvenc-check")
        t.start()
        return t

    def save_settings(self) -> None:
        config.save_settings(self.settings)


# ---------------------------------------------------------------------------
# helpers


async def _json(request: Request, limit: int = MAX_BODY) -> dict[str, Any]:
    if request.method != "POST":
        return {}
    if not (request.headers.get("content-type") or "").startswith("application/json"):
        raise ApiError(415, "input", "Expected JSON.")
    body = await request.body()
    if len(body) > limit:
        raise ApiError(413, "input", "Request too large.")
    if not body:
        return {}
    try:
        data = json.loads(body)
    except ValueError:
        raise ApiError(400, "input", "Bad JSON.") from None
    if not isinstance(data, dict):
        raise ApiError(400, "input", "Expected a JSON object.")
    return data


def _ok(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"cache-control": "no-store"})


def _ctx(request: Request) -> Context:
    return request.app.state.ctx


def _abs_folder(value: Any, field: str = "folder") -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 1000:
        raise ApiError(400, "input", f"Choose a {field}.")
    p = Path(value.strip()).expanduser()
    if not p.is_absolute() or str(p).startswith("\\\\"):
        raise ApiError(400, "path", "Use a full folder path on this computer, like D:\\Clips.")
    return str(p)


def _num(value: Any, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or value > 48 * 3600:
        raise ApiError(400, "input", f"Bad {field} time.")
    return float(value)


def _segments(value: Any) -> list[tuple[float | None, float | None]]:
    """[{start, end}, ...] -> validated (start, end) pairs; missing = one full-video segment."""
    segments = value or [{"start": None, "end": None}]
    if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_SEGMENTS:
        raise ApiError(400, "input", f"Between 1 and {MAX_SEGMENTS} segments, please.")
    out = []
    for seg in segments:
        if not isinstance(seg, dict):
            raise ApiError(400, "input", "Bad segment.")
        start, end = _num(seg.get("start"), "in"), _num(seg.get("end"), "out")
        if start is not None and end is not None and end <= start:
            raise ApiError(400, "input", "Each segment's out-point must be after its in-point.")
        out.append((start, end))
    return out


def catalog() -> dict[str, Any]:
    """Purposes, presets and qualities for the output panel."""
    return {
        "purposes": [{"id": p.id, "label": p.label, "hint": p.hint, "presets": list(p.presets),
                      "default_quality": p.default_quality} for p in presets.PURPOSES.values()],
        "presets": {p.id: {"id": p.id, "label": p.label, "kind": p.kind, "ext": p.ext,
                           "description": p.description, "reencode": p.reencode,
                           "windows_preview": p.windows_preview, "cover_art": p.cover_art}
                    for p in presets.PRESETS.values() if not p.hidden},
        "qualities": list(presets.QUALITIES),
        "large_file_bytes": presets.LARGE_FILE_BYTES,
        "typical_rates": typical_rates(),
        # Clip Trimmer (grouped by card) and Discord ready (both tools)
        "trim_presets": [{"id": p.id, "label": p.label, "group": p.group, "kind": p.kind,
                          "description": p.description} for p in trim_local.TRIM_PRESETS.values()],
        "trim_cards": list(trim_local.TRIM_CARDS),
        "fit_sizes": list(trim_local.FIT_SIZES_MB),
        "fit_limits": [trim_local.FIT_MIN_MB, trim_local.FIT_MAX_MB],
    }


# Picture sizes assumed for a batch's rough size estimate (the flat listing has no
# formats). "best" counts as 1080p; everything as 60 fps (the larger case).
_TYPICAL_SIZE = {"best": (1920, 1080), "2160": (3840, 2160), "1440": (2560, 1440), "1080": (1920, 1080),
                 "720": (1280, 720), "480": (854, 480)}


def typical_rates() -> dict[str, dict[str, float]]:
    """Rough output bytes per second for every preset x quality, for batch estimates."""
    return {p.id: {q: presets.bytes_per_second(p, *_TYPICAL_SIZE[q], 60, None) for q in presets.QUALITIES}
            for p in presets.PRESETS.values() if not p.hidden}


def rate_table(summary: dict[str, Any]) -> dict[str, dict[str, float]]:
    """Estimated output bytes per second for every preset x quality (the UI x duration = size)."""
    variants = summary.get("variants") or []
    out: dict[str, dict[str, float]] = {}
    for p in presets.PRESETS.values():
        if p.hidden:
            continue
        row: dict[str, float] = {}
        for q in presets.QUALITIES:
            v = presets.pick_variant(variants, q) or {}
            row[q] = presets.bytes_per_second(p, v.get("width"), v.get("height"), v.get("fps") or summary.get("fps"),
                                              v.get("tbr") or summary.get("tbr"))
        out[p.id] = row
    return out


# ---------------------------------------------------------------------------
# pages


INDEX_MISSING = """<!doctype html><meta charset=utf-8><title>MAGPIE</title>
<body style="background:#1b1d21;color:#ddd;font:15px system-ui;padding:40px">
<h2>The MAGPIE window isn't built yet</h2><p>Run <code>setup.ps1</code> (it builds the frontend), then start MAGPIE again.</p>"""


async def index(request: Request) -> Response:
    ctx = _ctx(request)
    f = ctx.dist / "index.html"
    if not f.is_file():
        return HTMLResponse(INDEX_MISSING, headers={"cache-control": "no-store"})
    page = f.read_text(encoding="utf-8")
    meta = f'<meta name="magpie-token" content="{html.escape(ctx.guard.session_token)}">'
    page = page.replace("</head>", meta + "</head>", 1)
    return HTMLResponse(page, headers={"cache-control": "no-store"})


async def preview_route(request: Request) -> Response:
    ctx = _ctx(request)
    found = ctx.previews.lookup(request.path_params["rid"])
    if not found:
        return Response("Unknown preview id", status_code=404, media_type="text/plain")
    item, route = found
    up = await run_in_threadpool(fetch, ctx.previews, item, route, request.headers.get("range"))
    headers = {**up.headers, "cache-control": "no-store"}
    # A site can name any type; only media may reach the window as such (never a page or a script).
    if up.text is None and not re.match(r"(video|audio|image)/(?!svg)", headers.get("content-type", ""), re.I):
        headers["content-type"] = "application/octet-stream"
    if up.text is not None:
        return Response(up.text, status_code=up.status, headers=headers)
    if up.body is None:
        return Response(status_code=up.status, headers={"cache-control": "no-store"})
    return StreamingResponse(up.body, status_code=up.status, headers=headers)


# ---------------------------------------------------------------------------
# API


async def api_state(request: Request) -> Response:
    ctx = _ctx(request)
    return _ok({
        "version": __version__,
        "settings": ctx.settings,
        "catalog": catalog(),
        "suggested_download_dir": str(config.default_download_dir()),
        "desktop": desktop.window is not None,
        # nvenc: null until the background check is done (then SSE "tools"); never wait for it here.
        "tools": {"ffmpeg": bool(ctx.tools.ffmpeg), "deno": bool(ctx.tools.deno), "nvenc": ctx.nvenc_known},
        "jobs": ctx.jobs.snapshot(),
        "batches": ctx.batches.snapshot(),
        "update": ctx.updater.state(),
        "app_update": ctx.app_update.state(),
        "engine": engine_version(),                    # The Home screen's status line
        "firefox_profile": cookies.firefox_profile_found(),
        "cookie_platforms": list(cookies.PLATFORMS),
    })


def _choice(allowed) -> Any:
    def check(v: Any) -> Any:
        if v not in allowed:
            raise ApiError(400, "input", f"Unknown value {v!r}.")
        return v
    return check


def _template(v: Any) -> str:
    if not isinstance(v, str) or len(v) > 300:
        raise ApiError(400, "input", "Template too long.")
    return v


def _bool(v: Any) -> bool:
    if not isinstance(v, bool):
        raise ApiError(400, "input", "Expected true/false.")
    return v


def _number(lo: float, hi: float, integer: bool = False) -> Any:
    """A number within [lo, hi] (bool is not a number here)."""
    def check(v: Any) -> Any:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                or (integer and v != int(v)):
            raise ApiError(400, "input", f"Expected a{' whole' if integer else ''} number from {lo:g} to {hi:g}.")
        return int(v) if integer else float(v)
    return check


SETTABLE = {
    "download_dir": lambda v: None if v is None else _abs_folder(v),
    "filename_template": _template,
    "subfolder_template": _template,
    "purpose": _choice(presets.PURPOSES),
    "audio_preset": _choice(presets.PURPOSES["audio"].presets),
    "quality": _choice(presets.QUALITIES),
    # Discord ready's size, and the Custom export choice (Resolve formats, Original)
    "discord_mb": lambda v: _size_mb(v),
    "join_segments": _bool,
    "custom_preset": _choice(presets.PURPOSES["custom"].presets),
    "custom_quality": _choice(presets.QUALITIES),
    "trim_mode": _choice(("precise", "fast")),
    "embed_thumbnail": _bool,
    "ask_every_time": _bool,
    "advanced_open": _bool,
    "youtube_ipv4": _bool,
    "preview_volume": _number(0, 1),
    "preview_muted": _bool,
    "downloads_height": _number(60, 4000, integer=True),
    # Batch downloads
    "concurrency": _number(1, 6, integer=True),
    "batch_delay_seconds": _number(0, 120),
    "use_archive": _bool,
    "batch_playlist_subfolder": _bool,
    "batch_index_prefix": _bool,
    "batch_keep_order": _bool,
    "platform_dirs": lambda v: _platform_dirs(v),
    "cookies": lambda v: _cookies(v),
    "update_channel": _choice(("stable", "nightly")),
    "update_check": _bool,
    "app_update_check": _bool,
    "watch_clipboard": _bool,
    "last_tab": _choice(("downloader", "converter", "trimmer", "ripper", "design", "touchup")),
    "start_on": _choice(("home", "last")),
    # The first-run welcome on Home was closed
    "welcome_message": _bool,
    "welcome_done": _bool,
    "converter": lambda v: _converter_settings(v),
    "trimmer": lambda v: _trimmer_settings(v),
    "trim_template": _template,
    "ripper": lambda v: _ripper_settings(v),
    "design": lambda v: _design_settings(v),
    "touchup": lambda v: _touchup_settings(v),
}


def _touchup_settings(v: Any) -> dict[str, Any]:
    """Touch Up's remembered choices: export format/quality, where to save, view, tolerances, colours."""
    if not isinstance(v, dict):
        raise ApiError(400, "input", "Bad Touch Up settings.")
    v = {**config.DEFAULT_SETTINGS["touchup"], **v}

    def colour(c: Any) -> str:
        if not isinstance(c, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
            raise ApiError(400, "input", "Bad colour.")
        return c.lower()

    recent = v["recent_colors"]
    if not isinstance(recent, list) or len(recent) > 10:
        raise ApiError(400, "input", "Bad recent colours.")
    return {
        "format": _choice(touchup.FORMATS)(v["format"]),
        "quality": _number(1, 100, integer=True)(v["quality"]),
        "lossless": _bool(v["lossless"]),
        "jpg_background": colour(v["jpg_background"]),
        "size_mode": _choice(("as_is", "width", "percent"))(v["size_mode"]),
        "size_value": _number(1, 16384, integer=True)(v["size_value"]),
        "dest_mode": _choice(("next", "folder"))(v["dest_mode"]),
        "dest": None if v.get("dest") in (None, "") else _abs_folder(v["dest"]),
        "view_bg": _choice(("checker", "black", "white", "grey"))(v["view_bg"]),
        "tolerance": _number(0, 100, integer=True)(v["tolerance"]),
        "wand_tolerance": _number(0, 100, integer=True)(v["wand_tolerance"]),
        "color": colour(v["color"]),
        "color2": colour(v["color2"]),
        "recent_colors": list(dict.fromkeys(colour(c) for c in recent)),
    }


def _design_settings(v: Any) -> dict[str, Any]:
    """The Design Ripper's remembered choices: export formats, where to save, font preview."""
    if not isinstance(v, dict):
        raise ApiError(400, "input", "Bad Design Ripper settings.")
    v = {**config.DEFAULT_SETTINGS["design"], **v}
    formats = v["formats"]
    if not isinstance(formats, list) or len(formats) > len(dexport.FORMATS):
        raise ApiError(400, "input", "Bad export formats.")
    return {
        "formats": [_choice(dexport.FORMATS)(f) for f in dict.fromkeys(formats)],
        "dest_mode": _choice(("site", "folder"))(v["dest_mode"]),
        "dest": None if v.get("dest") in (None, "") else _abs_folder(v["dest"]),
        "font_preview": _bool(v["font_preview"]),
    }


def _ripper_settings(v: Any) -> dict[str, Any]:
    """The Image Ripper's limits (Settings) and its remembered choices (the tab)."""
    if not isinstance(v, dict):
        raise ApiError(400, "input", "Bad Image Ripper settings.")
    v = {**config.DEFAULT_SETTINGS["ripper"], **v}
    return {
        "max_image_mb": _number(1, 500, integer=True)(v["max_image_mb"]),
        "max_images": _number(10, 5000, integer=True)(v["max_images"]),
        "max_total_mb": _number(10, 20000, integer=True)(v["max_total_mb"]),
        "full_size": _bool(v["full_size"]),
        "save_as": _choice(("original", "png", "jpg"))(v["save_as"]),
        "dest_mode": _choice(("site", "folder"))(v["dest_mode"]),
        "dest": None if v.get("dest") in (None, "") else _abs_folder(v["dest"]),
        "hide_tiny": _bool(v["hide_tiny"]),
        "min_width": _number(0, 20000, integer=True)(v["min_width"]),
        "sort": _choice(("page", "size", "dims"))(v["sort"]),
    }


def _size_mb(v: Any) -> float:
    """A Discord-ready size target in MB (1 MB = 1,000,000 bytes)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or \
            not trim_local.FIT_MIN_MB <= v <= trim_local.FIT_MAX_MB:
        raise ApiError(400, "input", f"Pick a size between {trim_local.FIT_MIN_MB:g} and {trim_local.FIT_MAX_MB:g} MB.")
    return round(float(v), 2) if v != int(v) else int(v)


def _trimmer_settings(v: Any) -> dict[str, Any]:
    if not isinstance(v, dict):
        raise ApiError(400, "input", "Bad trimmer settings.")
    d = config.DEFAULT_SETTINGS["trimmer"]
    preset = v.get("preset", d["preset"])
    group = {k: (p.group if p else None) for k, p in
             ((k, trim_local.TRIM_PRESETS.get(v.get(k, d[k]))) for k in ("more", "fast", "audio"))}
    if preset not in trim_local.TRIM_PRESETS or group != {"more": "custom", "fast": "fast", "audio": "audio"}:
        raise ApiError(400, "input", "Bad trimmer preset.")
    try:
        size = _size_mb(v.get("size_mb", 10))
    except ApiError:
        raise ApiError(400, "input", "Bad size.") from None
    mode = _choice(("next", "folder"))(v.get("dest_mode") or "next")
    dest = v.get("dest")
    return {"preset": preset, "fast": v.get("fast", d["fast"]), "audio": v.get("audio", d["audio"]),
            "more": v.get("more", d["more"]), "size_mb": size, "hq_gpu": _bool(v.get("hq_gpu", False)),
            "join": _bool(v.get("join", False)), "merge": _bool(v.get("merge", False)), "dest_mode": mode,
            "dest": None if dest in (None, "") else _abs_folder(dest)}


def _converter_settings(v: Any) -> dict[str, Any]:
    """The Converter's remembered choices: target per group, options per group, where to save."""
    if not isinstance(v, dict):
        raise ApiError(400, "input", "Bad converter settings.")
    out: dict[str, Any] = {"targets": {}, "options": {}, "dest_mode": "next", "dest": None}
    targets = v.get("targets") or {}
    if not isinstance(targets, dict):
        raise ApiError(400, "input", "Bad converter targets.")
    for group, t in targets.items():
        if group not in ("image", "video", "audio") or convert.target_group(str(t)) not in (
                {"image": ("image",), "video": ("video", "gif", "audio"), "audio": ("audio",)}[group]):
            raise ApiError(400, "input", "Bad converter target.")
        out["targets"][group] = t
    opts = v.get("options") or {}
    if not isinstance(opts, dict):
        raise ApiError(400, "input", "Bad converter options.")
    for group, o in opts.items():
        try:
            out["options"][group] = convert.clean_options(group, o)
        except ValueError as e:
            raise ApiError(400, "input", str(e)) from None
    out["dest_mode"] = _choice(("next", "folder"))(v.get("dest_mode") or "next")
    if v.get("dest"):
        out["dest"] = _abs_folder(v.get("dest"))
    return out


def _platform_dirs(v: Any) -> dict[str, str]:
    """{platform: folder}; an empty folder removes that platform's entry."""
    if not isinstance(v, dict) or set(v) - set(cookies.PLATFORMS):
        raise ApiError(400, "input", "Bad per-platform folders.")
    return {k: _abs_folder(f) for k, f in v.items() if isinstance(f, str) and f.strip()}


def _cookies(v: Any) -> dict[str, dict[str, str]]:
    try:
        return cookies.validate(v)
    except cookies.CookieSettingError as e:
        raise ApiError(400, "input", str(e)) from None


async def api_settings(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request)
    changes = {}
    for k, v in body.items():
        if k not in SETTABLE:
            raise ApiError(400, "input", f"Unknown setting {k!r}.")
        changes[k] = SETTABLE[k](v)
    ctx.settings.update(changes)
    if "concurrency" in changes:
        ctx.jobs.set_concurrency(changes["concurrency"])
    if "update_channel" in changes and ctx.updater.status != "updating":
        # A different channel: the last check's answer no longer applies (tell the window too).
        ctx.updater.reset()
    await run_in_threadpool(ctx.save_settings)
    return _ok({"settings": ctx.settings})


def _check_site(url: str) -> None:
    """The Downloader takes five sites only. Called before yt-dlp sees the link."""
    if not is_supported(url):
        raise ApiError(422, "unsupported", refusal(url))


def _sound_if_needed(ctx: Context, url: str, preset: str) -> str:
    """A song's link in a list of videos gets the Audio only format."""
    if detect_platform(url).id in AUDIO_ONLY and presets.get_preset(preset).kind != "audio":
        return str(ctx.settings.get("audio_preset") or "mp3")
    return preset


async def api_info(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request)
    text = str(body.get("url") or "").strip()
    urls = split_urls(text)
    if len(urls) > 1:
        # The window opens these as a list (and marks the links from other sites).
        return _ok({"kind": "multi", "urls": [{"url": u, "platform": detect_platform(u).name} for u in urls]})
    url = urls[0] if urls else text
    if not is_http_url(url) or len(url) > 4000:
        raise ApiError(400, "input", "That doesn't look like a link. Paste a full https:// address.")
    _check_site(url)
    platform = detect_platform(url)
    pk = playlist_kind(url)
    if pk.is_playlist:
        return _ok({"kind": "playlist", "url": url, "platform": platform.name})
    try:
        item, preview = await run_in_threadpool(open_item, ctx.previews, url, ctx.tools, ctx.settings)
    except EngineError as e:
        raise ApiError(422, e.err.code, e.err.message, e.err.detail, e.err.suggest_update) from e
    info = item.info
    if info.get("_type") in ("playlist", "multi_video"):
        return _ok({"kind": "playlist", "url": url, "platform": platform.name})
    summary = summarize(info, url)
    summary["tbr"] = info.get("tbr")
    summary["thumbnail"] = preview.get("thumbnail")       # proxied, never the site's URL
    summary["ext"] = info.get("ext")
    return _ok({"kind": "video", "item_id": item.id, "info": summary, "preview": preview,
                "video_with_list": pk.video_with_list, "rates": rate_table(summary)})


SAMPLE_INFO = {"title": "My video: the good part", "uploader": "Some Channel", "id": "dQw4w9WgXcQ",
               "upload_date": "20261219", "playlist_title": "My playlist", "playlist_index": 3}


async def api_filename(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request)
    if body.get("sample"):                       # the Settings page: an example video
        template = _template(body.get("template") or ctx.settings.get("filename_template") or "")
        sub = _template(body.get("subfolder_template") if body.get("subfolder_template") is not None
                        else ctx.settings.get("subfolder_template") or "")
        fields = paths.template_fields(SAMPLE_INFO, platform="youtube", start=83.0, end=113.0, ext="mp4",
                                       preset="h264", quality="1080")
        return _ok({"name": paths.render_filename(template, fields),
                    "subfolder": str(paths.render_subfolder(sub, fields)) if sub else ""})
    item = ctx.previews.item(str(body.get("item_id") or ""))
    if not item:
        raise ApiError(404, "gone", "This video is no longer open. Paste the link again.")
    preset = presets.get_preset(_choice(presets.PUBLIC)(body.get("preset")))
    start, end = _num(body.get("start"), "in"), _num(body.get("end"), "out")
    duration = item.info.get("duration")
    if start is not None and (start <= 0.001 and (end is None or (duration and end >= duration - 0.001))):
        start = end = None                                   # the whole video
    ext = preset.ext or (item.info.get("ext") or "mp4")
    fields = paths.template_fields(item.info, platform=detect_platform(item.url).id, start=start, end=end,
                                   ext=ext, preset=preset.id, quality=str(body.get("quality") or ""))
    template = _template(body.get("template") or ctx.settings.get("filename_template") or "")
    return _ok({"name": paths.render_filename(template, fields)})


async def api_fit_estimate(request: Request) -> Response:
    """
    Discord ready in the Downloader: what each part would become at the size
    target, before anything is downloaded: {fits: [{ok, label, reason, error, max_seconds,
    target_bytes, limit_bytes}]}, one per length (each segment is its own file). The
    picture size and frame rate are those of the 1080p (at most) variant it would fetch.
    """
    ctx = _ctx(request)
    body = await _json(request)
    item = ctx.previews.item(str(body.get("item_id") or ""))
    if not item:
        raise ApiError(404, "gone", "This video is no longer open. Paste the link again.")
    size = _size_mb(body.get("size_mb"))
    lengths = body.get("lengths")
    if not isinstance(lengths, list) or not 1 <= len(lengths) <= trim_local.MAX_SEGMENTS:
        raise ApiError(400, "input", "Bad lengths.")
    secs = [_number(0.05, 86400)(x) for x in lengths]
    summary = summarize(item.info, item.url)
    v = presets.pick_variant(summary.get("variants") or [], presets.FIT_QUALITY) or {}
    # An unknown frame rate counts as 60 (Twitch clips report none and are 60 fps), as in the size estimates.
    src = {"width": v.get("width") or 1920, "height": v.get("height") or 1080,
           "fps": v.get("fps") or summary.get("fps") or 60}
    keep = ("ok", "label", "reason", "error", "max_seconds", "target_bytes", "limit_bytes")
    fits = [{k: f.get(k) for k in keep} for f in (trim_local.fit_size(x, size, src, 1) for x in secs)]
    return _ok({"fits": fits})


async def api_free_space(request: Request) -> Response:
    body = await _json(request)
    folder = _abs_folder(body.get("path"))
    try:
        free = await run_in_threadpool(paths.free_bytes, folder)
    except OSError:
        raise ApiError(400, "path", "That drive isn't available.") from None
    return _ok({"path": folder, "free": free, "exists": Path(folder).is_dir()})


async def api_pick_cookie_file(request: Request) -> Response:
    """The Open dialog for a cookies.txt file. Only the chosen path comes back; the file isn't read."""
    if desktop.window is None:
        raise ApiError(409, "no_window", "The file dialog needs the MAGPIE window. Type the file's path instead.")
    path = await run_in_threadpool(desktop.pick_file, None, ("Cookies file (*.txt)", "All files (*.*)"))
    return _ok({"path": path})


async def api_pick_folder(request: Request) -> Response:
    ctx = _ctx(request)
    if desktop.window is None:
        raise ApiError(409, "no_window", "The folder dialog needs the MAGPIE window. Type a folder path instead.")
    body = await _json(request)
    start = ctx.settings.get("download_dir") or str(config.default_download_dir())
    if body.get("start"):
        start = _abs_folder(body.get("start"))
    folder = await run_in_threadpool(desktop.pick_folder, start)
    return _ok({"path": folder})


def _remember_folder(ctx: Context, folder: str) -> None:
    recent = [f for f in (ctx.settings.get("recent_dirs") or []) if f.lower() != folder.lower()]
    ctx.settings["recent_dirs"] = [folder, *recent][:5]
    if not ctx.settings.get("download_dir"):
        ctx.settings["download_dir"] = folder
    ctx.save_settings()


async def api_jobs(request: Request) -> Response:
    ctx = _ctx(request)
    if request.method == "GET":
        return _ok({"jobs": ctx.jobs.snapshot()})
    body = await _json(request)
    item = ctx.previews.item(str(body.get("item_id") or ""))
    if not item:
        raise ApiError(404, "gone", "This video is no longer open. Paste the link again.")
    _check_site(item.url)
    preset = _choice(presets.PUBLIC)(body.get("preset"))
    quality = _choice(presets.QUALITIES)(body.get("quality") or "best")
    trim = _choice(("precise", "fast"))(body.get("trim") or "precise")
    dest = _abs_folder(body.get("dest"), "download folder")
    template = _template(body.get("filename_template") or ctx.settings.get("filename_template") or "")
    size = _size_mb(body.get("size_mb", ctx.settings.get("discord_mb") or 10)) if preset == "fit" else None
    join = body.get("join", False)
    if not isinstance(join, bool):
        raise ApiError(400, "input", "Bad join choice.")
    segs = _segments(body.get("segments"))
    base = {"url": item.url, "preset": preset, "quality": quality, "trim": trim, "dest": dest,
            "filename_template": template, "embed_thumbnail": bool(ctx.settings.get("embed_thumbnail", True)),
            "archive_key": key_from_info(item.info), **({"size_mb": size} if size else {})}
    if join and len(segs) > 1:
        # One job, one file. start/end = the first in-point and the last out-point (History).
        reqs = [{**base, **_join_fields(segs)}]
    else:
        reqs = [{**base, "start": start, "end": end} for start, end in segs]
    await run_in_threadpool(_remember_folder, ctx, dest)
    thumb = None
    if item.info.get("thumbnail"):
        thumb = ctx.previews.register(item, item.info["thumbnail"], "image")
    platform = detect_platform(item.url).id
    jobs = [ctx.jobs.submit(r, title=str(item.info.get("title") or ""), platform=platform, thumbnail=thumb)
            for r in reqs]
    return _ok({"jobs": [j.public() for j in jobs], "settings": ctx.settings})


def _join_fields(segs: list[tuple[float | None, float | None]]) -> dict[str, Any]:
    """The request fields of a joined download: every part, in order."""
    return {"segments": [[a if a is not None else 0.0, b] for a, b in segs],
            "start": segs[0][0] if segs[0][0] is not None else 0.0, "end": segs[-1][1],
            "part": f"{len(segs)} parts joined"}


async def api_job_action(request: Request) -> Response:
    ctx = _ctx(request)
    job_id, action = request.path_params["jid"], request.path_params["action"]
    body = await _json(request)
    if action == "cancel":
        return _ok({"ok": await run_in_threadpool(ctx.jobs.cancel, job_id)})
    if action == "remove":
        return _ok({"ok": ctx.jobs.remove(job_id)})
    if action == "retry":
        job = await run_in_threadpool(ctx.jobs.retry, job_id)
        if not job:
            raise ApiError(409, "input", "Only a failed or cancelled download can be retried.")
        return _ok({"job": job.public()})
    if action == "open":
        job = ctx.jobs.get(job_id)
        if not job or job.status != "done" or not job.path or not Path(job.path).is_file():
            raise ApiError(404, "gone", "That file isn't there any more (moved or deleted?).")
        what = _choice(("open", "reveal", "copy"))(body.get("action"))
        fn = {"open": desktop.open_file, "reveal": desktop.show_in_folder, "copy": desktop.copy_text}[what]
        target = job.path
        if job.request.get("tool") in ("ripper", "design") and what in ("open", "copy") and Path(job.request["dest"]).is_dir():
            target = job.request["dest"]                  # several files: the folder they went to
        try:
            await run_in_threadpool(fn, target)
        except OSError as e:
            raise ApiError(500, "os", "Windows refused that action.", str(e)) from e
        return _ok({"ok": True})
    raise ApiError(404, "input", "Unknown action.")


async def api_events(request: Request) -> Response:
    ctx = _ctx(request)
    snapshot = lambda: [{"type": "jobs", "jobs": ctx.jobs.snapshot()},  # noqa: E731
                        {"type": "batches", "batches": ctx.batches.snapshot()},
                        ctx.tools_event()]             # in case the check ended before this stream opened
    return StreamingResponse(ctx.broker.stream(snapshot), media_type="text/event-stream",
                             headers={"cache-control": "no-store", "x-accel-buffering": "no"})


# ---------------------------------------------------------------------------
# Batches: playlist listing, multi-URL resolving, batch downloads

_PREVIEW_PATH = re.compile(r"^/preview/[\w-]{8,40}$")


def _url(value: Any) -> str:
    url = str(value or "").strip()
    if not is_http_url(url) or len(url) > 4000:
        raise ApiError(400, "input", "That doesn't look like a link. Paste a full https:// address.")
    return url


def _listing_item(ctx: Context, list_id: Any, url: str, ydl) -> tuple[Item, bool]:
    """
    The registry item that owns a batch view's thumbnail routes. An existing one
    (list_id from an earlier page) is reused and the new YoutubeDL closed;
    otherwise the new YoutubeDL becomes a new item. Returns (item, created).
    """
    item = ctx.previews.item(str(list_id or "")) if list_id else None
    if item is not None and item.info.get("_listing"):
        ydl.close()
        return item, False
    item = Item(id=secrets.token_urlsafe(9), url=url, ydl=ydl, info={"_listing": True, "title": ""})
    ctx.previews.add(item)
    return item, True


def _proxy_thumbnail(ctx: Context, item: Item, row: dict[str, Any]) -> dict[str, Any]:
    """Swap the site's thumbnail URL for a /preview/... id (the window never loads site URLs)."""
    url = row.pop("thumbnail_url", None)
    row["thumbnail"] = None
    if url:
        try:
            row["thumbnail"] = ctx.previews.register(item, url, "image")
        except ValueError:
            pass
    return row


async def api_playlist(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request)
    url = _url(body.get("url"))
    _check_site(url)
    url = playlist_url(url)
    start = _number(1, 1_000_000, integer=True)(body.get("start") or 1)
    count = _number(1, 500, integer=True)(body.get("count") or 100)
    archive = ctx.archive if ctx.settings.get("use_archive", True) else None
    try:
        listing, ydl = await run_in_threadpool(list_page, url, ctx.tools, ctx.settings, start, count, archive)
    except NotAPlaylist:
        return _ok({"kind": "video", "url": url})
    except EngineError as e:
        raise ApiError(422, e.err.code, e.err.message, e.err.detail, e.err.suggest_update) from e
    item, _ = _listing_item(ctx, body.get("list_id"), url, ydl)
    item.info["title"] = listing["title"]
    listing["entries"] = [_proxy_thumbnail(ctx, item, r) for r in listing["entries"]]
    return _ok({"kind": "playlist", "list_id": item.id, **listing})


async def api_resolve(request: Request) -> Response:
    """One pasted link of a multi-URL batch: title, duration, thumbnail. Errors become the row's note."""
    ctx = _ctx(request)
    body = await _json(request)
    url = _url(body.get("url"))
    if not is_supported(url):
        return _ok({"row": {"url": url, "platform": "other", "status": "unsupported", "note": UNSUPPORTED_NOTE,
                            "detail": refusal(url), "selectable": False, "title": url, "thumbnail": None,
                            "archived": False},
                    "list_id": body.get("list_id")})
    archive = ctx.archive if ctx.settings.get("use_archive", True) else None
    try:
        row, ydl = await run_in_threadpool(resolve_link, url, ctx.tools, ctx.settings, archive)
    except EngineError as e:
        return _ok({"row": {"url": url, "platform": detect_platform(url).id, "status": "error",
                            "note": e.err.message, "detail": e.err.detail, "selectable": True,
                            "title": url, "thumbnail": None, "archived": False},
                    "list_id": body.get("list_id")})
    row["url"] = url                                   # keep exactly what was pasted
    item, _ = _listing_item(ctx, body.get("list_id"), url, ydl)
    return _ok({"row": _proxy_thumbnail(ctx, item, row), "list_id": item.id})


def _subfolder(ctx: Context, playlist_subfolder: bool) -> str | None:
    """The subfolder template for a batch: the playlist's own folder first, then the usual one."""
    base = str(ctx.settings.get("subfolder_template") or "")
    if not playlist_subfolder:
        return None                                      # the worker uses the settings' template
    return "{playlist_title}" + ("/" + base if base else "")


async def api_batches(request: Request) -> Response:
    ctx = _ctx(request)
    if request.method == "GET":
        return _ok({"batches": ctx.batches.snapshot()})
    body = await _json(request, MAX_BODY_BATCH)
    kind = _choice(("playlist", "multi"))(body.get("kind") or "multi")
    title = str(body.get("title") or ("Pasted links" if kind == "multi" else "Playlist"))[:300]
    opts = body.get("options") or {}
    if not isinstance(opts, dict):
        raise ApiError(400, "input", "Bad batch options.")
    all_presets = presets.PUBLIC
    preset = _choice(all_presets)(opts.get("preset"))
    quality = _choice(presets.QUALITIES)(opts.get("quality") or "best")
    # Discord ready: one size for the batch; an item may have its own.
    size = _size_mb(opts.get("size_mb", ctx.settings.get("discord_mb") or 10))
    trim = _choice(("precise", "fast"))(opts.get("trim") or "precise")
    dest = _abs_folder(opts.get("dest"), "download folder")
    template = _template(opts.get("filename_template") or ctx.settings.get("filename_template") or "")
    playlist_subfolder = bool(opts.get("playlist_subfolder", kind == "playlist"))
    index_prefix = bool(opts.get("index_prefix", False))
    keep_order = bool(opts.get("keep_order", True))
    join = opts.get("join", False)                     # An item's segments -> one file
    if not isinstance(join, bool):
        raise ApiError(400, "input", "Bad join choice.")
    list_item = ctx.previews.item(str(body.get("list_id") or "")) if body.get("list_id") else None

    raw_items = body.get("items")
    if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= MAX_BATCH_ITEMS:
        raise ApiError(400, "input", f"Tick between 1 and {MAX_BATCH_ITEMS} items.")
    specs = []
    for pos, raw in enumerate(raw_items, 1):
        if not isinstance(raw, dict):
            raise ApiError(400, "input", "Bad batch item.")
        url = _url(raw.get("url"))
        _check_site(url)                                 # the window never offers these rows
        index = _number(1, 1_000_000, integer=True)(raw.get("index") or pos)
        segs = _segments(raw.get("segments"))
        custom = any(s != (None, None) for s in segs)
        thumb = raw.get("thumbnail")
        thumb = thumb if isinstance(thumb, str) and _PREVIEW_PATH.match(thumb) else None
        specs.append({
            "url": url, "index": index, "title": str(raw.get("title") or url)[:500],
            "uploader": str(raw["uploader"])[:200] if raw.get("uploader") else None,
            "duration": _num(raw.get("duration"), "duration"),
            "platform": detect_platform(url).id, "thumbnail": thumb, "custom_trim": custom,
            "archive_key": archive_key(str(raw.get("extractor") or ""), str(raw.get("id") or "")),
            "preset": _sound_if_needed(ctx, url, _choice(all_presets)(raw["preset"]) if raw.get("preset") else preset),
            "quality": _choice(presets.QUALITIES)(raw["quality"]) if raw.get("quality") else quality,
            "size_mb": _size_mb(raw["size_mb"]) if raw.get("size_mb") is not None else size,
            "segments": [{"start": a, "end": b} for a, b in segs],
        })
    if keep_order:
        specs.sort(key=lambda sp: sp["index"])
    # "01 - Title": the playlist's own numbers in playlist order, else 1..N in the order given.
    numbers = [sp["index"] for sp in specs] if keep_order else list(range(1, len(specs) + 1))
    width = max(2, len(str(max(numbers))))
    sub = _subfolder(ctx, playlist_subfolder and kind == "playlist")
    for sp, n in zip(specs, numbers):
        sp["request"] = {
            "url": sp["url"], "preset": sp["preset"], "quality": sp.pop("quality"), "trim": trim,
            "dest": dest, "filename_template": template, "subfolder_template": sub,
            "embed_thumbnail": bool(ctx.settings.get("embed_thumbnail", True)),
            "index_prefix": index_prefix,
            "extra_fields": {"playlist_title": title if kind == "playlist" else "",
                             "playlist_index": str(n).zfill(width)},
        }
        size_mb = sp.pop("size_mb")
        if sp.pop("preset") == "fit":
            sp["request"]["size_mb"] = size_mb
        if join and len(sp["segments"]) > 1:
            # One job for the item: the request carries every part; the item shows one segment.
            parts = [(s["start"], s["end"]) for s in sp["segments"]]
            sp["request"].update(_join_fields(parts))
            sp["request"].pop("start", None)
            sp["request"].pop("end", None)
            sp["segments"] = [{"start": parts[0][0], "end": parts[-1][1]}]
    await run_in_threadpool(_remember_folder, ctx, dest)
    batch = ctx.batches.create(title, kind, dest, specs, {
        "preset": preset, "quality": quality, "trim": trim, "playlist_subfolder": playlist_subfolder,
        **({"size_mb": size} if preset == "fit" else {}),
        "index_prefix": index_prefix, "keep_order": keep_order, "join": join,
        "list_id": list_item.id if list_item else None})
    return _ok({"batch": batch.public(), "settings": ctx.settings})


def _export_failed(ctx: Context, batch) -> str | None:
    """Write the failed list: the native Save dialog in the window, else a file in the batch's folder."""
    text = failed_list_text(batch)
    stamp = time.strftime("%Y-%m-%d %H%M")
    name = paths.sanitize_component(f"MAGPIE failed - {batch.title} - {stamp}.txt", fallback="MAGPIE failed.txt")
    if desktop.window is not None:
        chosen = desktop.save_file(batch.dest, name)
        if not chosen:
            return None
        target = Path(chosen)
        if target.suffix.lower() != ".txt":
            target = target.with_suffix(target.suffix + ".txt")
    else:
        folder = Path(batch.dest)
        folder.mkdir(parents=True, exist_ok=True)
        target = paths.ensure_within(paths.next_free_name(folder, name), folder)
    target.write_text(text, encoding="utf-8-sig")       # BOM: Notepad shows non-English titles right
    return str(target)


async def api_batch_action(request: Request) -> Response:
    ctx = _ctx(request)
    bid, action = request.path_params["bid"], request.path_params["action"]
    await _json(request)
    batch = ctx.batches.get(bid)
    if not batch:
        raise ApiError(404, "gone", "That batch isn't there any more.")
    if action == "export":
        if not any(it.status == "failed" for it in batch.items):
            raise ApiError(409, "input", "No failed items to export.")
        try:
            path = await run_in_threadpool(_export_failed, ctx, batch)
        except (OSError, paths.PathError) as e:
            raise ApiError(500, "os", "Couldn't save the failed list.", str(e)) from e
        return _ok({"path": path})
    fn = {"pause": ctx.batches.pause, "resume": ctx.batches.resume, "cancel": ctx.batches.cancel,
          "retry": ctx.batches.retry_failed, "remove": ctx.batches.remove}.get(action)
    if fn is None:
        raise ApiError(404, "input", "Unknown action.")
    result = await run_in_threadpool(fn, bid)
    return _ok({"ok": bool(result), "result": result})


async def api_batch_item_action(request: Request) -> Response:
    ctx = _ctx(request)
    bid, iid, action = (request.path_params[k] for k in ("bid", "iid", "action"))
    await _json(request)
    if action not in ("pause", "resume", "cancel", "retry"):
        raise ApiError(404, "input", "Unknown action.")
    if not ctx.batches.get(bid):
        raise ApiError(404, "gone", "That batch isn't there any more.")
    return _ok({"ok": await run_in_threadpool(ctx.batches.item_action, bid, iid, action)})


# ---------------------------------------------------------------------------
# History, archive, engine update, diagnostics


def _query_int(request: Request, key: str, default: int, hi: int) -> int:
    try:
        return max(0, min(hi, int(request.query_params.get(key) or default)))
    except ValueError:
        raise ApiError(400, "input", f"Bad {key}.") from None


async def api_history(request: Request) -> Response:
    ctx = _ctx(request)
    q = (request.query_params.get("q") or "")[:200]
    kind = _choice(("downloads", "batches"))(request.query_params.get("kind") or "downloads")
    offset = _query_int(request, "offset", 0, 10_000_000)
    limit = _query_int(request, "limit", 100, 500)
    if kind == "batches":
        r = await run_in_threadpool(ctx.history.batches, q, limit, offset)
        live = {b["id"] for b in ctx.batches.snapshot()}
        for b in r["batches"]:
            b["live"] = b["id"] in live
        return _ok(r)
    status = request.query_params.get("status") or None
    tool = request.query_params.get("tool") or None
    r = await run_in_threadpool(ctx.history.downloads, q, limit, offset, status, tool)
    for e in r["entries"]:
        e["exists"] = bool(e.get("path")) and Path(e["path"]).is_file()
        if e.get("tool") in ("ripper", "design"):
            e["exists"] = bool(e.get("dest")) and Path(e["dest"]).is_dir()
    return _ok(r)


def _original_of(entry: dict[str, Any]) -> str:
    """A conversion's original file. Early builds recorded an SVG's temporary drawing
    (data/tmp/raster/<id>-<w>.png) instead; then the original is the title in the output folder."""
    url = str(entry.get("url") or "")
    try:
        temp = Path(url).resolve().is_relative_to((config.TMP_DIR / "raster").resolve())
    except (OSError, ValueError):
        temp = False
    if temp and entry.get("dest") and entry.get("title"):
        return str(Path(entry["dest"]) / entry["title"])
    return url


async def api_history_download(request: Request) -> Response:
    ctx = _ctx(request)
    eid, action = request.path_params["eid"], request.path_params["action"]
    await _json(request)
    entry = await run_in_threadpool(ctx.history.download, eid)
    if not entry:
        raise ApiError(404, "gone", "That entry isn't in the history any more.")
    if action == "remove":
        return _ok({"ok": await run_in_threadpool(ctx.history.remove_download, eid)})
    if action == "open" and entry.get("tool") in ("ripper", "design"):
        # An Image Ripper download / a Design Ripper export: open the folder it went to (our own database).
        folder = entry.get("dest")
        if entry["status"] != "done" or not folder or not Path(folder).is_dir():
            raise ApiError(404, "gone", "That folder isn't there any more (moved or deleted?).")
        try:
            await run_in_threadpool(desktop.open_file, folder)
        except OSError as e:
            raise ApiError(500, "os", "Windows refused that action.", str(e)) from e
        return _ok({"ok": True})
    if action == "reedit":
        # Touch Up's Edit again: re-open the original picture (the path comes from our database).
        if entry.get("tool") != "touchup":
            raise ApiError(400, "input", "Only Touch Up pictures can be edited again.")
        if not entry.get("url"):
            raise ApiError(404, "gone", "This was a pasted picture; there's no original to open. "
                                        "Open the saved picture instead.")
        try:
            r = await run_in_threadpool(ctx.add_local, [entry["url"]])
        except LocalPathError as e:
            raise ApiError(404, "gone", str(e)) from None
        if not r["files"]:
            raise ApiError(404, "gone", r["problems"][0] if r["problems"] else "The original file isn't there any more.")
        return _ok({"file": r["files"][0], "settings": entry.get("options") or {}})
    if action == "reconvert":
        # Re-open the Converter with this entry's original file (the path comes from our database).
        if entry.get("tool") != "converter":
            raise ApiError(400, "input", "Only conversions can be converted again.")
        try:
            r = await run_in_threadpool(ctx.add_local, [_original_of(entry)])
        except LocalPathError as e:
            raise ApiError(404, "gone", str(e)) from None
        if not r["files"]:
            raise ApiError(404, "gone", r["problems"][0] if r["problems"] else "The original file isn't there any more.")
        return _ok({"file": r["files"][0], "settings": entry.get("options") or {}})
    if action == "retrim":
        # Re-open the Trimmer with this entry's original file and segments (the path comes from our database).
        if entry.get("tool") != "trimmer":
            raise ApiError(400, "input", "Only Trimmer clips can be trimmed again.")
        opts = entry.get("options") or {}
        merged = opts.get("merge") if isinstance(opts.get("merge"), list) else None
        # A merge re-opens every clip it was made from, in order; the paths are our own records.
        wanted = [str(m.get("path") or "") for m in merged if isinstance(m, dict)] if merged else [entry.get("url") or ""]
        try:
            r = await run_in_threadpool(ctx.add_local, wanted)
        except LocalPathError as e:
            raise ApiError(404, "gone", str(e)) from None
        if not r["files"]:
            raise ApiError(404, "gone", r["problems"][0] if r["problems"] else "The original file isn't there any more.")
        return _ok({"file": r["files"][0], "files": r["files"], "problems": r["problems"], "settings": opts})
    if action == "copy_file":
        path = entry.get("path")
        if entry["status"] != "done" or not path or not Path(path).is_file():
            raise ApiError(404, "gone", "That file isn't there any more (moved or deleted?).")
        try:
            await run_in_threadpool(desktop.copy_file, path)
        except OSError as e:
            raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
        return _ok({"ok": True})
    if action == "copy_link":
        try:
            await run_in_threadpool(desktop.copy_text, entry["url"])
        except OSError as e:
            raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
        return _ok({"ok": True})
    if action not in ("open", "reveal", "copy"):
        raise ApiError(404, "input", "Unknown action.")
    # Only the file MAGPIE itself saved for this entry (the path comes from our own database).
    path = entry.get("path")
    if entry["status"] != "done" or not path or not Path(path).is_file():
        raise ApiError(404, "gone", "That file isn't there any more (moved or deleted?).")
    fn = {"open": desktop.open_file, "reveal": desktop.show_in_folder, "copy": desktop.copy_text}[action]
    try:
        await run_in_threadpool(fn, path)
    except OSError as e:
        raise ApiError(500, "os", "Windows refused that action.", str(e)) from e
    return _ok({"ok": True})


async def api_history_batch(request: Request) -> Response:
    ctx = _ctx(request)
    b = await run_in_threadpool(ctx.history.batch, request.path_params["bid"])
    if not b:
        raise ApiError(404, "gone", "That batch isn't in the history any more.")
    b["live"] = ctx.batches.get(b["id"]) is not None
    return _ok({"batch": b})


async def api_history_batch_action(request: Request) -> Response:
    ctx = _ctx(request)
    bid, action = request.path_params["bid"], request.path_params["action"]
    await _json(request)
    if action == "remove":
        live = ctx.batches.get(bid)
        if live and live.status in ("running", "paused"):
            raise ApiError(409, "input", "This batch is still running. Cancel it or let it finish first.")
        return _ok({"ok": await run_in_threadpool(ctx.history.remove_batch, bid)})
    if action == "copy_failed":
        b = await run_in_threadpool(ctx.history.batch, bid)
        if not b:
            raise ApiError(404, "gone", "That batch isn't in the history any more.")
        text = failed_text(b)
        try:
            await run_in_threadpool(desktop.copy_text, text)
        except OSError as e:
            raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
        return _ok({"text": text})
    raise ApiError(404, "input", "Unknown action.")


async def api_history_clear(request: Request) -> Response:
    ctx = _ctx(request)
    await _json(request)
    live = {b.id for b in ctx.batches.batches.values() if b.status in ("running", "paused")}
    await run_in_threadpool(ctx.history.clear, live)
    return _ok({"ok": True, "kept_running": len(live)})


async def api_archive(request: Request) -> Response:
    ctx = _ctx(request)
    lines = await run_in_threadpool(ctx.archive.lines, 5000)
    return _ok({"count": len(ctx.archive), "lines": lines, "file": "data\\archive.txt",
                "backup": ctx.archive.path.with_name(ctx.archive.path.name + ".bak").is_file()})


async def api_archive_clear(request: Request) -> Response:
    ctx = _ctx(request)
    await _json(request)
    try:
        n = await run_in_threadpool(ctx.archive.clear)
    except OSError as e:
        raise ApiError(500, "os", "Couldn't empty the archive file.", str(e)) from e
    return _ok({"cleared": n})


async def api_about(request: Request) -> Response:
    """The About page (version, release notes, open-source notices, data folder)."""
    data = await run_in_threadpool(about.info)
    data["data_dir"] = config.display_data_dir()
    return _ok(data)


async def api_about_open(request: Request) -> Response:
    """
    Open something from the About page: {"what": "data"} = the data folder in Explorer,
    {"what": "notices"} = THIRD-PARTY-NOTICES.txt, {"what": "url", "url": ...} = one of the
    links listed in about.py in the default browser (any other link is refused),
    {"what": "release"} = MAGPIE's own download page, "issues" = where to report bugs,
    "channel" = the maker's YouTube channel (fixed
    addresses, app_update.py).
    """
    body = await _json(request)
    what = body.get("what")
    try:
        if what == "data":
            config.ensure_dirs()
            await run_in_threadpool(desktop.open_file, config.DATA_DIR)
        elif what == "notices":
            await run_in_threadpool(desktop.open_file, about.NOTICES_FILE)
        elif what == "release" and app_update.REPO:
            await run_in_threadpool(desktop.open_url, app_update.page())
        elif what == "issues" and app_update.REPO:
            await run_in_threadpool(desktop.open_url, app_update.issues_page())
        elif what == "channel":
            await run_in_threadpool(desktop.open_url, app_update.CHANNEL)
        elif what == "url":
            url = body.get("url")
            if not isinstance(url, str) or not about.known_url(url):
                raise ApiError(400, "input", "That link isn't one of MAGPIE's own.")
            await run_in_threadpool(desktop.open_url, url)
        else:
            raise ApiError(400, "input", "Unknown thing to open.")
    except OSError as e:
        raise ApiError(500, "os", "Windows couldn't open it.", str(e)) from e
    return _ok({"opened": what})


async def api_update(request: Request) -> Response:
    ctx = _ctx(request)
    action = request.path_params.get("action")
    if action is None:
        return _ok({"update": ctx.updater.state()})
    await _json(request)
    if action == "check":
        return _ok({"update": await run_in_threadpool(ctx.updater.check)})
    if action == "start":
        started, message = ctx.updater.start()
        if not started:
            raise ApiError(409, "busy", message)
        return _ok({"update": ctx.updater.state()})
    raise ApiError(404, "input", "Unknown action.")


async def api_diagnostics(request: Request) -> Response:
    ctx = _ctx(request)
    full = await run_in_threadpool(diagnostics.collect, ctx.settings)
    ctx.last_report = full                         # for the debug log (redacted there)
    report = {k: v for k, v in full.items() if k not in ("ffmpeg_path", "deno_path")}
    report["cookies"] = cookies.summary(ctx.settings)
    report["firefox_profile"] = cookies.firefox_profile_found()
    report["history"] = await run_in_threadpool(ctx.history.counts)
    report["archive_count"] = len(ctx.archive)
    report["data_dir"] = config.display_data_dir()
    return _ok({"report": report})


async def api_diagnostics_log(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request)
    action = _choice(("text", "copy", "save"))(body.get("action") or "text")
    report = getattr(ctx, "last_report", None) or await run_in_threadpool(diagnostics.collect, ctx.settings)
    extra = {"Engine update": f"{ctx.updater.status} (channel {ctx.updater.channel})",
             "History": await run_in_threadpool(ctx.history.counts), "Archive entries": len(ctx.archive),
             "Window": "desktop" if desktop.window is not None else "server only (--no-window)"}
    text = await run_in_threadpool(diagnostics.debug_log_text, report, ctx.settings, extra)
    if action == "copy":
        try:
            await run_in_threadpool(desktop.copy_text, text)
        except OSError as e:
            raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
        return _ok({"text": text, "copied": True})
    if action == "save":
        if desktop.window is None:
            raise ApiError(409, "no_window", "Saving needs the MAGPIE window. Use Copy instead.")
        name = f"MAGPIE debug log {time.strftime('%Y-%m-%d %H%M')}.txt"
        chosen = await run_in_threadpool(desktop.save_file, ctx.settings.get("download_dir"), name)
        if not chosen:
            return _ok({"text": text, "path": None})
        target = Path(chosen)
        if target.suffix.lower() != ".txt":
            target = target.with_suffix(target.suffix + ".txt")
        await run_in_threadpool(lambda: target.write_text(text, encoding="utf-8-sig"))
        return _ok({"text": text, "path": str(target)})
    return _ok({"text": text})


# ---------------------------------------------------------------------------
# Local files + File Converter


async def api_local_pick(request: Request) -> Response:
    ctx = _ctx(request)
    if desktop.window is None:
        raise ApiError(409, "no_window", "The file dialog needs the MAGPIE window. Type or paste the file's path instead.")
    body = await _json(request)
    start = None
    if body.get("start"):
        start = _abs_folder(body.get("start"))
    chosen = await run_in_threadpool(desktop.pick_files, start)
    if not chosen:
        return _ok({"files": [], "problems": []})
    return _ok(await run_in_threadpool(ctx.add_local, chosen[:MAX_LOCAL_PATHS]))


async def api_local_probe(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request, MAX_BODY_BATCH)
    raw = body.get("paths")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_LOCAL_PATHS:
        raise ApiError(400, "input", f"Send between 1 and {MAX_LOCAL_PATHS} paths.")
    return _ok(await run_in_threadpool(ctx.add_local, raw))


async def api_local_web(request: Request) -> Response:
    """
    A picture dragged in from a browser or Discord. Either its bytes (Content-Type image/*, name in
    the query), or JSON {urls: [...]}: the first link that is a picture is fetched, with the Image
    Ripper's rules (no private addresses, no cookies, a size limit). Returns {files, problems}.
    """
    ctx = _ctx(request)
    if (request.headers.get("content-type") or "").startswith("image/"):
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > webdrop.MAX_BYTES:
                raise ApiError(413, "input", "That picture is too big.")
        make = lambda: webdrop.store(bytes(data), request.query_params.get("name") or "")   # noqa: E731
    else:
        urls = (await _json(request)).get("urls")
        if not isinstance(urls, list) or not 1 <= len(urls) <= 6 or not all(isinstance(u, str) and len(u) <= 4000 for u in urls):
            raise ApiError(400, "input", "Bad links.")
        make = lambda: webdrop.fetch_first(urls)                                            # noqa: E731
    try:
        path = await run_in_threadpool(make)
    except webdrop.DropError as e:
        raise ApiError(422, "input", str(e)) from None
    return _ok(await run_in_threadpool(ctx.add_local, [str(path)]))


async def api_local_forget(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request, MAX_BODY_BATCH)
    ids = body.get("ids")
    if not isinstance(ids, list) or len(ids) > MAX_CONVERT_ITEMS:
        raise ApiError(400, "input", "Bad ids.")
    for fid in ids:
        if isinstance(fid, str):
            ctx.proxies.forget(fid)
    return _ok({"forgotten": await run_in_threadpool(ctx.local.forget, ids)})


async def api_local_raster(request: Request) -> Response:
    """An SVG drawn by the window (a <canvas> PNG): stored in data/tmp/raster for its conversion."""
    ctx = _ctx(request)
    f = ctx.local.get(request.path_params["fid"])
    if not f:
        raise ApiError(404, "gone", "That file isn't open any more. Add it again.")
    if (request.headers.get("content-type") or "") != "image/png":
        raise ApiError(415, "input", "Expected a PNG.")
    from .local import MAX_RASTER_BYTES
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_RASTER_BYTES:
            raise ApiError(413, "input", "That drawing is too big.")
    try:
        _, w, h = await run_in_threadpool(ctx.local.save_raster, f, body)
    except LocalPathError as e:
        raise ApiError(400, "input", str(e)) from None
    return _ok({"width": w, "height": h})


def _local_or_404(request: Request):
    f = _ctx(request).local.get(request.path_params["fid"])
    if not f or not f.path.is_file():
        return None
    return f


async def local_file_route(request: Request) -> Response:
    """A registered file's bytes, by opaque id (Range works; the Trimmer's player uses this too)."""
    f = _local_or_404(request)
    ctype = CONTENT_TYPES.get(f.path.suffix.lower()) if f else None
    if not f or not ctype:
        return Response("Unknown file id", status_code=404, media_type="text/plain")
    headers = {"cache-control": "no-store"}
    if ctype == "image/svg+xml":
        # Only ever shown inside <img> (scripts never run there); if opened directly, still nothing runs.
        headers["content-security-policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
    return FileResponse(f.path, media_type=ctype, headers=headers, content_disposition_type="inline")


async def local_thumb_route(request: Request) -> Response:
    ctx = _ctx(request)
    f = _local_or_404(request)
    if not f:
        return Response("Unknown file id", status_code=404, media_type="text/plain")
    await run_in_threadpool(ctx.local.ensure_probe, f, ctx.tools.ffprobe)
    thumb = await run_in_threadpool(ctx.local.thumbnail, f, ctx.tools.ffmpeg)
    if thumb is None:
        return Response("No picture", status_code=404, media_type="text/plain")
    if thumb == f.path:                                   # SVG: the drawing itself
        return FileResponse(thumb, media_type="image/svg+xml", headers={
            "cache-control": "no-store",
            "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"})
    return FileResponse(thumb, media_type="image/jpeg", headers={"cache-control": "private, max-age=3600"})


def _convert_items(ctx: Context, body: dict[str, Any]) -> list[dict[str, Any]]:
    raw = body.get("items")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CONVERT_ITEMS:
        raise ApiError(400, "input", f"Add between 1 and {MAX_CONVERT_ITEMS} files.")
    out = []
    for it in raw:
        if not isinstance(it, dict):
            raise ApiError(400, "input", "Bad item.")
        f = ctx.local.get(it.get("file_id"))
        if not f:
            raise ApiError(404, "gone", "A file in the list isn't open any more. Add it again.")
        target = it.get("target")
        if target not in convert.ALL_TARGETS:
            raise ApiError(400, "input", f"Unknown target {target!r}.")
        group = convert.target_group(target)
        try:
            opts = convert.clean_options(group, it.get("options"))
        except ValueError as e:
            raise ApiError(400, "input", f"{f.name}: {e}") from None
        out.append({"file": f, "target": target, "group": group, "options": opts, "name": _typed_name(it.get("name"))})
    return out


def _typed_name(raw: Any) -> str | None:
    """The name typed in the save bar for one file (None = the automatic name)."""
    if raw is None:
        return None
    if not isinstance(raw, str) or len(raw) > 300:
        raise ApiError(400, "input", "That file name is too long.")
    return paths.typed_name(raw)


def _dest_for(ctx: Context, body: dict[str, Any], f) -> tuple[str, str]:
    """(output folder, mode). 'next' = the original's own folder (decided here, never by the page)."""
    mode = _choice(("next", "folder"))(body.get("dest_mode") or "next")
    if mode == "folder":
        return _abs_folder(body.get("dest"), "folder to save to"), mode
    return _next_to(ctx, f), mode


def _next_to(ctx: Context, f) -> str:
    """The original's own folder; a picture dragged in from a web page has none: <downloads>\\Images."""
    if not webdrop.is_dropped(f.path):
        return str(f.path.parent)
    folder = Path(ctx.settings.get("download_dir") or config.default_download_dir()) / "Images"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder)


def _plan_one(ctx: Context, it: dict[str, Any], nvenc: bool) -> tuple[convert.Plan, Path]:
    """Plan one item. An SVG is planned from the PNG the window drew (when it exists)."""
    f = it["file"]
    ctx.local.ensure_probe(f, ctx.tools.ffprobe)
    if f.error or not f.info:
        return convert.Plan(ok=False, error=f.error or "Couldn't read the file.", badge="Can't convert"), f.path
    opts = dict(it["options"], nvenc=nvenc)
    p = convert.plan(f.info, it["target"], opts)
    if p.ok and p.raster_width:
        raster = f.rasters.get(p.raster_width)
        if raster and raster.is_file() and ctx.tools.ffprobe:
            # PNG: the drawing is saved as it is; other targets: converted with no resize.
            rp = convert.plan_from_raster(p, convert.probe(ctx.tools.ffprobe, raster), it["target"], opts)
            if rp.mode == "copy":
                rp.estimate = raster.stat().st_size
            return rp, raster
    return p, f.path


async def api_convert_plan(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request, MAX_BODY_BATCH)
    items = _convert_items(ctx, body)
    nvenc = await run_in_threadpool(lambda: ctx.nvenc)

    def work() -> list[dict[str, Any]]:
        out = []
        for it in items:
            p, _ = _plan_one(ctx, it, nvenc)
            dest, _mode = _dest_for(ctx, body, it["file"])
            name = convert.output_name(it["file"].name, p, it["name"]) if p.ok else None
            shown = paths.next_free_name(Path(dest), name).name if name and Path(dest).is_dir() else name
            out.append({"file_id": it["file"].id, "plan": p.public(), "name": shown, "dest": dest})
        return out

    return _ok({"plans": await run_in_threadpool(work)})


async def api_convert(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request, MAX_BODY_BATCH)
    items = _convert_items(ctx, body)
    nvenc = await run_in_threadpool(lambda: ctx.nvenc)

    def work() -> list[dict[str, Any]]:
        planned, total = [], {}
        for it in items:
            f = it["file"]
            p, src = _plan_one(ctx, it, nvenc)
            if not p.ok:
                raise ApiError(400, "input", f"{f.name}: {p.error}")
            if p.raster_width and src == f.path:
                raise ApiError(409, "input", f"{f.name}: the SVG hasn't been drawn yet. Press Convert again.")
            dest, mode = _dest_for(ctx, body, f)
            planned.append((it, p, src, dest, mode))
            total[dest] = total.get(dest, 0) + (p.estimate or 0)
        for dest, need in total.items():
            try:
                enough, free = paths.check_free_space(dest, need)
            except OSError:
                raise ApiError(400, "path", f"The folder {dest} isn't available.") from None
            if not enough:
                raise ApiError(507, "space", f"Not enough free space in {dest}: about {need / 1e9:.1f} GB needed, "
                                             f"{free / 1e9:.1f} GB free.")
        if body.get("dest_mode") == "folder" and planned:
            _remember_folder(ctx, planned[0][3])
        jobs = []
        for it, p, src, dest, mode in planned:
            f = it["file"]
            # src = what ffmpeg reads (for an SVG: the PNG the window drew, a temp file);
            # original = the user's own file (history and "Convert again" use it).
            req = {"tool": "convert", "src": str(src), "original": str(f.path), "dest": dest,
                   "name": convert.output_name(f.name, p, it["name"]),
                   "input_args": p.input_args, "args": p.args, "duration": p.duration, "ext": p.ext,
                   "label": convert.TARGET_LABELS.get(it["target"], it["target"]), "badge": p.badge,
                   "mode": p.mode, "warnings": p.warnings, "lane": p.lane, "file_id": f.id,
                   "target": it["target"], "group": it["group"], "options": it["options"], "dest_mode": mode}
            thumb = f"/local-thumb/{f.id}" if ctx.local.public(f)["thumb"] else None
            jobs.append(ctx.jobs.submit(req, title=f.name, platform="local", thumbnail=thumb).public())
        return jobs

    return _ok({"jobs": await run_in_threadpool(work), "settings": ctx.settings})


# ---------------------------------------------------------------------------
# Clip Trimmer


async def api_trim_preview(request: Request) -> Response:
    """Play the file directly, or make (or report) its 540p preview proxy."""
    ctx = _ctx(request)
    body = await _json(request)
    f = ctx.local.get(body.get("file_id"))
    if not f or not f.path.is_file():
        raise ApiError(404, "gone", "That file isn't open any more. Add it again.")
    await run_in_threadpool(ctx.local.ensure_probe, f, ctx.tools.ffprobe)
    if f.error or not f.info:
        raise ApiError(400, "input", f.error or "Couldn't read the file.")
    need, reason = trim_local.needs_preview_proxy(f.info)
    if body.get("force_proxy") is True and f.info.get("video"):
        need, reason = True, reason or "the window couldn't play it"
    if not need and f.path.suffix.lower() in CONTENT_TYPES:
        return _ok({"mode": "direct", "src": f"/local/{f.id}", "status": "done", "reason": ""})
    if not need:
        need, reason = True, reason or f".{f.path.suffix.lstrip('.')} files don't play in the window"
    st = ctx.proxies.start(f, reason)
    return _ok({"mode": "proxy", **st.public()})


async def local_preview_route(request: Request) -> Response:
    """A finished preview proxy, by the file's opaque id (Range works)."""
    ctx = _ctx(request)
    fid = request.path_params["fid"]
    if not ctx.local.get(fid):
        return Response("Unknown file id", status_code=404, media_type="text/plain")
    p = ctx.proxies.ready_path(fid)
    if not p:
        return Response("No preview", status_code=404, media_type="text/plain")
    return FileResponse(p, media_type="video/mp4", headers={"cache-control": "no-store"},
                        content_disposition_type="inline")


def _trim_items(ctx: Context, body: dict[str, Any]) -> list[dict[str, Any]]:
    raw = body.get("items")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CONVERT_ITEMS:
        raise ApiError(400, "input", f"Add between 1 and {MAX_CONVERT_ITEMS} clips.")
    out = []
    for it in raw:
        if not isinstance(it, dict):
            raise ApiError(400, "input", "Bad item.")
        f = ctx.local.get(it.get("file_id"))
        if not f:
            raise ApiError(404, "gone", "A clip in the list isn't open any more. Add it again.")
        preset = it.get("preset")
        if preset not in trim_local.TRIM_PRESETS:
            raise ApiError(400, "input", f"Unknown preset {preset!r}.")
        segs = _segments(it.get("segments"))
        try:
            opts = trim_local.clean_options(it.get("options"))
        except trim_local.TrimError as e:
            raise ApiError(400, "input", f"{f.name}: {e}") from None
        out.append({"file": f, "preset": preset, "options": opts, "name": _typed_name(it.get("name")),
                    "segments": [[s, e] for s, e in segs]})
    return out


def _merge_flag(body: dict[str, Any], items: list[dict[str, Any]]) -> bool:
    """Trimmer "Merge into one video": needs two clips or more."""
    merge = body.get("merge", False)
    if not isinstance(merge, bool):
        raise ApiError(400, "input", "Bad merge choice.")
    if merge and len(items) < 2:
        raise ApiError(400, "input", "Add at least two clips to merge them.")
    return merge


def _merge_job(ctx: Context, body: dict[str, Any], items: list[dict[str, Any]], nvenc: bool) -> list[dict[str, Any]]:
    """One job that merges every clip (their segments, in order) into one video."""
    for it in items:
        ctx.local.ensure_probe(it["file"], ctx.tools.ffprobe)
    p = trimmod.plan_merge_for(items, nvenc, ctx.tools.ffprobe, ctx.keyframes)
    if not p.ok:
        raise ApiError(400, "input", p.error)
    first = items[0]["file"]
    dest, mode = _dest_for(ctx, body, first)
    try:
        enough, free = paths.check_free_space(dest, p.estimate or 0)
    except OSError:
        raise ApiError(400, "path", f"The folder {dest} isn't available.") from None
    if not enough:
        raise ApiError(507, "space", f"Not enough free space in {dest}: about {(p.estimate or 0) / 1e9:.1f} GB "
                                     f"needed, {free / 1e9:.1f} GB free.")
    if mode == "folder":
        _remember_folder(ctx, dest)
    req = trimmod.merge_request(items, p, dest, mode)
    thumb = f"/local-thumb/{first.id}" if ctx.local.public(first)["thumb"] else None
    title = f"{first.name} + {len(items) - 1} more"
    return [ctx.jobs.submit(req, title=title, platform="local", thumbnail=thumb).public()]


def _trim_template(ctx: Context, name: str | None = None) -> str:
    if name:
        return paths.literal_template(name)
    return str(ctx.settings.get("trim_template") or trim_local.DEFAULT_TRIM_TEMPLATE)


async def api_trim_plan(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request, MAX_BODY_BATCH)
    items = _trim_items(ctx, body)
    nvenc = await run_in_threadpool(lambda: ctx.nvenc)
    merge = _merge_flag(body, items)

    def work() -> dict[str, Any]:
        out = []
        for it in items:
            f = it["file"]
            ctx.local.ensure_probe(f, ctx.tools.ffprobe)
            p = trimmod.plan_for(f, it["segments"], it["preset"], it["options"], nvenc, ctx.tools.ffprobe,
                                 ctx.keyframes)
            dest, _ = _dest_for(ctx, body, f)
            names = trimmod.output_names(f, p, _trim_template(ctx, it["name"]), Path(dest)) if p.ok else []
            out.append({"file_id": f.id, "plan": p.public(), "names": names, "dest": dest})
        res: dict[str, Any] = {"plans": out}
        if merge:
            mp = trimmod.plan_merge_for(items, nvenc, ctx.tools.ffprobe, ctx.keyframes)
            dest, _ = _dest_for(ctx, body, items[0]["file"])
            res["merge"] = {"plan": mp.public(), "dest": dest,
                            "name": trimmod.merge_name(items, mp, Path(dest)) if mp.ok else ""}
        return res

    return _ok(await run_in_threadpool(work))


async def api_trim(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request, MAX_BODY_BATCH)
    items = _trim_items(ctx, body)
    nvenc = await run_in_threadpool(lambda: ctx.nvenc)
    merge = _merge_flag(body, items)

    def work() -> list[dict[str, Any]]:
        if merge:
            return _merge_job(ctx, body, items, nvenc)
        planned, total = [], {}
        for it in items:
            f = it["file"]
            ctx.local.ensure_probe(f, ctx.tools.ffprobe)
            p = trimmod.plan_for(f, it["segments"], it["preset"], it["options"], nvenc, ctx.tools.ffprobe,
                                 ctx.keyframes)
            if not p.ok:
                raise ApiError(400, "input", f"{f.name}: {p.error}")
            dest, mode = _dest_for(ctx, body, f)
            planned.append((it, p, dest, mode))
            total[dest] = total.get(dest, 0) + (p.estimate or 0)
        for dest, need in total.items():
            try:
                enough, free = paths.check_free_space(dest, need)
            except OSError:
                raise ApiError(400, "path", f"The folder {dest} isn't available.") from None
            if not enough:
                raise ApiError(507, "space", f"Not enough free space in {dest}: about {need / 1e9:.1f} GB needed, "
                                             f"{free / 1e9:.1f} GB free.")
        if body.get("dest_mode") == "folder" and planned:
            _remember_folder(ctx, planned[0][2])
        jobs = []
        for it, p, dest, mode in planned:
            f = it["file"]
            thumb = f"/local-thumb/{f.id}" if ctx.local.public(f)["thumb"] else None
            for req in trimmod.job_requests(f, p, dest, mode, _trim_template(ctx, it["name"]), it["segments"], it["options"]):
                jobs.append(ctx.jobs.submit(req, title=f.name, platform="local", thumbnail=thumb).public())
        return jobs

    return _ok({"jobs": await run_in_threadpool(work), "settings": ctx.settings})


async def api_clipboard_file(request: Request) -> Response:
    """Put a file MAGPIE made on the clipboard. Only a finished job's own output (or a history entry's)."""
    ctx = _ctx(request)
    body = await _json(request)
    path = None
    if body.get("job_id") is not None:
        job = ctx.jobs.get(body.get("job_id")) if isinstance(body.get("job_id"), str) else None
        if job and job.status == "done" and job.path:
            path = job.path
    elif body.get("history_id") is not None:
        hid = body.get("history_id")
        entry = await run_in_threadpool(ctx.history.download, hid) if isinstance(hid, str) else None
        if entry and entry.get("status") == "done":
            path = entry.get("path")
    else:
        raise ApiError(400, "input", "Which file?")
    if not path or not Path(path).is_file():
        raise ApiError(404, "gone", "That file isn't there any more (moved or deleted?).")
    try:
        await run_in_threadpool(desktop.copy_file, path)
    except OSError as e:
        raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
    return _ok({"ok": True, "name": Path(path).name})


# ---------------------------------------------------------------------------
# Image Ripper

MAX_RIPPER_IDS = 5000
SVG_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"


async def api_ripper_scan(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request)
    mode = _choice(("quick", "deep", "browse"))(body.get("mode") or "quick")
    if body.get("scan_id") is not None:
        if mode == "quick":
            raise ApiError(400, "input", "Only a deep scan or a browse window can be added to a scan.")
        _scan_or_404(ctx, body.get("scan_id"))
        try:
            scan = (ctx.ripper.deep if mode == "deep" else ctx.ripper.browse)(body.get("scan_id"))
        except RuntimeError:
            raise ApiError(409, "busy", "This scan is still running. Stop it or wait for it first.") from None
        if not scan:
            raise ApiError(404, "gone", "That scan isn't open any more. Scan the page again.")
        return _ok({"scan": scan.public()})
    url = str(body.get("url") or "").strip()
    if url and "://" not in url[:12]:
        url = "https://" + url                                # "example.org" -> https://example.org
    try:
        scan = await run_in_threadpool(ctx.ripper.start, url, mode)
    except ripfetch.BlockedURL as e:
        raise ApiError(400, "url", e.message) from None
    return _ok({"scan": scan.public()})


def _scan_or_404(ctx: Context, sid: Any):
    scan = ctx.ripper.get(sid, kind="images")
    if not scan:
        raise ApiError(404, "gone", "That scan isn't open any more. Scan the page again.")
    return scan


async def api_ripper_get(request: Request) -> Response:
    ctx = _ctx(request)
    sid = request.path_params["sid"]
    scan = _scan_or_404(ctx, sid)
    if request.method == "DELETE":
        return _ok({"ok": await run_in_threadpool(ctx.ripper.delete, scan.id)})
    return _ok({"scan": scan.public()})


async def api_ripper_collect(request: Request) -> Response:
    """Browse mode: collect what the window shows now (the images arrive as scan events)."""
    ctx = _ctx(request)
    await _json(request)
    _scan_or_404(ctx, request.path_params["sid"])
    if not await run_in_threadpool(ctx.ripper.collect, request.path_params["sid"]):
        raise ApiError(409, "closed", "The browse window isn't open any more.")
    return _ok({"ok": True})


async def api_ripper_stop(request: Request) -> Response:
    ctx = _ctx(request)
    await _json(request)
    _scan_or_404(ctx, request.path_params["sid"])
    return _ok({"ok": await run_in_threadpool(ctx.ripper.stop, request.path_params["sid"])})


def _image_response(found: Any, kind: str) -> Response:
    """One cached image of a scan (of that kind), by its opaque id. The type is the sniffed one, never the site's."""
    if not found or found[0].kind != kind:
        return Response("Unknown image id", status_code=404, media_type="text/plain")
    scan, im = found
    if im.status != "done" or not im.path or not im.path.is_file() or scan.deleted:
        return Response("Unknown image id", status_code=404, media_type="text/plain")
    headers = {"cache-control": "private, max-age=3600"}
    if im.kind == "svg":
        # Only ever shown inside <img> (scripts never run there); opened directly, still nothing runs.
        headers["content-security-policy"] = SVG_CSP
    return FileResponse(im.path, media_type=sniff.TYPES[im.kind][2], headers=headers,
                        content_disposition_type="inline")


async def ripper_image_route(request: Request) -> Response:
    return _image_response(_ctx(request).ripper.image(request.path_params["iid"]), "images")


async def api_ripper_raster(request: Request) -> Response:
    """An SVG the window drew on a <canvas> at the chosen width, for Save as PNG/JPG."""
    ctx = _ctx(request)
    if (request.headers.get("content-type") or "") != "image/png":
        raise ApiError(415, "input", "Expected a PNG.")
    try:
        width = int(request.query_params.get("w") or "0")
    except ValueError:
        raise ApiError(400, "input", "Bad width.") from None
    if not 16 <= width <= convert.SVG_MAX_WIDTH:
        raise ApiError(400, "input", "Bad width.")
    found = ctx.ripper.image(request.path_params["iid"])
    if found and found[0].kind != "images":                      # a design scan's brand image
        raise ApiError(400, "input", "That image isn't in the scan any more.")
    from .local import MAX_RASTER_BYTES
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_RASTER_BYTES:
            raise ApiError(413, "input", "That drawing is too big.")
    try:
        await run_in_threadpool(ctx.ripper.save_raster, request.path_params["iid"], width, body)
    except (ValueError, LocalPathError) as e:
        raise ApiError(400, "input", str(e)) from None
    return _ok({"ok": True})


def svg_draw_width(im, wanted: Any) -> int:
    """The width an SVG is drawn at: the chosen one, else its own (at least SVG_MIN_WIDTH)."""
    if isinstance(wanted, int) and not isinstance(wanted, bool) and 16 <= wanted <= convert.SVG_MAX_WIDTH:
        return wanted
    return max(convert.SVG_MIN_WIDTH, min(convert.SVG_MAX_WIDTH, int(im.width or 0)))


async def api_ripper_download(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request, MAX_BODY_BATCH)
    scan = _scan_or_404(ctx, body.get("scan_id"))
    ids = body.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_RIPPER_IDS:
        raise ApiError(400, "input", "Select at least one image.")
    save_as = _choice(("original", "png", "jpg"))(body.get("save_as") or "original")
    mode = _choice(("site", "folder"))(body.get("dest_mode") or "site")
    if mode == "folder":
        dest = Path(_abs_folder(body.get("dest"), "folder to save to"))
    else:
        base = ctx.settings.get("download_dir") or str(config.default_download_dir())
        dest = Path(base) / "Images" / scan.site
    images = []
    for iid in dict.fromkeys(i for i in ids if isinstance(i, str)):
        found = ctx.ripper.image(iid)
        if not found or found[0] is not scan:
            raise ApiError(404, "gone", "An image in the selection isn't in this scan any more.")
        im = found[1]
        if im.status != "done" or not im.path or not im.path.is_file():
            raise ApiError(400, "input", "Only images that loaded can be saved.")
        images.append(im)
    if not images:
        raise ApiError(400, "input", "Select at least one image.")
    svg_width = body.get("svg_width")
    quality = _number(1, 100, integer=True)(body.get("jpg_quality", 92))
    if save_as != "original":
        missing = [{"id": im.id, "width": svg_draw_width(im, svg_width)} for im in images
                   if im.kind == "svg" and svg_draw_width(im, svg_width) not in im.rasters]
        if missing:
            raise ApiError(409, "svg_not_drawn", "Some SVGs haven't been drawn yet.", json.dumps(missing))

    def work() -> dict[str, Any]:
        def ext_for(im) -> str:
            if save_as == "original" or im.kind == save_as:
                return sniff.TYPES[im.kind][1]
            return save_as
        names = file_names(images, scan.site, ext_for)
        files, warnings, total = [], [], 0
        notes: set[str] = set()
        opts = convert.clean_options("image", {"quality": quality})
        for im, name in zip(images, names):
            if save_as == "original" or im.kind == save_as:
                files.append({"src": str(im.path), "name": name})
                total += im.size
                continue
            src = im.path
            if im.kind == "svg":
                src = im.rasters[svg_draw_width(im, svg_width)]
                if save_as == "png":                          # the drawing already is the PNG
                    files.append({"src": str(src), "name": name})
                    total += src.stat().st_size
                    continue
            info = convert.probe(ctx.tools.ffprobe, src) if ctx.tools.ffprobe else None
            p = convert.plan(info, save_as, opts) if info else None
            if not p or not p.ok:
                # Can't convert this one: save the original instead, and say so.
                orig = sniff.TYPES[im.kind][1]
                files.append({"src": str(im.path), "name": name.rsplit(".", 1)[0] + "." + orig})
                warnings.append(f"{name}: couldn't be converted ({p.error if p else 'no ffprobe'}); "
                                f"saved as {orig.upper()} instead.")
                total += im.size
                continue
            notes.update(p.notes or [])
            files.append({"src": str(src), "name": name, "input_args": p.input_args, "args": p.args, "ext": p.ext})
            total += max(im.size, p.estimate or 0)
        try:
            enough, _free = paths.check_free_space(dest, total)
        except OSError:
            raise ApiError(400, "path", f"The folder {dest} isn't available.") from None
        if not enough:
            raise ApiError(507, "space", f"Not enough free space in {dest}.")
        if mode == "folder":
            _remember_folder(ctx, str(dest))
        n = len(files)
        req = {"tool": "ripper", "dest": str(dest), "files": files, "page_url": scan.final_url or scan.url,
               "site": scan.site, "scan_id": scan.id, "save_as": save_as, "count": n, "modes": list(scan.modes),
               "dest_mode": mode, "lane": "image", "warnings": warnings + sorted(notes)[:5],
               "label": {"original": "Original", "png": "PNG", "jpg": "JPG"}[save_as]}
        job = ctx.jobs.submit(req, title=f"{n} image{'s' if n != 1 else ''} from {scan.site}", platform="web",
                              thumbnail=f"/ripper/{images[0].id}")
        ctx.ripper.pin(scan, job.id)
        return {"job": job.public(), "dest": str(dest)}

    return _ok(await run_in_threadpool(work))


async def api_ripper_copy(request: Request) -> Response:
    """The image's link, or the cached file itself (CF_HDROP: pastes as a file), on the clipboard."""
    ctx = _ctx(request)
    body = await _json(request)
    found = ctx.ripper.image(body.get("id"))
    if not found or found[0].kind != "images":
        raise ApiError(404, "gone", "That image isn't in the scan any more.")
    im = found[1]
    what = _choice(("url", "file"))(body.get("what") or "url")
    try:
        if what == "url":
            if not (im.fetched_url or im.url):
                raise ApiError(400, "input", "This image is part of the page itself (inline), so it has no link.")
            await run_in_threadpool(desktop.copy_text, im.fetched_url or im.url)
        else:
            if im.status != "done" or not im.path or not im.path.is_file():
                raise ApiError(404, "gone", "That image isn't in the cache any more.")
            await run_in_threadpool(desktop.copy_file, im.path)
    except OSError as e:
        raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
    return _ok({"ok": True})


# ---------------------------------------------------------------------------
# Design Ripper. Its scans live in the Image Ripper's ScanManager (kind "design").

MAX_PALETTE_PNG = 8 * 1024 * 1024
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _design_or_404(ctx: Context, sid: Any):
    scan = ctx.ripper.get(sid, kind="design")
    if not scan or scan.deleted:
        raise ApiError(404, "gone", "That scan isn't open any more. Scan the page again.")
    return scan


async def api_design_scan(request: Request) -> Response:
    ctx = _ctx(request)
    body = await _json(request)
    mode = _choice(("quick", "deep", "browse"))(body.get("mode") or "quick")
    if body.get("scan_id") is not None:
        if mode == "quick":
            raise ApiError(400, "input", "Only a deep scan or a browse window can be added to a scan.")
        _design_or_404(ctx, body.get("scan_id"))
        try:
            scan = (ctx.ripper.deep if mode == "deep" else ctx.ripper.browse)(body.get("scan_id"))
        except RuntimeError:
            raise ApiError(409, "busy", "This scan is still running. Stop it or wait for it first.") from None
        if not scan:
            raise ApiError(404, "gone", "That scan isn't open any more. Scan the page again.")
        return _ok({"scan": scan.public()})
    url = str(body.get("url") or "").strip()
    if url and "://" not in url[:12]:
        url = "https://" + url
    try:
        scan = await run_in_threadpool(ctx.ripper.start, url, mode, "design")
    except ripfetch.BlockedURL as e:
        raise ApiError(400, "url", e.message) from None
    return _ok({"scan": scan.public()})


async def api_design_get(request: Request) -> Response:
    ctx = _ctx(request)
    scan = _design_or_404(ctx, request.path_params["sid"])
    if request.method == "DELETE":
        return _ok({"ok": await run_in_threadpool(ctx.ripper.delete, scan.id)})
    return _ok({"scan": scan.public()})


async def api_design_stop(request: Request) -> Response:
    ctx = _ctx(request)
    await _json(request)
    scan = _design_or_404(ctx, request.path_params["sid"])
    return _ok({"ok": await run_in_threadpool(ctx.ripper.stop, scan.id)})


async def api_design_collect(request: Request) -> Response:
    """Browse mode: read the design of what the window shows now (the report arrives as design events)."""
    ctx = _ctx(request)
    await _json(request)
    scan = _design_or_404(ctx, request.path_params["sid"])
    if not await run_in_threadpool(ctx.ripper.collect, scan.id):
        raise ApiError(409, "closed", "The browse window isn't open any more.")
    return _ok({"ok": True})


async def design_image_route(request: Request) -> Response:
    """A brand image (logo, icon, share image, hero) of a design scan."""
    return _image_response(_ctx(request).ripper.image(request.path_params["iid"]), "design")


async def api_design_font(request: Request) -> Response:
    """A cached font file's bytes, for the preview (the window loads them with new FontFace(name, bytes)).
    Never offered as a download: no file name, no attachment, not stored by the browser."""
    found = await run_in_threadpool(dscan.font_file, _ctx(request).ripper, request.path_params["fid"])
    if not found:
        raise ApiError(404, "gone", "That font file isn't in the scan any more.")
    path, _ctype = found
    data = await run_in_threadpool(path.read_bytes)
    return Response(data, media_type="application/octet-stream", headers={"cache-control": "no-store"})


async def api_design_png(request: Request) -> Response:
    """palette.png, drawn by the window on a <canvas> (the server has no drawing library)."""
    ctx = _ctx(request)
    scan = _design_or_404(ctx, request.path_params["sid"])
    if (request.headers.get("content-type") or "") != "image/png":
        raise ApiError(415, "input", "Expected a PNG.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_PALETTE_PNG:
            raise ApiError(413, "input", "That drawing is too big.")
    if not body.startswith(_PNG_MAGIC) or not scan.dir:
        raise ApiError(400, "input", "That isn't a PNG.")

    def store() -> None:
        scan.dir.mkdir(parents=True, exist_ok=True)
        out = scan.dir / "palette.png"
        out.write_bytes(body)
        scan.palette_png = out
    await run_in_threadpool(store)
    return _ok({"ok": True})


def _design_title(scan) -> str:
    brand = (scan.design or {}).get("brand") or {}
    return str(brand.get("site_name") or scan.title or brand.get("title") or scan.site)[:120]


async def api_design_export(request: Request) -> Response:
    """Write the chosen files into the scan cache, then one job copies them into the folder."""
    ctx = _ctx(request)
    body = await _json(request)
    scan = _design_or_404(ctx, body.get("scan_id"))
    if not scan.design:
        raise ApiError(409, "input", "The scan hasn't found anything to export yet.")
    formats = body.get("formats")
    if not isinstance(formats, list) or not formats or len(formats) > len(dexport.FORMATS):
        raise ApiError(400, "input", "Choose at least one format.")
    formats = [_choice(dexport.FORMATS)(f) for f in dict.fromkeys(formats)]
    if "png" in formats and not (scan.palette_png and scan.palette_png.is_file()):
        raise ApiError(409, "png_not_drawn", "The palette picture hasn't been drawn yet.")
    mode = _choice(("site", "folder"))(body.get("dest_mode") or "site")
    if mode == "folder":
        dest = Path(_abs_folder(body.get("dest"), "folder to save to"))
    else:
        base = ctx.settings.get("download_dir") or str(config.default_download_dir())
        dest = Path(base) / "Design" / scan.site
    rep = scan.design
    url = scan.final_url or scan.url
    title = _design_title(scan)

    def work() -> dict[str, Any]:
        assert scan.dir
        n = 1
        while (scan.dir / f"export-{n}").exists():
            n += 1
        out = scan.dir / f"export-{n}"
        out.mkdir(parents=True)
        writers = {
            "ase": lambda: dexport.ase(rep, title),
            "gpl": lambda: dexport.gpl(rep, title).encode("utf-8"),
            "css": lambda: dexport.css(rep, url).encode("utf-8"),
            "json": lambda: dexport.json_doc(rep, url, title).encode("utf-8"),
            "txt": lambda: dexport.text(rep, url, title).encode("utf-8"),
        }
        files, total = [], 0
        for f in formats:
            name = dexport.FILE_NAMES[f]
            if f == "png":
                src = scan.palette_png
            else:
                src = out / name
                src.write_bytes(writers[f]())
            total += src.stat().st_size
            files.append({"src": str(src), "name": name})
        try:
            enough, _free = paths.check_free_space(dest, total)
        except OSError:
            raise ApiError(400, "path", f"The folder {dest} isn't available.") from None
        if not enough:
            raise ApiError(507, "space", f"Not enough free space in {dest}.")
        if mode == "folder":
            _remember_folder(ctx, str(dest))
        req = {"tool": "design", "dest": str(dest), "files": files, "page_url": url, "site": scan.site,
               "scan_id": scan.id, "formats": formats, "count": len(files), "modes": list(scan.modes),
               "dest_mode": mode, "lane": "image", "warnings": [],
               "label": ", ".join(f.upper() for f in formats)}
        job = ctx.jobs.submit(req, title=f"Design of {scan.site}", platform="web")
        ctx.ripper.pin(scan, job.id)
        return {"job": job.public(), "dest": str(dest)}

    return _ok(await run_in_threadpool(work))


async def api_design_open_font(request: Request) -> Response:
    """Open a family's official font page. The link is the server's own (fixed templates, design/fonts.py),
    looked up by the family's id in the report; never a link sent by the window or taken from the page."""
    ctx = _ctx(request)
    body = await _json(request)
    scan = _design_or_404(ctx, body.get("scan_id"))
    fams = (((scan.design or {}).get("fonts") or {}).get("families")) or []
    fam = next((f for f in fams if isinstance(f, dict) and f.get("id") == body.get("font_id")), None)
    link = fam.get("link") if fam else None
    if not dfonts.link_allowed(link):
        raise ApiError(404, "gone", "This font has no official page MAGPIE knows of.")
    try:
        await run_in_threadpool(desktop.open_url, link)
    except (OSError, ValueError) as e:
        raise ApiError(500, "os", "Windows couldn't open the browser.", str(e)) from e
    return _ok({"ok": True})


async def api_design_copy(request: Request) -> Response:
    """Copy all as text: the whole report as plain text on the clipboard."""
    ctx = _ctx(request)
    body = await _json(request)
    scan = _design_or_404(ctx, body.get("scan_id"))
    if not scan.design:
        raise ApiError(409, "input", "The scan hasn't found anything to copy yet.")
    what = _choice(("text", "css"))(body.get("what") or "text")
    url = scan.final_url or scan.url
    text = (dexport.text(scan.design, url, _design_title(scan)) if what == "text"
            else dexport.css(scan.design, url))
    try:
        await run_in_threadpool(desktop.copy_text, text)
    except OSError as e:
        raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
    return _ok({"ok": True})


async def api_error(request: Request, exc: Exception) -> Response:
    if isinstance(exc, ApiError):
        return _ok({"error": {"code": exc.code, "message": exc.message, "detail": exc.detail,
                              "suggest_update": exc.suggest_update}}, exc.status)
    log.exception("API error")
    return _ok({"error": {"code": "unknown", "message": "Something went wrong inside MAGPIE. Try again; if it "
                          "keeps happening, Engine › Copy debug log shows what happened.",
                          "detail": type(exc).__name__, "suggest_update": False}}, 500)


# ---------------------------------------------------------------------------
# Touch Up: the quick image editor. Pixels are edited in the window; the server
# decodes what the window can't show and saves the finished PNG the window uploads.


async def api_touchup_decode(request: Request) -> Response:
    """A registered picture the window can't show (HEIC, TIFF, ...) as a PNG (first frame), via FFmpeg."""
    ctx = _ctx(request)
    f = _local_or_404(request)
    if not f:
        raise ApiError(404, "gone", "That file isn't open any more. Add it again.")
    if not ctx.tools.ffmpeg:
        raise ApiError(409, "tools", "ffmpeg wasn't found. Check the Engine page.")

    def work() -> bytes:
        folder = config.TMP_DIR / f"job-touchup-decode-{secrets.token_hex(6)}"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            out = folder / "decoded.png"
            r = toolmod.run([ctx.tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                             *touchup.decode_args(f.path, out)], timeout=120)
            if r.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
                raise ApiError(400, "input", "MAGPIE couldn't read this picture.", (r.stderr or "")[-500:])
            data = out.read_bytes()
            if len(data) > touchup.MAX_SAVE_BYTES:
                raise ApiError(413, "input", "That picture is too big to edit.")
            return data
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    data = await run_in_threadpool(work)
    return Response(data, media_type="image/png", headers={"cache-control": "no-store"})


async def api_touchup_copy(request: Request) -> Response:
    """Touch Up's Copy image: raw RGBA pixels (w*h*4 bytes) -> the Windows clipboard as PNG + DIBV5.
    The page's own clipboard API can be refused (no permission), this always works in the app."""
    if (request.headers.get("content-type") or "").split(";")[0].strip() != "application/octet-stream":
        raise ApiError(415, "input", "Send the picture's pixels.")
    try:
        w, h = int(request.query_params.get("w", "")), int(request.query_params.get("h", ""))
    except ValueError:
        raise ApiError(400, "input", "Which size?") from None
    if not (1 <= w <= 16384 and 1 <= h <= 16384) or w * h * 4 > touchup.MAX_SAVE_BYTES:
        raise ApiError(400, "input", "That picture is too big to copy.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > w * h * 4:
            raise ApiError(400, "input", "The pixels don't match the size.")
    if len(body) != w * h * 4:
        raise ApiError(400, "input", "The pixels don't match the size.")
    try:
        await run_in_threadpool(desktop.copy_image, bytes(body), w, h)
    except OSError as e:
        raise ApiError(500, "os", "The clipboard is busy. Try again.", str(e)) from e
    return _ok({"ok": True})


async def api_touchup_save(request: Request) -> Response:
    """
    The finished picture: a PNG body (magic + IHDR checked, <= 200 MB), options in the query:
    format png|webp|jpg, quality, lossless, background (JPG fill), dest_mode next|folder, dest,
    file_id (the opened file, if any). One job (tool "touchup"); never overwrites.
    """
    ctx = _ctx(request)
    q = request.query_params
    if (request.headers.get("content-type") or "") != "image/png":
        raise ApiError(415, "input", "Expected a PNG.")
    try:
        opts = touchup.clean_options(dict(q))
    except touchup.SaveError as e:
        raise ApiError(400, "input", str(e)) from None
    f = None
    if q.get("file_id"):
        f = ctx.local.get(q.get("file_id"))
        if not f:
            raise ApiError(404, "gone", "The original isn't open any more. Open it again.")
    mode = _choice(("next", "folder"))(q.get("dest_mode") or "next")
    if mode == "folder":
        dest = _abs_folder(q.get("dest"), "folder to save to")
    elif f:
        dest = _next_to(ctx, f)                         # decided here, never by the page
    else:
        dest = str(touchup.pasted_folder(ctx.settings))  # a pasted picture has no "next to"
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > touchup.MAX_SAVE_BYTES:
            raise ApiError(413, "input", "That picture is too big to save.")

    def work() -> dict[str, Any]:
        try:
            upload, w, h = touchup.store_upload(bytes(body))
        except touchup.SaveError as e:
            raise ApiError(400, "input", str(e)) from None
        try:
            plan = touchup.plan_save(upload, w, h, opts)
            Path(dest).mkdir(parents=True, exist_ok=True) if mode != "folder" else None
            enough, _free = paths.check_free_space(dest, plan["estimate"])
        except touchup.SaveError as e:
            shutil.rmtree(upload.parent, ignore_errors=True)
            raise ApiError(400, "input", str(e)) from None
        except OSError:
            shutil.rmtree(upload.parent, ignore_errors=True)
            raise ApiError(400, "path", f"The folder {dest} isn't available.") from None
        if not enough:
            shutil.rmtree(upload.parent, ignore_errors=True)
            raise ApiError(507, "space", f"Not enough free space in {dest}.")
        if mode == "folder":
            _remember_folder(ctx, dest)
        given = (q.get("name") or "")[:120] if not f else ""     # a ripped picture's own name (sanitised below)
        name = touchup.output_name(f.name if f else (given or None), opts["format"])
        req = {"tool": "touchup", "src": str(upload), "src_temp": True,
               "original": str(f.path) if f else "", "dest": dest, "name": name,
               "input_args": plan["input_args"], "args": plan["args"], "ext": plan["ext"], "mode": plan["mode"],
               "label": touchup.LABELS[opts["format"]], "warnings": plan.get("warnings") or [],
               "lane": "image", "file_id": f.id if f else None, "target": opts["format"],
               "options": opts, "dest_mode": mode, "width": w, "height": h}
        thumb = f"/local-thumb/{f.id}" if f and ctx.local.public(f)["thumb"] else None
        job = ctx.jobs.submit(req, title=name, platform="local", thumbnail=thumb)
        return {"job": job.public(), "dest": dest, "name": name}

    return _ok(await run_in_threadpool(work))


# ---------------------------------------------------------------------------


def create_app(guard: Guard, dist: Path = DIST, worker_command: list[str] | None = None) -> Any:
    ctx = Context(guard, dist, worker_command)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        ctx.broker.bind(asyncio.get_running_loop())
        await run_in_threadpool(clean_stale_temp)
        await run_in_threadpool(webdrop.clean)              # pictures dragged in from the web last time
        await run_in_threadpool(ctx.local.close)            # thumbnails/rasters left by a crash
        await run_in_threadpool(ctx.proxies.close)          # preview proxies left by a crash
        await run_in_threadpool(ctx.ripper.close)           # an Image Ripper cache left by a crash
        ctx.clipboard.start()
        ctx.start_nvenc_check()                    # about 2 s, in the background: the window doesn't wait
        ctx.updater.check_if_due()                 # at most once a day; only shows a banner
        ctx.app_update.check_if_due()              # the same for MAGPIE itself (GitHub)
        yield
        ctx.clipboard.stop()
        ctx.batches.shutdown()
        await run_in_threadpool(ctx.jobs.shutdown)
        ctx.previews.close()
        ctx.proxies.close()
        ctx.ripper.close()
        ctx.local.close()
        ctx.history.close()

    routes = [
        Route("/", index),
        Route("/preview/{rid}", preview_route),
        Route("/api/state", api_state),
        Route("/api/settings", api_settings, methods=["POST"]),
        Route("/api/info", api_info, methods=["POST"]),
        Route("/api/filename", api_filename, methods=["POST"]),
        Route("/api/free-space", api_free_space, methods=["POST"]),
        Route("/api/pick-folder", api_pick_folder, methods=["POST"]),
        Route("/api/pick-cookie-file", api_pick_cookie_file, methods=["POST"]),
        Route("/api/jobs", api_jobs, methods=["GET", "POST"]),
        Route("/api/fit-estimate", api_fit_estimate, methods=["POST"]),
        Route("/api/jobs/{jid}/{action}", api_job_action, methods=["POST"]),
        Route("/api/events", api_events),
        Route("/api/playlist", api_playlist, methods=["POST"]),
        Route("/api/resolve", api_resolve, methods=["POST"]),
        Route("/api/batches", api_batches, methods=["GET", "POST"]),
        Route("/api/batches/{bid}/items/{iid}/{action}", api_batch_item_action, methods=["POST"]),
        Route("/api/batches/{bid}/{action}", api_batch_action, methods=["POST"]),
        Route("/api/history", api_history),
        Route("/api/history/clear", api_history_clear, methods=["POST"]),
        Route("/api/history/downloads/{eid}/{action}", api_history_download, methods=["POST"]),
        Route("/api/history/batches/{bid}", api_history_batch),
        Route("/api/history/batches/{bid}/{action}", api_history_batch_action, methods=["POST"]),
        Route("/api/archive", api_archive),
        Route("/api/archive/clear", api_archive_clear, methods=["POST"]),
        Route("/api/about", api_about),
        Route("/api/about/open", api_about_open, methods=["POST"]),
        Route("/api/update", api_update),
        Route("/api/update/{action}", api_update, methods=["POST"]),
        Route("/api/diagnostics", api_diagnostics),
        Route("/api/diagnostics/log", api_diagnostics_log, methods=["POST"]),
        Route("/api/local/pick", api_local_pick, methods=["POST"]),
        Route("/api/local/probe", api_local_probe, methods=["POST"]),
        Route("/api/local/web", api_local_web, methods=["POST"]),
        Route("/api/local/forget", api_local_forget, methods=["POST"]),
        Route("/api/local/{fid}/raster", api_local_raster, methods=["POST"]),
        Route("/local/{fid}", local_file_route),
        Route("/local-thumb/{fid}", local_thumb_route),
        Route("/api/convert/plan", api_convert_plan, methods=["POST"]),
        Route("/api/convert", api_convert, methods=["POST"]),
        Route("/api/trim/preview", api_trim_preview, methods=["POST"]),
        Route("/local-preview/{fid}", local_preview_route),
        Route("/api/trim/plan", api_trim_plan, methods=["POST"]),
        Route("/api/trim", api_trim, methods=["POST"]),
        Route("/api/clipboard/file", api_clipboard_file, methods=["POST"]),
        Route("/api/ripper/scan", api_ripper_scan, methods=["POST"]),
        Route("/api/ripper/download", api_ripper_download, methods=["POST"]),
        Route("/api/ripper/copy", api_ripper_copy, methods=["POST"]),
        Route("/api/ripper/raster/{iid}", api_ripper_raster, methods=["POST"]),
        Route("/api/ripper/{sid}", api_ripper_get, methods=["GET", "DELETE"]),
        Route("/api/ripper/{sid}/stop", api_ripper_stop, methods=["POST"]),
        Route("/api/ripper/{sid}/collect", api_ripper_collect, methods=["POST"]),
        Route("/ripper/{iid}", ripper_image_route),
        Route("/api/touchup/decode/{fid}", api_touchup_decode, methods=["POST"]),
        Route("/api/touchup/save", api_touchup_save, methods=["POST"]),
        Route("/api/touchup/copy", api_touchup_copy, methods=["POST"]),
        Route("/api/design/scan", api_design_scan, methods=["POST"]),
        Route("/api/design/export", api_design_export, methods=["POST"]),
        Route("/api/design/open-font", api_design_open_font, methods=["POST"]),
        Route("/api/design/copy", api_design_copy, methods=["POST"]),
        Route("/api/design/font/{fid}", api_design_font),
        Route("/api/design/{sid}", api_design_get, methods=["GET", "DELETE"]),
        Route("/api/design/{sid}/stop", api_design_stop, methods=["POST"]),
        Route("/api/design/{sid}/collect", api_design_collect, methods=["POST"]),
        Route("/api/design/{sid}/png", api_design_png, methods=["POST"]),
        Route("/design/img/{iid}", design_image_route),
    ]
    if (dist / "assets").is_dir():
        routes.append(Mount("/assets", StaticFiles(directory=dist / "assets")))
    app = Starlette(routes=routes, lifespan=lifespan,
                    exception_handlers={ApiError: api_error, Exception: api_error})
    app.state.ctx = ctx
    return GuardMiddleware(app, guard), ctx
