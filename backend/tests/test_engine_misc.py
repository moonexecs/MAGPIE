import os

import pytest

from magpie import config
from magpie.engine.ytdl import codec_family, cookie_options, friendly_error, network_options, summarize
from magpie.redact import redact


@pytest.mark.parametrize("raw,code,upd", [
    ("ERROR: [youtube] abc: Private video. Sign in if you've been granted access", "private", False),
    ("ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate", "age", False),
    ("ERROR: [youtube] abc: Sign in to confirm you’re not a bot", "login", False),
    ("ERROR: [Instagram] abc: Requested content is not available, rate-limit reached or login required", "login", False),
    ("ERROR: [youtube] abc: The uploader has not made this video available in your country", "region", False),
    ("ERROR: Unsupported URL: https://example.com", "unsupported", False),
    ("ERROR: [TikTok] 7000000000000000001: Your IP address is blocked from accessing this post", "blocked", False),
    ("ERROR: [youtube] abc: Video unavailable. This video has been removed by the uploader", "unavailable", False),
    ("ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>", "network", False),
    ("ERROR: [youtube] abc: Unable to extract nsig function", "engine", True),
    ("ERROR: [youtube] abc: Requested format is not available", "engine", True),
    ("something totally new", "unknown", True),
])
def test_friendly_error(raw, code, upd):
    e = friendly_error(raw)
    assert e.code == code
    assert e.suggest_update is upd
    assert e.message


def test_redact_home_headers_and_query():
    home = os.path.expanduser("~")
    text = (f"saving to {home}\\Videos\\x.mp4\n"
            "Cookie: sessionid=SECRET123\n"
            "url https://rr1.googlevideo.com/videoplayback?ip=1.2.3.4&sig=XYZ done")
    out = redact(text)
    assert home not in out and "%USERPROFILE%" in out
    assert "SECRET123" not in out
    assert "1.2.3.4" not in out and "sig=XYZ" not in out
    assert "https://rr1.googlevideo.com/videoplayback?<redacted>" in out


def test_cookie_options_modes():
    assert cookie_options("instagram", {}) == {}
    s = {"cookies": {"instagram": {"mode": "firefox"}, "x": {"mode": "file", "path": "C:/c.txt"}}}
    assert cookie_options("instagram", s) == {"cookiesfrombrowser": ("firefox",)}
    assert cookie_options("x", s) == {"cookiefile": "C:/c.txt"}
    assert cookie_options("youtube", s) == {}


@pytest.mark.parametrize("v,fam", [
    ("avc1.640028", "H.264"), ("vp09.00.40.08", "VP9"), ("vp9", "VP9"),
    ("av01.0.08M.08", "AV1"), ("hev1.1.6.L120", "H.265"), ("none", None), (None, None),
])
def test_codec_family(v, fam):
    assert codec_family(v) == fam


def test_summarize_variants_and_start():
    info = {
        "id": "abc", "title": "T", "uploader": "U", "duration": 100,
        "formats": [
            {"vcodec": "avc1.4d", "acodec": "none", "height": 1080, "width": 1920, "fps": 30, "tbr": 4000},
            {"vcodec": "vp09.00", "acodec": "none", "height": 1080, "width": 1920, "fps": 30, "tbr": 3000},
            {"vcodec": "avc1.4d", "acodec": "mp4a", "height": 360, "width": 640, "fps": 30, "tbr": 600},
            {"vcodec": "none", "acodec": "opus", "tbr": 128},
        ],
    }
    s = summarize(info, "https://youtu.be/abc?t=42")
    assert s["platform"]["id"] == "youtube"
    assert s["start_time"] == 42
    assert s["has_audio"] is True
    assert [(v["height"], v["codec"]) for v in s["variants"]][:2] in (
        [(1080, "H.264"), (1080, "VP9")], [(1080, "VP9"), (1080, "H.264")])
    assert s["variants"][-1]["height"] == 360


def test_summarize_unknown_codecs_and_vertical():
    # Twitch clips / X progressive MP4s: codecs unknown (None), not "none".
    info = {"id": "c", "title": "clip", "formats": [
        {"vcodec": None, "acodec": None, "height": 1080, "width": None},
        {"vcodec": "vp09", "acodec": "none", "width": 2160, "height": 3840, "fps": 60},
    ]}
    s = summarize(info, "https://clips.twitch.tv/x")
    assert s["has_audio"] is True
    ps = sorted(v["p"] for v in s["variants"])
    assert ps == [1080, 2160]          # vertical 2160x3840 is "2160p"
    assert any(v["codec"] is None for v in s["variants"])


def test_settings_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "TMP_DIR", tmp_path / "tmp")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "YTDLP_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    s = config.load_settings()
    assert s["purpose"] == "watch" and s["quality"] == "best"              # the defaults
    assert s["custom_preset"] == "h264_pcm" and s["custom_quality"] == "1080"   # Custom export
    assert s["discord_mb"] == 10
    s["download_dir"] = "D:/Clips"
    s["unknown_key"] = "dropped"
    config.save_settings(s)
    s2 = config.load_settings()
    assert s2["download_dir"] == "D:/Clips"
    assert "unknown_key" not in s2
    # corrupt file falls back to defaults
    (tmp_path / "settings.json").write_text("{not json", encoding="utf-8")
    assert config.load_settings()["download_dir"] is None


def test_first_youtube_route_follows_the_setting(tmp_path, monkeypatch):
    # 0.0.0.0 = --force-ipv4, :: = --force-ipv6. Switching routes: test_youtube_routes.py.
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert network_options("youtube", {}) == {"source_address": "0.0.0.0"}
    assert network_options("youtube", {"youtube_ipv4": False}) == {"source_address": "::"}
    assert network_options("twitch", {}) == {}


def test_seconds_until_available():
    from magpie.engine.ytdl import MAX_AVAILABLE_WAIT, seconds_until_available
    assert seconds_until_available([{}], now=1000) == 0
    assert seconds_until_available([{"available_at": 1004}, {"available_at": 1002}], now=1000) == 4
    assert seconds_until_available([{"available_at": 990}], now=1000) == 0      # already available
    assert seconds_until_available([{"available_at": 5000}], now=1000) == MAX_AVAILABLE_WAIT  # capped
