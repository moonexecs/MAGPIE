"""
Find every image a web page references (Quick scan). Pure
functions on text: nothing here touches the network (scan.py fetches the page,
its stylesheets and its manifest, then hands the text to these).

From the HTML (honouring <base href>):
  <img src / srcset> (the LARGEST srcset candidate is kept, the others become
  "other sizes"), <picture><source srcset>, lazy-load attributes (data-src,
  data-srcset, data-lazy-src, data-original, data-bg, ...), <video poster>,
  og:image / twitter:image / itemprop=image, <link rel=icon / apple-touch-icon /
  mask-icon>, <link rel=preload as=image>, the web manifest's icons, JSON-LD
  image/logo, <a href> straight to an image file, <svg><image href>, inline
  <svg> elements (kept as .svg files) and data: image URIs.
From CSS (inline style="", <style> blocks and linked stylesheets with one level
of @import): url(...) and image-set(...) in background(-image), content, mask,
list-style, border-image and custom properties. Fonts and cursors are skipped.

Every find remembers where it came from (a source tag: img / css / meta / icon /
svg / link) and its order on the page; duplicates are merged by URL.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Iterable
from urllib.parse import unquote_to_bytes, urljoin, urlsplit, urlunsplit

SOURCES = ("img", "css", "meta", "icon", "svg", "link", "page")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".jfif", ".pjpeg", ".gif", ".webp", ".avif", ".svg", ".bmp", ".ico",
              ".tif", ".tiff", ".heic", ".apng")
FONT_EXTS = (".woff", ".woff2", ".ttf", ".otf", ".eot", ".cur", ".ani")
LAZY_ATTRS = ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-hi-res-src", "data-full",
              "data-full-src", "data-zoom-image", "data-large_image", "data-large-image", "data-image",
              "data-img", "data-url", "data-echo", "data-orig-file", "data-medium-file", "data-large-file")
LAZY_SRCSET = ("data-srcset", "data-lazy-srcset", "data-bgset")
LAZY_BG = ("data-bg", "data-background", "data-background-image", "data-bg-image", "data-bg-src")
ICON_RELS = {"icon", "shortcut", "apple-touch-icon", "apple-touch-icon-precomposed", "mask-icon", "fluid-icon"}
MAX_FOUND = 5000
MAX_INLINE_SVG = 300
MAX_INLINE_BYTES = 2 * 1024 * 1024        # one inline <svg> or data: URI
MAX_CSS_SCAN = 4 * 1024 * 1024            # characters of CSS read per stylesheet


@dataclass
class Found:
    url: str                                 # absolute http(s) URL ("" for inline SVG / data:)
    source: str                              # img | css | meta | icon | svg | link | page
    order: int = 0
    data: bytes | None = None                # inline SVG or a data: URI's bytes
    alt: str = ""
    note: str = ""                           # e.g. "srcset", "og:image", "lazy", "manifest"
    other_sizes: list[dict[str, str]] = field(default_factory=list)
    optional: bool = False                   # a guess (/favicon.ico): failures stay hidden
    descriptor: str = ""                     # the srcset descriptor of `url` ("800w", "2x", "")
    sources: list[str] = field(default_factory=list)   # every source tag it was found under

    def key(self) -> str:
        return normalize(self.url) if self.url else ""


@dataclass
class PageParse:
    base: str
    title: str = ""
    found: list[Found] = field(default_factory=list)
    stylesheets: list[str] = field(default_factory=list)
    manifest: str | None = None
    icon_declared: bool = False


# ---------------------------------------------------------------------------
# URLs


def normalize(url: str) -> str:
    """A de-duplication key: lower-case scheme/host, no default port, no #fragment."""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        port = p.port
    except ValueError:
        return url
    netloc = host if not port or (p.scheme == "http" and port == 80) or (p.scheme == "https" and port == 443) \
        else f"{host}:{port}"
    if ":" in host and not host.startswith("["):
        netloc = f"[{host}]" + (f":{port}" if netloc.endswith(f":{port}") else "")
    return urlunsplit((p.scheme.lower(), netloc, p.path or "/", p.query, ""))


def absolute(base: str, raw: str | None) -> str | None:
    """raw resolved against base; only http(s) results (data:, javascript:, blob: ... -> None)."""
    if not raw:
        return None
    raw = raw.strip().strip("\"'").strip()
    if not raw or raw.startswith("#") or len(raw) > 8000:
        return None
    low = raw[:12].lower()
    if low.startswith(("data:", "javascript:", "about:", "blob:", "mailto:", "tel:", "file:")):
        return None
    try:
        url = urljoin(base, raw)
        p = urlsplit(url)
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    return urlunsplit((p.scheme, p.netloc, p.path, p.query, ""))


def has_image_ext(url: str) -> bool:
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return path.endswith(IMAGE_EXTS)


def decode_data_uri(uri: str) -> bytes | None:
    """The bytes of a data:image/... URI (base64 or %-encoded); None for anything else or too big."""
    m = re.match(r"^\s*data:([^,]*),(.*)$", uri, re.S | re.I)
    if not m:
        return None
    meta, payload = m.group(1).lower(), m.group(2)
    if not meta.startswith("image/"):
        return None
    if len(payload) > MAX_INLINE_BYTES * 2:
        return None
    try:
        if ";base64" in meta:
            data = base64.b64decode(re.sub(r"\s+", "", unquote_to_bytes(payload).decode("ascii", "ignore")),
                                    validate=False)
        else:
            data = unquote_to_bytes(payload)
    except (binascii.Error, ValueError):
        return None
    return data if 0 < len(data) <= MAX_INLINE_BYTES else None


# ---------------------------------------------------------------------------
# srcset


def parse_srcset(value: str) -> list[tuple[str, str]]:
    """[(url, descriptor)] following the HTML spec's rules (URLs may contain commas)."""
    out: list[tuple[str, str]] = []
    s = value or ""
    i, n = 0, len(s)
    while i < n:
        while i < n and (s[i].isspace() or s[i] == ","):
            i += 1
        if i >= n:
            break
        j = i
        while j < n and not s[j].isspace():
            j += 1
        url = s[i:j]
        descriptor = ""
        if url.endswith(","):
            url = url.rstrip(",")
            i = j
        else:
            k = j
            depth = 0
            while k < n:
                c = s[k]
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth = max(0, depth - 1)
                elif c == "," and depth == 0:
                    break
                k += 1
            descriptor = s[j:k].strip()
            i = k + 1
        if url:
            out.append((url, descriptor))
    return out


def _descriptor_size(d: str) -> tuple[int, float]:
    """(width in px or 0, density) from '800w' / '2x' / ''."""
    d = d.strip().lower()
    m = re.match(r"^(\d+)w$", d)
    if m:
        return int(m.group(1)), 0.0
    m = re.match(r"^(\d*\.?\d+)x$", d)
    if m:
        return 0, float(m.group(1))
    return 0, 1.0


def pick_largest(cands: list[tuple[str, str]]) -> tuple[tuple[str, str] | None, list[tuple[str, str]]]:
    """(the biggest candidate, the rest). Width descriptors win over densities; a plain src counts as 1x."""
    if not cands:
        return None, []
    best = max(cands, key=lambda c: _descriptor_size(c[1]))
    rest = [c for c in cands if c is not best]
    return best, rest


# ---------------------------------------------------------------------------
# CSS


_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_FONT_FACE = re.compile(r"@font-face\s*\{[^}]*\}", re.I)
_IMPORT = re.compile(r"""@import\s+(?:url\(\s*)?(?:"([^"]+)"|'([^']+)'|([^\s;'")]+))""", re.I)
_URL = re.compile(r"""url\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|([^)'"]*?))\s*\)""", re.I | re.S)
_IMAGE_SET = re.compile(r"""image-set\(([^;{}]*)\)""", re.I)
_STRING = re.compile(r""""((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'""")
_SKIP_PROPS = ("cursor", "src", "behavior", "font", "unicode-range")


def _css_unescape(s: str) -> str:
    s = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda m: chr(int(m.group(1), 16)) if int(m.group(1), 16) < 0x110000
               else "", s)
    return re.sub(r"\\(.)", r"\1", s)


def _property_at(css: str, pos: int) -> str:
    """The CSS property name whose value contains position pos ('' when unknown)."""
    start = max(css.rfind("{", 0, pos), css.rfind(";", 0, pos), css.rfind("}", 0, pos))
    decl = css[start + 1:pos]
    name, colon, _ = decl.partition(":")
    return name.strip().lower() if colon else ""


def css_urls(css: str, base: str) -> tuple[list[tuple[str, str]], list[str]]:
    """
    ([(url or data: URI, property)], [@import urls]) from a stylesheet or a style="" value.
    URLs are absolute (data: URIs are returned as they are); fonts and cursors are left out.
    """
    css = _COMMENT.sub(" ", (css or "")[:MAX_CSS_SCAN])
    imports = []
    for m in _IMPORT.finditer(css):
        u = absolute(base, m.group(1) or m.group(2) or m.group(3))
        if u:
            imports.append(u)
    css = _FONT_FACE.sub(" ", css)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(raw: str, pos: int) -> None:
        raw = _css_unescape(raw).strip()
        prop = _property_at(css, pos)
        if prop.startswith(_SKIP_PROPS) or prop in ("@import",):
            return
        if raw.lower().startswith("data:"):
            if raw.lower().startswith("data:image/") and raw not in seen:
                seen.add(raw)
                out.append((raw, prop))
            return
        u = absolute(base, raw)
        if not u or urlsplit(u).path.lower().endswith(FONT_EXTS) or u in seen:
            return
        seen.add(u)
        out.append((u, prop))

    for m in _URL.finditer(css):
        add(m.group(1) if m.group(1) is not None else m.group(2) if m.group(2) is not None else m.group(3) or "",
            m.start())
    for m in _IMAGE_SET.finditer(css):
        for s in _STRING.finditer(m.group(1)):
            add(s.group(1) if s.group(1) is not None else s.group(2) or "", m.start())
    # "@import url(x.css)" was matched by _URL too; drop stylesheet links from the images
    imp = set(imports)
    return [(u, p) for u, p in out if u not in imp], imports


# ---------------------------------------------------------------------------
# JSON-LD / manifest


_LD_KEYS = ("image", "logo", "thumbnailurl", "thumbnail", "primaryimageofpage", "photo")


def jsonld_images(text: str) -> list[str]:
    """image / logo / thumbnailUrl values anywhere in a JSON-LD block (raw strings, not resolved)."""
    try:
        data = json.loads(text.strip().rstrip(";"))
    except ValueError:
        return []
    out: list[str] = []
    budget = [5000]

    def values(v: Any) -> Iterable[str]:
        if isinstance(v, str):
            yield v
        elif isinstance(v, list):
            for x in v[:200]:
                yield from values(x)
        elif isinstance(v, dict):
            for k in ("url", "contentUrl", "contentURL"):
                if isinstance(v.get(k), str):
                    yield v[k]

    def walk(node: Any, depth: int) -> None:
        budget[0] -= 1
        if depth > 25 or budget[0] < 0:
            return
        if isinstance(node, dict):
            image_obj = str(node.get("@type") or "").lower() == "imageobject"
            for k, v in node.items():
                kl = str(k).lower()
                if kl in _LD_KEYS or (image_obj and kl in ("url", "contenturl")):
                    out.extend(values(v))
                walk(v, depth + 1)
        elif isinstance(node, list):
            for x in node[:500]:
                walk(x, depth + 1)

    walk(data, 0)
    return out


def manifest_icons(text: str, manifest_url: str) -> list[str]:
    """icons[].src and screenshots[].src of a web app manifest, made absolute."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    out = []
    if isinstance(data, dict):
        for key in ("icons", "screenshots"):
            for icon in (data.get(key) or [])[:100] if isinstance(data.get(key), list) else []:
                if isinstance(icon, dict):
                    u = absolute(manifest_url, icon.get("src"))
                    if u:
                        out.append(u)
    return out


# ---------------------------------------------------------------------------
# HTML


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())
    return starts


class _Collector(HTMLParser):
    def __init__(self, raw: str, page_url: str):
        super().__init__(convert_charrefs=True)
        self.raw = raw
        self.lines = _line_starts(raw)
        self.page_url = page_url
        self.base = page_url
        self.base_set = False
        self.result = PageParse(base=page_url)
        self.order = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.in_style = False
        self.style_parts: list[str] = []
        self.in_ldjson = False
        self.ld_parts: list[str] = []
        self.svg_depth = 0
        self.svg_start = 0
        self.svg_count = 0
        self.picture: list[Found] | None = None        # finds inside the current <picture>
        self.pending: list[tuple[str, str, int]] = []  # (style text, kind, order) for CSS after <base>

    # --- helpers ---------------------------------------------------------------

    def _offset(self) -> int:
        line, col = self.getpos()
        return self.lines[line - 1] + col if line - 1 < len(self.lines) else len(self.raw)

    def add(self, raw: str | None, source: str, note: str = "", alt: str = "",
            other: list[tuple[str, str]] | None = None) -> Found | None:
        if not raw or len(self.result.found) >= MAX_FOUND:
            return None
        raw = raw.strip()
        self.order += 1
        if raw[:5].lower() == "data:":
            data = decode_data_uri(raw)
            if not data:
                return None
            f = Found("", source, self.order, data=data, alt=alt, note=note or "data: URI")
        else:
            u = absolute(self.base, raw)
            if not u:
                return None
            f = Found(u, source, self.order, alt=alt, note=note)
        for url, d in other or []:
            ou = absolute(self.base, url)
            if ou and ou != f.url:
                f.other_sizes.append({"url": ou, "descriptor": d})
        self.result.found.append(f)
        if self.picture is not None:
            self.picture.append(f)
        return f

    def add_srcset(self, srcset: str | None, src: str | None, source: str, note: str, alt: str = "") -> None:
        cands = parse_srcset(srcset or "")
        if src and not src.strip().lower().startswith("data:"):
            cands.append((src, ""))
        if not cands:
            if src:
                self.add(src, source, note, alt)
            return
        best, rest = pick_largest(cands)
        if best:
            f = self.add(best[0], source, note or ("srcset" if len(cands) > 1 else ""), alt, rest)
            if f:
                f.descriptor = best[1]
        if src and src.strip().lower().startswith("data:"):
            self.add(src, source, "placeholder", alt)

    def add_css(self, css: str, kind: str) -> None:
        urls, imports = css_urls(css, self.base)
        for u, prop in urls:
            self.add(u, "css", prop or kind)
        for imp in imports:
            if imp not in self.result.stylesheets:
                self.result.stylesheets.append(imp)

    # --- parser events ---------------------------------------------------------

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs_list}
        if self.svg_depth:
            if tag == "svg":
                self.svg_depth += 1
            elif tag == "image":
                self.add(a.get("href") or a.get("xlink:href"), "img", "svg <image>")
            if "style" in a:
                self.add_css(a["style"], "style")
            return
        if tag == "base" and not self.base_set and a.get("href"):
            b = absolute(self.page_url, a["href"])
            if b:
                self.base = self.result.base = b
                self.base_set = True
            return
        if tag == "title":
            self.in_title = True
        elif tag == "style":
            self.in_style, self.style_parts = True, []
        elif tag == "script" and a.get("type", "").lower().strip() == "application/ld+json":
            self.in_ldjson, self.ld_parts = True, []
        elif tag == "svg":
            self.svg_depth = 1
            self.svg_start = self._offset()
        elif tag == "picture":
            self.picture = []
        elif tag == "img":
            alt = a.get("alt", "")[:300]
            self.add_srcset(a.get("srcset"), a.get("src"), "img", "", alt)
            for k in LAZY_ATTRS:
                if a.get(k):
                    self.add(a[k], "img", "lazy", alt)
            for k in LAZY_SRCSET:
                if a.get(k):
                    self.add_srcset(a[k], None, "img", "lazy", alt)
        elif tag == "source":
            if self.picture is not None or a.get("srcset") or a.get("data-srcset"):
                typ = a.get("type", "")
                if not typ or typ.lower().startswith("image/"):
                    self.add_srcset(a.get("srcset"), None, "img", "picture")
                    if a.get("data-srcset"):
                        self.add_srcset(a["data-srcset"], None, "img", "lazy")
        elif tag == "video" and a.get("poster"):
            self.add(a["poster"], "img", "video poster")
        elif tag == "input" and a.get("type", "").lower() == "image" and a.get("src"):
            self.add(a["src"], "img", "")
        elif tag in ("object", "embed"):
            src = a.get("data") or a.get("src")
            if src and (has_image_ext(absolute(self.base, src) or "") or "image/" in a.get("type", "")):
                self.add(src, "img", tag)
        elif tag == "meta":
            prop = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower().strip()
            if prop in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src",
                        "image", "thumbnail", "msapplication-tileimage", "msapplication-square310x310logo",
                        "msapplication-wide310x150logo", "msapplication-square150x150logo"):
                self.add(a.get("content"), "meta", prop)
        elif tag == "link":
            rels = set(a.get("rel", "").lower().split())
            href = a.get("href")
            if rels & ICON_RELS and ("icon" in rels or "apple-touch-icon" in rels or
                                     "apple-touch-icon-precomposed" in rels or "mask-icon" in rels or
                                     "fluid-icon" in rels):
                self.result.icon_declared = True
                self.add(href, "icon", " ".join(sorted(rels)))
            elif "manifest" in rels and href and not self.result.manifest:
                self.result.manifest = absolute(self.base, href)
            elif "stylesheet" in rels and href:
                u = absolute(self.base, href)
                if u and u not in self.result.stylesheets:
                    self.result.stylesheets.append(u)
            elif "image_src" in rels:
                self.add(href, "meta", "image_src")
            elif "preload" in rels and a.get("as", "").lower() == "image":
                self.add_srcset(a.get("imagesrcset"), href, "img", "preload")
        elif tag == "a" and a.get("href"):
            u = absolute(self.base, a["href"])
            if u and has_image_ext(u):
                self.add(u, "link", "link")
        # Any element: lazy backgrounds, style="" and data-src on non-img elements.
        if tag != "img":
            for k in LAZY_BG:
                v = a.get(k)
                if v:
                    if "url(" in v.lower():
                        self.add_css(f"background-image:{v}", "lazy background")
                    else:
                        self.add(v, "css", "lazy background")
            if tag not in ("source", "script", "iframe", "video", "audio", "track", "link") and a.get("data-src"):
                v = a["data-src"]
                u = absolute(self.base, v)
                if u and has_image_ext(u):
                    self.add(v, "img", "lazy")
            if a.get("data-bgset"):
                self.add_srcset(a["data-bgset"], None, "css", "lazy background")
        if a.get("style"):
            self.add_css(a["style"], "style")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "svg" and not self.svg_depth:
            return                             # <svg/>: nothing to draw
        self.handle_starttag(tag, attrs)
        if tag == "svg":                       # self-closing nested <svg .../>
            self.svg_depth -= 1
        elif tag in ("picture",):
            self.picture = None

    def handle_endtag(self, tag: str) -> None:
        if self.svg_depth:
            if tag == "svg":
                self.svg_depth -= 1
                if self.svg_depth == 0:
                    end = self.raw.find(">", self._offset())
                    self._inline_svg(self.raw[self.svg_start:end + 1 if end >= 0 else len(self.raw)])
            return
        if tag == "title":
            self.in_title = False
        elif tag == "style" and self.in_style:
            self.in_style = False
            self.add_css("".join(self.style_parts), "style block")
        elif tag == "script" and self.in_ldjson:
            self.in_ldjson = False
            for u in jsonld_images("".join(self.ld_parts)):
                self.add(u, "meta", "JSON-LD")
        elif tag == "picture" and self.picture is not None:
            self._merge_picture(self.picture)
            self.picture = None

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        if self.in_style:
            self.style_parts.append(data)
        elif self.in_ldjson:
            self.ld_parts.append(data)

    # --- special cases -----------------------------------------------------------

    def _merge_picture(self, finds: list[Found]) -> None:
        """A <picture> is one image in several formats/sizes: keep the widest, list the rest as other sizes."""
        urls = [f for f in finds if f.url and f.note != "placeholder" and f in self.result.found]
        if len(urls) < 2:
            return
        img = urls[-1]                         # the <img> fallback comes last
        main = max(urls, key=lambda f: (_descriptor_size(f.descriptor)[0], f is img))
        for f in urls:
            if f is main:
                continue
            for o in [{"url": f.url, "descriptor": f.descriptor or "picture"}, *f.other_sizes]:
                if o["url"] != main.url and all(x["url"] != o["url"] for x in main.other_sizes):
                    main.other_sizes.append(o)
            self.result.found.remove(f)
        if not main.alt:
            main.alt = img.alt
        main.note = "picture"

    def _inline_svg(self, text: str) -> None:
        if self.svg_count >= MAX_INLINE_SVG or len(text) > MAX_INLINE_BYTES:
            return
        self.svg_count += 1
        for svg, note in svg_documents(text):
            self._add_svg(svg, note)

    def _add_svg(self, svg: str, note: str) -> None:
        self.order += 1
        if len(self.result.found) < MAX_FOUND:
            self.result.found.append(Found("", "svg", self.order, data=svg.encode("utf-8"), note=note))


def svg_documents(text: str) -> list[tuple[str, str]]:
    """
    Stand-alone .svg files from an inline <svg> element's markup: [(svg text, note)].
    An icon sprite (<symbol>s) gives one file per symbol; an <svg> that only
    references a sprite (<use href="#...">) or draws nothing gives none.
    """
    if len(text) > MAX_INLINE_BYTES:
        return []
    symbols = re.findall(r"<symbol\b([^>]*)>(.*?)</symbol>", text, re.S | re.I)
    if symbols:
        out = []
        for attrs, body in symbols[:200]:
            vb = re.search(r'viewBox\s*=\s*["\']([^"\']+)["\']', attrs, re.I)
            sid = re.search(r'\bid\s*=\s*["\']([^"\']+)["\']', attrs)
            svg = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
                   + (f' viewBox="{vb.group(1)}"' if vb else "") + f">{body}</svg>")
            out.append((svg, f"sprite #{sid.group(1)}" if sid else "sprite"))
        return out
    inner = re.sub(r"^<svg\b[^>]*>|</svg>\s*$", "", text.strip(), flags=re.I | re.S)
    if not re.search(r"<(path|circle|rect|ellipse|line|polyline|polygon|text|image|g)\b", inner, re.I):
        return []
    svg = text.strip()
    root = re.match(r"<svg\b[^>]*>", svg, re.I | re.S)
    if not root:
        return []
    if "xmlns=" not in root.group(0):
        svg = svg[:4] + ' xmlns="http://www.w3.org/2000/svg"' + svg[4:]
        root = re.match(r"<svg\b[^>]*>", svg, re.I | re.S)
    if root and "xlink:" in svg and "xmlns:xlink" not in root.group(0):
        svg = svg[:4] + ' xmlns:xlink="http://www.w3.org/1999/xlink"' + svg[4:]
    return [(svg, "inline <svg>")]


# Bot checks and login walls: recognised, reported, never solved or bypassed.
_CHALLENGE_TITLES = re.compile(
    r"just a moment|attention required|verify you are (a )?human|are you a robot|checking your browser|"
    r"security check|access denied|captcha|bot verification|please verify|ddos-guard|human verification|"
    r"one more step|pardon our interruption|request blocked", re.I)
# Challenge iframes, by host (and path): matched on the frame's own address, never on its query string
# (ad frames carry whole page URLs in theirs).
_CHALLENGE_HOSTS = ("challenges.cloudflare.com", "hcaptcha.com", "recaptcha.net", "captcha-delivery.com",
                    "arkoselabs.com", "funcaptcha.com", "px-cloud.net", "perimeterx.net", "captcha.px-cdn.net")
_CHALLENGE_PATHS = (("google.com", "/recaptcha/"), ("www.google.com", "/recaptcha/"),
                    ("www.recaptcha.net", "/recaptcha/"))
_CHALLENGE_TEXT = re.compile(
    r"enable javascript and cookies to continue|checking if the site connection is secure|"
    r"verify you are human|complete the security check|press (and|&) hold|unusual traffic|"
    r"needs to review the security of your connection", re.I)
_LOGIN_TITLES = re.compile(r"\b(log ?in|sign ?in|login required|sign up)\b", re.I)


def challenge_frame(src: str | None) -> bool:
    """True when an iframe's address is a CAPTCHA / bot-check provider (host and path only)."""
    try:
        parts = urlsplit(src or "")
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _CHALLENGE_HOSTS):
        return True
    return any(host == h and parts.path.startswith(path) for h, path in _CHALLENGE_PATHS)


def detect_wall(title: str, text: str = "", frames: Iterable[str] = (), passwords: int = 0,
                images: int = 0) -> dict[str, str] | None:
    """{"kind": "bot_check" | "login", "reason": ...} when the page is a challenge or a login wall."""
    title = (title or "").strip()
    text = text or ""
    thin = images < 4 and len(text) < 2500        # a real page with a CAPTCHA badge in a form is no wall
    if _CHALLENGE_TITLES.search(title) or (thin and any(challenge_frame(f) for f in frames)) \
            or (_CHALLENGE_TEXT.search(text) and len(text) < 2500):
        what = title or "a CAPTCHA"
        return {"kind": "bot_check",
                "reason": f"The site showed a bot check (\u201c{what[:80]}\u201d) instead of the page. "
                          "MAGPIE doesn't solve or get around these. Press Browse it yourself to open the page "
                          "in a window and get past it yourself, then collect the images."}
    if passwords and images < 4 and (_LOGIN_TITLES.search(title) or len(text) < 1500):
        return {"kind": "login",
                "reason": "The site shows a login page instead of the content. MAGPIE doesn't log in for you: "
                          "press Browse it yourself to log in in a private window, then collect the images."}
    return None


def parse_html(html_text: str, page_url: str) -> PageParse:
    """Every image the page's HTML (and its inline CSS) references, in page order."""
    c = _Collector(html_text, page_url)
    try:
        c.feed(html_text)
        c.close()
    except Exception:                          # HTMLParser is forgiving, but never let a page crash a scan
        pass
    if c.svg_depth:                            # an unclosed <svg> at the end of the page
        c._inline_svg(html_text[c.svg_start:])
    c.result.title = re.sub(r"\s+", " ", "".join(c.title_parts)).strip()[:300]
    c.result.found = merge(c.result.found)
    return c.result


def merge(found: list[Found]) -> list[Found]:
    """De-duplicate by normalized URL (inline data by content): first place wins, source tags are combined."""
    out: list[Found] = []
    by_key: dict[Any, Found] = {}
    for f in sorted(found, key=lambda x: x.order):
        k = f.key() or ("data", f.data)
        if not f.sources:
            f.sources = [f.source]
        prev = by_key.get(k)
        if prev:
            for s in f.sources:
                if s not in prev.sources:
                    prev.sources.append(s)
            for o in f.other_sizes:
                if o["url"] != prev.url and all(x["url"] != o["url"] for x in prev.other_sizes):
                    prev.other_sizes.append(o)
            prev.optional = prev.optional and f.optional
            if not prev.alt and f.alt:
                prev.alt = f.alt
            continue
        by_key[k] = f
        out.append(f)
    return out


def css_finds(css: str, sheet_url: str, start_order: int) -> tuple[list[Found], list[str]]:
    """Images in a linked stylesheet as Found (source css), plus its @imports."""
    urls, imports = css_urls(css, sheet_url)
    out = []
    for i, (u, prop) in enumerate(urls):
        if u.lower().startswith("data:"):
            data = decode_data_uri(u)
            if data:
                out.append(Found("", "css", start_order + i, data=data, note=prop or "stylesheet"))
        else:
            out.append(Found(u, "css", start_order + i, note=prop or "stylesheet"))
    return out, imports
