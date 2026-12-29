// Touch Up: pictures in and out of the editor's pixel buffers (canvas work, so not node-tested).

import type { Doc } from "../../imageOps";
import { flatten, type Pic } from "../../layerOps";

/** Decode a picture (blob) into pixels at its own size, or at `size` (the big-image downscale). */
export async function decode(blob: Blob, svg: boolean): Promise<{ img: HTMLImageElement; w: number; h: number }> {
  const url = URL.createObjectURL(blob);
  try {
    const img = new Image();
    img.decoding = "async";
    img.src = url;
    await img.decode();
    let w = img.naturalWidth, h = img.naturalHeight;
    if (svg && (!w || !h)) { w = 1024; h = 1024; }
    if (svg && w < 1024) { h = Math.round(h * 1024 / w); w = 1024; }   // small SVG icons: draw them big enough
    return { img, w, h };
  } finally {
    // the <img> keeps its decoded picture; the URL can go once drawn (revoked after use below)
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
}

export function toDoc(img: HTMLImageElement, w: number, h: number): Doc {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const g = c.getContext("2d", { willReadFrequently: true })!;
  g.imageSmoothingQuality = "high";
  g.drawImage(img, 0, 0, w, h);
  const data = g.getImageData(0, 0, w, h).data;
  const mask = new Uint8Array(w * h);
  for (let i = 0; i < w * h; i++) mask[i] = data[i * 4 + 3];
  return { w, h, pixels: new Uint8ClampedArray(data.buffer), mask };
}

/** What is seen, all visible layers on top of each other, at the picture's own size. */
export function flattenPicture(p: Pic): ImageData {
  return new ImageData(flatten(p), p.w, p.h);
}

/** The finished picture as a PNG, resized to outW × outH when that differs. */
export async function pictureToPng(d: Pic, outW: number, outH: number): Promise<Blob> {
  let c = document.createElement("canvas");
  c.width = d.w;
  c.height = d.h;
  c.getContext("2d")!.putImageData(flattenPicture(d), 0, 0);
  if (outW !== d.w || outH !== d.h) {
    const s = document.createElement("canvas");
    s.width = outW;
    s.height = outH;
    const g = s.getContext("2d")!;
    g.imageSmoothingEnabled = true;
    g.imageSmoothingQuality = "high";
    g.drawImage(c, 0, 0, outW, outH);
    c = s;
  }
  const blob = await new Promise<Blob | null>((res) => c.toBlob(res, "image/png"));
  if (!blob) throw new Error("The window couldn't draw the picture.");
  return blob;
}
