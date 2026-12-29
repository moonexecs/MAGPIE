"""
The Clip Trimmer's engine (engine/trim_local.py) and its worker step
(worker.run_trim).

Pure tests: fit_size math (auto-downscale steps, "can't fit"), preset arguments
(NVENC vs x264), keyframe-snap reporting, audio mix vs separate, the HDR ->
tonemap chain, proxy decisions per codec, segments/options checks, commands.

Real-ffmpeg tests (small lavfi clips in test-output/phase7/pytest): a 2-track
file mixes to one track on the Discord preset, Original cuts instantly at the
reported keyframe, the size check retries once at 90 %, an HEVC file gets a
playable proxy, and the acceptance case: a 30 s 1080p60 clip on the 10 MB preset
comes out at most 10,000,000 bytes.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
from dataclasses import asdict

import pytest

from magpie import config
from magpie.engine import convert
from magpie.engine import trim_local as T
from magpie.engine.tools import find_tools

TOOLS = find_tools(None, None)
OUT = config.ROOT / "test-output" / "phase7" / "pytest"


# ---------------------------------------------------------------------------
# Probe-shaped fixtures


def vinfo(codec="h264", w=1920, h=1080, fps="60/1", avg=None, pix="yuv420p", dur=30.0, ext="mp4",
          audio=1, transfer=None, primaries=None, space=None, bits=None, rotation=None, acodec="aac",
          bit_rate=20_000_000):
    return {
        "name": f"clip.{ext}", "ext": ext, "kind": "video", "duration": dur, "size": int(bit_rate / 8 * dur),
        "bit_rate": bit_rate, "start_time": 0.0,
        "video": {"index": 0, "codec": codec, "width": w, "height": h, "pix_fmt": pix,
                  "fps": float(sum(int(x) / int(y) for x, y in [fps.split("/")])),
                  "r_frame_rate": fps, "avg_frame_rate": avg or fps, "bit_rate": None, "rotation": rotation,
                  "color_transfer": transfer, "color_primaries": primaries, "color_space": space, "bits": bits},
        "audio": [{"index": 1 + i, "codec": acodec, "channels": 2, "sample_rate": 48000, "bit_rate": 160000,
                   "bits": None, "language": "eng", "title": ["Game", "Mic", "Music"][i]} for i in range(audio)],
        "subtitles": [], "cover": None, "other": 0,
    }


def ainfo(dur=60.0):
    return {"name": "song.mp3", "ext": "mp3", "kind": "audio", "duration": dur, "size": 1, "bit_rate": 320000,
            "video": None, "audio": [{"index": 0, "codec": "mp3", "channels": 2}], "subtitles": []}


def graph_of(args):
    return args[args.index("-filter_complex") + 1] if "-filter_complex" in args else ""


# ---------------------------------------------------------------------------
# fit_size


def test_fit_30s_1080p60_10mb_drops_to_720p():
    f = T.fit_size(30, 10, {"width": 1920, "height": 1080, "fps": 60})
    assert f["ok"] and f["limit_bytes"] == 10_000_000 and f["target_bytes"] == 9_500_000
    assert (f["width"], f["height"], f["fps"]) == (1280, 720, 60)
    assert f["audio_kbps"] == 128
    assert f["video_kbps"] == int(9_500_000 * 8 / 30 / 1000 - 128)
    assert f["label"] == "720p60 at 2.4 Mb/s"
    assert "720p" in f["reason"] and "10 MB" in f["reason"]


def test_fit_short_clip_keeps_1080p_and_caps_the_bitrate():
    f = T.fit_size(5, 10, {"width": 1920, "height": 1080, "fps": 60})
    assert f["ok"] and f["short"] == 1080
    # 15 Mb/s fits the budget; the cap is 2x the Watch MP4 cap (12 Mb/s at 1080p60) = 24 Mb/s
    assert 14_000 < f["video_kbps"] < 16_000
    f = T.fit_size(2, 50, {"width": 1920, "height": 1080, "fps": 60})
    assert f["video_kbps"] == 24_000


@pytest.mark.parametrize("seconds,short,fps", [(60, 480, 60), (100, 480, 60), (180, 480, 30)])
def test_fit_downscale_ladder(seconds, short, fps):
    f = T.fit_size(seconds, 10, {"width": 1920, "height": 1080, "fps": 60})
    assert f["ok"] and f["short"] == short and f["fps"] == fps


def test_fit_ladder_steps_through_540():
    # 45 s: 720p60 too thin, 540p60 enough
    f = T.fit_size(45, 10, {"width": 1920, "height": 1080, "fps": 60})
    assert f["short"] == 540 and f["width"] == 960


def test_fit_impossible_says_how_long_fits():
    f = T.fit_size(600, 10, {"width": 1920, "height": 1080, "fps": 60})
    assert not f["ok"]
    assert "too small" in f["error"] and "bigger size" in f["error"]
    assert 60 < f["max_seconds"] < 600
    # ...and that length really fits
    assert T.fit_size(f["max_seconds"], 10, {"width": 1920, "height": 1080, "fps": 60})["ok"]


def test_fit_never_upscales_and_handles_vertical():
    f = T.fit_size(5, 10, {"width": 1280, "height": 720, "fps": 30})
    assert (f["width"], f["height"]) == (1280, 720)
    f = T.fit_size(30, 10, {"width": 1080, "height": 1920, "fps": 60})
    assert (f["width"], f["height"]) == (720, 1280)


def test_fit_caps_fps_at_60_and_odd_sizes_are_even():
    f = T.fit_size(5, 50, {"width": 1921, "height": 1081, "fps": 144})
    assert f["fps"] == 60 and f["width"] % 2 == 0 and f["height"] % 2 == 0


def test_fit_tight_budget_lowers_audio_and_separate_tracks_count():
    assert T.fit_size(60, 10, {"width": 1920, "height": 1080, "fps": 60})["audio_kbps"] == 96
    assert T.fit_size(150, 10, {"width": 1920, "height": 1080, "fps": 60})["audio_kbps"] == 64
    one = T.fit_size(20, 10, {"width": 1920, "height": 1080, "fps": 60}, audio_tracks=1)
    two = T.fit_size(20, 10, {"width": 1920, "height": 1080, "fps": 60}, audio_tracks=2)
    assert two["video_kbps"] < one["video_kbps"]
    none = T.fit_size(20, 10, {"width": 1920, "height": 1080, "fps": 60}, audio_tracks=0)
    assert none["audio_kbps"] == 0 and none["video_kbps"] > one["video_kbps"]


def test_fit_retry_aims_lower_and_long_clips_use_nvenc():
    a = T.fit_size(30, 10, {"width": 1920, "height": 1080, "fps": 60})
    b = T.fit_size(30, 10, {"width": 1920, "height": 1080, "fps": 60}, scale=T.FIT_RETRY)
    assert b["target_bytes"] == int(a["target_bytes"] * 0.9) and b["video_kbps"] < a["video_kbps"]
    assert T.fit_size(200, 50, {"width": 1920, "height": 1080, "fps": 60}, nvenc=True)["encoder"] == "nvenc"
    assert T.fit_size(200, 50, {"width": 1920, "height": 1080, "fps": 60}, nvenc=False)["encoder"] == "x264"
    assert T.fit_size(60, 50, {"width": 1920, "height": 1080, "fps": 60}, nvenc=True)["encoder"] == "x264"


# ---------------------------------------------------------------------------
# keyframes


def test_keyframe_snap():
    s = T.keyframe_snap([0.0, 2.0, 4.0, 6.0], 3.1)
    assert s["cut"] == 2.0 and s["earlier"] == pytest.approx(1.1)
    assert "1.10 s earlier" in s["note"] and s["nearby"] == [2.0, 4.0, 6.0]
    s = T.keyframe_snap([0.0, 2.0, 4.0], 4.0)
    assert s["cut"] == 4.0 and s["earlier"] == 0 and "exactly" in s["note"]
    assert T.keyframe_snap([1.0], 0.5)["cut"] == 0.0         # nothing before: the file's start


# ---------------------------------------------------------------------------
# preview proxy decisions


@pytest.mark.parametrize("info,need", [
    (vinfo(), False),
    (vinfo(codec="vp9", ext="webm", acodec="opus"), False),
    (vinfo(codec="av1", ext="mkv", pix="yuv420p10le"), False),
    (vinfo(codec="hevc"), True),
    (vinfo(codec="prores", ext="mov", pix="yuv422p10le"), True),
    (vinfo(codec="dnxhd", ext="mov", pix="yuv422p"), True),
    (vinfo(codec="mpeg2video", ext="ts"), True),
    (vinfo(pix="yuv420p10le", bits=10), True),                 # 10-bit H.264
    (vinfo(pix="yuv422p"), True),
    (vinfo(ext="mkv", acodec="pcm_s16le"), True),
    (vinfo(ext="avi"), True),
    (ainfo(), False),
])
def test_needs_preview_proxy(info, need):
    got, why = T.needs_preview_proxy(info)
    assert got is need
    assert bool(why) is need


def test_proxy_args_nvenc_and_fallback():
    a = T.proxy_args(vinfo(codec="hevc"), nvenc=True)
    assert "h264_nvenc" in a and "-forced-idr" in a
    assert a[a.index("-vf") + 1].startswith("scale=-2:540")
    assert "expr:gte(t,n_forced*0.5)" in a and a[-1] == "mp4" and "+faststart" in a
    b = T.proxy_args(vinfo(codec="hevc", w=1280, h=720), nvenc=False)
    assert "libx264" in b and "ultrafast" in b
    c = T.proxy_args(vinfo(codec="hevc", w=640, h=360), nvenc=False)
    assert c[c.index("-vf") + 1].startswith("scale=trunc(iw/2)")       # never enlarged
    d = T.proxy_args(vinfo(codec="hevc", pix="yuv420p10le", transfer="smpte2084", primaries="bt2020"), True)
    assert "tonemap=tonemap=hable" in d[d.index("-vf") + 1]
    v = T.proxy_args(vinfo(codec="hevc", w=1080, h=1920), True)
    assert v[v.index("-vf") + 1].startswith("scale=540:-2")


# ---------------------------------------------------------------------------
# audio tracks


def test_audio_track_plan_defaults():
    two = vinfo(audio=2)["audio"]
    assert T.audio_track_plan(two, "fit")["mode"] == "mix"
    assert T.audio_track_plan(two, "fast_720")["mode"] == "mix"
    assert T.audio_track_plan(two, "hq")["mode"] == "separate"
    assert T.audio_track_plan(two, "dnxhr_hq")["mode"] == "separate"
    assert T.audio_track_plan(two, "original")["mode"] == "separate"
    assert T.audio_track_plan(two, "mp3")["mode"] == "mix"
    labels = T.audio_track_plan(two, "fit")["labels"]
    assert labels == ["Track 1: Game (eng, AAC, stereo)", "Track 2: Mic (eng, AAC, stereo)"]


def test_audio_track_plan_choices():
    two = vinfo(audio=2)["audio"]
    sep = T.audio_track_plan(two, "fit", "separate")
    assert sep["mode"] == "separate" and "first track" in sep["warning"]
    assert T.audio_track_plan(two, "hq", "mix")["mode"] == "mix"
    one = T.audio_track_plan(two, "fit", "t1")
    assert one["mode"] == "one" and one["tracks"] == [1] and "Mic" in one["note"]
    assert T.audio_track_plan(two, "fit", "t9")["mode"] == "mix"          # out of range -> the default
    assert T.audio_track_plan(two, "fit", "none")["mode"] == "none"
    orig = T.audio_track_plan(two, "original", "mix")
    assert orig["mode"] == "separate" and "re-encode" in orig["note"]
    assert T.audio_track_plan(two, "wav", "separate")["mode"] == "mix"
    assert T.audio_track_plan(vinfo(audio=1)["audio"], "hq", "separate")["mode"] == "one"
    assert T.audio_track_plan([], "fit")["mode"] == "none"


def test_mix_goes_through_amix_and_separate_keeps_every_track():
    p = T.plan_trim(vinfo(audio=2), [(1, 6)], "fit", {"size_mb": 10})
    g = graph_of(p.outputs[0].args)
    assert "[0:1][0:2]amix=inputs=2" in g and "normalize=0" in g and "alimiter" in g
    assert p.outputs[0].args.count("-map") == 2                     # video + the one mixed track
    p = T.plan_trim(vinfo(audio=2), [(1, 6)], "hq", {})
    g = graph_of(p.outputs[0].args)
    assert "amix" not in g and "[0:1]aresample" in g and "[0:2]aresample" in g
    assert p.outputs[0].args.count("-map") == 3
    p = T.plan_trim(vinfo(audio=2), [(1, 6)], "fit", {"audio": "none"})
    assert p.outputs[0].args.count("-map") == 1 and "-c:a" not in p.outputs[0].args


# ---------------------------------------------------------------------------
# presets


def test_fit_plan_is_two_pass_x264():
    p = T.plan_trim(vinfo(), [(0, 30)], "fit", {"size_mb": 10, "nvenc": True})
    assert p.ok and p.description.startswith("720p60 at 2.4 Mb/s")
    o = p.outputs[0]
    assert o.limit_bytes == 10_000_000 and o.estimate and o.estimate < 10_000_000
    assert "libx264" in o.args and "-b:v" in o.args and o.args[o.args.index("-b:v") + 1] == "2405k"
    assert "scale=1280:720:flags=lanczos" in graph_of(o.args) and "format=yuv420p" in graph_of(o.args)
    assert o.pass1 and "-an" in o.pass1 and o.pass1[-2:] == ["-f", "null"]
    assert "aresample" not in graph_of(o.pass1)                       # pass 1: video only
    assert o.retry and "2164k" in o.retry["args"]                     # 90 %
    assert o.args[o.args.index("-c:a") + 1] == "aac" and "128k" in o.args
    assert "+faststart" in o.args and o.ext == "mp4"


def test_fit_impossible_fails_before_starting():
    p = T.plan_trim(vinfo(dur=1200), [(0, 1200)], "fit", {"size_mb": 10})
    assert not p.ok and "too small" in p.error


def test_fit_long_clip_uses_nvenc_one_pass():
    p = T.plan_trim(vinfo(dur=600), [(0, 240)], "fit", {"size_mb": 50, "nvenc": True})
    o = p.outputs[0]
    assert "h264_nvenc" in o.args and o.pass1 is None and "-multipass" in o.args


def test_fast_presets_nvenc_and_x264_fallback():
    p = T.plan_trim(vinfo(w=2560, h=1440), [(0, 10)], "fast_1080", {"nvenc": True})
    a = p.outputs[0].args
    assert "h264_nvenc" in a and a[a.index("-preset") + 1] == "p4" and a[a.index("-cq") + 1] == "23"
    assert "scale=1920:1080" in graph_of(a) and "160k" in a and "+faststart" in a
    p = T.plan_trim(vinfo(w=2560, h=1440), [(0, 10)], "fast_720", {"nvenc": False})
    a = p.outputs[0].args
    assert "libx264" in a and "veryfast" in a and a[a.index("-crf") + 1] == "23"
    assert "scale=1280:720" in graph_of(a)
    # never upscales
    p = T.plan_trim(vinfo(w=1280, h=720), [(0, 10)], "fast_1080", {"nvenc": True})
    assert "lanczos" not in graph_of(p.outputs[0].args) and p.outputs[0].summary.startswith("720p60")


def test_hq_x264_or_gpu_toggle():
    a = T.plan_trim(vinfo(), [(0, 10)], "hq", {"nvenc": True}).outputs[0].args
    assert "libx264" in a and a[a.index("-crf") + 1] == "17" and "medium" in a and "320k" in a
    a = T.plan_trim(vinfo(), [(0, 10)], "hq", {"nvenc": True, "gpu": True}).outputs[0].args
    assert "h264_nvenc" in a and a[a.index("-cq") + 1] == "17"
    p = T.plan_trim(vinfo(), [(0, 10)], "hq", {"nvenc": False, "gpu": True})
    assert "libx264" in p.outputs[0].args and "No NVENC" in p.warnings[0]


def test_more_formats_use_the_downloader_presets():
    p = T.plan_trim(vinfo(audio=2), [(0, 10)], "dnxhr_hq", {})
    o = p.outputs[0]
    assert o.ext == "mov" and "dnxhd" in o.args and "dnxhr_hq" in o.args
    assert "fps=60" in graph_of(o.args) and "format=yuv422p" in graph_of(o.args)
    assert "-fps_mode:v:0" in o.args and "cfr" in o.args and o.args.count("pcm_s24le") == 1
    assert o.args.count("-map") == 3                                  # separate tracks for Resolve
    p = T.plan_trim(vinfo(audio=2), [(0, 10)], "mp3", {})
    o = p.outputs[0]
    assert o.ext == "mp3" and "-vn" in o.args and "amix" in graph_of(o.args) and "[vout]" not in graph_of(o.args)
    p = T.plan_trim(vinfo(), [(0, 10)], "h264", {"nvenc": True})
    assert p.outputs[0].ext == "mp4" and "h264_nvenc" in p.outputs[0].args


def test_hdr_is_tonemapped_and_10bit_becomes_8bit():
    hdr = vinfo(codec="hevc", pix="yuv420p10le", transfer="smpte2084", primaries="bt2020", space="bt2020nc")
    for preset in ("fit", "fast_1080", "hq", "h264_pcm"):
        p = T.plan_trim(hdr, [(0, 5)], preset, {"nvenc": True})
        g = graph_of(p.outputs[0].args)
        assert "zscale=tin=smpte2084:pin=bt2020:min=bt2020nc:t=linear" in g, preset
        assert "tonemap=tonemap=hable" in g and "zscale=t=bt709:m=bt709:r=tv" in g
        assert any("tone-mapped" in n for n in p.notes)
    hlg = vinfo(codec="hevc", pix="yuv420p10le", transfer="arib-std-b67", primaries="bt2020")
    assert "tin=arib-std-b67" in graph_of(T.plan_trim(hlg, [(0, 5)], "fit", {}).outputs[0].args)
    ten = vinfo(codec="hevc", pix="yuv420p10le", bits=10)
    p = T.plan_trim(ten, [(0, 5)], "fast_720", {})
    assert "tonemap" not in graph_of(p.outputs[0].args) and "format=yuv420p" in graph_of(p.outputs[0].args)
    assert any("8-bit" in n for n in p.notes)
    assert T.hdr_kind({"color_transfer": "bt709"}) is None


def test_vfr_kept_except_resolve():
    vfr = vinfo(fps="60/1", avg="5000/149")
    p = T.plan_trim(vfr, [(0, 5)], "fit", {})
    assert "fps=" not in graph_of(p.outputs[0].args) and "vfr" in p.outputs[0].args
    assert any("timing is kept" in n for n in p.notes)
    p = T.plan_trim(vfr, [(0, 5)], "h264_pcm", {})
    assert "fps=60" in graph_of(p.outputs[0].args) and any("constant" in n for n in p.notes)


def test_rotated_phone_video_counts_as_vertical():
    p = T.plan_trim(vinfo(w=1920, h=1080, rotation=-90), [(0, 5)], "fast_720", {})
    assert "scale=720:1280" in graph_of(p.outputs[0].args)


def test_segments_separate_or_joined():
    p = T.plan_trim(vinfo(audio=2), [(1, 3), (10, 14)], "fast_720", {})
    assert len(p.outputs) == 2 and p.outputs[1].inputs == [["-ss", "10.000", "-t", "4.000"]]
    p = T.plan_trim(vinfo(audio=2), [(1, 3), (10, 14)], "fast_720", {"join": True})
    assert len(p.outputs) == 1 and len(p.outputs[0].inputs) == 2 and p.outputs[0].duration == 6
    g = graph_of(p.outputs[0].args)
    assert "concat=n=2:v=1:a=1[cv][ca0]" in g and "[0:1][0:2]amix" in g and "[1:1][1:2]amix" in g
    p = T.plan_trim(vinfo(audio=2), [(1, 3), (10, 14)], "hq", {"join": True})
    assert "concat=n=2:v=1:a=2" in graph_of(p.outputs[0].args)
    assert p.outputs[0].name_in == 1 and p.outputs[0].name_out == 14


def test_original_is_a_stream_copy_with_the_real_cut():
    p = T.plan_trim(vinfo(ext="mkv", audio=2), [(12.4, 17.5)], "original", {}, keyframes=[[8.0, 11.8, 14.0]])
    o = p.outputs[0]
    assert o.ext == "mkv" and "-c" in o.args and o.args[o.args.index("-c") + 1] == "copy"
    assert o.inputs == [["-ss", "12.400", "-to", "17.500"]]
    assert o.snap["cut"] == 11.8 and "0.60 s earlier" in p.description
    assert o.duration == pytest.approx(5.7) and o.args.count("-map") == 3
    assert "matroska" in o.args and o.pass1 is None
    p = T.plan_trim(vinfo(ext="avi"), [(1, 2)], "original", {})
    assert p.outputs[0].ext == "avi"
    p = T.plan_trim(vinfo(ext="xyz"), [(1, 2)], "original", {})
    assert p.outputs[0].ext == "mkv"


def test_original_join_uses_the_concat_demuxer():
    p = T.plan_trim(vinfo(), [(1, 3), (8, 9)], "original", {"join": True})
    o = p.outputs[0]
    assert o.concat_copy and o.inputs == [["-f", "concat", "-safe", "0"]]
    assert "keyframe" in p.warnings[0]
    text = T.concat_list_text("D:\\Clips\\it's here.mp4", o.segments)
    assert "file 'D:\\Clips\\it'\\''s here.mp4'" in text
    assert "inpoint 1.000\noutpoint 3.000" in text and "inpoint 8.000\noutpoint 9.000" in text


def test_sound_files_and_bad_input():
    assert not T.plan_trim(ainfo(), [(0, 5)], "fit", {}).ok
    p = T.plan_trim(ainfo(), [(0, 5)], "mp3", {})
    assert p.ok and p.outputs[0].ext == "mp3"
    assert T.plan_trim(ainfo(), [(0, 5)], "original", {}).outputs[0].ext == "mp3"
    assert not T.plan_trim(vinfo(), [(0, 5)], "nope", {}).ok
    assert "past the end" in T.plan_trim(vinfo(dur=10), [(20, 25)], "fit", {}).error
    assert not T.plan_trim(vinfo(), [(5, 5.01)], "fit", {}).ok
    p = T.plan_trim(vinfo(dur=10), [(2, None)], "fast_720", {})
    assert p.outputs[0].segments == [[2.0, 10.0]]
    assert T.plan_trim(vinfo(dur=10), [], "fast_720", {}).outputs[0].segments == [[0.0, 10.0]]
    assert T.plan_trim(vinfo(dur=10), [(2, 99)], "fast_720", {}).outputs[0].segments == [[2.0, 10.0]]


@pytest.mark.parametrize("raw", [{"size_mb": 0}, {"size_mb": 5000}, {"size_mb": "10"}, {"size_mb": True},
                                 {"audio": "mixx"}, {"audio": "t12345"}, {"audio": 3}, "x", []])
def test_clean_options_refuses(raw):
    with pytest.raises(T.TrimError):
        T.clean_options(raw)


def test_clean_options_keeps_known_keys():
    o = T.clean_options({"size_mb": 25, "audio": "t1", "join": 1, "gpu": False, "evil": "x"})
    assert o == {"size_mb": 25, "audio": "t1", "join": True, "gpu": False}


def test_public_plan_hides_ffmpeg_arguments():
    pub = json.dumps(T.plan_trim(vinfo(), [(0, 5)], "fit", {}).public())
    assert "libx264" not in pub and "-filter_complex" not in pub and "720p60" not in pub or "Mb/s" in pub
    assert '"args"' not in pub and '"pass1"' not in pub and '"inputs"' not in pub


def test_command_two_pass_retry_and_concat():
    o = asdict(T.plan_trim(vinfo(), [(1, 6)], "fit", {}).outputs[0])
    c1 = T.command(o, "S.mp4", "O.mp4", passlog="P", pass_no=1)
    assert c1[:6] == ["-ss", "1.000", "-t", "5.000", "-i", "S.mp4"]
    assert c1[-5:-1] == ["-pass", "1", "-passlogfile", "P"] and "O.mp4" not in c1
    c2 = T.command(o, "S.mp4", "O.mp4", passlog="P")
    assert c2[-6:] == ["-pass", "2", "-passlogfile", "P", "O.mp4"][-5:] or c2[-1] == "O.mp4"
    assert "-pass" in c2 and c2[c2.index("-pass") + 1] == "2"
    r = T.command(o, "S.mp4", "O.mp4", passlog="P", retry=True)
    assert o["retry"]["args"][o["retry"]["args"].index("-b:v") + 1] in r
    with pytest.raises(ValueError):
        T.command(o, "S.mp4", "O.mp4")                         # two-pass needs a passlog
    oc = asdict(T.plan_trim(vinfo(), [(1, 3), (5, 6)], "original", {"join": True}).outputs[0])
    cc = T.command(oc, "S.mp4", "O.mp4", concat_list="L.txt")
    assert cc[:5] == ["-f", "concat", "-safe", "0", "-i"] and cc[5] == "L.txt"


def test_output_name_template():
    from magpie.engine.paths import render_filename
    o = T.plan_trim(vinfo(), [(5, 10.5)], "fit", {}).outputs[0]
    name = render_filename(T.DEFAULT_TRIM_TEMPLATE, T.output_fields("My clip.mkv", o, "fit"))
    assert name == "My clip (trim 0m05s-0m10.5s).mp4"


def test_estimates_are_given():
    for preset in T.TRIM_PRESETS:
        p = T.plan_trim(vinfo(), [(0, 10)], preset, {"nvenc": True})
        assert p.ok and p.estimate and p.estimate > 0 and p.seconds and p.seconds > 0, preset


# ---------------------------------------------------------------------------
# Real ffmpeg

needs_ff = pytest.mark.skipif(not (TOOLS.ffmpeg and TOOLS.ffprobe), reason="FFmpeg not found")


def _ff(*args):
    r = subprocess.run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True,
                       text=True, timeout=300)
    assert r.returncode == 0, r.stderr


def _probe(path):
    return convert.probe(TOOLS.ffprobe, path)


@pytest.fixture(scope="module")
def clips():
    if not (TOOLS.ffmpeg and TOOLS.ffprobe):
        pytest.skip("FFmpeg not found")
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "out").mkdir(parents=True)
    two = OUT / "two_tracks.mkv"
    _ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=8", "-f", "lavfi", "-i", "sine=f=330:d=8",
        "-f", "lavfi", "-i", "sine=f=990:d=8", "-map", "0:v", "-map", "1:a", "-map", "2:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "60", "-c:a", "aac",
        "-metadata:s:a:0", "title=Game", "-metadata:s:a:1", "title=Mic", str(two))
    hevc = OUT / "hevc.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=3", "-f", "lavfi", "-i", "sine=d=3",
        "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error", "-tag:v", "hvc1",
        "-c:a", "aac", str(hevc))
    return {"two": two, "hevc": hevc}


@pytest.fixture
def tmpdata(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TMP_DIR", tmp_path / "tmp")
    return tmp_path


def run_job(info, src, preset, segments, options=None, keyframes=None, tweak=None):
    """Plan + worker.run_trim, like the server and the worker do."""
    from magpie import worker
    p = T.plan_trim(info, segments, preset, {"nvenc": False, **(options or {})}, keyframes)
    assert p.ok, p.error
    o = asdict(p.outputs[0])
    if tweak:
        tweak(o)
    job = {"tool": "trim", "job_id": "t" + preset, "src": str(src), "dest": str(OUT / "out"),
           "name": f"{src.stem}-{preset}.{o['ext']}", "output": o, "preset": preset, "warnings": p.warnings}
    events = []
    res = worker.run_trim(job, TOOLS, events.append, threading.Event())
    return p, res, events


@needs_ff
def test_real_two_tracks_mix_to_one_on_the_discord_preset(clips, tmpdata):
    info = _probe(clips["two"])
    p, res, events = run_job(info, clips["two"], "fit", [(1, 4)], {"size_mb": 10})
    out = _probe(res["path"])
    assert len(out["audio"]) == 1 and out["video"]["codec"] == "h264" and out["video"]["pix_fmt"] == "yuv420p"
    assert abs(out["duration"] - 3) < 0.1
    labels = [e.get("label") for e in events]
    assert "Pass 1 of 2" in labels and "Pass 2 of 2" in labels
    p, res, _ = run_job(info, clips["two"], "hq", [(1, 4)])
    assert len(_probe(res["path"])["audio"]) == 2


@needs_ff
def test_real_original_cut_reports_the_keyframe(clips, tmpdata):
    info = _probe(clips["two"])
    ks = T.keyframes_near(TOOLS.ffprobe, clips["two"], 3.0, info.get("start_time"))
    assert 2.0 in ks and 0.0 in ks                              # -g 60 at 30 fps: a keyframe every 2 s
    p, res, events = run_job(info, clips["two"], "original", [(3.0, 5.0)], keyframes=[ks])
    assert p.outputs[0].snap["cut"] == 2.0 and "1.00 s earlier" in p.description
    out = _probe(res["path"])
    assert abs(out["duration"] - 3.0) < 0.15 and len(out["audio"]) == 2
    assert [e.get("label") for e in events if e.get("label")][-2] == "Copying"


@needs_ff
def test_real_join_and_original_join(clips, tmpdata):
    info = _probe(clips["two"])
    _, res, _ = run_job(info, clips["two"], "fast_720", [(0.5, 1.5), (5, 6)], {"join": True})
    assert abs(_probe(res["path"])["duration"] - 2.0) < 0.1
    _, res, _ = run_job(info, clips["two"], "original", [(0, 2), (4, 6)], {"join": True})
    assert abs(_probe(res["path"])["duration"] - 4.0) < 0.2


@needs_ff
def test_real_size_check_retries_once(clips, tmpdata):
    info = _probe(clips["two"])
    _, first, _ = run_job(info, clips["two"], "fit", [(0, 6)], {"size_mb": 1})
    size = (OUT / "out" / first["path"].split("\\")[-1]).stat().st_size

    def tight(o):
        o["limit_bytes"] = size - 1                       # the first try is "over"; 90 % fits
    _, res, events = run_job(info, clips["two"], "fit", [(0, 6)], {"size_mb": 1}, tweak=tight)
    assert any("encoded again at 90 %" in w for w in res["warnings"])
    assert any(str(e.get("label", "")).startswith("Again at 90 %") for e in events)

    def impossible(o):
        o["limit_bytes"] = 1000
    from magpie.worker import ConvertError
    with pytest.raises(ConvertError, match="Even the second try"):
        run_job(info, clips["two"], "fit", [(0, 6)], {"size_mb": 1}, tweak=impossible)


@needs_ff
def test_real_hevc_preview_proxy(clips, tmp_path):
    from magpie.engine.ffmpeg import run_ffmpeg
    info = _probe(clips["hevc"])
    assert T.needs_preview_proxy(info)[0]
    out = tmp_path / "proxy.mp4"
    run_ffmpeg(TOOLS.ffmpeg, ["-i", str(clips["hevc"]), *T.proxy_args(info, False), str(out)], duration=3)
    p = _probe(out)
    assert p["video"]["codec"] == "h264" and p["video"]["height"] == 540 and not T.needs_preview_proxy(p)[0]
    ks = T.keyframes_near(TOOLS.ffprobe, out, 2.0, 0)
    assert len([k for k in ks if k <= 2.0]) >= 4                 # a keyframe every 0.5 s


@needs_ff
def test_real_30s_1080p60_fits_under_10mb(tmpdata):
    """The acceptance case: 30 s of busy 1080p60 -> the 10 MB preset -> <= 10,000,000 bytes."""
    src = OUT / "busy_1080p60.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=60:d=30,noise=alls=10:allf=t+u", "-f", "lavfi",
        "-i", "sine=f=440:d=30", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-c:a", "aac",
        "-b:a", "192k", str(src))
    info = _probe(src)
    p, res, _ = run_job(info, src, "fit", [(0, 30)], {"size_mb": 10})
    size = (OUT / "out" / res["path"].split("\\")[-1]).stat().st_size
    assert size <= 10_000_000, size
    out = _probe(res["path"])
    assert abs(out["duration"] - 30) < 0.1 and out["video"]["codec"] == "h264" and out["audio"]
    src.unlink()
