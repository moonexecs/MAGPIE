// Design Ripper tab: paste a page link, get its
// colours, fonts and the rest of its visual system, ready to copy or export.
//
//   Scan        quick scan (the page's HTML + CSS + font files' names); starts at once
//   Deep scan   runs the page in a hidden window: measured colours, the fonts it really draws
//   Browse it yourself   a visible private window the user drives; "Collect design" reads it
//   Results     cards: Palette · Fonts · Type scale · Contrast · Tokens · Effects · Layout ·
//               Brand · Built with (components/design/DesignCards.tsx)
//   Export      ASE / GPL / CSS / JSON / palette.png / summary text into
//               <download folder>\Design\<site>\ (or a folder), as one job in the shared panel
//
// Progress arrives over SSE ("design" events, passed in by App.tsx through event()).
// Font previews are opt-in: the cached file's bytes come from /api/design/font/<id> and are
// loaded with new FontFace(name, bytes) (the window's CSP has no font-src for blob: URLs).

import { forwardRef, type ReactNode, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { api, apiBlob, apiBytes, ApiError } from "../api";
import {
  BrandCard, BuiltWithCard, ContrastCard, EffectsCard, FontsCard, LayoutCard, PaletteCard, SECTIONS, TokensCard,
  TypeScaleCard,
} from "../components/design/DesignCards";
import { drawPaletteSheet } from "../components/design/paletteSheet";
import {
  DESIGN_DEFAULTS, FORMATS, PHASE, previewFamily, sectionHasContent, siteFolder, splitPalette, thinReport, toggleFormat,
} from "../designLogic";
import { SaveBar } from "../components/SaveBar";
import { normalizeLink } from "../ripperLogic";
import type { AppState, DesignReport, DesignScan, DesignScanSummary, DesignSettings, FontFamily, Settings } from "../types";

export interface DesignHandle {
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
  onImages: (url: string) => void;          // "Get all images": the Image Ripper with this page
  switcher?: ReactNode;                       // Website Ripper's Images | Design switch
}

export const DesignTab = forwardRef<DesignHandle, Props>(function DesignTab(p, ref) {
  const { state, settings, setSettings, updateSettingsSoon, active } = p;
  const ds: DesignSettings = useMemo(() => ({ ...DESIGN_DEFAULTS, ...(settings.design ?? {}) }), [settings.design]);
  const [link, setLink] = useState("");
  const [scan, setScan] = useState<DesignScanSummary | null>(null);
  const [report, setReport] = useState<DesignReport | null>(null);
  const [busy, setBusy] = useState<null | "scan" | "deep" | "browse" | "export">(null);
  const [banner, setBanner] = useState<{ kind: "info" | "error" | "warn"; text: string } | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [loadedFonts, setLoadedFonts] = useState<Set<string>>(new Set());
  const [failedFonts, setFailedFonts] = useState<Set<string>>(new Set());
  const scanId = useRef<string | null>(null);
  const fontsTried = useRef<Set<string>>(new Set());
  const stage = useRef<HTMLElement>(null);
  scanId.current = scan?.id ?? null;

  const setDesign = useCallback((patch: Partial<DesignSettings>) => {
    const next = { ...ds, ...patch };
    setSettings({ ...settings, design: next });
    updateSettingsSoon({ design: next });
  }, [ds, settings, setSettings, updateSettingsSoon]);

  // ---- scan state from the server ------------------------------------------------------------------

  const load = useCallback(async (id: string) => {
    try {
      const r = await api<{ scan: DesignScan }>(`/api/design/${id}`);
      if (scanId.current !== id) return;
      const { images: _imgs, design, ...summary } = r.scan;
      setScan(summary);
      if (design) setReport(design);
    } catch {
      /* the next event brings it */
    }
  }, []);

  async function forget(id: string | null) {
    if (id) await api(`/api/design/${id}`, undefined, "DELETE").catch(() => undefined);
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
        const r = await api<{ scan: DesignScan }>("/api/design/scan", { scan_id: scan!.id, mode });
        const { images: _i, design: _d, ...summary } = r.scan;
        setScan(summary);
      } else {
        const old = scan?.id ?? null;
        const r = await api<{ scan: DesignScan }>("/api/design/scan", { url, mode });
        const { images: _i, design, ...summary } = r.scan;
        scanId.current = summary.id;
        setScan(summary);
        setReport(design);
        setLink(urlText.trim());
        fontsTried.current = new Set();
        setLoadedFonts(new Set());
        setFailedFonts(new Set());
        stage.current?.scrollTo({ top: 0 });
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
    if (scan) await api(`/api/design/${scan.id}/stop`, {}).catch(() => undefined);
  }

  async function collect() {
    if (!scan) return;
    try {
      await api(`/api/design/${scan.id}/collect`, {});
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? String(e) });
    }
  }

  async function close() {
    const old = scan?.id ?? null;
    setScan(null);
    setReport(null);
    setBanner(null);
    await forget(old);
  }

  useImperativeHandle(ref, () => ({
    goBack: () => false,
    event: (ev) => {
      if (ev.type === "design_removed") return;
      const s = ev.scan as DesignScanSummary | undefined;
      if (!s || s.id !== scanId.current) return;
      setScan(s);
      if (ev.report) setReport(ev.report as DesignReport);
    },
    scanAgain: (url, deep) => {
      setLink(url);
      void startScan(deep ? "deep" : "quick", url);
    },
  }));

  // ---- font previews (opt-in) ----------------------------------------------------------------------

  useEffect(() => {
    if (!ds.font_preview || !report) return;
    const ids = report.fonts.families.map((f) => f.preview).filter((id) => id && !fontsTried.current.has(id));
    for (const id of ids) {
      fontsTried.current.add(id);
      void (async () => {
        try {
          const bytes = await apiBytes(`/api/design/font/${encodeURIComponent(id)}`);
          const face = new FontFace(previewFamily(id), bytes);
          await face.load();
          document.fonts.add(face);
          setLoadedFonts((s) => new Set(s).add(id));
        } catch {
          setFailedFonts((s) => new Set(s).add(id));     // a subset or a broken file: the stand-in stays
        }
      })();
    }
  }, [ds.font_preview, report]);

  // ---- copy, open, export --------------------------------------------------------------------------

  const flash = useCallback((text: string) => {
    setToast(text);
    window.setTimeout(() => setToast((t) => (t === text ? null : t)), 2200);
  }, []);

  const copy = useCallback((text: string, what: string) => {
    navigator.clipboard.writeText(text).then(() => flash(`Copied ${what}`), () => flash("Couldn't copy: the clipboard is busy."));
  }, [flash]);

  async function copyAll(what: "text" | "css") {
    if (!scan) return;
    try {
      await api("/api/design/copy", { scan_id: scan.id, what });
      flash(what === "text" ? "Copied the whole report as text" : "Copied the CSS variables");
    } catch (e) {
      flash((e as ApiError).body?.message ?? "Couldn't copy.");
    }
  }

  async function openFont(f: FontFamily) {
    if (!scan) return;
    try {
      await api("/api/design/open-font", { scan_id: scan.id, font_id: f.id });
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? String(e) });
    }
  }

  async function exportFiles() {
    if (!scan || !report || !ds.formats.length) return;
    setBusy("export");
    setBanner(null);
    try {
      if (ds.formats.includes("png")) {
        const { main, more } = splitPalette(report.palette.colors);
        const blob = await drawPaletteSheet([...main, ...more], report.brand.site_name || scan.title || scan.site,
                                            scan.final_url || scan.url);
        await apiBlob(`/api/design/${scan.id}/png`, blob, "image/png");
      }
      const r = await api<{ dest: string }>("/api/design/export", { scan_id: scan.id, formats: ds.formats, dest_mode: ds.dest_mode, dest: ds.dest });
      setBanner({ kind: "info", text: `Saving ${ds.formats.length} file${ds.formats.length === 1 ? "" : "s"} to ${r.dest}. Follow it in the Jobs panel below.` });
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? `Couldn't export: ${(e as Error).message ?? e}` });
    } finally {
      setBusy(null);
    }
  }

  function jump(id: string) {
    document.getElementById(`ds-${id}`)?.scrollIntoView({ block: "start" });     // instant: always lands
  }

  const running = scan?.status === "running";
  const browsing = running && (scan?.phase === "browse" || scan?.phase === "collect");
  const folder = siteFolder(settings.download_dir ?? state.suggested_download_dir, scan?.site);
  const folderMissing = ds.dest_mode === "folder" && !ds.dest;
  const recent = settings.recent_dirs ?? [];
  const inUse = report ? report.palette.colors.filter((c) => c.in_use).length : 0;
  const thin = scan && report && !running && !scan.wall ? thinReport(scan, inUse, report.fonts.roles.length) : false;
  const shown = report ? SECTIONS.filter((s) => sectionHasContent(report, s.id)) : [];
  const mainColors = report ? splitPalette(report.palette.colors).main : [];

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
                  title="Run the page like a browser in a hidden window: the colours and fonts it really shows">
            Deep scan
          </button>
          <button type="button" disabled={!link.trim() || busy !== null || running} onClick={() => void startScan("browse")}
                  title="Open the page in a private MAGPIE window: scroll, log in or get past a check yourself, then press Collect design here">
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
        <section className="stage ds-stage" ref={stage}>
          {!scan ? (
            <div className="empty-stage">
              <h1>Get the design of a web page</h1>
              <p>Paste a page link and press <b>Scan</b>. MAGPIE lists its colours with hex, RGB and HSL, its fonts by role
                 with links to their official pages, and the rest of its style: type sizes, contrast, CSS variables,
                 shadows, gradients, spacing and breakpoints. Copy any value or export the palette for Photoshop, GIMP or CSS.</p>
              <p className="note">Colours and fonts are much more accurate with <b>Deep scan</b>: it runs the page like a browser and
                 measures what's really on screen. Only the page you paste and what it uses are fetched.</p>
              <p className="note">Behind a login or a “prove you're human” check? <b>Browse it yourself</b> opens the page in a
                 private window: you get past it, MAGPIE collects the design of what you see.</p>
            </div>
          ) : (
            <>
              <div className="rip-head">
                <div className="rip-title">
                  <b title={scan.final_url}>{report?.brand.site_name || scan.title || scan.site}</b>
                  <span className="muted" title={scan.final_url}>{scan.site}</span>
                  {scan.modes.map((m) => <span key={m} className="chip">{m === "deep" ? "deep scan" : m === "browse" ? "browsed" : "quick scan"}</span>)}
                </div>
                <div className="rip-progress">
                  {running && !browsing && <><span className="spinner" aria-hidden="true" /><span className="rip-phase">{PHASE[scan.phase] ?? ""}…</span></>}
                  {report && <span className="muted">{report.stats.stylesheets} stylesheet{report.stats.stylesheets === 1 ? "" : "s"} · {report.stats.font_files} font file{report.stats.font_files === 1 ? "" : "s"} read{report.stats.deep ? ` · ${report.stats.elements} elements measured` : ""}</span>}
                  <span className="spacer" />
                  {browsing ? null
                    : running ? <button className="small" onClick={() => void stop()}>Stop</button>
                           : <button className="small" onClick={() => void close()} title="Close this page's results and go back to the start">Close</button>}
                </div>
              </div>

              {browsing && (
                <div className="banner info inline rip-browse" role="status">
                  <div className="banner-text">
                    <b>{scan.phase === "collect" ? "Collecting…" : "A MAGPIE window shows the page."}</b>{" "}
                    {scan.note || "Scroll, log in or get past a check yourself, then press Collect design."}{" "}
                    <span className="muted">It's private: nothing is kept when it closes.</span>
                  </div>
                  <button className="primary" disabled={scan.phase === "collect"} onClick={() => void collect()}>Collect design</button>
                  <button onClick={() => void stop()} title="Close the browse window (what was collected stays here)">Close window</button>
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
              {scan.note && !running && <div className="note">{scan.note}</div>}
              {!running && !scan.wall && !scan.error && !scan.modes.includes("deep") && (
                <div className={`banner ${thin ? "warn" : "info"} inline rip-deep-hint`} role="status">
                  <div className="banner-text">
                    {thin ? <><b>Not much in the page's CSS.</b> It probably styles itself with JavaScript. </> : null}
                    Colours and fonts are much more accurate when the page runs like a browser.
                  </div>
                  <button className="primary" disabled={busy !== null} onClick={() => void startScan("deep", scan.url)}>Deep scan</button>
                  <button disabled={busy !== null} onClick={() => void startScan("browse", scan.url)}
                          title="Open the page in a private window you drive yourself">Browse it yourself</button>
                </div>
              )}

              {report && (
                <>
                  <nav className="ds-jump" aria-label="Sections">
                    {shown.map((s) => <button key={s.id} className="chip-btn" onClick={() => jump(s.id)}>{s.label}</button>)}
                  </nav>
                  <PaletteCard report={report} copy={copy} />
                  <FontsCard report={report} copy={copy} preview={ds.font_preview} loaded={loadedFonts} failed={failedFonts}
                             onPreview={(on) => setDesign({ font_preview: on })} onOpen={(f) => void openFont(f)} />
                  <TypeScaleCard report={report} copy={copy} />
                  <ContrastCard report={report} />
                  <TokensCard report={report} copy={copy} />
                  <EffectsCard report={report} copy={copy} />
                  <LayoutCard report={report} copy={copy} />
                  <BrandCard report={report} copy={copy} onImages={() => p.onImages(scan.final_url || scan.url)} />
                  <BuiltWithCard report={report} />
                </>
              )}
            </>
          )}
        </section>

        <aside className="side">
          {report && (
            <div className="card">
              <div className="field-label">At a glance</div>
              {mainColors.length > 0 && (
                <div className="ds-glance-colors" aria-label="Main colours">
                  {mainColors.slice(0, 12).map((c) => (
                    <button key={c.hex} className="ds-glance" style={{ background: c.hex }} title={`${c.hex} · copy`}
                            aria-label={`Copy ${c.hex}`} onClick={() => copy(c.hex, c.hex)} />
                  ))}
                </div>
              )}
              {report.fonts.summary.map((l) => <div key={l} className="ds-glance-line">{l}</div>)}
              {!report.fonts.summary.length && !mainColors.length && <p className="note">Nothing found yet.</p>}
            </div>
          )}

          <div className="card">
            <div className="field-label">Export</div>
            <div className="ds-formats" role="group" aria-label="Export formats">
              {FORMATS.map((f) => (
                <label key={f.id} className="check ds-format" title={f.hint}>
                  <input type="checkbox" checked={ds.formats.includes(f.id)} onChange={() => setDesign({ formats: toggleFormat(ds.formats, f.id) })} />
                  <span><b>{f.label}</b> <span className="muted">{f.file}</span><br /><span className="muted ds-small">{f.hint}</span></span>
                </label>
              ))}
            </div>
            <div className="row-buttons ds-copyall">
              <button disabled={!report} onClick={() => void copyAll("text")}>Copy all as text</button>
              <button disabled={!report} onClick={() => void copyAll("css")}>Copy CSS variables</button>
            </div>
            <p className="note">Fonts are often licensed. Use the official links to get them; MAGPIE doesn't save a site's font files.</p>
          </div>

          <SaveBar folder={ds.dest_mode === "folder" ? ds.dest : null} recent={recent} desktop={state.desktop} startAt={ds.dest ?? settings.download_dir}
                   places={[{ label: `Design\\${scan?.site ?? "website name"}`, hint: folder, on: ds.dest_mode === "site", pick: () => setDesign({ dest_mode: "site" }) }]}
                   onFolder={(d) => setDesign({ dest_mode: "folder", dest: d })}>
            {folderMissing && <p className="note warn">Choose the folder to save to.</p>}
            <button className="primary big save-go" disabled={!report || !ds.formats.length || busy === "export" || folderMissing || running}
                    onClick={() => void exportFiles()}>
              {busy === "export" ? "Starting…" : `Export ${ds.formats.length || ""} file${ds.formats.length === 1 ? "" : "s"}`.replace("  ", " ")}
            </button>
          </SaveBar>
        </aside>
      </main>

      {toast && <div className="ds-toast" role="status">{toast}</div>}
    </div>
  );
});
