// Tests for src/convertLogic.ts (the Converter tab's pure logic), with Node's built-in test runner:
//   node --test frontend/tests/convert.test.ts
// pytest runs this too (backend/tests/test_frontend_logic.py).

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  allowedFor, badgeClass, describe, effectiveOptions, effectiveTarget, fitOptions, groupsInUse, kindsIn,
  ownOptions, targetGroup, TARGETS,
} from "../src/convertLogic.ts";
import type { ConverterSettings, MediaInfo } from "../src/types.ts";

const conv: ConverterSettings = {
  targets: { image: "webp", video: "mp4", audio: "flac" },
  options: { image: { quality: 70 }, audio: { bitrate: 320 }, gif: { fps: 10 } },
  dest_mode: "next",
  dest: null,
};

test("targets per kind", () => {
  assert.ok(allowedFor("video", "gif_anim"));
  assert.ok(allowedFor("video", "mp3"));          // extract audio
  assert.ok(!allowedFor("image", "mp4"));
  assert.ok(!allowedFor("audio", "png"));
  assert.ok(!allowedFor("unknown", "png"));
  assert.equal(targetGroup("dnxhr_hq"), "video");
  assert.equal(targetGroup("gif_anim"), "gif");
  assert.equal(targetGroup("gif"), "image");
  assert.equal(targetGroup("exe"), null);
  assert.deepEqual(TARGETS.image[0].choices.map((c) => c.id), ["png", "jpg", "webp", "avif", "gif", "bmp", "tiff"]);
});

test("effectiveTarget: own override, batch choice, default", () => {
  assert.equal(effectiveTarget("image", conv), "webp");
  assert.equal(effectiveTarget("image", conv, { target: "png" }), "png");
  assert.equal(effectiveTarget("image", conv, { target: "mp4" }), "webp");     // not allowed: ignored
  assert.equal(effectiveTarget("audio", { ...conv, targets: {} }), "mp3");
  assert.equal(effectiveTarget("video", { ...conv, targets: { video: "png" } }), "mp4");
  assert.equal(effectiveTarget("unknown", conv), null);
});

test("options: batch per group, file's own on top, only for their group", () => {
  assert.deepEqual(effectiveOptions("jpg", conv), { quality: 70 });
  assert.deepEqual(effectiveOptions("jpg", conv, { options: { quality: 95 }, group: "image" }), { quality: 95 });
  assert.deepEqual(effectiveOptions("gif_anim", conv), { fps: 10 });
  assert.deepEqual(effectiveOptions("mp4", conv), {});
  const own = { target: "png", options: { quality: 10 } };
  assert.equal(ownOptions("png", own), own);
  assert.equal(ownOptions("mp4", own), undefined);                              // picture options, video target
  assert.equal(ownOptions("mp4", { options: { quality: 10 }, group: "image" }), undefined);
  assert.equal(ownOptions("jpg", { options: { quality: 10 }, group: "image" })?.options?.quality, 10);
  assert.equal(ownOptions("jpg", { target: "jpg" }), undefined);
});

test("fitOptions drops a bitrate the target doesn't offer", () => {
  assert.equal(fitOptions("mp3", { bitrate: 320 }).bitrate, 320);
  assert.equal(fitOptions("opus", { bitrate: 320 }).bitrate, null);
  assert.equal(fitOptions("opus", { bitrate: 96 }).bitrate, 96);
  assert.equal(fitOptions("png", { bitrate: 320 }).bitrate, 320);              // not audio: untouched
});

test("kinds and groups in use", () => {
  assert.deepEqual(kindsIn([{ kind: "image" }, { kind: "video" }, { kind: "image" }, { kind: "unknown" }]),
                   [{ kind: "video", count: 1 }, { kind: "image", count: 2 }]);
  assert.deepEqual(groupsInUse(["png", "mp4", "gif_anim", "mp3", "jpg"]), ["video", "gif", "image", "audio"]);
  assert.deepEqual(groupsInUse([]), []);
});

test("badge colours", () => {
  assert.equal(badgeClass("remux", true), "ok");
  assert.equal(badgeClass("copy", true), "ok");
  assert.equal(badgeClass("partial", true), "mid");
  assert.equal(badgeClass("encode", true), "enc");
  assert.equal(badgeClass("image", true), "enc");
  assert.equal(badgeClass("remux", false), "bad");
});

function info(p: Partial<MediaInfo>): MediaInfo {
  return {
    name: "x", ext: "mkv", size: 1, container: "", kind: "video", duration: 83, video: null, audio: [], subtitles: [],
    cover: null, animated: false, frames: null, alpha: false, tile_grid: false, svg: false, tags: {}, ...p,
  };
}

test("describe a file in one line", () => {
  const v = { index: 0, codec: "h264", width: 1280, height: 720, pix_fmt: "yuv420p", fps: 30 };
  const a = { index: 1, codec: "aac", channels: 2, sample_rate: 48000, bit_rate: null };
  assert.equal(describe(info({ video: v, audio: [a] })), "H.264 + AAC · 1280×720 · 30 fps · 1:23");
  assert.equal(describe(info({ video: v, audio: [] , subtitles: [{ index: 2, codec: "subrip" }] })),
               "H.264 (no sound) · 1280×720 · 30 fps · 1:23 · 1 subtitle");
  assert.equal(describe(info({ kind: "image", ext: "png", duration: null, alpha: true,
                               video: { ...v, codec: "png", pix_fmt: "rgba" } })), "PNG 1280×720 · transparent");
  assert.equal(describe(info({ kind: "image", ext: "heic", duration: null, tile_grid: true,
                               video: { ...v, codec: "hevc" } })), "HEIC 1280×720 · tiled (iPhone)");
  assert.equal(describe(info({ kind: "audio", duration: 200, audio: [{ ...a, codec: "flac", sample_rate: 44100 }],
                               cover: { index: 1, codec: "mjpeg" }, tags: { title: "Song" } })),
               "FLAC · 44.1 kHz · 3:20 · cover art · “Song”");
  assert.equal(describe(null), "");
});
