"""
Image Ripper endpoints against the real local server, with the REAL worker
(its data folder pointed at a temporary one) and the local fixture site (ripper_site.py):

  /api/ripper/scan (quick, deep added to a scan, blocked links), /api/ripper/<scan> GET/DELETE,
  /api/ripper/<scan>/stop, /ripper/<id> (sniffed type, SVG CSP, abuse ids, session needed),
  /api/ripper/raster/<id>, /api/ripper/download (Original / PNG / JPG, never overwriting,
  the job in the shared queue, the history entry with tool ripper), /api/ripper/copy,
  the Image Ripper settings; and Deep scan finding what the quick scan can't (JavaScript page).

The fetch guard is relaxed only by monkeypatch (allow_local) in these tests, never a setting.
"""
from __future__ import annotations

import json
import sys
import time

import pytest

from ripper_site import Site, png
from test_server import _wait, req  # noqa: F401

from magpie import config, desktop
from magpie.engine.tools import find_tools
from magpie.ripper import fetch, sniff

TOOLS = find_tools(None, None)
_REAL_ALLOWED = fetch.ip_allowed

WORKER = r"""
import pathlib, sys
from magpie import config
root = pathlib.Path(sys.argv[1])
config.DATA_DIR, config.TMP_DIR, config.LOG_DIR = root, root / "tmp", root / "logs"
config.YTDLP_CACHE_DIR, config.SETTINGS_FILE = root / "cache", root / "settings.json"
from magpie.worker import main
sys.exit(main())
"""

# The deep-scan child with the guard relaxed for 127.0.0.1 (the test site), like allow_local.
DEEP = ("import ipaddress, sys\n"
        "import magpie.ripper.fetch as f\n"
        "real = f.ip_allowed\n"
        "f.ip_allowed = lambda ip: str(ip) == '127.0.0.1' or real(ip)\n"
        "import magpie.ripper.deep as d\n"
        "sys.exit(d.main())\n")


@pytest.fixture(scope="module")
def site():
    s = Site()
    yield s
    s.close()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("ripdata")
    mp = pytest.MonkeyPatch()
    for name, sub in (("DATA_DIR", ""), ("TMP_DIR", "tmp"), ("LOG_DIR", "logs"), ("YTDLP_CACHE_DIR", "cache")):
        mp.setattr(config, name, tmp / sub if sub else tmp)
    mp.setattr(config, "SETTINGS_FILE", tmp / "settings.json")
    script = tmp / "worker.py"
    script.write_text(WORKER, encoding="utf-8")
    from magpie.__main__ import start_server
    srv, thread, guard, ctx = start_server(0, worker_command=[sys.executable, str(script), str(tmp)])
    ctx.settings["download_dir"] = str(tmp / "Downloads")
    ctx.ripper.deep_command = [sys.executable, "-c", DEEP]
    yield {"guard": guard, "ctx": ctx, "port": guard.port, "tmp": tmp}
    srv.should_exit = True
    thread.join(5)
    mp.undo()


@pytest.fixture(scope="module")
def session(server):
    g = server["guard"]
    status, headers, _ = req(server, "GET", f"/auth?t={g.boot_token}")
    assert status == 303
    pair = headers["set-cookie"].split(";")[0]
    return {"page": {"Cookie": pair}, "api": {"Cookie": pair, "X-MAGPIE-Token": g.session_token}}


@pytest.fixture
def allow_local(monkeypatch):
    monkeypatch.setattr(fetch, "ip_allowed", lambda ip: str(ip) == "127.0.0.1" or _REAL_ALLOWED(ip))


@pytest.fixture
def clipboard(monkeypatch):
    got = []
    monkeypatch.setattr(desktop, "copy_text", lambda t: got.append(("text", t)))
    monkeypatch.setattr(desktop, "copy_file", lambda p: got.append(("file", str(p))))
    return got


def api(server, session, path, body=None, method=None, raw=None, ctype=None):
    headers = dict(session["api"])
    if raw is not None:
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", server["port"], timeout=15)
        c.request(method or "POST", path, body=raw,
                  headers={"Host": f"127.0.0.1:{server['port']}", "Content-Type": ctype or "image/png", **headers})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data) if data else None
    status, _h, data = req(server, method or ("GET" if body is None else "POST"), path, body, headers=headers)
    try:
        return status, json.loads(data) if data else None
    except ValueError:
        return status, data


def scan_done(server, session, sid, timeout=60):
    def get():
        s = api(server, session, f"/api/ripper/{sid}")[1]["scan"]
        return s if s["status"] != "running" else None
    return _wait(get, timeout)


def wait_job(server, session, job_id):
    def get():
        jobs = api(server, session, "/api/jobs")[1]["jobs"]
        j = next((x for x in jobs if x["id"] == job_id), None)
        return j if j and j["status"] in ("done", "error", "cancelled") else None
    return _wait(get, 60)


def named(scan):
    """Images by the file name the page used (page_url; url is the full-size link when one was found)."""
    return {(i["page_url"] or i["url"]).rsplit("/", 1)[-1]: i for i in scan["images"] if i["page_url"] or i["url"]}


def csp_headers(server, session, path):
    """Every Content-Security-Policy header of a response (the browser enforces all of them)."""
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", server["port"], timeout=15)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{server['port']}", **session["page"]})
    r = c.getresponse()
    r.read()
    c.close()
    return [v for k, v in r.getheaders() if k.lower() == "content-security-policy"]


# --- refusals ------------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://127.0.0.1/", "localhost:8080", "http://[::1]/", "http://10.0.0.1/",
                                 "file:///C:/Windows/win.ini", "http://2130706433/", "http://192.168.1.1/admin"])
def test_scan_refuses_local_links(server, session, url):
    status, r = api(server, session, "/api/ripper/scan", {"url": url})
    assert status == 400 and r["error"]["code"] == "url", r


def test_fixture_site_refused_without_relaxation(server, session, site):
    status, r = api(server, session, "/api/ripper/scan", {"url": site.base + "/"})
    assert status == 400 and "public web sites" in r["error"]["message"]


def test_routes_need_the_token_and_session(server, session):
    for method, path in (("POST", "/api/ripper/scan"), ("GET", "/api/ripper/abc"), ("POST", "/api/ripper/download"),
                         ("POST", "/api/ripper/copy"), ("POST", "/api/ripper/raster/abcdefgh?w=100")):
        status, _h, _b = req(server, method, path, {"url": "https://example.com"} if method == "POST" else None,
                             headers=session["page"])                       # cookie, no token
        assert status == 403, path
    status, _h, _b = req(server, "GET", "/ripper/abcdefghijkl")             # no cookie at all
    assert status in (401, 403)


def test_bad_bodies(server, session):
    assert api(server, session, "/api/ripper/scan", {"url": "https://example.com", "mode": "evil"})[0] == 400
    assert api(server, session, "/api/ripper/scan", {"scan_id": "nope", "mode": "quick"})[0] == 400
    assert api(server, session, "/api/ripper/scan", {"scan_id": "nope", "mode": "deep"})[0] == 404
    assert api(server, session, "/api/ripper/nope")[0] == 404
    assert api(server, session, "/api/ripper/nope/stop", {})[0] == 404
    assert api(server, session, "/api/ripper/download", {"scan_id": "nope", "ids": ["x"]})[0] == 404
    assert api(server, session, "/api/ripper/copy", {"id": "../../x"})[0] == 404


def test_settings_validation(server, session):
    ok = {"max_image_mb": 50, "max_images": 1000, "max_total_mb": 2000, "full_size": False, "save_as": "png",
          "dest_mode": "site", "dest": None, "hide_tiny": False, "min_width": 300, "sort": "dims"}
    status, r = api(server, session, "/api/settings", {"ripper": ok})
    assert status == 200 and r["settings"]["ripper"] == ok
    for bad in ({"max_images": 1}, {"max_image_mb": 0}, {"max_total_mb": 10 ** 9}, {"save_as": "exe"},
                {"dest": "relative\\path"}, {"sort": 3}, "nope"):
        status, _r = api(server, session, "/api/settings", {"ripper": bad if isinstance(bad, str) else {**ok, **bad}})
        assert status == 400, bad
    api(server, session, "/api/settings", {"ripper": {**ok, "full_size": True, "max_image_mb": 25,
                                                      "max_images": 500, "max_total_mb": 1000}})


# --- a scan, its images, saving ---------------------------------------------------------------

@pytest.fixture(scope="module")
def scanned(server, session, site):
    mp = pytest.MonkeyPatch()
    mp.setattr(fetch, "ip_allowed", lambda ip: str(ip) == "127.0.0.1" or _REAL_ALLOWED(ip))
    status, r = api(server, session, "/api/ripper/scan", {"url": site.base + "/"})
    assert status == 200, r
    scan = scan_done(server, session, r["scan"]["id"])
    mp.undo()
    return scan


def test_scan_lists_images(scanned):
    assert scanned["status"] == "done" and scanned["title"] == "Fixture shop" and scanned["modes"] == ["quick"]
    ims = named(scanned)
    assert ims["static.png"]["status"] == "done" and ims["static.png"]["width"] == 640
    assert ims["static.png"]["src"] == f"/ripper/{ims['static.png']['id']}"
    assert ims["sunset-300x200.png"]["full_size"] and ims["sunset-300x200.png"]["page_url"].endswith("sunset-300x200.png")
    assert scanned["counts"]["loaded"] >= 20
    assert all("path" not in i for i in scanned["images"])


def test_image_route(server, session, scanned):
    ims = named(scanned)
    status, h, body = req(server, "GET", ims["static.png"]["src"], headers=session["page"])
    assert status == 200 and h["content-type"] == "image/png" and sniff.sniff(body) == "png"
    assert h["x-content-type-options"] == "nosniff"
    svg = next(i for i in scanned["images"] if i["source"] == "svg")
    status, h, body = req(server, "GET", svg["src"], headers=session["page"])
    assert status == 200 and h["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox" in csp_headers(server, session, svg["src"])
    failed = ims["not-really.png"]
    assert failed["src"] is None
    assert req(server, "GET", f"/ripper/{failed['id']}", headers=session["page"])[0] == 404
    for bad in ("/ripper/..%2F..%2Fsettings.json", "/ripper/x", "/ripper/" + "a" * 60, "/ripper/abcdefghijkl"):
        assert req(server, "GET", bad, headers=session["page"])[0] == 404, bad


def test_copy(server, session, scanned, clipboard):
    ims = named(scanned)
    assert api(server, session, "/api/ripper/copy", {"id": ims["static.png"]["id"], "what": "url"})[0] == 200
    assert api(server, session, "/api/ripper/copy", {"id": ims["static.png"]["id"], "what": "file"})[0] == 200
    svg = next(i for i in scanned["images"] if i["source"] == "svg")
    status, r = api(server, session, "/api/ripper/copy", {"id": svg["id"], "what": "url"})
    assert status == 400 and "inline" in r["error"]["message"]
    assert clipboard[0] == ("text", ims["static.png"]["url"]) and clipboard[1][0] == "file"
    assert clipboard[1][1].endswith(".png") and "ripper" in clipboard[1][1]


def test_download_originals_never_overwrite(server, session, scanned):
    ims = named(scanned)
    ids = [ims[n]["id"] for n in ("static.png", "poster.jpg", "sunset-300x200.png")]
    body = {"scan_id": scanned["id"], "ids": ids, "save_as": "original", "dest_mode": "site"}
    status, r = api(server, session, "/api/ripper/download", body)
    assert status == 200, r
    dest = server["tmp"] / "Downloads" / "Images" / "127.0.0.1"
    assert r["dest"] == str(dest) and r["job"]["tool"] == "ripper" and r["job"]["count"] == 3
    j = wait_job(server, session, r["job"]["id"])
    assert j["status"] == "done", j
    names = sorted(p.name for p in dest.iterdir())
    assert names == ["poster.jpg", "static.png", "sunset.png"]            # the full-size one is named as such
    assert (dest / "static.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert j["size"] == sum(p.stat().st_size for p in dest.iterdir())     # the whole save, not the first file
    r2 = api(server, session, "/api/ripper/download", body)[1]
    assert wait_job(server, session, r2["job"]["id"])["status"] == "done"
    assert sorted(p.name for p in dest.iterdir()) == ["poster (2).jpg", "poster.jpg", "static (2).png",
                                                      "static.png", "sunset (2).png", "sunset.png"]
    hist = api(server, session, "/api/history?tool=ripper")[1]["entries"]
    e = hist[0]
    assert e["tool"] == "ripper" and e["url"] == scanned["final_url"] and e["exists"] and e["dest"] == str(dest)
    assert e["options"]["count"] == 3 and e["options"]["save_as"] == "original" and e["preset"] == "original"


def test_download_into_a_folder_as_jpg(server, session, scanned, tmp_path):
    if not (TOOLS.ffmpeg and TOOLS.ffprobe):
        pytest.skip("FFmpeg not found")
    ims = named(scanned)
    body = {"scan_id": scanned["id"], "ids": [ims["static.png"]["id"], ims["pixel.gif"]["id"]], "save_as": "jpg",
            "dest_mode": "folder", "dest": str(tmp_path)}
    status, r = api(server, session, "/api/ripper/download", body)
    assert status == 200, r
    j = wait_job(server, session, r["job"]["id"])
    assert j["status"] == "done", j
    out = sorted(tmp_path.iterdir())
    assert [p.name for p in out] == ["pixel.jpg", "static.jpg"]
    assert all(sniff.sniff(p.read_bytes()) == "jpg" for p in out)
    assert sniff.dimensions("jpg", (tmp_path / "static.jpg").read_bytes()) == (640, 480)
    s = api(server, session, "/api/settings")
    assert str(tmp_path) in (server["ctx"].settings.get("recent_dirs") or [])


def test_svg_as_png_needs_the_drawing(server, session, scanned, tmp_path):
    svg = next(i for i in scanned["images"] if i["source"] == "svg")
    body = {"scan_id": scanned["id"], "ids": [svg["id"]], "save_as": "png", "dest_mode": "folder", "dest": str(tmp_path)}
    status, r = api(server, session, "/api/ripper/download", body)
    assert status == 409 and r["error"]["code"] == "svg_not_drawn"
    want = json.loads(r["error"]["detail"])
    assert want == [{"id": svg["id"], "width": 1024}]                     # a 24 px icon is drawn at 1024
    drawing = png(1024, 1024)
    assert api(server, session, f"/api/ripper/raster/{svg['id']}?w=1024", raw=drawing, ctype="text/plain")[0] == 415
    assert api(server, session, f"/api/ripper/raster/{svg['id']}?w=5", raw=drawing)[0] == 400
    assert api(server, session, f"/api/ripper/raster/{svg['id']}?w=512", raw=drawing)[0] == 400    # width mismatch
    assert api(server, session, f"/api/ripper/raster/{svg['id']}?w=1024", raw=b"not a png")[0] == 400
    assert api(server, session, "/api/ripper/raster/zzzzzzzzzzzz?w=1024", raw=drawing)[0] == 400
    assert api(server, session, f"/api/ripper/raster/{svg['id']}?w=1024", raw=drawing)[0] == 200
    status, r = api(server, session, "/api/ripper/download", body)
    assert status == 200, r
    assert wait_job(server, session, r["job"]["id"])["status"] == "done"
    out = list(tmp_path.iterdir())
    assert len(out) == 1 and out[0].suffix == ".png" and sniff.dimensions("png", out[0].read_bytes()) == (1024, 1024)


def test_delete_scan_removes_images(server, session, site, allow_local):
    status, r = api(server, session, "/api/ripper/scan", {"url": site.base + "/few.html"})
    s = scan_done(server, session, r["scan"]["id"])
    src = s["images"][0]["src"]
    assert req(server, "GET", src, headers=session["page"])[0] == 200
    assert api(server, session, f"/api/ripper/{s['id']}", method="DELETE")[1]["ok"]
    assert req(server, "GET", src, headers=session["page"])[0] == 404
    assert api(server, session, f"/api/ripper/{s['id']}")[0] == 404


def test_wall_is_reported(server, session, site, allow_local):
    r = api(server, session, "/api/ripper/scan", {"url": site.base + "/challenge"})[1]
    s = scan_done(server, session, r["scan"]["id"])
    assert s["wall"]["kind"] == "bot_check" and not s["images"]


# --- deep scan ----------------------------------------------------------------------------------

def _webview_ok() -> bool:
    try:
        import webview  # noqa: F401
    except ImportError:
        return False
    return sys.platform == "win32"


@pytest.mark.skipif(not _webview_ok(), reason="pywebview / WebView2 not available")
def test_deep_scan_finds_what_quick_misses(server, session, site, allow_local):
    r = api(server, session, "/api/ripper/scan", {"url": site.base + "/js.html"})[1]
    quick = scan_done(server, session, r["scan"]["id"])
    assert quick["status"] == "done"
    found = {n for n, i in named(quick).items() if not i["optional"]}
    assert not found & {"js1.png", "js2.png", "lazy.png"}                 # the quick scan sees none of them
    status, r = api(server, session, "/api/ripper/scan", {"scan_id": quick["id"], "mode": "deep"})
    assert status == 200, r
    busy = api(server, session, "/api/ripper/scan", {"scan_id": quick["id"], "mode": "deep"})
    assert busy[0] == 409
    t0 = time.monotonic()
    deep = scan_done(server, session, quick["id"], timeout=120)
    assert deep["status"] == "done", deep
    assert deep["modes"] == ["quick", "deep"]
    ims = named(deep)
    for n in ("js1.png", "js2.png", "lazy.png"):                           # JS-added, CSS-from-JS, lazy (scrolled to)
        assert ims[n]["status"] == "done" and ims[n]["deep"], n
    assert ims["js2.png"]["source"] == "css" and ims["lazy.png"]["width"] == 400
    assert "Deep scan found 3 more" in deep["note"]
    assert time.monotonic() - t0 < 90


@pytest.mark.skipif(not _webview_ok(), reason="pywebview / WebView2 not available")
def test_deep_scan_refuses_local_pages_without_relaxation(server, session, site, monkeypatch):
    """The deep child checks the link itself too: with the real guard it refuses 127.0.0.1."""
    monkeypatch.setattr(server["ctx"].ripper, "deep_command", None)
    monkeypatch.setattr(fetch, "ip_allowed", lambda ip: str(ip) == "127.0.0.1" or _REAL_ALLOWED(ip))
    r = api(server, session, "/api/ripper/scan", {"url": site.base + "/js.html", "mode": "deep"})[1]
    s = scan_done(server, session, r["scan"]["id"], timeout=90)
    assert not [i for i in s["images"] if i["deep"]]
    assert s["error"] or s["note"]


# --- browse it yourself -------------------------------------------------------------------------

BROWSE_DEEP = DEEP.replace("import magpie.ripper.deep as d\n",
                           "import magpie.ripper.deep as d\nd.BROWSE_INVISIBLE = True\n")


@pytest.mark.skipif(not _webview_ok(), reason="pywebview / WebView2 not available")
def test_browse_window_collect_and_close(server, session, site, allow_local, monkeypatch):
    monkeypatch.setattr(server["ctx"].ripper, "deep_command", [sys.executable, "-c", BROWSE_DEEP])
    status, r = api(server, session, "/api/ripper/scan", {"url": site.base + "/js.html", "mode": "browse"})
    assert status == 200, r
    sid = r["scan"]["id"]

    def phase(want):
        s = api(server, session, f"/api/ripper/{sid}")[1]["scan"]
        return s if s["phase"] == want and "Opening" not in s["note"] else None
    s = _wait(lambda: phase("browse"), 60)
    assert s["status"] == "running" and s["modes"] == ["browse"]
    assert api(server, session, "/api/ripper/scan", {"scan_id": sid, "mode": "deep"})[0] == 409     # busy
    time.sleep(1.5)                                       # the page's own script adds its images after load
    assert api(server, session, f"/api/ripper/{sid}/collect", {})[1]["ok"]
    s = _wait(lambda: (lambda x: x if "Collected" in x["note"] else None)(
        api(server, session, f"/api/ripper/{sid}")[1]["scan"]), 60)
    ims = named(s)
    assert ims["js1.png"]["status"] == "done" and ims["js2.png"]["status"] == "done"
    assert s["status"] == "running"                        # the window stays open: collect again or close
    assert api(server, session, f"/api/ripper/{sid}/stop", {})[1]["ok"]              # = Close window
    s = scan_done(server, session, sid, timeout=30)
    assert s["status"] == "done" and ims["js1.png"]["id"] in {i["id"] for i in s["images"]}
    assert api(server, session, f"/api/ripper/{sid}/collect", {})[0] == 409         # closed


def test_browse_refusals(server, session):
    status, r = api(server, session, "/api/ripper/scan", {"url": "http://127.0.0.1/", "mode": "browse"})
    assert status == 400 and r["error"]["code"] == "url"
    assert api(server, session, "/api/ripper/scan", {"scan_id": "nope", "mode": "browse"})[0] == 404
    assert api(server, session, "/api/ripper/nope/collect", {})[0] == 404
