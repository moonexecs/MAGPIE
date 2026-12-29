// The Clip Trimmer's bookkeeping, kept pure so Node can test it
// (frontend/tests/trim.test.ts): every dropped file is a Clip with its own segments,
// optional preset override and audio choice; the batch preset lives in settings.trimmer.

import type { LocalFile, Segment, TrimmerSettings, TrimOptions, TrimPlanInfo } from "./types";

export interface Clip {
  file: LocalFile;
  segments: Segment[];
  activeId: number;
  nextId: number;
  /** A preset for this clip only ("Different preset for this clip"); null = the batch preset. */
  preset: string | null;
  /** Fit size for this clip only (with its own preset). */
  sizeMb: number | null;
  /** The typed file name; empty = the automatic one. */
  name?: string;
  /** auto | mix | separate | none | t<n> */
  audio: string;
}

export const DEFAULT_TRIMMER: TrimmerSettings = {
  preset: "fit", fast: "fast_1080", audio: "mp3", more: "h264_pcm", size_mb: 10, hq_gpu: false, join: false,
  merge: false, dest_mode: "next", dest: null,
};

export function trimmerSettings(s: Partial<TrimmerSettings> | null | undefined): TrimmerSettings {
  return { ...DEFAULT_TRIMMER, ...(s ?? {}) };
}

export function newClip(file: LocalFile, segments?: [number | null, number | null][]): Clip {
  const dur = file.info?.duration ?? null;
  const segs: Segment[] = (segments && segments.length ? segments : [[0, null]]).map(([s, e], i) => ({
    id: i + 1, start: s ?? 0, end: e ?? (dur ?? null),
  }));
  return { file, segments: segs, activeId: 1, nextId: segs.length + 1, preset: null, sizeMb: null, audio: "auto" };
}

const EPS = 0.001;

/** True when the clip's segments cover the whole file (nothing marked yet). */
export function isWhole(clip: Clip): boolean {
  const dur = clip.file.info?.duration ?? null;
  if (clip.segments.length !== 1) return false;
  const s = clip.segments[0];
  return s.start <= EPS && (s.end == null || (dur != null && s.end >= dur - EPS));
}

/** What /api/trim gets as segments: null/null for a whole clip. */
export function segmentsPayload(clip: Clip): { start: number | null; end: number | null }[] {
  if (isWhole(clip)) return [{ start: null, end: null }];
  return clip.segments.map((s) => ({ start: s.start, end: s.end }));
}

export function effectivePreset(clip: Clip, ts: TrimmerSettings): string {
  return clip.preset ?? ts.preset;
}

export function optionsFor(clip: Clip, ts: TrimmerSettings): TrimOptions {
  const preset = effectivePreset(clip, ts);
  const o: TrimOptions = { audio: clip.audio || "auto", join: ts.join };
  if (preset === "fit") o.size_mb = clip.preset ? (clip.sizeMb ?? ts.size_mb) : ts.size_mb;
  if (preset === "hq") o.gpu = ts.hq_gpu;
  return o;
}

/** One /api/trim item. */
export function trimItem(clip: Clip, ts: TrimmerSettings) {
  return { file_id: clip.file.id, segments: segmentsPayload(clip), preset: effectivePreset(clip, ts),
           options: optionsFor(clip, ts), ...(clip.name?.trim() ? { name: clip.name.trim() } : {}) };
}

/**
 * "Merge into one video": every clip in the strip's order, all with the batch's
 * export (a clip's own preset doesn't apply to a merge); each keeps its segments and sound choice.
 */
export function mergeItems(clips: Clip[], ts: TrimmerSettings) {
  return clips.filter((c) => playable(c.file)).map((c) => trimItem({ ...c, preset: null, sizeMb: null, name: undefined }, ts));
}

/** True when Export all would merge (the choice is on and there are two clips or more). */
export function merging(clips: Clip[], ts: TrimmerSettings): boolean {
  return ts.merge && clips.filter((c) => playable(c.file)).length > 1;
}

/** Move one clip in the strip (drag to reorder). Out-of-range moves change nothing. */
export function moveClip<T>(list: T[], from: number, to: number): T[] {
  if (from < 0 || from >= list.length || to < 0 || to >= list.length || from === to) return list;
  const next = list.slice();
  const [it] = next.splice(from, 1);
  next.splice(to, 0, it);
  return next;
}

/** Where the selected clip is after a move (it follows its clip). */
export function indexAfterMove(index: number, from: number, to: number): number {
  if (index === from) return to;
  if (from < index && to >= index) return index - 1;
  if (from > index && to <= index) return index + 1;
  return index;
}

/** Names of the clips that would export whole (nothing marked): the warning before Export all. */
export function untrimmed(clips: Clip[]): string[] {
  return clips.filter(isWhole).map((c) => c.file.name);
}

/** N / P: the next or previous clip index (stops at the ends). */
export function stepClip(index: number, count: number, dir: 1 | -1): number {
  if (count <= 0) return -1;
  return Math.max(0, Math.min(count - 1, index + dir));
}

/** Merge new files into the strip: known ids keep their clip (segments), new ones are appended. */
export function mergeClips(list: Clip[], files: LocalFile[], segments?: [number | null, number | null][]): Clip[] {
  const byId = new Map(list.map((c) => [c.file.id, c]));
  const out = list.map((c) => {
    const f = files.find((x) => x.id === c.file.id);
    if (!f) return c;
    return segments ? newClip(f, segments) : { ...c, file: f };
  });
  for (const f of files) if (!byId.has(f.id)) out.push(newClip(f, segments));
  return out;
}

export function playable(f: LocalFile): boolean {
  return !f.error && (f.kind === "video" || f.kind === "audio") && f.exists !== false;
}

/** "about 9.5 MB · about 12 s" for the estimate line. */
export function estimateLine(plan: TrimPlanInfo | null, formatBytes: (n: number) => string): string {
  if (!plan || !plan.ok) return "";
  const parts: string[] = [];
  if (plan.estimate) parts.push(`${plan.preset === "fit" ? "about" : "up to about"} ${formatBytes(plan.estimate)}`);
  if (plan.seconds != null) parts.push(plan.seconds < 3 ? "a few seconds" : `about ${formatWait(plan.seconds)}`);
  if (plan.outputs.length > 1) parts.push(`${plan.outputs.length} files`);
  return parts.join(" · ");
}

/** Just the size, for the Export button: "about 48 MB". */
export function sizeText(plan: { estimate?: number | null; preset?: string }, formatBytes: (n: number) => string): string {
  return plan.estimate ? `${plan.preset === "fit" ? "about" : "up to"} ${formatBytes(plan.estimate)}` : "";
}

export function formatWait(s: number): string {
  if (s < 60) return `${Math.max(1, Math.round(s))} s`;
  const m = Math.floor(s / 60);
  const r = Math.round(s % 60);
  return r ? `${m} min ${r} s` : `${m} min`;
}

/** The audio menu: auto (the preset's default), mix, separate, one track each, none. */
export function audioChoices(labels: string[]): { value: string; label: string }[] {
  if (labels.length === 0) return [];
  const out = [{ value: "auto", label: "Preset default" }];
  if (labels.length > 1) {
    out.push({ value: "mix", label: "Mix all tracks into one" }, { value: "separate", label: "Keep separate tracks" });
  }
  labels.forEach((l, i) => out.push({ value: `t${i}`, label: labels.length > 1 ? `Only ${l}` : l }));
  out.push({ value: "none", label: "No sound" });
  return out;
}

/**
 * High quality's "Faster (GPU)" box. nvenc null = the graphics card check is still running
 * (it runs after the window opens): keep the user's choice and claim nothing; the
 * server waits for the answer before it plans or exports.
 */
export function gpuChoice(nvenc: boolean | null, wanted: boolean): { checked: boolean; disabled: boolean; note: string; title: string } {
  if (nvenc === null) return { checked: wanted, disabled: false, note: "checking your graphics card…", title: "MAGPIE is still checking whether your graphics card can encode video" };
  if (!nvenc) return { checked: false, disabled: true, note: "no NVIDIA encoder found", title: "No NVIDIA encoder was found on this computer" };
  return { checked: wanted, disabled: false, note: "", title: "" };
}
