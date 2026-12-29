// Image Ripper grid logic (frontend/src/ripperLogic.ts) with selection.ts.
// Run: node --test frontend/tests/ripper.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_FILTER, chipCounts, displayName, fewFound, isTiny, normalizeLink, progressLine, rowsFor, selectAtLeast,
  selectedIds, svgDrawHeight, svgDrawWidth, toggle, visibleImages,
} from "../src/ripperLogic.ts";
import { clickRow, invert, selectAll } from "../src/selection.ts";

let n = 0;
const img = (over: Record<string, unknown> = {}) => ({
  id: `i${++n}`, url: `https://x.org/img/p${n}.png`, page_url: `https://x.org/img/p${n}.png`, source: "img",
  sources: ["img"], order: n, note: "", alt: "", other_sizes: [], optional: false, deep: false, status: "done",
  error: "", full_size: false, type: "PNG", ext: "png", width: 800, height: 600, size: 1000, animated: false,
  dup_of: null, src: `/ripper/i${n}`, name: `p${n}`, ...over,
}) as never;

test("tiny means under 32 px on a side; tracking pixels too; unknown sizes are not tiny", () => {
  assert.equal(isTiny({ width: 1, height: 1 }), true);
  assert.equal(isTiny({ width: 31, height: 400 }), true);
  assert.equal(isTiny({ width: 32, height: 32 }), false);
  assert.equal(isTiny({ width: null, height: null }), false);
});

test("Hide tiny (on by default), duplicates and failed guesses are never listed", () => {
  const all = [img(), img({ width: 1, height: 1 }), img({ status: "duplicate" }),
               img({ optional: true, status: "failed", type: "", width: null, height: null })];
  assert.equal(visibleImages(all, DEFAULT_FILTER, "page").length, 1);
  assert.equal(visibleImages(all, { ...DEFAULT_FILTER, hideTiny: false }, "page").length, 2);
});

test("type, source, minimum width and search filters", () => {
  const a = img({ type: "SVG", ext: "svg", source: "svg", sources: ["svg"], url: "", page_url: "", name: "" });
  const b = img({ type: "JPG", ext: "jpg", width: 300, sources: ["css", "page"], alt: "Our team" });
  const c = img({ type: "PNG", width: 1200, name: "logo-dark" });
  const all = [a, b, c];
  assert.deepEqual(visibleImages(all, { ...DEFAULT_FILTER, types: ["SVG", "JPG"] }, "page").map((x: { id: string }) => x.id),
                   [(a as { id: string }).id, (b as { id: string }).id]);
  assert.equal(visibleImages(all, { ...DEFAULT_FILTER, sources: ["page"] }, "page").length, 1);
  assert.equal(visibleImages(all, { ...DEFAULT_FILTER, minWidth: 500 }, "page").length, 2);  // SVG 800 + PNG 1200
  assert.equal(visibleImages(all, { ...DEFAULT_FILTER, text: "team" }, "page").length, 1);
  assert.equal(visibleImages(all, { ...DEFAULT_FILTER, text: "LOGO dark" }, "page").length, 1);
  assert.equal(displayName(a), "inline SVG");
});

test("failed images stay visible (with their reason) unless hidden; type chips skip them", () => {
  const f = img({ status: "failed", type: "", width: null, height: null, error: "403" });
  assert.equal(visibleImages([f], DEFAULT_FILTER, "page").length, 1);
  assert.equal(visibleImages([f], { ...DEFAULT_FILTER, hideFailed: true }, "page").length, 0);
  assert.equal(visibleImages([f], { ...DEFAULT_FILTER, types: ["PNG"] }, "page").length, 0);
});

test("sorting: page order, file size, pixel count", () => {
  const a = img({ order: 3, size: 10, width: 100, height: 100 });
  const b = img({ order: 1, size: 30, width: 50, height: 50 });
  const c = img({ order: 2, size: 20, width: 900, height: 900 });
  const ids = (s: "page" | "size" | "dims") => visibleImages([a, b, c], DEFAULT_FILTER, s).map((x: { order: number }) => x.order);
  assert.deepEqual(ids("page"), [1, 2, 3]);
  assert.deepEqual(ids("size"), [1, 2, 3].map((_, i) => [1, 2, 3][i]));   // 30, 20, 10 -> orders 1, 2, 3
  assert.deepEqual(ids("dims"), [2, 3, 1]);
});

test("selection: Shift-click range over the visible grid, all / invert, only loaded images", () => {
  const all = [img(), img({ status: "loading", type: "", width: null }), img(), img(), img({ width: 10, height: 10 })];
  const vis = visibleImages(all, DEFAULT_FILTER, "page");          // the tiny one is hidden
  const rows = rowsFor(all, vis);
  assert.deepEqual(rows.map((r) => r.selectable), [true, false, true, true]);
  let sel = clickRow(new Set(), rows, 1, false, null);
  sel = clickRow(sel, rows, 4, true, 1);
  assert.deepEqual([...sel].sort(), [1, 3, 4]);                    // 2 is still loading
  assert.deepEqual(selectedIds(all, sel).length, 3);
  assert.equal(invert(sel, rows).size, 0);
  assert.equal(selectAll(new Set(), rows).size, 3);
  assert.equal(selectAll(new Set(), rows).has(5), false);           // hidden rows are untouched
});

test("Select all ≥ 500 px adds the big visible ones", () => {
  const all = [img({ width: 499 }), img({ width: 500 }), img({ width: 2000 })];
  const sel = selectAtLeast(new Set([1]), all, visibleImages(all, DEFAULT_FILTER, "page"));
  assert.deepEqual([...sel].sort(), [1, 2, 3]);
});

test("chip counts, progress line, the loud Deep scan hint", () => {
  const all = [img(), img({ type: "SVG", sources: ["svg"] }), img({ status: "duplicate" })];
  assert.deepEqual(chipCounts(all).types, { PNG: 1, SVG: 1 });
  const s = { status: "done", modes: ["quick"], wall: null,
              counts: { found: 84, loaded: 62, failed: 2, pending: 0, duplicates: 3, skipped: 0 } } as never;
  assert.equal(progressLine(s), "Found 84 · loaded 62 · 2 couldn't load · 3 duplicates merged");
  assert.equal(fewFound(s), false);
  assert.equal(fewFound({ ...(s as object), counts: { found: 3, loaded: 2, failed: 1, pending: 0, duplicates: 0, skipped: 0 } } as never), true);
  assert.equal(fewFound({ ...(s as object), modes: ["quick", "deep"], counts: { found: 1, loaded: 1 } } as never), false);
});

test("SVG drawing size and typed links", () => {
  assert.equal(svgDrawWidth(120), 1024);
  assert.equal(svgDrawWidth(3000), 3000);
  assert.equal(svgDrawWidth(99999), 8192);
  assert.equal(svgDrawHeight({ width: 200, height: 100 }, 1024), 512);
  assert.equal(normalizeLink(" example.org/about "), "https://example.org/about");
  assert.equal(normalizeLink("http://a.b"), "http://a.b");
  assert.deepEqual(toggle(["a"], "b"), ["a", "b"]);
  assert.deepEqual(toggle(["a", "b"], "a"), ["b"]);
});
