"""
"Full size" helper: many pages show a resized copy of an
image through a proxy or a CDN option. full_size(url) guesses the original.

  - unwrap image proxies: Next.js /_next/image?url=, Vercel /_vercel/image?url=,
    wsrv.nl / images.weserv.nl ?url=, Cloudflare /cdn-cgi/image/<options>/<path>,
    Jetpack i0/i1/i2.wp.com/<site>/<path>
  - strip resize options on known CDNs: Shopify (_123x, _123x456, _small, _crop_center,
    @2x), WordPress uploads (-300x200), Cloudinary (w_400,c_fill/... transformation
    segments), Wikimedia thumbnails (/thumb/.../220px-Name.jpg), Google user content
    (=w400-h300), Twitter media (name=small -> name=orig), Amazon (._AC_SX300_)
  - ?w= / ?width= / ?h= / ?q= ... removed, but only when EVERY query parameter is a
    known resize option (so signed or other links are never broken)

Pure functions. scan.py tries the full-size link first and falls back to what the
page used if it fails or isn't a picture (or is smaller), so a wrong guess costs
one request and nothing else. The grid marks hits as "full size found".
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

# Query parameters that only resize/re-encode an image (imgix, Unsplash, Sanity, Contentful, Shopify, ...).
RESIZE_PARAMS = {"w", "h", "width", "height", "resize", "fit", "crop", "q", "quality", "auto", "fm", "format",
                 "dpr", "s", "size", "maxwidth", "maxheight", "max-w", "max-h", "mw", "mh", "ixlib", "ixid",
                 "cs", "sharp", "blur", "scale", "v", "version", "fl", "trim", "cb", "rect", "imwidth",
                 "impolicy", "im", "sw", "sh", "sz", "ssl", "strip", "lossless", "zoom"}
_SIZE_PARAMS = {"w", "h", "width", "height", "resize", "size", "maxwidth", "maxheight", "max-w", "max-h", "mw",
                "mh", "s", "dpr", "scale", "imwidth", "fit", "crop", "rect", "sw", "sh", "sz", "zoom", "q",
                "quality"}
_PROXY_PATHS = ("/_next/image", "/_vercel/image", "/_ipx/")
_WSRV = ("wsrv.nl", "images.weserv.nl")
_SHOPIFY_SUFFIX = re.compile(
    r"_(?:\d+x\d*|x\d+|pico|icon|thumb|small|compact|medium|large|grande|original|master|\d+x\d+_crop_[a-z]+"
    r"|crop_[a-z]+)(?:_crop_[a-z]+)?(?:@\d+x)?(?=\.[a-z0-9]+$)", re.I)
_WP_SIZE = re.compile(r"-\d{2,5}x\d{2,5}(?=\.(?:jpe?g|png|gif|webp|avif)$)", re.I)
_CLOUDINARY_T = re.compile(r"^(?:[a-z]{1,3}_[^/,]+)(?:,[a-z]{1,3}_[^/,]+)*$")
_GOOGLE_SIZE = re.compile(r"=(?:[whsc]\d+[^/=]*|s\d+.*|w\d+-h\d+.*)$")
_AMAZON = re.compile(r"\._[A-Z0-9_,]+_(?=\.(?:jpe?g|png|gif|webp)$)", re.I)


def _with_scheme(u: str, base: str) -> str:
    u = unquote(u) if re.match(r"^https?%3A", u, re.I) else u
    if u.startswith("//"):
        return "https:" + u
    if re.match(r"^https?://", u, re.I):
        return u
    if re.match(r"^[\w.-]+\.[a-z]{2,}/", u, re.I):       # wsrv's "example.com/a.jpg"
        return "https://" + u
    return urljoin(base, u)


def unwrap_proxy(url: str) -> str | None:
    """The original image behind a known image proxy, or None."""
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    q = dict(parse_qsl(p.query, keep_blank_values=True))
    if any(p.path.startswith(x) for x in ("/_next/image", "/_vercel/image")) and q.get("url"):
        return _with_scheme(q["url"], url)
    if p.path.startswith("/_ipx/"):                           # Nuxt Image: /_ipx/w_400&f_webp/<path>
        rest = p.path[len("/_ipx/"):].split("/", 1)
        if len(rest) == 2 and rest[1]:
            inner = rest[1]
            return _with_scheme(inner if re.match(r"^https?:", inner) else "/" + inner, url)
    if host in _WSRV and q.get("url"):
        return _with_scheme(q["url"], url)
    m = re.match(r"^/cdn-cgi/image/[^/]+/(.+)$", p.path)
    if m:
        inner = m.group(1)
        if re.match(r"^https?:/", inner):
            inner = re.sub(r"^(https?):/+", r"\1://", inner)
            return inner + (f"?{p.query}" if p.query else "")
        return urlunsplit((p.scheme, p.netloc, "/" + inner, p.query, ""))
    if re.match(r"^i[0-3]\.wp\.com$", host):
        parts = p.path.lstrip("/").split("/", 1)
        if len(parts) == 2 and "." in parts[0]:
            return f"https://{parts[0]}/{parts[1]}"
    return None


def strip_resize(url: str) -> str | None:
    """The same image without resize options on a known CDN, or None when nothing applies."""
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    path, query = p.path, p.query
    changed = False

    # Shopify: /files/name_300x.jpg, /products/name_grande.png?v=123
    if host.endswith(("cdn.shopify.com", "shopifycdn.com")) or "/cdn/shop/" in path:
        new = _SHOPIFY_SUFFIX.sub("", path)
        if new != path:
            path, changed = new, True
        qs = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k.lower() not in ("width", "height", "crop")]
        if len(qs) != len(parse_qsl(query, keep_blank_values=True)):
            query, changed = urlencode(qs), True
    # WordPress: /wp-content/uploads/2024/05/photo-300x200.jpg
    elif "/wp-content/uploads/" in path or "/wp-content/blogs.dir/" in path:
        new = _WP_SIZE.sub("", path)
        if new != path:
            path, changed = new, True
    # Cloudinary: /<cloud>/image/upload/w_400,c_fill/q_auto/v123/folder/name.jpg
    elif host == "res.cloudinary.com" or "/image/upload/" in path:
        m = re.match(r"^(.*?/(?:image|video)/(?:upload|fetch|private|authenticated)/)(.*)$", path)
        if m:
            segs = m.group(2).split("/")
            keep = list(segs)
            while len(keep) > 1 and _CLOUDINARY_T.match(keep[0]) and not re.match(r"^v\d+$", keep[0]):
                keep.pop(0)
            if keep != segs:
                path, changed = m.group(1) + "/".join(keep), True
    # Wikimedia: /wikipedia/commons/thumb/a/ab/Name.jpg/220px-Name.jpg
    elif host == "upload.wikimedia.org":
        m = re.match(r"^(/[^/]+/[^/]+)/thumb/([0-9a-f]/[0-9a-f]{2}/[^/]+)/[^/]+$", path)
        if m:
            path, changed = f"{m.group(1)}/{m.group(2)}", True
    # Google user content: ...=w400-h300-c  ->  =s0 (the original)
    elif host.endswith("googleusercontent.com") or host.endswith("ggpht.com"):
        m = _GOOGLE_SIZE.search(path)
        if m:
            path, changed = path[:m.start()] + "=s0", True
    # Twitter / X media: ?format=jpg&name=small -> name=orig
    elif host == "pbs.twimg.com":
        qs = dict(parse_qsl(query, keep_blank_values=True))
        if qs.get("name") and qs["name"] != "orig":
            qs["name"] = "orig"
            query, changed = urlencode(qs), True
        new = re.sub(r":(?:small|medium|large|thumb)$", ":orig", path)
        if new != path:
            path, changed = new, True
    # Amazon: name._AC_SX300_.jpg -> name.jpg
    elif host.endswith(("media-amazon.com", "ssl-images-amazon.com", "images-amazon.com")):
        new = _AMAZON.sub("", path)
        if new != path:
            path, changed = new, True

    # Generic: ?w=400&q=80 removed only when every parameter is a known resize option
    if query and not changed:
        qs = parse_qsl(query, keep_blank_values=True)
        names = {k.lower() for k, _ in qs}
        if names and names <= RESIZE_PARAMS and names & _SIZE_PARAMS:
            query, changed = "", True
    if not changed:
        return None
    return urlunsplit((p.scheme, p.netloc, path, query, ""))


def full_size(url: str) -> str | None:
    """The best guess at the original of `url`, or None if it already looks original."""
    if not url:
        return None
    current = url
    for _ in range(3):                         # a proxy around a CDN link: unwrap, then strip
        nxt = unwrap_proxy(current)
        if not nxt or nxt == current:
            break
        current = nxt
    stripped = strip_resize(current)
    if stripped:
        current = stripped
    if current == url or not re.match(r"^https?://", current, re.I):
        return None
    return current
