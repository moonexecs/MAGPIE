// Touch Up's editor state and everything it can do (moved out of tabs/TouchUpTab.tsx,
// operations unchanged). The parts of the screen (MenuBar, ToolStrip, OptionsRow, Viewport,
// Properties, SaveDialog, StatusBar) get the returned object as `ed` and only draw and call it.
//
// The document lives in memory here: a stack of layers (layerOps.ts Pic; one layer for a picture that
// was just opened), each with its own pixels + mask (imageOps.ts Doc) and colour steps that are
// applied when drawing. Each layer has its own <canvas> in Viewport.tsx; the browser puts them on top
// of each other. Heavy operations run in imageWorker.ts. The server only decodes HEIC/TIFF
// (/api/touchup/decode/<id>) and saves the finished PNG (/api/touchup/save → a job in the shared
// panel). Nothing leaves the computer.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, apiBlob, apiPostBytes, ApiError } from "../../api";
import {
  borderColors, changedBox, composeBox, exportSize, hexToRgb, openDownscale, takePatch,
  type Adjustment, type BgColor, type Doc,
} from "../../imageOps";
import {
  activeLayer, addLayer, boxOf, cropPic, duplicateLayer, effectOn, emptyLayer, fitInside, fitTf, flipPic, flipTf, frameOf, framePic, hasRoom, History, isEmpty, layerOf, layerTo, MAX_LAYER_PIXELS,
  moved, newLayerName, normDeg, own, pixelsIn, pixelsWith, placePicture, putLayer, removeLayer, renderedSize, reorder, resizePic, rotatePic90, rotatePicBy, seen, seenBounds, share, solid, sourceOf, toLayer, transformed, union,
  type Box as Rect, type Layer, type Pic, type Step, type Tf,
} from "../../layerOps";
import type { WorkerOp, WorkerReply } from "../../imageWorker";
import {
  applySelection, featherSelection, flatten, invertSelection, polygonToSelection, selectionOutline, type Anchor, type Pt,
} from "../../pathOps";
import { bake, dropShadow, outline } from "../../transformOps";
import { realAfter, Stroke, type Box, type StrokeKind } from "../../paintOps";
import { parseHex, withRecent } from "../../colorLogic";
import { chooseFolder } from "../../pickers";
import { fitView, leaveQuestion, needsDecode, saveQuery, TOUCHUP_DEFAULTS } from "../../touchupLogic";
import { nextBrushSize, type MenuAction, type MenuPanel, type Tool } from "../../touchupTools";
import type { AppState, Job, LocalFile, Settings, TouchUpSettings } from "../../types";
import { askChoice } from "../ConfirmDialog";
import { decode, flattenPicture, pictureToPng, toDoc } from "./picture";

export interface TouchUpProps {
  state: AppState;
  settings: Settings;
  setSettings: (s: Settings) => void;
  updateSettingsSoon: (patch: Partial<Settings>) => void;
  active: boolean;
  jobs: Job[];
}

export const FRAMES: Record<string, [number, number]> = {
  "1080p (1920×1080)": [1920, 1080], "4K (3840×2160)": [3840, 2160], "Square (1080×1080)": [1080, 1080],
  "Portrait (1080×1920)": [1080, 1920],
};
/** What the eyedropper fills in; "paint" = the Brush's colour, also what it does on its own (null). */
export type Pick = "paint" | "fill" | "replace_from" | "replace_to" | "outline" | "shadow" | "frame" | null;

interface Source {
  file: LocalFile | null;      // null = pasted
  name: string;                // shown + used for the saved name
  origW: number;
  origH: number;
}

/** A picture on its way in: opened on its own, or added as a layer. */
interface Incoming { file: LocalFile | null; name: string; svg: boolean; animated: boolean; blob: () => Promise<Blob> }

const MAX_SIDE = 16384;             // the longest side a canvas can show

const NO_STEPS: Adjustment[] = [];
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
/** A layer is called like its file, without the ending. */
const layerName = (file: string) => file.replace(/\.[a-z0-9]{2,5}$/i, "").slice(0, 60) || "Picture";

/** The object every part of the editor's screen gets as `ed`. */
export type TouchUpEditor = ReturnType<typeof useTouchUp>;

export function useTouchUp(props: TouchUpProps) {
  const { state, settings, setSettings, updateSettingsSoon, active } = props;
  const ts: TouchUpSettings = useMemo(() => ({ ...TOUCHUP_DEFAULTS, ...(settings.touchup ?? {}) }), [settings.touchup]);

  // --- document ------------------------------------------------------------------------------------
  const pic = useRef<Pic | null>(null);                          // the picture now, also in the middle of a stroke
  const [shown, setShown] = useState<Pic | null>(null);          // the same, for drawing the screen
  const [source, setSource] = useState<Source | null>(null);
  const [version, setVersion] = useState(0);                     // bumps when pixels changed in place
  const history = useRef(new History());
  const [stacked, setStacked] = useState(false);                 // there have been layers: the whole Layers panel shows
  const [dirty, setDirty] = useState(false);

  // --- view ----------------------------------------------------------------------------------------
  const viewport = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<[number, number]>([0, 0]);
  const [tool, setTool] = useState<Tool>("hand");
  const [panel, setPanel] = useState<MenuPanel | null>(null);     // what a menu opened; null = the tool's own panel
  const [saveOpen, setSaveOpen] = useState(false);
  const [space, setSpace] = useState(false);
  const [cursor, setCursor] = useState<[number, number] | null>(null);   // image coords under the mouse

  // --- panel state ---------------------------------------------------------------------------------
  const [busy, setBusy] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: "info" | "error" | "warn"; text: string; action?: { label: string; run: () => void } } | null>(null);
  const [typedPath, setPath] = useState("");
  const bgFound = useRef(new Map<number, BgColor[]>());                  // per layer: the colours on its edges
  const [inside, setInside] = useState(false);
  const [contiguous, setContiguous] = useState(true);
  const [brushSize, setBrushSize] = useState(30);
  const [hardness, setHardness] = useState(70);
  const [opacity, setOpacity] = useState(100);
  const [colour, setColour] = useState(() => ({
    now: parseHex(ts.color) ?? "#000000", other: parseHex(ts.color2) ?? "#ffffff",
    recent: ts.recent_colors.filter((c) => parseHex(c)),
  }));
  const [altPick, setAltPick] = useState(false);                         // Alt is held with the Brush: a click takes a colour
  const [edgePx, setEdgePx] = useState(2);
  const [fillColor, setFillColor] = useState("#ffffff");
  const [replaceFrom, setReplaceFrom] = useState("#ff0000");
  const [replaceTo, setReplaceTo] = useState("#ffffff");
  const [replaceTol, setReplaceTol] = useState(30);
  const [hsb, setHsb] = useState({ hue: 0, saturation: 0, brightness: 0, contrast: 0 });
  const [picking, setPicking] = useState<Pick>(null);
  const backTo = useRef<Tool>("hand");                                   // the tool in use before picking a colour
  const [bigPending, setBigPending] = useState<{ img: HTMLImageElement; w: number; h: number; to: [number, number]; src: Source } | null>(null);
  const [lastSave, setLastSave] = useState<{ job: string; name: string; dest: string } | null>(null);
  // The path being drawn (pen / lasso / polygon) and the selection it made
  const [path, setPathPts] = useState<Anchor[]>([]);
  const selection = useRef<Uint8Array | null>(null);
  const [selOutline, setSelOutline] = useState("");
  const [selFeather, setSelFeather] = useState(0);
  const [closedPath, setClosedPath] = useState<Anchor[] | null>(null);   // the pen/polygon path behind the selection (editable)
  const original = useRef<Doc | null>(null);                             // the picture as it was opened, for before/after (\)
  const [showOrig, setShowOrig] = useState(false);
  const [cropRatio, setCropRatio] = useState("Free");
  const [cropRect, setCropRect] = useState<[number, number, number, number] | null>(null);
  const [onlyInSel, setOnlyInSel] = useState(true);
  const [rs, setRs] = useState({ w: 0, h: 0, lock: true, deg: 0 });
  const [frameKey, setFrameKey] = useState("1080p (1920×1080)");
  const [frameMargin, setFrameMargin] = useState(8);
  const [frameBg, setFrameBg] = useState<string | null>(null);
  const [fx, setFx] = useState({ ow: 6, oc: "#ffffff", sd: 12, sb: 16, so: 50, sc: "#000000" });
  const [copyNote, setCopyNote] = useState<string | null>(null);

  const setTouch = useCallback((patch: Partial<TouchUpSettings>) => {
    const next = { ...ts, ...patch };
    setSettings({ ...settings, touchup: next });
    updateSettingsSoon({ touchup: next });
  }, [ts, settings, setSettings, updateSettingsSoon]);

  // The colours are remembered a moment after they stop changing (dragging in the picker changes them a lot).
  const setTouchNow = useRef(setTouch);
  setTouchNow.current = setTouch;
  const savedColour = useRef(colour);
  useEffect(() => {
    if (colour === savedColour.current) return;
    const t = setTimeout(() => {
      savedColour.current = colour;
      setTouchNow.current({ color: colour.now, color2: colour.other, recent_colors: colour.recent });
    }, 300);
    return () => clearTimeout(t);
  }, [colour]);
  const setNow = useCallback((hex: string) => setColour((c) => ({ ...c, now: hex })), []);
  const swapColours = useCallback(() => setColour((c) => ({ ...c, now: c.other, other: c.now })), []);
  /** A colour was used on the picture: it goes to the front of the recent ones. */
  const usedColour = useCallback((hex: string) => setColour((c) => {
    const recent = withRecent(c.recent, hex);
    return recent === c.recent ? c : { ...c, recent };
  }), []);

  // --- worker ----------------------------------------------------------------------------------------
  const worker = useRef<Worker | null>(null);
  const pending = useRef(new Map<number, (r: WorkerReply) => void>());
  const nextId = useRef(1);
  useEffect(() => () => worker.current?.terminate(), []);

  /** The worker gets a copy; what it changed comes back in the reply. */
  function runInWorker(d: Doc, task: WorkerOp): Promise<WorkerReply> {
    if (!worker.current) {
      worker.current = new Worker(new URL("../../imageWorker.ts", import.meta.url), { type: "module" });
      worker.current.onmessage = (e: MessageEvent<WorkerReply>) => {
        const done = pending.current.get(e.data.id);
        pending.current.delete(e.data.id);
        done?.(e.data);
      };
    }
    const id = nextId.current++;
    return new Promise((resolve) => {
      pending.current.set(id, resolve);
      worker.current!.postMessage({ id, doc: d, task });
    });
  }

  // --- drawing ---------------------------------------------------------------------------------------
  const canvases = useRef(new Map<number, HTMLCanvasElement>());          // one per layer (Viewport.tsx)
  const drawn = useRef(new WeakMap<HTMLCanvasElement, { doc: Doc; pixels: object; mask: object; adj: Adjustment[] }>());

  /** The canvas shows this layer as it is now. */
  function isDrawn(l: Layer) {
    const c = canvases.current.get(l.id);
    if (c) drawn.current.set(c, { doc: l.doc, pixels: l.doc.pixels, mask: l.doc.mask, adj: l.adj });
  }

  /** Draw a layer on its canvas; `region` (x0, y0, x1, y1 in the layer) = only that part. */
  function drawLayer(l: Layer, region?: Box) {
    const c = canvases.current.get(l.id), { w, h } = l.doc;
    if (!c) return;
    if (c.width !== w || c.height !== h) {
      c.width = w;
      c.height = h;
      region = undefined;
    }
    const g = c.getContext("2d")!, [x0, y0, x1, y1] = region ?? [0, 0, w - 1, h - 1];
    for (let y = y0; y <= y1; y += 512) {                 // in strips: no second copy of a big picture
      const to = Math.min(y1, y + 511), data = composeBox(l.doc, l.adj, [x0, y, x1, to]) as Uint8ClampedArray<ArrayBuffer>;
      g.putImageData(new ImageData(data, x1 - x0 + 1, to - y + 1), x0, y);
    }
    isDrawn(l);
  }

  // Before the screen is painted: draw the layers whose pixels or colours aren't what their canvas shows.
  useLayoutEffect(() => {
    for (const l of shown?.layers ?? []) {
      const c = canvases.current.get(l.id), was = c && drawn.current.get(c);
      if (!was || was.doc !== l.doc || was.pixels !== l.doc.pixels || was.mask !== l.doc.mask || was.adj !== l.adj) drawLayer(l);
    }
  });

  const fitted = useRef(true);        // the view shows the whole picture: keep it so when the window changes size
  const fit = useCallback(() => {
    fitted.current = true;
    const d = pic.current, v = viewport.current;
    if (!d || !v) return;
    const to = fitView(v.clientWidth, v.clientHeight, d.w, d.h);
    if (!to) return;                                    // not on screen right now
    setZoom(to.zoom);
    setPan(to.pan);
  }, []);

  function zoomTo(z: number, at?: [number, number]) {
    const v = viewport.current;
    if (!v) return;
    fitted.current = false;
    const [cx, cy] = at ?? [v.clientWidth / 2, v.clientHeight / 2];
    const ix = (cx - pan[0]) / zoom, iy = (cy - pan[1]) / zoom;
    setZoom(z);
    setPan([cx - ix * z, cy - iy * z]);
  }

  // --- history -----------------------------------------------------------------------------------------
  /** Make `p` the picture. When its size changed, what was drawn over the old one goes. */
  function show(p: Pic) {
    const was = pic.current;
    pic.current = p;
    setShown(p);
    if (p.layers.length > 1) setStacked(true);
    if (!was || (was.w === p.w && was.h === p.h)) return;
    setSelection(null);
    setPathPts([]);
    setCropRect(null);
    setRs((r) => ({ ...r, w: p.w, h: p.h }));
    requestAnimationFrame(() => fit());                  // show all of it
  }

  function push(step: Step) {
    setBanner((b) => (b?.action ? null : b));            // "added as a layer: open it on its own instead?"
    history.current.push(step);
    setDirty(true);
    setVersion((v) => v + 1);
  }

  function travel(dir: "undo" | "redo") {
    if (stroke.current || moving.current || busy) return;
    setBanner((b) => (b?.action ? null : b));
    const s = history.current[dir]();
    if (!s) return;
    const to = dir === "undo" ? s.before : s.after, { patch } = s;
    const l = patch && to.layers.find((x) => x.doc === patch.doc), c = l && canvases.current.get(l.id), was = c && drawn.current.get(c);
    show(to);
    setVersion((v) => v + 1);
    if (l && was && was.doc === l.doc && was.adj === l.adj) {      // only draw what changed
      for (const { box: [x, y, w, h] } of patch![dir]) drawLayer(l, [x, y, x + w - 1, y + h - 1]);
    } else if (c) drawn.current.delete(c);
  }
  const undo = () => travel("undo");
  const redo = () => travel("redo");

  function failed(label: string, e: unknown) {
    const memory = e instanceof RangeError;
    setBanner({ kind: "error", text: memory ? `There isn't enough memory for that (${label.toLowerCase()}). Try it on a smaller picture.`
      : `${label} didn't work: ${(e as Error).message ?? e}` });
  }

  /** False, with a message, when the layers together would get too big. */
  function room(p: Pic, after: number): boolean {
    if (hasRoom(p, after)) return true;
    setBanner({ kind: "warn", text: `That's too much for one picture: all layers together can hold ${MAX_LAYER_PIXELS / 1e6} megapixels, and this would be ${Math.ceil(after / 1e6)}. `
      + (p.layers.length > 1 ? "Delete a layer you don't need, or resize the picture to a smaller size." : "Choose a smaller size.") });
    return false;
  }

  /** Change the picture as one undo step. `need`: the pixels it will hold, checked before doing the work. */
  function change(label: string, fn: (p: Pic) => Pic, need?: (p: Pic) => number, merge?: string): boolean {
    return !busy && !moving.current && commit(label, fn, need, merge);
  }

  function commit(label: string, fn: (p: Pic) => Pic, need?: (p: Pic) => number, merge?: string): boolean {
    const p = pic.current;
    if (!p || stroke.current) return false;
    if (need && !room(p, need(p))) return false;
    try {
      const after = fn(p);
      if (after === p) return false;
      push({ label, before: p, after, merge });
      show(after);
      return true;
    } catch (e) {
      failed(label, e);
      return false;
    }
  }

  /** The layer the tools work on, or null with a message when it can't be changed now. */
  function target(what: "paint" | "change" = "change"): Layer | null {
    const p = pic.current;
    if (!p || busy) return null;
    const l = activeLayer(p);
    if (!l.visible) setBanner({ kind: "info", text: `“${l.name}” is hidden. Show it with the eye in Layers to work on it, or pick another layer.` });
    else if (what === "change" && isEmpty(l)) setBanner({ kind: "info", text: `“${l.name}” is empty. Paint on it, or pick another layer in Layers.` });
    else return l;
    return null;
  }

  /** New pixels and / or transparency for a layer (same size), as one undo step. False when nothing changed. */
  function replacePixels(l: Layer, next: { pixels: Doc["pixels"]; mask: Doc["mask"] }, label: string): boolean {
    const p = pic.current!, d = l.doc, was: Doc = { ...d }, now: Doc = { ...d, ...next };
    const box = changedBox(d.w, d.h, was, now);
    if (!box) return false;
    let pix = false;
    for (let i = 0; i < d.pixels.length && !pix; i++) if (next.pixels[i] !== was.pixels[i]) pix = true;
    d.mask = next.mask;
    if (pix) d.pixels = next.pixels;
    const after = l.src ? putLayer(p, l.id, { src: null, tf: null }) : p;
    push({ label, before: p, after, patch: { doc: d, undo: [takePatch(was, box, pix)], redo: [takePatch(now, box, pix)] } });
    show(after);
    return true;
  }

  // --- painting (Brush, Eraser, Restore brush; the pixel work is in paintOps.ts) -------------------------
  const stroke = useRef<{ s: Stroke; kind: StrokeKind; x: number; y: number; before: Pic; layer: Layer; fresh: boolean; box: Box | null } | null>(null);
  const cover = useRef(new Uint8Array(0));
  const limit = useRef<{ sel: Uint8Array; feather: number; weights: Uint8Array } | null>(null);
  const prebaked = useRef<{ doc: Doc; pixels: object; adj: Adjustment[]; out: Doc } | null>(null);
  const layer = shown ? activeLayer(shown) : null;

  /** The layer's pixels with its colour steps in them. */
  function bakedDoc(l: Layer): Doc {
    const b = prebaked.current;
    prebaked.current = null;
    return b && b.doc === l.doc && b.pixels === l.doc.pixels && b.adj === l.adj ? { ...b.out, mask: l.doc.mask.slice() } : bake(l.doc, l.adj);
  }

  /** Work out what Restore brings back, or the colours the Brush bakes in, while nobody waits for it
   *  (it may need a second on a big picture). */
  useEffect(() => {
    if ((tool !== "restore" && tool !== "brush") || busy || !layer) return;
    const t = setTimeout(() => {
      if (tool === "restore") layer.real();
      else if (layer.adj.length) prebaked.current = { doc: layer.doc, pixels: layer.doc.pixels, adj: layer.adj, out: bake(layer.doc, layer.adj) };
    }, 60);
    return () => { clearTimeout(t); prebaked.current = null; };
  }, [tool, busy, version, layer]);

  /** The selection as 0..255 weights on the canvas (null = none): strokes stay inside it. */
  function selWeights(p: Pic): Uint8Array | null {
    const sel = selection.current;
    if (!sel) return null;
    if (limit.current?.sel !== sel || limit.current.feather !== selFeather) {
      limit.current = { sel, feather: selFeather, weights: featherSelection(sel, p.w, p.h, selFeather) };
    }
    return limit.current.weights;
  }

  function strokeStart(kind: StrokeKind, x: number, y: number) {
    const before = pic.current;
    if (!before || busy || showOrig || stroke.current) return;
    let l = target(kind === "paint" ? "paint" : "change");
    if (!l) return;
    const canvas: Rect = [0, 0, before.w, before.h], had = l;
    let fresh = false;                                   // the stroke gets its own new Doc instead of patches
    try {
      if (kind === "paint" && l.adj.length) {
        // Colour steps are applied when drawing, so they would recolour the paint: put them into the
        // pixels first. Nothing changes on screen.
        l = { ...l, doc: bakedDoc(l), adj: [], real: realAfter(l.real, l.adj), src: null, tf: null };
        fresh = true;
      }
      if (kind === "paint" && (isEmpty(l) || String(union(boxOf(l), canvas)) !== String(boxOf(l)))) {
        l = layerTo(l, isEmpty(l) ? canvas : union(boxOf(l), canvas));      // room to paint on the whole canvas
        fresh = true;
      }
      if (!fresh) own(l.doc, kind !== "erase");
      const n = l.doc.w * l.doc.h, weights = selWeights(before);
      if (cover.current.length < n) cover.current = new Uint8Array(n);
      const s = new Stroke(l.doc, {
        kind, size: brushSize, hardness: hardness / 100, opacity: kind === "paint" ? opacity / 100 : 1,
        color: hexToRgb(colour.now) ?? [0, 0, 0], real: kind === "restore" ? l.real() : undefined,
        weights: weights && toLayer(weights, before, l),
      }, cover.current);
      stroke.current = { s, kind, x: x - l.x, y: y - l.y, before, layer: l, fresh, box: null };
    } catch (e) {
      failed("Painting", e);
      return;
    }
    if (l.doc.w !== had.doc.w || l.doc.h !== had.doc.h) {
      const c = canvases.current.get(l.id), old = boxOf(had);
      if (c) { c.width = l.doc.w; c.height = l.doc.h; }                    // cleared: only the old part needs drawing
      if (!isEmpty(had)) drawLayer(l, [old[0] - l.x, old[1] - l.y, old[0] - l.x + old[2] - 1, old[1] - l.y + old[3] - 1]);
    }
    isDrawn(l);
    if (fresh) show(putLayer(before, l.id, l));
    strokeTo([[x, y]]);
  }

  function strokeTo(points: [number, number][]) {
    const g = stroke.current;
    if (!g) return;
    let box: Box | null = null;
    for (const [px, py] of points) {
      const x = px - g.layer.x, y = py - g.layer.y, b = g.s.line(g.x, g.y, x, y);
      if (b) box = box ? [Math.min(box[0], b[0]), Math.min(box[1], b[1]), Math.max(box[2], b[2]), Math.max(box[3], b[3])] : b;
      g.x = x;
      g.y = y;
    }
    if (!box) return;
    drawLayer(g.layer, box);
    g.box = g.box ? [Math.min(box[0], g.box[0]), Math.min(box[1], g.box[1]), Math.max(box[2], g.box[2]), Math.max(box[3], g.box[3])] : box;
  }

  function strokeEnd() {
    const g = stroke.current;
    stroke.current = null;
    if (!g) return;
    const done = g.s.finish(), { before, layer: l } = g, had = activeLayer(before);
    if (!done) {                                         // nothing was painted: nothing was baked or made bigger either
      if (g.fresh) show(before);
      return;
    }
    const label = g.kind === "paint" ? "Brush" : g.kind === "erase" ? "Eraser" : "Restore brush";
    if (g.fresh) {
      // keep only the part of the canvas that was painted on
      const [x0, y0, x1, y1] = g.box!, painted: Rect = [x0 + l.x, y0 + l.y, x1 - x0 + 1, y1 - y0 + 1];
      const box = isEmpty(had) ? painted : union(boxOf(had), painted);
      const after = putLayer(before, l.id, String(box) === String(boxOf(l)) ? l : layerTo(l, box));
      push({ label, before, after });
      show(after);
    } else {
      const after = l.src ? putLayer(before, l.id, { src: null, tf: null }) : before;
      push({ label, before, after, patch: { doc: l.doc, ...done } });
      show(after);
    }
    if (g.kind === "paint") usedColour(colour.now);
  }

  /** A colour step, only inside the selection when there is one and that's ticked. */
  function weightsFor(l: Layer): Uint8Array | undefined {
    const p = pic.current!, w = onlyInSel ? selWeights(p) : null;
    return w ? toLayer(w, p, l) : undefined;
  }

  function addAdj(a: Adjustment, label: string): boolean {
    const l = target();
    return !!l && changeAdjustments([...l.adj, { ...a, weights: weightsFor(l) }], label);
  }

  function changeAdjustments(next: Adjustment[], label: string): boolean {
    return change(label, (p) => putLayer(p, p.active, { adj: next }));
  }

  // --- layers -------------------------------------------------------------------------------------------
  /** Work on another layer. Not an undo step. */
  function pickLayer(id: number) {
    const p = pic.current;
    if (!p || stroke.current || moving.current || p.active === id) return;
    show({ ...p, active: id });
    setBanner((b) => (b?.kind === "info" ? null : b));      // "that layer is hidden" and the like
  }

  const toggleLayer = (l: Layer) => change(l.visible ? "Hide layer" : "Show layer", (p) => putLayer(p, l.id, { visible: !l.visible }));
  const renameLayer = (id: number, name: string) => change("Rename layer", (p) => {
    const to = name.trim().slice(0, 60);
    return !to || p.layers.find((l) => l.id === id)?.name === to ? p : putLayer(p, id, { name: to });
  });
  const fadeLayer = (v: number) => change("Layer opacity", (p) => putLayer(p, p.active, { opacity: v }), undefined, `opacity ${pic.current?.active}`);
  const orderLayer = (id: number, to: number) => change("Reorder layers", (p) => reorder(p, id, to));
  const addEmpty = () => change("New layer", (p) => addLayer(p, emptyLayer(newLayerName(p)), p.active));
  const copyLayer = () => change("Duplicate layer", (p) => duplicateLayer(p, p.active),
                                 (p) => pixelsIn({ ...p, layers: [...p.layers, activeLayer(p)] }));
  const dropLayer = (id?: number) => change("Delete layer", (p) => removeLayer(p, id ?? p.active));

  // --- the Move tool --------------------------------------------------------------------------------------
  const moving = useRef<{ id: number; was: Tf; tf: Tf | null } | null>(null);   // a layer is being dragged
  const [frame, setFrame] = useState<{ id: number; was: Tf; tf: Tf } | null>(null);   // how it looks meanwhile (Viewport.tsx)
  const [keepRatio, setKeepRatio] = useState(true);

  /** Start dragging the active layer: its frame, or null (with a message) when it can't be moved. */
  function moveStart(): Tf | null {
    const l = stroke.current ? null : target();
    if (!l) return null;
    const was = frameOf(l);
    moving.current = { id: l.id, was, tf: null };
    return was;
  }

  function moveTo(tf: Tf) {
    const m = moving.current;
    if (!m) return;
    m.tf = tf;
    setFrame({ id: m.id, was: m.was, tf });
  }

  function moveCancel() {
    moving.current = null;
    setFrame(null);
  }

  function moveEnd() {
    const m = moving.current;
    moving.current = null;
    if (m?.tf) void drawAs(m.tf, m.tf.deg !== m.was.deg ? "Turn layer" : m.tf.w !== m.was.w || m.tf.h !== m.was.h ? "Resize layer" : "Move layer");
    else if (m) setFrame(null);
  }

  /** Put the active layer where and how `t` says, always from its original pixels. */
  async function drawAs(t: Tf, label: string) {
    const l = target(), p = pic.current;
    if (!l || !p) return setFrame(null);
    const was = frameOf(l), same = t.deg === was.deg && t.flip === was.flip && Math.round(t.w) === Math.round(was.w) && Math.round(t.h) === Math.round(was.h);
    if (same) {
      const dx = Math.round(t.cx - was.cx), dy = Math.round(t.cy - was.cy);
      commit(label, (x) => (dx || dy ? putLayer(x, l.id, moved(l, dx, dy)) : x));
      return setFrame(null);
    }
    try {
      const from = sourceOf(l), [w, h] = renderedSize(t);
      if (w > MAX_SIDE || h > MAX_SIDE) {
        setBanner({ kind: "warn", text: `That's too big: a layer can be ${MAX_SIDE} pixels wide or high at most.` });
        return;
      }
      if (!room(p, pixelsWith(p, l, t, from.src))) return;
      setFrame({ id: l.id, was, tf: t });                 // it stays where it was dropped while it's drawn
      setBusy(label === "Turn layer" ? "Turning" : "Resizing");
      const as = !normDeg(t.deg) && !t.flip && Math.round(t.w) === from.src.doc.w && Math.round(t.h) === from.src.doc.h;
      const r = as ? null : await runInWorker(from.src.doc, { op: "render", tf: t });
      if (r?.error) throw new Error(r.error);
      commit(label, (x) => putLayer(x, l.id, transformed(l, t, from, r?.doc)));
    } catch (e) {
      failed(label, e);
    } finally {
      setFrame(null);
      setBusy(null);
    }
  }

  function nudge(dx: number, dy: number) {
    const l = target();
    if (l) change("Move layer", (p) => putLayer(p, l.id, moved(l, dx, dy)), undefined, `nudge ${l.id}`);
  }

  function sizeLayer(w: number | null, h: number | null) {
    const l = target();
    if (!l) return;
    const t = frameOf(l), k = w ? w / t.w : h! / t.h;
    void drawAs({ ...t, w: w ?? (keepRatio ? Math.max(1, Math.round(t.w * k)) : t.w), h: h ?? (keepRatio ? Math.max(1, Math.round(t.h * k)) : t.h) }, "Resize layer");
  }

  function turnLayer(deg: number) {
    const l = target();
    if (l) void drawAs({ ...frameOf(l), deg: normDeg(deg) }, "Turn layer");
  }

  function arrange(how: "fit" | "centre" | "flip_h" | "flip_v" | "original") {
    const l = target(), p = pic.current;
    if (!l || !p) return;
    const t = frameOf(l), from = l.src?.doc ?? l.doc;
    if (how === "fit") void drawAs(fitTf(t, p.w, p.h, true), "Fit layer");
    else if (how === "centre") void drawAs({ ...t, cx: p.w / 2, cy: p.h / 2 }, "Centre layer");
    else if (how === "original") void drawAs({ ...t, w: from.w, h: from.h }, "Original size");
    else void drawAs(flipTf(t, how === "flip_h"), "Flip layer");
  }

  // --- operations --------------------------------------------------------------------------------------
  async function workerOp(task: WorkerOp, label: string): Promise<number> {
    const l = target();
    if (!l) return 0;
    setBusy(label);
    try {
      const r = await runInWorker(l.doc, task);
      if (r.error) throw new Error(r.error);
      if (!replacePixels(l, r.doc, label) && task.op === "remove") {
        setBanner({ kind: "info", text: "Nothing matched that colour. Try a higher tolerance." });
      }
      return r.count;
    } catch (e) {
      failed(label, e);
      return 0;
    } finally {
      setBusy(null);
    }
  }

  /** A click with the magic wand, in canvas pixels. */
  function wandAt(x: number, y: number, keep: boolean) {
    const p = pic.current, l = target();
    if (!p || !l) return;
    x -= l.x; y -= l.y;
    if (p.layers.length > 1 && (x < 0 || y < 0 || x >= l.doc.w || y >= l.doc.h)) {
      setBanner({ kind: "info", text: `“${l.name}” isn't there. The wand works on the layer picked in Layers.` });
      return;
    }
    void workerOp({ op: "wand", x, y, tolerance: ts.wand_tolerance, contiguous, mode: keep ? "keep" : "remove" }, keep ? "Magic wand (keep)" : "Magic wand");
  }

  /** The background colours of a layer, found on its edges the first time they are needed. */
  function bgOf(l: Layer): BgColor[] {
    let c = bgFound.current.get(l.id);
    if (!c?.length) bgFound.current.set(l.id, c = borderColors(l.doc));
    return c;
  }

  async function removeBg() {
    const l = target();
    if (!l) return;
    const colors = bgOf(l);
    if (!colors.length) {
      setBanner({ kind: "info", text: "The edges are already transparent." });
      return;
    }
    setBanner(null);
    await workerOp({ op: "remove", options: { colors: colors.map((c) => c.rgb), tolerance: ts.tolerance, inside } }, "Remove background");
  }

  function resizeTo(w: number, h: number) {
    change(`Resize to ${w}×${h}`, (p) => resizePic(p, w, h), (p) => pixelsIn(p) * (w / p.w) * (h / p.h));
  }

  function rotateAll(deg: number) {
    if (change(`Rotate ${deg}°`, (p) => rotatePicBy(p, deg), (p) => pixelsIn(p) * 2)) setRs((r) => ({ ...r, deg: 0 }));
  }

  function trim() {
    const p = pic.current, box = p && seenBounds(p);
    if (!p) return;
    if (!box) {
      setBanner({ kind: "warn", text: "Everything is transparent: there's nothing to trim to." });
      return;
    }
    if (box[0] === 0 && box[1] === 0 && box[2] === p.w && box[3] === p.h) {
      setBanner({ kind: "info", text: "There are no transparent edges to trim." });
      return;
    }
    change("Trim transparent edges", (x) => cropPic(x, box));
  }

  /** The whole real picture again: takes back erasing, removed backgrounds and paint, keeps size and colours. */
  function restoreAll() {
    const l = target();
    if (l) replacePixels(l, share(l.real()), "Restore all");
  }

  // --- selections -------------------------------------------------------------------------
  function setSelection(sel: Uint8Array | null) {
    const p = pic.current;
    if (!sel) setClosedPath(null);
    selection.current = sel;
    setSelOutline(sel && p ? selectionOutline(sel, p.w, p.h) : "");
  }

  /** Close the path: its inside becomes the selection. */
  function finishPath(anchors: Anchor[]) {
    const d = pic.current;
    setPathPts([]);
    if (!d || anchors.length < 3) return;
    const sel = polygonToSelection(flatten(anchors, true), d.w, d.h);
    if (!sel.some((v) => v)) {
      setBanner({ kind: "info", text: "That shape is too small to select anything." });
      return;
    }
    setSelection(sel);
    if (tool === "pen" || tool === "polygon") setClosedPath(anchors);   // its points can still be moved
  }

  /** Magnetic lasso: the edge-hugging line from the last point to `to` (worked out in the worker). */
  async function magneticTo(to: Pt) {
    const p = pic.current, last = path[path.length - 1];
    if (!p || busy || !last) return;
    setBusy("Finding the edge");
    try {
      const snap = Math.max(2, Math.round(10 / zoom)), pad = 44;       // the livewire looks 40 px around both points
      const x0 = clamp(Math.floor(Math.min(last.x, to.x)) - pad, 0, p.w - 1), y0 = clamp(Math.floor(Math.min(last.y, to.y)) - pad, 0, p.h - 1);
      const x1 = clamp(Math.ceil(Math.max(last.x, to.x)) + pad, x0, p.w - 1), y1 = clamp(Math.ceil(Math.max(last.y, to.y)) + pad, y0, p.h - 1);
      const part = seen(p, [x0, y0, x1 - x0 + 1, y1 - y0 + 1]);
      const r = await runInWorker(part, { op: "livewire", a: { x: last.x - x0, y: last.y - y0 }, b: { x: to.x - x0, y: to.y - y0 }, snap });
      const pts = r.points?.map((q) => ({ x: q.x + x0, y: q.y + y0 }));
      // the first point snaps too: the reply starts on the edge next to it
      if (pts && pts.length > 1) setPathPts((all) => [...all.slice(0, -1), ...pts]);
      else setPathPts((all) => [...all, to]);
    } finally {
      setBusy(null);
    }
  }

  function cropToSelection() {
    const d = pic.current, sel = selection.current;
    if (!d || !sel) return;
    let x0 = d.w, y0 = d.h, x1 = -1, y1 = -1;
    for (let y = 0; y < d.h; y++) for (let x = 0; x < d.w; x++) if (sel[y * d.w + x]) {
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
    }
    if (x1 < 0) return;
    change("Crop to the selection", (p) => cropPic(p, [x0, y0, x1 - x0 + 1, y1 - y0 + 1]));
  }

  function applyCrop() {
    const r = cropRect;
    if (!r || r[2] < 1 || r[3] < 1) return;
    change("Crop", (p) => cropPic(p, r));
    setTool("hand");
  }

  async function copyImage() {
    const p = pic.current;
    if (!p) return;
    try {
      // Through MAGPIE itself (PNG + bitmap on the Windows clipboard): the page's own clipboard API
      // may be refused, and Windows apps read these formats best.
      await apiBlob(`/api/touchup/copy?w=${p.w}&h=${p.h}`, new Blob([flattenPicture(p).data]), "application/octet-stream");
      setCopyNote("Picture copied: paste it anywhere with Ctrl+V.");
    } catch (e) {
      setCopyNote((e as ApiError).body?.message ?? "Couldn't copy the picture. Save it and use Copy file instead.");
    }
  }

  async function copyFile() {
    if (!lastSave) return;
    try {
      await api("/api/clipboard/file", { job_id: lastSave.job });
      setCopyNote("File copied: paste it into Discord or Explorer.");
    } catch (e) {
      setCopyNote((e as ApiError).body?.message ?? "Couldn't copy the file.");
    }
  }

  function selectionAction(mode: "cut" | "remove", label: string, thenTrim = false) {
    const p = pic.current, sel = selection.current, l = sel && target();
    if (!p || !l) return;
    const mask = l.doc.mask.slice();
    applySelection(mask, toLayer(selWeights(p)!, p, l), mode);
    replacePixels(l, { pixels: l.doc.pixels, mask }, label);
    setSelection(null);
    if (thenTrim) trim();
  }

  // --- opening -----------------------------------------------------------------------------------------
  function reset(src: Source, d: Doc) {
    const l = layerOf(d, layerName(src.name));
    pic.current = null;
    stroke.current = null;
    moveCancel();
    history.current.clear();
    setStacked(false);
    bgFound.current.clear();
    original.current = share(d);
    show({ w: d.w, h: d.h, layers: [l], active: l.id });
    setSource(src);
    setDirty(false);
    setLastSave(null);
    setTool("hand");
    setPicking(null);
    setPanel(null);
    setSaveOpen(false);
    setBigPending(null);
    setPathPts([]);
    selection.current = null;
    setSelOutline("");
    setClosedPath(null);
    setCropRect(null);
    setCopyNote(null);
    // a brush that can be seen on this picture: 30 px on a small one, more on a photo
    setBrushSize(Math.max(20, Math.min(150, Math.round(Math.max(d.w, d.h) / 40))));
    setRs((r) => ({ ...r, w: d.w, h: d.h, deg: 0 }));
    setVersion((v) => v + 1);
  }

  async function openBlob(blob: Blob, src: Omit<Source, "origW" | "origH">, svg = false) {
    const { img, w, h } = await decode(blob, svg);
    if (!w || !h) throw new Error("MAGPIE couldn't read this picture.");
    const full: Source = { ...src, origW: w, origH: h };
    const smaller = openDownscale(w, h);
    if (smaller) {
      setBigPending({ img, w, h, to: smaller, src: full });
      return;
    }
    reset(full, toDoc(img, w, h));
  }

  /** Ask before work is lost. "add": put the new picture on top instead (only when one is being opened). */
  async function leave(opening: boolean, was = { dirty, layers: pic.current?.layers.length ?? 0 }): Promise<"go" | "stay" | "add"> {
    const q = leaveQuestion(was.dirty, was.layers);
    if (!q) return "go";
    const a = await askChoice(q.text, { ok: q.ok, cancel: "Keep editing", other: opening ? "Add as a layer" : undefined, danger: true });
    return a === "ok" ? "go" : a === "other" ? "add" : "stay";
  }

  const fromFile = (f: LocalFile): Incoming => ({
    file: f, name: f.name, svg: !!f.info?.svg || f.name.toLowerCase().endsWith(".svg"), animated: !!f.info?.animated,
    blob: () => (needsDecode(f.name) ? apiPostBytes(`/api/touchup/decode/${f.id}`)
      : fetch(`/local/${f.id}`, { credentials: "same-origin", cache: "no-store" }).then((r) => {
        if (!r.ok) throw new Error("MAGPIE couldn't read this picture.");
        return r.blob();
      })),
  });
  const fromBlob = (blob: Blob, name: string): Incoming => ({ file: null, name, svg: blob.type === "image/svg+xml", animated: false, blob: () => Promise.resolve(blob) });
  const reason = (e: unknown) => (e as ApiError).body?.message ?? (e as Error).message ?? String(e);
  const isPicture = (f: LocalFile) => f.kind === "image" || !!f.info?.svg;

  /** Open a picture on its own, in place of the one that's open. */
  async function openAlone(inc: Incoming, was?: { dirty: boolean; layers: number }) {
    const a = pic.current ? await leave(true, was) : "go";
    if (a === "stay") return setBusy(null);
    if (a === "add") return void addPictures([inc]);
    setBusy("Opening");
    setBanner(null);
    try {
      await openBlob(await inc.blob(), { file: inc.file, name: inc.name }, inc.svg);
      if (inc.animated) setBanner({ kind: "info", text: "An animated picture opens as its first frame." });
    } catch (e) {
      setBanner({ kind: "error", text: reason(e) });
    } finally {
      setBusy(null);
    }
  }

  /** Put pictures on top of the open one, a layer each. */
  async function addPictures(list: Incoming[], notes: string[] = []) {
    const orig = original.current, was = { dirty, layers: pic.current?.layers.length ?? 1 }, names: string[] = [];
    if (stroke.current) strokeEnd();
    moveCancel();
    setSaveOpen(false);
    setBanner(null);
    setBusy("Adding");
    try {
      while (pending.current.size) await new Promise((r) => setTimeout(r, 40));       // something is still being worked out
      for (const inc of list) {
        try {
          const { img, w, h } = await decode(await inc.blob(), inc.svg), p = pic.current;
          if (!w || !h) throw new Error(`MAGPIE couldn't read ${inc.name}.`);
          if (!p || original.current !== orig) return;                                // closed meanwhile
          const [fw, fh] = openDownscale(w, h) ?? [w, h], [sw, sh] = fitInside(fw, fh, p.w, p.h), kept = fw * fh;
          // its own pixels are kept for resizing, unless there's no room for them
          const [dw, dh] = hasRoom(p, pixelsIn(p) + kept + (sw === fw && sh === fh ? 0 : sw * sh)) ? [fw, fh] : [sw, sh];
          if (!room(p, pixelsIn(p) + dw * dh)) break;
          const doc = toDoc(img, dw, dh);
          if (!commit("Add a picture", (x) => placePicture(x, doc, layerName(inc.name)))) break;
          names.push(activeLayer(pic.current!).name);
          if (inc.animated) notes.push("An animated picture is added as its first frame.");
        } catch (e) {
          notes.push(e instanceof RangeError ? `There isn't enough memory to add ${inc.name}.` : reason(e));
        }
      }
    } finally {
      setBusy(null);
    }
    if (names.length) {
      setPanel(null);
      setPicking(null);
      setPathPts([]);
      setCropRect(null);
      setTool("move");
    }
    const text = [names.length > 1 ? `Added ${names.length} pictures as new layers.` : names.length ? `Added “${names[0]}” as a new layer.` : "", ...notes].filter(Boolean).join(" ");
    if (names.length === list.length || notes.length) setBanner({ kind: names.length ? "info" : "error", text,
      action: names.length === 1 && list.length === 1 ? { label: "Open it on its own instead", run: () => latest.current(list[0], was) } : undefined });
  }
  const latest = useRef(openAlone);
  latest.current = openAlone;

  async function openFile(f: LocalFile) {
    if (isPicture(f)) return openAlone(fromFile(f));
    setBusy(null);
    setBanner({ kind: "error", text: `${f.name} isn't a picture. Touch Up edits images (PNG, JPG, WebP, HEIC, …).` });
  }

  /** Files dropped on the window, or chosen: a new layer each when a picture is open, else the first one opens. */
  function addFiles(files: LocalFile[], problems: string[], how: "open" | "add" = pic.current ? "add" : "open") {
    const pics = files.filter(isPicture), notes = [...problems];
    if (files.length && !pics.length) notes.push("That isn't a picture. Touch Up edits images.");
    if (how === "add" && pics.length) return void addPictures(pics.map(fromFile), notes);
    if (pics.length) void openFile(pics[0]);
    else setBusy(null);
    if (pics.length > 1) notes.push(`Opened ${pics[0].name}. Drop the others again to add them as layers.`);
    if (notes.length) setBanner({ kind: pics.length ? "info" : "error", text: notes.join(" ") });
  }

  async function browse(how: "open" | "add") {
    setBusy("Opening");
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/pick", {});
      setBusy(null);
      addFiles(r.files, r.problems, how);
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body.message });
      setBusy(null);
    }
  }

  async function openPath() {
    if (!typedPath.trim()) return;
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/probe", { paths: [typedPath.trim()] });
      addFiles(r.files, r.problems, "open");
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body.message });
    }
  }

  async function paste(blob: Blob, name = "pasted image") {
    const inc = fromBlob(blob, name);
    await (pic.current ? addPictures([inc]) : openAlone(inc));
  }

  async function close() {
    if ((await leave(false)) !== "go") return;
    moveCancel();
    pic.current = null;
    original.current = null;
    stroke.current = null;
    history.current.clear();
    setShown(null);
    setSource(null);
    setDirty(false);
    setBanner(null);
    setLastSave(null);
    setSaveOpen(false);
    setPanel(null);
  }

  // --- export ------------------------------------------------------------------------------------------
  const size: [number, number] = shown ? [shown.w, shown.h] : [0, 0];
  const adjustments = layer?.adj ?? NO_STEPS;
  const [outW, outH] = exportSize(size[0], size[1], ts.size_mode, ts.size_value);
  const folderMissing = ts.dest_mode === "folder" && !ts.dest;
  const pasted = source && !source.file;
  const pastedFolder = `${settings.download_dir ?? "your download folder"}\\Images\\Edited`;
  const saveJob = lastSave ? props.jobs.find((j) => j.id === lastSave.job) : undefined;

  async function save() {
    const p = pic.current;
    if (!p || !source) return;
    setBusy("Saving");
    setBanner(null);
    try {
      const blob = await pictureToPng(p, outW, outH);
      const r = await apiBlob<{ job: Job; dest: string; name: string }>(
        `/api/touchup/save?${saveQuery(ts, source.file?.id ?? null)}${source.file ? "" : `&name=${encodeURIComponent(source.name)}`}`, blob, "image/png");
      setLastSave({ job: r.job.id, name: r.name, dest: r.dest });
      setDirty(false);
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body?.message ?? (e as Error).message ?? String(e) });
    } finally {
      setBusy(null);
    }
  }

  async function pickFolder() {
    const f = await chooseFolder(ts.dest ?? settings.download_dir ?? null).catch(() => null);
    if (f) setTouch({ dest_mode: "folder", dest: f });
  }
  // --- tools and panels --------------------------------------------------------------------------------
  /** Pick a tool: its own panel shows, and a path or crop box being drawn with another one goes. */
  function selectTool(t: Tool) {
    setPanel(null);
    setPicking(null);
    setTool(t);
    if (t !== tool) {
      setPathPts([]);
      setCropRect(null);
    }
  }

  function openPanel(which: MenuPanel) {
    setPicking(null);
    if (picking || tool === "background" || tool === "eyedropper") setTool("hand");   // tools that only live in their panel
    setPanel(which);
  }

  /** The eyedropper takes a colour for a colour box; the panel with that box stays open. */
  function pickWith(what: Pick) {
    if (picking === what) {                      // the same button again: never mind
      setPicking(null);
      setTool(backTo.current);
      return;
    }
    if (!picking) backTo.current = tool === "background" || tool === "eyedropper" ? "hand" : tool;
    setPicking(what);
    setTool("eyedropper");
    setPathPts([]);
    setCropRect(null);
  }

  function picked(hex: string) {
    if (!picking || picking === "paint") setNow(hex);
    else if (picking === "fill") setFillColor(hex);
    else if (picking === "replace_to") setReplaceTo(hex);
    else if (picking === "replace_from") setReplaceFrom(hex);
    else if (picking === "frame") setFrameBg(hex);
    else setFx((f) => ({ ...f, [picking === "outline" ? "oc" : "sc"]: hex }));
    if (!picking) return;                        // the eyedropper on its own stays: click again for another colour
    setPicking(null);
    setTool(backTo.current);
  }

  /** From the eyedropper's panel: use the colour it took to fill, or to replace that colour. */
  function usePicked(where: "fill" | "replace") {
    if (where === "fill") setFillColor(colour.now);
    else setReplaceFrom(colour.now);
    openPanel(where);
  }

  function applyHsb() {
    const l = target();
    if (!l) return;
    const weights = weightsFor(l), next = [...l.adj];
    if (hsb.hue || hsb.saturation || hsb.brightness) next.push({ kind: "hsb", hue: hsb.hue, saturation: hsb.saturation, brightness: hsb.brightness, weights });
    if (hsb.contrast) next.push({ kind: "contrast", amount: hsb.contrast, weights });
    if (changeAdjustments(next, "Adjust colour")) setHsb({ hue: 0, saturation: 0, brightness: 0, contrast: 0 });
  }

  /** Every visible pixel of the layer gets the colour; an empty layer becomes that colour all over. */
  function fillAll() {
    const l = target("paint"), p = pic.current;
    if (!l || !p) return;
    const mask = onlyInSel ? selWeights(p) ?? undefined : undefined;
    const done = isEmpty(l) ? change("Fill colour", (x) => {
      const f = layerOf(solid(x.w, x.h, hexToRgb(fillColor)!, mask), l.name);
      return putLayer(x, l.id, { ...f, id: l.id, opacity: l.opacity });
    }, (x) => pixelsIn(x) + x.w * x.h) : addAdj({ kind: "fill", color: fillColor.toLowerCase() }, "Fill colour");
    if (done) usedColour(fillColor);
  }

  function replaceColor() {
    if (addAdj({ kind: "replace", from: replaceFrom.toLowerCase(), to: replaceTo.toLowerCase(), tolerance: replaceTol }, "Replace colour")) usedColour(replaceTo);
  }

  function placeOnCanvas() {
    const [w, h] = FRAMES[frameKey];
    change(`Canvas ${w}×${h}`, (p) => framePic(p, w, h, frameMargin, frameBg ? hexToRgb(frameBg) : null));
  }

  function addOutline() {
    const l = target();
    if (l && change("Outline", (p) => effectOn(p, l.id, (d) => outline(d, fx.ow, hexToRgb(fx.oc) ?? [255, 255, 255])))) usedColour(fx.oc);
  }

  function addShadow() {
    const k = Math.round(fx.sd / Math.SQRT2), l = target();
    if (l && change("Drop shadow", (p) => effectOn(p, l.id, (d) => dropShadow(d, k, k, fx.sb, fx.so, hexToRgb(fx.sc) ?? [0, 0, 0])))) usedColour(fx.sc);
  }

  function invertSel() {
    if (selection.current) setSelection(invertSelection(selection.current));
  }

  /** A menu item that acts at once. */
  function runAction(a: MenuAction) {
    if (a === "open" || a === "add") void browse(a);
    else if (a === "rotate_left") change("Rotate left", (p) => rotatePic90(p, false));
    else if (a === "rotate_right") change("Rotate right", (p) => rotatePic90(p, true));
    else if (a === "flip_h") change("Flip horizontal", (p) => flipPic(p, true));
    else if (a === "flip_v") change("Flip vertical", (p) => flipPic(p, false));
    else if (a === "trim") trim();
    else {
      // it can be taken off again in the panel
      if (addAdj({ kind: a }, a === "invert" ? "Invert" : "Greyscale")) openPanel("steps");
    }
  }

  /** The big-picture question: open it smaller, or at full size anyway. */
  function openBig(smaller: boolean) {
    const b = bigPending;
    if (!b) return;
    setBigPending(null);
    reset(b.src, smaller ? toDoc(b.img, b.to[0], b.to[1]) : toDoc(b.img, b.w, b.h));
  }

  /** Esc: one step back. False when there is nothing left to step back from. */
  function goBack(): boolean {
    if (saveOpen) setSaveOpen(false);
    else if (moving.current) moveCancel();
    else if (picking) {
      setPicking(null);
      setTool(backTo.current);
    } else if (cropRect) setCropRect(null);
    else if (path.length) setPathPts([]);
    else if (panel) setPanel(null);
    else if (selection.current) setSelection(null);
    else if (tool !== "hand") setTool("hand");
    else return false;
    return true;
  }

  // Fit the picture once the editor is on screen: after opening one (the viewport only exists once
  // React has drawn the editor) and when the tab becomes visible again.
  useEffect(() => {
    if (active && pic.current) fit();
  }, [active, source, fit]);

  return {
    state, settings, active, ts, setTouch,
    pic, shown, layer, canvases, version, original, source, size, adjustments, dirty,
    canUndo: history.current.canUndo, canRedo: history.current.canRedo, undo, redo,
    viewport, zoom, pan, setPan, fit, fitted, zoomTo, space, setSpace, cursor, setCursor, showOrig, setShowOrig,
    tool, setTool, selectTool, panel, setPanel, openPanel, picking, pickWith, picked, saveOpen, setSaveOpen, runAction, goBack,
    busy, setBusy, banner, setBanner, bigPending, openBig, typedPath, setPath,
    stacked, pickLayer, toggleLayer, renameLayer, fadeLayer, orderLayer, addEmpty, copyLayer, dropLayer,
    bgColors: tool === "background" && layer ? bgOf(layer) : [], inside, setInside, contiguous, setContiguous, removeBg, restoreAll, workerOp, wandAt,
    brushSize, setBrushSize, hardness, setHardness, opacity, setOpacity, stepBrush: (dir: 1 | -1) => setBrushSize((s) => nextBrushSize(s, dir)),
    stroke, strokeStart, strokeTo, strokeEnd, colour, setNow, swapColours, usePicked, altPick, setAltPick, edgePx, setEdgePx,
    fillColor, setFillColor, replaceFrom, setReplaceFrom, replaceTo, setReplaceTo, replaceTol, setReplaceTol, hsb, setHsb,
    applyHsb, addAdj, fillAll, replaceColor, changeAdjustments, onlyInSel, setOnlyInSel,
    path, setPathPts, finishPath, magneticTo, closedPath, setClosedPath, selection, setSelection, selOutline, selFeather, setSelFeather,
    selectionAction, invertSel, cropToSelection,
    cropRatio, setCropRatio, cropRect, setCropRect, applyCrop, resizeTo, rotateAll, rs, setRs,
    frameKey, setFrameKey, frameMargin, setFrameMargin, frameBg, setFrameBg, placeOnCanvas, fx, setFx, addOutline, addShadow,
    addFiles, browse, openPath, openFile, openImage: (blob: Blob, name: string) => openAlone(fromBlob(blob, name)), paste, close,
    moving, frame, moveStart, moveTo, moveEnd, moveCancel, nudge, sizeLayer, turnLayer, arrange, keepRatio, setKeepRatio,
    outW, outH, folderMissing, pasted, pastedFolder, saveJob, lastSave, save, pickFolder, copyImage, copyFile, copyNote,
  };
}
