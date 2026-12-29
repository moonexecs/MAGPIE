"""
The File Converter's planner (engine/convert.py).

The first part is pure: fake ffprobe JSON -> summarize() -> plan(), checking the
decisions (remux / partial / re-encode and why, image filters, audio copy or
encode, GIF settings) and the ffmpeg arguments. The second part runs real,
small conversions with the bundled FFmpeg (skipped if it isn't installed) in
test-output/phase6/pytest: a remux keeps the streams bit for bit, WebP alpha
survives PNG, MP3 tags + cover survive, a GIF of a 5 s clip stays small, an
iPhone-style tiled HEIC converts.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from magpie import config
from magpie.engine import convert
from magpie.engine.convert import plan, summarize

# ---------------------------------------------------------------------------
# fake ffprobe output


def ff(fmt: str, streams: list[dict], duration: float | None = 10.0, tags: dict | None = None,
       groups: list[dict] | None = None, bit_rate: int | None = 4_000_000) -> dict:
    f = {"format_name": fmt, "tags": tags or {}}
    if duration is not None:
        f["duration"] = str(duration)
    if bit_rate:
        f["bit_rate"] = str(bit_rate)
    return {"format": f, "streams": streams, "stream_groups": groups or []}


def vs(index=0, codec="h264", w=1920, h=1080, pix="yuv420p", rate="30/1", **kw) -> dict:
    s = {"index": index, "codec_type": "video", "codec_name": codec, "width": w, "height": h, "pix_fmt": pix,
         "r_frame_rate": rate, "avg_frame_rate": rate}
    s.update(kw)
    return s


def aus(index=1, codec="aac", rate=48000, channels=2, **kw) -> dict:
    s = {"index": index, "codec_type": "audio", "codec_name": codec, "sample_rate": str(rate), "channels": channels}
    s.update(kw)
    return s


def sub(index, codec) -> dict:
    return {"index": index, "codec_type": "subtitle", "codec_name": codec}


def cover(index, codec="mjpeg") -> dict:
    return {"index": index, "codec_type": "video", "codec_name": codec, "width": 500, "height": 500,
            "pix_fmt": "yuvj420p", "disposition": {"attached_pic": 1}}


def video(name="clip.mkv", fmt="matroska,webm", v="h264", a="aac", extra=(), **kw):
    streams = [vs(codec=v)]
    if a:
        streams.append(aus(codec=a))
    streams += list(extra)
    return summarize(ff(fmt, streams, **kw), name, 10_000_000)


def image(name="pic.png", fmt="png_pipe", codec="png", pix="rgba", w=800, h=600, frames=None, **kw):
    s = vs(codec=codec, w=w, h=h, pix=pix, rate="25/1")
    if frames:
        s["nb_read_packets"] = str(frames)
    return summarize(ff(fmt, [s], duration=None if not frames else 2.0, **kw), name, 50_000)


def audio(name="song.flac", codec="flac", rate=44100, bits=16, with_cover=False, tags=None, fmt="flac"):
    streams = [aus(index=0, codec=codec, rate=rate, bits_per_raw_sample=str(bits))]
    if with_cover:
        streams.append(cover(1))
    return summarize(ff(fmt, streams, duration=180.0, tags=tags), name, 20_000_000)


def args_of(p) -> str:
    return " ".join(p.args)


# ---------------------------------------------------------------------------
# summarize()


def test_summarize_video_audio_subs_cover():
    info = video(extra=[sub(2, "subrip"), cover(3)], tags={"title": "T"})
    assert info["kind"] == "video"
    assert info["video"]["codec"] == "h264" and info["video"]["fps"] == 30
    assert info["video"]["input"] == "0:0"
    assert [a["codec"] for a in info["audio"]] == ["aac"]
    assert info["subtitles"] == [{"index": 2, "codec": "subrip"}]
    assert info["cover"] == {"index": 3, "codec": "mjpeg"}
    assert info["tags"] == {"title": "T"}
    assert convert.groups_for(info) == ["video", "gif", "audio"]


def test_summarize_images():
    png = image()
    assert png["kind"] == "image" and png["alpha"] and not png["animated"] and png["duration"] is None
    jpg = image("p.jpg", "image2", "mjpeg", "yuvj420p")
    assert jpg["kind"] == "image" and not jpg["alpha"]
    gif = image("a.gif", "gif", "gif", "bgra", frames=12)
    assert gif["animated"] and gif["frames"] == 12
    assert convert.groups_for(png) == ["image"]


def test_summarize_heic_tile_grid_uses_stream_group():
    tiles = [vs(index=i, codec="hevc", w=512, h=512, rate="1/1") for i in range(4)]
    groups = [{"index": 0, "type": "Tile Grid", "width": 1024, "height": 1024,
               "streams": [{"index": i} for i in range(4)]}]
    info = summarize(ff("mov,mp4,m4a,3gp,3g2,mj2", tiles, duration=None, groups=groups,
                        tags={"major_brand": "heic"}), "IMG_0001.HEIC", 2_000_000)
    assert info["kind"] == "image" and info["tile_grid"]
    assert info["video"]["width"] == 1024 and info["video"]["height"] == 1024
    assert info["video"]["input"] == "0:g:0"
    assert info["other"] == 0
    p = plan(info, "jpg", {})
    assert p.ok and "[0:g:0]" in args_of(p)


def test_summarize_audio_tags_from_stream_and_unknown():
    info = summarize(ff("ogg", [aus(index=0, codec="vorbis", tags={"TITLE": "Song", "ARTIST": "Me"})]), "a.ogg", 1)
    assert info["kind"] == "audio" and info["tags"] == {"title": "Song", "artist": "Me"}
    empty = summarize(ff("data", []), "x.bin", 1)
    assert empty["kind"] == "unknown"
    assert not plan(empty, "mp4").ok


def test_svg_size():
    assert convert.svg_size('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">') == (200, 100)
    assert convert.svg_size('<svg viewBox="0 0 64 32" xmlns="http://www.w3.org/2000/svg">') == (64, 32)
    assert convert.svg_size("<html>nope</html>") is None


# ---------------------------------------------------------------------------
# video


def test_remux_when_codecs_fit():
    p = plan(video(), "mp4")
    assert p.ok and p.mode == "remux" and p.badge.startswith("Remux (instant")
    a = args_of(p)
    assert "-c:v:0 copy" in a and "-c:a copy" in a and "+faststart" in a and a.endswith("-f mp4")
    assert "-map_metadata 0" in a and "-map_chapters 0" in a


def test_partial_when_only_audio_doesnt_fit():
    p = plan(video(a="opus"), "mp4")
    assert p.mode == "partial"
    assert "Opus audio can't go in .mp4" in p.badge
    a = args_of(p)
    assert "-c:v:0 copy" in a and "-c:a aac" in a
    mov = plan(video(a="opus"), "mov")
    assert mov.mode == "partial" and "pcm_s24le" in args_of(mov)


def test_encode_when_video_doesnt_fit_and_reason():
    p = plan(video("clip.webm", v="vp9", a="opus"), "mp4")
    assert p.mode == "encode"
    assert "VP9 video can't go in .mp4" in p.badge
    assert "-c:v:0 copy" not in args_of(p)
    webm = plan(video(), "webm")
    assert webm.mode == "encode" and "libvpx-vp9" in args_of(webm) and "libopus" in args_of(webm)


def test_force_and_downscale():
    forced = plan(video(), "mp4", {"force_encode": True})
    assert forced.mode == "encode" and forced.badge == "Re-encode"
    small = plan(video(), "mp4", {"quality": "720"})
    assert small.mode == "encode" and small.width == 1280 and small.height == 720
    assert "scale=" in args_of(small)
    # Never enlarged: 720p asked from a 480p source keeps the remux.
    lowres = summarize(ff("matroska,webm", [vs(w=854, h=480), aus()]), "s.mkv", 1)
    assert plan(lowres, "mp4", {"quality": "720"}).mode == "remux"


def test_resolve_targets_always_encode():
    for t in ("h264_pcm", "dnxhr_sq", "dnxhr_hq"):
        p = plan(video(), t)
        assert p.ok and p.mode == "encode" and p.ext == "mov", t
    assert "dnxhd" in args_of(plan(video(), "dnxhr_hq"))


def test_subtitles_per_container():
    info = video(extra=[sub(2, "subrip"), sub(3, "hdmv_pgs_subtitle")])
    mp4 = plan(info, "mp4")
    assert "mov_text" in args_of(mp4) and "-map 0:2" in args_of(mp4) and "-map 0:3" not in args_of(mp4)
    assert any("subtitle" in n.lower() for n in mp4.notes)
    webm = plan(info, "webm")
    assert "webvtt" in args_of(webm)
    mkv = plan(info, "mkv")
    assert "-map 0:3" in args_of(mkv)        # MKV keeps bitmap subtitles


def test_hevc_gets_hvc1_tag_in_mp4():
    p = plan(video(v="hevc"), "mp4")
    assert p.mode == "remux" and "-tag:v:0 hvc1" in args_of(p)


def test_same_container_same_codecs_warns():
    p = plan(video("clip.mp4", fmt="mov,mp4,m4a,3gp,3g2,mj2"), "mp4")
    assert p.mode == "remux" and p.warnings


def test_video_to_image_is_refused():
    p = plan(video(), "png")
    assert not p.ok and "can't become" in p.error


# ---------------------------------------------------------------------------
# images


def test_alpha_to_jpg_flattens_on_background():
    p = plan(image(), "jpg", {"background": "#102030", "quality": 90})
    assert p.ok and p.mode == "image" and p.lane == "image"
    a = args_of(p)
    assert "drawbox" in a and "0x102030" in a.lower().replace("#", "0x")
    assert "-filter_complex" in a and "-map [out]" in a
    assert any("transparen" in n.lower() for n in p.notes + p.warnings)


def test_png_keeps_alpha_and_webp_quality():
    png = plan(image(), "png")
    assert "drawbox" not in args_of(png)
    webp = plan(image(), "webp", {"quality": 70})
    assert "-quality 70" in args_of(webp)
    lossless = plan(image(), "webp", {"quality": 100})
    assert "-lossless 1" in args_of(lossless)
    flat = plan(image(), "png", {"keep_alpha": False, "background": "#000000"})
    assert "drawbox" in args_of(flat)


def test_animated_stays_animated_where_possible():
    gif = image("a.gif", "gif", "gif", "bgra", frames=20)
    to_webp = plan(gif, "webp")
    assert to_webp.ok and "libwebp_anim" in args_of(to_webp) and "-loop 0" in args_of(to_webp)
    to_png = plan(gif, "png")
    assert to_png.ok and any("first frame" in n.lower() for n in to_png.notes + to_png.warnings)
    webp = image("a.webp", "webp_pipe", "webp", "yuva420p")
    to_gif = plan(webp, "gif")
    assert "palettegen" in args_of(to_gif) and "paletteuse" in args_of(to_gif)


def test_resize_rules():
    assert convert.image_size(4000, 3000, {"mode": "fit", "width": 1000}) == (1000, 750)
    assert convert.image_size(400, 300, {"mode": "fit", "width": 1000}) == (400, 300)       # never enlarged
    assert convert.image_size(400, 300, {"mode": "percent", "percent": 50}) == (200, 150)
    assert convert.image_size(400, 300, {"mode": "none"}) == (400, 300)
    p = plan(image(w=4000, h=3000), "jpg", {"resize": {"mode": "fit", "width": 1000, "height": 1000}})
    assert (p.width, p.height) == (1000, 750) and "scale=1000:750" in args_of(p)


def test_jpg_quality_maps_to_qscale():
    hi = plan(image(pix="rgb24"), "jpg", {"quality": 100})
    lo = plan(image(pix="rgb24"), "jpg", {"quality": 1})
    qhi = int(hi.args[hi.args.index("-q:v") + 1])
    qlo = int(lo.args[lo.args.index("-q:v") + 1])
    assert qhi == 2 and qlo == 31


def test_avif_keeps_alpha_with_alpha_plane():
    p = plan(image(), "avif", {"quality": 60})
    a = args_of(p)
    assert "libaom-av1" in a and "alphaextract" in a and "-still-picture 1" in a


def test_svg_plans_a_raster_width():
    info = summarize(ff("svg_pipe", [], duration=None), "logo.svg", 900, svg=(200, 100))
    assert info["svg"] and info["kind"] == "image"
    p = plan(info, "png", {"svg_width": 800})
    assert p.ok and p.raster_width == 800 and (p.width, p.height) == (800, 400)


# ---------------------------------------------------------------------------
# audio


def test_audio_copy_when_codec_matches():
    p = plan(audio(), "flac")
    assert p.mode == "copy" and "-c:a copy" in args_of(p)
    m4a = plan(video(), "m4a")              # extract AAC from a video: copied
    assert m4a.mode == "copy" and "-vn" in args_of(m4a) or "-map 0:1" in args_of(m4a)


def test_audio_encode_bitrate_rate_and_cover():
    info = audio(with_cover=True, tags={"title": "Song", "artist": "Me"})
    mp3 = plan(info, "mp3", {"bitrate": 192})
    a = args_of(mp3)
    assert mp3.mode == "encode" and "libmp3lame" in a and "192k" in a
    assert "attached_pic" in a and "-map_metadata 0" in a
    opus = plan(info, "opus")
    assert "48000" in args_of(opus) and "attached_pic" not in args_of(opus)
    assert "-map_metadata:s:a:0 0:g" in args_of(opus)
    rs = plan(info, "flac", {"sample_rate": 48000})
    assert rs.mode == "encode" and "soxr" in args_of(rs)


def test_wav_keeps_24_bit():
    hi = plan(audio(bits=24), "wav")
    assert "pcm_s24le" in args_of(hi)
    lo = plan(audio(bits=16), "wav")
    assert "pcm_s16le" in args_of(lo)


# ---------------------------------------------------------------------------
# GIF


def test_gif_args_trim_and_warning():
    long = summarize(ff("matroska,webm", [vs(w=1920, h=1080), aus()], duration=60.0), "long.mkv", 1)
    p = plan(long, "gif_anim", {"fps": 15, "width": 480, "start": 5.0, "end": 9.0})
    assert p.ok and p.group == "gif" and p.ext == "gif"
    assert p.input_args[0] == "-ss" and float(p.input_args[1]) == 5.0
    assert "-t" in p.input_args
    a = args_of(p)
    assert "fps=15" in a and "scale=480" in a and "palettegen" in a and "paletteuse" in a and "-loop 0" in a
    assert p.duration == pytest.approx(4.0)
    whole = plan(long, "gif_anim", {"fps": 15, "width": 480})
    assert whole.warnings                    # 60 s is too long for a GIF
    no_loop = plan(long, "gif_anim", {"loop": False, "start": 0, "end": 2})
    assert "-loop -1" in args_of(no_loop)


def test_gif_estimate_grows_with_size():
    assert convert.gif_estimate(480, 270, 15, 5) < convert.gif_estimate(640, 360, 15, 5)


# ---------------------------------------------------------------------------
# options and names


def test_clean_options():
    assert convert.clean_options("image", {})["quality"] == 85
    assert convert.clean_options("image", {"background": "ABCDEF"})["background"] == "#abcdef"
    assert convert.clean_options("image", {"junk": 1}).get("junk") is None
    with pytest.raises(ValueError):
        convert.clean_options("image", {"quality": 0})
    with pytest.raises(ValueError):
        convert.clean_options("image", {"background": "red; drop"})
    with pytest.raises(ValueError):
        convert.clean_options("image", {"resize": {"mode": "percent", "percent": 1000}})
    with pytest.raises(ValueError):
        convert.clean_options("video", {"quality": "8k"})
    with pytest.raises(ValueError):
        convert.clean_options("audio", {"bitrate": 1000})
    with pytest.raises(ValueError):
        convert.clean_options("gif", {"fps": 60})
    with pytest.raises(ValueError):
        convert.clean_options("gif", {"start": 5, "end": 2})
    with pytest.raises(ValueError):
        convert.clean_options("nope", {})
    with pytest.raises(ValueError):
        convert.clean_options("image", "not a dict")


def test_output_name_and_command():
    p = plan(video("My: clip?.mkv"), "mp4")
    name = convert.output_name("My: clip?.mkv", p)
    assert name.endswith(".mp4") and ":" not in name and "?" not in name
    cmd = convert.command(p, "in.mkv", "out.mp4")
    assert cmd[cmd.index("-i") + 1] == "in.mkv" and cmd[-1] == "out.mp4"
    with pytest.raises(ValueError):
        convert.command(plan(video(), "png"), "a", "b")


def test_unknown_target():
    assert not plan(video(), "exe").ok
    assert convert.target_group("exe") == ""


def test_public_plan_has_no_args():
    d = plan(video(), "mp4").public()
    assert "args" not in d and "input_args" not in d and d["badge"]


# ---------------------------------------------------------------------------
# real conversions (bundled FFmpeg)

try:
    from magpie.engine.tools import find_tools
    _TOOLS = find_tools(None, None)
    FFMPEG, FFPROBE = _TOOLS.ffmpeg, _TOOLS.ffprobe
except Exception:  # pragma: no cover
    FFMPEG = FFPROBE = None

needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="FFmpeg not found")
OUT = config.ROOT / "test-output" / "phase6" / "pytest"


@pytest.fixture(scope="module")
def out():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    return OUT


def sh(*args: str) -> subprocess.CompletedProcess:
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    return r


def run_plan(src: Path, target: str, options: dict | None, dst: Path):
    info = convert.probe(FFPROBE, src)
    p = plan(info, target, convert.clean_options(convert.target_group(target), options or {}))
    assert p.ok, p.error
    sh(*convert.command(p, src, dst))
    assert dst.is_file() and dst.stat().st_size > 0
    return p, convert.probe(FFPROBE, dst)


def stream_md5(path: Path, spec: str) -> str:
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", spec, "-c", "copy",
                        "-f", "md5", "-"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@needs_ffmpeg
def test_real_remux_is_bit_identical(out):
    src = out / "h264_aac.mkv"
    sh("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=2", "-f", "lavfi", "-i",
       "sine=frequency=440:duration=2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(src))
    p, info = run_plan(src, "mp4", {}, out / "remuxed.mp4")
    assert p.mode == "remux"
    assert info["video"]["codec"] == "h264" and info["audio"][0]["codec"] == "aac"
    assert stream_md5(src, "0:v") == stream_md5(out / "remuxed.mp4", "0:v")


@needs_ffmpeg
def test_real_partial_opus_to_mp4(out):
    src = out / "h264_opus.mkv"
    sh("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=2", "-f", "lavfi", "-i",
       "sine=frequency=440:duration=2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "libopus", "-shortest", str(src))
    p, info = run_plan(src, "mp4", {}, out / "partial.mp4")
    assert p.mode == "partial" and info["audio"][0]["codec"] == "aac"
    assert stream_md5(src, "0:v") == stream_md5(out / "partial.mp4", "0:v")


@needs_ffmpeg
def test_real_webp_alpha_to_png(out):
    src = out / "alpha.webp"
    sh("-f", "lavfi", "-i", "color=c=red@0.5:size=64x48,format=rgba", "-frames:v", "1", "-c:v", "libwebp",
       "-lossless", "1", str(src))
    p, info = run_plan(src, "png", {}, out / "alpha.png")
    assert info["alpha"] and info["video"]["width"] == 64
    _, jinfo = run_plan(src, "jpg", {"background": "#ffffff"}, out / "flat.jpg")
    assert not jinfo["alpha"]


@needs_ffmpeg
def test_real_mp3_keeps_tags_and_cover(out):
    art = out / "cover.jpg"
    sh("-f", "lavfi", "-i", "color=c=blue:size=200x200", "-frames:v", "1", str(art))
    src = out / "song.flac"
    sh("-f", "lavfi", "-i", "sine=frequency=330:duration=3", "-i", str(art), "-map", "0:a", "-map", "1:v",
       "-c:a", "flac", "-c:v", "mjpeg", "-disposition:v", "attached_pic",
       "-metadata", "title=Test Song", "-metadata", "artist=MAGPIE", str(src))
    p, info = run_plan(src, "mp3", {"bitrate": 192}, out / "song.mp3")
    assert info["tags"].get("title") == "Test Song" and info["tags"].get("artist") == "MAGPIE"
    assert info["cover"] is not None
    _, oinfo = run_plan(src, "opus", {}, out / "song.opus")
    assert oinfo["tags"].get("title") == "Test Song"


@needs_ffmpeg
def test_real_gif_from_5s_clip_is_small(out):
    src = out / "clip5.mp4"
    sh("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=5", "-c:v", "libx264", "-preset", "ultrafast",
       "-pix_fmt", "yuv420p", str(src))
    p, info = run_plan(src, "gif_anim", {"fps": 15, "width": 480}, out / "clip5.gif")
    size = (out / "clip5.gif").stat().st_size
    assert size < 5_000_000, size
    assert info["video"]["width"] == 480 and info["animated"]
    assert p.estimate and p.estimate / 4 < size * 4 and size < p.estimate * 4   # the estimate is in the right range


@needs_ffmpeg
def test_real_tiled_heic_converts(out):
    from heif_fixture import make_heic
    src = out / "grid.heic"
    make_heic(FFMPEG, src, grid=True)
    p, info = run_plan(src, "jpg", {}, out / "grid.jpg")
    assert (info["video"]["width"], info["video"]["height"]) == (256, 128)
    _, single = run_plan(make_heic(FFMPEG, out / "single.heic") or out / "single.heic", "png", {}, out / "single.png")
    assert single["video"]["width"] == 256


@needs_ffmpeg
def test_real_animated_gif_to_webp_stays_animated(out):
    src = out / "anim.gif"
    sh("-f", "lavfi", "-i", "testsrc2=size=96x64:rate=10:duration=1", str(src))
    _, info = run_plan(src, "webp", {}, out / "anim.webp")
    assert info["animated"] and info["frames"] and info["frames"] > 1


def test_svg_default_width_is_its_own_size():
    """Drawn at the SVG's own width (a 2400 px logo stays 2400 px), but never below 1024 px."""
    big = summarize(ff("svg_pipe", [], duration=None), "logo.svg", 900, svg=(2400, 394.65))
    p = plan(big, "png", convert.clean_options("image", {}))
    assert p.raster_width == 2400 and (p.width, p.height) == (2400, 395)
    small = summarize(ff("svg_pipe", [], duration=None), "icon.svg", 900, svg=(100, 50))
    assert plan(small, "png", convert.clean_options("image", {})).raster_width == 1024
    huge = summarize(ff("svg_pipe", [], duration=None), "huge.svg", 900, svg=(20000, 100))
    assert plan(huge, "png", {}).raster_width == convert.SVG_MAX_WIDTH
    assert plan(big, "png", {"svg_width": 600}).raster_width == 600
    assert convert.clean_options("image", {})["svg_width"] is None


def test_old_saved_svg_default_is_forgotten():
    from magpie.config import _forget_old_svg_default
    s = {"converter": {"options": {"image": {"quality": 90, "svg_width": 1024}}}}
    _forget_old_svg_default(s)
    assert s["converter"]["options"]["image"] == {"quality": 90}
    chosen = {"converter": {"options": {"image": {"svg_width": 3000}}}}
    _forget_old_svg_default(chosen)
    assert chosen["converter"]["options"]["image"]["svg_width"] == 3000
    _forget_old_svg_default({})                          # no converter settings: nothing to do
