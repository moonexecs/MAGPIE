"""
Running ffmpeg for MAGPIE: input arguments for yt-dlp-resolved streams,
progress reporting, cancel, and redacted command logging.

  READABLE_PROTOCOLS    yt-dlp protocols our own ffmpeg can read directly
  input_args()          -headers / -cookies / -ss / -i for one resolved format
  run_ffmpeg()          run with "-progress pipe:1", report percent, support cancel
  probe()               ffprobe a file (JSON)
  redact_args()         the command line with header/cookie values hidden, for logs

The input-argument code mirrors yt-dlp's own FFmpegFD downloader
(yt_dlp/downloader/external.py), which is what yt-dlp itself uses for
--download-sections: the same headers, the same cookie format.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
from collections import deque
from pathlib import Path
from typing import Any, Callable

from ..redact import redact
from .tools import NO_WINDOW, run

log = logging.getLogger("magpie.ffmpeg")

# Protocols ffmpeg reads natively with input seeking. For plain HTTP(S) files
# ffmpeg seeks with HTTP Range requests; for HLS (m3u8) it only fetches the
# segments that cover the wanted time.
READABLE_PROTOCOLS = {"http", "https", "m3u8", "m3u8_native"}

# Size of each ranged HTTP request for throttled sites (see input_args).
# Small enough not to over-fetch much for a short cut, big enough to be fast.
REQUEST_SIZE = 2 * 1024 * 1024


class FFmpegError(RuntimeError):
    def __init__(self, message: str, stderr_tail: str = "", returncode: int | None = None):
        super().__init__(message)
        self.stderr_tail = stderr_tail
        self.returncode = returncode


class Cancelled(Exception):
    """The job was cancelled; temp files are cleaned up by the caller."""


def can_read(fmt: dict[str, Any]) -> bool:
    """True if our ffmpeg can read this yt-dlp format straight from its URL."""
    proto = (fmt.get("protocol") or "").split("+")[0]
    url = fmt.get("url") or ""
    return proto in READABLE_PROTOCOLS and bool(re.match(r"https?://", url)) and not fmt.get("is_live")


def input_args(fmt: dict[str, Any], cookie_header_for: Callable[[str], list] | None = None,
               start: float | None = None, info_headers: dict[str, str] | None = None) -> list[str]:
    """
    Arguments for one input stream resolved by yt-dlp:

      -cookies   cookies yt-dlp holds for that URL (only if the user enabled a login)
      -headers   the HTTP headers yt-dlp says the site needs (User-Agent, Referer ...)
      -ss START  input seeking: jump straight to the in-point. Combined with
                 re-encoding this is frame-accurate (ffmpeg decodes from the
                 previous keyframe and drops frames until START).
      -i URL
    """
    url = fmt["url"]
    args: list[str] = []
    if cookie_header_for:
        cookies = cookie_header_for(url)
        if cookies:
            args += ["-cookies", "".join(
                f"{c.name}={c.value}; path={c.path}; domain={c.domain};\r\n" for c in cookies)]
    headers = fmt.get("http_headers") or info_headers
    if headers:
        # The trailing CRLF after each header is what ffmpeg expects.
        args += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    # Plain HTTP(S) files: reconnect on dropped connections (an http-protocol
    # option; the HLS demuxer would reject it, and handles retries itself).
    if (fmt.get("protocol") or "") in ("http", "https"):
        args += ["-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "5"]
        # Some sites (YouTube) throttle open-ended "Range: bytes=N-" requests to
        # about playback speed. yt-dlp marks those formats with http_chunk_size
        # and downloads them in fixed-size ranges; ffmpeg can do the same with
        # request_size. Measured on a 30 s YouTube cut: 16-21 s -> 1-2 s.
        chunk = (fmt.get("downloader_options") or {}).get("http_chunk_size")
        if chunk:
            args += ["-request_size", str(min(int(chunk), REQUEST_SIZE)),
                     "-initial_request_size", str(64 * 1024)]
    if start:
        args += ["-ss", f"{start:.3f}"]
    # Some extractors need extra ffmpeg input options (yt-dlp's downloader_options).
    extra = (fmt.get("downloader_options") or {}).get("ffmpeg_args") or []
    args += [str(a) for a in extra]
    args += ["-i", url]
    return args


def redact_args(args: list[str]) -> str:
    """The command line for logs: header/cookie values hidden, URLs' query strings removed."""
    out: list[str] = []
    hide_next = False
    for a in args:
        if hide_next:
            out.append("<redacted>")
            hide_next = False
            continue
        if a in ("-headers", "-cookies"):
            hide_next = True
        out.append(a)
    return redact(" ".join(out))


ProgressCb = Callable[[dict[str, Any]], None]


def run_ffmpeg(ffmpeg: str, args: list[str], duration: float | None = None,
               progress: ProgressCb | None = None, stage: str = "convert",
               cancel: threading.Event | None = None, label: str | None = None) -> None:
    """
    Run ffmpeg with `args` (everything after the program name) and report
    progress from "-progress pipe:1" as {"stage", "status", "percent", ...}.

    Raises FFmpegError on failure and Cancelled if `cancel` gets set.
    """
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "warning",
           "-progress", "pipe:1", "-nostats", *args]
    log.debug("ffmpeg: %s", redact_args(cmd))
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=NO_WINDOW, text=True, encoding="utf-8", errors="replace",
    )
    tail: deque[str] = deque(maxlen=40)

    def read_stderr() -> None:
        assert proc.stderr
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                tail.append(line)
                log.debug("ffmpeg: %s", redact(line))

    t = threading.Thread(target=read_stderr, daemon=True)
    t.start()

    block: dict[str, str] = {}
    try:
        assert proc.stdout
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise Cancelled()
            key, _, value = line.strip().partition("=")
            if not key:
                continue
            block[key] = value
            if key != "progress":
                continue
            # One progress block is complete.
            out_us = _int(block.get("out_time_us")) or _int(block.get("out_time_ms"))
            seconds = out_us / 1e6 if out_us else 0.0
            if progress:
                progress({
                    "stage": stage,
                    "label": label,
                    "status": "finished" if value == "end" else "running",
                    "percent": min(100.0, 100.0 * seconds / duration) if duration else None,
                    "out_seconds": seconds,
                    "out_bytes": _int(block.get("total_size")),
                    "speed": block.get("speed"),
                    "fps": block.get("fps"),
                })
            block = {}
        proc.wait()
    except BaseException:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        raise
    finally:
        t.join(timeout=5)
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        msg = "\n".join(tail)
        raise FFmpegError(f"ffmpeg failed (exit code {proc.returncode})", redact(msg), proc.returncode)


def _int(v: str | None) -> int:
    try:
        return int(v) if v not in (None, "", "N/A") else 0
    except ValueError:
        return 0


def probe(ffprobe: str, path: str | Path) -> dict[str, Any]:
    r = run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 120)
    try:
        return json.loads(r.stdout or "{}")
    except ValueError:
        return {}


def first_pts(ffprobe: str, path: str | Path, selector: str) -> float | None:
    """Earliest timestamp (s) among the first packets of stream `selector` ("v:0", "a:0")."""
    r = run([ffprobe, "-v", "error", "-select_streams", selector, "-read_intervals", "%+#12",
             "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)], 60)
    times = []
    for line in (r.stdout or "").split():
        try:
            times.append(float(line.strip(",")))
        except ValueError:
            continue
    return min(times) if times else None


def convert_image_to_jpeg(ffmpeg: str, src: Path, dst: Path, max_side: int = 1920) -> bool:
    """Thumbnail (WebP/PNG/JPEG) -> baseline JPEG for cover art. Returns success."""
    vf = f"scale='min({max_side},iw)':'min({max_side},ih)':force_original_aspect_ratio=decrease"
    try:
        r = run([ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-i", str(src),
                 "-frames:v", "1", "-vf", vf, "-pix_fmt", "yuvj420p", "-q:v", "2", "-f", "image2",
                 "-c:v", "mjpeg", str(dst)], timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and dst.is_file() and dst.stat().st_size > 0
