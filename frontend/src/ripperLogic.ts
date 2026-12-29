// Image Ripper grid logic (pure functions, no React): filters, sorting, the rows
// selection.ts works on, and small labels. Tested by frontend/tests/ripper.test.ts.

import type { RipImage, RipperSettings, RipScanSummary } from "./types";
import type { SelectableRow } from "./selection";

export const TYPE_CHIPS = ["PNG", "JPG", "WebP", "SVG", "GIF", "ICO", "AVIF"] as const;
export const SOURCE_CHIPS = [
  { id: "img", label: "img", hint: "<img>, <picture>, lazy images, video posters" },
  { id: "css", label: "css", hint: "CSS backgrounds and other url(...) images" },
  { id: "meta", label: "meta", hint: "og:image, twitter:image, JSON-LD logos" },
  { id: "icon", label: "icon", hint: "favicons, apple-touch-icon, the web manifest" },
  { id: "svg", label: "svg", hint: "inline <svg> drawings on the page" },
  { id: "link", label: "link", hint: "links that point straight at an image" },
  { id: "page", label: "page", hint: "loaded by the page while it ran (Deep scan)" },
] as const;
/** The same defaults as backend config.DEFAULT_SETTINGS["ripper"]. */
export const RIPPER_DEFAULTS: RipperSettings = {
  max_image_mb: 25, max_images: 500, max_total_mb: 1000, full_size: true, save_as: "original", dest_mode: "site",
  dest: null, hide_tiny: true, min_width: 0, sort: "page",
};

export const TINY = 32;
export const BIG = 500;

export interface RipFilter {
  types: string[];     // empty = every type
  sources: string[];   // empty = every source
  hideTiny: boolean;   // under 32 px on a side (incl. 1×1 tracking pixels)
  minWidth: number;    // 0 = off
  text: string;        // file name / link / alt text, every word must match
  hideFailed: boolean;
}

export const DEFAULT_FILTER: RipFilter = { types: [], sources: [], hideTiny: true, minWidth: 0, text: "", hideFailed: false };

export type RipSort = "page" | "size" | "dims";

/** Under 32 px on either side (1×1 tracking pixels too). Unknown sizes are never tiny. */
export function isTiny(im: Pick<RipImage, "width" | "height">): boolean {
  return (im.width != null && im.width < TINY) || (im.height != null && im.height < TINY);
}

/** Images that are part of the grid at all: exact duplicates and failed guesses (/favicon.ico) never are. */
export function listed(im: RipImage): boolean {
  return im.status !== "duplicate" && !(im.optional && im.status === "failed");
}

export function displayName(im: RipImage): string {
  if (im.name) return im.ext ? `${im.name}.${im.ext}` : im.name;
  if (!im.page_url && !im.url) return im.source === "svg" ? "inline SVG" : "embedded image";
  try {
    const u = new URL(im.url || im.page_url);
    const last = decodeURIComponent(u.pathname.split("/").filter(Boolean).pop() ?? "") || u.hostname;
    return last + (u.search ? "?…" : "");
  } catch {
    return im.url || im.page_url;
  }
}

export function matchesFilter(im: RipImage, f: RipFilter): boolean {
  if (!listed(im)) return false;
  const done = im.status === "done";
  if (f.hideFailed && (im.status === "failed" || im.status === "skipped")) return false;
  if (f.types.length && !(done && f.types.includes(im.type))) return false;
  if (f.sources.length && !im.sources.some((s) => f.sources.includes(s))) return false;
  if (f.hideTiny && done && isTiny(im)) return false;
  if (f.minWidth > 0 && done && (im.width ?? 0) < f.minWidth) return false;
  if (f.minWidth > 0 && !done && im.status !== "pending" && im.status !== "loading") return false;
  const words = f.text.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length) {
    const hay = `${displayName(im)} ${im.url} ${im.page_url} ${im.alt}`.toLowerCase();
    if (!words.every((w) => hay.includes(w))) return false;
  }
  return true;
}

export function sortImages(list: RipImage[], sort: RipSort): RipImage[] {
  const out = list.slice();
  if (sort === "size") out.sort((a, b) => b.size - a.size || a.order - b.order);
  else if (sort === "dims") out.sort((a, b) => (b.width ?? 0) * (b.height ?? 0) - (a.width ?? 0) * (a.height ?? 0) || a.order - b.order);
  else out.sort((a, b) => a.order - b.order);
  return out;
}

/** The images shown, in display order. */
export function visibleImages(images: RipImage[], f: RipFilter, sort: RipSort): RipImage[] {
  return sortImages(images.filter((im) => matchesFilter(im, f)), sort);
}

/** selection.ts rows: index = position in the scan's list (+1), only loaded images can be ticked. */
export function rowsFor(all: RipImage[], visible: RipImage[]): SelectableRow[] {
  const pos = new Map(all.map((im, i) => [im.id, i + 1]));
  return visible.map((im) => ({ index: pos.get(im.id)!, title: displayName(im), duration: null,
                                selectable: im.status === "done", archived: false }));
}

/** Ticked indices -> image ids (only ones that can still be saved). */
export function selectedIds(all: RipImage[], sel: Set<number>): string[] {
  return all.filter((im, i) => sel.has(i + 1) && im.status === "done").map((im) => im.id);
}

/** "Select all ≥ 500 px": the visible loaded images at least this wide (adds to the selection). */
export function selectAtLeast(sel: Set<number>, all: RipImage[], visible: RipImage[], px = BIG): Set<number> {
  const pos = new Map(all.map((im, i) => [im.id, i + 1]));
  const next = new Set(sel);
  for (const im of visible) if (im.status === "done" && (im.width ?? 0) >= px) next.add(pos.get(im.id)!);
  return next;
}

/** How many loaded images of each type / source (for the chips). */
export function chipCounts(images: RipImage[]): { types: Record<string, number>; sources: Record<string, number> } {
  const types: Record<string, number> = {};
  const sources: Record<string, number> = {};
  for (const im of images) {
    if (!listed(im)) continue;
    if (im.status === "done" && im.type) types[im.type] = (types[im.type] ?? 0) + 1;
    for (const s of im.sources) sources[s] = (sources[s] ?? 0) + 1;
  }
  return { types, sources };
}

export function toggle(list: string[], v: string): string[] {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

/** "Found 84 · loaded 62" (+ failed / skipped when there are any). */
export function progressLine(s: RipScanSummary): string {
  const c = s.counts;
  const parts = [`Found ${c.found}`, `loaded ${c.loaded}`];
  if (c.failed) parts.push(`${c.failed} couldn't load`);
  if (c.skipped) parts.push(`${c.skipped} skipped`);
  if (c.duplicates) parts.push(`${c.duplicates} duplicate${c.duplicates === 1 ? "" : "s"} merged`);
  return parts.join(" · ");
}

/** A finished quick scan that found very little: the Deep scan hint gets loud. */
export function fewFound(s: RipScanSummary): boolean {
  return s.status !== "running" && !s.modes.includes("deep") && !s.wall && s.counts.loaded < 5;
}

export function dims(im: Pick<RipImage, "width" | "height">): string {
  return im.width && im.height ? `${im.width}×${im.height}` : "size ?";
}

/** The width an SVG is drawn at for Save as PNG/JPG (its own width, at least 1024, at most 8192). */
export function svgDrawWidth(width: number | null): number {
  return Math.max(1024, Math.min(8192, Math.round(width ?? 0)));
}

/** Height for drawing an SVG at w, keeping its shape (square when unknown). */
export function svgDrawHeight(im: Pick<RipImage, "width" | "height">, w: number): number {
  return im.width && im.height ? Math.max(1, Math.round((w * im.height) / im.width)) : w;
}

/** A plain link typed without http(s):// gets https:// (the server does the same). */
export function normalizeLink(text: string): string {
  const t = text.trim();
  if (!t) return "";
  return /^[a-z][a-z0-9+.-]*:\/\//i.test(t) ? t : `https://${t}`;
}
