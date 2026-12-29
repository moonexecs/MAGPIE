// Design Ripper logic (frontend/src/designLogic.ts).
// Run: node --test frontend/tests/design.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  breakpointLabel, contrast, contrastLabel, fallbackFor, previewColors, previewFamily, readableOn, rolesLabel,
  safePreviewCss, shareLabel, sheetLayout, sizeLabel, splitPalette, thinReport, toggleFormat, usesLabel,
  variableLabel, weightName, weightsLabel,
} from "../src/designLogic.ts";

const col = (hex: string, over: Record<string, unknown> = {}) => ({
  hex, rgb: "rgb(0 0 0)", hsl: "hsl(0 0% 0%)", alpha: 1, role: "other", share: null, count: 1, uses: [], where: [],
  vars: [], sources: ["css"], label: "#000000", main: true, in_use: true, ...over,
}) as never;

test("export formats keep their order", () => {
  assert.deepEqual(toggleFormat(["json", "ase"], "css"), ["ase", "css", "json"]);
  assert.deepEqual(toggleFormat(["ase", "css"], "ase"), ["css"]);
});

test("palette groups", () => {
  const p = splitPalette([col("#111111"), col("#222222", { main: false }), col("#333333", { in_use: false, main: false })]);
  assert.deepEqual([p.main.length, p.more.length, p.cssOnly.length], [1, 1, 1]);
});

test("share and use labels", () => {
  assert.equal(shareLabel({ share: 0.384, count: 3, in_use: true, uses: [] }, true), "38 % of the page");
  assert.equal(shareLabel({ share: 0.004, count: 3, in_use: true, uses: [] }, true), "under 1 % of the page");
  assert.equal(shareLabel({ share: null, count: 3, in_use: true, uses: ["text"] }), "found in CSS 3×");
  assert.equal(shareLabel({ share: null, count: 3, in_use: true, uses: ["text"] }, true), "used for text");
  assert.equal(shareLabel({ share: null, count: 3, in_use: true, uses: ["border"] }, true), "on the page");
  assert.equal(shareLabel({ share: null, count: 1, in_use: false, uses: [] }, true), "only in the CSS");
  assert.equal(usesLabel({ uses: ["background", "fill"], where: ["body", "buttons", "links"] }), "backgrounds, icons · buttons, links");
  assert.equal(usesLabel({ uses: [], where: [] }), "");
});

test("WCAG contrast as the backend computes it", () => {
  assert.equal(contrast("#777777", "#ffffff").toFixed(2), "4.48");
  assert.equal(contrast("#000000", "#ffffff"), 21);
  assert.equal(readableOn("#1e6fd9"), "#ffffff");
  assert.equal(readableOn("#fdfbf7"), "#000000");
  assert.equal(contrastLabel({ ratio: 16.5 }), "16.5:1");
  assert.equal(contrastLabel({ ratio: 4.478 }), "4.48:1");
});

test("preview colours: main text and accent on the background, plus the other-mode strip", () => {
  const p = previewColors([col("#fdfbf7", { role: "background" }), col("#1a1a2e", { role: "text" }),
                           col("#1e6fd9", { role: "accent" }), col("#0b0b10", { role: "surface" })]);
  assert.equal(p.bg, "#fdfbf7");
  assert.equal(p.text, "#1a1a2e");
  assert.equal(p.accent, "#1e6fd9");
  assert.ok(p.alt && p.alt.bg === "#0b0b10" && p.alt.text === "#fdfbf7");
  const none = previewColors([]);
  assert.equal(none.bg, "#ffffff");
  assert.equal(none.text, "#000000");
  assert.equal(none.alt, null);
});

test("weights, variable fonts, roles, sizes", () => {
  assert.equal(weightName(800), "Extra Bold");
  assert.equal(weightName(450), "Medium");
  assert.equal(weightsLabel([700, 400, 700]), "Regular (400), Bold (700)");
  assert.equal(variableLabel({ variable: [300, 800], used_weights: [800] }), "variable 300–800, used at 800");
  assert.equal(variableLabel({ variable: null, used_weights: [] }), "");
  assert.equal(rolesLabel(["h1", "h2", "h3", "h5", "body", "link"]), "h1–h3, h5, body, links");
  assert.equal(sizeLabel({ size_px: 48, size_rem: 3, size_guessed: false }), "48 px · 3 rem");
  assert.equal(sizeLabel({ size_px: 16, size_rem: 1, size_guessed: true }), "16 px · 1 rem (browser default)");
  assert.equal(fallbackFor("serif"), "serif");
  assert.equal(fallbackFor("", ["font_0", "Georgia", "serif"]), "serif");
  assert.equal(fallbackFor("handwriting"), "cursive");
  assert.equal(previewFamily("ab_c-1/\"x"), "magpie-preview-abc-1x");
});

test("only plain CSS values are drawn as previews", () => {
  assert.equal(safePreviewCss("0 2px 8px rgba(0, 0, 0, .15)"), "0 2px 8px rgba(0, 0, 0, .15)");
  assert.equal(safePreviewCss("linear-gradient(135deg, #1e6fd9 0%, #8a2be2 100%)"), "linear-gradient(135deg, #1e6fd9 0%, #8a2be2 100%)");
  for (const bad of ["url(https://x.org/a.png)", "linear-gradient(red, blue), URL( x )", "red; background: blue",
                     "a{}", "javascript:alert(1)", "image-set('a.png' 1x)", "x".repeat(401), "", "red /* x */"]) {
    assert.equal(safePreviewCss(bad), null, bad);
  }
  assert.equal(breakpointLabel({ kind: "min", px: 768 }), "from 768 px");
  assert.equal(breakpointLabel({ kind: "max", px: 480 }), "up to 480 px");
});

test("palette.png layout", () => {
  const one = sheetLayout([col("#1e6fd9", { label: "#ffffff", role: "accent" })], "Fixture Studio");
  assert.equal(one.tiles.length, 1);
  assert.equal(one.tiles[0].hex, "#1E6FD9");
  assert.equal(one.tiles[0].role, "Accent");
  assert.equal(one.width, 32 * 2 + 180);
  const many = sheetLayout(Array.from({ length: 13 }, (_, i) => col(`#0000${(i + 16).toString(16)}`)), "x");
  assert.equal(many.tiles.length, 13);
  assert.equal(new Set(many.tiles.map((t) => t.y)).size, 3);                   // 6 + 6 + 1
  assert.ok(many.tiles.every((t) => t.x + t.w <= many.width && t.y + t.h <= many.height));
  assert.equal(sheetLayout(Array.from({ length: 80 }, () => col("#000000")), "x").tiles.length, 48);
});

test("thin quick reports push Deep scan", () => {
  assert.equal(thinReport({ modes: ["quick"] }, 1, 5), true);
  assert.equal(thinReport({ modes: ["quick"] }, 8, 5), false);
  assert.equal(thinReport({ modes: ["quick", "deep"] }, 1, 0), false);
});
