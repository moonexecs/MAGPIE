// Touch Up: the slim row under the menus: the current tool's name, its quick options and one line of help.

import { CROP_RATIOS } from "../../transformOps";
import { hintFor, LASSOS, MAX_BRUSH, STROKES, TOOLS } from "../../touchupTools";
import type { TouchUpEditor } from "./useTouchUp";
import { TouchIcon } from "./TouchIcon";
import { Slider } from "./controls";

const SHORT: Record<string, string> = { lasso: "Freehand", polygon: "Polygon", magnetic: "Magnetic" };

export function OptionsRow({ ed }: { ed: TouchUpEditor }) {
  const { tool, ts, cropRect, busy } = ed;
  const hint = ed.showOrig ? "Showing the original."
    : hintFor({ tool, drawing: ed.path.length > 0, closed: !!ed.closedPath, crop: cropRect });
  return (
    <div className="tu-options" role="group" aria-label={`${TOOLS[tool].label} options`}>
      <span className="tu-options-tool"><TouchIcon name={tool} size={18} /> <b>{LASSOS.includes(tool) ? "Lasso" : TOOLS[tool].label}</b></span>
      {tool === "wand" && (
        <>
          <Slider label="Tolerance" min={0} max={100} value={ts.wand_tolerance} onChange={(v) => ed.setTouch({ wand_tolerance: v })} />
          <label className="check"><input type="checkbox" checked={ed.contiguous} onChange={(e) => ed.setContiguous(e.target.checked)} />
            Only connected pixels</label>
        </>
      )}
      {STROKES[tool] && (
        <>
          <Slider label="Size" min={1} max={MAX_BRUSH} value={ed.brushSize} onChange={ed.setBrushSize} />
          <Slider label="Hardness" min={0} max={100} value={ed.hardness} onChange={ed.setHardness} />
          {tool === "brush" && <Slider label="Opacity" min={1} max={100} value={ed.opacity} onChange={ed.setOpacity} />}
        </>
      )}
      {LASSOS.includes(tool) && (
        <div className="segmented" role="radiogroup" aria-label="Kind of lasso">
          {LASSOS.map((t) => (
            <button key={t} role="radio" aria-checked={tool === t} className={tool === t ? "on" : ""} title={`${TOOLS[t].label}: ${TOOLS[t].about}`}
                    onClick={() => ed.selectTool(t)}>{SHORT[t]}</button>
          ))}
        </div>
      )}
      {tool === "crop" && (
        <>
          <label className="tu-inline">Shape <select value={ed.cropRatio} onChange={(e) => { ed.setCropRatio(e.target.value); ed.setCropRect(null); }}>
            {Object.keys(CROP_RATIOS).map((k) => <option key={k} value={k}>{k}</option>)}
          </select></label>
          <button className="primary" disabled={!cropRect || !!busy} onClick={ed.applyCrop}>Apply crop</button>
          {cropRect && <button onClick={() => ed.setCropRect(null)}>Cancel</button>}
        </>
      )}
      <span className="tu-hint muted" title={hint}>{hint}</span>
    </div>
  );
}
