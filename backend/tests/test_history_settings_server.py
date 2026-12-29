"""
History, settings and engine endpoints against the real local server (fake worker, temporary data folder):
settings validation (cookies, folders, engine), history (jobs + batches, search,
open/remove/clear), job retry, archive view/clear, update endpoints, diagnostics log.
"""
from __future__ import annotations

import json
import time

import pytest

from test_server import _item, _wait, req, server, session, site  # noqa: F401  (fixtures)

from magpie import desktop, diagnostics


def _settings(server, session, body):
    status, _, raw = req(server, "POST", "/api/settings", body, headers=session["api"])
    return status, json.loads(raw)


def test_cookie_settings_store_only_choice_and_path(server, session, tmp_path):
    f = tmp_path / "cookies.txt"
    f.write_text("# Netscape HTTP Cookie File\n.x.com\tTRUE\t/\tTRUE\t0\tauth_token\tSECRET-VALUE\n")
    status, r = _settings(server, session, {"cookies": {"x": {"mode": "file", "path": str(f)},
                                                        "instagram": {"mode": "firefox"},
                                                        "youtube": {"mode": "none"}}})
    assert status == 200, r
    assert r["settings"]["cookies"] == {"x": {"mode": "file", "path": str(f)}, "instagram": {"mode": "firefox"}}
    saved = (server["tmp"] / "settings.json").read_text(encoding="utf-8")
    assert "SECRET-VALUE" not in saved and str(f).replace("\\", "\\\\") in saved
    for bad in ({"cookies": {"x": {"mode": "chrome"}}}, {"cookies": {"x": {"mode": "file", "path": "nope.txt"}}},
                {"cookies": {"x": {"mode": "file", "path": str(tmp_path / "missing.txt")}}},
                {"cookies": {"myspace": {"mode": "firefox"}}}, {"cookies": "firefox"}):
        status, r = _settings(server, session, bad)
        assert status == 400 and r["error"]["message"], bad
    status, r = _settings(server, session, {"cookies": {}})
    assert status == 200 and r["settings"]["cookies"] == {}
    # the log never received the cookie contents
    log = server["tmp"] / "logs" / "magpie.log"
    assert not log.exists() or "SECRET-VALUE" not in log.read_text(encoding="utf-8", errors="replace")


def test_engine_and_folder_settings(server, session, tmp_path):
    status, r = _settings(server, session, {"update_channel": "nightly", "update_check": False,
                                            "watch_clipboard": True, "ask_every_time": True,
                                            "platform_dirs": {"tiktok": str(tmp_path), "x": ""}})
    assert status == 200, r
    s = r["settings"]
    assert s["update_channel"] == "nightly" and s["update_check"] is False and s["watch_clipboard"] is True
    assert s["platform_dirs"] == {"tiktok": str(tmp_path)}
    for bad in ({"update_channel": "beta"}, {"update_check": "yes"}, {"watch_clipboard": 1},
                {"platform_dirs": {"tiktok": "relative"}}, {"platform_dirs": {"myspace": str(tmp_path)}},
                {"platform_dirs": []}, {"last_update_check": 5}, {"window": {}}):
        assert _settings(server, session, bad)[0] == 400, bad
    _settings(server, session, {"update_channel": "stable", "update_check": True, "watch_clipboard": False,
                                "ask_every_time": False, "platform_dirs": {}})


def test_state_has_update_and_login_info(server, session):
    st = json.loads(req(server, "GET", "/api/state", headers=session["api"])[2])
    assert st["update"]["channel"] in ("stable", "nightly") and "status" in st["update"]
    assert st["cookie_platforms"] == ["youtube", "twitch", "tiktok", "x", "instagram", "soundcloud"]
    assert isinstance(st["firefox_profile"], bool)


def test_sample_filename_preview(server, session):
    status, _, body = req(server, "POST", "/api/filename",
                          {"sample": True, "template": "{uploader} - {title} [{in}-{out}].{ext}",
                           "subfolder_template": "{platform}/{uploader}"}, headers=session["api"])
    assert status == 200
    r = json.loads(body)
    assert r["name"] == "Some Channel - My video - the good part [1m23s-1m53s].mp4"
    assert r["subfolder"].replace("/", "\\") == "youtube\\Some Channel"


def _jobs(server, session):
    return json.loads(req(server, "GET", "/api/jobs", headers=session["api"])[2])["jobs"]


def _history(server, session, **params):
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    status, _, body = req(server, "GET", f"/api/history?{qs}", headers=session["api"])
    assert status == 200, body
    return json.loads(body)


def test_history_records_jobs_and_retry(server, session, tmp_path):
    _item(server, "histitem")
    status, _, body = req(server, "POST", "/api/jobs", {"item_id": "histitem", "preset": "h264", "dest": str(tmp_path),
                                                        "segments": [{"start": 3, "end": 7}]}, headers=session["api"])
    jid = json.loads(body)["jobs"][0]["id"]
    _wait(lambda: any(e["id"] == jid for e in _history(server, session)["entries"]))
    entry = next(e for e in _history(server, session)["entries"] if e["id"] == jid)
    assert entry["status"] == "done" and entry["start"] == 3 and entry["end"] == 7 and entry["exists"]
    assert entry["path"] == str(tmp_path / "clip.mp4") and entry["preset"] == "h264"
    # search by title (the fake item's title) and by something that isn't there
    title_word = entry["title"].split()[0] if entry["title"] else "clip"
    assert any(e["id"] == jid for e in _history(server, session, q=title_word)["entries"])
    assert _history(server, session, q="zzzz-nothing")["total"] == 0
    # open/reveal/copy act only on an existing file of a finished entry
    (tmp_path / "clip.mp4").unlink()
    status, _, body = req(server, "POST", f"/api/history/downloads/{jid}/open", {}, headers=session["api"])
    assert status == 404 and b"isn't there" in body
    assert req(server, "POST", f"/api/history/downloads/{jid}/delete-disk", {}, headers=session["api"])[0] == 404
    assert req(server, "POST", "/api/history/downloads/nope/open", {}, headers=session["api"])[0] == 404
    assert json.loads(req(server, "POST", f"/api/history/downloads/{jid}/remove", {}, headers=session["api"])[2])["ok"]
    assert not any(e["id"] == jid for e in _history(server, session)["entries"])

    # a failing download: in the history with its reason, and Retry starts it again
    server["ctx"].previews.item("histitem").url = "https://www.tiktok.com/@a/video/fail"
    _, _, body = req(server, "POST", "/api/jobs", {"item_id": "histitem", "preset": "h264", "dest": str(tmp_path)},
                     headers=session["api"])
    fid = json.loads(body)["jobs"][0]["id"]
    _wait(lambda: any(j["id"] == fid and j["status"] == "error" for j in _jobs(server, session)))
    failed = _wait(lambda: next((e for e in _history(server, session, status="error")["entries"] if e["id"] == fid), None))
    assert failed["error"]["message"] == "This video is unavailable."
    status, _, body = req(server, "POST", f"/api/jobs/{fid}/retry", {}, headers=session["api"])
    assert status == 200, body
    new = json.loads(body)["job"]
    assert new["id"] != fid and new["start"] is None
    assert not any(j["id"] == fid for j in _jobs(server, session))     # the old attempt left the list
    _wait(lambda: any(j["id"] == new["id"] and j["status"] == "error" for j in _jobs(server, session)))
    assert req(server, "POST", f"/api/jobs/{new['id']}/retry", {}, headers=session["api"])[0] == 200
    assert req(server, "POST", "/api/jobs/nope/retry", {}, headers=session["api"])[0] == 409


def test_history_keeps_batches_with_reasons(server, session, tmp_path, monkeypatch):
    copied = []
    monkeypatch.setattr(desktop, "copy_text", copied.append)          # leave the real clipboard alone
    req(server, "POST", "/api/settings", {"batch_delay_seconds": 0}, headers=session["api"])
    items = [{"url": "https://www.tiktok.com/@a/video/h1", "title": "Hist good", "index": 1},
             {"url": "https://www.tiktok.com/@a/video/fail-h", "title": "Hist broken", "index": 2}]
    status, _, body = req(server, "POST", "/api/batches", {"kind": "playlist", "title": "History list",
                          "options": {"preset": "h264", "dest": str(tmp_path)}, "items": items}, headers=session["api"])
    bid = json.loads(body)["batch"]["id"]
    try:
        _wait(lambda: any(b["id"] == bid and b["status"] == "done"
                          for b in _history(server, session, kind="batches")["batches"]))
        listed = next(b for b in _history(server, session, kind="batches", q="History")["batches"] if b["id"] == bid)
        assert listed["counts"]["done"] == 1 and listed["counts"]["failed"] == 1 and listed["live"]
        status, _, body = req(server, "GET", f"/api/history/batches/{bid}", headers=session["api"])
        b = json.loads(body)["batch"]
        assert [i["status"] for i in b["items"]] == ["done", "failed"]
        assert b["items"][1]["reason"] == "This video is unavailable."
        assert b["items"][0]["paths"] == [str(tmp_path / "clip.mp4")]
        # the batch's finished file is in the downloads history too; its failure is on the item only
        entries = _history(server, session, q="Hist")["entries"]
        assert [e["status"] for e in entries if e["batch_id"] == bid] == ["done"]
        status, _, body = req(server, "POST", f"/api/history/batches/{bid}/copy_failed", {}, headers=session["api"])
        assert status == 200
        assert "fail-h" in json.loads(body)["text"] and "video/h1" not in json.loads(body)["text"]
        assert copied == [json.loads(body)["text"]]
        # removing it from the live list doesn't remove it from history
        req(server, "POST", f"/api/batches/{bid}/remove", {}, headers=session["api"])
        assert req(server, "GET", f"/api/history/batches/{bid}", headers=session["api"])[0] == 200
        assert json.loads(req(server, "POST", f"/api/history/batches/{bid}/remove", {}, headers=session["api"])[2])["ok"]
        assert req(server, "GET", f"/api/history/batches/{bid}", headers=session["api"])[0] == 404
    finally:
        req(server, "POST", "/api/settings", {"batch_delay_seconds": 3}, headers=session["api"])


def test_history_clear_and_bad_queries(server, session):
    assert req(server, "GET", "/api/history?kind=evil", headers=session["api"])[0] == 400
    assert req(server, "GET", "/api/history?offset=abc", headers=session["api"])[0] == 400
    assert req(server, "POST", "/api/history/clear", {}, headers=session["api"])[0] == 200
    assert _history(server, session)["total"] == 0 and _history(server, session, kind="batches")["total"] == 0


def test_archive_view_and_clear(server, session):
    ctx = server["ctx"]
    ctx.archive.add("youtube viewme")
    r = json.loads(req(server, "GET", "/api/archive", headers=session["api"])[2])
    assert r["count"] >= 1 and "youtube viewme" in r["lines"] and r["file"] == "data\\archive.txt"
    r = json.loads(req(server, "POST", "/api/archive/clear", {}, headers=session["api"])[2])
    assert r["cleared"] >= 1 and len(ctx.archive) == 0
    r = json.loads(req(server, "GET", "/api/archive", headers=session["api"])[2])
    assert r["count"] == 0 and r["backup"] is True


def test_update_endpoints_without_network(server, session):
    status, _, body = req(server, "GET", "/api/update", headers=session["api"])
    assert status == 200 and json.loads(body)["update"]["channel"] == "stable"
    status, _, body = req(server, "POST", "/api/update/check", {}, headers=session["api"])
    st = json.loads(body)["update"]
    assert status == 200 and st["status"] == "error" and "PyPI" in st["message"]     # PyPI is stubbed out
    server["ctx"].updater.status, server["ctx"].updater.latest = "available", "2026.12.19.1.dev0"
    _settings(server, session, {"update_channel": "nightly"})          # another channel: old answer gone
    st = json.loads(req(server, "GET", "/api/update", headers=session["api"])[2])["update"]
    assert st["status"] == "idle" and st["latest"] is None and st["channel"] == "nightly"
    _settings(server, session, {"update_channel": "stable"})
    assert req(server, "POST", "/api/update/explode", {}, headers=session["api"])[0] == 404
    assert req(server, "GET", "/api/update/check", headers=session["api"])[0] == 405


def test_update_refused_while_a_download_runs(server, session, tmp_path):
    _item(server, "updbusy")
    _, _, body = req(server, "POST", "/api/jobs", {"item_id": "updbusy", "preset": "h264", "dest": str(tmp_path),
                                                   "segments": [{"start": 999, "end": 1000}]}, headers=session["api"])
    jid = json.loads(body)["jobs"][0]["id"]
    try:
        status, _, body = req(server, "POST", "/api/update/start", {}, headers=session["api"])
        assert status == 409 and b"downloads" in body
    finally:
        req(server, "POST", f"/api/jobs/{jid}/cancel", {}, headers=session["api"])


def test_diagnostics_log_is_redacted(server, session, monkeypatch, tmp_path):
    fake = {"magpie": "0.5.0", "python": "3.12.10", "os": "Windows-11", "yt_dlp": "2026.12.12",
            "yt_dlp_channel": "stable", "yt_dlp_ejs": "0.9.0", "ffmpeg": "9.1", "ffprobe": "9.1", "deno": "2.9.9",
            "webview2": "143", "starlette": "1", "uvicorn": "1", "pywebview": "6.2.1", "nvenc_h264": True,
            "encoders": {"dnxhd": True}, "ffmpeg_path": "D:\\Tools\\Secret\\ffmpeg.exe", "deno_path": "",
            "js_runtime_detected": True, "ejs_detected": True, "ytdlp_header": []}
    monkeypatch.setattr(diagnostics, "collect", lambda settings=None: dict(fake))
    server["ctx"].last_report = None
    ck = tmp_path / "secret-cookies.txt"
    ck.write_text("x")
    _settings(server, session, {"cookies": {"x": {"mode": "file", "path": str(ck)}}})
    try:
        status, _, body = req(server, "GET", "/api/diagnostics", headers=session["api"])
        rep = json.loads(body)["report"]
        assert status == 200 and rep["cookies"]["x"] == "file" and "ffmpeg_path" not in rep
        status, _, body = req(server, "POST", "/api/diagnostics/log", {"action": "text"}, headers=session["api"])
        text = json.loads(body)["text"]
        assert status == 200 and "MAGPIE debug log" in text and "x=file" in text
        assert "secret-cookies" not in text and "Secret\\ffmpeg" not in text
        assert req(server, "POST", "/api/diagnostics/log", {"action": "save"}, headers=session["api"])[0] == 409
        assert req(server, "POST", "/api/diagnostics/log", {"action": "mail"}, headers=session["api"])[0] == 400
    finally:
        _settings(server, session, {"cookies": {}})


def test_pick_folder_needs_window_and_valid_start(server, session):
    assert req(server, "POST", "/api/pick-folder", {}, headers=session["api"])[0] == 409
    assert req(server, "POST", "/api/pick-folder", {"start": "relative"}, headers=session["api"])[0] == 409


def test_new_routes_keep_the_security_checks(server, session):
    for method, path in (("GET", "/api/history"), ("GET", "/api/archive"), ("POST", "/api/archive/clear"),
                         ("POST", "/api/update/start"), ("GET", "/api/diagnostics"), ("POST", "/api/history/clear")):
        body = {} if method == "POST" else None
        assert req(server, method, path, body)[0] == 403                                          # no session
        assert req(server, method, path, body, headers={**session["api"], "Origin": "https://evil.example"})[0] == 403
        assert req(server, method, path, body, headers=session["api"], host="evil.example")[0] == 403
