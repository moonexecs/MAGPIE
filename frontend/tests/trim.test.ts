// Clip Trimmer logic (frontend/src/trimLogic.ts) and the shared editor keys
// (frontend/src/trimKeys.ts). Run: node --test frontend/tests/trim.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  audioChoices, effectivePreset, estimateLine, formatWait, isWhole, mergeClips, newClip, optionsFor, segmentsPayload,
  stepClip, trimItem, trimmerSettings, untrimmed,
  gpuChoice,
} from "../src/trimLogic.ts";
import { nextShuttle, runTrimAction, trimKeyAction } from "../src/trimKeys.ts";

const file = (id: string, duration = 30) => ({
  id, name: `${id}.mp4`, folder: "D:\\Clips", size: 1, kind: "video", groups: [], error: null,
  info: { duration } as never, thumb: null, src: `/local/${id}`, exists: true,
}) as never;

test("a new clip covers the whole file and exports whole", () => {
  const c = newClip(file("a"));
  assert.equal(isWhole(c), true);
  assert.deepEqual(segmentsPayload(c), [{ start: null, end: null }]);
  assert.deepEqual(untrimmed([c]), ["a.mp4"]);
});

test("marked segments are sent as they are", () => {
  const c = newClip(file("a"), [[5, 10], [12, null]]);
  assert.equal(isWhole(c), false);
  assert.deepEqual(segmentsPayload(c), [{ start: 5, end: 10 }, { start: 12, end: 30 }]);
  assert.equal(c.nextId, 3);
});

test("batch preset, per-clip override and options", () => {
  const ts = trimmerSettings({ preset: "fit", size_mb: 25, join: true, hq_gpu: true });
  const c = newClip(file("a"), [[1, 2]]);
  assert.equal(effectivePreset(c, ts), "fit");
  assert.deepEqual(optionsFor(c, ts), { audio: "auto", join: true, size_mb: 25 });
  const own = { ...c, preset: "fit", sizeMb: 10, audio: "t1" };
  assert.deepEqual(optionsFor(own, ts), { audio: "t1", join: true, size_mb: 10 });
  const hq = { ...c, preset: "hq" };
  assert.deepEqual(optionsFor(hq, ts), { audio: "auto", join: true, gpu: true });
  assert.deepEqual(trimItem(hq, ts), { file_id: "a", segments: [{ start: 1, end: 2 }], preset: "hq",
                                      options: { audio: "auto", join: true, gpu: true } });
});

test("merging keeps marked clips, appends new ones, Trim again replaces segments", () => {
  const a = newClip(file("a"), [[1, 2]]);
  let list = mergeClips([a], [file("a"), file("b")]);
  assert.equal(list.length, 2);
  assert.deepEqual(list[0].segments, a.segments);
  list = mergeClips(list, [file("a")], [[7, 9]]);
  assert.deepEqual(list[0].segments.map((s) => [s.start, s.end]), [[7, 9]]);
});

test("N / P stop at the ends", () => {
  assert.equal(stepClip(0, 3, 1), 1);
  assert.equal(stepClip(2, 3, 1), 2);
  assert.equal(stepClip(0, 3, -1), 0);
  assert.equal(stepClip(0, 0, 1), -1);
});

test("estimate line and waits", () => {
  const plan = { ok: true, preset: "fit", estimate: 9_400_000, seconds: 11, outputs: [{}] } as never;
  assert.equal(estimateLine(plan, (n) => `${(n / 1e6).toFixed(1)} MB`), "about 9.4 MB · about 11 s");
  assert.equal(estimateLine(null, String), "");
  assert.equal(formatWait(125), "2 min 5 s");
  assert.equal(formatWait(0.2), "1 s");
});

test("audio choices", () => {
  assert.deepEqual(audioChoices([]), []);
  const two = audioChoices(["Track 1: Game", "Track 2: Mic"]).map((c) => c.value);
  assert.deepEqual(two, ["auto", "mix", "separate", "t0", "t1", "none"]);
  assert.deepEqual(audioChoices(["Track 1"]).map((c) => c.value), ["auto", "t0", "none"]);
});

test("editor keys map the same in both tabs; N/P/Ctrl+Enter only in the Trimmer", () => {
  assert.equal(trimKeyAction({ key: "i" }), "in");
  assert.equal(trimKeyAction({ key: "O" }), "out");
  assert.equal(trimKeyAction({ key: " " }), "play");
  assert.equal(trimKeyAction({ key: "ArrowLeft", shiftKey: true }), "frameBack");
  assert.equal(trimKeyAction({ key: "ArrowRight" }), "ahead");
  assert.equal(trimKeyAction({ key: "[" }), "toIn");
  assert.equal(trimKeyAction({ key: "n" }), null);
  assert.equal(trimKeyAction({ key: "n" }, true), "nextClip");
  assert.equal(trimKeyAction({ key: "P" }, true), "prevClip");
  assert.equal(trimKeyAction({ key: "Enter", ctrlKey: true }, true), "export");
  assert.equal(trimKeyAction({ key: "Enter", ctrlKey: true }), null);
  assert.equal(trimKeyAction({ key: "i", ctrlKey: true }), null);
  const box = { closest: (s: string) => (s.includes("input") ? {} : null) };
  assert.equal(trimKeyAction({ key: "i", target: box }), null);
  // Ctrl+Enter exports even from a text box (the size field)
  assert.equal(trimKeyAction({ key: "Enter", ctrlKey: true, target: box }, true), "export");
});

test("shuttle steps and actions", () => {
  assert.equal(nextShuttle(0, "forward"), 1);
  assert.equal(nextShuttle(2, "forward"), 4);
  assert.equal(nextShuttle(8, "forward"), 8);
  assert.equal(nextShuttle(1, "reverse"), -1);
  assert.equal(nextShuttle(-4, "reverse"), -8);
  assert.equal(nextShuttle(4, "stop"), 0);
  const log: string[] = [];
  const c = {
    now: 10, fps: 50, shuttle: 0, inPoint: 2, outPoint: 8,
    setIn: () => log.push("in"), setOut: () => log.push("out"), togglePlay: () => log.push("play"),
    shuttleTo: (r: number) => log.push(`shuttle ${r}`), seek: (t: number) => log.push(`seek ${t}`),
    pause: () => log.push("pause"), toggleMute: () => log.push("mute"),
  };
  for (const a of ["in", "forward", "frameBack", "back", "toOut", "mute"] as const) runTrimAction(a, c);
  assert.deepEqual(log, ["in", "shuttle 1", "pause", "seek 9.98", "seek 9", "seek 8", "mute"]);
  assert.equal(runTrimAction("export", c), false);
});

test("Faster (GPU): nothing is claimed while the graphics card check is still running", () => {
  const wait = gpuChoice(null, true);
  assert.equal(wait.checked, true);                 // the saved choice stays
  assert.equal(wait.disabled, false);
  assert.match(wait.note, /checking/);
  assert.doesNotMatch(wait.note + wait.title, /no nvidia/i);
  assert.deepEqual(gpuChoice(true, true), { checked: true, disabled: false, note: "", title: "" });
  const none = gpuChoice(false, true);
  assert.equal(none.checked, false);
  assert.equal(none.disabled, true);
  assert.match(none.note, /no NVIDIA encoder/);
});
