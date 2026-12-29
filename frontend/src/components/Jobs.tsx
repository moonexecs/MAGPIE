// The job queue: one row per file being made. Every
// tool's jobs share it: downloads show segment/preset/quality, conversions show the
// target and how it's done ("Remux (instant…)", "Re-encode because…"), Trimmer clips
// their segment, preset and part ("1 of 3"), plus "Copy file" when done (paste into Discord).
//
// Each row: thumbnail, title, segment, preset, quality, stage, progress %, speed,
// ETA and status. Running/waiting rows can be cancelled; failed or cancelled ones
// retried; finished ones opened, shown in Explorer or have their path copied.
// The rows stay until "Clear finished" (the History page keeps them for good).

import { useState } from "react";
import { api, ApiError } from "../api";
import type { Catalog, Job } from "../types";
import { formatBytes, formatEta, formatSegment } from "../util";

const STAGE: Record<string, string> = {
  prepare: "Preparing", download: "Downloading", convert: "Converting", finalize: "Finishing", done: "Done",
};

interface Props {
  jobs: Job[];
  catalog: Catalog;
  concurrency?: number;
  onUpdateEngine?: () => void;
  onEdit?: (path: string) => void;          // Open a finished picture in Touch Up
}

const PICTURE = /\.(png|jpe?g|webp|gif|bmp|tiff?|avif|heic|heif|ico)$/i;

export function Jobs({ jobs, catalog, concurrency = 2, onUpdateEngine, onEdit }: Props) {
  const [note, setNote] = useState<Record<string, string>>({});
  if (jobs.length === 0) {
    return <div className="jobs empty">Jobs from every tool appear here.</div>;
  }

  async function act(job: Job, path: string, body: unknown = {}, done?: string) {
    try {
      await api(`/api/jobs/${job.id}/${path}`, body);
      if (done) setNote((n) => ({ ...n, [job.id]: done }));
    } catch (e) {
      setNote((n) => ({ ...n, [job.id]: (e as ApiError).body.message }));
    }
  }

  async function copyFile(job: Job) {
    try {
      await api("/api/clipboard/file", { job_id: job.id });
      setNote((n) => ({ ...n, [job.id]: "File copied: paste it into Discord or Explorer" }));
    } catch (e) {
      setNote((n) => ({ ...n, [job.id]: (e as ApiError).body.message }));
    }
  }

  return (
    <div className="jobs">
      {[...jobs].reverse().map((j) => {
        const active = j.status === "queued" || j.status === "running";
        const preset = catalog.presets[j.preset];
        const touching = j.tool === "touchup";
        const converting = j.tool === "converter" || touching;
        const trimming = j.tool === "trimmer";
        const ripping = j.tool === "ripper";
        const designing = j.tool === "design";
        return (
          <div key={j.id} className={"job " + j.status}>
            {j.thumbnail ? <img className="job-thumb" src={j.thumbnail} alt="" /> : <div className="job-thumb" />}
            <div className="job-main">
              <div className="job-title" title={j.title}>{j.title}</div>
              <div className="job-meta">
                {j.batch && <span className="chip" title="Part of a batch">batch</span>}
                {converting ? (
                  <>
                    <span className="chip" title={touching ? "Touch Up" : "File Converter"}>{touching ? "touch up" : "convert"}</span>
                    <span>{touching ? "" : "→ "}{j.target_label}</span>
                    {j.badge && <span title={j.badge}>{j.badge}</span>}
                  </>
                ) : designing ? (
                  <>
                    <span className="chip" title="Website Ripper: design">design</span>
                    <span>{j.count ?? "?"} file{j.count === 1 ? "" : "s"}</span>
                    {j.target_label && <span>{j.target_label}</span>}
                  </>
                ) : ripping ? (
                  <>
                    <span className="chip" title="Website Ripper: images">images</span>
                    <span>{j.count ?? "?"} image{j.count === 1 ? "" : "s"}</span>
                    {j.target_label && <span>{j.target_label}</span>}
                  </>
                ) : trimming ? (
                  <>
                    <span className="chip" title="Clip Trimmer">trim</span>
                    {/* A merge has no one segment: "4 clips merged" says what it is. */}
                    <span>{j.merge ? j.part : formatSegment(j.start, j.end)}</span>
                    <span>{j.target_label ?? j.preset}</span>
                    {j.part && !j.merge && <span>part {j.part}</span>}
                  </>
                ) : (
                  <>
                    <span>{formatSegment(j.start, j.end)}</span>
                    {j.joined && j.part && <span>{j.part}</span>}
                    <span>{preset?.label ?? j.preset}</span>
                    {j.quality && j.quality !== "best" && preset?.kind === "video" && <span>{j.quality}p</span>}
                  </>
                )}
                {j.status === "running" && j.stage && <span className="chip">{STAGE[j.stage] ?? j.stage}</span>}
                {j.status === "done" && j.size != null && <span>{formatBytes(j.size)}</span>}
              </div>
              {active && (
                <div className="progress" aria-label="progress">
                  <div className={"progress-bar" + (j.percent == null ? " indeterminate" : "")}
                       style={{ width: j.percent == null ? undefined : `${Math.max(2, j.percent)}%` }} />
                </div>
              )}
              <div className="job-status">
                {j.status === "queued" && (converting || trimming || ripping || designing ? "Waiting for a free slot"
                  : `Waiting (${concurrency} ${concurrency === 1 ? "download runs" : "downloads run"} at a time)`)}
                {j.status === "running" && (
                  <>
                    {j.label || "Working"}
                    {j.percent != null && ` ${j.percent.toFixed(0)}%`}
                    {j.speed && j.speed !== "N/A" && ` · ${j.speed}`}
                    {j.eta != null && ` · ${formatEta(j.eta)}`}
                  </>
                )}
                {j.status === "done" && <span className="ok">Saved: {(ripping || designing) && j.dest ? j.dest : j.path}</span>}
                {j.status === "cancelled" && "Cancelled (temporary files removed)"}
                {j.status === "error" && j.error && (
                  <span className="err">
                    {j.error.message}
                    {j.error.detail && <details><summary>Details</summary><code>{j.error.detail}</code></details>}
                  </span>
                )}
                {j.warnings.map((w) => <div key={w} className="warnline">{w}</div>)}
                {note[j.id] && <div className="muted">{note[j.id]}</div>}
              </div>
            </div>
            <div className="job-actions">
              {active && <button onClick={() => act(j, "cancel")}>Cancel</button>}
              {j.status === "error" && j.error?.suggest_update && onUpdateEngine && (
                <button className="primary" onClick={onUpdateEngine} title="Get the newest yt-dlp from PyPI, then retry">Update engine</button>
              )}
              {(j.status === "error" || j.status === "cancelled") && !j.batch && (
                <button onClick={() => act(j, "retry")} title={converting ? "Start this conversion again" : trimming ? "Start this export again" : ripping ? "Save these images again" : designing ? "Export these files again" : "Start this download again"}>Retry</button>
              )}
              {j.status === "done" && (
                <>
                  <button className="primary" onClick={() => act(j, "open", { action: "open" })}>{ripping || designing ? "Open folder" : "Open file"}</button>
                  <button onClick={() => act(j, "open", { action: "reveal" })}>Show in folder</button>
                  <button onClick={() => act(j, "open", { action: "copy" }, "Path copied")}>Copy path</button>
                  {trimming && <button onClick={() => void copyFile(j)} title="Put the file itself on the clipboard">Copy file</button>}
                  {onEdit && j.path && !ripping && !designing && PICTURE.test(j.path) && (
                    <button onClick={() => onEdit(j.path!)} title="Open this picture in Touch Up">Edit</button>
                  )}
                </>
              )}
              {!active && <button className="icon" title="Remove from the list (the file stays)" aria-label="Remove from the list (the file stays)" onClick={() => act(j, "remove")}>✕</button>}
            </div>
          </div>
        );
      })}
    </div>
  );
}
