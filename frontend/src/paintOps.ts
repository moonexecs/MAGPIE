// Touch Up's painting: Brush, Eraser and Restore brush. DOM-free so `node --test` covers it.
//
// One mouse drag = one Stroke. It keeps, per pixel, the strongest coverage the stroke has had so far
// and always works the result out from the picture as it was BEFORE the stroke. So going over the same
// spot twice in one stroke doesn't get darker than the chosen opacity, and a soft edge stays smooth.
// Coverage comes from the distance to the line the mouse drew, not from separate dabs.
//
// Only the tiles a stroke touches are copied (for undo) and changed: a 40 MP picture paints as quickly
// as a small one.

import { takePatch, type Doc, type Patch, type RGB } from "./imageOps.ts";
import { bake, pad } from "./transformOps.ts";

export type StrokeKind = "paint" | "erase" | "restore";
export type Box = [number, number, number, number];      // x0, y0, x1, y1 (inclusive), as compose() takes it

export interface StrokeOptions {
  kind: StrokeKind;
  size: number;                    // diameter in picture pixels
  hardness: number;                // 0..1: 1 = a crisp (anti-aliased) edge
  opacity: number;                 // 0..1, for the whole stroke
  color?: RGB;                     // paint
  real?: Doc;                      // restore: the picture without erasing and paint, same size as the doc
  weights?: Uint8Array | null;     // the selection, 0..255 per pixel; null = everywhere
}

const TILE = 128;

/** How a brush fades from its middle: full up to `lo`, nothing from `hi` on (distances in px). */
export function brushEdge(size: number, hardness: number): { lo: number; hi: number } {
  const r = Math.max(0.5, size / 2), h = Math.max(0, Math.min(1, hardness));
  // The outermost pixel is always anti-aliased, half of it outside the circle for a hard brush.
  return { lo: Math.max(0, Math.min(r * h, r - 0.5 * h)), hi: r + 0.5 * h };
}

/** Coverage 0..255 at distance `d` from the stroke's line. */
export function coverage(d: number, lo: number, hi: number): number {
  if (d <= lo) return 255;
  if (d >= hi) return 0;
  const t = (hi - d) / (hi - lo);
  return Math.round(255 * (hi - lo > 2 ? t * t * (3 - 2 * t) : t));
}

export class Stroke {
  private doc: Doc;
  private o: StrokeOptions;
  private cov: Uint8Array;                       // strongest coverage so far
  private tiles = new Map<number, Patch>();      // the picture before the stroke, where it was touched
  private lo: number;
  private hi: number;

  /** `cov` is w*h zeros; it is handed back zeroed by finish(), so it can be used again. */
  constructor(doc: Doc, o: StrokeOptions, cov: Uint8Array = new Uint8Array(doc.w * doc.h)) {
    this.doc = doc;
    this.o = o;
    this.cov = cov;
    const e = brushEdge(o.size, o.hardness);
    this.lo = e.lo;
    this.hi = e.hi;
  }

  private tile(tx: number, ty: number): Patch {
    const key = ty * Math.ceil(this.doc.w / TILE) + tx;
    let t = this.tiles.get(key);
    if (!t) {
      const x = tx * TILE, y = ty * TILE;
      t = takePatch(this.doc, [x, y, Math.min(TILE, this.doc.w - x), Math.min(TILE, this.doc.h - y)], this.o.kind !== "erase");
      this.tiles.set(key, t);
    }
    return t;
  }

  /** The mouse went from a to b (the same point for a click). Returns the box to draw again, or null. */
  line(ax: number, ay: number, bx: number, by: number): Box | null {
    const { w, h } = this.doc, { hi } = this;
    const x0 = Math.max(0, Math.floor(Math.min(ax, bx) - hi)), x1 = Math.min(w - 1, Math.ceil(Math.max(ax, bx) + hi));
    const y0 = Math.max(0, Math.floor(Math.min(ay, by) - hi)), y1 = Math.min(h - 1, Math.ceil(Math.max(ay, by) + hi));
    if (x0 > x1 || y0 > y1) return null;
    const reach = hi + TILE * Math.SQRT1_2;
    for (let ty = Math.floor(y0 / TILE); ty * TILE <= y1; ty++) {
      for (let tx = Math.floor(x0 / TILE); tx * TILE <= x1; tx++) {
        // a long diagonal line: skip the tiles of its box that it doesn't come near
        if (distToSegment((tx + 0.5) * TILE, (ty + 0.5) * TILE, ax, ay, bx, by) > reach) continue;
        this.inTile(tx, ty, Math.max(x0, tx * TILE), Math.max(y0, ty * TILE),
                    Math.min(x1, tx * TILE + TILE - 1), Math.min(y1, ty * TILE + TILE - 1), ax, ay, bx, by);
      }
    }
    return [x0, y0, x1, y1];
  }

  private inTile(tx: number, ty: number, x0: number, y0: number, x1: number, y1: number,
                 ax: number, ay: number, bx: number, by: number): void {
    const { w, pixels: p, mask } = this.doc, { cov, lo, hi } = this, { kind, opacity, color, real, weights } = this.o;
    const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy, lo2 = lo * lo, hi2 = hi * hi;
    let before: Patch | null = null;
    for (let y = y0; y <= y1; y++) {
      const py = y + 0.5 - ay;
      for (let x = x0; x <= x1; x++) {
        const i = y * w + x, sel = weights ? weights[i] : 255;
        if (!sel || cov[i] === 255) continue;
        const px = x + 0.5 - ax;
        const t = len2 ? Math.max(0, Math.min(1, (px * dx + py * dy) / len2)) : 0;
        const ex = px - t * dx, ey = py - t * dy, d2 = ex * ex + ey * ey;
        if (d2 >= hi2) continue;
        const c = d2 <= lo2 ? 255 : coverage(Math.sqrt(d2), lo, hi);
        if (c <= cov[i]) continue;
        cov[i] = c;
        before ??= this.tile(tx, ty);
        const a = (c / 255) * opacity * (sel / 255), b = (y - before.box[1]) * before.box[2] + x - before.box[0];
        const was = before.mask[b] / 255;
        if (kind === "erase") {
          mask[i] = Math.round(before.mask[b] * (1 - a));
          continue;
        }
        // "over" with a = how much of the new colour; `now` = the new colour's own transparency
        const o = i * 4, q = b * 4, bp = before.pixels!;
        const now = kind === "paint" ? 1 : real!.mask[i] / 255;
        const out = was * (1 - a) + now * a;
        const k = out > 0 ? (now * a) / out : 1;       // the new colour's share: 1 where nothing was visible
        for (let n = 0; n < 3; n++) {
          const to = kind === "paint" ? color![n] : real!.pixels[o + n];
          p[o + n] = bp[q + n] + (to - bp[q + n]) * k;
        }
        mask[i] = Math.round(out * 255);
      }
    }
  }

  /** The mouse button came up: undo and redo patches, or null when nothing changed. */
  finish(): { undo: Patch[]; redo: Patch[] } | null {
    const undo: Patch[] = [], redo: Patch[] = [];
    for (const t of this.tiles.values()) {
      const [x, y, tw, th] = t.box;
      for (let r = 0; r < th; r++) this.cov.fill(0, (y + r) * this.doc.w + x, (y + r) * this.doc.w + x + tw);
      const after = takePatch(this.doc, t.box, t.pixels !== null);
      if (same(t.mask, after.mask) && (!t.pixels || same(t.pixels, after.pixels!))) continue;
      undo.push(t);
      redo.push(after);
    }
    this.tiles.clear();
    return undo.length ? { undo, redo } : null;
  }
}

function distToSegment(x: number, y: number, ax: number, ay: number, bx: number, by: number): number {
  const dx = bx - ax, dy = by - ay, l = dx * dx + dy * dy;
  const t = l ? Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / l)) : 0;
  return Math.hypot(x - ax - t * dx, y - ay - t * dy);
}

function same(a: ArrayLike<number>, b: ArrayLike<number>): boolean {
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

// --- what the Restore brush brings back -----------------------------------------------------------------
//
// The "real picture": the opened picture with every colour change that was baked in and every change of
// size or shape, but without erasing, background removal or paint. It is worked out only when somebody
// restores something, so everything else stays as quick as it was.

export type Lazy<T> = (() => T) & { held: () => T[] };      // held: what it keeps in memory (for the undo limit)

/** `from`: what it will be worked out from, kept in memory until then. */
export function lazy<T>(make: () => T, from?: Lazy<T>): Lazy<T> {
  let todo: (() => T) | null = make, value: T;
  return Object.assign(() => {
    if (todo) { value = todo(); todo = null; from = undefined; }
    return value;
  }, { held: () => (todo ? from?.held() ?? [] : [value]) });
}

/** Already there. */
export function known<T>(value: T): Lazy<T> {
  return Object.assign(() => value, { held: () => [value] });
}

/** The real picture after colour steps were baked in and / or a change of size or shape. */
export function realAfter(real: Lazy<Doc>, steps: Parameters<typeof bake>[1], shape: (d: Doc) => Doc = (d) => d): Lazy<Doc> {
  return lazy(() => shape(steps.length ? bake(real(), steps) : real()), real);
}

/** The real picture after an outline or shadow: `after` is `before` on a bigger canvas with something
 *  drawn behind it. What the effect drew is restored as drawn; everywhere else, the picture itself. */
export function realAfterEffect(real: Doc, before: Doc, after: Doc): Doc {
  const p = (after.w - before.w) / 2, out = pad(real, p), was = pad(before, p);
  for (let i = 0; i < after.mask.length; i++) {
    const o = i * 4;
    if (after.mask[i] === was.mask[i] && (!after.mask[i] || (after.pixels[o] === was.pixels[o]
        && after.pixels[o + 1] === was.pixels[o + 1] && after.pixels[o + 2] === was.pixels[o + 2]))) continue;
    out.mask[i] = after.mask[i];
    for (let n = 0; n < 3; n++) out.pixels[o + n] = after.pixels[o + n];
  }
  return out;
}
