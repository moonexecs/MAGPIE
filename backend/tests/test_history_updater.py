"""
Pieces without a server: history DB, cookie options, the update command and
checks, redaction, the debug log, clipboard link filter, single instance, icon, ETA.
No network: PyPI is replaced by canned JSON (see conftest.py), pip by a fake runner.
"""
from __future__ import annotations

import os
import struct
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from magpie import clipboard, config, cookies, diagnostics, instance, updater
from magpie.engine.archive import Archive
from magpie.engine.ytdl import base_options, cookie_options
from magpie.engine.tools import Tools
from magpie.history import History, failed_text
from magpie.jobs import estimate_eta
from magpie.redact import redact


# --- history DB ------------------------------------------------------------------------

def _job(jid, status, url="https://youtu.be/abc", title="A title", batch=None, path=None, error=None, **req):
    return SimpleNamespace(id=jid, status=status, title=title, platform="youtube", created=time.time(),
                           finished=time.time(), path=path, size=123 if path else None, method="one-pass",
                           warnings=["note"], error=error, batch=batch, batch_item="i1" if batch else None,
                           request={"url": url, "preset": "h264", "quality": "1080", "start": req.get("start"),
                                    "end": req.get("end"), "dest": "D:\\Clips"})


@pytest.fixture
def hist(tmp_path):
    h = History(tmp_path / "history.db")
    yield h
    h.close()


def test_history_records_only_final_jobs(hist):
    assert not hist.record_job(_job("q", "queued"))
    assert not hist.record_job(_job("r", "running"))
    assert not hist.record_job(_job("c", "cancelled"))                     # cancelled singles aren't history
    assert hist.record_job(_job("d", "done", path="D:\\Clips\\a.mp4", start=1.5, end=9))
    assert hist.record_job(_job("e", "error", error={"code": "private", "message": "This video is private."}))
    assert not hist.record_job(_job("be", "error", batch="b1"))           # batch failures live on the item
    assert hist.record_job(_job("bd", "done", batch="b1", path="D:\\Clips\\b.mp4"))
    r = hist.downloads()
    assert r["total"] == 3
    by_id = {e["id"]: e for e in r["entries"]}
    assert by_id["d"]["start"] == 1.5 and by_id["d"]["end"] == 9 and by_id["d"]["warnings"] == ["note"]
    assert by_id["d"]["error"] is None
    assert by_id["e"]["error"] == {"code": "private", "message": "This video is private."}
    assert by_id["bd"]["batch_id"] == "b1"
    # recording the same job again replaces it (no duplicate rows)
    hist.record_job(_job("d", "done", path="D:\\Clips\\a.mp4"))
    assert hist.downloads()["total"] == 3


def test_history_search(hist):
    hist.record_job(_job("1", "done", title="Green screen explosion", path="D:\\Clips\\x.mov"))
    hist.record_job(_job("2", "done", title="Cat video", url="https://www.tiktok.com/@a/video/9"))
    hist.record_job(_job("3", "error", title="100% real", error={"code": "x", "message": "Region locked"}))
    assert [e["id"] for e in hist.downloads("green")["entries"]] == ["1"]
    assert [e["id"] for e in hist.downloads("screen GREEN")["entries"]] == ["1"]     # every word, any case
    assert [e["id"] for e in hist.downloads("tiktok")["entries"]] == ["2"]
    assert [e["id"] for e in hist.downloads("region")["entries"]] == ["3"]          # the failure reason
    assert [e["id"] for e in hist.downloads("100%")["entries"]] == ["3"]            # % is literal
    assert hist.downloads("%")["total"] == 1
    assert hist.downloads("_")["total"] == 0
    assert hist.downloads("", status="error")["total"] == 1
    assert hist.downloads("", limit=1)["total"] == 3 and len(hist.downloads("", limit=1)["entries"]) == 1


def _batch(status="running", items=None):
    items = items or [
        {"id": "i1", "index": 1, "url": "https://youtu.be/a", "title": "One", "platform": "youtube",
         "status": "done", "reason": "", "paths": ["D:\\x\\1.mp4"], "preset": "h264", "quality": "best",
         "segments": [{"start": None, "end": None}]},
        {"id": "i2", "index": 2, "url": "https://youtu.be/b", "title": "Two", "platform": "youtube",
         "status": "failed", "reason": "This video is private.", "paths": [], "preset": "h264", "quality": "best",
         "segments": []},
        {"id": "i3", "index": 3, "url": "https://youtu.be/c", "title": "Three", "platform": "youtube",
         "status": "waiting", "reason": "", "paths": [], "preset": "h264", "quality": "best", "segments": []},
    ]
    return {"id": "b1", "title": "My list", "kind": "playlist", "status": status, "dest": "D:\\x",
            "created": time.time(), "finished": None, "options": {"preset": "h264"},
            "counts": {"done": 1, "failed": 1, "waiting": 1, "total": 3}, "items": items}


def test_history_batches_write_only_changed_items(hist):
    b = _batch()
    assert hist.record_batch(b) == 3
    assert hist.record_batch(b) == 0                                   # nothing changed
    b["items"][2] = {**b["items"][2], "status": "running"}
    assert hist.record_batch(b) == 1
    stored = hist.batch("b1")
    assert stored["title"] == "My list" and stored["options"] == {"preset": "h264"}
    assert [i["status"] for i in stored["items"]] == ["done", "failed", "running"]
    assert stored["items"][1]["reason"] == "This video is private."
    assert stored["items"][0]["paths"] == ["D:\\x\\1.mp4"]
    assert hist.batches("two")["total"] == 1                           # an item title matches
    assert hist.batches("private")["total"] == 1                       # a failure reason matches
    assert hist.batches("nothing")["total"] == 0
    text = failed_text(stored)
    assert "https://youtu.be/b" in text and "This video is private." in text and "youtu.be/a" not in text


def test_history_marks_unfinished_batches_interrupted(tmp_path):
    h = History(tmp_path / "h.db")
    h.record_batch(_batch(status="running"))
    h.close()
    h2 = History(tmp_path / "h.db")                                    # MAGPIE restarted
    b = h2.batch("b1")
    assert b["status"] == "interrupted" and b["finished"]
    assert [i["status"] for i in b["items"]] == ["done", "failed", "interrupted"]
    assert b["items"][2]["reason"] == "MAGPIE was closed first"
    h2.close()


def test_history_remove_and_clear(hist):
    hist.record_job(_job("1", "done"))
    hist.record_batch(_batch(status="done"))
    other = {**_batch(status="running"), "id": "b2"}
    hist.record_batch(other)
    assert hist.remove_download("1") and not hist.remove_download("1")
    assert not hist.remove_batch("b1", live=True)
    hist.clear(keep_batches={"b2"})                                    # a running batch is kept
    assert hist.counts() == {"downloads": 0, "batches": 1}
    assert hist.batch("b2")["items"]
    assert hist.remove_batch("b2") and hist.counts()["batches"] == 0


def test_history_file_lives_in_data_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    h = History()
    assert h.path == tmp_path / "history.db" and h.path.is_file()
    h.close()


# --- archive view / clear -------------------------------------------------------------------

def test_archive_lines_and_clear_keeps_backup(tmp_path):
    a = Archive(tmp_path / "archive.txt")
    a.add("youtube abc")
    a.add("tiktok 123")
    assert a.lines() == ["youtube abc", "tiktok 123"] and a.lines(1) == ["tiktok 123"]
    assert a.clear() == 2
    assert len(a) == 0 and "youtube abc" not in a and a.lines() == []
    assert (tmp_path / "archive.txt.bak").read_text().split() == ["youtube", "abc", "tiktok", "123"]
    a.add("x 1")
    assert a.clear() == 1                                              # the old backup is replaced
    assert (tmp_path / "archive.txt.bak").read_text().strip() == "x 1"
    assert Archive(tmp_path / "none.txt").clear() == 0


# --- cookies ----------------------------------------------------------------------------------

def test_cookie_options_per_mode(tmp_path):
    f = tmp_path / "x.txt"
    settings = {"cookies": {"instagram": {"mode": "firefox"}, "x": {"mode": "file", "path": str(f)},
                            "tiktok": {"mode": "file"}}}
    assert cookie_options("instagram", settings) == {"cookiesfrombrowser": ("firefox",)}
    assert cookie_options("x", settings) == {"cookiefile": str(f)}
    assert cookie_options("tiktok", settings) == {}                     # file mode without a path
    assert cookie_options("youtube", settings) == {}
    assert cookie_options("youtube", {}) == {}


def test_base_options_use_only_that_platforms_cookies(tmp_path):
    tools = Tools(ffmpeg=None, ffprobe=None, deno=None)
    settings = {"cookies": {"instagram": {"mode": "firefox"}}}
    assert base_options(tools, settings, "https://www.instagram.com/reel/abc/")["cookiesfrombrowser"] == ("firefox",)
    opts = base_options(tools, settings, "https://www.tiktok.com/@a/video/1")
    assert "cookiesfrombrowser" not in opts and "cookiefile" not in opts


def test_cookie_setting_validation(tmp_path):
    f = tmp_path / "cookies.txt"
    f.write_text("# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tTRUE\t0\tsid\tSECRET\n")
    ok = cookies.validate({"youtube": {"mode": "none"}, "instagram": {"mode": "firefox"},
                           "x": {"mode": "file", "path": f'"{f}"'}, "twitch": None})
    assert ok == {"instagram": {"mode": "firefox"}, "x": {"mode": "file", "path": str(f)}}
    for bad in ("x", [], {"facebook": {"mode": "firefox"}}, {"x": {"mode": "chrome"}}, {"x": "firefox"},
                {"x": {"mode": "file"}}, {"x": {"mode": "file", "path": "relative.txt"}},
                {"x": {"mode": "file", "path": str(tmp_path / "missing.txt")}},
                {"x": {"mode": "file", "path": str(tmp_path)}},
                {"x": {"mode": "file", "path": "\\\\server\\share\\c.txt"}}):
        with pytest.raises(cookies.CookieSettingError):
            cookies.validate(bad)
    wrong_ext = tmp_path / "cookies.sqlite"
    wrong_ext.write_text("x")
    with pytest.raises(cookies.CookieSettingError, match=r"\.txt"):
        cookies.validate({"x": {"mode": "file", "path": str(wrong_ext)}})


def test_cookie_summary_has_no_paths(tmp_path):
    f = tmp_path / "cookies.txt"
    f.write_text("x")
    s = {"cookies": {"x": {"mode": "file", "path": str(f)}, "tiktok": {"mode": "file", "path": str(tmp_path / "gone.txt")},
                     "instagram": {"mode": "firefox"}}}
    out = cookies.summary(s)
    assert out == {"youtube": "none", "twitch": "none", "tiktok": "file (missing)", "x": "file", "instagram": "firefox", "soundcloud": "none"}
    assert str(tmp_path) not in repr(out)


# --- update engine --------------------------------------------------------------------------

PYPI = {
    "info": {"version": "2026.12.18"},
    "releases": {
        "2026.12.12": [{"yanked": False}],
        "2026.12.18": [{"yanked": False}],
        "2026.12.19": [{"yanked": True}],                       # yanked: never offered
        "2026.12.19.231502.dev0": [{"yanked": False}],          # a nightly (PyPI pre-release)
        "2026.12.20.010203.dev0": [],                           # no files
        "not-a-version": [{"yanked": False}],
    },
}


def test_version_order():
    pv = updater.parse_version
    assert pv("2026.12.18") > pv("2026.12.12") > pv("2026.2.30")
    assert pv("2026.12.19.231502.dev0") > pv("2026.12.18")
    assert pv("2026.12.18.1") > pv("2026.12.18")
    assert updater.is_prerelease("2026.12.19.231502.dev0") and not updater.is_prerelease("2026.12.18")
    # pip/importlib spell an installed nightly without the dot and the 0 (seen for real)
    assert updater.same_version("2026.12.18.232715dev", "2026.12.18.232715.dev0")
    assert not updater.same_version("2026.12.18", "2026.12.18.232715.dev0")
    assert not updater.same_version(None, "2026.12.18")


def test_latest_from_pypi_per_channel():
    assert updater.latest_from_pypi(PYPI, "stable") == "2026.12.18"
    assert updater.latest_from_pypi(PYPI, "nightly") == "2026.12.19.231502.dev0"
    assert updater.latest_from_pypi({"releases": {}}, "stable") is None


def test_update_command_is_exact_and_binary_only():
    cmd = updater.update_command("2026.12.18", python="C:\\venv\\python.exe")
    assert cmd == ["C:\\venv\\python.exe", "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                   "--only-binary=:all:", "yt-dlp[default]==2026.12.18"]
    assert updater.update_command("2026.12.19.231502.dev0", python="p")[-1] == "yt-dlp[default]==2026.12.19.231502.dev0"
    for bad in ("1.0; rm -rf /", "2026.12.18 --index-url=http://evil", "", "latest"):
        with pytest.raises(ValueError):
            updater.update_command(bad, python="p")


def _updater(settings, versions, runner=None, busy=False):
    events, saved = [], []
    it = iter(versions)
    u = updater.Updater(settings, lambda: saved.append(1), events.append, busy=lambda: busy,
                        fetch=lambda: PYPI, runner=runner, version_of=lambda: next(it))
    return u, events, saved


def test_check_once_a_day_and_banner_state():
    settings = {"update_channel": "stable", "update_check": True, "last_update_check": 0}
    u, events, saved = _updater(settings, ["2026.12.12"])
    assert u.due()
    st = u.check()
    assert st["status"] == "available" and st["current"] == "2026.12.12" and st["latest"] == "2026.12.18"
    assert "2026.12.18 is available" in st["message"]
    assert saved and settings["last_update_check"] > 0 and not u.due()
    assert u.due(now=time.time() + updater.CHECK_EVERY + 1)
    assert events[0]["update"]["status"] == "checking" and events[-1]["update"]["status"] == "available"
    settings["update_check"] = False
    assert not u.due(now=time.time() + 10 * updater.CHECK_EVERY)


def test_check_up_to_date_and_nightly_back_to_stable():
    u, _, _ = _updater({"update_channel": "stable"}, ["2026.12.18"])
    assert u.check()["status"] == "current"
    # on a nightly, the stable channel offers the latest stable (a step back, said plainly)
    u, _, _ = _updater({"update_channel": "stable"}, ["2026.12.19.231502.dev0"])
    st = u.check()
    assert st["status"] == "available" and "you have 2026.12.19.231502.dev0" in st["message"]


def test_check_without_network_is_a_plain_error():
    u = updater.Updater({}, lambda: None, lambda e: None, fetch=lambda: (_ for _ in ()).throw(OSError("offline")),
                        version_of=lambda: "2026.12.12")
    st = u.check()
    assert st["status"] == "error" and "PyPI" in st["message"]


def _wait(fn, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    raise AssertionError("timed out")


def test_update_runs_pip_and_reports_old_to_new():
    calls = []

    def runner(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, stdout="Successfully installed yt-dlp-2026.12.18\n", stderr="")

    u, events, _ = _updater({"update_channel": "stable"}, ["2026.12.12", "2026.12.18"], runner=runner)
    assert u.start() == (True, "Updating…")
    _wait(lambda: u.status in ("done", "error"))
    assert u.status == "done" and u.old == "2026.12.12" and u.new == "2026.12.18"
    assert "2026.12.12 → 2026.12.18" in u.message
    cmd, kw = calls[0]
    assert cmd[-1] == "yt-dlp[default]==2026.12.18" and "--only-binary=:all:" in cmd
    assert kw.get("creationflags") is not None and "shell" not in kw
    assert any("Successfully installed" in ln for ln in u.output)


def test_update_refused_while_downloading_and_failure_is_reported():
    u, _, _ = _updater({}, ["2026.12.12"], busy=True)
    started, msg = u.start()
    assert not started and "downloads" in msg

    def failing(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ERROR: No matching distribution")

    u, _, _ = _updater({}, ["2026.12.12", "2026.12.12"], runner=failing)
    u.start()
    _wait(lambda: u.status in ("done", "error"))
    assert u.status == "error" and "exit code 1" in u.message and "2026.12.12" in u.message


def test_nightly_update_counts_as_done_despite_spelling():
    runner = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")  # noqa: E731
    u, _, _ = _updater({"update_channel": "nightly"}, ["2026.12.18", "2026.12.19.231502dev"], runner=runner)
    u.start()
    _wait(lambda: u.status in ("done", "error"))
    assert u.status == "done", u.message


def test_update_skips_pip_when_current():
    ran = []
    u, _, _ = _updater({}, ["2026.12.18"], runner=lambda *a, **k: ran.append(a))
    u.start()
    _wait(lambda: u.status != "updating")
    assert u.status == "current" and not ran and "Already up to date" in u.message


# --- redaction + debug log ----------------------------------------------------------------------

def test_redact_emails_ips_and_paths():
    text = ("mail me at some.one+x@example.co.uk from 203.0.113.9 and 2001:db8:85a3:0:0:8a2e:370:7334 "
            "or fe80::1ff:fe23:4567:890a; server 127.0.0.1:8000; yt-dlp 2026.12.18 at 1:02:03.250 "
            "webview 143.0.3650.75")
    out = redact(text)
    assert "some.one" not in out and "<email>" in out
    assert "203.0.113.9" not in out and "2001:db8" not in out and "fe80::" not in out
    assert "127.0.0.1:8000" in out and "2026.12.18" in out and "1:02:03.250" in out and "143.0.3650.75" in out
    p = redact("saved D:\\Clips\\Secret project\\clip.mp4 and E:\\a\\b\\c.txt", paths=True)
    assert "Secret project" not in p and "D:\\…\\clip.mp4" in p and "E:\\…\\c.txt" in p
    assert "Secret project" in redact("D:\\Clips\\Secret project\\clip.mp4")      # only when asked
    # a path printed as a Python string has doubled backslashes
    r = redact("{'cachedir': 'D:\\\\Clips\\\\Secret project\\\\cache', 'x': 1}", paths=True)
    assert "Secret project" not in r and "D:\\…\\cache'" in r


def test_debug_log_has_no_cookie_paths_or_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    (tmp_path / "magpie.log").write_text("INFO saved D:\\Private stuff\\clip.mp4\nCookie: sid=SECRET\n",
                                            encoding="utf-8")
    ck = tmp_path / "my-cookies.txt"
    ck.write_text("sid SECRET-COOKIE")
    settings = {**config.DEFAULT_SETTINGS, "download_dir": "D:\\Private stuff", "platform_dirs": {"x": "D:\\X"},
                "cookies": {"x": {"mode": "file", "path": str(ck)}, "instagram": {"mode": "firefox"}}}
    report = {"magpie": "0.5", "python": "3.12", "os": "Windows", "yt_dlp": "2026.12.12", "yt_dlp_channel": "stable",
              "yt_dlp_ejs": "0.9", "ffmpeg": "9.1", "ffprobe": "9.1", "deno": "2.9", "webview2": "143",
              "starlette": "1", "uvicorn": "1", "pywebview": "6", "nvenc_h264": True, "encoders": {"dnxhd": True},
              "ffmpeg_path": "", "deno_path": "", "ytdlp_header": ["[debug] JS runtimes: deno-2.9.9"]}
    text = diagnostics.debug_log_text(report, settings, {"Window": "desktop"})
    assert "my-cookies" not in text and "SECRET" not in text and "Private stuff" not in text
    assert "x=file" in text and "instagram=firefox" in text and "download folder set = yes" in text
    assert "per-platform folders = x" in text and "JS runtimes: deno-2.9.9" in text and "D:\\…\\clip.mp4" in text


# --- clipboard watch ------------------------------------------------------------------------------

def test_supported_link_filter():
    ok = "https://www.youtube.com/watch?v=abc&t=90"
    assert clipboard.supported_link(f"  {ok}\n") == ok
    for bad in (None, "", "hello", "https://example.com/video", "file:///C:/x", f"{ok} {ok}",
                f"{ok}\nhttps://youtu.be/x", "https://youtu.be/" + "x" * 5000, "javascript:alert(1)"):
        assert clipboard.supported_link(bad) is None, bad


def test_clipboard_watcher_offers_new_links_only():
    seq = [1]
    text = ["https://www.tiktok.com/@a/video/1"]
    sent = []
    settings = {"watch_clipboard": False}
    w = clipboard.ClipboardWatcher(settings, sent.append, seq=lambda: seq[0], reader=lambda: text[0])
    assert w.poll() is None                                   # off
    settings["watch_clipboard"] = True
    assert w.poll() is None                                   # just turned on: what's there already doesn't count
    seq[0] = 2
    assert w.poll() == text[0] and sent == [{"type": "clipboard", "url": text[0]}]
    assert w.poll() is None                                   # nothing copied since
    seq[0] = 3
    assert w.poll() is None                                   # the same link copied again
    seq[0], text[0] = 4, "my password is hunter2"
    assert w.poll() is None and len(sent) == 1                # not a link: dropped
    seq[0], text[0] = 5, "https://x.com/a/status/1"
    assert w.poll() == text[0]


# --- single instance, icon, ETA -----------------------------------------------------------------

@pytest.mark.skipif(os.name != "nt", reason="Windows mutex")
def test_single_instance_mutex(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    name = f"Local\\MAGPIE-test-{os.getpid()}-{time.time_ns()}"
    assert instance.acquire(name) is True
    assert (tmp_path / "instance.pid").read_text() == str(os.getpid())
    assert instance.acquire(name) is False                    # a second start sees the first
    assert instance.mutex_name(Path("D:/MAGPIE")) == instance.mutex_name(Path("d:/magpie"))


def test_icon_file_is_a_valid_ico():
    ico = Path(instance.__file__).parent / "assets" / "magpie.ico"
    data = ico.read_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1) and count >= 4
    sizes = set()
    for i in range(count):
        w, h, _, _, _, _, size, off = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
        assert data[off:off + 8] == b"\x89PNG\r\n\x1a\n" and off + size <= len(data)
        sizes.add(w or 256)
    assert {16, 32, 48, 256} <= sizes


def test_eta_estimate():
    assert estimate_eta(None, 10) is None
    assert estimate_eta(1, 10) is None                        # too early to tell
    assert estimate_eta(50, 1) is None
    assert estimate_eta(25, 10) == pytest.approx(30)
    assert estimate_eta(100, 10) is None
