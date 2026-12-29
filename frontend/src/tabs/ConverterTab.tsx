// The File Converter tab: local files -> another format, on this computer.
//
// Files come in three ways, all ending as opaque ids the server hands out (never paths in URLs):
//   Browse…      the window's multi-select open dialog (/api/local/pick)
//   drag & drop  files dropped from Explorer onto the window (the Python drop handler sends
//                their paths over SSE; App.tsx passes them here through addFiles)
//   a typed path "Add by path" (/api/local/probe), for the browser view and power users
//
// The batch picks one target per kind of file (Videos -> MP4, Images -> PNG, ...); any file can
// override it (click the row). The server plans every file (/api/convert/plan: remux or
// re-encode and why, the output name) and runs the jobs; they show in the shared Jobs panel.
// SVGs are drawn by this window (<canvas>) at the chosen width and uploaded as PNG first:
// the bundled FFmpeg can't read SVG.

import { forwardRef, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { api, apiBlob, ApiError } from "../api";
import { drawPng } from "../draw";
import { VirtualList } from "../components/VirtualList";
import {
  AUDIO_BITRATES, badgeClass, choiceFor, describe, effectiveOptions, effectiveTarget, fitOptions, groupsInUse,
  KIND_LABEL, kindsIn, ownOptions, targetGroup, TARGETS, type FileKind, type Override,
} from "../convertLogic";
import type { AppState, ConvGroup, ConvOptions, ConverterSettings, ConvPlan, LocalFile, Settings } from "../types";
import { formatBytes, withoutExtension } from "../util";
import { Advanced } from "../components/Advanced";
import { GifEditor } from "../components/GifEditor";
import { SaveBar } from "../components/SaveBar";

export interface ConverterHandle {
  /** Files registered by the server (dialog, drop, path, History "Convert again"). */
  addFiles: (files: LocalFile[], problems: string[], override?: Override) => void;
  /** A drop arrived; its files are being read. */
  dropStarted: (count: number) => void;
  /** Files were dropped where MAGPIE can't see their paths (the browser view). */
  noDropPaths: () => void;
  /** One step back (Esc): close the file editor. False if nothing to close. */
  goBack: () => boolean;
}

interface Props {
  state: AppState;
  settings: Settings;
  setSettings: (s: Settings) => void;
  updateSettingsSoon: (patch: Partial<Settings>) => void;
  active: boolean;
}

interface PlanRow {
  plan: ConvPlan;
  name: string | null;
  dest: string;
}

type Banner = { kind: "error" | "warn" | "info"; text: string } | null;

const DEFAULT_CONV: ConverterSettings = { targets: { image: "png", video: "mp4", audio: "mp3" }, options: {}, dest_mode: "next", dest: null };
const ROW_HEIGHT = 62;
const VIDEO_QUALITY_LABELS: Record<string, string> = {
  original: "Keep the size", "2160": "4K (2160p)", "1440": "1440p", "1080": "1080p", "720": "720p", "480": "480p",
};
const LOSSY_IMAGE = new Set(["jpg", "webp", "avif"]);
const NO_ALPHA_IMAGE = new Set(["jpg", "bmp"]);

function isKind(k: string): k is FileKind {
  return k === "image" || k === "video" || k === "audio";
}

const usable = (f: LocalFile) => !f.error && isKind(f.kind) && f.exists !== false;

function problemText(problems: string[]): string {
  if (problems.length === 1) return problems[0];
  const first = problems.slice(0, 3).join(" · ");
  return problems.length > 3 ? `${first} · and ${problems.length - 3} more` : first;
}

/** Draw an SVG at w×h on a canvas and hand the PNG to the server. */
async function rasterise(f: LocalFile, w: number, h: number): Promise<void> {
  if (!f.src) throw new Error("no source");
  const blob = await drawPng(f.src, w, h);          // the same drawing as the Image Ripper's
  await apiBlob(`/api/local/${f.id}/raster`, blob, "image/png");
}

export const ConverterTab = forwardRef<ConverterHandle, Props>(function ConverterTab(p, ref) {
  const { state, settings, setSettings, updateSettingsSoon, active } = p;
  const conv: ConverterSettings = useMemo(() => ({ ...DEFAULT_CONV, ...(settings.converter ?? {}),
    targets: { ...DEFAULT_CONV.targets, ...(settings.converter?.targets ?? {}) },
    options: { ...(settings.converter?.options ?? {}) } }), [settings.converter]);

  const [files, setFiles] = useState<LocalFile[]>([]);
  const [overrides, setOverrides] = useState<Record<string, Override>>({});
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<string | null>(null);
  const [plans, setPlans] = useState<Record<string, PlanRow>>({});
  const [planError, setPlanError] = useState<string | null>(null);
  const [banner, setBanner] = useState<Banner>(null);
  const [dropping, setDropping] = useState(0);
  const [pathText, setPathText] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [sent, setSent] = useState<Set<string>>(new Set());
  const [name, setName] = useState("");            // the typed name, while one file is converted
  const anchor = useRef<number | null>(null);

  const setConv = useCallback((patch: Partial<ConverterSettings>) => {
    updateSettingsSoon({ converter: { ...conv, ...patch } });
  }, [conv, updateSettingsSoon]);

  const setGroupOptions = useCallback((group: ConvGroup, patch: ConvOptions) => {
    setConv({ options: { ...conv.options, [group]: { ...(conv.options[group] ?? {}), ...patch } } });
  }, [conv, setConv]);

  const targetOf = useCallback((f: LocalFile) => effectiveTarget(f.kind, conv, overrides[f.id]), [conv, overrides]);
  const optionsOf = useCallback((f: LocalFile, target: string) => {
    return fitOptions(target, effectiveOptions(target, conv, ownOptions(target, overrides[f.id])));
  }, [conv, overrides]);

  // ---- adding and removing files -------------------------------------------------------------

  const addFiles = useCallback((incoming: LocalFile[], problems: string[], override?: Override) => {
    setDropping(0);
    if (incoming.length) {
      setFiles((list) => {
        const byId = new Map(list.map((f) => [f.id, f]));
        const added: LocalFile[] = [];
        for (const f of incoming) {
          if (byId.has(f.id)) byId.set(f.id, f);
          else added.push(f);
        }
        return [...list.map((f) => byId.get(f.id) ?? f), ...added];
      });
      setTicked((t) => {
        const n = new Set(t);
        for (const f of incoming) if (usable(f)) n.add(f.id);
        return n;
      });
      setSent((s) => {
        const n = new Set(s);
        for (const f of incoming) n.delete(f.id);
        return n;
      });
      if (override && (override.target || override.options)) {
        setOverrides((o) => {
          const n = { ...o };
          for (const f of incoming) n[f.id] = { ...override };
          return n;
        });
        if (incoming.length === 1) setEditing(incoming[0].id);
      }
    }
    if (problems.length) setBanner({ kind: "warn", text: problemText(problems) });
    else if (incoming.length) setBanner(null);
  }, []);

  useImperativeHandle(ref, () => ({
    addFiles,
    dropStarted: (count) => {
      setDropping(count);
      setBanner(null);
    },
    noDropPaths: () => setBanner({
      kind: "warn",
      text: "In this browser view MAGPIE can't see where dropped files are. Use Browse…, or paste the file's path below "
        + "(in Explorer: Shift + right-click the file → Copy as path). Dropping works in the MAGPIE window.",
    }),
    goBack: () => {
      if (editing) {
        setEditing(null);
        return true;
      }
      return false;
    },
  }), [addFiles, editing]);

  async function browse() {
    setBusy("browse");
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/pick", {});
      addFiles(r.files, r.problems);
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body.message });
    } finally {
      setBusy(null);
    }
  }

  async function addByPath() {
    const paths = pathText.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    if (!paths.length) return;
    setBusy("path");
    try {
      const r = await api<{ files: LocalFile[]; problems: string[] }>("/api/local/probe", { paths });
      addFiles(r.files, r.problems);
      if (r.files.length) setPathText("");
    } catch (e) {
      setBanner({ kind: "error", text: (e as ApiError).body.message });
    } finally {
      setBusy(null);
    }
  }

  function remove(ids: string[]) {
    if (!ids.length) return;
    const gone = new Set(ids);
    setFiles((list) => list.filter((f) => !gone.has(f.id)));
    setTicked((t) => new Set([...t].filter((id) => !gone.has(id))));
    setOverrides((o) => Object.fromEntries(Object.entries(o).filter(([id]) => !gone.has(id))));
    if (editing && gone.has(editing)) setEditing(null);
    api("/api/local/forget", { ids }).catch(() => undefined);
  }

  // ---- plans (the server decides; refreshed as choices change) ------------------------------------

  const planItems = useMemo(() => files.filter(usable).map((f) => {
    const target = targetOf(f)!;
    return { file_id: f.id, target, options: optionsOf(f, target) };
  }), [files, targetOf, optionsOf]);

  const folderMissing = conv.dest_mode === "folder" && !conv.dest;
  const planSeq = useRef(0);
  useEffect(() => {
    if (!planItems.length) {
      setPlans({});
      setPlanError(null);
      return;
    }
    const seq = ++planSeq.current;
    const t = window.setTimeout(() => {
      const body = { items: planItems, dest_mode: folderMissing ? "next" : conv.dest_mode, dest: conv.dest };
      api<{ plans: (PlanRow & { file_id: string })[] }>("/api/convert/plan", body)
        .then((r) => {
          if (seq !== planSeq.current) return;
          setPlans(Object.fromEntries(r.plans.map((x) => [x.file_id, { plan: x.plan, name: x.name, dest: x.dest }])));
          setPlanError(null);
        })
        .catch((e: ApiError) => seq === planSeq.current && setPlanError(e.body.message));
    }, 250);
    return () => clearTimeout(t);
  }, [planItems, conv.dest_mode, conv.dest, folderMissing]);

  // ---- ticking -------------------------------------------------------------------------------------

  function tick(i: number, shift: boolean) {
    const f = files[i];
    if (!f || !usable(f)) return;
    setTicked((t) => {
      const n = new Set(t);
      const on = !t.has(f.id);
      if (shift && anchor.current != null) {
        const [a, b] = [Math.min(anchor.current, i), Math.max(anchor.current, i)];
        for (let k = a; k <= b; k++) if (usable(files[k])) (on ? n.add(files[k].id) : n.delete(files[k].id));
      } else if (on) n.add(f.id);
      else n.delete(f.id);
      return n;
    });
    anchor.current = i;
  }

  const chosen = files.filter((f) => ticked.has(f.id) && usable(f));
  const ready = chosen.filter((f) => plans[f.id]?.plan.ok);
  const single = chosen.length === 1 ? chosen[0] : null;
  useEffect(() => setName(""), [single?.id]);
  const blocked = chosen.filter((f) => plans[f.id] && !plans[f.id].plan.ok);
  const estimate = ready.reduce((n, f) => n + (plans[f.id]?.plan.estimate ?? 0), 0);

  // ---- converting ----------------------------------------------------------------------------------

  async function convertNow() {
    if (!ready.length) return;
    setBusy("convert");
    setBanner(null);
    try {
      for (const f of ready) {
        const pl = plans[f.id].plan;
        if (pl.raster_width && f.info?.svg && pl.width && pl.height) {
          try {
            await rasterise(f, pl.width, pl.height);
          } catch (e) {
            throw new ApiError(400, { code: "svg", message: `${f.name}: this window couldn't draw the SVG (${(e as Error).message ?? e}).`, detail: "", suggest_update: false });
          }
        }
      }
      const items = ready.map((f) => {
        const target = targetOf(f)!;
        return { file_id: f.id, target, options: optionsOf(f, target), ...(single && name.trim() ? { name: name.trim() } : {}) };
      });
      const r = await api<{ jobs: unknown[]; settings: Settings }>("/api/convert", { items, dest_mode: conv.dest_mode, dest: conv.dest });
      setSettings(r.settings);
      setSent((s) => new Set([...s, ...ready.map((f) => f.id)]));
      setTicked((t) => new Set([...t].filter((id) => !ready.some((f) => f.id === id))));
      setBanner({ kind: "info", text: `Converting ${r.jobs.length} file${r.jobs.length === 1 ? "" : "s"}. Follow ${r.jobs.length === 1 ? "it" : "them"} in the Jobs panel below.` });
    } catch (e) {
      const err = e as ApiError;
      setBanner({ kind: "error", text: err.body?.message ?? String(e) });
    } finally {
      setBusy(null);
    }
  }

  // ---- what the side panel shows -------------------------------------------------------------------

  const kinds = kindsIn(files.filter(usable));
  const targetsInUse = files.filter(usable).map((f) => targetOf(f)!);
  const groups = groupsInUse(targetsInUse);
  const hasSvg = files.some((f) => f.info?.svg);
  const editFile = editing ? files.find((f) => f.id === editing) ?? null : null;
  const firstGif = files.find((f) => usable(f) && f.kind === "video" && targetOf(f) === "gif_anim");
  const advanced = groups.filter((g) => g !== "gif");

  return (
    <div className="tab-pane" hidden={!active}>
      <div className="tab-bar">
        <div className="addbar">
          <button className="primary" onClick={() => void browse()} disabled={!state.desktop || busy === "browse"}
                  title={state.desktop ? "Choose files to convert" : "The file dialog needs the MAGPIE window"}>
            Browse…
          </button>
          <input type="text" className="path-input" placeholder="…or paste a file or folder path (e.g. C:\Videos\clip.mkv)"
                 value={pathText} onChange={(e) => setPathText(e.target.value)} aria-label="File or folder path"
                 onKeyDown={(e) => e.key === "Enter" && void addByPath()} spellCheck={false} />
          <button onClick={() => void addByPath()} disabled={!pathText.trim() || busy === "path"}>Add</button>
        </div>
      </div>

      {dropping > 0 && (
        <div className="banner info" role="status"><div className="banner-text">Reading {dropping} dropped file{dropping === 1 ? "" : "s"}…</div></div>
      )}
      {banner && (
        <div className={`banner ${banner.kind}`} role={banner.kind === "error" ? "alert" : "status"}>
          <div className="banner-text">{banner.text}</div>
          <button className="icon" title="Dismiss" aria-label="Dismiss" onClick={() => setBanner(null)}>✕</button>
        </div>
      )}

      <main className="workspace">
        <section className="stage conv-stage">
          {files.length === 0 ? (
            <div className="empty-stage drop-zone">
              <h1>Convert files on this computer</h1>
              <p>Drop images, videos or audio here, or use <b>Browse…</b>. Pictures to PNG, JPG, WebP, AVIF…; videos to MP4,
                 MKV, WebM, a GIF or (under Custom export) the Resolve formats; sound to MP3, WAV, FLAC and more.</p>
              <p className="note">Nothing leaves this computer. The new files go next to the originals unless you pick a
                 folder; nothing is ever overwritten.</p>
            </div>
          ) : (
            <>
              <div className="selection-row">
                <span className="selection-total">{files.length} file{files.length === 1 ? "" : "s"} · {chosen.length} ticked</span>
                <button className="small" onClick={() => setTicked(new Set(files.filter(usable).map((f) => f.id)))}>All</button>
                <button className="small" onClick={() => setTicked(new Set())}>None</button>
                <span className="spacer" />
                <button className="small" disabled={!chosen.length} onClick={() => remove(chosen.map((f) => f.id))}>Remove ticked</button>
                <button className="small" onClick={() => remove(files.map((f) => f.id))}>Clear list</button>
              </div>
              <VirtualList
                rows={files}
                rowHeight={ROW_HEIGHT}
                rowKey={(f) => f.id}
                render={(f, i) => {
                  const pr = plans[f.id];
                  const t = usable(f) ? targetOf(f) : null;
                  const own = overrides[f.id] && (overrides[f.id].target || overrides[f.id].options);
                  return (
                    <div className={`entry conv-row${ticked.has(f.id) ? " ticked" : ""}${editing === f.id ? " editing" : ""}${usable(f) ? "" : " unavailable"}`}
                         onClick={() => usable(f) && setEditing(editing === f.id ? null : f.id)}>
                      <input type="checkbox" checked={ticked.has(f.id)} disabled={!usable(f)} aria-label={`Convert ${f.name}`}
                             onClick={(e) => { e.stopPropagation(); tick(i, e.shiftKey); }} onChange={() => undefined} />
                      {f.thumb ? <img className="entry-thumb" src={f.thumb} alt="" loading="lazy"
                                      onError={(e) => (e.currentTarget.style.visibility = "hidden")} />
                               : <div className="entry-thumb" />}
                      <div className="entry-main">
                        <div className="entry-title" title={`${f.folder}\\${f.name}`}>{f.name}</div>
                        <div className="entry-meta">
                          {f.error ? <span className="err">{f.error}</span> : <span>{describe(f.info)}</span>}
                          {!f.error && <span>{formatBytes(f.size)}</span>}
                        </div>
                      </div>
                      {t && (
                        <div className="conv-out">
                          <div className="conv-out-line">
                            <span className="conv-arrow">→</span>
                            <b>{choiceFor(t)?.label ?? t}</b>
                            {own && <span className="tag" title="This file has its own settings">own</span>}
                            {sent.has(f.id) && <span className="chip status-done">sent</span>}
                          </div>
                          {pr && <span className={`conv-badge ${badgeClass(pr.plan.mode, pr.plan.ok)}`} title={pr.plan.reason || pr.plan.error}>
                            {pr.plan.ok ? pr.plan.badge : pr.plan.error || pr.plan.badge}
                          </span>}
                        </div>
                      )}
                    </div>
                  );
                }}
              />
              <p className="note">Click a file to see what will happen to it, or to give it its own format. Shift-click ticks a range.</p>
            </>
          )}
        </section>

        <aside className="side">
          {editFile ? (
            <FileEditor file={editFile} conv={conv} override={overrides[editFile.id]} plan={plans[editFile.id]}
                        target={targetOf(editFile)!} options={optionsOf(editFile, targetOf(editFile)!)}
                        onClose={() => setEditing(null)}
                        onOverride={(ov) => { setTicked((t) => new Set(t).add(editFile.id)); setOverrides((o) => {
                          const n = { ...o };
                          if (ov && (ov.target || ov.options)) n[editFile.id] = ov;
                          else delete n[editFile.id];
                          return n;
                        }); }} />
          ) : (
            <>
              <div className="card">
                <div className="field-label">Convert to</div>
                {kinds.length === 0 && <p className="note">Add some files first.</p>}
                {kinds.map(({ kind, count }) => (
                  <label key={kind} className="field conv-target">
                    <span>{KIND_LABEL[kind]} <span className="muted">({count})</span></span>
                    <TargetSelect kind={kind} value={effectiveTarget(kind, conv)!}
                                  onChange={(v) => setConv({ targets: { ...conv.targets, [kind]: v } })} />
                  </label>
                ))}
              </div>
              {groups.map((g) => (
                <div className="card" key={g}>
                  <div className="field-label">{GROUP_TITLE[g]}</div>
                  <GroupOptions advanced={false} group={g} value={conv.options[g] ?? {}} hasSvg={hasSvg}
                                targets={targetsInUse.filter((t) => targetGroup(t) === g)}
                                onChange={(patch) => setGroupOptions(g, patch)} />
                  {g === "gif" && firstGif && (
                    <button className="gif-open" onClick={() => setEditing(firstGif.id)}>Trim, speed up or crop…</button>
                  )}
                </div>
              ))}
              {advanced.length > 0 && (
                <Advanced open={!!settings.advanced_open} onOpen={(o) => updateSettingsSoon({ advanced_open: o })}
                          hint={advanced.map((g) => ADVANCED_HINT[g]).join(", ")}>
                  {advanced.map((g) => (
                    <GroupOptions key={g} advanced group={g} value={conv.options[g] ?? {}} hasSvg={hasSvg}
                                  targets={targetsInUse.filter((t) => targetGroup(t) === g)}
                                  onChange={(patch) => setGroupOptions(g, patch)} />
                  ))}
                </Advanced>
              )}
            </>
          )}

          <SaveBar name={single ? { value: name, auto: withoutExtension(plans[single.id]?.name ?? ""), onChange: setName } : undefined}
                   folder={conv.dest_mode === "folder" ? conv.dest : null} recent={settings.recent_dirs ?? []} desktop={state.desktop}
                   places={[{ label: files.length > 1 ? "Next to the originals" : "Next to the original", on: conv.dest_mode === "next",
                              hint: single ? plans[single.id]?.dest : undefined, pick: () => setConv({ dest_mode: "next" }) }]}
                   startAt={conv.dest} onFolder={(d) => setConv({ dest_mode: "folder", dest: d })}>
            {planError && <p className="note warn">{planError}</p>}
            {blocked.length > 0 && <p className="note warn">{blocked.length} ticked file{blocked.length === 1 ? " can't" : "s can't"} be converted to the chosen format (see the red labels).</p>}
            {folderMissing && <p className="note warn">Choose the folder to save to.</p>}
            <button className="primary big save-go" disabled={!ready.length || busy === "convert" || folderMissing}
                    onClick={() => void convertNow()}>
              {busy === "convert" ? "Starting…" : ready.length > 1 ? `Convert ${ready.length} files` : "Convert"}
              {estimate > 0 && <span className="save-size">about {formatBytes(estimate)}</span>}
            </button>
          </SaveBar>
        </aside>
      </main>
    </div>
  );
});

const GROUP_TITLE: Record<ConvGroup, string> = { image: "Pictures", video: "Video", audio: "Sound", gif: "GIF" };

function TargetSelect({ kind, value, onChange, batchLabel }: { kind: FileKind; value: string; onChange: (v: string) => void; batchLabel?: string }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={`Format for ${KIND_LABEL[kind]}`}>
      {batchLabel != null && <option value="">{batchLabel}</option>}
      {TARGETS[kind].map((g) => (
        <optgroup key={g.label} label={g.label}>
          {g.choices.map((c) => <option key={c.id} value={c.id} title={c.hint}>{c.label}{c.hint ? ` — ${c.hint}` : ""}</option>)}
        </optgroup>
      ))}
    </select>
  );
}

const ADVANCED_HINT: Record<ConvGroup, string> = { image: "Transparency", video: "Re-encoding", audio: "Sample rate, re-encoding", gif: "" };

interface GroupOptionsProps {
  /** Only the rarely needed options (the Advanced section), or only the everyday ones; both when absent. */
  advanced?: boolean;
  group: ConvGroup;
  value: ConvOptions;
  targets: string[];
  hasSvg?: boolean;
  onChange: (patch: ConvOptions) => void;
}

/** The options of one target group (the batch's, or one file's own). */
function GroupOptions({ group, value: o, targets, hasSvg, onChange, advanced }: GroupOptionsProps) {
  const basic = advanced !== true, more = advanced !== false;
  if (group === "image") {
    const lossy = targets.some((t) => LOSSY_IMAGE.has(t));
    const flat = targets.length > 0 && targets.every((t) => NO_ALPHA_IMAGE.has(t));
    const keepAlpha = o.keep_alpha ?? true;
    const resize = o.resize ?? { mode: "none" as const };
    return (
      <div className="options">
        {basic && lossy && (
          <label className="field">
            <span>Quality <span className="muted">{Number(o.quality ?? 85)}</span></span>
            <input type="range" min={1} max={100} value={Number(o.quality ?? 85)} className="range-input"
                   onChange={(e) => onChange({ quality: Number(e.target.value) })} />
            <span className="note">JPG, WebP and AVIF. 100 on WebP is lossless.</span>
          </label>
        )}
        {more && !flat && (
          <label className="check">
            <input type="checkbox" checked={keepAlpha} onChange={(e) => onChange({ keep_alpha: e.target.checked })} />
            Keep transparency (PNG, WebP, AVIF, GIF, TIFF)
          </label>
        )}
        {more && (flat || !keepAlpha || targets.some((t) => NO_ALPHA_IMAGE.has(t))) && (
          <label className="field inline-field">
            <span>Background for see-through parts</span>
            <input type="color" value={o.background ?? "#ffffff"} onChange={(e) => onChange({ background: e.target.value })} />
          </label>
        )}
        {basic && <label className="field">
          <span>Size</span>
          <select value={resize.mode} onChange={(e) => onChange({ resize: { ...resize, mode: e.target.value as "none" | "fit" | "percent" } })}>
            <option value="none">Keep the size</option>
            <option value="fit">Fit inside a box (never enlarges)</option>
            <option value="percent">Scale by a percentage</option>
          </select>
        </label>}
        {basic && resize.mode === "fit" && (
          <div className="row-buttons">
            <input type="number" min={1} max={16384} placeholder="width" value={resize.width ?? ""} aria-label="Width"
                   onChange={(e) => onChange({ resize: { ...resize, width: e.target.value ? Number(e.target.value) : undefined } })} />
            ×
            <input type="number" min={1} max={16384} placeholder="height" value={resize.height ?? ""} aria-label="Height"
                   onChange={(e) => onChange({ resize: { ...resize, height: e.target.value ? Number(e.target.value) : undefined } })} />
            <span className="muted">px</span>
          </div>
        )}
        {basic && resize.mode === "percent" && (
          <div className="row-buttons">
            <input type="number" min={1} max={400} value={resize.percent ?? 100} aria-label="Percent"
                   onChange={(e) => onChange({ resize: { ...resize, percent: Number(e.target.value) || 100 } })} />
            <span className="muted">%</span>
          </div>
        )}
        {more && hasSvg && (
          <label className="field">
            <span>SVG drawing width</span>
            <div className="row-buttons">
              <input type="number" min={16} max={8192} value={o.svg_width ?? ""} aria-label="SVG width"
                     placeholder="its own" onChange={(e) => onChange({ svg_width: Number(e.target.value) || null })} />
              <span className="muted">px (the height follows)</span>
            </div>
            <span className="note">Empty: the SVG's own width (at least 1024 px).</span>
          </label>
        )}
      </div>
    );
  }
  if (group === "video") {
    return (
      <div className="options">
        {basic && <label className="field">
          <span>Resolution</span>
          <select value={(o.quality as string) ?? "original"} onChange={(e) => onChange({ quality: e.target.value })}>
            {Object.entries(VIDEO_QUALITY_LABELS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </label>}
        {more && <label className="check">
          <input type="checkbox" checked={!!o.force_encode} onChange={(e) => onChange({ force_encode: e.target.checked })} />
          Always re-encode (skip the instant remux)
        </label>}
      </div>
    );
  }
  if (group === "audio") {
    const lossy = targets.find((t) => AUDIO_BITRATES[t]);
    return (
      <div className="options">
        {basic && lossy && (
          <label className="field">
            <span>Bitrate</span>
            <select value={o.bitrate ?? ""} onChange={(e) => onChange({ bitrate: e.target.value ? Number(e.target.value) : null })}>
              <option value="">Default ({AUDIO_BITRATES[lossy][0]} kbit/s)</option>
              {AUDIO_BITRATES[lossy].map((b) => <option key={b} value={b}>{b} kbit/s</option>)}
            </select>
          </label>
        )}
        {more && <label className="field">
          <span>Sample rate</span>
          <select value={String(o.sample_rate ?? "keep")}
                  onChange={(e) => onChange({ sample_rate: e.target.value === "keep" ? "keep" : (Number(e.target.value) as 44100 | 48000) })}>
            <option value="keep">Keep</option>
            <option value="44100">44.1 kHz</option>
            <option value="48000">48 kHz (video)</option>
          </select>
        </label>}
        {more && <label className="check">
          <input type="checkbox" checked={!!o.force_encode} onChange={(e) => onChange({ force_encode: e.target.checked })} />
          Always re-encode (skip copying)
        </label>}
      </div>
    );
  }
  return (
    <div className="options">
      <div className="row-buttons">
        <label className="field">
          <span>Frame rate</span>
          <select value={o.fps ?? 15} onChange={(e) => onChange({ fps: Number(e.target.value) })}>
            {[10, 15, 20, 24, 30].map((f) => <option key={f} value={f}>{f} fps</option>)}
          </select>
        </label>
        <label className="field">
          <span>Width</span>
          <select value={o.width ?? 480} onChange={(e) => onChange({ width: Number(e.target.value) })}>
            {[...new Set([320, 480, 640, 800, 1280, o.width || 480])].sort((a, b) => a - b).map((w) => <option key={w} value={w}>{w} px</option>)}
            <option value={0}>Original</option>
          </select>
        </label>
      </div>
      <label className="check">
        <input type="checkbox" checked={o.loop ?? true} onChange={(e) => onChange({ loop: e.target.checked })} />
        Loop forever
      </label>
    </div>
  );
}

interface EditorProps {
  file: LocalFile;
  conv: ConverterSettings;
  override: Override | undefined;
  plan: PlanRow | undefined;
  target: string;
  options: ConvOptions;
  onOverride: (ov: Override | undefined) => void;
  onClose: () => void;
}

/** One file: what will happen to it, and its own format/options if wanted. */
function FileEditor({ file, conv, override, plan, target, options, onOverride, onClose }: EditorProps) {
  const kind = file.kind as FileKind;
  const group = targetGroup(target)!;
  const hasOwn = !!ownOptions(target, override);
  const batchTarget = effectiveTarget(kind, conv)!;

  function setTarget(v: string) {
    const ov: Override = { ...(override ?? {}), target: v || undefined };
    if (ov.options && targetGroup(v || batchTarget) !== (ov.group ?? group)) {
      delete ov.options; // options belong to one group (a picture's quality isn't a video's)
      delete ov.group;
    }
    onOverride(ov);
  }
  function setOwn(on: boolean) {
    onOverride({ ...(override ?? {}), options: on ? { ...(conv.options[group] ?? {}) } : undefined, group: on ? group : undefined });
  }
  function patch(p: ConvOptions) {
    const mine = ownOptions(target, override)?.options;
    onOverride({ ...(override ?? {}), options: { ...(mine ?? conv.options[group] ?? {}), ...p }, group });
  }
  const pl = plan?.plan;

  return (
    <>
      <div className="card">
        <div className="editor-head">
          <div className="field-label">This file</div>
          <span className="spacer" />
          <button className="icon" title="Close (Esc)" aria-label="Close (Esc)" onClick={onClose}>✕</button>
        </div>
        <div className="entry-title" title={`${file.folder}\\${file.name}`}>{file.name}</div>
        <p className="note block">{describe(file.info)}</p>
        <label className="field conv-target">
          <span>Convert to</span>
          <TargetSelect kind={kind} value={override?.target ?? ""} onChange={setTarget}
                        batchLabel={`Same as the others (${choiceFor(batchTarget)?.label ?? batchTarget})`} />
        </label>
        {pl && (
          <div className="plan-box">
            <span className={`conv-badge ${badgeClass(pl.mode, pl.ok)}`}>{pl.ok ? pl.badge : pl.badge || "Can't convert"}</span>
            {pl.ok ? pl.reason && <p className="note block">{pl.reason}</p> : <p className="note warn">{pl.error}</p>}
            {pl.notes.map((n) => <p key={n} className="note block">{n}</p>)}
            {pl.warnings.map((w) => <p key={w} className="note warn">⚠ {w}</p>)}
          </div>
        )}
      </div>

      {group === "gif" && file.src && <GifEditor key={file.id} file={file} options={options} onChange={patch} />}

      {(group !== "gif" || !file.src) && <div className="card">
        <label className="check">
          <input type="checkbox" checked={hasOwn} onChange={(e) => setOwn(e.target.checked)} />
          Own {GROUP_TITLE[group].toLowerCase()} settings for this file
        </label>
        {hasOwn && <div style={{ marginTop: 8 }}>
          <GroupOptions group={group} value={ownOptions(target, override)?.options ?? {}} targets={[target]} hasSvg={!!file.info?.svg} onChange={patch} />
        </div>}
        {(override?.target || hasOwn) && (
          <button className="link" style={{ marginTop: 6 }} onClick={() => onOverride(undefined)}>Use the same settings as the others</button>
        )}
      </div>}
    </>
  );
}
