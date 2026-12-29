from fractions import Fraction

import pytest

from magpie.engine import presets as P
from magpie.engine.ffmpeg import can_read, input_args, redact_args
from magpie.engine.metadata import metadata_args, tags_from_info, wants_cover


# --- frame rates ------------------------------------------------------------

@pytest.mark.parametrize("value,expected", [
    (29.97, Fraction(30000, 1001)),
    (29.97003, Fraction(30000, 1001)),
    ("30000/1001", Fraction(30000, 1001)),
    (59.94, Fraction(60000, 1001)),
    (23.976, Fraction(24000, 1001)),
    (30, Fraction(30)),
    ("60/1", Fraction(60)),
    (25.0, Fraction(25)),
    ("1381/23", Fraction(60)),        # the VFR Twitch clip's average (60.04) snaps to 60
    (12.5, Fraction(25, 2)),          # non-standard rates stay exact
    (None, None), (0, None), ("0/0", None), ("abc", None),
])
def test_fps_rational(value, expected):
    assert P.fps_rational(value) == expected


def test_cfr_rate_prefers_standard_rate():
    assert P.cfr_rate("60/1", "1381/23") == Fraction(60)
    assert P.cfr_rate("30000/1001", "30000/1001") == Fraction(30000, 1001)
    assert P.cfr_rate("90000/1", "30/1") == Fraction(30)          # absurd r_frame_rate ignored
    assert P.cfr_rate(None, None, hint=29.97) == Fraction(30000, 1001)
    assert P.cfr_rate(None, None) is None


def test_rate_str():
    assert P.rate_str(Fraction(30000, 1001)) == "30000/1001"
    assert P.rate_str(Fraction(60)) == "60"


# --- presets ----------------------------------------------------------------

def test_all_presets_exist():
    assert set(P.PUBLIC) == {"h264", "original", "h264_pcm", "dnxhr_sq", "dnxhr_hq", "wav", "mp3", "m4a", "fit"}
    assert set(P.PRESETS) - set(P.PUBLIC) == {"intermediate"}       # internal (Discord ready's fetch)
    assert P.get_preset("resolve").id == "dnxhr_hq"        # old name still accepted
    with pytest.raises(ValueError):
        P.get_preset("nope")


def test_purposes():
    """Watch is first (the default); Custom export offers H.264+PCM first, capped at 1080p."""
    assert list(P.PURPOSES) == ["watch", "discord", "audio", "custom"]
    assert P.PURPOSES["watch"].presets == ("h264",) and P.PURPOSES["watch"].default_quality == "best"
    assert P.PURPOSES["discord"].presets == ("fit",)
    assert P.PURPOSES["custom"].presets == ("h264_pcm", "dnxhr_sq", "dnxhr_hq", "original")
    assert P.PURPOSES["custom"].default_quality == "1080"
    assert P.PURPOSES["audio"].presets == ("wav", "mp3", "m4a")
    for purpose in P.PURPOSES.values():
        assert all(pid in P.PRESETS for pid in purpose.presets)


def test_dnxhr_descriptions_warn_about_windows():
    for pid in ("dnxhr_sq", "dnxhr_hq"):
        assert "won't preview in Windows Media Player or Explorer" in P.PRESETS[pid].description
        assert P.PRESETS[pid].windows_preview is False
    assert P.PRESETS["h264_pcm"].windows_preview and P.PRESETS["h264"].windows_preview


def _opt(args, name):
    """Value following option `name` in an argument list."""
    return args[args.index(name) + 1]


@pytest.mark.parametrize("pid,profile", [("dnxhr_hq", "dnxhr_hq"), ("dnxhr_sq", "dnxhr_sq")])
def test_dnxhr_args_pcm_cfr(pid, profile):
    a = P.encode_args(P.PRESETS[pid], nvenc=True, has_video=True, has_audio=True)
    assert all(isinstance(x, str) for x in a)           # an argument list, never a shell string
    assert _opt(a, "-c:v:0") == "dnxhd"
    assert _opt(a, "-profile:v:0") == profile
    vf = _opt(a, "-filter:v:0")
    assert vf.startswith("fps=source_fps,") and "format=yuv422p" in vf and "trunc(iw/2)*2" in vf
    assert _opt(a, "-fps_mode:v:0") == "cfr"
    assert _opt(a, "-c:a") == "pcm_s24le" and _opt(a, "-ar") == "48000"
    assert "aresample=48000" in _opt(a, "-filter:a:0")
    assert _opt(a, "-f") == "mov"


def test_explicit_rate_goes_into_fps_filter():
    vf = P.video_filter(P.PRESETS["dnxhr_hq"], Fraction(30000, 1001))
    assert vf.startswith("fps=30000/1001,")


def test_h264_nvenc_vs_x264():
    nv = P.encode_args(P.PRESETS["h264"], nvenc=True, has_video=True, has_audio=True)
    x = P.encode_args(P.PRESETS["h264"], nvenc=False, has_video=True, has_audio=True)
    assert _opt(nv, "-c:v:0") == "h264_nvenc" and _opt(x, "-c:v:0") == "libx264"
    for a in (nv, x):
        assert _opt(a, "-profile:v:0") == "high"
        assert "format=yuv420p" in _opt(a, "-filter:v:0")
        assert _opt(a, "-c:a") == "aac" and _opt(a, "-ar") == "48000"
        assert "+faststart" in a


def test_h264_pcm_is_mov_with_pcm():
    a = P.encode_args(P.PRESETS["h264_pcm"], nvenc=False, has_video=True, has_audio=True)
    assert _opt(a, "-c:v:0") == "libx264" and _opt(a, "-c:a") == "pcm_s24le" and _opt(a, "-f") == "mov"


@pytest.mark.parametrize("pid,codec,extra", [
    ("wav", "pcm_s24le", None),
    ("mp3", "libmp3lame", ("-b:a", "320k")),
    ("m4a", "aac", ("-b:a", "256k")),
])
def test_audio_presets(pid, codec, extra):
    a = P.encode_args(P.PRESETS[pid], nvenc=True, has_video=True, has_audio=True)
    assert "-c:v:0" not in a and "-filter:v:0" not in a     # audio presets never encode video
    assert _opt(a, "-c:a") == codec and _opt(a, "-ar") == "48000"
    if extra:
        assert _opt(a, extra[0]) == extra[1]


def test_mp3_uses_id3v23():
    a = P.audio_codec_args(P.PRESETS["mp3"])
    assert _opt(a, "-id3v2_version") == "3"


def test_original_is_not_encoded():
    with pytest.raises(ValueError):
        P.encode_args(P.PRESETS["original"], nvenc=False, has_video=True, has_audio=True)


# --- source selection ---------------------------------------------------------

def test_format_options_quality_short_side():
    o = P.format_options(P.PRESETS["dnxhr_hq"], "1080")
    assert o["format"] == "bv*+ba/b"
    assert o["format_sort"][0] == "res:1080"          # yt-dlp's "res" is min(width, height)
    assert "vcodec:h264" not in o["format_sort"]


def test_format_options_h264_prefers_h264_after_res_and_fps():
    s = P.format_options(P.PRESETS["h264"], "720p")["format_sort"]
    assert s[0] == "res:720" and s.index("fps") < s.index("vcodec:h264")


def test_format_options_best_and_audio_and_tiktok():
    assert P.format_options(P.PRESETS["dnxhr_hq"], "best")["format_sort"][0] == "res"
    assert P.format_options(P.PRESETS["wav"], "best") == {"format": "ba/b"}
    # TikTok's audio-only format is the music track, not the clip's own sound.
    assert P.format_options(P.PRESETS["wav"], "best", "tiktok") == {"format": "b"}
    assert P.format_options(P.PRESETS["dnxhr_hq"], "best", "tiktok")["format"].startswith("b/")
    with pytest.raises(ValueError):
        P.format_options(P.PRESETS["dnxhr_hq"], "999")


def test_estimate_bytes_order_of_magnitude():
    dnx = P.estimate_bytes(P.PRESETS["dnxhr_hq"], 30, 1920, 1080, 60)
    assert 1.66e9 <= dnx < 2.5e9                   # measured: 1.66 GB for 30 s 1080p60 (errs large)
    sq = P.estimate_bytes(P.PRESETS["dnxhr_sq"], 30, 1920, 1080, 60)
    assert 0.6 < sq / dnx < 0.72                   # SQ is about 2/3 of HQ
    assert P.estimate_bytes(P.PRESETS["mp3"], 30) < 3e6
    # Watch MP4 is far smaller than a plain cq 19's ~37 Mbit/s at 1440p60
    watch = P.bytes_per_second(P.PRESETS["h264"], 2560, 1440, 60) * 8
    assert watch < 30e6
    assert P.bytes_per_second(P.PRESETS["h264_pcm"], 1920, 1080, 60) > P.bytes_per_second(
        P.PRESETS["h264"], 1920, 1080, 60)


@pytest.mark.parametrize("w,h,fps,kbps", [
    (1920, 1080, 30, 8_000), (1920, 1080, 60, 12_000), (1080, 1920, 30, 8_000),   # vertical = 1080p
    (2560, 1440, 60, 24_000), (1280, 720, 30, 4_500), (640, 360, 30, 2_500), (3840, 2160, 60, 45_000),
    (None, None, None, 8_000),
])
def test_watch_bitrate_caps(w, h, fps, kbps):
    q, cap = P.h264_rate(P.PRESETS["h264"], w, h, fps)
    assert q == 23 and cap == kbps
    eq, ecap = P.h264_rate(P.PRESETS["h264_pcm"], w, h, fps)
    assert eq == 19 and ecap == int(kbps * 2.5)


def test_watch_cap_never_far_above_source_bitrate():
    # X 1440p60 at 9.6 Mbit/s: cap 12 Mbit/s for Watch, 19.2 for Edit (not 24 / 60)
    assert P.h264_rate(P.PRESETS["h264"], 2560, 1440, 60, source_kbps=9612)[1] == 12015
    assert P.h264_rate(P.PRESETS["h264_pcm"], 2560, 1440, 60, source_kbps=9612)[1] == 19224
    assert P.h264_rate(P.PRESETS["h264"], 640, 360, 30, source_kbps=200)[1] == 1000     # floor
    assert P.h264_rate(P.PRESETS["h264"], 1920, 1080, 30, source_kbps=50_000)[1] == 8000


def test_h264_args_have_cap_for_both_encoders():
    for nvenc, quality_opt in ((True, "-cq:v:0"), (False, "-crf:v:0")):
        a = P.encode_args(P.PRESETS["h264"], nvenc=nvenc, has_video=True, has_audio=True,
                          width=2560, height=1440, fps=60)
        assert _opt(a, quality_opt) == "23"
        assert _opt(a, "-maxrate:v:0") == "24000k" and _opt(a, "-bufsize:v:0") == "48000k"


def test_pick_variant():
    vs = [{"p": 2160, "fps": 60}, {"p": 1080, "fps": 30}, {"p": 1080, "fps": 60}, {"p": 360, "fps": 30}]
    assert P.pick_variant(vs, "best") == {"p": 2160, "fps": 60}
    assert P.pick_variant(vs, "1080") == {"p": 1080, "fps": 60}
    assert P.pick_variant(vs, "1440") == {"p": 1080, "fps": 60}
    assert P.pick_variant(vs, "480") == {"p": 360, "fps": 30}
    assert P.pick_variant([{"p": 720, "fps": 30}], "480") == {"p": 720, "fps": 30}   # nothing smaller
    assert P.pick_variant([], "best") is None


# --- ffmpeg inputs ------------------------------------------------------------

class _Cookie:
    name, value, path, domain = "tt_chain_token", "SECRET", "/", ".tiktok.com"


def test_input_args_headers_cookies_seek():
    fmt = {"url": "https://cdn.example/v.mp4", "protocol": "https", "http_headers": {"User-Agent": "UA"}}
    a = input_args(fmt, lambda url: [_Cookie()], start=1800)
    assert _opt(a, "-ss") == "1800.000"
    assert a.index("-ss") < a.index("-i")             # input seeking: -ss BEFORE -i
    assert _opt(a, "-headers") == "User-Agent: UA\r\n"
    assert "tt_chain_token=SECRET" in _opt(a, "-cookies")
    assert "-reconnect" in a
    assert a[-1] == "https://cdn.example/v.mp4"


def test_input_args_chunked_requests_for_throttled_sites():
    fmt = {"url": "https://googlevideo/x", "protocol": "https",
           "downloader_options": {"http_chunk_size": 10 << 20}}
    a = input_args(fmt, None, start=60)
    assert _opt(a, "-request_size") == str(2 << 20)            # capped at REQUEST_SIZE
    assert "-request_size" not in input_args({"url": "https://cdn/x", "protocol": "https"}, None)


def test_input_args_hls_has_no_http_only_options():
    a = input_args({"url": "https://x/p.m3u8", "protocol": "m3u8_native"}, None, start=0)
    assert "-reconnect" not in a and "-ss" not in a


def test_redact_args_hides_headers_and_cookies():
    line = redact_args(["ffmpeg", "-cookies", "a=SECRET", "-headers", "Authorization: x", "-i", "https://h/p?sig=abc"])
    assert "SECRET" not in line and "Authorization" not in line and "sig=abc" not in line


def test_can_read():
    assert can_read({"url": "https://a/b", "protocol": "https"})
    assert can_read({"url": "https://a/b.m3u8", "protocol": "m3u8_native"})
    assert not can_read({"url": "https://a/b", "protocol": "http_dash_segments"})
    assert not can_read({"url": "rtmp://a/b", "protocol": "rtmp"})
    assert not can_read({"url": "https://a/b", "protocol": "https", "is_live": True})


# --- metadata -----------------------------------------------------------------

def test_tags_title_and_artist():
    t = tags_from_info({"title": "Clip", "uploader": "Chan"})
    assert t == {"title": "Clip", "artist": "Chan"}
    music = tags_from_info({"title": "Song", "uploader": "Label - Topic", "artists": ["A", "B"],
                            "album": "LP", "release_year": 2024})
    assert music == {"title": "Song", "artist": "A, B", "album": "LP", "date": "2024"}


def test_metadata_args_one_line_values():
    a = metadata_args({"title": "a\nb"})
    assert a[:2] == ["-map_metadata", "-1"] and "title=a b" in a


@pytest.mark.parametrize("pid,ext,expected", [
    ("mp3", None, True), ("m4a", None, True), ("h264", None, True),
    ("dnxhr_hq", None, False), ("dnxhr_sq", None, False), ("h264_pcm", None, False), ("wav", None, False),
    ("original", "mp4", True), ("original", "mkv", True), ("original", "webm", False),
])
def test_wants_cover(pid, ext, expected):
    assert wants_cover(P.PRESETS[pid], {"embed_thumbnail": True}, ext) is expected
    assert wants_cover(P.PRESETS[pid], {"embed_thumbnail": False}, ext) is False
