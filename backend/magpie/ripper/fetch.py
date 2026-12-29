"""
The Image Ripper's fetcher: the only code in MAGPIE that downloads from arbitrary
web sites, so it is careful ("SSRF guard").

Rules for every request, and again for every redirect:
  - http:// and https:// only; no user:password@ in the link
  - the host name is resolved here and EVERY address it gives must be a public
    internet address: loopback (127.x, ::1), private LAN (10.x, 192.168.x, ...),
    link-local (169.254.x, fe80::), multicast, reserved, carrier-grade NAT, and
    IPv6 forms that wrap those (::ffff:127.0.0.1, 6to4, Teredo, NAT64) are refused.
    Odd spellings of an address ("2130706433", "0x7f.1") are resolved by Windows
    to the real address first, so they are refused the same way.
  - we then connect to the address we checked (not to the name again), with the
    TLS certificate checked for the name and the Host header set to it. So a DNS
    answer that changes between "check" and "connect" (DNS rebinding) can't send
    us into the LAN.
  - at most 5 redirects, each checked like the first link
  - limits: 15 s per request (connect + whole body), a byte limit per response,
    a cancel flag (the Stop button)
  - no cookies are ever sent or kept; Referer = the page the user pasted

Tests relax the address check ONLY by monkeypatching `ip_allowed` (their fixture
site runs on 127.0.0.1). There is deliberately no setting for it.
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urljoin, urlsplit

# An honest User-Agent: MAGPIE doesn't pretend to be a browser (some sites drop clients that claim to be
# Chrome without Chrome's TLS handshake, and pretending would be getting around their checks).
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; compatible; MAGPIE/1.0; image saver)"
ACCEPT_HTML = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
ACCEPT_IMAGE = "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"
ACCEPT_CSS = "text/css,*/*;q=0.1"

TIMEOUT = 15.0
MAX_REDIRECTS = 5
MAX_URL = 8000
CHUNK = 64 * 1024
REDIRECTS = (301, 302, 303, 307, 308)

# Names that are never on the public internet (refused before any DNS lookup).
_LOCAL_NAMES = ("localhost", ".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet", ".corp")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

_tls = ssl.create_default_context()           # Windows' certificate store; hostname checked


class BlockedURL(Exception):
    """The link isn't allowed (not http(s), not public, ...). `message` is shown to the user."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class FetchError(Exception):
    """The request failed. `message` is plain English; `status` the HTTP status (or None)."""

    def __init__(self, message: str, status: int | None = None, headers: dict[str, str] | None = None,
                 body: bytes = b""):
        super().__init__(message)
        self.message, self.status, self.headers, self.body = message, status, headers or {}, body


class Cancelled(Exception):
    pass


@dataclass
class Response:
    url: str                                   # the final URL (after redirects)
    status: int
    headers: dict[str, str]                    # lower-case names
    body: bytes
    redirects: list[str] = field(default_factory=list)

    @property
    def content_type(self) -> str:
        return (self.headers.get("content-type") or "").split(";")[0].strip().lower()

    def text(self) -> str:
        """The body as text, using the charset from the header (UTF-8 by default)."""
        ct = self.headers.get("content-type") or ""
        charset = "utf-8"
        for part in ct.split(";")[1:]:
            k, _, v = part.strip().partition("=")
            if k.lower() == "charset" and v:
                charset = v.strip("\"' ")
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# address checks


def _embedded_v4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address hidden inside an IPv6 one (mapped, 6to4, Teredo, NAT64, compatible)."""
    if ip.ipv4_mapped:
        return ip.ipv4_mapped
    if ip.sixtofour:
        return ip.sixtofour
    if ip.teredo:
        return ip.teredo[1]
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if int(ip) >> 32 == 0 and int(ip) > 1:        # deprecated "::a.b.c.d"
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def ip_allowed(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for a public internet address (tests monkeypatch this, nothing else does)."""
    if isinstance(ip, ipaddress.IPv6Address):
        inner = _embedded_v4(ip)
        if inner is not None and not ip_allowed(inner):
            return False
        if ip.scope_id:
            return False
    if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved \
            or ip.is_unspecified:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"):
        return False                               # carrier-grade NAT (shared address space)
    return bool(ip.is_global)


def resolve(host: str, port: int) -> list[str]:
    """Every address the name resolves to (IPv4 and IPv6). Tests may swap this to fake DNS."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    out: list[str] = []
    for fam, _t, _p, _c, addr in infos:
        if fam in (socket.AF_INET, socket.AF_INET6) and addr[0] not in out:
            out.append(addr[0])
    return out


@dataclass
class Target:
    scheme: str
    host: str          # IDNA (ASCII) host name or the address itself
    port: int
    path: str          # path + query, never empty
    ips: list[str]


def check_url(url: str) -> Target:
    """Validate a link and resolve its host. Raises BlockedURL with a plain reason."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        raise BlockedURL("That link is empty or too long.")
    if any(ord(c) < 33 for c in url):
        raise BlockedURL("That link has spaces or control characters in it.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise BlockedURL("That link isn't valid.") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise BlockedURL("Only http:// and https:// links can be scanned.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise BlockedURL("Links with a user name or password in them aren't fetched.")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise BlockedURL("That link has no site name.")
    try:
        host_ascii = host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        if not host.isascii():
            raise BlockedURL("That link's site name isn't valid.") from None
        host_ascii = host.lower()
    if host_ascii == "localhost" or any(host_ascii.endswith(s) for s in _LOCAL_NAMES[1:]):
        raise BlockedURL("MAGPIE only fetches from public web sites, not from this computer or your network.")
    port = port or (443 if scheme == "https" else 80)
    if not 0 < port < 65536:
        raise BlockedURL("That link's port isn't valid.")
    try:
        ips = resolve(host_ascii, port)
    except (OSError, UnicodeError):
        raise BlockedURL(f"Couldn't find the site {host_ascii} (check the link or your connection).") from None
    if not ips:
        raise BlockedURL(f"Couldn't find the site {host_ascii}.")
    for a in ips:
        try:
            ip = ipaddress.ip_address(a.split("%")[0])
        except ValueError:
            raise BlockedURL("That site's address isn't valid.") from None
        if "%" in a or not ip_allowed(ip):
            raise BlockedURL("MAGPIE only fetches from public web sites, not from this computer or your network "
                             f"({host_ascii} points to a private address).")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return Target(scheme, host_ascii, port, path, ips)


# ---------------------------------------------------------------------------
# connections pinned to the checked address


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout, context=_tls)
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def _open(t: Target, timeout: float) -> http.client.HTTPConnection:
    cls = _PinnedHTTPS if t.scheme == "https" else _PinnedHTTP
    last: Exception | None = None
    for ip in t.ips:
        conn = cls(t.host, t.port, ip, timeout)
        try:
            conn.connect()
            return conn
        except OSError as e:          # try the site's next address
            last = e
            conn.close()
    raise last or OSError("no address")


def _decoder(encoding: str):
    enc = (encoding or "").strip().lower()
    if enc in ("", "identity"):
        return None
    if enc in ("gzip", "x-gzip"):
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    if enc == "deflate":
        return zlib.decompressobj()
    raise FetchError(f"The site sent an encoding MAGPIE can't read ({enc}).")


def _read(resp: http.client.HTTPResponse, max_bytes: int, deadline: float, cancel: threading.Event | None,
          encoding: str) -> bytes:
    """The body, stopping at max_bytes (also after decompression), the deadline or a cancel."""
    dec = _decoder(encoding)
    out = bytearray()
    raw_total = 0
    while True:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if time.monotonic() > deadline:
            raise FetchError("The site took too long (15 s).")
        chunk = resp.read1(CHUNK) if hasattr(resp, "read1") else resp.read(CHUNK)
        if not chunk:
            break
        raw_total += len(chunk)
        if raw_total > max_bytes:
            raise FetchError(f"Too big (over {max_bytes // (1024 * 1024) or 1} MB).")
        if dec is not None:
            try:
                chunk = dec.decompress(chunk, max_bytes + 1 - len(out))
            except zlib.error:
                raise FetchError("The site sent a broken compressed file.") from None
        out += chunk
        if len(out) > max_bytes:
            raise FetchError(f"Too big (over {max_bytes // (1024 * 1024) or 1} MB).")
    return bytes(out)


def fetch(url: str, *, referer: str | None = None, accept: str = ACCEPT_IMAGE, max_bytes: int = 25 << 20,
          timeout: float = TIMEOUT, cancel: threading.Event | None = None, compressed: bool = False,
          on_headers: Callable[[int, dict[str, str]], None] | None = None) -> Response:
    """
    GET one URL with every rule above. Returns the final Response for status 200;
    raises BlockedURL (not allowed), FetchError (failed / not 200) or Cancelled.
    `compressed` asks for gzip (pages and stylesheets; images are never compressed).
    """
    redirects: list[str] = []
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        t = check_url(current)
        deadline = time.monotonic() + timeout
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate" if compressed else "identity",
            "Connection": "close",
        }
        if referer:
            headers["Referer"] = referer
        try:
            conn = _open(t, timeout)
        except socket.timeout:
            raise FetchError("The site didn't answer (15 s).") from None
        except ssl.SSLError as e:
            raise FetchError(f"The site's secure connection failed ({e.reason or 'TLS error'}).") from None
        except OSError:
            raise FetchError("Couldn't connect to the site.") from None
        try:
            conn.request("GET", t.path, headers=headers)
            resp = conn.getresponse()
            rh = {k.lower(): v for k, v in resp.getheaders()}
            status = resp.status
            if status in REDIRECTS and rh.get("location"):
                redirects.append(current)
                current = urljoin(current, rh["location"].strip())
                continue
            if on_headers:
                on_headers(status, rh)
            cl = rh.get("content-length")
            if cl and cl.isdigit() and int(cl) > max_bytes:
                raise FetchError(f"Too big ({int(cl) / 1e6:.1f} MB; the limit is {max_bytes / 1e6:.0f} MB).",
                                 status, rh)
            if status != 200:
                # A little of the body helps recognise bot-check pages; never more than 256 KB.
                body = b""
                try:
                    body = _read(resp, min(max_bytes, 256 * 1024), deadline, cancel,
                                 rh.get("content-encoding", ""))
                except (FetchError, OSError, http.client.HTTPException):
                    pass
                raise FetchError(_status_text(status), status, rh, body)
            body = _read(resp, max_bytes, deadline, cancel, rh.get("content-encoding", ""))
            return Response(current, status, rh, body, redirects)
        except socket.timeout:
            raise FetchError("The site took too long (15 s).") from None
        except ssl.SSLError as e:
            raise FetchError(f"The site's secure connection failed ({e.reason or 'TLS error'}).") from None
        except (http.client.HTTPException, OSError) as e:
            raise FetchError(f"The connection broke ({type(e).__name__}).") from None
        finally:
            conn.close()
    raise FetchError(f"Too many redirects (more than {MAX_REDIRECTS}).")


def _status_text(status: int) -> str:
    return {
        401: "The site wants a login (401).",
        403: "The site refused it (403). Some sites only show images to their own pages or to logged-in users.",
        404: "Not found on the site (404).",
        410: "Gone from the site (410).",
        429: "The site says too many requests (429). Try again later.",
    }.get(status, f"The site answered {status}." if status < 500 else f"The site had an error ({status}).")
