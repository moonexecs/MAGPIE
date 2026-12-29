"""
Who may talk to MAGPIE's local server: only MAGPIE's own window.

The server listens on 127.0.0.1 only, so other computers can't reach it. That
still leaves websites open in your normal browser, which could try to send
requests to http://127.0.0.1:<port>. Three checks stop them:

  1. Host header must be exactly 127.0.0.1:<port> or localhost:<port>.
     Stops "DNS rebinding" (evil.example resolving to 127.0.0.1).
  2. Origin header, when present, must be this server itself; and the
     browser's Sec-Fetch-Site header, when present, must not say "cross-site".
     Stops other pages from calling the API.
  3. A per-launch random token:
       - The launcher opens the window at /auth?t=<boot token>. That one-time
         token is swapped for a session cookie (HttpOnly, SameSite=Strict) and
         then becomes useless. A website can't read the cookie, and the browser
         won't send a SameSite=Strict cookie on requests from other sites.
       - Every page and media request needs the cookie (so <video> and hls.js
         requests are authenticated too).
       - /api/* calls ALSO need the token in the X-MAGPIE-Token header. The
         page learns it from a <meta> tag in index.html, which is only served
         to a request that already has the cookie.

Everything is checked in one small ASGI middleware, before any route runs.
"""
from __future__ import annotations

import hmac
import logging
import secrets
import threading
from http.cookies import SimpleCookie
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs

log = logging.getLogger("magpie.security")

COOKIE = "magpie_session"
HEADER = "x-magpie-token"

# Sent with every response. The page only loads its own files; images and media
# come through our own /preview proxy. The one outside exception is the
# YouTube IFrame player, the preview fallback for YouTube.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://www.youtube.com https://s.ytimg.com",
    "frame-src https://www.youtube-nocookie.com https://www.youtube.com",
    "img-src 'self' data: blob:",
    "media-src 'self' blob:",
    "connect-src 'self'",
    "worker-src 'self' blob:",
    "style-src 'self' 'unsafe-inline'",      # React style={{...}} attributes
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
])

SECURITY_HEADERS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    # Only our origin (never the path) is sent to the YouTube embed, which needs it.
    (b"referrer-policy", b"strict-origin"),
    (b"cross-origin-opener-policy", b"same-origin"),
]

ASGIApp = Callable[[dict, Callable, Callable], Awaitable[None]]


class Guard:
    """The per-launch secrets and the checks that use them."""

    def __init__(self, port: int):
        self.port = port
        self.boot_token = secrets.token_urlsafe(32)      # one-time, in the window URL
        self.session_token = secrets.token_urlsafe(32)   # cookie + API header
        self._boot_used = False
        self._lock = threading.Lock()
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{h}" for h in self.hosts}

    @property
    def window_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/auth?t={self.boot_token}"

    def use_boot_token(self, token: str) -> bool:
        """True exactly once, for the right token."""
        with self._lock:
            if self._boot_used or not hmac.compare_digest(token.encode(), self.boot_token.encode()):
                return False
            self._boot_used = True
            return True

    def is_session(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(token.encode(), self.session_token.encode())


def _headers(scope: dict) -> dict[str, str]:
    """Request headers as a dict (lower-case names; a repeated header keeps the first value)."""
    out: dict[str, str] = {}
    for k, v in scope.get("headers") or []:
        out.setdefault(k.decode("latin-1").lower(), v.decode("latin-1"))
    return out


def _cookie(headers: dict[str, str], name: str) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    try:
        c = SimpleCookie()
        c.load(raw)
    except Exception:
        return None
    m = c.get(name)
    return m.value if m else None


async def _send_simple(send: Callable, status: int, body: str, extra: list[tuple[bytes, bytes]] | None = None,
                       content_type: bytes = b"text/plain; charset=utf-8") -> None:
    data = body.encode("utf-8")
    headers = [(b"content-type", content_type), (b"content-length", str(len(data)).encode()),
               (b"cache-control", b"no-store"), *SECURITY_HEADERS, *(extra or [])]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


class GuardMiddleware:
    """ASGI middleware applying the checks above to every HTTP request."""

    def __init__(self, app: ASGIApp, guard: Guard):
        self.app = app
        self.guard = guard

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":            # no WebSockets
            return
        reason = self.check(scope)
        if reason:
            log.warning("refused %s %s: %s", scope.get("method"), scope.get("path"), reason)
            await _send_simple(send, 403, f"Forbidden: {reason}\n")
            return
        path = scope.get("path") or "/"
        if path == "/auth":
            await self._auth(scope, send)
            return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"] = list(message["headers"]) + SECURITY_HEADERS
            await send(message)

        await self.app(scope, receive, send_with_headers)

    def check(self, scope: dict) -> str | None:
        """None if the request may proceed, else a short reason (also used by the tests)."""
        h = _headers(scope)
        if h.get("host", "").lower() not in self.guard.hosts:
            return "wrong Host"
        origin = h.get("origin")
        if origin is not None and origin.lower() not in self.guard.origins:
            return "foreign Origin"
        if h.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return "cross-site request"
        path = scope.get("path") or "/"
        if path == "/auth":
            return None                               # checked in _auth (one-time token)
        if not self.guard.is_session(_cookie(h, COOKIE)):
            return "not opened from the MAGPIE window (missing session)"
        if path.startswith("/api/") and not self.guard.is_session(h.get(HEADER)):
            return "missing API token"
        return None

    async def _auth(self, scope: dict, send: Callable) -> None:
        if scope.get("method") != "GET":
            await _send_simple(send, 405, "Method not allowed\n")
            return
        qs = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
        token = (qs.get("t") or [""])[0]
        if not self.guard.use_boot_token(token):
            await _send_simple(send, 403, "Forbidden: this start link was already used or is wrong. "
                                          "Start MAGPIE again.\n")
            return
        log.info("window connected (start link used)")
        cookie = f"{COOKIE}={self.guard.session_token}; HttpOnly; SameSite=Strict; Path=/"
        # 303 to "/" so the token leaves the address bar (and history) at once.
        await _send_simple(send, 303, "", [(b"set-cookie", cookie.encode()), (b"location", b"/")])
