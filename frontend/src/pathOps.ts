// Touch Up: paths for the pen tool and the lassos, DOM-free so `node --test` covers it.
//
// A path is a list of anchor points; each may have Bézier handles (absolute image coordinates).
// The pen makes corner points (no handles) by clicking and curve points by dragging (symmetric
// handles). Lasso / polygon lasso paths are plain corner points. A closed path becomes a selection:
// a Uint8Array (0/1 per pixel) filled with the even-odd rule at pixel centres.

export interface Pt {
  x: number;
  y: number;
}

export interface Anchor extends Pt {
  in?: Pt;     // handle towards the previous point
  out?: Pt;    // handle towards the next point
}

function cubic(a: Pt, b: Pt, c: Pt, d: Pt, t: number): Pt {
  const u = 1 - t;
  return {
    x: u * u * u * a.x + 3 * u * u * t * b.x + 3 * u * t * t * c.x + t * t * t * d.x,
    y: u * u * u * a.y + 3 * u * u * t * b.y + 3 * u * t * t * c.y + t * t * t * d.y,
  };
}

/** The path as a polygon: straight segments stay single, curves are cut into short pieces (~2 px). */
export function flatten(anchors: Anchor[], closed: boolean): Pt[] {
  const out: Pt[] = [];
  const n = anchors.length;
  if (!n) return out;
  const segs = closed ? n : n - 1;
  out.push({ x: anchors[0].x, y: anchors[0].y });
  for (let i = 0; i < segs; i++) {
    const a = anchors[i], d = anchors[(i + 1) % n];
    const b = a.out ?? a, c = d.in ?? d;
    if (!a.out && !d.in) {
      out.push({ x: d.x, y: d.y });
      continue;
    }
    const len = Math.hypot(b.x - a.x, b.y - a.y) + Math.hypot(c.x - b.x, c.y - b.y) + Math.hypot(d.x - c.x, d.y - c.y);
    const steps = Math.max(4, Math.min(200, Math.ceil(len / 2)));
    for (let s = 1; s <= steps; s++) out.push(cubic(a, b, c, d, s / steps));
  }
  if (closed && out.length > 1) {
    const f = out[0], l = out[out.length - 1];
    if (Math.abs(f.x - l.x) < 1e-9 && Math.abs(f.y - l.y) < 1e-9) out.pop();
  }
  return out;
}

/** Even-odd point-in-polygon. */
export function pointInPolygon(poly: Pt[], x: number, y: number): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const a = poly[i], b = poly[j];
    if ((a.y > y) !== (b.y > y) && x < ((b.x - a.x) * (y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
  }
  return inside;
}

/** Fill a closed polygon into a w×h selection (1 = selected), even-odd, sampled at pixel centres. */
export function polygonToSelection(poly: Pt[], w: number, h: number): Uint8Array {
  const sel = new Uint8Array(w * h);
  if (poly.length < 3) return sel;
  const xs: number[] = [];
  for (let y = 0; y < h; y++) {
    const cy = y + 0.5;
    xs.length = 0;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const a = poly[i], b = poly[j];
      if ((a.y > cy) !== (b.y > cy)) xs.push(a.x + ((cy - a.y) * (b.x - a.x)) / (b.y - a.y));
    }
    xs.sort((p, q) => p - q);
    for (let k = 0; k + 1 < xs.length; k += 2) {
      const x0 = Math.max(0, Math.ceil(xs[k] - 0.5)), x1 = Math.min(w - 1, Math.floor(xs[k + 1] - 0.5));
      for (let x = x0; x <= x1; x++) sel[y * w + x] = 1;
    }
  }
  return sel;
}

/** A freehand lasso keeps a point only once the pointer moved `minDist` px (fewer, cleaner points). */
export function addLassoPoint(points: Pt[], p: Pt, minDist = 2): Pt[] {
  const last = points[points.length - 1];
  if (last && Math.hypot(p.x - last.x, p.y - last.y) < minDist) return points;
  return [...points, p];
}

/** A pen drag from the anchor to `to` gives symmetric handles (the curve passes the anchor smoothly). */
export function dragHandles(a: Pt, to: Pt): Anchor {
  return { x: a.x, y: a.y, out: { x: to.x, y: to.y }, in: { x: 2 * a.x - to.x, y: 2 * a.y - to.y } };
}

/** Is `p` close enough to the first anchor to close the path (in screen px, given the zoom)? */
export function nearStart(anchors: Pt[], p: Pt, zoom: number, px = 8): boolean {
  return anchors.length >= 3 && Math.hypot(p.x - anchors[0].x, p.y - anchors[0].y) * zoom <= px;
}

/** SVG path data for the overlay (image coordinates; the SVG is scaled like the canvas). */
export function svgPath(anchors: Anchor[], closed: boolean): string {
  if (!anchors.length) return "";
  const f = (v: number) => Math.round(v * 100) / 100;
  let d = `M${f(anchors[0].x)} ${f(anchors[0].y)}`;
  const segs = closed ? anchors.length : anchors.length - 1;
  for (let i = 0; i < segs; i++) {
    const a = anchors[i], b = anchors[(i + 1) % anchors.length];
    if (closed && i === segs - 1 && !a.out && !b.in) break;   // a straight closing line: Z draws it
    if (a.out || b.in) {
      const c1 = a.out ?? a, c2 = b.in ?? b;
      d += ` C${f(c1.x)} ${f(c1.y)} ${f(c2.x)} ${f(c2.y)} ${f(b.x)} ${f(b.y)}`;
    } else d += ` L${f(b.x)} ${f(b.y)}`;
  }
  return closed ? d + " Z" : d;
}

/** The selection's outline as SVG path data: horizontal and vertical pixel edges between in and out. */
export function selectionOutline(sel: Uint8Array, w: number, h: number): string {
  const parts: string[] = [];
  const at = (x: number, y: number) => (x >= 0 && y >= 0 && x < w && y < h ? sel[y * w + x] : 0);
  for (let y = 0; y <= h; y++) {           // horizontal edges, merged into runs
    let run = -1;
    for (let x = 0; x <= w; x++) {
      const edge = x < w && at(x, y) !== at(x, y - 1);
      if (edge && run < 0) run = x;
      if (!edge && run >= 0) { parts.push(`M${run} ${y}H${x}`); run = -1; }
    }
  }
  for (let x = 0; x <= w; x++) {           // vertical edges
    let run = -1;
    for (let y = 0; y <= h; y++) {
      const edge = y < h && at(x, y) !== at(x - 1, y);
      if (edge && run < 0) run = y;
      if (!edge && run >= 0) { parts.push(`M${x} ${run}V${y}`); run = -1; }
    }
  }
  return parts.join("");
}

/** Feather a 0/1 selection by r px into 0..255 weights (three box blurs). */
export function featherSelection(sel: Uint8Array, w: number, h: number, r: number): Uint8Array {
  const out = new Uint8Array(w * h);
  if (r < 1) { for (let i = 0; i < w * h; i++) out[i] = sel[i] * 255; return out; }
  let a = Float32Array.from(sel, (v) => v * 255);
  const box = Math.max(1, Math.round(r / 2));
  const b = new Float32Array(w * h);
  for (let pass = 0; pass < 3; pass++) {
    for (let y = 0; y < h; y++) {
      let s = 0;
      for (let x = -box; x <= box; x++) s += a[y * w + Math.min(w - 1, Math.max(0, x))];
      for (let x = 0; x < w; x++) {
        b[y * w + x] = s / (2 * box + 1);
        s += a[y * w + Math.min(w - 1, x + box + 1)] - a[y * w + Math.max(0, x - box)];
      }
    }
    for (let x = 0; x < w; x++) {
      let s = 0;
      for (let y = -box; y <= box; y++) s += b[Math.min(h - 1, Math.max(0, y)) * w + x];
      for (let y = 0; y < h; y++) {
        a[y * w + x] = s / (2 * box + 1);
        s += b[Math.min(h - 1, y + box + 1) * w + x] - b[Math.max(0, y - box) * w + x];
      }
    }
  }
  for (let i = 0; i < w * h; i++) out[i] = Math.round(a[i]);
  a = new Float32Array(0);
  return out;
}

/**
 * Apply a selection to the transparency mask. `weights` are 0..255 per pixel (255 = fully selected).
 *   cut     keep only the selection: mask = mask * weight
 *   remove  delete the selection:    mask = mask * (1 - weight)
 */
export function applySelection(mask: Uint8Array, weights: Uint8Array, mode: "cut" | "remove"): void {
  for (let i = 0; i < mask.length; i++) {
    const k = weights[i] / 255;
    mask[i] = Math.round(mask[i] * (mode === "cut" ? k : 1 - k));
  }
}

export function invertSelection(sel: Uint8Array): Uint8Array {
  return sel.map((v) => (v ? 0 : 1));
}
