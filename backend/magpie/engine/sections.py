"""
Download a clip (a section, or the whole video) in one of the output presets.

    result = download_clip(ClipRequest(url, preset="h264_pcm", start=60, end=90, dest=...), tools, settings)

How each case is handled:

  Re-encoding preset + section      ONE ffmpeg pass. yt-dlp (library) picks the
  ("one-pass", the normal case)     formats and gives their URLs + HTTP headers
                                    (+ cookies). Our ffmpeg reads those URLs with
                                    "-ss" before each "-i", cuts with "-t" and
                                    encodes straight to the preset. Frame-accurate,
                                    one encode, and only the needed bytes travel:
                                    HTTP Range requests for files, only the
                                    relevant segments for HLS (Twitch VODs).

  Re-encoding preset, one-pass      yt-dlp "download_ranges" with
  impossible or failed              force_keyframes_at_cuts (exact cut, high-quality
  ("ranges+convert")                intermediate), then our preset encode of that
                                    small file. If yt-dlp can't cut this protocol
                                    either: full download + exact local cut
                                    ("full+cut"; warned, since it fetches everything).

  Re-encoding preset, whole video   yt-dlp downloads the whole thing (resumable,
  ("full+convert")                  with progress), then our preset encode.

  Original preset                   yt-dlp "download_ranges": Fast = keyframe snap
  ("original")                      (no re-encode), Precise = force_keyframes_at_cuts.
                                    Then a stream-copy pass adds title/artist/cover.

  Join into one clip     Several segments of one video, one file. Each part
  (req.segments, 2 or more)         is fetched exactly like a Discord-ready section
                                    (only its bytes, into the near-lossless intermediate;
                                    WAV for the audio presets; yt-dlp download_ranges for
                                    Original), then the Clip Trimmer's merge
                                    (trim_local.plan_merge + engine/trim_run.py) joins
                                    them with the concat filter in the chosen export.
                                    Discord ready fits the TOTAL length. Original joins
                                    with the concat demuxer (stream copy).

  Discord ready ("fit")   The part is fetched first, exactly like above but
                                    into a near-lossless intermediate (the hidden
                                    "intermediate" preset: one pass, H.264 at CRF 12 /
                                    NVENC QP 14 + FLAC, the source's own timing); a whole
                                    video is a plain yt-dlp download (stream copy). Then
                                    the Clip Trimmer's engine fits it: trim_local.fit_size
                                    + two passes, the size checked, one retry at 90 %
                                    (engine/trim_run.py). Never above 1080p, so the
                                    source is fetched at 1080p at most.

Work happens in data/tmp/<job>; only the finished file is moved to the output
folder (auto-numbered, never overwritten).
"""
from __future__ import annotations

import logging
import re
import shutil
import threading
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from yt_dlp.utils import DownloadError, ExtractorError, download_range_func

from .. import config
from . import ffmpeg as ff
from . import metadata, paths, presets
from .download import _progress_adapter
from .platforms import detect_platform, format_timecode
from .tools import Tools, nvenc_available
from .ytdl import (EngineError, FriendlyError, ProgressFn, YtdlLogger, base_options, friendly_error,
                   open_url, seconds_until_available, wait_until_available)

log = logging.getLogger("magpie.sections")


@dataclass
class ClipRequest:
    url: str
    preset: str = "h264"             # see presets.PRESETS (Watch MP4 is the default)
    quality: str = "best"            # best | 2160 | 1440 | 1080 | 720 | 480 (short side)
    start: float | None = None       # seconds; None = from the beginning
    end: float | None = None         # seconds; None = to the end
    trim: str = "precise"            # precise | fast (only changes the Original preset)
    dest: str | None = None          # output folder; default: settings / per-platform folder
    filename_template: str | None = None   # default: settings
    subfolder_template: str | None = None  # default: settings
    embed_thumbnail: bool | None = None    # default: settings ("embed_thumbnail", on)
    job_id: str | None = None        # names the temp folder data/tmp/job-<id>-*, so a killed
                                     # worker's leftovers can be found and removed
    # Batch downloads: template fields the single video's own info
    # doesn't have, e.g. {"playlist_title": "Edits", "playlist_index": "03"}.
    extra_fields: dict[str, str] | None = None
    index_prefix: bool = False       # name the file "03 - <the usual name>" (keeps playlist order in a folder)
    size_mb: float | None = None     # Discord ready ("fit"): the size target in MB (1 MB = 1,000,000 bytes)
    # Join into one clip: 2+ [start, end] parts of this video, joined in this
    # order into one file. start/end above are then ignored (the server sets them to the
    # first in-point and the last out-point, for History).
    segments: list[list[float | None]] | None = None


# The last-resort fallback (whole video + local cut) only for videos up to this long.
MAX_FULL_FALLBACK_SECONDS = 30 * 60

# Template fields a batch may set (everything else comes from the video's info).
EXTRA_FIELDS = ("playlist_title", "playlist_index")


@dataclass
class ClipResult:
    path: Path
    method: str                      # one-pass | ranges+convert | full+convert | full+cut | original
    title: str
    preset: str
    start: float | None
    end: float | None
    seconds: float | None            # length of the output (requested)
    encoder: str | None = None       # video encoder used (dnxhd, h264_nvenc, libx264)
    cover: bool = False
    tags: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)   # source format ids, for the log


def _error(code: str, message: str, detail: str = "") -> EngineError:
    return EngineError(FriendlyError(code, message, detail, False))


def _emit(progress: ProgressFn | None, **ev: Any) -> None:
    if progress:
        progress(ev)


def _resolve_dest(req: ClipRequest, settings: dict[str, Any], platform_id: str) -> Path:
    dest = (req.dest or (settings.get("platform_dirs") or {}).get(platform_id)
            or settings.get("download_dir") or str(config.default_download_dir()))
    p = Path(dest).expanduser()
    if not p.is_absolute():
        raise _error("path", f"The output folder must be a full path (like D:\\Clips), not {dest!r}.")
    return p


def _normalize_section(start: float | None, end: float | None, duration: float | None) -> tuple[float | None, float | None]:
    """Validate in/out points; (None, None) means the whole video."""
    if start is not None and start < 0:
        raise _error("input", "The in-point can't be negative.")
    if duration:
        if start is not None and start >= duration:
            raise _error("input", f"The in-point ({format_timecode(start)}) is after the end of the video "
                                  f"({format_timecode(duration)}).")
        if end is not None and end > duration:
            end = duration
    if end is not None and end <= (start or 0):
        raise _error("input", "The out-point must be after the in-point.")
    if (start or 0) == 0 and (end is None or (duration and end >= duration)):
        return None, None                      # the whole video
    return (start or 0.0), end


def _selected_formats(info: dict[str, Any]) -> list[dict[str, Any]]:
    """The formats yt-dlp chose: [video, audio] for a merge, else the single format (top level)."""
    return list(info.get("requested_formats") or [info])


def _has(fmt: dict[str, Any], kind: str) -> bool | None:
    """True / False / None (unknown) for 'v' or 'a'. yt-dlp: 'none' = absent, None = unknown."""
    codec = fmt.get("vcodec" if kind == "v" else "acodec")
    if codec == "none":
        return False
    return True if codec else None


def download_clip(req: ClipRequest, tools: Tools, settings: dict[str, Any] | None = None,
                  progress: ProgressFn | None = None, cancel: threading.Event | None = None) -> ClipResult:
    settings = settings or config.load_settings()
    if not tools.ffmpeg or not tools.ffprobe:
        raise _error("engine", "FFmpeg was not found. Install MAGPIE again to get it back.")
    preset = presets.get_preset(req.preset)
    if preset.hidden:
        raise _error("input", f"Unknown preset {req.preset!r}.")
    trim = (req.trim or "precise").lower()
    if trim not in ("precise", "fast"):
        raise _error("input", "Trim must be 'precise' or 'fast'.")
    platform = detect_platform(req.url)
    embed = settings.get("embed_thumbnail", True) if req.embed_thumbnail is None else req.embed_thumbnail
    msettings = {**settings, "embed_thumbnail": embed}

    prefix = f"job-{req.job_id}" if req.job_id else "job"
    with paths.job_temp_dir(prefix) as work:
        ylog = YtdlLogger()
        opts = base_options(tools, settings, req.url, ylog)
        # Discord ready never comes out above 1080p: don't fetch more than that.
        quality = presets.FIT_QUALITY if preset.id == "fit" and req.quality in ("best", "2160", "1440") \
            else req.quality
        opts.update(presets.format_options(preset, quality, platform.id))
        opts.update({
            "paths": {"home": str(work), "temp": str(work)},
            "outtmpl": {"default": "source.%(ext)s"},
            "progress_hooks": [_progress_adapter(progress)],
            "overwrites": True,
            "windowsfilenames": False,      # our own sanitizer names the final file
            # Whole downloads that need converting are merged into MKV (holds any codec).
            "merge_output_format": "mp4/mkv" if not preset.reencode else "mkv",
        })
        _emit(progress, stage="prepare", status="running", label="Reading video info")
        try:
            ydl, info = open_url(opts, req.url, settings, download=False)
            with ydl:
                if info.get("_type") in ("playlist", "multi_video"):
                    raise _error("input", "This link is a playlist. Open it as a list to download its videos.")
                if info.get("is_live"):
                    raise EngineError(friendly_error("currently live"))
                if req.segments and len(req.segments) > 1:
                    parts = _join_parts(req.segments, info.get("duration"))
                    return _run_join(ydl, info, req, preset, trim, parts, platform.id, tools,
                                     msettings, work, progress, cancel)
                start, end = _normalize_section(req.start, req.end, info.get("duration"))
                return _run(ydl, info, req, preset, trim, start, end, platform.id, tools,
                            msettings, work, progress, cancel)
        except (DownloadError, ExtractorError) as e:
            raise EngineError(friendly_error(str(e))) from e
        except ff.FFmpegError as e:
            # e.g. "Server returned 403 Forbidden" -> the usual "update the engine" advice
            fe = friendly_error(e.stderr_tail)
            if fe.code == "unknown":
                fe = FriendlyError("ffmpeg", "Converting the video failed (ffmpeg). The details are in the log.",
                                   e.stderr_tail, False)
            raise EngineError(fe) from e
        except paths.PathError as e:
            raise _error("path", str(e)) from e


def _pick_streams(info: dict[str, Any], preset: presets.Preset):
    """(formats, the video format, the audio format) yt-dlp chose, checked against the preset."""
    fmts = _selected_formats(info)
    # Which input carries the picture and which the sound. In a merge
    # (video + audio) yt-dlp lists the video first; the other one is the audio
    # even when its codec is "unknown" (X's HLS audio reports acodec None).
    vfmt = next((f for f in fmts if _has(f, "v") is not False), None) if preset.kind == "video" else None
    others = [f for f in fmts if f is not vfmt] if len(fmts) > 1 else fmts
    afmt = next((f for f in others if _has(f, "a") is True), None) or \
        next((f for f in others if _has(f, "a") is None), None)
    if preset.kind == "video" and vfmt is None:
        raise _error("input", "This link has no video stream. Choose an audio preset instead.")
    if preset.kind == "audio" and afmt is None:
        raise _error("input", "This link has no audio stream.")
    return fmts, vfmt, afmt


def _run(ydl, info, req: ClipRequest, preset: presets.Preset, trim: str, start, end, platform_id: str,
         tools: Tools, settings: dict[str, Any], work: Path, progress, cancel) -> ClipResult:
    fmts, vfmt, afmt = _pick_streams(info, preset)

    duration = info.get("duration")
    if start is None:
        seconds = duration                          # whole video
    elif end is not None:
        seconds = end - start
    else:
        seconds = (duration - start) if duration else None   # "to the end" of unknown length

    # --- output name and folder ---------------------------------------------------
    dest = _resolve_dest(req, settings, platform_id)
    ext = preset.ext or (info.get("ext") if info.get("ext") not in (None, "unknown_video") else "mp4")
    fields = paths.template_fields(info, platform=platform_id, start=start, end=end, ext=ext,
                                   preset=preset.id, quality=str(req.quality))
    for k, v in (req.extra_fields or {}).items():
        if k in EXTRA_FIELDS and isinstance(v, str):
            fields[k] = v[:300]
    template = req.filename_template or settings.get("filename_template") or paths.DEFAULT_FILENAME_TEMPLATE
    if req.index_prefix and fields.get("playlist_index") and "{playlist_index}" not in template:
        template = "{playlist_index} - " + template
    try:
        target = paths.output_path(dest, fields, template,
                                   req.subfolder_template if req.subfolder_template is not None
                                   else settings.get("subfolder_template"))
    except paths.PathError as e:
        raise _error("path", str(e)) from e

    # --- Discord ready: what's fetched first, and the "can't fit" check before fetching ---
    vw, vh = (vfmt or {}).get("width"), (vfmt or {}).get("height")
    fit_mb = None
    make = preset                     # the preset the fetch/encode below produces
    if preset.id == "fit":
        from . import trim_local
        fit_mb = float(req.size_mb or trim_local.FIT_SIZES_MB[0])
        if not trim_local.FIT_MIN_MB <= fit_mb <= trim_local.FIT_MAX_MB:
            raise _error("input", f"Pick a size between {trim_local.FIT_MIN_MB:g} and {trim_local.FIT_MAX_MB:g} MB.")
        if seconds:
            fit = trim_local.fit_size(seconds, fit_mb, {"width": vw, "height": vh, "fps": (vfmt or {}).get("fps") or 60},
                                      1 if afmt is not None else 0)
            if not fit["ok"]:
                raise _error("fit", fit["error"])
        make = presets.PRESETS["original"] if start is None else presets.PRESETS["intermediate"]

    # --- disk space -------------------------------------------------------------
    est = presets.estimate_bytes(make, seconds or 600, vw, vh, (vfmt or {}).get("fps"),
                                 info.get("tbr"), (afmt or {}).get("audio_channels") or 2)
    for folder, label in ((target.folder, "the output folder"), (config.TMP_DIR, "MAGPIE's temp folder")):
        ok, free = paths.check_free_space(folder, est)
        if not ok:
            raise _error("disk", f"Not enough free space for {label} ({_gb(free)} free, the file needs about "
                                 f"{_gb(est)}). Free some space or pick another folder.")

    tags = metadata.tags_from_info(info)
    result = ClipResult(path=target.path, method="", title=str(info.get("title") or ""), preset=preset.id,
                        start=start, end=end, seconds=seconds, tags=tags,
                        formats=[str(f.get("format_id")) for f in fmts])

    # --- cover art ----------------------------------------------------------------
    cover = None
    if preset.cover_art and settings.get("embed_thumbnail", True):
        _emit(progress, stage="prepare", status="running", label="Fetching thumbnail")
        cover = metadata.fetch_cover(ydl, info, tools.ffmpeg, work)
        if cover is None:
            result.warnings.append("Cover art skipped: the thumbnail couldn't be downloaded or converted.")

    # --- produce the file -------------------------------------------------------------
    out = work / f"output.{ext}"
    final_out = out
    if fit_mb is not None:
        out = work / "intermediate.mkv"     # the fetched part; fitted into final_out below
    if fit_mb is not None and start is None:
        out = _ytdlp_download(ydl, info, progress)          # a whole video: stream copy, as served
        result.method = "full"
    elif not make.reencode:
        out = _original(ydl, info, start, end, trim, cover, tags, tools, settings, work, progress, cancel, result)
    elif start is not None and all(ff.can_read(f) for f in fmts):
        try:
            _one_pass(ydl, info, fmts, vfmt, afmt, make, start, seconds, cover, tags, tools, out, progress,
                      cancel, result)
            result.method = "one-pass"
        except ff.FFmpegError as e:
            # e.g. "HTTP error 403 Forbidden": the site refused our direct read of
            # its stream URL. yt-dlp's own downloader (download_ranges) knows each
            # site's quirks; let it fetch the section, then encode that locally.
            log.warning("one-pass failed, falling back to download_ranges: %s", e.stderr_tail)
            out.unlink(missing_ok=True)
            result.warnings.append(one_pass_fallback_warning(e.stderr_tail))
            _ranges_then_convert(ydl, info, make, start, end, cover, tags, tools, out, progress, cancel, result)
    elif start is not None:
        _ranges_then_convert(ydl, info, make, start, end, cover, tags, tools, out, progress, cancel, result)
    else:
        src = _ytdlp_download(ydl, info, progress)
        _convert_local(src, make, None, None, duration, cover, tags, tools, out, progress, cancel, result)
        result.method = "full+convert"

    if fit_mb is not None:
        if not out.is_file() or out.stat().st_size == 0:
            raise _error("engine", "The part couldn't be fetched (no file came out).")
        _fit_local(out, final_out, fit_mb, tags, tools, work, progress, cancel, result)
        out = final_out
        result.method += "+fit"
    if preset.reencode:
        result.cover = cover is not None
    if not out.is_file() or out.stat().st_size == 0:
        raise _error("engine", "ffmpeg produced no output file.")
    if out.suffix.lstrip(".") != ext:       # Original: the real extension is known only now
        target = paths.output_path(dest, {**fields, "ext": out.suffix.lstrip(".")}, template,
                                   req.subfolder_template if req.subfolder_template is not None
                                   else settings.get("subfolder_template"))
    _emit(progress, stage="finalize", status="running", label="Moving into place")
    result.path = paths.move_into_place(out, target)
    _emit(progress, stage="done", status="finished", path=str(result.path))
    return result


def one_pass_fallback_warning(stderr_tail: str) -> str:
    """The note shown on a job whose direct read failed and that used yt-dlp's downloader instead."""
    # ffmpeg says "Server returned 403 Forbidden (access denied)" or "HTTP error 403 Forbidden".
    m = re.search(r"(?:server returned|http error)\s*(\d{3})", stderr_tail or "", re.I)
    why = f"the site refused MAGPIE's direct read (HTTP {m.group(1)})" if m else \
        "MAGPIE's direct read of the stream failed"
    return (f"Downloaded through yt-dlp's own downloader instead: {why}. Same cut, but slower "
            "(one extra encode step).")


def _int_or_none(v: Any) -> int | None:
    try:
        return int(v) if v not in (None, "", "N/A") else None
    except (TypeError, ValueError):
        return None


def _gb(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


# ---------------------------------------------------------------------------
# Discord ready: fit the fetched part with the Clip Trimmer's engine


def _fit_local(src: Path, out: Path, size_mb: float, tags: dict[str, str], tools: Tools, work: Path,
               progress, cancel, result: ClipResult) -> None:
    """
    Plan Discord ready ("fit") on the fetched file, exactly as the Trimmer would for a
    whole clip, and run it (two passes, size check, one retry). The title/artist tags
    are kept; no cover art (it would count against the size).
    """
    from dataclasses import asdict
    from . import convert, trim_local
    from .trim_run import OutputError, run_output
    nvenc = nvenc_available(tools.ffmpeg)
    local = convert.probe(tools.ffprobe, src)
    plan = trim_local.plan_trim(local, [(None, None)], "fit", {"size_mb": size_mb, "audio": "mix", "nvenc": nvenc})
    if not plan.ok or not plan.outputs:
        raise _error("fit", plan.error or "This part can't be made into a Discord-ready file.")
    o = asdict(plan.outputs[0])
    meta = metadata.metadata_args(tags)
    o["args"] = _before_format(o["args"], meta)
    if o.get("retry"):
        o["retry"] = {**o["retry"], "args": _before_format(o["retry"]["args"], meta)}
    result.encoder = "h264_nvenc" if plan.fit and plan.fit.get("encoder") == "nvenc" else "libx264 (two-pass)"
    try:
        result.warnings += run_output(o, src, out, work, tools.ffmpeg, progress, cancel)
    except OutputError as e:
        raise EngineError(FriendlyError("fit", e.message, e.detail, False)) from e
    reason = (plan.fit or {}).get("reason") or ""
    if "so it still looks clean" in reason:       # fit_size lowered the size or frame rate: say so
        result.warnings.append(f"Discord ready: {reason}")


def _before_format(args: list[str], extra: list[str]) -> list[str]:
    """Insert `extra` (e.g. -metadata ...) before the trailing "-f <format>"."""
    if len(args) >= 2 and args[-2] == "-f":
        return [*args[:-2], *extra, *args[-2:]]
    return [*args, *extra]


# ---------------------------------------------------------------------------
# One ffmpeg pass straight from the resolved URLs


def _cover_and_tag_args(preset: presets.Preset, cover_input: int | None, video_streams: int,
                        tags: dict[str, str]) -> tuple[list[str], list[str]]:
    """(-map args, codec/metadata args) for the cover picture and the tags."""
    maps: list[str] = []
    args = metadata.metadata_args(tags) + ["-map_chapters", "-1"]
    if cover_input is not None:
        i = video_streams                        # the cover becomes the next video stream
        maps += ["-map", f"{cover_input}:v:0"]
        args += [f"-c:v:{i}", "copy", f"-disposition:v:{i}", "attached_pic"]
        if preset.id == "mp3":
            args += [f"-metadata:s:v:{i}", "title=Album cover", f"-metadata:s:v:{i}", "comment=Cover (front)"]
    return maps, args


def _encoder_name(preset: presets.Preset, nvenc: bool) -> str | None:
    if preset.kind != "video":
        return None
    if preset.dnxhr:
        return f"dnxhd ({preset.dnxhr.replace('dnxhr_', 'DNxHR ').upper()})"
    return "h264_nvenc" if nvenc else "libx264"


def _one_pass(ydl, info, fmts, vfmt, afmt, preset, start, seconds, cover, tags, tools: Tools, out: Path,
              progress, cancel, result: ClipResult) -> None:
    nvenc = preset.h264 and nvenc_available(tools.ffmpeg)
    args: list[str] = []
    index: dict[int, int] = {}                   # id(fmt) -> ffmpeg input number
    for f in fmts:
        if f is vfmt or f is afmt:
            index[id(f)] = len(index)
            args += ff.input_args(f, ydl.cookiejar.get_cookies_for_url, start, info.get("http_headers"))
    maps: list[str] = []
    if vfmt is not None:
        maps += ["-map", f"{index[id(vfmt)]}:v:0"]
    if afmt is not None:
        maps += ["-map", f"{index[id(afmt)]}:a:0" + ("" if _has(afmt, "a") else "?")]
    cover_input = None
    if cover is not None:
        cover_input = len(index)
        args += ["-i", str(cover)]
    cmaps, cargs = _cover_and_tag_args(preset, cover_input, 1 if vfmt is not None else 0, tags)
    has_audio = afmt is not None
    args += maps + cmaps
    args += ["-t", f"{seconds:.3f}"] if seconds else []
    vf = vfmt or {}
    args += presets.encode_args(preset, nvenc, vfmt is not None, has_audio,
                                width=vf.get("width"), height=vf.get("height"), fps=vf.get("fps"),
                                source_kbps=vf.get("vbr") or vf.get("tbr"))
    args += cargs + [str(out)]
    result.encoder = _encoder_name(preset, nvenc)
    # YouTube's URLs answer 403 until their "available_at" time (a few seconds).
    used = [f for f in (vfmt, afmt) if f is not None]
    if seconds_until_available(used) > 0:
        _emit(progress, stage="prepare", status="running", label="Waiting for the site (a few seconds)")
        wait_until_available(used, cancel)
    if cancel is not None and cancel.is_set():
        raise ff.Cancelled()
    ff.run_ffmpeg(tools.ffmpeg, args, seconds, progress, stage="convert", cancel=cancel,
                  label=f"Downloading + converting ({preset.label})")


# ---------------------------------------------------------------------------
# yt-dlp downloads (whole video, or download_ranges), then a local encode


def _ytdlp_download(ydl, info, progress, ranges: tuple[float, float | None] | None = None,
                    precise: bool = True) -> Path:
    """Let yt-dlp download (optionally only a range). Returns the downloaded file."""
    p = ydl.params
    p.pop("download_ranges", None)
    p["force_keyframes_at_cuts"] = False
    p.pop("external_downloader_args", None)
    if ranges:
        s, e = ranges
        p["download_ranges"] = download_range_func(None, [(s, e if e is not None else float("inf"))])
        if precise:
            p["force_keyframes_at_cuts"] = True
            # yt-dlp re-encodes the cut with ffmpeg's default encoders; ask for
            # high quality (crf applies to libx264 and libvpx-vp9 alike). Audio
            # is re-encoded too: a stream copy would NOT be trimmed to the
            # in-point (it keeps everything from the previous seek point).
            p["external_downloader_args"] = {"ffmpeg_o": [
                "-crf", "16", "-b:v", "0", "-preset", "fast", "-row-mt", "1", "-cpu-used", "4",
                "-deadline", "good", "-b:a", "192k"]}
    _emit(progress, stage="download", status="running", label="Downloading")
    done = ydl.process_ie_result(dict(info), download=True)
    downloads = done.get("requested_downloads") or []
    if not downloads or not downloads[0].get("filepath"):
        raise _error("engine", "yt-dlp produced no file (unexpected engine result).")
    return Path(downloads[0]["filepath"])


def _convert_local(src: Path, preset, start, seconds, duration, cover, tags, tools: Tools, out: Path,
                   progress, cancel, result: ClipResult) -> None:
    """Encode a downloaded file to the preset (with an exact local cut when start is given)."""
    info = ff.probe(tools.ffprobe, src)
    streams = info.get("streams") or []
    has_v = any(s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
                for s in streams)
    has_a = any(s.get("codec_type") == "audio" for s in streams)
    if preset.kind == "video" and not has_v:
        raise _error("input", "The downloaded file has no video stream.")
    if preset.kind == "audio" and not has_a:
        raise _error("input", "The downloaded file has no audio stream.")
    rate = None
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v:   # a local file: measure the source rate precisely (snaps VFR averages to a standard rate)
        rate = presets.cfr_rate(v.get("r_frame_rate"), v.get("avg_frame_rate"))
    nvenc = preset.h264 and nvenc_available(tools.ffmpeg)
    args = (["-ss", f"{start:.3f}"] if start else []) + ["-i", str(src)]
    maps: list[str] = []
    want_v = preset.kind == "video"
    if want_v:
        maps += ["-map", "0:v:0"]
    if has_a:
        maps += ["-map", "0:a:0"]
    cover_input = None
    if cover is not None:
        cover_input = 1
        args += ["-i", str(cover)]
    cmaps, cargs = _cover_and_tag_args(preset, cover_input, 1 if want_v else 0, tags)
    args += maps + cmaps + (["-t", f"{seconds:.3f}"] if seconds else [])
    v_kbps = _int_or_none((v or {}).get("bit_rate") or (info.get("format") or {}).get("bit_rate"))
    args += presets.encode_args(preset, nvenc, want_v, has_a, rate, width=(v or {}).get("width"),
                                height=(v or {}).get("height"), fps=float(rate) if rate else None,
                                source_kbps=v_kbps / 1000 if v_kbps else None)
    args += cargs + [str(out)]
    result.encoder = _encoder_name(preset, nvenc)
    ff.run_ffmpeg(tools.ffmpeg, args, seconds or duration, progress, stage="convert", cancel=cancel,
                  label=f"Converting ({preset.label})")


def _ranges_then_convert(ydl, info, preset, start, end, cover, tags, tools, out, progress, cancel,
                         result: ClipResult) -> None:
    """Fallback for sections: yt-dlp cuts exactly, we encode the small file. Last resort: full + local cut."""
    seconds = (end or info.get("duration") or 0) - start or None
    try:
        src = _ytdlp_download(ydl, info, progress, ranges=(start, end), precise=True)
        _convert_local(src, preset, None, None, seconds, cover, tags, tools, out, progress, cancel, result)
        result.method = "ranges+convert"
        return
    except (DownloadError, ExtractorError, ff.FFmpegError, EngineError) as e:
        duration = info.get("duration")
        if not duration or duration > MAX_FULL_FALLBACK_SECONDS:
            # Never pull a whole long video (a 5-hour Twitch VOD is ~18 GB) for a short clip.
            log.warning("download_ranges failed (%s); the video is too long for a full download", e)
            raise _error("engine", "The site refused both ways of downloading only this section, and the whole "
                                   "video is too long to download for one clip. Try again later, or click "
                                   "\"Update engine\".", str(e)) from e
        log.warning("download_ranges failed (%s); downloading the whole video and cutting locally", e)
    result.warnings.append("This site's stream can't be partially downloaded, so the whole video was "
                           "fetched and cut locally.")
    src = _ytdlp_download(ydl, info, progress)
    _convert_local(src, preset, start, seconds, seconds, cover, tags, tools, out, progress, cancel, result)
    result.method = "full+cut"


# ---------------------------------------------------------------------------
# Original (no re-encode)


def _original(ydl, info, start, end, trim, cover, tags, tools: Tools, settings, work: Path, progress, cancel,
              result: ClipResult) -> Path:
    ranges = (start, end) if start is not None else None
    src = _ytdlp_download(ydl, info, progress, ranges=ranges, precise=(trim == "precise"))
    ext = src.suffix.lstrip(".").lower()
    result.method = "original" + ("" if ranges is None else f" ({trim})")
    if trim == "fast" and ranges:
        result.warnings.append("Fast trim: the clip starts at the nearest keyframe, so it may begin a little "
                               "before the in-point.")
    out = work / f"output.{ext}"
    # Fast trim copies from the keyframe before the in-point, and the audio
    # (e.g. YouTube's webm) may start at an even earlier seek point: the file
    # would open with seconds of sound over no picture. Start it where the
    # picture starts (still a stream copy; sync is unchanged).
    lead = _audio_lead_in(src, tools) if ranges and trim == "fast" else None
    _tag_pass(src, out, presets.PRESETS["original"], cover, tags, tools, settings, progress, cancel, result,
              ["-ss", f"{lead:.3f}"] if lead else [])
    return out


def _audio_lead_in(src: Path, tools: Tools) -> float | None:
    """Where the picture starts, when the sound starts > 0.05 s before it (a fast cut's lead-in); else None."""
    probe = ff.probe(tools.ffprobe, src)
    if not any(s.get("codec_type") == "video" for s in probe.get("streams") or []):
        return None
    v0, a0 = ff.first_pts(tools.ffprobe, src, "v:0"), ff.first_pts(tools.ffprobe, src, "a:0")
    if v0 is not None and a0 is not None and v0 - a0 > 0.05:
        return v0
    return None


def _tag_pass(src: Path, out: Path, preset: presets.Preset, cover, tags, tools: Tools, settings, progress, cancel,
              result: ClipResult, lead_in: list[str] | None = None) -> None:
    """A stream copy of `src` into `out` with our tags, and the cover where the preset and container allow it."""
    ext = out.suffix.lstrip(".").lower()
    probe = ff.probe(tools.ffprobe, src)
    vstreams = sum(1 for s in probe.get("streams") or [] if s.get("codec_type") == "video")
    use_cover = cover is not None and metadata.wants_cover(preset, settings, ext)
    if cover is not None and not use_cover:
        result.warnings.append(f"No cover art: .{ext} files have no standard place for it.")
    args = list(lead_in or []) + ["-i", str(src)]
    maps = ["-map", "0:v?", "-map", "0:a?"]
    extra: list[str] = []
    if use_cover and ext == "mkv":
        # Matroska stores cover art as an attachment named cover.jpg.
        extra += ["-attach", str(cover), "-metadata:s:t:0", "mimetype=image/jpeg",
                  "-metadata:s:t:0", "filename=cover.jpg"]
        cover_maps, cover_args = [], metadata.metadata_args(tags) + ["-map_chapters", "-1"]
    elif use_cover:
        args += ["-i", str(cover)]
        cover_maps, cover_args = _cover_and_tag_args(preset, 1, vstreams, tags)
    else:
        cover_maps, cover_args = _cover_and_tag_args(preset, None, vstreams, tags)
    args += maps + cover_maps + ["-c", "copy"] + cover_args + extra
    if ext in ("mp4", "m4a", "mov"):
        args += ["-movflags", "+faststart"]
    args += [str(out)]
    ff.run_ffmpeg(tools.ffmpeg, args, None, progress, stage="convert", cancel=cancel, label="Adding tags")
    result.cover = use_cover


# ---------------------------------------------------------------------------
# Join into one clip


def _join_parts(segments: Any, duration: float | None) -> list[tuple[float, float]]:
    """The parts of a join, checked: 2..50 [start, end] pairs, each inside the video."""
    from . import trim_local
    if not isinstance(segments, (list, tuple)) or not 2 <= len(segments) <= trim_local.MAX_SEGMENTS:
        raise _error("input", f"Join needs between 2 and {trim_local.MAX_SEGMENTS} segments.")
    parts = []
    for seg in segments:
        try:
            s, e = seg
        except (TypeError, ValueError):
            raise _error("input", "Bad segment.") from None
        s = float(s or 0.0)
        if e is None:
            if not duration:
                raise _error("input", "This video's length is unknown: set an out-point on every segment to join them.")
            e = float(duration)
        e = float(e)
        if s < 0 or (duration and s >= duration):
            raise _error("input", f"An in-point ({format_timecode(s)}) is outside the video.")
        if duration and e > duration:
            e = float(duration)
        if e - s < trim_local.MIN_SEGMENT:
            raise _error("input", "Each segment's out-point must be after its in-point.")
        parts.append((round(s, 3), round(e, 3)))
    return parts


def _run_join(ydl, info, req: ClipRequest, preset: presets.Preset, trim: str, parts: list[tuple[float, float]],
              platform_id: str, tools: Tools, settings: dict[str, Any], work: Path, progress, cancel) -> ClipResult:
    """
    Several segments of one video, joined into one file. Each part is fetched
    as a near-lossless intermediate (WAV for audio presets; yt-dlp's own cut for Original),
    then trim_local.plan_merge + trim_run.run_output join them in the chosen export --
    the same code as the Clip Trimmer's "Merge into one video".
    """
    from dataclasses import asdict
    from . import convert, trim_local
    from .trim_run import OutputError, run_output
    fmts, vfmt, afmt = _pick_streams(info, preset)
    n = len(parts)
    seconds = round(sum(e - s for s, e in parts), 3)

    # --- output name and folder: {in} is the first in-point, {out} the last out-point ----------
    dest = _resolve_dest(req, settings, platform_id)
    ext = preset.ext or (info.get("ext") if info.get("ext") not in (None, "unknown_video") else "mp4")
    fields = paths.template_fields(info, platform=platform_id, start=parts[0][0], end=parts[-1][1], ext=ext,
                                   preset=preset.id, quality=str(req.quality))
    for k, v in (req.extra_fields or {}).items():
        if k in EXTRA_FIELDS and isinstance(v, str):
            fields[k] = v[:300]
    template = req.filename_template or settings.get("filename_template") or paths.DEFAULT_FILENAME_TEMPLATE
    if req.index_prefix and fields.get("playlist_index") and "{playlist_index}" not in template:
        template = "{playlist_index} - " + template
    subfolder = req.subfolder_template if req.subfolder_template is not None else settings.get("subfolder_template")
    try:
        target = paths.output_path(dest, fields, template, subfolder)
    except paths.PathError as e:
        raise _error("path", str(e)) from e

    # --- Discord ready: the TOTAL length must fit, checked before anything is fetched ------------
    vw, vh = (vfmt or {}).get("width"), (vfmt or {}).get("height")
    fit_mb = None
    if preset.id == "fit":
        fit_mb = float(req.size_mb or trim_local.FIT_SIZES_MB[0])
        if not trim_local.FIT_MIN_MB <= fit_mb <= trim_local.FIT_MAX_MB:
            raise _error("input", f"Pick a size between {trim_local.FIT_MIN_MB:g} and {trim_local.FIT_MAX_MB:g} MB.")
        fit = trim_local.fit_size(seconds, fit_mb, {"width": vw, "height": vh, "fps": (vfmt or {}).get("fps") or 60},
                                  1 if afmt is not None else 0)
        if not fit["ok"]:
            raise _error("fit", fit["error"].replace(f"for {trim_local._secs(seconds)}",
                                                     f"for {trim_local._secs(seconds)} (all {n} parts together)"))
    # What each part is fetched as.
    if not preset.reencode:
        make = preset                                         # Original: yt-dlp's own cut
    elif preset.kind == "audio":
        make = presets.PRESETS["wav"]                         # lossless sound only
    else:
        make = presets.PRESETS["intermediate"]                # near-lossless picture + FLAC

    # --- disk space: the parts, then the joined file ---------------------------------------------
    fps = (vfmt or {}).get("fps")
    chans = (afmt or {}).get("audio_channels") or 2
    est_parts = presets.estimate_bytes(make, seconds, vw, vh, fps, info.get("tbr"), chans)
    est_out = (int(fit_mb * 1e6) if fit_mb else
               presets.estimate_bytes(preset, seconds, vw, vh, fps, info.get("tbr"), chans))
    for folder, need, label in ((target.folder, est_out, "the output folder"),
                                (config.TMP_DIR, est_parts + est_out, "MAGPIE's temp folder")):
        ok, free = paths.check_free_space(folder, need)
        if not ok:
            raise _error("disk", f"Not enough free space for {label} ({_gb(free)} free, the file needs about "
                                 f"{_gb(need)}). Free some space or pick another folder.")

    tags = metadata.tags_from_info(info)
    result = ClipResult(path=target.path, method="", title=str(info.get("title") or ""), preset=preset.id,
                        start=parts[0][0], end=parts[-1][1], seconds=seconds, tags=tags,
                        formats=[str(f.get("format_id")) for f in fmts])
    cover = None
    if preset.cover_art and settings.get("embed_thumbnail", True):
        _emit(progress, stage="prepare", status="running", label="Fetching thumbnail")
        cover = metadata.fetch_cover(ydl, info, tools.ffmpeg, work)
        if cover is None:
            result.warnings.append("Cover art skipped: the thumbnail couldn't be downloaded or converted.")

    # --- fetch each part (only its bytes) --------------------------------------------------------
    files: list[Path] = []
    starts: list[float] = []                 # where each part's own picture starts (Original fast cuts)
    methods: list[str] = []
    for k, (s, e) in enumerate(parts):
        if cancel is not None and cancel.is_set():
            raise ff.Cancelled()
        prefix = f"Part {k + 1} of {n}: "

        def part_progress(ev: dict[str, Any], prefix: str = prefix) -> None:
            _emit(progress, **{**ev, "label": prefix + str(ev.get("label") or "")})

        ydl.params["outtmpl"] = {"default": f"part{k}-source.%(ext)s"}   # one file name per part
        sub = ClipResult(path=target.path, method="", title=result.title, preset=make.id, start=s, end=e,
                         seconds=e - s)
        if not make.reencode:
            out = _ytdlp_download(ydl, info, part_progress, ranges=(s, e), precise=(trim == "precise"))
            lead = _audio_lead_in(out, tools) if trim == "fast" else None
            starts.append(lead or 0.0)
            sub.method = f"original ({trim})"
        else:
            out = work / f"part{k}.{make.ext}"
            starts.append(0.0)
            if all(ff.can_read(f) for f in fmts):
                try:
                    _one_pass(ydl, info, fmts, vfmt, afmt, make, s, e - s, None, {}, tools, out, part_progress,
                              cancel, sub)
                    sub.method = "one-pass"
                except ff.FFmpegError as err:
                    log.warning("one-pass failed for part %d, falling back to download_ranges: %s", k + 1,
                                err.stderr_tail)
                    out.unlink(missing_ok=True)
                    if not methods or "ranges" not in methods[-1]:
                        result.warnings.append(one_pass_fallback_warning(err.stderr_tail))
                    _ranges_then_convert(ydl, info, make, s, e, None, {}, tools, out, part_progress, cancel, sub)
            else:
                _ranges_then_convert(ydl, info, make, s, e, None, {}, tools, out, part_progress, cancel, sub)
        if not out.is_file() or out.stat().st_size == 0:
            raise _error("engine", f"Part {k + 1} couldn't be fetched (no file came out).")
        for w in sub.warnings:
            if w not in result.warnings:
                result.warnings.append(w)
        files.append(out)
        methods.append(sub.method)
    if trim == "fast" and not preset.reencode:
        result.warnings.append("Fast trim: each part starts at the nearest keyframe, so the joins may show a "
                               "little extra.")

    # --- join them: the Clip Trimmer's merge -----------------------------------------------------
    nvenc = nvenc_available(tools.ffmpeg)
    sources = []
    for k, f in enumerate(files):
        local = convert.probe(tools.ffprobe, f)
        sources.append({"info": local, "segments": [(starts[k], None)], "name": f"part {k + 1}",
                        "audio": "mix" if preset.kind == "audio" or fit_mb else "auto"})
    opts = {"nvenc": nvenc, **({"size_mb": fit_mb} if fit_mb else {})}
    plan = trim_local.plan_merge(sources, preset.id, opts)
    if not plan.ok or not plan.outputs:
        raise _error("engine", plan.error or "The parts couldn't be joined.")
    o = asdict(plan.outputs[0])
    meta = metadata.metadata_args(tags)
    if preset.reencode:
        o["args"] = _before_format(o["args"], meta)
        if o.get("retry"):
            o["retry"] = {**o["retry"], "args": _before_format(o["retry"]["args"], meta)}
    joined = work / f"joined.{o['ext']}"
    label = f"Joining {n} parts"
    if fit_mb:
        result.encoder = "h264_nvenc" if (plan.fit or {}).get("encoder") == "nvenc" else "libx264 (two-pass)"
    elif preset.reencode:
        result.encoder = _encoder_name(preset, nvenc and preset.h264)
    try:
        result.warnings += run_output(o, [str(f) for f in files], joined, work, tools.ffmpeg, progress, cancel,
                                      copying=not preset.reencode, label=f"{label} ({preset.label})")
    except OutputError as e:
        raise EngineError(FriendlyError("fit" if fit_mb else "ffmpeg", e.message, e.detail, False)) from e
    if fit_mb and "so it still looks clean" in ((plan.fit or {}).get("reason") or ""):
        result.warnings.append(f"Discord ready: {plan.fit['reason']}")

    # Tags (+ cover) for Original; the cover for re-encodes that carry one (never Discord ready).
    out = work / f"output.{o['ext']}"
    if not preset.reencode or (cover is not None and not fit_mb):
        _tag_pass(joined, out, preset, cover, tags, tools, settings, progress, cancel, result)
    else:
        joined.replace(out)
    result.method = f"join {n}: " + ("+".join(sorted(set(methods)))) + f" -> {preset.id}"
    if out.suffix.lstrip(".") != ext:          # Original: the real extension is known only now
        target = paths.output_path(dest, {**fields, "ext": out.suffix.lstrip(".")}, template, subfolder)
    _emit(progress, stage="finalize", status="running", label="Moving into place")
    result.path = paths.move_into_place(out, target)
    _emit(progress, stage="done", status="finished", path=str(result.path))
    return result
