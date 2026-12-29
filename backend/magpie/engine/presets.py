"""
Output presets: which file MAGPIE writes, and the ffmpeg arguments for it.

Every preset is described by data (container, codecs, what metadata it may
carry) plus small functions that return ffmpeg *argument lists*. Nothing here
builds shell strings and nothing here runs ffmpeg; engine/sections.py does.

  PRESETS              id -> Preset (PUBLIC: the ones the window may ask for)
  PURPOSES             Watch / Discord ready / Audio only / Custom export -> the formats each offers
  format_options()     yt-dlp "format" + "format_sort" for a preset and quality
  video_filter()       the -vf chain for video presets (CFR, even size, pixel format)
  encode_args()        codec arguments (video + audio) for a preset
  fps_rational()       29.97 -> Fraction(30000, 1001), etc.
  cfr_rate()           pick a constant rate from ffprobe's r_frame_rate/avg_frame_rate
  h264_rate()          quality target + bitrate cap for the H.264 presets
  bytes_per_second()   rough output data rate (the UI shows it as size per minute)
  estimate_bytes()     rough output size for the disk-space check and the UI

Why these presets: the first choice is the Purpose.
  Watch (default)   MP4 H.264 + AAC at viewing bitrates: plays everywhere.
  Discord ready     an MP4 under a size (10 / 25 / 50 MB / custom). The part is fetched
                    into a near-lossless intermediate, then fitted by the Clip Trimmer's
                    own engine (trim_local.fit_size + two passes + size check).
  Audio only        WAV / MP3 / M4A.
  Custom export     (tucked away, the user downloads to watch first)
                    Original (no re-encode), and the Resolve formats: Resolve free on
                    Windows decodes H.264 on the CPU, dislikes variable frame rate and
                    sometimes drops AAC audio. So: H.264 + PCM in a .mov (default,
                    small), DNxHR SQ or DNxHR HQ (smooth, big, and Windows itself can't
                    play them). Constant frame rate.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

# ---------------------------------------------------------------------------
# Preset definitions


@dataclass(frozen=True)
class Preset:
    id: str
    label: str           # shown in the UI dropdown
    kind: str            # "video" | "audio"
    ext: str             # output file extension (Original: decided by the source)
    description: str     # one-line explanation for the UI
    reencode: bool       # False only for Original
    cover_art: bool      # may embed the thumbnail as cover art
    h264: bool = False   # H.264 output: prefer H.264 sources at the same resolution
    dnxhr: str = ""      # DNxHR profile ("dnxhr_sq" / "dnxhr_hq"), "" for other presets
    windows_preview: bool = True   # plays in Windows Media Player / Explorer thumbnails
    hidden: bool = False # internal (never offered in the window, never sent by it)


_NO_WINDOWS = "Opens in Resolve, but won't preview in Windows Media Player or Explorer."

PRESETS: dict[str, Preset] = {p.id: p for p in [
    # --- Watch: plays everywhere, sized for viewing -----------------
    Preset("h264", "MP4 (H.264 + AAC)", "video", "mp4",
           "Plays everywhere: Windows, phones, browsers. H.264 + AAC at viewing bitrates, "
           "constant frame rate.",
           reencode=True, cover_art=True, h264=True),
    Preset("original", "Original (no re-encode)", "video", "",
           "Whatever the site serves, copied as-is. Fastest; for archiving. It may not import "
           "into Resolve cleanly (VP9/AV1, variable frame rate, AAC).",
           reencode=False, cover_art=True),
    # --- Edit in Resolve ----------------------------------------------
    Preset("h264_pcm", "H.264 + PCM (.mov)", "video", "mov",
           "Small, plays in Windows too, and imports into Resolve with working audio (PCM 48 kHz "
           "24-bit). Scrubbing is a bit less smooth on long or 4K clips (Resolve free decodes "
           "H.264 on the CPU).",
           reencode=True, cover_art=False, h264=True),
    Preset("dnxhr_sq", "DNxHR SQ (.mov)", "video", "mov",
           "Smooth editing in Resolve, about 2/3 the size of DNxHR HQ. 8-bit 4:2:2, PCM audio. "
           + _NO_WINDOWS,
           reencode=True, cover_art=False, dnxhr="dnxhr_sq", windows_preview=False),
    Preset("dnxhr_hq", "DNxHR HQ (.mov)", "video", "mov",
           "Largest files, highest quality, best for green-screen keying. 8-bit 4:2:2, PCM audio. "
           + _NO_WINDOWS,
           reencode=True, cover_art=False, dnxhr="dnxhr_hq", windows_preview=False),
    # --- Discord ready: the Trimmer's "fit" on the fetched part ------------
    Preset("fit", "Discord ready (MP4)", "video", "mp4",
           "An MP4 that stays under the size you pick, for Discord and chat apps. Only the part you "
           "marked is fetched, then fitted in two passes; the size is checked afterwards.",
           reencode=True, cover_art=False, h264=True),
    # The part Discord ready fetches before fitting it: H.264 at near-lossless quality and
    # FLAC sound in an MKV, the source's own frame rate (never shown or asked for).
    Preset("intermediate", "Discord ready: fetching the part", "video", "mkv",
           "Near-lossless intermediate for Discord ready.",
           reencode=True, cover_art=False, h264=True, hidden=True),
    # --- Audio only (unchanged) ----------------------------------------------------
    Preset("wav", "WAV", "audio", "wav",
           "PCM 48 kHz 24-bit. Best for Resolve / Fairlight.",
           reencode=True, cover_art=False),
    Preset("mp3", "MP3", "audio", "mp3",
           "320 kbps CBR, 48 kHz, always cleanly re-encoded. Small files.",
           reencode=True, cover_art=True),
    Preset("m4a", "M4A (AAC)", "audio", "m4a",
           "AAC 256 kbps, 48 kHz.",
           reencode=True, cover_art=True),
]}

# Old preset names still accepted (CLI, old settings files).
ALIASES = {"resolve": "dnxhr_hq"}

QUALITIES = ("best", "2160", "1440", "1080", "720", "480")

# What the window may ask for (the hidden intermediate is internal).
PUBLIC = tuple(p.id for p in PRESETS.values() if not p.hidden)

# Discord ready never makes more than 1080p (trim_local.FIT_LADDER), so it fetches at most that.
FIT_QUALITY = "1080"


@dataclass(frozen=True)
class Purpose:
    """The first choice in the output panel: what the file is for."""
    id: str
    label: str
    hint: str
    presets: tuple[str, ...]   # formats offered, in order; the first is the default
    default_quality: str


PURPOSES: dict[str, Purpose] = {p.id: p for p in [
    Purpose("watch", "Video", "Plays everywhere (MP4).", ("h264",), "best"),
    Purpose("discord", "Discord ready", "An MP4 under 10 / 25 / 50 MB.", ("fit",), FIT_QUALITY),
    Purpose("audio", "Audio only", "Sound bites, music, Fairlight.", ("wav", "mp3", "m4a"), "best"),
    # Custom export: Edit in Resolve and Original, out of the way. The Resolve
    # formats default to 1080p (short side): 4K is ~4x the size and 1080p is the usual
    # timeline size. Higher qualities can still be picked.
    Purpose("custom", "Custom export…", "Original, and the formats for editing in DaVinci Resolve.",
            ("h264_pcm", "dnxhr_sq", "dnxhr_hq", "original"), "1080"),
]}

AUDIO_RATE = 48000  # every output is 48 kHz (TikTok/Instagram serve 44.1 kHz)


def get_preset(preset_id: str) -> Preset:
    try:
        return PRESETS[ALIASES.get(preset_id, preset_id)]
    except KeyError:
        raise ValueError(f"unknown preset {preset_id!r}; choose one of: {', '.join(PRESETS)}") from None


# ---------------------------------------------------------------------------
# Source selection (yt-dlp "format" and "format_sort")


def format_options(preset: Preset, quality: str = "best", platform_id: str = "") -> dict:
    """
    yt-dlp options that choose the source streams.

    Quality uses the SHORT side of the picture (yt-dlp's "res" sort field is
    min(width, height)), so "1080" means 1080x1920 for a vertical video too.
    "res:1080" means "the largest available, but not above 1080 if possible".
    """
    quality = str(quality or "best").lower().rstrip("p")
    if quality not in QUALITIES:
        raise ValueError(f"unknown quality {quality!r}; choose one of: {', '.join(QUALITIES)}")

    if preset.kind == "audio":
        # TikTok's audio-only format is the *music track*, which can differ from
        # the clip's own sound; take the audio of the muxed video instead.
        fmt = "b" if platform_id == "tiktok" else "ba/b"
        return {"format": fmt}

    # TikTok: the separate audio-only format is the music track (see above), so
    # never merge it in; use the muxed video+audio format.
    fmt = "b/bv*+ba" if platform_id == "tiktok" else "bv*+ba/b"
    res = "res" if quality == "best" else f"res:{quality}"
    # Order matters: resolution, then frame rate, then prefer SDR (our outputs
    # are 8-bit; HDR sources would look washed out), then the codec.
    sort = [res, "fps", "hdr:sdr"]
    if preset.h264:
        # Same resolution/fps available as H.264? Prefer it (cheaper to decode,
        # closest to the output). Never trade resolution for it.
        sort.append("vcodec:h264")
    return {"format": fmt, "format_sort": sort}


# ---------------------------------------------------------------------------
# Frame rates


# Standard rates, so a measured 29.97002997 becomes exactly 30000/1001.
_STANDARD_RATES = [
    Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30),
    Fraction(48), Fraction(50), Fraction(60000, 1001), Fraction(60),
    Fraction(90), Fraction(100), Fraction(120000, 1001), Fraction(120), Fraction(144), Fraction(240),
]


def fps_rational(fps: float | str | Fraction | None, tolerance: float = 0.002) -> Fraction | None:
    """
    Turn a frame rate into an exact fraction.

      29.97 / 29.97003 / "30000/1001" -> 30000/1001
      59.94 -> 60000/1001,  23.976 -> 24000/1001,  30 -> 30,  12.5 -> 25/2

    A rate within `tolerance` (relative) of a standard rate snaps to it; anything
    else is kept as a fraction with a small denominator.
    """
    if fps in (None, "", 0):
        return None
    try:
        f = Fraction(fps) if not isinstance(fps, float) else Fraction(fps).limit_denominator(100000)
    except (ValueError, ZeroDivisionError):
        return None
    if f <= 0:
        return None
    # The CLOSEST standard rate within tolerance (30 and 30000/1001 are only 0.1 % apart).
    best = min(_STANDARD_RATES, key=lambda std: abs(float(f - std)))
    if abs(float(f - best)) <= float(best) * tolerance:
        return best
    return f.limit_denominator(1001)


def cfr_rate(r_frame_rate: str | None, avg_frame_rate: str | None, hint: float | None = None) -> Fraction | None:
    """
    Choose the constant output rate for a source, from ffprobe's two rates.

    - r_frame_rate is ffmpeg's guess of the "real" base rate; for a VFR Twitch
      clip it is 60/1 while avg_frame_rate is 1381/23 (60.04).
    - Prefer whichever of the two is (close to) a standard rate, then the hint
      from yt-dlp's format info.
    """
    candidates = [fps_rational(x) for x in (r_frame_rate, avg_frame_rate, hint)]
    candidates = [c for c in candidates if c and c <= 240]
    for c in candidates:
        if c in _STANDARD_RATES:
            return c
    return candidates[0] if candidates else None


def rate_str(rate: Fraction) -> str:
    """Fraction -> ffmpeg rate argument: 30000/1001, or 30 for whole numbers."""
    return str(rate.numerator) if rate.denominator == 1 else f"{rate.numerator}/{rate.denominator}"


# ---------------------------------------------------------------------------
# ffmpeg arguments


def video_filter(preset: Preset, rate: Fraction | None = None) -> str:
    """
    The -vf chain for re-encoding video presets:

      fps=<rate>     constant frame rate. With rate=None we use ffmpeg's
                     "source_fps": the exact rational rate the decoder reports
                     for the source (e.g. 30000/1001), so the rate never changes.
      scale=...      round odd sizes down to even (4:2:2 / 4:2:0 chroma needs
                     even widths/heights; also keeps Resolve happy). A no-op for
                     normal sizes like 1080x1920 or 1076x1426.
      format=...     8-bit 4:2:2 for DNxHR, 8-bit 4:2:0 for H.264.
    """
    if preset.id == "intermediate":
        # The source's own timing (VFR stays VFR); Discord ready's fit decides the rest.
        return "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    fps = f"fps={rate_str(rate)}" if rate else "fps=source_fps"
    pix = "yuv422p" if preset.dnxhr else "yuv420p"
    return f"{fps},scale=trunc(iw/2)*2:trunc(ih/2)*2,format={pix}"


# H.264 bitrate caps for viewing (Watch), in kbit/s, by the picture's SHORT side
# for 30 fps; 50/60 fps get 1.5x. Close to what the sites themselves stream.
# A plain "cq 19" gave ~37 Mbit/s for a 1440p60 X video: far more than
# anyone needs to watch it.
_WATCH_KBPS = ((480, 2_500), (720, 4_500), (1080, 8_000), (1440, 16_000), (2160, 30_000))
# Edit in Resolve (H.264 + PCM) keeps more detail for grading: 2.5x the viewing cap.
_EDIT_FACTOR = 2.5
# Re-encoding can't add detail the source doesn't have, so the cap is also at
# most this many times the source's own bitrate (when yt-dlp/ffprobe know it).
# Measured: X 1440p60 (source 9.6 Mbit/s) at cq 23 alone came out at 16 Mbit/s.
_SOURCE_FACTOR = {"h264": 1.25, "h264_pcm": 2.0}


def h264_rate(preset: Preset, width: int | None = None, height: int | None = None,
              fps: float | None = None, source_kbps: float | None = None) -> tuple[int, int]:
    """
    (constant-quality target, bitrate cap in kbit/s) for an H.264 preset.

    The encoder aims at a constant quality (NVENC "cq" / x264 "crf") and the cap
    (-maxrate, with a 2x buffer) stops busy scenes from ballooning. Unknown
    sizes count as 1080p30.
    """
    short = min(width or 1920, height or 1080) if (width or height) else 1080
    kbps = next((k for side, k in _WATCH_KBPS if short <= side), _WATCH_KBPS[-1][1])
    if short > 2160:      # beyond 4K: scale with the pixel count
        kbps = int(kbps * (short / 2160) ** 2)
    if (fps or 30) > 31:
        kbps = int(kbps * 1.5)
    quality = 23
    if preset.id == "h264_pcm":
        quality, kbps = 19, int(kbps * _EDIT_FACTOR)
    if source_kbps and source_kbps > 0:
        kbps = min(kbps, max(1000, int(source_kbps * _SOURCE_FACTOR.get(preset.id, 1.25))))
    return quality, kbps


def _h264_args(nvenc: bool, quality: int, maxrate_kbps: int) -> list[str]:
    """H.264 High profile, 8-bit 4:2:0: constant quality, capped at maxrate."""
    cap = ["-maxrate:v:0", f"{maxrate_kbps}k", "-bufsize:v:0", f"{maxrate_kbps * 2}k"]
    if nvenc:
        # NVENC on the GPU. p5 + hq tuning, constant-quality VBR with a cap.
        return ["-c:v:0", "h264_nvenc", "-preset:v:0", "p5", "-tune:v:0", "hq",
                "-rc:v:0", "vbr", "-cq:v:0", str(quality), "-b:v:0", "0", *cap,
                "-profile:v:0", "high", "-g:v:0", "120", "-bf:v:0", "2"]
    # libx264: crf is on a similar scale to NVENC's cq; crf + maxrate = capped CRF.
    return ["-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", str(quality), *cap,
            "-profile:v:0", "high", "-g:v:0", "120"]


def video_codec_args(preset: Preset, nvenc: bool, width: int | None = None, height: int | None = None,
                     fps: float | None = None, source_kbps: float | None = None) -> list[str]:
    """
    Codec arguments for the main video stream. Options are addressed to output
    video stream 0 (":v:0") so they never touch a cover-art stream.
    """
    if preset.id == "intermediate":
        # Near-lossless (it's encoded once more by the fit): constant quality, no cap.
        if nvenc:
            return ["-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-rc:v:0", "constqp", "-qp:v:0", "14",
                    "-profile:v:0", "high", "-g:v:0", "60"]
        return ["-c:v:0", "libx264", "-preset:v:0", "veryfast", "-crf:v:0", "12", "-profile:v:0", "high",
                "-g:v:0", "60"]
    if preset.dnxhr:
        # DNxHR SQ / HQ (8-bit 4:2:2). Resolution-independent, so vertical and odd
        # sizes are fine. CPU-encoded. ffmpeg's .mov muxer writes the standard
        # "AVdh" codec tag for it.
        return ["-c:v:0", "dnxhd", "-profile:v:0", preset.dnxhr]
    if preset.h264:
        return _h264_args(nvenc, *h264_rate(preset, width, height, fps, source_kbps))
    raise ValueError(f"preset {preset.id!r} has no video encoder")


def audio_codec_args(preset: Preset) -> list[str]:
    """Codec arguments for the audio stream (always 48 kHz)."""
    rate = ["-ar", str(AUDIO_RATE)]
    if preset.dnxhr or preset.id in ("h264_pcm", "wav"):
        return ["-c:a", "pcm_s24le", *rate]
    if preset.id == "h264":
        return ["-c:a", "aac", "-b:a", "192k", *rate]
    if preset.id == "intermediate":
        return ["-c:a", "flac", *rate]                     # lossless; the fit makes it AAC
    if preset.id == "m4a":
        return ["-c:a", "aac", "-b:a", "256k", *rate]
    if preset.id == "mp3":
        # libmp3lame with -b:a is constant bit rate. ID3v2.3 is what Windows
        # Explorer reads most reliably.
        return ["-c:a", "libmp3lame", "-b:a", "320k", *rate, "-id3v2_version", "3"]
    raise ValueError(f"preset {preset.id!r} has no audio encoder")


# Resample to 48 kHz with the high-quality SoX resampler. async/first_pts pad or
# trim the start so audio stays locked to the video when the two streams begin
# at slightly different times after seeking.
AUDIO_FILTER = f"aresample={AUDIO_RATE}:resampler=soxr:async=1:first_pts=0"


def container_args(preset: Preset) -> list[str]:
    if preset.id == "h264":
        return ["-movflags", "+faststart"]  # playable while copying / on phones
    if preset.id == "m4a":
        return ["-movflags", "+faststart", "-f", "ipod"]
    if preset.dnxhr or preset.id == "h264_pcm":
        return ["-f", "mov"]
    if preset.id == "wav":
        return ["-f", "wav"]
    if preset.id == "mp3":
        return ["-f", "mp3"]
    if preset.id == "intermediate":
        return ["-f", "matroska"]
    return []


def encode_args(preset: Preset, nvenc: bool, has_video: bool, has_audio: bool,
                rate: Fraction | None = None, width: int | None = None, height: int | None = None,
                fps: float | None = None, source_kbps: float | None = None) -> list[str]:
    """
    All output-side codec arguments for one preset (not the inputs, maps or
    metadata; sections.py adds those). Returns an argument list.
    width/height/fps/source_kbps describe the source video (for the H.264 bitrate cap).
    """
    if not preset.reencode:
        raise ValueError("Original is not re-encoded")
    args: list[str] = []
    if preset.id == "fit":
        raise ValueError("Discord ready is fitted by trim_local, not encoded in one pass")
    if preset.kind == "video" and has_video:
        args += ["-filter:v:0", video_filter(preset, rate),
                 "-fps_mode:v:0", "passthrough" if preset.id == "intermediate" else "cfr"]
        args += video_codec_args(preset, nvenc, width, height, fps, source_kbps)
    if has_audio:
        args += ["-filter:a:0", AUDIO_FILTER, *audio_codec_args(preset)]
    args += container_args(preset)
    return args


# ---------------------------------------------------------------------------
# Size estimates (for the disk-space check and "roughly how big" in the UI)

# Measured: DNxHR HQ 1080p60 ~ 55 MB/s = 440 Mbit/s = 3.5 bits per
# pixel per frame. Avid's tables put SQ at about 2/3 of HQ.
_DNXHR_BPP = {"dnxhr_hq": 3.6, "dnxhr_sq": 2.4}


def bytes_per_second(preset: Preset, width: int | None = None, height: int | None = None,
                     fps: float | None = None, source_kbps: float | None = None,
                     audio_channels: int = 2) -> float:
    """
    Rough output data rate in bytes per second (errs on the large side).
    An unknown frame rate counts as 60 (Twitch clips report none, and are 60 fps:
    assuming 30 halved the DNxHR estimate). Unknown size counts as 1080p.
    """
    w, h, f = (width or 1920), (height or 1080), (fps or 60)
    pcm = 48000 * 3 * max(1, audio_channels) * 8           # 24-bit PCM, bits/s
    if preset.dnxhr:
        bps = w * h * f * _DNXHR_BPP[preset.dnxhr] + pcm
    elif preset.id == "h264_pcm":
        bps = h264_rate(preset, w, h, f, source_kbps)[1] * 1000 + pcm
    elif preset.id in ("h264", "fit"):
        # The cap is the worst case; constant quality usually lands below it.
        # (Discord ready: the UI shows the size target instead.)
        bps = h264_rate(PRESETS["h264"], w, h, f, source_kbps)[1] * 1000 + 192_000
    elif preset.id == "intermediate":
        # Near-lossless: about 3x the editing cap (FLAC ~1 Mbit/s).
        bps = h264_rate(PRESETS["h264_pcm"], w, h, f, None)[1] * 3000 + 1_000_000
    elif preset.id == "original":
        bps = (source_kbps or 8000) * 1000
    elif preset.id == "wav":
        bps = pcm
    elif preset.id == "mp3":
        bps = 320_000
    elif preset.id == "m4a":
        bps = 256_000
    else:
        bps = 10_000_000
    return bps / 8 * 1.1                                      # +10 % for container overhead


def estimate_bytes(preset: Preset, seconds: float, width: int | None = None, height: int | None = None,
                   fps: float | None = None, source_kbps: float | None = None,
                   audio_channels: int = 2) -> int:
    """Rough output size in bytes. Errs on the large side."""
    seconds = max(0.0, float(seconds or 0))
    rate = bytes_per_second(preset, width, height, fps, source_kbps, audio_channels)
    return int(rate * seconds) + 1_000_000                    # +1 MB for headers / cover


# The UI warns above this estimated size.
LARGE_FILE_BYTES = 1_000_000_000


def pick_variant(variants: list[dict], quality: str) -> dict | None:
    """
    The source variant yt-dlp would most likely choose for a quality (mirrors
    format_sort "res:N" then "fps"): the largest short side <= N, else the
    smallest available; the highest frame rate among those.
    """
    vs = [v for v in variants if v.get("p")]
    if not vs:
        return None
    q = str(quality or "best").rstrip("p")
    if q != "best":
        cap = int(q)
        under = [v for v in vs if v["p"] <= cap]
        vs = under or [min(vs, key=lambda v: v["p"])]
    top = max(v["p"] for v in vs)
    return max((v for v in vs if v["p"] == top), key=lambda v: v.get("fps") or 0)
