// The Downloader's export choice (single video and batch use the same block):
//   Watch          MP4, with its quality (the user downloads to watch first)
//   Discord ready  an MP4 under 10 / 25 / 50 MB / custom (the Trimmer's fit, after the fetch)
//   Audio only     WAV / MP3 / M4A
//   Custom export… Edit in Resolve (H.264 + PCM, DNxHR SQ / HQ) and Original, with their own
//                  quality and the trim mode (Fast/Precise only matters for Original)
// The cards and the size buttons are the shared ExportPicker parts (the Trimmer uses them too).

import type { Catalog, Settings } from "../types";
import { CHIP_LABELS, DOWNLOADER_CARDS, downloaderChoice, formatPatch, qualityPatch } from "../exportLogic";
import { formatBytes } from "../util";
import { ChipChoice, ExportCards, FormatList, SizeTarget } from "./ExportPicker";

export const QUALITY_LABELS: Record<string, string> = { best: "Best", "2160": "2160p (4K)", "1440": "1440p", "1080": "1080p", "720": "720p", "480": "480p" };

interface Props {
  catalog: Catalog;
  settings: Settings;
  onSettings: (patch: Partial<Settings>) => void;
  /** Per-minute sizes for the formats (one video open); absent in a batch. */
  rates?: Record<string, Record<string, number>> | null;
  label?: string;
  /** Only sound to save (SoundCloud): no format cards. */
  songOnly?: boolean;
}

export function DownloaderExport({ catalog, settings, onSettings, rates, label = "Export as", songOnly }: Props) {
  const { purpose, preset, quality, sizeMb } = downloaderChoice(settings, catalog);
  const def = catalog.purposes.find((p) => p.id === purpose)!;
  const cards = DOWNLOADER_CARDS.filter((c) => catalog.purposes.some((p) => p.id === c.id));
  const qualitySelect = (
    <label className="field export-detail">
      <span className="field-label">Quality</span>
      <select value={quality} onChange={(e) => onSettings(qualityPatch(purpose, e.target.value))}>
        {catalog.qualities.map((q) => (
          <option key={q} value={q}>{QUALITY_LABELS[q] ?? q}{purpose === "custom" && q === def.default_quality ? " (default)" : ""}</option>
        ))}
      </select>
    </label>
  );

  return (
    <div className="downloader-export">
      <div className="field-label">{label}</div>
      {!songOnly && <ExportCards cards={cards} value={purpose} onPick={(id) => onSettings({ purpose: id as Settings["purpose"] })} label={label} />}

      {purpose === "watch" && qualitySelect}

      {purpose === "discord" && (
        <>
          <SizeTarget sizes={catalog.fit_sizes ?? [10, 25, 50]} value={sizeMb} limits={catalog.fit_limits ?? [1, 4000]}
                      onChange={(mb) => onSettings({ discord_mb: mb })} />
        </>
      )}

      {purpose === "audio" && (
        <>
          <ChipChoice label="Format" value={preset} onChange={(id) => onSettings(formatPatch(purpose, id))}
                      options={def.presets.map((id) => ({ id, label: CHIP_LABELS[id] ?? catalog.presets[id].label, title: catalog.presets[id].description }))} />
        </>
      )}

      {purpose === "custom" && (
        <>
          <FormatList name="custom-format" value={preset} onChange={(id) => onSettings(formatPatch(purpose, id))}
                      options={def.presets.map((id) => {
                        const per = rates?.[id]?.[quality];
                        return {
                          id, label: catalog.presets[id].label, description: catalog.presets[id].description,
                          extra: per != null ? <span className="format-rate">≈ {formatBytes(per * 60)}/min</span> : undefined,
                        };
                      })} />
          {qualitySelect}
        </>
      )}
    </div>
  );
}
