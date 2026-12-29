// Merging clips in the Trimmer (frontend/src/trimLogic.ts: mergeItems, merging,
// moveClip, indexAfterMove). Run: node --test frontend/tests/merge.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { indexAfterMove, mergeItems, merging, moveClip, newClip, trimmerSettings } from "../src/trimLogic.ts";

const file = (id: string, duration = 30, extra: Record<string, unknown> = {}) => ({
  id, name: `${id}.mp4`, folder: "D:\\Clips", size: 1, kind: "video", groups: [], error: null,
  info: { duration } as never, thumb: null, src: `/local/${id}`, exists: true, ...extra,
}) as never;

test("a merge uses the batch export for every clip, keeping each clip's segments and sound", () => {
  const ts = trimmerSettings({ preset: "fit", size_mb: 25, merge: true });
  const a = { ...newClip(file("a"), [[2, 5], [8, 9]]), preset: "hq", sizeMb: 50, audio: "t1" };
  const b = newClip(file("b"));
  const items = mergeItems([a, b], ts);
  assert.deepEqual(items.map((i) => i.preset), ["fit", "fit"]);
  assert.deepEqual(items.map((i) => i.options.size_mb), [25, 25]);
  assert.equal(items[0].options.audio, "t1");
  assert.deepEqual(items[0].segments, [{ start: 2, end: 5 }, { start: 8, end: 9 }]);
  assert.deepEqual(items[1].segments, [{ start: null, end: null }]);
});

test("a merge needs the choice on and two usable clips", () => {
  const on = trimmerSettings({ merge: true });
  const off = trimmerSettings({ merge: false });
  const a = newClip(file("a"));
  const b = newClip(file("b"));
  const broken = newClip(file("c", 30, { error: "Couldn't read it" }));
  assert.equal(merging([a, b], on), true);
  assert.equal(merging([a, b], off), false);
  assert.equal(merging([a], on), false);
  assert.equal(merging([a, broken], on), false);
  assert.deepEqual(mergeItems([a, broken, b], on).map((i) => i.file_id), ["a", "b"]);
});

test("dragging a clip moves it and the selection follows its clip", () => {
  const list = ["a", "b", "c", "d"];
  assert.deepEqual(moveClip(list, 0, 2), ["b", "c", "a", "d"]);
  assert.deepEqual(moveClip(list, 3, 0), ["d", "a", "b", "c"]);
  assert.equal(moveClip(list, 1, 1), list);
  assert.equal(moveClip(list, 5, 0), list);
  // The selected clip ("b" at 1) when "a" moves from 0 to 2: "b" is now first.
  assert.equal(indexAfterMove(1, 0, 2), 0);
  assert.equal(indexAfterMove(0, 0, 2), 2);        // the moved clip itself
  assert.equal(indexAfterMove(2, 3, 0), 3);        // "c" shifts right when "d" goes first
  assert.equal(indexAfterMove(3, 0, 1), 3);        // untouched
  for (const [from, to] of [[0, 3], [3, 1], [2, 0]]) {
    for (let sel = 0; sel < list.length; sel++) {
      assert.equal(moveClip(list, from, to)[indexAfterMove(sel, from, to)], list[sel]);
    }
  }
});
