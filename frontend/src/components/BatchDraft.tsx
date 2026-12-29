// The batch view before downloading: a playlist listing or a pasted list of links.
//
//   - tick rows (Shift-click ticks a range), or type numbers like "1-5, 8, 12-20"
//   - Select all / none / invert act on the rows you can see
//   - filter by title, by length ("under 2 min"), hide already-downloaded videos
//   - click a row to give it its own format/quality, or "Trim…" to set its in/out
//     in the normal preview/trim panel (then come back here)
//   - one Purpose / format / quality / folder for the batch, plus playlist options
//
// Private and deleted entries, and links from sites MAGPIE doesn't support, are greyed out and
// can't be ticked.
// The selection logic itself lives in ../selection.ts (tested on its own).

import { useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { api, ApiError } from "../api";
import { clickRow, invert, NO_FILTER, parseRanges, selectAll, selectNone, selectRanges, visibleRows, type Filter } from "../selection";
import type { BatchDraft, Catalog, Entry, Override, Settings } from "../types";
import { formatBytes, formatTimecode } from "../util";
import { downloaderChoice } from "../exportLogic";
import { DownloaderExport } from "./DownloaderExport";
import { VirtualList } from "./VirtualList";
import { Advanced } from "./Advanced";
import { NamePattern } from "./NamePattern";
import { SaveBar } from "./SaveBar";

export interface BatchStart {
  options: Record<string, unknown>;
  items: Record<string, unknown>[];
}

interface Props {
  draft: BatchDraft;
  overrides: Record<number, Override>;
  catalog: Catalog;
  settings: Settings;
  suggestedDir: string;
  desktop: boolean;
  hidden: boolean;
  loadingMore: boolean;
  busy: boolean;
  onSettings: (patch: Partial<Settings>) => void;
  onOverride: (index: number, o: Override | null) => void;
  onTrim: (entry: Entry) => void;
  onLoadMore: () => void;
  onClose: () => void;
  onBack: () => void; // to the main screen; the list stays open (selection kept)
  onStart: (payload: BatchStart) => void;
}

const ROW_H = 58;
const QUALITY_LABELS: Record<string, string> = { best: "Best", "2160": "2160p", "1440": "1440p", "1080": "1080p", "720": "720p", "480": "480p" };
const LENGTHS: { id: string; label: string; min: number | null; max: number | null }[] = [
  { id: "any", label: "Any length", min: null, max: null },
  { id: "u1", label: "Under 1 min", min: null, max: 60 },
  { id: "u2", label: "Under 2 min", min: null, max: 120 },
  { id: "u5", label: "Under 5 min", min: null, max: 300 },
  { id: "u10", label: "Under 10 min", min: null, max: 600 },
  { id: "o10", label: "10 min or longer", min: 600, max: null },
  { id: "o30", label: "30 min or longer", min: 1800, max: null },
];

function segmentsLabel(o: Override | undefined): string | null {
  const segs = o?.segments;
  if (!segs || segs.length === 0) return null;
  const s = segs[0];
  const first = `${formatTimecode(s.start ?? 0, false)}–${s.end == null ? "end" : formatTimecode(s.end, false)}`;
  return segs.length > 1 ? `${first} +${segs.length - 1}` : first;
}

function seconds(e: Entry, o: Override | undefined): number | null {
  if (o?.segments?.length) {
    let t = 0;
    for (const s of o.segments) {
      const end = s.end ?? e.duration;
      if (end == null) return null;
      t += Math.max(0, end - (s.start ?? 0));
    }
    return t;
  }
  return e.duration;
}

export function BatchDraftView(p: Props) {
  const { draft, catalog, settings, overrides } = p;
  const [sel, setSel] = useState<Set<number>>(() =>
    new Set(draft.kind === "multi" ? draft.entries.filter((e) => e.selectable).map((e) => e.index) : []));
  const anchor = useRef<number | null>(null);
  const [text, setText] = useState("");
  const [length, setLength] = useState("any");
  const [hideArchived, setHideArchived] = useState(false);
  const [rangeText, setRangeText] = useState("");
  const [rangeNote, setRangeNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [editing, setEditing] = useState<number | null>(null);

  // Rows that become unselectable once resolved (a pasted playlist link) lose their tick.
  useEffect(() => {
    setSel((s) => {
      const bad = draft.entries.filter((e) => !e.selectable && s.has(e.index));
      if (!bad.length) return s;
      const next = new Set(s);
      for (const e of bad) next.delete(e.index);
      return next;
    });
  }, [draft.entries]);

  const lengthRule = LENGTHS.find((l) => l.id === length) ?? LENGTHS[0];
  const filter: Filter = { ...NO_FILTER, text, minSeconds: lengthRule.min, maxSeconds: lengthRule.max, hideArchived };
  const visible = useMemo(() => visibleRows(draft.entries, filter),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [draft.entries, text, length, hideArchived]);
  const hiddenCount = draft.entries.length - visible.length;
  const selectableCount = draft.entries.filter((e) => e.selectable).length;
  const byIndex = useMemo(() => new Map(draft.entries.map((e) => [e.index, e])), [draft.entries]);
  const chosen = [...sel].map((i) => byIndex.get(i)).filter((e): e is Entry => !!e && e.selectable);

  function onCheck(e: MouseEvent, entry: Entry) {
    e.stopPropagation();
    // Read the anchor now: the updater runs later, after anchor.current has moved on.
    const from = anchor.current;
    const shift = e.shiftKey;
    setSel((s) => clickRow(s, visible, entry.index, shift, from));
    anchor.current = entry.index;
  }

  function applyRange(replace: boolean) {
    const max = draft.total ?? Math.max(0, ...draft.entries.map((e) => e.index));
    const r = parseRanges(rangeText, max);
    if (!r.ok) {
      setRangeNote({ ok: false, text: r.error });
      return;
    }
    const { selection, skipped } = selectRanges(sel, draft.entries, r.indices, replace);
    setSel(selection);
    const notLoaded = r.indices.filter((i) => !byIndex.has(i)).length;
    setRangeNote({
      ok: true,
      text: `${r.indices.length - skipped} ticked` + (skipped ? ` · ${skipped} skipped (${notLoaded ? `${notLoaded} not loaded yet, ` : ""}private, deleted, unavailable or not supported)` : ""),
    });
  }

  // --- batch output choice (the same settings and picker as the single-video panel) ------
  const { preset, quality, sizeMb } = downloaderChoice(settings, catalog);
  const presetInfo = catalog.presets[preset];
  const dest = settings.download_dir || p.suggestedDir;
  const [free, setFree] = useState<number | null>(null);
  const [folderError, setFolderError] = useState<string | null>(null);
  const template = settings.filename_template;
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      api<{ free: number }>("/api/free-space", { path: dest })
        .then((r) => live && (setFree(r.free), setFolderError(null)))
        .catch((e: ApiError) => live && (setFree(null), setFolderError(e.body.message)));
    }, 300);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [dest]);

  // Items with several segments: separate files, or one joined clip each.
  const multiSeg = chosen.filter((e) => (overrides[e.index]?.segments?.length ?? 0) > 1).length;
  const join = multiSeg > 0 && !!settings.join_segments;

  // Rough size: the length of each chosen item x a typical rate for its format.
  let estimate = 0;
  let unknown = 0;
  for (const e of chosen) {
    const o = overrides[e.index];
    const secs = seconds(e, o);
    const itemPreset = o?.preset ?? preset;
    if (itemPreset === "fit") {                   // Discord ready: at most the size, per file
      estimate += (o?.size_mb ?? sizeMb) * 1e6 * (join ? 1 : Math.max(1, o?.segments?.length ?? 1));
      continue;
    }
    const rate = catalog.typical_rates[itemPreset]?.[o?.quality ?? quality];
    if (secs == null || rate == null) unknown++;
    else estimate += secs * rate;
  }
  const noRoom = free != null && estimate > free;
  const isPlaylist = draft.kind === "playlist";

  function start() {
    const items = chosen.map((e) => {
      const o = overrides[e.index];
      return {
        url: e.url, index: e.index, title: e.title, uploader: e.uploader ?? null, duration: e.duration,
        thumbnail: e.thumbnail, extractor: e.extractor ?? null, id: e.id ?? null,
        ...(o?.preset ? { preset: o.preset } : {}), ...(o?.quality ? { quality: o.quality } : {}),
        ...(o?.size_mb != null ? { size_mb: o.size_mb } : {}),
        ...(o?.segments?.length ? { segments: o.segments } : {}),
      };
    });
    p.onStart({
      options: {
        preset, quality, trim: settings.trim_mode, dest, filename_template: template, size_mb: sizeMb,
        playlist_subfolder: isPlaylist && settings.batch_playlist_subfolder,
        index_prefix: settings.batch_index_prefix, keep_order: settings.batch_keep_order, join,
      },
      items,
    });
  }

  const edit = editing != null ? byIndex.get(editing) ?? null : null;
  const editO = edit ? overrides[edit.index] : undefined;

  return (
    <>
      <section className="stage batch" hidden={p.hidden}>
        <div className="batch-head">
          <button className="back" onClick={p.onBack} title="Back to the main screen (Esc). This list stays open, with your ticks: “Return to the list” brings it back.">← Main screen</button>
          <div className="batch-title">
            <span className={"badge small platform-" + draft.platform}>{isPlaylist ? "Playlist" : "Links"}</span>
            <b title={draft.title}>{draft.title}</b>
            <span className="muted">
              {draft.uploader ? `${draft.uploader} · ` : ""}
              {isPlaylist && draft.total != null ? `${draft.total} videos` : `${draft.entries.length} ${draft.entries.length === 1 ? "link" : "links"}`}
              {draft.more && ` · ${draft.entries.length} listed so far`}
            </span>
          </div>
          <span className="spacer" />
          <button className="icon" title="Close this list (forget the ticks)" aria-label="Close this list (forget the ticks)" onClick={p.onClose}>✕</button>
        </div>

        <div className="batch-tools">
          <button onClick={() => setSel((s) => selectAll(s, visible))} title="Tick every row you can see">All</button>
          <button onClick={() => setSel((s) => selectNone(s, visible))} title="Untick every row you can see">None</button>
          <button onClick={() => setSel((s) => invert(s, visible))} title="Swap ticked and unticked rows">Invert</button>
          <input className="range-input" type="text" spellCheck={false} value={rangeText} placeholder="Numbers: 1-5, 8, 12-20"
                 aria-label="Select by number" onChange={(e) => { setRangeText(e.target.value); setRangeNote(null); }}
                 onKeyDown={(e) => e.key === "Enter" && applyRange(false)} />
          <button onClick={() => applyRange(false)} disabled={!rangeText.trim()} title="Tick these numbers (keeps the other ticks)">Tick</button>
          <span className="spacer" />
          <input className="filter-input" type="search" value={text} placeholder="Filter titles" aria-label="Filter by title"
                 onChange={(e) => setText(e.target.value)} />
          <select value={length} onChange={(e) => setLength(e.target.value)} aria-label="Filter by length">
            {LENGTHS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
          </select>
          <label className="check" title={settings.use_archive ? "Hide videos MAGPIE has downloaded before" : "Turn on “Skip already downloaded” to use this"}>
            <input type="checkbox" checked={hideArchived} disabled={!settings.use_archive} onChange={(e) => setHideArchived(e.target.checked)} />
            Hide already downloaded
          </label>
        </div>
        {rangeNote && <div className={"note range-note" + (rangeNote.ok ? "" : " warn")}>{rangeNote.text}</div>}

        <VirtualList className="batch-list" rows={visible} rowHeight={ROW_H} rowKey={(e) => e.index}
                     onNearEnd={draft.more && !p.loadingMore ? p.onLoadMore : undefined}
                     empty={<div className="jobs empty">{draft.entries.length ? "No rows match the filters." : "Nothing listed."}</div>}
                     render={(e) => {
                       const o = overrides[e.index];
                       const segs = segmentsLabel(o);
                       return (
                         <div className={"entry" + (e.selectable ? "" : " unavailable") + (sel.has(e.index) ? " ticked" : "") + (editing === e.index ? " editing" : "")}
                              onClick={() => e.selectable && setEditing(e.index)} title={e.selectable ? "Click to give this item its own format or trim" : e.detail || e.note}>
                           <input type="checkbox" checked={sel.has(e.index)} disabled={!e.selectable} readOnly
                                  aria-label={`Select ${e.index}. ${e.title}`} onClick={(ev) => onCheck(ev, e)} />
                           <span className="entry-index">{e.index}</span>
                           {e.thumbnail ? <img className="entry-thumb" src={e.thumbnail} alt="" loading="lazy" /> : <div className="entry-thumb" />}
                           <div className="entry-main">
                             <div className="entry-title">{e.status === "pending" ? <span className="muted">{e.url}</span> : e.title}</div>
                             <div className="entry-meta">
                               {draft.kind === "multi" && <span className={"badge small platform-" + e.platform}>{catalogPlatform(e.platform)}</span>}
                               {e.uploader && <span>{e.uploader}</span>}
                               {e.duration != null && <span>{formatTimecode(e.duration, false)}</span>}
                               {e.status === "pending" && <span className="muted">Reading link…</span>}
                               {e.note && <span className={e.status === "error" ? "err" : "warnline"} title={e.detail || e.note}>{e.note}</span>}
                               {e.archived && <span className="chip" title="Already downloaded before (in the archive)">Downloaded</span>}
                               {o?.preset && <span className="chip on">{catalog.presets[o.preset]?.label ?? o.preset}</span>}
                               {o?.quality && <span className="chip on">{QUALITY_LABELS[o.quality] ?? o.quality}</span>}
                               {o?.size_mb != null && <span className="chip on">{o.size_mb} MB</span>}
                               {segs && <span className="chip on" title="Its own in/out">✂ {segs}</span>}
                             </div>
                           </div>
                           {e.selectable && (
                             <button className="small" onClick={(ev) => { ev.stopPropagation(); p.onTrim(e); }} title="Set in/out for this item in the trim panel">Trim…</button>
                           )}
                         </div>
                       );
                     }} />
        <div className="batch-foot muted">
          {sel.size} of {selectableCount} ticked{hiddenCount ? ` · ${hiddenCount} hidden by filters` : ""}
          {p.loadingMore && " · loading more…"}
          {draft.more && !p.loadingMore && <button className="link" onClick={p.onLoadMore}>Load more</button>}
          <span className="spacer" />
          Shift-click a checkbox to tick a range.
        </div>
      </section>

      <aside className="side" hidden={p.hidden}>
        {edit && (
          <div className="card item-editor">
            <div className="field-label">Item {edit.index}</div>
            <div className="entry-title" title={edit.title}>{edit.title}</div>
            <div className="row two">
              <label className="field">
                <span className="field-label">Format</span>
                <select value={editO?.preset ?? ""}
                        onChange={(e) => p.onOverride(edit.index, { ...editO, preset: e.target.value || undefined,
                                                                    ...(e.target.value === "fit" ? {} : { size_mb: undefined }) })}>
                  <option value="">Batch format ({presetInfo.label})</option>
                  {catalog.purposes.map((pp) => (
                    <optgroup key={pp.id} label={pp.label}>
                      {pp.presets.map((id) => <option key={id} value={id}>{catalog.presets[id].label}</option>)}
                    </optgroup>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="field-label">Quality</span>
                <select value={editO?.quality ?? ""} onChange={(e) => p.onOverride(edit.index, { ...editO, quality: e.target.value || undefined })}>
                  <option value="">Batch quality ({QUALITY_LABELS[quality] ?? quality})</option>
                  {catalog.qualities.map((q) => <option key={q} value={q}>{QUALITY_LABELS[q] ?? q}</option>)}
                </select>
              </label>
            </div>
            {(editO?.preset ?? preset) === "fit" && (
              <label className="field">
                <span className="field-label">Size limit for this item (MB)</span>
                <input type="number" min={catalog.fit_limits?.[0] ?? 1} max={catalog.fit_limits?.[1] ?? 4000} step={1}
                       placeholder={`Batch size (${sizeMb} MB)`} value={editO?.size_mb ?? ""}
                       onChange={(e) => {
                         const v = e.target.value === "" ? undefined : Number(e.target.value);
                         const [lo, hi] = catalog.fit_limits ?? [1, 4000];
                         if (v === undefined || (Number.isFinite(v) && v >= lo && v <= hi)) p.onOverride(edit.index, { ...editO, size_mb: v });
                       }} />
              </label>
            )}
            <div className="note">
              {segmentsLabel(editO) ? `Its own in/out: ${segmentsLabel(editO)}.` : "Whole video (no trim)."}
              {editO?.segments?.length ? " Items you trimmed are downloaded even if they're in the archive." : ""}
            </div>
            <div className="row-buttons">
              <button onClick={() => p.onTrim(edit)}>Trim…</button>
              {editO && <button onClick={() => p.onOverride(edit.index, null)}>Use the batch settings</button>}
              <span className="spacer" />
              <button className="small" onClick={() => setEditing(null)}>Done</button>
            </div>
          </div>
        )}

        <div className="card output">
          <DownloaderExport catalog={catalog} settings={settings} onSettings={p.onSettings} label="Export as (whole batch)" />

          <div className="options">
            {isPlaylist && (
              <label className="check"><input type="checkbox" checked={settings.batch_playlist_subfolder}
                       onChange={(e) => p.onSettings({ batch_playlist_subfolder: e.target.checked })} />
                Save into a folder named after the playlist</label>
            )}
            {multiSeg > 0 && (
              <label className="check" title="Fetch only the segments, then join each item's segments into one clip">
                <input type="checkbox" checked={!!settings.join_segments}
                       onChange={(e) => p.onSettings({ join_segments: e.target.checked })} />
                Join each item's segments into one clip ({multiSeg} item{multiSeg === 1 ? " has" : "s have"} several)</label>
            )}
          </div>
        </div>

        <Advanced open={!!settings.advanced_open} onOpen={(o) => p.onSettings({ advanced_open: o })} hint="Numbering, order, skipping, pace, names">
            <NamePattern value={template} onSave={(v) => p.onSettings({ filename_template: v })} />
            <label className="check"><input type="checkbox" checked={settings.batch_index_prefix}
                     onChange={(e) => p.onSettings({ batch_index_prefix: e.target.checked })} />
              Number the files (“01 - Title …”)</label>
            <label className="check" title="On: download in list order, numbered by list position. Off: in the order you ticked them, numbered 1, 2, 3 …">
              <input type="checkbox" checked={settings.batch_keep_order}
                     onChange={(e) => p.onSettings({ batch_keep_order: e.target.checked })} />
              Keep {isPlaylist ? "playlist" : "list"} order</label>
            <label className="check" title="Remembers what was downloaded (data\archive.txt) and skips it next time">
              <input type="checkbox" checked={settings.use_archive} onChange={(e) => p.onSettings({ use_archive: e.target.checked })} />
              Skip already downloaded</label>
            <div className="row two polite">
              <label className="field" title="Wait this long between items, so sites don't rate-limit you">
                <span className="field-label">Pause between items</span>
                <select value={String(settings.batch_delay_seconds)} onChange={(e) => p.onSettings({ batch_delay_seconds: Number(e.target.value) })}>
                  {[0, 1, 3, 5, 10, 20, 30, 60].map((s) => <option key={s} value={s}>{s === 0 ? "none" : `${s} s`}{s === 3 ? " (default)" : ""}</option>)}
                </select>
              </label>
              <label className="field" title="How many downloads run at once (YouTube: never more than 2)">
                <span className="field-label">At once</span>
                <select value={String(settings.concurrency)} onChange={(e) => p.onSettings({ concurrency: Number(e.target.value) })}>
                  {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n}{n === 2 ? " (default)" : ""}</option>)}
                </select>
              </label>
            </div>
        </Advanced>

        <SaveBar folder={dest} recent={settings.recent_dirs ?? []} desktop={p.desktop} onFolder={(d) => p.onSettings({ download_dir: d })}>
          {folderError && <p className="note warn" role="alert">{folderError}</p>}
          {noRoom && <p className="note warn">It may not fit: {formatBytes(free)} free on that drive.</p>}
          <button className="primary big save-go" disabled={!chosen.length || p.busy || !!folderError} onClick={start}
                  title={unknown ? `${unknown} of unknown length` : "The size is a guess from each video's length"}>
            {chosen.length ? `Download ${chosen.length} ${chosen.length === 1 ? "item" : "items"}` : "Tick the videos you want"}
            {chosen.length > 0 && estimate > 0 && <span className="save-size">about {formatBytes(estimate)}</span>}
          </button>
        </SaveBar>
      </aside>
    </>
  );
}

const PLATFORM_NAMES: Record<string, string> = { youtube: "YouTube", twitch: "Twitch", tiktok: "TikTok", x: "X", instagram: "Instagram", soundcloud: "SoundCloud", other: "Other" };
function catalogPlatform(id: string): string {
  return PLATFORM_NAMES[id] ?? id;
}
