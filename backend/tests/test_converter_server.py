"""
File Converter endpoints against the real local server (fake worker, temporary data folder):
local files by opaque id (/api/local/*, /local/<id>, /local-thumb/<id>), with the
path/id abuse they must refuse; the File Converter's plan + convert routes; its
jobs in the shared queue and in the history (tool column, filter, "Convert again");
the image lane; the history schema 1 -> 2 migration; the new settings.

Sample media is made with ffmpeg (lavfi) under test-output/phase6/server.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import struct
import subprocess
import time
import zlib

import pytest

from test_server import _wait, req, server, session, site  # noqa: F401  (fixtures)

from magpie import config
from magpie.engine.tools import find_tools
from magpie.history import History

TOOLS = find_tools(None, None)
pytestmark = pytest.mark.skipif(not (TOOLS.ffmpeg and TOOLS.ffprobe), reason="FFmpeg not found")
SAMPLES = config.ROOT / "test-output" / "phase6" / "server"


def _ff(*args):
    r = subprocess.run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def media():
    if SAMPLES.exists():
        shutil.rmtree(SAMPLES)
    SAMPLES.mkdir(parents=True)
    clip = SAMPLES / "clip.mkv"
    _ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=2", "-f", "lavfi", "-i",
        "sine=frequency=440:duration=2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(clip))
    pic = SAMPLES / "alpha.png"
    _ff("-f", "lavfi", "-i", "color=c=red@0.5:size=64x48,format=rgba", "-frames:v", "1", str(pic))
    svg = SAMPLES / "logo.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
                   '<rect width="200" height="100" fill="#3a7"/></svg>', encoding="utf-8")
    text = SAMPLES / "notes.txt"
    text.write_text("not media", encoding="utf-8")
    empty = SAMPLES / "empty-folder"
    empty.mkdir()
    for i in range(6):
        shutil.copy(pic, SAMPLES / f"slow-{i}.png")          # the fake worker sleeps on "slow" jobs
    return {"clip": clip, "pic": pic, "svg": svg, "text": text, "empty": empty, "dir": SAMPLES}


def api(server, session, path, body=None, method="POST"):
    status, headers, raw = req(server, method, path, body, headers=session["api"])
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        data = raw
    return status, data


def add(server, session, *paths):
    status, r = api(server, session, "/api/local/probe", {"paths": [str(p) for p in paths]})
    assert status == 200, r
    return r


def png(w=8, h=4) -> bytes:
    raw = b"".join(b"\x00" + b"\xff\x00\x00\xff" * w for _ in range(h))
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# --- registering files ------------------------------------------------------------------


def test_probe_registers_with_opaque_ids(server, session, media):
    r = add(server, session, media["clip"], media["pic"])
    assert not r["problems"]
    clip, pic = r["files"]
    assert clip["kind"] == "video" and pic["kind"] == "image"
    assert clip["id"] and str(media["clip"]) not in json.dumps({k: clip[k] for k in ("id", "thumb", "src")})
    assert clip["src"] == f"/local/{clip['id']}" and clip["thumb"] == f"/local-thumb/{clip['id']}"
    assert clip["folder"] == str(media["dir"])
    assert clip["groups"] == ["video", "gif", "audio"]
    # the same file again: the same id
    assert add(server, session, media["clip"])["files"][0]["id"] == clip["id"]


def test_folder_adds_its_media(server, session, media):
    r = add(server, session, media["dir"])
    names = {f["name"] for f in r["files"]}
    assert {"clip.mkv", "alpha.png", "logo.svg"} <= names and "notes.txt" not in names
    r = add(server, session, media["empty"])
    assert r["files"] == [] and "no media files" in r["problems"][0]


@pytest.mark.parametrize("bad", [
    "relative\\clip.mkv", "clip.mkv", "\\\\server\\share\\clip.mkv", "//server/share/clip.mkv",
    "C:\\definitely\\not\\here.mkv", "C:\\bad\0name.mkv", "x" * 3000, 5, None, ["C:\\"], {"path": "C:\\"},
])
def test_bad_paths_are_problems_not_files(server, session, bad):
    status, r = api(server, session, "/api/local/probe", {"paths": [bad]})
    assert status == 200 and r["files"] == [] and len(r["problems"]) == 1


def test_probe_input_limits(server, session):
    assert api(server, session, "/api/local/probe", {"paths": []})[0] == 400
    assert api(server, session, "/api/local/probe", {"paths": "C:\\x.mkv"})[0] == 400
    assert api(server, session, "/api/local/probe", {})[0] == 400


def test_non_media_file_has_an_error(server, session, media):
    r = add(server, session, media["text"])
    f = r["files"][0] if r["files"] else None
    assert f is None or f["error"] or f["kind"] == "unknown"


def test_pick_needs_the_window(server, session):
    status, r = api(server, session, "/api/local/pick", {})
    assert status == 409 and r["error"]["code"] == "no_window"


# --- bytes by opaque id -------------------------------------------------------------------


def test_local_file_route_and_range(server, session, media):
    fid = add(server, session, media["clip"])["files"][0]["id"]
    status, headers, body = req(server, "GET", f"/local/{fid}", headers=session["page"])
    assert status == 200 and headers["content-type"].startswith("video/x-matroska")
    assert body == media["clip"].read_bytes()
    status, headers, body = req(server, "GET", f"/local/{fid}", headers={**session["page"], "Range": "bytes=0-99"})
    assert status == 206 and len(body) == 100 and headers["content-range"].startswith("bytes 0-99/")


def test_local_routes_need_the_cookie(server, session, media):
    fid = add(server, session, media["pic"])["files"][0]["id"]
    assert req(server, "GET", f"/local/{fid}")[0] == 403
    assert req(server, "GET", f"/local-thumb/{fid}")[0] == 403
    assert req(server, "GET", f"/local/{fid}", headers=session["page"], host="evil.example")[0] == 403


@pytest.mark.parametrize("path", [
    "/local/doesnotexist", "/local/..%2F..%2Fwindows%2Fwin.ini", "/local/C%3A%5CWindows%5Cwin.ini",
    "/local?path=C:\\Windows\\win.ini", "/local/?path=C:\\Windows\\win.ini", "/local-thumb/doesnotexist",
    "/local-thumb/..%5C..%5Cdata%5Chistory.db", "/local/" + "a" * 200,
])
def test_unknown_ids_and_paths_are_404(server, session, path):
    status, _, body = req(server, "GET", path, headers=session["page"])
    assert status == 404, (path, status)
    assert b"[fonts]" not in body


def test_thumbnail_is_a_small_jpeg(server, session, media):
    fid = add(server, session, media["clip"])["files"][0]["id"]
    status, headers, body = req(server, "GET", f"/local-thumb/{fid}", headers=session["page"])
    assert status == 200 and headers["content-type"] == "image/jpeg" and body[:2] == b"\xff\xd8"
    thumbs = config.TMP_DIR / "thumbs"
    assert any(thumbs.iterdir())


def test_svg_is_served_sandboxed(server, session, media):
    """An SVG opened directly runs nothing: its own sandbox CSP comes on top of the app's (both apply)."""
    import http.client
    fid = add(server, session, media["svg"])["files"][0]["id"]
    c = http.client.HTTPConnection("127.0.0.1", server["port"], timeout=15)
    c.request("GET", f"/local/{fid}", headers={"Host": f"127.0.0.1:{server['port']}", **session["page"]})
    r = c.getresponse()
    r.read()
    csps = [v for k, v in r.getheaders() if k.lower() == "content-security-policy"]
    c.close()
    assert r.status == 200 and r.getheader("content-type").startswith("image/svg+xml")
    assert any("sandbox" in v and "script" not in v and v.startswith("default-src 'none'") for v in csps), csps


def test_new_api_routes_need_token_and_origin(server, session, media):
    for path in ("/api/local/probe", "/api/local/forget", "/api/convert/plan", "/api/convert", "/api/local/pick"):
        assert req(server, "POST", path, {"paths": [str(media["pic"])]}, headers=session["page"])[0] == 403, path
        assert req(server, "POST", path, {}, headers={**session["api"], "Origin": "https://evil.example"})[0] == 403
        assert req(server, "POST", path, {}, headers=session["api"], host="evil.example")[0] == 403


# --- SVG rasters ----------------------------------------------------------------------------


def test_raster_upload_rules(server, session, media):
    svg_id = add(server, session, media["svg"])["files"][0]["id"]
    pic_id = add(server, session, media["pic"])["files"][0]["id"]

    def post(fid, data, ctype="image/png"):
        status, _, raw = _raw(server, session, fid, data, ctype)
        return status, raw

    assert post(svg_id, b"not a png")[0] == 400
    assert post(svg_id, png(), "text/plain")[0] == 415
    assert post(pic_id, png())[0] == 400                      # only SVGs are drawn by the window
    assert post("doesnotexist", png())[0] == 404
    status, raw = post(svg_id, png(800, 400))
    assert status == 200 and json.loads(raw) == {"width": 800, "height": 400}


def _raw(server, session, fid, data, ctype):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", server["port"], timeout=15)
    c.request("POST", f"/api/local/{fid}/raster", body=data,
              headers={"Host": f"127.0.0.1:{server['port']}", **session["api"], "Content-Type": ctype})
    r = c.getresponse()
    out = (r.status, {}, r.read())
    c.close()
    return out


# --- planning and converting -------------------------------------------------------------------


def test_plan_remux_next_to_original(server, session, media):
    fid = add(server, session, media["clip"])["files"][0]["id"]
    status, r = api(server, session, "/api/convert/plan", {"items": [{"file_id": fid, "target": "mp4"}]})
    assert status == 200, r
    row = r["plans"][0]
    assert row["plan"]["mode"] == "remux" and row["plan"]["badge"].startswith("Remux")
    assert row["dest"] == str(media["dir"]) and row["name"] == "clip.mp4"
    assert "args" not in row["plan"]


def test_plan_and_convert_refuse_bad_input(server, session, media):
    fid = add(server, session, media["clip"])["files"][0]["id"]
    for body, code in [
        ({"items": [{"file_id": fid, "target": "exe"}]}, 400),
        ({"items": [{"file_id": fid, "target": "mp4", "options": {"quality": "8k"}}]}, 400),
        ({"items": [{"file_id": "nope", "target": "mp4"}]}, 404),
        ({"items": []}, 400),
        ({"items": "x"}, 400),
        ({"items": [{"file_id": fid, "target": "mp4"}], "dest_mode": "folder", "dest": "relative"}, 400),
        ({"items": [{"file_id": fid, "target": "mp4"}], "dest_mode": "folder", "dest": "\\\\server\\share"}, 400),
        ({"items": [{"file_id": fid, "target": "mp4"}], "dest_mode": "elsewhere"}, 400),
        ({"items": [{"file_id": fid, "target": "png"}]}, 400),          # a video can't become a picture (convert)
    ]:
        assert api(server, session, "/api/convert", body)[0] == code, body
    # plan says why instead of failing
    status, r = api(server, session, "/api/convert/plan", {"items": [{"file_id": fid, "target": "png"}]})
    assert status == 200 and not r["plans"][0]["plan"]["ok"]


def test_svg_needs_its_drawing_first(server, session, media, tmp_path):
    other = tmp_path / "fresh.svg"
    shutil.copy(media["svg"], other)
    fid = add(server, session, other)["files"][0]["id"]
    status, r = api(server, session, "/api/convert", {"items": [{"file_id": fid, "target": "png"}]})
    assert status == 409


def _wait_job(server, session, job_id, statuses=("done", "error")):
    def get():
        jobs = api(server, session, "/api/jobs", method="GET")[1]["jobs"]
        j = next((x for x in jobs if x["id"] == job_id), None)
        return j if j and j["status"] in statuses else None
    return _wait(get)


def test_convert_job_history_and_convert_again(server, session, media, tmp_path):
    src = tmp_path / "clip.mkv"
    shutil.copy(media["clip"], src)
    fid = add(server, session, src)["files"][0]["id"]
    status, r = api(server, session, "/api/convert", {"items": [{"file_id": fid, "target": "mp4"}]})
    assert status == 200, r
    job = r["jobs"][0]
    assert job["tool"] == "converter" and job["target_label"] and job["badge"].startswith("Remux")
    assert job["file_id"] == fid and job["thumbnail"] == f"/local-thumb/{fid}"
    done = _wait_job(server, session, job["id"])
    assert done["status"] == "done" and done["path"] == str(tmp_path / "clip.mp4")

    def hist(**params):
        q = "&".join(f"{k}={v}" for k, v in params.items())
        return api(server, session, f"/api/history?kind=downloads&{q}", method="GET")[1]
    entry = _wait(lambda: next((e for e in hist(tool="converter")["entries"] if e["id"] == job["id"]), None))
    assert entry["tool"] == "converter" and entry["url"] == str(src) and entry["preset"] == "mp4"
    assert entry["options"]["target"] == "mp4" and entry["options"]["dest_mode"] == "next"
    assert all(e["tool"] == "downloader" for e in hist(tool="downloader")["entries"])
    assert not any(e["id"] == job["id"] for e in hist(tool="downloader")["entries"])

    status, again = api(server, session, f"/api/history/downloads/{job['id']}/reconvert", {})
    assert status == 200 and again["file"]["id"] == fid and again["settings"]["target"] == "mp4"
    src.unlink()
    status, gone = api(server, session, f"/api/history/downloads/{job['id']}/reconvert", {})
    assert status == 404


def test_convert_to_a_folder_remembers_it(server, session, media, tmp_path):
    fid = add(server, session, media["pic"])["files"][0]["id"]
    out = tmp_path / "out"
    out.mkdir()
    status, r = api(server, session, "/api/convert", {"items": [{"file_id": fid, "target": "webp"}],
                                                       "dest_mode": "folder", "dest": str(out)})
    assert status == 200, r
    assert r["settings"]["recent_dirs"][0] == str(out)
    j = r["jobs"][0]
    assert j["dest"] == str(out)
    assert _wait_job(server, session, j["id"])["path"] == str(out / "alpha.webp")


def test_image_jobs_run_four_at_a_time(server, session, media):
    ctx = server["ctx"]
    assert ctx.settings.get("concurrency", 2) <= 2
    ids = [add(server, session, media["dir"] / f"slow-{i}.png")["files"][0]["id"] for i in range(6)]
    status, r = api(server, session, "/api/convert", {"items": [{"file_id": i, "target": "jpg"} for i in ids]})
    assert status == 200, r
    jids = [j["id"] for j in r["jobs"]]
    try:
        def running():
            jobs = api(server, session, "/api/jobs", method="GET")[1]["jobs"]
            n = sum(1 for j in jobs if j["id"] in jids and j["status"] == "running")
            return n if n >= 4 else None
        assert _wait(running) == 4
        time.sleep(0.5)
        jobs = api(server, session, "/api/jobs", method="GET")[1]["jobs"]
        assert sum(1 for j in jobs if j["id"] in jids and j["status"] == "running") == 4
    finally:
        for jid in jids:
            api(server, session, f"/api/jobs/{jid}/cancel", {})


def test_forget(server, session, media):
    fid = add(server, session, media["pic"])["files"][0]["id"]
    status, r = api(server, session, "/api/local/forget", {"ids": [fid, "unknown", 5]})
    assert status == 200 and r["forgotten"] == 1
    assert req(server, "GET", f"/local/{fid}", headers=session["page"])[0] == 404
    assert api(server, session, "/api/local/forget", {"ids": "x"})[0] == 400


def test_drop_files_reaches_the_page(server, media):
    ctx = server["ctx"]
    seen = []
    orig = ctx.broker.publish
    ctx.broker.publish = lambda ev: (seen.append(ev), orig(ev))
    try:
        ctx.drop_files([str(media["pic"]), "relative.png"])
    finally:
        ctx.broker.publish = orig
    assert seen[0] == {"type": "local_drop_start", "count": 2}
    assert seen[1]["type"] == "local_files" and seen[1]["source"] == "drop"
    assert [f["name"] for f in seen[1]["files"]] == ["alpha.png"] and len(seen[1]["problems"]) == 1


# --- settings ------------------------------------------------------------------------------------


def test_converter_settings_validation(server, session, tmp_path):
    good = {"targets": {"image": "webp", "video": "gif_anim", "audio": "flac"},
            "options": {"image": {"quality": 70}}, "dest_mode": "folder", "dest": str(tmp_path)}
    status, r = api(server, session, "/api/settings", {"converter": good, "last_tab": "converter"})
    assert status == 200, r
    assert r["settings"]["converter"]["targets"]["video"] == "gif_anim" and r["settings"]["last_tab"] == "converter"
    for bad in ({"last_tab": "hacker"}, {"converter": "x"}, {"converter": {**good, "targets": {"image": "mp4"}}},
                {"converter": {**good, "targets": {"video": "exe"}}}, {"converter": {**good, "dest_mode": "x"}},
                {"converter": {**good, "dest": "relative"}}, {"converter": {**good, "options": {"image": {"quality": 0}}}}):
        assert api(server, session, "/api/settings", bad)[0] == 400, bad
    api(server, session, "/api/settings", {"last_tab": "downloader"})


# --- history schema 1 -> 2 ---------------------------------------------------------------------


V1_SCHEMA = """
CREATE TABLE downloads (
    id TEXT PRIMARY KEY, created REAL NOT NULL, finished REAL, status TEXT NOT NULL, url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '', platform TEXT NOT NULL DEFAULT '', preset TEXT, quality TEXT,
    seg_start REAL, seg_end REAL, path TEXT, size INTEGER, dest TEXT, method TEXT, error_code TEXT,
    error_message TEXT, warnings TEXT NOT NULL DEFAULT '[]', batch_id TEXT, batch_item TEXT
);
PRAGMA user_version=1;
"""


def test_history_migrates_a_v1_database(tmp_path):
    db = tmp_path / "history.db"
    con = sqlite3.connect(db)
    con.executescript(V1_SCHEMA)
    con.execute("INSERT INTO downloads (id, created, finished, status, url, title, platform, preset) "
                "VALUES ('old1', 1, 2, 'done', 'https://youtu.be/x', 'Old one', 'youtube', 'h264')")
    con.commit()
    con.close()
    h = History(db)
    try:
        page = h.downloads()
        assert page["total"] == 1
        e = page["entries"][0]
        assert e["id"] == "old1" and e["tool"] == "downloader" and e["options"] == {} and e["title"] == "Old one"
        assert h.downloads(tool="converter")["total"] == 0
    finally:
        h.close()
    assert sqlite3.connect(db).execute("PRAGMA user_version").fetchone()[0] == 2


def test_svg_conversion_remembers_the_svg_not_its_drawing(server, session, media, tmp_path):
    svg = tmp_path / "wide.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="2400" height="400">'
                   '<rect width="2400" height="400" fill="#3a7"/></svg>', encoding="utf-8")
    fid = add(server, session, svg)["files"][0]["id"]
    status, r = api(server, session, "/api/convert/plan", {"items": [{"file_id": fid, "target": "png"}]})
    pl = r["plans"][0]["plan"]
    assert pl["raster_width"] == 2400 and (pl["width"], pl["height"]) == (2400, 400)
    assert _raw(server, session, fid, png(2400, 400), "image/png")[0] == 200
    status, r = api(server, session, "/api/convert", {"items": [{"file_id": fid, "target": "png"}]})
    assert status == 200, r
    job = _wait_job(server, session, r["jobs"][0]["id"])
    assert job["status"] == "done" and job["path"] == str(tmp_path / "wide.png")

    def entry():
        es = api(server, session, "/api/history?kind=downloads&tool=converter", method="GET")[1]["entries"]
        return next((e for e in es if e["id"] == job["id"]), None)
    e = _wait(entry)
    assert e["url"] == str(svg)                          # the user's SVG, not data/tmp/raster/<id>-2400.png
    status, again = api(server, session, f"/api/history/downloads/{job['id']}/reconvert", {})
    assert status == 200 and again["file"]["name"] == "wide.svg"


def test_reconvert_repairs_entries_that_saved_the_drawing(tmp_path, monkeypatch):
    """Entries written before the fix point at the temporary drawing; the original is dest + title."""
    from magpie import app as app_mod
    monkeypatch.setattr(config, "TMP_DIR", tmp_path / "tmp")
    old = {"url": str(tmp_path / "tmp" / "raster" / "eNBSunuobGuSWAvp-1024.png"), "dest": str(tmp_path / "logos"),
           "title": "Logo long.svg"}
    assert app_mod._original_of(old) == str(tmp_path / "logos" / "Logo long.svg")
    normal = {"url": str(tmp_path / "clip.mkv"), "dest": str(tmp_path), "title": "clip.mkv"}
    assert app_mod._original_of(normal) == str(tmp_path / "clip.mkv")
