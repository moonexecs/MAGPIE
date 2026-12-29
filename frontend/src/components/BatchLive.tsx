// A running (or finished) batch: every item's progress, batch and per-item
// controls, and the end-of-batch summary.
//
//   Pause      no new items start; running ones finish (pausing one item stops it and holds it)
//   Resume     carry on
//   Cancel     stop running items and cancel the rest
//   Retry      run failed items again
//   Export failed list   a .txt of the failed links + reasons (Save dialog, or into the output folder)

import { useState } from "react";
import { api, ApiError } from "../api";
import type { Batch, BatchItem, Catalog } from "../types";
import { formatTimecode } from "../util";
import { VirtualList } from "./VirtualList";

interface Props {
  batch: Batch;
  catalog: Catalog;
  canGoBack: boolean; // a list (playlist / pasted links) is open behind this batch
  onBack: () => void; // back to that list
  onMain: () => void; // back to the main screen (the batch keeps running)
}

const STATUS: Record<string, string> = {
  waiting: "Waiting", running: "Downloading", paused: "Paused", done: "Done", skipped: "Skipped",
  failed: "Failed", cancelled: "Cancelled",
};

export function BatchLive({ batch, catalog, canGoBack, onBack, onMain }: Props) {
  const [note, setNote] = useState<string | null>(null);
  const c = batch.counts;
  const finished = batch.status === "done" || batch.status === "cancelled";

  async function act(path: string, ok?: (r: Record<string, unknown>) => string | null) {
    try {
      const r = await api<Record<string, unknown>>(path, {});
      setNote(ok ? ok(r) : null);
    } catch (e) {
      setNote((e as ApiError).body.message);
    }
  }

  const base = `/api/batches/${batch.id}`;
  const reasons = new Map<string, number>();
  for (const it of batch.items) if (it.status === "failed") reasons.set(it.reason, (reasons.get(it.reason) ?? 0) + 1);

  function itemButtons(it: BatchItem) {
    const ia = (a: string) => act(`${base}/items/${it.id}/${a}`);
    return (
      <div className="entry-actions">
        {(it.status === "waiting" || it.status === "running") && <button className="small" onClick={() => ia("pause")} title={it.status === "running" ? "Stop it and start it again later" : "Hold this item"}>Pause</button>}
        {it.status === "paused" && <button className="small" onClick={() => ia("resume")}>Resume</button>}
        {(it.status === "waiting" || it.status === "running" || it.status === "paused") && <button className="small" onClick={() => ia("cancel")}>Cancel</button>}
        {(it.status === "failed" || it.status === "cancelled") && <button className="small" onClick={() => ia("retry")}>Retry</button>}
        {it.status === "done" && it.job_ids.length > 0 && (
          <button className="small" onClick={() => void api(`/api/jobs/${it.job_ids[it.job_ids.length - 1]}/open`, { action: "reveal" }).catch((e: ApiError) => setNote(e.body.message))}>Show in folder</button>
        )}
      </div>
    );
  }

  return (
    <section className="stage batch wide">
      <div className="batch-head">
        <button className="back" onClick={onMain} title="Back to the main screen (Esc). The batch keeps running; the Downloads panel shows it.">← Main screen</button>
        <div className="batch-title">
          <span className={"badge small"}>{batch.kind === "playlist" ? "Playlist" : "Links"}</span>
          <b title={batch.title}>{batch.title}</b>
          <span className={"chip status-" + batch.status}>{batch.status === "running" ? "Running" : batch.status === "paused" ? "Paused (running items finish)" : batch.status === "done" ? "Finished" : "Cancelled"}</span>
        </div>
        <span className="spacer" />
        {batch.status === "running" && <button onClick={() => act(`${base}/pause`)} title="Start no new items (running ones finish)">Pause</button>}
        {batch.status === "paused" && <button className="primary" onClick={() => act(`${base}/resume`)}>Resume</button>}
        {!finished && <button onClick={() => act(`${base}/cancel`)}>Cancel all</button>}
        {c.failed > 0 && <button onClick={() => act(`${base}/retry`)}>Retry failed ({c.failed})</button>}
        {c.failed > 0 && (
          <button onClick={() => act(`${base}/export`, (r) => (r.path ? `Failed list saved: ${r.path}` : "Not saved."))}>Export failed list</button>
        )}
        {canGoBack && <button onClick={onBack} title="Back to the list (this batch keeps running)">Back to the list</button>}
      </div>

      <div className={"batch-summary" + (finished ? " final" : "")}>
        <b>{c.done} done</b> · {c.skipped} skipped · <span className={c.failed ? "err" : ""}>{c.failed} failed</span>
        {c.cancelled ? ` · ${c.cancelled} cancelled` : ""}
        {!finished && ` · ${c.running} running · ${c.waiting} waiting${c.paused ? ` · ${c.paused} paused` : ""}`}
        <span className="muted"> of {c.total}</span>
        {finished && reasons.size > 0 && (
          <ul className="reasons">
            {[...reasons.entries()].map(([r, n]) => <li key={r}>{n} × {r}</li>)}
          </ul>
        )}
        {c.skipped > 0 && finished && <div className="muted">Skipped items were already downloaded (turn off “Skip already downloaded” to get them again).</div>}
        {note && <div className="note">{note}</div>}
      </div>

      <VirtualList className="batch-list" rows={batch.items} rowHeight={64} rowKey={(it) => it.id}
                   render={(it) => {
                     const seg = it.custom_trim && it.segments[0]
                       ? `${formatTimecode(it.segments[0].start ?? 0, false)}–${it.segments[0].end == null ? "end" : formatTimecode(it.segments[0].end, false)}${it.segments.length > 1 ? ` +${it.segments.length - 1}` : ""}`
                       : null;
                     return (
                       <div className={"entry live " + it.status}>
                         <span className="entry-index">{it.index}</span>
                         {it.thumbnail ? <img className="entry-thumb" src={it.thumbnail} alt="" loading="lazy" /> : <div className="entry-thumb" />}
                         <div className="entry-main">
                           <div className="entry-title" title={it.title}>{it.title}</div>
                           <div className="entry-meta">
                             <span className={"item-status " + it.status}>{STATUS[it.status] ?? it.status}</span>
                             <span>{catalog.presets[it.preset]?.label ?? it.preset}</span>
                             {seg && <span className="chip on">✂ {seg}</span>}
                             {it.status === "running" && <span>{it.label}{it.percent != null ? ` ${it.percent.toFixed(0)}%` : ""}</span>}
                             {(it.status === "failed" || it.status === "skipped") && <span className={it.status === "failed" ? "err" : "muted"} title={it.error?.detail || it.reason}>{it.reason}</span>}
                             {it.status === "paused" && <span className="muted">{it.label}</span>}
                             {it.warnings.length > 0 && <span className="warnline" title={it.warnings.join("\n")}>⚠ {it.warnings[0]}</span>}
                           </div>
                           {it.status === "running" && (
                             <div className="progress"><div className={"progress-bar" + (it.percent == null ? " indeterminate" : "")} style={{ width: it.percent == null ? undefined : `${Math.max(2, it.percent)}%` }} /></div>
                           )}
                         </div>
                         {itemButtons(it)}
                       </div>
                     );
                   }} />
    </section>
  );
}
