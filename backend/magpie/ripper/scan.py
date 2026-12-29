"""
One Image Ripper scan, run in the background.

Quick scan:  page (SSRF-safe fetch) -> parse.parse_html -> linked stylesheets (+ one
             level of @import) and the web manifest -> candidates -> images fetched
             6 at a time (at most 4 per site) into the scan cache.
Deep scan:   deep.py's hidden window collects what the running page shows; the new
             finds join the same scan and the same fetch pipeline.

Every image goes through fetch.fetch (Referer = the page, no cookies, limits), is
identified by its magic bytes (sniff.py; anything else is dropped) and lands in
data/tmp/ripper/<scan id>/<image id>.<ext>. The window only ever sees images
through /ripper/<image id> (opaque, random), never a URL: no open proxy. Exact
duplicates (same bytes) are folded into the first copy.

Limits (Settings): MB per image, images per scan, MB per scan. Stop cancels
fetching (and kills a running deep scan). The cache goes when the scan is
cleared, a newer scan pushes it out, or MAGPIE closes; a scan whose images are
still being saved by a job waits for that job.

Progress goes out over SSE: {"type": "ripper", "scan": {...summary...}, "images": [changed images]}.
"""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

from .. import config
from ..engine.paths import sanitize_component
from . import fetch, parse, sniff
from .fullsize import full_size

log = logging.getLogger("magpie.ripper")

DEFAULTS = {"max_image_mb": 25, "max_images": 500, "max_total_mb": 1000, "full_size": True}
PAGE_MAX = 10 * 1024 * 1024
CSS_MAX = 2 * 1024 * 1024
MANIFEST_MAX = 1024 * 1024
MAX_STYLESHEETS = 40
PARALLEL = 6
PER_HOST = 4
KEEP_SCANS = 3
KEEP_BROWSING = " Keep browsing and collect again, or close the window."
DEEP_EXTRA_SECONDS = 45          # on top of the deep scan's own scrolling budget
_ID = re.compile(r"^[A-Za-z0-9_-]{8,40}$")


def new_id() -> str:
    return secrets.token_urlsafe(12)


@dataclass
class Image:
    id: str
    url: str                       # what was found on the page ("" for inline SVG / data:)
    source: str
    order: int
    sources: list[str] = field(default_factory=list)
    note: str = ""
    alt: str = ""
    other_sizes: list[dict[str, str]] = field(default_factory=list)
    optional: bool = False
    data: bytes | None = None      # inline content (dropped once cached)
    deep: bool = False             # found by the deep scan
    status: str = "pending"        # pending | loading | done | failed | duplicate | skipped
    error: str = ""
    fetched_url: str = ""          # the URL the bytes came from (the full-size one when found)
    full_size: bool = False
    kind: str | None = None        # sniff.TYPES id
    width: int | None = None
    height: int | None = None
    size: int = 0
    animated: bool = False
    path: Path | None = None
    sha: str = ""
    dup_of: str | None = None
    rasters: dict[int, Path] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        label, ext, _ = sniff.TYPES.get(self.kind or "", ("", "", ""))
        return {"id": self.id, "url": self.fetched_url or self.url, "page_url": self.url, "source": self.source,
                "sources": self.sources or [self.source], "order": self.order, "note": self.note, "alt": self.alt,
                "other_sizes": self.other_sizes, "optional": self.optional, "deep": self.deep,
                "status": self.status, "error": self.error, "full_size": self.full_size,
                "type": label, "ext": ext, "width": self.width, "height": self.height, "size": self.size,
                "animated": self.animated, "dup_of": self.dup_of,
                "src": f"/ripper/{self.id}" if self.status == "done" else None,
                "name": suggested_stem(self)}


@dataclass
class Scan:
    id: str
    url: str
    site: str
    kind: str = "images"           # images (Image Ripper) | design (Design Ripper)
    created: float = field(default_factory=time.time)
    final_url: str = ""
    title: str = ""
    status: str = "running"        # running | done | stopped | error
    phase: str = "page"            # page | css | images | deep | browse | collect | done
    modes: list[str] = field(default_factory=list)
    error: str = ""
    wall: dict[str, str] | None = None
    note: str = ""
    images: list[Image] = field(default_factory=list)
    total_bytes: int = 0
    limit_hit: str = ""
    finished: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    deep_proc: subprocess.Popen | None = None
    running: int = 0               # background tasks still working on this scan
    pins: set[str] = field(default_factory=set)      # download jobs reading the cache
    deleted: bool = False
    dir: Path | None = None
    _dirty: set[str] = field(default_factory=set)
    _last_flush: float = 0.0
    _keys: dict[Any, Image] = field(default_factory=dict)
    _shas: dict[str, Image] = field(default_factory=dict)
    # Design Ripper scans only (design/scan.py): the inputs, the report, cached font files, the window's PNG
    design_in: Any = None
    design: dict[str, Any] | None = None
    fonts: dict[str, tuple[Path, str]] = field(default_factory=dict)     # font id -> (cached file, format)
    palette_png: Path | None = None
    headers: dict[str, str] = field(default_factory=dict)              # the page's response headers
    _report_dirty: bool = False

    def counts(self) -> dict[str, int]:
        c = {"found": 0, "loaded": 0, "failed": 0, "pending": 0, "duplicates": 0, "skipped": 0}
        for im in self.images:
            if im.status == "duplicate":
                c["duplicates"] += 1
                continue
            if im.optional and im.status == "failed":
                continue
            c["found"] += 1
            if im.status == "done":
                c["loaded"] += 1
            elif im.status == "failed":
                c["failed"] += 1
            elif im.status == "skipped":
                c["skipped"] += 1
            else:
                c["pending"] += 1
        return c

    def summary(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "url": self.url, "final_url": self.final_url or self.url,
                "site": self.site, "title": self.title, "status": self.status, "phase": self.phase, "modes": self.modes,
                "error": self.error, "wall": self.wall, "note": self.note, "counts": self.counts(),
                "total_bytes": self.total_bytes, "limit": self.limit_hit, "created": self.created,
                "finished": self.finished}

    def public(self) -> dict[str, Any]:
        d = {**self.summary(), "images": [im.public() for im in self.images]}
        if self.kind == "design":
            d["design"] = self.design
        return d


def site_name(url: str) -> str:
    """'https://www.Example.org/x' -> 'example.org' (the folder name for saved images)."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    return sanitize_component(host or "site", fallback="site")


_GENERIC = {"image", "img", "images", "photo", "picture", "pic", "index", "download", "file", "media", "get",
            "thumbnail", "thumb", "render", "resize", "proxy", "view", "show", "fetch", "asset", "assets", "blob",
            "content", "default", "original", "full", "large", "small", "medium"}


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?:[_-][0-9a-z]{1,20})?")


def suggested_stem(im: Image) -> str:
    """A file name stem from the URL's last path part, or '' when there is no usable one (e.g. image?id=3)."""
    url = im.fetched_url or im.url
    if not url:
        return ""
    try:
        p = urlsplit(url)
    except ValueError:
        return ""
    last = unquote(p.path.rstrip("/").rsplit("/", 1)[-1])
    stem, dot, ext = last.rpartition(".")
    if not dot:
        stem, ext = last, ""
    if dot and len(ext) > 5:                    # "name.v2" is not an extension
        stem, ext = last, ""
    stem = stem.strip()
    if not stem or (not ext and p.query) or stem.lower() in _GENERIC or len(stem) < 2:
        return ""
    if re.fullmatch(r"[0-9a-f]{32,}", stem.lower()) or _UUID.fullmatch(stem.lower()):
        return ""
    stem = re.sub(r"=s0$", "", stem)
    return sanitize_component(stem, fallback="")[:120]


def file_names(images: list[Image], site: str, ext_for: Callable[[Image], str]) -> list[str]:
    """Final file names for a download (sanitized, unique within the batch)."""
    used: set[str] = set()
    out = []
    n = 0
    for im in images:
        ext = ext_for(im)
        stem = suggested_stem(im)
        if not stem:
            n += 1
            stem = f"{site}-{'svg-' if im.kind == 'svg' and not im.url else ''}{n}"
        name = sanitize_component(f"{stem}.{ext}", fallback=f"{site}.{ext}")
        base_stem = name[: -(len(ext) + 1)]
        k = 2
        while name.lower() in used:
            name = f"{base_stem} ({k}).{ext}"
            k += 1
        used.add(name.lower())
        out.append(name)
    return out


class ScanManager:
    def __init__(self, publish: Callable[[dict[str, Any]], None], settings: dict[str, Any],
                 cache_dir: Path | None = None, deep_command: list[str] | None = None):
        self.publish = publish
        self.settings = settings
        self._cache_dir = cache_dir
        self.deep_command = deep_command
        self.scans: dict[str, Scan] = {}
        self.images: dict[str, tuple[Scan, Image]] = {}
        self._lock = threading.RLock()
        self._hosts: dict[str, threading.Semaphore] = {}
        self._orphans: list[Scan] = []                     # pushed-out scans a download still reads
        self.ffmpeg: Callable[[], str | None] = lambda: None   # set by app.py (Design Ripper image colours)
        self.fonts: dict[str, tuple[Scan, str]] = {}       # font id -> (scan, font id) for the preview route

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir or (config.TMP_DIR / "ripper")

    # --- settings / limits ----------------------------------------------------------

    def limits(self) -> dict[str, Any]:
        r = {**DEFAULTS, **(self.settings.get("ripper") or {})}
        return {"image_bytes": int(r["max_image_mb"] * 1024 * 1024), "images": int(r["max_images"]),
                "total_bytes": int(r["max_total_mb"] * 1024 * 1024), "full_size": bool(r["full_size"])}

    # --- public API ---------------------------------------------------------------------

    def start(self, url: str, mode: str = "quick", kind: str = "images") -> Scan:
        """A new scan of url (raises fetch.BlockedURL before anything is fetched)."""
        fetch.check_url(url)
        scan = Scan(id=new_id(), url=url, site=site_name(url), kind="design" if kind == "design" else "images")
        scan.dir = self.cache_dir / scan.id
        with self._lock:
            self.scans[scan.id] = scan
            self._forget_old(scan.kind)
        if scan.kind == "design":
            from ..design import scan as dscan
            fn = {"quick": dscan.quick, "deep": dscan.quick_then_deep, "browse": self._browse}[mode]
            self._run(scan, (lambda s: fn(self, s)) if mode != "browse" else fn)
        else:
            self._run(scan, {"quick": self._quick, "deep": self._deep_only, "browse": self._browse}[mode])
        return scan

    def browse(self, scan_id: str) -> Scan | None:
        """Open the visible "Browse it yourself" window for an existing scan."""
        scan = self.get(scan_id)
        if not scan or scan.deleted:
            return None
        with self._lock:
            if scan.running:
                raise RuntimeError("busy")
            scan.cancel = threading.Event()
            scan.status, scan.error, scan.wall, scan.limit_hit = "running", "", None, ""
        self._run(scan, self._browse)
        return scan

    def collect(self, scan_id: str) -> bool:
        """Browse mode: collect what the window shows now (the answer arrives as scan events)."""
        scan = self.get(scan_id)
        proc = scan.deep_proc if scan else None
        if not scan or scan.phase not in ("browse", "collect") or proc is None or proc.poll() is not None:
            return False
        try:
            assert proc.stdin
            proc.stdin.write("collect\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            return False
        return True

    def deep(self, scan_id: str) -> Scan | None:
        """Run a deep scan on top of an existing scan (new finds are added)."""
        scan = self.get(scan_id)
        if not scan or scan.deleted:
            return None
        with self._lock:
            if scan.running:
                raise RuntimeError("busy")
            scan.cancel = threading.Event()
            scan.status, scan.error, scan.wall, scan.limit_hit = "running", "", None, ""
        if scan.kind == "design":
            from ..design import scan as dscan
            self._run(scan, lambda s: dscan.deep(self, s))
        else:
            self._run(scan, self._deep)
        return scan

    def stop(self, scan_id: str) -> bool:
        scan = self.get(scan_id)
        if not scan or scan.status != "running":
            return False
        if scan.phase in ("browse", "collect") and self._close_browser(scan):
            return True                                  # "Close window": what was collected stays
        scan.cancel.set()
        self._kill_deep(scan)
        return True

    def _close_browser(self, scan: Scan) -> bool:
        proc = scan.deep_proc
        if proc is None or proc.poll() is not None:
            return False
        try:
            assert proc.stdin
            proc.stdin.write("close\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            self._kill_deep(scan)
        return True

    def get(self, scan_id: Any, kind: str | None = None) -> Scan | None:
        """A scan by id (of that kind only, when kind is given: image routes never see design scans)."""
        scan = self.scans.get(scan_id) if isinstance(scan_id, str) else None
        if scan is not None and kind is not None and scan.kind != kind:
            return None
        return scan

    def image(self, image_id: Any) -> tuple[Scan, Image] | None:
        if not isinstance(image_id, str) or not _ID.match(image_id):
            return None
        return self.images.get(image_id)

    def delete(self, scan_id: str) -> bool:
        """Forget a scan and delete its cache (later, if a download job still reads it)."""
        with self._lock:
            scan = self.scans.pop(scan_id, None)
            if not scan:
                return False
            scan.deleted = True
            for im in scan.images:
                self.images.pop(im.id, None)
            self._drop_fonts(scan)
        scan.cancel.set()
        self._kill_deep(scan)
        self._publish(scan, force=True, removed=True)
        with self._lock:
            if scan.pins:
                self._orphans.append(scan)
                return True
        self._remove_dir(scan)
        return True

    def pin(self, scan: Scan, job_id: str) -> None:
        with self._lock:
            scan.pins.add(job_id)

    def job_finished(self, job: Any) -> None:
        """JobManager listener: a download that read a deleted scan's cache is done -> delete it now."""
        if job.status in ("queued", "running"):
            return
        sid = (job.request or {}).get("scan_id")
        if not sid:
            return
        with self._lock:
            targets = [s for s in list(self.scans.values()) + list(self._orphans) if job.id in s.pins]
        for s in targets:
            s.pins.discard(job.id)
            if s.deleted and not s.pins:
                self._remove_dir(s)

    def save_raster(self, image_id: str, width: int, data: bytes) -> Path:
        """A PNG the window drew from an SVG at `width` px (for Save as PNG/JPG)."""
        from ..local import png_size
        found = self.image(image_id)
        if not found:
            raise ValueError("That image isn't in the scan any more.")
        scan, im = found
        if im.kind != "svg" or not im.path:
            raise ValueError("Only SVG images are drawn by the window.")
        w, _h = png_size(data)
        if w != width:
            raise ValueError("The drawing has the wrong size.")
        out = im.path.with_name(f"{im.id}-{width}.png")
        out.write_bytes(data)
        im.rasters[width] = out
        return out

    def close(self) -> None:
        """MAGPIE is closing: stop everything and delete the whole cache."""
        for s in list(self.scans.values()):
            s.cancel.set()
            self._kill_deep(s)
        self.scans.clear()
        self.images.clear()
        shutil.rmtree(self.cache_dir, ignore_errors=True)

    # --- internals ----------------------------------------------------------------------

    def _drop_fonts(self, scan: Scan) -> None:
        for fid in list(scan.fonts):
            self.fonts.pop(fid, None)

    def _forget_old(self, kind: str = "images") -> None:
        """Keep the newest KEEP_SCANS scans of this kind (older ones are deleted when nothing reads them).
        Image and design scans are counted apart, so using one tab never throws the other's results away."""
        old = sorted((s for s in self.scans.values() if s.kind == kind), key=lambda s: s.created)[:-KEEP_SCANS]
        for s in old:
            if s.status != "running":
                self.scans.pop(s.id, None)
                s.deleted = True
                self._drop_fonts(s)
                for im in s.images:
                    self.images.pop(im.id, None)
                if s.pins:
                    self._orphans.append(s)
                else:
                    self._remove_dir(s)

    def _remove_dir(self, scan: Scan) -> None:
        if scan in self._orphans:
            self._orphans.remove(scan)
        if scan.dir:
            shutil.rmtree(scan.dir, ignore_errors=True)

    def _run(self, scan: Scan, fn: Callable[[Scan], None]) -> None:
        with self._lock:
            scan.running += 1

        def body() -> None:
            try:
                fn(scan)
                if scan.cancel.is_set() and scan.status == "running":
                    scan.status, scan.note = "stopped", "Stopped."
                elif scan.status == "running":
                    scan.status = "done"
            except fetch.BlockedURL as e:
                scan.status, scan.error = "error", e.message
            except fetch.Cancelled:
                scan.status, scan.note = "stopped", "Stopped."
            except Exception as e:                          # a bug must not leave the scan "running"
                log.exception("scan failed")
                scan.status, scan.error = "error", f"Something went wrong inside MAGPIE ({type(e).__name__})."
            finally:
                for im in scan.images:
                    if im.status in ("pending", "loading"):
                        im.status, im.error = "skipped", "Stopped before it was fetched."
                        scan._dirty.add(im.id)
                with self._lock:
                    scan.running -= 1
                scan.phase = "done"
                scan.finished = time.time()
                self._publish(scan, force=True)

        threading.Thread(target=body, daemon=True, name=f"ripper-{scan.id}").start()

    def _publish(self, scan: Scan, force: bool = False, removed: bool = False) -> None:
        now = time.monotonic()
        with self._lock:
            if not force and now - scan._last_flush < 0.3:
                return
            scan._last_flush = now
            changed = [im.public() for im in scan.images if im.id in scan._dirty]
            scan._dirty.clear()
        ev: dict[str, Any] = {"type": "ripper", "scan": scan.summary(), "images": changed}
        if scan.kind == "design":
            ev["type"] = "design"
            with self._lock:
                if scan._report_dirty:
                    ev["report"] = scan.design
                    scan._report_dirty = False
        if removed:
            ev = {"type": "design_removed" if scan.kind == "design" else "ripper_removed", "id": scan.id}
        try:
            self.publish(ev)
        except Exception:
            log.exception("couldn't publish scan progress")

    def _add(self, scan: Scan, finds: list[parse.Found], deep: bool = False) -> list[Image]:
        """New Images for finds not seen yet in this scan (respecting the image limit)."""
        lim = self.limits()["images"]
        new: list[Image] = []
        with self._lock:
            base = max((im.order for im in scan.images), default=0)
            for f in finds:
                k = f.key() or ("data", hashlib.sha256(f.data or b"").hexdigest())
                prev = scan._keys.get(k)
                if prev:
                    for s in f.sources or [f.source]:
                        if s not in prev.sources:
                            prev.sources.append(s)
                            scan._dirty.add(prev.id)
                    continue
                im = Image(id=new_id(), url=f.url, source=f.source, order=base + f.order if deep else f.order,
                           sources=list(f.sources or [f.source]), note=f.note, alt=f.alt,
                           other_sizes=list(f.other_sizes), optional=f.optional, data=f.data, deep=deep)
                scan._keys[k] = im
                counted = sum(1 for x in scan.images if x.status != "duplicate" and not x.optional)
                if counted >= lim and not im.optional:
                    im.status, im.error = "skipped", f"Over the limit of {lim} images per scan (Settings)."
                    scan.limit_hit = scan.limit_hit or f"Stopped at {lim} images (the limit in Settings)."
                scan.images.append(im)
                self.images[im.id] = (scan, im)
                scan._dirty.add(im.id)
                if im.status == "pending":
                    new.append(im)
        self._publish(scan, force=True)
        return new

    # --- quick scan ---------------------------------------------------------------------

    def _quick(self, scan: Scan) -> None:
        scan.modes.append("quick")
        got = self._page(scan)
        if got is None:
            return
        resp, text, page = got
        finds = list(page.found)
        scan.phase = "css"
        self._publish(scan, force=True)
        order = len(finds) + 1000
        for sheet, css in self._stylesheets(scan, page.stylesheets, resp.url):
            fs, _ = parse.css_finds(css, sheet, order)
            order += len(fs) + 1
            finds.extend(fs)
        if page.manifest:
            m = self._text(page.manifest, resp.url, "application/manifest+json,application/json,*/*;q=0.5",
                           MANIFEST_MAX, scan)
            for u in parse.manifest_icons(m or "", page.manifest):
                order += 1
                finds.append(parse.Found(u, "icon", order, note="manifest"))
        if not page.icon_declared:
            try:
                p = urlsplit(resp.url)
                order += 1
                finds.append(parse.Found(f"{p.scheme}://{p.netloc}/favicon.ico", "icon", order, note="favicon.ico",
                                         optional=True))
            except ValueError:
                pass
        new = self._add(scan, parse.merge(finds))
        scan.phase = "images"
        self._fetch_all(scan, new)

    def _page(self, scan: Scan) -> tuple[fetch.Response, str, parse.PageParse] | None:
        """
        Fetch and parse the page (shared by image and design scans). None when the scan ended here:
        an error or a wall (scan.error / scan.wall are set), or - for an image scan - a link that is
        an image itself (then it is the scan's one image).
        """
        scan.phase = "page"
        self._publish(scan, force=True)
        try:
            resp = fetch.fetch(scan.url, accept=fetch.ACCEPT_HTML, max_bytes=PAGE_MAX, cancel=scan.cancel,
                               compressed=True)
        except fetch.FetchError as e:
            wall = None
            if e.status in (401, 403, 429, 503) and e.body:
                text = e.body.decode("utf-8", errors="replace")
                p = parse.parse_html(text, scan.url)
                wall = parse.detect_wall(p.title, _visible_text(text),
                                         re.findall(r'<iframe[^>]+src=["\']([^"\']+)', text, re.I),
                                         text.lower().count('type="password"'), len(p.found))
                if e.headers.get("cf-mitigated") == "challenge" and not wall:
                    wall = parse.detect_wall("Just a moment...")
            if wall:
                wall = quick_wall(wall)
                scan.wall, scan.status = wall, "error"
                scan.error = wall["reason"]
            else:
                scan.status, scan.error = "error", f"Couldn't open the page: {e.message}"
            return None
        scan.final_url = resp.url
        scan.headers = dict(resp.headers)
        kind = sniff.sniff(resp.body[:4096])
        if kind and kind != "svg" or (kind == "svg" and "html" not in resp.content_type):
            if scan.kind == "design":
                scan.status, scan.error = "error", "That link is a picture, not a web page. Paste the page's link."
                return None
            # The link is an image itself.
            scan.title = scan.final_url.rsplit("/", 1)[-1][:200]
            imgs = self._add(scan, [parse.Found(resp.url, "link", 1, note="the link itself")])
            if imgs:
                self._store(scan, imgs[0], resp.body, resp.url, False)
                self._publish(scan, force=True)
            return None
        if resp.content_type and not (resp.content_type.startswith("text/") or "html" in resp.content_type
                                      or "xml" in resp.content_type):
            scan.status, scan.error = "error", f"That link isn't a web page ({resp.content_type})."
            return None
        text = resp.text()
        page = parse.parse_html(text, resp.url)
        scan.title = page.title
        wall = parse.detect_wall(page.title, _visible_text(text),
                                 re.findall(r'<iframe[^>]+src=["\']([^"\']+)', text, re.I),
                                 len(re.findall(r'type\s*=\s*["\']?password', text, re.I)), len(page.found))
        if wall:
            scan.wall = wall = quick_wall(wall)
            scan.status, scan.error = "error", wall["reason"]
            return None
        return resp, text, page

    def _stylesheets(self, scan: Scan, sheets: list[str], referer: str) -> list[tuple[str, str]]:
        """[(url, css text)] of the linked stylesheets, then one level of their @imports (failures skipped)."""
        out: list[tuple[str, str]] = []
        seen_sheets = set(sheets)
        imported: list[str] = []
        for sheet in list(sheets[:MAX_STYLESHEETS]):
            if scan.cancel.is_set():
                raise fetch.Cancelled()
            css = self._text(sheet, referer, fetch.ACCEPT_CSS, CSS_MAX, scan)
            if css is None:
                continue
            out.append((sheet, css))
            for u in parse.css_urls(css, sheet)[1]:              # one level of @import only
                if u not in seen_sheets and len(imported) < MAX_STYLESHEETS:
                    seen_sheets.add(u)
                    imported.append(u)
        for u in imported:
            if scan.cancel.is_set():
                raise fetch.Cancelled()
            css = self._text(u, referer, fetch.ACCEPT_CSS, CSS_MAX, scan)
            if css is not None:
                out.append((u, css))
        return out

    def _text(self, url: str, referer: str, accept: str, limit: int, scan: Scan) -> str | None:
        try:
            return fetch.fetch(url, referer=referer, accept=accept, max_bytes=limit, cancel=scan.cancel,
                               compressed=True).text()
        except (fetch.FetchError, fetch.BlockedURL):
            return None

    # --- deep scan ----------------------------------------------------------------------

    def _deep_only(self, scan: Scan) -> None:
        self._deep(scan)

    def _deep(self, scan: Scan) -> None:
        if "deep" not in scan.modes:
            scan.modes.append("deep")
        scan.phase = "deep"
        self._publish(scan, force=True)
        fetch.check_url(scan.final_url or scan.url)
        result = self._run_deep(scan, scan.final_url or scan.url)
        if scan.cancel.is_set():
            raise fetch.Cancelled()
        if not result.get("ok"):
            scan.status, scan.error = "error", result.get("error") or "The deep scan failed."
            return
        scan.title = scan.title or str(result.get("title") or "")[:300]
        if not scan.final_url:
            scan.final_url = str(result.get("final_url") or scan.url)
        if result.get("wall"):
            scan.wall = result["wall"]
            scan.status, scan.error = "error", scan.wall.get("reason", "")
            return
        finds = deep_finds(result)
        before = len(scan.images)
        new = self._add(scan, finds, deep=True)
        scan.phase = "images"
        self._fetch_all(scan, new)
        if before:
            scan.note = deep_note(new)

    def _spawn(self) -> subprocess.Popen:
        from ..packaged import child_command
        from ..engine.tools import NO_WINDOW
        cmd = self.deep_command or child_command("magpie.ripper.deep")
        return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=NO_WINDOW, text=True, encoding="utf-8", errors="replace",
                                cwd=str(config.ROOT))

    def _browse(self, scan: Scan) -> None:
        """"Browse it yourself": a visible private window the user drives; Collect adds what it shows."""
        from .deep import BROWSE_MAX_SECONDS
        if "browse" not in scan.modes:
            scan.modes.append("browse")
        url = scan.final_url or scan.url
        fetch.check_url(url)
        scan.phase = "browse"
        scan.note = "Opening the window…"
        self._publish(scan, force=True)
        try:
            proc = self._spawn()
        except OSError as e:
            scan.status, scan.error = "error", f"The browser window couldn't start ({e})."
            return
        scan.deep_proc = proc
        events: queue.Queue[dict[str, Any] | None] = queue.Queue()

        def read() -> None:
            assert proc.stdout
            for line in proc.stdout:
                if line.strip().startswith("{"):
                    try:
                        events.put(json.loads(line))
                    except ValueError:
                        pass
            events.put(None)

        def errs() -> None:
            assert proc.stderr
            for line in proc.stderr:
                if line.strip():
                    log.info("[browse] %s", line.rstrip()[:500])

        threading.Thread(target=read, daemon=True).start()
        threading.Thread(target=errs, daemon=True).start()
        try:
            assert proc.stdin
            proc.stdin.write(json.dumps({"url": url, "mode": "browse", "kind": scan.kind}) + "\n")
            proc.stdin.flush()
        except OSError:
            pass
        deadline = time.monotonic() + BROWSE_MAX_SECONDS
        collects = 0
        try:
            while True:
                if scan.cancel.is_set() or scan.deleted:
                    break
                if time.monotonic() > deadline:
                    scan.note = "The browse window was closed after 30 minutes."
                    self._close_browser(scan)
                    deadline = float("inf")
                try:
                    ev = events.get(timeout=0.3)
                except queue.Empty:
                    continue
                if ev is None or ev.get("event") == "closed":
                    if ev and ev.get("error"):
                        scan.status, scan.error = "error", str(ev["error"])
                    break
                if ev.get("event") == "ready":
                    scan.note = ("The window is open: scroll, log in or open what you need, then press "
                                 + ("Collect design." if scan.kind == "design" else "Collect images."))
                    self._publish(scan, force=True)
                elif ev.get("event") == "collected":
                    collects += 1
                    if scan.kind == "design":
                        from ..design import scan as dscan
                        dscan.collected(self, scan, ev)
                    else:
                        self._collected(scan, ev)
        finally:
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                self._kill_deep(scan)
            scan.deep_proc = None
        if scan.cancel.is_set() and not scan.deleted:
            scan.cancel = threading.Event()                 # Stop = close the window; the images stay
        if scan.status == "running" and not collects:
            scan.note = "The window was closed before anything was collected."
        elif scan.note.endswith(KEEP_BROWSING):
            scan.note = scan.note[: -len(KEEP_BROWSING)] + " The browse window is closed."

    def _collected(self, scan: Scan, ev: dict[str, Any]) -> None:
        if not ev.get("ok"):
            scan.note = str(ev.get("error") or "The page couldn't be read.")
            self._publish(scan, force=True)
            return
        final = str(ev.get("final_url") or "")
        if final[:4].lower() == "http":
            scan.final_url = final                         # the Referer for its images: where the user is now
        scan.title = scan.title or str(ev.get("title") or "")[:300]
        scan.phase = "collect"
        self._publish(scan, force=True)
        new = self._add(scan, deep_finds(ev), deep=True)
        self._fetch_all(scan, new)
        scan.note = deep_note(new, "Collected") + KEEP_BROWSING
        scan.phase = "browse"
        self._publish(scan, force=True)

    def _run_deep(self, scan: Scan, url: str) -> dict[str, Any]:
        try:
            proc = self._spawn()
        except OSError as e:
            return {"ok": False, "error": f"The hidden browser window couldn't start ({e})."}
        scan.deep_proc = proc
        from .deep import LOAD_TIMEOUT, MAX_SECONDS
        out: list[str] = []

        def read() -> None:
            assert proc.stdout
            for line in proc.stdout:
                if line.strip().startswith("{"):
                    out.append(line)

        def errs() -> None:
            assert proc.stderr
            for line in proc.stderr:
                if line.strip():
                    log.info("[deep] %s", line.rstrip()[:500])

        t = threading.Thread(target=read, daemon=True)
        t.start()
        threading.Thread(target=errs, daemon=True).start()
        try:
            assert proc.stdin
            proc.stdin.write(json.dumps({"url": url, "max_seconds": MAX_SECONDS, "kind": scan.kind}) + "\n")
            proc.stdin.flush()
            proc.stdin.close()
        except OSError:
            pass
        deadline = time.monotonic() + LOAD_TIMEOUT + MAX_SECONDS + DEEP_EXTRA_SECONDS
        while proc.poll() is None and time.monotonic() < deadline and not scan.cancel.is_set():
            time.sleep(0.2)
        if proc.poll() is None:
            self._kill_deep(scan)
            if scan.cancel.is_set():
                return {"ok": False, "error": "Stopped."}
            return {"ok": False, "error": "The page took too long in the hidden window (no answer in "
                                          f"{LOAD_TIMEOUT + MAX_SECONDS + DEEP_EXTRA_SECONDS} s)."}
        t.join(5)
        scan.deep_proc = None
        if not out:
            return {"ok": False, "error": "The hidden browser window stopped without an answer. "
                                          "The details are in the log."}
        try:
            return json.loads(out[-1])
        except ValueError:
            return {"ok": False, "error": "The hidden browser window sent something unreadable."}

    def _kill_deep(self, scan: Scan) -> None:
        proc = scan.deep_proc
        if proc is not None and proc.poll() is None:
            from ..jobs import kill_tree
            try:
                kill_tree(proc.pid)
            except (OSError, subprocess.SubprocessError):
                pass

    # --- fetching images ----------------------------------------------------------------

    def _host_slot(self, url: str) -> threading.Semaphore:
        host = (urlsplit(url).hostname or "") if url else ""
        with self._lock:
            sem = self._hosts.get(host)
            if sem is None:
                sem = self._hosts[host] = threading.Semaphore(PER_HOST)
            return sem

    def _fetch_all(self, scan: Scan, images: list[Image]) -> None:
        if not images:
            return
        scan.dir.mkdir(parents=True, exist_ok=True)
        referer = scan.final_url or scan.url
        with ThreadPoolExecutor(max_workers=PARALLEL, thread_name_prefix=f"rip-{scan.id[:6]}") as pool:
            for im in images:
                pool.submit(self._fetch_one, scan, im, referer)
        self._publish(scan, force=True)

    def _fetch_one(self, scan: Scan, im: Image, referer: str) -> None:
        if scan.cancel.is_set() or scan.deleted or im.status != "pending":
            return
        if scan.limit_hit and "MB" in scan.limit_hit:
            im.status, im.error = "skipped", scan.limit_hit
            scan._dirty.add(im.id)
            return
        im.status = "loading"
        scan._dirty.add(im.id)
        try:
            if im.data is not None:
                self._store(scan, im, im.data, "", False)
                im.data = None
                return
            lim = self.limits()
            tries = []
            big = full_size(im.url) if lim["full_size"] else None
            if big and big != im.url:
                tries.append((big, True))
            tries.append((im.url, False))
            last_err = ""
            for url, is_full in tries:
                if scan.cancel.is_set():
                    raise fetch.Cancelled()
                try:
                    with self._host_slot(url):
                        r = fetch.fetch(url, referer=referer, max_bytes=lim["image_bytes"], cancel=scan.cancel)
                except fetch.BlockedURL as e:
                    last_err = e.message
                    continue
                except fetch.FetchError as e:
                    last_err = e.message
                    continue
                kind = sniff.sniff(r.body)
                if not kind:
                    last_err = f"Not a picture ({r.content_type or 'unknown type'})."
                    continue
                self._store(scan, im, r.body, r.url, is_full)
                return
            im.status, im.error = "failed", last_err or "Couldn't load it."
        except fetch.Cancelled:
            im.status, im.error = "skipped", "Stopped before it was fetched."
        except OSError as e:
            im.status, im.error = "failed", f"Couldn't save it in the cache ({e.strerror or e})."
        finally:
            scan._dirty.add(im.id)
            self._publish(scan)

    def _store(self, scan: Scan, im: Image, body: bytes, url: str, is_full: bool) -> None:
        kind = sniff.sniff(body)
        if not kind:
            im.status, im.error = "failed", "Not a picture."
            return
        lim = self.limits()
        sha = hashlib.sha256(body).hexdigest()
        with self._lock:
            first = scan._shas.get(sha)
            if first is not None and first is not im:
                im.status, im.dup_of = "duplicate", first.id
                for s in im.sources:
                    if s not in first.sources:
                        first.sources.append(s)
                scan._dirty.add(first.id)
                return
            if scan.total_bytes + len(body) > lim["total_bytes"]:
                scan.limit_hit = f"Stopped at {lim['total_bytes'] // (1024 * 1024)} MB (the scan limit in Settings)."
                im.status, im.error = "skipped", scan.limit_hit
                return
            scan.total_bytes += len(body)
            scan._shas[sha] = im
        scan.dir.mkdir(parents=True, exist_ok=True)
        path = scan.dir / f"{im.id}.{sniff.TYPES[kind][1]}"
        path.write_bytes(body)
        im.path, im.kind, im.sha, im.size = path, kind, sha, len(body)
        dims = sniff.dimensions(kind, body)
        im.width, im.height = dims if dims else (None, None)
        im.animated = sniff.animated(kind, body)
        im.fetched_url = url
        im.full_size = is_full
        im.status, im.error = "done", ""


def _visible_text(html_text: str) -> str:
    """Roughly the text a page shows (for recognising bot-check pages)."""
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html_text[:400_000])
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:3000]


def quick_wall(wall: dict[str, str]) -> dict[str, str]:
    """A bot check met by the quick scan: it isn't a browser, and a real one (Deep scan) often gets through."""
    if wall.get("kind") != "bot_check":
        return wall
    return {"kind": "bot_check", "reason": "The site answered the quick scan with a bot check. Try Deep scan: it "
            "opens the page like a browser and often gets through on its own. If the site wants you to solve "
            "something, use Browse it yourself. MAGPIE doesn't solve or get around these."}


def deep_note(new: list[Image], verb: str = "Deep scan found") -> str:
    """'Deep scan found 2 more images (and 11 other sizes of images already here).' / 'Collected nothing new.'"""
    added = sum(1 for im in new if im.status == "done")
    sizes = sum(1 for im in new if im.status == "duplicate")
    s = f"{verb} {added} more image{'s' if added != 1 else ''}" if added else f"{verb} nothing new"
    if sizes:
        s += f" (and {sizes} other size{'s' if sizes != 1 else ''} of images already here)"
    return s + "."


def deep_finds(result: dict[str, Any]) -> list[parse.Found]:
    """The deep-scan window's JSON -> Found entries (srcset -> largest, data: decoded, SVGs split)."""
    base = str(result.get("base") or result.get("final_url") or "")
    finds: list[parse.Found] = []
    order = 0
    for it in result.get("items") or []:
        if not isinstance(it, dict):
            continue
        source = it.get("source") if it.get("source") in parse.SOURCES else "page"
        note = str(it.get("note") or "")[:80]
        alt = str(it.get("alt") or "")[:300]
        srcset = str(it.get("srcset") or "")
        url = str(it.get("url") or "")
        if srcset:
            best, rest = parse.pick_largest(parse.parse_srcset(srcset))
            if best:
                u = parse.absolute(base, best[0])
                if u:
                    order += 1
                    f = parse.Found(u, source, order, note="srcset" if not url else note, alt=alt)
                    f.other_sizes = [{"url": x, "descriptor": d} for x, d in
                                     ((parse.absolute(base, r[0]), r[1]) for r in rest) if x]
                    finds.append(f)
        if not url:
            continue
        order += 1
        if url[:5].lower() == "data:":
            data = parse.decode_data_uri(url)
            if data:
                finds.append(parse.Found("", source, order, data=data, note="data: URI", alt=alt))
            continue
        u = parse.absolute(base, url)
        if u:
            # Only seen as a network request (trackers, beacons): hidden if it isn't a picture.
            finds.append(parse.Found(u, source, order, note=note, alt=alt, optional=source == "page"))
    for svg_text in result.get("svgs") or []:
        if isinstance(svg_text, str):
            for svg, note in parse.svg_documents(svg_text):
                order += 1
                finds.append(parse.Found("", "svg", order, data=svg.encode("utf-8"), note=note))
    return parse.merge(finds)
