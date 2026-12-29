// Touch Up's layout as data: the tools in the strip, the menus, the keys, and which
// sections the Properties panel shows. DOM-free, tested by frontend/tests/touchup-layout.test.ts.
//
// To add a tool (Phases 17/18): a TOOLS entry, a place in SLOTS, its TOOL_SECTIONS, an icon in
// components/touchup/TouchIcon.tsx, and what a click does in components/touchup/Viewport.tsx.

export type Tool = "hand" | "move" | "background" | "wand" | "brush" | "eraser" | "restore" | "eyedropper" | "pen" | "lasso" | "polygon" | "magnetic" | "crop";

export const TOOLS: Record<Tool, { label: string; key: string; about: string }> = {
  hand: { label: "Hand", key: "H", about: "drag to move around, scroll to zoom" },
  move: { label: "Move", key: "V", about: "move, resize or turn a layer" },
  background: { label: "Remove background", key: "G", about: "one click for a plain background" },
  wand: { label: "Magic wand", key: "W", about: "click a colour area to remove it" },
  brush: { label: "Brush", key: "B", about: "paint with the current colour" },
  eraser: { label: "Eraser", key: "E", about: "make parts transparent by hand" },
  restore: { label: "Restore brush", key: "R", about: "bring erased parts of the picture back" },
  pen: { label: "Pen", key: "P", about: "cut out along an exact line, with corners and curves" },
  lasso: { label: "Lasso", key: "L", about: "draw around something freehand" },
  polygon: { label: "Polygon lasso", key: "L", about: "click corner to corner around something" },
  magnetic: { label: "Magnetic lasso", key: "M", about: "the line snaps to the edge between your clicks" },
  crop: { label: "Crop", key: "C", about: "keep only the part inside a box" },
  eyedropper: { label: "Pick a colour", key: "I", about: "take a colour from the picture" },
};

/** The strip from top to bottom. A slot with several tools shows the one used last. */
export const SLOTS: Tool[][] = [
  ["hand"], ["move"], ["background"], ["wand"], ["brush"], ["eraser"], ["restore"], ["pen"], ["lasso", "polygon", "magnetic"], ["crop"], ["eyedropper"],
];
export const LASSOS: Tool[] = ["lasso", "polygon", "magnetic"];

/** The tools that work by drawing on the picture, and what each one does. */
export const STROKES: Partial<Record<Tool, "paint" | "erase" | "restore">> = { brush: "paint", eraser: "erase", restore: "restore" };

/** The Colour panel shows for the tools that use or make the current colour, unless a menu panel is open. */
export function showsColour(tool: Tool, panel: MenuPanel | null, pickingFor: string | null): boolean {
  if (tool === "eyedropper") return pickingFor === "paint" || (!pickingFor && !panel);
  return tool === "brush" && !panel;
}

/** The [ and ] keys: the next brush size, in steps that suit it. */
export const MAX_BRUSH = 500;
export function nextBrushSize(size: number, dir: 1 | -1): number {
  const step = Math.max(1, Math.round(size / 10));
  return Math.max(1, Math.min(MAX_BRUSH, size + dir * step));
}

/** The tooltip: name, shortcut, and what it does. */
export function toolTip(t: Tool): string {
  return `${TOOLS[t].label} (${TOOLS[t].key}): ${TOOLS[t].about}`;
}

/** The tool a letter key picks, or null. L again goes to the next lasso. */
export function toolForKey(key: string, current: Tool): Tool | null {
  const k = key.toLowerCase();
  if (k === "l" && LASSOS.includes(current)) return LASSOS[(LASSOS.indexOf(current) + 1) % LASSOS.length];
  return (Object.keys(TOOLS) as Tool[]).find((t) => TOOLS[t].key.toLowerCase() === k) ?? null;
}

/** Panels that a menu opens. They sit over the tool's own panel until closed or another tool is picked. */
export type MenuPanel = "resize" | "rotate" | "canvas" | "fill" | "replace" | "hsb" | "steps" | "outline" | "shadow";
/** Menu items that act at once. */
export type MenuAction = "open" | "add" | "rotate_left" | "rotate_right" | "flip_h" | "flip_v" | "trim" | "invert" | "greyscale";

export interface MenuItem {
  label: string;
  hint?: string;
  panel?: MenuPanel;
  action?: MenuAction;
  tool?: Tool;
  line?: boolean;           // a divider above it
}

export const MENUS: { id: string; label: string; items: MenuItem[] }[] = [
  { id: "image", label: "Image", items: [
    { label: "Open another picture…", action: "open", hint: "Ctrl+O" },
    { label: "Add a picture as a layer…", action: "add" },
    { label: "Resize picture…", panel: "resize", line: true },
    { label: "Crop picture", tool: "crop", hint: "C" },
    { label: "Trim transparent edges", action: "trim" },
    { label: "Rotate picture 90° left", action: "rotate_left", line: true },
    { label: "Rotate picture 90° right", action: "rotate_right" },
    { label: "Rotate picture by an angle…", panel: "rotate" },
    { label: "Flip picture horizontally", action: "flip_h", line: true },
    { label: "Flip picture vertically", action: "flip_v" },
    { label: "Place picture on a canvas…", panel: "canvas", line: true },
  ] },
  { id: "adjust", label: "Adjust", items: [
    { label: "Fill with one colour…", panel: "fill" },
    { label: "Replace a colour…", panel: "replace" },
    { label: "Hue, brightness, contrast…", panel: "hsb" },
    { label: "Invert", action: "invert", line: true },
    { label: "Greyscale", action: "greyscale" },
    { label: "Colour steps…", panel: "steps", line: true },
  ] },
  { id: "effects", label: "Effects", items: [
    { label: "Outline…", panel: "outline" },
    { label: "Drop shadow…", panel: "shadow" },
  ] },
];

/** What a menu works on, shown on top of it once there are layers. */
export function menuNote(id: string, layer: string): string {
  return id === "image" ? "Whole picture, all layers" : `Only “${layer}”`;
}

export const PANEL_TITLES: Record<MenuPanel, string> = {
  resize: "Resize picture", rotate: "Rotate picture", canvas: "Place on a canvas", fill: "Fill with one colour", replace: "Replace a colour",
  hsb: "Hue, brightness, contrast", steps: "Colour steps", outline: "Outline", shadow: "Drop shadow",
};

/** What the Properties panel is made of (components/touchup/Properties.tsx draws each one). */
export type Section = MenuPanel | "start" | "background" | "edges" | "cutout" | "selection" | "crop" | "limits" | "baking" | "picked" | "layer";

const TOOL_SECTIONS: Record<Tool, Section[]> = {
  hand: ["start"],
  move: ["layer"],
  background: ["background", "edges"],
  wand: ["edges"],
  brush: [],
  eraser: ["edges"],
  restore: ["edges"],
  pen: ["cutout", "edges"],
  lasso: ["cutout", "edges"],
  polygon: ["cutout", "edges"],
  magnetic: ["cutout", "edges"],
  crop: ["crop"],
  eyedropper: ["picked"],
};
const COLOUR_PANELS: MenuPanel[] = ["fill", "replace", "hsb"];

/** The sections on screen, top to bottom: an open menu panel wins; else the tool's own. None = no Properties
 *  box (the Brush: its options are in the options row, its colour in the Colour panel). */
export function sectionsFor(tool: Tool, panel: MenuPanel | null, hasSelection: boolean, steps: number): Section[] {
  if (panel) return COLOUR_PANELS.includes(panel) && steps > 0 ? [panel, "steps"] : [panel];
  if (hasSelection && (tool === "hand" || tool === "pen" || LASSOS.includes(tool))) return ["selection"];
  const own = [...TOOL_SECTIONS[tool]];
  if (tool === "brush" && steps > 0) own.unshift("baking");
  if (STROKES[tool] && hasSelection) own.unshift("limits");
  return own;
}

/** The panel's title. */
export function panelTitle(tool: Tool, panel: MenuPanel | null, hasSelection: boolean): string {
  if (panel) return PANEL_TITLES[panel];
  if (sectionsFor(tool, null, hasSelection, 0)[0] === "selection") return "Selection";
  return tool === "hand" ? "What do you want to do?" : TOOLS[tool].label;
}

export interface HintState {
  tool: Tool;
  drawing: boolean;                  // a path has been started
  closed: boolean;                   // its points can still be moved
  crop: [number, number, number, number] | null;
}

/** One line of help for the tool, in the options row. */
export function hintFor(s: HintState): string {
  const move = s.closed && !s.drawing ? " Drag a point to move it." : "";
  switch (s.tool) {
    case "hand": return "Drag to move, scroll to zoom. Hold Space to move with any tool.";
    case "move": return "Drag to move, corners to resize from the middle, the round handle to turn. Click another layer to pick it. Arrow keys nudge.";
    case "background": return "Removes a plain background. For photos, cut out by hand with the Pen or a lasso.";
    case "wand": return "Click an area to remove it. Alt+click brings it back.";
    case "brush": return "Drag to paint. Alt+click takes a colour from the picture. [ and ] change the size.";
    case "eraser": return "Drag to erase. The Restore brush (R) brings it back. [ and ] change the size.";
    case "restore": return "Drag over erased parts to bring the picture back. It also takes off paint.";
    case "eyedropper": return "Click the picture to take its colour.";
    case "pen": return s.drawing ? "Click for a corner, drag for a curve. Click the first point or press Enter to close; Backspace removes the last point."
      : "Click around the thing you want to keep. Drag while clicking to make a curve." + move;
    case "polygon": return (s.drawing ? "Click the next corner. Click the first point or press Enter to close." : "Click corner points around the thing you want.") + move;
    case "lasso": return "Hold the mouse button and draw around the thing you want.";
    case "magnetic": return s.drawing ? "Click a bit further along the edge. Click the first point or press Enter to close."
      : "Click on the edge of the thing you want, then keep clicking along it.";
    case "crop": return s.crop ? "Press Enter to crop, Esc to cancel." : "Drag a box over the part to keep.";
  }
}

/** Where the arrow keys, Home and End move the focus in a strip or menu of `n` (wraps around); null = not one of those keys. */
export function moveFocus(i: number, key: string, n: number): number | null {
  if (n < 1) return null;
  if (key === "ArrowDown" || key === "ArrowRight") return (i + 1) % n;
  if (key === "ArrowUp" || key === "ArrowLeft") return i < 0 ? n - 1 : (i - 1 + n) % n;
  if (key === "Home") return 0;
  if (key === "End") return n - 1;
  return null;
}

/** Does this element need the key for itself? Text boxes and lists keep every key. A slider or a tick
 *  box only keeps the keys it uses, so shortcuts (B, Ctrl+Z…) still work right after moving a slider. */
export function keepsKey(tag: string, type: string, key: string): boolean {
  tag = tag.toLowerCase();
  if (tag === "select" || tag === "textarea") return true;
  if (tag === "button" || tag === "summary") return key === " " || key === "Enter";
  if (tag !== "input") return false;
  if (type === "range") return key.startsWith("Arrow") || key === "Home" || key === "End" || key.startsWith("Page");
  if (type === "checkbox" || type === "color") return key === " " || key === "Enter";
  return true;
}
