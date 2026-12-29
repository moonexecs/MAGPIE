// Touch Up's layers (frontend/src/layerOps.ts).
// Run: node --test frontend/tests/layers.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { compose, takePatch, type Adjustment, type Doc, type RGB } from "../src/imageOps.ts";
import {
  activeLayer, addLayer, blankDoc, bytesIn, cornerAt, covers, cropPic, dragCorner, dragTurn, duplicateLayer, effectOn, emptyLayer, fitInside, fitTf,
  flatten, flipPic, framePic, freeName, frameOf, hasRoom, History, inFrame, isEmpty, isPlain, layerAt, layerOf, layerTo, MAX_LAYER_PIXELS, moved, newLayerName,
  knobAt, own, pixelAt, pixelsIn, pixelsWith, placePicture, previewMatrix, putLayer, reframe, removeLayer, renderedSize, reorder, resizePic, rotatePic90, rotatePicBy, seen,
  seenBounds, share, solid, sourceOf, tfOf, toLayer, transformed, union, type Layer, type Pic, type Tf,
} from "../src/layerOps.ts";
import { Stroke } from "../src/paintOps.ts";
import { outline, over, rotateBy } from "../src/transformOps.ts";

const RED: RGB = [255, 0, 0], BLUE: RGB = [0, 0, 255], WHITE: RGB = [255, 255, 255];
const pic = (w: number, h: number, ...layers: Layer[]): Pic => ({ w, h, layers, active: layers[layers.length - 1].id });
/** A picture in which every pixel is different. */
function noise(w: number, h: number, seed = 1): Doc {
  const d = blankDoc(w, h);
  for (let i = 0; i < w * h; i++) d.pixels.set([(i * 7 + seed) % 256, (i * 13) % 256, (i * 29 + seed * 40) % 256, 255], i * 4);
  d.mask.fill(255);
  return d;
}
const hash = (p: Pic) => { let h = 7; for (const v of flatten(p)) h = (Math.imul(h, 31) + v) | 0; return `${p.w}x${p.h}:${h}`; };
const close = (a: ArrayLike<number>, b: ArrayLike<number>, by: number, what = "") => {
  assert.equal(a.length, b.length, what);
  for (let i = 0; i < a.length; i++) if (Math.abs(a[i] - b[i]) > by) assert.fail(`${what} at ${i}: ${a[i]} / ${b[i]}`);
};

// --- what is seen ---------------------------------------------------------------------------------------

test("one plain layer: exactly what Touch Up drew before layers, colour steps included", () => {
  const d = noise(30, 20), steps: Adjustment[] = [{ kind: "invert" }, { kind: "hsb", hue: 40, saturation: 10, brightness: -5 }];
  d.mask[5] = 0; d.mask[6] = 77;
  const p = pic(30, 20, { ...layerOf(d, "a"), adj: steps });
  assert.ok(isPlain(p));
  assert.deepEqual(flatten(p), compose(d, steps, new Uint8ClampedArray(2400)));
  assert.deepEqual(flatten(p, [3, 4, 10, 5]).slice(0, 40), flatten(p).slice((4 * 30 + 3) * 4, (4 * 30 + 13) * 4));
});

test("layers on top of each other: opacity, transparency, order, position, hidden ones", () => {
  const base = layerOf(solid(10, 10, WHITE), "base"), top = layerOf(solid(4, 4, RED), "top", 8, 3);       // hangs out on the right
  let p = pic(10, 10, base, top);
  assert.deepEqual(pixelAt(p, 8, 3), [255, 0, 0, 255]);
  assert.deepEqual(pixelAt(p, 7, 3), [255, 255, 255, 255]);
  assert.deepEqual(pixelAt(p, 8, 7), [255, 255, 255, 255]);
  p = putLayer(p, top.id, { opacity: 40 });
  assert.deepEqual(pixelAt(p, 9, 4), [255, 153, 153, 255]);
  top.doc.mask.fill(128);                                         // the layer's own transparency counts as well
  close(pixelAt(p, 9, 4), [255, 204, 204, 255], 1);
  assert.deepEqual(pixelAt(putLayer(p, top.id, { visible: false }), 9, 4), [255, 255, 255, 255]);
  assert.deepEqual(pixelAt(putLayer(p, top.id, { opacity: 0 }), 9, 4), [255, 255, 255, 255]);
  // over nothing: the colour stays pure, only the transparency changes
  close(pixelAt(putLayer(p, base.id, { visible: false }), 9, 4), [255, 0, 0, 51], 1);
  assert.deepEqual(pixelAt(putLayer(p, base.id, { visible: false }), 0, 0), [0, 0, 0, 0]);
  // half red over half blue = 75 %, two thirds of it red
  const a = layerOf(solid(2, 2, BLUE), "b"), b = layerOf(solid(2, 2, RED), "r");
  close(pixelAt(pic(2, 2, { ...a, opacity: 50 }, { ...b, opacity: 50 }), 0, 0), [170, 0, 85, 191], 1);
});

test("flatten agrees with over() for many layers, and a part of it is that part of the whole", () => {
  const ls = [0, 1, 2, 3].map((n) => {
    const d = noise(40, 30, n);
    for (let i = 0; i < d.mask.length; i++) d.mask[i] = [255, 0, 90, 200][(i * (n + 3) + (i >> 3)) % 4];
    return layerOf(d, `l${n}`, n * 5 - 7, 4 - n * 3);
  });
  const p = pic(36, 32, ...ls), want = blankDoc(36, 32);
  for (const l of ls) over(want, l.doc, l.x, l.y);
  const got = flatten(p);
  for (let i = 0; i < want.mask.length; i++) {
    close([got[i * 4 + 3]], [want.mask[i]], 1);
    if (want.mask[i] > 60) close(got.subarray(i * 4, i * 4 + 3), want.pixels.subarray(i * 4, i * 4 + 3), 3);
  }
  const part = seen(p, [6, 7, 20, 11]);
  for (let y = 0; y < 11; y++) for (let x = 0; x < 20; x++) {
    const o = ((y + 7) * 36 + x + 6) * 4;
    assert.deepEqual([...part.pixels.subarray((y * 20 + x) * 4, (y * 20 + x) * 4 + 4)], [...got.subarray(o, o + 4)]);
    assert.equal(part.mask[y * 20 + x], got[o + 3]);
  }
});

test("a click finds the topmost thing you see there", () => {
  const base = layerOf(solid(20, 20, WHITE), "base"), a = layerOf(solid(6, 6, RED), "a", 2, 2), b = layerOf(solid(6, 6, BLUE), "b", 4, 4);
  b.doc.mask[0] = 0;                                    // transparent at its corner
  const p = pic(20, 20, base, a, b);
  assert.equal(layerAt(p, 5.5, 5.5), b);
  assert.equal(layerAt(p, 4.5, 4.5), a);
  assert.equal(layerAt(p, 15, 15), base);
  assert.equal(layerAt(putLayer(p, b.id, { visible: false }), 5.5, 5.5), a);
  assert.equal(layerAt(p, 25, 5), null);
});

// --- the stack ---------------------------------------------------------------------------------------------

test("add, duplicate, reorder, delete; the last layer stays", () => {
  const a = layerOf(solid(4, 4, WHITE), "photo"), empty = emptyLayer("Layer 2");
  let p = addLayer(pic(4, 4, a), empty, a.id);
  assert.equal(p.active, empty.id);
  p = duplicateLayer(p, a.id);
  assert.deepEqual(p.layers.map((l) => l.name), ["photo", "photo copy", "Layer 2"]);
  assert.equal(activeLayer(p).name, "photo copy");
  p = duplicateLayer(p, p.active);
  assert.deepEqual(p.layers.map((l) => l.name), ["photo", "photo copy", "photo copy 2", "Layer 2"]);
  const first = p.layers[0].id;
  assert.deepEqual(reorder(p, first, 2).layers.map((l) => l.name), ["photo copy", "photo copy 2", "photo", "Layer 2"]);
  assert.equal(reorder(p, first, -4), p, "already at the bottom");
  assert.deepEqual(reorder(p, first, 99).layers.map((l) => l.name).at(-1), "photo");
  const gone = removeLayer(p, p.active);
  assert.equal(activeLayer(gone).name, "photo copy", "the one below is active next");
  const one = pic(4, 4, a);
  assert.equal(removeLayer(one, a.id), one);
  assert.equal(newLayerName(p), "Layer 5");
  assert.equal(freeName(p, "photo"), "photo 2");
  assert.equal(freeName(p, "  "), "Layer");
});

test("a duplicate costs no memory, and changing one never changes the other", () => {
  const p = pic(50, 50, layerOf(noise(50, 50), "a")), two = duplicateLayer(p, p.active);
  assert.equal(bytesIn(two), bytesIn(p));
  const [a, b] = two.layers, was = a.doc.pixels.slice();
  const s = new Stroke(own(b.doc), { kind: "paint", size: 10, hardness: 1, opacity: 1, color: RED });
  s.line(20, 20, 30, 30);
  s.finish();
  assert.deepEqual(a.doc.pixels, was);
  assert.notDeepEqual(b.doc.pixels, was);
  assert.deepEqual(b.real().pixels, was, "Restore still knows the picture");
  // erasing needs only its own transparency
  const c = duplicateLayer(p, p.active).layers[1].doc;
  own(c, false);
  assert.equal(c.pixels, a.doc.pixels);
  assert.notEqual(c.mask, a.doc.mask);
});

// --- position ------------------------------------------------------------------------------------------------

test("a selection reaches the right pixels of a layer that lies elsewhere", () => {
  const p = pic(10, 8, layerOf(solid(10, 8, WHITE), "base"), layerOf(solid(6, 6, RED), "logo", 7, -2));
  const sel = new Uint8Array(80).map((_, i) => (i % 10 >= 8 && i < 30 ? 1 : 0));                  // x 8-9, y 0-2
  const [base, logo] = p.layers;
  assert.equal(toLayer(sel, p, base), sel);
  const s = toLayer(sel, p, logo);
  assert.equal(s.length, 36);
  for (let y = 0; y < 6; y++) for (let x = 0; x < 6; x++) assert.equal(s[y * 6 + x], x + 7 >= 8 && x + 7 <= 9 && y - 2 >= 0 && y - 2 <= 2 ? 1 : 0, `${x},${y}`);
  assert.ok(toLayer(sel, p, moved(logo, 50, 0)).every((v) => !v), "completely outside");
});

test("painting beside a small layer makes it bigger; nothing else moves", () => {
  const logo = layerOf(noise(6, 5), "logo", 12, 3), p = pic(20, 15, layerOf(solid(20, 15, WHITE), "base"), logo), was = flatten(p);
  const grown = layerTo(logo, union([12, 3, 6, 5], [0, 0, 20, 15]));
  assert.ok(covers(p, grown));
  assert.deepEqual(flatten(putLayer(p, logo.id, grown)), was);
  assert.equal(grown.real().w, 20);
  const small = layerTo(grown, [12, 3, 6, 5]);
  assert.deepEqual([small.x, small.y, small.doc], [12, 3, logo.doc]);
  assert.deepEqual(reframe(logo.doc, [-50, 0, 4, 4]).mask, new Uint8Array(16));
});

// --- the Move tool ----------------------------------------------------------------------------------------------

test("resizing and turning again and again starts from the original pixels", () => {
  const start = layerOf(noise(60, 40), "photo", 5, 5), t0 = tfOf(start);
  const sharp = transformed(start, { ...t0, w: 45, h: 30, deg: 30 });
  let l = start;
  for (let i = 1; i <= 12; i++) l = transformed(l, { ...tfOf(l), w: 6 + i, h: 4 + i, deg: i * 25 });
  l = transformed(l, { ...t0, w: 45, h: 30, deg: 30 });
  assert.deepEqual(l.doc, sharp.doc);
  assert.deepEqual([l.x, l.y], [sharp.x, sharp.y]);
  // back to the start: the very same pixels in the very same place
  l = transformed(l, t0);
  assert.deepEqual(l.doc, start.doc);
  assert.deepEqual([l.x, l.y, l.real().mask.length], [5, 5, 2400]);
  assert.equal(pixelsIn(pic(9, 9, l)), 2400, "and the original isn't counted twice");
});

test("resize and turn: Restore, colour steps and a selection's colour step come along", () => {
  const w = new Uint8Array(400).map((_, i) => (i % 20 < 10 ? 255 : 0));
  const l: Layer = { ...layerOf(solid(20, 20, WHITE), "a"), adj: [{ kind: "invert" }] };
  l.doc.mask = new Uint8Array(400);                              // everything erased
  const big = transformed(l, { ...tfOf(l), w: 40, h: 40, deg: 90 });
  assert.equal(big.adj.length, 1);
  assert.ok(big.doc.mask.every((m) => m === 0) && big.real().mask.every((m) => m === 255));
  assert.equal(big.real().w, 40);
  const part: Layer = { ...layerOf(solid(20, 20, WHITE), "b"), adj: [{ kind: "invert", weights: w }] };
  const r = transformed(part, { ...tfOf(part), w: 40, h: 40 });
  assert.equal(r.adj.length, 0);
  assert.deepEqual([r.doc.pixels[0], r.doc.pixels[39 * 4]], [0, 255]);
  // a step limited to a selection on a layer that was resized before: start again from what is there now
  const again: Layer = { ...big, adj: [{ kind: "invert", weights: new Uint8Array(1600).fill(255) }] };
  assert.equal(frameOf(again).deg, 0);
  assert.equal(sourceOf(again).src.doc.w, 40);
});

test("the corner under the mouse moves, the middle stays, also on a turned layer", () => {
  const near = (a: number, b: number) => assert.ok(Math.abs(a - b) < 1e-6, `${a} / ${b}`);
  for (const deg of [0, 30, -110]) {
    const t: Tf = { cx: 50, cy: 40, w: 60, h: 20, deg, flip: false }, c = cornerAt(t, [1, 1]);
    const to = { x: t.cx + (c.x - t.cx) * 1.5, y: t.cy + (c.y - t.cy) * 1.5 };
    const r = dragCorner(t, [1, 1], to.x, to.y, false);
    assert.deepEqual([r.w, r.h], [90, 30]);
    assert.deepEqual([r.cx, r.cy], [t.cx, t.cy]);                 // the middle stays
    near(cornerAt(r, [1, 1]).x, to.x);                            // the corner is where it was dragged to
    near(cornerAt(r, [1, 1]).y, to.y);
    // free: each side on its own; and never smaller than a pixel, never inside out
    const f = dragCorner({ ...t, deg: 0 }, [1, 1], 50 + 33, 40 + 77, true);
    assert.deepEqual([f.w, f.h, f.cx, f.cy], [66, 154, 50, 40]);
    const tiny = dragCorner(t, [1, 1], t.cx - 100, t.cy - 100, false);
    assert.ok(tiny.w >= 1 && tiny.h >= 1);
  }
  const t: Tf = { cx: 0, cy: 0, w: 10, h: 10, deg: 0, flip: false };
  assert.equal(dragTurn(t, { x: 0, y: -10 }, { x: 10, y: 0 }, false).deg, 90);
  assert.equal(dragTurn(t, { x: 0, y: -10 }, { x: 10, y: -8 }, true).deg, 45);
  assert.ok(inFrame({ ...t, deg: 45 }, 0, 6.9) && !inFrame(t, 0, 6.9));
});

test("while dragging, the preview puts every corner where the finished layer has it", () => {
  const was: Tf = { cx: 30, cy: 20, w: 40, h: 10, deg: 20, flip: false }, now: Tf = { cx: 80, cy: 5, w: 13, h: 44, deg: -70, flip: false };
  const [a, b, c, d, e, f] = previewMatrix(was, now).slice(7, -1).split(",").map(Number);
  for (const k of [[-1, -1], [1, -1], [1, 1]] as const) {
    const p = cornerAt(was, [...k]), q = cornerAt(now, [...k]);
    close([a * p.x + c * p.y + e, b * p.x + d * p.y + f], [q.x, q.y], 1e-4);
  }
  assert.deepEqual(renderedSize(now), (({ w, h }) => [w, h])(transformed(layerOf(noise(8, 8), "x"), now).doc));
});

test("a picture bigger than the canvas is fitted in, never enlarged", () => {
  assert.deepEqual(fitInside(4000, 3000, 800, 800), [800, 600]);
  assert.deepEqual(fitInside(100, 50, 800, 800), [100, 50]);
  assert.deepEqual(fitInside(9000, 2, 300, 300), [300, 1]);
});

// --- the whole picture ---------------------------------------------------------------------------------------------

function stack(): Pic {
  const a = noise(24, 16, 3), logo = noise(9, 6, 8);
  logo.mask.fill(140, 0, 20);
  return pic(24, 16, layerOf(a, "photo"), { ...layerOf(logo, "logo", 18, -3), opacity: 80, adj: [{ kind: "invert" }] });
}
/** The flattened result as a one-layer picture: whole-picture actions must do the same to both. */
const flat = (p: Pic): Pic => { const d = seen(p, [0, 0, p.w, p.h]); return pic(p.w, p.h, layerOf(d, "flat")); };

test("rotate 90°, flip and crop do to the layers what they do to the finished picture", () => {
  const p = stack();
  const does: [string, (x: Pic) => Pic][] = [["right", (x) => rotatePic90(x, true)], ["left", (x) => rotatePic90(x, false)], ["flip h", (x) => flipPic(x, true)],
    ["flip v", (x) => flipPic(x, false)], ["crop", (x) => cropPic(x, [5, 2, 15, 9])], ["crop beside the logo", (x) => cropPic(x, [0, 5, 10, 8])]];
  for (const [name, fn] of does) assert.deepEqual(flatten(fn(p)), flatten(fn(flat(p))), name);
  assert.ok(isEmpty(cropPic(p, [0, 5, 10, 8]).layers[1]), "cut off completely");
  assert.equal(hash(rotatePic90(rotatePic90(p, true), false)), hash(p));
  assert.equal(hash(flipPic(flipPic(p, false), false)), hash(p));
});

test("a turned layer still starts from its original pixels after the picture was rotated or flipped", () => {
  const p = stack(), logo = activeLayer(p), turned = putLayer(p, logo.id, transformed(logo, { ...tfOf(logo), w: 18, h: 12, deg: 33 }));
  for (const fn of [(x: Pic) => rotatePic90(x, true), (x: Pic) => rotatePic90(x, false), (x: Pic) => flipPic(x, true), (x: Pic) => flipPic(x, false)]) {
    const l = activeLayer(fn(turned)), again = transformed(l, tfOf(l));
    assert.equal(l.src!.doc.w, 9);
    assert.deepEqual([again.doc.w, again.doc.h], [l.doc.w, l.doc.h]);
    assert.ok(Math.abs(again.x - l.x) <= 1 && Math.abs(again.y - l.y) <= 1);
    const n = l.doc.mask.length;
    let off = 0;
    for (let i = 0; i < n; i++) off += Math.abs(again.doc.mask[i] - l.doc.mask[i]) + Math.abs(again.doc.pixels[i * 4] - l.doc.pixels[i * 4]) / 4;
    assert.ok(off / n < 12, `${off / n}`);
  }
});

test("resize, turn by an angle, canvas: positions follow, one plain picture works as before", () => {
  const p = resizePic(stack(), 48, 32), l = activeLayer(p);
  assert.deepEqual([p.w, p.h, l.x, l.y, l.doc.w, l.doc.h], [48, 32, 36, -6, 18, 12]);
  assert.ok(covers(p, p.layers[0]));
  const one = pic(24, 16, layerOf(noise(24, 16), "a")), r = rotatePicBy(one, 20);
  assert.deepEqual(r.layers[0].doc, rotateBy(one.layers[0].doc, 20));
  assert.ok(isPlain(r));
  // a dot in the corner of the logo layer stays on the same spot of the photo
  const t = rotatePicBy(stack(), 90 + 1e-9);
  assert.deepEqual([t.w, t.h, activeLayer(t).x, activeLayer(t).y], [16, 24, 13, 18]);
  const f = framePic(stack(), 100, 100, 10, BLUE);
  assert.deepEqual(f.layers.map((x) => x.name), ["Background colour", "photo", "logo"]);
  assert.deepEqual(pixelAt(f, 2, 2), [0, 0, 255, 255]);
  assert.equal(framePic(one, 100, 100, 10, BLUE).layers.length, 1);
  assert.deepEqual(resizePic(pic(10, 10, layerOf(solid(10, 10, RED), "a"), emptyLayer("e")), 99, 99).layers.map(isEmpty), [false, true]);
});

test("an outline makes a single picture bigger, but with layers only its own layer", () => {
  const cut = noise(10, 10), ring = (d: Doc) => outline(d, 2, BLUE);
  const p1 = pic(10, 10, layerOf(cut, "a")), alone = effectOn(p1, p1.active, ring);
  assert.deepEqual([alone.w, alone.h, isPlain(alone)], [18, 18, true]);
  const p2 = pic(30, 30, layerOf(solid(30, 30, WHITE), "base"), layerOf(cut, "a", 10, 12)), both = effectOn(p2, p2.active, ring), l = activeLayer(both);
  assert.deepEqual([both.w, both.h, l.x, l.y, l.doc.w], [30, 30, 6, 8, 18]);
  assert.deepEqual(pixelAt(both, 10, 12), pixelAt(p2, 10, 12), "the picture inside stays where it was");
  assert.deepEqual(pixelAt(both, 9, 15), [0, 0, 255, 255]);
});

test("trim looks at what is visible on the canvas", () => {
  const logo = layerOf(solid(6, 6, RED), "logo", 17, 4);
  let p = pic(20, 20, layerOf(blankDoc(20, 20), "nothing"), logo);
  assert.deepEqual(seenBounds(p), [17, 4, 3, 6]);
  assert.equal(seenBounds(putLayer(p, logo.id, { visible: false })), null);
  p = cropPic(p, seenBounds(p)!);
  assert.deepEqual([p.w, p.h, pixelAt(p, 0, 0)], [3, 6, [255, 0, 0, 255]]);
});

// --- undo and memory -------------------------------------------------------------------------------------------------------

/** What useTouchUp does for a stroke on a layer. */
function paintOn(h: History, p: Pic, kind: "paint" | "erase", x: number, y: number): Pic {
  const l = activeLayer(p), s = new Stroke(own(l.doc, kind !== "erase"), { kind, size: 5, hardness: 0.4, opacity: 0.7, color: RED });
  s.line(x - l.x, y - l.y, x - l.x + 4, y - l.y + 3);
  const done = s.finish()!, after = l.src ? putLayer(p, l.id, { src: null, tf: null }) : p;
  h.push({ label: kind, before: p, after, patch: { doc: l.doc, ...done } });
  return after;
}

test("undo and redo through layers, pixels and whole-picture changes, in mixed order", () => {
  const h = new History();
  let p = pic(24, 16, layerOf(noise(24, 16, 3), "photo"));
  const seenAt = [hash(p)], look = (x: Pic) => { p = x; seenAt.push(hash(p) + p.layers.map((l) => `${l.id}${l.name}`).join()); };
  seenAt[0] = hash(p) + p.layers.map((l) => `${l.id}${l.name}`).join();
  const step = (label: string, fn: (x: Pic) => Pic) => { const after = fn(p); h.push({ label, before: p, after }); look(after); };
  look(paintOn(h, p, "paint", 5, 5));
  step("add", (x) => addLayer(x, layerOf(noise(9, 6, 8), "logo", 12, 4)));
  look(paintOn(h, p, "erase", 14, 6));
  step("move", (x) => putLayer(x, x.active, moved(activeLayer(x), -3, 5)));
  step("resize", (x) => putLayer(x, x.active, transformed(activeLayer(x), { ...tfOf(activeLayer(x)), w: 14, h: 9, deg: 12 })));
  look(paintOn(h, p, "paint", 14, 11));
  step("copy", (x) => duplicateLayer(x, x.active));
  look(paintOn(h, p, "erase", 12, 9));
  step("order", (x) => reorder(x, x.layers[0].id, 1));
  step("rotate", (x) => rotatePic90(x, true));
  step("opacity", (x) => putLayer(x, x.active, { opacity: 35 }));
  look(paintOn(h, p, "paint", 8, 12));
  step("crop", (x) => cropPic(x, [2, 3, 12, 14]));
  step("colour", (x) => putLayer(x, x.layers[0].id, { adj: [{ kind: "greyscale" }] }));
  step("delete", (x) => removeLayer(x, x.active));
  step("hide", (x) => putLayer(x, x.layers[1].id, { visible: false }));
  step("name", (x) => putLayer(x, x.layers[1].id, { name: "other" }));
  const id = (x: Pic) => hash(x) + x.layers.map((l) => `${l.id}${l.name}`).join();
  assert.equal(h.steps, seenAt.length - 1);
  for (let round = 0; round < 3; round++) {
    for (let i = seenAt.length - 2; i >= 0; i--) assert.equal(id(h.undo()!.before), seenAt[i], `undo to ${i}, round ${round}`);
    assert.equal(h.undo(), null);
    for (let i = 1; i < seenAt.length; i++) assert.equal(id(h.redo()!.after), seenAt[i], `redo to ${i}, round ${round}`);
    assert.equal(h.redo(), null);
  }
});

test("arrow keys and sliders in quick succession are one step; other things in between are not", () => {
  const h = new History(), p = pic(5, 5, layerOf(solid(5, 5, RED), "a"));
  const at = (x: number): Pic => putLayer(p, p.active, { x });
  h.push({ label: "Move", before: p, after: at(1), merge: "nudge" }, 1000);
  h.push({ label: "Move", before: at(1), after: at(2), merge: "nudge" }, 1500);
  h.push({ label: "Move", before: at(2), after: at(3), merge: "nudge" }, 2400);
  assert.equal(h.steps, 1);
  h.push({ label: "Move", before: at(3), after: at(4), merge: "nudge" }, 9000);
  h.push({ label: "Opacity", before: at(4), after: at(4), merge: "opacity" }, 9001);
  assert.equal(h.steps, 3);
  h.undo(); h.undo();
  assert.equal(activeLayer(h.undo()!.before).x, 0);
  assert.equal(activeLayer(h.redo()!.after).x, 3);
});

test("undo keeps a limited number of steps and bytes, always the newest one", () => {
  const many = new History(30, 1e9), a = pic(4, 4, layerOf(solid(4, 4, RED), "a"));
  for (let i = 0; i < 50; i++) many.push({ label: "x", before: a, after: a });
  assert.equal(many.steps, 30);
  // each step replaces a 100 x 100 layer (5 bytes per pixel, and as much for Restore)
  const few = new History(30, 350_000);
  let p = pic(100, 100, layerOf(noise(100, 100), "a"));
  for (let i = 0; i < 12; i++) { const after = resizePic(p, 100, 100 + (i % 2)); few.push({ label: "resize", before: p, after }); p = after; }
  assert.ok(few.steps >= 2 && few.steps <= 8, String(few.steps));
  const one = new History(30, 10);
  one.push({ label: "big", before: p, after: resizePic(p, 90, 90) });
  assert.equal(one.steps, 1);
  // things that don't touch pixels are free
  const free = new History(30, 10);
  for (let i = 0; i < 9; i++) free.push({ label: "move", before: p, after: putLayer(p, p.active, { x: i }) });
  assert.equal(free.steps, 9);
});

test("turning the whole picture no longer keeps extra copies for undo", () => {
  const p = pic(200, 100, layerOf(noise(200, 100), "a")), after = rotatePic90(p, true), one = 200 * 100 * 5;
  assert.equal(bytesIn(p), one, "the picture and what Restore needs are the same bytes until something changes");
  assert.equal(bytesIn({ ...p, layers: [...p.layers, ...after.layers] }), 2 * one, "before + after, nothing else");
});

test("the limit on all layers together", () => {
  const fake = (w: number, h: number): Doc => ({ w, h, pixels: new Uint8ClampedArray(0), mask: new Uint8Array(0) });
  const photo = layerOf(fake(4000, 3000), "photo"), p = pic(4000, 3000, photo);
  assert.equal(pixelsIn(p), 12e6);
  assert.ok(hasRoom(p, 8 * 12e6) && !hasRoom(p, 9 * 12e6));
  const huge = pic(20000, 10000, layerOf(fake(20000, 10000), "huge"));
  assert.ok(hasRoom(huge, 200e6) && !hasRoom(huge, 200e6 + 1), "one that is bigger already may stay, not grow");
  assert.equal(MAX_LAYER_PIXELS, 100e6);
});

test("takePatch still fits a Doc whose buffers are shared", () => {
  const d = noise(12, 12), twin = share(d), was = takePatch(d, [2, 2, 4, 4], true);
  own(d).pixels.fill(9);
  assert.equal(twin.pixels[(2 * 12 + 2) * 4], was.pixels![0]);
});

test("adding a picture: on top, in the middle, smaller only when it has to be, its own pixels kept", () => {
  const p = pic(100, 50, layerOf(solid(100, 50, WHITE), "logo"));
  const small = placePicture(p, noise(20, 10), "logo"), l = activeLayer(small);
  assert.deepEqual([small.layers.length, l.name, l.x, l.y, l.doc.w, l.doc.h, l.src], [2, "logo 2", 40, 20, 20, 10, null]);
  const big = noise(400, 400), q = placePicture(p, big, "photo"), f = activeLayer(q);
  assert.deepEqual([q.w, q.h, f.x, f.y, f.doc.w, f.doc.h], [100, 50, 25, 0, 50, 50]);
  // made as big as it was: exactly the pixels that were added
  const back = transformed(f, { ...frameOf(f), w: 400, h: 400 });
  assert.deepEqual([back.doc.pixels, back.x, back.y], [big.pixels, -150, -175]);
});

test("Fit: whole and in the middle, also when it's turned", () => {
  const t: Tf = { cx: 3, cy: 9, w: 20, h: 10, deg: 90, flip: true };
  assert.deepEqual(fitTf(t, 100, 100, true), { cx: 50, cy: 50, w: 100, h: 50, deg: 90, flip: true });
  assert.deepEqual(fitTf(t, 100, 100, false), { ...t, cx: 50, cy: 50 });
  const [w, h] = renderedSize(fitTf({ ...t, deg: 30 }, 300, 200, true));
  assert.ok(w <= 301 && h <= 201 && (w >= 299 || h >= 199), `${w}x${h}`);
});

test("the turn handle sits over the top edge, also of a turned layer", () => {
  close(Object.values(knobAt({ cx: 50, cy: 50, w: 20, h: 10, deg: 0, flip: false }, 8)), [50, 37], 1e-9);
  close(Object.values(knobAt({ cx: 50, cy: 50, w: 20, h: 10, deg: 90, flip: false }, 8)), [63, 50], 1e-9);
});

test("the limit is known before a layer is drawn bigger", () => {
  const l = layerOf(noise(10, 10), "a"), p = pic(10, 10, l), t: Tf = { ...frameOf(l), w: 30, h: 20 }, from = sourceOf(l);
  assert.equal(pixelsWith(p, l, t, from.src), 700);
  assert.equal(pixelsIn(putLayer(p, l.id, transformed(l, t, from))), 700);
});
