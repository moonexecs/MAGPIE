// Touch Up's Web Worker: the heavy pixel operations run here so the window stays
// responsive on big pictures. Each message carries a copy of one layer's document and one operation; the
// reply hands the changed document back (buffers transferred, not copied).
//
// The window's CSP allows `worker-src 'self' blob:`; Vite bundles this file as a same-origin worker.

import {
  applyWand, defringe, feather, growShrink, removeBackground, type Doc, type RemoveOptions,
} from "./imageOps";
import { render, type Tf } from "./layerOps";
import { livewire } from "./transformOps";
import type { Pt } from "./pathOps";

export type WorkerOp =
  | { op: "remove"; options: RemoveOptions }
  | { op: "wand"; x: number; y: number; tolerance: number; contiguous: boolean; mode: "remove" | "keep" }
  | { op: "grow"; px: number }
  | { op: "feather"; px: number }
  | { op: "defringe"; px: number }
  | { op: "livewire"; a: Pt; b: Pt; snap: number }      // Magnetic lasso (doesn't change the doc)
  | { op: "render"; tf: Tf };                           // A layer resized / turned (the reply has a new size)

export interface WorkerRequest {
  id: number;
  doc: Doc;
  task: WorkerOp;
}

export interface WorkerReply {
  id: number;
  doc: Doc;
  count: number;
  points?: Pt[];
  error?: string;
}

let points: Pt[] | undefined;

function run(doc: Doc, t: WorkerOp): number {
  switch (t.op) {
    case "livewire": points = livewire(doc, t.a, t.b, 40, t.snap); return points.length;
    case "remove": return removeBackground(doc, t.options);
    case "wand": return applyWand(doc, t.x, t.y, t.tolerance, t.contiguous, t.mode);
    case "grow": growShrink(doc, t.px); return 0;
    case "feather": feather(doc, t.px); return 0;
    case "defringe": defringe(doc, t.px); return 0;
    case "render": Object.assign(doc, render(doc, t.tf)); return 0;
  }
}

self.onmessage = (e: MessageEvent<WorkerRequest>) => {
  const { id, doc, task } = e.data;
  let count = 0, error: string | undefined;
  points = undefined;
  try {
    count = run(doc, task);
  } catch (err) {
    error = String(err);
  }
  const reply: WorkerReply = { id, doc, count, points, error };
  (self as unknown as Worker).postMessage(reply, [doc.pixels.buffer, doc.mask.buffer]);
};
