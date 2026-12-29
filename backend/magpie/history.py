"""
Download history: a small SQLite database, data/history.db (Python's built-in sqlite3).

What it keeps:
  downloads     one row per finished file or failed download: source URL, title,
                platform, segment, preset, quality, output path, size, date, and the
                plain-English reason when it failed
  batches       one row per playlist / pasted-links batch: title, kind, status, counts
  batch_items   every item of a batch: its link, title, final status and the reason
                it failed or was skipped (batches used to live in memory only)

What gets recorded:
  - every single download that finishes ("done") or fails ("error")
  - every batch download that finishes (its file); a batch item's failure is kept
    on the item instead, so pausing/retrying an item doesn't leave noise behind
  - cancelled single downloads are not history

Batches are written as they change, but only the items whose state changed since
the last write (a 2000-item playlist doesn't rewrite 2000 rows per finished item).
When MAGPIE starts, batches that were still running when it closed are marked
"interrupted" (the app forgets running work on exit, the history shouldn't lie).

The File Converter records its jobs here too. Each row has a `tool`
(downloader | converter); for a conversion, `url` holds the original file's
path, `preset` the target and `options` the converter settings (JSON), so
"Convert again" can re-open the Converter the same way. Schema 2 adds those
two columns to an existing database (ALTER TABLE ADD COLUMN: nothing is lost).
The Clip Trimmer's rows have tool = trimmer, `url` = the original's
path, `preset` = the trim preset and `options` = {preset, options, segments,
dest_mode}, so "Trim again…" re-opens the file with the same segments.
The Image Ripper's downloads have tool = ripper, `url` = the page that
was scanned, `path` = the first saved image, `dest` = the folder and `options` =
{count, saved, save_as, site, modes}, so "Scan again" can re-run the scan.

Nothing here touches the network. Thumbnails aren't stored (they were only ever
proxied through the preview server for the open video).
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from . import config

log = logging.getLogger("magpie.history")

SCHEMA_VERSION = 2
MAX_PAGE = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id            TEXT PRIMARY KEY,        -- the job id
    created       REAL NOT NULL,
    finished      REAL,
    status        TEXT NOT NULL,           -- done | error
    url           TEXT NOT NULL,
    title         TEXT NOT NULL DEFAULT '',
    platform      TEXT NOT NULL DEFAULT '',
    preset        TEXT,
    quality       TEXT,
    seg_start     REAL,                    -- NULL/NULL = the full video
    seg_end       REAL,
    path          TEXT,
    size          INTEGER,
    dest          TEXT,
    method        TEXT,
    error_code    TEXT,
    error_message TEXT,
    warnings      TEXT NOT NULL DEFAULT '[]',   -- JSON list
    batch_id      TEXT,
    batch_item    TEXT,
    tool          TEXT NOT NULL DEFAULT 'downloader',   -- downloader | converter | trimmer (schema 2)
    options       TEXT NOT NULL DEFAULT '{}'            -- converter settings, JSON (schema 2)
);
CREATE INDEX IF NOT EXISTS downloads_created ON downloads(created);

CREATE TABLE IF NOT EXISTS batches (
    id        TEXT PRIMARY KEY,
    created   REAL NOT NULL,
    finished  REAL,
    title     TEXT NOT NULL DEFAULT '',
    kind      TEXT NOT NULL,               -- playlist | multi
    status    TEXT NOT NULL,               -- running | paused | done | cancelled | interrupted
    dest      TEXT,
    options   TEXT NOT NULL DEFAULT '{}',  -- JSON
    counts    TEXT NOT NULL DEFAULT '{}'   -- JSON
);
CREATE INDEX IF NOT EXISTS batches_created ON batches(created);

CREATE TABLE IF NOT EXISTS batch_items (
    batch_id  TEXT NOT NULL,
    item_id   TEXT NOT NULL,
    idx       INTEGER NOT NULL,
    url       TEXT NOT NULL,
    title     TEXT NOT NULL DEFAULT '',
    platform  TEXT NOT NULL DEFAULT '',
    status    TEXT NOT NULL,
    reason    TEXT NOT NULL DEFAULT '',
    preset    TEXT,
    quality   TEXT,
    segments  TEXT NOT NULL DEFAULT '[]',  -- JSON [{start, end}]
    paths     TEXT NOT NULL DEFAULT '[]',  -- JSON list of saved files
    PRIMARY KEY (batch_id, item_id)
);
"""

_DOWNLOAD_COLS = ("id", "created", "finished", "status", "url", "title", "platform", "preset", "quality",
                  "seg_start", "seg_end", "path", "size", "dest", "method", "error_code", "error_message",
                  "warnings", "batch_id", "batch_item", "tool", "options")
TOOLS = ("downloader", "converter", "trimmer", "ripper", "design", "touchup")


def _like(q: str) -> str:
    """A LIKE pattern for a search text (its own % and _ match literally)."""
    q = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{q}%"


class History:
    """Thread-safe access to data/history.db (one connection, one lock)."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else config.DATA_DIR / "history.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._written: dict[str, dict[str, tuple]] = {}    # batch id -> item id -> last written state
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(_SCHEMA)
            self._migrate()
            self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self._mark_interrupted()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # --- writing -------------------------------------------------------------------

    def _migrate(self) -> None:
        """Schema 1 -> 2: the tool + options columns (older rows are all downloads)."""
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(downloads)").fetchall()}
        if "tool" not in cols:
            self._db.execute("ALTER TABLE downloads ADD COLUMN tool TEXT NOT NULL DEFAULT 'downloader'")
        if "options" not in cols:
            self._db.execute("ALTER TABLE downloads ADD COLUMN options TEXT NOT NULL DEFAULT '{}'")
        # Before 0.17.0 a pasted picture's row pointed at its temporary upload (deleted after the save).
        self._db.execute("UPDATE downloads SET url='' WHERE tool='touchup' "
                         "AND url LIKE '%job-touchup-%' AND url LIKE '%upload.png'")

    def _mark_interrupted(self) -> None:
        """Batches still 'running'/'paused' from an earlier run didn't finish: say so."""
        now = time.time()
        self._db.execute("BEGIN")
        try:
            self._db.execute("UPDATE batch_items SET status='interrupted', reason='MAGPIE was closed first' "
                             "WHERE status IN ('waiting','running','paused') AND batch_id IN "
                             "(SELECT id FROM batches WHERE status IN ('running','paused'))")
            self._db.execute("UPDATE batches SET status='interrupted', finished=COALESCE(finished, ?) "
                             "WHERE status IN ('running','paused')", (now,))
            self._db.execute("COMMIT")
        except sqlite3.Error:
            self._db.execute("ROLLBACK")
            raise

    def record_job(self, job: Any) -> bool:
        """
        A job (jobs.Job) changed. Records it once it is final, by the rules in the
        module docstring. Returns True if a row was written.
        """
        if job.status not in ("done", "error"):
            return False
        if job.batch and job.status != "done":
            return False
        r = job.request or {}
        err = job.error or {}
        converter = r.get("tool") == "convert"
        trimmer = r.get("tool") == "trim"
        ripper = r.get("tool") == "ripper"
        design = r.get("tool") == "design"
        touch = r.get("tool") == "touchup"             # Url = the original ("" when pasted)
        local = converter or trimmer or touch
        row = {
            "id": job.id, "created": job.created, "finished": job.finished or time.time(), "status": job.status,
            # A pasted picture has no original: never record its temporary upload instead.
            "url": str((r.get("original") if touch else r.get("original") or r.get("src") if local else
                        r.get("page_url") if ripper or design else r.get("url")) or ""),
            "title": job.title or "",
            "platform": job.platform or "",
            "preset": (r.get("target") if converter or touch else r.get("save_as") if ripper
                       else ",".join(r.get("formats") or []) if design else r.get("preset")),
            "quality": None if local else r.get("quality"),
            "seg_start": r.get("start"), "seg_end": r.get("end"),
            "path": job.path, "size": job.size, "dest": r.get("dest"), "method": job.method,
            "error_code": err.get("code") if job.status == "error" else None,
            "error_message": err.get("message") if job.status == "error" else None,
            "warnings": json.dumps(list(job.warnings or [])), "batch_id": job.batch, "batch_item": job.batch_item,
            "tool": ("converter" if converter else "trimmer" if trimmer else "ripper" if ripper
                     else "design" if design else "touchup" if touch else "downloader"),
            "options": json.dumps({"target": r.get("target"), "group": r.get("group"), "label": r.get("label"),
                                   "options": r.get("options") or {}, "dest_mode": r.get("dest_mode")}
                                  if converter else
                                  {"preset": r.get("preset"), "label": r.get("label"), "options": r.get("options") or {},
                                   "segments": r.get("segments") or [], "dest_mode": r.get("dest_mode"),
                                   **({"merge": r["merge"]} if r.get("merge") else {})}
                                  if trimmer else
                                  {"count": r.get("count"), "save_as": r.get("save_as"), "site": r.get("site"),
                                   "modes": r.get("modes") or [], "dest_mode": r.get("dest_mode")}
                                  if ripper else
                                  {"count": r.get("count"), "formats": r.get("formats") or [], "site": r.get("site"),
                                   "modes": r.get("modes") or [], "dest_mode": r.get("dest_mode")}
                                  if design else
                                  {"target": r.get("target"), "label": r.get("label"), "options": r.get("options") or {},
                                   "dest_mode": r.get("dest_mode"), "width": r.get("width"), "height": r.get("height")}
                                  if touch else {}),
        }
        cols = ", ".join(_DOWNLOAD_COLS)
        marks = ", ".join(f":{c}" for c in _DOWNLOAD_COLS)
        with self._lock:
            self._db.execute(f"INSERT OR REPLACE INTO downloads ({cols}) VALUES ({marks})", row)
        return True

    def record_batch(self, b: dict[str, Any]) -> int:
        """
        Save a batch snapshot (batch.Batch.public()). Writes the batch row and only
        the items that changed since the last call. Returns the number of item rows written.
        """
        with self._lock:                       # also guards self._written (job threads call this at once)
            seen = self._written.setdefault(b["id"], {})
            changed = []
            for it in b.get("items") or []:
                state = (it.get("status"), it.get("reason"), tuple(it.get("paths") or ()), it.get("title"))
                if seen.get(it["id"]) != state:
                    changed.append((it, state))
            self._db.execute("BEGIN")
            try:
                self._db.execute(
                    "INSERT OR REPLACE INTO batches (id, created, finished, title, kind, status, dest, options, counts) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (b["id"], b.get("created") or time.time(), b.get("finished"), b.get("title") or "",
                     b.get("kind") or "multi", b.get("status") or "running", b.get("dest"),
                     json.dumps(b.get("options") or {}), json.dumps(b.get("counts") or {})))
                self._db.executemany(
                    "INSERT OR REPLACE INTO batch_items (batch_id, item_id, idx, url, title, platform, status, "
                    "reason, preset, quality, segments, paths) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(b["id"], it["id"], int(it.get("index") or 0), it.get("url") or "", it.get("title") or "",
                      it.get("platform") or "", it.get("status") or "", it.get("reason") or "",
                      it.get("preset"), it.get("quality"), json.dumps(it.get("segments") or []),
                      json.dumps(it.get("paths") or [])) for it, _ in changed])
                self._db.execute("COMMIT")
            except sqlite3.Error:
                self._db.execute("ROLLBACK")
                raise
            for it, state in changed:
                seen[it["id"]] = state
        return len(changed)

    # --- reading -------------------------------------------------------------------

    @staticmethod
    def _download(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["start"], d["end"] = d.pop("seg_start"), d.pop("seg_end")
        d["warnings"] = json.loads(d.get("warnings") or "[]")
        code, message = d.pop("error_code"), d.pop("error_message")
        d["error"] = {"code": code, "message": message} if d["status"] == "error" else None
        try:
            d["options"] = json.loads(d.get("options") or "{}")
        except ValueError:
            d["options"] = {}
        return d

    def downloads(self, q: str = "", limit: int = 100, offset: int = 0, status: str | None = None,
                  tool: str | None = None) -> dict[str, Any]:
        """Newest first. Every word of q must appear in the title, link, file path, platform, preset or failure reason."""
        where, args = [], []
        q = (q or "").strip()
        if q:
            for word in q.split()[:8]:
                where.append("(title LIKE ? ESCAPE '\\' OR url LIKE ? ESCAPE '\\' OR path LIKE ? ESCAPE '\\' "
                             "OR platform LIKE ? ESCAPE '\\' OR preset LIKE ? ESCAPE '\\' "
                             "OR error_message LIKE ? ESCAPE '\\')")
                args += [_like(word)] * 6
        if status in ("done", "error"):
            where.append("status = ?")
            args.append(status)
        if tool in TOOLS:
            where.append("tool = ?")
            args.append(tool)
        sql_where = (" WHERE " + " AND ".join(where)) if where else ""
        limit = max(1, min(MAX_PAGE, int(limit)))
        offset = max(0, int(offset))
        with self._lock:
            total = self._db.execute(f"SELECT COUNT(*) FROM downloads{sql_where}", args).fetchone()[0]
            rows = self._db.execute(f"SELECT * FROM downloads{sql_where} ORDER BY created DESC, id LIMIT ? OFFSET ?",
                                    [*args, limit, offset]).fetchall()
        return {"total": total, "entries": [self._download(r) for r in rows]}

    def download(self, entry_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM downloads WHERE id = ?", (entry_id,)).fetchone()
        return self._download(row) if row else None

    def batches(self, q: str = "", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Newest first. q matches the batch title or any of its items' titles/links/reasons."""
        where, args = "", []
        q = (q or "").strip()
        if q:
            pat = _like(q)
            where = (" WHERE title LIKE ? ESCAPE '\\' OR id IN (SELECT batch_id FROM batch_items WHERE "
                     "title LIKE ? ESCAPE '\\' OR url LIKE ? ESCAPE '\\' OR reason LIKE ? ESCAPE '\\')")
            args = [pat, pat, pat, pat]
        limit = max(1, min(MAX_PAGE, int(limit)))
        with self._lock:
            total = self._db.execute(f"SELECT COUNT(*) FROM batches{where}", args).fetchone()[0]
            rows = self._db.execute(f"SELECT * FROM batches{where} ORDER BY created DESC LIMIT ? OFFSET ?",
                                    [*args, limit, max(0, int(offset))]).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["options"] = json.loads(d["options"] or "{}")
            d["counts"] = json.loads(d["counts"] or "{}")
            out.append(d)
        return {"total": total, "batches": out}

    def batch_items(self, batch_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM batch_items WHERE batch_id = ? ORDER BY idx, item_id",
                                    (batch_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["index"] = d.pop("idx")
            d["segments"] = json.loads(d["segments"] or "[]")
            d["paths"] = json.loads(d["paths"] or "[]")
            out.append(d)
        return out

    def batch(self, batch_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["options"] = json.loads(d["options"] or "{}")
        d["counts"] = json.loads(d["counts"] or "{}")
        d["items"] = self.batch_items(batch_id)
        return d

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {"downloads": self._db.execute("SELECT COUNT(*) FROM downloads").fetchone()[0],
                    "batches": self._db.execute("SELECT COUNT(*) FROM batches").fetchone()[0]}

    # --- forgetting ------------------------------------------------------------------

    def remove_download(self, entry_id: str) -> bool:
        with self._lock:
            return self._db.execute("DELETE FROM downloads WHERE id = ?", (entry_id,)).rowcount > 0

    def remove_batch(self, batch_id: str, live: bool = False) -> bool:
        """Forget a batch and its items (its downloaded files stay in the downloads list)."""
        if live:
            return False
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM batch_items WHERE batch_id = ?", (batch_id,))
                n = self._db.execute("DELETE FROM batches WHERE id = ?", (batch_id,)).rowcount
                self._db.execute("COMMIT")
            except sqlite3.Error:
                self._db.execute("ROLLBACK")
                raise
            self._written.pop(batch_id, None)
        return n > 0

    def clear(self, keep_batches: set[str] | frozenset[str] = frozenset()) -> None:
        """Forget everything (the files on disk stay). Batches still running are kept."""
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM downloads")
                marks = ",".join("?" * len(keep_batches))
                keep = f" WHERE batch_id NOT IN ({marks})" if keep_batches else ""
                self._db.execute(f"DELETE FROM batch_items{keep}", list(keep_batches))
                keep = f" WHERE id NOT IN ({marks})" if keep_batches else ""
                self._db.execute(f"DELETE FROM batches{keep}", list(keep_batches))
                self._db.execute("COMMIT")
            except sqlite3.Error:
                self._db.execute("ROLLBACK")
                raise
            for bid in list(self._written):
                if bid not in keep_batches:
                    self._written.pop(bid, None)


def failed_text(batch: dict[str, Any]) -> str:
    """A history batch's failed links + reasons, as text (Copy failed list)."""
    failed = [it for it in batch.get("items") or [] if it.get("status") in ("failed", "interrupted")]
    lines = [f"MAGPIE: failed downloads from \"{batch.get('title') or ''}\"",
             f"{len(failed)} of {len(batch.get('items') or [])} items.", ""]
    for it in failed:
        lines.append(it.get("url") or "")
        if it.get("title") and it["title"] != it.get("url"):
            lines.append(f"    {it.get('index', 0):>3}. {it['title']}")
        lines.append(f"    Reason: {it.get('reason') or 'unknown'}")
        lines.append("")
    return "\r\n".join(lines)
