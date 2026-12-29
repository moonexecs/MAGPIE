"""
Design Ripper endpoints against the real local server, with the REAL worker and
the local fixture site (ripper_site.py, /design.html):

  /api/design/scan (quick; deep added to a scan; blocked links), /api/design/<scan> GET/DELETE,
  /design/img/<id> (brand images of design scans only), /api/design/font/<id> (preview bytes),
  /api/design/<scan>/png, /api/design/export (the job, the files, never overwriting, history
  with tool design), /api/design/open-font (the server's own link only), /api/design/copy,
  the design settings, and the Image Ripper's routes refusing design scans (and back).

The fetch guard is relaxed for 127.0.0.1 ONLY here (no fallback to the real rule), so the
page's Google Fonts stylesheet is refused like any link MAGPIE may not fetch: the tests never
go online, and the family still comes from the link itself.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from ripper_site import FONT_F0
from test_ripper_server import (_webview_ok, api, clipboard, csp_headers, server, session, site,  # noqa: F401
                                wait_job)
from test_server import _wait

from magpie import desktop
from magpie.design import export as dexport
from magpie.ripper import fetch


def design_done(server, session, sid, timeout=60):
    def get():
        s = api(server, session, f"/api/design/{sid}")[1]["scan"]
        return s if s["status"] != "running" else None
    return _wait(get, timeout)


@pytest.fixture
def only_local(monkeypatch):
    monkeypatch.setattr(fetch, "ip_allowed", lambda ip: str(ip) == "127.0.0.1")


@pytest.fixture(scope="module")
def designed(server, session, site):
    mp = pytest.MonkeyPatch()
    mp.setattr(fetch, "ip_allowed", lambda ip: str(ip) == "127.0.0.1")
    status, r = api(server, session, "/api/design/scan", {"url": site.base + "/design.html"})
    assert status == 200, r
    assert r["scan"]["kind"] == "design"
    s = design_done(server, session, r["scan"]["id"])
    mp.undo()
    assert s["status"] == "done", s
    return s


def by_hex(rep):
    return {c["hex"].lower(): c for c in rep["palette"]["colors"]}


# --- refusals ------------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://10.0.0.1/", "file:///C:/Windows/win.ini"])
def test_scan_refuses_local_links(server, session, url):
    status, r = api(server, session, "/api/design/scan", {"url": url})
    assert status == 400 and r["error"]["code"] == "url", r


def test_routes_need_the_token(server, session):
    from test_server import req
    for method, path in (("POST", "/api/design/scan"), ("GET", "/api/design/abc"), ("POST", "/api/design/export"),
                         ("GET", "/api/design/font/abc"), ("POST", "/api/design/open-font"),
                         ("POST", "/api/design/copy")):
        status, _h, _b = req(server, method, path, {} if method == "POST" else None, headers=session["page"])
        assert status == 403, path
    status, _h, _b = req(server, "GET", "/design/img/abcdefghijkl")             # no cookie at all
    assert status in (401, 403)


def test_bad_bodies(server, session):
    assert api(server, session, "/api/design/scan", {"url": "https://example.com", "mode": "evil"})[0] == 400
    assert api(server, session, "/api/design/scan", {"scan_id": "nope", "mode": "quick"})[0] == 400
    assert api(server, session, "/api/design/scan", {"scan_id": "nope", "mode": "deep"})[0] == 404
    assert api(server, session, "/api/design/nope")[0] == 404
    assert api(server, session, "/api/design/nope/stop", {})[0] == 404
    assert api(server, session, "/api/design/nope/collect", {})[0] == 404
    assert api(server, session, "/api/design/export", {"scan_id": "nope", "formats": ["css"]})[0] == 404
    assert api(server, session, "/api/design/font/../../x")[0] == 404
    assert api(server, session, "/api/design/font/" + "a" * 80)[0] == 404


def test_settings_validation(server, session):
    ok = {"formats": ["ase", "gpl", "txt"], "dest_mode": "folder", "dest": "D:\\Palettes", "font_preview": False}
    status, r = api(server, session, "/api/settings", {"design": ok})
    assert status == 200 and r["settings"]["design"] == ok
    for bad in ({"formats": ["exe"]}, {"formats": "css"}, {"dest_mode": "next"}, {"dest": "relative"},
                {"font_preview": "yes"}, "nope"):
        status, _r = api(server, session, "/api/settings", {"design": bad if isinstance(bad, str) else {**ok, **bad}})
        assert status == 400, bad
    assert api(server, session, "/api/settings", {"last_tab": "design"})[0] == 200
    api(server, session, "/api/settings", {"design": {"formats": ["ase", "css", "json", "png"], "dest_mode": "site",
                                                      "dest": None, "font_preview": False}})


# --- the quick scan's report ------------------------------------------------------------------

def test_palette(designed):
    rep = designed["design"]
    cols = by_hex(rep)
    for h in ("#1e6fd9", "#1a1a2e", "#fdfbf7", "#6b6b80", "#e2e2e2"):
        assert h in cols, (h, list(cols))
    assert "--brand" in cols["#1e6fd9"]["vars"]
    assert cols["#fdfbf7"]["role"] == "background" and cols["#1a1a2e"]["role"] == "text"
    assert cols["#1e6fd9"]["role"] == "accent"
    assert "#ff6600" not in cols                       # applied by JavaScript: only Deep scan sees it
    assert not rep["palette"]["measured"]
    logo = rep["palette"]["images"].get("logo") or []
    assert any(c["hex"].lower() == "#e8a23a" for c in logo), logo


def test_fonts(server, session, designed):
    fonts = designed["design"]["fonts"]
    fams = {f["family"]: f for f in fonts["families"]}
    pf = fams["Playfair Display"]                       # the site called it "font_0"; the file says who it is
    assert pf["site_name"] == "font_0"
    assert pf["source"] == "google" and pf["declared"]   # self-hosted, but the family is on Google Fonts
    assert pf["link"] == "https://fonts.google.com/specimen/Playfair+Display"
    assert pf["designer"] == "A. Designer" and pf["license_url"] == "https://openfontlicense.org"
    assert "h1" in pf["roles"]
    assert fams["Inter"]["source"] == "google"         # from the Google Fonts link alone (never fetched)
    assert not fams["Body Sans"]["link"] and fams["Body Sans"]["foundry"] == "Fixture Type Co"
    # The preview bytes: the cached file itself, never as a download
    status, _h, body = __import__("test_server").req(server, "GET", f"/api/design/font/{pf['preview']}",
                                                     headers=session["api"])
    assert status == 200 and body == FONT_F0
    assert any("h1" in line.lower() or "heading" in line.lower() for line in fonts["summary"])


def test_scale_tokens_effects_layout_brand_stack(designed):
    rep = designed["design"]
    assert rep["type_scale"]["ratio_name"] == "Major Third", rep["type_scale"]
    names = {t["name"] for g in rep["tokens"].values() for t in g}
    assert {"--brand", "--ink", "--paper", "--space-m", "--radius"} <= names
    assert any(t["name"] == "--brand" and t["hex"].lower() == "#1e6fd9" for t in rep["tokens"]["color"])
    eff = rep["effects"]
    assert any("linear-gradient" in g["css"] for g in eff["gradients"])
    assert len(eff["shadows"]) == 2 and {r["css"] for r in eff["radii"]} >= {"12px"}
    lay = rep["layout"]
    assert lay["max_width"] in (1200, "1200px")
    assert {(b["kind"], b["px"]) for b in lay["breakpoints"]} == {("min", 768), ("max", 480)}
    brand = rep["brand"]
    assert brand["site_name"] == "Fixture Studio" and [c.lower() for c in brand["theme_colors"]] == ["#1e6fd9"]
    assert {"logo", "favicon", "hero"} <= set(brand["images"])
    assert "WordPress" in {b["name"] for b in rep["built_with"]}
    assert rep["stats"]["font_files"] == 2 and not rep["stats"]["deep"]


def test_brand_images_only_through_the_design_route(server, session, designed):
    from test_server import req
    logo = designed["design"]["brand"]["images"]["logo"]
    status, _headers, body = req(server, "GET", f"/design/img/{logo}", headers=session["page"])
    assert status == 200 and body.startswith(b"<svg")
    assert any("sandbox" in c for c in csp_headers(server, session, f"/design/img/{logo}"))
    assert req(server, "GET", f"/ripper/{logo}", headers=session["page"])[0] == 404
    assert api(server, session, "/api/ripper/copy", {"id": logo, "what": "url"})[0] == 404
    assert api(server, session, f"/api/ripper/{designed['id']}")[0] == 404             # image routes: no design scans
    assert api(server, session, "/api/ripper/download", {"scan_id": designed["id"], "ids": [logo]})[0] == 404


def test_image_scans_stay_out_of_the_design_routes(server, session, site, only_local):
    from test_server import req
    r = api(server, session, "/api/ripper/scan", {"url": site.base + "/few.html"})[1]
    sid = r["scan"]["id"]
    s = _wait(lambda: (lambda x: x if x["status"] != "running" else None)(
        api(server, session, f"/api/ripper/{sid}")[1]["scan"]), 60)
    assert api(server, session, f"/api/design/{sid}")[0] == 404
    assert api(server, session, "/api/design/export", {"scan_id": sid, "formats": ["css"]})[0] == 404
    iid = s["images"][0]["id"]
    assert req(server, "GET", f"/design/img/{iid}", headers=session["page"])[0] == 404


# --- exports, copy, font page ----------------------------------------------------------------

def test_export_png_needs_the_drawing_then_saves_everything(server, session, designed):
    sid = designed["id"]
    status, r = api(server, session, "/api/design/export", {"scan_id": sid, "formats": ["css", "png"]})
    assert status == 409 and r["error"]["code"] == "png_not_drawn"
    assert api(server, session, "/api/design/export", {"scan_id": sid, "formats": []})[0] == 400
    assert api(server, session, "/api/design/export", {"scan_id": sid, "formats": ["exe"]})[0] == 400
    assert api(server, session, f"/api/design/{sid}/png", raw=b"not a png")[0] == 400
    assert api(server, session, f"/api/design/{sid}/png", raw=b"\x89PNG", ctype="text/plain")[0] == 415
    from ripper_site import png
    assert api(server, session, f"/api/design/{sid}/png", raw=png(600, 200))[1]["ok"]

    def export():
        status, r = api(server, session, "/api/design/export", {"scan_id": sid, "formats": list(dexport.FORMATS)})
        assert status == 200, r
        job = wait_job(server, session, r["job"]["id"])
        assert job["status"] == "done", job
        return Path(r["dest"]), job

    dest, job = export()
    assert dest == Path(server["ctx"].settings["download_dir"]) / "Design" / designed["site"]
    names = sorted(p.name for p in dest.iterdir())
    assert names == sorted(dexport.FILE_NAMES.values())
    swatches = dexport.read_ase((dest / "palette.ase").read_bytes())
    rgbs = {tuple(round(v * 255) for v in s[1][1]) for s in swatches if s[0] == "color"}
    assert (0x1E, 0x6F, 0xD9) in rgbs and swatches[0][0] == "group"
    assert "GIMP Palette" in (dest / "palette.gpl").read_text(encoding="utf-8")
    assert "--brand" in (dest / "palette.css").read_text(encoding="utf-8").lower() or \
        "#1e6fd9" in (dest / "palette.css").read_text(encoding="utf-8").lower()
    doc = json.loads((dest / "design.json").read_text(encoding="utf-8"))
    assert doc["fonts"]["families"]
    assert "Playfair Display" in (dest / "summary.txt").read_text(encoding="utf-8")
    assert (dest / "palette.png").read_bytes().startswith(b"\x89PNG")
    assert job["tool"] == "design"
    # A second export never overwrites the first
    export()
    assert len(list(dest.iterdir())) == 2 * len(dexport.FORMATS)
    # History: tool design, the page as its link, the folder it went to
    hist = api(server, session, "/api/history?tool=design")[1]["entries"]
    e = next(x for x in hist if x["id"] == job["id"])
    assert e["tool"] == "design" and e["url"].endswith("/design.html") and e["exists"]
    assert e["options"]["formats"] == list(dexport.FORMATS)


def test_history_open_opens_the_folder(server, session, designed, monkeypatch):
    opened = []
    monkeypatch.setattr(desktop, "open_file", lambda p: opened.append(str(p)))
    hist = api(server, session, "/api/history?tool=design")[1]["entries"]
    assert hist
    assert api(server, session, f"/api/history/downloads/{hist[0]['id']}/open", {})[1]["ok"]
    assert opened == [hist[0]["dest"]]


def test_open_font_uses_the_servers_own_link(server, session, designed, monkeypatch):
    opened = []
    monkeypatch.setattr(desktop, "open_url", lambda u: opened.append(u))
    fams = {f["family"]: f for f in designed["design"]["fonts"]["families"]}
    sid = designed["id"]
    assert api(server, session, "/api/design/open-font", {"scan_id": sid, "font_id": fams["Playfair Display"]["id"]})[1]["ok"]
    assert opened == ["https://fonts.google.com/specimen/Playfair+Display"]
    status, _r = api(server, session, "/api/design/open-font", {"scan_id": sid, "font_id": fams["Body Sans"]["id"]})
    assert status == 404                                # self-hosted, no official page
    status, _r = api(server, session, "/api/design/open-font",
                     {"scan_id": sid, "font_id": "f1", "url": "https://evil.example/"})
    assert opened == ["https://fonts.google.com/specimen/Playfair+Display"] + (
        ["https://fonts.google.com/specimen/Playfair+Display"] if status == 200 else [])


def test_copy_all_as_text(server, session, designed, clipboard):  # noqa: F811
    assert api(server, session, "/api/design/copy", {"scan_id": designed["id"], "what": "text"})[1]["ok"]
    assert api(server, session, "/api/design/copy", {"scan_id": designed["id"], "what": "css"})[1]["ok"]
    assert api(server, session, "/api/design/copy", {"scan_id": designed["id"], "what": "html"})[0] == 400
    (k1, text), (k2, css) = clipboard
    assert k1 == k2 == "text"
    assert "Playfair Display" in text and "#1E6FD9" in text.upper()
    assert ":root" in css


def test_delete_forgets_the_fonts(server, session, site, only_local):
    r = api(server, session, "/api/design/scan", {"url": site.base + "/design.html"})[1]
    s = design_done(server, session, r["scan"]["id"])
    fid = next(f["preview"] for f in s["design"]["fonts"]["families"] if f.get("preview"))
    assert api(server, session, f"/api/design/font/{fid}")[0] == 200
    assert api(server, session, f"/api/design/{s['id']}", method="DELETE")[1]["ok"]
    assert api(server, session, f"/api/design/font/{fid}")[0] == 404
    assert api(server, session, f"/api/design/{s['id']}")[0] == 404


# --- deep scan --------------------------------------------------------------------------------

@pytest.mark.skipif(not _webview_ok(), reason="pywebview / WebView2 not available")
def test_deep_scan_measures_the_page(server, session, site, only_local):
    r = api(server, session, "/api/design/scan", {"url": site.base + "/design.html"})[1]
    quick = design_done(server, session, r["scan"]["id"])
    status, r = api(server, session, "/api/design/scan", {"scan_id": quick["id"], "mode": "deep"})
    assert status == 200, r
    t0 = time.monotonic()
    deep = design_done(server, session, quick["id"], timeout=120)
    assert deep["status"] == "done", deep
    assert deep["modes"] == ["quick", "deep"]
    rep = deep["design"]
    cols = by_hex(rep)
    assert rep["palette"]["measured"]
    assert "#ff6600" in cols and cols["#ff6600"]["in_use"]        # the colour JavaScript applied
    assert rep["fonts"]["measured"]
    roles = {r["role"]: r for r in rep["fonts"]["roles"]}
    # The fixture's font file is only a name table, so the window can't draw with it: it falls back
    # to the next family in the stack, and the report says what was really drawn.
    assert roles["h1"]["stack"][0] == "font_0" and roles["h1"]["family"] in ("Georgia", "Playfair Display"), roles["h1"]
    assert roles["h1"]["size_px"] == 48 and roles["body"]["size_px"] == 16, roles
    assert rep["stats"]["deep"] and rep["stats"]["elements"] > 5
    assert time.monotonic() - t0 < 90
