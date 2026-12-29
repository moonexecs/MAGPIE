"""
The Clip Trimmer's engine: cut parts of a video on this
computer into new files, built around "30 s game clip -> the 5 s moment -> a
small MP4 for Discord".

Pure functions (no files, no processes), so all of it is unit-tested in
backend/tests/test_trim_local.py:

  plan_trim(info, segments, preset, options, keyframes)
                              -> TrimPlan: one TrimOutput (ffmpeg arguments + the
                                 plain-English description + estimates) per file
  fit_size(duration, target_mb, src, ...)
                              -> resolution / fps / bitrates that fit a size
  keyframe_snap(keyframes, t) -> where a stream copy really starts (the keyframe at
                                 or before t) and how much earlier that is
  needs_preview_proxy(info)   -> (True, why) when the window can't play the file
  audio_track_plan(audio, preset, choice)
                              -> mix all tracks / keep them separate / one / none
  hdr_kind(video)             -> "pq" | "hlg" | None, and tonemap_chain() for SDR
  command(output, src, dst, ...)  -> the full ffmpeg argument list for one pass
  proxy_args(info, nvenc)     -> the 540p preview proxy's ffmpeg arguments

Two small helpers do I/O and live at the bottom: keyframes_near() (ffprobe) and
concat_list_text() (the text of a concat-demuxer list; the worker writes it).

Presets, by the card that shows them:
  discord   fit         Discord ready (was "Fit under a size"): two-pass libx264 (NVENC
                        VBR for clips over FIT_NVENC_SECONDS), auto-lowered resolution,
                        size checked after. The Downloader's Discord ready uses it too.
  fast      fast_1080   Fast export, up to 1080p, NVENC (libx264 veryfast if there's no NVENC)
            fast_720    Fast export, up to 720p, same
  hq        hq          libx264 CRF 17 (NVENC CQ 17 with the "Faster (GPU)" toggle)
  audio     mp3 wav m4a Audio only (the Downloader's presets; tracks mixed into one)
  original  original    stream copy: instant, cut at the keyframe at or before the in-point
  custom    h264 h264_pcm dnxhr_sq dnxhr_hq   Custom export: the Downloader's other presets
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from . import presets
from .convert import codec_name

# ---------------------------------------------------------------------------
# Presets


@dataclass(frozen=True)
class TrimPreset:
    id: str
    label: str
    group: str                # the card: discord | fast | hq | audio | original | custom
    kind: str                 # "video" | "audio"
    description: str
    mix_default: bool         # several audio tracks: mix them into one by default?


TRIM_PRESETS: dict[str, TrimPreset] = {p.id: p for p in [
    TrimPreset("fit", "Discord ready", "discord", "video",
               "For Discord and chat apps: an MP4 that stays under the size you pick. "
               "The resolution goes down by itself when the clip is long.", True),
    TrimPreset("fast_1080", "Fast export 1080p", "fast", "video",
               "A quick MP4 up to 1080p on the graphics card. Never upscales; keeps the frame rate.", True),
    TrimPreset("fast_720", "Fast export 720p", "fast", "video",
               "A quick, smaller MP4 up to 720p on the graphics card. Never upscales; keeps the frame rate.", True),
    TrimPreset("hq", "High quality", "hq", "video",
               "Visually lossless MP4 at the original size. The file may be close to the original's size.", False),
    # Audio only: the Downloader's own audio presets (presets.py); several tracks are mixed.
    TrimPreset("mp3", "Audio only: MP3", "audio", "audio", presets.PRESETS["mp3"].description, True),
    TrimPreset("wav", "Audio only: WAV", "audio", "audio", presets.PRESETS["wav"].description, True),
    TrimPreset("m4a", "Audio only: M4A", "audio", "audio", presets.PRESETS["m4a"].description, True),
    TrimPreset("original", "Original (no re-encode)", "original", "video",
               "Instant and untouched: the streams are copied. The cut starts at the keyframe at or before "
               "your in-point, so it can start a little early.", False),
    # Custom export: the Downloader's other presets (presets.py).
    TrimPreset("h264_pcm", "Edit in Resolve: H.264 + PCM (.mov)", "custom", "video",
               presets.PRESETS["h264_pcm"].description, False),
    TrimPreset("dnxhr_sq", "Edit in Resolve: DNxHR SQ (.mov)", "custom", "video",
               presets.PRESETS["dnxhr_sq"].description, False),
    TrimPreset("dnxhr_hq", "Edit in Resolve: DNxHR HQ (.mov)", "custom", "video",
               presets.PRESETS["dnxhr_hq"].description, False),
    TrimPreset("h264", "MP4 (H.264 + AAC), constant frame rate", "custom", "video",
               presets.PRESETS["h264"].description, False),
]}

# The cards, in the order the window shows them.
TRIM_CARDS = ("discord", "fast", "hq", "audio", "original", "custom")

FIT_SIZES_MB = (10, 25, 50)          # the buttons; "custom" takes MIN..MAX
FIT_MIN_MB, FIT_MAX_MB = 1.0, 4000.0
FIT_SAFETY = 0.95                    # aim at 95 % of the size: container overhead + safety
FIT_RETRY = 0.90                     # over the size after encoding? once more at 90 % of the bitrate
FIT_NVENC_SECONDS = 180              # longer clips use NVENC VBR instead of two-pass x264
FIT_LADDER = (1080, 720, 540, 480)   # short side, tried from the top (never above the source)
FIT_MIN_BPP = 0.04                   # bits per pixel per frame that still look OK for game footage
FIT_FLOOR_BPP = 0.02                 # below this even at 480p30: "can't fit"
FIT_MAX_FPS = 60
FIT_LONG_FPS = 30                    # last resort before "can't fit": 480p at 30 fps
MIN_SEGMENT = 0.05                   # seconds
MAX_SEGMENTS = 50

# What the window (WebView2 / Chromium) plays itself; anything else gets a preview proxy.
PLAYABLE_VIDEO = {"h264", "vp8", "vp9", "av1"}
PLAYABLE_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}
PLAYABLE_EXTS = {"mp4", "m4v", "mov", "webm", "mkv"}
PROXY_SHORT_SIDE = 540
PROXY_KEYFRAME_SECONDS = 0.5

# Containers a stream copy can keep (the source's own); others become .mkv.
COPY_FORMATS = {"mp4": "mp4", "m4v": "mp4", "mov": "mov", "mkv": "matroska", "webm": "webm", "ts": "mpegts",
                "m2ts": "mpegts", "mts": "mpegts", "avi": "avi", "flv": "flv", "3gp": "3gp",
                # sound files
                "mp3": "mp3", "m4a": "ipod", "wav": "wav", "flac": "flac", "ogg": "ogg", "opus": "ogg",
                "mka": "matroska"}
COPY_EXTS = set(COPY_FORMATS)


class TrimError(ValueError):
    """Bad input to the planner (the message is shown to the user)."""


# ---------------------------------------------------------------------------
# Small facts about the source


def _f(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def display_size(v: dict[str, Any]) -> tuple[int, int]:
    """Width/height as shown (a phone video rotated by 90° swaps them; ffmpeg rotates on re-encode)."""
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    if (v.get("rotation") or 0) % 180 != 0:
        w, h = h, w
    return w, h


def source_fps(v: dict[str, Any]) -> float:
    """The frame rate for frame stepping and the bits-per-pixel rule (unknown = 30)."""
    rate = presets.cfr_rate(v.get("r_frame_rate"), v.get("avg_frame_rate"), v.get("fps"))
    return float(rate) if rate else float(v.get("fps") or 30)


def is_vfr(v: dict[str, Any]) -> bool:
    """r_frame_rate and avg_frame_rate disagree by more than 1 %: a variable frame rate."""
    r = _rate(v.get("r_frame_rate"))
    a = _rate(v.get("avg_frame_rate"))
    return bool(r and a and abs(r - a) / r > 0.01)


def _rate(s: Any) -> float | None:
    try:
        f = Fraction(str(s)) if s and str(s) not in ("0/0", "N/A") else None
    except (ValueError, ZeroDivisionError):
        return None
    return float(f) if f else None


def hdr_kind(v: dict[str, Any] | None) -> str | None:
    """'pq' (HDR10 / Dolby Vision base) or 'hlg' when the video is HDR, else None."""
    t = str((v or {}).get("color_transfer") or "").lower()
    if t == "smpte2084":
        return "pq"
    if t in ("arib-std-b67", "hlg"):
        return "hlg"
    return None


def is_high_bit_depth(v: dict[str, Any] | None) -> bool:
    v = v or {}
    pix = str(v.get("pix_fmt") or "")
    return (v.get("bits") or 8) > 8 or any(x in pix for x in ("p10", "p12", "p16"))


def tonemap_chain(kind: str, primaries: str | None = None, matrix: str | None = None) -> str:
    """
    HDR -> SDR (bt709, 8-bit 4:2:0) with zimg (zscale) + tonemap (Hable), so
    colours don't look washed out on Discord / in a browser. The input's transfer,
    primaries and matrix are stated explicitly, because many files tag them
    incompletely. (zimg is in the Gyan full build: --enable-libzimg, checked.)
    """
    tin = "smpte2084" if kind == "pq" else "arib-std-b67"
    pin = "bt2020" if (primaries or "bt2020").startswith("bt2020") else (primaries or "bt2020")
    mn = "bt2020nc" if (matrix or "bt2020nc") in ("bt2020nc", "bt2020_ncl", "bt2020") else matrix
    return (f"zscale=tin={tin}:pin={pin}:min={mn}:t=linear:npl=100,format=gbrpf32le,"
            "zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def needs_preview_proxy(info: dict[str, Any]) -> tuple[bool, str]:
    """
    Can the window play this file directly from /local/<id>? (False, "") if yes,
    else (True, the reason for "Preparing preview…").
    """
    v = info.get("video") or {}
    ext = str(info.get("ext") or "").lower()
    if not v:
        return False, ""                                   # audio only: <video> plays the sound or nothing
    vc = v.get("codec")
    if ext not in PLAYABLE_EXTS:
        return True, f".{ext} files don't play in the window"
    if vc not in PLAYABLE_VIDEO:
        return True, f"{codec_name(vc)} video doesn't play in the window"
    pix = str(v.get("pix_fmt") or "")
    if vc == "h264" and (is_high_bit_depth(v) or ("420" not in pix and "j420" not in pix and pix)):
        return True, "10-bit or 4:2:2 H.264 doesn't play in the window"
    if hdr_kind(v) and vc == "h264":
        return True, "HDR H.264 doesn't play in the window"
    a = (info.get("audio") or [])[:1]
    if a and a[0].get("codec") not in PLAYABLE_AUDIO:
        return True, f"{codec_name(a[0].get('codec'))} audio doesn't play in the window"
    return False, ""


def proxy_args(info: dict[str, Any], nvenc: bool) -> list[str]:
    """
    The preview proxy (after "-i src"): H.264 at most 540p (short side), a
    keyframe every 0.5 s for snappy scrubbing, AAC, MP4. Timestamps start where
    the source's do, so in/out times mean the same on the proxy and the original.
    """
    v = info.get("video") or {}
    chain = []
    hdr = hdr_kind(v)
    w, h = display_size(v)
    if w and h and min(w, h) > PROXY_SHORT_SIDE:
        chain.append(f"scale=-2:{PROXY_SHORT_SIDE}:flags=bilinear" if h <= w else
                     f"scale={PROXY_SHORT_SIDE}:-2:flags=bilinear")
    else:
        chain.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    if hdr:
        chain.append(tonemap_chain(hdr, v.get("color_primaries"), v.get("color_space")))
    chain.append("format=yuv420p")
    args = ["-map", f"0:{v.get('index', 0)}"]
    audio = info.get("audio") or []
    if audio:
        args += ["-map", f"0:{audio[0]['index']}"]
    keys = ["-force_key_frames", f"expr:gte(t,n_forced*{PROXY_KEYFRAME_SECONDS})"]
    if nvenc:
        enc = ["-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "30", "-b:v", "0",
               "-maxrate", "6M", "-bufsize", "12M", "-bf", "0", "-forced-idr", "1"]
    else:
        enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-bf", "0"]
    args += ["-vf", ",".join(chain), "-fps_mode", "vfr", *enc, *keys]
    if audio:
        args += ["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000"]
    args += ["-sn", "-dn", "-map_metadata", "-1", "-movflags", "+faststart", "-f", "mp4"]
    return args


# ---------------------------------------------------------------------------
# Audio tracks


def track_label(a: dict[str, Any], n: int) -> str:
    """'Track 2: Mic (eng, AAC stereo)'."""
    bits = [b for b in (a.get("language") if a.get("language") not in (None, "und") else None,
                        codec_name(a.get("codec")),
                        {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(a.get("channels") or 0)) if b]
    name = f"Track {n + 1}" + (f": {a['title']}" if a.get("title") else "")
    return name + (f" ({', '.join(bits)})" if bits else "")


def audio_track_plan(audio: list[dict[str, Any]], preset: str, choice: str | None = "auto") -> dict[str, Any]:
    """
    What happens to the audio tracks:
      mode "mix"       every track mixed into one (amix): what Discord and most players hear
      mode "separate"  every track kept as its own track (OBS game + mic stay apart for editing)
      mode "one"       a single track (tracks = [n], the position in `audio`)
      mode "none"      no sound
    choice: "auto" (the preset's default) | "mix" | "separate" | "none" | "t<n>" (one track).
    """
    p = TRIM_PRESETS[preset]
    n = len(audio)
    out: dict[str, Any] = {"mode": "none", "tracks": [], "note": "", "warning": "",
                           "labels": [track_label(a, i) for i, a in enumerate(audio)]}
    if n == 0:
        out["note"] = "No sound in this file."
        return out
    choice = choice or "auto"
    if choice == "none":
        out.update(mode="none", note="Sound removed.")
        return out
    if choice.startswith("t") and choice[1:].isdigit():
        k = int(choice[1:])
        if 0 <= k < n:
            out.update(mode="one", tracks=[k], note=f"Only {out['labels'][k]}." if n > 1 else "")
            return out
        choice = "auto"
    if n == 1:
        out.update(mode="one", tracks=[0])
        return out
    if choice == "auto":
        choice = "mix" if p.mix_default else "separate"
    if choice == "mix" and preset == "original":
        out.update(mode="separate", tracks=list(range(n)),
                   note=f"All {n} tracks kept separate: mixing them needs a re-encode (Original copies).")
        return out
    if choice == "separate" and p.kind == "audio":
        out.update(mode="mix", tracks=list(range(n)),
                   note=f"All {n} tracks mixed into one ({p.label.split(': ')[-1]} holds one track).")
        return out
    if choice == "mix":
        out.update(mode="mix", tracks=list(range(n)), note=f"All {n} tracks mixed into one.")
        return out
    out.update(mode="separate", tracks=list(range(n)), note=f"All {n} tracks kept as separate tracks.")
    if preset in ("fit", "fast_1080", "fast_720", "h264"):
        out["warning"] = "Discord and most players only play the first track. Pick “Mix all tracks” to hear them all."
    return out


# amix sums the tracks (normalize=0 keeps each at its own level, as in the game);
# the limiter stops the sum from clipping. aresample: 48 kHz, starts locked to the video.
MIX_FILTER = "amix=inputs={n}:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.97:level=0"


# ---------------------------------------------------------------------------
# Fit under a size


def fit_size(duration: float, target_mb: float, src: dict[str, Any], audio_tracks: int = 1,
             nvenc: bool = False, scale: float = 1.0) -> dict[str, Any]:
    """
    Pick resolution / fps / bitrates so `duration` seconds fit in `target_mb` MB
    (1 MB = 1,000,000 bytes, as Discord counts). src: {width, height, fps}.

      target    = size x 0.95 (x `scale`: 0.9 for the one retry)
      audio     = AAC 128 k, or 96 k / 64 k when the budget is tight (per track)
      video     = (target bits - audio bits) / duration
      size      = the largest of 1080 / 720 / 540 / 480 (short side, never above the
                  source) where the bitrate still gives >= FIT_MIN_BPP bits per pixel;
                  fps capped at 60; at 480p, 30 fps as a last resort
      can't fit = under FIT_FLOOR_BPP even at 480p30: ok False + the longest cut that fits

    Returns {ok, width, height, short, fps, video_kbps, audio_kbps, total_kbps,
             target_bytes, limit_bytes, encoder, label, reason, error, max_seconds}.
    """
    duration = max(0.1, float(duration))
    target_mb = max(FIT_MIN_MB, min(FIT_MAX_MB, float(target_mb)))
    limit = int(target_mb * 1_000_000)
    target_bytes = int(limit * FIT_SAFETY * scale)
    total_kbps = target_bytes * 8 / duration / 1000
    tracks = max(0, int(audio_tracks))
    audio_kbps = 0
    if tracks:
        per = total_kbps / tracks
        audio_kbps = 128 if per >= 1500 else 96 if per >= 600 else 64
    video_kbps = total_kbps - audio_kbps * tracks
    sw, sh = int(src.get("width") or 1920), int(src.get("height") or 1080)
    sfps = min(float(src.get("fps") or 30), FIT_MAX_FPS)
    short_src = min(sw, sh)
    rungs = [r for r in FIT_LADDER if r < short_src]
    rungs.insert(0, min(short_src, FIT_LADDER[0]))
    out: dict[str, Any] = {"ok": False, "target_bytes": target_bytes, "limit_bytes": limit, "audio_kbps": audio_kbps,
                           "total_kbps": round(total_kbps), "error": "", "max_seconds": None,
                           "encoder": "nvenc" if nvenc and duration > FIT_NVENC_SECONDS else "x264"}

    def size_at(short: int) -> tuple[int, int]:
        if short >= short_src:
            return sw - sw % 2, sh - sh % 2
        if sh <= sw:
            return int(round(sw * short / sh / 2) * 2), short
        return short, int(round(sh * short / sw / 2) * 2)

    def bpp(w: int, h: int, fps: float) -> float:
        return video_kbps * 1000 / (w * h * fps) if video_kbps > 0 else 0.0

    choice = None
    for r in rungs:
        w, h = size_at(r)
        if bpp(w, h, sfps) >= FIT_MIN_BPP:
            choice = (r, w, h, sfps)
            break
    if choice is None:
        r = rungs[-1]
        w, h = size_at(r)
        for fps in ([sfps, FIT_LONG_FPS] if sfps > FIT_LONG_FPS else [sfps]):
            if bpp(w, h, fps) >= FIT_FLOOR_BPP:
                choice = (r, w, h, fps)
                break
    if choice is None:
        # The longest cut that would still fit at the last rung, 30 fps.
        w, h = size_at(rungs[-1])
        fps = min(sfps, FIT_LONG_FPS)
        need_kbps = FIT_FLOOR_BPP * w * h * fps / 1000 + 64 * tracks
        out["max_seconds"] = max(1, int(target_bytes * 8 / 1000 / need_kbps))
        out["error"] = (f"{_mb(target_mb)} is too small for {_secs(duration)}: even at {rungs[-1]}p it would look "
                        f"like mush. Cut it to about {_secs(out['max_seconds'])} or less, or pick a bigger size.")
        return out
    r, w, h, fps = choice
    # No point going far above what a re-encode needs: cap at 2x the Watch MP4 cap.
    cap = presets.h264_rate(presets.PRESETS["h264"], w, h, fps)[1] * 2
    vk = max(100, int(min(video_kbps, cap)))
    out.update(ok=True, width=w, height=h, short=min(w, h), fps=fps, video_kbps=vk,
               label=f"{min(w, h)}p{_fps_label(fps)} at {vk / 1000:.1f} Mb/s")
    lowered = []
    if min(w, h) < short_src:
        lowered.append(f"the resolution went down to {min(w, h)}p")
    if fps < min(float(src.get("fps") or 30), FIT_MAX_FPS) - 0.5:
        lowered.append(f"the frame rate to {_fps_label(fps)} fps")
    out["reason"] = (f"{out['label']} to fit {_mb(target_mb)}"
                     + (f" ({' and '.join(lowered)} so it still looks clean)" if lowered else "") + ".")
    return out


def _mb(mb: float) -> str:
    return f"{mb:g} MB"


def _secs(s: float) -> str:
    s = int(round(s))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def _fps_label(fps: float) -> str:
    return f"{fps:.0f}" if abs(fps - round(fps)) < 0.05 else f"{fps:.2f}"


# ---------------------------------------------------------------------------
# Keyframes (Original preset)


def keyframe_snap(keyframes: list[float], t: float) -> dict[str, Any]:
    """
    A stream copy starts at the keyframe at or before `t`. Returns
    {cut, earlier, note, nearby}: the real start, how much earlier than marked
    it is, a sentence for the UI, and up to 3 keyframes around t.
    """
    ks = sorted(k for k in keyframes if k is not None and k >= 0)
    before = [k for k in ks if k <= t + 0.0005]
    cut = before[-1] if before else 0.0
    earlier = max(0.0, t - cut)
    after = [k for k in ks if k > t + 0.0005][:2]
    if earlier < 0.0005:
        note = f"Starts exactly at {cut:.2f} s (a keyframe)."
    else:
        note = f"Starts at {cut:.2f} s, {earlier:.2f} s earlier than marked (the keyframe before your in-point)."
    return {"cut": round(cut, 3), "earlier": round(earlier, 3), "note": note,
            "nearby": [round(k, 3) for k in (before[-1:] + after)]}


# ---------------------------------------------------------------------------
# Plans


@dataclass
class TrimOutput:
    """One file to make."""
    segments: list[list[float]]                   # [[start, end], ...] in the original's time
    ext: str
    inputs: list[list[str]] = field(default_factory=list)   # per-input args before "-i <src>"
    args: list[str] = field(default_factory=list)           # output args (no file name)
    pass1: list[str] | None = None                # two-pass x264: pass 1 args (output to null)
    concat_copy: bool = False                     # Original + join: the input is a concat list file
    duration: float = 0.0
    estimate: int | None = None                   # bytes
    seconds: float | None = None                  # rough encode time
    summary: str = ""                             # "720p60 at 2.4 Mb/s"
    limit_bytes: int | None = None                # Fit: must come out at most this big
    retry: dict[str, Any] | None = None           # Fit: the 90 % plan, used once if over the size
    snap: dict[str, Any] | None = None            # Original: keyframe_snap() of the first segment
    name_in: float = 0.0
    name_out: float = 0.0
    # A merge of several files: which source file each input (and each
    # segment) reads, as an index into the list of sources the worker gets. None = one file.
    src_index: list[int] | None = None


@dataclass
class TrimPlan:
    ok: bool = True
    error: str = ""
    preset: str = ""
    label: str = ""
    description: str = ""                         # the plain-English line under the estimate
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    outputs: list[TrimOutput] = field(default_factory=list)
    estimate: int | None = None
    seconds: float | None = None
    audio: dict[str, Any] = field(default_factory=dict)
    join: bool = False
    fit: dict[str, Any] | None = None

    def public(self) -> dict[str, Any]:
        """What the window sees: no ffmpeg arguments."""
        d = asdict(self)
        d["outputs"] = [{k: o[k] for k in ("segments", "ext", "duration", "estimate", "seconds", "summary",
                                            "limit_bytes", "snap", "concat_copy", "src_index")} for o in d["outputs"]]
        return d


def _fail(msg: str, preset: str = "") -> TrimPlan:
    return TrimPlan(ok=False, error=msg, preset=preset, label=TRIM_PRESETS[preset].label if preset in TRIM_PRESETS else "")


def clean_segments(segments: Any, duration: float | None) -> list[tuple[float, float]]:
    """[(start|None, end|None), ...] -> sorted-as-given, clamped (start, end) pairs. Raises TrimError."""
    if not segments:
        segments = [(None, None)]
    if not isinstance(segments, (list, tuple)) or len(segments) > MAX_SEGMENTS:
        raise TrimError(f"Between 1 and {MAX_SEGMENTS} segments, please.")
    out = []
    for seg in segments:
        if isinstance(seg, dict):
            seg = (seg.get("start"), seg.get("end"))
        try:
            s, e = seg
        except (TypeError, ValueError):
            raise TrimError("Bad segment.") from None
        s = _f(s) if s is not None else 0.0
        e = _f(e) if e is not None else duration
        if s is None or (e is None and duration is None):
            raise TrimError("Bad segment time.")
        if e is None:
            raise TrimError("The clip's length is unknown: set an out-point.")
        s = max(0.0, s)
        if duration:
            e = min(e, duration)
            if s >= duration:
                raise TrimError("An in-point is past the end of the clip.")
        if e - s < MIN_SEGMENT:
            raise TrimError("Each segment's out-point must be after its in-point.")
        out.append((round(s, 3), round(e, 3)))
    return out


def clean_options(raw: Any) -> dict[str, Any]:
    """The options the window may send (unknown keys dropped). Raises TrimError."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise TrimError("Bad options.")
    o: dict[str, Any] = {}
    if raw.get("size_mb") is not None:
        mb = raw.get("size_mb")
        if isinstance(mb, bool) or not isinstance(mb, (int, float)) or not FIT_MIN_MB <= mb <= FIT_MAX_MB:
            raise TrimError(f"Pick a size between {FIT_MIN_MB:g} and {FIT_MAX_MB:g} MB.")
        o["size_mb"] = round(mb, 2)
    a = raw.get("audio", "auto")
    if not isinstance(a, str) or not (a in ("auto", "mix", "separate", "none")
                                      or (a.startswith("t") and a[1:].isdigit() and len(a) <= 4)):
        raise TrimError("Bad audio choice.")
    o["audio"] = a
    for k in ("join", "gpu"):
        o[k] = bool(raw.get(k)) and raw.get(k) is not False
    return o


def plan_trim(info: dict[str, Any], segments: Any, preset: str, options: dict[str, Any] | None = None,
              keyframes: list[list[float]] | None = None) -> TrimPlan:
    """
    Decide how to cut `segments` of the file described by `info` (convert.probe())
    with `preset`. options: size_mb, audio, join, gpu (+ nvenc: whether NVENC
    works, set by the server). keyframes: for Original, the keyframe times near
    each segment's start (keyframes_near()), to report the real cut.
    Never raises for bad combinations: ok False + why.
    """
    o = dict(options or {})
    if preset not in TRIM_PRESETS:
        return _fail(f"Unknown preset {preset!r}.")
    p = TRIM_PRESETS[preset]
    v = info.get("video")
    audio = info.get("audio") or []
    if info.get("kind") not in ("video", "audio"):
        return _fail("The Trimmer cuts videos (and sound files). This file has neither.", preset)
    if not v and p.kind == "video" and preset != "original":
        return _fail("This is a sound file: pick Audio only or Original.", preset)
    try:
        segs = clean_segments(segments, _f(info.get("duration")))
    except TrimError as e:
        return _fail(str(e), preset)
    nvenc = bool(o.get("nvenc"))
    join = bool(o.get("join")) and len(segs) > 1
    ap = audio_track_plan(audio, preset, o.get("audio"))
    plan = TrimPlan(preset=preset, label=p.label, audio=ap, join=join)
    if ap["note"] and len(audio) > 1 or ap["mode"] == "none" and audio:
        plan.notes.append(ap["note"])
    if ap["warning"]:
        plan.warnings.append(ap["warning"])
    groups = [segs] if join else [[s] for s in segs]

    if preset == "original":
        _original(plan, info, groups, keyframes)
    else:
        for g in groups:
            out = _encode(plan, info, g, preset, o, nvenc)
            if out is None:
                return plan                                     # plan.ok False, error set
            plan.outputs.append(out)

    if v and preset != "original" and p.kind == "video":
        hdr = hdr_kind(v)
        if hdr:
            plan.notes.append(f"HDR ({'HDR10/PQ' if hdr == 'pq' else 'HLG'}) is tone-mapped to normal colours (SDR), "
                              "so it doesn't look washed out on Discord or in a browser.")
        elif is_high_bit_depth(v):
            plan.notes.append("10-bit video becomes 8-bit, which every player and Discord can show.")
        if is_vfr(v):
            if preset in ("h264", "h264_pcm", "dnxhr_sq", "dnxhr_hq"):
                plan.notes.append("Variable frame rate becomes constant (Resolve needs it).")
            else:
                plan.notes.append("Variable frame rate: the timing is kept as it is.")
    if join:
        plan.notes.append(f"{len(segs)} segments joined into one file.")
    elif len(segs) > 1:
        plan.notes.append(f"{len(segs)} segments, each its own file.")
    plan.estimate = sum(x.estimate or 0 for x in plan.outputs) or None
    plan.seconds = round(sum(x.seconds or 0 for x in plan.outputs), 1)
    plan.description = _describe(plan)
    return plan


def _describe(plan: TrimPlan) -> str:
    o = plan.outputs[0] if plan.outputs else None
    if not o:
        return ""
    if plan.preset == "original":
        return o.snap["note"] if o.snap else "Copied as it is (instant)."
    return o.summary


def _segment_inputs(segs: list[tuple[float, float]]) -> list[list[str]]:
    """One input per segment, seeked: -ss before -i is fast and (when re-encoding) frame-accurate."""
    return [["-ss", f"{s:.3f}", "-t", f"{e - s:.3f}"] for s, e in segs]


def _out_size(v: dict[str, Any], short: int | None) -> tuple[int, int, str | None]:
    """Output size with the short side brought down to `short` (never up) + the scale filter."""
    w, h = display_size(v)
    if not short or not w or not h or min(w, h) <= short:
        return w - w % 2, h - h % 2, None
    if h <= w:
        nw = int(round(w * short / h / 2) * 2)
        return nw, short, f"scale={nw}:{short}:flags=lanczos"
    nh = int(round(h * short / w / 2) * 2)
    return short, nh, f"scale={short}:{nh}:flags=lanczos"


def _video_chain(v: dict[str, Any], scale: str | None, fps_cap: float | None, pix: str = "yuv420p",
                 tail: str | None = None) -> str:
    """scale (if smaller) -> HDR tone-map (if HDR) -> fps cap -> even size -> 8-bit pixel format."""
    chain: list[str] = []
    chain.append(scale or "scale=trunc(iw/2)*2:trunc(ih/2)*2")
    hdr = hdr_kind(v)
    if hdr:
        chain.append(tonemap_chain(hdr, v.get("color_primaries"), v.get("color_space")))
    if fps_cap and (v.get("fps") or 0) > fps_cap + 0.5:
        chain.append(f"fps={fps_cap:g}")
    if tail:
        chain.append(tail)
    else:
        chain.append(f"format={pix}")
    return ",".join(chain)


def _graph(info: dict[str, Any], n_inputs: int, vchain: str | None, ap: dict[str, Any], afilter: str) -> tuple[list[str], list[str]]:
    """
    -filter_complex for the video (vchain) and audio (ap) of n_inputs seeked inputs
    (n > 1 = joined with concat). Returns (filter args, map args).
    """
    v = info.get("video")
    audio = info.get("audio") or []
    parts: list[str] = []
    maps: list[str] = []
    picked = [audio[k] for k in ap["tracks"]] if ap["mode"] != "none" else []
    k_out = 0 if not picked else (1 if ap["mode"] in ("mix", "one") else len(picked))
    seg_v, seg_a = [], []                       # per input: video label, [audio labels]
    for i in range(n_inputs):
        if v and vchain is not None:
            seg_v.append(f"[{i}:{v['index']}]")
        labels = []
        if ap["mode"] == "mix" and len(picked) > 1:
            ins = "".join(f"[{i}:{a['index']}]" for a in picked)
            parts.append(f"{ins}{MIX_FILTER.format(n=len(picked))}[m{i}]")
            labels = [f"[m{i}]"]
        else:
            labels = [f"[{i}:{a['index']}]" for a in picked]
        seg_a.append(labels)
    if n_inputs > 1:
        vin = bool(seg_v)
        ins = "".join((seg_v[i] if vin else "") + "".join(seg_a[i]) for i in range(n_inputs))
        outs = ("[cv]" if vin else "") + "".join(f"[ca{j}]" for j in range(k_out))
        parts.append(f"{ins}concat=n={n_inputs}:v={1 if vin else 0}:a={k_out}{outs}")
        vsrc = "[cv]" if vin else None
        asrc = [f"[ca{j}]" for j in range(k_out)]
    else:
        vsrc = seg_v[0] if seg_v else None
        asrc = seg_a[0] if seg_a else []
    if vsrc is not None:
        parts.append(f"{vsrc}{vchain}[vout]")
        maps += ["-map", "[vout]"]
    for j, a in enumerate(asrc):
        parts.append(f"{a}{afilter}[aout{j}]")
        maps += ["-map", f"[aout{j}]"]
    return (["-filter_complex", ";".join(parts)] if parts else []), maps


AUDIO_RESAMPLE = presets.AUDIO_FILTER          # 48 kHz soxr, starts locked to the video


def _x264_speed(preset: str) -> float:
    """Rough encode speed in megapixels per second (calibrated on the test machine)."""
    return {"medium": 280.0, "veryfast": 600.0, "nvenc": 700.0, "dnxhr": 700.0, "copy": 0.0}.get(preset, 280.0)


def _encode_seconds(duration: float, w: int, h: int, fps: float, speed: str, passes: int = 1,
                    hdr: bool = False) -> float:
    mpx = w * h * max(1.0, fps) * duration / 1e6
    s = _x264_speed(speed)
    t = mpx / s if s else 0.0
    if passes == 2:
        t *= 1.7                                   # pass 1 is the faster "turbo" pass
    if hdr:
        t += mpx / 250.0                           # zscale tone-mapping runs on the CPU in float
    return round(t + 1.0, 1)                       # + ffmpeg start-up


def _encode(plan: TrimPlan, info: dict[str, Any], segs: list[tuple[float, float]], preset: str,
            o: dict[str, Any], nvenc: bool, merge: list[MergeSource] | None = None) -> TrimOutput | None:
    """
    One re-encoded output. merge: several files -- then `info` is the lead
    clip (its size and frame rate set the output's), `segs` every segment in order,
    and the graph fits each input to the lead's size/rate before joining them.
    """
    v = info.get("video") or {}
    ap = plan.audio
    dur = round(sum(e - s for s, e in segs), 3)
    out = TrimOutput(segments=[[s, e] for s, e in segs], ext="mp4", inputs=_segment_inputs(segs), duration=dur,
                     name_in=segs[0][0], name_out=segs[-1][1])
    if merge:
        out.src_index = [k for k, m in enumerate(merge) for _ in m.segs]

    def graph(vchain: str | None, afilter: str, size: tuple[int, int] | None = None, rate: str | None = None,
              post: str = "null") -> tuple[list[str], list[str]]:
        """The single-file graph (_graph), or the merge graph when several files are joined."""
        if merge:
            return _merge_graph(merge, size if vchain is not None else None, rate, post, n_audio_out, afilter)
        return _graph(info, len(segs), vchain, ap, afilter)
    sw, sh = display_size(v) if v else (0, 0)
    fps = source_fps(v) if v else 0.0
    hdr = bool(hdr_kind(v)) if v else False
    n_audio_out = 0 if ap["mode"] == "none" else (1 if ap["mode"] in ("mix", "one") else len(ap["tracks"]))
    src_kbps = ((v.get("bit_rate") or info.get("bit_rate") or 0) / 1000) or None
    mp4_tail = ["-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", "-f", "mp4"]

    if preset == "fit":
        size_mb = float(o.get("size_mb") or FIT_SIZES_MB[0])
        fit = fit_size(dur, size_mb, {"width": sw, "height": sh, "fps": fps}, n_audio_out, nvenc)
        plan.fit = fit
        if not fit["ok"]:
            plan.ok, plan.error = False, fit["error"]
            return None
        out.args, out.pass1 = _fit_args(info, len(segs), fit, ap, nvenc, merge)
        # The one retry keeps the picture size and lowers the video bitrate to 90 %.
        vk = max(100, int(fit["video_kbps"] * FIT_RETRY))
        retry = {**fit, "video_kbps": vk, "label": f"{fit['short']}p{_fps_label(fit['fps'])} at {vk / 1000:.1f} Mb/s"}
        r_args, r_pass1 = _fit_args(info, len(segs), retry, ap, nvenc, merge)
        out.retry = {"args": r_args, "pass1": r_pass1, "summary": retry["label"]}
        out.limit_bytes = fit["limit_bytes"]
        out.estimate = int(fit["target_bytes"] * 0.97)
        out.summary = fit["reason"]
        enc = "nvenc" if fit["encoder"] == "nvenc" else "medium"
        out.seconds = _encode_seconds(dur, fit["width"], fit["height"], fit["fps"], enc,
                                      1 if enc == "nvenc" else 2, hdr)
        if fit["encoder"] == "nvenc":
            plan.notes.append(f"Long clip (over {FIT_NVENC_SECONDS // 60} min): encoded on the graphics card in one pass.")
        else:
            plan.notes.append("Two-pass x264, so the size lands where it should. The size is checked afterwards.")
        return out

    if preset in ("fast_1080", "fast_720"):
        short = 1080 if preset == "fast_1080" else 720
        w, h, scale = _out_size(v, short)
        vchain = _video_chain(v, scale, None)
        graph_, maps = graph(vchain, AUDIO_RESAMPLE, (w, h), _rate_str(v))
        _, cap = presets.h264_rate(presets.PRESETS["h264"], w, h, fps)
        cap = int(cap * 1.5)
        if nvenc:
            venc = ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0",
                    "-maxrate", f"{cap}k", "-bufsize", f"{cap * 2}k", "-profile:v", "high", "-bf", "2"]
        else:
            venc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-maxrate", f"{cap}k", "-bufsize", f"{cap * 2}k", "-profile:v", "high"]
        aenc = ["-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"] if n_audio_out else []
        out.args = [*graph_, *maps, "-fps_mode", "vfr", *venc, *aenc, *mp4_tail]
        kbps = min(cap, (src_kbps or cap) * 1.1) + 160 * n_audio_out
        out.estimate = int(kbps * 1000 / 8 * dur) + 200_000
        out.summary = (f"{min(w, h)}p{_fps_label(fps)} MP4 "
                       f"({'graphics card (NVENC)' if nvenc else 'x264 veryfast: no NVENC found'})"
                       + ("" if scale else f", the source's own size") + ".")
        out.seconds = _encode_seconds(dur, w, h, fps, "nvenc" if nvenc else "veryfast", 1, hdr)
        return out

    if preset == "hq":
        w, h, _ = _out_size(v, None)
        vchain = _video_chain(v, None, None)
        graph_, maps = graph(vchain, AUDIO_RESAMPLE, (w, h), _rate_str(v))
        gpu = bool(o.get("gpu")) and nvenc
        if gpu:
            venc = ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", "17", "-b:v", "0",
                    "-profile:v", "high", "-bf", "3"]
        else:
            venc = ["-c:v", "libx264", "-preset", "medium", "-crf", "17", "-profile:v", "high"]
        aenc = ["-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2"] if n_audio_out else []
        out.args = [*graph_, *maps, "-fps_mode", "vfr", *venc, *aenc, *mp4_tail]
        # CRF 17 lands around 1.5-2.5x a typical recording's bitrate; the Resolve cap is a fair guess too.
        kbps = max((src_kbps or 0) * 2, presets.h264_rate(presets.PRESETS["h264_pcm"], w, h, fps)[1]) \
            + 320 * n_audio_out
        out.estimate = int(kbps * 1000 / 8 * dur) + 200_000
        out.summary = (f"{min(w, h)}p{_fps_label(fps)} MP4, visually lossless "
                       f"({'NVENC CQ 17' if gpu else 'x264 CRF 17'}). Can be close to the original's size.")
        if o.get("gpu") and not nvenc:
            plan.warnings.append("No NVENC on this computer: using x264 (slower, same quality).")
        out.seconds = _encode_seconds(dur, w, h, fps, "nvenc" if gpu else "medium", 1, hdr)
        return out

    # More formats: the Downloader's presets.
    dp = presets.PRESETS[preset]
    if dp.kind == "audio":
        graph_, maps = graph(None, presets.AUDIO_FILTER)
        if not maps:
            plan.ok, plan.error = False, ("None of these clips has sound to save." if merge
                                          else "This file has no sound to save.")
            return None
        out.ext = dp.ext
        out.args = [*graph_, *maps, "-vn", *presets.audio_codec_args(dp), "-map_metadata", "-1",
                    *presets.container_args(dp)]
        out.estimate = int(presets.bytes_per_second(dp) * dur) + 20_000
        out.summary = f"{dp.label} of the selection."
        out.seconds = round(dur / 40 + 1, 1)
        return out
    rate = presets.cfr_rate(v.get("r_frame_rate"), v.get("avg_frame_rate"), v.get("fps"))
    w, h, _ = _out_size(v, None)
    tail = presets.video_filter(dp, rate)                 # fps=<rate>,even size,format (CFR for Resolve)
    vchain = _video_chain(v, None, None, tail=tail)
    graph_, maps = graph(vchain, presets.AUDIO_FILTER, (w, h), presets.rate_str(rate) if rate else _rate_str(v),
                         post=tail)
    venc = presets.video_codec_args(dp, nvenc and dp.h264, w, h, fps, src_kbps)
    aenc = presets.audio_codec_args(dp) if n_audio_out else []
    out.ext = dp.ext
    out.args = [*graph_, *maps, "-fps_mode:v:0", "cfr", *venc, *aenc, "-map_metadata", "-1",
                *presets.container_args(dp)]
    out.estimate = presets.estimate_bytes(dp, dur, w, h, fps, src_kbps, 2 * max(1, n_audio_out))
    out.summary = f"{dp.label}, {min(w, h)}p{_fps_label(float(rate) if rate else fps)} constant frame rate."
    out.seconds = _encode_seconds(dur, w, h, fps, "dnxhr" if dp.dnxhr else ("nvenc" if nvenc else "medium"), 1, hdr)
    return out


def _fit_args(info: dict[str, Any], n_inputs: int, fit: dict[str, Any], ap: dict[str, Any],
              nvenc: bool, merge: list[MergeSource] | None = None) -> tuple[list[str], list[str] | None]:
    """(pass-2 / only-pass args, pass-1 args or None) for the Fit preset."""
    v = info.get("video") or {}
    w, h, scale = _out_size(v, fit["short"])
    vchain = _video_chain(v, scale, fit["fps"])
    n_audio = 0 if ap["mode"] == "none" else (1 if ap["mode"] in ("mix", "one") else len(ap["tracks"]))
    rate = _rate_str(v, fit["fps"])

    def gr(audio: bool) -> tuple[list[str], list[str]]:
        if merge:
            return _merge_graph(merge, (w, h), rate, "null", n_audio if audio else 0, AUDIO_RESAMPLE)
        return _graph(info, n_inputs, vchain, ap if audio else {**ap, "mode": "none", "tracks": []}, AUDIO_RESAMPLE)

    graph, maps = gr(True)
    vk = fit["video_kbps"]
    aenc = ["-c:a", "aac", "-b:a", f"{fit['audio_kbps']}k", "-ar", "48000", "-ac", "2"] \
        if any(m.startswith("[aout") for m in maps) else []
    tail = ["-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", "-f", "mp4"]
    if fit["encoder"] == "nvenc":
        venc = ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-multipass", "fullres",
                "-b:v", f"{vk}k", "-maxrate", f"{int(vk * 1.5)}k", "-bufsize", f"{vk * 2}k", "-profile:v", "high"]
        return [*graph, *maps, "-fps_mode", "vfr", *venc, *aenc, *tail], None
    venc = ["-c:v", "libx264", "-preset", "medium", "-b:v", f"{vk}k", "-profile:v", "high"]
    args = [*graph, *maps, "-fps_mode", "vfr", *venc, *aenc, *tail]
    # Pass 1 only needs the video statistics.
    g1, m1 = gr(False)
    pass1 = [*g1, *m1, "-fps_mode", "vfr", *venc, "-an", "-f", "null"]
    return args, pass1


def _original(plan: TrimPlan, info: dict[str, Any], groups: list[list[tuple[float, float]]],
              keyframes: list[list[float]] | None) -> None:
    """Stream copy: -ss before -i snaps to the keyframe at or before the in-point."""
    ap = plan.audio
    ext = str(info.get("ext") or "mkv").lower()
    ext = ext if ext in COPY_EXTS else "mkv"
    v = info.get("video")
    maps = (["-map", f"0:{v['index']}"] if v else [])
    if ap["mode"] != "none":
        audio = info.get("audio") or []
        for k in ap["tracks"]:
            maps += ["-map", f"0:{audio[k]['index']}"]
    if ext in ("mkv", "mp4", "mov", "m4v") and info.get("subtitles"):
        for s in info["subtitles"]:
            maps += ["-map", f"0:{s['index']}"]
    fmt = COPY_FORMATS[ext]
    faststart = ["-movflags", "+faststart"] if fmt in ("mp4", "mov", "ipod") else []
    tail = ["-c", "copy", "-avoid_negative_ts", "make_zero", "-map_metadata", "0", *faststart, "-f", fmt]
    rate = (info.get("bit_rate") or 0) / 8 or ((info.get("size") or 0) / max(1.0, info.get("duration") or 1))
    seg_index = 0
    for g in groups:
        out = TrimOutput(segments=[[s, e] for s, e in g], ext=ext, name_in=g[0][0], name_out=g[-1][1])
        snaps = []
        for s, e in g:
            ks = (keyframes[seg_index] if keyframes and seg_index < len(keyframes) else None)
            snaps.append(keyframe_snap(ks, s) if ks else None)
            seg_index += 1
        if len(g) == 1:
            s, e = g[0]
            out.inputs = [["-ss", f"{s:.3f}", "-to", f"{e:.3f}"]]
            out.args = [*maps, *tail]
        else:
            out.concat_copy = True
            out.inputs = [["-f", "concat", "-safe", "0"]]
            out.args = [*maps, *tail]
        real = sum(e - (sn["cut"] if sn else s) for (s, e), sn in zip(g, snaps))
        out.duration = round(real, 3)
        out.snap = snaps[0]
        out.estimate = int(rate * real) + 50_000 if rate else None
        out.seconds = 1.5
        out.summary = "Copied as it is (instant)."
        plan.outputs.append(out)
    if any(len(g) > 1 for g in groups):
        plan.warnings.append("Joining with Original: each segment starts at the keyframe before its in-point, "
                             "so the joins may show a little extra.")
    plan.notes.append(f"Same container as the original (.{ext}); no quality change.")
    if not keyframes:
        plan.notes.append("The cut starts at the keyframe at or before your in-point.")


# ---------------------------------------------------------------------------
# Merging several files into one
#
# The Clip Trimmer's "Merge into one video" (every clip's segments, in the strip's
# order) and the Downloader's "Join into one clip" (the fetched parts of one video)
# both come here. Re-encodes fit every input to the lead clip's size (scaled down
# or up to fit, then letterboxed: never stretched) and frame rate (or the preset's
# cap), 48 kHz stereo sound, then join with the concat filter. Original copies with
# the concat demuxer and only when every file matches (merge_copy_problem).

MAX_MERGE_INPUTS = MAX_SEGMENTS      # inputs = segments over all files
# Every input's sound before the join: 48 kHz stereo float, so concat can line them up.
MERGE_AUDIO = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"


@dataclass
class MergeSource:
    """One file of a merge: its probe, its segments (in order) and its own sound plan."""
    info: dict[str, Any]
    segs: list[tuple[float, float]]
    ap: dict[str, Any]
    name: str = ""


def _rate_str(v: dict[str, Any] | None, cap: float | None = None) -> str:
    """The lead clip's frame rate as ffmpeg's fps= wants it ("60", "30000/1001"), capped at `cap`."""
    rate = presets.cfr_rate((v or {}).get("r_frame_rate"), (v or {}).get("avg_frame_rate"), (v or {}).get("fps")) \
        or Fraction(30)
    if cap and float(rate) > cap + 0.01:
        rate = Fraction(cap).limit_denominator(1001)
    return presets.rate_str(rate)


def _audio_outputs(ap: dict[str, Any]) -> int:
    return 0 if ap["mode"] == "none" else (1 if ap["mode"] in ("mix", "one") else len(ap["tracks"]))


def _merge_graph(merge: list[MergeSource], size: tuple[int, int] | None, rate: str | None, post: str,
                 n_audio: int, afilter: str) -> tuple[list[str], list[str]]:
    """
    -filter_complex for a merge: input i is one segment of one file (the inputs are in
    the same order as `merge` and each file's segments). size None = no picture.
      picture  [tone-map,] scale to fit WxH (keep the shape), pad with black, square
               pixels, fps=rate, 8-bit 4:2:0. A file with no picture gets black frames.
      sound    the file's own plan (mix / one / separate tracks), each output track
               48 kHz stereo; a file with fewer tracks (or none) gets silence there.
    Then concat, then `post` on the picture and `afilter` on each sound track.
    """
    parts: list[str] = []
    vl: list[str] = []
    al: list[list[str]] = []
    i = 0
    for m in merge:
        v = m.info.get("video")
        audio = m.info.get("audio") or []
        picked = [audio[k] for k in m.ap["tracks"]] if m.ap["mode"] != "none" else []
        for s, e in m.segs:
            d = max(MIN_SEGMENT, e - s)
            if size:
                w, h = size
                if v:
                    ch = []
                    hdr = hdr_kind(v)
                    if hdr:
                        ch.append(tonemap_chain(hdr, v.get("color_primaries"), v.get("color_space")))
                    ch += [f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos",
                           f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black", "setsar=1", f"fps={rate}",
                           "format=yuv420p"]
                    parts.append(f"[{i}:{v['index']}]{','.join(ch)}[v{i}]")
                else:
                    parts.append(f"color=c=black:s={w}x{h}:r={rate}:d={d:.3f},setsar=1,format=yuv420p[v{i}]")
                vl.append(f"[v{i}]")
            labels: list[str] = []
            if n_audio:
                if m.ap["mode"] == "mix" and len(picked) > 1:
                    heads = ["".join(f"[{i}:{a['index']}]" for a in picked) + MIX_FILTER.format(n=len(picked)) + ","]
                else:
                    heads = [f"[{i}:{a['index']}]" for a in picked]
                for j in range(n_audio):
                    head = heads[j] if j < len(heads) else f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.3f},"
                    parts.append(f"{head}{MERGE_AUDIO}[a{i}_{j}]")
                    labels.append(f"[a{i}_{j}]")
            al.append(labels)
            i += 1
    ins = "".join((vl[x] if vl else "") + "".join(al[x]) for x in range(i))
    outs = ("[cv]" if vl else "") + "".join(f"[ca{j}]" for j in range(n_audio))
    parts.append(f"{ins}concat=n={i}:v={1 if vl else 0}:a={n_audio}{outs}")
    maps: list[str] = []
    if vl:
        parts.append(f"[cv]{post or 'null'}[vout]")
        maps += ["-map", "[vout]"]
    for j in range(n_audio):
        parts.append(f"[ca{j}]{afilter}[aout{j}]")
        maps += ["-map", f"[aout{j}]"]
    return ["-filter_complex", ";".join(parts)], maps


def merge_copy_problem(sources: list[dict[str, Any]]) -> str:
    """
    Original (stream copy) can only join files that are alike: the same container, video
    codec / profile / size / frame rate / pixel format, and the same sound tracks (codec,
    rate, channels) at the same stream positions. "" when they are; else why not, by name.
    """
    def ext(i: dict[str, Any]) -> str:
        e = str(i.get("ext") or "").lower()
        return COPY_FORMATS.get(e, "matroska")

    def vsig(i: dict[str, Any]) -> tuple | None:
        v = i.get("video")
        if not v:
            return None
        return (v.get("codec"), v.get("profile"), display_size(v), v.get("pix_fmt"),
                _rate_str(v), v.get("index"))

    def asig(i: dict[str, Any]) -> list[tuple]:
        return [(a.get("codec"), a.get("sample_rate"), a.get("channels"), a.get("index"))
                for a in i.get("audio") or []]

    first = sources[0]
    fi, fname = first["info"], first.get("name") or "the first clip"
    for s in sources[1:]:
        i, name = s["info"], s.get("name") or "a clip"
        why = ""
        fv, v = fi.get("video") or {}, i.get("video") or {}
        if bool(fv) != bool(v):
            why = "one has a picture and the other doesn't"
        elif fv and v.get("codec") != fv.get("codec"):
            why = f"{codec_name(v.get('codec'))} video vs {codec_name(fv.get('codec'))}"
        elif fv and display_size(v) != display_size(fv):
            why = "{}×{} vs {}×{}".format(*display_size(v), *display_size(fv))
        elif fv and _rate_str(v) != _rate_str(fv):
            why = f"{_fps_label(float(Fraction(_rate_str(v))))} fps vs {_fps_label(float(Fraction(_rate_str(fv))))} fps"
        elif fv and vsig(i) != vsig(fi):
            why = "the video is encoded differently"
        elif len(i.get("audio") or []) != len(fi.get("audio") or []):
            why = f"{len(i.get('audio') or [])} sound tracks vs {len(fi.get('audio') or [])}"
        elif asig(i) != asig(fi):
            why = "the sound is encoded differently"
        elif ext(i) != ext(fi):
            why = f".{i.get('ext')} vs .{fi.get('ext')}"
        if why:
            return (f"Original (no re-encode) can only merge clips that match exactly: {name} doesn't match "
                    f"{fname} ({why}). Pick another export, which converts them to one size and frame rate.")
    return ""


def plan_merge(sources: list[dict[str, Any]], preset: str, options: dict[str, Any] | None = None,
               keyframes: list[list[float]] | None = None) -> TrimPlan:
    """
    One file from several. sources, in order:
      [{"info": convert.probe(), "segments": [...], "audio": "auto"|..., "name": "clip.mp4"}, ...]
    Each file's segments stay in their order. options as for plan_trim (size_mb, gpu,
    nvenc); Discord ready fits the TOTAL length. keyframes: for Original, one list per
    segment over all files (keyframes_near), to report each cut.
    The output's segments/src_index list every part; the worker gets the files in order.
    Never raises for bad combinations: ok False + why.
    """
    o = dict(options or {})
    if preset not in TRIM_PRESETS:
        return _fail(f"Unknown preset {preset!r}.")
    p = TRIM_PRESETS[preset]
    if not sources:
        return _fail("Nothing to merge.", preset)
    merge: list[MergeSource] = []
    for s in sources:
        info = s.get("info") or {}
        name = str(s.get("name") or "")
        if info.get("kind") not in ("video", "audio"):
            return _fail(f"{name or 'A file'} is neither a video nor a sound file.", preset)
        try:
            segs = clean_segments(s.get("segments"), _f(info.get("duration")))
        except TrimError as e:
            return _fail(f"{name}: {e}" if name else str(e), preset)
        merge.append(MergeSource(info, segs, audio_track_plan(info.get("audio") or [], preset, s.get("audio")), name))
    if sum(len(m.segs) for m in merge) > MAX_MERGE_INPUTS:
        return _fail(f"That's more than {MAX_MERGE_INPUTS} parts in one file. Merge fewer clips or segments.", preset)
    lead = next((m for m in merge if m.info.get("video")), merge[0])
    if p.kind == "video" and preset != "original" and not lead.info.get("video"):
        return _fail("None of these clips has a picture: pick Audio only.", preset)
    segs = [seg for m in merge for seg in m.segs]

    # The sound of the merged file: as many tracks as the clip that keeps the most.
    n_audio = max(_audio_outputs(m.ap) for m in merge)
    ap: dict[str, Any] = {"mode": "none" if n_audio == 0 else "one" if n_audio == 1 else "separate",
                          "tracks": list(range(n_audio)), "labels": [], "note": "", "warning": ""}
    plan = TrimPlan(preset=preset, label=p.label, audio=ap, join=True)
    if n_audio > 1:
        plan.notes.append(f"{n_audio} sound tracks kept separate.")
        if preset in ("fit", "fast_1080", "fast_720", "h264"):
            plan.warnings.append("Discord and most players only play the first track. Pick “Mix all tracks” "
                                 "on the clips with several tracks to hear them all.")
    quiet = [m.name for m in merge if _audio_outputs(m.ap) < n_audio]
    if n_audio and quiet:
        plan.notes.append(f"Silent where a clip has no sound{' (or fewer tracks)' if n_audio > 1 else ''}: "
                          f"{_names(quiet)}.")

    if preset == "original":
        problem = merge_copy_problem([{"info": m.info, "name": m.name} for m in merge])
        if problem:
            return _fail(problem, preset)
        _original_merge(plan, merge, keyframes)
    else:
        out = _encode(plan, lead.info, segs, preset, o, bool(o.get("nvenc")), merge)
        if out is None:
            return plan
        plan.outputs.append(out)
        if p.kind == "video":
            v = lead.info["video"]
            size = (out.args and _size_of(out)) or display_size(v)
            others = [m.name for m in merge if m.info.get("video") and display_size(m.info["video"]) != display_size(v)]
            if others:
                plan.notes.append(f"Clips of another size are fitted into {size[0]}×{size[1]} with black bars "
                                  f"(nothing is stretched): {_names(others)}.")
            if not all(m.info.get("video") for m in merge):
                plan.notes.append("Sound files show a black picture.")
            rate = _merge_rate(out)
            if rate and (any(is_vfr(m.info["video"]) for m in merge if m.info.get("video"))
                         or any(_rate_str(m.info["video"]) != rate for m in merge if m.info.get("video"))):
                plan.notes.append(f"Every clip plays at {_fps_label(float(Fraction(rate)))} fps in the merged video.")
            if any(hdr_kind(m.info.get("video")) for m in merge):
                plan.notes.append("HDR clips are tone-mapped to normal colours (SDR).")
            elif any(is_high_bit_depth(m.info.get("video")) for m in merge if m.info.get("video")):
                plan.notes.append("10-bit video becomes 8-bit, which every player and Discord can show.")
    plan.notes.insert(0, f"{len(merge)} files merged into one, in this order." if len(merge) > 1
                      else f"{len(segs)} segments joined into one file.")
    plan.estimate = sum(x.estimate or 0 for x in plan.outputs) or None
    plan.seconds = round(sum(x.seconds or 0 for x in plan.outputs), 1)
    plan.description = _describe(plan)
    return plan


def _names(names: list[str]) -> str:
    names = [n for n in names if n] or ["some clips"]
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _size_of(out: TrimOutput) -> tuple[int, int] | None:
    """The WxH the merge graph pads to (read back from the plan's own filter)."""
    import re
    g = out.args[out.args.index("-filter_complex") + 1] if "-filter_complex" in out.args else ""
    m = re.search(r"pad=(\d+):(\d+):", g)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _merge_rate(out: TrimOutput) -> str | None:
    import re
    g = out.args[out.args.index("-filter_complex") + 1] if "-filter_complex" in out.args else ""
    m = re.search(r"(?:,fps=|:r=)([0-9/]+)", g)
    return m.group(1) if m else None


def _original_merge(plan: TrimPlan, merge: list[MergeSource], keyframes: list[list[float]] | None) -> None:
    """Stream copy of every part through the concat demuxer (the files already match)."""
    lead = merge[0].info
    ap = merge[0].ap
    ext = str(lead.get("ext") or "mkv").lower()
    ext = ext if ext in COPY_EXTS else "mkv"
    v = lead.get("video")
    maps = (["-map", f"0:{v['index']}"] if v else [])
    if ap["mode"] != "none":
        audio = lead.get("audio") or []
        for k in ap["tracks"]:
            maps += ["-map", f"0:{audio[k]['index']}"]
    fmt = COPY_FORMATS[ext]
    faststart = ["-movflags", "+faststart"] if fmt in ("mp4", "mov", "ipod") else []
    segs = [seg for m in merge for seg in m.segs]
    out = TrimOutput(segments=[[s, e] for s, e in segs], ext=ext, name_in=segs[0][0], name_out=segs[-1][1],
                     concat_copy=True, inputs=[["-f", "concat", "-safe", "0"]],
                     args=[*maps, "-c", "copy", "-avoid_negative_ts", "make_zero", "-map_metadata", "0",
                           *faststart, "-f", fmt],
                     src_index=[k for k, m in enumerate(merge) for _ in m.segs])
    snaps = []
    for n, (s, _e) in enumerate(segs):
        ks = keyframes[n] if keyframes and n < len(keyframes) else None
        snaps.append(keyframe_snap(ks, s) if ks else None)
    out.duration = round(sum(e - (sn["cut"] if sn else s) for (s, e), sn in zip(segs, snaps)), 3)
    out.snap = snaps[0]
    total = 0.0
    for m in merge:
        i = m.info
        rate = (i.get("bit_rate") or 0) / 8 or ((i.get("size") or 0) / max(1.0, i.get("duration") or 1))
        total += rate * sum(e - s for s, e in m.segs)
    out.estimate = int(total) + 50_000 if total else None
    out.seconds = 1.5 + 0.2 * len(segs)
    out.summary = "Copied as it is (instant)."
    plan.outputs.append(out)
    if any(sn and sn["earlier"] > 0.0005 for sn in snaps) or not keyframes:
        plan.warnings.append("Merging with Original: each part starts at the keyframe before its in-point, "
                             "so the joins may show a little extra.")
    plan.notes.append(f"Same container as the originals (.{ext}); no quality change.")


# ---------------------------------------------------------------------------
# Commands (what the worker runs)


def command(out: dict[str, Any], src: str | Path | list[str | Path], dst: str | Path, *,
            passlog: str | Path | None = None, pass_no: int | None = None, retry: bool = False,
            concat_list: str | Path | None = None) -> list[str]:
    """
    The ffmpeg argument list (after the program and its global flags) for one
    pass of a TrimOutput (as a dict: asdict(output) travels to the worker as JSON).
      src                the file, or for a merge the files in order: input i
                         reads src[out["src_index"][i]]
      pass_no 1          two-pass x264, first pass (writes the stats, output to null)
      pass_no 2 / None   the real encode
      retry True         Fit's 90 % plan (used once when the file came out too big)
      concat_list        Original + join: the concat-demuxer list file replaces the source
    """
    args = (out.get("retry") or {}).get("args") if retry else out["args"]
    pass1 = (out.get("retry") or {}).get("pass1") if retry else out.get("pass1")
    if not args:
        raise ValueError("no arguments")
    srcs = list(src) if isinstance(src, (list, tuple)) else [src]
    index = out.get("src_index") or []
    ins: list[str] = []
    for n, pre in enumerate(out["inputs"]):
        if out.get("concat_copy"):
            path = concat_list
        else:
            k = index[n] if n < len(index) else 0
            if not 0 <= k < len(srcs):
                raise ValueError("input points at a missing source")
            path = srcs[k]
        ins += [*pre, "-i", str(path)]
    if pass1 and passlog is None:
        raise ValueError("two-pass needs a passlog")
    if pass_no == 1:
        if not pass1:
            raise ValueError("this output has one pass")
        return [*ins, *pass1, "-pass", "1", "-passlogfile", str(passlog), _null()]
    if pass1:
        return [*ins, *args, "-pass", "2", "-passlogfile", str(passlog), str(dst)]
    return [*ins, *args, str(dst)]


def _null() -> str:
    import os
    return os.devnull


def concat_list_text(src: str | Path | list[str | Path], segments: list[list[float]],
                     src_index: list[int] | None = None) -> str:
    """
    The concat demuxer's list: one entry per segment, with inpoint/outpoint. One file
    (the same file each time), or several (a merge: segment n is in src[src_index[n]]).
    """
    srcs = list(src) if isinstance(src, (list, tuple)) else [src]
    lines = ["ffconcat version 1.0"]
    for n, (s, e) in enumerate(segments):
        k = src_index[n] if src_index and n < len(src_index) else 0
        path = str(srcs[k]).replace("'", "'\\''")
        lines += [f"file '{path}'", f"inpoint {s:.3f}", f"outpoint {e:.3f}"]
    return "\n".join(lines) + "\n"


def output_fields(name: str, out: dict[str, Any] | TrimOutput, preset: str) -> dict[str, str]:
    """Template fields for one output: the Downloader's + {name} (the original's name without extension)."""
    from .paths import filename_timecode
    o = asdict(out) if isinstance(out, TrimOutput) else out
    stem = Path(name).stem
    return {"name": stem, "title": stem, "uploader": "", "platform": "local", "id": "", "date": "",
            "playlist_title": "", "playlist_index": "", "in": filename_timecode(o["name_in"]),
            "out": filename_timecode(o["name_out"]), "ext": o["ext"], "preset": preset, "quality": ""}


DEFAULT_TRIM_TEMPLATE = "{name} (trim {in}-{out}).{ext}"


# ---------------------------------------------------------------------------
# I/O helpers


def keyframes_near(ffprobe: str, path: str | Path, t: float, start_time: float | None = 0.0,
                   window: float = 12.0) -> list[float]:
    """
    Keyframe times (seconds from the file's start) from up to `window` s before
    `t` to 2 s after, read with ffprobe -skip_frame nokey -read_intervals (only
    that part of the file is decoded). Widens once if there's none before t.
    """
    from .tools import run
    base = float(start_time or 0.0)
    for win in (window, 90.0):
        a = max(0.0, t - win)
        r = run([ffprobe, "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
                 "-show_entries", "frame=pts_time,best_effort_timestamp_time", "-of", "json",
                 "-read_intervals", f"{a + base:.3f}%{t + base + 2:.3f}", str(path)], 60)
        try:
            frames = json.loads(r.stdout or "{}").get("frames") or []
        except ValueError:
            frames = []
        ks = []
        for fr in frames:
            x = _f(fr.get("pts_time")) if fr.get("pts_time") not in (None, "N/A") else _f(fr.get("best_effort_timestamp_time"))
            if x is not None:
                ks.append(round(x - base, 3))
        ks = sorted(set(k for k in ks if k >= -0.001))
        if any(k <= t + 0.0005 for k in ks) or a <= 0:
            return [max(0.0, k) for k in ks]
    return [max(0.0, k) for k in ks]
