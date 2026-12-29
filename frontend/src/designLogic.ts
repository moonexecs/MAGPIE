// Design Ripper logic (pure functions, no React): labels, the palette's groups, the
// light/dark preview colours, the palette.png layout, and the guard on CSS values that
// the window draws as live previews. Tested by frontend/tests/design.test.ts.

import type {
  ContrastRow, DesignColor, DesignFormat, DesignReport, DesignScanSummary, DesignSettings, FontFamily, FontRole,
} from "./types";

/** The same defaults as backend config.DEFAULT_SETTINGS["design"]. */
export const DESIGN_DEFAULTS: DesignSettings = { formats: ["ase", "css", "json", "png"], dest_mode: "site", dest: null,
                                                 font_preview: false };

export const FORMATS: { id: DesignFormat; label: string; file: string; hint: string }[] = [
  { id: "ase", label: "Adobe swatches", file: "palette.ase", hint: "Photoshop, Illustrator, InDesign" },
  { id: "gpl", label: "GIMP palette", file: "palette.gpl", hint: "GIMP, Krita, Inkscape" },
  { id: "css", label: "CSS variables", file: "palette.css", hint: "Colours, fonts and type sizes as :root variables" },
  { id: "json", label: "Everything (JSON)", file: "design.json", hint: "The whole report, for scripts and other tools" },
  { id: "png", label: "Swatch sheet", file: "palette.png", hint: "A picture of the palette with its hex codes" },
  { id: "txt", label: "Summary (text)", file: "summary.txt", hint: "Plain text for notes, a brief or Discord" },
];

export const PHASE: Record<string, string> = {
  page: "Reading the page", css: "Reading its stylesheets", fonts: "Reading the font files",
  images: "Loading the logo and icons", deep: "Running the page in a hidden window (up to about 45 s)",
  browse: "Browse window open", collect: "Collecting", done: "",
};

export const ROLE_NAMES: Record<string, string> = {
  background: "Background", surface: "Surface", text: "Text", "muted text": "Muted text", accent: "Accent",
  border: "Border", other: "Other",
};

const USE_NAMES: Record<string, string> = {
  background: "backgrounds", text: "text", border: "borders", fill: "icons", gradient: "gradients",
  shadow: "shadows", outline: "outlines", decoration: "underlines",
};

const WEIGHT_NAMES: Record<number, string> = {
  100: "Thin", 200: "Extra Light", 300: "Light", 400: "Regular", 500: "Medium", 600: "Semi Bold", 700: "Bold",
  800: "Extra Bold", 900: "Black",
};

/** Tick or untick an export format; the list keeps FORMATS' order. */
export function toggleFormat(list: DesignFormat[], f: DesignFormat): DesignFormat[] {
  const on = new Set(list);
  if (on.has(f)) on.delete(f);
  else on.add(f);
  return FORMATS.map((x) => x.id).filter((id) => on.has(id));
}

/** The palette in three groups: the main colours, the rest in use, and colours only written in the CSS. */
export function splitPalette(colors: DesignColor[]): { main: DesignColor[]; more: DesignColor[]; cssOnly: DesignColor[] } {
  return {
    main: colors.filter((c) => c.in_use && c.main),
    more: colors.filter((c) => c.in_use && !c.main),
    cssOnly: colors.filter((c) => !c.in_use),
  };
}

/** "38 % of the page" (Deep scan), "used for text" (Deep: text has no area), "found in CSS 3×" (Quick),
 *  "only in the CSS". */
export function shareLabel(c: Pick<DesignColor, "share" | "count" | "in_use" | "uses">, measured = false): string {
  if (!c.in_use) return "only in the CSS";
  if (c.share == null) {
    if (measured) return c.uses.includes("text") ? "used for text" : "on the page";
    return `found in CSS${c.count > 1 ? ` ${c.count}×` : ""}`;
  }
  if (c.share < 0.01) return "under 1 % of the page";
  return `${Math.round(c.share * 100)} % of the page`;
}

/** "backgrounds, text · buttons, links" */
export function usesLabel(c: Pick<DesignColor, "uses" | "where">): string {
  const uses = c.uses.map((u) => USE_NAMES[u] ?? u);
  const where = c.where.filter((w) => w !== "body");
  return [uses.join(", "), where.join(", ")].filter(Boolean).join(" · ");
}

// ---- colour maths (WCAG 2.x, as backend design/color.py) ----------------------------------------

export function parseHex(hex: string): [number, number, number] | null {
  const m = /^#?([0-9a-f]{6})([0-9a-f]{2})?$/i.exec(hex.trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

export function luminance(hex: string): number {
  const rgb = parseHex(hex);
  if (!rgb) return 0;
  const [r, g, b] = rgb.map((v) => {
    const s = v / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** Black or white, whichever reads better on the colour. */
export function readableOn(hex: string): "#000000" | "#ffffff" {
  return contrast(hex, "#000000") >= contrast(hex, "#ffffff") ? "#000000" : "#ffffff";
}

const opaque = (c: DesignColor) => c.alpha >= 0.95;

/**
 * The colours for the light/dark preview strip: the main text and accent on the main background,
 * and, when the site also has a colour of the other kind (a dark band on a light site), the
 * same text on that one. Fallbacks keep it readable when a role is missing.
 */
export function previewColors(colors: DesignColor[]): {
  bg: string; text: string; accent: string; muted: string;
  alt: { bg: string; text: string; accent: string } | null;
} {
  const used = colors.filter((c) => c.in_use && opaque(c));
  const first = (role: string) => used.find((c) => c.role === role)?.hex.slice(0, 7);
  const bg = first("background") ?? first("surface") ?? "#ffffff";
  const text = first("text") ?? readableOn(bg);
  const accent = first("accent") ?? text;
  const muted = first("muted text") ?? text;
  const light = luminance(bg) > 0.4;
  const isBack = (c: DesignColor) => c.role === "background" || c.role === "surface" || c.uses.includes("background");
  const other = used.find((c) => isBack(c) && c.role !== "accent"
                               && (light ? luminance(c.hex) < 0.08 : luminance(c.hex) > 0.7));
  let alt: { bg: string; text: string; accent: string } | null = null;
  if (other) {
    const altBg = other.hex.slice(0, 7);
    const altText = contrast(bg, altBg) >= 4.5 ? bg : readableOn(altBg);
    alt = { bg: altBg, text: altText, accent: contrast(accent, altBg) >= 3 ? accent : altText };
  }
  return { bg, text, accent, muted, alt };
}

// ---- fonts -------------------------------------------------------------------------------------------

export function weightName(w: number): string {
  const near = Math.min(900, Math.max(100, Math.round(w / 100) * 100));
  return WEIGHT_NAMES[near];
}

/** "Regular (400), Bold (700)" */
export function weightsLabel(ws: number[]): string {
  return [...new Set(ws)].sort((a, b) => a - b).map((w) => `${weightName(w)} (${w})`).join(", ");
}

/** "variable 300–800, used at 800" */
export function variableLabel(f: Pick<FontFamily, "variable" | "used_weights">): string {
  if (!f.variable) return "";
  const used = [...new Set(f.used_weights)].sort((a, b) => a - b);
  return `variable ${f.variable[0]}–${f.variable[1]}${used.length ? `, used at ${used.join(", ")}` : ""}`;
}

const ROLE_SHORT: Record<string, string> = {
  body: "body", link: "links", button: "buttons", nav: "navigation", input: "inputs", small: "small print",
  quote: "quotes", code: "code",
};

/** ["h1","h2","h3","body","link"] -> "h1–h3, body, links" */
export function rolesLabel(roles: string[]): string {
  const hs = roles.filter((r) => /^h[1-6]$/.test(r)).map((r) => +r[1]).sort((a, b) => a - b);
  const parts: string[] = [];
  for (let i = 0; i < hs.length;) {
    let j = i;
    while (j + 1 < hs.length && hs[j + 1] === hs[j] + 1) j++;
    parts.push(j > i ? `h${hs[i]}–h${hs[j]}` : `h${hs[i]}`);
    i = j + 1;
  }
  for (const r of roles) if (!/^h[1-6]$/.test(r)) parts.push(ROLE_SHORT[r] ?? r);
  return parts.join(", ");
}

/** "48 px · 3 rem" ("16 px · 1 rem (browser default)" when the page didn't set it) */
export function sizeLabel(r: Pick<FontRole, "size_px" | "size_rem" | "size_guessed">): string {
  if (r.size_px == null) return "";
  const rem = r.size_rem != null ? ` · ${+r.size_rem.toFixed(3)} rem` : "";
  return `${+r.size_px.toFixed(1)} px${rem}${r.size_guessed ? " (browser default)" : ""}`;
}

/** The generic family that stands in for a font in the samples (the site's file is opt-in). */
export function fallbackFor(category: string, stack: string[] = []): string {
  const generic = stack.find((s) => ["serif", "sans-serif", "monospace", "cursive"].includes(s.toLowerCase()));
  if (generic) return generic.toLowerCase();
  const c = category.toLowerCase();
  return c === "serif" ? "serif" : c === "monospace" ? "monospace" : c === "handwriting" ? "cursive" : "sans-serif";
}

/** A FontFace name for a cached file: only letters, digits and dashes. */
export function previewFamily(fid: string): string {
  return `magpie-preview-${fid.replace(/[^A-Za-z0-9-]/g, "")}`;
}

export function contrastLabel(r: Pick<ContrastRow, "ratio">): string {
  return `${r.ratio >= 10 ? r.ratio.toFixed(1) : r.ratio.toFixed(2)}:1`;
}

// ---- CSS values drawn as previews -------------------------------------------------------------------

/**
 * A value from the page (a shadow, a gradient, a radius) the window may put in a style for its
 * live preview: no url() (the window never fetches anything for a preview), nothing that
 * isn't a plain declaration value, and not absurdly long.
 */
export function safePreviewCss(v: string): string | null {
  const s = v.trim();
  if (!s || s.length > 400) return null;
  if (/url\s*\(|image-set|expression|javascript:|@import|[;{}<>\\]|\/\*/i.test(s)) return null;
  return s;
}

/** "4 · 8 · 16 · 24" */
export function spacingLine(sp: number[]): string {
  return sp.join(" · ");
}

export function breakpointLabel(b: { kind: "min" | "max"; px: number }): string {
  return `${b.kind === "min" ? "from" : "up to"} ${b.px} px`;
}

// ---- palette.png ------------------------------------------------------------------------------------

export interface SheetTile { x: number; y: number; w: number; h: number; hex: string; text: string; role: string; detail: string }

/**
 * Where everything goes on palette.png: a title line, then the colours in rows of up to six
 * tiles (a swatch with the hex on it, the role and rgb() below). Drawn by paletteSheet.ts.
 */
export function sheetLayout(colors: DesignColor[], title: string): {
  width: number; height: number; title: string; tiles: SheetTile[];
} {
  const list = colors.slice(0, 48);
  const cols = Math.max(1, Math.min(6, list.length));
  const tileW = 180, swatchH = 130, infoH = 52, gap = 16, pad = 32, head = 64;
  const rows = Math.ceil(list.length / cols) || 1;
  const width = pad * 2 + cols * tileW + (cols - 1) * gap;
  const height = pad + head + rows * (swatchH + infoH) + (rows - 1) * gap + pad;
  const tiles = list.map((c, i) => ({
    x: pad + (i % cols) * (tileW + gap),
    y: pad + head + Math.floor(i / cols) * (swatchH + infoH + gap),
    w: tileW, h: swatchH, hex: c.hex.toUpperCase(), text: c.label || readableOn(c.hex),
    role: ROLE_NAMES[c.role] ?? c.role, detail: c.rgb,
  }));
  return { width, height, title: title.slice(0, 80), tiles };
}

// ---- the scan ---------------------------------------------------------------------------------------

/** Only colours, fonts and tokens so far: is the report thin enough to push Deep scan harder? */
export function thinReport(s: Pick<DesignScanSummary, "modes">, colorsInUse: number, roles: number): boolean {
  return !s.modes.includes("deep") && (colorsInUse < 3 || roles < 2);
}

export function siteFolder(base: string, site: string | undefined): string {
  return `${base}\\Design\\${site ?? "<site>"}`;
}

/** Whether a card has anything to show (empty cards are left out, and so are their jump buttons). */
export function sectionHasContent(r: DesignReport, id: string): boolean {
  switch (id) {
    case "type": return r.fonts.roles.length > 0;
    case "contrast": return r.contrast.length > 0;
    case "tokens": return Object.values(r.tokens).some((l) => l.length > 0);
    case "effects": return r.effects.shadows.length + r.effects.gradients.length + r.effects.radii.length > 0;
    case "layout": return r.layout.spacing.length > 0 || r.layout.max_width != null || r.layout.breakpoints.length > 0;
    case "built": return r.built_with.length > 0;
    default: return true;                       // palette, fonts, brand: always shown (they say when empty)
  }
}
