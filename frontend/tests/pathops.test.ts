// Touch Up paths and selections (frontend/src/pathOps.ts).
// Run: node --test frontend/tests/pathops.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  addLassoPoint, applySelection, dragHandles, featherSelection, flatten, invertSelection, nearStart,
  pointInPolygon, polygonToSelection, selectionOutline, svgPath,
} from "../src/pathOps.ts";

const square = [{ x: 2, y: 2 }, { x: 8, y: 2 }, { x: 8, y: 8 }, { x: 2, y: 8 }];
const count = (s: Uint8Array) => s.reduce((n, v) => n + (v ? 1 : 0), 0);

test("corner points flatten to themselves", () => {
  assert.deepEqual(flatten(square, true), square);
  assert.equal(flatten(square, false).length, 4);
});

test("a Bézier curve flattens through its ends and bulges toward its handles", () => {
  const a = { x: 0, y: 0, out: { x: 0, y: 40 } }, b = { x: 40, y: 0, in: { x: 40, y: 40 } };
  const pts = flatten([a, b], false);
  assert.ok(pts.length > 10);
  assert.deepEqual(pts[0], { x: 0, y: 0 });
  const end = pts[pts.length - 1];
  assert.ok(Math.abs(end.x - 40) < 1e-9 && Math.abs(end.y) < 1e-9);
  const maxY = Math.max(...pts.map((p) => p.y));
  assert.ok(Math.abs(maxY - 30) < 0.5, `bulge ${maxY}`);         // cubic with handles at 40 peaks at 30
  for (let i = 1; i < pts.length; i++) assert.ok(Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y) < 4);
});

test("point in path", () => {
  assert.ok(pointInPolygon(square, 5, 5));
  assert.ok(!pointInPolygon(square, 9, 5));
  assert.ok(!pointInPolygon(square, 1, 1));
});

test("a polygon fills exactly the pixels whose centres are inside", () => {
  const sel = polygonToSelection(square, 10, 10);
  assert.equal(count(sel), 36);                                     // 6x6 pixels (2..7)
  assert.equal(sel[2 * 10 + 2], 1);
  assert.equal(sel[8 * 10 + 8], 0);
  const tri = polygonToSelection([{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 0, y: 10 }], 10, 10);
  assert.equal(count(tri), 55);                                     // centres on the edge count as inside
  // a figure-eight style self-overlap: even-odd leaves the overlap unselected
  const ring = [...square, { x: 2, y: 2 }, { x: 4, y: 4 }, { x: 6, y: 4 }, { x: 6, y: 6 }, { x: 4, y: 6 }, { x: 4, y: 4 }];
  const s2 = polygonToSelection(ring, 10, 10);
  assert.equal(s2[5 * 10 + 5], 0);
  assert.equal(s2[3 * 10 + 7], 1);
});

test("lasso skips tiny moves; pen drag makes symmetric handles; closing near the start", () => {
  let pts = addLassoPoint([], { x: 0, y: 0 });
  pts = addLassoPoint(pts, { x: 1, y: 0 });
  assert.equal(pts.length, 1);
  pts = addLassoPoint(pts, { x: 3, y: 0 });
  assert.equal(pts.length, 2);
  const a = dragHandles({ x: 10, y: 10 }, { x: 14, y: 10 });
  assert.deepEqual(a.out, { x: 14, y: 10 });
  assert.deepEqual(a.in, { x: 6, y: 10 });
  assert.ok(nearStart(square, { x: 2.5, y: 2.5 }, 1));
  assert.ok(!nearStart(square, { x: 20, y: 2 }, 1));
  assert.ok(!nearStart(square.slice(0, 2), { x: 2, y: 2 }, 1));    // needs 3 points
});

test("svg path and selection outline", () => {
  assert.equal(svgPath(square, true), "M2 2 L8 2 L8 8 L2 8 Z");
  assert.match(svgPath([{ x: 0, y: 0, out: { x: 0, y: 5 } }, { x: 5, y: 0 }], false), /^M0 0 C0 5 5 0 5 0$/);
  const sel = polygonToSelection(square, 10, 10);
  const o = selectionOutline(sel, 10, 10);
  assert.ok(o.includes("M2 2H8") && o.includes("M2 8H8") && o.includes("M2 2V8") && o.includes("M8 2V8"), o);
});

test("cut out, remove, invert, feather", () => {
  const sel = polygonToSelection(square, 10, 10);
  const w = featherSelection(sel, 10, 10, 0);
  const m1 = new Uint8Array(100).fill(255);
  applySelection(m1, w, "cut");
  assert.equal(count(m1), 36);
  const m2 = new Uint8Array(100).fill(255);
  applySelection(m2, w, "remove");
  assert.equal(count(m2), 64);
  assert.equal(count(invertSelection(sel)), 64);
  const soft = featherSelection(sel, 10, 10, 2);
  assert.ok(soft[5 * 10 + 5] > 200 && soft[5 * 10 + 1] > 0 && soft[5 * 10 + 1] < 128);
  const m3 = new Uint8Array(100).fill(200);
  applySelection(m3, soft, "cut");
  assert.ok(m3[5 * 10 + 5] <= 200 && m3[0] < 30);                   // existing transparency is kept
});
