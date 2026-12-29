"""
The local server's security and the preview proxy, against a real uvicorn
server on 127.0.0.1 (random port) with a temporary data folder.

  - wrong Host / foreign Origin / cross-site / missing cookie / missing token -> 403
  - the one-time start link, the cookie flags, the security headers
  - the preview proxy: unknown ids 404, Range requests 206, open-ended ranges bounded,
    HLS playlists rewritten to proxied ids (never the upstream URLs), evicted items gone
  - jobs with a fake worker: progress -> done; cancel kills it and removes its temp folder
  - settings validation
No network access: the "site" is a small local HTTP server.
"""
from __future__ import annotations

import http.client
import http.server
import json
import re
import sys
import threading
import time
from pathlib import Path

import pytest
import yt_dlp

from magpie import config
from magpie.preview import RANGE_CHUNK, Item, bounded_range, rewrite_playlist

PAYLOAD = bytes(range(256)) * (5 * 4096 + 7)          # ~5.2 MB, bigger than RANGE_CHUNK
SEGMENT = b"SEGMENT-BYTES" * 100


# --- a fake media site with Range support ------------------------------------------

class _Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def do_GET(self):
        if self.path.startswith("/master.m3u8"):
            body = ("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=500000\nlow/index.m3u8?sig=SECRET\n"
                    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",URI="audio.m3u8"\n').encode()
            return self._send(200, body, "application/vnd.apple.mpegurl")
        if self.path.startswith("/low/index.m3u8"):
            body = ("#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MAP:URI=\"init.mp4\"\n#EXTINF:2,\nseg0.ts\n"
                    "#EXTINF:2,\nhttps://cdn.invalid/abs/seg1.ts?token=SECRET\n#EXT-X-ENDLIST\n").encode()
            return self._send(200, body, "application/vnd.apple.mpegurl")
        if self.path.startswith("/low/seg0.ts"):
            return self._send(200, SEGMENT, "video/mp2t")
        if self.path.startswith("/video.mp4"):
            self.server.seen_ranges.append(self.headers.get("Range"))
            m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
            if not m:
                return self._send(200, PAYLOAD, "video/mp4")
            a = int(m.group(1))
            b = int(m.group(2)) if m.group(2) else len(PAYLOAD) - 1
            b = min(b, len(PAYLOAD) - 1)
            return self._send(206, PAYLOAD[a:b + 1], "video/mp4",
                              {"Content-Range": f"bytes {a}-{b}/{len(PAYLOAD)}", "Accept-Ranges": "bytes"})
        self._send(404, b"nope", "text/plain")

    def _send(self, status, body, ctype, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "tracker=SHOULD-NOT-PASS")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


# --- fixtures ---------------------------------------------------------------------------

FAKE_WORKER = r"""
import json, sys, time, pathlib, shutil
job = json.loads(sys.stdin.readline())
job.setdefault("url", job.get("src", ""))   # converter jobs carry a local file, not a link
tmp = pathlib.Path(sys.argv[1]) / f"job-{job['job_id']}-x"
tmp.mkdir(parents=True)
(tmp / "part.bin").write_bytes(b"x" * 1000)
print(json.dumps({"event": "progress", "stage": "convert", "percent": 50.0, "label": "Working"}), flush=True)
if job.get("start") == 999 or "slow" in job["url"]:
    time.sleep(60)                      # a long job, to be cancelled
if "fail" in job["url"]:
    shutil.rmtree(tmp)
    print(json.dumps({"event": "error", "code": "unavailable", "message": "This video is unavailable.",
                      "detail": "", "suggest_update": False}), flush=True)
    sys.exit(1)
out = pathlib.Path(job["dest"]) / (job["name"] if job.get("tool") in ("convert", "trim") else "clip.mp4")
out.write_bytes(b"done")
shutil.rmtree(tmp)
print(json.dumps({"event": "result", "path": str(out), "method": "one-pass", "warnings": [], "size": 4}), flush=True)
"""


@pytest.fixture(scope="module")
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    srv.seen_ranges = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("lcdata")
    mp = pytest.MonkeyPatch()
    for name, sub in (("DATA_DIR", ""), ("TMP_DIR", "tmp"), ("LOG_DIR", "logs"),
                      ("YTDLP_CACHE_DIR", "cache")):
        mp.setattr(config, name, tmp / sub if sub else tmp)
    mp.setattr(config, "SETTINGS_FILE", tmp / "settings.json")
    script = tmp / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    from magpie.__main__ import start_server
    srv, thread, guard, ctx = start_server(0, worker_command=[sys.executable, str(script), str(tmp / "tmp")])
    yield {"guard": guard, "ctx": ctx, "port": guard.port, "tmp": tmp}
    srv.should_exit = True
    thread.join(5)
    mp.undo()


def req(server, method, path, body=None, headers=None, host=None):
    """One request with full control over the headers (http.client lets us set Host)."""
    c = http.client.HTTPConnection("127.0.0.1", server["port"], timeout=15)
    h = {"Host": host or f"127.0.0.1:{server['port']}", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = (r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
    c.close()
    return out


@pytest.fixture(scope="module")
def session(server):
    """Cookie + API headers, from the one-time start link."""
    g = server["guard"]
    status, headers, _ = req(server, "GET", f"/auth?t={g.boot_token}")
    assert status == 303 and headers["location"] == "/"
    cookie = headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    pair = cookie.split(";")[0]
    return {"page": {"Cookie": pair}, "api": {"Cookie": pair, "X-MAGPIE-Token": g.session_token}}


# --- security --------------------------------------------------------------------------

def test_binds_localhost_only(server):
    from magpie.__main__ import bind_localhost
    s = bind_localhost(0)
    assert s.getsockname()[0] == "127.0.0.1"
    s.close()


def test_start_link_works_once(server, session):
    status, _, body = req(server, "GET", f"/auth?t={server['guard'].boot_token}")
    assert status == 403 and b"already used" in body
    assert req(server, "GET", "/auth?t=wrong")[0] == 403


@pytest.mark.parametrize("host", ["evil.example", "evil.example:80", "127.0.0.1", "127.0.0.1:1", "0.0.0.0"])
def test_wrong_host_rejected(server, session, host):
    status, _, body = req(server, "GET", "/api/state", headers=session["api"], host=host)
    assert status == 403 and b"Host" in body


def test_localhost_name_allowed(server, session):
    assert req(server, "GET", "/api/state", headers=session["api"], host=f"localhost:{server['port']}")[0] == 200


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:1", "http://127.0.0.1"])
def test_foreign_origin_rejected(server, session, origin):
    status, _, body = req(server, "POST", "/api/settings", {"embed_thumbnail": True},
                          headers={**session["api"], "Origin": origin})
    assert status == 403 and b"Origin" in body


def test_own_origin_allowed(server, session):
    status, _, _ = req(server, "POST", "/api/settings", {"embed_thumbnail": True},
                       headers={**session["api"], "Origin": f"http://127.0.0.1:{server['port']}"})
    assert status == 200


def test_cross_site_fetch_rejected(server, session):
    assert req(server, "GET", "/api/state", headers={**session["api"], "Sec-Fetch-Site": "cross-site"})[0] == 403


def test_missing_cookie_or_token(server, session):
    assert req(server, "GET", "/")[0] == 403                                   # no cookie
    assert req(server, "GET", "/api/state", headers={"X-MAGPIE-Token": server["guard"].session_token})[0] == 403
    assert req(server, "GET", "/api/state", headers=session["page"])[0] == 403  # cookie, no token
    bad = {**session["api"], "X-MAGPIE-Token": "x" * 43}
    assert req(server, "GET", "/api/state", headers=bad)[0] == 403
    assert req(server, "GET", "/api/state", headers={"Cookie": "magpie_session=forged",
                                                      "X-MAGPIE-Token": "forged"})[0] == 403
    assert req(server, "GET", "/api/state", headers=session["api"])[0] == 200


def test_security_headers_and_token_page(server, session):
    status, headers, body = req(server, "GET", "/", headers=session["page"])
    assert status == 200
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"


def test_json_required(server, session):
    status, _, _ = req(server, "POST", "/api/settings", None,
                       headers={**session["api"], "Content-Type": "text/plain"})
    assert status == 415


def test_settings_validation(server, session):
    assert req(server, "POST", "/api/settings", {"nope": 1}, headers=session["api"])[0] == 400
    assert req(server, "POST", "/api/settings", {"purpose": "hack"}, headers=session["api"])[0] == 400
    assert req(server, "POST", "/api/settings", {"download_dir": "relative\\path"}, headers=session["api"])[0] == 400
    assert req(server, "POST", "/api/settings", {"custom_preset": "dnxhr_hq"}, headers=session["api"])[0] == 200
    assert req(server, "POST", "/api/settings", {"custom_preset": "h264"}, headers=session["api"])[0] == 400
    assert req(server, "POST", "/api/settings", {"resolve_preset": "dnxhr_hq"}, headers=session["api"])[0] == 400
    assert req(server, "POST", "/api/settings", {"purpose": "resolve"}, headers=session["api"])[0] == 400
    status, _, body = req(server, "POST", "/api/settings", {"purpose": "custom"}, headers=session["api"])
    assert status == 200 and json.loads(body)["settings"]["purpose"] == "custom"


def test_window_settings_validation(server, session):
    api = session["api"]
    for bad in ({"preview_volume": 1.5}, {"preview_volume": -0.1}, {"preview_volume": "0.5"},
                {"preview_volume": True}, {"preview_muted": 1}, {"downloads_height": 10},
                {"downloads_height": 99999}, {"youtube_ipv4": "yes"}):
        assert req(server, "POST", "/api/settings", bad, headers=api)[0] == 400, bad
    status, _, body = req(server, "POST", "/api/settings",
                          {"preview_volume": 0.25, "preview_muted": True, "downloads_height": 300.0}, headers=api)
    settings = json.loads(body)["settings"]
    assert status == 200 and settings["preview_volume"] == 0.25 and settings["preview_muted"] is True
    assert settings["downloads_height"] == 300 and isinstance(settings["downloads_height"], int)


def test_state_has_catalog(server, session):
    status, _, body = req(server, "GET", "/api/state", headers=session["api"])
    cat = json.loads(body)["catalog"]
    assert [p["id"] for p in cat["purposes"]] == ["watch", "discord", "audio", "custom"]
    assert "intermediate" not in cat["presets"] and "intermediate" not in cat["typical_rates"]
    assert cat["presets"]["dnxhr_sq"]["windows_preview"] is False


# --- preview proxy ---------------------------------------------------------------------

def _item(server, item_id="it1") -> Item:
    item = Item(id=item_id, url="https://www.twitch.tv/videos/1", ydl=yt_dlp.YoutubeDL({"quiet": True}),
                info={"title": "t"})
    server["ctx"].previews.add(item)
    return item


def test_unregistered_preview_id_is_404(server, session):
    assert req(server, "GET", "/preview/doesnotexist", headers=session["page"])[0] == 404
    # and the proxy can't be asked for a URL directly
    assert req(server, "GET", "/preview/https%3A%2F%2Fexample.com%2F", headers=session["page"])[0] == 404


def test_preview_needs_session(server, session, site):
    item = _item(server, "needs-session")
    path = server["ctx"].previews.register(item, f"http://127.0.0.1:{site.server_port}/video.mp4", "media")
    assert req(server, "GET", path)[0] == 403
    assert req(server, "GET", path, headers=session["page"], host="evil.example")[0] == 403


def test_preview_range_request(server, session, site):
    item = _item(server, "range")
    path = server["ctx"].previews.register(item, f"http://127.0.0.1:{site.server_port}/video.mp4", "media",
                                           {"Referer": "https://www.twitch.tv/"})
    status, headers, body = req(server, "GET", path, headers={**session["page"], "Range": "bytes=100-199"})
    assert status == 206
    assert headers["content-range"] == f"bytes 100-199/{len(PAYLOAD)}"
    assert body == PAYLOAD[100:200]
    assert "set-cookie" not in headers                    # the site's cookies never reach the window
    # Open-ended ranges are bounded (YouTube throttles open-ended ones).
    status, headers, body = req(server, "GET", path, headers={**session["page"], "Range": "bytes=0-"})
    assert status == 206 and len(body) == RANGE_CHUNK
    assert headers["content-range"] == f"bytes 0-{RANGE_CHUNK - 1}/{len(PAYLOAD)}"
    assert site.seen_ranges[-1] == f"bytes=0-{RANGE_CHUNK - 1}"


def test_hls_playlists_are_rewritten(server, session, site):
    item = _item(server, "hls")
    base = f"http://127.0.0.1:{site.server_port}"
    path = server["ctx"].previews.register(item, f"{base}/master.m3u8", "playlist")
    status, headers, body = req(server, "GET", path, headers=session["page"])
    text = body.decode()
    assert status == 200 and "mpegurl" in headers["content-type"]
    assert "127.0.0.1:" + str(site.server_port) not in text and "SECRET" not in text
    variant = next(line for line in text.splitlines() if line.startswith("/preview/"))
    assert re.search(r'URI="/preview/[\w-]+"', text)
    # the variant playlist: segments, absolute URLs and the init map all become ids
    status, _, body = req(server, "GET", variant, headers=session["page"])
    media = body.decode()
    assert "cdn.invalid" not in media and "SECRET" not in media and "init.mp4" not in media
    seg = [line for line in media.splitlines() if line.startswith("/preview/")][0]
    status, _, body = req(server, "GET", seg, headers=session["page"])
    assert status == 200 and body == SEGMENT


def test_forgotten_items_lose_their_ids(server, session, site):
    first = _item(server, "old")
    path = server["ctx"].previews.register(first, f"http://127.0.0.1:{site.server_port}/video.mp4", "media")
    for i in range(server["ctx"].previews.max_items):
        _item(server, f"newer{i}")
    assert req(server, "GET", path, headers={**session["page"], "Range": "bytes=0-9"})[0] == 404


def test_bounded_range_unit():
    assert bounded_range(None) is None
    assert bounded_range("bytes=10-") == f"bytes=10-{10 + RANGE_CHUNK - 1}"
    assert bounded_range("bytes=10-20") == "bytes=10-20"
    assert bounded_range("bytes=-500") == "bytes=-500"
    assert bounded_range("bytes=0-1,5-6") is None


def test_rewrite_playlist_unit():
    seen = []

    def reg(url, kind):
        seen.append((url, kind))
        return f"/preview/{len(seen)}"

    out = rewrite_playlist("#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"k.key\"\n#EXTINF:2,\na.ts\n",
                           "https://h/p/x.m3u8", reg)
    assert seen == [("https://h/p/k.key", "media"), ("https://h/p/a.ts", "media")]
    assert 'URI="/preview/1"' in out and "/preview/2" in out


# --- jobs --------------------------------------------------------------------------------

def _wait(fn, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError("timed out")


def _job(server, session, job_id):
    _, _, body = req(server, "GET", "/api/jobs", headers=session["api"])
    return next((j for j in json.loads(body)["jobs"] if j["id"] == job_id), None)


def test_job_runs_in_worker(server, session, tmp_path):
    _item(server, "jobitem")
    status, _, body = req(server, "POST", "/api/jobs", {"item_id": "jobitem", "preset": "h264", "dest": str(tmp_path),
                                                        "segments": [{"start": 1, "end": 2}]}, headers=session["api"])
    assert status == 200, body
    jid = json.loads(body)["jobs"][0]["id"]
    job = _wait(lambda: (j := _job(server, session, jid)) and j["status"] == "done" and j)
    assert job["path"] == str(tmp_path / "clip.mp4")
    assert json.loads(req(server, "GET", "/api/state", headers=session["api"])[2])["settings"]["recent_dirs"][0] == str(tmp_path)


def test_job_validation(server, session, tmp_path):
    _item(server, "val")
    bad = [
        {"item_id": "missing", "preset": "h264", "dest": str(tmp_path)},
        {"item_id": "val", "preset": "evil", "dest": str(tmp_path)},
        {"item_id": "val", "preset": "h264", "dest": "relative"},
        {"item_id": "val", "preset": "h264", "dest": "\\\\server\\share"},
        {"item_id": "val", "preset": "h264", "dest": str(tmp_path), "segments": [{"start": 5, "end": 2}]},
        {"item_id": "val", "preset": "h264", "dest": str(tmp_path), "segments": [{"start": -1, "end": 2}]},
    ]
    for b in bad:
        assert req(server, "POST", "/api/jobs", b, headers=session["api"])[0] in (400, 404), b


def test_cancel_kills_worker_and_cleans_temp(server, session, tmp_path):
    _item(server, "cancelitem")
    _, _, body = req(server, "POST", "/api/jobs", {"item_id": "cancelitem", "preset": "h264", "dest": str(tmp_path),
                                                   "segments": [{"start": 999, "end": 1000}]}, headers=session["api"])
    jid = json.loads(body)["jobs"][0]["id"]
    tmpdir = server["tmp"] / "tmp"
    _wait(lambda: list(tmpdir.glob(f"job-{jid}-*")))                  # the worker is busy
    _wait(lambda: (j := _job(server, session, jid)) and j["percent"] == 50.0)
    proc = server["ctx"].jobs._procs[jid]
    assert req(server, "POST", f"/api/jobs/{jid}/cancel", {}, headers=session["api"])[0] == 200
    _wait(lambda: proc.poll() is not None)
    _wait(lambda: not list(tmpdir.glob(f"job-{jid}-*")))
    assert _job(server, session, jid)["status"] == "cancelled"
    assert not (tmp_path / "clip.mp4").exists()


def test_open_only_finished_job_files(server, session):
    assert req(server, "POST", "/api/jobs/nope/open", {"action": "open"}, headers=session["api"])[0] == 404


# --- batches -----------------------------------------------------------------

def _batch(server, session, batch_id):
    _, _, body = req(server, "GET", "/api/batches", headers=session["api"])
    return next((b for b in json.loads(body)["batches"] if b["id"] == batch_id), None)


def _post_batch(server, session, items, dest, **opts):
    body = {"kind": opts.pop("kind", "multi"), "title": opts.pop("title", "Test batch"),
            "options": {"preset": "h264", "quality": "480", "dest": str(dest), **opts}, "items": items}
    return req(server, "POST", "/api/batches", body, headers=session["api"])


@pytest.fixture
def fast_batches(server, session):
    """No politeness delay in these tests (the default is 3 s)."""
    assert req(server, "POST", "/api/settings", {"batch_delay_seconds": 0, "concurrency": 2},
               headers=session["api"])[0] == 200
    yield
    req(server, "POST", "/api/settings", {"batch_delay_seconds": 3}, headers=session["api"])


def test_batch_settings_validation(server, session):
    for bad in ({"concurrency": 0}, {"concurrency": 9}, {"concurrency": 1.5}, {"batch_delay_seconds": -1},
                {"batch_delay_seconds": 500}, {"use_archive": "no"}, {"batch_index_prefix": 1}):
        assert req(server, "POST", "/api/settings", bad, headers=session["api"])[0] == 400, bad
    status, _, body = req(server, "POST", "/api/settings", {"concurrency": 3, "use_archive": True},
                          headers=session["api"])
    assert status == 200 and server["ctx"].jobs.concurrency == 3
    req(server, "POST", "/api/settings", {"concurrency": 2}, headers=session["api"])


def test_batch_validation(server, session, tmp_path):
    ok_item = {"url": "https://www.tiktok.com/@a/video/1", "title": "x"}
    bad = [
        {"kind": "multi", "options": {"preset": "h264", "dest": str(tmp_path)}, "items": []},
        {"kind": "multi", "options": {"preset": "h264", "dest": str(tmp_path)}, "items": [{"url": "file:///C:/x"}]},
        {"kind": "multi", "options": {"preset": "evil", "dest": str(tmp_path)}, "items": [ok_item]},
        {"kind": "multi", "options": {"preset": "h264", "dest": "relative"}, "items": [ok_item]},
        {"kind": "weird", "options": {"preset": "h264", "dest": str(tmp_path)}, "items": [ok_item]},
        {"kind": "multi", "options": {"preset": "h264", "dest": str(tmp_path)},
         "items": [{**ok_item, "segments": [{"start": 5, "end": 1}]}]},
        {"kind": "multi", "options": {"preset": "h264", "dest": str(tmp_path)},
         "items": [{**ok_item, "preset": "nope"}]},
        {"kind": "multi", "options": {"preset": "h264", "dest": str(tmp_path)}, "items": [ok_item] * 2001},
    ]
    for b in bad:
        assert req(server, "POST", "/api/batches", b, headers=session["api"])[0] == 400
    assert req(server, "POST", "/api/batches/nope/pause", {}, headers=session["api"])[0] == 404
    assert req(server, "POST", "/api/batches/nope/items/i1/pause", {}, headers=session["api"])[0] == 404


def test_batch_runs_records_archive_and_exports_failures(server, session, tmp_path, fast_batches):
    items = [{"url": "https://www.tiktok.com/@a/video/111", "title": "Good one", "index": 1,
              "extractor": "TikTok", "id": "111", "thumbnail": "/preview/abcdefgh123"},
             {"url": "https://www.tiktok.com/@a/video/fail", "title": "Broken one", "index": 2,
              "extractor": "TikTok", "id": "fail2", "thumbnail": "https://evil.example/x.png"}]
    status, _, body = _post_batch(server, session, items, tmp_path)
    assert status == 200, body
    b = json.loads(body)["batch"]
    assert b["items"][0]["thumbnail"] == "/preview/abcdefgh123"
    assert b["items"][1]["thumbnail"] is None                     # only our own /preview/ paths
    done = _wait(lambda: (x := _batch(server, session, b["id"])) and x["status"] == "done" and x)
    assert done["counts"]["done"] == 1 and done["counts"]["failed"] == 1
    failed = done["items"][1]
    assert failed["status"] == "failed" and failed["reason"] == "This video is unavailable."
    _wait(lambda: "tiktok 111" in server["ctx"].archive)          # written just after the item shows as done
    assert "tiktok 111" in server["ctx"].archive and "tiktok fail2" not in server["ctx"].archive
    # the jobs carry the batch link (for the Downloads panel)
    jobs = json.loads(req(server, "GET", "/api/jobs", headers=session["api"])[2])["jobs"]
    assert {j["batch"] for j in jobs if j["title"] in ("Good one", "Broken one")} == {b["id"]}
    # Export failed list (no window here -> a .txt in the batch's folder)
    status, _, body = req(server, "POST", f"/api/batches/{b['id']}/export", {}, headers=session["api"])
    assert status == 200, body
    path = Path(json.loads(body)["path"])
    assert path.parent == tmp_path and path.suffix == ".txt"
    text = path.read_text(encoding="utf-8-sig")
    assert "https://www.tiktok.com/@a/video/fail" in text and "This video is unavailable." in text
    assert "video/111" not in text
    # Retry failed: runs again (and fails again with the fake worker)
    status, _, body = req(server, "POST", f"/api/batches/{b['id']}/retry", {}, headers=session["api"])
    assert status == 200 and json.loads(body)["result"] == 1
    _wait(lambda: (x := _batch(server, session, b["id"])) and x["status"] == "done"
          and x["items"][1]["status"] == "failed")
    # The same video again: skipped thanks to the archive
    status, _, body = _post_batch(server, session, items[:1], tmp_path)
    again = json.loads(body)["batch"]
    assert again["items"][0]["status"] == "skipped" and again["status"] == "done"
    assert req(server, "POST", f"/api/batches/{again['id']}/remove", {}, headers=session["api"])[0] == 200
    assert _batch(server, session, again["id"]) is None


def test_batch_pause_item_and_cancel(server, session, tmp_path, fast_batches):
    items = [{"url": f"https://www.tiktok.com/@a/video/slow{i}", "title": f"Slow {i}", "index": i}
             for i in range(1, 4)]
    status, _, body = _post_batch(server, session, items, tmp_path)
    bid = json.loads(body)["batch"]["id"]
    b = _wait(lambda: (x := _batch(server, session, bid)) and x["counts"]["running"] == 2 and x)
    assert b["items"][2]["status"] == "waiting"                   # concurrency 2
    # Pause the batch: nothing new starts
    assert json.loads(req(server, "POST", f"/api/batches/{bid}/pause", {}, headers=session["api"])[2])["ok"]
    assert _batch(server, session, bid)["status"] == "paused"
    # Pause a running item: its worker is stopped and the item is held
    first = b["items"][0]
    proc = server["ctx"].jobs._procs.get(first["job_ids"][0])
    assert json.loads(req(server, "POST", f"/api/batches/{bid}/items/{first['id']}/pause", {},
                          headers=session["api"])[2])["ok"]
    _wait(lambda: _batch(server, session, bid)["items"][0]["status"] == "paused")
    if proc is not None:
        _wait(lambda: proc.poll() is not None)
    jobs = json.loads(req(server, "GET", "/api/jobs", headers=session["api"])[2])["jobs"]
    assert first["job_ids"][0] not in {j["id"] for j in jobs}      # the stopped attempt left the list
    assert _batch(server, session, bid)["items"][2]["status"] == "waiting"
    # Resume the item and the batch: it is queued again
    req(server, "POST", f"/api/batches/{bid}/items/{first['id']}/resume", {}, headers=session["api"])
    req(server, "POST", f"/api/batches/{bid}/resume", {}, headers=session["api"])
    _wait(lambda: _batch(server, session, bid)["counts"]["running"] == 2)
    # Cancel the whole batch: running workers killed, the rest cancelled
    assert json.loads(req(server, "POST", f"/api/batches/{bid}/cancel", {}, headers=session["api"])[2])["ok"]
    final = _wait(lambda: (x := _batch(server, session, bid)) and x["counts"]["running"] == 0 and x)
    assert final["status"] == "cancelled" and final["counts"]["cancelled"] == 3
    _wait(lambda: not server["ctx"].jobs._procs)
    tmpdir = server["tmp"] / "tmp"
    _wait(lambda: not list(tmpdir.glob("job-*")))


def test_batch_playlist_naming_options(server, session, tmp_path, fast_batches):
    items = [{"url": f"https://www.youtube.com/watch?v=v{i}", "title": f"V{i}", "index": i,
              "extractor": "Youtube", "id": f"name{i}"} for i in (12, 3)]
    items[1]["segments"] = [{"start": 1, "end": 4}]
    items[1]["preset"] = "wav"
    status, _, body = _post_batch(server, session, items, tmp_path, kind="playlist", title="My list",
                                  playlist_subfolder=True, index_prefix=True, keep_order=True)
    assert status == 200, body
    b = json.loads(body)["batch"]
    assert [it["index"] for it in b["items"]] == [3, 12]           # playlist order
    _wait(lambda: _batch(server, session, b["id"])["status"] == "done")
    ctx = server["ctx"]
    reqs = {j.request["url"]: j.request for j in ctx.jobs.jobs.values() if j.batch == b["id"]}
    r3, r12 = reqs["https://www.youtube.com/watch?v=v3"], reqs["https://www.youtube.com/watch?v=v12"]
    assert r3["extra_fields"] == {"playlist_title": "My list", "playlist_index": "03"}
    assert r12["extra_fields"]["playlist_index"] == "12"
    assert r3["index_prefix"] is True and r3["subfolder_template"].startswith("{playlist_title}")
    assert r3["preset"] == "wav" and r12["preset"] == "h264"       # the per-item override
    assert (r3["start"], r3["end"]) == (1.0, 4.0) and r12["start"] is None
    assert r12["quality"] == "480"
    # keep_order off: numbered 1..N in the order given
    status, _, body = _post_batch(server, session, [{**it, "id": "other" + it["id"]} for it in items], tmp_path,
                                  kind="playlist", title="L2", index_prefix=True, keep_order=False)
    b2 = json.loads(body)["batch"]
    _wait(lambda: _batch(server, session, b2["id"])["status"] == "done")
    nums = [j.request["extra_fields"]["playlist_index"] for j in sorted(
        (j for j in ctx.jobs.jobs.values() if j.batch == b2["id"]), key=lambda j: j.created)]
    assert nums == ["01", "02"]


def test_playlist_and_resolve_endpoints(server, session, monkeypatch):
    from magpie import app as appmod
    from magpie.engine.playlist import NotAPlaylist
    from magpie.engine.ytdl import EngineError, FriendlyError

    calls = []

    def fake_list_page(url, tools, settings, start, count, archive):
        calls.append((url, start, count))
        rows = [{"index": start + i, "url": f"https://www.youtube.com/watch?v=x{start + i}", "id": f"x{start + i}",
                 "extractor": "Youtube", "archive_key": f"youtube x{start + i}", "archived": False,
                 "title": f"T{start + i}", "uploader": "u", "duration": 60.0, "platform": "youtube",
                 "thumbnail_url": "https://i.ytimg.com/vi/x/1.jpg", "status": "ok", "note": "", "selectable": True}
                for i in range(count)]
        return ({"title": "Edits", "uploader": "u", "platform": "youtube", "url": url, "total": 3,
                 "start": start, "entries": rows[: max(0, 4 - start)], "more": start == 1}, yt_dlp.YoutubeDL({}))

    monkeypatch.setattr(appmod, "list_page", fake_list_page)
    url = "https://www.youtube.com/watch?v=abcdefghijk&list=PLabc"
    status, _, body = req(server, "POST", "/api/playlist", {"url": url, "count": 2}, headers=session["api"])
    assert status == 200, body
    page = json.loads(body)
    assert calls[-1] == ("https://www.youtube.com/playlist?list=PLabc", 1, 2)   # the playlist page itself
    assert page["kind"] == "playlist" and page["title"] == "Edits" and page["more"]
    thumb = page["entries"][0]["thumbnail"]
    assert re.fullmatch(r"/preview/[\w-]+", thumb) and "thumbnail_url" not in page["entries"][0]
    status, _, body = req(server, "POST", "/api/playlist", {"url": url, "start": 3, "count": 2,
                                                            "list_id": page["list_id"]}, headers=session["api"])
    page2 = json.loads(body)
    assert page2["list_id"] == page["list_id"] and [e["index"] for e in page2["entries"]] == [3]

    def not_a_playlist(*a):
        raise NotAPlaylist("x")

    monkeypatch.setattr(appmod, "list_page", not_a_playlist)
    status, _, body = req(server, "POST", "/api/playlist", {"url": "https://x.com/a/status/1"}, headers=session["api"])
    assert json.loads(body)["kind"] == "video"

    def bad_link(url, *a):
        raise EngineError(FriendlyError("unavailable", "This video is unavailable.", "404", False))

    monkeypatch.setattr(appmod, "resolve_link", bad_link)
    status, _, body = req(server, "POST", "/api/resolve", {"url": "https://www.tiktok.com/@a/video/0"},
                          headers=session["api"])
    row = json.loads(body)["row"]
    assert status == 200 and row["status"] == "error" and row["note"] == "This video is unavailable."
    assert row["selectable"] is True and row["platform"] == "tiktok"
    assert req(server, "POST", "/api/resolve", {"url": "not a link"}, headers=session["api"])[0] == 400


@pytest.mark.parametrize("sent, shown", [("text/html; charset=utf-8", "application/octet-stream"), ("text/javascript", "application/octet-stream"),
                                         ("image/svg+xml", "application/octet-stream"), ("video/mp4", "video/mp4")])
def test_a_site_cannot_put_a_page_behind_a_preview_id(server, session, monkeypatch, sent, shown):
    from magpie import app as appmod
    from magpie.preview import Upstream
    monkeypatch.setattr(appmod, "fetch", lambda *a: Upstream(200, {"content-type": sent}, body=iter([b"x"])))
    monkeypatch.setattr(appmod.PreviewRegistry, "lookup", lambda self, rid: (None, None))
    status, headers, _ = req(server, "GET", "/preview/any", headers=session["page"])
    assert status == 200 and headers["content-type"].split(";")[0] == shown
