"""
Engine hardening: when the one-pass ffmpeg read of a stream URL is
refused (HTTP 403 and the like), download_clip retries through yt-dlp's own
downloader (download_ranges -> local encode, "ranges+convert") and says so in
ClipResult.warnings.

The "site" is a local HTTP server with a real 4-second MP4 that refuses the
first N requests with 403 Forbidden (like YouTube's stream URLs right after
extraction). Needs ffmpeg (skipped without it); no internet.
"""
from __future__ import annotations

import http.server
import re
import subprocess
import threading

import pytest
import yt_dlp

from magpie import config
from magpie.engine import sections
from magpie.engine import tools as toolmod
from magpie.engine.ffmpeg import probe
from magpie.engine.sections import ClipRequest, download_clip, one_pass_fallback_warning
from magpie.engine.ytdl import EngineError

TOOLS = toolmod.find_tools()
needs_ffmpeg = pytest.mark.skipif(not (TOOLS.ffmpeg and TOOLS.ffprobe), reason="ffmpeg not found")


def test_fallback_warning_text():
    w = one_pass_fallback_warning("[https @ 0x1] HTTP error 403 Forbidden\nError opening input")
    assert "HTTP 403" in w and "yt-dlp" in w
    assert "HTTP 429" in one_pass_fallback_warning("Server returned 429 Too Many Requests")
    assert "HTTP" not in one_pass_fallback_warning("Invalid data found when processing input")


class _Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        srv = self.server
        srv.requests += 1
        if srv.requests <= srv.refuse_first:
            srv.refused += 1
            body = b"Forbidden"
            self.send_response(403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        data = srv.payload
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        a, b = (int(m.group(1)), int(m.group(2)) if m.group(2) else len(data) - 1) if m else (0, len(data) - 1)
        b = min(b, len(data) - 1)
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(b - a + 1))
        if m:
            self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}")
        self.end_headers()
        try:
            self.wfile.write(data[a:b + 1])
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """A real 4 s 320x240 H.264 + AAC test file."""
    if not TOOLS.ffmpeg:
        pytest.skip("ffmpeg not found")
    out = tmp_path_factory.mktemp("src") / "src.mp4"
    subprocess.run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=size=320x240:rate=30:duration=4", "-f", "lavfi", "-i",
                    "sine=frequency=440:sample_rate=48000:duration=4", "-c:v", "libx264", "-g", "30",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "-movflags", "+faststart", str(out)],
                   check=True, creationflags=toolmod.NO_WINDOW)
    return out.read_bytes()


@pytest.fixture
def site(clip):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    srv.payload, srv.requests, srv.refused, srv.refuse_first = clip, 0, 0, 1
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """data/ in a temp folder, and yt-dlp "extracts" our fake site without any extractor."""
    for name, sub in (("DATA_DIR", ""), ("TMP_DIR", "tmp"), ("LOG_DIR", "logs"), ("YTDLP_CACHE_DIR", "cache")):
        monkeypatch.setattr(config, name, tmp_path / sub if sub else tmp_path)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    state = {"duration": 4}

    def fake_extract(self, url, download=False, **kw):
        raw = {"id": "fake", "title": "Fake clip", "uploader": "Tester", "extractor": "generic",
               "extractor_key": "Generic", "webpage_url": url, "duration": state["duration"],
               "formats": [{"format_id": "0", "url": url, "ext": "mp4", "vcodec": "avc1.64000d",
                            "acodec": "mp4a.40.2", "width": 320, "height": 240, "fps": 30}]}
        return self.process_ie_result(raw, download=False)

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", fake_extract)
    settings = {**config.DEFAULT_SETTINGS, "embed_thumbnail": False}
    return {"tmp": tmp_path, "settings": settings, "state": state}


@needs_ffmpeg
def test_one_pass_403_falls_back_to_ytdlp_ranges(site, isolated):
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    dest = isolated["tmp"] / "out"
    r = download_clip(ClipRequest(url, preset="h264", start=1.0, end=3.0, dest=str(dest)), TOOLS,
                      isolated["settings"])
    assert site.refused == 1                                      # the one-pass read was refused...
    assert r.method == "ranges+convert"                           # ...and yt-dlp's downloader did it
    assert any("HTTP 403" in w and "yt-dlp" in w for w in r.warnings), r.warnings
    assert r.path.is_file() and r.path.parent == dest
    info = probe(TOOLS.ffprobe, r.path)
    assert abs(float(info["format"]["duration"]) - 2.0) < 0.15
    assert {s["codec_type"] for s in info["streams"]} >= {"video", "audio"}
    assert not list((isolated["tmp"] / "tmp").glob("job*"))       # temp folder cleaned up


@needs_ffmpeg
def test_no_fallback_needed_when_the_site_answers(site, isolated):
    site.refuse_first = 0
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    r = download_clip(ClipRequest(url, preset="h264", start=1.0, end=2.0, dest=str(isolated["tmp"] / "o")),
                      TOOLS, isolated["settings"])
    assert r.method == "one-pass" and not r.warnings


@needs_ffmpeg
def test_refused_everywhere_is_a_friendly_error(site, isolated):
    site.refuse_first = 10_000
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    with pytest.raises(EngineError) as e:
        download_clip(ClipRequest(url, preset="h264", start=1.0, end=2.0, dest=str(isolated["tmp"] / "o")),
                      TOOLS, isolated["settings"])
    assert e.value.err.code in ("engine", "unknown")
    assert not (isolated["tmp"] / "o").exists() or not list((isolated["tmp"] / "o").iterdir())


@needs_ffmpeg
def test_long_video_never_downloaded_whole(site, isolated, monkeypatch):
    """A refused section of a long video must not turn into a full download (Twitch VODs are ~18 GB)."""
    site.refuse_first = 10_000
    isolated["state"]["duration"] = 5 * 3600
    full = []
    real = sections._ytdlp_download

    def spy(ydl, info, progress, ranges=None, precise=True):
        if ranges is None:
            full.append(True)
        return real(ydl, info, progress, ranges, precise)

    monkeypatch.setattr(sections, "_ytdlp_download", spy)
    url = f"http://127.0.0.1:{site.server_port}/clip.mp4"
    with pytest.raises(EngineError) as e:
        download_clip(ClipRequest(url, preset="h264", start=1.0, end=2.0, dest=str(isolated["tmp"] / "o")),
                      TOOLS, isolated["settings"])
    assert not full
    assert "too long" in e.value.err.message
