// Touch Up's layers: the picture as a stack of layers, and everything that changes the
// stack. DOM-free so `node --test` covers it.
//
//   Pic    the canvas size and the layers, bottom first. Never changed in place: every change makes a
//          new Pic that shares what stayed the same, so an undo step is just "the Pic before and after".
//   Layer  its own Doc (pixels + mask) at a whole-pixel position, colour steps, what Restore brings
//          back, visibility and opacity. It may be smaller or bigger than the canvas, or partly outside.
//
// Only a Doc's pixels are ever changed in place (a brush stroke, a worker operation), recorded as
// patches. Buffers that somebody else still needs (a duplicate, the opened picture, the pixels a
// resize starts from) are "frozen": own() copies them before the first change (copy on write).

import {
  composeBox, crop, flip, patchBytes, putPatch, rotate90, trimBounds, type Adjustment, type Doc, type Patch, type RGB,
} from "./imageOps.ts";
import { known, lazy, realAfter, realAfterEffect, type Lazy } from "./paintOps.ts";
import { bake, frame, resize, rotateBy } from "./transformOps.ts";

/** Where and how a layer's original pixels are drawn: mirrored if `flip`, scaled to w × h, turned by
 *  `deg` clockwise, with the middle at (cx, cy) on the canvas. */
export interface Tf { cx: number; cy: number; w: number; h: number; deg: number; flip: boolean }

/** The pixels before the first resize / turn. Every later one starts from these again, so it never gets blurrier. */
export interface Src { doc: Doc; real: Lazy<Doc> }

export interface Layer {
  id: number;
  name: string;
  visible: boolean;
  opacity: number;           // 0..100
  x: number;                 // the Doc's top left corner on the canvas, whole pixels
  y: number;
  doc: Doc;
  adj: Adjustment[];         // colour steps, applied when drawing
  real: Lazy<Doc>;           // what the Restore brush brings back, same size as doc
  src: Src | null;           // set while the layer has been resized / turned and not edited since
  tf: Tf | null;             // how src is drawn; null = as it is
}

export interface Pic { w: number; h: number; layers: Layer[]; active: number }
export type Box = [number, number, number, number];          // x, y, w, h

/** All layers together may hold this many pixels (8 photos of 12 MP). About 14 bytes each at worst: 1.4 GB. */
export const MAX_LAYER_PIXELS = 100e6;
/** What undo may keep on top of the picture itself. */
export const MAX_UNDO_BYTES = 600e6;
export const MAX_UNDO_STEPS = 30;

// --- shared buffers ------------------------------------------------------------------------------------

const frozen = new WeakSet<object>();

/** The same picture as a second Doc without copying: both are copied only when one of them changes. */
export function share(d: Doc): Doc {
  frozen.add(d.pixels.buffer);
  frozen.add(d.mask.buffer);
  return { ...d };
}

/** Call before changing a Doc in place. `pixels` false: only the mask will change. */
export function own(d: Doc, pixels = true): Doc {
  if (frozen.has(d.mask.buffer)) d.mask = d.mask.slice();
  if (pixels && frozen.has(d.pixels.buffer)) d.pixels = d.pixels.slice();
  return d;
}

// --- layers ----------------------------------------------------------------------------------------------

let nextId = 1;

export function blankDoc(w: number, h: number): Doc {
  return { w, h, pixels: new Uint8ClampedArray(w * h * 4), mask: new Uint8Array(w * h) };
}

/** A layer from a picture. The same pixels are what Restore brings back. */
export function layerOf(doc: Doc, name: string, x = 0, y = 0): Layer {
  return { id: nextId++, name, visible: true, opacity: 100, x, y, doc, adj: [], real: known(share(doc)), src: null, tf: null };
}

/** An empty layer holds one transparent pixel; painting makes it as big as needed. */
export function emptyLayer(name: string): Layer {
  return layerOf(blankDoc(1, 1), name);
}

export function isEmpty(l: Layer): boolean {
  return l.doc.w === 1 && l.doc.h === 1 && !l.doc.mask[0];
}

export function activeLayer(p: Pic): Layer {
  return p.layers.find((l) => l.id === p.active) ?? p.layers[p.layers.length - 1];
}

export function putLayer(p: Pic, id: number, patch: Partial<Layer>): Pic {
  return { ...p, layers: p.layers.map((l) => (l.id === id ? { ...l, ...patch } : l)) };
}

/** Does the layer lie exactly on the canvas? */
export function covers(p: Pic, l: Layer): boolean {
  return l.x === 0 && l.y === 0 && l.doc.w === p.w && l.doc.h === p.h;
}

/** One plain picture, as Touch Up was before layers. */
export function isPlain(p: Pic): boolean {
  const l = p.layers[0];
  return p.layers.length === 1 && covers(p, l) && l.visible && l.opacity === 100;
}

/** "Layer 2", "logo", "logo 2", …: a name that isn't taken. */
export function freeName(p: Pic, base: string): string {
  const clean = base.trim().slice(0, 60) || "Layer", taken = new Set(p.layers.map((l) => l.name));
  if (!taken.has(clean)) return clean;
  for (let n = 2; ; n++) if (!taken.has(`${clean} ${n}`)) return `${clean} ${n}`;
}

export function newLayerName(p: Pic): string {
  const taken = new Set(p.layers.map((l) => l.name));
  for (let n = p.layers.length + 1; ; n++) if (!taken.has(`Layer ${n}`)) return `Layer ${n}`;
}

/** Add a layer and make it the active one: on top of everything, or right above layer `above`. */
export function addLayer(p: Pic, l: Layer, above?: number): Pic {
  const i = above === undefined ? p.layers.length : p.layers.findIndex((x) => x.id === above) + 1;
  return { ...p, layers: [...p.layers.slice(0, i), l, ...p.layers.slice(i)], active: l.id };
}

export function duplicateLayer(p: Pic, id: number): Pic {
  const l = p.layers.find((x) => x.id === id);
  if (!l) return p;
  const base = l.name.replace(/ copy( \d+)?$/, "");
  return addLayer(p, { ...l, id: nextId++, name: freeName(p, `${base.slice(0, 50)} copy`), doc: share(l.doc) }, id);
}

/** The layer below becomes the active one. The last layer stays. */
export function removeLayer(p: Pic, id: number): Pic {
  const i = p.layers.findIndex((l) => l.id === id);
  if (i < 0 || p.layers.length < 2) return p;
  const layers = p.layers.filter((l) => l.id !== id);
  return { ...p, layers, active: p.active === id ? layers[Math.max(0, i - 1)].id : p.active };
}

/** Move a layer to place `to` (0 = the bottom). */
export function reorder(p: Pic, id: number, to: number): Pic {
  const from = p.layers.findIndex((l) => l.id === id);
  to = Math.max(0, Math.min(p.layers.length - 1, to));
  if (from < 0 || from === to) return p;
  const layers = p.layers.filter((l) => l.id !== id);
  layers.splice(to, 0, p.layers[from]);
  return { ...p, layers };
}

/** The size that fits a w × h picture into W × H, never enlarged. */
export function fitInside(w: number, h: number, W: number, H: number): [number, number] {
  const k = Math.min(1, W / w, H / h);
  return [Math.max(1, Math.round(w * k)), Math.max(1, Math.round(h * k))];
}

// --- drawing ------------------------------------------------------------------------------------------------

/** The part of a layer inside a canvas box, in the layer's own pixels (x0, y0, x1, y1), or null. */
function inside(l: Layer, x0: number, y0: number, x1: number, y1: number): [number, number, number, number] | null {
  const a = Math.max(0, x0 - l.x), b = Math.max(0, y0 - l.y), c = Math.min(l.doc.w - 1, x1 - l.x), d = Math.min(l.doc.h - 1, y1 - l.y);
  return a > c || b > d ? null : [a, b, c, d];
}

/** What is seen: the visible layers on top of each other, as RGBA (not premultiplied). `box` = only that part. */
export function flatten(p: Pic, box: Box = [0, 0, p.w, p.h]): Uint8ClampedArray<ArrayBuffer> {
  const [bx, by, bw, bh] = box, out = new Uint8ClampedArray(bw * bh * 4), out32 = new Uint32Array(out.buffer);
  const shown = p.layers.filter((l) => l.visible && l.opacity > 0);
  const only = shown.length === 1 ? shown[0] : null;
  if (only && only.opacity === 100) {
    const r = inside(only, bx, by, bx + bw - 1, by + bh - 1);
    if (r && r[2] - r[0] + 1 === bw && r[3] - r[1] + 1 === bh) return composeBox(only.doc, only.adj, r, out) as Uint8ClampedArray<ArrayBuffer>;
  }
  for (const l of shown) {
    const r = inside(l, bx, by, bx + bw - 1, by + bh - 1);
    if (!r) continue;
    const n = r[2] - r[0] + 1, rows = 64, buf = new Uint8ClampedArray(n * rows * 4), buf32 = new Uint32Array(buf.buffer), k = l.opacity / 25500;
    for (let y0 = r[1]; y0 <= r[3]; y0 += rows) {
      const y1 = Math.min(r[3], y0 + rows - 1);
      composeBox(l.doc, l.adj, [r[0], y0, r[2], y1], buf);
      for (let y = y0; y <= y1; y++) {
        let s = (y - y0) * n, o = (y + l.y - by) * bw + r[0] + l.x - bx;
        for (const end = s + n; s < end; s++, o++) {
          const a = buf[s * 4 + 3];
          if (!a) continue;
          const ta = a * k;
          if (ta === 1) { out32[o] = buf32[s]; continue; }
          const q = o * 4, i = s * 4, ba = out[q + 3] / 255;
          if (!ba) {
            out32[o] = buf32[s];
            out[q + 3] = ta * 255;
            continue;
          }
          const oa = ta + ba * (1 - ta), t = ta / oa;
          out[q] += (buf[i] - out[q]) * t;
          out[q + 1] += (buf[i + 1] - out[q + 1]) * t;
          out[q + 2] += (buf[i + 2] - out[q + 2]) * t;
          out[q + 3] = oa * 255;
        }
      }
    }
  }
  return out;
}

/** The colour and transparency seen at one canvas pixel. */
export function pixelAt(p: Pic, x: number, y: number): [number, number, number, number] {
  const d = flatten(p, [x, y, 1, 1]);
  return [d[0], d[1], d[2], d[3]];
}

/** What a part of the picture looks like, as a Doc (the magnetic lasso follows the edges you see). */
export function seen(p: Pic, box: Box): Doc {
  const pixels = flatten(p, box), mask = new Uint8Array(box[2] * box[3]);
  for (let i = 0; i < mask.length; i++) mask[i] = pixels[i * 4 + 3];
  return { w: box[2], h: box[3], pixels, mask };
}

/** The topmost visible layer with something at that canvas point. */
export function layerAt(p: Pic, x: number, y: number): Layer | null {
  for (let i = p.layers.length - 1; i >= 0; i--) {
    const l = p.layers[i], lx = Math.floor(x) - l.x, ly = Math.floor(y) - l.y;
    if (l.visible && l.opacity > 0 && lx >= 0 && ly >= 0 && lx < l.doc.w && ly < l.doc.h && l.doc.mask[ly * l.doc.w + lx] > 25) return l;
  }
  return null;
}

/** The box around everything visible inside the canvas, or null when it's all transparent. */
export function seenBounds(p: Pic): Box | null {
  let x0 = p.w, y0 = p.h, x1 = -1, y1 = -1;
  for (const l of p.layers) {
    const r = l.visible && l.opacity > 0 ? inside(l, 0, 0, p.w - 1, p.h - 1) : null;
    if (!r) continue;
    const whole = r[0] === 0 && r[1] === 0 && r[2] === l.doc.w - 1 && r[3] === l.doc.h - 1;
    const b = trimBounds(whole ? l.doc : crop(l.doc, [r[0], r[1], r[2] - r[0] + 1, r[3] - r[1] + 1]), 0);
    if (!b) continue;
    const x = b[0] + r[0] + l.x, y = b[1] + r[1] + l.y;
    x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x + b[2]); y1 = Math.max(y1, y + b[3]);
  }
  return x1 < 0 ? null : [x0, y0, x1 - x0, y1 - y0];
}

/** Values per canvas pixel (a selection or its weights) as the layer needs them: per layer pixel, 0 outside the canvas. */
export function toLayer(v: Uint8Array, p: Pic, l: Layer): Uint8Array {
  if (covers(p, l)) return v;
  const { w, h } = l.doc, out = new Uint8Array(w * h), r = inside(l, 0, 0, p.w - 1, p.h - 1);
  if (r) for (let y = r[1]; y <= r[3]; y++) {
    const s = (y + l.y) * p.w + l.x;
    out.set(v.subarray(s + r[0], s + r[2] + 1), y * w + r[0]);
  }
  return out;
}

// --- one layer's shape ------------------------------------------------------------------------------------------

/** Cut a box out of a picture; where the box sticks out, it's transparent. */
export function reframe(d: Doc, [x, y, w, h]: Box): Doc {
  if (x >= 0 && y >= 0 && x + w <= d.w && y + h <= d.h) return crop(d, [x, y, w, h]);
  const out = blankDoc(w, h), a = Math.max(0, x), b = Math.max(0, y), c = Math.min(d.w, x + w), e = Math.min(d.h, y + h);
  if (a >= c) return out;
  for (let sy = b; sy < e; sy++) {
    const s = sy * d.w + a, o = (sy - y) * w + a - x;
    out.mask.set(d.mask.subarray(s, s + c - a), o);
    out.pixels.set(d.pixels.subarray(s * 4, (s + c - a) * 4), o * 4);
  }
  return out;
}

/** The layer with a new shape: colour steps that only apply inside a selection are baked in first (their weights
 *  wouldn't fit any more). `src` is dropped: a later resize starts from these pixels. */
function reshape(l: Layer, x: number, y: number, fn: (d: Doc) => Doc): Layer {
  const steps = l.adj.some((a) => a.weights) ? l.adj : [];
  return { ...l, x, y, doc: fn(steps.length ? bake(l.doc, steps) : l.doc), adj: steps.length ? [] : l.adj,
           real: realAfter(l.real, steps, fn), src: null, tf: null };
}

/** The layer cut (or grown with transparency) to a canvas box. */
export function layerTo(l: Layer, [x, y, w, h]: Box): Layer {
  return reshape(l, x, y, (d) => reframe(d, [x - l.x, y - l.y, w, h]));
}

export function union(a: Box, b: Box): Box {
  const x = Math.min(a[0], b[0]), y = Math.min(a[1], b[1]);
  return [x, y, Math.max(a[0] + a[2], b[0] + b[2]) - x, Math.max(a[1] + a[3], b[1] + b[3]) - y];
}

export function boxOf(l: Layer): Box {
  return [l.x, l.y, l.doc.w, l.doc.h];
}

/** The layer's frame: what the Move tool's handles sit on. */
export function tfOf(l: Layer): Tf {
  return l.tf ?? { cx: l.x + l.doc.w / 2, cy: l.y + l.doc.h / 2, w: l.doc.w, h: l.doc.h, deg: 0, flip: false };
}

export function normDeg(deg: number): number {
  const d = ((deg % 360) + 360) % 360;
  return d > 180 ? d - 360 : d;
}

/** Draw the original pixels as `t` says. The one place where a layer is resized or turned. */
export function render(d: Doc, t: Tf): Doc {
  const w = Math.max(1, Math.round(t.w)), h = Math.max(1, Math.round(t.h)), deg = normDeg(t.deg);
  let r = t.flip ? flip(d, true) : d;
  if (w !== r.w || h !== r.h) r = resize(r, w, h);
  if (deg === 90) return rotate90(r, true);
  if (deg === -90) return rotate90(r, false);
  if (deg === 180) return flip(flip(r, true), false);
  return deg ? rotateBy(r, deg) : r === d ? share(d) : r;
}

/** How big render() makes it, without drawing. */
export function renderedSize(t: Tf): [number, number] {
  const w = Math.max(1, Math.round(t.w)), h = Math.max(1, Math.round(t.h)), a = (normDeg(t.deg) * Math.PI) / 180;
  const c = Math.abs(Math.cos(a)), s = Math.abs(Math.sin(a));
  return [Math.max(1, Math.round(w * c + h * s)), Math.max(1, Math.round(w * s + h * c))];
}

/** What a resize / turn starts from: the layer's original pixels, or its present ones the first time.
 *  Colour steps limited to a selection go into the pixels first. */
export function sourceOf(l: Layer): { src: Src; adj: Adjustment[] } {
  if (l.src && !l.adj.some((a) => a.weights)) return { src: l.src, adj: l.adj };
  if (l.adj.some((a) => a.weights)) return { src: { doc: bake(l.doc, l.adj), real: realAfter(l.real, l.adj) }, adj: [] };
  return { src: { doc: share(l.doc), real: l.real }, adj: l.adj };
}

/** The layer resized / turned to `t`. `done`: render(source.doc, t), when a worker made it already. */
export function transformed(l: Layer, t: Tf, from = sourceOf(l), done?: Doc): Layer {
  // Steps baked just now changed the start: the frame it had belongs to the old pixels.
  const doc = done ?? render(from.src.doc, t);
  return { ...l, x: Math.round(t.cx - doc.w / 2), y: Math.round(t.cy - doc.h / 2), doc, adj: from.adj,
           real: lazy(() => render(from.src.real(), t), from.src.real), src: from.src, tf: t };
}

/** The frame to change when the layer is resized / turned: relative to sourceOf(l). */
export function frameOf(l: Layer): Tf {
  return l.src && l.adj.some((a) => a.weights) ? tfOf({ ...l, tf: null }) : tfOf(l);
}

export function moved(l: Layer, dx: number, dy: number): Layer {
  dx = Math.round(dx); dy = Math.round(dy);
  return { ...l, x: l.x + dx, y: l.y + dy, tf: l.tf && { ...l.tf, cx: l.tf.cx + dx, cy: l.tf.cy + dy } };
}

// --- the Move tool's handles ---------------------------------------------------------------------------------------

export type Pt = { x: number; y: number };
export type Corner = [1 | -1, 1 | -1];         // right / left, bottom / top
export const CORNERS: Corner[] = [[-1, -1], [1, -1], [1, 1], [-1, 1]];

function turn(x: number, y: number, deg: number): Pt {
  const a = (deg * Math.PI) / 180, c = Math.cos(a), s = Math.sin(a);
  return { x: c * x - s * y, y: s * x + c * y };
}

export function cornerAt(t: Tf, [sx, sy]: Corner): Pt {
  const v = turn((sx * t.w) / 2, (sy * t.h) / 2, t.deg);
  return { x: t.cx + v.x, y: t.cy + v.y };
}

export function inFrame(t: Tf, x: number, y: number): boolean {
  const v = turn(x - t.cx, y - t.cy, -t.deg);
  return Math.abs(v.x) <= t.w / 2 && Math.abs(v.y) <= t.h / 2;
}

/** A corner dragged to (x, y); the middle stays where it is. Proportional unless `free`. */
export function dragCorner(t: Tf, c: Corner, x: number, y: number, free: boolean): Tf {
  const v = turn(x - t.cx, y - t.cy, -t.deg);
  let w = 2 * v.x * c[0], h = 2 * v.y * c[1];
  if (!free) {
    const k = Math.max((w * t.w + h * t.h) / (t.w * t.w + t.h * t.h), 1 / Math.min(t.w, t.h));
    w = t.w * k; h = t.h * k;
  }
  return { ...t, w: Math.max(1, Math.round(w)), h: Math.max(1, Math.round(h)) };
}

/** Turned by the angle between two mouse positions as seen from the middle. `snap`: in steps of 15°. */
export function dragTurn(t: Tf, from: Pt, to: Pt, snap: boolean): Tf {
  const a = Math.atan2(from.y - t.cy, from.x - t.cx), b = Math.atan2(to.y - t.cy, to.x - t.cx);
  let deg = t.deg + ((b - a) * 180) / Math.PI;
  deg = snap ? Math.round(deg / 15) * 15 : Math.round(deg * 10) / 10;
  return { ...t, deg: normDeg(deg) };
}

/** The frame scaled to fit a W × H picture, in its middle. `grow`: a small one is enlarged too. */
export function fitTf(t: Tf, W: number, H: number, grow: boolean): Tf {
  const a = (t.deg * Math.PI) / 180, c = Math.abs(Math.cos(a)), s = Math.abs(Math.sin(a));
  const k = Math.min(W / (t.w * c + t.h * s), H / (t.w * s + t.h * c)), z = grow ? k : Math.min(1, k);
  return { ...t, w: Math.max(1, Math.round(t.w * z)), h: Math.max(1, Math.round(t.h * z)), cx: W / 2, cy: H / 2 };
}

/** The turn handle: outside the middle of the top edge, `out` canvas pixels away (inside when negative). */
export function knobAt(t: Tf, out: number): Pt {
  const v = turn(0, -t.h / 2 - out, t.deg);
  return { x: t.cx + v.x, y: t.cy + v.y };
}

/** Mirrored on the canvas, also when it's turned. */
export function flipTf(t: Tf, horizontal: boolean): Tf {
  return { ...t, flip: !t.flip, deg: normDeg(horizontal ? -t.deg : 180 - t.deg) };
}

/** The CSS matrix that shows a layer drawn with `was` as `now`, while it is being dragged. */
export function previewMatrix(was: Tf, now: Tf): string {
  type M = [number, number, number, number, number, number];
  const m = (t: Tf): M => {
    const a = (t.deg * Math.PI) / 180, c = Math.cos(a), s = Math.sin(a), sx = t.w * (t.flip ? -1 : 1);
    return [c * sx, s * sx, -s * t.h, c * t.h, t.cx, t.cy];
  };
  const [a, b, c, d, e, f] = m(was), k = a * d - b * c, [A, B, C, D, E, F] = m(now);
  const ia = d / k, ib = -b / k, ic = -c / k, id = a / k, ie = -(ia * e + ic * f), jf = -(ib * e + id * f);
  return `matrix(${[A * ia + C * ib, B * ia + D * ib, A * ic + C * id, B * ic + D * id, A * ie + C * jf + E, B * ie + D * jf + F]
    .map((v) => +v.toFixed(8)).join(",")})`;
}

// --- the whole picture: every layer together ---------------------------------------------------------------------------

/** Crop: every layer is cut at the new edge. One that lies outside becomes empty. */
export function cropPic(p: Pic, [x, y, w, h]: Box): Pic {
  return { ...p, w, h, layers: p.layers.map((l) => {
    const a = Math.max(l.x, x), b = Math.max(l.y, y), c = Math.min(l.x + l.doc.w, x + w), d = Math.min(l.y + l.doc.h, y + h);
    if (a === l.x && b === l.y && c === l.x + l.doc.w && d === l.y + l.doc.h) return moved(l, -x, -y);
    if (a >= c || b >= d) return { ...emptyLayer(l.name), id: l.id, visible: l.visible, opacity: l.opacity };
    const cut = layerTo(l, [a, b, c - a, d - b]);
    return { ...cut, x: a - x, y: b - y };
  }) };
}

export function resizePic(p: Pic, w: number, h: number): Pic {
  const kx = w / p.w, ky = h / p.h;
  return { ...p, w, h, layers: p.layers.map((l) => {
    const t = l.src && !l.adj.some((a) => a.weights) ? l.tf : null;
    if (isEmpty(l)) return l;
    if (t && (Math.abs(kx / ky - 1) < 0.005 || t.deg % 180 === 0)) {
      return transformed(l, { ...t, cx: t.cx * kx, cy: t.cy * ky, w: Math.max(1, t.w * kx), h: Math.max(1, t.h * ky) });
    }
    const x = Math.round(l.x * kx), y = Math.round(l.y * ky);
    const nw = Math.max(1, Math.round((l.x + l.doc.w) * kx) - x), nh = Math.max(1, Math.round((l.y + l.doc.h) * ky) - y);
    return reshape(l, x, y, (d) => resize(d, nw, nh));
  }) };
}

/** Exact changes (90° turns, mirroring): the layer keeps its original pixels. */
function exactly(l: Layer, x: number, y: number, fn: (d: Doc) => Doc, tf: (t: Tf) => Tf): Layer {
  if (l.adj.some((a) => a.weights)) return reshape(l, x, y, fn);
  return { ...reshape(l, x, y, fn), src: l.src, tf: l.tf && tf(l.tf) };
}

export function rotatePic90(p: Pic, cw: boolean): Pic {
  return { ...p, w: p.h, h: p.w, layers: p.layers.map((l) => exactly(l,
    cw ? p.h - l.y - l.doc.h : l.y, cw ? l.x : p.w - l.x - l.doc.w, (d) => rotate90(d, cw),
    (t) => ({ ...t, cx: cw ? p.h - t.cy : t.cy, cy: cw ? t.cx : p.w - t.cx, deg: normDeg(t.deg + (cw ? 90 : -90)) }))) };
}

export function flipPic(p: Pic, horizontal: boolean): Pic {
  return { ...p, layers: p.layers.map((l) => exactly(l,
    horizontal ? p.w - l.x - l.doc.w : l.x, horizontal ? l.y : p.h - l.y - l.doc.h, (d) => flip(d, horizontal),
    (t) => flipTf({ ...t, cx: horizontal ? p.w - t.cx : t.cx, cy: horizontal ? t.cy : p.h - t.cy }, horizontal))) };
}

/** Turn everything around the middle of the picture; the canvas grows to fit. */
export function rotatePicBy(p: Pic, deg: number): Pic {
  const [w, h] = renderedSize({ cx: 0, cy: 0, w: p.w, h: p.h, deg, flip: false });
  return { ...p, w, h, layers: p.layers.map((l) => {
    if (isEmpty(l)) return l;
    const t = tfOf(l), v = turn(t.cx - p.w / 2, t.cy - p.h / 2, deg), cx = w / 2 + v.x, cy = h / 2 + v.y;
    if (l.src && !l.adj.some((a) => a.weights)) return transformed(l, { ...t, cx, cy, deg: normDeg(t.deg + deg) });
    const r = reshape(l, 0, 0, (d) => rotateBy(d, deg));
    return { ...r, x: Math.round(cx - r.doc.w / 2), y: Math.round(cy - r.doc.h / 2) };
  }) };
}

/** Put everything centred on a w × h canvas with a margin. The background colour goes into a plain picture,
 *  or becomes a new layer at the bottom when there are layers. */
export function framePic(p: Pic, w: number, h: number, marginPct: number, bg: RGB | null): Pic {
  if (isPlain(p)) {
    const l = p.layers[0], fn = (d: Doc) => frame(d, w, h, marginPct, bg);
    return { ...p, w, h, layers: [{ ...l, x: 0, y: 0, doc: fn(l.adj.length ? bake(l.doc, l.adj) : l.doc), adj: [],
                                    real: realAfter(l.real, l.adj, fn), src: null, tf: null }] };
  }
  const m = Math.min(45, Math.max(0, marginPct)) / 100, s = Math.min((w * (1 - 2 * m)) / p.w, (h * (1 - 2 * m)) / p.h);
  const pw = Math.max(1, Math.round(p.w * s)), ph = Math.max(1, Math.round(p.h * s));
  const small = pw === p.w && ph === p.h ? p : resizePic(p, pw, ph), dx = Math.round((w - pw) / 2), dy = Math.round((h - ph) / 2);
  const layers = small.layers.map((l) => moved(l, dx, dy));
  if (bg) layers.unshift(layerOf(solid(w, h, bg), freeName(p, "Background colour")));
  return { ...p, w, h, layers };
}

export function solid(w: number, h: number, c: RGB, mask?: Uint8Array): Doc {
  const d = blankDoc(w, h);
  for (let i = 0; i < w * h * 4; i += 4) { d.pixels[i] = c[0]; d.pixels[i + 1] = c[1]; d.pixels[i + 2] = c[2]; d.pixels[i + 3] = 255; }
  if (mask) d.mask.set(mask);
  else d.mask.fill(255);
  return d;
}

/** An outline or shadow around one layer. On its own the picture grows with it; with other layers only the layer does. */
export function effectOn(p: Pic, id: number, fn: (d: Doc) => Doc): Pic {
  const l = p.layers.find((x) => x.id === id)!, base = l.adj.length ? bake(l.doc, l.adj) : l.doc, after = fn(base);
  const g = (after.w - base.w) / 2, alone = p.layers.length === 1;
  const real = known(realAfterEffect(realAfter(l.real, l.adj)(), base, after));
  const next: Layer = { ...l, x: alone ? l.x : l.x - g, y: alone ? l.y : l.y - g, doc: after, adj: [], real, src: null, tf: null };
  return { ...putLayer(p, id, next), w: alone ? p.w + 2 * g : p.w, h: alone ? p.h + 2 * g : p.h };
}

/** An added picture on top of everything: centred, made smaller if it's bigger than the canvas (its own
 *  pixels are kept, so it can be made bigger again without getting blurry). */
export function placePicture(p: Pic, doc: Doc, name: string): Pic {
  let l = layerOf(doc, freeName(p, name));
  const t = fitTf(tfOf(l), p.w, p.h, false);
  l = t.w === doc.w && t.h === doc.h ? { ...l, x: Math.round(t.cx - doc.w / 2), y: Math.round(t.cy - doc.h / 2) } : transformed(l, t);
  return addLayer(p, l);
}

// --- memory and undo -----------------------------------------------------------------------------------------------------

/** The pixels all layers hold, counting the originals kept for resizing. */
export function pixelsIn(p: Pic): number {
  return p.layers.reduce((n, l) => n + l.doc.w * l.doc.h + (l.src && l.src.doc.pixels.buffer !== l.doc.pixels.buffer ? l.src.doc.w * l.src.doc.h : 0), 0);
}

/** The same once layer `l` is drawn as `t` from `from`, without drawing it. */
export function pixelsWith(p: Pic, l: Layer, t: Tf, from: Src): number {
  const [w, h] = renderedSize(t), doc: Doc = { w, h, pixels: new Uint8ClampedArray(0), mask: new Uint8Array(0) };
  return pixelsIn(p.layers.some((x) => x.id === l.id) ? putLayer(p, l.id, { doc, src: from }) : { ...p, layers: [...p.layers, { ...l, doc, src: from }] });
}

/** May the picture become `after`? Always when it doesn't get bigger. */
export function hasRoom(before: Pic, after: number): boolean {
  return after <= MAX_LAYER_PIXELS || after <= pixelsIn(before);
}

function buffers(p: Pic, into: Map<object, number>): void {
  const doc = (d: Doc) => { into.set(d.pixels.buffer, d.pixels.byteLength); into.set(d.mask.buffer, d.mask.byteLength); };
  for (const l of p.layers) {
    doc(l.doc);
    if (l.src) { doc(l.src.doc); l.src.real.held().forEach(doc); }
    l.real.held().forEach(doc);
    for (const a of l.adj) if (a.weights) into.set(a.weights.buffer, a.weights.byteLength);
  }
}

const sum = (m: Map<object, number>) => { let n = 0; for (const v of m.values()) n += v; return n; };

/** Bytes a picture keeps in memory (what is shared counts once). */
export function bytesIn(p: Pic): number {
  const m = new Map<object, number>();
  buffers(p, m);
  return sum(m);
}

export interface Step {
  label: string;
  before: Pic;
  after: Pic;
  patch?: { doc: Doc; undo: Patch[]; redo: Patch[] };   // a Doc that was changed in place
  merge?: string;                                       // steps with the same key in quick succession are one (arrow keys, sliders)
}

/** Undo and redo. Steps must be undone in order, which is what makes changing a Doc in place safe. */
export class History {
  private back: (Step & { at: number })[] = [];
  private forth: (Step & { at: number })[] = [];
  private maxSteps: number;
  private maxBytes: number;

  constructor(maxSteps = MAX_UNDO_STEPS, maxBytes = MAX_UNDO_BYTES) {
    this.maxSteps = maxSteps;
    this.maxBytes = maxBytes;
  }

  get canUndo() { return this.back.length > 0; }
  get canRedo() { return this.forth.length > 0; }
  get steps() { return this.back.length; }

  push(s: Step, now = Date.now()): void {
    const last = this.back[this.back.length - 1];
    if (s.merge && last?.merge === s.merge && !this.forth.length && now - last.at < 1000) {
      last.after = s.after;
      last.at = now;
    } else this.back.push({ ...s, at: now });
    this.forth = [];
    this.limit();
  }

  /** Forget the oldest steps when there are too many or they hold too much. The newest one always stays. */
  private limit(): void {
    if (this.back.length > this.maxSteps) this.back.splice(0, this.back.length - this.maxSteps);
    const all = new Map<object, number>();
    let i = this.back.length - 1;
    buffers(this.back[i].after, all);
    const live = sum(all);
    let patches = 0;
    for (; i >= 0; i--) {
      const s = this.back[i];
      buffers(s.before, all);
      buffers(s.after, all);
      for (const q of [...(s.patch?.undo ?? []), ...(s.patch?.redo ?? [])]) patches += patchBytes(q);
      if (sum(all) - live + patches > this.maxBytes && i < this.back.length - 1) {
        this.back.splice(0, i + 1);
        return;
      }
    }
  }

  undo(): Step | null {
    const s = this.back.pop();
    if (!s) return null;
    apply(s, "undo");
    this.forth.push(s);
    return s;
  }

  redo(): Step | null {
    const s = this.forth.pop();
    if (!s) return null;
    apply(s, "redo");
    s.at = 0;                          // a redone step never merges with a new one
    this.back.push(s);
    return s;
  }

  clear(): void {
    this.back = [];
    this.forth = [];
  }
}

function apply(s: Step, dir: "undo" | "redo"): void {
  if (!s.patch) return;
  const { doc } = s.patch, patches = s.patch[dir];
  own(doc, patches.some((q) => q.pixels));
  for (const q of patches) putPatch(doc, q);
}

