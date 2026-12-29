// The export choices (frontend/src/exportLogic.ts). Run: node --test frontend/tests/export.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  DOWNLOADER_CARDS, TRIMMER_CARDS, downloaderChoice, fitSummary, formatPatch, qualityPatch, trimCard, trimPatch,
  trimPresetFor,
} from "../src/exportLogic.ts";

const catalog = {
  purposes: [
    { id: "watch", label: "Watch", hint: "", presets: ["h264"], default_quality: "best" },
    { id: "discord", label: "Discord ready", hint: "", presets: ["fit"], default_quality: "1080" },
    { id: "audio", label: "Audio only", hint: "", presets: ["wav", "mp3", "m4a"], default_quality: "best" },
    { id: "custom", label: "Custom export…", hint: "", presets: ["h264_pcm", "dnxhr_sq", "dnxhr_hq", "original"], default_quality: "1080" },
  ],
} as never;

const settings = (s: Record<string, unknown>) => ({
  purpose: "watch", quality: "1080", audio_preset: "mp3", discord_mb: 25, custom_preset: "dnxhr_sq", custom_quality: "",
  ...s,
}) as never;

const trimPresets = [
  { id: "fit", group: "discord" }, { id: "fast_1080", group: "fast" }, { id: "fast_720", group: "fast" },
  { id: "hq", group: "hq" }, { id: "mp3", group: "audio" }, { id: "wav", group: "audio" }, { id: "m4a", group: "audio" },
  { id: "original", group: "original" }, { id: "h264_pcm", group: "custom" }, { id: "dnxhr_hq", group: "custom" },
] as never;

test("the Downloader's cards are the server's purposes, Resolve tucked into Custom export", () => {
  assert.deepEqual(DOWNLOADER_CARDS.map((c) => c.id), ["watch", "discord", "audio", "custom"]);
  assert.equal(DOWNLOADER_CARDS.some((c) => /resolve/i.test(c.title)), false);
  assert.deepEqual(TRIMMER_CARDS.map((c) => c.id), ["original", "discord", "fast", "hq", "audio", "custom"]);
});

test("each card means one preset, quality and size", () => {
  assert.deepEqual(downloaderChoice(settings({}), catalog), { purpose: "watch", preset: "h264", quality: "1080", sizeMb: 25 });
  assert.deepEqual(downloaderChoice(settings({ purpose: "discord" }), catalog),
                   { purpose: "discord", preset: "fit", quality: "1080", sizeMb: 25 });
  assert.equal(downloaderChoice(settings({ purpose: "audio" }), catalog).preset, "mp3");
  const c = downloaderChoice(settings({ purpose: "custom" }), catalog);
  assert.equal(c.preset, "dnxhr_sq");
  assert.equal(c.quality, "1080");                                       // Custom export's default
  // an unknown stored value falls back to the card's first format
  assert.equal(downloaderChoice(settings({ purpose: "custom", custom_preset: "h264" }), catalog).preset, "h264_pcm");
  assert.equal(downloaderChoice(settings({ purpose: "resolve" }), catalog).purpose, "watch");
});

test("picking a format or quality changes only that card's setting", () => {
  assert.deepEqual(formatPatch("audio", "wav"), { audio_preset: "wav" });
  assert.deepEqual(formatPatch("custom", "original"), { custom_preset: "original" });
  assert.deepEqual(formatPatch("watch", "h264"), {});
  assert.deepEqual(qualityPatch("custom", "720"), { custom_quality: "720" });
  assert.deepEqual(qualityPatch("watch", "720"), { quality: "720" });
});

test("the Discord-ready estimate line, and the can't-fit warning", () => {
  const mb = (n: number) => `${(n / 1e6).toFixed(1)} MB`;
  assert.deepEqual(fitSummary(null, 10, mb), { ok: true, text: "Up to 10 MB per file" });
  const ok = { ok: true, target_bytes: 9_500_000, limit_bytes: 10_000_000, reason: "720p60 at 2.4 Mb/s to fit 10 MB." };
  const one = fitSummary([ok], 10, mb);
  assert.equal(one.ok, true);
  assert.match(one.text, /^About 9\.2 MB \(under 10 MB\) · 720p60/);
  assert.match(fitSummary([ok, ok], 10, mb).text, /for 2 files \(each under 10 MB\)/);
  const bad = { ok: false, target_bytes: 0, limit_bytes: 10_000_000, error: "Cut it to about 4 min 05 s or less." };
  assert.deepEqual(fitSummary([ok, bad], 10, mb), { ok: false, text: "Cut it to about 4 min 05 s or less." });
});

test("Trimmer cards remember their own format", () => {
  const ts = { preset: "fit", fast: "fast_720", audio: "wav", more: "dnxhr_hq" } as never;
  assert.equal(trimCard("fast_720", trimPresets), "fast");
  assert.equal(trimCard("m4a", trimPresets), "audio");
  assert.equal(trimCard("h264_pcm", trimPresets), "custom");
  assert.deepEqual(["original", "discord", "fast", "hq", "audio", "custom"].map((c) => trimPresetFor(c, ts)),
                   ["original", "fit", "fast_720", "hq", "wav", "dnxhr_hq"]);
  assert.deepEqual(trimPatch("m4a", trimPresets), { preset: "m4a", audio: "m4a" });
  assert.deepEqual(trimPatch("fast_1080", trimPresets), { preset: "fast_1080", fast: "fast_1080" });
  assert.deepEqual(trimPatch("h264_pcm", trimPresets), { preset: "h264_pcm", more: "h264_pcm" });
  assert.deepEqual(trimPatch("hq", trimPresets), { preset: "hq" });
});
