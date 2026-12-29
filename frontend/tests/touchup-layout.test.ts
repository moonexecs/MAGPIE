// Touch Up's layout (frontend/src/touchupTools.ts): every tool has its place, every old
// function is still reachable, and the panel only shows what's needed.
// Run: node --test frontend/tests/touchup-layout.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  hintFor, keepsKey, LASSOS, MAX_BRUSH, menuNote, MENUS, moveFocus, nextBrushSize, PANEL_TITLES, panelTitle, sectionsFor, showsColour, SLOTS, STROKES, toolForKey, TOOLS, toolTip,
  type MenuPanel, type Section, type Tool,
} from "../src/touchupTools.ts";
import { fitView } from "../src/touchupLogic.ts";

const ALL = Object.keys(TOOLS) as Tool[];
const items = MENUS.flatMap((m) => m.items);

test("every tool is in the strip exactly once, the lassos share a slot", () => {
  assert.deepEqual(SLOTS.flat().sort(), [...ALL].sort());
  assert.deepEqual(SLOTS.filter((s) => s.length > 1), [LASSOS]);
  assert.ok(SLOTS.some((s) => s.length === 1 && s[0] === "background"), "Remove background has its own icon");
  for (const t of ALL) assert.match(toolTip(t), new RegExp(`^${TOOLS[t].label} \\(${TOOLS[t].key}\\): `));
});

test("everything Touch Up could do before is still reachable", () => {
  const actions = items.map((i) => i.action).filter(Boolean);
  for (const a of ["rotate_left", "rotate_right", "flip_h", "flip_v", "trim", "invert", "greyscale"]) assert.ok(actions.includes(a as never), a);
  const reach = new Set<Section>(items.filter((i) => i.panel).map((i) => i.panel!));
  for (const t of ALL) for (const sel of [false, true]) sectionsFor(t, null, sel, 0).forEach((s) => reach.add(s));
  for (const s of ["background", "edges", "selection", "crop", "resize", "rotate", "canvas", "fill", "replace", "hsb", "steps", "outline", "shadow"]) {
    assert.ok(reach.has(s as Section), s);
  }
  // each menu item does exactly one thing
  for (const i of items) assert.equal([i.panel, i.action, i.tool].filter(Boolean).length, 1, i.label);
});

test("menus: Image, Adjust, Effects hold what the spec says", () => {
  const panels = (id: string) => MENUS.find((m) => m.id === id)!.items.map((i) => i.panel ?? i.action ?? i.tool);
  assert.deepEqual(MENUS.map((m) => m.label), ["Image", "Adjust", "Effects"]);
  assert.deepEqual(panels("image"), ["open", "add", "resize", "crop", "trim", "rotate_left", "rotate_right", "rotate", "flip_h", "flip_v", "canvas"]);
  assert.deepEqual(panels("adjust"), ["fill", "replace", "hsb", "invert", "greyscale", "steps"]);
  assert.deepEqual(panels("effects"), ["outline", "shadow"]);
  // the Image menu changes the whole picture and says so; the other two work on one layer
  for (const i of MENUS[0].items) assert.match(i.label, /picture|Trim/i, i.label);
  assert.match(menuNote("image", "logo"), /all layers/);
  assert.match(menuNote("adjust", "logo"), /Only “logo”/);
});

test("the panel shows only what's needed", () => {
  assert.deepEqual(sectionsFor("crop", null, false, 3), ["crop"]);
  assert.deepEqual(sectionsFor("crop", null, true, 3), ["crop"]);
  assert.deepEqual(sectionsFor("background", null, false, 0), ["background", "edges"]);
  assert.deepEqual(sectionsFor("hand", null, false, 0), ["start"]);
  assert.deepEqual(sectionsFor("move", null, true, 3), ["layer"]);          // moving is about the layer, not the selection
  // a selection takes over for the tools that make one, and for the Hand
  for (const t of ["hand", "pen", ...LASSOS] as Tool[]) assert.deepEqual(sectionsFor(t, null, true, 0), ["selection"]);
  // the Brush has no Properties of its own (options row + Colour panel), only what it needs to say
  assert.deepEqual(sectionsFor("brush", null, false, 0), []);
  assert.deepEqual(sectionsFor("brush", null, true, 2), ["limits", "baking"]);
  assert.deepEqual(sectionsFor("eraser", null, true, 2), ["limits", "edges"]);
  assert.deepEqual(sectionsFor("restore", null, false, 2), ["edges"]);
  assert.deepEqual(sectionsFor("eyedropper", null, true, 0), ["picked"]);
  // a menu item wins over the tool; colour panels list the steps once there are some
  assert.deepEqual(sectionsFor("crop", "fill", true, 0), ["fill"]);
  assert.deepEqual(sectionsFor("hand", "fill", true, 2), ["fill", "steps"]);
  assert.deepEqual(sectionsFor("hand", "resize", false, 2), ["resize"]);
  assert.deepEqual(sectionsFor("hand", "steps", false, 2), ["steps"]);
  assert.equal(panelTitle("hand", null, true), "Selection");
  assert.equal(panelTitle("brush", null, true), "Brush");
  for (const p of Object.keys(PANEL_TITLES) as MenuPanel[]) assert.equal(panelTitle("hand", p, true), PANEL_TITLES[p]);
});

test("letter keys: the old ones still work, L goes round the lassos", () => {
  const old: Record<string, Tool> = { h: "hand", w: "wand", b: "brush", e: "eraser", r: "restore", v: "move", i: "eyedropper", p: "pen", l: "lasso", m: "magnetic", c: "crop" };
  for (const [k, t] of Object.entries(old)) assert.equal(toolForKey(k, "hand"), t);
  assert.equal(toolForKey("G", "hand"), "background");
  assert.equal(toolForKey("l", "lasso"), "polygon");
  assert.equal(toolForKey("l", "polygon"), "magnetic");
  assert.equal(toolForKey("l", "magnetic"), "lasso");
  assert.equal(toolForKey("q", "hand"), null);
});

test("Brush, Eraser and Restore brush: three tools, each always visible in the strip", () => {
  assert.deepEqual(STROKES, { brush: "paint", eraser: "erase", restore: "restore" });
  for (const t of Object.keys(STROKES) as Tool[]) assert.ok(SLOTS.some((s) => s.length === 1 && s[0] === t), t);
  assert.equal(new Set(ALL.filter((t) => t !== "polygon").map((t) => TOOLS[t].key)).size, ALL.length - 1, "no shortcut twice");
});

test("the Colour panel shows for the tools that use the current colour", () => {
  for (const t of ALL) assert.equal(showsColour(t, null, null), t === "brush" || t === "eyedropper", t);
  assert.equal(showsColour("brush", "resize", null), false);             // a menu panel has the room
  assert.equal(showsColour("eyedropper", null, "paint"), true);
  assert.equal(showsColour("eyedropper", "fill", "fill"), false);        // picking for another colour box
});

test("[ and ] change the brush size in steps that suit it", () => {
  assert.equal(nextBrushSize(1, 1), 2);
  assert.equal(nextBrushSize(1, -1), 1);
  assert.equal(nextBrushSize(100, 1), 110);
  assert.equal(nextBrushSize(MAX_BRUSH, 1), MAX_BRUSH);
});

test("shortcuts work after moving a slider, never while typing", () => {
  assert.equal(keepsKey("INPUT", "text", "b"), true);
  assert.equal(keepsKey("input", "number", "1"), true);
  assert.equal(keepsKey("select", "", "b"), true);
  assert.equal(keepsKey("input", "range", "b"), false);
  assert.equal(keepsKey("input", "range", "ArrowLeft"), true);
  assert.equal(keepsKey("input", "checkbox", " "), true);
  assert.equal(keepsKey("input", "checkbox", "z"), false);
  assert.equal(keepsKey("button", "submit", "Enter"), true);
  assert.equal(keepsKey("button", "submit", "h"), false);
  assert.equal(keepsKey("body", "", " "), false);
});

test("arrow keys go round a strip or menu", () => {
  assert.equal(moveFocus(0, "ArrowDown", 3), 1);
  assert.equal(moveFocus(2, "ArrowDown", 3), 0);
  assert.equal(moveFocus(0, "ArrowUp", 3), 2);
  assert.equal(moveFocus(-1, "ArrowDown", 3), 0);
  assert.equal(moveFocus(-1, "ArrowUp", 3), 2);
  assert.equal(moveFocus(1, "Home", 3), 0);
  assert.equal(moveFocus(1, "End", 3), 2);
  assert.equal(moveFocus(1, "a", 3), null);
  assert.equal(moveFocus(0, "ArrowDown", 0), null);
});

test("every tool has a line of help, and it follows what you're doing", () => {
  const s = { drawing: false, closed: false, crop: null };
  for (const tool of ALL) assert.ok(hintFor({ ...s, tool }).length > 10, tool);
  assert.match(hintFor({ ...s, tool: "pen", drawing: true }), /Enter to close/);
  assert.match(hintFor({ ...s, tool: "pen", closed: true }), /Drag a point/);
  // each of the three brushes does one thing, and says so
  assert.match(hintFor({ ...s, tool: "brush" }), /^Drag to paint\. Alt\+click takes a colour/);
  assert.match(hintFor({ ...s, tool: "eraser" }), /^Drag to erase\. .*Restore brush \(R\)/);
  assert.match(hintFor({ ...s, tool: "restore" }), /bring the picture back/);
  for (const t of ["eraser", "restore"] as const) assert.doesNotMatch(hintFor({ ...s, tool: t }), /Alt/);
  assert.match(hintFor({ ...s, tool: "crop", crop: [0, 0, 5, 5] }), /Enter/);
});

test("fit: whole and centred, never enlarged, and nothing while the tab is hidden", () => {
  assert.deepEqual(fitView(1024, 524, 800, 400), { zoom: 1, pan: [112, 62] });
  assert.deepEqual(fitView(424, 1000, 800, 400), { zoom: 0.5, pan: [12, 400] });
  assert.equal(fitView(0, 0, 800, 400), null);
  assert.ok(fitView(10, 10, 800, 400)!.zoom > 0);
});
