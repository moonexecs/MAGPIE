// Touch Up: geometry and effects that make a new document, plus the magnetic lasso's
// livewire. DOM-free so `node --test` covers it. All sampling is premultiplied by the mask so
// transparent pixels never bleed their (hidden) colour into the edges.

import { compose, type Adjustment, type Doc, type RGB } from "./imageOps.ts";
import type { Pt } from "./pathOps.ts";

function blank(w: number, h: number): Doc {
  return { w, h, pixels: new Uint8ClampedArray(w * h * 4), mask: new Uint8Array(w * h) };
}

/** Bake the colour steps into the pixels (before an effect that adds new colours, like a frame). */
export function bake(doc: Doc, adjustments: Adjustment[]): Doc {
  const out = blank(doc.w, doc.h);
  compose(doc, adjustments, out.pixels);
  out.mask.set(doc.mask);
  for (let i = 0; i < doc.w * doc.h; i++) out.pixels[i * 4 + 3] = 255;
  return out;
}

const f32 = Math.fround;

/** Premultiplied floats [r*a, g*a, b*a, a] into the picture, from pixel `at` on. */
function putPremul(f: Float32Array, out: Doc, at: number): void {
  for (let i = 0, n = f.length / 4; i < n; i++) {
    const a = f[i * 4 + 3], o = (at + i) * 4;
    if (a > 1e-4) {
      out.pixels[o] = f[i * 4] / a;
      out.pixels[o + 1] = f[i * 4 + 1] / a;
      out.pixels[o + 2] = f[i * 4 + 2] / a;
    }
    out.pixels[o + 3] = 255;
    out.mask[at + i] = Math.round(Math.min(1, Math.max(0, a)) * 255);
  }
}

/** Triangle-filter weights from `sn` source samples to `dn` (area-like when shrinking). */
function weights(sn: number, dn: number): { idx: Int32Array[]; wt: Float32Array[] } {
  const scale = sn / dn, support = Math.max(1, scale);
  const idx: Int32Array[] = [], wt: Float32Array[] = [];
  for (let o = 0; o < dn; o++) {
    const c = (o + 0.5) * scale - 0.5;
    const lo = Math.max(0, Math.floor(c - support)), hi = Math.min(sn - 1, Math.ceil(c + support));
    const is: number[] = [], ws: number[] = [];
    let sum = 0;
    for (let s = lo; s <= hi; s++) {
      const k = Math.max(0, 1 - Math.abs(s - c) / support);
      if (k > 0) { is.push(s); ws.push(k); sum += k; }
    }
    if (!is.length) { is.push(Math.min(sn - 1, Math.max(0, Math.round(c)))); ws.push(1); sum = 1; }
    idx.push(Int32Array.from(is));
    wt.push(Float32Array.from(ws, (v) => v / sum));
  }
  return { idx, wt };
}

/** Resize to w×h (smooth). */
export function resize(doc: Doc, w: number, h: number): Doc {
  w = Math.max(1, Math.round(w));
  h = Math.max(1, Math.round(h));
  const p = doc.pixels, m = doc.mask;             // premultiplied on the fly: no float copy of the whole source
  const hx = weights(doc.w, w), hy = weights(doc.h, h);
  const mid = new Float32Array(w * doc.h * 4);
  for (let y = 0; y < doc.h; y++) {
    for (let x = 0; x < w; x++) {
      const is = hx.idx[x], ws = hx.wt[x], o = (y * w + x) * 4;
      for (let k = 0; k < is.length; k++) {
        const i = y * doc.w + is[k], a = m[i] / 255, q = ws[k];
        if (!a) continue;
        mid[o] += f32(p[i * 4] * a) * q; mid[o + 1] += f32(p[i * 4 + 1] * a) * q; mid[o + 2] += f32(p[i * 4 + 2] * a) * q; mid[o + 3] += f32(a) * q;
      }
    }
  }
  const out = blank(w, h), row = new Float32Array(w * 4);
  for (let y = 0; y < h; y++) {
    const is = hy.idx[y], ws = hy.wt[y];
    row.fill(0);
    for (let k = 0; k < is.length; k++) {
      const q = ws[k];
      for (let o = 0, s = is[k] * w * 4; o < w * 4; o++, s++) row[o] += mid[s] * q;
    }
    putPremul(row, out, y * w);
  }
  return out;
}

/** Rotate by any angle (degrees, clockwise); the canvas grows to fit, the new corners are transparent. */
export function rotateBy(doc: Doc, deg: number): Doc {
  const t = (deg * Math.PI) / 180, c = Math.cos(t), s = Math.sin(t);
  const w = Math.max(1, Math.round(Math.abs(doc.w * c) + Math.abs(doc.h * s)));
  const h = Math.max(1, Math.round(Math.abs(doc.w * s) + Math.abs(doc.h * c)));
  const src = doc.pixels, m = doc.mask, out = blank(w, h), row = new Float32Array(w * 4);
  const cx = doc.w / 2, cy = doc.h / 2, ox = w / 2, oy = h / 2;
  for (let y = 0; y < h; y++) {
    row.fill(0);
    for (let x = 0; x < w; x++) {
      const dx = x + 0.5 - ox, dy = y + 0.5 - oy;
      const sx = c * dx + s * dy + cx - 0.5, sy = -s * dx + c * dy + cy - 0.5;   // inverse rotation
      const x0 = Math.floor(sx), y0 = Math.floor(sy), fx = sx - x0, fy = sy - y0, o = x * 4;
      for (let j = 0; j < 2; j++) {
        for (let i = 0; i < 2; i++) {
          const px = x0 + i, py = y0 + j;
          if (px < 0 || py < 0 || px >= doc.w || py >= doc.h) continue;
          const n = py * doc.w + px, a = m[n] / 255, q = (i ? fx : 1 - fx) * (j ? fy : 1 - fy), p = n * 4;
          row[o] += f32(src[p] * a) * q; row[o + 1] += f32(src[p + 1] * a) * q; row[o + 2] += f32(src[p + 2] * a) * q; row[o + 3] += f32(a) * q;
        }
      }
    }
    putPremul(row, out, y * w);
  }
  return out;
}

/** Draw `top` over `base` at (ox, oy) (both may be partly transparent). Changes `base`. */
export function over(base: Doc, top: Doc, ox: number, oy: number): Doc {
  for (let y = 0; y < top.h; y++) {
    const by = y + oy;
    if (by < 0 || by >= base.h) continue;
    for (let x = 0; x < top.w; x++) {
      const bx = x + ox;
      if (bx < 0 || bx >= base.w) continue;
      const ti = y * top.w + x, bi = by * base.w + bx;
      const ta = top.mask[ti] / 255;
      if (!ta) continue;
      const ba = base.mask[bi] / 255, oa = ta + ba * (1 - ta);
      for (let k = 0; k < 3; k++) {
        base.pixels[bi * 4 + k] = (top.pixels[ti * 4 + k] * ta + base.pixels[bi * 4 + k] * ba * (1 - ta)) / oa;
      }
      base.mask[bi] = Math.round(oa * 255);
    }
  }
  return base;
}

/** A canvas of w×h filled with `bg` (or transparent). */
export function canvasOf(w: number, h: number, bg: RGB | null): Doc {
  const d = blank(w, h);
  for (let i = 0; i < w * h; i++) {
    if (bg) { d.pixels[i * 4] = bg[0]; d.pixels[i * 4 + 1] = bg[1]; d.pixels[i * 4 + 2] = bg[2]; d.mask[i] = 255; }
    d.pixels[i * 4 + 3] = 255;
  }
  return d;
}

/** Place the picture centred on a w×h canvas, scaled to fit inside `marginPct` % padding on each side. */
export function frame(doc: Doc, w: number, h: number, marginPct: number, bg: RGB | null): Doc {
  const m = Math.min(45, Math.max(0, marginPct)) / 100;
  const s = Math.min((w * (1 - 2 * m)) / doc.w, (h * (1 - 2 * m)) / doc.h);
  const pw = Math.max(1, Math.round(doc.w * s)), ph = Math.max(1, Math.round(doc.h * s));
  const pic = pw === doc.w && ph === doc.h ? doc : resize(doc, pw, ph);
  return over(canvasOf(w, h, bg), pic, Math.round((w - pw) / 2), Math.round((h - ph) / 2));
}

/** The picture on a bigger transparent canvas with `p` px all round. */
export function pad(doc: Doc, p: number): Doc {
  return over(canvasOf(doc.w + 2 * p, doc.h + 2 * p, null), doc, p, p);
}

// --- effects ------------------------------------------------------------------------------------------------

/** Exact Euclidean distance (in px) from each pixel to the nearest pixel where `src` is true. */
function distance(w: number, h: number, src: (i: number) => boolean): Float32Array {
  // Felzenszwalb & Huttenlocher, two 1-D passes (same as imageOps.distanceTo, kept local to stay standalone)
  const INF = 1e20, n = Math.max(w, h), grid = new Float64Array(w * h);
  for (let i = 0; i < w * h; i++) grid[i] = src(i) ? 0 : INF;
  const f = new Float64Array(n), d = new Float64Array(n), v = new Int32Array(n), z = new Float64Array(n + 1);
  const pass = (len: number) => {
    let k = 0;
    v[0] = 0; z[0] = -INF; z[1] = INF;
    for (let q = 1; q < len; q++) {
      let s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k]);
      while (s <= z[k]) { k--; s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k]); }
      k++; v[k] = q; z[k] = s; z[k + 1] = INF;
    }
    k = 0;
    for (let q = 0; q < len; q++) { while (z[k + 1] < q) k++; d[q] = (q - v[k]) * (q - v[k]) + f[v[k]]; }
  };
  for (let x = 0; x < w; x++) {
    for (let y = 0; y < h; y++) f[y] = grid[y * w + x];
    pass(h);
    for (let y = 0; y < h; y++) grid[y * w + x] = d[y];
  }
  const out = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) f[x] = grid[y * w + x];
    pass(w);
    for (let x = 0; x < w; x++) out[y * w + x] = Math.sqrt(d[x]);
  }
  return out;
}

/** An outline of `width` px in `color` around the visible picture (outside it). The canvas grows. */
export function outline(doc: Doc, width: number, color: RGB): Doc {
  const p = Math.ceil(width) + 2, base = pad(doc, p);
  const dist = distance(base.w, base.h, (i) => base.mask[i] >= 128);
  const ring = canvasOf(base.w, base.h, color);
  for (let i = 0; i < base.w * base.h; i++) {
    ring.mask[i] = Math.round(Math.max(0, Math.min(1, width + 0.5 - dist[i])) * 255);
  }
  return over(ring, base, 0, 0);
}

function boxBlur3(a: Float32Array, w: number, h: number, r: number): void {
  const box = Math.max(1, Math.round(r / 2)), b = new Float32Array(w * h), n = 2 * box + 1;
  for (let pass = 0; pass < 3; pass++) {
    for (let y = 0; y < h; y++) {
      let s = 0;
      for (let x = -box; x <= box; x++) s += a[y * w + Math.min(w - 1, Math.max(0, x))];
      for (let x = 0; x < w; x++) {
        b[y * w + x] = s / n;
        s += a[y * w + Math.min(w - 1, x + box + 1)] - a[y * w + Math.max(0, x - box)];
      }
    }
    for (let x = 0; x < w; x++) {
      let s = 0;
      for (let y = -box; y <= box; y++) s += b[Math.min(h - 1, Math.max(0, y)) * w + x];
      for (let y = 0; y < h; y++) {
        a[y * w + x] = s / n;
        s += b[Math.min(h - 1, y + box + 1) * w + x] - b[Math.max(0, y - box) * w + x];
      }
    }
  }
}

/** A soft drop shadow offset by (dx, dy), blurred by `blur` px, `opacity` 0..100. The canvas grows. */
export function dropShadow(doc: Doc, dx: number, dy: number, blur: number, opacity: number, color: RGB): Doc {
  const p = Math.ceil(blur * 1.5) + Math.max(Math.abs(dx), Math.abs(dy)) + 1, base = pad(doc, p);
  const a = new Float32Array(base.w * base.h);
  for (let y = 0; y < base.h; y++) {
    for (let x = 0; x < base.w; x++) {
      const sx = x - dx, sy = y - dy;
      if (sx >= 0 && sy >= 0 && sx < base.w && sy < base.h) a[y * base.w + x] = base.mask[sy * base.w + sx];
    }
  }
  if (blur >= 1) boxBlur3(a, base.w, base.h, blur);
  const shadow = canvasOf(base.w, base.h, color), k = Math.min(100, Math.max(0, opacity)) / 100;
  for (let i = 0; i < a.length; i++) shadow.mask[i] = Math.round(a[i] * k);
  return over(shadow, base, 0, 0);
}

// --- crop with a ratio ----------------------------------------------------------------------------------------

export const CROP_RATIOS: Record<string, number | null> = {
  Free: null, "1:1": 1, "4:3": 4 / 3, "3:2": 3 / 2, "16:9": 16 / 9, "9:16": 9 / 16, "4:5": 4 / 5,
};

/** The crop box dragged from `a` to `b` (image px), kept to `ratio` (w/h) and inside the picture. */
export function cropBox(a: Pt, b: Pt, ratio: number | null, w: number, h: number): [number, number, number, number] {
  const sx = b.x >= a.x ? 1 : -1, sy = b.y >= a.y ? 1 : -1;
  const ax = Math.min(w, Math.max(0, a.x)), ay = Math.min(h, Math.max(0, a.y));
  let bw = Math.min(Math.abs(b.x - ax), sx > 0 ? w - ax : ax);
  let bh = Math.min(Math.abs(b.y - ay), sy > 0 ? h - ay : ay);
  if (ratio) {
    const maxW = bw, maxH = bh;
    if (bw / Math.max(bh, 1e-9) > ratio) bw = bh * ratio; else bh = bw / ratio;
    bw = Math.min(bw, maxW); bh = Math.min(bh, maxH);
  }
  bw = Math.round(bw); bh = Math.round(bh);
  const x = Math.round(sx > 0 ? ax : ax - bw), y = Math.round(sy > 0 ? ay : ay - bh);
  return [Math.max(0, x), Math.max(0, y), Math.max(0, Math.min(bw, w - Math.max(0, x))), Math.max(0, Math.min(bh, h - Math.max(0, y)))];
}

// --- magnetic lasso: livewire ------------------------------------------------------------------------------------

/**
 * The cheapest path from `a` to `b` where crossing strong edges is cheap (Dijkstra on 8-connected
 * pixels inside a window around both points). The path hugs the outline between the two clicks.
 */
export function livewire(doc: Doc, a: Pt, b: Pt, margin = 40, snap = 0): Pt[] {
  const { w, h, pixels, mask } = doc;
  const ax = Math.round(Math.min(w - 1, Math.max(0, a.x))), ay = Math.round(Math.min(h - 1, Math.max(0, a.y)));
  const bx = Math.round(Math.min(w - 1, Math.max(0, b.x))), by = Math.round(Math.min(h - 1, Math.max(0, b.y)));
  const x0 = Math.max(0, Math.min(ax, bx) - margin), y0 = Math.max(0, Math.min(ay, by) - margin);
  const x1 = Math.min(w - 1, Math.max(ax, bx) + margin), y1 = Math.min(h - 1, Math.max(ay, by) + margin);
  const W = x1 - x0 + 1, H = y1 - y0 + 1, N = W * H;
  // luminance (transparent pixels count as mid grey, so a cut-out edge is an edge too)
  const lum = new Float32Array(N);
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = (y + y0) * w + (x + x0), al = mask[i] / 255;
      lum[y * W + x] = (0.299 * pixels[i * 4] + 0.587 * pixels[i * 4 + 1] + 0.114 * pixels[i * 4 + 2]) * al + 128 * (1 - al);
    }
  }
  const grad = new Float32Array(N);
  let gmax = 1e-6;
  const L = (x: number, y: number) => lum[Math.min(H - 1, Math.max(0, y)) * W + Math.min(W - 1, Math.max(0, x))];
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const gx = L(x + 1, y - 1) + 2 * L(x + 1, y) + L(x + 1, y + 1) - L(x - 1, y - 1) - 2 * L(x - 1, y) - L(x - 1, y + 1);
      const gy = L(x - 1, y + 1) + 2 * L(x, y + 1) + L(x + 1, y + 1) - L(x - 1, y - 1) - 2 * L(x, y - 1) - L(x + 1, y - 1);
      const g = Math.hypot(gx, gy);
      grad[y * W + x] = g;
      if (g > gmax) gmax = g;
    }
  }
  const cost = new Float32Array(N);
  for (let i = 0; i < N; i++) cost[i] = 1 - grad[i] / gmax + 0.02;
  // Dijkstra with a binary heap
  const dist = new Float64Array(N).fill(Infinity), prev = new Int32Array(N).fill(-1), done = new Uint8Array(N);
  const heap: number[] = [], key: number[] = [];
  const push = (n: number, k: number) => {
    heap.push(n); key.push(k);
    let i = heap.length - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (key[p] <= key[i]) break;
      [heap[p], heap[i]] = [heap[i], heap[p]]; [key[p], key[i]] = [key[i], key[p]]; i = p;
    }
  };
  const pop = (): number => {
    const top = heap[0], ln = heap.pop()!, lk = key.pop()!;
    if (heap.length) {
      heap[0] = ln; key[0] = lk;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < heap.length && key[l] < key[m]) m = l;
        if (r < heap.length && key[r] < key[m]) m = r;
        if (m === i) break;
        [heap[m], heap[i]] = [heap[i], heap[m]]; [key[m], key[i]] = [key[i], key[m]]; i = m;
      }
    }
    return top;
  };
  // `snap` px: both ends move onto the strongest edge nearby (a click just beside an edge lands on it)
  const snapTo = (px: number, py: number): number => {
    let best = py * W + px, bg = grad[best] * 1.0001;
    for (let y = Math.max(0, py - snap); y <= Math.min(H - 1, py + snap); y++) {
      for (let x = Math.max(0, px - snap); x <= Math.min(W - 1, px + snap); x++) {
        const dd = (x - px) * (x - px) + (y - py) * (y - py);
        if (dd > snap * snap) continue;
        const g = grad[y * W + x] - dd * gmax * 1e-4;      // nearest wins between equal edges
        if (g > bg) { bg = g; best = y * W + x; }
      }
    }
    return best;
  };
  const start = snap > 0 ? snapTo(ax - x0, ay - y0) : (ay - y0) * W + (ax - x0);
  const goal = snap > 0 ? snapTo(bx - x0, by - y0) : (by - y0) * W + (bx - x0);
  dist[start] = 0;
  push(start, 0);
  while (heap.length) {
    const u = pop();
    if (done[u]) continue;
    done[u] = 1;
    if (u === goal) break;
    const ux = u % W, uy = (u - ux) / W;
    for (let dy = -1; dy <= 1; dy++) {
      for (let dx = -1; dx <= 1; dx++) {
        if (!dx && !dy) continue;
        const nx = ux + dx, ny = uy + dy;
        if (nx < 0 || ny < 0 || nx >= W || ny >= H) continue;
        const v = ny * W + nx;
        if (done[v]) continue;
        const nd = dist[u] + cost[v] * (dx && dy ? Math.SQRT2 : 1);
        if (nd < dist[v]) { dist[v] = nd; prev[v] = u; push(v, nd); }
      }
    }
  }
  const pts: Pt[] = [];
  for (let n = goal; n !== -1; n = prev[n]) pts.push({ x: (n % W) + x0 + 0.5, y: Math.floor(n / W) + y0 + 0.5 });
  pts.reverse();
  // keep every other point on long runs (the outline stays within a pixel)
  return pts.filter((_, i) => i % 2 === 0 || i === pts.length - 1);
}
