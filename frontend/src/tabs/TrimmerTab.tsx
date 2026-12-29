// The Clip Trimmer tab: cut your own videos on this computer.
//
// Files come in like the Converter's (Browse…, a typed path, or dropped on the window; App.tsx
// passes drops here when this tab is on screen). The first one opens straight away; more make a
// clip strip along the top (N / P step through it).
//
// The preview plays the file itself (/local/<id>, Range) when the window can; HEVC, ProRes, 10-bit
// and the like get a 540p proxy made on the side (/local-preview/<id>, a keyframe every 0.5 s), with
// "Preparing preview… 40 %" meanwhile. In / out can be typed or set on the timeline before it is
// ready, and always refer to the original file.
//
// The output panel (TrimmerOutput.tsx) holds the preset for the batch, with an override per clip.
// The server plans every clip (/api/trim/plan: size, time, names, keyframe snap, audio tracks) and
// runs one job per output file (/api/trim); they show in the shared Jobs panel and in this clip's
// "Exported" card (Copy file, Show in folder, Open).
//
// Keys (the Downloader's, trimKeys.ts) plus N / P (next / previous clip) and Ctrl+Enter (export
// this clip). Esc (App.tsx -> goBack) closes the clip on screen.
//
// Export all can "Merge into one video" (settings.trimmer.merge): every clip's segments
// in the strip's order, one job, one file (/api/trim with merge). Drag a clip in the strip to
// change the order (pointer events, not HTML drag-and-drop: the window's own drop handler would
// take that for files dropped from Explorer).

import { forwardRef, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { Player, type PlayerHandle, type PlayerMode } from "../components/Player";
import { Parts, Transport } from "../components/Transport";
import { Timeline } from "../components/Timeline";
import { TrimmerOutput, type PlanRow } from "../components/TrimmerOutput";
import { toggledSound } from "../components/Volume";
import {
  indexAfterMove, isWhole, mergeClips, mergeItems, merging, moveClip, newClip, playable, stepClip, trimItem,
  trimmerSettings, untrimmed, type Clip,
} from "../trimLogic";
import { trimPatch } from "../exportLogic";
import { runTrimAction, trimKeyAction } from "../trimKeys";
import { useKeydown } from "../useKeydown";
import type {
  AppState, Job, LocalFile, MergePlanRow, PreviewInfo, Segment, Settings, TrimmerSettings, TrimPreviewState,
} from "../types";
import { clamp, formatDuration } from "../util";

export interface TrimmerHandle {
  /** Files registered by the server (dialog, drop, path). */
  addFiles: (files: LocalFile[], problems: string[]) => void;
  /** A drop arrived; its files are being read. */
  dropStarted: (count: number) => void;
  /** Files were dropped where MAGPIE can't see their paths (the browser view). */
  noDropPaths: () => void;
  /** An SSE "trim_preview" event (the proxy's progress). */
  previewEvent: (ev: TrimPreviewState & { file_id: string }) => void;
  /** History "Trim again…": the original file with the segments and preset used last time. */
  reopen: (file: LocalFile, settings: ReopenSettings) => void;
  /** History "Trim again…" of a merge: every clip again, in order, with merge on. */
  reopenMerge: (files: LocalFile[], settings: ReopenSettings, problems: string[]) => void;
  /** One step back (Esc). False if nothing to close. */
  goBack: () => boolean;
}

export interface ReopenSettings {
  preset?: string;
  options?: { size_mb?: number; audio?: string; gpu?: boolean };
  segments?: [number | null, number | null][];
  merge?: { path: string; segments: [number | null, number | null][]; audio: string }[];
}

interface Props {
  state: AppState;
  nvenc: boolean | null;           // graphics card encoder; null = still being checked
  settings: Settings;
  setSettings: (s: Settings) => void;
  updateSettingsSoon: (patch: Partial<Settings>) => void;
  jobs: Job[];
  active: boolean;
}

type Banner = { kind: "error" | "warn" | "info"; text: string; actions?: { label: string; run: () => void }[] } | null;

function problemText(problems: string[]): string {
  if (problems.length === 1) return problems[0];
  const first = problems.slice(0, 3).join(" · ");
  return problems.length > 3 ? `${first} · and ${problems.length - 3} more` : first;
}

function listNames(names: string[]): string {
  if (names.length <= 3) return names.join(", ");
  return `${names.slice(0, 3).join(", ")} and ${names.length - 3} more`;
}

export const TrimmerTab = forwardRef<TrimmerHandle, Props>(function TrimmerTab(p, ref) {
  const { state, nvenc, settings, setSettings, updateSettingsSoon, jobs, active: shown } = p;
  const ts: TrimmerSettings = useMemo(() => trimmerSettings(settings.trimmer), [settings.trimmer]);
  const setTs = useCallback((patch: Partial<TrimmerSettings>) => updateSettingsSoon({ trimmer: { ...ts, ...patch } }), [ts, updateSettingsSoon]);

  const [clips, setClips] = useState<Clip[]>([]);
  const [index, setIndex] = useState(-1);
  const [previews, setPreviews] = useState<Record<string, TrimPreviewState>>({});
  const [plans, setPlans] = useState<Record<string, PlanRow>>({});
  const [mergeRow, setMergeRow] = useState<MergePlanRow | null>(null);
  // Dragging a clip in the strip: where it started and where it would land.
  const [dragMove, setDragMove] = useState<{ from: number; to: number } | null>(null);
  const drag = useRef<{ from: number; x: number; centers: number[]; moved: boolean; id: number } | null>(null);
  const suppressClick = useRef(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [banner, setBanner] = useState<Banner>(null);
  const [dropping, setDropping] = useState(0);
  const [pathText, setPathText] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [sent, setSent] = useState<Set<string>>(new Set());
  // the player
  const [mode, setMode] = useState<PlayerMode>("thumb");
  const [duration, setDuration] = useState<number | null>(null);
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [looping, setLooping] = useState(false);
  const [shuttle, setShuttle] = useState(0);
  const player = useRef<PlayerHandle>(null);
  const timeFid = useRef<string | null>(null);   // the clip `time` belongs to
  const activeRef = useRef(shown);
  activeRef.current = shown;

  const clip = index >= 0 ? clips[index] ?? null : null;
  const fid = clip?.file.id ?? null;
  const preview = fid ? previews[fid] ?? null : null;

  // Leaving the tab (or opening a page) stops the preview.
  useEffect(() => {
    if (shown) return;
    player.current?.pause();
    setShuttle(0);
    setLooping(false);
  }, [shown]);

  // ---- adding and removing files -------------------------------------------------------------

  const addFiles = useCallback((incoming: LocalFile[], problems: string[], segs?: [number | null, number | null][]) => {
    setDropping(0);
    const usable = incoming.filter(playable);
    const skipped = incoming.filter((f) => !playable(f)).map((f) => (f.error ? `${f.name}: ${f.error}` : `${f.name} isn't a video or sound file.`));
    const all = [...problems, ...skipped];
    if (usable.length) {
      setClips((list) => {
        const next = mergeClips(list, usable, segs);
        // The first new file opens at once (or the one asked for again); files already in the
        // strip just keep their marks.
        const known = new Set(list.map((c) => c.file.id));
        const fresh = usable.find((f) => !known.has(f.id));
        const open = fresh ?? (segs ? usable[0] : null);
        if (open) setIndex(next.findIndex((c) => c.file.id === open.id));
        else setIndex((i) => (i < 0 ? 0 : i));
        return next;
      });
      setSent((s) => {
        const n = new Set(s);
        for (const f of usable) n.delete(f.id);
        return n;
      });
    }
    if (all.length) setBanner({ kind: "warn", text: problemText(all) });
    else if (usable.length) setBanner(null);
  }, []);

  function removeClip(id: string) {
    setClips((list) => {
      const i = list.findIndex((c) => c.file.id === id);
      const rest = list.filter((c) => c.file.id !== id);
      setIndex((cur) => (rest.length === 0 ? -1 : cur > i || cur >= rest.length ? Math.max(0, cur - 1) : cur));
      return rest;
    });
    setPreviews((pv) => Object.fromEntries(Object.entries(pv).filter(([k]) => k !== id)));
    api("/api/local/forget", { ids: [id] }).catch(() => undefined);
  }

  function clearAll() {
    const ids = clips.map((c) => c.file.id);
    setClips([]);
    setIndex(-1);
    setPreviews({});
    setPlans({});
    if (ids.length) api("/api/local/forget", { ids }).catch(() => undefined);
  }

  async function browse() {
    setBusy("browse");
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/pick", {});
      addFiles(r.files, r.problems);
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body.message });
    } finally {
      setBusy(null);
    }
  }

  async function addByPath() {
    const paths = pathText.split(/\r?\n/).map((s) => s.trim().replace(/^"(.*)"$/, "$1")).filter(Boolean);
    if (!paths.length) return;
    setBusy("path");
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/probe", { paths });
      addFiles(r.files, r.problems);
      if (r.files.length) setPathText("");
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body.message });
    } finally {
      setBusy(null);
    }
  }

  // ---- the preview of the clip on screen -------------------------------------------------------

  const askPreview = useCallback((id: string, force = false) => {
    api<TrimPreviewState>("/api/trim/preview", { file_id: id, force_proxy: force })
      .then((r) => setPreviews((pv) => ({ ...pv, [id]: { ...r, file_id: id } })))
      .catch((e: ApiError) => setPreviews((pv) => ({ ...pv, [id]: { mode: "proxy", src: null, status: "error", error: e.body.message, reason: "", file_id: id } })));
  }, []);

  // A new clip on screen: reset the player and ask how it can be previewed.
  useEffect(() => {
    setLooping(false);
    setShuttle(0);
    setPlaying(false);
    if (!clip) return;
    timeFid.current = clip.file.id;
    setDuration(clip.file.info?.duration ?? null);
    setTime(clip.segments[0]?.start ?? 0);
    if (!previews[clip.file.id]) askPreview(clip.file.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fid]);

  // Video when there is something to play, else the thumbnail (with the proxy's progress).
  useEffect(() => {
    setMode(preview?.status === "done" && preview.src ? "video" : "thumb");
  }, [preview?.status, preview?.src]);

  function onPlayerFail(reason: string) {
    if (!clip) return;
    if (preview?.mode === "direct" && clip.file.info?.video) {
      // The window couldn't play the file after all: make a proxy.
      askPreview(clip.file.id, true);
      setBanner({ kind: "info", text: `${reason} Making a preview copy instead.` });
    } else {
      setMode("thumb");
      setBanner({ kind: "warn", text: `${reason} Set the in/out times with the timeline or by typing them.` });
    }
  }

  const playerPreview: PreviewInfo = useMemo(() => ({
    kind: "local", src: preview?.status === "done" ? preview.src : null, thumbnail: clip?.file.thumb ?? null, embed: null,
  }), [preview?.status, preview?.src, clip?.file.thumb]);

  const thumbNote = !clip ? undefined
    : !preview ? "Opening…"
    : preview.status === "error" ? `No preview: ${preview.error || "it couldn't be made"}. Type the in/out times or use the timeline.`
    : preview.status === "queued" ? "Preparing preview… (waiting)"
    : preview.status === "running" ? `Preparing preview… ${Math.round(preview.percent ?? 0)} %`
    : clip.file.info?.video ? undefined : "A sound file: use the timeline, or press Space to listen.";

  // ---- segments of the clip on screen ----------------------------------------------------------

  const patchClip = useCallback((fn: (c: Clip) => Clip) => {
    setClips((list) => list.map((c, i) => (i === index ? fn(c) : c)));
  }, [index]);

  const dur = duration ?? Math.max(60, ...(clip?.segments ?? []).map((s) => s.end ?? 0), time + 1);
  const segments = clip?.segments ?? [];
  const activeSeg = segments.find((s) => s.id === clip?.activeId) ?? segments[0] ?? null;
  const whole = clip ? isWhole(clip) : true;

  const changeSegment = useCallback((id: number, patch: Partial<Segment>) => {
    patchClip((c) => ({
      ...c,
      segments: c.segments.map((s) => {
        if (s.id !== id) return s;
        const next = { ...s, ...patch };
        next.start = clamp(next.start, 0, duration ?? Infinity);
        if (next.end != null) next.end = clamp(next.end, 0, duration ?? Infinity);
        if (next.end != null && next.end <= next.start) {
          const len = Math.max(0.5, (s.end ?? duration ?? next.start + 10) - s.start);
          if (patch.start !== undefined) next.end = duration != null ? Math.min(duration, next.start + len) : next.start + len;
          else next.start = Math.max(0, next.end - len);
        }
        return next;
      }),
    }));
  }, [patchClip, duration]);

  function addSegment() {
    patchClip((c) => {
      const id = c.nextId;
      const start = clamp(time, 0, dur);
      const end = Math.min(dur, start + 10);
      return { ...c, segments: [...c.segments, { id, start, end: end > start ? end : null }], activeId: id, nextId: id + 1 };
    });
  }

  function removeSegment(id: number) {
    patchClip((c) => {
      const rest = c.segments.filter((s) => s.id !== id);
      if (!rest.length) return c;
      return { ...c, segments: rest, activeId: id === c.activeId ? rest[0].id : c.activeId };
    });
  }

  const selectSegment = (id: number) => patchClip((c) => ({ ...c, activeId: id }));

  function wholeClick() {
    patchClip((c) => ({ ...c, segments: [{ id: c.activeId, start: 0, end: duration ?? null }] }));
    setLooping(false);
  }

  const totalSeconds = useMemo(() => {
    if (duration == null && segments.some((s) => s.end == null)) return null;
    return segments.reduce((sum, s) => sum + Math.max(0, (s.end ?? duration ?? 0) - s.start), 0);
  }, [segments, duration]);

  // ---- transport (as in the Downloader) -------------------------------------------------------------

  const seek = useCallback((t: number) => {
    const v = clamp(t, 0, dur);
    player.current?.seek(v);
    setTime(v);
  }, [dur]);

  const fps = clip?.file.info?.video?.fps || 30;

  function togglePlay() {
    const pl = player.current;
    if (!pl) return;
    setShuttle(0);
    pl.setRate(1);
    if (pl.paused()) pl.play();
    else pl.pause();
  }

  function shuttleTo(rate: number) {
    const pl = player.current;
    if (!pl) return;
    setShuttle(rate);
    if (rate > 0) {
      pl.setRate(rate);
      pl.play();
    } else {
      pl.pause();
      pl.setRate(1);
    }
  }

  useEffect(() => {
    if (shuttle >= 0) return;
    const iv = setInterval(() => {
      const pl = player.current;
      if (!pl) return;
      const t = pl.time() + shuttle * 0.1;
      if (t <= 0) {
        setShuttle(0);
        pl.seek(0);
      } else pl.seek(t);
    }, 100);
    return () => clearInterval(iv);
  }, [shuttle]);

  useEffect(() => {
    if (!looping || !activeSeg) return;
    const end = activeSeg.end ?? dur;
    if (time >= end - 0.03 || time < activeSeg.start - 0.5) seek(activeSeg.start);
  }, [looping, time, activeSeg, dur, seek]);

  function toggleLoop() {
    if (!activeSeg) return;
    const on = !looping;
    setLooping(on);
    if (on) {
      seek(activeSeg.start);
      player.current?.setRate(1);
      player.current?.play();
    }
  }

  const setIn = () => activeSeg && changeSegment(activeSeg.id, { start: player.current?.time() ?? time });
  const setOut = () => activeSeg && changeSegment(activeSeg.id, { end: player.current?.time() ?? time });

  const volume = settings.preview_volume ?? 0.4;
  const muted = settings.preview_muted ?? false;
  const setSound = (v: number, m: boolean) => updateSettingsSoon({ preview_volume: v, preview_muted: m });

  function goClip(dir: 1 | -1) {
    if (clips.length < 2) return;
    player.current?.pause();
    setIndex((i) => stepClip(i, clips.length, dir));
  }

  // ---- plans (the server decides; refreshed as choices change) ------------------------------------

  const merge = merging(clips, ts);
  // A merge plans every clip with the batch's export (a clip's own preset doesn't apply to it).
  const planItems = useMemo(() => (merge ? mergeItems(clips, ts)
    : clips.filter((c) => playable(c.file)).map((c) => trimItem(c, ts))), [clips, ts, merge]);
  const folderMissing = ts.dest_mode === "folder" && !ts.dest;
  const planSeq = useRef(0);
  useEffect(() => {
    if (!planItems.length) {
      setPlans({});
      setMergeRow(null);
      setPlanError(null);
      return;
    }
    const seq = ++planSeq.current;
    const t = window.setTimeout(() => {
      const body = { items: planItems, dest_mode: folderMissing ? "next" : ts.dest_mode, dest: ts.dest, merge };
      api<{ plans: (PlanRow & { file_id: string })[]; merge?: MergePlanRow }>("/api/trim/plan", body)
        .then((r) => {
          if (seq !== planSeq.current) return;
          setPlans(Object.fromEntries(r.plans.map((x) => [x.file_id, { plan: x.plan, names: x.names, dest: x.dest }])));
          setMergeRow(r.merge ?? null);
          setPlanError(null);
        })
        .catch((e: ApiError) => seq === planSeq.current && setPlanError(e.body.message));
    }, 300);
    return () => clearTimeout(t);
  }, [planItems, ts.dest_mode, ts.dest, folderMissing, merge]);

  // ---- export ------------------------------------------------------------------------------------------

  /** Export all as one merged video: one job, the clips in the strip's order. */
  async function mergeAll() {
    if (busy === "export") return;
    if (folderMissing) {
      setBanner({ kind: "warn", text: "Choose the folder to save to (Save to, on the right)." });
      return;
    }
    if (mergeRow && !mergeRow.plan.ok) {
      setBanner({ kind: "error", text: mergeRow.plan.error });
      return;
    }
    const list = clips.filter((c) => playable(c.file));
    setBusy("export");
    setBanner(null);
    try {
      const r = await api<{ jobs: Job[]; settings: Settings }>("/api/trim", {
        items: mergeItems(list, ts), dest_mode: ts.dest_mode, dest: ts.dest, merge: true,
      });
      setSettings(r.settings);
      setSent((s) => new Set([...s, ...list.map((c) => c.file.id)]));
      setBanner({ kind: "info", text: `Merging ${list.length} clips into one video. Follow it here or in the Jobs panel below.` });
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? String(e) });
    } finally {
      setBusy(null);
    }
  }

  async function exportClips(list: Clip[], confirmed = false) {
    if (!list.length || busy === "export") return;
    if (folderMissing) {
      setBanner({ kind: "warn", text: "Choose the folder to save to (Save to, on the right)." });
      return;
    }
    const blocked = list.filter((c) => plans[c.file.id] && !plans[c.file.id].plan.ok);
    if (blocked.length) {
      setBanner({ kind: "error", text: `${blocked[0].file.name}: ${plans[blocked[0].file.id].plan.error}` });
      return;
    }
    const whole = untrimmed(list);
    if (list.length > 1 && whole.length && !confirmed) {
      setBanner({
        kind: "warn",
        text: `${whole.length === list.length ? "No clip has" : `${whole.length} of ${list.length} clips have`} nothing marked and will be exported whole: ${listNames(whole)}.`,
        actions: [
          { label: "Export anyway", run: () => void exportClips(list, true) },
          { label: "Cancel", run: () => setBanner(null) },
        ],
      });
      return;
    }
    setBusy("export");
    setBanner(null);
    try {
      const r = await api<{ jobs: Job[]; settings: Settings }>("/api/trim", {
        items: list.map((c) => trimItem(c, ts)), dest_mode: ts.dest_mode, dest: ts.dest,
      });
      setSettings(r.settings);
      setSent((s) => new Set([...s, ...list.map((c) => c.file.id)]));
      const n = r.jobs.length;
      setBanner({ kind: "info", text: `Exporting ${n} file${n === 1 ? "" : "s"}. Follow ${n === 1 ? "it" : "them"} here or in the Jobs panel below.` });
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? String(e) });
    } finally {
      setBusy(null);
    }
  }

  // ---- keyboard ----------------------------------------------------------------------------------------

  useKeydown((e: KeyboardEvent) => {
    if (!activeRef.current || !clip) return;
    const action = trimKeyAction(e, true);
    if (!action) return;
    if (action === "nextClip" || action === "prevClip") {
      goClip(action === "nextClip" ? 1 : -1);
      e.preventDefault();
      return;
    }
    if (action === "export") {
      void exportClips([clip]);
      e.preventDefault();
      return;
    }
    const handled = runTrimAction(action, {
      now: player.current?.time() ?? time, fps, shuttle, setIn, setOut, togglePlay, shuttleTo, seek,
      pause: () => player.current?.pause(), toggleMute: () => setSound(...toggledSound(volume, muted)),
      inPoint: activeSeg ? activeSeg.start : null, outPoint: activeSeg ? activeSeg.end ?? dur : null,
    });
    if (handled) e.preventDefault();
  });

  useImperativeHandle(ref, () => ({
    addFiles: (files, problems) => addFiles(files, problems),
    dropStarted: (count) => {
      setDropping(count);
      setBanner(null);
    },
    noDropPaths: () => setBanner({
      kind: "warn",
      text: "In this browser view MAGPIE can't see where dropped files are. Use Browse…, or paste the file's path above "
        + "(in Explorer: Shift + right-click the file → Copy as path). Dropping works in the MAGPIE window.",
    }),
    previewEvent: (ev) => setPreviews((pv) => (pv[ev.file_id] || clips.some((c) => c.file.id === ev.file_id)
      ? { ...pv, [ev.file_id]: { ...(pv[ev.file_id] ?? {}), ...ev, mode: "proxy" } } : pv)),
    reopen: (file, s) => {
      addFiles([file], [], s.segments?.length ? s.segments : undefined);
      setClips((list) => list.map((c) => (c.file.id !== file.id ? c : {
        ...c,
        preset: s.preset && s.preset !== ts.preset ? s.preset : null,
        sizeMb: s.preset === "fit" && s.preset !== ts.preset ? s.options?.size_mb ?? null : null,
        audio: s.options?.audio ?? "auto",
      })));
    },
    reopenMerge: (files, s, problems) => {
      // Every clip of the merge again, in its order, each with its own segments and sound.
      const byPath = new Map((s.merge ?? []).map((m) => [m.path.toLowerCase(), m]));
      const pathOf = (f: LocalFile) => `${f.folder}\\${f.name}`.toLowerCase();
      setClips((list) => {
        const known = new Set(files.map((f) => f.id));
        const rest = list.filter((c) => !known.has(c.file.id));
        const fresh = files.map((f, k) => {
          const m = byPath.get(pathOf(f)) ?? (files.length === (s.merge ?? []).length ? s.merge?.[k] : undefined);
          return { ...newClip(f, m?.segments?.length ? m.segments : undefined), audio: m?.audio ?? "auto" };
        });
        setIndex(rest.length);
        return [...rest, ...fresh];
      });
      const size = s.preset === "fit" && s.options?.size_mb ? { size_mb: s.options.size_mb } : {};
      setTs({ ...(s.preset ? trimPatch(s.preset, state.catalog.trim_presets ?? []) : {}), ...size, merge: true });
      setBanner(problems.length ? { kind: "warn", text: problemText(problems) } : null);
    },
    goBack: () => {
      if (looping) {
        setLooping(false);
        return true;
      }
      return false;
    },
  }), [addFiles, clips, ts.preset, looping, setTs, state.catalog.trim_presets]);

  // ---- the strip's order (drag a clip to move it) ------------------------------------------------------

  function stripDown(e: React.PointerEvent<HTMLDivElement>, i: number) {
    if (e.button !== 0 || (e.target as HTMLElement).closest("button")) return;
    const cards = e.currentTarget.parentElement?.querySelectorAll<HTMLElement>(".clip-card") ?? [];
    const centers = Array.from(cards, (c) => {
      const r = c.getBoundingClientRect();
      return r.left + r.width / 2;
    });
    drag.current = { from: i, x: e.clientX, centers, moved: false, id: e.pointerId };
    suppressClick.current = false;
  }

  /** Where the dragged clip would land: how many of the other clips' centres are left of the pointer. */
  function dropIndex(x: number): number {
    const d = drag.current;
    if (!d) return 0;
    return d.centers.filter((c, k) => k !== d.from && c < x).length;
  }

  function stripMove(e: React.PointerEvent<HTMLDivElement>) {
    const d = drag.current;
    if (!d || e.pointerId !== d.id) return;
    if (!d.moved) {
      if (Math.abs(e.clientX - d.x) < 6) return;
      d.moved = true;
      e.currentTarget.setPointerCapture(e.pointerId);
    }
    const to = dropIndex(e.clientX);
    setDragMove((m) => (m && m.from === d.from && m.to === to ? m : { from: d.from, to }));
  }

  function stripUp(e: React.PointerEvent<HTMLDivElement>) {
    const d = drag.current;
    drag.current = null;
    if (!d || !d.moved) {
      setDragMove(null);
      return;
    }
    suppressClick.current = true;           // the click that follows a drag doesn't select
    const to = dropIndex(e.clientX);
    setDragMove(null);
    if (to === d.from) return;
    setClips((list) => moveClip(list, d.from, to));
    setIndex((i) => indexAfterMove(i, d.from, to));
  }

  function stripCancel() {
    drag.current = null;
    setDragMove(null);
  }

  // While dragging, the strip shows the order it would have.
  const shownClips = dragMove ? moveClip(clips, dragMove.from, dragMove.to) : clips;
  const draggedId = dragMove ? clips[dragMove.from]?.file.id : null;

  // ---- layout ------------------------------------------------------------------------------------------

  const onTime = useCallback((t: number) => setTime(t), []);
  const onDuration = useCallback((d: number) => setDuration((old) => old ?? d), []);
  const clipJobs = fid ? jobs.filter((j) => j.tool === "trimmer" && j.file_id === fid && !j.merge) : [];
  const mergeJobs = jobs.filter((j) => j.tool === "trimmer" && j.merge && clips.some((c) => c.file.id === j.file_id));
  const allReady = clips.length > 1 && clips.every((c) => plans[c.file.id]?.plan.ok);

  return (
    <div className="tab-pane" hidden={!shown}>
      <div className="tab-bar">
        <div className="addbar">
          <button className="primary" onClick={() => void browse()} disabled={!state.desktop || busy === "browse"}
                  title={state.desktop ? "Choose videos to trim" : "The file dialog needs the MAGPIE window"}>
            Browse…
          </button>
          <input type="text" className="path-input" placeholder="…or paste a video's path (e.g. C:\Videos\clip.mp4)"
                 value={pathText} onChange={(e) => setPathText(e.target.value)} aria-label="Video path"
                 onKeyDown={(e) => e.key === "Enter" && void addByPath()} spellCheck={false} />
          <button onClick={() => void addByPath()} disabled={!pathText.trim() || busy === "path"}>Add</button>
        </div>
      </div>

      {dropping > 0 && (
        <div className="banner info" role="status"><div className="banner-text">Reading {dropping} dropped file{dropping === 1 ? "" : "s"}…</div></div>
      )}
      {banner && (
        <div className={`banner ${banner.kind}`} role={banner.kind === "error" ? "alert" : "status"}>
          <div className="banner-text">{banner.text}</div>
          {banner.actions?.map((a) => <button key={a.label} onClick={a.run}>{a.label}</button>)}
          <button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setBanner(null)}>✕</button>
        </div>
      )}

      <main className="workspace">
        <section className="stage">
          {clips.length > 1 && (
            <div className="clip-strip" role="listbox" aria-label="Clips (drag to change the order)">
              {shownClips.map((c) => {
                const i = clips.indexOf(c);
                return (
                <div key={c.file.id} role="option" aria-selected={i === index}
                     title={`${c.file.folder}\\${c.file.name}\nDrag to change the order${merge ? " of the merged video" : ""}`}
                     className={"clip-card" + (i === index ? " on" : "") + (c.file.id === draggedId ? " dragging" : "")}
                     onPointerDown={(e) => stripDown(e, i)} onPointerMove={stripMove} onPointerUp={stripUp}
                     onPointerCancel={stripCancel} onLostPointerCapture={() => drag.current && stripCancel()}
                     onClick={() => {
                       if (suppressClick.current) suppressClick.current = false;
                       else setIndex(i);
                     }}>
                  <span className="clip-order" aria-hidden="true">{shownClips.indexOf(c) + 1}</span>
                  {c.file.thumb ? <img src={c.file.thumb} alt="" loading="lazy" onError={(e) => (e.currentTarget.style.visibility = "hidden")} />
                                : <div className="clip-thumb-empty" />}
                  <div className="clip-name">{c.file.name}</div>
                  <div className="clip-meta">
                    <span>{formatDuration(c.file.info?.duration ?? null)}</span>
                    {!isWhole(c) && <span className="ok" title="In/out marked">trimmed ✓</span>}
                    {c.preset && <span className="tag" title="This clip has its own preset">own</span>}
                    {sent.has(c.file.id) && <span className="chip status-done">sent</span>}
                  </div>
                  <button className="icon clip-x" title="Remove from the list (the file stays)" aria-label="Remove from the list (the file stays)"
                          onClick={(e) => { e.stopPropagation(); removeClip(c.file.id); }}>✕</button>
                </div>
                );
              })}
            </div>
          )}
          {clip ? (
            <>
              <div className="clip-head">
                <b title={`${clip.file.folder}\\${clip.file.name}`}>{clip.file.name}</b>
                {clips.length > 1 && <span className="muted">Clip {index + 1} of {clips.length} · <kbd>N</kbd> / <kbd>P</kbd></span>}
                {preview?.mode === "proxy" && preview.status === "done" && (
                  <span className="chip" title={`Previewing a 540p copy: ${preview.reason}. The export uses the original.`}>540p preview</span>
                )}
                <span className="spacer" />
                {clips.length === 1 && <button className="small" onClick={clearAll} title="Close this video (the file stays)">Close</button>}
              </div>
              <Player key={`${clip.file.id}:${mode}:${playerPreview.src ?? ""}`} ref={player} preview={playerPreview} mode={mode}
                      startAt={timeFid.current === clip.file.id ? time : clip.segments[0]?.start ?? 0} volume={volume} muted={muted} thumbNote={thumbNote}
                      onTime={onTime} onDuration={onDuration} onPlaying={setPlaying} onFail={onPlayerFail} />
              {preview && (preview.status === "queued" || preview.status === "running") && (
                <div className="progress proxy-progress" aria-label="Preparing preview">
                  <div className={"progress-bar" + (preview.percent == null ? " indeterminate" : "")}
                       style={{ width: preview.percent == null ? undefined : `${Math.max(2, preview.percent)}%` }} />
                </div>
              )}
              <Transport playing={playing} canPlay={mode !== "thumb"} time={time} duration={duration} end={dur} fps={fps} shuttle={shuttle}
                         volume={volume} muted={muted} looping={looping} whole={whole} wholeLabel="Whole clip" active={activeSeg}
                         onPlay={togglePlay} onSeek={seek} onSound={setSound} onIn={setIn} onOut={setOut} onLoop={toggleLoop} onWhole={wholeClick} />
              <Timeline key={clip.file.id} duration={dur} time={time} segments={segments} activeId={activeSeg?.id ?? 0}
                        onSeek={seek} onChange={changeSegment} onSelect={selectSegment} />
              <Parts segments={segments} activeId={activeSeg?.id ?? 0} duration={duration} total={totalSeconds} whole={whole}
                     onSelect={selectSegment} onChange={changeSegment} onRemove={removeSegment} onAdd={addSegment} />
            </>
          ) : (
            <div className="empty-stage drop-zone">
              <h1>Trim your own clips</h1>
              <p>Drop a video here (a game clip from OBS, ShadowPlay or CS), or use <b>Browse…</b>. Mark the part you want,
                 pick a preset and export: small enough for Discord, fast 1080p/720p, high quality, or an instant copy.</p>
              <p className="note">Several videos make a strip of clips: <kbd>N</kbd> / <kbd>P</kbd> step through them,
                 Export all does them in one go. New files go next to the originals; nothing is ever overwritten.</p>
              <div className="keys">
                <div><kbd>I</kbd> / <kbd>O</kbd> set in / out</div>
                <div><kbd>Space</kbd> play / pause</div>
                <div><kbd>J</kbd> <kbd>K</kbd> <kbd>L</kbd> shuttle</div>
                <div><kbd>←</kbd> <kbd>→</kbd> 1 s · with <kbd>Shift</kbd> 1 frame</div>
                <div><kbd>[</kbd> / <kbd>]</kbd> jump to in / out</div>
                <div><kbd>Ctrl</kbd>+<kbd>Enter</kbd> export</div>
              </div>
            </div>
          )}
        </section>

        <aside className="side">
          <TrimmerOutput catalog={state.catalog} settings={settings} ts={ts} setTs={setTs} desktop={state.desktop}
                         nvenc={nvenc} clip={clip} clipCount={clips.length}
                         row={fid ? plans[fid] ?? null : null} planError={planError} folderMissing={folderMissing}
                         busy={busy === "export"} allReady={allReady} jobs={clipJobs}
                         merge={merge} mergeRow={mergeRow} mergeJobs={mergeJobs} onMergeAll={() => void mergeAll()}
                         onClip={patchClip} onSettings={updateSettingsSoon}
                         onSnapIn={(t) => activeSeg && changeSegment(activeSeg.id, { start: t })}
                         onExport={() => clip && void exportClips([clip])}
                         onExportAll={() => void exportClips(clips.filter((c) => playable(c.file)))} />
        </aside>
      </main>
    </div>
  );
});
