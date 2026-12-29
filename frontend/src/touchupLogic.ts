// Touch Up: small DOM-free helpers for the tab (defaults, names, the save query).
// The pixel maths is in imageOps.ts.

import type { TouchUpSettings } from "./types";

export const TOUCHUP_DEFAULTS: TouchUpSettings = {
  format: "png", quality: 90, lossless: false, jpg_background: "#ffffff", size_mode: "as_is", size_value: 1920,
  dest_mode: "next", dest: null, view_bg: "checker", tolerance: 18, wand_tolerance: 20,
  color: "#000000", color2: "#ffffff", recent_colors: [],
};

/** What the window's <img> can show by itself; anything else goes through /api/touchup/decode. */
const WINDOW_EXTS = [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif", ".ico", ".svg"];

export function needsDecode(name: string): boolean {
  const dot = name.lastIndexOf(".");
  return dot < 0 || !WINDOW_EXTS.includes(name.slice(dot).toLowerCase());
}

/** The saved file's name, as the server makes it (shown before saving). */
export function editedName(source: string | null, format: TouchUpSettings["format"]): string {
  const base = source ? source.replace(/\.[^.\\/]*$/, "") : "pasted image";
  return `${base || "pasted image"} (edited).${format}`;
}

/** The query string of /api/touchup/save. Paths and ids are encoded; the server checks everything again. */
export function saveQuery(s: TouchUpSettings, fileId: string | null): string {
  const q = new URLSearchParams();
  q.set("format", s.format);
  q.set("quality", String(s.quality));
  if (s.format === "webp" && s.lossless) q.set("lossless", "1");
  if (s.format === "jpg") q.set("background", s.jpg_background);
  q.set("dest_mode", s.dest_mode);
  if (s.dest_mode === "folder" && s.dest) q.set("dest", s.dest);
  if (fileId) q.set("file_id", fileId);
  return q.toString();
}

export const FORMAT_LABELS: Record<TouchUpSettings["format"], string> = { png: "PNG", webp: "WebP", jpg: "JPG" };

export const FORMAT_HINTS: Record<TouchUpSettings["format"], string> = {
  png: "Keeps transparency. Best for logos and cut-outs.",
  webp: "Keeps transparency, smaller files.",
  jpg: "No transparency: see-through parts get the fill colour.",
};

/** The question before a picture with work in it closes, or null when nothing would be lost. The layers
 *  are lost even after an export: the file is one flat picture. */
export function leaveQuestion(dirty: boolean, layers: number): { text: string; ok: string } | null {
  if (layers > 1) return {
    text: (dirty ? `Discard your edits to this picture? Its ${layers} layers go too:` : `Your edits are saved, but the ${layers} layers are not:`)
      + " MAGPIE saves a flat picture, so you couldn't move or change them separately any more.",
    ok: dirty ? "Discard" : "Close the layers",
  };
  return dirty ? { text: "Discard your edits to this picture?", ok: "Discard" } : null;
}

/** A zoom factor as the toolbar shows it. */
export function zoomLabel(z: number): string {
  return `${Math.round(z * 100)} %`;
}

/** Zoom and pan that show a w × h picture whole and centred (never enlarged) in a vw × vh view.
 *  null when the view has no size, as while another page covers the tab. */
export function fitView(vw: number, vh: number, w: number, h: number): { zoom: number; pan: [number, number] } | null {
  if (vw < 1 || vh < 1 || w < 1 || h < 1) return null;
  const zoom = Math.max(0.02, Math.min(1, (vw - 24) / w, (vh - 24) / h));
  return { zoom, pan: [Math.round((vw - w * zoom) / 2), Math.round((vh - h * zoom) / 2)] };
}

/** Zoom steps for the wheel and the +/- keys (multiplicative, clamped). */
export function nextZoom(z: number, dir: 1 | -1): number {
  const k = dir > 0 ? 1.25 : 1 / 1.25;
  return Math.max(0.02, Math.min(32, z * k));
}
