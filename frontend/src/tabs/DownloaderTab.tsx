// The Downloader tab (moved here from App.tsx unchanged in behaviour):
// paste a link -> preview -> mark in/out -> download. The link box belongs to this tab.
//
// Views (the middle of the window):
//   single  one video: preview + trim + output panel
//   draft   a playlist / pasted links: tick items, batch settings (BatchDraft.tsx)
//   trim    one batch item opened in the trim panel; "Use for this item" goes back to the list
//   live    a running or finished batch (BatchLive.tsx)
//
// Every sub-view has a "← Back" / "← Main screen" button, and Esc (handled by App.tsx,
// which asks this tab through goBack()) does the same:
//   trimming a batch item -> back to the list (no change);
//   running batch -> its list, or the main screen; list -> main screen (the list stays
//   open behind a "Return to the list" strip, with its ticks). Leaving a batch view
//   never stops the batch: the Downloads panel keeps showing it.
//
// Keyboard (when the focus isn't in a text box):
//   I / O        set the active segment's in / out point at the playhead
//   Space        play / pause
//   J / K / L    shuttle: reverse (press again: faster) / stop / forward (faster)
//   ← / →        nudge the playhead 1 s (with Shift: one frame)
//   [ / ]        jump to the in / out point
//   Esc          back (see above)
//
// Close: once a link is loaded, "Close" (next to its title, like the Trimmer's)
// takes the tab back to its start page (empty link box, keys hint). Marked in/out points or
// extra segments are asked about first ("Discard your marks?"). Running downloads carry on
// in the Jobs panel; a list parked behind the main screen stays parked.

import { forwardRef, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { api, ApiError } from "../api";
import { InfoCard } from "../components/InfoCard";
import { OutputPanel, type DownloadChoice } from "../components/OutputPanel";
import { PasteBox } from "../components/PasteBox";
import { Player, type PlayerHandle, type PlayerMode } from "../components/Player";
import { toggledSound } from "../components/Volume";
import { Parts, Transport } from "../components/Transport";
import { Timeline } from "../components/Timeline";
import { BatchDraftView, type BatchStart } from "../components/BatchDraft";
import { BatchLive } from "../components/BatchLive";
import type { ApiErrorBody, AppState, Batch, BatchDraft, Entry, InfoResponse, Job, Override, Segment, Settings } from "../types";
import { runTrimAction, trimKeyAction } from "../trimKeys";
import { useKeydown } from "../useKeydown";
import { barText, isUnsupported, pastedRows, refusal } from "../linkLogic";
import { clamp, formatDuration, formatTimecode } from "../util";
import { chooseFolder } from "../pickers";

interface PlaylistPage {
  kind: "playlist" | "video";
  url: string;
  list_id: string;
  title: string;
  uploader: string | null;
  platform: string;
  total: number | null;
  more: boolean;
  entries: Entry[];
}

function upsertBatch(list: Batch[], b: Batch): Batch[] {
  const i = list.findIndex((x) => x.id === b.id);
  if (i < 0) return [...list, b];
  const copy = list.slice();
  copy[i] = b;
  return copy;
}

type VideoItem = Extract<InfoResponse, { kind: "video" }>;

export interface DownloaderHandle {
  /** Open a link (History "Trim again" passes the segment taken last time). */
  load: (url: string, segment?: { start: number | null; end: number | null }) => void;
  /** Open links as a new batch list (History: the failed links of a batch). */
  showMulti: (urls: string[], title?: string) => void;
  /** Show a running/finished batch (the job panel's "Show"). */
  showBatch: (id: string) => void;
  /** One step back inside this tab (Esc). False if already on its main screen. */
  goBack: () => boolean;
}

interface Props {
  state: AppState;
  settings: Settings;
  setSettings: (s: Settings) => void;
  updateSettings: (patch: Partial<Settings>) => void;
  updateSettingsSoon: (patch: Partial<Settings>) => void;
  batches: Batch[];
  setBatches: Dispatch<SetStateAction<Batch[]>>;
  active: boolean;                 // this tab is on screen (and no page covers it)
  onUpdateEngine: () => void;
  onPageMain: () => void;          // close any page (History/Settings/Engine) and show the tabs
  onShownBatch: (id: string | null) => void;   // the batch on screen (the job panel marks it)
}

interface Banner {
  kind: "info" | "warn" | "error";
  text: string;
  detail?: string;
  actions?: { label: string; run: () => void }[];
}

export const DownloaderTab = forwardRef<DownloaderHandle, Props>(function DownloaderTab(
  { state, settings, setSettings, updateSettings, updateSettingsSoon, batches, setBatches, active: shown, onUpdateEngine, onPageMain, onShownBatch },
  ref,
) {
  const [loading, setLoading] = useState(false);
  const [linkText, setLinkText] = useState("");       // the link bar: whatever way a link arrives, it shows here
  const loadToken = useRef(0);                        // a newer link (or Close) wins over one still being read
  const [banner, setBanner] = useState<Banner | null>(null);
  const [item, setItem] = useState<VideoItem | null>(null);
  const [mode, setMode] = useState<PlayerMode>("video");
  const [duration, setDuration] = useState<number | null>(null);
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [activeId, setActiveId] = useState(1);
  const [looping, setLooping] = useState(false);
  const [shuttle, setShuttle] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [pasteKey, setPasteKey] = useState(0);        // bumped by Close: a fresh, empty link box
  const player = useRef<PlayerHandle>(null);
  const nextId = useRef(2);
  // Batches
  const [draft, setDraft] = useState<BatchDraft | null>(null);
  const [overrides, setOverrides] = useState<Record<number, Override>>({});
  const [trimFor, setTrimFor] = useState<Entry | null>(null);
  const [shownBatch, setShownBatch] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const loadingMoreRef = useRef(false);
  const draftToken = useRef(0);               // results for an older list are ignored
  const resolving = useRef(new Set<number>()); // pasted links being read right now
  const listIdRef = useRef<string | null>(null);
  const [draftParked, setDraftParked] = useState(false);      // list open behind the main screen
  const liveBatch = shownBatch ? batches.find((b) => b.id === shownBatch) ?? null : null;
  const view: "single" | "draft" | "trim" | "live" = trimFor ? "trim" : liveBatch ? "live" : draft && !draftParked ? "draft" : "single";
  const viewRef = useRef(view);
  viewRef.current = view;

  const activeRef = useRef(shown);
  activeRef.current = shown;
  const updateEngine = onUpdateEngine;

  // Leaving the tab (or opening a page) stops the preview.
  useEffect(() => {
    if (shown) return;
    player.current?.pause();
    setShuttle(0);
    setLooping(false);
  }, [shown]);

  useEffect(() => onShownBatch(view === "live" ? shownBatch : null), [view, shownBatch, onShownBatch]);

  function errorBanner(b: ApiErrorBody) {
    setBanner({
      kind: "error", text: b.message, detail: b.detail || undefined,
      actions: b.suggest_update ? [{ label: "Update engine", run: updateEngine }] : undefined,
    });
  }

  /** "Ask where to save every time": the folder dialog first (desktop window only). null = cancelled. */
  async function askFolder(dest: string): Promise<string | null> {
    if (!settings?.ask_every_time || !state?.desktop) return dest;
    try {
      return await chooseFolder(dest);
    } catch (e) {
      errorBanner((e as ApiError).body);
      return null;
    }
  }

  const volume = settings?.preview_volume ?? 0.4;
  const muted = settings?.preview_muted ?? false;
  const setSound = (v: number, m: boolean) => updateSettingsSoon({ preview_volume: v, preview_muted: m });

  // --- loading a link -------------------------------------------------------------
  async function load(url: string, segment?: { start: number | null; end: number | null }) {
    onPageMain();
    setLinkText(barText([url]));
    const token = ++loadToken.current;
    if (isUnsupported(url)) {            // paste box, Home, History "Trim again": nothing opens
      setBanner({ kind: "error", text: refusal(url), detail: url });
      setLoading(false);
      return;
    }
    setLoading(true);
    setBanner(null);
    try {
      const r = await api<InfoResponse>("/api/info", { url });
      if (token !== loadToken.current) return;
      if (r.kind === "multi") {
        showMulti(r.urls.map((u) => u.url));
        return;
      }
      if (r.kind === "playlist") {
        await openPlaylist(r.url);
        return;
      }
      toMainScreen();
      openItem(r);
      if (segment && (segment.start != null || segment.end != null)) {
        // "Trim again" from the History: start from the part taken last time.
        setSegments([{ id: 1, start: segment.start ?? 0, end: segment.end }]);
        setTime(segment.start ?? 0);
      }
    } catch (e) {
      if (token === loadToken.current) errorBanner((e as ApiError).body as ApiErrorBody);
    } finally {
      if (token === loadToken.current) setLoading(false);
    }
  }

  /** Leave the batch views for the main screen. A list stays open behind it (parked). */
  function toMainScreen() {
    setTrimFor(null);
    setShownBatch(null);
    setDraftParked(true);
    onPageMain();
  }

  // --- batches: a pasted list of links ----------------------------------------------
  function closeBatchViews() {
    setDraft(null);
    setDraftParked(false);
    setOverrides({});
    setTrimFor(null);
    setShownBatch(null);
    draftToken.current++;
    resolving.current.clear();
    listIdRef.current = null;
  }

  function newDraft(d: Omit<BatchDraft, "opened">) {
    closeBatchViews();
    listIdRef.current = d.listId;
    setDraft({ ...d, opened: Date.now() });
  }

  function showMulti(urls: string[], title?: string) {
    onPageMain();
    setLinkText(barText(urls));
    loadToken.current++;
    setLoading(false);
    if (urls.length > 0 && urls.every(isUnsupported)) {      // nothing in it could be downloaded: open no list
      setBanner({ kind: "error", text: refusal(urls[0]), detail: urls.join("\n") });
      return;
    }
    setBanner(null);
    newDraft({
      kind: "multi", url: null, title: title ?? `${urls.length} pasted links`, platform: "other", total: urls.length,
      more: false, listId: null,
      entries: pastedRows(urls),
    });
  }

  // Each pasted link is read on its own (title, length, thumbnail), two at a time.
  useEffect(() => {
    if (!draft || draft.kind !== "multi") return;
    const pending = draft.entries.filter((e) => e.status === "pending" && !resolving.current.has(e.index));
    const token = draftToken.current;
    const patch = (index: number, row: Partial<Entry>) => {
      resolving.current.delete(index);
      if (token !== draftToken.current) return;
      setDraft((d) => d && { ...d, listId: listIdRef.current, entries: d.entries.map((e) => (e.index === index ? { ...e, ...row, index, url: e.url } : e)) });
    };
    for (const e of pending.slice(0, Math.max(0, 2 - resolving.current.size))) {
      resolving.current.add(e.index);
      api<{ row: Partial<Entry>; list_id: string | null }>("/api/resolve", { url: e.url, list_id: listIdRef.current })
        .then((r) => {
          if (token === draftToken.current && r.list_id) listIdRef.current = r.list_id;
          patch(e.index, r.row);
        })
        .catch((err: ApiError) => patch(e.index, { status: "error", note: err.body.message, selectable: true }));
    }
  }, [draft]);

  // --- batches: a playlist ---------------------------------------------------------
  async function openPlaylist(url: string) {
    const token = ++loadToken.current;
    setLoading(true);
    setBanner(null);
    try {
      const r = await api<PlaylistPage>("/api/playlist", { url, count: 100 });
      if (token !== loadToken.current) return;
      if (r.kind === "video") {
        setBanner({ kind: "warn", text: "That link turned out to be a single video, not a playlist. Paste it again to open it." });
        return;
      }
      newDraft({ kind: "playlist", url: r.url, title: r.title, uploader: r.uploader, platform: r.platform,
                 total: r.total, more: r.more, listId: r.list_id, entries: r.entries });
    } catch (e) {
      if (token === loadToken.current) errorBanner((e as ApiError).body);
    } finally {
      if (token === loadToken.current) setLoading(false);
    }
  }

  const loadMore = useCallback(() => {
    if (!draft || draft.kind !== "playlist" || !draft.more || loadingMoreRef.current) return;
    loadingMoreRef.current = true;
    setLoadingMore(true);
    const token = draftToken.current;
    const start = Math.max(0, ...draft.entries.map((e) => e.index)) + 1;
    api<PlaylistPage>("/api/playlist", { url: draft.url, start, count: 100, list_id: draft.listId })
      .then((r) => {
        if (token !== draftToken.current) return;
        setDraft((d) => {
          if (!d) return d;
          const have = new Set(d.entries.map((e) => e.index));
          return { ...d, entries: [...d.entries, ...r.entries.filter((e) => !have.has(e.index))], more: r.more && r.entries.length > 0,
                   total: r.total ?? d.total, listId: r.list_id };
        });
      })
      .catch((e: ApiError) => setBanner({ kind: "error", text: e.body.message }))
      .finally(() => {
        loadingMoreRef.current = false;
        setLoadingMore(false);
      });
  }, [draft]);

  // --- batches: trim one item in the normal trim panel ------------------------------
  async function trimEntry(e: Entry) {
    setLoading(true);
    setBanner(null);
    try {
      const r = await api<InfoResponse>("/api/info", { url: e.url });
      if (r.kind !== "video") {
        setBanner({ kind: "warn", text: "This item can't be opened in the trim panel." });
        return;
      }
      openItem(r, true);
      setTrimFor(e);
      const segs = overrides[e.index]?.segments;
      if (segs?.length) {
        setSegments(segs.map((s, i) => ({ id: i + 1, start: s.start ?? 0, end: s.end })));
        nextId.current = segs.length + 1;
        setActiveId(1);
        setTime(segs[0].start ?? 0);
      }
    } catch (err) {
      errorBanner((err as ApiError).body as ApiErrorBody);
    } finally {
      setLoading(false);
    }
  }

  function setOverride(index: number, o: Override | null) {
    setOverrides((all) => {
      const next = { ...all };
      const clean = o && Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined && !(Array.isArray(v) && v.length === 0)));
      if (!clean || Object.keys(clean).length === 0) delete next[index];
      else next[index] = clean as Override;
      return next;
    });
  }

  function finishTrim(save: boolean) {
    if (save && trimFor) {
      const segs = fullVideo ? undefined : segments.map((s) => ({ start: s.start, end: s.end }));
      setOverride(trimFor.index, { ...overrides[trimFor.index], segments: segs });
    }
    setTrimFor(null);
    setItem(null);
    setBanner(null);
  }

  async function startBatch(payload: BatchStart) {
    if (!draft) return;
    const dest = await askFolder(String(payload.options.dest ?? ""));
    if (!dest) return;
    setSubmitting(true);
    try {
      const r = await api<{ batch: Batch; settings: Settings }>("/api/batches", {
        kind: draft.kind, title: draft.title, list_id: draft.listId, ...payload, options: { ...payload.options, dest },
      });
      setSettings(r.settings);
      setBatches((list) => upsertBatch(list, r.batch));
      setShownBatch(r.batch.id);
      setBanner(null);
    } catch (e) {
      const b = (e as ApiError).body;
      setBanner({ kind: "error", text: b.message, detail: b.detail || undefined });
    } finally {
      setSubmitting(false);
    }
  }

  function openItem(r: VideoItem, forBatch = false) {
    const st = r.info.start_time && r.info.start_time > 0 ? r.info.start_time : 0;
    setItem(r);
    setDuration(r.info.duration);
    setTime(st);
    setLooping(false);
    setShuttle(0);
    setPlaying(false);
    setSegments([{ id: 1, start: st, end: null }]);
    setActiveId(1);
    nextId.current = 2;
    setMode(r.preview.kind === "file" || r.preview.kind === "hls" ? "video" : r.preview.kind === "embed" ? "embed" : "thumb");
    const notes: string[] = [];
    if (st) notes.push(`The link starts at ${formatTimecode(st, false)}: set as the in-point.`);
    if (forBatch) return;
    if (r.video_with_list) {
      setBanner({
        kind: "info",
        text: (notes.join(" ") + " This video is part of a playlist.").trim(),
        actions: [
          { label: "Just this video", run: () => setBanner(null) },
          { label: "Open playlist", run: () => void openPlaylist(r.info.url) },
        ],
      });
    } else if (notes.length) setBanner({ kind: "info", text: notes.join(" ") });
  }

  function onPlayerFail(reason: string) {
    if (mode === "video" && item?.preview.embed) {
      setMode("embed");
      setBanner({ kind: "warn", text: `${reason} Switched to YouTube's own player.` });
    } else if (mode !== "thumb") {
      setMode("thumb");
      setBanner({ kind: "warn", text: `${reason} Showing the thumbnail: set the in/out times with the timeline or by typing them.` });
    }
  }

  // --- segments -------------------------------------------------------------------
  const dur = duration ?? Math.max(60, ...segments.map((s) => s.end ?? 0), time + 1);
  const active = segments.find((s) => s.id === activeId) ?? segments[0] ?? null;
  const fullVideo = segments.length === 1 && segments[0].start <= 0.001 && (segments[0].end == null || (duration != null && segments[0].end >= duration - 0.001));

  const changeSegment = useCallback((id: number, patch: Partial<Segment>) => {
    setSegments((list) => list.map((s) => {
      if (s.id !== id) return s;
      const next = { ...s, ...patch };
      next.start = clamp(next.start, 0, duration ?? Infinity);
      if (next.end != null) next.end = clamp(next.end, 0, duration ?? Infinity);
      // Keep in < out: moving one past the other pushes the other along (same length).
      if (next.end != null && next.end <= next.start) {
        const len = Math.max(0.5, (s.end ?? duration ?? next.start + 10) - s.start);
        if (patch.start !== undefined) next.end = duration != null ? Math.min(duration, next.start + len) : next.start + len;
        else next.start = Math.max(0, next.end - len);
      }
      return next;
    }));
  }, [duration]);

  function addSegment() {
    const id = nextId.current++;
    const start = clamp(time, 0, dur);
    const end = Math.min(dur, start + 10);
    setSegments((l) => [...l, { id, start, end: end > start ? end : null }]);
    setActiveId(id);
  }

  function removeSegment(id: number) {
    setSegments((l) => {
      const rest = l.filter((s) => s.id !== id);
      if (id === activeId && rest[0]) setActiveId(rest[0].id);
      return rest.length ? rest : l;
    });
  }

  function fullVideoClick() {
    setSegments([{ id: activeId, start: 0, end: null }]);
    setLooping(false);
  }

  const totalSeconds = useMemo(() => {
    if (duration == null && segments.some((s) => s.end == null)) return null;
    return segments.reduce((sum, s) => sum + Math.max(0, (s.end ?? duration ?? 0) - s.start), 0);
  }, [segments, duration]);

  // Each file's length (Discord ready checks every one against the size): null if unknown.
  const lengths = useMemo(() => {
    if (fullVideo) return duration != null ? [duration] : null;
    if (duration == null && segments.some((s) => s.end == null)) return null;
    return segments.map((s) => Math.max(0.05, (s.end ?? duration ?? 0) - s.start));
  }, [segments, duration, fullVideo]);

  // --- Close: back to the start page ------------------------------------------------
  const marked = !!item && !fullVideo;

  function closeItem() {
    player.current?.pause();
    setItem(null);
    setDuration(null);
    setTime(0);
    setPlaying(false);
    setLooping(false);
    setShuttle(0);
    setSegments([]);
    setActiveId(1);
    nextId.current = 2;
    setBanner(null);
    loadToken.current++;                    // a link still being read must not open after Close
    setLoading(false);
    setLinkText("");
    setPasteKey((k) => k + 1);
  }

  function askClose() {
    if (!marked) {
      closeItem();
      return;
    }
    setBanner({
      kind: "warn", text: "Discard your marks? The in/out points and segments for this video will be lost.",
      actions: [{ label: "Discard", run: closeItem }, { label: "Keep them", run: () => setBanner(null) }],
    });
  }

  // --- transport ------------------------------------------------------------------
  const seek = useCallback((t: number) => {
    const v = clamp(t, 0, dur);
    player.current?.seek(v);
    setTime(v);
  }, [dur]);

  // A song (SoundCloud): there is no picture to choose a format for.
  const songOnly = !!item && item.info.variants.length === 0 && item.info.has_audio && item.info.platform.id === "soundcloud";
  const fps = item?.info.fps || item?.info.variants[0]?.fps || 30;

  function togglePlay() {
    const p = player.current;
    if (!p) return;
    setShuttle(0);
    p.setRate(1);
    if (p.paused()) p.play();
    else p.pause();
  }

  function shuttleTo(rate: number) {
    const p = player.current;
    if (!p) return;
    setShuttle(rate);
    if (rate > 0) {
      p.setRate(rate);
      p.play();
    } else {
      p.pause();
      p.setRate(1);
    }
  }

  // Reverse shuttle (J): <video> can't play backwards, so step back in small seeks.
  useEffect(() => {
    if (shuttle >= 0) return;
    const iv = setInterval(() => {
      const p = player.current;
      if (!p) return;
      const t = p.time() + shuttle * 0.1;
      if (t <= 0) {
        setShuttle(0);
        p.seek(0);
      } else p.seek(t);
    }, 100);
    return () => clearInterval(iv);
  }, [shuttle]);

  // Loop the selection ("Preview selection").
  useEffect(() => {
    if (!looping || !active) return;
    const end = active.end ?? dur;
    if (time >= end - 0.03 || time < active.start - 0.5) seek(active.start);
  }, [looping, time, active, dur, seek]);

  function toggleLoop() {
    if (!active) return;
    const on = !looping;
    setLooping(on);
    if (on) {
      seek(active.start);
      player.current?.setRate(1);
      player.current?.play();
    }
  }

  const setIn = () => active && changeSegment(active.id, { start: player.current?.time() ?? time });
  const setOut = () => active && changeSegment(active.id, { end: player.current?.time() ?? time });

  // --- keyboard (shared with the Clip Trimmer: trimKeys.ts) ----------------------------
  useKeydown((e: KeyboardEvent) => {
    if (!activeRef.current) return;
    if (!item || (viewRef.current !== "single" && viewRef.current !== "trim")) return;
    const action = trimKeyAction(e);
    if (!action) return;
    const handled = runTrimAction(action, {
      now: player.current?.time() ?? time, fps, shuttle, setIn, setOut, togglePlay, shuttleTo, seek,
      pause: () => player.current?.pause(), toggleMute: () => setSound(...toggledSound(volume, muted)),
      inPoint: active ? active.start : null, outPoint: active ? active.end ?? dur : null,
    });
    if (handled) e.preventDefault();
  });

  /** One step back (the Back buttons and Esc). Returns false if already on the main screen. */
  function goBack(): boolean {
    if (viewRef.current === "trim") {
      finishTrim(false);
      return true;
    }
    if (viewRef.current === "live") {
      setShownBatch(null);
      if (draft) setDraftParked(false);       // back to the list this batch came from
      return true;
    }
    if (viewRef.current === "draft") {
      toMainScreen();
      return true;
    }
    return false;
  }

  // --- download -------------------------------------------------------------------
  async function download(choice: DownloadChoice) {
    if (!item) return;
    const dest = await askFolder(choice.dest);
    if (!dest) return;
    setSubmitting(true);
    try {
      const segs = fullVideo ? [{ start: null, end: null }] : segments.map((s) => ({ start: s.start, end: s.end }));
      const r = await api<{ jobs: Job[]; settings: Settings }>("/api/jobs", {
        item_id: item.item_id, segments: segs, preset: choice.preset, quality: choice.quality,
        trim: choice.trim, dest, filename_template: choice.template,
        ...(choice.size_mb != null ? { size_mb: choice.size_mb } : {}),
        ...(choice.join ? { join: true } : {}),
      });
      setSettings(r.settings);
      setBanner(null);
    } catch (e) {
      errorBanner((e as ApiError).body);
    } finally {
      setSubmitting(false);
    }
  }

  useImperativeHandle(ref, () => ({
    load: (url, segment) => void load(url, segment),
    showMulti: (urls, title) => showMulti(urls, title),
    showBatch: (id) => {
      onPageMain();
      setTrimFor(null);
      setShownBatch(id);
    },
    goBack,
  }));

  // --- layout ---------------------------------------------------------------------
  const onTime = useCallback((t: number) => setTime(t), []);
  const onDuration = useCallback((d: number) => setDuration((old) => old ?? d), []);
  const startAt = segments[0]?.start ?? 0;

  return (
    <div className="tab-pane" hidden={!shown}>
      <div className="tab-bar">
        <PasteBox key={pasteKey} text={linkText} onText={setLinkText} busy={loading} onLoad={(u) => void load(u)} onMulti={(urls) => showMulti(urls)} />
      </div>
      {loading && (
        <div className="link-loading" role="status">
          <span>Reading the link…</span>
          <div className="progress"><div className="progress-bar indeterminate" /></div>
        </div>
      )}

      {banner && (
        <div className={"banner " + banner.kind} role={banner.kind === "error" ? "alert" : "status"}>
          <div className="banner-text">
            {banner.text}
            {banner.detail && <details><summary>Details</summary><code>{banner.detail}</code></details>}
          </div>
          {banner.actions?.map((a) => <button key={a.label} onClick={a.run}>{a.label}</button>)}
          <button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setBanner(null)}>✕</button>
        </div>
      )}

      <main className="workspace">
        {draft && (
          <BatchDraftView key={draft.opened} draft={draft} overrides={overrides} catalog={state.catalog} settings={settings}
                          suggestedDir={state.suggested_download_dir} desktop={state.desktop} hidden={view !== "draft"}
                          loadingMore={loadingMore} busy={submitting || loading} onSettings={updateSettings}
                          onOverride={setOverride} onTrim={(e) => void trimEntry(e)} onLoadMore={loadMore}
                          onClose={closeBatchViews} onBack={toMainScreen} onStart={(pl) => void startBatch(pl)} />
        )}
        {view === "live" && liveBatch && (
          <BatchLive batch={liveBatch} catalog={state.catalog} canGoBack={!!draft}
                     onBack={() => { setShownBatch(null); setDraftParked(false); }} onMain={toMainScreen} />
        )}
        {(view === "single" || view === "trim") && <>
        <section className="stage">
          {view === "single" && draft && draftParked && (
            <div className="parked">
              <span className="badge small">{draft.kind === "playlist" ? "Playlist" : "Links"}</span>
              <span>“{draft.title}” is still open.</span>
              <button className="small" onClick={() => setDraftParked(false)}>Return to the list</button>
              <button className="icon" title="Close the list (forget the ticks)" aria-label="Close the list (forget the ticks)" onClick={closeBatchViews}>✕</button>
            </div>
          )}
          {view === "trim" && (
            <div className="parked">
              <button className="back" onClick={() => finishTrim(false)} title="Back to the list without changing this item (Esc)">← Back to the list</button>
              <span className="muted">Trimming one item of the batch.</span>
            </div>
          )}
          {item ? (
            <>
              {view === "single" && (
                <div className="clip-head">
                  <b title={item.info.title ?? ""}>{item.info.title || "This video"}</b>
                  <span className="spacer" />
                  <button className="small" onClick={askClose}
                          title="Close this video and go back to the start page (running downloads carry on)">Close</button>
                </div>
              )}
              <Player key={item.item_id + mode} ref={player} preview={item.preview} mode={mode} startAt={startAt}
                      volume={volume} muted={muted}
                      onTime={onTime} onDuration={onDuration} onPlaying={setPlaying} onFail={onPlayerFail} />
              <Transport playing={playing} canPlay={mode !== "thumb"} time={time} duration={duration} end={dur} fps={fps} shuttle={shuttle}
                         volume={volume} muted={muted} looping={looping} whole={fullVideo} wholeLabel={songOnly ? "Full song" : "Full video"} active={active}
                         onPlay={togglePlay} onSeek={seek} onSound={setSound} onIn={setIn} onOut={setOut} onLoop={toggleLoop} onWhole={fullVideoClick} />
              <Timeline key={item.item_id} duration={dur} time={time} segments={segments} activeId={active?.id ?? 0}
                        onSeek={seek} onChange={changeSegment} onSelect={setActiveId} />
              <Parts segments={segments} activeId={active?.id ?? 0} duration={duration} total={totalSeconds} whole={fullVideo}
                     onSelect={setActiveId} onChange={changeSegment} onRemove={removeSegment} onAdd={addSegment} />
              <div className="player-modes muted">
                Preview: {mode === "video" ? `${item.preview.kind === "hls" ? "HLS stream" : "low-res stream"} through MAGPIE` : mode === "embed" ? "YouTube's player" : "thumbnail only"}
                {mode !== "embed" && item.preview.embed && <button className="link" onClick={() => setMode("embed")}>Use YouTube's player</button>}
                {mode !== "video" && item.preview.src && <button className="link" onClick={() => setMode("video")}>Use the MAGPIE stream</button>}
                {mode !== "thumb" && <button className="link" onClick={() => setMode("thumb")}>No preview</button>}
              </div>
            </>
          ) : (
            <div className="empty-stage">
              <h1>{loading ? "Opening your link…" : "Paste a link to start"}</h1>
              <p>YouTube, Twitch, TikTok, X, Instagram and SoundCloud. Preview it, mark the part you want, and download only that part.</p>
              <div className="keys">
                <div><kbd>I</kbd> / <kbd>O</kbd> set in / out</div>
                <div><kbd>Space</kbd> play / pause</div>
                <div><kbd>J</kbd> <kbd>K</kbd> <kbd>L</kbd> shuttle</div>
                <div><kbd>←</kbd> <kbd>→</kbd> 1 s · with <kbd>Shift</kbd> 1 frame</div>
                <div><kbd>[</kbd> / <kbd>]</kbd> jump to in / out</div>
                <div><kbd>M</kbd> mute the preview</div>
              </div>
            </div>
          )}
        </section>

        <aside className="side">
          {item && <InfoCard info={item.info} />}
          {view === "trim" && trimFor ? (
            <div className="card trim-for-item">
              <div className="field-label">Batch item {trimFor.index}{draft ? ` of “${draft.title}”` : ""}</div>
              <div>Set the in/out point (add segments for several clips from this video), then:</div>
              <div className="estimate">
                Selected: <b>{fullVideo ? "the whole video" : formatDuration(totalSeconds)}</b>
                {segments.length > 1 && ` in ${segments.length} segments`}
              </div>
              <button className="primary big" disabled={!item} onClick={() => finishTrim(true)}>
                {fullVideo ? "Use the whole video for this item" : segments.length > 1 ? `Use these ${segments.length} segments for this item` : "Use this selection for this item"}
              </button>
              <button onClick={() => finishTrim(false)}>Back to the list (no change)</button>
              <div className="note">The format for this item is set in the list: click its row.</div>
            </div>
          ) : (
            <OutputPanel key={item?.item_id ?? "none"} songOnly={songOnly} catalog={state.catalog} settings={settings} suggestedDir={state.suggested_download_dir}
                         desktop={state.desktop} itemId={item?.item_id ?? null} rates={item?.rates ?? null}
                         platformId={item?.info.platform.id ?? null}
                         totalSeconds={totalSeconds} lengths={lengths} segments={segments} activeSegment={active} fullVideo={fullVideo}
                         busy={submitting} onSettings={updateSettings} onDownload={download} />
          )}
        </aside>
        </>}
      </main>
    </div>
  );
});
