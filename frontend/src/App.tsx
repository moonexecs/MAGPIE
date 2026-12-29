// MAGPIE's window: the toolkit shell.
//
//   Top bar     logo (= Home) · tabs (Downloader · Converter · Trimmer · Website Ripper · Touch Up) · History / Settings / Engine
//               Website Ripper is one tab with two sides, Images (tab id "ripper") and Design
//               ("design"), switched by RipperSwitch; the tab opens the side used last.
//   Home        the start screen: smart paste/drop box, the five tools, recent activity,
//               engine + jobs status. Shown at start (settings.start_on "home", the default; "last"
//               opens the last tab used), by clicking the logo, and by Esc from a tool's top level.
//   Tabs        each tool is a tab; all stay mounted, so switching keeps their state.
//               The last tab used is remembered (settings.last_tab).
//   Pages       History, Settings, Engine, About cover the tabs; "← Back" or Esc returns.
//   Job panel   one shared queue along the bottom for every tool (DownloadsPanel.tsx).
//
// Esc: in a text box it just leaves the box; otherwise a page closes, else the
// active tab goes back one level (its own goBack()).
//
// Files dropped from Explorer reach Python, not the page (pywebview gives Python
// the full paths), and come back as the SSE event "local_files". On Home they go to its
// smart box (videos: Trim or Convert?); else to the Trimmer or Touch Up when on screen, else to
// the Converter (switching to it from the Downloader or the Website Ripper). Dropped on a tool's
// tab at the top, they open in that tool, from any screen.
// Pictures dragged from a web page or Discord have no path: onWebDrop() sends their link or bytes
// to the server (/api/local/web), which hands back an ordinary file.
// The graphics card check runs in the background after start; its answer comes as "tools".
// The Trimmer's preview proxies report their progress as "trim_preview".

import { useCallback, useEffect, useRef, useState } from "react";
import { showWelcome } from "./welcome";
import { api, apiBlob, ApiError, listenEvents } from "./api";
import { detectPlatform } from "./util";
import { dataPicture, draggedLink, pictureLinks } from "./webDrop";
import { DownloadsPanel } from "./components/DownloadsPanel";
import logoUrl from "./assets/logo-64.png";
import { editAgain } from "./homeLogic";
import { AboutPage } from "./pages/AboutPage";
import { EnginePage } from "./pages/EnginePage";
import { HistoryPage } from "./pages/HistoryPage";
import { SettingsPage } from "./pages/SettingsPage";
import { ConverterTab, type ConverterHandle } from "./tabs/ConverterTab";
import { DownloaderTab, type DownloaderHandle } from "./tabs/DownloaderTab";
import { TrimmerTab, type TrimmerHandle } from "./tabs/TrimmerTab";
import { RipperTab, type RipperHandle } from "./tabs/RipperTab";
import { DesignTab, type DesignHandle } from "./tabs/DesignTab";
import { RipperSwitch, type RipperSide } from "./components/RipperSwitch";
import { ConfirmHost } from "./components/ConfirmDialog";
import { TouchUpTab, type TouchUpHandle } from "./tabs/TouchUpTab";
import { HomeTab, type HomeHandle } from "./tabs/HomeTab";
import type { AppState, AppUpdate, Batch, BatchItem, HistoryEntry, Job, LocalFile, Settings, ToolTab, TrimPreviewState, UpdateState } from "./types";

type DropTab = ToolTab | "website";
type Page = "main" | "history" | "settings" | "engine" | "about";

const TABS: { id: ToolTab | "website"; label: string; hint: string }[] = [
  { id: "downloader", label: "Downloader", hint: "Paste a link, trim, download (YouTube, Twitch, TikTok, X, Instagram, SoundCloud)" },
  { id: "converter", label: "Converter", hint: "Convert images, videos and audio on this computer" },
  { id: "trimmer", label: "Trimmer", hint: "Cut your own clips: game clips small enough for Discord, fast 1080p/720p, or an instant copy" },
  { id: "website", label: "Website Ripper", hint: "Save the images, colours and fonts of a web page" },
  { id: "touchup", label: "Touch Up", hint: "Quick image fixes: remove a background, recolour a logo, rotate, trim, save as PNG" },
];

function upsertBatch(list: Batch[], b: Batch): Batch[] {
  const i = list.findIndex((x) => x.id === b.id);
  if (i < 0) return [...list, b];
  const copy = list.slice();
  copy[i] = b;
  return copy;
}

export function App() {
  const [state, setState] = useState<AppState | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [batches, setBatches] = useState<Batch[]>([]);
  const [nvenc, setNvenc] = useState<boolean | null>(null);   // graphics card encoder: null = still being checked
  const [error, setError] = useState<string | null>(null);
  const [tab, setTabState] = useState<ToolTab>("downloader");
  const [home, setHome] = useState(true);                     // the Home screen covers the tabs
  const [page, setPage] = useState<Page>("main");
  const [update, setUpdate] = useState<UpdateState | null>(null);
  const [appUpdate, setAppUpdate] = useState<AppUpdate | null>(null);
  const [appBannerOff, setAppBannerOff] = useState(false);
  const [updateBannerOff, setUpdateBannerOff] = useState(false);
  const [startUpdate, setStartUpdate] = useState(false);
  const [clip, setClip] = useState<string | null>(null);      // a link offered by "watch clipboard"
  const [shownBatch, setShownBatch] = useState<string | null>(null);
  const downloader = useRef<DownloaderHandle>(null);
  const converter = useRef<ConverterHandle>(null);
  const trimmer = useRef<TrimmerHandle>(null);
  const ripper = useRef<RipperHandle>(null);
  const design = useRef<DesignHandle>(null);
  const touchup = useRef<TouchUpHandle>(null);
  const homeTab = useRef<HomeHandle>(null);
  const ripSide = useRef<RipperSide>("ripper");   // Website Ripper's side used last
  if (tab === "ripper" || tab === "design") ripSide.current = tab;
  const tabRef = useRef(tab);
  tabRef.current = tab;
  const [dropOver, setDropOver] = useState<DropTab | null>(null);   // the tab under dragged files
  const [dragging, setDragging] = useState(false);
  const dropTarget = useRef<DropTab | null>(null);            // the tab the last drop landed on
  const homeRef = useRef(home);
  homeRef.current = home;

  // --- files dropped on the window ---------------------------------------------------
  // Used by the event listener below, so these read refs, never this render's state.

  /** Where dropped files go: the tab they landed on, else what is on screen. null = nowhere (a link tool's tab). */
  function dropPlace(): "home" | "trimmer" | "touchup" | "converter" | null {
    const t = dropTarget.current;
    if (t) return t === "trimmer" || t === "touchup" || t === "converter" ? t : null;
    if (homeRef.current) return "home";
    return tabRef.current === "trimmer" || tabRef.current === "touchup" ? tabRef.current : "converter";
  }

  function dropStarted(count: number) {
    const to = dropPlace();
    if (!to) return;
    setPage("main");
    if (to === "home") return homeTab.current?.dropStarted(count);
    if (homeRef.current || tabRef.current !== to) setTab(to);
    (to === "trimmer" ? trimmer : to === "touchup" ? touchup : converter).current?.dropStarted(count);
  }

  function filesArrived(files: LocalFile[], problems: string[]) {
    const to = dropPlace();
    dropTarget.current = null;
    if (!to) return;
    setPage("main");
    if (to === "home") return homeTab.current?.filesArrived(files, problems);
    if (homeRef.current || tabRef.current !== to) setTab(to);
    (to === "trimmer" ? trimmer : to === "touchup" ? touchup : converter).current?.addFiles(files, problems);
  }

  // --- startup: settings + catalog, then live updates ------------------------------
  useEffect(() => {
    api<AppState>("/api/state")
      .then((s) => {
        setState(s);
        setNvenc((old) => s.tools.nvenc ?? old);     // the SSE answer may have come first
        setSettings(s.settings);
        setJobs(s.jobs);
        setBatches(s.batches ?? []);
        setUpdate(s.update);
        setAppUpdate(s.app_update);
        if (s.settings.last_tab) setTabState(s.settings.last_tab);
        if (s.settings.start_on === "last") setHome(false);
        if (s.settings.welcome_message !== false) void showWelcome().then((never) => never && updateSettings({ welcome_message: false }));
      })
      .catch((e: ApiError) => setError(e.body.message));
    return listenEvents((ev) => {
      if (ev.type === "jobs") setJobs(ev.jobs as Job[]);
      else if (ev.type === "tools") setNvenc((old) => (ev.nvenc as boolean | null) ?? old);
      else if (ev.type === "job") {
        const job = ev.job as Job;
        setJobs((list) => {
          const i = list.findIndex((j) => j.id === job.id);
          if (i < 0) return [...list, job];
          const copy = list.slice();
          copy[i] = job;
          return copy;
        });
      } else if (ev.type === "job_removed") setJobs((list) => list.filter((j) => j.id !== ev.id));
      else if (ev.type === "batches") setBatches(ev.batches as Batch[]);
      else if (ev.type === "batch") setBatches((list) => upsertBatch(list, ev.batch as Batch));
      else if (ev.type === "batch_item") {
        const item = ev.item as BatchItem;
        setBatches((list) => list.map((b) => (b.id !== ev.batch ? b : { ...b, items: b.items.map((it) => (it.id === item.id ? item : it)) })));
      } else if (ev.type === "batch_removed") setBatches((list) => list.filter((b) => b.id !== ev.id));
      else if (ev.type === "update") setUpdate(ev.update as UpdateState);
      else if (ev.type === "app_update") setAppUpdate(ev.app_update as AppUpdate | null);
      else if (ev.type === "clipboard") setClip(ev.url as string);
      else if (ev.type === "local_drop_start") {
        dropStarted(ev.count as number);
      } else if (ev.type === "local_files") {
        filesArrived(ev.files as LocalFile[], (ev.problems as string[]) ?? []);
      } else if (ev.type === "ripper" || ev.type === "ripper_removed") {
        ripper.current?.event(ev);
      } else if (ev.type === "design" || ev.type === "design_removed") {
        design.current?.event(ev);
      } else if (ev.type === "trim_preview") {
        trimmer.current?.previewEvent(ev as unknown as TrimPreviewState & { file_id: string });
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const updateSettings = useCallback((patch: Partial<Settings>) => {
    setSettings((s) => (s ? { ...s, ...patch } : s));
    api<{ settings: Settings }>("/api/settings", patch)
      .then((r) => setSettings(r.settings))
      .catch((e: ApiError) => setError(e.body.message));
  }, []);

  // Window-only settings that change continuously (the volume slider): show the
  // change at once, save it once things have been still for half a second.
  const saveTimer = useRef(0);
  const pendingSave = useRef<Partial<Settings>>({});
  const updateSettingsSoon = useCallback((patch: Partial<Settings>) => {
    setSettings((s) => (s ? { ...s, ...patch } : s));
    pendingSave.current = { ...pendingSave.current, ...patch };
    clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(() => {
      const body = pendingSave.current;
      pendingSave.current = {};
      api("/api/settings", body).catch((e: ApiError) => setError(e.body.message));
    }, 500);
  }, []);
  /** Save settings and return the result; throws ApiError (the Settings page shows it by the field). */
  const saveSettings = useCallback(async (patch: Partial<Settings>) => {
    const r = await api<{ settings: Settings }>("/api/settings", patch);
    setSettings(r.settings);
    return r.settings;
  }, []);

  function setTab(t: ToolTab) {
    setTabState(t);
    setHome(false);
    setPage("main");
    if (settings?.last_tab !== t) updateSettingsSoon({ last_tab: t });
  }

  /** "Update engine" from an error or the banner: open the Engine page and start. */
  const updateEngine = useCallback(() => {
    setPage("engine");
    setStartUpdate(true);
  }, []);

  const toMain = useCallback(() => setPage("main"), []);
  const goHome = useCallback(() => {
    setHome(true);
    setPage("main");
  }, []);

  // --- Esc ------------------------------------------------------------------------
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key !== "Escape" || e.ctrlKey || e.metaKey || e.altKey) return;
      const el = e.target as HTMLElement;
      // In a text box, Esc first just leaves the box; the next Esc goes back.
      if (el.closest("input, select, textarea, [contenteditable]")) {
        el.blur();
        return;
      }
      if (page !== "main") {
        setPage("main");
        e.preventDefault();
        return;
      }
      if (home) return;
      const handled = tab === "downloader" ? downloader.current?.goBack() : tab === "converter" ? converter.current?.goBack()
        : tab === "trimmer" ? trimmer.current?.goBack() : tab === "ripper" ? ripper.current?.goBack()
        : tab === "design" ? design.current?.goBack() : tab === "touchup" ? touchup.current?.goBack() : false;
      if (!handled) setHome(true);      // already at the tool's top level: back to Home
      e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [page, tab, home]);

  // Things dragged over the window: allow the drop anywhere, and light up the tab under them.
  // In the desktop window Python receives the files' paths; a plain browser gets none.
  useEffect(() => {
    let ours = false;                 // the drag began inside MAGPIE (text, one of its pictures)
    const wanted = (e: DragEvent) => !ours && !!e.dataTransfer
      && ["Files", "text/uri-list", "text/html"].some((t) => e.dataTransfer!.types.includes(t));
    const tabAt = (e: DragEvent) => ((e.target as Element | null)?.closest?.("[data-drop-tab]")?.getAttribute("data-drop-tab") ?? null) as DropTab | null;
    const calm = () => {
      setDropOver(null);
      setDragging(false);
    };
    const start = () => { ours = true; };
    const stop = () => { ours = false; calm(); };
    function over(e: DragEvent) {
      if (!wanted(e)) return;
      e.preventDefault();
      setDropOver(tabAt(e));
      setDragging(true);
    }
    const leave = (e: DragEvent) => { if (!e.relatedTarget) calm(); };
    function drop(e: DragEvent) {
      calm();
      if (!wanted(e)) return;
      const data = e.dataTransfer!;
      const at = tabAt(e);
      const files = data.types.includes("Files");
      const link = draggedLink(data.getData("text/uri-list"));
      const html = data.getData("text/html");
      dropTarget.current = at;
      if (link || html) {
        const src = html ? new DOMParser().parseFromString(html, "text/html").querySelector("img")?.getAttribute("src") ?? null : null;
        const file = [...data.files].find((f) => f.type.startsWith("image/")) ?? null;
        const { strong, weak } = pictureLinks(link, src);
        const linkTool = at === "downloader" || at === "website" ? at : null;
        if (link && (linkTool || (at && !src && !file && !strong.length))) {
          e.preventDefault();
          e.stopImmediatePropagation();         // the window's own handler must not take it as a file
          dropTarget.current = null;
          openLink(link, linkTool);
          return;
        }
        if (src || file || strong.length) {
          e.preventDefault();
          e.stopImmediatePropagation();
          void webPicture(strong, file, weak, src?.startsWith("data:image/") ? src : null);
          return;
        }
        if (!files) return;                     // an ordinary link: the box under it takes it
      }
      if (!files) return;
      e.preventDefault();
      if (at === "downloader" || at === "website") {
        setError(`${at === "downloader" ? "The Downloader" : "The Website Ripper"} works with links. Drop files on Converter, Trimmer or Touch Up.`);
        return;
      }
      if (!state?.desktop) {
        const to = dropPlace();
        dropTarget.current = null;
        if (to === "home") homeTab.current?.noDropPaths();
        else if (to) {
          setTab(to);
          (to === "trimmer" ? trimmer : to === "touchup" ? touchup : converter).current?.noDropPaths();
        }
      }
    }
    window.addEventListener("dragstart", start);
    window.addEventListener("dragend", stop);
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop, true);       // capture: before the page's own boxes
    return () => {
      window.removeEventListener("dragstart", start);
      window.removeEventListener("dragend", stop);
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop, true);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state?.desktop, settings?.last_tab]);

  /** A link dropped on a tab: the Downloader takes the sites it knows, the Website Ripper any page. */
  function openLink(link: string, tool: "downloader" | "website" | null) {
    if (tool === "website" || (!tool && detectPlatform(link)?.id === "other")) {
      const side = ripSide.current;
      setTab(side);
      (side === "design" ? design : ripper).current?.scanAgain(link, false);
    } else {
      setTab("downloader");
      downloader.current?.load(link);
    }
  }

  /** A picture dragged from a web page: its full version by link, else the dragged bytes, else the page's copy. */
  async function webPicture(strong: string[], file: File | null, weak: string[], data: string | null) {
    if (!dropTarget.current && !homeRef.current && tabRef.current !== "touchup") dropTarget.current = "converter";
    dropStarted(1);
    type Reply = { files: LocalFile[]; problems: string[] };
    const byLink = (urls: string[]) => () => api<Reply>("/api/local/web", { urls });
    const byBytes = (b: Blob, name: string) => () => apiBlob<Reply>(`/api/local/web?name=${encodeURIComponent(name)}`, b, b.type);
    const tries: (() => Promise<Reply>)[] = [];
    if (strong.length) tries.push(byLink(strong));
    if (file) tries.push(byBytes(file, file.name));
    const inline = data ? dataPicture(data) : null;
    if (inline) tries.push(byBytes(inline, "picture"));
    if (weak.length) tries.push(byLink(weak));
    let problem = "MAGPIE couldn't get that picture. Try saving it first, then drop the file.";
    for (const attempt of tries) {
      try {
        const r = await attempt();
        if (r.files.some((f) => !f.error)) return filesArrived(r.files, r.problems);
        problem = r.problems[0] ?? problem;
      } catch (err) {
        problem = (err as ApiError).body?.message ?? problem;
      }
    }
    filesArrived([], [problem]);
  }

  function showBatch(id: string) {
    setTab("downloader");
    downloader.current?.showBatch(id);
  }

  async function retrimFromHistory(e: HistoryEntry) {
    try {
      const r = await api<{ file: LocalFile; files?: LocalFile[]; problems?: string[]; settings: HistoryEntry["options"] }>(
        `/api/history/downloads/${e.id}/retrim`, {});
      setTab("trimmer");
      // A merge re-opens every clip it was made from, with merge on.
      if (r.settings?.merge?.length) trimmer.current?.reopenMerge(r.files ?? [r.file], r.settings, r.problems ?? []);
      else trimmer.current?.reopen(r.file, r.settings ?? {});
    } catch (err) {
      setError((err as ApiError).body.message);
    }
  }

  /** A History row's "Again" (History page or Home's recent activity), whatever tool made it. */
  function againFromHistory(e: HistoryEntry) {
    if (e.tool === "converter") void reconvertFromHistory(e);
    else if (e.tool === "ripper" || e.tool === "design") scanAgainFromHistory(e);
    else if (e.tool === "touchup") void reeditFromHistory(e);
    else reopenFromHistory(e);
  }

  /** A finished job's Edit button (Converter, Downloader…): the saved picture opens in Touch Up. */
  async function editPath(path: string) {
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/probe", { paths: [path] });
      if (!r.files.length) throw new Error(r.problems[0] ?? "That file isn't there any more.");
      setTab("touchup");
      touchup.current?.openFile(r.files[0]);
    } catch (err) {
      setError((err as ApiError).body?.message ?? (err as Error).message);
    }
  }

  /** Touch Up's "Edit again": the original picture opens again (the edit steps aren't saved in v1).
   *  A pasted picture has no original: its saved result opens instead, and the button says so. */
  async function reeditFromHistory(e: HistoryEntry) {
    if (editAgain(e) === "saved") return editPath(e.path!);
    try {
      const r = await api<{ file: LocalFile }>(`/api/history/downloads/${e.id}/reedit`, {});
      setTab("touchup");
      touchup.current?.openFile(r.file);
    } catch (err) {
      setError((err as ApiError).body.message);
    }
  }

  function scanAgainFromHistory(e: HistoryEntry) {
    const deep = (e.options?.modes ?? []).some((m: string) => m !== "quick");
    if (e.tool === "design") {
      setTab("design");
      design.current?.scanAgain(e.url, deep);
      return;
    }
    setTab("ripper");
    ripper.current?.scanAgain(e.url, deep);
  }

  /** Home's smart box handed over files: open them in the Converter or the Trimmer. */
  function filesFromHome(to: "converter" | "trimmer", files: LocalFile[], problems: string[]) {
    setTab(to);
    if (to === "trimmer") trimmer.current?.addFiles(files, problems);
    else converter.current?.addFiles(files, problems);
  }

  function reopenFromHistory(e: HistoryEntry) {
    if (e.tool === "trimmer") {
      void retrimFromHistory(e);
      return;
    }
    setTab("downloader");
    downloader.current?.load(e.url, e.status === "done" ? { start: e.start, end: e.end } : undefined);
  }

  async function reconvertFromHistory(e: HistoryEntry) {
    try {
      const r = await api<{ file: LocalFile; settings: HistoryEntry["options"] }>(`/api/history/downloads/${e.id}/reconvert`, {});
      setTab("converter");
      converter.current?.addFiles([r.file], [], { target: r.settings.target, options: r.settings.options });
    } catch (err) {
      setError((err as ApiError).body.message);
    }
  }

  const newMagpie = settings?.app_update_check !== false && !appBannerOff ? appUpdate?.latest : null;
  const showUpdateBanner = update?.status === "available" && !updateBannerOff && page !== "engine";

  return (
    <div className="app">
      <header className="topbar">
        <button className={"brand" + (home && page === "main" ? " on" : "")} onClick={goHome} title="Home"
                aria-label="MAGPIE home" aria-current={home && page === "main" ? "page" : undefined}>
          <img className="logo" src={logoUrl} alt="" /> MAGPIE
        </button>
        <nav className={"tabs" + (dragging ? " dragging" : "")} role="tablist" aria-label="Tools">
          {TABS.map((t) => {
            const on = t.id === "website" ? tab === "ripper" || tab === "design" : tab === t.id;
            return (
              <button key={t.id} role="tab" data-drop-tab={t.id} aria-selected={on && page === "main" && !home} title={t.hint}
                      className={"tab" + (on && !home ? " on" : "") + (dropOver === t.id ? " drop" : "")}
                      onClick={() => setTab(t.id === "website" ? ripSide.current : t.id)}>
                {t.label}
              </button>
            );
          })}
        </nav>
        <span className="spacer" />
        <nav className="nav" aria-label="Pages">
          <button className={page === "history" ? "on" : ""} onClick={() => setPage(page === "history" ? "main" : "history")}>History</button>
          <button className={page === "settings" ? "on" : ""} onClick={() => setPage(page === "settings" ? "main" : "settings")}>Settings</button>
          <button className={page === "engine" ? "on" : ""} onClick={() => setPage(page === "engine" ? "main" : "engine")}
                  title="Update engine and diagnostics">
            Engine{update?.status === "available" && <span className="dot" title="An update is available" />}
          </button>
          <button className={page === "about" ? "on" : ""} onClick={() => setPage(page === "about" ? "main" : "about")}
                  title="Version, privacy, licences and what's new">About</button>
        </nav>
      </header>

      {(newMagpie || showUpdateBanner || clip) && (
        <div className="notices">
          {clip && (
            <div className="banner info" role="status">
              <div className="banner-text">Copied link: <code className="inline">{clip}</code></div>
              <button className="primary" onClick={() => { const u = clip; setClip(null); setTab("downloader"); downloader.current?.load(u); }}>Load it</button>
              <button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setClip(null)}>✕</button>
            </div>
          )}
          {newMagpie && (
            <div className="banner info" role="status">
              <div className="banner-text">MAGPIE {newMagpie} is available (you have {appUpdate?.current}). {appUpdate?.portable
                ? "Unpack the new zip and move the \"data\" folder from this one into it to keep your settings and history."
                : "Run the new installer over this one; your settings and history stay."}</div>
              <button className="primary" onClick={() => void api("/api/about/open", { what: "release" }).catch((e: ApiError) => setError(e.body.message))}>Open the download page</button>
              <button className="icon" title="Not now" aria-label="Not now" onClick={() => setAppBannerOff(true)}>✕</button>
            </div>
          )}
          {showUpdateBanner && update && (
            <div className="banner info" role="status">
              <div className="banner-text">A newer download engine is available: yt-dlp {update.latest} (you have {update.current ?? "?"}).</div>
              <button className="primary" onClick={updateEngine}>Update engine</button>
              <button className="icon" title="Not now" aria-label="Not now" onClick={() => setUpdateBannerOff(true)}>✕</button>
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="banner error" role="alert">
          <div className="banner-text">{error}</div>
          <button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setError(null)}>✕</button>
        </div>
      )}

      {page !== "main" && state && settings && (
        <main className="workspace pages">
          {page === "settings" && (
            <SettingsPage state={{ ...state, update: update ?? state.update }} settings={settings} save={saveSettings}
                          onBack={toMain} onEngine={() => setPage("engine")} />
          )}
          {page === "history" && (
            <HistoryPage catalog={state.catalog} onBack={toMain} onTrimAgain={reopenFromHistory}
                         onConvertAgain={(e) => void reconvertFromHistory(e)}
                         onEditAgain={(e) => void reeditFromHistory(e)}
                         onScanAgain={scanAgainFromHistory}
                         onOpenLinks={(urls, title) => { setTab("downloader"); downloader.current?.showMulti(urls, title); }}
                         onShowBatch={showBatch} />
          )}
          {page === "engine" && (
            <EnginePage update={update ?? state.update} settings={settings} desktop={state.desktop} save={saveSettings}
                        startUpdate={startUpdate} onStarted={() => setStartUpdate(false)} onBack={toMain} />
          )}
          {page === "about" && (
            <AboutPage onBack={toMain} onShowWelcome={() => { updateSettings({ welcome_done: false }); goHome(); }} />
          )}
        </main>
      )}

      {state && settings && (
        <>
          <HomeTab ref={homeTab} state={state} active={home && page === "main"} jobs={jobs} update={update ?? state.update}
                   settings={settings} updateSettings={updateSettings} onAbout={() => setPage("about")}
                   onTool={(t) => setTab(t === "website" ? ripSide.current : t)}
                   onLink={(u) => { setTab("downloader"); downloader.current?.load(u); }}
                   onLinks={(urls) => { setTab("downloader"); downloader.current?.showMulti(urls); }}
                   onRip={(u) => { setTab("ripper"); ripper.current?.scanAgain(u, false); }}
                   onDesign={(u) => { setTab("design"); design.current?.scanAgain(u, false); }}
                   onFiles={filesFromHome} onAgain={againFromHistory} onEdit={(f) => { setTab("touchup"); touchup.current?.openFile(f); }}
                   onHistory={() => setPage("history")} onEngine={() => setPage("engine")} onUpdateEngine={updateEngine} />
          <DownloaderTab ref={downloader} state={state} settings={settings} setSettings={setSettings}
                         updateSettings={updateSettings} updateSettingsSoon={updateSettingsSoon}
                         batches={batches} setBatches={setBatches} active={tab === "downloader" && page === "main" && !home}
                         onUpdateEngine={updateEngine} onPageMain={toMain} onShownBatch={setShownBatch} />
          <ConverterTab ref={converter} state={state} settings={settings} setSettings={setSettings}
                        updateSettingsSoon={updateSettingsSoon} active={tab === "converter" && page === "main" && !home} />
          <TrimmerTab ref={trimmer} state={state} nvenc={nvenc} settings={settings} setSettings={setSettings}
                      updateSettingsSoon={updateSettingsSoon} jobs={jobs} active={tab === "trimmer" && page === "main" && !home} />
          <RipperTab ref={ripper} state={state} settings={settings} setSettings={setSettings}
                     onEdit={(blob, name) => { setTab("touchup"); touchup.current?.openImage(blob, name); }}
                     switcher={<RipperSwitch on="ripper" onPick={setTab} />}
                     updateSettingsSoon={updateSettingsSoon} active={tab === "ripper" && page === "main" && !home} />
          <DesignTab ref={design} state={state} settings={settings} setSettings={setSettings}
                     updateSettingsSoon={updateSettingsSoon} active={tab === "design" && page === "main" && !home}
                     onImages={(u) => { setTab("ripper"); ripper.current?.scanAgain(u, false); }}
                     switcher={<RipperSwitch on="design" onPick={setTab} />} />
          <TouchUpTab ref={touchup} state={state} settings={settings} setSettings={setSettings} jobs={jobs}
                      updateSettingsSoon={updateSettingsSoon} active={tab === "touchup" && page === "main" && !home} />
        </>
      )}

      {state && (
        <DownloadsPanel version={state.version} jobs={jobs} batches={batches} catalog={state.catalog} height={settings?.downloads_height ?? 220}
                        concurrency={settings?.concurrency ?? 2} shownBatch={tab === "downloader" && page === "main" && !home ? shownBatch : null}
                        onShowBatch={showBatch} onEdit={(path) => void editPath(path)} quiet={tab === "touchup" && page === "main" && !home}
                        onHeight={(h) => updateSettings({ downloads_height: h })}
                        onConcurrency={(n) => updateSettings({ concurrency: n })} onUpdateEngine={updateEngine} />
      )}
      <ConfirmHost />
    </div>
  );
}
