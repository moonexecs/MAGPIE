import assert from "node:assert/strict";
import { test } from "node:test";
import { centredCrop, dragCrop } from "../src/convertLogic.ts";
import { nameTemplate, withoutExtension } from "../src/util.ts";
import { draggedLink, pictureLinks } from "../src/webDrop.ts";

test("a Google Images result gives the full picture first, its small copy last", () => {
  const link = draggedLink("https://www.google.com/imgres?imgurl=https%3A%2F%2Fsite.com%2Fcat.jpg&imgrefurl=x\r\n");
  assert.deepEqual(pictureLinks(link, "https://encrypted-tbn0.gstatic.com/images?q=1"),
    { strong: ["https://site.com/cat.jpg"], weak: ["https://encrypted-tbn0.gstatic.com/images?q=1"] });
});

test("a Discord picture's link keeps its signature; scripts and files are never links", () => {
  const d = "https://cdn.discordapp.com/attachments/1/2/shot.png?ex=ab&is=cd&hm=ef";
  assert.deepEqual(pictureLinks(draggedLink(d), null).strong, [d]);
  assert.equal(draggedLink("file:///C:/x.png\njavascript:alert(1)"), null);
  assert.deepEqual(pictureLinks(null, "data:image/png;base64,AA"), { strong: [], weak: [] });
});

test("typed names: the extension goes, braces are plain text, nothing typed = automatic", () => {
  assert.equal(withoutExtension("My clip v1.2.mp4"), "My clip v1.2");
  assert.equal(nameTemplate("a {b}: c.MP4"), "a {{b}} c.{ext}");
  assert.equal(nameTemplate("  "), null);
});

test("crop: stays inside the picture and keeps its shape", () => {
  assert.deepEqual(centredCrop(0.5), { x: 0.25, y: 0, w: 0.5, h: 1 });
  const c = dragCrop({ x: 0.5, y: 0.5, w: 0.2, h: 0.2 }, "se", 0.9, 0.1, 1);
  assert.ok(Math.abs(c.w - 0.5) < 1e-9 && Math.abs(c.h - 0.5) < 1e-9);
  assert.deepEqual(dragCrop({ x: 0.1, y: 0.1, w: 0.5, h: 0.5 }, "move", 9, -9, null), { x: 0.5, y: 0, w: 0.5, h: 0.5 });
});
