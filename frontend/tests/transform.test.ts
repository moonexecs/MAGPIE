// Touch Up transforms and effects (frontend/src/transformOps.ts) and selection-only colour steps.
// Run: node --test frontend/tests/transform.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { compose, type Doc } from "../src/imageOps.ts";
import { bake, cropBox, dropShadow, frame, livewire, outline, resize, rotateBy } from "../src/transformOps.ts";

function solid(w: number, h: number, rgb: [number, number, number], alpha = 255): Doc {
  const d: Doc = { w, h, pixels: new Uint8ClampedArray(w * h * 4), mask: new Uint8Array(w * h).fill(alpha) };
  for (let i = 0; i < w * h; i++) d.pixels.set([...rgb, 255], i * 4);
  return d;
}

test("resize keeps the colour, and transparent pixels don't bleed into the edge", () => {
  const d = solid(10, 10, [200, 10, 10]);
  for (let x = 5; x < 10; x++) for (let y = 0; y < 10; y++) { d.mask[y * 10 + x] = 0; d.pixels.set([0, 255, 0, 255], (y * 10 + x) * 4); }
  const s = resize(d, 4, 4);
  assert.equal(s.w, 4); assert.equal(s.h, 4);
  for (let i = 0; i < 16; i++) if (s.mask[i] > 0) assert.ok(s.pixels[i * 4 + 1] <= 11, "no green bleeding");
  const big = resize(solid(3, 3, [10, 20, 30]), 30, 15);
  assert.deepEqual([big.w, big.h, big.pixels[0], big.mask[200]], [30, 15, 10, 255]);
});

test("rotate by an angle grows the canvas; 90° swaps the sides", () => {
  const r = rotateBy(solid(40, 20, [1, 2, 3]), 90);
  assert.deepEqual([r.w, r.h], [20, 40]);
  const r45 = rotateBy(solid(40, 40, [1, 2, 3]), 45);
  assert.equal(r45.w, 57);
  assert.equal(r45.mask[0], 0);                                   // corners are transparent
  assert.equal(r45.mask[28 * 57 + 28], 255);
});

test("frame centres the picture on a 1920×1080 canvas with a margin", () => {
  const f = frame(solid(100, 100, [255, 0, 0]), 1920, 1080, 10, [0, 0, 0]);
  assert.deepEqual([f.w, f.h], [1920, 1080]);
  assert.equal(f.mask[0], 255);                                   // black background, opaque
  assert.equal(f.pixels[0], 0);
  const c = (540 * 1920 + 960) * 4;
  assert.equal(f.pixels[c], 255);                                 // red in the middle
  const t = frame(solid(100, 100, [255, 0, 0]), 400, 200, 0, null);
  assert.equal(t.mask[0], 0);                                     // transparent canvas
  assert.equal(t.mask[100 * 400 + 200], 255);
});

test("outline and shadow add pixels around the shape", () => {
  const d = solid(20, 20, [255, 255, 255]);
  const o = outline(d, 3, [0, 0, 0]);
  assert.deepEqual([o.w, o.h], [30, 30]);
  assert.equal(o.mask[15 * 30 + 3], 255);                         // inside the ring
  assert.deepEqual([...o.pixels.slice((15 * 30 + 3) * 4, (15 * 30 + 3) * 4 + 3)], [0, 0, 0]);
  assert.equal(o.pixels[(15 * 30 + 15) * 4], 255);                // the picture stays on top
  const s = dropShadow(d, 5, 5, 0, 50, [0, 0, 0]);
  const p = (s.w - 20) / 2;
  assert.equal(s.mask[(p + 22) * s.w + (p + 22)], 128);           // shadow at half opacity
  assert.equal(s.mask[(p + 10) * s.w + (p + 10)], 255);
});

test("crop box keeps the ratio and stays inside the picture", () => {
  assert.deepEqual(cropBox({ x: 10, y: 10 }, { x: 110, y: 200 }, 1, 500, 500), [10, 10, 100, 100]);
  assert.deepEqual(cropBox({ x: 10, y: 10 }, { x: 900, y: 900 }, 16 / 9, 400, 300), [10, 10, 390, 219]);
  assert.deepEqual(cropBox({ x: 100, y: 100 }, { x: 50, y: 20 }, null, 400, 300), [50, 20, 50, 80]);
});

test("colour steps can apply only inside a selection, and bake keeps them", () => {
  const d = solid(2, 1, [0, 0, 0]);
  const out = new Uint8ClampedArray(8);
  compose(d, [{ kind: "fill", color: "#ffffff", weights: Uint8Array.from([255, 0]) }], out);
  assert.equal(out[0], 255);
  assert.equal(out[4], 0);
  const b = bake(d, [{ kind: "invert" }]);
  assert.equal(b.pixels[0], 255);
});

test("the livewire follows an edge instead of cutting across", () => {
  // white square 20..60 on black; from the top-left corner to the bottom-right corner of the square
  const d = solid(80, 80, [0, 0, 0]);
  for (let y = 20; y < 60; y++) for (let x = 20; x < 60; x++) d.pixels.set([255, 255, 255, 255], (y * 80 + x) * 4);
  const pts = livewire(d, { x: 20, y: 20 }, { x: 59, y: 59 });
  const mid = pts.filter((p) => p.x > 30 && p.x < 50 && p.y > 30 && p.y < 50);
  assert.equal(mid.length, 0, "it doesn't go through the middle of the square");
  assert.ok(Math.hypot(pts[pts.length - 1].x - 59.5, pts[pts.length - 1].y - 59.5) < 1);
  // clicks 5 px outside the square snap onto its edge
  const s = livewire(d, { x: 15, y: 30 }, { x: 15, y: 50 }, 40, 8);
  assert.ok(s[0].x >= 18 && s[0].x <= 21.5 && s[s.length - 1].x >= 18 && s[s.length - 1].x <= 21.5, JSON.stringify([s[0], s[s.length - 1]]));
});
