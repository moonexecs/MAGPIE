"""
The window doesn't wait for the graphics card check, and the Downloader takes only
YouTube, Twitch, TikTok, X/Twitter and Instagram links.

  - /api/state answers at once with nvenc null while the check runs; the answer arrives over SSE,
    and is in the first events of a stream opened later; the check runs once for many callers
  - /api/info, /api/playlist, /api/resolve, /api/jobs and /api/batches refuse other sites, and
    yt-dlp is never started for them (creating a YoutubeDL fails these tests)
  - the window's words are the server's words
No network access.
"""
from __future__ import annotations

import http.client
import json
import threading
import time

import pytest
import yt_dlp

from magpie import app as appmod
from magpie import config
from magpie.engine import platforms, playlist
from magpie.engine import tools as toolmod
from magpie.preview import Item
from magpie.ripper import fetch as ripfetch
from test_server import _wait, req, server, session, site  # noqa: F401  (fixtures)

BILI = "https://www.bilibili.com/video/BV13x41117TL"
OTHERS = [BILI, "https://b23.tv/abc", "https://vimeo.com/1", "https://youtube.com.evil.example/watch?v=1",
          "https://youtube.com@vimeo.com/1", "http://127.0.0.1:1/clip.mp4"]


# --- the graphics card check -----------------------------------------------------------------

def test_check_runs_once_for_callers_at_the_same_moment():
    calls = []

    @toolmod._once
    def slow(path):
        calls.append(path)
        time.sleep(0.2)
        return True

    out = []
    threads = [threading.Thread(target=lambda: out.append(slow("ffmpeg"))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert out == [True] * 8 and calls == ["ffmpeg"]


@pytest.fixture
def slow_check(tmp_path, monkeypatch):
    """A server whose graphics card check hangs until gate.set()."""
    for name, sub in (("DATA_DIR", ""), ("TMP_DIR", "tmp"), ("LOG_DIR", "logs"), ("YTDLP_CACHE_DIR", "cache")):
        monkeypatch.setattr(config, name, tmp_path / sub if sub else tmp_path)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    gate, calls = threading.Event(), []

    @toolmod._once
    def check(ffmpeg):
        calls.append(ffmpeg)
        gate.wait(20)
        return True

    monkeypatch.setattr(toolmod, "nvenc_available", check)
    monkeypatch.setattr(toolmod, "find_tools", lambda *a: toolmod.Tools("ffmpeg", "ffprobe", "deno"))
    from magpie.__main__ import start_server
    srv, thread, guard, ctx = start_server(0)
    s = {"guard": guard, "ctx": ctx, "port": guard.port, "gate": gate, "calls": calls}
    _, headers, _ = req(s, "GET", f"/auth?t={guard.boot_token}")
    s["api"] = {"Cookie": headers["set-cookie"].split(";")[0], "X-MAGPIE-Token": guard.session_token}
    yield s
    gate.set()
    srv.should_exit = True
    thread.join(5)


def _events(s, until, timeout=10):
    """Read /api/events until until(event); returns every event seen."""
    c = http.client.HTTPConnection("127.0.0.1", s["port"], timeout=timeout)
    c.request("GET", "/api/events", headers={"Host": f"127.0.0.1:{s['port']}", **s["api"]})
    r, seen = c.getresponse(), []
    try:
        while True:
            line = r.readline().decode()
            if line.startswith("data:"):
                seen.append(json.loads(line[5:]))
                if until(seen[-1]):
                    return seen
    finally:
        c.close()


def _nvenc(s):
    return json.loads(req(s, "GET", "/api/state", headers=s["api"])[2])["tools"]["nvenc"]


def test_state_does_not_wait_and_the_answer_comes_over_sse(slow_check):
    s = slow_check
    t = time.perf_counter()
    assert _nvenc(s) is None                                      # unknown, not "no encoder"
    assert time.perf_counter() - t < 1.0 and not s["gate"].is_set()
    # Jobs and previews that need the answer wait for the same check.
    got = []
    waiting = [threading.Thread(target=lambda: got.append(s["ctx"].nvenc)) for _ in range(4)]
    for w in waiting:
        w.start()
    threading.Timer(0.5, s["gate"].set).start()
    seen = [e for e in _events(s, lambda e: e["type"] == "tools" and e["nvenc"] is not None) if e["type"] == "tools"]
    assert [e["nvenc"] for e in seen] == [None, True]
    for w in waiting:
        w.join(5)
    assert got == [True] * 4 and s["calls"] == ["ffmpeg"]          # one check for all of them
    assert _nvenc(s) is True
    # A stream opened after the check gets the answer at once.
    assert _events(s, lambda e: e["type"] == "tools")[-1]["nvenc"] is True


def test_a_crashing_check_still_gives_an_answer(monkeypatch):
    ctx = appmod.Context.__new__(appmod.Context)
    ctx._nvenc, ctx.tools = None, toolmod.Tools("ffmpeg", "ffprobe", "deno")
    sent = []
    ctx.broker = type("B", (), {"publish": staticmethod(sent.append)})
    monkeypatch.setattr(toolmod, "nvenc_available", lambda f: 1 / 0)
    ctx.start_nvenc_check().join(5)
    assert sent == [{"type": "tools", "nvenc": False}] and ctx.nvenc is False


# --- supported sites -------------------------------------------------------------------------

@pytest.fixture
def no_ytdlp(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("yt-dlp must not run for an unsupported site")
    monkeypatch.setattr(yt_dlp, "YoutubeDL", boom)


def _post(server, session, path, body):
    status, _, raw = req(server, "POST", path, body, headers=session["api"])
    return status, json.loads(raw)


def test_is_supported():
    for u in ("https://youtu.be/a", "https://clips.twitch.tv/a", "https://vm.tiktok.com/a", "https://twitter.com/a",
              "https://www.instagram.com/p/a"):
        assert platforms.is_supported(u), u
    for u in OTHERS:
        assert not platforms.is_supported(u), u


@pytest.mark.parametrize("url", OTHERS)
def test_info_and_playlist_refuse_other_sites(server, session, no_ytdlp, url):
    for path in ("/api/info", "/api/playlist"):
        status, r = _post(server, session, path, {"url": url})
        assert status == 422, path
        assert r["error"]["code"] == "unsupported" and r["error"]["message"] == platforms.UNSUPPORTED_MESSAGE
        assert r["error"]["suggest_update"] is False


def test_resolve_marks_the_row(server, session, no_ytdlp):
    status, r = _post(server, session, "/api/resolve", {"url": BILI, "list_id": None})
    assert status == 200
    assert r["row"]["status"] == "unsupported" and r["row"]["selectable"] is False
    assert r["row"]["note"] == platforms.UNSUPPORTED_NOTE and r["row"]["url"] == BILI


def test_jobs_and_batches_refuse_other_sites(server, session, tmp_path, no_ytdlp):
    ctx = server["ctx"]
    ctx.previews.add(Item(id="other-site", url=BILI, ydl=None, info={"title": "t"}))
    before = len(ctx.jobs.jobs)
    try:
        status, r = _post(server, session, "/api/jobs", {"item_id": "other-site", "preset": "h264", "dest": str(tmp_path)})
        assert status == 422 and r["error"]["message"] == platforms.UNSUPPORTED_MESSAGE
    finally:
        ctx.previews._items.pop("other-site")
    status, r = _post(server, session, "/api/batches", {
        "kind": "multi", "options": {"preset": "h264", "dest": str(tmp_path)},
        "items": [{"url": "https://youtu.be/a"}, {"url": BILI}]})
    assert status == 422 and r["error"]["code"] == "unsupported"
    assert len(ctx.jobs.jobs) == before and not ctx.batches.snapshot()


def test_playlist_entry_on_another_site_cannot_be_ticked():
    row = playlist.normalize_entry({"title": "x", "url": BILI}, 1)
    assert row["status"] == "unsupported" and row["selectable"] is False
    assert playlist.normalize_entry({"title": "x", "url": "https://youtu.be/a"}, 1)["selectable"] is True


def test_other_tools_still_take_any_site(server, session, monkeypatch):
    """The Website Ripper scans any web page: the rule is the Downloader's only."""
    seen = []

    def start(url, *a, **k):
        seen.append(url)
        raise ripfetch.BlockedURL("stop here: no network in tests")

    monkeypatch.setattr(server["ctx"].ripper, "start", start)
    for path in ("/api/ripper/scan", "/api/design/scan"):
        _post(server, session, path, {"url": BILI, "mode": "quick"})
    assert seen == [BILI, BILI]


def test_window_says_the_same_words():
    text = (config.ROOT / "frontend" / "src" / "linkLogic.ts").read_text(encoding="utf-8")
    assert f'"{platforms.UNSUPPORTED_NOTE}"' in text
    assert platforms.UNSUPPORTED_MESSAGE[len(platforms.UNSUPPORTED_NOTE):] in text
