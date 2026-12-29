// The Clip Trimmer's right-hand panel: preset, sound, where to save, what the
// server plans (size, time, names, keyframe snap, warnings), Export / Export all, and the clip's
// exported files with Copy file (to paste into Discord), Show in folder and Open.
//
// The preset belongs to the batch (settings.trimmer) unless "This clip" is picked: then the clip
// keeps its own preset and size. The sound choice is always per clip (each file has its own tracks).
//
// The presets are six cards (the shared ExportPicker, same as the Downloader's):
// Discord ready · Fast export (1080p / 720p) · High quality · Audio only (MP3 / WAV / M4A) ·
// Original · Custom export… (the Resolve formats). A card with several formats remembers the
// last one (settings.trimmer fast / audio / more).
//
// With two clips or more, "Export all as" picks Separate files or One merged video.
// A merge uses the batch's export for every clip (a clip's own preset is set aside, not lost),
// and shows the merged file's own estimate, notes and name.

import { useState } from "react";
import { api, ApiError } from "../api";
import { audioChoices, estimateLine, gpuChoice, sizeText, type Clip } from "../trimLogic";
import type { Catalog, Job, MergePlanRow, Settings, TrimmerSettings, TrimPlanInfo } from "../types";
import { formatBytes, formatTimecode, withoutExtension } from "../util";
import { Advanced } from "./Advanced";
import { NamePattern } from "./NamePattern";
import { SaveBar } from "./SaveBar";
import { CHIP_LABELS, TRIMMER_CARDS, trimCard, trimPatch, trimPresetFor } from "../exportLogic";
import { ChipChoice, ExportCards, FormatList, SizeTarget } from "./ExportPicker";

export interface PlanRow {
  plan: TrimPlanInfo;
  names: string[];
  dest: string;
}

interface Props {
  catalog: Catalog;
  settings: Settings;
  ts: TrimmerSettings;
  setTs: (patch: Partial<TrimmerSettings>) => void;
  desktop: boolean;
  nvenc: boolean | null;          // graphics card encoder; null = still being checked
  clip: Clip | null;
  clipCount: number;
  row: PlanRow | null;
  planError: string | null;
  folderMissing: boolean;
  busy: boolean;
  allReady: boolean;
  jobs: Job[];
  onClip: (fn: (c: Clip) => Clip) => void;
  onSettings: (patch: Partial<Settings>) => void;
  onSnapIn: (t: number) => void;
  onExport: () => void;
  onExportAll: () => void;
  /** Export all merges into one video. */
  merge: boolean;
  mergeRow: MergePlanRow | null;
  mergeJobs: Job[];
  onMergeAll: () => void;
}

export function TrimmerOutput(p: Props) {
  const { catalog, settings, ts, setTs, desktop, nvenc, clip, clipCount, row, planError, folderMissing, busy, allReady, jobs } = p;
  const { merge, mergeRow } = p;
  const gpu = gpuChoice(nvenc, ts.hq_gpu);
  const own = !merge && !!clip?.preset;
  const preset = clip?.preset ?? ts.preset;
  const sizeMb = own ? clip?.sizeMb ?? ts.size_mb : ts.size_mb;
  const presets = catalog.trim_presets ?? [];
  const card = trimCard(preset, presets);
  const inCard = (g: string) => presets.filter((x) => x.group === g);
  const cards = TRIMMER_CARDS.filter((c) => presets.some((x) => x.group === c.id));
  const [minMb, maxMb] = catalog.fit_limits ?? [1, 4000];
  const plan = row?.plan ?? null;
  const shown = merge ? mergeRow?.plan ?? null : plan;

  function setPreset(id: string) {
    if (own) p.onClip((c) => ({ ...c, preset: id, sizeMb: c.sizeMb ?? ts.size_mb }));
    else setTs(trimPatch(id, presets));
  }

  function pickCard(id: string) {
    // The card's remembered format: this clip's own if it's already on that card, else the batch's.
    setPreset(card === id ? preset : trimPresetFor(id, ts));
  }

  function setSize(mb: number) {
    if (!Number.isFinite(mb) || mb < minMb || mb > maxMb) return;
    if (own) p.onClip((c) => ({ ...c, sizeMb: mb }));
    else setTs({ size_mb: mb });
  }

  function setOwn(on: boolean) {
    p.onClip((c) => (on ? { ...c, preset: c.preset ?? ts.preset, sizeMb: c.sizeMb ?? ts.size_mb } : { ...c, preset: null, sizeMb: null }));
  }

  const fitSizes = catalog.fit_sizes ?? [10, 25, 50];
  const labels = plan?.audio?.labels ?? [];
  const audioOpts = audioChoices(labels);
  const segCount = clip?.segments.length ?? 0;
  const snaps = (plan?.outputs ?? []).map((o) => o.snap).filter((s): s is NonNullable<typeof s> => !!s && s.earlier > 0.0005);

  return (
    <>
      <div className="card">
        <div className="field-label">Export as</div>
        {clipCount > 1 && merge && (
          <p className="note" style={{ marginTop: 0 }}>
            The merged video uses one export for every clip{clip?.preset ? " (this clip's own choice is kept for “Export this clip only”)" : ""}.
          </p>
        )}
        {clipCount > 1 && !merge && (
          <div className="segmented two" role="radiogroup" aria-label="Preset for" style={{ marginBottom: 8 }}>
            <button role="radio" aria-checked={!own} className={!own ? "on" : ""} onClick={() => setOwn(false)}
                    title="One preset for every clip in the strip">All clips</button>
            <button role="radio" aria-checked={own} className={own ? "on" : ""} onClick={() => setOwn(true)}
                    title="A different preset for this clip only">This clip only</button>
          </div>
        )}
        <ExportCards cards={cards} value={card} onPick={pickCard} />

        {card === "discord" && (
          <SizeTarget sizes={fitSizes} value={sizeMb} limits={[minMb, maxMb]} onChange={setSize} />
        )}
        {card === "fast" && (
          <ChipChoice label="Size" value={preset} onChange={setPreset}
                      options={inCard("fast").map((x) => ({ id: x.id, label: CHIP_LABELS[x.id] ?? x.label, title: x.description }))} />
        )}
        {card === "audio" && (
          <ChipChoice label="Format" value={preset} onChange={setPreset}
                      options={inCard("audio").map((x) => ({ id: x.id, label: CHIP_LABELS[x.id] ?? x.label, title: x.description }))} />
        )}
        {card === "custom" && (
          <FormatList name="trim-custom" value={preset} onChange={setPreset}
                      options={inCard("custom").map((x) => ({ id: x.id, label: x.label, description: x.description }))} />
        )}

      </div>

      {clip && (audioOpts.length > 0 || segCount > 1) && (
        <div className="card">
          {audioOpts.length > 0 && (
            <label className="field">
              <span>Sound {labels.length > 1 && <span className="muted">({labels.length} tracks)</span>}</span>
              <select value={audioOpts.some((o) => o.value === clip.audio) ? clip.audio : "auto"}
                      onChange={(e) => p.onClip((c) => ({ ...c, audio: e.target.value }))}>
                {audioOpts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              {plan?.audio?.note && <span className="note">{plan.audio.note}</span>}
              {plan?.audio?.warning && <span className="note warn">{plan.audio.warning}</span>}
            </label>
          )}
          {segCount > 1 && (
            <div className="field">
              <span>{segCount} parts</span>
              <div className="segmented two" role="radiogroup" aria-label="Parts">
                <button role="radio" aria-checked={!ts.join} className={!ts.join ? "on" : ""} onClick={() => setTs({ join: false })}>Separate files</button>
                <button role="radio" aria-checked={ts.join} className={ts.join ? "on" : ""} onClick={() => setTs({ join: true })}>Join into one</button>
              </div>
            </div>
          )}
        </div>
      )}

      {clipCount > 1 && (
        <div className="card">
          <div className="field">
            <span className="field-label">Export all as</span>
            <div className="segmented two" role="radiogroup" aria-label="Export all as">
              <button role="radio" aria-checked={!ts.merge} className={!ts.merge ? "on" : ""} onClick={() => setTs({ merge: false })}
                      title="One file per clip (and per part)">Separate files</button>
              <button role="radio" aria-checked={ts.merge} className={ts.merge ? "on" : ""} onClick={() => setTs({ merge: true })}
                      title="Every clip in the strip's order, joined into one video">One merged video</button>
            </div>
          </div>
        </div>
      )}

      <Advanced open={!!settings.advanced_open} onOpen={(o) => p.onSettings({ advanced_open: o })} hint="Graphics card, names, what will be made">
        <label className="check" title={gpu.title}>
          <input type="checkbox" checked={gpu.checked} disabled={gpu.disabled} onChange={(e) => setTs({ hq_gpu: e.target.checked })} />
          High quality on the graphics card (faster) {gpu.note && <span className="muted">· {gpu.note}</span>}
        </label>
        <NamePattern value={settings.trim_template ?? ""} onSave={(v) => p.onSettings({ trim_template: v })} fields="{title} {in} {out} {date} {ext}" />
        {shown?.ok && (
          <div className="note plan-details">
            <div>{shown.description}</div>
            <div>{estimateLine(shown, formatBytes)}</div>
            {shown.notes.filter((n) => n !== shown.audio?.note).map((n) => <div key={n}>{n}</div>)}
          </div>
        )}
      </Advanced>

      {p.mergeJobs.length > 0 && <Exported jobs={p.mergeJobs} title="Merged" />}
      {jobs.length > 0 && <Exported jobs={jobs} />}

      <SaveBar name={clip && !merge && clipCount === 1 ? {
                 value: clip.name ?? "", auto: withoutExtension(row?.names[0] ?? ""),
                 onChange: (v) => p.onClip((c) => ({ ...c, name: v })) } : undefined}
               folder={ts.dest_mode === "folder" ? ts.dest : null} recent={settings.recent_dirs ?? []} desktop={desktop}
               places={[{ label: clipCount > 1 ? "Next to the originals" : "Next to the original", on: ts.dest_mode === "next",
                          hint: row?.dest, pick: () => setTs({ dest_mode: "next" }) }]}
               startAt={ts.dest} onFolder={(d) => setTs({ dest_mode: "folder", dest: d })}>
        {planError && <p className="note warn">{planError}</p>}
        {folderMissing && <p className="note warn">Choose the folder to save to.</p>}
        {shown && !shown.ok && <p className="note err" role="alert">{shown.error}</p>}
        {shown?.ok && shown.warnings.map((w) => <p key={w} className="note warn">{w}</p>)}
        {!merge && plan?.ok && snaps.map((s, i) => (
          <p key={i} className="note snap">
            {s.note}{" "}
            {segCount === 1 && (
              <button className="link" onClick={() => p.onSnapIn(s.cut)} title="Make the in-point match what you'll get">
                Move the in-point to {formatTimecode(s.cut)}
              </button>
            )}
          </p>
        ))}
        {merge && (
          <button className="primary big save-go" disabled={!mergeRow?.plan.ok || busy || folderMissing} onClick={p.onMergeAll}
                  title="Join every clip in the strip, in this order, into one video">
            {busy ? "Starting…" : `Merge ${clipCount} clips`}{size(mergeRow?.plan)}
          </button>
        )}
        <div className="save-pair">
          <button className={merge ? "" : "primary big save-go"} disabled={!clip || !plan?.ok || busy || folderMissing} onClick={p.onExport}
                  title="Export this clip (Ctrl+Enter)">
            {busy && !merge ? "Starting…" : `Export${clipCount > 1 ? " this clip" : ""}${merge ? " only" : ""}`}{!merge && size(plan)}
          </button>
          {clipCount > 1 && !merge && (
            <button disabled={!allReady || busy || folderMissing} onClick={p.onExportAll}
                    title={allReady ? "Export every clip in the strip" : "Some clips can't be exported with these settings"}>
              Export all {clipCount}
            </button>
          )}
        </div>
      </SaveBar>
    </>
  );
}

/** The size on the button, when the server knows it. */
function size(plan: TrimPlanInfo | null | undefined) {
  const text = plan?.ok ? sizeText(plan, formatBytes) : "";
  return text ? <span className="save-size">{text}</span> : null;
}

/** This clip's export jobs, newest first, with the actions a finished file needs. */
function Exported({ jobs, title = "Exported" }: { jobs: Job[]; title?: string }) {
  const [note, setNote] = useState<Record<string, string>>({});
  const say = (id: string, text: string) => setNote((n) => ({ ...n, [id]: text }));

  async function act(j: Job, action: "open" | "reveal") {
    try {
      await api(`/api/jobs/${j.id}/open`, { action });
    } catch (e) {
      say(j.id, (e as ApiError).body.message);
    }
  }

  async function copyFile(j: Job) {
    try {
      await api("/api/clipboard/file", { job_id: j.id });
      say(j.id, "Copied. Paste it into Discord (Ctrl+V) or Explorer.");
    } catch (e) {
      say(j.id, (e as ApiError).body.message);
    }
  }

  return (
    <div className="card exported">
      <div className="field-label">{title}</div>
      {[...jobs].reverse().map((j) => {
        const name = j.path ? j.path.split(/[\\/]/).pop() : null;
        return (
          <div key={j.id} className={"exp-row " + j.status}>
            <div className="exp-title" title={j.path ?? j.title}>
              {name ?? `${j.target_label ?? j.preset}${j.part ? ` · ${j.part}` : ""}`}
            </div>
            <div className="exp-status">
              {j.status === "queued" && "Waiting for a free slot"}
              {j.status === "running" && <>{j.label || "Working"}{j.percent != null && ` ${j.percent.toFixed(0)}%`}</>}
              {j.status === "done" && <span className="ok">{formatBytes(j.size)} · done</span>}
              {j.status === "cancelled" && "Cancelled"}
              {j.status === "error" && <span className="err">{j.error?.message}</span>}
            </div>
            {(j.status === "queued" || j.status === "running") && (
              <div className="progress"><div className={"progress-bar" + (j.percent == null ? " indeterminate" : "")}
                                             style={{ width: j.percent == null ? undefined : `${Math.max(2, j.percent)}%` }} /></div>
            )}
            {j.warnings.map((w) => <div key={w} className="warnline">{w}</div>)}
            {j.status === "done" && (
              <div className="row-buttons">
                <button className="primary small" onClick={() => void copyFile(j)} title="Copy the file itself, ready to paste">Copy file</button>
                <button className="small" onClick={() => void act(j, "reveal")}>Show in folder</button>
                <button className="small" onClick={() => void act(j, "open")}>Open</button>
              </div>
            )}
            {note[j.id] && <div className="muted">{note[j.id]}</div>}
          </div>
        );
      })}
    </div>
  );
}
