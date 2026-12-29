"""
Batch downloads: a playlist selection or a pasted list of links, downloaded
politely one item after another.

A Batch holds BatchItems. Each item becomes one job per segment in the normal
JobManager (jobs.py), so batch downloads use the same worker processes,
progress, cancel and Downloads panel as single downloads.

Politeness (settings, read live):
  concurrency            at most this many batch items run at once (default 2)
  batch_delay_seconds    a new item starts at least this long after the last
                         item started or finished (default 3 s)
  YouTube items never run more than YOUTUBE_MAX_PARALLEL at a time, whatever
  the concurrency (YouTube bot-blocked this connection once already).

Item states:
  waiting   -> running -> done | failed | cancelled
  waiting   -> skipped            (already in the archive, setting use_archive)
  waiting   -> paused -> waiting  (pause / resume an item)
  running   -> paused             (pausing a running item stops it and re-queues it, held)
  failed | cancelled -> waiting   (retry)

Batch states:
  running   items start as slots free up
  paused    no new items start; running ones finish (pause = stop starting new items)
  cancelled every unfinished item was cancelled
  done      every item reached done / skipped / failed / cancelled

Threading: job updates arrive from job threads (JobManager listeners); one
dispatcher thread starts items. JobManager never calls listeners while it holds
its own lock, and this module calls JobManager.cancel() only outside its lock,
so the two locks can't deadlock.
"""
from __future__ import annotations

import itertools
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .jobs import Job, JobManager

log = logging.getLogger("magpie.batch")

YOUTUBE_MAX_PARALLEL = 2
FINAL = ("done", "skipped", "failed", "cancelled")
JOB_FINAL = ("done", "error", "cancelled")


@dataclass
class BatchItem:
    id: str
    index: int                              # playlist position / position in the pasted list
    url: str
    title: str
    platform: str
    request: dict[str, Any]                 # the job request without start/end (preset, dest, ...)
    segments: list[dict[str, Any]]          # [{"start", "end", "done"}]; one full-video segment by default
    custom_trim: bool = False               # the user set in/out for this item (never skipped by the archive)
    uploader: str | None = None
    duration: float | None = None
    thumbnail: str | None = None            # /preview/... path (only shown as an image)
    archive_key: str | None = None
    status: str = "waiting"
    reason: str = ""                        # plain English, for skipped / failed items
    error: dict[str, Any] | None = None
    percent: float | None = None
    label: str = ""
    job_ids: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    pausing: bool = False                   # a running item being stopped by "pause"

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id, "index": self.index, "url": self.url, "title": self.title,
            "platform": self.platform, "uploader": self.uploader, "duration": self.duration,
            "thumbnail": self.thumbnail, "status": self.status, "reason": self.reason, "error": self.error,
            "percent": self.percent, "label": self.label, "job_ids": list(self.job_ids),
            "paths": list(self.paths), "warnings": list(self.warnings), "custom_trim": self.custom_trim,
            "preset": self.request.get("preset"), "quality": self.request.get("quality"),
            "segments": [{"start": s.get("start"), "end": s.get("end")} for s in self.segments],
        }


@dataclass
class Batch:
    id: str
    title: str
    kind: str                               # playlist | multi
    items: list[BatchItem]
    dest: str
    options: dict[str, Any] = field(default_factory=dict)
    status: str = "running"
    created: float = field(default_factory=time.time)
    finished: float | None = None

    def counts(self) -> dict[str, int]:
        c = {k: 0 for k in ("waiting", "running", "paused", "done", "skipped", "failed", "cancelled")}
        for it in self.items:
            c[it.status] = c.get(it.status, 0) + 1
        c["total"] = len(self.items)
        return c

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "kind": self.kind, "status": self.status,
                "dest": self.dest, "options": dict(self.options), "created": self.created,
                "finished": self.finished, "counts": self.counts(),
                "items": [it.public() for it in self.items]}


def failed_list_text(batch: Batch) -> str:
    """The "Export failed list" file: one failed link per line, with the reason."""
    failed = [it for it in batch.items if it.status == "failed"]
    lines = [f"MAGPIE: failed downloads from \"{batch.title}\"",
             f"Exported {time.strftime('%Y-%m-%d %H:%M')}, {len(failed)} of {len(batch.items)} items failed.", ""]
    for it in failed:
        lines.append(it.url)
        if it.title and it.title != it.url:     # a link that never resolved has its URL as title
            lines.append(f"    {it.index:>3}. {it.title}")
        lines.append(f"    Reason: {it.reason or 'unknown'}")
        lines.append("")
    return "\r\n".join(lines)


class BatchManager:
    def __init__(self, jobs: JobManager, publish: Callable[[dict[str, Any]], None],
                 settings: dict[str, Any], archive=None, clock: Callable[[], float] = time.monotonic,
                 autostart: bool = True, on_change: Callable[[dict[str, Any]], None] | None = None):
        self.jobs = jobs
        self.publish = publish
        self.settings = settings                 # the live settings dict (shared with the app)
        self.archive = archive
        self.clock = clock
        self.batches: dict[str, Batch] = {}
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._last_activity = -1e9               # last item start/finish (clock time)
        self._ids = itertools.count(1)
        self._stopped = False
        self._thread: threading.Thread | None = None
        self._autostart = autostart              # tests drive dispatch() themselves
        # Called with a batch snapshot whenever it changes (history.py saves it). Never under our lock.
        self.on_change = on_change
        jobs.add_listener(self._on_job)

    # --- settings ----------------------------------------------------------------

    @property
    def concurrency(self) -> int:
        try:
            return max(1, min(8, int(self.settings.get("concurrency") or 2)))
        except (TypeError, ValueError):
            return 2

    @property
    def delay(self) -> float:
        try:
            return max(0.0, min(600.0, float(self.settings.get("batch_delay_seconds", 3))))
        except (TypeError, ValueError):
            return 3.0

    # --- creating --------------------------------------------------------------------

    def create(self, title: str, kind: str, dest: str, items: list[dict[str, Any]],
               options: dict[str, Any] | None = None) -> Batch:
        """
        items: [{"url", "index", "title", "platform", "request": {...}, "segments": [...],
                 "custom_trim", "uploader", "duration", "thumbnail", "archive_key"}]
        """
        use_archive = bool(self.settings.get("use_archive", True)) and self.archive is not None
        made = []
        for spec in items:
            segs = [{"start": s.get("start"), "end": s.get("end"), "done": False}
                    for s in (spec.get("segments") or [{"start": None, "end": None}])]
            it = BatchItem(id=f"i{next(self._ids)}", index=int(spec.get("index") or len(made) + 1),
                           url=spec["url"], title=spec.get("title") or spec["url"],
                           platform=spec.get("platform") or "other", request=dict(spec["request"]),
                           segments=segs, custom_trim=bool(spec.get("custom_trim")),
                           uploader=spec.get("uploader"), duration=spec.get("duration"),
                           thumbnail=spec.get("thumbnail"), archive_key=spec.get("archive_key"))
            if use_archive and it.archive_key and not it.custom_trim and it.archive_key in self.archive:
                it.status, it.reason, it.label = "skipped", "Already downloaded (in the archive)", "Skipped"
            made.append(it)
        batch = Batch(id=uuid.uuid4().hex[:10], title=title, kind=kind, items=made, dest=dest,
                      options=dict(options or {}))
        with self._lock:
            self.batches[batch.id] = batch
            self._check_finished(batch)
            self._ensure_thread()
            self._wake.notify_all()
        self._publish(batch)
        return batch

    def get(self, batch_id: str) -> Batch | None:
        return self.batches.get(batch_id)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [b.public() for b in sorted(self.batches.values(), key=lambda b: b.created)]

    # --- batch controls ---------------------------------------------------------------

    def pause(self, batch_id: str) -> bool:
        """Stop starting new items (running ones finish)."""
        with self._lock:
            b = self.batches.get(batch_id)
            if not b or b.status != "running":
                return False
            b.status = "paused"
        self._publish(b)
        return True

    def resume(self, batch_id: str) -> bool:
        with self._lock:
            b = self.batches.get(batch_id)
            if not b or b.status != "paused":
                return False
            b.status = "running"
            self._check_finished(b)
            self._wake.notify_all()
        self._publish(b)
        return True

    def cancel(self, batch_id: str) -> bool:
        """Cancel every unfinished item (running ones are stopped)."""
        to_cancel: list[str] = []
        with self._lock:
            b = self.batches.get(batch_id)
            if not b or b.status in ("cancelled", "done"):
                return False
            b.status = "cancelled"
            b.finished = time.time()
            for it in b.items:
                if it.status in ("waiting", "paused"):
                    it.status, it.label, it.percent = "cancelled", "Cancelled", None
                elif it.status == "running":
                    it.pausing = False
                    to_cancel += self._active_jobs(it)
        for jid in to_cancel:
            self.jobs.cancel(jid)
        self._publish(b)
        return True

    def retry_failed(self, batch_id: str) -> int:
        with self._lock:
            b = self.batches.get(batch_id)
            if not b:
                return 0
            ids = [it.id for it in b.items if it.status == "failed"]
        return sum(1 for iid in ids if self.item_action(batch_id, iid, "retry"))

    def remove(self, batch_id: str) -> bool:
        """Forget a finished batch (its finished jobs stay in the Downloads list)."""
        with self._lock:
            b = self.batches.get(batch_id)
            if not b or b.status not in ("done", "cancelled") or any(it.status == "running" for it in b.items):
                return False
            del self.batches[batch_id]
        self.publish({"type": "batch_removed", "id": batch_id})
        return True

    # --- item controls ------------------------------------------------------------------

    def item_action(self, batch_id: str, item_id: str, action: str) -> bool:
        to_cancel: list[str] = []
        with self._lock:
            b = self.batches.get(batch_id)
            it = next((i for i in b.items if i.id == item_id), None) if b else None
            if not b or not it:
                return False
            if action == "pause":
                if it.status == "waiting":
                    it.status, it.label = "paused", "Paused"
                elif it.status == "running":
                    it.pausing = True             # the job listener turns "cancelled" into "paused"
                    it.label = "Pausing"
                    to_cancel = self._active_jobs(it)
                else:
                    return False
            elif action == "resume":
                if it.status != "paused":
                    return False
                it.status, it.label = "waiting", ""
                self._reopen(b)
            elif action == "cancel":
                if it.status in ("waiting", "paused"):
                    it.status, it.label = "cancelled", "Cancelled"
                elif it.status == "running":
                    it.pausing = False
                    to_cancel = self._active_jobs(it)
                else:
                    return False
            elif action == "retry":
                if it.status not in ("failed", "cancelled"):
                    return False
                self._hide_jobs(it)
                it.status, it.label, it.reason, it.error, it.percent = "waiting", "", "", None, None
                self._reopen(b)
            else:
                return False
            self._check_finished(b)
            self._wake.notify_all()
        for jid in to_cancel:
            self.jobs.cancel(jid)
        self._publish(b)
        return True

    def shutdown(self) -> None:
        with self._lock:
            self._stopped = True
            self._wake.notify_all()

    # --- internals ---------------------------------------------------------------------

    def _reopen(self, b: Batch) -> None:
        """A retried/resumed item in a finished batch makes the batch run again."""
        if b.status in ("done", "cancelled"):
            b.status, b.finished = "running", None

    def _active_jobs(self, it: BatchItem) -> list[str]:
        out = []
        for jid in it.job_ids:
            j = self.jobs.get(jid)
            if j and j.status in ("queued", "running"):
                out.append(jid)
        return out

    def _hide_jobs(self, it: BatchItem) -> None:
        """Jobs of an earlier attempt that didn't finish leave the Downloads list."""
        for jid in it.job_ids:
            j = self.jobs.get(jid)
            if j and j.status != "done":
                self.jobs.hide(jid)
        it.job_ids = [jid for jid in it.job_ids if (j := self.jobs.get(jid)) and j.status == "done"]

    def _ensure_thread(self) -> None:
        if not self._autostart:
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True, name="batch-dispatch")
            self._thread.start()

    def _loop(self) -> None:
        with self._lock:
            while not self._stopped:
                wait = self.dispatch()
                self._wake.wait(timeout=wait)

    def dispatch(self) -> float | None:
        """
        Start items while slots are free and the delay has passed. Returns how
        long to wait before trying again (None = until something changes).
        Called by the dispatcher thread (and directly by tests).
        """
        started: list[tuple[Batch, BatchItem]] = []
        wait: float | None = None
        with self._lock:
            running = [it for b in self.batches.values() for it in b.items if it.status == "running"]
            youtube = sum(1 for it in running if it.platform == "youtube")
            free = self.concurrency - len(running)
            for b in sorted(self.batches.values(), key=lambda x: x.created):
                if b.status != "running":
                    continue
                for it in b.items:
                    if free <= 0:
                        break
                    if it.status != "waiting":
                        continue
                    if it.platform == "youtube" and youtube >= YOUTUBE_MAX_PARALLEL:
                        continue
                    left = self._last_activity + self.delay - self.clock()
                    if left > 0:
                        wait = left if wait is None else min(wait, left)
                        break
                    self._start(b, it)
                    started.append((b, it))
                    free -= 1
                    youtube += it.platform == "youtube"
        for b, _ in started:
            self._publish(b)
        return wait

    def _start(self, b: Batch, it: BatchItem) -> None:
        """Submit one job per unfinished segment (called with the lock held)."""
        it.status, it.label, it.percent, it.pausing = "running", "Starting", 0.0, False
        self._last_activity = self.clock()
        for seg in it.segments:
            if seg.get("done"):
                continue
            req = {**it.request, "start": seg.get("start"), "end": seg.get("end")}
            if it.archive_key:
                req["archive_key"] = it.archive_key
            job = self.jobs.submit(req, title=it.title, platform=it.platform, thumbnail=it.thumbnail,
                                   batch=b.id, batch_item=it.id)
            seg["job"] = job.id
            it.job_ids.append(job.id)

    def _on_job(self, job: Job) -> None:
        """A job changed (from a job thread). Update its item; finish the item when its jobs are done."""
        if not job.batch:
            return
        with self._lock:
            b = self.batches.get(job.batch)
            it = next((i for i in b.items if i.id == job.batch_item), None) if b else None
            if not b or not it or job.id not in it.job_ids or it.status != "running":
                return
            # Each segment remembers its latest job ("job"); a done segment stays done.
            current: list[Job] = []
            for seg in it.segments:
                j = self.jobs.get(seg.get("job") or "")
                if j is None:
                    continue
                current.append(j)
                if j.status == "done" and not seg.get("done"):
                    seg["done"] = True
                if j.status == "done":
                    if j.path and j.path not in it.paths:
                        it.paths.append(j.path)
                    for w in j.warnings:
                        if w not in it.warnings:
                            it.warnings.append(w)
            live = [j for j in current if j.status not in JOB_FINAL]
            if live:
                pcts = [100.0 if sg.get("done") else ((self.jobs.get(sg.get("job") or "") or job).percent or 0.0)
                        for sg in it.segments]
                it.percent = sum(pcts) / len(pcts)
                lead = next((j for j in live if j.status == "running"), live[0])
                it.label = lead.label or "Waiting for a free slot"
                event = {"type": "batch_item", "batch": b.id, "item": it.public()}
            else:
                self._finish_item(b, it, current)
                self._last_activity = self.clock()
                self._check_finished(b)
                self._wake.notify_all()
                event = None
        if event:
            self.publish(event)
        else:
            self._publish(b)

    def _finish_item(self, b: Batch, it: BatchItem, jobs: list[Job]) -> None:
        if it.pausing:
            it.pausing = False
            it.status, it.label, it.percent = "paused", "Paused (will start again when resumed)", None
            self._hide_jobs(it)
            return
        errors = [j for j in jobs if j.status == "error"]
        if errors:
            err = errors[0].error or {}
            it.status, it.label, it.error = "failed", "Failed", err
            it.reason = str(err.get("message") or "Unknown error")
            done = sum(1 for s in it.segments if s.get("done"))
            if len(it.segments) > 1 and done:
                it.reason += f" ({done} of {len(it.segments)} segments were saved; retry does the rest)"
        elif all(s.get("done") for s in it.segments):
            it.status, it.label, it.percent = "done", "Done", 100.0
        else:
            it.status, it.label, it.percent = "cancelled", "Cancelled", None

    def _check_finished(self, b: Batch) -> None:
        if b.status in ("running", "paused") and all(it.status in FINAL for it in b.items):
            b.status, b.finished = "done", time.time()

    def _publish(self, b: Batch) -> None:
        with self._lock:
            snap = b.public()
        self.publish({"type": "batch", "batch": snap})
        if self.on_change is not None:
            try:
                self.on_change(snap)
            except Exception:                       # the history must never break a batch
                log.exception("batch history write failed")
