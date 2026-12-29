// Touch Up's colour picker without its screen (frontend/src/colorLogic.ts).
// Run: node --test frontend/tests/color.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { hexToHsv, hsvToHex, hueKey, MAX_RECENT, parseHex, squareKey, withRecent } from "../src/colorLogic.ts";

test("hex box: what counts as a colour", () => {
  assert.equal(parseHex("#FF8800"), "#ff8800");
  assert.equal(parseHex(" ff8800 "), "#ff8800");
  assert.equal(parseHex("#f80"), "#ff8800");
  for (const bad of ["", "#", "#ff88", "red", "#ff880", "#gg0000", "#ff880000"]) assert.equal(parseHex(bad), null, bad);
});

test("every colour comes back exactly (the picker follows its value, so a miss would never settle)", () => {
  for (let n = 0; n < 1 << 24; n += 211) {
    const hex = "#" + n.toString(16).padStart(6, "0");
    if (hsvToHex(hexToHsv(hex, { h: 123, s: 0.4, v: 1 })) !== hex) assert.fail(`${hex} -> ${hsvToHex(hexToHsv(hex))}`);
  }
  assert.deepEqual(hexToHsv("#ff0000"), { h: 0, s: 1, v: 1 });
  assert.deepEqual(hexToHsv("#0000ff"), { h: 240, s: 1, v: 1 });
  assert.equal(hsvToHex({ h: 360, s: 1, v: 1 }), "#ff0000");
});

test("grey and black keep the hue the picker had", () => {
  assert.deepEqual(hexToHsv("#808080", { h: 200, s: 1, v: 1 }), { h: 200, s: 0, v: 128 / 255 });
  assert.deepEqual(hexToHsv("#000000", { h: 200, s: 0.7, v: 1 }), { h: 200, s: 0.7, v: 0 });
});

test("arrow keys: square and hue strip, Shift in bigger steps, never past the edge", () => {
  const c = { h: 10, s: 0.5, v: 0.5 };
  assert.equal(squareKey(c, "ArrowRight", false)!.s, 0.51);
  assert.equal(squareKey(c, "ArrowUp", true)!.v, 0.6);
  assert.equal(squareKey({ ...c, s: 0 }, "ArrowLeft", true)!.s, 0);
  assert.equal(squareKey(c, "b", false), null);
  assert.equal(hueKey(c, "ArrowDown", false)!.h, 11);
  assert.equal(hueKey(c, "ArrowUp", true)!.h, 0);
  assert.equal(hueKey(c, "End", false)!.h, 360);
  assert.equal(hueKey(c, "Tab", false), null);
});

test("recent colours: newest first, each once, a limited number", () => {
  assert.deepEqual(withRecent(["#111111", "#222222"], "#222222"), ["#222222", "#111111"]);
  const same = ["#111111"];
  assert.equal(withRecent(same, "#111111"), same);
  assert.equal(withRecent(same, "nope"), same);
  let l: string[] = [];
  for (let i = 0; i < 20; i++) l = withRecent(l, "#0000" + (10 + i));
  assert.equal(l.length, MAX_RECENT);
  assert.equal(l[0], "#000029");
});
