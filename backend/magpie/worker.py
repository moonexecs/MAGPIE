"""
One download job, run as its own process:  python -m magpie.worker

Why a separate process: cancelling kills the whole
process tree (yt-dlp + ffmpeg children) with `taskkill /T`, a crashing
extractor can't take the app down, and an engine update applies to the next job.

Protocol (all JSON, one object per line):
  stdin   first line: the job, e.g. {"job_id": "...", "url": "...", "preset": "h264",
          "quality": "best", "start": 60.0, "end": 90.0, "trim": "precise",
          "dest": "D:\\Clips", "filename_template": "...", "embed_thumbnail": true}
          later lines: "cancel" stops the job politely (the server also kills us).
  stdout  {"event": "progress", "stage": ..., "percent": ..., "label": ...}
          {"event": "result", "path": ..., "method": ..., "warnings": [...], ...}
          {"event": "error", "code": ..., "message": ..., "detail": ..., "suggest_update": ...}
  stderr  log lines (redacted); the server writes them to its log file.

Converter jobs carry "tool": "convert" and the ffmpeg arguments the
server planned (engine/convert.py): {"src", "dest", "name", "input_args", "args",
"duration", "ext"}. The output is written in data/tmp/job-<id>-*, checked, and
moved next to the original (or the chosen folder), never over an existing file.

Trimmer jobs carry "tool": "trim" and one planned output of
engine/trim_local.py: {"src", "dest", "name", "output": {inputs, args, pass1,
retry, limit_bytes, ...}, "preset"}. See run_trim(). A merge of several files
also has "srcs": the files in order (output.src_index points into it).

Image Ripper downloads carry "tool": "ripper" (Design Ripper exports: "design") and a list of cached
images: {"dest", "files": [{"src", "name", "args"?, "input_args"?, "ext"?}]}.
A file without "args" is copied as it is (Save as Original, or already the
right type); with "args" it goes through ffmpeg like a conversion (webp -> PNG,
an SVG drawn by the window -> JPG, ...). Nothing is fetched again. See run_ripper().
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import time
from typing import Any

from pathlib import Path

from . import config
from .engine import tools as toolmod
from .engine.ffmpeg import Cancelled, FFmpegError, run_ffmpeg
from .engine.paths import OutputTarget, PathError, ensure_within, job_temp_dir, move_into_place
from .redact import redact

# Fields of ClipRequest the server may set.
_FIELDS = ("url", "preset", "quality", "start", "end", "trim", "dest", "filename_template",
           "subfolder_template", "embed_thumbnail", "job_id", "extra_fields", "index_prefix",
           "size_mb",                                   # Discord ready's size target
           "segments")                                  # Join these parts into one file


class Protocol:
    """Writes JSON lines to the real stdout. Thread-safe, and throttles progress."""

    def __init__(self, stream):
        self.stream = stream
        self.lock = threading.Lock()
        self._last = 0.0
        self._last_key: tuple = ()

    def send(self, obj: dict[str, Any]) -> None:
        with self.lock:
            self.stream.write(json.dumps(obj, ensure_ascii=True, default=str) + "\n")
            self.stream.flush()

    def progress(self, ev: dict[str, Any]) -> None:
        # At most ~5 updates a second, but never drop a stage change or a finish.
        key = (ev.get("stage"), ev.get("status"), ev.get("label"))
        now = time.monotonic()
        if key == self._last_key and now - self._last < 0.2:
            return
        self._last, self._last_key = now, key
        self.send({"event": "progress", **{k: v for k, v in ev.items() if k != "event"}})


class ConvertError(Exception):
    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message, self.detail = message, detail


def run_convert(job: dict[str, Any], tools, progress, cancel: threading.Event) -> dict[str, Any]:
    """One planned conversion: ffmpeg into the job's temp folder, then into place."""
    if not tools.ffmpeg:
        raise ConvertError("ffmpeg wasn't found. Check the Engine page.")
    src = Path(job["src"])
    if not src.is_file():
        raise ConvertError("The original file isn't there any more (moved or deleted?).")
    dest = Path(job["dest"])
    if not dest.is_absolute():
        raise ConvertError("Bad output folder.")
    name = str(job["name"])
    ensure_within(dest / name, dest)                       # a bare file name, inside the folder
    progress({"stage": "prepare", "status": "running", "percent": None, "label": "Starting"})
    with job_temp_dir(f"job-{job['job_id']}") as tmp:
        out = tmp / f"out.{job.get('ext') or 'bin'}"
        if job.get("mode") == "copy":
            # An SVG the window drew, saved as PNG: the drawing is the result (no ffmpeg pass).
            shutil.copyfile(src, out)
        else:
            args = [*job.get("input_args", []), "-i", str(src), *job["args"], str(out)]
            try:
                run_ffmpeg(tools.ffmpeg, args, duration=job.get("duration"), progress=progress, stage="convert",
                           cancel=cancel, label=job.get("label") or "Converting")
            except FFmpegError as e:
                raise ConvertError("ffmpeg couldn't convert this file.", e.stderr_tail[-1500:]) from e
        if not out.is_file() or out.stat().st_size == 0:
            raise ConvertError("ffmpeg finished but wrote nothing.")
        progress({"stage": "finalize", "status": "running", "percent": None, "label": "Saving"})
        dest.mkdir(parents=True, exist_ok=True)
        final = move_into_place(out, OutputTarget(folder=dest, name=name, root=dest))
    if job.get("src_temp") and src.parent.name.startswith("job-touchup-"):
        shutil.rmtree(src.parent, ignore_errors=True)     # Touch Up's upload (data/tmp/job-touchup-*)
    return {"path": str(final), "method": job.get("mode") or "convert", "warnings": list(job.get("warnings") or [])}


def run_trim(job: dict[str, Any], tools, progress, cancel: threading.Event) -> dict[str, Any]:
    """
    One Clip Trimmer output (engine/trim_local.py planned it): ffmpeg into the job's
    temp folder (two passes for Discord ready's x264), then into place next to the
    original. The passes, the size check and the one retry are engine/trim_run.py
    (shared with the Downloader's Discord-ready downloads).
    """
    from .engine.trim_run import OutputError, run_output
    if not tools.ffmpeg:
        raise ConvertError("ffmpeg wasn't found. Check the Engine page.")
    srcs = [Path(x) for x in (job.get("srcs") or [job["src"]])]
    for src in srcs:
        if not src.is_file():
            raise ConvertError(f"The original file isn't there any more (moved or deleted?): {src.name}")
    dest = Path(job["dest"])
    if not dest.is_absolute():
        raise ConvertError("Bad output folder.")
    name = str(job["name"])
    ensure_within(dest / name, dest)
    out_plan = job["output"]
    warnings = list(job.get("warnings") or [])
    progress({"stage": "prepare", "status": "running", "percent": None, "label": "Starting"})
    with job_temp_dir(f"job-{job['job_id']}") as tmp:
        out = tmp / f"out.{out_plan['ext']}"
        try:
            warnings += run_output(out_plan, [str(x) for x in srcs] if job.get("srcs") else srcs[0], out, tmp,
                                   tools.ffmpeg, progress, cancel, copying=job.get("preset") == "original",
                                   label="Merging" if job.get("srcs") else "Encoding")
        except OutputError as e:
            raise ConvertError(e.message, e.detail) from e
        progress({"stage": "finalize", "status": "running", "percent": None, "label": "Saving"})
        dest.mkdir(parents=True, exist_ok=True)
        final = move_into_place(out, OutputTarget(folder=dest, name=name, root=dest))
    return {"path": str(final), "method": job.get("preset") or "trim", "warnings": warnings}


def run_ripper(job: dict[str, Any], tools, progress, cancel: threading.Event) -> dict[str, Any]:
    """Save a selection of scanned images from the scan cache into the folder, never overwriting.
    Design Ripper exports (tool "design") use it too: their files were written by the server."""
    import shutil
    dest = Path(job["dest"])
    if not dest.is_absolute():
        raise ConvertError("Bad output folder.")
    files = list(job.get("files") or [])
    if not files:
        raise ConvertError("Nothing to save.")
    warnings = list(job.get("warnings") or [])
    saved: list[str] = []
    progress({"stage": "prepare", "status": "running", "percent": 0.0, "label": "Starting"})
    dest.mkdir(parents=True, exist_ok=True)
    with job_temp_dir(f"job-{job['job_id']}") as tmp:
        for i, f in enumerate(files):
            if cancel.is_set():
                raise Cancelled()
            name = str(f["name"])
            ensure_within(dest / name, dest)
            src = Path(f["src"])
            label = f"Saving {i + 1} of {len(files)}"
            progress({"stage": "convert" if f.get("args") else "finalize", "status": "running",
                      "percent": 100.0 * i / len(files), "label": label})
            if not src.is_file():
                warnings.append(f"{name}: the scan was cleared before it could be saved.")
                continue
            out = tmp / f"{i}.{f.get('ext') or name.rpartition('.')[2] or 'bin'}"
            if f.get("args"):
                if not tools.ffmpeg:
                    raise ConvertError("ffmpeg wasn't found. Check the Engine page.")
                try:
                    run_ffmpeg(tools.ffmpeg, [*f.get("input_args", []), "-i", str(src), *f["args"], str(out)],
                               duration=None, progress=lambda ev: None, stage="convert", cancel=cancel,
                               label=label)
                except FFmpegError as e:
                    tail = (e.stderr_tail or "").strip().splitlines()
                    warnings.append(f"{name}: ffmpeg couldn't convert it ({(tail[-1] if tail else 'no details')[:200]}).")
                    continue
                if not out.is_file() or out.stat().st_size == 0:
                    warnings.append(f"{name}: the conversion wrote nothing.")
                    continue
            else:
                shutil.copyfile(src, out)
            final = move_into_place(out, OutputTarget(folder=dest, name=name, root=dest))
            saved.append(str(final))
    if not saved:
        raise ConvertError("No file could be saved." if job.get("tool") == "design" else "No image could be saved.",
                           "; ".join(warnings)[:1500])
    progress({"stage": "finalize", "status": "running", "percent": 100.0, "label": "Saved"})
    if len(saved) < len(files):
        warnings.insert(0, f"Saved {len(saved)} of {len(files)} {'files' if job.get('tool') == 'design' else 'images'}.")
    total = sum(Path(s).stat().st_size for s in saved if Path(s).is_file())
    return {"path": saved[0], "method": job.get("save_as") or "original", "warnings": warnings,
            "saved": len(saved), "folder": str(dest), "size": total}


def main() -> int:
    # Keep stdout for the protocol only: anything else that prints (a library,
    # a stray print) goes to stderr instead.
    proto = Protocol(os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1))
    sys.stdout = sys.stderr
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    line = sys.stdin.readline()
    try:
        job = json.loads(line)
        if job.get("tool") in ("convert", "trim", "ripper", "design", "touchup"):
            req = None
            need = {"convert": ("src", "dest", "name", "args", "job_id"),
                    "trim": ("src", "dest", "name", "output", "job_id"),
                    "ripper": ("dest", "files", "job_id"),
                    "design": ("dest", "files", "job_id"),
                    "touchup": ("src", "dest", "name", "args", "job_id")}[job["tool"]]
            missing = [k for k in need if k not in job]
            if missing:
                raise ValueError(f"missing {missing}")
        else:
            from .engine.sections import ClipRequest          # yt-dlp loads only for downloads
            req = ClipRequest(**{k: job[k] for k in _FIELDS if k in job})
    except (ValueError, TypeError) as e:
        proto.send({"event": "error", "code": "input", "message": "Bad job description.", "detail": str(e),
                    "suggest_update": False})
        return 2

    cancel = threading.Event()

    def watch_stdin() -> None:
        for cmd in sys.stdin:
            if cmd.strip() == "cancel":
                cancel.set()
                return
        cancel.set()          # the server went away: stop too

    threading.Thread(target=watch_stdin, daemon=True).start()

    settings = config.load_settings()
    tools = toolmod.find_tools(settings.get("ffmpeg_path"), settings.get("deno_path"))
    if req is None:
        try:
            run = {"trim": run_trim, "ripper": run_ripper, "design": run_ripper}.get(job.get("tool"), run_convert)
            res = run(job, tools, proto.progress, cancel)
        except Cancelled:
            proto.send({"event": "cancelled"})
            return 3
        except (ConvertError, PathError, OSError) as e:
            what = {"trim": "clip", "ripper": "images", "design": "design files"}.get(job.get("tool"), "converted file")
            msg = e.message if isinstance(e, ConvertError) else f"Couldn't save the {what}."
            detail = e.detail if isinstance(e, ConvertError) else str(e)
            proto.send({"event": "error", "code": job.get("tool"), "message": msg, "detail": redact(detail),
                        "suggest_update": False})
            return 1
        except Exception as e:                   # a bug: report it instead of dying silently
            logging.getLogger("magpie.worker").exception("conversion failed")
            proto.send({"event": "error", "code": "unknown", "message": "Something went wrong inside MAGPIE. "
                        "The details are in the log.", "detail": redact(f"{type(e).__name__}: {e}"),
                        "suggest_update": False})
            return 1
        path = Path(res["path"])
        proto.send({"event": "result", **res, "size": res.get("size", path.stat().st_size if path.exists() else None)})
        return 0
    from .engine.sections import download_clip
    from .engine.ytdl import EngineError
    try:
        r = download_clip(req, tools, settings, progress=proto.progress, cancel=cancel)
    except Cancelled:
        proto.send({"event": "cancelled"})
        return 3
    except EngineError as e:
        proto.send({"event": "error", "code": e.err.code, "message": e.err.message,
                    "detail": e.err.detail, "suggest_update": e.err.suggest_update})
        return 1
    except Exception as e:                       # a bug: report it instead of dying silently
        logging.getLogger("magpie.worker").exception("job failed")
        proto.send({"event": "error", "code": "unknown", "message": "Something went wrong inside MAGPIE. "
                    "The details are in the log.", "detail": redact(f"{type(e).__name__}: {e}"),
                    "suggest_update": False})
        return 1
    size = r.path.stat().st_size if r.path.exists() else None
    proto.send({"event": "result", "path": str(r.path), "method": r.method, "encoder": r.encoder,
                "seconds": r.seconds, "cover": r.cover, "warnings": r.warnings, "size": size})
    return 0


if __name__ == "__main__":
    sys.exit(main())
