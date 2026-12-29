"""
Image Ripper units: the SSRF guard (private / loopback / IPv6-mapped / decimal
and other odd IP spellings / redirect to a private address / DNS rebinding), the fetch caps
(per image, no Content-Length, gzip bomb, redirect limit, cookies never sent), magic-byte
sniffing + dimensions, the HTML / CSS / manifest parsers, full-size rules, wall detection,
file names; and the ScanManager against the local fixture site (image / total limits).

The guard is relaxed ONLY here, with monkeypatch (allow_local), never by a setting.
"""
from __future__ import annotations

import base64
import ipaddress
import struct
import time

import pytest

from ripper_site import Site, png

from magpie.ripper import fetch, fullsize, parse, sniff
from magpie.ripper.scan import Image, ScanManager, file_names, site_name, suggested_stem

_REAL_ALLOWED = fetch.ip_allowed


@pytest.fixture(scope="module")
def site():
    s = Site()
    yield s
    s.close()


@pytest.fixture
def allow_local(monkeypatch):
    """Treat 127.0.0.1 (the fixture site) as a public address, for this test only."""
    monkeypatch.setattr(fetch, "ip_allowed", lambda ip: str(ip) == "127.0.0.1" or _REAL_ALLOWED(ip))


# --- the address guard -------------------------------------------------------------------

@pytest.mark.parametrize("ip", [
    "127.0.0.1", "127.8.9.10", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.1.1",
    "0.0.0.0", "224.0.0.1", "255.255.255.255", "198.18.0.1", "::1", "::", "fe80::1", "fc00::1", "fd12::1",
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254", "64:ff9b::7f00:1", "2002:7f00:1::1",
    "2001:0:4136:e378:8000:63bf:f5ff:fffe", "::127.0.0.1", "ff02::1",
])
def test_private_and_odd_addresses_refused(ip):
    assert not fetch.ip_allowed(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["93.184.216.34", "1.1.1.1", "2606:4700:4700::1111", "::ffff:93.184.216.34"])
def test_public_addresses_allowed(ip):
    assert fetch.ip_allowed(ipaddress.ip_address(ip))


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://LOCALHOST./", "http://foo.localhost/", "http://printer.local/",
    "http://nas.lan/", "http://router.home.arpa/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
    "http://2130706433/", "http://0x7f000001/", "http://0177.0.0.1/", "http://127.1/", "http://0/",
    "http://[fe80::1%25eth0]/", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1:8080/x",
    "file:///C:/Windows/win.ini", "ftp://example.com/x.png", "javascript:alert(1)", "data:image/png;base64,AAAA",
    "http://user:pw@example.com/", "http://example.com@127.0.0.1/", "http://exa mple.com/", "", "http://",
    "http://example.com:99999/",
])
def test_check_url_refuses(url):
    with pytest.raises(fetch.BlockedURL):
        fetch.check_url(url)


def test_check_url_reasons_are_plain():
    with pytest.raises(fetch.BlockedURL) as e:
        fetch.check_url("http://localhost/")
    assert "public web sites" in e.value.message
    with pytest.raises(fetch.BlockedURL) as e:
        fetch.check_url("ftp://example.com/")
    assert "http://" in e.value.message


def test_a_name_resolving_to_private_is_refused(monkeypatch):
    """A public-looking name whose DNS answer includes a private address (any of them) is refused."""
    monkeypatch.setattr(fetch, "resolve", lambda host, port: ["93.184.216.34", "10.0.0.5"])
    with pytest.raises(fetch.BlockedURL) as e:
        fetch.check_url("https://evil.example/")
    assert "private address" in e.value.message


def test_rebinding_connects_to_the_checked_address(monkeypatch):
    """DNS rebinding: the first answer is public, later ones are 127.0.0.1. The connection
    goes to the address that was checked; the name is never resolved again."""
    answers = iter([["93.184.216.34"], ["127.0.0.1"], ["127.0.0.1"]])
    calls = []
    monkeypatch.setattr(fetch, "resolve", lambda host, port: calls.append(host) or next(answers))
    dialed = []

    def fake_connect(addr, timeout=None, *a, **k):
        dialed.append(addr)
        raise OSError("not really connecting")
    monkeypatch.setattr(fetch.socket, "create_connection", fake_connect)
    with pytest.raises(fetch.FetchError):
        fetch.fetch("http://rebind.example/a.png")
    assert dialed == [("93.184.216.34", 80)]
    assert calls == ["rebind.example"]


def test_https_keeps_the_name_for_tls(monkeypatch):
    """The pinned HTTPS connection dials the checked IP but verifies the certificate for the name."""
    c = fetch._PinnedHTTPS("example.com", 443, "93.184.216.34", 5)
    assert c.host == "example.com" and c._ip == "93.184.216.34"
    assert c._context.check_hostname and c._context.verify_mode.name == "CERT_REQUIRED"


def test_fixture_site_is_refused_without_the_test_relaxation(site):
    with pytest.raises(fetch.BlockedURL):
        fetch.fetch(site.base + "/assets/static.png")


# --- fetching (fixture site, guard relaxed by monkeypatch) --------------------------------

def test_fetch_follows_redirects_and_rechecks(site, allow_local):
    r = fetch.fetch(site.base + "/hop")
    assert r.status == 200 and r.url.endswith("/assets/static.png") and r.redirects
    with pytest.raises(fetch.BlockedURL):
        fetch.fetch(site.base + "/to-private")             # 302 -> http://10.0.0.1/...
    with pytest.raises(fetch.BlockedURL):
        fetch.fetch(site.base + "/to-localhost")           # 302 -> http://localhost:<port>/...
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(site.base + "/loop")
    assert "redirects" in e.value.message


def test_fetch_never_sends_cookies_and_sends_referer(site, allow_local):
    fetch.fetch(site.base + "/assets/echo.png", referer=site.base + "/")
    fetch.fetch(site.base + "/assets/echo.png", referer=site.base + "/")
    sent = [h for p, h in site.seen if p == "/assets/echo.png"]
    assert len(sent) >= 2
    assert all("cookie" not in h for h in sent)
    assert sent[-1]["referer"] == site.base + "/"


def test_fetch_caps(site, allow_local):
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(site.base + "/big.png", max_bytes=1 << 20)        # Content-Length says 40 MB
    assert "Too big" in e.value.message
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(site.base + "/stream.png", max_bytes=100 * 1024)  # no Content-Length, 300 KB
    assert "Too big" in e.value.message
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(site.base + "/bomb.png", max_bytes=1 << 20, compressed=True)   # 64 MB of zeros, gzipped
    assert "Too big" in e.value.message
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch(site.base + "/nope.png")
    assert e.value.status == 404


def test_fetch_honours_cancel(site, allow_local):
    import threading
    ev = threading.Event()
    ev.set()
    with pytest.raises(fetch.Cancelled):
        fetch.fetch(site.base + "/assets/static.png", cancel=ev)


# --- sniffing + dimensions --------------------------------------------------------------------

def _webp_vp8x(w, h):
    body = b"VP8X" + struct.pack("<I", 10) + b"\x00\x00\x00\x00" + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


def _webp_vp8l(w, h):
    bits = (w - 1) | ((h - 1) << 14)
    body = b"VP8L" + struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


def _avif(w, h):
    ftyp = struct.pack(">I", 20) + b"ftypavif" + b"\0\0\0\0" + b"avif"
    ispe = struct.pack(">I", 20) + b"ispe" + b"\0\0\0\0" + struct.pack(">II", w, h)
    return ftyp + b"\0" * 8 + ispe


def _bmp(w, h):
    return b"BM" + b"\0" * 12 + struct.pack("<IiiHH", 40, w, -h, 1, 24) + b"\0" * 24


def _ico(sizes):
    head = struct.pack("<HHH", 0, 1, len(sizes))
    for s in sizes:
        head += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, 0, 0)
    return head


def test_sniff_and_dimensions():
    from ripper_site import GIF_1x1, SVG_LOGO, _jpeg
    cases = [
        (png(123, 45), "png", (123, 45)),
        (_jpeg(), "jpg", (640, 360)),
        (GIF_1x1, "gif", (1, 1)),
        (_webp_vp8x(1000, 700), "webp", (1000, 700)),
        (_webp_vp8l(300, 200), "webp", (300, 200)),
        (_avif(1920, 1080), "avif", (1920, 1080)),
        (_bmp(64, 48), "bmp", (64, 48)),
        (_ico([16, 0, 48]), "ico", (256, 256)),            # 0 means 256 in an ICO directory
        (SVG_LOGO, "svg", (120, 40)),
        (b'<?xml version="1.0"?>\n<!-- hi --><svg viewBox="0 0 300 150"></svg>', "svg", (300, 150)),
        (b"II*\x00\x08\x00\x00\x00" + struct.pack("<H", 2) + struct.pack("<HHII", 256, 3, 1, 77)
         + struct.pack("<HHII", 257, 3, 1, 55) + b"\0\0\0\0", "tiff", (77, 55)),
    ]
    for data, kind, dims in cases:
        assert sniff.sniff(data) == kind, kind
        assert sniff.dimensions(kind, data) == dims, kind


@pytest.mark.parametrize("data", [b"", b"<html><body>hi</body></html>", b"GIF8", b"RIFF\0\0\0\0WAVE",
                                  b"%PDF-1.7", b"<svgfoo>", b"\x89PNG"])
def test_sniff_rejects_non_images(data):
    assert sniff.sniff(data) in (None,) or (data.startswith(b"\x89PNG") and sniff.dimensions("png", data) is None)


def test_animated_gif():
    frame = b"\x21\xf9\x04\x00\x00\x00\x00\x00\x2c" + b"\0" * 9 + b"\x02\x02D\x01\x00"
    data = b"GIF89a\x01\x00\x01\x00\x00\x00\x00" + frame + frame + b";"
    assert sniff.animated("gif", data)
    from ripper_site import GIF_1x1
    assert not sniff.animated("gif", GIF_1x1)


# --- parsing -------------------------------------------------------------------------------

def _urls(p):
    return {f.url.rsplit("/", 1)[-1]: f for f in p.found if f.url}


def test_parse_finds_every_source(site):
    html = site.srv.files["/"][2].decode()
    p = parse.parse_html(html, site.base + "/shop/")
    assert p.title == "Fixture shop"
    assert p.base == site.base + "/assets/"
    assert p.stylesheets == [site.base + "/css/main.css"]
    assert p.manifest == site.base + "/site.webmanifest" and p.icon_declared
    u = _urls(p)
    for name in ("static.png", "large.png", "pic-1600.png", "lazy-data.png", "inline-bg.png", "sunset-300x200.png",
                 "dupe-a.png", "dupe-b.png", "pixel.gif", "og.png", "favicon.png", "hero.png", "ld-logo.png",
                 "poster.jpg"):
        assert name in u, name
    assert u["static.png"].source == "img" and u["static.png"].alt == "A static photo"
    assert u["static.png"].url == site.base + "/assets/static.png"           # <base href> applied
    assert "small.png" not in u and any(o["url"].endswith("small.png") for o in u["large.png"].other_sizes)
    assert "pic-400.png" not in u and "pic-800.png" not in u                   # <picture>: the widest wins
    assert {o["url"].rsplit("/", 1)[-1] for o in u["pic-1600.png"].other_sizes} >= {"pic-800.png", "pic-400.png"}
    assert u["og.png"].source == "meta" and u["favicon.png"].source == "icon"
    assert u["hero.png"].source == "css" and u["inline-bg.png"].source == "css"
    assert u["poster.jpg"].source == "link" and u["ld-logo.png"].source == "meta"
    inline = [f for f in p.found if not f.url]
    svgs = [f for f in inline if f.source == "svg"]
    assert len(svgs) == 3                                                       # a circle + 2 sprite symbols
    assert all(b"xmlns=" in f.data for f in svgs)
    datas = [f for f in inline if f.source == "img"]
    assert any(sniff.sniff(f.data) == "png" for f in datas)                     # the data: URI <img>
    assert not any(f.url.startswith("data:") for f in p.found)


def test_parse_relative_urls_without_base():
    p = parse.parse_html('<img src="a.png"><img src="/b.png"><img src="//cdn.example/c.png"><img src="javascript:x">'
                         '<img src="">', "https://site.example/dir/page.html")
    assert [f.url for f in p.found] == ["https://site.example/dir/a.png", "https://site.example/b.png",
                                        "https://cdn.example/c.png"]


def test_srcset_parsing():
    s = parse.parse_srcset("a.jpg 480w, https://x.example/b,c.jpg 1080w, d.jpg 2x,e.jpg")
    assert s == [("a.jpg", "480w"), ("https://x.example/b,c.jpg", "1080w"), ("d.jpg", "2x"), ("e.jpg", "")]
    best, rest = parse.pick_largest(s)
    assert best == ("https://x.example/b,c.jpg", "1080w") and len(rest) == 3


def test_css_urls(site):
    css = site.srv.files["/css/main.css"][2].decode()
    urls, imports = parse.css_urls(css, site.base + "/css/main.css")
    assert imports == [site.base + "/css/more.css"]
    names = [u.rsplit("/", 1)[-1] for u, _ in urls]
    assert names == ["banner.png"]                     # no fonts, no cursors
    urls, _ = parse.css_urls(site.srv.files["/css/more.css"][2].decode(), site.base + "/css/more.css")
    assert {u.rsplit("/", 1)[-1] for u, _ in urls} == {"set-1x.png", "set-2x.png"}


def test_jsonld_and_manifest():
    ld = '{"@graph": [{"@type": "Organization", "logo": {"url": "https://a.example/logo.png"}}, {"image": ["https://a.example/1.jpg"]}]}'
    assert set(parse.jsonld_images(ld)) == {"https://a.example/logo.png", "https://a.example/1.jpg"}
    assert parse.jsonld_images("not json") == []
    icons = parse.manifest_icons('{"icons": [{"src": "i/192.png"}, {"src": "javascript:x"}]}', "https://a.example/m.json")
    assert icons == ["https://a.example/i/192.png"]


def test_data_uri_limits():
    ok = "data:image/png;base64," + base64.b64encode(png(4, 4)).decode()
    assert sniff.sniff(parse.decode_data_uri(ok)) == "png"
    assert parse.decode_data_uri("data:text/html;base64,PGgxPg==") is None
    assert parse.decode_data_uri("data:image/png;base64," + "A" * (3 * 1024 * 1024)) is None


def test_wall_detection(site):
    challenge = site.srv.files["/challenge"][2].decode()
    p = parse.parse_html(challenge, site.base + "/challenge")
    w = parse.detect_wall(p.title, challenge, ["https://challenges.cloudflare.com/x"])
    assert w and w["kind"] == "bot_check" and "doesn't solve" in w["reason"]
    assert parse.detect_wall("Log in", "Sign in to continue", [], passwords=1)["kind"] == "login"
    assert parse.detect_wall("My blog", "lots of text " * 300, [], passwords=1, images=20) is None
    assert parse.detect_wall("Fixture shop", "hello") is None


# --- full size ---------------------------------------------------------------------------------

@pytest.mark.parametrize("url, want", [
    ("https://a.example/wp-content/uploads/2024/05/sunset-300x200.jpg", "https://a.example/wp-content/uploads/2024/05/sunset.jpg"),
    ("https://cdn.shopify.com/s/files/1/products/shoe_400x400.jpg?v=1", "https://cdn.shopify.com/s/files/1/products/shoe.jpg?v=1"),
    ("https://a.example/_next/image?url=%2Fimg%2Fhero.png&w=640&q=75", "https://a.example/img/hero.png"),
    ("https://res.cloudinary.com/demo/image/upload/w_300,h_200,c_fill/sample.jpg", "https://res.cloudinary.com/demo/image/upload/sample.jpg"),
    ("https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Cat.jpg/220px-Cat.jpg", "https://upload.wikimedia.org/wikipedia/commons/a/ab/Cat.jpg"),
    ("https://pbs.twimg.com/media/ABC.jpg?name=small", "https://pbs.twimg.com/media/ABC.jpg?name=orig"),
    ("https://a.example/img/x.png?w=300&h=200", "https://a.example/img/x.png"),
    ("https://a.example/img/original.png", None),
    ("https://a.example/img/x.png?id=7&w=300", None),           # an id param: the query matters, leave it
])
def test_full_size_rules(url, want):
    assert fullsize.full_size(url) == want


# --- names ----------------------------------------------------------------------------------------

def test_site_and_file_names():
    assert site_name("https://www.Example.org/x") == "example.org"
    ims = [Image(order=0, id="a" * 12, url="https://s.example/img/Logo%20Big.png", source="img", kind="png"),
           Image(order=0, id="b" * 12, url="https://s.example/other/logo big.png", source="img", kind="png"),
           Image(order=0, id="c" * 12, url="https://s.example/image?id=3", source="img", kind="jpg"),
           Image(order=0, id="d" * 12, url="", source="svg", kind="svg"),
           Image(order=0, id="e" * 12, url="https://s.example/" + "ab" * 20 + ".webp", source="img", kind="webp"),
           Image(order=0, id="f" * 12, url="https://s.example/a/CON.png", source="img", kind="png"),
           Image(order=0, id="g" * 12, url="https://s.example/a/..%2F..%2Fevil.png", source="img", kind="png")]
    names = file_names(ims, "s.example", lambda im: {"jpg": "jpg"}.get(im.kind, im.kind))
    assert names[0] == "Logo Big.png" and names[1] == "logo big (2).png"
    assert names[2] == "s.example-1.jpg" and names[3] == "s.example-svg-2.svg" and names[4] == "s.example-3.webp"
    assert names[5].lower() != "con.png"
    assert "/" not in names[6] and "\\" not in names[6] and not names[6].startswith(".")
    assert suggested_stem(Image(order=0, id="h" * 12, url="https://s.example/photo.png", source="img")) == ""
    assert suggested_stem(Image(order=0, id="i" * 12, source="img", url="https://cdn.example/c5345490-57fd-4856-abd4-f49fb0ee0131_1782862037313.jpg")) == ""


# --- the scan manager against the fixture site ----------------------------------------------

def _manager(tmp_path, **ripper):
    events = []
    m = ScanManager(events.append, {"ripper": ripper}, cache_dir=tmp_path / "cache")
    return m, events


def _wait_scan(scan, timeout=30):
    end = time.monotonic() + timeout
    while scan.status == "running" and time.monotonic() < end:
        time.sleep(0.05)
    assert scan.status != "running", "scan didn't finish"
    return scan


def _by_name(scan):
    return {im.url.rsplit("/", 1)[-1]: im for im in scan.images if im.url}


def test_quick_scan_of_the_fixture(site, allow_local, tmp_path):
    site.seen.clear()
    m, events = _manager(tmp_path)
    scan = _wait_scan(m.start(site.base + "/"))
    assert scan.status == "done", scan.error
    assert scan.title == "Fixture shop"
    ims = _by_name(scan)
    for name in ("static.png", "large.png", "pic-1600.png", "hero.png", "banner.png", "set-2x.png", "icon-512.png",
                 "og.png", "ld-logo.png", "poster.jpg", "favicon.png"):
        assert ims[name].status == "done", (name, ims[name].error)
    assert "cursor.png" not in ims
    assert ims["static.png"].width == 640 and ims["static.png"].kind == "png"
    assert ims["sunset-300x200.png"].full_size and ims["sunset-300x200.png"].width == 1200   # the original was found
    assert ims["not-really.png"].status == "failed" and "Not a picture" in ims["not-really.png"].error
    dupes = [ims["dupe-a.png"].status, ims["dupe-b.png"].status]
    assert sorted(dupes) == ["done", "duplicate"]
    assert ims["pixel.gif"].width == 1                                        # tiny: the grid hides it by default
    svgs = [im for im in scan.images if im.source == "svg"]
    assert len(svgs) == 3 and all(im.status == "done" and im.kind == "svg" for im in svgs)
    # Everything is in the cache under opaque ids; the public view never has a path.
    done = [im for im in scan.images if im.status == "done"]
    assert all(im.path.parent == scan.dir and im.path.name.startswith(im.id) for im in done)
    pub = scan.public()
    assert "path" not in str(pub["images"][0].keys()) and all("\\" not in (i["src"] or "") for i in pub["images"])
    assert any(e["type"] == "ripper" for e in events)
    # Every image request carried the page as Referer and no cookie.
    img_reqs = [h for p, h in site.seen if p.startswith("/assets/") and p.endswith(".png")]
    assert img_reqs and all("cookie" not in h for h in img_reqs)
    assert all(h.get("referer") == site.base + "/" for h in img_reqs)
    m.close()
    assert not (tmp_path / "cache").exists()


def test_scan_limits(site, allow_local, tmp_path):
    m, _ = _manager(tmp_path, max_images=3)
    scan = _wait_scan(m.start(site.base + "/"))
    counted = [im for im in scan.images if not im.optional and im.status != "skipped"]
    assert len(counted) == 3 and "3 images" in scan.limit_hit
    assert any(im.status == "skipped" for im in scan.images)

    m, _ = _manager(tmp_path, max_total_mb=0.004)          # about 4 KB in all
    scan = _wait_scan(m.start(site.base + "/"))
    assert scan.total_bytes <= 0.004 * 1024 * 1024 and "MB" in scan.limit_hit
    assert any(im.status == "skipped" for im in scan.images)

    m, _ = _manager(tmp_path, max_image_mb=0.0005)         # 524 bytes per image
    scan = _wait_scan(m.start(site.base + "/"))
    big = _by_name(scan)["hero.png"]
    assert big.status == "failed" and "Too big" in big.error
    m.close()


def test_scan_walls_and_errors(site, allow_local, tmp_path):
    m, _ = _manager(tmp_path)
    s = _wait_scan(m.start(site.base + "/challenge"))
    assert s.wall and s.wall["kind"] == "bot_check" and not s.images
    s = _wait_scan(m.start(site.base + "/login"))
    assert s.wall and s.wall["kind"] == "login"
    s = _wait_scan(m.start(site.base + "/to-private"))
    assert s.status == "error" and "public web sites" in s.error
    s = _wait_scan(m.start(site.base + "/image-link"))          # the link is itself an image
    assert s.status == "done" and len(s.images) == 1 and s.images[0].width == 77
    with pytest.raises(fetch.BlockedURL):
        m.start("http://192.168.0.1/")
    m.close()


def test_scan_stop_delete_and_ids(site, allow_local, tmp_path):
    m, events = _manager(tmp_path)
    s = _wait_scan(m.start(site.base + "/"))
    im = next(i for i in s.images if i.status == "done")
    assert m.image(im.id) == (s, im)
    for bad in ("", "../../etc", "a" * 100, None, 5, im.id + "/x", "..%2f"):
        assert m.image(bad) is None
    assert not m.stop(s.id)                                      # already finished
    assert m.delete(s.id) and m.image(im.id) is None and not s.dir.exists()
    assert {"type": "ripper_removed", "id": s.id} in events
    assert not m.delete(s.id)
    # Only a few scans are kept: older ones are forgotten with their cache.
    scans = [_wait_scan(m.start(site.base + "/few.html")) for _ in range(4)]
    assert m.get(scans[0].id) is None and not scans[0].dir.exists() and m.get(scans[-1].id)
    m.close()


def test_wall_ignores_captcha_words_in_ad_frames():
    """example.org: an ad iframe whose query string carries 'recaptcha'/'turnstile' words is no bot check,
    and a reCAPTCHA badge on a full page isn't either; on a thin page a challenge frame is."""
    ad = "https://googleads.g.doubleclick.net/pagead/ads?client=x&url=https%3A%2F%2Fa.example%2Fturnstile&rc=recaptcha.net"
    assert not parse.challenge_frame(ad)
    assert parse.challenge_frame("https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b")
    assert parse.challenge_frame("https://www.google.com/recaptcha/api2/anchor?k=1")
    assert parse.challenge_frame("https://newassets.hcaptcha.com/captcha/v1/x")
    assert not parse.challenge_frame("https://www.google.com/maps/embed?q=recaptcha")
    badge = "https://www.google.com/recaptcha/api2/anchor?k=1"
    assert parse.detect_wall("Home - Example", "news " * 1000, [ad, badge], images=40) is None
    assert parse.detect_wall("Home", "Please wait", [badge], images=0)["kind"] == "bot_check"


def test_notes_and_quick_wall():
    from magpie.ripper.scan import deep_note, quick_wall
    mk = lambda st: Image(order=0, id="x" * 12, url="u", source="img", status=st)  # noqa: E731
    assert deep_note([mk("done"), mk("done"), mk("duplicate"), mk("failed")]) == \
        "Deep scan found 2 more images (and 1 other size of images already here)."
    assert deep_note([], "Collected") == "Collected nothing new."
    w = quick_wall({"kind": "bot_check", "reason": "x"})
    assert "Deep scan" in w["reason"] and "Browse it yourself" in w["reason"] and "doesn't solve" in w["reason"]
    assert quick_wall({"kind": "login", "reason": "y"}) == {"kind": "login", "reason": "y"}


def test_user_agent_is_honest():
    assert "MAGPIE" in fetch.USER_AGENT and "Chrome" not in fetch.USER_AGENT
