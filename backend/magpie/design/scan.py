"""
Design Ripper scans. They run inside the Image Ripper's ScanManager
(ripper/scan.py; a Scan with kind = "design"), so they share its fetcher, its limits,
Deep scan and Browse windows, Stop, the scan cache and its cleanup.

Quick    the page (same fetch + wall check as an image scan) -> page.read_page; its linked
         stylesheets (+ one level of @import), <style> blocks and style="" -> css.analyze
         -> a first report straight away. Then the font files named by @font-face (their
         name tables, 40 at most, 5 MB each) and a few brand images (logo, icons, share
         image, hero) for the Brand card and the logo colours. The report is rebuilt after
         each step, so the tab fills in as the scan goes.
Deep     the same, then the hidden window runs DESIGN_JS (ripper/deep.py, kind "design"):
         measured colours, rendered fonts, computed tokens; its logo / hero / font files are
         fetched too. A fresh Deep scan does the Quick part first (CSS text has things a
         running page can't list, e.g. every @media breakpoint of other-origin stylesheets).
Browse   "Collect design" reads the visible window the same way, as often as the user likes.

Font files are cached only to read their names (and, on a click, to preview them in the
window); they are never offered for saving. Only the pasted page and what it references
are ever contacted; no font service is looked up.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from ..ripper import fetch, parse
from . import css as S
from . import fontfile, imagecolors, report, stack
from .page import PageFacts, inline_css, read_page

if TYPE_CHECKING:                                     # pragma: no cover
    from ..ripper.scan import Scan, ScanManager

log = logging.getLogger("magpie.design")

MAX_FONT_FILES = 40
FONT_MAX = fontfile.MAX_FILE
ACCEPT_FONT = "font/woff2,font/woff,font/ttf,font/otf,application/font-woff,*/*;q=0.5"
_FORMAT_RANK = {"woff2": 0, "woff": 1, "truetype": 2, "opentype": 2, "": 3}
_FONT_FORMATS = {"woff2": "font/woff2", "woff": "font/woff", "ttf": "font/ttf", "otf": "font/otf", "ttc": "font/collection"}


def _rebuild(mgr: "ScanManager", scan: "Scan") -> None:
    inp: report.Inputs = scan.design_in
    inp.modes = list(scan.modes)
    try:
        rep = report.build(inp)
    except Exception:                                  # a report bug must not kill the scan
        log.exception("design report failed")
        return
    with mgr._lock:
        scan.design = rep
        scan._report_dirty = True
    mgr._publish(scan, force=True)


# ---------------------------------------------------------------------------
# quick


def quick(mgr: "ScanManager", scan: "Scan") -> None:
    if "quick" not in scan.modes:
        scan.modes.append("quick")
    got = mgr._page(scan)
    if got is None:
        return
    resp, text, pparse = got
    facts = read_page(text, resp.url)
    scan.title = facts.title or scan.title
    scan.phase = "css"
    mgr._publish(scan, force=True)
    sheets = mgr._stylesheets(scan, pparse.stylesheets, resp.url)
    css_facts = S.analyze([(c, u) for u, c in sheets] + [(st, resp.url) for st in facts.styles]
                          + [(inline_css(facts), resp.url)])
    built = stack.detect(text, facts.scripts, facts.stylesheets, facts.classes, facts.attrs,
                         facts.meta.get("generator", ""), scan.headers,
                         "\n".join(c for _u, c in sheets)[:2_000_000])
    scan.design_in = report.Inputs(url=resp.url, page=facts, css=css_facts, built_with=built)
    _rebuild(mgr, scan)
    scan.phase = "fonts"
    mgr._publish(scan, force=True)
    fetch_fonts(mgr, scan, css_facts.font_faces)
    _rebuild(mgr, scan)
    scan.phase = "images"
    mgr._publish(scan, force=True)
    brand_images(mgr, scan, facts, pparse, None)
    _rebuild(mgr, scan)


def quick_then_deep(mgr: "ScanManager", scan: "Scan") -> None:
    quick(mgr, scan)
    if scan.status == "running" and not scan.cancel.is_set() and not scan.wall:
        deep(mgr, scan)
    elif scan.wall and scan.wall.get("kind") == "bot_check" and not scan.cancel.is_set():
        # The quick fetch met a bot check: a real browser window often gets through by itself.
        scan.status, scan.error, scan.wall = "running", "", None
        deep(mgr, scan)


# ---------------------------------------------------------------------------
# deep / browse


def deep(mgr: "ScanManager", scan: "Scan") -> None:
    if "deep" not in scan.modes:
        scan.modes.append("deep")
    scan.phase = "deep"
    mgr._publish(scan, force=True)
    url = scan.final_url or scan.url
    fetch.check_url(url)
    result = mgr._run_deep(scan, url)
    if scan.cancel.is_set():
        raise fetch.Cancelled()
    if not result.get("ok"):
        scan.status, scan.error = "error", result.get("error") or "The deep scan failed."
        return
    if result.get("wall"):
        scan.wall = result["wall"]
        scan.status, scan.error = "error", scan.wall.get("reason", "")
        return
    _take_deep(mgr, scan, result)


def collected(mgr: "ScanManager", scan: "Scan", ev: dict[str, Any]) -> None:
    """Browse mode: "Collect design" read the visible window."""
    from ..ripper.scan import KEEP_BROWSING
    if not ev.get("ok"):
        scan.note = str(ev.get("error") or "The page couldn't be read.")
        mgr._publish(scan, force=True)
        return
    scan.phase = "collect"
    mgr._publish(scan, force=True)
    _take_deep(mgr, scan, ev)
    scan.note = "Collected the design of what the window shows." + KEEP_BROWSING
    scan.phase = "browse"
    mgr._publish(scan, force=True)


def _take_deep(mgr: "ScanManager", scan: "Scan", result: dict[str, Any]) -> None:
    d = result.get("design")
    if not isinstance(d, dict):
        scan.status, scan.error = "error", "The page's design couldn't be read in the window."
        return
    final = str(result.get("final_url") or "")
    if final[:4].lower() == "http":
        scan.final_url = final
    scan.title = scan.title or str(result.get("title") or "")[:300]
    if scan.design_in is None:
        scan.design_in = report.Inputs(url=scan.final_url or scan.url, page=PageFacts(url=scan.final_url or scan.url))
    inp: report.Inputs = scan.design_in
    inp.deep = d
    _rebuild(mgr, scan)
    # Font files the running page used (its stylesheets' @font-face, as far as the page may read them).
    faces = []
    for sf in d.get("sheet_faces") or []:
        if isinstance(sf, dict) and sf.get("family"):
            ff = S.parse_font_face([("font-family", str(sf["family"])), ("src", str(sf.get("src") or "")),
                                    ("font-weight", str(sf.get("weight") or "400")),
                                    ("font-style", str(sf.get("style") or "normal"))],
                                   str(sf.get("base") or scan.final_url or scan.url))
            if ff:
                faces.append(ff)
    scan.phase = "fonts"
    mgr._publish(scan, force=True)
    fetch_fonts(mgr, scan, faces)
    _rebuild(mgr, scan)
    scan.phase = "images"
    mgr._publish(scan, force=True)
    brand_images(mgr, scan, inp.page, None, d)
    _rebuild(mgr, scan)


# ---------------------------------------------------------------------------
# font files


def _pick_files(faces: list[S.FontFace], done: set[str]) -> list[str]:
    """One file per (family, weight, style): the best format, the Latin subset when split by unicode-range."""
    best: dict[tuple[str, str, str], tuple[tuple[int, int], str]] = {}
    for ff in faces:
        latin = 0 if (not ff.unicode_range or "U+0000" in ff.unicode_range.upper()
                      or "U+0020" in ff.unicode_range.upper()) else 1
        for url, fmt in ff.src:
            rank = _FORMAT_RANK.get(fmt, 9)
            if rank > 3:
                continue                                  # eot / svg fonts: not readable here
            k = (ff.family.lower(), ff.weight, ff.style)
            score = (latin, rank)
            if k not in best or score < best[k][0]:
                best[k] = (score, url)
    out = []
    for _score, url in sorted(best.values(), key=lambda v: v[0]):
        if url not in done and url not in out:
            out.append(url)
    return out


def fetch_fonts(mgr: "ScanManager", scan: "Scan", faces: list[S.FontFace]) -> None:
    inp: report.Inputs = scan.design_in
    if inp is None:
        return
    urls = _pick_files(faces, set(inp.font_files) | set(getattr(scan, "_font_failed", set())))
    room = MAX_FONT_FILES - len(inp.font_files)
    urls = urls[:max(0, room)]
    if not urls:
        return
    referer = scan.final_url or scan.url
    failed: set[str] = getattr(scan, "_font_failed", set())
    lock = threading.Lock()

    def one(url: str) -> None:
        if scan.cancel.is_set() or scan.deleted:
            return
        try:
            with mgr._host_slot(url):
                r = fetch.fetch(url, referer=referer, accept=ACCEPT_FONT, max_bytes=FONT_MAX, cancel=scan.cancel)
            info = fontfile.read(r.body)
        except (fetch.FetchError, fetch.BlockedURL, fontfile.FontError) as e:
            log.info("font file %s: %s", url[:200], getattr(e, "message", e))
            with lock:
                failed.add(url)
            return
        except fetch.Cancelled:
            return
        fid = secrets.token_urlsafe(12)
        scan.dir.mkdir(parents=True, exist_ok=True)
        path = scan.dir / f"font-{fid}.{info.format}"
        path.write_bytes(r.body)
        with mgr._lock:
            inp.font_files[url] = info.public()
            inp.font_file_ids[url] = fid
            scan.fonts[fid] = (path, _FONT_FORMATS.get(info.format, "application/octet-stream"))
            mgr.fonts[fid] = (scan, fid)

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix=f"font-{scan.id[:6]}") as pool:
        list(pool.map(one, urls))
    scan._font_failed = failed                                   # type: ignore[attr-defined]


def font_file(mgr: "ScanManager", fid: Any) -> tuple[Any, str] | None:
    """(cached path, content type) of a font file of a live design scan, by its opaque id."""
    if not isinstance(fid, str) or len(fid) > 40:
        return None
    hit = mgr.fonts.get(fid)
    if not hit:
        return None
    scan, _ = hit
    if scan.deleted or fid not in scan.fonts:
        return None
    path, ctype = scan.fonts[fid]
    return (path, ctype) if path.is_file() else None


# ---------------------------------------------------------------------------
# brand images


def brand_images(mgr: "ScanManager", scan: "Scan", facts: PageFacts | None, pparse: parse.PageParse | None,
                 d: dict[str, Any] | None) -> None:
    """Logo, favicon, apple-touch-icon, share image and hero image: fetched into the cache (few, small)."""
    inp: report.Inputs = scan.design_in
    want: list[tuple[str, parse.Found]] = []
    order = 0

    def add(role: str, url: str | None = None, data: bytes | None = None, source: str = "img", note: str = "") -> None:
        nonlocal order
        if (not url and not data) or (role in inp.brand_images and role not in ("logo", "hero")):
            return
        order += 1
        want.append((role, parse.Found(url or "", source, order, data=data, note=note)))

    if d:
        logo = d.get("logo") or {}
        if isinstance(logo, dict) and logo.get("svg"):
            add("logo", data=str(logo["svg"]).encode("utf-8")[:300_000], source="svg", note="logo")
        elif isinstance(logo, dict) and str(logo.get("url") or "")[:4] == "http":
            add("logo", url=str(logo["url"]), note="logo")
        if str(d.get("hero") or "")[:4] == "http":
            add("hero", url=str(d["hero"]), note="hero image")
        for ic in d.get("icons") or []:
            if isinstance(ic, dict) and str(ic.get("url") or "")[:4] == "http":
                rel = str(ic.get("rel") or "")
                add("apple" if "apple" in rel else "favicon", url=str(ic["url"]), source="icon", note=rel)
    if facts:
        if "logo" not in inp.brand_images and not any(r == "logo" for r, _ in want):
            if facts.logo_svg:
                add("logo", data=facts.logo_svg.encode("utf-8")[:300_000], source="svg", note="logo")
            elif facts.logo_url:
                add("logo", url=facts.logo_url, note="logo")
        for url, rel in facts.icons:
            add("apple" if "apple" in rel else "favicon", url=url, source="icon", note=rel)
        if facts.og_image:
            add("og", url=facts.og_image, source="meta", note="share image")
    if pparse and "hero" not in inp.brand_images and not any(r == "hero" for r, _ in want):
        logo_url = facts.logo_url if facts else ""
        first = next((f for f in pparse.found if f.source == "img" and f.url and f.url != logo_url), None)
        if first:
            add("hero", url=first.url, note="first picture on the page")
    # One per role (the first candidate wins); "logo"/"hero" from Deep scan replace the Quick guesses.
    picked: dict[str, parse.Found] = {}
    for role, f in want:
        if role not in picked:
            picked[role] = f
    if not picked:
        return
    new = mgr._add(scan, list(picked.values()))
    for role, f in picked.items():                        # the Image each find became (new or seen before)
        im = scan._keys.get(f.key() or ("data", hashlib.sha256(f.data or b"").hexdigest()))
        if im is not None:
            inp.brand_images[role] = im.id
    mgr._fetch_all(scan, new)
    # Image colours: the logo (and the hero picture) through FFmpeg / the SVG's own colours.
    ffmpeg = mgr.ffmpeg() if callable(mgr.ffmpeg) else None
    for role in ("logo", "hero"):
        iid = inp.brand_images.get(role)
        hit = mgr.images.get(iid) if iid else None
        if not hit:
            continue
        im = hit[1]
        if im.status == "duplicate" and im.dup_of:
            dup = mgr.images.get(im.dup_of)
            im = dup[1] if dup else im
            inp.brand_images[role] = im.id
        if im.status != "done" or not im.path:
            inp.brand_images.pop(role, None)
            continue
        if role == "hero" and (im.width or 0) < 300 and im.kind != "svg":
            inp.brand_images.pop(role, None)                  # a small picture isn't a hero
            continue
        inp.image_colors[role] = imagecolors.from_file(ffmpeg, im.path, im.kind)
    for role in ("favicon", "apple", "og"):
        iid = inp.brand_images.get(role)
        hit = mgr.images.get(iid) if iid else None
        if not hit or hit[1].status not in ("done",):
            inp.brand_images.pop(role, None)
