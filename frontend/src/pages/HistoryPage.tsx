// History: every finished or failed job of every tool (downloads,
// conversions, trimmed clips), and every batch with its items and why they failed, from
// data/history.db. Searchable; the Tool menu shows one tool's jobs.
//
//   Jobs       open the file, show it in Explorer, copy its path or link,
//              "Trim again" re-opens the source in the trimmer (to grab another part),
//              "Convert again" puts a converted file's original back in the Converter,
//              a Trimmer clip's "Trim again" re-opens its original with the same segments and
//              preset; "Copy file" puts the file itself on the clipboard (paste into Discord)
//              a Touch Up row's "Edit again" opens the original, or the saved picture if it was pasted
//   Batches    the items and their reasons; open the failed links as a new list,
//              copy the failed list; a batch still running can be shown live
//
// Removing an entry or clearing the history never deletes a file.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { againLabel } from "../homeLogic";
import type { Catalog, HistoryBatch, HistoryEntry } from "../types";
import { formatBytes, formatDate, formatSegment, PLATFORM_NAMES } from "../util";
import { PageHeader } from "./PageHeader";
import { askConfirm } from "../components/ConfirmDialog";

interface Props {
  catalog: Catalog;
  onBack: () => void;
  onTrimAgain: (e: HistoryEntry) => void;
  onConvertAgain: (e: HistoryEntry) => void;
  onEditAgain: (e: HistoryEntry) => void;
  onScanAgain: (e: HistoryEntry) => void;
  onOpenLinks: (urls: string[], title: string) => void;
  onShowBatch: (id: string) => void;
}

const PAGE = 100;
const BATCH_STATUS: Record<string, string> = {
  running: "Running", paused: "Paused", done: "Finished", cancelled: "Cancelled", interrupted: "Interrupted (MAGPIE was closed)",
};
const ITEM_STATUS: Record<string, string> = {
  waiting: "Waiting", running: "Running", paused: "Paused", done: "Done", skipped: "Skipped", failed: "Failed",
  cancelled: "Cancelled", interrupted: "Interrupted",
};

const TOOL_NAMES: Record<string, string> = { downloader: "Download", converter: "Convert", trimmer: "Trim", ripper: "Images", design: "Design",
                                             touchup: "Touch Up" };

/** "0:12.0–0:20.5 + 1 more" for a Trimmer entry's segments. */
function trimSegments(segs: [number | null, number | null][] | undefined): string {
  if (!segs?.length) return "whole clip";
  const first = segs[0][0] == null && segs[0][1] == null ? "whole clip" : formatSegment(segs[0][0], segs[0][1]);
  return segs.length > 1 ? `${first} + ${segs.length - 1} more` : first;
}

export function HistoryPage({ catalog, onBack, onTrimAgain, onConvertAgain, onEditAgain, onScanAgain, onOpenLinks, onShowBatch }: Props) {
  const [tab, setTab] = useState<"downloads" | "batches">("downloads");
  const [q, setQ] = useState("");
  const [onlyFailed, setOnlyFailed] = useState(false);
  const [tool, setTool] = useState<"" | "downloader" | "converter" | "trimmer" | "ripper" | "design" | "touchup">("");
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [batches, setBatches] = useState<HistoryBatch[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [open, setOpen] = useState<HistoryBatch | null>(null);
  const token = useRef(0);

  const load = useCallback(async (offset: number) => {
    const my = ++token.current;
    setLoading(true);
    const params = new URLSearchParams({ kind: tab, q, offset: String(offset), limit: String(PAGE) });
    if (tab === "downloads" && onlyFailed) params.set("status", "error");
    if (tab === "downloads" && tool) params.set("tool", tool);
    try {
      const r = await api<{ total: number; entries?: HistoryEntry[]; batches?: HistoryBatch[] }>(`/api/history?${params}`);
      if (my !== token.current) return;
      setTotal(r.total);
      if (tab === "downloads") setEntries((old) => (offset ? [...old, ...(r.entries ?? [])] : r.entries ?? []));
      else setBatches((old) => (offset ? [...old, ...(r.batches ?? [])] : r.batches ?? []));
    } catch (e) {
      setNote((e as ApiError).body.message);
    } finally {
      if (my === token.current) setLoading(false);
    }
  }, [tab, q, onlyFailed, tool]);

  useEffect(() => {
    const t = setTimeout(() => void load(0), q ? 250 : 0);   // search as you type
    return () => clearTimeout(t);
  }, [load, q]);

  async function act(e: HistoryEntry, action: string, done?: string) {
    try {
      await api(`/api/history/downloads/${e.id}/${action}`, {});
      if (action === "remove") setEntries((l) => l.filter((x) => x.id !== e.id)), setTotal((n) => n - 1);
      setNote(done ?? null);
    } catch (err) {
      setNote((err as ApiError).body.message);
    }
  }

  async function openBatch(b: HistoryBatch) {
    if (open?.id === b.id) return setOpen(null);
    try {
      const r = await api<{ batch: HistoryBatch }>(`/api/history/batches/${b.id}`);
      setOpen(r.batch);
    } catch (e) {
      setNote((e as ApiError).body.message);
    }
  }

  async function batchAct(b: HistoryBatch, action: string) {
    try {
      await api(`/api/history/batches/${b.id}/${action}`, {});
      if (action === "remove") {
        setBatches((l) => l.filter((x) => x.id !== b.id));
        setTotal((n) => n - 1);
        if (open?.id === b.id) setOpen(null);
      }
      setNote(action === "copy_failed" ? "Failed list copied." : null);
    } catch (e) {
      setNote((e as ApiError).body.message);
    }
  }

  async function clearAll() {
    if (!(await askConfirm("Forget the whole history (downloads and conversions)? Your files stay where they are.",
                           { ok: "Forget history", danger: true }))) return;
    await api("/api/history/clear", {}).catch((e: ApiError) => setNote(e.body.message));
    setOpen(null);
    void load(0);
  }

  const failedOf = (b: HistoryBatch) => (b.items ?? []).filter((it) => it.status === "failed" || it.status === "interrupted");
  const shown = tab === "downloads" ? entries.length : batches.length;

  return (
    <section className="page">
      <PageHeader title="History" onBack={onBack}>
        <button className="small" onClick={() => void clearAll()} title="Forget all entries (files stay)">Clear history…</button>
      </PageHeader>
      <div className="history-tools">
        <div className="segmented two" role="tablist">
          <button role="tab" aria-selected={tab === "downloads"} className={tab === "downloads" ? "on" : ""} onClick={() => { setTab("downloads"); setOpen(null); }}>Jobs</button>
          <button role="tab" aria-selected={tab === "batches"} className={tab === "batches" ? "on" : ""} onClick={() => setTab("batches")}>Batches</button>
        </div>
        <input type="search" className="history-search" value={q} placeholder="Search titles, links, files, reasons…" spellCheck={false}
               aria-label="Search the history" onChange={(e) => setQ(e.target.value)} />
        {tab === "downloads" && (
          <>
            <select className="small" value={tool} aria-label="Tool" onChange={(e) => setTool(e.target.value as typeof tool)}>
              <option value="">All tools</option>
              <option value="downloader">Downloads</option>
              <option value="converter">Conversions</option>
              <option value="trimmer">Clips (Trimmer)</option>
              <option value="ripper">Images (Website Ripper)</option>
              <option value="design">Design (Website Ripper)</option>
              <option value="touchup">Pictures (Touch Up)</option>
            </select>
            <label className="check"><input type="checkbox" checked={onlyFailed} onChange={(e) => setOnlyFailed(e.target.checked)} /> Only failed</label>
          </>
        )}
        <span className="muted">{loading ? "Loading…" : `${total} ${total === 1 ? "entry" : "entries"}`}</span>
      </div>
      {note && <div className="note history-note">{note}</div>}

      <div className="page-body history-list">
        {tab === "downloads" && entries.map((e) => {
          const touched = e.tool === "touchup";
          const converted = e.tool === "converter" || touched;
          const trimmed = e.tool === "trimmer";
          const ripped = e.tool === "ripper";
          const designed = e.tool === "design";
          const preset = e.preset && !converted && !trimmed && !ripped && !designed ? catalog.presets[e.preset] : null;
          const trimPreset = trimmed ? (catalog.trim_presets ?? []).find((x) => x.id === e.preset) : null;
          return (
            <div key={e.id} className={"job " + (e.status === "error" ? "error" : "")}>
              {converted || trimmed || ripped || designed
                ? <span className={`badge small tool-${e.tool}`} title={touched ? "Touch Up" : converted ? "File Converter" : trimmed ? "Clip Trimmer" : designed ? "Website Ripper: design" : "Website Ripper: images"}>{TOOL_NAMES[e.tool]}</span>
                : <span className={"badge small platform-" + (e.platform || "other")}>{PLATFORM_NAMES[e.platform] ?? "Other"}</span>}
              <div className="job-main">
                <div className="job-title" title={e.title}>{e.title || e.url}</div>
                <div className="job-meta">
                  <span>{formatDate(e.finished ?? e.created)}</span>
                  {touched ? <span>{e.options?.label ?? e.preset}{e.options?.width ? ` · ${e.options.width}×${e.options.height}` : ""}</span>
                    : converted ? <span>→ {e.options?.label ?? e.preset}</span>
                    : designed ? <><span>{e.options?.count ?? "?"} file{e.options?.count === 1 ? "" : "s"}</span><span>{(e.options?.formats ?? []).map((f) => f.toUpperCase()).join(", ")}</span><span className="muted" title={e.url}>{e.url}</span></>
                    : ripped ? <><span>{e.options?.count ?? "?"} image{e.options?.count === 1 ? "" : "s"}</span><span>{e.options?.save_as === "png" ? "as PNG" : e.options?.save_as === "jpg" ? "as JPG" : "originals"}</span><span className="muted" title={e.url}>{e.url}</span></>
                    : trimmed ? <><span>{e.options?.merge?.length ? `${e.options.merge.length} clips merged` : trimSegments(e.options?.segments)}</span><span>{trimPreset?.label ?? e.options?.label ?? e.preset}</span></>
                    : <span>{formatSegment(e.start, e.end)}</span>}
                  {preset && <span>{preset.label}</span>}
                  {e.quality && e.quality !== "best" && preset?.kind === "video" && <span>{e.quality}p</span>}
                  {e.size != null && <span>{formatBytes(e.size)}</span>}
                  {e.batch_id && <span className="chip">batch</span>}
                </div>
                <div className="job-status">
                  {e.status === "done" && (ripped || designed ? (e.exists ? <span className="ok">{e.dest}</span> : <span className="muted">{e.dest} (moved or deleted)</span>)
                    : e.exists ? <span className="ok">{e.path}</span> : <span className="muted">{e.path} (moved or deleted)</span>)}
                  {e.status === "error" && <span className="err">{e.error?.message}</span>}
                </div>
              </div>
              <div className="job-actions">
                {e.status === "done" && e.exists && (
                  <>
                    {ripped || designed ? <button onClick={() => void act(e, "open")}>Open folder</button> : <>
                    <button onClick={() => void act(e, "open")}>Open file</button>
                    <button onClick={() => void act(e, "reveal")}>Show in folder</button>
                    <button onClick={() => void act(e, "copy", "Path copied.")}>Copy path</button>
                    </>}
                    {trimmed && <button onClick={() => void act(e, "copy_file", "File copied: paste it into Discord or Explorer.")}
                                        title="Put the file itself on the clipboard">Copy file</button>}
                  </>
                )}
                {ripped || designed ? (
                  <>
                    <button className={e.status === "error" ? "primary" : ""} onClick={() => onScanAgain(e)}
                            title={`Scan ${e.url} again in the Website Ripper (${designed ? "Design" : "Images"})`}>Scan again</button>
                    <button className="small" onClick={() => void act(e, "copy_link", "Link copied.")} title="Copy the page link">Copy link</button>
                  </>
                ) : trimmed ? (
                  <button className={e.status === "error" ? "primary" : ""} onClick={() => onTrimAgain(e)}
                          title={e.options?.merge?.length
                            ? `Open all ${e.options.merge.length} clips of this merge in the Trimmer again, in the same order, with the same segments and preset`
                            : `Open the original (${e.url}) in the Trimmer again, with the same segments and preset`}>
                    {e.status === "error" ? "Try again…" : "Trim again…"}
                  </button>
                ) : touched ? (againLabel(e) &&
                  <button className={e.status === "error" ? "primary" : ""} onClick={() => onEditAgain(e)}
                          title={e.url ? `Open the original (${e.url}) in Touch Up again`
                            : "Open the saved picture in Touch Up (it was pasted, so there is no original)"}>
                    {againLabel(e)}…
                  </button>
                ) : converted ? (
                  <button className={e.status === "error" ? "primary" : ""} onClick={() => onConvertAgain(e)}
                          title={`Put the original (${e.url}) back in the Converter with the same settings`}>
                    {e.status === "error" ? "Try again…" : "Convert again…"}
                  </button>
                ) : (
                  <>
                    <button className={e.status === "error" ? "primary" : ""} onClick={() => onTrimAgain(e)}
                            title="Open the source in the trimmer again (to grab another part, or try again)">
                      {e.status === "error" ? "Try again…" : "Trim again…"}
                    </button>
                    <button className="small" onClick={() => void act(e, "copy_link", "Link copied.")} title="Copy the source link">Copy link</button>
                  </>
                )}
                <button className="icon" title="Remove from the history (the file stays)" aria-label="Remove from the history (the file stays)" onClick={() => void act(e, "remove")}>✕</button>
              </div>
            </div>
          );
        })}

        {tab === "batches" && batches.map((b) => {
          const c = b.counts ?? {};
          const isOpen = open?.id === b.id;
          const failed = isOpen && open ? failedOf(open) : [];
          return (
            <div key={b.id} className={"history-batch" + (isOpen ? " open" : "")}>
              <div className="batch-strip" onClick={() => void openBatch(b)} role="button" tabIndex={0}
                   onKeyDown={(ev) => ev.key === "Enter" && void openBatch(b)}>
                <span className="badge small">{b.kind === "playlist" ? "Playlist" : "Links"}</span>
                <b title={b.title}>{b.title}</b>
                <span className="muted">{formatDate(b.created)}</span>
                <span className="muted">{c.done ?? 0} done · {c.skipped ?? 0} skipped · {c.failed ?? 0} failed{c.total != null ? ` of ${c.total}` : ""}</span>
                <span className={"chip status-" + b.status}>{BATCH_STATUS[b.status] ?? b.status}</span>
                <span className="spacer" />
                {b.live && <button className="small" onClick={(ev) => { ev.stopPropagation(); onShowBatch(b.id); }}>Show live</button>}
                <span className="muted">{isOpen ? "▾" : "▸"}</span>
              </div>
              {isOpen && open && (
                <div className="history-items">
                  <div className="row-buttons">
                    {failed.length > 0 && (
                      <>
                        <button className="primary small" onClick={() => onOpenLinks(failed.map((it) => it.url), `Retry: ${b.title}`)}>
                          Open the {failed.length} failed {failed.length === 1 ? "link" : "links"} as a new list
                        </button>
                        <button className="small" onClick={() => void batchAct(b, "copy_failed")}>Copy failed list</button>
                      </>
                    )}
                    {!b.live && <button className="small" onClick={() => void batchAct(b, "remove")}>Remove from history</button>}
                    {b.dest && <span className="muted">Saved to {b.dest}</span>}
                  </div>
                  {(open.items ?? []).map((it) => (
                    <div key={it.item_id} className="history-item">
                      <span className="entry-index">{it.index}</span>
                      <span className={"item-status " + it.status}>{ITEM_STATUS[it.status] ?? it.status}</span>
                      <span className="history-item-title" title={it.url}>{it.title || it.url}</span>
                      {it.reason && <span className={it.status === "failed" ? "err" : "muted"}>{it.reason}</span>}
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}

        {!loading && shown === 0 && (
          <div className="empty-note muted">{q ? "Nothing matches that search." : tab === "downloads" ? "Finished and failed downloads appear here." : "Playlist and pasted-link batches appear here."}</div>
        )}
        {shown < total && (
          <button className="load-more" disabled={loading} onClick={() => void load(shown)}>Show more ({total - shown} left)</button>
        )}
      </div>
    </section>
  );
}
