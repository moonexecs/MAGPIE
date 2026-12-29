import pytest

from magpie.engine.platforms import (
    detect_platform, format_timecode, parse_timecode, parse_url_time,
    playlist_kind, split_urls, start_time_from_url,
)


@pytest.mark.parametrize("url,pid", [
    ("https://www.youtube.com/watch?v=abc", "youtube"),
    ("https://youtu.be/abc", "youtube"),
    ("https://m.youtube.com/shorts/abc", "youtube"),
    ("https://music.youtube.com/watch?v=abc", "youtube"),
    ("https://www.twitch.tv/videos/123", "twitch"),
    ("https://clips.twitch.tv/SomeClip", "twitch"),
    ("https://www.tiktok.com/@u/video/123", "tiktok"),
    ("https://vm.tiktok.com/ZMabc/", "tiktok"),
    ("https://x.com/u/status/1", "x"),
    ("https://twitter.com/u/status/1", "x"),
    ("https://www.instagram.com/reel/abc/", "instagram"),
    ("https://vimeo.com/1", "other"),
    # look-alike domains must NOT match
    ("https://notyoutube.com/watch?v=abc", "other"),
    ("https://youtube.com.evil.example/watch", "other"),
    ("https://x.com.example.org/u/status/1", "other"),
])
def test_detect_platform(url, pid):
    assert detect_platform(url).id == pid


def test_other_is_untested():
    assert detect_platform("https://vimeo.com/1").supported is False


@pytest.mark.parametrize("value,expected", [
    ("90", 90), ("90s", 90), ("1m30s", 90), ("1h2m3s", 3723),
    ("01h02m03s", 3723), ("1:30", 90), ("2m", 120), ("1h", 3600), ("", None), ("abc", None),
])
def test_parse_url_time(value, expected):
    assert parse_url_time(value) == expected


@pytest.mark.parametrize("url,expected", [
    ("https://www.youtube.com/watch?v=abc&t=90", 90),
    ("https://youtu.be/abc?t=1m30s", 90),
    ("https://www.twitch.tv/videos/123?t=1h2m3s", 3723),
    ("https://www.youtube.com/watch?v=abc&start=12", 12),
    ("https://youtu.be/abc#t=65", 65),
    ("https://www.youtube.com/watch?v=abc", None),
])
def test_start_time_from_url(url, expected):
    assert start_time_from_url(url) == expected


@pytest.mark.parametrize("url,is_pl,vid_list", [
    ("https://www.youtube.com/playlist?list=PL123", True, False),
    ("https://www.youtube.com/watch?v=abc&list=PL123", False, True),
    ("https://youtu.be/abc?list=PL123", False, True),
    ("https://www.youtube.com/watch?v=abc", False, False),
    ("https://www.youtube.com/@somechannel/videos", True, False),
    ("https://www.twitch.tv/collections/abc123", True, False),
    ("https://www.twitch.tv/somechannel/videos", True, False),
    ("https://www.twitch.tv/videos/123", False, False),
    ("https://www.tiktok.com/@u/video/1", False, False),
])
def test_playlist_kind(url, is_pl, vid_list):
    k = playlist_kind(url)
    assert (k.is_playlist, k.video_with_list) == (is_pl, vid_list)


def test_split_urls_multiline_dedup():
    text = """https://youtu.be/a
    not a url
    https://x.com/u/status/1, https://youtu.be/a
    <https://www.tiktok.com/@u/video/2>"""
    assert split_urls(text) == [
        "https://youtu.be/a", "https://x.com/u/status/1", "https://www.tiktok.com/@u/video/2",
    ]


def test_split_urls_rejects_other_schemes():
    assert split_urls("file:///C:/Windows javascript:alert(1) ftp://x") == []


@pytest.mark.parametrize("text,expected", [
    ("83.5", 83.5), ("1:23", 83), ("1:23.5", 83.5), ("1:23:45.250", 5025.25),
    ("0:05", 5), ("1m30s", 90), ("", None), ("1:75", None), ("a:b", None), ("1.5:20", None),
])
def test_parse_timecode(text, expected):
    assert parse_timecode(text) == expected


def test_format_timecode_roundtrip():
    assert format_timecode(3723.25) == "1:02:03.250"
    assert format_timecode(83.5) == "1:23.500"
    assert format_timecode(83.5, ms=False) == "1:23"
    assert parse_timecode(format_timecode(5025.25)) == 5025.25
