// Image Ripper tab: paste a page link, get a grid of every
// image on it, tick some, save them.
//
//   Scan        quick scan (the page's HTML + CSS); starts at once
//   Deep scan   runs the page in a hidden window (JavaScript, lazy images) and adds what it finds
//   Browse it yourself   a visible private window the user drives (scroll, log in, pass a check);
//               "Collect images" here adds what it shows, as often as they like; "Close window" ends it
//   Grid        checkerboard thumbnails served by the app (/ripper/<id>, never the site directly);
//               click ticks, Shift-click ticks a range, double-click opens the big view
//   Save        Original / PNG / JPG into <download folder>\Images\<site>\ (or a folder);
//               copied from the scan's cache, nothing is downloaded twice
//
// Progress arrives over SSE ("ripper" events, passed in by App.tsx through event()).

import { forwardRef, type ReactNode, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { api, apiBlob, ApiError } from "../api";
import { drawPng } from "../draw";
import {
  BIG, DEFAULT_FILTER, RIPPER_DEFAULTS, SOURCE_CHIPS, TYPE_CHIPS, chipCounts, dims, displayName, fewFound, normalizeLink, progressLine,
  listed, rowsFor, selectAtLeast, selectedIds, svgDrawHeight, svgDrawWidth, toggle, visibleImages,
  type RipFilter, type RipSort,
} from "../ripperLogic";
import { clickRow, invert, selectAll, selectNone } from "../selection";
import { formatBytes } from "../util";
import type { AppState, RipImage, RipScan, RipScanSummary, RipperSettings, Settings } from "../types";
import { SaveBar } from "../components/SaveBar";

export interface RipperHandle {
  goBack: () => boolean;
  event: (ev: Record<string, unknown>) => void;
  scanAgain: (url: string, deep: boolean) => void;
}

interface Props {
  state: AppState;
  settings: Settings;
  setSettings: (s: Settings) => void;
  updateSettingsSoon: (patch: Partial<Settings>) => void;
  active: boolean;
  onEdit?: (blob: Blob, name: string) => void;     // Open the image in Touch Up
  switcher?: ReactNode;                       // Website Ripper's Images | Design switch
}

const RANK: Record<RipImage["status"], number> = { pending: 0, loading: 1, done: 2, failed: 2, duplicate: 2, skipped: 2 };
const SOURCE_LABEL: Record<string, string> = Object.fromEntries(SOURCE_CHIPS.map((c) => [c.id, c.label]));
const PHASE: Record<string, string> = { page: "Reading the page", css: "Reading its stylesheets", images: "Loading images",
                                        deep: "Running the page in a hidden window (up to about 45 s)",
                                        browse: "Browse window open", collect: "Collecting", done: "" };

export const RipperTab = forwardRef<RipperHandle, Props>(function RipperTab(p, ref) {
  const { state, settings, setSettings, updateSettingsSoon, active } = p;
  const rs: RipperSettings = useMemo(() => ({ ...RIPPER_DEFAULTS, ...(settings.ripper ?? {}) }), [settings.ripper]);
  const [link, setLink] = useState("");
  const [scan, setScan] = useState<RipScanSummary | null>(null);
  const [images, setImages] = useState<RipImage[]>([]);
  const [filter, setFilter] = useState<RipFilter>({ ...DEFAULT_FILTER, hideTiny: rs.hide_tiny, minWidth: rs.min_width });
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [lightbox, setLightbox] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "scan" | "deep" | "browse" | "save">(null);
  const [banner, setBanner] = useState<{ kind: "info" | "error" | "warn"; text: string } | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const anchor = useRef<number | null>(null);
  const scanId = useRef<string | null>(null);
  scanId.current = scan?.id ?? null;
  const sort = rs.sort as RipSort;

  const setRipper = useCallback((patch: Partial<RipperSettings>) => {
    const next = { ...rs, ...patch };
    setSettings({ ...settings, ripper: next });
    updateSettingsSoon({ ripper: next });
  }, [rs, settings, setSettings, updateSettingsSoon]);

  // ---- scan state from the server ------------------------------------------------------------------

  const mergeImages = useCallback((changed: RipImage[]) => {
    if (!changed.length) return;
    setImages((list) => {
      const pos = new Map(list.map((im, i) => [im.id, i]));
      const next = list.slice();
      for (const im of changed) {
        const i = pos.get(im.id);
        if (i == null) {
          pos.set(im.id, next.length);
          next.push(im);
        } else if (RANK[im.status] >= RANK[next[i].status]) next[i] = im;
      }
      return next;
    });
  }, []);

  const load = useCallback(async (id: string) => {
    try {
      const r = await api<{ scan: RipScan }>(`/api/ripper/${id}`);
      if (scanId.current !== id) return;
      const { images: imgs, ...summary } = r.scan;
      setScan(summary);
      mergeImages(imgs);
    } catch {
      /* the next event brings it */
    }
  }, [mergeImages]);

  async function forget(id: string | null) {
    if (id) await api(`/api/ripper/${id}`, undefined, "DELETE").catch(() => undefined);
  }

  async function startScan(mode: "quick" | "deep" | "browse", urlText = link) {
    const url = normalizeLink(urlText);
    if (!url) {
      setBanner({ kind: "error", text: "Paste the link of a web page first." });
      return;
    }
    setBusy(mode === "quick" ? "scan" : mode);
    setBanner(null);
    try {
      const sameScan = mode !== "quick" && scan && scan.status !== "running" && normalizeLink(scan.url) === url;
      if (sameScan) {
        const r = await api<{ scan: RipScan }>("/api/ripper/scan", { scan_id: scan!.id, mode });
        setScan(r.scan);
      } else {
        const old = scan?.id ?? null;
        const r = await api<{ scan: RipScan }>("/api/ripper/scan", { url, mode });
        const { images: imgs, ...summary } = r.scan;
        scanId.current = summary.id;
        setScan(summary);
        setImages(imgs);
        setSel(new Set());
        anchor.current = null;
        setFilter((f) => ({ ...f, types: [], sources: [], text: "" }));   // a new page: show everything again
        setLightbox(null);
        setLink(urlText.trim());
        void forget(old);
        void load(summary.id);
      }
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? String(e) });
    } finally {
      setBusy(null);
    }
  }

  async function stop() {
    if (scan) await api(`/api/ripper/${scan.id}/stop`, {}).catch(() => undefined);
  }

  async function collect() {
    if (!scan) return;
    try {
      await api(`/api/ripper/${scan.id}/collect`, {});
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? String(e) });
    }
  }

  async function clear() {
    const old = scan?.id ?? null;
    setScan(null);
    setImages([]);
    setSel(new Set());
    setLightbox(null);
    setBanner(null);
    await forget(old);
  }

  useImperativeHandle(ref, () => ({
    goBack: () => {
      if (lightbox) {
        setLightbox(null);
        return true;
      }
      return false;
    },
    event: (ev) => {
      if (ev.type === "ripper_removed") return;
      const s = ev.scan as RipScanSummary | undefined;
      if (!s || s.id !== scanId.current) return;
      setScan(s);
      mergeImages((ev.images as RipImage[]) ?? []);
    },
    scanAgain: (url, deep) => {
      setLink(url);
      void startScan(deep ? "deep" : "quick", url);
    },
  }));

  // ---- the grid ------------------------------------------------------------------------------------

  const visible = useMemo(() => visibleImages(images, filter, sort), [images, filter, sort]);
  const rows = useMemo(() => rowsFor(images, visible), [images, visible]);
  const ids = useMemo(() => selectedIds(images, sel), [images, sel]);
  const counts = useMemo(() => chipCounts(images), [images]);
  const posOf = useMemo(() => new Map(images.map((im, i) => [im.id, i + 1])), [images]);
  const hiddenByFilter = images.filter(listed).length - visible.length;
  const selBytes = images.filter((im) => ids.includes(im.id)).reduce((n, im) => n + im.size, 0);
  const box = lightbox ? images.find((im) => im.id === lightbox) ?? null : null;

  async function editImage(im: RipImage) {
    try {
      const r = await fetch(im.src!, { credentials: "same-origin" });
      if (!r.ok) throw new Error(String(r.status));
      const blob = await r.blob();
      setLightbox(null);
      p.onEdit?.(blob, `${im.name || "image"}.${(im.ext || "png").replace(/^\./, "")}`);
    } catch {
      setBanner({ kind: "error", text: "MAGPIE couldn't open that image for editing." });
    }
  }

  function tick(im: RipImage, shift: boolean) {
    const index = posOf.get(im.id)!;
    const from = anchor.current;            // read now: the updater runs later, after the anchor moved
    setSel((s) => clickRow(s, rows, index, shift, from));
    anchor.current = index;
  }

  function setF(patch: Partial<RipFilter>) {
    setFilter((f) => ({ ...f, ...patch }));
    if (patch.hideTiny !== undefined) setRipper({ hide_tiny: patch.hideTiny });
    if (patch.minWidth !== undefined) setRipper({ min_width: patch.minWidth });
  }

  // Lightbox keys: ← → move through the visible grid, Space ticks.
  useEffect(() => {
    if (!box || !active) return;
    function onKey(e: KeyboardEvent) {
      if ((e.target as HTMLElement).closest("input, select, textarea")) return;
      const i = visible.findIndex((im) => im.id === box!.id);
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        const next = visible[i + (e.key === "ArrowRight" ? 1 : -1)];
        if (next) setLightbox(next.id);
        e.preventDefault();
      } else if (e.key === " " && box!.status === "done") {
        tick(box!, false);
        e.preventDefault();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // ---- copy ----------------------------------------------------------------------------------------

  function flash(text: string) {
    setCopied(text);
    window.setTimeout(() => setCopied((c) => (c === text ? null : c)), 2500);
  }

  async function copyImage(im: RipImage) {
    try {
      const w = im.type === "SVG" ? svgDrawWidth(im.width) : 0;
      const blob = await drawPng(im.src!, w, im.type === "SVG" ? svgDrawHeight(im, w) : 0);
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
      flash("Image copied: paste it into an editor, Discord or a document.");
    } catch {
      try {          // the window refused: put the file itself on the clipboard instead
        await api("/api/ripper/copy", { id: im.id, what: "file" });
        flash("Copied as a file: paste it into Explorer or Discord.");
      } catch (e) {
        flash((e as ApiError).body?.message ?? "Couldn't copy the image.");
      }
    }
  }

  async function copyUrl(im: RipImage, url?: string) {
    try {
      if (url) await navigator.clipboard.writeText(url);
      else await api("/api/ripper/copy", { id: im.id, what: "url" });
      flash("Link copied.");
    } catch (e) {
      flash((e as ApiError).body?.message ?? "Couldn't copy the link.");
    }
  }

  // ---- saving --------------------------------------------------------------------------------------

  async function drawSvgs(list: { id: string; width: number }[]) {
    for (const { id, width } of list) {
      const im = images.find((x) => x.id === id);
      if (!im?.src) continue;
      const blob = await drawPng(im.src, width, svgDrawHeight(im, width));
      await apiBlob(`/api/ripper/raster/${id}?w=${width}`, blob, "image/png");
    }
  }

  async function save() {
    if (!scan || !ids.length) return;
    setBusy("save");
    setBanner(null);
    const body = { scan_id: scan.id, ids, save_as: rs.save_as, dest_mode: rs.dest_mode, dest: rs.dest };
    try {
      if (rs.save_as !== "original") {
        const svgs = images.filter((im) => ids.includes(im.id) && im.type === "SVG");
        await drawSvgs(svgs.map((im) => ({ id: im.id, width: svgDrawWidth(im.width) })));
      }
      let r: { job: { count?: number }; dest: string };
      try {
        r = await api("/api/ripper/download", body);
      } catch (e) {
        const err = e as ApiError;
        if (err.body?.code !== "svg_not_drawn") throw e;
        await drawSvgs(JSON.parse(err.body.detail || "[]"));      // drawn at the size the server wants
        r = await api("/api/ripper/download", body);
      }
      setBanner({ kind: "info", text: `Saving ${ids.length} image${ids.length === 1 ? "" : "s"} to ${r.dest}. Follow it in the Jobs panel below.` });
      setSel(new Set());
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? `Couldn't save: ${(e as Error).message ?? e}` });
    } finally {
      setBusy(null);
    }
  }

  const running = scan?.status === "running";
  const browsing = running && (scan?.phase === "browse" || scan?.phase === "collect");
  const siteFolder = `${settings.download_dir ?? state.suggested_download_dir}\\Images\\${scan?.site ?? "<site>"}`;
  const folderMissing = rs.dest_mode === "folder" && !rs.dest;
  const recent = settings.recent_dirs ?? [];

  // ---- render --------------------------------------------------------------------------------------

  return (
    <div className="tab-pane" hidden={!active}>
      <div className="tab-bar rip-bar">
        {p.switcher}
        <form className="addbar" onSubmit={(e) => { e.preventDefault(); void startScan("quick"); }}>
          <input type="text" className="path-input" placeholder="Paste a web page link (https://…)" value={link}
                 onChange={(e) => setLink(e.target.value)} aria-label="Page link" spellCheck={false}
                 onPaste={(e) => {
                   const t = e.clipboardData.getData("text").trim();
                   if (t && !link.trim() && /^(https?:\/\/)?[\w.-]+\.[a-z]{2,}/i.test(t)) {
                     e.preventDefault();
                     setLink(t);
                     void startScan("quick", t);
                   }
                 }} />
          <button type="submit" className="primary" disabled={!link.trim() || busy !== null || running}>Scan</button>
          <button type="button" disabled={!link.trim() || busy !== null || running} onClick={() => void startScan("deep")}
                  title="Run the page like a browser (JavaScript, lazy images) in a hidden window, then collect the images">
            Deep scan
          </button>
          <button type="button" disabled={!link.trim() || busy !== null || running} onClick={() => void startScan("browse")}
                  title="Open the page in a private MAGPIE window: scroll, log in or get past a check yourself, then press Collect images here">
            Browse it yourself
          </button>
        </form>
      </div>

      {banner && (
        <div className={`banner ${banner.kind}`} role={banner.kind === "error" ? "alert" : "status"}>
          <div className="banner-text">{banner.text}</div>
          <button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setBanner(null)}>✕</button>
        </div>
      )}

      <main className="workspace">
        <section className="stage rip-stage">
          {!scan ? (
            <div className="empty-stage">
              <h1>Save the images of a web page</h1>
              <p>Paste a page link and press <b>Scan</b>. MAGPIE finds its logos, banners, photos, icons and backgrounds and
                 shows them here; tick the ones you want and save them. No “Save image as…”, no digging through Inspect.</p>
              <p className="note">Missing images? <b>Deep scan</b> runs the page like a browser first. Only the page you paste and
                 the images it uses are fetched; never anything on this computer or your network.</p>
              <p className="note">Behind a login or a “prove you're human” check? <b>Browse it yourself</b> opens the page in a
                 private window: you get past it, MAGPIE collects what you see.</p>
              <p className="note rights">Only save images you have the right to use.</p>
            </div>
          ) : (
            <>
              <div className="rip-head">
                <div className="rip-title">
                  <b title={scan.final_url}>{scan.title || scan.site}</b>
                  <span className="muted" title={scan.final_url}>{scan.site}</span>
                  {scan.modes.map((m) => <span key={m} className="chip">{m === "deep" ? "deep scan" : m === "browse" ? "browsed" : "quick scan"}</span>)}
                </div>
                <div className="rip-progress">
                  {running && !browsing && <span className="rip-phase">{PHASE[scan.phase]}…</span>}
                  <span>{progressLine(scan)}</span>
                  {scan.total_bytes > 0 && <span className="muted">{formatBytes(scan.total_bytes)}</span>}
                  <span className="spacer" />
                  {browsing ? null
                    : running ? <button className="small" onClick={() => void stop()}>Stop</button>
                           : <button className="small" onClick={() => void clear()} title="Forget this scan and delete its cached images">Clear</button>}
                </div>
                {running && !browsing && scan.counts.found > 0 && (
                  <div className="progress"><div className="progress-bar" style={{ width: `${Math.max(2, (100 * (scan.counts.loaded + scan.counts.failed)) / Math.max(1, scan.counts.found))}%` }} /></div>
                )}
              </div>

              {browsing && (
                <div className="banner info inline rip-browse" role="status">
                  <div className="banner-text">
                    <b>{scan.phase === "collect" ? "Collecting…" : "A MAGPIE window shows the page."}</b>{" "}
                    {scan.note || "Scroll, open tabs, log in or get past a check yourself, then press Collect images."}{" "}
                    <span className="muted">It's private: nothing is kept when it closes.</span>
                  </div>
                  <button className="primary" disabled={scan.phase === "collect"} onClick={() => void collect()}>Collect images</button>
                  <button onClick={() => void stop()} title="Close the browse window (the images collected stay here)">Close window</button>
                </div>
              )}
              {scan.wall && !running && (
                <div className="banner warn inline" role="alert">
                  <div className="banner-text"><b>{scan.wall.kind === "bot_check" ? "Bot check: stopped." : "Login wall: stopped."}</b> {scan.wall.reason}</div>
                  {scan.wall.kind === "bot_check" && !scan.modes.includes("deep") && (
                    <button className="primary" disabled={busy !== null} onClick={() => void startScan("deep", scan.url)}>Deep scan</button>
                  )}
                  <button disabled={busy !== null} onClick={() => void startScan("browse", scan.url)}>Browse it yourself</button>
                </div>
              )}
              {scan.error && !scan.wall && (
                <div className="banner error inline" role="alert"><div className="banner-text">{scan.error}</div></div>
              )}
              {scan.limit && <div className="banner warn inline" role="status"><div className="banner-text">{scan.limit} Change the limits in Settings.</div></div>}
              {scan.note && !running && <div className="note">{scan.note}</div>}
              {!running && scan.modes.includes("deep") && !scan.modes.includes("browse") && !scan.wall && (
                <div className="note">Still missing some? <button className="link" disabled={busy !== null}
                  onClick={() => void startScan("browse", scan.url)}>Browse it yourself</button> and collect what you see.</div>
              )}
              {!running && !scan.wall && !scan.modes.includes("deep") && (
                <div className={`banner ${fewFound(scan) ? "warn" : "info"} inline rip-deep-hint`} role="status">
                  <div className="banner-text">
                    {fewFound(scan)
                      ? <><b>{scan.counts.loaded ? `Only ${scan.counts.loaded} image${scan.counts.loaded === 1 ? "" : "s"} found.` : "No images found."}</b> This page probably builds its images with JavaScript. Deep scan runs it like a browser.</>
                      : <>Missing images? Deep scan runs the page like a browser.</>}
                  </div>
                  <button className={fewFound(scan) ? "primary" : ""} disabled={busy !== null}
                          onClick={() => void startScan("deep", scan.url)}>Deep scan</button>
                  <button disabled={busy !== null} onClick={() => void startScan("browse", scan.url)}
                          title="Open the page in a private window you drive yourself">Browse it yourself</button>
                </div>
              )}

              {(images.some(listed) || running) && <>
              <div className="selection-row rip-tools">
                <span className="selection-total">{visible.length} shown{hiddenByFilter > 0 ? ` · ${hiddenByFilter} hidden by filters` : ""} · <b>{ids.length} ticked</b></span>
                <button className="small" onClick={() => setSel((s) => selectAll(s, rows))}>All</button>
                <button className="small" onClick={() => setSel((s) => selectNone(s, rows))}>None</button>
                <button className="small" onClick={() => setSel((s) => invert(s, rows))}>Invert</button>
                <button className="small" onClick={() => setSel((s) => selectAtLeast(s, images, visible))}
                        title={`Tick every shown image at least ${BIG} px wide`}>All ≥ {BIG} px</button>
                <span className="spacer" />
                <label className="inline-field">Sort
                  <select className="small" value={sort} onChange={(e) => setRipper({ sort: e.target.value as RipSort })}>
                    <option value="page">Page order</option>
                    <option value="size">File size</option>
                    <option value="dims">Dimensions</option>
                  </select>
                </label>
              </div>

              <div className="rip-grid" role="listbox" aria-multiselectable="true" aria-label="Images found">
                {visible.map((im) => {
                  const index = posOf.get(im.id)!;
                  const on = sel.has(index);
                  const ok = im.status === "done";
                  return (
                    <div key={im.id} role="option" aria-selected={on} tabIndex={0}
                         className={`rip-card${on ? " ticked" : ""}${ok ? "" : ` ${im.status}`}`}
                         title={`${displayName(im)}\n${im.url || "(inline)"}${im.alt ? `\n“${im.alt}”` : ""}\nDouble-click for the big view`}
                         onClick={(e) => ok && tick(im, e.shiftKey)}
                         onDoubleClick={() => setLightbox(im.id)}
                         onKeyDown={(e) => {
                           if (e.key === "Enter") setLightbox(im.id);
                           else if (e.key === " " && ok) { e.preventDefault(); tick(im, e.shiftKey); }
                         }}>
                      <div className="rip-thumb checker">
                        {ok && im.src ? <img src={im.src} alt={im.alt} loading="lazy" decoding="async" draggable={false} />
                          : im.status === "failed" || im.status === "skipped"
                            ? <span className="rip-fail">{im.status === "failed" ? "Couldn't load" : "Skipped"}<small>{im.error}</small></span>
                            : <span className="rip-wait">Loading…</span>}
                        {ok && <input type="checkbox" className="rip-check" checked={on} readOnly tabIndex={-1} aria-hidden />}
                        {ok && im.type && <span className={`rip-type t-${im.type.toLowerCase()}`}>{im.type}{im.animated ? " ▶" : ""}</span>}
                        {ok && im.src && p.onEdit && (
                          <button className="small rip-edit" title="Open this image in Touch Up" aria-label={`Edit ${displayName(im)} in Touch Up`}
                                  onClick={(e) => { e.stopPropagation(); void editImage(im); }}
                                  onDoubleClick={(e) => e.stopPropagation()}
                                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") e.stopPropagation(); }}>Edit</button>
                        )}
                      </div>
                      <div className="rip-meta">
                        <span className="rip-name">{displayName(im)}</span>
                        <span className="rip-line">
                          {ok && <span>{dims(im)}</span>}
                          {ok && <span>{formatBytes(im.size)}</span>}
                          <span className="rip-src" title={im.note}>{im.sources.map((s) => SOURCE_LABEL[s] ?? s).join(" · ")}</span>
                          {im.full_size && <span className="tag" title={`Full size found (the page used ${im.page_url})`}>full</span>}
                        </span>
                      </div>
                    </div>
                  );
                })}
                {visible.length === 0 && !running && (
                  <p className="note rip-none">{images.some(listed) ? "No image matches the filters." : scan.error || scan.wall ? "" : "No images found on this page."}</p>
                )}
              </div>
              <p className="note">Click to tick, Shift-click for a range, double-click (or Enter) for the big view. Edit opens the image in Touch Up.</p>
              </>}
            </>
          )}
        </section>

        <aside className="side">
          <div className="card">
            <div className="field-label">Show</div>
            <div className="chips" role="group" aria-label="Types">
              {TYPE_CHIPS.map((t) => (
                <button key={t} className={`chip-btn${filter.types.includes(t) ? " on" : ""}`} disabled={!counts.types[t] && !filter.types.includes(t)}
                        onClick={() => setF({ types: toggle(filter.types, t) })}>
                  {t}{counts.types[t] ? <span className="muted"> {counts.types[t]}</span> : null}
                </button>
              ))}
            </div>
            <label className="check"><input type="checkbox" checked={filter.hideTiny} onChange={(e) => setF({ hideTiny: e.target.checked })} />
              Hide tiny <span className="muted">(under 32 px, tracking pixels)</span></label>
            <label className="check"><input type="checkbox" checked={filter.hideFailed} onChange={(e) => setF({ hideFailed: e.target.checked })} />
              Hide the ones that couldn't load</label>
            <label className="field inline-field">Minimum width
              <input type="number" min={0} max={20000} step={50} value={filter.minWidth || ""} placeholder="any"
                     onChange={(e) => setF({ minWidth: Math.max(0, Math.min(20000, parseInt(e.target.value || "0", 10) || 0)) })}
                     style={{ width: 90 }} /> px
            </label>
            <div className="field-label" style={{ marginTop: 8 }}>Found in</div>
            <div className="chips" role="group" aria-label="Sources">
              {SOURCE_CHIPS.filter((c) => counts.sources[c.id] || filter.sources.includes(c.id)).map((c) => (
                <button key={c.id} title={c.hint} className={`chip-btn${filter.sources.includes(c.id) ? " on" : ""}`}
                        onClick={() => setF({ sources: toggle(filter.sources, c.id) })}>
                  {c.label}<span className="muted"> {counts.sources[c.id] ?? 0}</span>
                </button>
              ))}
              {!Object.keys(counts.sources).length && <span className="note">Nothing yet.</span>}
            </div>
            <input type="search" placeholder="Search names, links, alt text" value={filter.text} style={{ marginTop: 8, width: "100%" }}
                   onChange={(e) => setF({ text: e.target.value })} aria-label="Search images" />
          </div>

          <div className="card">
            <div className="field-label">Save as</div>
            <div className="segmented" role="radiogroup" aria-label="Save as">
              {(["original", "png", "jpg"] as const).map((v) => (
                <button key={v} role="radio" aria-checked={rs.save_as === v} className={rs.save_as === v ? "on" : ""}
                        onClick={() => setRipper({ save_as: v })}>{v === "original" ? "Original" : v.toUpperCase()}</button>
              ))}
            </div>
            {rs.save_as !== "original" && <p className="note block">
              {rs.save_as === "png" ? "Transparency is kept. SVGs are drawn at least 1024 px wide." : "See-through parts turn white. SVGs are drawn at least 1024 px wide."}
            </p>}
          </div>

          <SaveBar folder={rs.dest_mode === "folder" ? rs.dest : null} recent={recent} desktop={state.desktop} startAt={rs.dest ?? settings.download_dir}
                   places={[{ label: `Images\\${scan?.site ?? "website name"}`, hint: siteFolder, on: rs.dest_mode === "site", pick: () => setRipper({ dest_mode: "site" }) }]}
                   onFolder={(d) => setRipper({ dest_mode: "folder", dest: d })}>
            {folderMissing && <p className="note warn">Choose the folder to save to.</p>}
            <button className="primary big save-go" disabled={!ids.length || busy === "save" || folderMissing} onClick={() => void save()}
                    title="Copied from the scan: nothing is downloaded again">
              {busy === "save" ? "Starting…" : ids.length ? `Download ${ids.length} image${ids.length === 1 ? "" : "s"}` : "Tick the images you want"}
              {ids.length > 0 && selBytes > 0 && <span className="save-size">{formatBytes(selBytes)}</span>}
            </button>
            <p className="note rights">Only save images you have the right to use.</p>
          </SaveBar>
        </aside>
      </main>

      {box && (
        <div className="rip-lightbox" role="dialog" aria-label="Image" onClick={(e) => e.target === e.currentTarget && setLightbox(null)}>
          <div className="rip-lb-body">
            <div className="rip-lb-img checker">
              {box.src ? <img src={box.src} alt={box.alt} /> : <span className="rip-fail">{box.error || "Not loaded"}</span>}
            </div>
            <div className="rip-lb-info">
              <div className="rip-lb-title"><b>{displayName(box)}</b>
                <button className="icon" title="Close (Esc)" aria-label="Close (Esc)" onClick={() => setLightbox(null)}>✕</button></div>
              <div className="rip-line">
                {box.type && <span className="chip">{box.type}{box.animated ? " (animated)" : ""}</span>}
                {box.status === "done" && <span>{dims(box)}</span>}
                {box.status === "done" && <span>{formatBytes(box.size)}</span>}
                <span>found in {box.sources.map((s) => SOURCE_LABEL[s] ?? s).join(", ")}{box.note ? ` (${box.note})` : ""}</span>
              </div>
              {box.alt && <div className="muted">“{box.alt}”</div>}
              {box.url ? <code className="rip-url">{box.url}</code> : <div className="muted">Part of the page itself (inline), so it has no link.</div>}
              {box.full_size && <div className="note">Full size found. The page showed a smaller copy: <code className="inline">{box.page_url}</code></div>}
              {box.status === "failed" && <div className="note warn">{box.error}</div>}
              {box.other_sizes.length > 0 && (
                <details>
                  <summary>Other sizes on the page ({box.other_sizes.length})</summary>
                  <ul className="rip-sizes">
                    {box.other_sizes.slice(0, 30).map((o) => (
                      <li key={o.url}><button className="link" onClick={() => void copyUrl(box, o.url)} title="Copy this link">copy</button>
                        <span className="muted">{o.descriptor || "1x"}</span> <code className="inline">{o.url}</code></li>
                    ))}
                  </ul>
                </details>
              )}
              <div className="row-buttons">
                {box.status === "done" && (
                  <button className={sel.has(posOf.get(box.id)!) ? "on" : ""} onClick={() => tick(box, false)}>
                    {sel.has(posOf.get(box.id)!) ? "Ticked ✓" : "Tick"}
                  </button>
                )}
                {box.status === "done" && <button onClick={() => void copyImage(box)}>Copy image</button>}
                {box.status === "done" && box.src && p.onEdit && (
                  <button onClick={() => void editImage(box)} title="Open this image in Touch Up">Edit</button>
                )}
                {box.url && <button onClick={() => void copyUrl(box)}>Copy URL</button>}
              </div>
              {copied && <div className="note ok">{copied}</div>}
              <p className="note">← → for the previous / next image, Space ticks, Esc closes.</p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
});
