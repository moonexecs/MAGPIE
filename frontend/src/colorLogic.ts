// Touch Up's colour picker, the part without a screen: hue / saturation / brightness,
// the hex box, recent colours and the arrow keys. Tested by frontend/tests/color.test.ts.

export interface Hsv { h: number; s: number; v: number }     // 0..360, 0..1, 0..1

/** "#RRGGBB", "RRGGBB", "#RGB" or "RGB" as "#rrggbb"; null for anything else. */
export function parseHex(text: string): string | null {
  const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(text.trim());
  if (!m) return null;
  const t = m[1].toLowerCase();
  return "#" + (t.length === 3 ? t.replace(/./g, "$&$&") : t);
}

export function hsvToHex({ h, s, v }: Hsv): string {
  const f = (n: number) => {
    const k = (n + h / 60) % 6;
    return Math.round(255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1)))).toString(16).padStart(2, "0");
  };
  return "#" + f(5) + f(3) + f(1);
}

/** A colour's place in the picker. Greys have no hue and black has no saturation of its own: those
 *  come from `keep`, so the markers don't jump while a colour is dragged through grey or black. */
export function hexToHsv(hex: string, keep: Hsv = { h: 0, s: 0, v: 0 }): Hsv {
  const n = parseInt((parseHex(hex) ?? "#000000").slice(1), 16);
  const r = (n >> 16) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const v = Math.max(r, g, b), d = v - Math.min(r, g, b);
  if (!v) return { h: keep.h, s: keep.s, v: 0 };
  if (!d) return { h: keep.h, s: 0, v };
  const h = v === r ? ((g - b) / d + 6) % 6 : v === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return { h: h * 60, s: d / v, v };
}

const clamp = (n: number, hi: number) => Math.max(0, Math.min(hi, n));

/** The arrow keys on the square: ← → saturation, ↑ ↓ brightness; Shift = bigger steps. null = another key. */
export function squareKey(c: Hsv, key: string, big: boolean): Hsv | null {
  const k = big ? 0.1 : 0.01;
  if (key === "ArrowLeft") return { ...c, s: clamp(c.s - k, 1) };
  if (key === "ArrowRight") return { ...c, s: clamp(c.s + k, 1) };
  if (key === "ArrowUp") return { ...c, v: clamp(c.v + k, 1) };
  if (key === "ArrowDown") return { ...c, v: clamp(c.v - k, 1) };
  return null;
}

/** The arrow keys on the hue strip (it stops at both ends, like the mouse). */
export function hueKey(c: Hsv, key: string, big: boolean): Hsv | null {
  const k = big ? 15 : 1;
  if (key === "ArrowUp" || key === "ArrowLeft") return { ...c, h: clamp(c.h - k, 360) };
  if (key === "ArrowDown" || key === "ArrowRight") return { ...c, h: clamp(c.h + k, 360) };
  if (key === "Home") return { ...c, h: 0 };
  if (key === "End") return { ...c, h: 360 };
  return null;
}

export const MAX_RECENT = 10;

/** Recent colours with `hex` in front, each once. The same list when it is in front already. */
export function withRecent(list: string[], hex: string): string[] {
  const c = parseHex(hex);
  if (!c || list[0] === c) return list;
  return [c, ...list.filter((x) => x !== c)].slice(0, MAX_RECENT);
}
