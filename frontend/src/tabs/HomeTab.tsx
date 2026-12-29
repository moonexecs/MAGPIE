// The Home screen: the first thing MAGPIE shows.
//
//   Smart box      paste a link or a file path, drop files, or Browse… : the right tool opens
//                  (homeLogic.ts decides: video link -> Downloader, other page -> offer the
//                  Website Ripper's Images or Design side, videos -> "Trim or Convert?", pictures/audio -> Converter)
//   Tool cards     the five tools, one line each, in one row (Website Ripper = Images + Design)
//   Recent         the last 6 History rows: Open / Show in folder / Again, plus "All history"
//   Status line    the download engine's version and update state, and the jobs running
//
// Shown at start (Settings "Start on": Home, the default, or the last tab used), when the
// MAGPIE logo is clicked, and by Esc from a tool's top level. The tab bar stays above it.
// Like the tabs it stays mounted (hidden), so a half-made choice survives a page switch.

import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { refusal } from "../linkLogic";
import { ToolIcon, type IconName } from "../components/ToolIcon";
import { chooseFolder } from "../pickers";
import { againLabel, classifyPaste, countLabel, recentLine, routeFiles, toolTab, type FileLike } from "../homeLogic";
import type { AppState, HistoryEntry, Job, LocalFile, Settings, ToolTab, UpdateState } from "../types";

export interface HomeHandle {
  /** A drop from Explorer started (the window's drop handler); its files are being read. */
  dropStarted: (count: number) => void;
  /** Files registered by the server (a drop, or a typed path). */
  filesArrived: (files: LocalFile[], problems: string[]) => void;
  /** Files were dropped where MAGPIE can't see their paths (the browser view). */
  noDropPaths: () => void;
}

interface Props {
  state: AppState;
  active: boolean;
  jobs: Job[];
  update: UpdateState | null;
  settings: Settings;
  updateSettings: (patch: Partial<Settings>) => void;
  onAbout: () => void;
  onTool: (t: ToolTab | "website") => void;   // "website": Website Ripper, on the side used last
  onLink: (url: string) => void;              // Downloader: one link
  onLinks: (urls: string[]) => void;          // Downloader: a list
  onRip: (url: string) => void;               // Image Ripper: scan this page
  onDesign: (url: string) => void;            // Design Ripper: scan this page
  onFiles: (to: "converter" | "trimmer", files: LocalFile[], problems: string[]) => void;
  onEdit: (file: LocalFile) => void;                 // One picture -> Touch Up
  onAgain: (e: HistoryEntry) => void;
  onHistory: () => void;
  onEngine: () => void;
  onUpdateEngine: () => void;
}

const CARDS: { id: ToolTab | "website"; icon: IconName; title: string; line: string }[] = [
  { id: "downloader", icon: "downloader", title: "Downloader", line: "Grab a video or just the part you need from YouTube, Twitch, TikTok, X, Instagram or SoundCloud." },
  { id: "converter", icon: "converter", title: "Converter", line: "Turn pictures, videos and audio into the format you need, right on this computer." },
  { id: "trimmer", icon: "trimmer", title: "Trimmer", line: "Cut your own clips down to the moment, small enough for Discord." },
  { id: "website", icon: "ripper", title: "Website Ripper", line: "Save the images, colours and fonts of any web page in one go." },
  { id: "touchup", icon: "touchup", title: "Touch Up", line: "Remove backgrounds, recolour, resize and cut out images." },
];

type Offer =
  | { kind: "page"; url: string }
  | { kind: "choose"; videos: LocalFile[]; others: LocalFile[]; problems: string[] }
  | { kind: "picture"; file: LocalFile; problems: string[] }
  | { kind: "note"; text: string; error?: boolean };

export const HomeTab = forwardRef<HomeHandle, Props>(function HomeTab(p, ref) {
  const { state, active, jobs, update } = p;
  const [text, setText] = useState("");
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [offer, setOffer] = useState<Offer | null>(null);
  const [recent, setRecent] = useState<HistoryEntry[] | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  // ---- files: from a drop, a typed path or Browse… --------------------------------------------------

  const take = useCallback((files: LocalFile[], problems: string[]) => {
    setBusy(null);
    const route = routeFiles(files as FileLike[]);
    const pics = files.filter((f) => f.kind === "image" && !f.error);
    if (route.kind === "converter" && pics.length === 1 && route.files.length === 1) {
      setOffer({ kind: "picture", file: pics[0], problems });
    } else if (route.kind === "converter") {
      setOffer(null);
      p.onFiles("converter", files.filter((f) => route.files.some((x) => x.id === f.id)), problems);
    } else if (route.kind === "choose") {
      const pick = (list: FileLike[]) => files.filter((f) => list.some((x) => x.id === f.id));
      setOffer({ kind: "choose", videos: pick(route.videos), others: pick(route.others), problems });
    } else {
      setOffer({ kind: "note", error: true,
                 text: problems.length ? problems.slice(0, 3).join(" · ") : "MAGPIE can't open those files (only videos, pictures and audio)." });
    }
  }, [p]);

  useImperativeHandle(ref, () => ({
    dropStarted: (count) => {
      setBusy(`Reading ${count} file${count === 1 ? "" : "s"}…`);
      setOffer(null);
    },
    filesArrived: take,
    noDropPaths: () => setOffer({ kind: "note", text: "This view can't see where dropped files live. Paste the file's path instead (in Explorer: Shift + right-click › Copy as path)." }),
  }), [take]);

  async function browse() {
    setOffer(null);
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/pick", {});
      if (r.files.length || r.problems.length) take(r.files, r.problems);
    } catch (e) {
      setOffer({ kind: "note", error: true, text: (e as ApiError).body.message });
    }
  }

  // ---- the smart box ------------------------------------------------------------------------------

  async function go(raw: string = text) {
    const c = classifyPaste(raw);
    setOffer(null);
    if (c.kind === "empty") return input.current?.focus();
    if (c.kind === "video") {
      setText("");
      p.onLink(c.url);
    } else if (c.kind === "links") {
      setText("");
      p.onLinks(c.urls);
    } else if (c.kind === "unsupported") {
      setOffer({ kind: "note", error: true, text: `${refusal(c.urls[0])} To save a web page's images or design, paste one link at a time.` });
    } else if (c.kind === "page") {
      setOffer({ kind: "page", url: c.url });
    } else if (c.kind === "paths") {
      setBusy(`Reading ${c.paths.length} file${c.paths.length === 1 ? "" : "s"}…`);
      try {
        const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/probe", { paths: c.paths });
        setText("");
        take(r.files, r.problems);
      } catch (e) {
        setBusy(null);
        setOffer({ kind: "note", error: true, text: (e as ApiError).body.message });
      }
    } else {
      setOffer({ kind: "note", text: "That isn't a link or a file path. Paste a link (https://…) or a file's path, or drop files here." });
    }
  }

  function onPaste(e: React.ClipboardEvent<HTMLInputElement>) {
    const pasted = e.clipboardData.getData("text");
    const c = classifyPaste(pasted);
    // A whole link (or list) pasted into an empty box goes straight to its tool.
    if (!text.trim() && (c.kind === "video" || c.kind === "links" || c.kind === "unsupported" || c.kind === "page" || c.kind === "paths")) {
      e.preventDefault();
      setText(pasted.trim().split(/\r?\n/)[0]);
      void go(pasted);
    }
  }

  // ---- recent activity ----------------------------------------------------------------------------

  const finished = jobs.filter((j) => j.status === "done" || j.status === "error").length;
  const loadRecent = useCallback(async () => {
    try {
      const r = await api<{ entries: HistoryEntry[] }>("/api/history?kind=downloads&limit=6&offset=0");
      setRecent(r.entries ?? []);
    } catch {
      setRecent([]);
    }
  }, []);
  useEffect(() => {
    if (active) void loadRecent();
  }, [active, finished, loadRecent]);

  async function act(e: HistoryEntry, action: "open" | "reveal") {
    try {
      await api(`/api/history/downloads/${e.id}/${action}`, {});
      setNote(null);
    } catch (err) {
      setNote((err as ApiError).body.message);
    }
  }

  // ---- status line --------------------------------------------------------------------------------

  const running = jobs.filter((j) => j.status === "running").length;
  const waiting = jobs.filter((j) => j.status === "queued").length;
  const engine = update?.current ?? state.engine ?? null;
  const updateWord = update?.status === "available" ? "update" : update?.status === "current" ? "current"
    : update?.status === "checking" ? "checking" : update?.status === "updating" ? "updating" : "unknown";

  // ---- render -------------------------------------------------------------------------------------

  return (
    <div className="tab-pane home-pane" hidden={!active}>
      <main className="workspace single home-scroll">
        <div className="home">
          {!p.settings.welcome_done && (
            <Welcome folder={p.settings.download_dir || state.suggested_download_dir} desktop={state.desktop}
                     onFolder={(f) => p.updateSettings({ download_dir: f })} onAbout={p.onAbout}
                     onDone={() => p.updateSettings({ welcome_done: true })} />
          )}
          <section className="home-hero">
            <h1>What do you need today?</h1>
            <p className="muted">Paste a link or drop files. MAGPIE opens the right tool.</p>
            <form className={"smartbox" + (over ? " over" : "") + (busy ? " busy" : "")}
                  onSubmit={(e) => { e.preventDefault(); void go(); }}
                  onDragEnter={(e) => { if (e.dataTransfer.types.includes("Files")) setOver(true); }}
                  onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) setOver(true); }}
                  onDragLeave={(e) => { if (e.currentTarget === e.target) setOver(false); }}
                  onDrop={() => setOver(false)}>
              <span className="smart-icon"><ToolIcon name="drop" size={22} /></span>
              <input ref={input} type="text" className="smart-input" value={text} spellCheck={false}
                     aria-label="Link or file path"
                     placeholder={over ? "Drop to open them in MAGPIE" : "Paste a video link, a web page or a file path… or drop files here"}
                     onChange={(e) => { setText(e.target.value); if (offer?.kind !== "choose") setOffer(null); }}
                     onPaste={onPaste} />
              {state.desktop && <button type="button" className="ghost" onClick={() => void browse()}>Browse files…</button>}
              <button type="submit" className="primary" disabled={!text.trim() || !!busy}>Open</button>
            </form>

            <div className="smart-result" aria-live="polite">
              {busy && <div className="offer"><span className="spinner" aria-hidden="true" /> {busy}</div>}
              {!busy && offer?.kind === "page" && (
                <div className="offer">
                  <div className="offer-text">
                    <b>That's a web page.</b> Save its images, or get its colours and fonts?
                    <span className="muted offer-url">{offer.url}</span>
                    <span className="muted">After a video? {refusal(offer.url)}</span>
                  </div>
                  <div className="offer-actions">
                    <button className="primary" onClick={() => { setText(""); setOffer(null); p.onRip(offer.url); }}>
                      <ToolIcon name="ripper" size={16} /> Get its images
                    </button>
                    <button onClick={() => { setText(""); setOffer(null); p.onDesign(offer.url); }}>
                      <ToolIcon name="design" size={16} /> Get its design
                    </button>
                  </div>
                </div>
              )}
              {!busy && offer?.kind === "picture" && (
                <div className="offer">
                  <div className="offer-text">
                    <b>{offer.file.name}</b>
                    <span>What would you like to do?</span>
                  </div>
                  <div className="offer-actions">
                    <button className="primary" onClick={() => { setOffer(null); p.onEdit(offer.file); }}>
                      <ToolIcon name="touchup" size={16} /> Edit it</button>
                    <button onClick={() => { setOffer(null); p.onFiles("converter", [offer.file], offer.problems); }}>
                      <ToolIcon name="converter" size={16} /> Convert it</button>
                    <button className="icon" title="Never mind" aria-label="Never mind" onClick={() => setOffer(null)}>✕</button>
                  </div>
                </div>
              )}
              {!busy && offer?.kind === "choose" && (
                <div className="offer">
                  <div className="offer-text">
                    <b>{offer.videos.length === 1 && !offer.others.length ? offer.videos[0].name
                        : `${countLabel(offer.videos)}${offer.others.length ? ` and ${countLabel(offer.others)}` : ""}`}</b>
                    <span>What would you like to do?</span>
                    {offer.others.length > 0 && <span className="muted">The {countLabel(offer.others)} go{offer.others.length === 1 ? "es" : ""} to the Converter either way.</span>}
                  </div>
                  <div className="offer-actions">
                    <button className="primary" onClick={() => {
                      setOffer(null);
                      p.onFiles("trimmer", offer.videos, offer.problems);
                      if (offer.others.length) p.onFiles("converter", offer.others, []);
                      if (offer.others.length) p.onTool("trimmer");
                    }}><ToolIcon name="trimmer" size={16} /> Trim {offer.videos.length === 1 ? "it" : "them"}</button>
                    <button onClick={() => { setOffer(null); p.onFiles("converter", [...offer.videos, ...offer.others], offer.problems); }}>
                      <ToolIcon name="converter" size={16} /> Convert {offer.videos.length + offer.others.length === 1 ? "it" : "them"}
                    </button>
                    <button className="icon" title="Never mind" aria-label="Never mind" onClick={() => setOffer(null)}>✕</button>
                  </div>
                </div>
              )}
              {!busy && offer?.kind === "note" && (
                <div className={"offer note-offer" + (offer.error ? " err" : "")}>
                  <div className="offer-text">{offer.text}</div>
                  <button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setOffer(null)}>✕</button>
                </div>
              )}
            </div>
          </section>

          <section className="home-tools" aria-label="Tools">
            {CARDS.map((c) => (
              <button key={c.id} className="tool-card" onClick={() => p.onTool(c.id)}>
                <span className={`tool-badge t-${c.icon}`}><ToolIcon name={c.icon} size={26} /></span>
                <span className="tool-title">{c.title}</span>
                <span className="tool-line">{c.line}</span>
              </button>
            ))}
          </section>

          <section className="home-recent" aria-label="Recent activity">
            <div className="home-recent-head">
              <h2>Recent activity</h2>
              <button className="ghost small" onClick={p.onHistory}><ToolIcon name="history" size={15} /> All history</button>
            </div>
            {note && <div className="note err">{note}</div>}
            {recent === null ? <div className="recent-empty muted">Loading…</div>
              : recent.length === 0 ? (
                <div className="recent-empty muted">Nothing yet. What you download, convert, trim or save shows up here.</div>
              ) : (
                <ul className="recent-list">
                  {recent.map((e) => {
                    const ripped = e.tool === "ripper" || e.tool === "design";
                    const name = e.status === "done" && !ripped && e.path ? e.path.split(/[\\/]/).pop() : null;
                    return (
                      <li key={e.id} className={"recent-row" + (e.status === "error" ? " failed" : "")}>
                        <span className={`recent-icon t-${toolTab(e)}`}><ToolIcon name={toolTab(e)} size={18} /></span>
                        <div className="recent-main">
                          <div className="recent-title" title={name ?? e.title}>{e.title || name || e.url}</div>
                          <div className="recent-meta">
                            <span className={e.status === "error" ? "err" : ""}>{recentLine(e)}</span>
                            {e.status === "done" && !e.exists && <span className="muted">· moved or deleted</span>}
                          </div>
                        </div>
                        <div className="recent-actions">
                          {e.status === "done" && e.exists && (ripped
                            ? <button className="small" onClick={() => void act(e, "open")}><ToolIcon name="folder" size={14} /> Open folder</button>
                            : <>
                                <button className="small" onClick={() => void act(e, "open")}><ToolIcon name="open" size={14} /> Open</button>
                                <button className="small" onClick={() => void act(e, "reveal")}><ToolIcon name="folder" size={14} /> Show in folder</button>
                              </>)}
                          {againLabel(e) && <button className={"small" + (e.status === "error" ? " primary" : "")} onClick={() => p.onAgain(e)}>
                            <ToolIcon name="again" size={14} /> {againLabel(e)}
                          </button>}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
          </section>

          <footer className="home-status" aria-label="Status">
            <button className="status-item link-like" onClick={p.onEngine} title="Engine: updates and diagnostics">
              <ToolIcon name="engine" size={15} />
              Download engine {engine ? <b>yt-dlp {engine}</b> : <b>yt-dlp</b>}
              {updateWord === "current" && <span className="pill ok">Up to date</span>}
              {updateWord === "checking" && <span className="pill">Checking…</span>}
              {updateWord === "updating" && <span className="pill">Updating…</span>}
            </button>
            {updateWord === "update" && (
              <button className="pill-btn" onClick={p.onUpdateEngine}>Update available: {update?.latest}</button>
            )}
            <span className="status-sep" />
            <span className="status-item">
              <ToolIcon name="jobs" size={15} />
              {running || waiting
                ? <><b>{running}</b> job{running === 1 ? "" : "s"} running{waiting ? <>, <b>{waiting}</b> waiting</> : null}</>
                : "No jobs running"}
            </span>
            <span className="status-item muted">Everything runs on this computer.</span>
          </footer>
        </div>
      </main>
    </div>
  );
});

/** The first-run welcome. Shown until "Get started"; About › "Show the welcome again". */
function Welcome({ folder, desktop, onFolder, onAbout, onDone }: {
  folder: string; desktop: boolean; onFolder: (f: string) => void; onAbout: () => void; onDone: () => void;
}) {
  const [err, setErr] = useState<string | null>(null);
  async function pick() {
    setErr(null);
    try {
      const f = await chooseFolder(folder);
      if (f) onFolder(f);
    } catch (e) {
      setErr((e as ApiError).body.message);
    }
  }
  return (
    <section className="welcome card" aria-labelledby="welcome-title">
      <h2 id="welcome-title">Welcome to MAGPIE</h2>
      <p className="muted">Five small tools for people who edit video and make things for the web. Everything runs on this computer: no account, no tracking.</p>
      <ol className="welcome-steps">
        <li><b>Paste a link or drop files</b> in the box below and MAGPIE opens the right tool, or pick a tool from the cards.</li>
        <li>
          <b>Downloads are saved in</b> <code className="inline">{folder}</code>
          {desktop
            ? <button className="small" onClick={() => void pick()}>Change…</button>
            : <span className="muted"> (change it in Settings)</span>}
          <div className="muted">The Converter and Trimmer save next to your originals unless you pick a folder.</div>
        </li>
        <li><b>Only download what you have the right to use.</b> Many sites' terms don't allow downloading; you are responsible for how you use what you save.</li>
      </ol>
      {err && <div className="note warn" role="alert">{err}</div>}
      <div className="row-buttons">
        <button className="primary" onClick={onDone}>Get started</button>
        <button className="link-like" onClick={onAbout}>About MAGPIE: privacy and licences</button>
      </div>
    </section>
  );
}
