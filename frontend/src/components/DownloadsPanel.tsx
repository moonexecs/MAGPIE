// The Jobs panel (the queue) along the bottom of the window: every tool's jobs.
//
//   - Nothing in the list: a slim bar, so the editor gets the space.
//   - Jobs in the list: it opens to the height you last gave it (saved in
//     settings). Drag its top edge to resize; "Hide" folds it back to the bar.
//   - A new download unfolds it again so you can see the progress.
//     Except a save from Touch Up while it is on screen: its dialog shows the result,
//     and the picture keeps its room.
//   - "N at a time" is the concurrency setting (also on the Settings page).
//   - Leaving the batch view never stops a batch: its strip stays here, "Show" brings it back.

import { useLayoutEffect, useRef, useState, type PointerEvent as RPointerEvent } from "react";
import { api } from "../api";
import type { Batch, Catalog, Job } from "../types";
import { Jobs } from "./Jobs";

const MIN_HEIGHT = 90;
const maxHeight = () => Math.max(MIN_HEIGHT, Math.round(window.innerHeight * 0.75));

interface Props {
  jobs: Job[];
  batches: Batch[];
  catalog: Catalog;
  concurrency: number;
  shownBatch: string | null; // the batch on screen right now (its strip says so)
  onShowBatch: (id: string) => void;
  height: number; // saved height in px
  onHeight: (h: number) => void; // called when a drag ends (saves it)
  onConcurrency: (n: number) => void;
  onUpdateEngine: () => void;
  onEdit?: (path: string) => void;
  version: string;        // shown in the middle of the bar
  quiet?: boolean;        // Touch Up is on screen: its own saves don't unfold the panel
}

export function DownloadsPanel({ jobs, batches, catalog, concurrency, shownBatch, onShowBatch, height, onHeight, onConcurrency, onUpdateEngine, onEdit, version, quiet }: Props) {
  const [collapsed, setCollapsed] = useState(false);
  const [dragH, setDragH] = useState<number | null>(null); // live height while dragging
  const drag = useRef<{ y: number; h: number } | null>(null);
  const seen = useRef(new Set([...jobs.map((j) => j.id), ...batches.map((b) => b.id)]));

  // A job we haven't seen before (a new download) unfolds the panel.
  useLayoutEffect(() => {
    const wasEmpty = seen.current.size === 0 || ![...jobs, ...batches].some((j) => seen.current.has(j.id));
    let fresh = false, kept = false;
    for (const j of [...jobs, ...batches]) {
      if (seen.current.has(j.id)) continue;
      seen.current.add(j.id);
      if (quiet && "tool" in j && j.tool === "touchup") kept = true;
      else fresh = true;
    }
    if (fresh) setCollapsed(false);
    else if (kept && wasEmpty) setCollapsed(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobs, batches]);

  const running = jobs.filter((j) => j.status === "running").length;
  const queued = jobs.filter((j) => j.status === "queued").length;
  const finished = jobs.filter((j) => !["running", "queued"].includes(j.status));
  const count = jobs.length + batches.length;
  const open = count > 0 && !collapsed;
  const h = Math.min(maxHeight(), Math.max(MIN_HEIGHT, dragH ?? height));

  function startDrag(e: RPointerEvent<HTMLDivElement>) {
    if (!open) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { y: e.clientY, h };
    setDragH(h);
  }
  function moveDrag(e: RPointerEvent<HTMLDivElement>) {
    if (!drag.current) return;
    setDragH(drag.current.h + (drag.current.y - e.clientY)); // dragging up makes it taller
  }
  function endDrag() {
    if (!drag.current) return;
    drag.current = null;
    if (dragH != null) onHeight(Math.min(maxHeight(), Math.max(MIN_HEIGHT, Math.round(dragH))));
    setDragH(null);
  }

  function clearFinished() {
    for (const j of finished) void api(`/api/jobs/${j.id}/remove`, {}).catch(() => undefined);
  }

  const summary = [
    running && `${running} running`,
    queued && `${queued} waiting`,
    finished.length && `${finished.length} finished`,
  ].filter(Boolean).join(" · ");

  return (
    <section className={"bottom" + (open ? " open" : "")} style={open ? { height: h } : undefined}>
      {open && (
        <div className="bottom-resize" role="separator" aria-orientation="horizontal" aria-label="Resize the Jobs panel"
             title="Drag to resize" onPointerDown={startDrag} onPointerMove={moveDrag}
             onPointerUp={endDrag} onPointerCancel={endDrag} />
      )}
      <div className="bottom-head">
        <div className="section-title">Jobs</div>
        <span className="muted bottom-summary">{count ? summary : "Jobs from every tool appear here."}</span>
        <span className="section-title bottom-version">{version}</span>
        <span className="spacer" />
        <label className="concurrency" title="How many downloads and video conversions run at the same time (YouTube: never more than 2; picture conversions run 4 at a time)">
          <select className="small" value={concurrency} onChange={(e) => onConcurrency(Number(e.target.value))} aria-label="Downloads at a time">
            {[1, 2, 3, 4, 5, 6].map((n) => <option key={n} value={n}>{n} at a time</option>)}
          </select>
        </label>
        {open && finished.length > 0 && <button className="small" onClick={clearFinished}>Clear finished</button>}
        {count > 0 && (
          <button className="small" onClick={() => setCollapsed((c) => !c)} aria-expanded={open}>
            {open ? "Hide ▾" : `Show (${jobs.length}) ▴`}
          </button>
        )}
      </div>
      {open && (
        <div className="bottom-body">
          {batches.length > 0 && (
            <div className="batches">
              {[...batches].reverse().map((b) => {
                const c = b.counts;
                const finished = b.status === "done" || b.status === "cancelled";
                return (
                  <div key={b.id} className="batch-strip">
                    <span className="badge small">{b.kind === "playlist" ? "Playlist" : "Links"}</span>
                    <b title={b.title}>{b.title}</b>
                    <span className="muted">
                      {c.done} done · {c.skipped} skipped · {c.failed} failed
                      {!finished && ` · ${c.running} running · ${c.waiting + c.paused} to go`}
                      {b.status === "paused" && " · paused"}{b.status === "cancelled" && " · cancelled"}
                    </span>
                    <span className="spacer" />
                    {shownBatch === b.id ? <span className="muted">on screen</span>
                      : <button className="small" onClick={() => onShowBatch(b.id)}>Show</button>}
                    {finished && (
                      <button className="icon" title="Remove from the list (the files stay)" aria-label="Remove from the list (the files stay)"
                              onClick={() => void api(`/api/batches/${b.id}/remove`, {}).catch(() => undefined)}>✕</button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          <Jobs jobs={jobs} catalog={catalog} concurrency={concurrency} onUpdateEngine={onUpdateEngine} onEdit={onEdit} />
        </div>
      )}
    </section>
  );
}
