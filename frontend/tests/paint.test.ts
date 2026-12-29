// Touch Up's Brush, Eraser and Restore brush (frontend/src/paintOps.ts).
// Run: node --test frontend/tests/paint.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { cloneDoc, compose, crop, flip, putPatch, rotate90, type Adjustment, type Doc, type RGB } from "../src/imageOps.ts";
import { brushEdge, coverage, known, lazy, realAfter, realAfterEffect, Stroke, type StrokeOptions } from "../src/paintOps.ts";
import { bake, outline, resize, rotateBy } from "../src/transformOps.ts";

function doc(w: number, h: number, c: RGB | null): Doc {
  const d: Doc = { w, h, pixels: new Uint8ClampedArray(w * h * 4), mask: new Uint8Array(w * h) };
  for (let i = 0; i < w * h; i++) {
    d.pixels.set(c ? [...c, 255] : [7, 9, 11, 255], i * 4);       // hidden colours under a transparent picture
    d.mask[i] = c ? 255 : 0;
  }
  return d;
}
const at = (d: Doc, x: number, y: number) => [...d.pixels.subarray((y * d.w + x) * 4, (y * d.w + x) * 4 + 3), d.mask[y * d.w + x]];
const opts = (o: Partial<StrokeOptions>): StrokeOptions => ({ kind: "paint", size: 20, hardness: 1, opacity: 1, color: [255, 0, 0], ...o });
function draw(d: Doc, o: Partial<StrokeOptions>, pts: [number, number][]) {
  const s = new Stroke(d, opts(o));
  s.line(...pts[0], ...pts[0]);
  for (let i = 1; i < pts.length; i++) s.line(...pts[i - 1], ...pts[i]);
  return s.finish();
}
const near = (a: number[], b: number[], by = 1) => a.every((v, i) => Math.abs(v - b[i]) <= by);

test("opacity belongs to the whole stroke: going over it again doesn't make it stronger", () => {
  const once = doc(200, 60, [255, 255, 255]), often = cloneDoc(once);
  draw(once, { opacity: 0.5 }, [[20, 30], [180, 30]]);
  draw(often, { opacity: 0.5 }, [[20, 30], [180, 30], [20, 30], [180, 30], [100, 30], [101, 30], [102, 30]]);
  assert.deepEqual(at(once, 100, 30), [255, 128, 128, 255]);
  assert.deepEqual(once.pixels, often.pixels);
  // a second stroke does add to it
  draw(often, { opacity: 0.5 }, [[20, 30], [180, 30]]);
  assert.ok(near(at(often, 100, 30), [255, 64, 64, 255]));
});

test("many small moves paint the same as one long one (no bumps along a soft edge)", () => {
  const long = doc(300, 80, [255, 255, 255]), small = cloneDoc(long);
  draw(long, { hardness: 0, size: 40 }, [[30, 40], [270, 40]]);
  draw(small, { hardness: 0, size: 40 }, Array.from({ length: 121 }, (_, i) => [30 + 2 * i, 40] as [number, number]));
  assert.deepEqual(long.pixels, small.pixels);
  for (let x = 60; x < 240; x++) assert.deepEqual(at(long, x, 30), at(long, 60, 30));      // the edge is straight
  let last = 0;                                                      // from the middle outwards it only fades, in small steps
  for (let y = 40; y < 62; y++) {
    const g = at(long, 150, y)[1];
    assert.ok(g >= last && g - last <= 24, `${y}: ${last} -> ${g}`);
    last = g;
  }
  assert.equal(last, 255);
});

test("a hard brush is round, the right size, and anti-aliased", () => {
  const d = doc(60, 60, null);
  draw(d, { size: 20 }, [[30, 30]]);
  let area = 0;
  for (const m of d.mask) area += m / 255;
  assert.ok(Math.abs(area - Math.PI * 100) < 3, String(area));
  assert.ok(d.mask.some((m) => m > 0 && m < 255));
  // the smallest sizes still paint something, never too much
  for (const size of [1, 2, 3]) {
    const t = doc(9, 9, null);
    draw(t, { size, hardness: 0.7 }, [[4.5, 4.5]]);
    const sum = t.mask.reduce((a, b) => a + b, 0) / 255;
    assert.ok(sum > 0.5 && sum < size * size + 2, `${size}: ${sum}`);
  }
  assert.deepEqual(brushEdge(20, 1), { lo: 9.5, hi: 10.5 });
  assert.equal(coverage(10, 9.5, 10.5), 128);
});

test("painting on transparency: the paint's own colour everywhere, no fringe of the hidden one", () => {
  const d = doc(80, 80, null);
  draw(d, { hardness: 0, size: 60, color: [20, 200, 90] }, [[40, 40]]);
  let soft = 0;
  for (let i = 0; i < d.mask.length; i++) {
    if (!d.mask[i]) continue;
    if (d.mask[i] < 255) soft++;
    assert.deepEqual([...d.pixels.subarray(i * 4, i * 4 + 3)], [20, 200, 90]);
  }
  assert.ok(soft > 500);
  assert.equal(at(d, 40, 40)[3], 255);
  const half = doc(20, 20, null);
  draw(half, { opacity: 0.4 }, [[10, 10]]);
  assert.deepEqual(at(half, 10, 10), [255, 0, 0, 102]);
  // over a half transparent picture both count: 0.5 red over 0.5 blue = 0.75, two thirds of it red
  const mix = doc(20, 20, [0, 0, 255]);
  mix.mask.fill(128);
  draw(mix, { opacity: 0.5 }, [[10, 10]]);
  assert.ok(near(at(mix, 10, 10), [170, 0, 85, 191]), String(at(mix, 10, 10)));
});

test("a selection limits every kind of stroke, with a soft edge when it's feathered", () => {
  const w = 40, weights = new Uint8Array(w * w);
  for (let y = 0; y < w; y++) for (let x = 0; x < w; x++) weights[y * w + x] = x < 20 ? 255 : x < 22 ? 128 : 0;
  for (const kind of ["paint", "erase", "restore"] as const) {
    const d = doc(w, w, [255, 255, 255]), before = cloneDoc(d);
    draw(d, { kind, weights, real: doc(w, w, [0, 0, 0]) }, [[5, 20], [35, 20]]);
    assert.notDeepEqual(at(d, 19, 20), at(before, 19, 20), kind);
    assert.notDeepEqual(at(d, 21, 20), at(d, 19, 20), kind);
    for (let y = 0; y < w; y++) for (let x = 22; x < w; x++) assert.deepEqual(at(d, x, y), at(before, x, y), kind);
  }
  assert.equal(draw(doc(w, w, [1, 2, 3]), { weights }, [[33, 20]]), null);      // nothing inside: no undo step
});

test("one stroke is one undo step, and only the touched parts are kept", () => {
  const d = doc(1000, 900, [200, 180, 160]), before = cloneDoc(d);
  const t = draw(d, { hardness: 0.3 }, [[50, 50], [400, 420], [420, 100]])!;
  const after = cloneDoc(d);
  assert.ok(t.undo.reduce((n, p) => n + p.mask.length, 0) < 0.35 * d.mask.length);
  for (const p of t.undo) putPatch(d, p);
  assert.deepEqual(d, before);
  for (const p of t.redo) putPatch(d, p);
  assert.deepEqual(d, after);
  assert.equal(draw(d, {}, [[-300, -300]]), null);
  // the eraser keeps the colours, so its steps only hold the mask
  assert.equal(draw(d, { kind: "erase" }, [[500, 500]])!.undo[0].pixels, null);
});

test("the scratch buffer comes back clean", () => {
  const d = doc(300, 300, [9, 9, 9]), cov = new Uint8Array(300 * 300);
  const s = new Stroke(d, opts({ size: 90, hardness: 0 }), cov);
  s.line(20, 20, 280, 290);
  s.finish();
  assert.ok(cov.every((v) => v === 0));
});

test("eraser: only transparency changes, soft edges stay smooth", () => {
  const d = doc(60, 60, [10, 20, 30]), colours = d.pixels.slice();
  draw(d, { kind: "erase", hardness: 0, size: 40 }, [[30, 30], [31, 30], [30, 30]]);
  assert.deepEqual(d.pixels, colours);
  assert.equal(at(d, 30, 30)[3], 0);
  assert.equal(at(d, 5, 30)[3], 255);
  const row = Array.from({ length: 20 }, (_, i) => at(d, 31 + i, 30)[3]);
  assert.ok(row.every((v, i) => !i || v >= row[i - 1]));
});

test("restore: the real picture under erased parts, under paint, and its own transparency", () => {
  const real = doc(60, 60, null);
  for (let i = 0; i < 3600; i++) {
    real.pixels.set([i % 256, 100, 255 - (i % 256), 255], i * 4);
    real.mask[i] = i % 60 < 50 ? 255 : 0;                          // the picture itself ends at x = 50
  }
  const d = cloneDoc(real);
  draw(d, { kind: "erase" }, [[20, 30], [55, 30]]);
  draw(d, { color: [0, 255, 0], hardness: 0.4 }, [[20, 30], [55, 30]]);       // paint over the erased part and past the edge
  assert.deepEqual(at(d, 53, 30), [0, 255, 0, 255]);
  draw(d, { kind: "restore", size: 40, real }, [[20, 30], [55, 30]]);
  for (let i = 0; i < 3600; i++) {
    assert.equal(d.mask[i], real.mask[i]);
    if (real.mask[i]) assert.deepEqual([...d.pixels.subarray(i * 4, i * 4 + 3)], [...real.pixels.subarray(i * 4, i * 4 + 3)]);
  }
  // a soft edge half way: between what was there and the picture, without a dark rim
  const half = doc(20, 20, [200, 40, 40]), pic = cloneDoc(half);
  half.mask.fill(0);
  half.pixels.fill(0);
  draw(half, { kind: "restore", hardness: 0, real: pic }, [[10, 10]]);
  for (let i = 0; i < 400; i++) if (half.mask[i]) assert.deepEqual([...half.pixels.subarray(i * 4, i * 4 + 3)], [200, 40, 40]);
});

test("restore still fits after crop, rotate, flip and resize", () => {
  const real = doc(80, 50, null);
  for (let i = 0; i < 4000; i++) { real.pixels.set([(i % 80) * 3, Math.floor(i / 80) * 5, 77, 255], i * 4); real.mask[i] = 255; }
  const shapes: [string, (d: Doc) => Doc][] = [
    ["crop", (d) => crop(d, [10, 5, 50, 40])], ["rotate", (d) => rotate90(d, true)], ["flip", (d) => flip(d, true)],
    ["resize", (d) => resize(d, 120, 75)], ["angle", (d) => rotateBy(d, 15)],
  ];
  for (const [name, shape] of shapes) {
    const cut = cloneDoc(real);
    cut.mask.fill(0);
    cut.pixels.fill(0);
    const d = shape(cut), whole = shape(real), r = realAfter(known(real), [], shape)();
    assert.equal(d.mask.length, r.mask.length, name);
    draw(d, { kind: "restore", size: 500, real: r }, [[d.w / 2, d.h / 2]]);
    assert.deepEqual(d.mask, whole.mask, name);
    for (let i = 0; i < d.mask.length; i++) if (d.mask[i]) assert.ok(near([...d.pixels.subarray(i * 4, i * 4 + 3)], [...whole.pixels.subarray(i * 4, i * 4 + 3)]), name);
  }
});

test("colour steps: baking looks the same, new paint keeps its colour, restore follows them", () => {
  const opened = doc(40, 40, [180, 20, 20]);
  const sel = new Uint8Array(1600).map((_, i) => (i % 40 < 20 ? 255 : 0));
  const steps: Adjustment[] = [{ kind: "fill", color: "#ffffff" }, { kind: "hsb", hue: 0, saturation: 0, brightness: -30, weights: sel }];
  const shown = compose(opened, steps, new Uint8ClampedArray(6400));
  // as useTouchUp's strokeStart does: what is on screen becomes the pixels
  const d: Doc = { ...cloneDoc(opened), pixels: new Uint8ClampedArray(shown) };
  assert.deepEqual(compose(d, [], new Uint8ClampedArray(6400)), shown);
  assert.deepEqual(bake(opened, steps).pixels, d.pixels);              // redo works it out again: the same bytes
  draw(d, { color: [0, 90, 255], size: 10 }, [[30, 20]]);
  assert.deepEqual(at(d, 30, 20), [0, 90, 255, 255]);
  draw(d, { kind: "erase", size: 12 }, [[30, 20]]);
  draw(d, { kind: "restore", size: 16, real: realAfter(known(opened), steps)() }, [[30, 20]]);
  assert.deepEqual(at(d, 30, 20), [255, 255, 255, 255]);               // white like the rest, not the red it was opened with
  assert.deepEqual(d.pixels, d.pixels.map((v, i) => (i % 4 === 3 ? v : shown[i])));
});

test("restore after an outline: the outline comes back as drawn, the rest is the picture", () => {
  const real = doc(40, 40, [0, 0, 0]), cut = cloneDoc(real);
  for (let i = 0; i < 1600; i++) {
    const x = i % 40, y = Math.floor(i / 40), logo = x >= 15 && x < 25 && y >= 15 && y < 25;
    if (logo) { real.pixels.set([255, 0, 0], i * 4); cut.pixels.set([255, 0, 0], i * 4); } else cut.mask[i] = 0;
  }
  const after = outline(cut, 3, [255, 255, 255]), p = (after.w - 40) / 2, r = realAfterEffect(real, cut, after);
  assert.equal(r.w, after.w);
  assert.deepEqual(at(r, p + 20, p + 20), [255, 0, 0, 255]);
  assert.deepEqual(at(r, p + 13, p + 20), [255, 255, 255, 255]);       // the outline
  assert.deepEqual(at(r, p + 5, p + 5), [0, 0, 0, 255]);               // the background that was removed
  assert.equal(at(r, 1, 1)[3], 0);                                     // the new space around it
});

test("lazy: worked out once, and only when asked", () => {
  let n = 0;
  const v = lazy(() => ++n);
  assert.equal(n, 0);
  assert.equal(v() + v(), 2);
});

test("a stroke on a 4000 x 3000 picture only does the work near the brush", () => {
  const d = doc(4000, 3000, [120, 130, 140]), cov = new Uint8Array(4000 * 3000);
  const s = new Stroke(d, opts({ size: 200, hardness: 0.5, opacity: 0.6 }), cov);
  const moves = 200;
  const t0 = performance.now();
  for (let i = 0; i < moves; i++) s.line(500 + 14 * i, 1500 + 900 * Math.sin(i / 20), 514 + 14 * i, 1500 + 900 * Math.sin((i + 1) / 20));
  const each = (performance.now() - t0) / moves;
  s.finish();
  assert.ok(each < 25, `${each.toFixed(1)} ms per move`);              // about 1-3 ms here; the limit only catches whole-picture work
});
