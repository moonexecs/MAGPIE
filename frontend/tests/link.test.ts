// Which links the Downloader takes (frontend/src/linkLogic.ts).
// Run: node --test frontend/tests/link.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { barText, isUnsupported, linkBadge, pastedRows, UNSUPPORTED_MESSAGE } from "../src/linkLogic.ts";
import { splitUrls } from "../src/util.ts";

const BILI = "https://www.bilibili.com/video/BV13x41117TL";

test("the five sites are fine, any other web link is not", () => {
  for (const u of ["https://www.youtube.com/watch?v=a", "https://youtu.be/a", "https://m.youtube.com/watch?v=a",
                   "https://clips.twitch.tv/a", "https://vm.tiktok.com/a/", "https://x.com/a/status/1",
                   "https://mobile.twitter.com/a/status/1", "https://www.instagram.com/reel/a/", "HTTPS://YOUTU.BE/a"]) {
    assert.equal(isUnsupported(u), false, u);
  }
  for (const u of [BILI, "https://b23.tv/a", "https://vimeo.com/1", "https://youtube.com.evil.example/watch",
                   "https://notyoutube.com/a", "https://youtube.com@vimeo.com/1", "http://127.0.0.1/a.mp4"]) {
    assert.equal(isUnsupported(u), true, u);
  }
  // Not a link at all: that has its own message.
  for (const u of ["", "hello", "file:///C:/a.mp4", "D:\\a.mp4"]) assert.equal(isUnsupported(u), false, u);
});

test("a mixed list: the unsupported link is marked and can't be ticked, the rest are read", () => {
  const rows = pastedRows(["https://youtu.be/a", BILI, "https://x.com/b/status/2"]);
  assert.deepEqual(rows.map((r) => [r.index, r.status, r.selectable, r.platform]),
                   [[1, "pending", true, "youtube"], [2, "unsupported", false, "other"], [3, "pending", true, "x"]]);
  assert.match(rows[1].note, /can't download from this site yet/);
  assert.equal(rows[1].detail, UNSUPPORTED_MESSAGE);
  assert.equal(rows[0].note, "");
});

test("the paste box's badge", () => {
  assert.equal(linkBadge(["https://youtu.be/a"], "").label, "YouTube");
  assert.equal(linkBadge([BILI], BILI).id, "unsupported");
  assert.equal(linkBadge([BILI, "https://youtu.be/a"], "").label, "2 links");
  assert.equal(linkBadge([], "").label, "Link");
  assert.equal(linkBadge([], "hello").label, "Link");
});

test("the link bar shows links that arrive another way, and reads back the same", () => {
  assert.equal(barText(["https://youtu.be/a"]), "https://youtu.be/a");
  assert.equal(barText([" https://youtu.be/a \n"]), "https://youtu.be/a");
  assert.equal(barText([]), "");
  const list = ["https://youtu.be/a", BILI, "https://x.com/b/status/2"];
  assert.deepEqual(splitUrls(barText(list)), list);
  assert.equal(linkBadge(splitUrls(barText(list)), barText(list)).label, "3 links");
});
