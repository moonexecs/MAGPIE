"""
A tiny local web site for the Image Ripper tests (served on 127.0.0.1 only).

Pages:
  /            every kind of image source the quick scan must find (img, srcset, picture,
               lazy data-src, inline SVG + sprite, data: URI, style="", <style>, a stylesheet
               with @import, og:image, JSON-LD, icons + manifest, a link to a .jpg, a
               tracking pixel, the same bytes under two links, a WordPress-style resized copy)
  /js.html     images added by JavaScript after load (and one lazy image far down the page):
               the quick scan sees none of them, Deep scan finds them
  /challenge   a 403 "Just a moment..." bot-check page;  /login  a login wall
  /to-private  redirects to a private address;  /loop  redirects forever
  /big.png     says Content-Length: 40 MB;  /stream.png  sends 300 KB with no Content-Length
  /bomb.png    a gzip bomb (tiny compressed, huge decompressed)
  /echo.png    a PNG; remembers the request headers (Referer, Cookie) in site.seen
  /design.html the Design Ripper's page: CSS custom properties, a renamed web font
               ("font_0", a WOFF2 whose name table says Playfair Display), a self-hosted WOFF,
               a Google Fonts link (never fetched in the tests), a gradient, shadows, radii,
               @media breakpoints, an SVG logo, a hero picture, a WordPress generator, and one
               colour JavaScript applies after load (only Deep scan sees it)
Every response sets a cookie, so tests can check none is ever sent back.
"""
from __future__ import annotations

import gzip
import http.server
import struct
import threading
import zlib

import font_fixture as ff


def png(w: int, h: int, rgb=(200, 40, 40), salt: int = 0) -> bytes:
    """A solid-colour RGB PNG (salt changes the bytes without changing the look much)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    row = b"\x00" + bytes(rgb) * w
    raw = row * h
    if salt:
        raw = raw[:-1] + bytes([salt % 256])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


GIF_1x1 = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
SVG_LOGO = b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40" viewBox="0 0 120 40"><rect width="120" height="40" fill="#e8a23a"/></svg>'
DATA_PNG = png(40, 40, (10, 200, 10))

INDEX = """<!doctype html>
<html><head>
<title>Fixture shop</title>
<base href="/assets/">
<meta property="og:image" content="/assets/og.png">
<link rel="icon" href="/assets/favicon.png">
<link rel="manifest" href="/site.webmanifest">
<link rel="stylesheet" href="/css/main.css">
<style>.hero { background-image: url("hero.png"); }</style>
<script type="application/ld+json">{"@type": "Organization", "logo": "http://HOST/assets/ld-logo.png"}</script>
</head><body>
<img src="static.png" alt="A static photo">
<img src="small.png" srcset="small.png 1x, large.png 2x" alt="srcset">
<picture>
  <source srcset="pic-800.png 800w, pic-1600.png 1600w" type="image/png">
  <img src="pic-400.png" alt="picture">
</picture>
<img data-src="lazy-data.png" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" alt="lazy">
<div style="background: url('inline-bg.png') no-repeat"></div>
<img src="/wp-content/uploads/2024/sunset-300x200.png" alt="resized">
<img src="dupe-a.png"><img src="dupe-b.png">
<img src="pixel.gif" width="1" height="1">
<img src="not-really.png">
<img src="DATAURI">
<a href="/assets/poster.jpg">Download the poster</a>
<svg width="24" height="24" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="red"/></svg>
<svg style="display:none"><symbol id="i-a" viewBox="0 0 10 10"><rect width="10" height="10"/></symbol>
  <symbol id="i-b" viewBox="0 0 10 10"><circle cx="5" cy="5" r="5"/></symbol></svg>
<svg><use href="#i-a"/></svg>
</body></html>"""

JS_PAGE = """<!doctype html>
<html><head><title>Built by JavaScript</title></head><body style="margin:0">
<div id="app">Loading…</div>
<div style="height:4000px"></div>
<div id="bottom"></div>
<script>
  window.addEventListener("load", () => {
    const app = document.getElementById("app");
    app.innerHTML = "";
    const a = document.createElement("img"); a.src = "/assets/js1.png"; app.appendChild(a);
    const b = document.createElement("div"); b.style.cssText = "width:50px;height:50px;background-image:url(/assets/js2.png)";
    app.appendChild(b);
    const io = new IntersectionObserver((es) => es.forEach((e) => {
      if (e.isIntersecting) { const i = document.createElement("img"); i.src = "/assets/lazy.png";
                              document.getElementById("bottom").appendChild(i); io.disconnect(); }
    }));
    io.observe(document.getElementById("bottom"));
  });
</script>
</body></html>"""

CSS_MAIN = """@import url("more.css");
@font-face { font-family: X; src: url("/fonts/x.woff2"); }
.banner { background: #000 url(/assets/banner.png) center; }
.cursor { cursor: url(/assets/cursor.png), auto; }"""
CSS_MORE = ".deep { background-image: image-set(url('/assets/set-1x.png') 1x, url('/assets/set-2x.png') 2x); }"
MANIFEST = '{"name": "Fixture", "icons": [{"src": "/assets/icon-192.png", "sizes": "192x192"}, {"src": "/assets/icon-512.png", "sizes": "512x512"}]}'

DESIGN_PAGE = """<!doctype html>
<html lang="en"><head>
<title>Fixture Studio | Home</title>
<meta name="description" content="A small studio that only exists in the tests.">
<meta name="theme-color" content="#1e6fd9">
<meta name="generator" content="WordPress 6.5">
<meta property="og:site_name" content="Fixture Studio">
<link rel="icon" href="/assets/favicon.png">
<link rel="preconnect" href="https://fonts.gstatic.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;700&display=swap">
<link rel="stylesheet" href="/design/site.css">
<style>.note { color: #6b6b80; }</style>
</head><body>
<header class="site-header wrap"><a href="/" class="logo"><img src="/assets/logo.svg" alt="Fixture Studio"></a>
<nav><a href="/work">Work</a> <a href="/about">About</a></nav></header>
<main class="wrap">
<section class="hero"><h1>We make fixtures</h1><p class="note">Small, fast, made up.</p>
<img src="/assets/hero.png" alt="Our studio" width="1920" height="600"></section>
<h2>Selected work</h2><h3>Case studies</h3>
<p>Body text in the self-hosted sans. <a href="/more">Read more</a></p>
<div class="card" style="padding: 24px">A card</div>
<button class="btn">Get in touch</button>
<div id="promo" style="height: 300px">Promo</div>
</main>
<script>
  window.addEventListener("load", () => {
    const p = document.getElementById("promo");
    p.style.background = "#ff6600"; p.style.color = "#ffffff";
  });
</script>
</body></html>"""

DESIGN_CSS = """:root { --brand: #1e6fd9; --ink: #1a1a2e; --paper: #fdfbf7; --space-m: 24px; --radius: 8px; }
@font-face { font-family: "font_0"; src: url("/fonts/f0.woff2") format("woff2"); font-weight: 700;
             font-display: swap; }
@font-face { font-family: "Body Sans"; src: url("/fonts/body.woff") format("woff"); font-weight: 400; }
html { background: var(--paper); }
body { color: var(--ink); font: 16px/1.5 "Body Sans", Inter, sans-serif; margin: 0; }
h1 { font-family: font_0, Georgia, serif; font-size: 48px; line-height: 1.1; font-weight: 700; }
h2 { font-family: font_0, Georgia, serif; font-size: 38.4px; font-weight: 700; }
h3 { font-size: 30.72px; }
a { color: var(--brand); }
.btn { background: var(--brand); color: #fff; border-radius: var(--radius); padding: 12px 24px;
       box-shadow: 0 2px 8px rgba(0, 0, 0, .15); }
.card { border: 1px solid #e2e2e2; border-radius: 12px; box-shadow: 0 1px 3px rgba(0, 0, 0, .1); }
.hero { background: linear-gradient(135deg, #1e6fd9 0%, #8a2be2 100%); }
.wrap { max-width: 1200px; margin: 0 auto; }
@media (min-width: 768px) { .wrap { padding: 0 32px; } }
@media (max-width: 480px) { h1 { font-size: 32px; } }
"""

FONT_F0 = ff.woff2(ff.tables("Playfair Display", "Bold", 700))
FONT_BODY = ff.woff(ff.tables("Body Sans", "Regular", 400, extra={8: "Fixture Type Co", 9: "Someone"}))

CHALLENGE = b"""<!doctype html><html><head><title>Just a moment...</title></head><body>
<h1>Checking your browser before accessing the site.</h1>
<iframe src="https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x"></iframe></body></html>"""
LOGIN = b"""<!doctype html><html><head><title>Log in</title></head><body>
<form><input name="u"><input type="password" name="p"><button>Sign in</button></form></body></html>"""


def build_files(host: str) -> dict[str, tuple[int, str, bytes]]:
    """path -> (status, content type, body)."""
    f: dict[str, tuple[int, str, bytes]] = {}
    pngs = {
        "static": (640, 480), "small": (100, 100), "large": (200, 200), "pic-400": (400, 300),
        "pic-800": (800, 600), "pic-1600": (1600, 1200), "lazy-data": (300, 300), "inline-bg": (500, 100),
        "sunset": (1200, 800), "sunset-300x200": (300, 200), "hero": (1920, 600), "og": (1200, 630),
        "favicon": (32, 32), "ld-logo": (256, 256), "banner": (900, 200), "set-1x": (100, 50), "set-2x": (200, 100),
        "icon-192": (192, 192), "icon-512": (512, 512), "js1": (320, 200), "js2": (64, 64), "lazy": (400, 400),
        "echo": (50, 50), "cursor": (32, 32),
    }
    for i, (name, (w, h)) in enumerate(pngs.items()):
        f[f"/assets/{name}.png"] = (200, "image/png", png(w, h, (20 * i % 256, 90, 160), salt=i + 1))
    f["/wp-content/uploads/2024/sunset.png"] = f.pop("/assets/sunset.png")
    f["/wp-content/uploads/2024/sunset-300x200.png"] = f.pop("/assets/sunset-300x200.png")
    dupe = png(150, 150, (1, 2, 3))
    f["/assets/dupe-a.png"] = (200, "image/png", dupe)
    f["/assets/dupe-b.png"] = (200, "image/png", dupe)
    f["/assets/pixel.gif"] = (200, "image/gif", GIF_1x1)
    f["/assets/not-really.png"] = (200, "image/png", b"<html>not an image</html>")
    f["/assets/poster.jpg"] = (200, "image/jpeg", _jpeg())
    f["/assets/logo.svg"] = (200, "image/svg+xml", SVG_LOGO)
    import base64
    page = INDEX.replace("HOST", host).replace("DATAURI", "data:image/png;base64," + base64.b64encode(DATA_PNG).decode())
    f["/"] = (200, "text/html; charset=utf-8", page.encode())
    f["/js.html"] = (200, "text/html; charset=utf-8", JS_PAGE.encode())
    f["/css/main.css"] = (200, "text/css", CSS_MAIN.encode())
    f["/css/more.css"] = (200, "text/css", CSS_MORE.encode())
    f["/site.webmanifest"] = (200, "application/manifest+json", MANIFEST.encode())
    f["/challenge"] = (403, "text/html", CHALLENGE)
    f["/login"] = (200, "text/html", LOGIN)
    f["/image-link"] = (200, "image/png", png(77, 33))
    f["/design.html"] = (200, "text/html; charset=utf-8", DESIGN_PAGE.encode())
    f["/design/site.css"] = (200, "text/css", DESIGN_CSS.encode())
    f["/fonts/f0.woff2"] = (200, "font/woff2", FONT_F0)
    f["/fonts/body.woff"] = (200, "font/woff", FONT_BODY)
    f["/few.html"] = (200, "text/html", b"<html><head><title>Few</title></head><body><img src='/assets/static.png'></body></html>")
    return f


def _jpeg() -> bytes:
    """A minimal baseline JPEG header with an SOF0 of 640x360 (enough for sniff + dimensions)."""
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, 360, 640, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof + b"\xff\xd9"


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        site = self.server
        site.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
        path = self.path.split("?")[0]
        if path == "/to-private":
            return self._redirect("http://10.0.0.1/secret.png")
        if path == "/to-localhost":
            return self._redirect("http://localhost:%d/assets/static.png" % site.server_address[1])
        if path.startswith("/loop"):
            n = int(path[5:] or "0")
            return self._redirect(f"/loop{n + 1}")
        if path == "/hop":
            return self._redirect("/assets/static.png")
        if path == "/big.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(40 * 1024 * 1024))
            self.end_headers()
            self.wfile.write(b"\x89PNG\r\n\x1a\n")
            return
        if path == "/stream.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(png(10, 10)[:16])
            try:
                for _ in range(300):
                    self.wfile.write(b"\0" * 1024)
            except OSError:
                pass
            self.close_connection = True
            return
        if path == "/bomb.png":
            body = gzip.compress(b"\0" * (64 * 1024 * 1024), 9)
            return self._send(200, "image/png", body, {"Content-Encoding": "gzip"})
        if path in site.files:
            status, ctype, body = site.files[path]
            return self._send(status, ctype, body)
        self._send(404, "text/plain", b"not found")

    def _redirect(self, to: str):
        self._send(302, "text/plain", b"", {"Location": to})

    def _send(self, status, ctype, body, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "tracker=SHOULD-NOT-COME-BACK; Path=/")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


class Site:
    def __init__(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.srv.daemon_threads = True
        self.srv.seen = []
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.srv.files = build_files(f"127.0.0.1:{self.port}")
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def seen(self) -> list[tuple[str, dict[str, str]]]:
        return self.srv.seen

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
