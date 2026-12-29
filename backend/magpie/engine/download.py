"""
Full-video / full-audio downloads through yt-dlp.

Section downloads and the Resolve presets build on this
(see sections.py / presets.py).
"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

from yt_dlp.utils import DownloadError, ExtractorError

from .. import config
from .tools import Tools
from .ytdl import EngineError, ProgressFn, base_options, friendly_error, open_url


def _progress_adapter(progress: ProgressFn | None):
    """Convert yt-dlp's progress-hook dicts into our simpler progress events."""

    def hook(d: dict[str, Any]) -> None:
        if not progress:
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        done = d.get("downloaded_bytes") or 0
        progress({
            "stage": "download",
            "status": d.get("status"),                  # downloading | finished | error
            "percent": (100.0 * done / total) if total else None,
            "downloaded_bytes": done,
            "total_bytes": total,
            "speed": d.get("speed"),                    # bytes/s
            "eta": d.get("eta"),                        # seconds
            "fragment": d.get("fragment_index"),
            "fragments": d.get("fragment_count"),
        })

    return hook


def _pp_adapter(progress: ProgressFn | None):
    def hook(d: dict[str, Any]) -> None:
        if progress and d.get("status") == "started":
            progress({"stage": "postprocess", "status": "started", "name": d.get("postprocessor")})

    return hook


def download_full(
    url: str,
    out_dir: str | Path,
    tools: Tools,
    settings: dict[str, Any] | None = None,
    audio_only: bool = False,
    progress: ProgressFn | None = None,
) -> Path:
    """
    Download the whole video (best video + best audio, merged) or the audio as WAV
    (PCM 48 kHz 24-bit). Work happens in data/tmp/<job>; only the finished file
    is moved to out_dir. Returns the final file path.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    job_tmp = config.TMP_DIR / f"job-{uuid.uuid4().hex[:12]}"
    job_tmp.mkdir(parents=True, exist_ok=True)

    opts = base_options(tools, settings, url)
    opts.update({
        "paths": {"home": str(out_dir), "temp": str(job_tmp)},
        "outtmpl": {"default": "%(title).150B [%(id)s].%(ext)s"},
        "progress_hooks": [_progress_adapter(progress)],
        "postprocessor_hooks": [_pp_adapter(progress)],
        "overwrites": False,
    })
    if audio_only:
        opts.update({
            "format": "ba/b",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
            # Force 48 kHz / 24-bit PCM (yt-dlp's default WAV is 16-bit at the source rate).
            "postprocessor_args": {"extractaudio": ["-ar", "48000", "-c:a", "pcm_s24le"]},
        })
    else:
        opts.update({
            "format": "bv*+ba/b",
            # Prefer MP4 when the streams fit in it, otherwise MKV (e.g. VP9/AV1 + Opus).
            "merge_output_format": "mp4/mkv",
        })

    try:
        ydl, info = open_url(opts, url, settings, download=True)
        with ydl:
            downloads = info.get("requested_downloads") or []
            if not downloads or not downloads[0].get("filepath"):
                raise EngineError(friendly_error("No file was produced (unexpected engine result)."))
            return Path(downloads[0]["filepath"])
    except (DownloadError, ExtractorError) as e:
        raise EngineError(friendly_error(str(e))) from e
    finally:
        shutil.rmtree(job_tmp, ignore_errors=True)
