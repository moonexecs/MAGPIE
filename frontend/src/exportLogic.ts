// The export choices, shared by the Downloader (single video + batch) and the Clip
// Trimmer, kept pure so Node can test it (frontend/tests/export.test.ts). The picker itself is
// components/ExportPicker.tsx; the engine's presets are backend/magpie/engine/presets.py
// (Downloader purposes) and engine/trim_local.py (Trimmer presets, grouped by card).

import type { Catalog, Settings, TrimmerSettings, TrimPresetInfo } from "./types";

export interface ExportCard {
  id: string;
  title: string;
  sub: string;
}

/** The Downloader's cards = the server's purposes, in this order. */
export const DOWNLOADER_CARDS: ExportCard[] = [
  { id: "watch", title: "Video", sub: "MP4 that plays everywhere" },
  { id: "discord", title: "Discord ready", sub: "An MP4 under a size" },
  { id: "audio", title: "Audio only", sub: "WAV, MP3 or M4A" },
  { id: "custom", title: "Custom export…", sub: "Original, Resolve formats" },
];

/** The Trimmer's cards = trim_local.TRIM_CARDS (the presets' groups), in this order. */
export const TRIMMER_CARDS: ExportCard[] = [
  { id: "original", title: "Original", sub: "Instant copy, no re-encode" },
  { id: "discord", title: "Discord ready", sub: "An MP4 under a size" },
  { id: "fast", title: "Fast export", sub: "Quick MP4, 1080p or 720p" },
  { id: "hq", title: "High quality", sub: "Near-lossless MP4" },
  { id: "audio", title: "Audio only", sub: "MP3, WAV or M4A" },
  { id: "custom", title: "Custom export…", sub: "Resolve formats" },
];

/** Short names for the format chips. */
export const CHIP_LABELS: Record<string, string> = {
  wav: "WAV", mp3: "MP3", m4a: "M4A", fast_1080: "1080p", fast_720: "720p",
};

export const SIZE_NOTE = "1 MB = 1,000,000 bytes, as Discord counts. Two passes; the result is checked.";

// --- Downloader ------------------------------------------------------------------------------

export interface DownloaderChoice {
  purpose: string;
  preset: string;
  quality: string;
  sizeMb: number;
}

/** What the settings say the Downloader makes: the card, its preset, the quality and the size. */
export function downloaderChoice(settings: Settings, catalog: Catalog): DownloaderChoice {
  const purpose = catalog.purposes.find((p) => p.id === settings.purpose) ?? catalog.purposes[0];
  const pick = (want: unknown) => (purpose.presets.includes(want as string) ? (want as string) : purpose.presets[0]);
  const sizeMb = typeof settings.discord_mb === "number" ? settings.discord_mb : 10;
  switch (purpose.id) {
    case "audio":
      return { purpose: purpose.id, preset: pick(settings.audio_preset), quality: "best", sizeMb };
    case "custom":
      return { purpose: purpose.id, preset: pick(settings.custom_preset), quality: settings.custom_quality || purpose.default_quality, sizeMb };
    case "discord":
      return { purpose: purpose.id, preset: "fit", quality: purpose.default_quality, sizeMb };
    default:
      return { purpose: purpose.id, preset: pick("h264"), quality: settings.quality || purpose.default_quality, sizeMb };
  }
}

/** The settings change for picking a format on a card. */
export function formatPatch(purpose: string, preset: string): Partial<Settings> {
  if (purpose === "audio") return { audio_preset: preset };
  if (purpose === "custom") return { custom_preset: preset };
  return {};
}

/** The settings change for a quality (Watch and Custom export keep their own). */
export function qualityPatch(purpose: string, quality: string): Partial<Settings> {
  return purpose === "custom" ? { custom_quality: quality } : { quality };
}

// --- Discord ready (the server's fit_size, through /api/fit-estimate) -----------------------

export interface FitInfo {
  ok: boolean;
  label?: string | null;
  reason?: string | null;
  error?: string | null;
  max_seconds?: number | null;
  target_bytes: number;
  limit_bytes: number;
}

/** One line (or one warning) for the size estimate of a Discord-ready download. */
export function fitSummary(fits: FitInfo[] | null, sizeMb: number, formatBytes: (n: number) => string):
  { ok: boolean; text: string } {
  if (!fits || fits.length === 0) return { ok: true, text: `Up to ${sizeMb} MB per file` };
  const bad = fits.find((f) => !f.ok);
  if (bad) return { ok: false, text: bad.error || `This part won't fit in ${sizeMb} MB.` };
  const total = fits.reduce((s, f) => s + Math.round(f.target_bytes * 0.97), 0);
  const each = fits.length > 1 ? ` for ${fits.length} files (each under ${sizeMb} MB)` : ` (under ${sizeMb} MB)`;
  const how = fits[0].reason ? ` · ${fits[0].reason}` : "";
  return { ok: true, text: `About ${formatBytes(total)}${each}${how}` };
}

// --- Clip Trimmer ------------------------------------------------------------------------------

/** The card a Trimmer preset sits on (its group). */
export function trimCard(preset: string, presets: TrimPresetInfo[]): string {
  return presets.find((p) => p.id === preset)?.group ?? "discord";
}

/** The preset a card means right now (cards with several formats remember the last one). */
export function trimPresetFor(card: string, ts: TrimmerSettings): string {
  switch (card) {
    case "fast": return ts.fast;
    case "audio": return ts.audio;
    case "custom": return ts.more;
    case "hq": return "hq";
    case "original": return "original";
    default: return "fit";
  }
}

/** The trimmer settings change for picking a preset (also remembered on its card). */
export function trimPatch(preset: string, presets: TrimPresetInfo[]): Partial<TrimmerSettings> {
  const card = trimCard(preset, presets);
  const patch: Partial<TrimmerSettings> = { preset };
  if (card === "fast") patch.fast = preset;
  if (card === "audio") patch.audio = preset;
  if (card === "custom") patch.more = preset;
  return patch;
}
