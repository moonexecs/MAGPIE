"""
The Clip Trimmer's server side: preview proxies, planning
with the real keyframes, and the job requests. The decisions themselves are
pure functions in engine/trim_local.py.

  PreviewProxies   a 540p H.264 copy of a file the window can't play itself
                   (HEVC, ProRes, 10-bit H.264, PCM-in-MKV...), made one at a
                   time in data/tmp/previews/<file id>.mp4 and served by opaque id
                   at /local-preview/<id>. Progress goes out over SSE
                   ({"type": "trim_preview", file_id, status, percent, src, error}).
                   Deleted when the file is forgotten and when MAGPIE closes.
  plan_for()       plan_trim() for a registered file, with the keyframes near each
                   in-point for the Original preset (cached per file + time).
  job_requests()   the worker requests (tool "trim") for one planned clip.
"""
from __future__ import annotations

import logging
import queue
import shutil
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from . import config
from .engine import paths
from .engine import trim_local as T
from .engine.ffmpeg import Cancelled, FFmpegError, run_ffmpeg
from .local import LocalFile

log = logging.getLogger("magpie.trim")

MAX_KEYFRAME_CACHE = 400


@dataclass
class ProxyState:
    file_id: str
    status: str = "queued"          # queued | running | done | error
    percent: float | None = None
    error: str | None = None
    reason: str = ""

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["src"] = f"/local-preview/{self.file_id}" if self.status == "done" else None
        return d


class PreviewProxies:
    """One proxy at a time (the newest request first), each cancellable."""

    def __init__(self, ffmpeg: Callable[[], str | None], nvenc: Callable[[], bool],
                 publish: Callable[[dict[str, Any]], None], tmp_dir: Path | None = None):
        self._ffmpeg, self._nvenc, self._publish = ffmpeg, nvenc, publish
        self.tmp_dir = tmp_dir
        self._states: dict[str, ProxyState] = {}
        self._files: dict[str, LocalFile] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._queue: "queue.LifoQueue[str | None]" = queue.LifoQueue()
        self._thread: threading.Thread | None = None

    @property
    def folder(self) -> Path:
        return (self.tmp_dir or config.TMP_DIR) / "previews"

    def path(self, fid: str) -> Path:
        return self.folder / f"{fid}.mp4"

    def state(self, fid: str) -> ProxyState | None:
        return self._states.get(fid)

    def ready_path(self, fid: Any) -> Path | None:
        """The finished proxy of a registered file, or None (the route serves only these)."""
        if not isinstance(fid, str) or len(fid) > 64:
            return None
        st = self._states.get(fid)
        if not st or st.status != "done":
            return None
        p = self.path(fid)
        return p if p.is_file() else None

    def start(self, f: LocalFile, reason: str = "") -> ProxyState:
        with self._lock:
            st = self._states.get(f.id)
            if st and st.status in ("queued", "running", "done") and (st.status != "done" or self.path(f.id).is_file()):
                return st
            st = ProxyState(f.id, reason=reason)
            self._states[f.id] = st
            self._files[f.id] = f
            self._cancel[f.id] = threading.Event()
            self._queue.put(f.id)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="preview-proxies", daemon=True)
                self._thread.start()
        self._send(st)
        return st

    def forget(self, fid: str) -> None:
        with self._lock:
            ev = self._cancel.pop(fid, None)
            self._states.pop(fid, None)
            self._files.pop(fid, None)
        if ev:
            ev.set()
        try:
            self.path(fid).unlink(missing_ok=True)
        except OSError:
            pass

    def close(self) -> None:
        with self._lock:
            for ev in self._cancel.values():
                ev.set()
            self._states.clear()
            self._files.clear()
        self._queue.put(None)
        shutil.rmtree(self.folder, ignore_errors=True)

    # --- the worker thread -----------------------------------------------------------

    def _send(self, st: ProxyState) -> None:
        self._publish({"type": "trim_preview", **st.public()})

    def _loop(self) -> None:
        while True:
            try:
                fid = self._queue.get(timeout=30)
            except queue.Empty:
                return
            if fid is None:
                return
            with self._lock:
                st, f, cancel = self._states.get(fid), self._files.get(fid), self._cancel.get(fid)
            if not st or not f or not cancel or st.status != "queued":
                continue
            self._make(st, f, cancel)

    def _make(self, st: ProxyState, f: LocalFile, cancel: threading.Event) -> None:
        ffmpeg = self._ffmpeg()
        if not ffmpeg or not f.info:
            st.status, st.error = "error", "ffmpeg wasn't found. Check the Engine page."
            self._send(st)
            return
        st.status, st.percent = "running", 0.0
        self._send(st)
        self.folder.mkdir(parents=True, exist_ok=True)
        out = self.path(f.id)
        part = out.with_suffix(".part.mp4")
        last = [0.0]

        def progress(ev: dict[str, Any]) -> None:
            pct = ev.get("percent")
            if pct is not None and (pct - last[0] >= 4 or ev.get("status") == "finished"):
                last[0] = pct
                st.percent = round(pct, 1)
                self._send(st)

        nvenc = self._nvenc()
        for attempt in ([True, False] if nvenc else [False]):
            try:
                run_ffmpeg(ffmpeg, ["-i", str(f.path), *T.proxy_args(f.info, attempt), str(part)],
                           duration=f.info.get("duration"), progress=progress, stage="preview", cancel=cancel)
                part.replace(out)
                st.status, st.percent = "done", 100.0
                break
            except Cancelled:
                part.unlink(missing_ok=True)
                return
            except (FFmpegError, OSError) as e:
                part.unlink(missing_ok=True)
                log.warning("preview proxy failed (nvenc=%s): %s", attempt, getattr(e, "stderr_tail", e))
                st.status, st.error = "error", "MAGPIE couldn't make a preview of this file. You can still type the in/out times."
        self._send(st)


# ---------------------------------------------------------------------------
# Planning with keyframes


class KeyframeCache:
    def __init__(self) -> None:
        self._d: dict[tuple[str, float], list[float]] = {}
        self._lock = threading.Lock()

    def get(self, ffprobe: str | None, f: LocalFile, t: float) -> list[float] | None:
        if not ffprobe:
            return None
        key = (f"{f.id}:{f.size}:{f.mtime}", round(t, 2))
        with self._lock:
            if key in self._d:
                return self._d[key]
        try:
            ks = T.keyframes_near(ffprobe, f.path, t, (f.info or {}).get("start_time"))
        except (OSError, ValueError) as e:
            log.warning("keyframe lookup failed: %s", e)
            return None
        with self._lock:
            if len(self._d) > MAX_KEYFRAME_CACHE:
                self._d.clear()
            self._d[key] = ks
        return ks


def plan_for(f: LocalFile, segments: Any, preset: str, options: dict[str, Any], nvenc: bool,
             ffprobe: str | None, keyframes: KeyframeCache) -> T.TrimPlan:
    """plan_trim() for a registered (probed) file; Original gets the real keyframes."""
    if f.error or not f.info:
        return T.TrimPlan(ok=False, error=f.error or "Couldn't read the file.", preset=preset)
    kfs = None
    if preset == "original" and (f.info or {}).get("video"):
        try:
            segs = T.clean_segments(segments, f.info.get("duration"))
        except T.TrimError as e:
            return T.TrimPlan(ok=False, error=str(e), preset=preset)
        found = [keyframes.get(ffprobe, f, s) for s, _ in segs]
        kfs = found if all(k for k in found) else None
    return T.plan_trim(f.info, segments, preset, {**options, "nvenc": nvenc}, kfs)


def output_names(f: LocalFile, plan: T.TrimPlan, template: str | None, dest: Path) -> list[str]:
    """The file name of each output (the template, then " (2)" etc. if taken; also within this plan)."""
    names, taken = [], set()
    for o in plan.outputs:
        name = paths.render_filename(template or T.DEFAULT_TRIM_TEMPLATE, T.output_fields(f.name, o, plan.preset))
        shown, n = name, 1
        while ((dest / shown).exists() if dest.is_dir() else False) or shown.lower() in taken:
            n += 1
            shown = paths.numbered(name, n)
        taken.add(shown.lower())
        names.append(shown)
    return names


def job_requests(f: LocalFile, plan: T.TrimPlan, dest: str, dest_mode: str, template: str | None,
                 segments_in: list[list[float]], options: dict[str, Any]) -> list[dict[str, Any]]:
    """One worker request per output file (tool "trim")."""
    reqs = []
    n = len(plan.outputs)
    for i, o in enumerate(plan.outputs):
        name = paths.render_filename(template or T.DEFAULT_TRIM_TEMPLATE, T.output_fields(f.name, o, plan.preset))
        warnings = list(plan.warnings)
        if o.snap and o.snap.get("earlier", 0) > 0.0005:
            warnings.append(o.snap["note"])
        reqs.append({
            "tool": "trim", "src": str(f.path), "original": str(f.path), "dest": dest, "name": name,
            "output": asdict(o), "label": plan.label, "badge": o.summary, "lane": "media",
            "warnings": warnings, "file_id": f.id, "preset": plan.preset,
            "start": o.segments[0][0], "end": o.segments[-1][1],
            "options": options, "segments": segments_in, "dest_mode": dest_mode,
            "part": f"{i + 1} of {n}" if n > 1 else "",
        })
    return reqs


# ---------------------------------------------------------------------------
# Merge into one video


def plan_merge_for(items: list[dict[str, Any]], nvenc: bool, ffprobe: str | None,
                   keyframes: KeyframeCache) -> T.TrimPlan:
    """
    trim_local.plan_merge() for registered files, in the strip's order. items are
    app._trim_items() rows ({file, preset, options, segments}); the export (preset,
    size, GPU) is the first item's, the sound choice each clip's own. Original gets
    the real keyframes near every in-point.
    """
    if len(items) < 2:
        return T.TrimPlan(ok=False, error="Add at least two clips to merge them.")
    first = items[0]
    preset, opts = first["preset"], dict(first["options"])
    sources = []
    for it in items:
        f = it["file"]
        if f.error or not f.info:
            why = f.error or "Couldn't read the file."
            return T.TrimPlan(ok=False, error=f"{f.name}: {why}", preset=preset)
        sources.append({"info": f.info, "segments": it["segments"], "audio": it["options"].get("audio", "auto"),
                        "name": f.name})
    kfs = None
    if preset == "original":
        found: list[list[float] | None] = []
        for it in items:
            f = it["file"]
            if not (f.info or {}).get("video"):
                continue
            try:
                segs = T.clean_segments(it["segments"], f.info.get("duration"))
            except T.TrimError as e:
                return T.TrimPlan(ok=False, error=f"{f.name}: {e}", preset=preset)
            found += [keyframes.get(ffprobe, f, s) for s, _ in segs]
        kfs = found if found and all(k for k in found) else None
    return T.plan_merge(sources, preset, {**opts, "nvenc": nvenc}, kfs)


def merge_name(items: list[dict[str, Any]], plan: T.TrimPlan, dest: Path) -> str:
    """'first clip + 2 more.mp4' (then ' (2)' etc. if taken)."""
    stem = Path(items[0]["file"].name).stem
    ext = plan.outputs[0].ext if plan.outputs else "mp4"
    name = paths.sanitize_component(f"{stem} + {len(items) - 1} more.{ext}")
    shown, n = name, 1
    while dest.is_dir() and (dest / shown).exists():
        n += 1
        shown = paths.numbered(name, n)
    return shown


def merge_request(items: list[dict[str, Any]], plan: T.TrimPlan, dest: str, dest_mode: str) -> dict[str, Any]:
    """The one worker request (tool "trim" with "srcs") for a merge."""
    o = plan.outputs[0]
    first = items[0]["file"]
    warnings = list(plan.warnings)
    return {
        "tool": "trim", "src": str(first.path), "srcs": [str(it["file"].path) for it in items],
        "original": str(first.path), "dest": dest, "name": merge_name(items, plan, Path(dest)),
        "output": asdict(o), "label": f"Merge · {plan.label}", "badge": o.summary, "lane": "media",
        "warnings": warnings, "file_id": first.id, "preset": plan.preset, "start": None, "end": None,
        "options": items[0]["options"], "segments": items[0]["segments"], "dest_mode": dest_mode, "part": f"{len(items)} clips merged",
        # History's "Trim again…" re-opens every clip with its segments and sound choice.
        "merge": [{"path": str(it["file"].path), "segments": it["segments"],
                   "audio": it["options"].get("audio", "auto")} for it in items],
    }
