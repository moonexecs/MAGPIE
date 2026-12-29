// Touch Up pixel maths (frontend/src/imageOps.ts).
// Run: node --test frontend/tests/touchup.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  applyWand, borderColors, changedBox, cloneDoc, compose, crop, defringe, exportSize, feather, flip, growShrink,
  hexToRgb, openDownscale, putPatch, removeBackground, rgbToHex, rotate90, takePatch, trimBounds, unmix,
  type Doc, type RGB,
} from "../src/imageOps.ts";
import { leaveQuestion } from "../src/touchupLogic.ts";

function makeDoc(w: number, h: number, paint: (x: number, y: number) => RGB): Doc {
  const pixels = new Uint8ClampedArray(w * h * 4), mask = new Uint8Array(w * h).fill(255);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const [r, g, b] = paint(x, y), i = (y * w + x) * 4;
    pixels[i] = r; pixels[i + 1] = g; pixels[i + 2] = b; pixels[i + 3] = 255;
  }
  return { w, h, pixels, mask };
}
const px = (d: Doc, x: number, y: number): RGB => {
  const i = (y * d.w + x) * 4;
  return [d.pixels[i], d.pixels[i + 1], d.pixels[i + 2]];
};
const alpha = (d: Doc, x: number, y: number) => d.mask[y * d.w + x];

/** A "D": a thick ring-like letter with a hole, red on black, JPEG-ish noise on the black. */
function letterD(noise = 0): Doc {
  return makeDoc(40, 40, (x, y) => {
    const dx = x - 14, dy = y - 20, r = Math.hypot(dx, dy);
    const stem = x >= 8 && x < 14 && y >= 6 && y < 34;
    const bowl = x >= 14 && r < 14 && r >= 7;
    const bar = x >= 8 && x < 14 && ((y >= 6 && y < 10) || (y >= 30 && y < 34));
    if (stem || bowl || bar) return [220, 20, 30];
    const n = noise ? ((x * 7 + y * 13) % (noise + 1)) : 0;
    return [n, n, n];
  });
}

test("colour to alpha recovers an anti-aliased red-on-black edge (±2)", () => {
  // p = a*red + (1-a)*black for a = 0..1 across a gradient
  for (const a of [0.1, 0.25, 0.5, 0.75, 0.9]) {
    const red: RGB = [230, 30, 20];
    const p: RGB = red.map((c) => Math.round(c * a)) as RGB;
    const [ra, col] = unmix(p, [0, 0, 0], red);
    assert.ok(Math.abs(ra * 255 - a * 255) <= 2, `alpha ${ra} for ${a}`);
    col.forEach((c, i) => assert.ok(Math.abs(c - red[i]) <= 2, `colour ${col} for ${a}`));
  }
  // with no foreground estimate it is GIMP's Color to Alpha
  const [a2, c2] = unmix([128, 0, 0], [0, 0, 0], null);
  assert.ok(Math.abs(a2 - 128 / 255) < 0.01 && c2[0] === 255);
});

test("remove background: the edge band is un-mixed, solid parts stay opaque, no dark fringe", () => {
  // a red square on black with a 1-px 50 % anti-aliased border
  const d = makeDoc(30, 30, (x, y) => {
    const inside = x >= 10 && x < 20 && y >= 10 && y < 20;
    const edge = x >= 9 && x < 21 && y >= 9 && y < 21;
    return inside ? [240, 20, 20] : edge ? [120, 10, 10] : [0, 0, 0];
  });
  const removed = removeBackground(d, { colors: [[0, 0, 0]], tolerance: 10, inside: false });
  assert.ok(removed > 500);
  assert.equal(alpha(d, 0, 0), 0);
  assert.equal(alpha(d, 15, 15), 255);                                 // the solid part
  assert.ok(Math.abs(alpha(d, 9, 15) - 128) <= 3, `edge alpha ${alpha(d, 9, 15)}`);
  const c = px(d, 9, 15);
  assert.ok(Math.abs(c[0] - 240) <= 3 && c[1] <= 25, `edge colour ${c}`);   // red, not dark red
});

test("edge flood fill keeps a D's hole; 'inside shapes' removes it", () => {
  const d = letterD(6);
  const [bg] = borderColors(d);
  assert.ok(bg.rgb.every((v) => v <= 6), `background ${bg.rgb}`);
  removeBackground(d, { colors: [bg.rgb], tolerance: 12, inside: false });
  assert.equal(alpha(d, 1, 1), 0);
  assert.equal(alpha(d, 18, 20), 255, "the hole inside the D isn't connected to the edges");
  assert.equal(alpha(d, 10, 20), 255, "the stem stays");
  const d2 = letterD(6);
  removeBackground(d2, { colors: [bg.rgb], tolerance: 12, inside: true });
  assert.equal(alpha(d2, 18, 20), 0, "inside shapes: the hole is gone too");
  assert.equal(alpha(d2, 10, 20), 255);
});

test("border colours finds two backgrounds", () => {
  const d = makeDoc(20, 20, (x) => (x < 10 ? [255, 255, 255] : [0, 0, 255]));
  const bg = borderColors(d);
  assert.equal(bg.length, 2);
  assert.deepEqual(bg.map((b) => rgbToHex(b.rgb)).sort(), ["#0000ff", "#ffffff"]);
});

test("magic wand: tolerance, contiguous and keep", () => {
  // three columns: grey 100, grey 110, grey 100 again (not touching the first)
  const d = makeDoc(30, 10, (x) => (x < 10 ? [100, 100, 100] : x < 20 ? [110, 110, 110] : [100, 100, 100]));
  let t = cloneDoc(d);
  assert.equal(applyWand(t, 2, 2, 1, true, "remove"), 100);             // tight: only the first column
  t = cloneDoc(d);
  assert.equal(applyWand(t, 2, 2, 1, false, "remove"), 200);            // not contiguous: both 100 columns
  t = cloneDoc(d);
  assert.equal(applyWand(t, 2, 2, 10, true, "remove"), 300);            // loose: everything
  applyWand(t, 25, 5, 1, true, "keep");                                  // bring the last column back
  assert.equal(alpha(t, 25, 5), 255);
  assert.equal(alpha(t, 15, 5), 0);
});

test("grow, shrink and feather", () => {
  const base = makeDoc(40, 40, () => [255, 255, 255]);
  base.mask.fill(0);
  for (let y = 15; y < 25; y++) for (let x = 15; x < 25; x++) base.mask[y * 40 + x] = 255;
  const area = (d: Doc) => d.mask.reduce((s, v) => s + (v >= 128 ? 1 : 0), 0);
  const g = cloneDoc(base);
  growShrink(g, 3);
  assert.equal(alpha(g, 12, 20), 255);
  assert.equal(alpha(g, 11, 20), 0);
  assert.ok(area(g) > 220 && area(g) <= 256, `grown area ${area(g)}`);
  const s = cloneDoc(base);
  growShrink(s, -2);
  assert.equal(area(s), 36);                                             // 10x10 -> 6x6
  const f = cloneDoc(base);
  feather(f, 4);
  assert.ok(alpha(f, 15, 20) > 60 && alpha(f, 15, 20) < 200, `soft edge ${alpha(f, 15, 20)}`);
  assert.ok(alpha(f, 20, 20) >= 230, `centre ${alpha(f, 20, 20)}`);   // a 10 px square: the blur reaches its middle
  assert.equal(alpha(f, 2, 2), 0);
});

test("defringe replaces halo colours, keeps alpha", () => {
  const d = makeDoc(20, 20, (x) => (x === 5 ? [30, 30, 30] : [200, 0, 0]));       // a dark halo column at x=5
  for (let y = 0; y < 20; y++) for (let x = 0; x < 5; x++) d.mask[y * 20 + x] = 0;
  d.mask[10 * 20 + 5] = 128;
  defringe(d, 2);
  assert.deepEqual(px(d, 5, 10), [200, 0, 0]);
  assert.equal(alpha(d, 5, 10), 128);
});

test("fill colour keeps alpha exactly", () => {
  const d = makeDoc(4, 1, () => [200, 0, 0]);
  d.mask.set([0, 64, 200, 255]);
  const out = compose(d, [{ kind: "fill", color: "#ffffff" }], new Uint8ClampedArray(16));
  assert.deepEqual(Array.from(out), [255, 255, 255, 0, 255, 255, 255, 64, 255, 255, 255, 200, 255, 255, 255, 255]);
});

test("replace colour moves a red to blue and keeps shading; other colours stay", () => {
  const d = makeDoc(3, 1, (x) => (x === 0 ? [220, 30, 30] : x === 1 ? [150, 20, 20] : [30, 200, 30]));
  const out = compose(d, [{ kind: "replace", from: "#dc1e1e", to: "#1e1edc", tolerance: 50 }], new Uint8ClampedArray(12));
  assert.ok(out[2] > 180 && out[0] < 60, `bright red -> blue: ${Array.from(out.slice(0, 3))}`);
  assert.ok(out[6] > out[4] && out[6] < out[2], `dark red -> darker blue: ${Array.from(out.slice(4, 7))}`);
  assert.deepEqual(Array.from(out.slice(8, 11)), [30, 200, 30]);
});

test("hsb, contrast, invert, greyscale", () => {
  const d = makeDoc(1, 1, () => [200, 100, 50]);
  const run = (a: Parameters<typeof compose>[1]) => Array.from(compose(d, a, new Uint8ClampedArray(4)).slice(0, 3));
  assert.deepEqual(run([{ kind: "invert" }]), [55, 155, 205]);
  const [g1, g2, g3] = run([{ kind: "greyscale" }]);
  assert.ok(g1 === g2 && g2 === g3);
  assert.deepEqual(run([{ kind: "hsb", hue: 0, saturation: 0, brightness: 0 }]), [200, 100, 50]);
  assert.deepEqual(run([{ kind: "hsb", hue: 0, saturation: 0, brightness: 100 }]), [255, 255, 255]);
  assert.deepEqual(run([{ kind: "hsb", hue: 0, saturation: -100, brightness: 0 }]).every((v, _i, a) => v === a[0]), true);
  const c = run([{ kind: "contrast", amount: 50 }]);
  assert.ok(c[0] > 200 && c[2] < 50);
  assert.deepEqual(run([{ kind: "fill", color: "#000000" }, { kind: "invert" }]), [255, 255, 255]);   // order matters
});

test("trim bounds and crop", () => {
  const d = makeDoc(10, 8, () => [1, 2, 3]);
  d.mask.fill(0);
  d.mask[2 * 10 + 3] = 255;
  d.mask[5 * 10 + 7] = 10;
  assert.deepEqual(trimBounds(d), [3, 2, 5, 4]);
  assert.deepEqual(trimBounds(d, 20), [3, 2, 1, 1]);
  const c = crop(d, trimBounds(d)!);
  assert.equal(c.w, 5);
  assert.equal(c.h, 4);
  assert.equal(c.mask[0], 255);
  assert.equal(c.mask[3 * 5 + 4], 10);
  d.mask.fill(0);
  assert.equal(trimBounds(d), null);
});

test("rotate and flip", () => {
  const d = makeDoc(3, 2, (x, y) => [x, y, 0]);      // pixel colour = its position
  const r = rotate90(d, true);
  assert.equal(r.w, 2);
  assert.equal(r.h, 3);
  assert.deepEqual(px(r, 1, 0), [0, 0, 0]);          // top-left goes to top-right
  assert.deepEqual(px(r, 0, 2), [2, 1, 0]);          // bottom-right goes to bottom-left
  const back = rotate90(r, false);
  assert.deepEqual(Array.from(back.pixels), Array.from(d.pixels));
  const f = flip(d, true);
  assert.deepEqual(px(f, 0, 0), [2, 0, 0]);
  assert.deepEqual(Array.from(flip(f, true).pixels), Array.from(d.pixels));
  assert.deepEqual(px(flip(d, false), 0, 0), [0, 1, 0]);
});

test("undo patches restore exactly", () => {
  const d = letterD(4);
  const before = cloneDoc(d);
  removeBackground(d, { colors: [[0, 0, 0]], tolerance: 10, inside: false });
  const box = changedBox(d.w, d.h, before, d)!;
  const undo = takePatch(before, box, true), redo = takePatch(d, box, true);
  putPatch(d, undo);
  assert.deepEqual(Array.from(d.mask), Array.from(before.mask));
  assert.deepEqual(Array.from(d.pixels), Array.from(before.pixels));
  putPatch(d, redo);
  assert.equal(alpha(d, 0, 0), 0);
});

test("export size and the open downscale", () => {
  assert.deepEqual(exportSize(1000, 500, "as_is", 0), [1000, 500]);
  assert.deepEqual(exportSize(1000, 500, "width", 1920), [1920, 960]);
  assert.deepEqual(exportSize(1000, 500, "percent", 50), [500, 250]);
  assert.deepEqual(exportSize(10000, 10, "percent", 500), [16384, 50]);
  assert.equal(openDownscale(4000, 3000), null);
  const [w, h] = openDownscale(10000, 5000)!;
  assert.ok(w <= 8192 && w * h <= 40e6);
  assert.deepEqual(hexToRgb("#FF8000"), [255, 128, 0]);
  assert.equal(hexToRgb("red"), null);
});

test("the wand also cleans the edge it cuts (no rim)", () => {
  const d = makeDoc(30, 30, (x, y) => {
    const inside = x >= 10 && x < 20 && y >= 10 && y < 20;
    const edge = x >= 9 && x < 21 && y >= 9 && y < 21;
    return inside ? [240, 20, 20] : edge ? [120, 10, 10] : [0, 0, 0];
  });
  applyWand(d, 1, 1, 10, true, "remove");
  assert.equal(alpha(d, 0, 0), 0);
  assert.equal(alpha(d, 15, 15), 255);
  assert.ok(Math.abs(alpha(d, 9, 15) - 128) <= 3);
  assert.ok(px(d, 9, 15)[0] >= 237);
});

test("closing: asks about edits, and about layers even when the picture was exported", () => {
  assert.equal(leaveQuestion(false, 1), null);
  assert.equal(leaveQuestion(false, 0), null);
  assert.equal(leaveQuestion(true, 1)!.text, "Discard your edits to this picture?");
  assert.match(leaveQuestion(true, 3)!.text, /edits.*3 layers/);
  assert.match(leaveQuestion(false, 3)!.text, /saved.*3 layers are not/);
});
