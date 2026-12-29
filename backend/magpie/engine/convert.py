"""
The File Converter's engine: what a local file is, what can
become what, and the exact ffmpeg arguments for it.

  probe(ffprobe, path)          ffprobe a local file -> summarize()
  summarize(ffjson, name, size) the facts the converter needs (pure)
  svg_size(text)                width/height of an SVG from its root tag (pure)
  plan(info, target, options)   remux / re-encode / image / audio / GIF decision +
                                the plain-English reason + ffmpeg arguments (pure)
  command(plan, src, dst)       the full argument list for one conversion (pure)

Everything decided here is a pure function of ffprobe's report, so the whole
compatibility table is unit-tested (backend/tests/test_convert.py). The worker
(magpie/worker.py) runs the command with engine.ffmpeg.run_ffmpeg().

What ffmpeg (Gyan full 9.1) can and can't do here, measured:
  - reads/writes PNG, JPEG, WebP (also animated), AVIF (also with transparency,
    as a colour + alpha stream group), GIF, BMP, TIFF; reads HEIC/HEIF, including
    the tiled iPhone layout (the ffmpeg CLI stitches tile grids itself)
  - can NOT read SVG (no SVG decoder in this build): SVGs are drawn by the
    MAGPIE window itself (WebView2, a <canvas>) into a PNG at the size the user
    picks, and that PNG is converted here like any other image.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from . import presets
from .tools import run

# ---------------------------------------------------------------------------
# Targets

IMAGE_TARGETS = ("png", "jpg", "webp", "avif", "gif", "bmp", "tiff")
VIDEO_TARGETS = ("mp4", "mkv", "webm", "mov", "h264_pcm", "dnxhr_sq", "dnxhr_hq")
AUDIO_TARGETS = ("mp3", "wav", "flac", "m4a", "ogg", "opus")
GIF_TARGET = "gif_anim"                          # video -> animated GIF
ALL_TARGETS = (*IMAGE_TARGETS, *VIDEO_TARGETS, *AUDIO_TARGETS, GIF_TARGET)

TARGET_LABELS = {
    "png": "PNG", "jpg": "JPG", "webp": "WebP", "avif": "AVIF", "gif": "GIF", "bmp": "BMP", "tiff": "TIFF",
    "mp4": "MP4", "mkv": "MKV", "webm": "WebM", "mov": "MOV",
    "h264_pcm": "Resolve: H.264 + PCM (.mov)", "dnxhr_sq": "Resolve: DNxHR SQ (.mov)",
    "dnxhr_hq": "Resolve: DNxHR HQ (.mov)",
    "mp3": "MP3", "wav": "WAV", "flac": "FLAC", "m4a": "M4A (AAC)", "ogg": "OGG (Vorbis)", "opus": "Opus",
    GIF_TARGET: "GIF (animated)",
}

# SVGs are drawn at their own width (at least SVG_MIN_WIDTH) unless the user picks one.
SVG_MIN_WIDTH = 1024
SVG_MAX_WIDTH = 8192

# Formats that can keep transparency / animation.
ALPHA_TARGETS = {"png", "webp", "avif", "gif", "tiff"}
ANIMATED_TARGETS = {"gif", "webp"}

VIDEO_QUALITIES = ("original", "2160", "1440", "1080", "720", "480")
AUDIO_BITRATES = {          # kbit/s choices, the first is the default
    "mp3": (320, 256, 192, 128),
    "m4a": (256, 320, 192, 128),
    "ogg": (192, 256, 320, 128),
    "opus": (160, 128, 192, 256, 96, 64),
}
SAMPLE_RATES = ("keep", 44100, 48000)
GIF_FPS = (10, 15, 24)
GIF_WIDTH_LIMITS = (16, 3840)                    # and 0 = original width
GIF_SPEEDS = (0.25, 4.0)

# Readable codec names for the reasons shown in the window.
CODEC_NAMES = {
    "h264": "H.264", "hevc": "H.265/HEVC", "av1": "AV1", "vp8": "VP8", "vp9": "VP9", "mpeg4": "MPEG-4",
    "mpeg2video": "MPEG-2", "mpeg1video": "MPEG-1", "prores": "ProRes", "dnxhd": "DNxHD/DNxHR",
    "mjpeg": "Motion JPEG", "theora": "Theora", "ffv1": "FFV1", "vc1": "VC-1", "wmv3": "WMV",
    "msmpeg4v3": "DivX 3", "rawvideo": "uncompressed", "gif": "GIF", "png": "PNG", "qtrle": "QuickTime RLE",
    "aac": "AAC", "mp3": "MP3", "opus": "Opus", "vorbis": "Vorbis", "flac": "FLAC", "ac3": "AC-3",
    "eac3": "E-AC-3", "dts": "DTS", "truehd": "TrueHD", "alac": "ALAC", "wmav2": "WMA", "mp2": "MP2",
    "pcm_s16le": "PCM", "pcm_s24le": "PCM", "pcm_s32le": "PCM", "pcm_f32le": "PCM", "pcm_s16be": "PCM",
    "pcm_s24be": "PCM", "pcm_u8": "PCM", "amr_nb": "AMR",
}


def codec_name(c: str | None) -> str:
    return CODEC_NAMES.get(c or "", (c or "unknown").upper())


# Which stream codecs each container takes as-is (a remux copies them).
# Kept conservative for MP4/MOV: what Windows, phones and Resolve actually play.
_PCM = {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_s16be", "pcm_s24be", "pcm_s32be", "pcm_u8"}
CONTAINERS: dict[str, dict[str, Any]] = {
    "mp4": {"video": {"h264", "hevc", "av1", "mpeg4"},
            "audio": {"aac", "mp3", "ac3", "eac3", "alac"},
            "format": "mp4", "cover": True},
    "mov": {"video": {"h264", "hevc", "prores", "dnxhd", "mjpeg", "mpeg4", "qtrle", "png"},
            "audio": {"aac", "alac", "mp3", "ac3"} | _PCM,
            "format": "mov", "cover": True},
    # Matroska takes nearly everything; these are the exceptions.
    "mkv": {"video_deny": {"gif", "apng", "webp"},
            "audio_deny": {"pcm_s16be", "pcm_s24be", "pcm_s32be"},
            "format": "matroska", "cover": True},
    "webm": {"video": {"vp8", "vp9", "av1"}, "audio": {"opus", "vorbis"}, "format": "webm", "cover": False},
}
TEXT_SUBS = {"subrip", "ass", "ssa", "webvtt", "mov_text", "text"}
BITMAP_SUBS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}

# ffprobe format names that are still images (or image animations).
_IMAGE_FORMATS = {"image2", "gif", "webp_anim", "apng", "ico", "svg_pipe"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".jfif", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif", ".heic",
               ".heif", ".svg", ".ico", ".apng"}
_STILL_BRANDS = {"avif", "avis", "heic", "heix", "heim", "heis", "mif1", "msf1", "hevc", "hevx"}


# ---------------------------------------------------------------------------
# What a file is


def _alpha(pix_fmt: str | None) -> bool:
    p = (pix_fmt or "").lower()
    return p == "pal8" or bool(re.match(r"^(rgba|bgra|argb|abgr|ya|yuva|gbrap)", p))


def _rate(s: str | None) -> float | None:
    try:
        f = Fraction(s) if s and s not in ("0/0", "N/A") else None
    except (ValueError, ZeroDivisionError):
        return None
    return float(f) if f else None


def _float(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f >= 0 else None             # not NaN


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def svg_size(text: str) -> tuple[float, float] | None:
    """An SVG's intrinsic size from its root <svg> tag: width/height (px), else the viewBox."""
    m = re.search(r"<svg\b([^>]*)>", text, re.I | re.S)
    if not m:
        return None
    attrs = dict((k.lower(), v) for k, _, v in re.findall(r'([\w:-]+)\s*=\s*(["\'])(.*?)\2', m.group(1), re.S))

    def length(v: str | None) -> float | None:
        mm = re.fullmatch(r"\s*([\d.]+)\s*(px)?\s*", v or "")
        return float(mm.group(1)) if mm and float(mm.group(1)) > 0 else None

    w, h = length(attrs.get("width")), length(attrs.get("height"))
    vb = [float(x) for x in re.findall(r"-?[\d.]+", attrs.get("viewbox") or "")]
    if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
        if w and not h:
            h = w * vb[3] / vb[2]
        elif h and not w:
            w = h * vb[2] / vb[3]
        elif not w and not h:
            w, h = vb[2], vb[3]
    if w and h:
        return w, h
    return None


def summarize(ff: dict[str, Any], name: str, size: int | None = None,
              svg: tuple[float, float] | None = None) -> dict[str, Any]:
    """
    ffprobe's JSON (-show_format -show_streams -show_stream_groups [-count_packets])
    -> the converter's view of a file. kind: image | video | audio | unknown.
    """
    ext = Path(name).suffix.lower()
    fmt = ff.get("format") or {}
    fmt_name = str(fmt.get("format_name") or "")
    streams = ff.get("streams") or []
    groups = ff.get("stream_groups") or []
    info: dict[str, Any] = {
        "name": name, "ext": ext.lstrip("."), "size": size, "container": fmt_name,
        "kind": "unknown", "duration": _float(fmt.get("duration")),
        "video": None, "audio": [], "subtitles": [], "cover": None, "other": 0,
        "animated": False, "frames": None, "alpha": False, "tile_grid": False, "svg": False,
        "tags": {}, "bit_rate": _int(fmt.get("bit_rate")),
        "start_time": _float(fmt.get("start_time")),     # the Trimmer's keyframe lookup
    }
    tags = {str(k).lower(): v for k, v in (fmt.get("tags") or {}).items()}
    info["tags"] = {k: str(tags[k])[:300] for k in ("title", "artist", "album", "date") if tags.get(k)}

    if ext == ".svg" or fmt_name == "svg_pipe":
        info.update(kind="image", svg=True, alpha=True)
        if svg:
            info["video"] = {"index": 0, "codec": "svg", "width": round(svg[0]), "height": round(svg[1]),
                             "pix_fmt": "rgba", "fps": None}
        return info

    tile_groups = [g for g in groups if "tile" in str(g.get("type") or "").lower()]
    alpha_groups = [g for g in groups if "alpha" in str(g.get("type") or "").lower()]
    in_group: set[int] = set()
    for g in tile_groups + alpha_groups:
        for s in g.get("streams") or []:
            if isinstance(s, dict) and s.get("index") is not None:
                in_group.add(int(s["index"]))

    for s in streams:
        kind = s.get("codec_type")
        disp = s.get("disposition") or {}
        idx = int(s.get("index") or 0)
        if kind == "video" and disp.get("attached_pic"):
            if info["cover"] is None:
                info["cover"] = {"index": idx, "codec": s.get("codec_name")}
            continue
        if kind == "video":
            if info["video"] is not None:
                if idx in in_group:
                    continue                     # more tiles / the alpha plane of the same picture
                info["other"] += 1
                continue
            r_rate, avg = s.get("r_frame_rate"), s.get("avg_frame_rate")
            stags = {str(k).lower(): v for k, v in (s.get("tags") or {}).items()}
            rotation = None
            for sd in s.get("side_data_list") or []:
                if sd.get("rotation") is not None:
                    rotation = _int(sd.get("rotation"))
            frames = _int(s.get("nb_read_packets")) or _int(s.get("nb_frames"))
            info["video"] = {
                "index": idx, "codec": s.get("codec_name"), "width": _int(s.get("width")),
                "height": _int(s.get("height")), "pix_fmt": s.get("pix_fmt"),
                "fps": _rate(avg) or _rate(r_rate), "r_frame_rate": r_rate, "avg_frame_rate": avg,
                "frames": frames, "bit_rate": _int(s.get("bit_rate")), "rotation": rotation,
                "language": stags.get("language"),
                # Colour facts for the Trimmer: HDR detection + 10-bit -> 8-bit.
                "color_transfer": s.get("color_transfer"), "color_primaries": s.get("color_primaries"),
                "color_space": s.get("color_space"), "color_range": s.get("color_range"),
                "bits": _int(s.get("bits_per_raw_sample")), "profile": s.get("profile"),
            }
        elif kind == "audio":
            stags = {str(k).lower(): v for k, v in (s.get("tags") or {}).items()}
            if not info["audio"]:
                for k in ("title", "artist", "album", "date"):
                    if stags.get(k) and k not in info["tags"]:
                        info["tags"][k] = str(stags[k])[:300]
            info["audio"].append({
                "index": idx, "codec": s.get("codec_name"), "channels": _int(s.get("channels")),
                "sample_rate": _int(s.get("sample_rate")), "bit_rate": _int(s.get("bit_rate")),
                "bits": _int(s.get("bits_per_raw_sample")) or _int(s.get("bits_per_sample")),
                "language": stags.get("language"), "title": stags.get("title"),
            })
        elif kind == "subtitle":
            info["subtitles"].append({"index": idx, "codec": s.get("codec_name")})
        else:
            info["other"] += 1

    v = info["video"]
    if tile_groups:
        info["tile_grid"] = True
        comp = tile_groups[0]
        w = _int(comp.get("width")) or _int((comp.get("components") or [{}])[0].get("width") if comp.get("components") else None)
        h = _int(comp.get("height"))
        # ffprobe's compact keys: component_entry/tile_grid:width
        for key, val in comp.items():
            if key.endswith("tile_grid:width") or key == "width":
                w = _int(val) or w
            if key.endswith("tile_grid:height") or key == "height":
                h = _int(val) or h
        for c in comp.get("components") or []:
            w = _int(c.get("width")) or w
            h = _int(c.get("height")) or h
        if v and w and h:
            v["width"], v["height"] = w, h
    if v:
        info["alpha"] = _alpha(v.get("pix_fmt")) or bool(alpha_groups)
        # ffmpeg joins tiles / colour+alpha itself when a filtergraph reads the stream group.
        grp = next((g for g in tile_groups + alpha_groups
                    if any(isinstance(x, dict) and _int(x.get("index")) == v["index"] for x in g.get("streams") or [])),
                   None)
        v["input"] = f"0:g:{_int(grp.get('index')) or 0}" if grp is not None else f"0:{v['index']}"

    brand = str(tags.get("major_brand") or "").strip().lower()
    still_container = "mov" in fmt_name and (ext in (".avif", ".heic", ".heif") or brand in _STILL_BRANDS)
    is_image_fmt = fmt_name in _IMAGE_FORMATS or fmt_name.endswith("_pipe") or still_container
    if v and is_image_fmt and not info["audio"]:
        info["kind"] = "image"
        frames = v.get("frames") or 1
        info["frames"] = frames
        info["animated"] = frames > 1 and fmt_name in ("gif", "webp_anim", "apng")
        if not info["animated"]:
            info["duration"] = None
    elif v:
        info["kind"] = "video"
    elif info["audio"]:
        info["kind"] = "audio"
    elif ext in _IMAGE_EXTS and v:
        info["kind"] = "image"
    return info


def probe(ffprobe: str, path: str | Path) -> dict[str, Any]:
    """ffprobe a local file -> summarize(). Packets are counted for image formats (animation)."""
    p = Path(path)
    size = p.stat().st_size
    svg = None
    if p.suffix.lower() == ".svg":
        try:
            svg = svg_size(p.read_text(encoding="utf-8", errors="replace")[:20000])
        except OSError:
            svg = None
        return summarize({"format": {"format_name": "svg_pipe"}}, p.name, size, svg)
    base = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
            "-show_stream_groups"]
    r = run([*base, str(p)], 60)
    try:
        ff = json.loads(r.stdout or "{}")
    except ValueError:
        ff = {}
    fmt = str((ff.get("format") or {}).get("format_name") or "")
    if fmt in ("gif", "webp_anim", "apng"):
        r2 = run([*base, "-count_packets", str(p)], 60)
        try:
            ff = json.loads(r2.stdout or "{}") or ff
        except ValueError:
            pass
    return summarize(ff, p.name, size)


# ---------------------------------------------------------------------------
# Plans


@dataclass
class Plan:
    ok: bool = True
    error: str = ""
    group: str = ""                 # image | video | audio | gif
    mode: str = ""                  # image | remux | partial | encode | copy | gif
    badge: str = ""                 # short label for the file list
    reason: str = ""                # the plain-English why
    target: str = ""
    ext: str = ""
    input_args: list[str] = field(default_factory=list)
    args: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    estimate: int | None = None     # rough output size in bytes
    duration: float | None = None   # seconds of output (for progress)
    lane: str = "media"             # image jobs run more at once (jobs.py)
    width: int | None = None
    height: int | None = None
    raster_width: int | None = None  # SVG: draw the SVG at this width first (the window does it)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("input_args")
        d.pop("args")
        return d


def _fail(msg: str, group: str = "", target: str = "") -> Plan:
    return Plan(ok=False, error=msg, group=group, target=target, badge="Can't convert")


def groups_for(info: dict[str, Any]) -> list[str]:
    """Which target groups a file can go to."""
    k = info.get("kind")
    if k == "image":
        return ["image"]
    if k == "video":
        return ["video", "gif", "audio"] if info.get("audio") else ["video", "gif"]
    if k == "audio":
        return ["audio"]
    return []


def target_group(target: str) -> str:
    if target in IMAGE_TARGETS:
        return "image"
    if target in VIDEO_TARGETS:
        return "video"
    if target in AUDIO_TARGETS:
        return "audio"
    if target == GIF_TARGET:
        return "gif"
    return ""


def plan(info: dict[str, Any], target: str, options: dict[str, Any] | None = None) -> Plan:
    """Decide how to turn this file into `target`. Never raises for bad combinations: ok=False + why."""
    options = options or {}
    group = target_group(target)
    if not group:
        return _fail(f"Unknown target {target!r}.")
    if info.get("kind") == "unknown":
        return _fail("MAGPIE can't read this file (ffprobe found no picture or sound in it).", group, target)
    if group not in groups_for(info):
        what = {"image": "an image", "video": "a video", "audio": "audio-only"}.get(info.get("kind", ""), "this file")
        return _fail(f"This is {what}; it can't become {TARGET_LABELS.get(target, target)}.", group, target)
    if group == "image":
        return _image_plan(info, target, options)
    if group == "video":
        return _video_plan(info, target, options)
    if group == "audio":
        return _audio_plan(info, target, options)
    return _gif_plan(info, options)


def plan_from_raster(svg_plan: Plan, raster_info: dict[str, Any], target: str,
                     options: dict[str, Any] | None = None) -> Plan:
    """
    The plan for an SVG once the window has drawn it (the fix for "Converter SVG → PNG
    is blurry"). The drawing already IS the picture at the size the user asked for, so:
      PNG (keeping transparency)  the drawn PNG is saved as it is: mode "copy", no ffmpeg
                                  (exactly what the Image Ripper does);
      anything else               ffmpeg converts the drawing with no resize (the resize
                                  option is for pictures; an SVG's size is its drawing
                                  width) and JPG keeps full 4:4:4 colour.
    """
    o = dict(options or {})
    if target == "png" and o.get("keep_alpha", True) is not False:
        p = Plan(group="image", mode="copy", target="png", ext="png", lane="image",
                 badge=svg_plan.badge, reason=svg_plan.reason, notes=list(svg_plan.notes),
                 width=svg_plan.width, height=svg_plan.height, raster_width=svg_plan.raster_width,
                 estimate=svg_plan.estimate)
        return p
    o["resize"] = {"mode": "none"}
    o["full_chroma"] = True
    p = plan(raster_info, target, o)
    if p.ok:
        p.notes = list(svg_plan.notes) + p.notes
        p.badge = svg_plan.badge
        p.raster_width = svg_plan.raster_width
    return p


def command(p: Plan, src: str | Path, dst: str | Path) -> list[str]:
    """Full ffmpeg argument list (after the program and its global flags) for one conversion."""
    if not p.ok:
        raise ValueError(p.error)
    return [*p.input_args, "-i", str(src), *p.args, str(dst)]


# --- images ------------------------------------------------------------------


def _hex(color: Any) -> str:
    c = str(color or "#ffffff").strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", c):
        c = "ffffff"
    return c.lower()


def image_size(w: int, h: int, resize: dict[str, Any] | None) -> tuple[int, int]:
    """
    Output size for the resize option (keeps the aspect ratio):
      none                     unchanged
      fit  width/height        fit inside the box, never enlarged
      percent  1..400          scaled (can enlarge)
    """
    r = resize or {}
    mode = r.get("mode") or "none"
    if mode == "fit":
        mw, mh = _int(r.get("width")) or 0, _int(r.get("height")) or 0
        scale = 1.0
        if mw > 0:
            scale = min(scale, mw / w)
        if mh > 0:
            scale = min(scale, mh / h)
        if scale >= 1.0:
            return w, h
        return max(1, round(w * scale)), max(1, round(h * scale))
    if mode == "percent":
        pct = max(1, min(400, _int(r.get("percent")) or 100))
        return max(1, round(w * pct / 100)), max(1, round(h * pct / 100))
    return w, h


_MAX_SIDE = 16384


def _image_estimate(target: str, w: int, h: int, alpha: bool, frames: int, quality: int) -> int:
    px = w * h
    per_px = {
        "png": 2.0 if alpha else 1.5, "bmp": 3.0, "tiff": 2.5 if alpha else 2.0,
        "jpg": 0.08 + 0.35 * (quality / 100) ** 2, "webp": 0.05 + 0.25 * (quality / 100) ** 2,
        "avif": 0.03 + 0.15 * (quality / 100) ** 2, "gif": 0.5,
    }[target]
    return int(px * per_px * max(1, frames)) + 2000


def _image_plan(info: dict[str, Any], target: str, o: dict[str, Any]) -> Plan:
    v = info.get("video") or {}
    p = Plan(group="image", mode="image", target=target, ext=target, lane="image")
    sw, sh = v.get("width"), v.get("height")
    if info.get("svg"):
        if not (sw and sh):
            sw, sh = 300, 150                    # the web's default size for an SVG without one
        # Default: the SVG's own width, but at least SVG_MIN_WIDTH (small icons come out big enough).
        want = _int(o.get("svg_width")) or max(SVG_MIN_WIDTH, round(sw))
        want = max(16, min(SVG_MAX_WIDTH, want))
        sh = max(1, round(sh * want / sw))
        sw = want
        p.raster_width = sw
        p.notes.append(f"The SVG is drawn at {sw}×{sh} px by the MAGPIE window, then saved as {TARGET_LABELS[target]}.")
    if not (sw and sh):
        return _fail("MAGPIE couldn't read this image's size.", "image", target)
    # An SVG's size is its drawing width (svg_width); the resize option is for pictures.
    w, h = (sw, sh) if info.get("svg") else image_size(sw, sh, o.get("resize"))
    if w > _MAX_SIDE or h > _MAX_SIDE:
        return _fail(f"{w}×{h} is too big (the limit is {_MAX_SIDE} px per side).", "image", target)
    p.width, p.height = w, h
    quality = max(1, min(100, _int(o.get("quality")) or 85))
    keep_alpha = o.get("keep_alpha", True) is not False
    bg = _hex(o.get("background"))
    src_alpha = bool(info.get("alpha"))
    animated = bool(info.get("animated"))
    frames = int(info.get("frames") or 1)

    out_anim = animated and target in ANIMATED_TARGETS
    if animated and not out_anim:
        p.notes.append(f"Animated ({frames} frames): only the first frame is kept, because "
                       f"{TARGET_LABELS[target]} can't animate here. GIF and WebP keep the animation.")
    flatten = src_alpha and (target not in ALPHA_TARGETS or not keep_alpha)
    if flatten and v.get("pix_fmt") != "pal8":
        if target not in ALPHA_TARGETS:
            p.warnings.append(f"{TARGET_LABELS[target]} has no transparency: transparent parts become #{bg}.")
        else:
            p.notes.append(f"Transparency removed: the background is #{bg}.")
    elif flatten:                              # a palette image: maybe transparent, maybe not
        p.notes.append(f"Any transparent parts become #{bg} ({TARGET_LABELS[target]} has no transparency)."
                       if target not in ALPHA_TARGETS else f"Any transparent parts become #{bg}.")
    keep = src_alpha and not flatten
    if info.get("svg"):
        p.badge = f"Drawn at {sw} px, then saved"
    elif out_anim:
        p.badge = f"Animated ({frames} frames kept)"
    elif animated:
        p.badge = "First frame only"
    elif flatten and target not in ALPHA_TARGETS:
        p.badge = "Transparency filled in"
    else:
        p.badge = "Convert picture" + (" (resized)" if (w, h) != (sw, sh) else "")
    p.reason = f"{sw}×{sh} → {w}×{h} {TARGET_LABELS[target]}." if (w, h) != (sw, sh) else \
        f"{w}×{h}, saved as {TARGET_LABELS[target]}."

    chain: list[str] = []
    if (w, h) != (sw, sh):
        chain.append(f"scale={w}:{h}:flags=lanczos")
        p.notes.append(f"Resized to {w}×{h} (from {sw}×{sh}).")
    if flatten:
        chain.append(f"format=rgba,split[fg0][fg1];[fg0]drawbox=x=0:y=0:w=iw:h=ih:color=0x{bg}:t=fill:replace=1[bg];"
                     f"[bg][fg1]overlay=format=auto")

    args: list[str] = ["-map_metadata", "-1"]
    filters = list(chain)
    single = [] if out_anim else ["-frames:v", "1"]
    if target == "png":
        filters.append("format=rgba" if keep else "format=rgb24")
        args += ["-c:v", "png", *single, "-f", "image2", "-update", "1"]
    elif target == "jpg":
        # 4:4:4 at high quality, and always for an SVG drawing (sharp logo edges smear at 4:2:0).
        full = quality >= 90 or o.get("full_chroma") is True
        filters.append("format=yuvj444p" if full else "format=yuvj420p")
        q = round(2 + (100 - quality) * 29 / 100)
        args += ["-c:v", "mjpeg", "-q:v", str(q), *single, "-f", "image2", "-update", "1"]
    elif target == "bmp":
        filters.append("format=bgr24")
        args += ["-c:v", "bmp", *single, "-f", "image2", "-update", "1"]
    elif target == "tiff":
        filters.append("format=rgba" if keep else "format=rgb24")
        args += ["-c:v", "tiff", "-compression_algo", "lzw", *single, "-f", "image2", "-update", "1"]
    elif target == "webp":
        filters.append("format=bgra" if keep else "format=yuv420p")
        enc = "libwebp_anim" if out_anim else "libwebp"
        args += ["-c:v", enc, "-quality", str(quality)]
        if quality >= 100:
            args += ["-lossless", "1"]
        args += [*single, "-loop", "0", "-f", "webp"] if out_anim else [*single, "-f", "webp"]
    elif target == "gif":
        pal = "palettegen=reserve_transparent=1" + (":stats_mode=diff" if out_anim else "")
        use = "paletteuse=dither=sierra2_4a:alpha_threshold=128" + (":diff_mode=rectangle" if out_anim else "")
        filters.append(f"split[p0][p1];[p0]{pal}[pal];[p1][pal]{use}")
        args += [*single, "-loop", "0", "-f", "gif"] if out_anim else [*single, "-f", "gif"]
    elif target == "avif":
        crf = round((100 - quality) * 63 / 100)
        enc = ["-c:v", "libaom-av1", "-still-picture", "1", "-crf", str(crf), "-b:v", "0",
               "-cpu-used", "6", "-row-mt", "1"]
        if keep:
            # Colour + alpha as two AV1 streams (the AVIF alpha stream group).
            pre = ",".join(chain)
            src = v.get("input") or f"0:{v.get('index') or 0}"
            graph = (f"[{src}]{pre + ',' if pre else ''}format=yuva420p,split[c][a];"
                     f"[c]format=yuv420p[col];[a]alphaextract[alp]")
            p.args = ["-filter_complex", graph, "-map", "[col]", "-map", "[alp]", "-map_metadata", "-1",
                      *enc, "-frames:v", "1", "-f", "avif"]
            p.estimate = _image_estimate(target, w, h, True, 1, quality)
            return p
        filters.append("format=yuv420p")
        args += [*enc, "-frames:v", "1", "-f", "avif"]
    src = v.get("input") or f"0:{v.get('index') or 0}"
    p.args = ["-filter_complex", f"[{src}]{','.join(filters) or 'null'}[out]", "-map", "[out]", *args]
    p.estimate = _image_estimate(target, w, h, keep, frames if out_anim else 1, quality)
    if info.get("tile_grid"):
        p.notes.append("iPhone-style HEIC (tiled): the tiles are joined into one picture.")
    return p


# --- video -------------------------------------------------------------------


def _fits(container: str, kind: str, codec: str | None) -> bool:
    spec = CONTAINERS[container]
    if f"{kind}_deny" in spec:
        return codec not in spec[f"{kind}_deny"]
    return codec in spec[kind]


def _downscale(v: dict[str, Any], quality: str) -> str | None:
    """A scale filter that brings the SHORT side down to `quality` (never up), or None."""
    if quality in ("original", "best", "", None):
        return None
    q = int(quality)
    w, h = v.get("width") or 0, v.get("height") or 0
    if not w or not h or min(w, h) <= q:
        return None
    return f"scale=-2:{q}:flags=lanczos" if h <= w else f"scale={q}:-2:flags=lanczos"


def _subtitle_args(subs: list[dict[str, Any]], container: str, notes: list[str]) -> tuple[list[str], list[str]]:
    """(maps, codec args) for the subtitle streams that can go into the container."""
    maps, codecs = [], []
    dropped = []
    n = 0
    for s in subs:
        c = s.get("codec")
        if container in ("mp4", "mov"):
            out = "mov_text" if c in TEXT_SUBS else None
        elif container == "mkv":
            out = ("copy" if c != "mov_text" else "srt") if (c in TEXT_SUBS or c in BITMAP_SUBS) else None
        else:                                    # webm: WebVTT only
            out = ("copy" if c == "webvtt" else "webvtt") if c in TEXT_SUBS else None
        if out is None:
            dropped.append(codec_name(c) if c not in BITMAP_SUBS else "picture-based")
            continue
        if out == "mov_text" and c == "mov_text":
            out = "copy"
        maps += ["-map", f"0:{s['index']}"]
        codecs += [f"-c:s:{n}", out]
        n += 1
    if dropped:
        notes.append(f"Subtitles dropped ({', '.join(sorted(set(dropped)))}): .{container} can't hold them.")
    elif n:
        notes.append(f"{n} subtitle track{'s' if n > 1 else ''} kept.")
    return maps, codecs


def _video_plan(info: dict[str, Any], target: str, o: dict[str, Any]) -> Plan:
    v = info["video"]
    audio = info.get("audio") or []
    quality = str(o.get("quality") or "original")
    if quality not in VIDEO_QUALITIES:
        quality = "original"
    force = bool(o.get("force_encode"))
    nvenc = bool(o.get("nvenc"))
    resolve = target in ("h264_pcm", "dnxhr_sq", "dnxhr_hq")
    container = "mov" if resolve else target
    ext = "mov" if resolve else target
    p = Plan(group="video", target=target, ext=ext, duration=info.get("duration"), lane="media")
    vc = v.get("codec")
    bad_audio = [a for a in audio if not _fits(container, "audio", a.get("codec"))]
    v_fits = _fits(container, "video", vc)
    scale = _downscale(v, quality)

    if resolve:
        mode, why = "encode", "Edit-in-Resolve formats are always re-encoded"
    elif force:
        mode, why = "encode", "you asked to re-encode"
    elif scale:
        mode, why = "encode", f"you picked {quality}p"
    elif not v_fits:
        mode, why = "encode", f"{codec_name(vc)} video can't go in .{ext}"
    elif bad_audio:
        mode = "partial"
        why = f"{codec_name(bad_audio[0].get('codec'))} audio can't go in .{ext}"
    else:
        mode, why = "remux", ""
    p.mode = mode
    if mode == "remux":
        p.badge = "Remux (instant, no quality loss)"
        p.reason = f"{codec_name(vc)}" + (f" + {codec_name(audio[0].get('codec'))}" if audio else "") + \
                   f" fits in .{ext}: the streams are copied as they are."
    elif mode == "partial":
        p.badge = f"Remux video, re-encode audio ({why})"
        p.reason = f"The video is copied as it is (instant); only the audio is converted, because {why}."
    else:
        p.badge = f"Re-encode (needed because {why})" if why not in ("you asked to re-encode",) else "Re-encode"
        p.reason = f"Re-encoded because {why}."

    maps = ["-map", f"0:{v['index']}"]
    for a in audio:
        maps += ["-map", f"0:{a['index']}"]
    if len(audio) > 1:
        p.notes.append(f"All {len(audio)} audio tracks are kept.")
    sub_maps, sub_codecs = _subtitle_args(info.get("subtitles") or [], container, p.notes)
    meta = ["-map_metadata", "0", "-map_chapters", "0"]
    fmt = CONTAINERS[container]["format"]
    cover_ok = CONTAINERS[container]["cover"] and info.get("cover") and not resolve
    cover_maps: list[str] = []
    cover_codecs: list[str] = []
    if info.get("cover"):
        if cover_ok:
            cover_maps = ["-map", f"0:{info['cover']['index']}"]
            cc = "copy" if info["cover"].get("codec") in ("mjpeg", "png") else "mjpeg"
            cover_codecs = ["-c:v:1", cc, "-disposition:v:1", "attached_pic"]
        else:
            p.notes.append("Cover art dropped (this format doesn't take it)." if not resolve else
                           "Cover art dropped (Resolve formats carry no cover).")
    if info.get("other"):
        p.notes.append("Extra data/attachment streams are left out.")
    mov_flags = ["-movflags", "+faststart"] if container in ("mp4", "mov") else []
    hvc1 = ["-tag:v:0", "hvc1"] if vc == "hevc" and container in ("mp4", "mov") else []

    if mode in ("remux", "partial"):
        audio_args = ["-c:a", "copy"]
        if mode == "partial":
            audio_args = {
                "mp4": ["-c:a", "aac", "-b:a", "192k"],
                "mov": ["-c:a", "pcm_s24le"],
                "webm": ["-c:a", "libopus", "-b:a", "160k", "-ar", "48000"],
                "mkv": ["-c:a", "aac", "-b:a", "192k"],
            }[container]
            if container == "mov":
                p.notes.append("The audio becomes PCM 24-bit (Resolve-friendly).")
        p.args = [*maps, *cover_maps, *sub_maps, "-c:v:0", "copy", *hvc1, *cover_codecs, *audio_args,
                  *sub_codecs, *meta, *mov_flags, "-f", fmt]
        p.estimate = info.get("size")
        if (info.get("ext") or "") == ext and mode == "remux" and not sub_codecs:
            p.warnings.append(f"It's already a .{ext} with these codecs: the copy will be the same.")
        return p

    # Re-encode.
    rate = presets.cfr_rate(v.get("r_frame_rate"), v.get("avg_frame_rate"), v.get("fps"))
    w, h, fps = v.get("width"), v.get("height"), v.get("fps")
    if scale and w and h:
        q = int(quality)
        if h <= w:
            w, h = round(w * q / h / 2) * 2, q
        else:
            w, h = q, round(h * q / w / 2) * 2
    src_kbps = (v.get("bit_rate") or info.get("bit_rate") or 0) / 1000 or None
    p.width, p.height = w, h
    if container == "webm":
        vf = ",".join(x for x in (scale, presets.video_filter(presets.PRESETS["h264"], rate)) if x)
        p.args = [*maps, *sub_maps, "-filter:v:0", vf, "-fps_mode:v:0", "cfr",
                  "-c:v:0", "libvpx-vp9", "-crf", "32", "-b:v:0", "0", "-row-mt", "1", "-deadline", "good",
                  "-cpu-used", "4"]
        if audio:
            p.args += ["-c:a", "libopus", "-b:a", "160k", "-ar", "48000"]
        p.args += [*sub_codecs, *meta, "-f", "webm"]
        p.notes.append("VP9 + Opus (WebM's codecs). VP9 encoding is slow; MP4 is much faster.")
        p.estimate = presets.estimate_bytes(presets.PRESETS["h264"], info.get("duration") or 0, w, h, fps, src_kbps)
        return p
    preset = presets.PRESETS[{"mp4": "h264", "mkv": "h264", "mov": "h264_pcm"}.get(target, target)]
    args = presets.encode_args(preset, nvenc, has_video=True, has_audio=bool(audio), rate=rate,
                               width=w, height=h, fps=fps, source_kbps=src_kbps)
    if scale:
        i = args.index("-filter:v:0")
        args[i + 1] = scale + "," + args[i + 1]
    # Container: the preset's own, except MKV.
    if target == "mkv":
        args = _strip_container(args) + ["-f", "matroska"]
    cover = cover_maps + cover_codecs if preset.cover_art else []
    if cover_maps and not preset.cover_art:
        p.notes.append("Cover art dropped (this format carries no cover).")
    p.args = [*maps, *cover, *sub_maps, *args, *sub_codecs, *meta]
    if target == "mp4" and "-movflags" not in p.args:
        p.args += ["-movflags", "+faststart"]
    p.notes.append(f"{preset.label}{' on the GPU (NVENC)' if nvenc and preset.h264 else ''}, constant frame rate.")
    if preset.dnxhr:
        p.notes.append("DNxHR files are big and won't preview in Windows; they edit smoothly in Resolve.")
    p.estimate = presets.estimate_bytes(preset, info.get("duration") or 0, w, h, fps, src_kbps,
                                        (audio[0].get("channels") or 2) if audio else 2)
    if p.estimate and p.estimate > presets.LARGE_FILE_BYTES:
        p.warnings.append(f"Big file: about {p.estimate / 1e9:.1f} GB.")
    return p


def _strip_container(args: list[str]) -> list[str]:
    out, skip = [], 0
    for a in args:
        if skip:
            skip -= 1
            continue
        if a in ("-f", "-movflags"):
            skip = 1
            continue
        out.append(a)
    return out


# --- audio -------------------------------------------------------------------

_AUDIO_CODEC = {"mp3": "libmp3lame", "m4a": "aac", "ogg": "libvorbis", "opus": "libopus", "flac": "flac"}
_AUDIO_FORMAT = {"mp3": "mp3", "wav": "wav", "flac": "flac", "m4a": "ipod", "ogg": "ogg", "opus": "opus"}
_COPYABLE = {"m4a": {"aac"}, "flac": {"flac"}, "opus": {"opus"}, "ogg": {"vorbis"},
             "wav": {"pcm_s16le", "pcm_s24le"}}
_COVER_TARGETS = {"mp3", "m4a", "flac"}


def _audio_plan(info: dict[str, Any], target: str, o: dict[str, Any]) -> Plan:
    audio = info.get("audio") or []
    if not audio:
        return _fail("This file has no sound to convert.", "audio", target)
    a = audio[0]
    from_video = info.get("kind") == "video"
    p = Plan(group="audio", target=target, ext=target, duration=info.get("duration"), lane="media")
    sr_opt = o.get("sample_rate", "keep")
    sr = None if sr_opt in ("keep", None, "") else _int(sr_opt)
    if sr not in (None, 44100, 48000):
        sr = None
    force = bool(o.get("force_encode"))
    src_rate = a.get("sample_rate")
    changes_rate = sr is not None and sr != src_rate
    copy = (a.get("codec") in _COPYABLE.get(target, set())) and not changes_rate and not force

    if from_video:
        p.notes.append("Sound only: the picture is left out.")
    if len(audio) > 1:
        p.notes.append(f"This file has {len(audio)} audio tracks: the first one is used.")

    maps = ["-map", f"0:{a['index']}"]
    args: list[str] = []
    dur = info.get("duration") or 0
    if copy:
        p.mode, p.badge = "copy", "Copy (instant, no quality loss)"
        p.reason = f"The {codec_name(a.get('codec'))} sound is copied into .{target} as it is."
        args = ["-c:a", "copy"]
        br = a.get("bit_rate") or (info.get("bit_rate") if not from_video else None)
        p.estimate = int((br or 192_000) * dur / 8) + 50_000
    else:
        p.mode = "encode"
        if target == "mp3" and a.get("codec") == "mp3":
            why = "MP3s are always cleanly re-encoded (odd MP3s can fail to import into Resolve)"
        elif force:
            why = "you asked to re-encode"
        elif changes_rate:
            why = f"you picked {sr / 1000:g} kHz"
        else:
            why = f"{codec_name(a.get('codec'))} sound can't go in .{target} as it is"
        p.badge = f"Re-encode (needed because {why})" if not force else "Re-encode"
        p.reason = f"Re-encoded because {why}."
        bits = a.get("bits") or 16
        if target == "wav":
            codec = "pcm_s24le" if bits > 16 else "pcm_s16le"
            args = ["-c:a", codec]
            p.notes.append(f"PCM {24 if bits > 16 else 16}-bit.")
            rate = sr or src_rate or 48000
            p.estimate = int(rate * (a.get("channels") or 2) * (3 if bits > 16 else 2) * dur) + 1000
        elif target == "flac":
            args = ["-c:a", "flac", "-compression_level", "5"]
            args += ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"] if bits > 16 else ["-sample_fmt", "s16"]
            rate = sr or src_rate or 48000
            p.estimate = int(rate * (a.get("channels") or 2) * (3 if bits > 16 else 2) * dur * 0.6) + 1000
        else:
            choices = AUDIO_BITRATES[target]
            kbps = _int(o.get("bitrate")) or choices[0]
            if kbps not in choices:
                kbps = choices[0]
            args = ["-c:a", _AUDIO_CODEC[target], "-b:a", f"{kbps}k"]
            p.notes.append(f"{TARGET_LABELS[target]} {kbps} kbps.")
            p.estimate = int(kbps * 1000 * dur / 8) + 50_000
        if target == "opus":
            if sr == 44100:
                p.notes.append("Opus always runs at 48 kHz, so 44.1 kHz isn't possible.")
            sr = 48000
        if sr:
            args += ["-af", f"aresample={sr}:resampler=soxr", "-ar", str(sr)]
    if target == "mp3":
        args += ["-id3v2_version", "3"]
    if target == "m4a":
        args += ["-movflags", "+faststart"]

    cover = info.get("cover")
    cover_args: list[str] = []
    if cover and not from_video:
        if target in _COVER_TARGETS:
            cc = "copy" if cover.get("codec") in ("mjpeg", "png") else "mjpeg"
            cover_args = ["-map", f"0:{cover['index']}", "-c:v", cc, "-disposition:v:0", "attached_pic"]
            p.notes.append("Cover art kept.")
        else:
            p.notes.append(f"Cover art dropped (.{target} can't hold it here).")
    meta = ["-map_metadata", "0"]
    if target in ("ogg", "opus"):
        meta += ["-map_metadata:s:a:0", "0:g"]       # Ogg keeps its tags on the audio stream
    p.args = [*maps, *cover_args, *args, *meta, "-f", _AUDIO_FORMAT[target]]
    if info.get("tags"):
        p.notes.append("Tags kept (" + ", ".join(sorted(info["tags"])) + ").")
    return p


# --- video -> GIF ------------------------------------------------------------

GIF_BIG_BYTES = 15 * 1024 * 1024


def gif_estimate(width: int, height: int, fps: int, seconds: float) -> int:
    """Rough GIF size: ~0.15 bytes per pixel per frame (measured ~0.11 on busy test footage; errs large)."""
    return int(width * height * fps * max(0.0, seconds) * 0.15) + 2000


def _gif_plan(info: dict[str, Any], o: dict[str, Any]) -> Plan:
    v = info["video"]
    fps = _int(o.get("fps")) or 15
    if fps not in GIF_FPS:
        fps = 15
    width = _int(o.get("width"))
    if width is None:
        width = 480
    sw, sh = v.get("width") or 0, v.get("height") or 0
    if not sw or not sh:
        return _fail("MAGPIE couldn't read this video's size.", "gif", GIF_TARGET)
    cut = ""
    crop = o.get("crop")
    if crop:
        # Fractions of the picture (the window doesn't care about the video's real size).
        cx, cy = int(sw * crop["x"]), int(sh * crop["y"])
        cw, ch = max(2, min(sw - cx, round(sw * crop["w"]))), max(2, min(sh - cy, round(sh * crop["h"])))
        cut = f"crop={cw}:{ch}:{cx}:{cy},"
        sw, sh = cw, ch
    speed = _float(o.get("speed")) or 1.0
    out_w = sw if width == 0 or width >= sw else width
    out_h = max(2, round(sh * out_w / sw / 2) * 2)
    start = _float(o.get("start"))
    end = _float(o.get("end"))
    total = info.get("duration")
    if start is not None and total and start >= total:
        return _fail("The in-point is after the end of the video.", "gif", GIF_TARGET)
    if start is not None and end is not None and end <= start:
        return _fail("The out-point must be after the in-point.", "gif", GIF_TARGET)
    length = (end if end is not None else (total or 0)) - (start or 0)
    source_length = length
    length /= speed
    p = Plan(group="gif", mode="gif", target=GIF_TARGET, ext="gif", lane="media",
             badge="GIF (two-pass palette)", width=out_w, height=out_h)
    p.reason = (f"{out_w}×{out_h}, {fps} fps, {f'{speed:g}× speed, ' if speed != 1 else ''}"
                f"{'loops' if o.get('loop', True) is not False else 'plays once'}.")
    p.input_args = (["-ss", f"{start:.3f}"] if start else []) + (["-t", f"{source_length:.3f}"] if end is not None else [])
    p.duration = length if length > 0 else total
    pace = f"setpts=PTS/{speed:g}," if speed != 1 else ""
    vf = (f"{cut}{pace}fps={fps},scale={out_w}:{out_h}:flags=lanczos,split[s0][s1];"
          f"[s0]palettegen=max_colors=256:stats_mode=diff[pal];"
          f"[s1][pal]paletteuse=dither=sierra2_4a:diff_mode=rectangle")
    loop = "0" if o.get("loop", True) is not False else "-1"
    p.args = ["-map", f"0:{v['index']}", "-vf", vf, "-an", "-map_metadata", "-1", "-loop", loop, "-f", "gif"]
    p.estimate = gif_estimate(out_w, out_h, fps, p.duration or 0)
    if p.estimate > GIF_BIG_BYTES or (p.duration or 0) > 20:
        p.warnings.append(f"This GIF will be big (about {p.estimate / 1e6:.0f} MB). A shorter part, a smaller width "
                          "or fewer fps keeps it small; an MP4 is far smaller for the same clip.")
    if width == 0 and sw > 640:
        p.warnings.append(f"Original width ({sw} px) makes a heavy GIF; 480 px is usual.")
    return p


# ---------------------------------------------------------------------------
# Options from the window (validated here so the rules sit next to plan())


def _clean_time(v: Any) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 48 * 3600:
        raise ValueError("Bad time.")
    return float(v)


def _clean_crop(v: Any) -> dict[str, float] | None:
    """{x, y, w, h} as fractions of the picture; None = the whole picture."""
    if v is None:
        return None
    if not isinstance(v, dict) or any(isinstance(v.get(k), bool) or not isinstance(v.get(k), (int, float)) for k in "xywh"):
        raise ValueError("Bad crop.")
    c = {k: float(v[k]) for k in "xywh"}
    if not (0 <= c["x"] < 1 and 0 <= c["y"] < 1 and c["w"] >= 0.02 and c["h"] >= 0.02
            and c["x"] + c["w"] <= 1.001 and c["y"] + c["h"] <= 1.001):
        raise ValueError("Bad crop.")
    return None if c["w"] > 0.999 and c["h"] > 0.999 else c


def clean_options(group: str, raw: Any) -> dict[str, Any]:
    """The options a target group understands, checked. Unknown keys are dropped. Raises ValueError."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Bad options.")

    def boolean(key: str, default: bool) -> bool:
        v = raw.get(key, default)
        if not isinstance(v, bool):
            raise ValueError(f"{key} must be true or false.")
        return v

    def integer(key: str, lo: int, hi: int, default: int | None) -> int | None:
        v = raw.get(key, default)
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not lo <= v <= hi:
            raise ValueError(f"{key} must be a whole number from {lo} to {hi}.")
        return int(v)

    out: dict[str, Any] = {}
    if group == "image":
        out["quality"] = integer("quality", 1, 100, 85)
        out["keep_alpha"] = boolean("keep_alpha", True)
        bg = raw.get("background", "#ffffff")
        if not isinstance(bg, str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}", bg.strip()):
            raise ValueError("The background must be a colour like #ffffff.")
        out["background"] = "#" + bg.strip().lstrip("#").lower()
        out["svg_width"] = integer("svg_width", 16, SVG_MAX_WIDTH, None)   # None = the SVG's own width
        r = raw.get("resize") or {}
        if not isinstance(r, dict):
            raise ValueError("Bad resize.")
        mode = r.get("mode") or "none"
        if mode not in ("none", "fit", "percent"):
            raise ValueError("Bad resize mode.")
        sub = {"mode": mode}
        if mode == "fit":
            for k in ("width", "height"):
                v = r.get(k)
                if v not in (None, ""):
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= v <= _MAX_SIDE:
                        raise ValueError(f"The {k} must be from 1 to {_MAX_SIDE}.")
                    sub[k] = int(v)
            if "width" not in sub and "height" not in sub:
                sub = {"mode": "none"}
        elif mode == "percent":
            v = r.get("percent", 100)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= v <= 400:
                raise ValueError("The percentage must be from 1 to 400.")
            sub["percent"] = int(v)
        out["resize"] = sub
    elif group == "video":
        q = raw.get("quality", "original")
        if q not in VIDEO_QUALITIES:
            raise ValueError("Bad quality.")
        out["quality"] = q
        out["force_encode"] = boolean("force_encode", False)
    elif group == "audio":
        allowed = {b for bs in AUDIO_BITRATES.values() for b in bs}
        b = raw.get("bitrate")
        if b is not None and (isinstance(b, bool) or b not in allowed):
            raise ValueError("Bad bitrate.")
        out["bitrate"] = b
        sr = raw.get("sample_rate", "keep")
        if sr not in SAMPLE_RATES:
            raise ValueError("Bad sample rate.")
        out["sample_rate"] = sr
        out["force_encode"] = boolean("force_encode", False)
    elif group == "gif":
        fps = raw.get("fps", 15)
        if fps not in GIF_FPS:
            raise ValueError("Bad GIF frame rate.")
        width = raw.get("width", 480)
        if width != 0:
            width = integer("width", *GIF_WIDTH_LIMITS, 480)
        speed = raw.get("speed", 1)
        if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not GIF_SPEEDS[0] <= speed <= GIF_SPEEDS[1]:
            raise ValueError("The speed must be from 0.25 to 4.")
        out.update(fps=fps, width=width, speed=speed, crop=_clean_crop(raw.get("crop")), loop=boolean("loop", True),
                   start=_clean_time(raw.get("start")), end=_clean_time(raw.get("end")))
        if out["start"] is not None and out["end"] is not None and out["end"] <= out["start"]:
            raise ValueError("The out-point must be after the in-point.")
    else:
        raise ValueError("Unknown target group.")
    return out


def output_name(source_name: str, p: Plan, typed: str | None = None) -> str:
    """'clip.mkv' + an mp4 plan -> 'clip.mp4' (made safe for Windows; numbered at save time if taken)."""
    from .paths import sanitize_component
    stem = typed or Path(source_name).stem or "converted"
    return sanitize_component(f"{stem}.{p.ext}", fallback=f"converted.{p.ext}")
