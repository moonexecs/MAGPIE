// Touch Up: the pixel maths, DOM-free so `node --test` covers it and imageWorker.ts
// can run it off the main thread.
//
// The document is three things:
//   pixels   the picture's colours, RGBA bytes (alpha ignored; un-mixed edge colours are written here)
//   mask     one byte per pixel: 255 = kept, 0 = removed (the picture's transparency)
//   adjustments  an ordered list of colour operations applied when the view is drawn (fill, replace,
//            hue/saturation/brightness/contrast, invert, greyscale), so a colour change after a
//            cut-out still works and undo stays cheap.
// Rotate / flip / trim change pixels + mask together.

export type Pixels = Uint8ClampedArray;   // RGBA, w*h*4
export type Mask = Uint8Array;            // w*h

export interface Doc {
  w: number;
  h: number;
  pixels: Pixels;
  mask: Mask;
}

export type RGB = [number, number, number];

// --- colour -----------------------------------------------------------------------------------------

function srgbToLinear(c: number): number {
  c /= 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

function linearToSrgb(c: number): number {
  const v = c <= 0.0031308 ? c * 12.92 : 1.055 * c ** (1 / 2.4) - 0.055;
  return Math.max(0, Math.min(255, Math.round(v * 255)));
}

const LIN = new Float64Array(256).map((_, i) => srgbToLinear(i));

function fLab(t: number): number {
  return t > 216 / 24389 ? Math.cbrt(t) : (24389 / 27 * t + 16) / 116;
}

/** sRGB (0..255) -> CIELAB (D65). */
export function rgbToLab(r: number, g: number, b: number): RGB {
  const R = LIN[r | 0], G = LIN[g | 0], B = LIN[b | 0];
  const x = (0.4124564 * R + 0.3575761 * G + 0.1804375 * B) / 0.95047;
  const y = 0.2126729 * R + 0.7151522 * G + 0.072175 * B;
  const z = (0.0193339 * R + 0.119192 * G + 0.9503041 * B) / 1.08883;
  const fx = fLab(x), fy = fLab(y), fz = fLab(z);
  return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
}

export function labToRgb(L: number, a: number, b: number): RGB {
  const fy = (L + 16) / 116, fx = fy + a / 500, fz = fy - b / 200;
  const inv = (f: number) => (f ** 3 > 216 / 24389 ? f ** 3 : (116 * f - 16) / (24389 / 27));
  const x = inv(fx) * 0.95047, y = inv(fy), z = inv(fz) * 1.08883;
  const R = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z;
  const G = -0.969266 * x + 1.8760108 * y + 0.041556 * z;
  const B = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z;
  return [linearToSrgb(R), linearToSrgb(G), linearToSrgb(B)];
}

/** Colour difference (CIE76 in Lab: quick enough per pixel; 2.3 is "just noticeable"). */
export function deltaE(a: RGB, b: RGB): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
}

/** A tolerance slider (0..100) as a Lab distance. 0 = exact, 100 = very loose. */
export function toleranceToDE(t: number): number {
  return Math.max(0, Math.min(100, t)) * 0.9;
}

export function hexToRgb(hex: string): RGB | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

export function rgbToHex([r, g, b]: RGB): string {
  return "#" + [r, g, b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
}

/** Lab of every pixel, computed once per operation (flood fills look at each pixel several times). */
function labOf(doc: Doc): Float32Array {
  const n = doc.w * doc.h, out = new Float32Array(n * 3), p = doc.pixels;
  const cache = new Map<number, RGB>();
  for (let i = 0; i < n; i++) {
    const key = (p[i * 4] << 16) | (p[i * 4 + 1] << 8) | p[i * 4 + 2];
    let lab = cache.get(key);
    if (!lab) {
      lab = rgbToLab(p[i * 4], p[i * 4 + 1], p[i * 4 + 2]);
      if (cache.size < 200000) cache.set(key, lab);
    }
    out[i * 3] = lab[0];
    out[i * 3 + 1] = lab[1];
    out[i * 3 + 2] = lab[2];
  }
  return out;
}

// --- background colours ---------------------------------------------------------------------------

export interface BgColor {
  rgb: RGB;
  share: number;     // of the border pixels (0..1)
}

/**
 * The background colour(s): the image border's pixels, merged in Lab (like the Design Ripper's palette),
 * biggest first. Fully removed pixels don't count. Up to `max` colours with at least 10 % of the border.
 */
export function borderColors(doc: Doc, max = 3): BgColor[] {
  const { w, h, pixels: p, mask } = doc;
  const groups: { lab: RGB; sum: [number, number, number]; n: number }[] = [];
  let total = 0;
  const visit = (x: number, y: number) => {
    const i = y * w + x;
    if (mask[i] < 128) return;
    const rgb: RGB = [p[i * 4], p[i * 4 + 1], p[i * 4 + 2]];
    const lab = rgbToLab(...rgb);
    total++;
    for (const g of groups) {
      if (deltaE(g.lab, lab) < 12) {
        g.sum[0] += rgb[0]; g.sum[1] += rgb[1]; g.sum[2] += rgb[2]; g.n++;
        return;
      }
    }
    if (groups.length < 64) groups.push({ lab, sum: [...rgb], n: 1 });
  };
  const step = Math.max(1, Math.floor((w + h) / 2000));
  for (let x = 0; x < w; x += step) { visit(x, 0); visit(x, h - 1); }
  for (let y = 0; y < h; y += step) { visit(0, y); visit(w - 1, y); }
  if (!total) return [];
  return groups
    .sort((a, b) => b.n - a.n)
    .filter((g, i) => i === 0 || g.n / total >= 0.1)
    .slice(0, max)
    .map((g) => ({ rgb: g.sum.map((s) => Math.round(s / g.n)) as RGB, share: g.n / total }));
}

// --- selections (Uint8Array 0/1 of w*h) -------------------------------------------------------------

/** Pixels within `dE` of any of `colors`: contiguous from the seeds (4-connected), or anywhere. */
function similar(doc: Doc, lab: Float32Array, colors: RGB[], dE: number, seeds: number[] | null): Uint8Array {
  const { w, h, mask } = doc, n = w * h;
  const labs = colors.map((c) => rgbToLab(...c));
  const near = (i: number) => {
    const L = lab[i * 3], A = lab[i * 3 + 1], B = lab[i * 3 + 2];
    for (const c of labs) if (Math.hypot(L - c[0], A - c[1], B - c[2]) <= dE) return true;
    return false;
  };
  const sel = new Uint8Array(n);
  if (!seeds) {
    for (let i = 0; i < n; i++) if (mask[i] && near(i)) sel[i] = 1;
    return sel;
  }
  const stack = new Int32Array(n);
  let top = 0;
  for (const s of seeds) if (!sel[s] && mask[s] && near(s)) { sel[s] = 1; stack[top++] = s; }
  while (top) {
    const i = stack[--top], x = i % w;
    const nb = [x > 0 ? i - 1 : -1, x < w - 1 ? i + 1 : -1, i >= w ? i - w : -1, i < n - w ? i + w : -1];
    for (const j of nb) {
      if (j >= 0 && !sel[j] && mask[j] && near(j)) { sel[j] = 1; stack[top++] = j; }
    }
  }
  return sel;
}

function edgeSeeds(w: number, h: number): number[] {
  const s: number[] = [];
  for (let x = 0; x < w; x++) s.push(x, (h - 1) * w + x);
  for (let y = 1; y < h - 1; y++) s.push(y * w, y * w + w - 1);
  return s;
}

// --- distance transform (exact Euclidean, Felzenszwalb & Huttenlocher) ---------------------------------

function dt1d(f: Float64Array, n: number, d: Float64Array, v: Int32Array, z: Float64Array): void {
  let k = 0;
  v[0] = 0;
  z[0] = -Infinity;
  z[1] = Infinity;
  for (let q = 1; q < n; q++) {
    let s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k]);
    while (s <= z[k]) {
      k--;
      s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k]);
    }
    k++;
    v[k] = q;
    z[k] = s;
    z[k + 1] = Infinity;
  }
  k = 0;
  for (let q = 0; q < n; q++) {
    while (z[k + 1] < q) k++;
    d[q] = (q - v[k]) ** 2 + f[v[k]];
  }
}

/** Distance (px) from every pixel to the nearest pixel where `isSource` is true. */
export function distanceTo(w: number, h: number, isSource: (i: number) => boolean): Float32Array {
  const INF = 1e20, n = Math.max(w, h);
  const grid = new Float64Array(w * h);
  for (let i = 0; i < w * h; i++) grid[i] = isSource(i) ? 0 : INF;
  const f = new Float64Array(n), d = new Float64Array(n), v = new Int32Array(n), z = new Float64Array(n + 1);
  for (let x = 0; x < w; x++) {
    for (let y = 0; y < h; y++) f[y] = grid[y * w + x];
    dt1d(f, h, d, v, z);
    for (let y = 0; y < h; y++) grid[y * w + x] = d[y];
  }
  const out = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) f[x] = grid[y * w + x];
    dt1d(f, w, d, v, z);
    for (let x = 0; x < w; x++) out[y * w + x] = Math.sqrt(d[x]);
  }
  return out;
}

// --- colour to alpha ------------------------------------------------------------------------------------

/**
 * Un-mix the background out of one anti-aliased pixel `p` that is a blend of foreground `f` and
 * background `b`: p = a*f + (1-a)*b. Returns [alpha 0..1, recovered colour]. With no foreground
 * estimate, GIMP's Color to Alpha (the smallest alpha that explains p).
 */
export function unmix(p: RGB, b: RGB, f: RGB | null): [number, RGB] {
  let a: number;
  if (f) {
    const d = [f[0] - b[0], f[1] - b[1], f[2] - b[2]];
    const len2 = d[0] * d[0] + d[1] * d[1] + d[2] * d[2];
    a = len2 < 1 ? 1 : ((p[0] - b[0]) * d[0] + (p[1] - b[1]) * d[1] + (p[2] - b[2]) * d[2]) / len2;
  } else {
    a = 0;
    for (let c = 0; c < 3; c++) {
      const ac = p[c] > b[c] ? (p[c] - b[c]) / (255 - b[c] || 1) : p[c] < b[c] ? (b[c] - p[c]) / (b[c] || 1) : 0;
      a = Math.max(a, ac);
    }
  }
  a = Math.max(0, Math.min(1, a));
  if (a < 1e-3) return [0, f ?? p];
  const col = [0, 1, 2].map((c) => Math.max(0, Math.min(255, Math.round(b[c] + (p[c] - b[c]) / a)))) as RGB;
  return [a, col];
}

// --- remove background ----------------------------------------------------------------------------------

export interface RemoveOptions {
  colors: RGB[];          // the background colour(s) (borderColors)
  tolerance: number;      // 0..100 (toleranceToDE)
  inside: boolean;        // also remove it inside shapes (not only what touches the edges)
  edgeBand?: number;      // px of edge to un-mix (colour to alpha); default 2
}

/**
 * One-click background removal: flood fill from the image edges over the background colour(s)
 * within the tolerance (or everywhere with `inside`), then colour to alpha on the edge band, so a
 * red logo cut from black keeps soft edges with no dark fringe. Changes doc.mask and, in the band,
 * doc.pixels. Returns how many pixels were removed.
 */
export function removeBackground(doc: Doc, o: RemoveOptions): number {
  const { w, h, mask } = doc, n = w * h;
  if (!o.colors.length) return 0;
  const lab = labOf(doc);
  const sel = similar(doc, lab, o.colors, toleranceToDE(o.tolerance), o.inside ? null : edgeSeeds(w, h));
  let removed = 0;
  for (let i = 0; i < n; i++) if (sel[i]) { mask[i] = 0; removed++; }
  if (!removed) return 0;
  colorToAlphaBand(doc, (i) => sel[i] === 1, o.colors, o.edgeBand ?? 2);
  return removed;
}

/**
 * Colour to alpha on the kept pixels within `band` px of a removed one. Each band pixel is un-mixed
 * against its nearest background colour, using the strongest foreground colour nearby (just inside
 * the band) as the foreground estimate, so solid parts of the shape stay fully opaque.
 */
export function colorToAlphaBand(doc: Doc, removed: (i: number) => boolean, colors: RGB[], band: number): void {
  const { w, h, mask, pixels: p } = doc;
  const dist = distanceTo(w, h, removed);
  const labs = colors.map((c) => rgbToLab(...c));
  const reach = band + 2;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      if (!mask[i] || dist[i] === 0 || dist[i] > band) continue;
      const px: RGB = [p[i * 4], p[i * 4 + 1], p[i * 4 + 2]];
      // the background colour this pixel is closest to
      const lab = rgbToLab(...px);
      let bi = 0;
      for (let k = 1; k < labs.length; k++) if (deltaE(lab, labs[k]) < deltaE(lab, labs[bi])) bi = k;
      const b = colors[bi];
      // foreground estimate: the pixel just inside the band, furthest from the background colour
      let f: RGB | null = null, best = -1;
      for (let dy = -reach; dy <= reach; dy++) {
        const yy = y + dy;
        if (yy < 0 || yy >= h) continue;
        for (let dx = -reach; dx <= reach; dx++) {
          const xx = x + dx;
          if (xx < 0 || xx >= w) continue;
          const j = yy * w + xx;
          if (!mask[j] || dist[j] <= band) continue;
          const d = (p[j * 4] - b[0]) ** 2 + (p[j * 4 + 1] - b[1]) ** 2 + (p[j * 4 + 2] - b[2]) ** 2;
          if (d > best) { best = d; f = [p[j * 4], p[j * 4 + 1], p[j * 4 + 2]]; }
        }
      }
      const [a, col] = unmix(px, b, f);
      mask[i] = Math.min(mask[i], Math.round(a * 255));
      p[i * 4] = col[0]; p[i * 4 + 1] = col[1]; p[i * 4 + 2] = col[2];
    }
  }
}

// --- magic wand -----------------------------------------------------------------------------------------

/** The region like the clicked pixel (contiguous or everywhere). Only visible pixels count. */
export function wandSelect(doc: Doc, x: number, y: number, tolerance: number, contiguous: boolean): Uint8Array {
  const { w, h, pixels: p } = doc;
  x = Math.round(x); y = Math.round(y);
  if (x < 0 || y < 0 || x >= w || y >= h) return new Uint8Array(w * h);
  const i = y * w + x;
  const lab = labOf(doc);
  const color: RGB = [p[i * 4], p[i * 4 + 1], p[i * 4 + 2]];
  return similar(doc, lab, [color], toleranceToDE(tolerance), contiguous ? [i] : null);
}

/** Wand click: remove the region (mode "remove") or bring it back (mode "keep"; looks at hidden pixels too). */
export function applyWand(doc: Doc, x: number, y: number, tolerance: number, contiguous: boolean,
                         mode: "remove" | "keep"): number {
  const { mask } = doc;
  let sel: Uint8Array;
  if (mode === "keep") {
    const saved = mask.slice();
    mask.fill(255);
    sel = wandSelect(doc, x, y, tolerance, contiguous);
    mask.set(saved);
  } else sel = wandSelect(doc, x, y, tolerance, contiguous);
  let n = 0;
  for (let i = 0; i < sel.length; i++) if (sel[i]) { mask[i] = mode === "keep" ? 255 : 0; n++; }
  if (mode === "remove" && n) {
    // like Remove background: un-mix the clicked colour out of the edge, so no dark/light rim is left
    const i = Math.round(y) * doc.w + Math.round(x), p = doc.pixels;
    colorToAlphaBand(doc, (j) => sel[j] === 1, [[p[i * 4], p[i * 4 + 1], p[i * 4 + 2]]], 2);
  }
  return n;
}

// --- edge controls --------------------------------------------------------------------------------------

/** Grow (n > 0) or shrink (n < 0) the kept area by |n| px. */
export function growShrink(doc: Doc, n: number): void {
  const { w, h, mask } = doc;
  if (!n) return;
  if (n > 0) {
    const d = distanceTo(w, h, (i) => mask[i] >= 128);
    for (let i = 0; i < w * h; i++) if (d[i] <= n) mask[i] = Math.max(mask[i], d[i] <= n - 1 ? 255 : Math.round((n - d[i] + 1) * 255));
  } else {
    const d = distanceTo(w, h, (i) => mask[i] < 128);
    for (let i = 0; i < w * h; i++) if (d[i] <= -n) mask[i] = 0;
  }
}

/** Soften the mask's edge by `r` px (three box blurs ≈ a Gaussian). */
export function feather(doc: Doc, r: number): void {
  const { w, h, mask } = doc;
  r = Math.round(r);
  if (r < 1) return;
  const box = Math.max(1, Math.round(r / 2));
  let a = Float32Array.from(mask), b = new Float32Array(w * h);
  for (let pass = 0; pass < 3; pass++) {
    for (let y = 0; y < h; y++) {          // horizontal
      let s = 0;
      for (let x = -box; x <= box; x++) s += a[y * w + Math.min(w - 1, Math.max(0, x))];
      for (let x = 0; x < w; x++) {
        b[y * w + x] = s / (2 * box + 1);
        s += a[y * w + Math.min(w - 1, x + box + 1)] - a[y * w + Math.max(0, x - box)];
      }
    }
    for (let x = 0; x < w; x++) {          // vertical
      let s = 0;
      for (let y = -box; y <= box; y++) s += b[Math.min(h - 1, Math.max(0, y)) * w + x];
      for (let y = 0; y < h; y++) {
        a[y * w + x] = s / (2 * box + 1);
        s += b[Math.min(h - 1, y + box + 1) * w + x] - b[Math.max(0, y - box) * w + x];
      }
    }
  }
  for (let i = 0; i < w * h; i++) mask[i] = Math.round(a[i]);
}

/**
 * Defringe (JPEG halos): the colour of every pixel within `r` px of a removed area is replaced by the
 * nearest solid pixel's colour further inside, so a dark or light halo around the cut-out disappears.
 * The transparency is kept.
 */
export function defringe(doc: Doc, r: number): void {
  const { w, h, mask, pixels: p } = doc, n = w * h;
  r = Math.max(1, Math.round(r));
  const dOut = distanceTo(w, h, (i) => mask[i] < 128);
  const solid = (i: number) => mask[i] >= 250 && dOut[i] > r;
  // multi-source BFS from the solid pixels outward, carrying their colour
  const src = new Int32Array(n).fill(-1), queue = new Int32Array(n);
  let head = 0, tail = 0;
  for (let i = 0; i < n; i++) if (solid(i)) { src[i] = i; queue[tail++] = i; }
  while (head < tail) {
    const i = queue[head++], x = i % w;
    for (const j of [x > 0 ? i - 1 : -1, x < w - 1 ? i + 1 : -1, i >= w ? i - w : -1, i < n - w ? i + w : -1]) {
      if (j < 0 || src[j] >= 0 || !mask[j] || dOut[j] > r + 1) continue;
      src[j] = src[i];
      queue[tail++] = j;
    }
  }
  for (let i = 0; i < n; i++) {
    if (!mask[i] || solid(i) || src[i] < 0 || dOut[i] > r) continue;
    const s = src[i];
    p[i * 4] = p[s * 4]; p[i * 4 + 1] = p[s * 4 + 1]; p[i * 4 + 2] = p[s * 4 + 2];
  }
}

// --- colour adjustments (applied when drawing) ------------------------------------------------------------

export type Adjustment = (
  | { kind: "fill"; color: string }
  | { kind: "replace"; from: string; to: string; tolerance: number }
  | { kind: "hsb"; hue: number; saturation: number; brightness: number }   // hue ±180°, sat/bright ±100
  | { kind: "contrast"; amount: number }                                    // ±100
  | { kind: "invert" }
  | { kind: "greyscale" }
) & { weights?: Uint8Array };   // Only inside a selection (0..255 per pixel)

export function adjustmentLabel(a: Adjustment): string {
  return baseLabel(a) + (a.weights ? " (in the selection)" : "");
}

function baseLabel(a: Adjustment): string {
  switch (a.kind) {
    case "fill": return `Fill ${a.color}`;
    case "replace": return `Replace ${a.from} → ${a.to}`;
    case "hsb": return `Hue ${a.hue}°, saturation ${a.saturation}, brightness ${a.brightness}`;
    case "contrast": return `Contrast ${a.amount}`;
    case "invert": return "Invert";
    case "greyscale": return "Greyscale";
  }
}

function rgbToHsl(r: number, g: number, b: number): RGB {
  r /= 255; g /= 255; b /= 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
  if (mx === mn) return [0, 0, l];
  const d = mx - mn, s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
  const hh = mx === r ? (g - b) / d + (g < b ? 6 : 0) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [hh * 60, s, l];
}

function hslToRgb(hh: number, s: number, l: number): RGB {
  const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs(((hh / 60) % 2) - 1)), m = l - c / 2;
  const [r, g, b] = hh < 60 ? [c, x, 0] : hh < 120 ? [x, c, 0] : hh < 180 ? [0, c, x] : hh < 240 ? [0, x, c]
    : hh < 300 ? [x, 0, c] : [c, 0, x];
  return [Math.round((r + m) * 255), Math.round((g + m) * 255), Math.round((b + m) * 255)];
}

/**
 * The drawn picture: pixels with the mask as alpha and the adjustments applied in order. `out` is
 * RGBA (an ImageData's data); returns it. `region` limits the work to a box (brush strokes).
 */
export function compose(doc: Doc, adjustments: Adjustment[], out: Uint8ClampedArray,
                        region?: [number, number, number, number]): Uint8ClampedArray {
  return composeTo(doc, adjustments, region ?? [0, 0, doc.w - 1, doc.h - 1], out, 0, 0, doc.w);
}

/** compose() of a box (x0, y0, x1, y1, inclusive) into a picture of just that size. */
export function composeBox(doc: Doc, adjustments: Adjustment[], box: [number, number, number, number],
                           out = new Uint8ClampedArray((box[2] - box[0] + 1) * (box[3] - box[1] + 1) * 4)): Uint8ClampedArray {
  return composeTo(doc, adjustments, box, out, box[0], box[1], box[2] - box[0] + 1);
}

/** `out` is `stride` pixels wide and its first pixel is the picture's (ox, oy). */
function composeTo(doc: Doc, adjustments: Adjustment[], [x0, y0, x1, y1]: [number, number, number, number],
                   out: Uint8ClampedArray, ox: number, oy: number, stride: number): Uint8ClampedArray {
  const { w, pixels: p, mask } = doc;
  const steps = adjustments.map(prepare), wts = adjustments.map((a) => a.weights);
  for (let y = y0; y <= y1; y++) {
    let o = ((y - oy) * stride + x0 - ox) * 4;
    for (let x = x0; x <= x1; x++, o += 4) {
      const i = y * w + x, q = i * 4;
      let r = p[q], g = p[q + 1], b = p[q + 2];
      for (let k = 0; k < steps.length; k++) {
        const [nr, ng, nb] = steps[k](r, g, b), wt = wts[k];
        if (!wt) { r = nr; g = ng; b = nb; continue; }
        const t = wt[i] / 255;
        r += (nr - r) * t; g += (ng - g) * t; b += (nb - b) * t;
      }
      out[o] = r; out[o + 1] = g; out[o + 2] = b; out[o + 3] = mask[i];
    }
  }
  return out;
}

type Step = (r: number, g: number, b: number) => RGB;

function prepare(a: Adjustment): Step {
  switch (a.kind) {
    case "fill": {
      const c = hexToRgb(a.color) ?? [255, 255, 255];
      return () => c;
    }
    case "replace": {
      const from = rgbToLab(...(hexToRgb(a.from) ?? [0, 0, 0])), to = rgbToLab(...(hexToRgb(a.to) ?? [0, 0, 0]));
      const dE = toleranceToDE(a.tolerance);
      const cache = new Map<number, RGB>();
      return (r, g, b) => {
        const key = (r << 16) | (g << 8) | b;
        const hit = cache.get(key);
        if (hit) return hit;
        const lab = rgbToLab(r, g, b);
        const d = deltaE(lab, from);
        let res: RGB = [r, g, b];
        if (d <= dE) {
          // shift in Lab by (to - from), fading out towards the tolerance edge: light and shade are kept
          const k = dE > 0 ? Math.min(1, 1.5 * (1 - d / dE)) : 1;
          res = labToRgb(lab[0] + (to[0] - from[0]) * k, lab[1] + (to[1] - from[1]) * k, lab[2] + (to[2] - from[2]) * k);
        }
        if (cache.size < 100000) cache.set(key, res);
        return res;
      };
    }
    case "hsb": {
      const dh = a.hue, ds = a.saturation / 100, db = a.brightness / 100;
      return (r, g, b) => {
        let [hh, s, l] = rgbToHsl(r, g, b);
        hh = (hh + dh + 360) % 360;
        s = Math.max(0, Math.min(1, ds >= 0 ? s + (1 - s) * ds * (s > 0 ? 1 : 0) : s * (1 + ds)));
        l = Math.max(0, Math.min(1, db >= 0 ? l + (1 - l) * db : l * (1 + db)));
        return hslToRgb(hh, s, l);
      };
    }
    case "contrast": {
      const c = Math.max(-99, Math.min(100, a.amount)) * 2.55;
      const f = (259 * (c + 255)) / (255 * (259 - c));
      const k = (v: number) => Math.max(0, Math.min(255, Math.round(f * (v - 128) + 128)));
      return (r, g, b) => [k(r), k(g), k(b)];
    }
    case "invert":
      return (r, g, b) => [255 - r, 255 - g, 255 - b];
    case "greyscale":
      return (r, g, b) => {
        const v = Math.round(0.2126 * r + 0.7152 * g + 0.0722 * b);
        return [v, v, v];
      };
  }
}

// --- transforms -----------------------------------------------------------------------------------------

/** Rotate 90° (clockwise when cw). Returns a new doc. */
export function rotate90(doc: Doc, cw: boolean): Doc {
  const { w, h, pixels: p, mask: m } = doc;
  const out: Doc = { w: h, h: w, pixels: new Uint8ClampedArray(p.length), mask: new Uint8Array(m.length) };
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const nx = cw ? h - 1 - y : y, ny = cw ? x : w - 1 - x;
      const j = ny * h + nx, i = y * w + x;
      out.mask[j] = m[i];
      out.pixels.set(p.subarray(i * 4, i * 4 + 4), j * 4);
    }
  }
  return out;
}

export function flip(doc: Doc, horizontal: boolean): Doc {
  const { w, h, pixels: p, mask: m } = doc;
  const out: Doc = { w, h, pixels: new Uint8ClampedArray(p.length), mask: new Uint8Array(m.length) };
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x, j = horizontal ? y * w + (w - 1 - x) : (h - 1 - y) * w + x;
      out.mask[j] = m[i];
      out.pixels.set(p.subarray(i * 4, i * 4 + 4), j * 4);
    }
  }
  return out;
}

/** The box holding every pixel with alpha above `threshold`: [x, y, w, h], or null when nothing is left. */
export function trimBounds(doc: Doc, threshold = 0): [number, number, number, number] | null {
  const { w, h, mask } = doc;
  let x0 = w, y0 = h, x1 = -1, y1 = -1;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      if (mask[y * w + x] > threshold) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        y1 = y;
      }
    }
  }
  return x1 < 0 ? null : [x0, y0, x1 - x0 + 1, y1 - y0 + 1];
}

export function crop(doc: Doc, [cx, cy, cw, ch]: [number, number, number, number]): Doc {
  const out: Doc = { w: cw, h: ch, pixels: new Uint8ClampedArray(cw * ch * 4), mask: new Uint8Array(cw * ch) };
  for (let y = 0; y < ch; y++) {
    const si = (cy + y) * doc.w + cx;
    out.mask.set(doc.mask.subarray(si, si + cw), y * cw);
    out.pixels.set(doc.pixels.subarray(si * 4, (si + cw) * 4), y * cw * 4);
  }
  return out;
}

// --- export size ----------------------------------------------------------------------------------------

/** The saved picture's size: as is, a width (height follows), or a percentage. Never 0, at most 16384. */
export function exportSize(w: number, h: number, mode: "as_is" | "width" | "percent", value: number): [number, number] {
  let k = 1;
  if (mode === "width" && value > 0) k = value / w;
  else if (mode === "percent" && value > 0) k = value / 100;
  const ow = Math.max(1, Math.min(16384, Math.round(w * k))), oh = Math.max(1, Math.min(16384, Math.round(h * k)));
  return [ow, oh];
}

/** Images over 8192 px on a side or 40 MP are offered a downscale on open: the size to use, or null. */
export function openDownscale(w: number, h: number): [number, number] | null {
  const k = Math.min(1, 8192 / Math.max(w, h), Math.sqrt(40e6 / (w * h)));
  return k >= 1 ? null : [Math.max(1, Math.floor(w * k)), Math.max(1, Math.floor(h * k))];
}

// --- undo patches ---------------------------------------------------------------------------------------

export interface Patch {
  box: [number, number, number, number];   // x, y, w, h
  mask: Uint8Array;
  pixels: Uint8ClampedArray | null;        // null when the colours didn't change
}

/** The box where `a` and `b` (same size docs) differ, or null. */
export function changedBox(w: number, h: number, a: Doc, b: Doc): [number, number, number, number] | null {
  let x0 = w, y0 = h, x1 = -1, y1 = -1;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      const diff = a.mask[i] !== b.mask[i] || a.pixels[i * 4] !== b.pixels[i * 4] ||
        a.pixels[i * 4 + 1] !== b.pixels[i * 4 + 1] || a.pixels[i * 4 + 2] !== b.pixels[i * 4 + 2];
      if (diff) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        y1 = y;
      }
    }
  }
  return x1 < 0 ? null : [x0, y0, x1 - x0 + 1, y1 - y0 + 1];
}

/** Copy the box out of a doc (for undo/redo). */
export function takePatch(doc: Doc, box: [number, number, number, number], withPixels: boolean): Patch {
  const c = crop(doc, box);
  return { box, mask: c.mask, pixels: withPixels ? c.pixels : null };
}

export function putPatch(doc: Doc, patch: Patch): void {
  const [px, py, pw, ph] = patch.box;
  for (let y = 0; y < ph; y++) {
    const di = (py + y) * doc.w + px;
    doc.mask.set(patch.mask.subarray(y * pw, (y + 1) * pw), di);
    if (patch.pixels) doc.pixels.set(patch.pixels.subarray(y * pw * 4, (y + 1) * pw * 4), di * 4);
  }
}

export function cloneDoc(doc: Doc): Doc {
  return { w: doc.w, h: doc.h, pixels: doc.pixels.slice(), mask: doc.mask.slice() };
}

/** Bytes a patch keeps (for the undo budget). */
export function patchBytes(p: Patch): number {
  return p.mask.byteLength + (p.pixels?.byteLength ?? 0);
}
