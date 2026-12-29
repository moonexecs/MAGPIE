"""
The download jobs list: a simple queue with a concurrency limit (default 2).

Each job runs in its own worker process (magpie/worker.py), started with
CREATE_NO_WINDOW, and talks JSON lines over its stdout. A thread per running
job reads those lines and publishes the job's new state over SSE.

Cancel = tell the worker, then `taskkill /T /F` its process tree (yt-dlp can't
be interrupted mid-transfer any other way, and /T takes the ffmpeg children
too), then delete its temp folder data/tmp/job-<id>-*.

Batches (batch.py) submit their items here too, one job per segment, and
follow them through add_listener(). The history (history.py) listens the same way.

ETA: estimated per stage from how fast the percentage has moved since the stage
began (rough, but needs nothing from the worker).

Tools: every tool's jobs share this one queue. A job's request says
which tool made it ("tool": downloader | convert | trim | ripper | design | touchup) and its lane: image
conversions are quick, so the "image" lane runs up to IMAGE_CONCURRENCY at once
on top of the normal limit (which downloads and video/audio conversions share).
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import config, packaged
from .engine.tools import NO_WINDOW
from .redact import redact

log = logging.getLogger("magpie.jobs")
wlog = logging.getLogger("magpie.worker")

ACTIVE = ("queued", "running")
IMAGE_CONCURRENCY = 4


@dataclass
class Job:
    id: str
    request: dict[str, Any]                 # what the worker gets (url, preset, start, end, dest, ...)
    title: str = ""
    platform: str = ""
    thumbnail: str | None = None            # a /preview/... URL, for the jobs list
    status: str = "queued"                  # queued | running | done | error | cancelled
    stage: str = ""                         # prepare | download | convert | finalize | done
    label: str = ""
    percent: float | None = None
    speed: str | None = None
    out_bytes: int | None = None
    path: str | None = None
    size: int | None = None
    method: str | None = None
    warnings: list[str] = field(default_factory=list)
    error: dict[str, Any] | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    eta: float | None = None                # seconds left in the current stage (rough)
    stage_started: float | None = None      # when the current stage began (for the ETA)
    batch: str | None = None                # the batch this job belongs to (batch.py), if any
    batch_item: str | None = None
    hidden: bool = False                    # superseded attempt of a batch item (paused/retried): not listed

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        r = d.pop("request")
        d.update({"preset": r.get("preset"), "quality": r.get("quality"), "start": r.get("start"),
                  "end": r.get("end"), "dest": r.get("dest"), "tool": _tool(r),
                  "target_label": r.get("label"), "badge": r.get("badge"), "file_id": r.get("file_id"),
                  "part": r.get("part") or "", "count": r.get("count"), "page_url": r.get("page_url"),
                  "merge": bool(r.get("srcs")), "joined": bool(r.get("segments")) and r.get("tool") is None})
        return d


def _tool(request: dict[str, Any]) -> str:
    return {"convert": "converter", "trim": "trimmer", "ripper": "ripper", "design": "design",
            "touchup": "touchup"}.get(request.get("tool") or "", "downloader")


def worker_python() -> str:
    """python.exe next to the running interpreter (pythonw.exe has no usable stdio of its own)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        return str(exe.with_name("python.exe"))
    return str(exe)


def kill_tree(pid: int) -> None:
    """End a process and all its children (Windows' built-in taskkill)."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                       timeout=30)
    else:  # pragma: no cover - MAGPIE targets Windows
        import os
        import signal
        os.kill(pid, signal.SIGKILL)


def remove_job_temp(job_id: str) -> None:
    for d in config.TMP_DIR.glob(f"job-{job_id}-*"):
        shutil.rmtree(d, ignore_errors=True)


def clean_stale_temp(max_age_hours: float = 1.0) -> None:
    """Remove temp folders left behind by a crash (older than max_age_hours)."""
    cutoff = time.time() - max_age_hours * 3600
    for d in config.TMP_DIR.glob("job-*"):
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


class JobManager:
    def __init__(self, publish: Callable[[dict[str, Any]], None], concurrency: int = 2,
                 command: list[str] | None = None):
        self.publish = publish
        self.concurrency = max(1, int(concurrency))
        # The worker command; tests swap in a fake worker.
        self.command = command or packaged.child_command("magpie.worker")
        self.jobs: dict[str, Job] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._lock = threading.RLock()
        # Called with every changed Job, never while self._lock is held (batch.py relies on that).
        self._listeners: list[Callable[[Job], None]] = []

    # --- public API ------------------------------------------------------------

    def set_concurrency(self, n: int) -> None:
        self.concurrency = max(1, int(n))
        self._pump()

    def add_listener(self, fn: Callable[[Job], None]) -> None:
        self._listeners.append(fn)

    def submit(self, request: dict[str, Any], title: str = "", platform: str = "",
               thumbnail: str | None = None, batch: str | None = None, batch_item: str | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], request=dict(request), title=title, platform=platform,
                  thumbnail=thumbnail, batch=batch, batch_item=batch_item)
        job.request["job_id"] = job.id
        with self._lock:
            self.jobs[job.id] = job
        self._changed(job)
        self._pump()
        return job

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self.jobs.get(job_id)
            if not job or job.status not in ACTIVE:
                return False
            proc = self._procs.get(job_id)
            job.status = "cancelled"
            job.label = "Cancelled"
            job.finished = time.time()
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write("cancel\n")
                    proc.stdin.flush()
            except OSError:
                pass
            kill_tree(proc.pid)
        self._changed(job)
        return True

    def retry(self, job_id: str) -> Job | None:
        """Start a failed or cancelled download again (a new job; the old one leaves the list)."""
        with self._lock:
            old = self.jobs.get(job_id)
            if not old or old.status not in ("error", "cancelled") or old.batch:
                return None
            request = {k: v for k, v in old.request.items() if k != "job_id"}
        job = self.submit(request, title=old.title, platform=old.platform, thumbnail=old.thumbnail)
        self.remove(job_id)
        return job

    def remove(self, job_id: str) -> bool:
        """Remove a finished job from the list (running ones must be cancelled first)."""
        with self._lock:
            job = self.jobs.get(job_id)
            if not job or job.status in ACTIVE:
                return False
            del self.jobs[job_id]
        self.publish({"type": "job_removed", "id": job_id})
        return True

    def hide(self, job_id: str) -> bool:
        """Take a finished job out of the Downloads list but keep it for its batch item."""
        with self._lock:
            job = self.jobs.get(job_id)
            if not job or job.status in ACTIVE:
                return False
            job.hidden = True
        self.publish({"type": "job_removed", "id": job_id})
        return True

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [j.public() for j in sorted(self.jobs.values(), key=lambda j: j.created) if not j.hidden]

    def shutdown(self) -> None:
        """Stop everything (the window was closed)."""
        for job_id in [j.id for j in self.jobs.values() if j.status in ACTIVE]:
            self.cancel(job_id)

    # --- internals ---------------------------------------------------------------

    def _changed(self, job: Job) -> None:
        if not job.hidden:
            self.publish({"type": "job", "job": job.public()})
        for fn in self._listeners:
            try:
                fn(job)
            except Exception:                       # a listener bug must not break the job thread
                log.exception("job listener failed")

    def _pump(self) -> None:
        """Start queued jobs while their lane has room (images: IMAGE_CONCURRENCY, the rest: `concurrency`)."""
        with self._lock:
            running = {"image": 0, "media": 0}
            for j in self.jobs.values():
                if j.status == "running":
                    running[_lane(j)] += 1
            limits = {"image": max(IMAGE_CONCURRENCY, self.concurrency), "media": self.concurrency}
            for job in sorted(self.jobs.values(), key=lambda j: j.created):
                lane = _lane(job)
                if job.status != "queued" or running[lane] >= limits[lane]:
                    continue
                job.status = "running"
                job.label = "Starting"
                running[lane] += 1
                threading.Thread(target=self._run, args=(job,), daemon=True,
                                 name=f"job-{job.id}").start()

    def _run(self, job: Job) -> None:
        self._changed(job)
        try:
            proc = subprocess.Popen(
                self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=NO_WINDOW, text=True, encoding="utf-8", errors="replace",
                cwd=str(config.ROOT),
            )
        except OSError as e:
            self._fail(job, {"code": "engine", "message": "Couldn't start the download worker.",
                             "detail": str(e), "suggest_update": False})
            return
        with self._lock:
            self._procs[job.id] = proc
            cancelled = job.status == "cancelled"
        if cancelled:                       # cancelled while starting
            kill_tree(proc.pid)
        threading.Thread(target=self._pipe_log, args=(proc, job.id), daemon=True).start()
        try:
            assert proc.stdin and proc.stdout
            proc.stdin.write(json.dumps(job.request, ensure_ascii=True) + "\n")
            proc.stdin.flush()
            for line in proc.stdout:
                self._handle(job, line)
        except (OSError, ValueError):
            pass
        finally:
            proc.wait()
            with self._lock:
                self._procs.pop(job.id, None)
                if job.status == "running":     # ended without a result/error line
                    job.status = "error"
                    job.error = job.error or {"code": "engine", "message": "The download worker stopped "
                                              "unexpectedly. The details are in the log.", "detail": "",
                                              "suggest_update": False}
                    job.finished = time.time()
            if job.status in ("cancelled", "error"):
                remove_job_temp(job.id)         # a killed worker can't clean up after itself
            self._changed(job)
            self._pump()

    def _handle(self, job: Job, line: str) -> None:
        try:
            ev = json.loads(line)
        except ValueError:
            wlog.info("[%s] %s", job.id, redact(line.rstrip()))
            return
        with self._lock:
            if job.status == "cancelled":
                return
            kind = ev.get("event")
            if kind == "progress":
                now = time.time()
                stage = ev.get("stage") or job.stage
                if stage != job.stage or job.stage_started is None:
                    job.stage_started, job.eta = now, None
                job.stage = stage
                job.label = ev.get("label") or _stage_label(job.stage)
                job.percent = ev.get("percent")
                job.eta = estimate_eta(job.percent, now - job.stage_started)
                job.speed = _speed_text(ev.get("speed"))
                job.out_bytes = ev.get("out_bytes") or ev.get("downloaded_bytes") or job.out_bytes
            elif kind == "result":
                job.status, job.stage, job.label, job.percent, job.eta = "done", "done", "Done", 100.0, None
                job.path, job.size, job.method = ev.get("path"), ev.get("size"), ev.get("method")
                job.warnings = list(ev.get("warnings") or [])
                job.finished = time.time()
            elif kind == "error":
                job.status, job.label = "error", "Failed"
                job.error = {k: ev.get(k) for k in ("code", "message", "detail", "suggest_update")}
                job.finished = time.time()
            elif kind == "cancelled":
                job.status, job.label = "cancelled", "Cancelled"
                job.finished = time.time()
        self._changed(job)

    def _fail(self, job: Job, err: dict[str, Any]) -> None:
        with self._lock:
            job.status, job.label, job.error, job.finished = "error", "Failed", err, time.time()
        self._changed(job)
        self._pump()

    @staticmethod
    def _pipe_log(proc: subprocess.Popen, job_id: str) -> None:
        assert proc.stderr
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                wlog.info("[%s] %s", job_id, redact(line))


def _lane(job: Job) -> str:
    return "image" if job.request.get("lane") == "image" else "media"


def estimate_eta(percent: float | None, elapsed: float) -> float | None:
    """Seconds left, from the share done so far and the time it took (None while too early to tell)."""
    if percent is None or percent < 2 or percent >= 100 or elapsed < 2:
        return None
    return elapsed * (100.0 - percent) / percent


def _speed_text(speed: Any) -> str | None:
    """ffmpeg says "1.39x"; yt-dlp's own downloader gives bytes per second."""
    if isinstance(speed, (int, float)):
        return f"{speed / 1e6:.1f} MB/s" if speed >= 1e5 else f"{speed / 1e3:.0f} KB/s"
    return speed or None


def _stage_label(stage: str) -> str:
    return {"prepare": "Preparing", "download": "Downloading", "convert": "Converting",
            "finalize": "Finishing", "done": "Done"}.get(stage, stage)
