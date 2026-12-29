// Touch Up: Save & Export (the button at the top right, or Ctrl+S): format, size, folder, copy.
// It stays open after saving, so the saved file can be copied. Esc or a click outside closes it.

import { useEffect, useRef } from "react";
import { editedName, FORMAT_HINTS, FORMAT_LABELS } from "../../touchupLogic";
import type { TouchUpSettings } from "../../types";
import type { TouchUpEditor } from "./useTouchUp";
import { ColorField, Slider } from "./controls";
import { TouchIcon } from "./TouchIcon";

export function SaveDialog({ ed }: { ed: TouchUpEditor }) {
  const { ts, setTouch, size, outW, outH, source, settings, state, busy, lastSave, saveJob, pasted } = ed;
  const box = useRef<HTMLDivElement>(null);
  const close = () => ed.setSaveOpen(false);
  const recent = (settings.recent_dirs as string[] | undefined) ?? [];

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLButtonElement>(".tu-save-go")?.focus();
    return () => before?.focus?.();
  }, []);

  /** Tab stays inside the dialog. */
  function onKey(e: React.KeyboardEvent) {
    if (e.key !== "Tab") return;
    const all = Array.from(box.current!.querySelectorAll<HTMLElement>("button:not(:disabled), input, select")).filter((x) => x.offsetParent);
    const i = all.indexOf(document.activeElement as HTMLElement);
    if ((e.shiftKey && i <= 0) || (!e.shiftKey && i === all.length - 1) || i < 0) {
      e.preventDefault();
      all[e.shiftKey ? all.length - 1 : 0]?.focus();
    }
  }

  return (
    <div className="confirm-backdrop" onMouseDown={(e) => e.target === e.currentTarget && close()}>
      <div ref={box} className="confirm-box tu-save" role="dialog" aria-modal="true" aria-labelledby="tu-save-title" onKeyDown={onKey}>
        <header><h2 id="tu-save-title">Save &amp; Export</h2>
          <button className="tu-iconbtn" aria-label="Close" title="Close (Esc)" onClick={close}><TouchIcon name="close" size={16} /></button></header>
        <div className="tu-save-body">
          <div className="tu-save-row"><span className="tu-save-label">Format</span><div>
            <div className="segmented" role="radiogroup" aria-label="Format">
              {(["png", "webp", "jpg"] as const).map((f) => (
                <button key={f} role="radio" aria-checked={ts.format === f} className={ts.format === f ? "on" : ""}
                        onClick={() => setTouch({ format: f })}>{FORMAT_LABELS[f]}</button>
              ))}
            </div>
            <p className="note block">{FORMAT_HINTS[ts.format]}</p>
            {ts.format === "webp" && (
              <label className="check"><input type="checkbox" checked={ts.lossless} onChange={(e) => setTouch({ lossless: e.target.checked })} /> Lossless</label>
            )}
            {(ts.format === "jpg" || (ts.format === "webp" && !ts.lossless)) && (
              <Slider label="Quality" min={40} max={100} value={ts.quality} onChange={(v) => setTouch({ quality: v })} />
            )}
            {ts.format === "jpg" && (
              <div className="tu-stack"><span className="muted">Fill transparent parts with</span>
                <ColorField ed={ed} value={ts.jpg_background} label="JPG fill colour" onChange={(v) => setTouch({ jpg_background: v })} /></div>
            )}
          </div></div>

          <div className="tu-save-row"><span className="tu-save-label">Size</span><div>
            <div className="tu-row">
              <select value={ts.size_mode} aria-label="Size"
                      onChange={(e) => setTouch({ size_mode: e.target.value as TouchUpSettings["size_mode"],
                                                  size_value: e.target.value === "percent" ? 50 : e.target.value === "width" ? 1920 : ts.size_value })}>
                <option value="as_is">As it is</option>
                <option value="width">A width</option>
                <option value="percent">A percentage</option>
              </select>
              {ts.size_mode !== "as_is" && (
                <input type="number" className="tu-num" min={1} max={ts.size_mode === "percent" ? 1000 : 16384} value={ts.size_value}
                       aria-label={ts.size_mode === "percent" ? "Percent" : "Width in pixels"}
                       onChange={(e) => setTouch({ size_value: Math.max(1, Math.min(16384, Math.round(+e.target.value || 1))) })} />
              )}
              <span className="muted">{outW} × {outH} px</span>
            </div>
            {(outW > size[0] || outH > size[1]) && <p className="note warn">Enlarging makes it soft (no AI upscaling).</p>}
          </div></div>

          <div className="tu-save-row"><span className="tu-save-label">Save to</span><div>
            <div className="segmented two" role="radiogroup" aria-label="Save to">
              <button role="radio" aria-checked={ts.dest_mode === "next"} className={ts.dest_mode === "next" ? "on" : ""}
                      onClick={() => setTouch({ dest_mode: "next" })}>{pasted ? "Images\\Edited" : "Next to the original"}</button>
              <button role="radio" aria-checked={ts.dest_mode === "folder"} className={ts.dest_mode === "folder" ? "on" : ""}
                      onClick={() => setTouch({ dest_mode: "folder", dest: ts.dest ?? settings.download_dir ?? null })}>A folder</button>
            </div>
            {ts.dest_mode === "next" ? <p className="note block tu-dest">{pasted ? ed.pastedFolder : source?.file?.folder}</p> : (
              <>
                <div className="folder-row">
                  <input type="text" value={ts.dest ?? ""} placeholder="D:\Edits\Logos" spellCheck={false}
                         aria-label="Folder to save to" onChange={(e) => setTouch({ dest: e.target.value || null })} />
                  <button onClick={() => void ed.pickFolder()} disabled={!state.desktop}>Browse…</button>
                </div>
                {recent.length > 0 && (
                  <select className="recent" value="" aria-label="Recent folders" onChange={(e) => e.target.value && setTouch({ dest: e.target.value })}>
                    <option value="">Recent folders…</option>
                    {recent.map((d) => <option key={d} value={d}>{d}</option>)}
                  </select>
                )}
              </>
            )}
            {ed.folderMissing && <p className="note warn">Choose the folder to save to.</p>}
          </div></div>
        </div>

        {ed.banner?.kind === "error" && <p className="note err" role="alert">{ed.banner.text}</p>}
        <button className="primary big tu-save-go" disabled={!!busy || ed.folderMissing} onClick={() => void ed.save()}>
          {busy === "Saving" ? "Saving…" : `Save as ${editedName(source?.name ?? null, ts.format)}`}
        </button>
        <p className="note block" role="status">
          {!lastSave ? "An existing file is never replaced: the new one gets a number."
            : saveJob?.status === "done" ? <span className="tu-saved">Saved: {saveJob.path ?? lastSave.name}</span>
            : saveJob?.status === "error" ? <span className="note err">Couldn't save: {saveJob.error?.message ?? "see the Jobs panel"}</span>
            : `Saving ${lastSave.name}…`}
        </p>
        <div className="tu-save-copy">
          <span className="muted">Or paste it somewhere:</span>
          <button onClick={() => void ed.copyImage()} title="Put the picture on the clipboard (transparency kept where the other app supports it)">Copy image</button>
          <button disabled={saveJob?.status !== "done"} onClick={() => void ed.copyFile()}
                  title={saveJob?.status === "done" ? "Put the saved file on the clipboard, ready to paste into Discord or Explorer" : "Save first"}>Copy file</button>
        </div>
        {ed.copyNote && <p className="note block" role="status">{ed.copyNote}</p>}
      </div>
    </div>
  );
}
