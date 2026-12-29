// The Converter tab's pure logic (no React), tested with Node's test runner
// (frontend/tests/convert.test.ts, run by pytest). The real decisions (remux or
// re-encode, ffmpeg arguments) are made by the server: backend/magpie/engine/convert.py.

import type { ConvGroup, ConvOptions, ConverterSettings, MediaInfo } from "./types";

export type FileKind = "image" | "video" | "audio";

export interface TargetChoice {
  id: string;
  label: string;
  group: ConvGroup;
  hint?: string;
}

const IMAGE: TargetChoice[] = [
  { id: "png", label: "PNG", group: "image", hint: "lossless, keeps transparency" },
  { id: "jpg", label: "JPG", group: "image", hint: "small photos, no transparency" },
  { id: "webp", label: "WebP", group: "image", hint: "small, keeps transparency and animation" },
  { id: "avif", label: "AVIF", group: "image", hint: "smallest, keeps transparency" },
  { id: "gif", label: "GIF", group: "image", hint: "256 colours, keeps animation" },
  { id: "bmp", label: "BMP", group: "image", hint: "uncompressed" },
  { id: "tiff", label: "TIFF", group: "image", hint: "lossless (LZW)" },
];
const VIDEO: TargetChoice[] = [
  { id: "mp4", label: "MP4", group: "video", hint: "plays everywhere" },
  { id: "mkv", label: "MKV", group: "video", hint: "takes almost any codec" },
  { id: "webm", label: "WebM", group: "video", hint: "VP9 + Opus, for the web" },
  { id: "mov", label: "MOV", group: "video", hint: "QuickTime" },
];
// The Resolve formats sit under "Custom export", the same wording as the Downloader and Trimmer.
const CUSTOM: TargetChoice[] = [
  { id: "h264_pcm", label: "Edit in Resolve: H.264 + PCM (.mov)", group: "video", hint: "small, imports cleanly into Resolve" },
  { id: "dnxhr_sq", label: "Edit in Resolve: DNxHR SQ (.mov)", group: "video", hint: "smooth editing, big files" },
  { id: "dnxhr_hq", label: "Edit in Resolve: DNxHR HQ (.mov)", group: "video", hint: "largest, best for keying" },
];
const GIF: TargetChoice[] = [{ id: "gif_anim", label: "Animated GIF", group: "gif", hint: "palette-optimised" }];
const AUDIO: TargetChoice[] = [
  { id: "mp3", label: "MP3", group: "audio" },
  { id: "wav", label: "WAV", group: "audio", hint: "PCM, best for Resolve" },
  { id: "flac", label: "FLAC", group: "audio", hint: "lossless, smaller than WAV" },
  { id: "m4a", label: "M4A (AAC)", group: "audio" },
  { id: "ogg", label: "OGG (Vorbis)", group: "audio" },
  { id: "opus", label: "Opus", group: "audio" },
];

/** What each kind of file can become, in the order the pickers show them (groups as option groups). */
export const TARGETS: Record<FileKind, { label: string; choices: TargetChoice[] }[]> = {
  image: [{ label: "Image", choices: IMAGE }],
  video: [{ label: "Video", choices: VIDEO }, { label: "GIF", choices: GIF }, { label: "Audio only (extract)", choices: AUDIO },
          { label: "Custom export…", choices: CUSTOM }],
  audio: [{ label: "Audio", choices: AUDIO }],
};

export const DEFAULT_TARGET: Record<FileKind, string> = { image: "png", video: "mp4", audio: "mp3" };
export const KIND_LABEL: Record<FileKind, string> = { image: "Images", video: "Videos", audio: "Audio" };

export const AUDIO_BITRATES: Record<string, number[]> = {
  mp3: [320, 256, 192, 128], m4a: [256, 320, 192, 128], ogg: [192, 256, 320, 128], opus: [160, 128, 192, 256, 96, 64],
};

export function choiceFor(id: string): TargetChoice | undefined {
  for (const kind of Object.values(TARGETS)) for (const g of kind) for (const c of g.choices) if (c.id === id) return c;
  return undefined;
}

export function targetGroup(id: string): ConvGroup | null {
  return choiceFor(id)?.group ?? null;
}

export function allowedFor(kind: string, target: string): boolean {
  if (kind !== "image" && kind !== "video" && kind !== "audio") return false;
  const k = kind as FileKind;
  return TARGETS[k].some((g) => g.choices.some((c) => c.id === target));
}

export interface Override {
  target?: string;
  options?: ConvOptions;
  /** The target group the options were made for (they only apply to that group). */
  group?: ConvGroup;
}

/** A file's own options, if they still apply to the target it now gets. */
export function ownOptions(target: string, ov?: Override): Override | undefined {
  if (!ov?.options) return undefined;
  const made = ov.group ?? (ov.target ? targetGroup(ov.target) : null);
  return made === targetGroup(target) ? ov : undefined;
}

/** The target a file gets: its own override, else the batch's choice for its kind, else the default. */
export function effectiveTarget(kind: string, conv: ConverterSettings, ov?: Override): string | null {
  if (kind !== "image" && kind !== "video" && kind !== "audio") return null;
  const k = kind as FileKind;
  if (ov?.target && allowedFor(k, ov.target)) return ov.target;
  const t = conv.targets[k];
  return t && allowedFor(k, t) ? t : DEFAULT_TARGET[k];
}

/** The options for a file: the batch's options for the target's group, with the file's own on top. */
export function effectiveOptions(target: string, conv: ConverterSettings, ov?: Override): ConvOptions {
  const g = targetGroup(target);
  return { ...(g ? conv.options[g] ?? {} : {}), ...(ov?.options ?? {}) };
}

const CODEC: Record<string, string> = {
  h264: "H.264", hevc: "HEVC", av1: "AV1", vp8: "VP8", vp9: "VP9", mpeg4: "MPEG-4", prores: "ProRes", dnxhd: "DNxHR",
  mpeg2video: "MPEG-2", aac: "AAC", mp3: "MP3", opus: "Opus", vorbis: "Vorbis", flac: "FLAC", ac3: "AC-3", eac3: "E-AC-3",
  alac: "ALAC", pcm_s16le: "PCM 16-bit", pcm_s24le: "PCM 24-bit", pcm_s32le: "PCM 32-bit", pcm_f32le: "PCM float",
};
const codec = (c: string | null | undefined) => (c ? CODEC[c] ?? c.toUpperCase() : "?");

function clock(s: number | null | undefined): string {
  if (s == null || !isFinite(s)) return "";
  const t = Math.round(s);
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = t % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
}

export type Crop = { x: number; y: number; w: number; h: number };
export type CropGrip = "move" | "nw" | "ne" | "sw" | "se";
const MIN_CROP = 0.05;
const within = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), Math.max(lo, hi));

/** The largest centred crop with this shape. `shape` = width / height in fractions of the picture. */
export function centredCrop(shape: number): Crop {
  const w = Math.min(1, shape), h = Math.min(1, 1 / shape);
  return { x: (1 - w) / 2, y: (1 - h) / 2, w, h };
}

/** A crop after dragging a corner (or the whole box) by dx, dy; `shape` keeps its proportions. All in fractions. */
export function dragCrop(c: Crop, grip: CropGrip, dx: number, dy: number, shape: number | null): Crop {
  if (grip === "move") return { ...c, x: within(c.x + dx, 0, 1 - c.w), y: within(c.y + dy, 0, 1 - c.h) };
  const left = grip === "nw" || grip === "sw", top = grip === "nw" || grip === "ne";
  const right = c.x + c.w, bottom = c.y + c.h;             // the opposite corner stays put
  const roomW = left ? right : 1 - c.x, roomH = top ? bottom : 1 - c.y;
  let w = within(c.w + (left ? -dx : dx), MIN_CROP, roomW);
  let h = within(c.h + (top ? -dy : dy), MIN_CROP, roomH);
  if (shape) {
    w = Math.min(w, roomH * shape);
    h = w / shape;
  }
  return { x: left ? right - w : c.x, y: top ? bottom - h : c.y, w, h };
}

/** One line about a file: "PNG 1920×1080 · transparent", "H.264 + AAC · 1280×720 · 30 fps · 1:23". */
export function describe(info: MediaInfo | null): string {
  if (!info) return "";
  const v = info.video;
  const size = v?.width && v?.height ? `${v.width}×${v.height}` : "";
  if (info.kind === "image") {
    const fmt = info.svg ? "SVG" : info.tile_grid ? "HEIC" : (info.ext || v?.codec || "").toUpperCase();
    return [
      [fmt, size].filter(Boolean).join(" "),
      info.animated ? `animated, ${info.frames} frames` : "",
      info.alpha && !info.svg && v?.pix_fmt !== "pal8" ? "transparent" : "",
      info.tile_grid ? "tiled (iPhone)" : "",
    ].filter(Boolean).join(" · ");
  }
  if (info.kind === "video") {
    const a = info.audio[0];
    const parts = [
      codec(v?.codec) + (a ? ` + ${codec(a.codec)}` : " (no sound)"),
      size,
      v?.fps ? `${Math.round(v.fps * 100) / 100} fps` : "",
      clock(info.duration),
    ];
    if (info.audio.length > 1) parts.push(`${info.audio.length} audio tracks`);
    if (info.subtitles.length) parts.push(`${info.subtitles.length} subtitle${info.subtitles.length > 1 ? "s" : ""}`);
    return parts.filter(Boolean).join(" · ");
  }
  if (info.kind === "audio") {
    const a = info.audio[0];
    return [
      codec(a?.codec),
      a?.sample_rate ? `${a.sample_rate / 1000} kHz` : "",
      a?.channels === 1 ? "mono" : "",
      clock(info.duration),
      info.cover ? "cover art" : "",
      info.tags.title ? `“${info.tags.title}”` : "",
    ].filter(Boolean).join(" · ");
  }
  return "";
}

/** Badge colour for a plan: instant (ok), partly re-encoded (mid), re-encoded/converted (enc), impossible (bad). */
export function badgeClass(mode: string, ok: boolean): "ok" | "mid" | "enc" | "bad" {
  if (!ok) return "bad";
  if (mode === "remux" || mode === "copy") return "ok";
  if (mode === "partial") return "mid";
  return "enc";
}

/** Options made to fit the target: a bitrate the target doesn't offer falls back to its default (null). */
export function fitOptions(target: string, opts: ConvOptions): ConvOptions {
  const out = { ...opts };
  if (targetGroup(target) === "audio" && out.bitrate != null && !(AUDIO_BITRATES[target] ?? []).includes(out.bitrate)) {
    out.bitrate = null;
  }
  return out;
}

/** The files' kinds in the order the batch pickers show them, with how many of each. */
export function kindsIn(files: { kind: string }[]): { kind: FileKind; count: number }[] {
  const n: Record<string, number> = {};
  for (const f of files) n[f.kind] = (n[f.kind] ?? 0) + 1;
  return (["video", "image", "audio"] as FileKind[]).filter((k) => n[k]).map((k) => ({ kind: k, count: n[k] }));
}

/** The option groups the batch uses (to show only the option panels that matter). */
export function groupsInUse(targets: string[]): ConvGroup[] {
  const seen = new Set<ConvGroup>();
  for (const t of targets) {
    const g = targetGroup(t);
    if (g) seen.add(g);
  }
  return (["video", "gif", "image", "audio"] as ConvGroup[]).filter((g) => seen.has(g));
}
