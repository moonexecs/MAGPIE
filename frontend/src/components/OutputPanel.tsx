// Where and how to save one video: the export choice (DownloaderExport), Advanced options, and the
// save bar (name, folder, the Download button with its size).
// Several segments can be saved as separate files or joined into one clip
// (settings.join_segments); a joined Discord-ready clip fits its TOTAL length.
//
// The name box is empty until something is typed: the file then gets the automatic name, made from
// the pattern under Advanced options (settings.filename_template), shown as the placeholder.
// The folder is remembered as soon as it is picked.

import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { Catalog, Segment, Settings } from "../types";
import { formatBytes, nameTemplate, withoutExtension } from "../util";
import { downloaderChoice, fitSummary, type FitInfo } from "../exportLogic";
import { Advanced } from "./Advanced";
import { DownloaderExport } from "./DownloaderExport";
import { NamePattern } from "./NamePattern";
import { SaveBar } from "./SaveBar";

interface Props {
  catalog: Catalog;
  settings: Settings;
  suggestedDir: string;
  desktop: boolean;
  itemId: string | null;
  songOnly?: boolean;        // SoundCloud: only sound to save
  platformId: string | null; // for the per-platform default folder (Settings)
  rates: Record<string, Record<string, number>> | null;
  totalSeconds: number | null;
  lengths: number[] | null;     // each file's length (null = unknown), for Discord ready
  segments: Segment[];
  activeSegment: Segment | null;
  fullVideo: boolean;
  busy: boolean;
  onSettings: (patch: Partial<Settings>) => void;
  onDownload: (choice: DownloadChoice) => void;
}

export interface DownloadChoice {
  preset: string;
  quality: string;
  trim: string;
  dest: string;
  template: string;
  size_mb?: number;
  join?: boolean;
}

export function OutputPanel(p: Props) {
  const { catalog } = p;
  const settings: Settings = p.songOnly ? { ...p.settings, purpose: "audio" } : p.settings;
  const { preset, quality, sizeMb } = downloaderChoice(settings, catalog);
  const fitMode = preset === "fit";
  const count = p.segments.length;
  const join = count > 1 && !!settings.join_segments;
  const files = join ? 1 : count;
  // A joined clip is one file: its name runs from the first in-point to the last out-point.
  const nameStart = join ? p.segments[0]?.start ?? null : p.activeSegment?.start ?? null;
  const nameEnd = join ? p.segments[count - 1]?.end ?? null : p.activeSegment?.end ?? null;
  const lengths = join && p.lengths ? [p.lengths.reduce((a, b) => a + b, 0)] : p.lengths;
  // The folder: this platform's own default (Settings > Per-platform folders), else the default folder.
  const ownDir = p.platformId ? settings.platform_dirs?.[p.platformId] : undefined;
  const dest = ownDir || settings.download_dir || p.suggestedDir;
  const [free, setFree] = useState<number | null>(null);
  const [folderError, setFolderError] = useState<string | null>(null);
  const [typed, setTyped] = useState("");             // this component is remounted for each video
  const [auto, setAuto] = useState("");
  const pattern = settings.filename_template;
  const template = nameTemplate(typed) ?? pattern;

  function setDest(path: string) {
    if (ownDir && p.platformId) p.onSettings({ platform_dirs: { ...settings.platform_dirs, [p.platformId]: path } });
    else p.onSettings({ download_dir: path });
  }

  // Free space for the chosen folder (its drive).
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      api<{ free: number }>("/api/free-space", { path: dest })
        .then((r) => live && (setFree(r.free), setFolderError(null)))
        .catch((e: ApiError) => live && (setFree(null), setFolderError(e.body.message)));
    }, 300);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [dest]);

  // The automatic name for the active segment (or the joined clip).
  useEffect(() => {
    if (!p.itemId) {
      setAuto("");
      return;
    }
    let live = true;
    const t = setTimeout(() => {
      api<{ name: string }>("/api/filename", {
        item_id: p.itemId, template: pattern, preset, quality,
        start: p.fullVideo ? null : nameStart, end: p.fullVideo ? null : nameEnd,
      })
        .then((r) => live && setAuto(withoutExtension(r.name)))
        .catch(() => live && setAuto(""));
    }, 250);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [p.itemId, pattern, preset, quality, nameStart, nameEnd, p.fullVideo]);

  // Discord ready: what each file would become, from the server's fit_size (before downloading).
  const [fits, setFits] = useState<FitInfo[] | null>(null);
  const lengthsKey = lengths?.map((x) => x.toFixed(2)).join(",") ?? "";
  useEffect(() => {
    setFits(null);
    if (!fitMode || !p.itemId || !lengths?.length) return;
    let live = true;
    const t = setTimeout(() => {
      api<{ fits: FitInfo[] }>("/api/fit-estimate", { item_id: p.itemId, size_mb: sizeMb, lengths })
        .then((r) => live && setFits(r.fits))
        .catch(() => live && setFits(null));
    }, 300);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [fitMode, p.itemId, sizeMb, lengthsKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const fit = fitMode ? fitSummary(fits, sizeMb, formatBytes) : null;

  const rate = p.rates?.[preset]?.[quality] ?? null;
  const estimate = fitMode
    ? (fits?.every((f) => f.ok) ? fits.reduce((s, f) => s + f.target_bytes, 0) : sizeMb * 1e6 * files)
    : rate != null && p.totalSeconds != null ? rate * p.totalSeconds + 1e6 * files : null;
  const large = estimate != null && estimate > catalog.large_file_bytes;
  const noRoom = estimate != null && free != null && estimate > free;

  const label = join ? `Download ${count} parts as one clip` : count > 1 ? `Download ${count} parts` : "Download";

  return (
    <>
    <div className="card output">
      <DownloaderExport catalog={catalog} settings={settings} onSettings={p.onSettings} rates={p.rates} songOnly={p.songOnly} />

      {count > 1 && (
        <div className="field">
          <span className="field-label">{count} parts</span>
          <div className="segmented two" role="radiogroup" aria-label="Parts">
            <button role="radio" aria-checked={!join} className={!join ? "on" : ""}
                    onClick={() => p.onSettings({ join_segments: false })} title="One file per part">Separate files</button>
            <button role="radio" aria-checked={join} className={join ? "on" : ""}
                    onClick={() => p.onSettings({ join_segments: true })}
                    title="Fetch only the parts, then join them into one clip">Join into one clip</button>
          </div>
        </div>
      )}
    </div>

    <Advanced open={!!settings.advanced_open} onOpen={(o) => p.onSettings({ advanced_open: o })} hint="Name pattern, cutting, cover art">
      <NamePattern value={pattern} onSave={(v) => p.onSettings({ filename_template: v })} />
      <label className="field">
        <span>Cutting a part in the Original format</span>
        <select value={settings.trim_mode} onChange={(e) => p.onSettings({ trim_mode: e.target.value as Settings["trim_mode"] })}>
          <option value="precise">Precise: starts exactly at your in point</option>
          <option value="fast">Fast: no re-encode, may start a little early</option>
        </select>
      </label>
      <label className="check">
        <input type="checkbox" checked={settings.embed_thumbnail} onChange={(e) => p.onSettings({ embed_thumbnail: e.target.checked })} />
        Put the thumbnail in the file as cover art
      </label>
    </Advanced>

    <SaveBar name={{ value: typed, auto, onChange: setTyped, note: files > 1 && typed.trim() ? "The files are numbered." : undefined }}
             folder={dest} recent={settings.recent_dirs ?? []} desktop={p.desktop} onFolder={setDest}>
      {folderError && <p className="note warn" role="alert">{folderError}</p>}
      {fit && !fit.ok && <p className="note warn" role="alert">{fit.text}</p>}
      {noRoom ? <p className="note warn" role="alert">This won't fit: only {formatBytes(free)} free on that drive.</p>
        : large && !fitMode && <p className="note warn">That's a large file. A lower quality or Discord ready is much smaller.</p>}
      <button className="primary big save-go" disabled={!p.itemId || p.busy || !!folderError || noRoom || (fit != null && !fit.ok)}
              title={fit?.ok ? fit.text : undefined}
              onClick={() => p.onDownload({ preset, quality, trim: settings.trim_mode, dest, template,
                                            ...(fitMode ? { size_mb: sizeMb } : {}), ...(count > 1 ? { join } : {}) })}>
        {label}{p.itemId && estimate != null && <span className="save-size">{fitMode ? "under" : "about"} {formatBytes(fitMode ? sizeMb * 1e6 * files : estimate)}</span>}
      </button>
    </SaveBar>
    </>
  );
}
