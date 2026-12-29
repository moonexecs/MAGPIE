// Tests for src/selection.ts, using Node's built-in test runner (no extra packages):
//   node --test frontend/tests/selection.test.ts
// pytest runs this too (backend/tests/test_frontend_logic.py).

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  clickRow, invert, matches, NO_FILTER, parseRanges, selectAll, selectNone, selectRanges, visibleRows,
  type SelectableRow,
} from "../src/selection.ts";

const rows: SelectableRow[] = Array.from({ length: 12 }, (_, i) => ({
  index: i + 1,
  title: `Video ${i + 1}${i % 2 ? " bhop" : " config"}`,
  duration: 30 * (i + 1), // 30 s, 60 s, ... 360 s
  selectable: i + 1 !== 7, // #7 is private
  archived: i + 1 === 2,
}));

test("parseRanges: the usual forms", () => {
  assert.deepEqual(parseRanges("1-5, 8, 12-20", 20), { ok: true, indices: [1, 2, 3, 4, 5, 8, 12, 13, 14, 15, 16, 17, 18, 19, 20] });
  assert.deepEqual(parseRanges("3", 5), { ok: true, indices: [3] });
  assert.deepEqual(parseRanges(" 5 , 1;2  3 ", 5), { ok: true, indices: [1, 2, 3, 5] });
  assert.deepEqual(parseRanges("2-4,3-5", 9), { ok: true, indices: [2, 3, 4, 5] }); // overlaps merge
  assert.deepEqual(parseRanges("4..6", 9), { ok: true, indices: [4, 5, 6] });
  assert.deepEqual(parseRanges("4–6", 9), { ok: true, indices: [4, 5, 6] }); // en dash
  assert.deepEqual(parseRanges("8-", 10), { ok: true, indices: [8, 9, 10] }); // to the end
  assert.deepEqual(parseRanges("-3", 10), { ok: true, indices: [1, 2, 3] });
  assert.deepEqual(parseRanges("1 - 3", 10), { ok: true, indices: [1, 2, 3] });
});

test("parseRanges: errors in plain words", () => {
  for (const [text, max, needle] of [
    ["", 5, "Type item numbers"],
    ["0", 5, "start at 1"],
    ["13", 12, "only 12 items"],
    ["1-13", 12, "only 12 items"],
    ["5-2", 9, "backwards"],
    ["abc", 9, "isn't a number"],
    ["1-2-3", 9, "isn't a number"],
    ["1.5", 9, "isn't a number"],
    ["1", 0, "empty"],
  ] as const) {
    const r = parseRanges(text, max);
    assert.equal(r.ok, false, text);
    if (!r.ok) assert.match(r.error, new RegExp(needle), text);
  }
});

test("filters: title words, duration, archive", () => {
  assert.equal(visibleRows(rows, NO_FILTER).length, 12);
  assert.deepEqual(visibleRows(rows, { ...NO_FILTER, text: "BHOP" }).map((r) => r.index), [2, 4, 6, 8, 10, 12]);
  assert.deepEqual(visibleRows(rows, { ...NO_FILTER, text: "video 1 config" }).map((r) => r.index), [1, 11]);
  assert.deepEqual(visibleRows(rows, { ...NO_FILTER, maxSeconds: 120 }).map((r) => r.index), [1, 2, 3]); // under 2 min
  assert.deepEqual(visibleRows(rows, { ...NO_FILTER, minSeconds: 300 }).map((r) => r.index), [10, 11, 12]);
  assert.equal(visibleRows(rows, { ...NO_FILTER, hideArchived: true }).some((r) => r.index === 2), false);
  // unknown length never passes a duration filter
  assert.equal(matches({ ...rows[0], duration: null }, { ...NO_FILTER, maxSeconds: 120 }), false);
});

test("select all / none / invert act on visible, selectable rows", () => {
  const all = selectAll(new Set(), rows);
  assert.equal(all.size, 11);
  assert.equal(all.has(7), false); // private
  const bhop = visibleRows(rows, { ...NO_FILTER, text: "bhop" });
  const some = selectAll(new Set([1]), bhop);
  assert.deepEqual([...some].sort((a, b) => a - b), [1, 2, 4, 6, 8, 10, 12]);
  assert.deepEqual([...selectNone(some, bhop)], [1]); // hidden rows keep their tick
  assert.deepEqual([...invert(new Set([1, 2]), rows)].sort((a, b) => a - b), [3, 4, 5, 6, 8, 9, 10, 11, 12]);
});

test("shift-click selects (or clears) a range, skipping unselectable rows", () => {
  let sel = clickRow(new Set(), rows, 3, false, null);
  assert.deepEqual([...sel], [3]);
  sel = clickRow(sel, rows, 9, true, 3);
  assert.deepEqual([...sel].sort((a, b) => a - b), [3, 4, 5, 6, 8, 9]); // 7 is private
  sel = clickRow(sel, rows, 5, true, 9); // 5 is ticked: shift-click clears 5..9
  assert.deepEqual([...sel].sort((a, b) => a - b), [3, 4]);
  sel = clickRow(sel, rows, 1, true, null); // no anchor: a plain toggle
  assert.deepEqual([...sel].sort((a, b) => a - b), [1, 3, 4]);
  assert.deepEqual([...clickRow(sel, rows, 7, false, null)].sort((a, b) => a - b), [1, 3, 4]); // private: no-op
  // shift ranges follow the visible (filtered) order
  const bhop = visibleRows(rows, { ...NO_FILTER, text: "bhop" });
  assert.deepEqual([...clickRow(new Set(), bhop, 8, true, 4)].sort((a, b) => a - b), [4, 6, 8]);
});

test("typed ranges skip rows that can't be selected", () => {
  const { selection, skipped } = selectRanges(new Set([12]), rows, [5, 6, 7, 8, 99], false);
  assert.deepEqual([...selection].sort((a, b) => a - b), [5, 6, 8, 12]);
  assert.equal(skipped, 2);
  assert.deepEqual([...selectRanges(new Set([12]), rows, [1], true).selection], [1]);
});
