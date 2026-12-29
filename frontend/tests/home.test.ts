// The Home screen's smart box routing (frontend/src/homeLogic.ts).
// Run: node --test frontend/tests/home.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { againLabel, classifyPaste, countLabel, editAgain, recentLine, routeFiles, timeAgo, toolTab } from "../src/homeLogic.ts";

test("a link to one of the five tested sites goes to the Downloader", () => {
  for (const u of ["https://www.youtube.com/watch?v=abc", "https://youtu.be/abc", "https://www.twitch.tv/videos/1",
                   "https://www.tiktok.com/@a/video/1", "https://x.com/a/status/1", "https://www.instagram.com/reel/abc/"]) {
    assert.equal(classifyPaste(u).kind, "video", u);
  }
  assert.deepEqual(classifyPaste("  https://youtu.be/abc \n"), { kind: "video", url: "https://youtu.be/abc", platform: "YouTube" });
});

test("any other web page is offered to the Image Ripper; a bare site name counts", () => {
  assert.deepEqual(classifyPaste("https://example.org/about"), { kind: "page", url: "https://example.org/about" });
  assert.deepEqual(classifyPaste("example.org"), { kind: "page", url: "https://example.org" });
  assert.deepEqual(classifyPaste("www.example.co.uk/path?q=1"), { kind: "page", url: "https://www.example.co.uk/path?q=1" });
});

test("several links become a Downloader list", () => {
  const r = classifyPaste("https://youtu.be/a\nhttps://x.com/b/status/2\nhttps://youtu.be/a");
  assert.deepEqual(r, { kind: "links", urls: ["https://youtu.be/a", "https://x.com/b/status/2"] });
});

test("links from other sites: one is a web page for the Website Ripper, a list of only those opens nothing", () => {
  const bili = "https://www.bilibili.com/video/BV13x41117TL";
  assert.deepEqual(classifyPaste(bili), { kind: "page", url: bili });
  assert.deepEqual(classifyPaste(`${bili}\nhttps://vimeo.com/1`), { kind: "unsupported", urls: [bili, "https://vimeo.com/1"] });
  assert.equal(classifyPaste(`${bili}\nhttps://youtu.be/a`).kind, "links");      // mixed: the list marks the bad one
});

test("file paths (also in Explorer's Copy-as-path quotes) are recognised", () => {
  assert.deepEqual(classifyPaste('"D:\\Clips\\my clip.mp4"'), { kind: "paths", paths: ["D:\\Clips\\my clip.mp4"] });
  assert.deepEqual(classifyPaste("C:/a.png\r\nD:\\b.mp3"), { kind: "paths", paths: ["C:/a.png", "D:\\b.mp3"] });
  assert.equal(classifyPaste("\\\\server\\share\\a.mp4").kind, "unknown");      // UNC: not a local path
});

test("empty and nonsense input", () => {
  assert.equal(classifyPaste("   ").kind, "empty");
  assert.equal(classifyPaste("hello there").kind, "unknown");
  assert.equal(classifyPaste("javascript:alert(1)").kind, "unknown");
  assert.equal(classifyPaste("ftp://example.org/x").kind, "unknown");
});

const f = (id: string, kind: string, error: string | null = null) => ({ id, name: id, kind, error });

test("dropped videos ask Trim or Convert; pictures and audio go to the Converter", () => {
  assert.deepEqual(routeFiles([f("a", "image"), f("b", "audio")]), { kind: "converter", files: [f("a", "image"), f("b", "audio")] });
  const r = routeFiles([f("v", "video"), f("p", "image"), f("x", "unknown"), f("e", "video", "broken")]);
  assert.deepEqual(r, { kind: "choose", videos: [f("v", "video")], others: [f("p", "image")] });
  assert.deepEqual(routeFiles([f("x", "unknown")]), { kind: "none" });
  assert.deepEqual(routeFiles([]), { kind: "none" });
});

test("labels", () => {
  assert.equal(countLabel([f("a", "video")]), "1 video");
  assert.equal(countLabel([f("a", "image"), f("b", "image")]), "2 pictures");
  assert.equal(countLabel([f("a", "image"), f("b", "audio")]), "2 files");
  const row = { url: "https://x", path: null, exists: false, status: "done" as const };
  assert.equal(againLabel({ ...row, tool: "converter" }), "Convert again");
  assert.equal(againLabel({ ...row, tool: "ripper" }), "Scan again");
  assert.equal(againLabel({ ...row, tool: "trimmer" }), "Trim again");
  assert.equal(againLabel({ ...row, tool: "downloader" }), "Trim again");
  assert.equal(toolTab({ tool: "ripper" }), "ripper");
});

test("time ago and the recent line", () => {
  const now = 1_800_000_000;
  assert.equal(timeAgo(now - 10, now), "just now");
  assert.equal(timeAgo(now - 300, now), "5 min ago");
  assert.equal(timeAgo(now - 3 * 3600, now), "3 h ago");
  assert.equal(timeAgo(now - 30 * 3600, now), "yesterday");
  assert.equal(timeAgo(now - 4 * 86400, now), "4 days ago");
  assert.equal(timeAgo(null, now), "");
  const base = { preset: null, created: now - 60, finished: now - 60, options: {} };
  assert.equal(recentLine({ ...base, tool: "downloader", status: "done" }, now), "Downloaded · 1 min ago");
  assert.equal(recentLine({ ...base, tool: "converter", status: "error" }, now), "Failed · 1 min ago");
  assert.equal(recentLine({ ...base, tool: "ripper", status: "done", options: { count: 5 } }, now), "5 images saved · 1 min ago");
});

test("Touch Up rows offer only what can be opened", () => {
  const t = { tool: "touchup" as const, status: "done" as const, path: "D:\\a (edited).png", exists: true };
  assert.equal(editAgain({ ...t, url: "D:\\a.jpg" }), "original");
  assert.equal(againLabel({ ...t, url: "D:\\a.jpg" }), "Edit again");
  // a pasted picture has no original: its saved result, under a name that says so
  assert.equal(editAgain({ ...t, url: "" }), "saved");
  assert.equal(againLabel({ ...t, url: "" }), "Edit saved picture");
  // ...and nothing at all when that is gone too, or was never saved
  assert.equal(againLabel({ ...t, url: "", exists: false }), null);
  assert.equal(againLabel({ ...t, url: "", status: "error", path: null, exists: false }), null);
});
