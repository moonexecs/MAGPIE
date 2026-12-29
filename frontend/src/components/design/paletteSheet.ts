// palette.png: the swatch sheet, drawn on a <canvas> by the window (the server has no drawing
// library), then sent to the server like the Image Ripper's SVG drawings. Layout: designLogic.sheetLayout.

import { sheetLayout } from "../../designLogic";
import type { DesignColor } from "../../types";

const FONT = '"Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif';

export async function drawPaletteSheet(colors: DesignColor[], title: string, source: string): Promise<Blob> {
  const L = sheetLayout(colors, title);
  const canvas = document.createElement("canvas");
  canvas.width = L.width;
  canvas.height = L.height;
  const g = canvas.getContext("2d");
  if (!g) throw new Error("no canvas");
  g.fillStyle = "#ffffff";
  g.fillRect(0, 0, L.width, L.height);
  g.fillStyle = "#1b1d21";
  g.font = `600 22px ${FONT}`;
  g.textBaseline = "top";
  g.fillText(L.title || "Palette", 32, 30, L.width - 64);
  g.fillStyle = "#6b7079";
  g.font = `13px ${FONT}`;
  g.fillText(source.slice(0, 120), 32, 60, L.width - 64);
  for (const t of L.tiles) {
    // a checkerboard first, so a see-through colour shows as one
    g.save();
    roundRect(g, t.x, t.y, t.w, t.h, 10);
    g.clip();
    for (let y = 0; y < t.h; y += 10) for (let x = 0; x < t.w; x += 10) {
      g.fillStyle = (x + y) / 10 % 2 ? "#e6e6e6" : "#ffffff";
      g.fillRect(t.x + x, t.y + y, 10, 10);
    }
    g.fillStyle = t.hex;
    g.fillRect(t.x, t.y, t.w, t.h);
    g.restore();
    g.strokeStyle = "rgba(0,0,0,0.08)";
    roundRect(g, t.x + 0.5, t.y + 0.5, t.w - 1, t.h - 1, 10);
    g.stroke();
    g.fillStyle = t.text;
    g.font = `600 16px ${FONT}`;
    g.textBaseline = "bottom";
    g.fillText(t.hex, t.x + 12, t.y + t.h - 10, t.w - 24);
    g.textBaseline = "top";
    g.fillStyle = "#1b1d21";
    g.font = `600 13px ${FONT}`;
    g.fillText(t.role, t.x + 2, t.y + t.h + 10, t.w - 4);
    g.fillStyle = "#6b7079";
    g.font = `12px ${FONT}`;
    g.fillText(t.detail, t.x + 2, t.y + t.h + 28, t.w - 4);
  }
  const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, "image/png"));
  if (!blob) throw new Error("the drawing failed");
  return blob;
}

function roundRect(g: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  g.beginPath();
  g.moveTo(x + r, y);
  g.arcTo(x + w, y, x + w, y + h, r);
  g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r);
  g.arcTo(x, y, x + w, y, r);
  g.closePath();
}
