// Touch Up: the panel on the right. It shows only what the current tool or menu item needs
// (touchupTools.ts sectionsFor). The column stacks boxes: Colour (for the Brush and the eyedropper)
// above Properties, and Layers (Layers.tsx) below it.

import { useEffect, useState, type ReactNode } from "react";
import { adjustmentLabel, hexToRgb, rgbToHex } from "../../imageOps";
import { frameOf, isEmpty } from "../../layerOps";
import { panelTitle, sectionsFor, showsColour, type Section, type Tool } from "../../touchupTools";
import { FRAMES, type TouchUpEditor } from "./useTouchUp";
import { ColorPicker, HexBox } from "./ColorPicker";
import { ColorField, Slider } from "./controls";
import { Layers } from "./Layers";
import { TouchIcon, type TouchIconName } from "./TouchIcon";

function PanelBox({ title, onClose, children }: { title: string; onClose?: () => void; children: ReactNode }) {
  return (
    <section className="tu-panel" aria-label={title}>
      <header><h2>{title}</h2>
        {onClose && <button className="tu-iconbtn" title="Close this panel (Esc)" aria-label="Close this panel" onClick={onClose}><TouchIcon name="close" size={15} /></button>}
      </header>
      <div className="tu-panel-body">{children}</div>
    </section>
  );
}

export function Properties({ ed }: { ed: TouchUpEditor }) {
  const { tool, panel, selOutline, adjustments } = ed;
  const sections = sectionsFor(tool, panel, !!selOutline, adjustments.length);
  return (
    <aside className="tu-panels" aria-label="Panels">
      {showsColour(tool, panel, ed.picking) && <PanelBox title="Colour"><Colour ed={ed} /></PanelBox>}
      {sections.length > 0 && <PanelBox title={panelTitle(tool, panel, !!selOutline)} onClose={panel ? () => ed.setPanel(null) : undefined}>
        {sections.map((s, i) => {
          const Part = SECTIONS[s];
          return <div key={s} className={"tu-section" + (i ? " more" : "")}><Part ed={ed} /></div>;
        })}
      </PanelBox>}
      <Layers ed={ed} />
    </aside>
  );
}

type Part = (p: { ed: TouchUpEditor }) => ReactNode;
const single = (ed: TouchUpEditor) => ed.shown?.layers.length === 1;

/** The current colour (what the Brush paints with), the second one behind it, and the picker. */
const Colour: Part = ({ ed }) => {
  const { now, other, recent } = ed.colour, on = ed.picking === "paint";
  return (
    <>
      <div className="tu-color">
        <div className="tu-pair">
          <button className="tu-pair-b" style={{ background: other }} title={`Second colour ${other}: click to use it (X)`}
                  aria-label={`Second colour ${other}, click to use it`} onClick={ed.swapColours} />
          <span className="tu-pair-a" style={{ background: now }} title={`Current colour ${now}`} />
        </div>
        <button className="tu-iconbtn" title="Swap the two colours (X)" aria-label="Swap the two colours" aria-keyshortcuts="X" onClick={ed.swapColours}>
          <TouchIcon name="swap" size={16} /></button>
        <HexBox value={now} label="Current colour" onChange={ed.setNow} />
        {ed.tool !== "eyedropper" || on ? (
          <button className={"tu-iconbtn" + (on ? " on" : "")} title="Pick it from the picture (or Alt+click with the Brush)" aria-pressed={on}
                  aria-label="Pick the current colour from the picture" onClick={() => ed.pickWith("paint")}><TouchIcon name="eyedropper" size={16} /></button>
        ) : null}
      </div>
      <ColorPicker value={now} recent={recent} onChange={ed.setNow} />
    </>
  );
};

/** The Brush, Eraser and Restore brush only work inside a selection: say so, and offer to drop it. */
const Limits: Part = ({ ed }) => (
  <>
    <p className="note block">{ed.tool === "brush" ? "Paints" : ed.tool === "eraser" ? "Erases" : "Restores"} only inside the selection.</p>
    <button onClick={() => ed.setSelection(null)} title="Drop the selection (Esc)">Deselect</button>
  </>
);

const Baking: Part = () => (
  <p className="note block">Your colour changes become part of the picture once you paint, so the paint keeps its own colour. Undo brings them back.</p>
);

/** The eyedropper on its own: what to do with the colour it took. */
const Picked: Part = ({ ed }) => (
  <>
    <button onClick={() => ed.selectTool("brush")}>Paint with it</button>
    <button onClick={() => ed.usePicked("replace")}>Replace it in the picture…</button>
    <button onClick={() => ed.usePicked("fill")}>Fill the picture with it…</button>
  </>
);

/** Nothing picked yet (Hand): the common jobs, one click each. */
const START: { label: string; note: string; icon: TouchIconName; tool?: Tool; panel?: "resize" | "fill" }[] = [
  { label: "Remove the background", note: "Plain backgrounds, one click", icon: "background", tool: "background" },
  { label: "Cut something out", note: "Trace around it with the pen", icon: "pen", tool: "pen" },
  { label: "Draw or erase", note: "Paint with any colour", icon: "brush", tool: "brush" },
  { label: "Change the colour", note: "Make a logo white, for example", icon: "palette", panel: "fill" },
  { label: "Crop", note: "Keep only a part", icon: "crop", tool: "crop" },
  { label: "Resize", note: "Type a width, height or percent", icon: "resize", panel: "resize" },
];

const Start: Part = ({ ed }) => (
  <>
    <div className="tu-jobs">
      {START.map((s) => (
        <button key={s.label} onClick={() => (s.tool ? ed.selectTool(s.tool) : ed.openPanel(s.panel!))}>
          <TouchIcon name={s.icon} /><span><b>{s.label}</b><small>{s.note}</small></span>
        </button>
      ))}
    </div>
    <p className="note block">More in the Image, Adjust and Effects menus. Hold the pointer over a tool to see its name.</p>
  </>
);

const Background: Part = ({ ed }) => (
  <>
    <div className="tu-swatches" aria-label="Background colours">
      {ed.bgColors.length ? ed.bgColors.map((c) => (
        <span key={rgbToHex(c.rgb)} className="tu-swatch" style={{ background: rgbToHex(c.rgb) }}
              title={`${rgbToHex(c.rgb)} · ${Math.round(c.share * 100)} % of the edges`} />
      )) : null}
      <span className="muted tu-small">{ed.bgColors.length ? "found on the picture's edges" : "The edges are transparent."}</span>
    </div>
    <Slider label="Tolerance" min={0} max={100} value={ed.ts.tolerance} onChange={(v) => ed.setTouch({ tolerance: v })} />
    <label className="check"><input type="checkbox" checked={ed.inside} onChange={(e) => ed.setInside(e.target.checked)} />
      Also inside shapes (holes in letters)</label>
    <button className="primary big" disabled={!!ed.busy} onClick={() => void ed.removeBg()}>Remove background</button>
  </>
);

const Edges: Part = ({ ed }) => {
  const { busy, edgePx, workerOp } = ed;
  return (
    <>
      <h3>Clean up the edges</h3>
      <Slider label="Pixels" min={1} max={20} value={edgePx} onChange={ed.setEdgePx} />
      <div className="tu-grid2">
        <button disabled={!!busy} onClick={() => void workerOp({ op: "feather", px: edgePx }, "Feather")} title="Soften the edge">Feather</button>
        <button disabled={!!busy} onClick={() => void workerOp({ op: "defringe", px: edgePx }, "Defringe")}
                title="Remove dark or light halos left by JPEG">Defringe</button>
        <button disabled={!!busy} onClick={() => void workerOp({ op: "grow", px: -edgePx }, "Shrink")} title="Cut the edge in">Shrink</button>
        <button disabled={!!busy} onClick={() => void workerOp({ op: "grow", px: edgePx }, "Grow")} title="Push the edge out">Grow</button>
      </div>
      <button className="link tu-restore" disabled={!!busy} onClick={ed.restoreAll}
              title="The whole picture again: takes back erasing, removed backgrounds and paint">Bring everything back</button>
    </>
  );
};

const Cutout: Part = ({ ed }) => (
  <p className="note block">{ed.tool === "pen" ? "Trace" : "Draw"} around something. Then you can cut it out, remove it, or recolour only that part.</p>
);

const OnlyInSelection: Part = ({ ed }) => (ed.selOutline ? (
  <label className="check"><input type="checkbox" checked={ed.onlyInSel} onChange={(e) => ed.setOnlyInSel(e.target.checked)} />
    Only inside the selection</label>
) : null);

const Selection: Part = ({ ed }) => (
  <>
    <Slider label="Feather" min={0} max={20} value={ed.selFeather} onChange={ed.setSelFeather} />
    <button className="primary big" onClick={() => ed.selectionAction("cut", "Cut out")} title="Keep only what's inside the selection">Cut out</button>
    {single(ed) && (
      <button onClick={() => ed.selectionAction("cut", "Cut out", true)} title="Cut out, then trim to it: ready to save">Cut out and trim</button>
    )}
    <button onClick={() => ed.selectionAction("remove", "Remove selection")} title="Delete what's inside the selection">Remove what's inside</button>
    <button onClick={ed.cropToSelection} title="Crop the picture to the selection's box (nothing is made transparent)">Crop to the selection</button>
    <div className="tu-grid2">
      <button onClick={ed.invertSel} title="Select everything else instead">Invert</button>
      <button onClick={() => ed.setSelection(null)} title="Drop the selection (Esc)">Deselect</button>
    </div>
    <OnlyInSelectionNote ed={ed} />
  </>
);

const OnlyInSelectionNote: Part = ({ ed }) => (
  <label className="check"><input type="checkbox" checked={ed.onlyInSel} onChange={(e) => ed.setOnlyInSel(e.target.checked)} />
    Colour changes only inside the selection</label>
);

const Crop: Part = ({ ed }) => (
  <>
    {ed.cropRect ? <p className="tu-big">{ed.cropRect[2]} × {ed.cropRect[3]} px</p>
      : <p className="note block">No box yet. The part inside the box is kept.</p>}
    <button disabled={!!ed.busy} onClick={() => ed.runAction("trim")} title="Crop to the visible picture (after removing a background)">Trim transparent edges</button>
    {ed.selOutline && <button onClick={ed.cropToSelection}>Crop to the selection</button>}
  </>
);

const clampPx = (v: string) => Math.max(1, Math.min(16384, Math.round(+v || 1)));

const Resize: Part = ({ ed }) => {
  const { rs, setRs, size, busy } = ed;
  const w = rs.w || size[0], h = rs.h || size[1];
  return (
    <>
      <div className="tu-fields">
        <label>Width <input type="number" min={1} max={16384} value={w} aria-label="New width"
          onChange={(e) => { const v = clampPx(e.target.value); setRs({ ...rs, w: v, h: rs.lock ? Math.max(1, Math.round((v * size[1]) / size[0])) : h }); }} /> <span>px</span></label>
        <label>Height <input type="number" min={1} max={16384} value={h} aria-label="New height"
          onChange={(e) => { const v = clampPx(e.target.value); setRs({ ...rs, h: v, w: rs.lock ? Math.max(1, Math.round((v * size[0]) / size[1])) : w }); }} /> <span>px</span></label>
        <label>Scale <input type="number" min={1} max={1000} aria-label="Percent" value={Math.round((w / Math.max(1, size[0])) * 100)}
          onChange={(e) => { const k = Math.max(1, Math.min(1000, +e.target.value || 100)) / 100;
                             setRs({ ...rs, w: Math.max(1, Math.round(size[0] * k)), h: Math.max(1, Math.round(size[1] * k)) }); }} /> <span>%</span></label>
      </div>
      <label className="check"><input type="checkbox" checked={rs.lock} onChange={(e) => setRs({ ...rs, lock: e.target.checked })} /> Keep the proportions</label>
      {(w > size[0] || h > size[1]) && <p className="note warn">Enlarging makes it soft (no AI upscaling).</p>}
      <button className="primary big" disabled={!!busy || (w === size[0] && h === size[1])}
              onClick={() => ed.resizeTo(w, h)}>Resize</button>
    </>
  );
};

const Rotate: Part = ({ ed }) => {
  const { rs, setRs, busy } = ed;
  return (
    <>
      <div className="tu-fields">
        <label>Angle <input type="number" min={-360} max={360} step={0.5} value={rs.deg} aria-label="Rotate by degrees"
          onChange={(e) => setRs({ ...rs, deg: Math.max(-360, Math.min(360, +e.target.value || 0)) })} /> <span>°</span></label>
      </div>
      <p className="note block">Clockwise; a minus turns it the other way. The new corners are transparent.</p>
      <button className="primary big" disabled={!!busy || !rs.deg}
              onClick={() => ed.rotateAll(rs.deg)}>Rotate</button>
    </>
  );
};

const Canvas: Part = ({ ed }) => (
  <>
    <p className="note block">Puts the picture in the middle of a standard size: a wallpaper or a post.</p>
    <select value={ed.frameKey} aria-label="Canvas size" onChange={(e) => ed.setFrameKey(e.target.value)}>
      {Object.keys(FRAMES).map((k) => <option key={k} value={k}>{k}</option>)}
    </select>
    <Slider label="Margin" min={0} max={40} unit=" %" value={ed.frameMargin} onChange={ed.setFrameMargin} />
    <label className="check"><input type="checkbox" checked={ed.frameBg !== null} onChange={(e) => ed.setFrameBg(e.target.checked ? "#000000" : null)} />
      Background colour</label>
    {ed.frameBg !== null && <ColorField ed={ed} value={ed.frameBg} label="Canvas colour" what="frame" onChange={ed.setFrameBg} />}
    <button className="primary big" disabled={!!ed.busy} onClick={ed.placeOnCanvas}>Place on {FRAMES[ed.frameKey].join("×")}</button>
  </>
);

const Fill: Part = ({ ed }) => (
  <>
    <p className="note block">Every visible pixel gets this colour. Good for logos.</p>
    <div className="tu-grid2">
      <button onClick={() => ed.setFillColor("#ffffff")} className={ed.fillColor === "#ffffff" ? "on" : ""}>White</button>
      <button onClick={() => ed.setFillColor("#000000")} className={ed.fillColor === "#000000" ? "on" : ""}>Black</button>
    </div>
    <ColorField ed={ed} value={ed.fillColor} label="Fill colour" what="fill" onChange={ed.setFillColor} />
    <OnlyInSelection ed={ed} />
    <button className="primary big" disabled={!hexToRgb(ed.fillColor)} onClick={ed.fillAll}>Fill</button>
  </>
);

const Replace: Part = ({ ed }) => (
  <>
    <div className="tu-stack"><span className="muted">Change this colour</span>
      <ColorField ed={ed} value={ed.replaceFrom} label="Colour to replace" what="replace_from" onChange={ed.setReplaceFrom} /></div>
    <div className="tu-stack"><span className="muted">to this one</span>
      <ColorField ed={ed} value={ed.replaceTo} label="New colour" what="replace_to" onChange={ed.setReplaceTo} /></div>
    <Slider label="Tolerance" min={0} max={100} value={ed.replaceTol} onChange={ed.setReplaceTol} />
    <OnlyInSelection ed={ed} />
    <button className="primary big" disabled={!hexToRgb(ed.replaceFrom) || !hexToRgb(ed.replaceTo)} onClick={ed.replaceColor}>Replace</button>
  </>
);

const Hsb: Part = ({ ed }) => {
  const { hsb, setHsb } = ed;
  const changed = hsb.hue || hsb.saturation || hsb.brightness || hsb.contrast;
  return (
    <>
      {(["hue", "saturation", "brightness", "contrast"] as const).map((k) => (
        <Slider key={k} label={k[0].toUpperCase() + k.slice(1)} min={k === "hue" ? -180 : -100} max={k === "hue" ? 180 : 100}
                value={hsb[k]} onChange={(v) => setHsb({ ...hsb, [k]: v })} />
      ))}
      <OnlyInSelection ed={ed} />
      <button className="primary big" disabled={!changed} onClick={ed.applyHsb}>Apply</button>
    </>
  );
};

const Steps: Part = ({ ed }) => (
  <>
    {ed.panel !== "steps" && <h3>Colour steps</h3>}
    {ed.adjustments.length === 0 ? <p className="note block">No colour changes.</p> : (
      <ol className="tu-adjust">
        {ed.adjustments.map((a, i) => (
          <li key={i}>
            <span>{adjustmentLabel(a)}</span>
            <button className="tu-iconbtn" aria-label={`Remove ${adjustmentLabel(a)}`} title="Remove this step"
                    onClick={() => ed.changeAdjustments(ed.adjustments.filter((_, j) => j !== i), "Remove colour step")}><TouchIcon name="close" size={14} /></button>
          </li>
        ))}
      </ol>
    )}
    {ed.panel === "steps" && <OnlyInSelection ed={ed} />}
  </>
);

const Outline: Part = ({ ed }) => {
  const { fx, setFx } = ed;
  return (
    <>
      <Slider label="Width" min={1} max={40} value={fx.ow} onChange={(v) => setFx({ ...fx, ow: v })} />
      <ColorField ed={ed} value={fx.oc} label="Outline colour" what="outline" onChange={(v) => setFx({ ...fx, oc: v })} />
      <button className="primary big" disabled={!!ed.busy} onClick={ed.addOutline}>Add outline</button>
      <p className="note block">Goes around the visible picture, so remove the background first.{single(ed) && " The picture gets a little bigger."}</p>
    </>
  );
};

const Shadow: Part = ({ ed }) => {
  const { fx, setFx } = ed;
  return (
    <>
      <Slider label="Distance" min={0} max={60} value={fx.sd} onChange={(v) => setFx({ ...fx, sd: v })} />
      <Slider label="Softness" min={0} max={60} value={fx.sb} onChange={(v) => setFx({ ...fx, sb: v })} />
      <Slider label="Strength" min={5} max={100} value={fx.so} onChange={(v) => setFx({ ...fx, so: v })} />
      <ColorField ed={ed} value={fx.sc} label="Shadow colour" what="shadow" onChange={(v) => setFx({ ...fx, sc: v })} />
      <button className="primary big" disabled={!!ed.busy} onClick={ed.addShadow}>Add drop shadow</button>
      <p className="note block">Falls behind the visible picture, so remove the background first.{single(ed) && " The picture gets a little bigger."}</p>
    </>
  );
};

/** A number that is used on Enter or when leaving the box, not while typing. */
function NumberBox({ label, unit, value, min, max, off, onChange }: {
  label: string; unit: string; value: number; min: number; max: number; off: boolean; onChange: (v: number) => void;
}) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  function done() {
    const v = Math.max(min, Math.min(max, +text));
    if (!text.trim() || !Number.isFinite(v)) setText(String(value));
    else {
      setText(String(v));
      if (v !== value) onChange(v);
    }
  }
  return (
    <label>{label} <input type="number" min={min} max={max} value={text} disabled={off} aria-label={`Layer ${label.toLowerCase()}`}
      onChange={(e) => setText(e.target.value)} onBlur={done} onKeyDown={(e) => { if (e.key === "Enter") done(); }} /> <span>{unit}</span></label>
  );
}

/** The Move tool: the active layer's size and angle in numbers, and the common one-click changes. */
const LayerPart: Part = ({ ed }) => {
  const l = ed.layer;
  if (!l) return null;
  if (isEmpty(l) || !l.visible) {
    return <p className="note block">“{l.name}” is {isEmpty(l) ? "empty: there's nothing to move yet" : "hidden: show it with the eye in Layers"}.</p>;
  }
  const t = ed.frame?.id === l.id ? ed.frame.tf : frameOf(l), w = Math.max(1, Math.round(t.w)), h = Math.max(1, Math.round(t.h)), off = !!ed.busy;
  const own = l.src ? l.src.doc : l.doc;
  return (
    <>
      <div className="tu-fields">
        <NumberBox label="Width" unit="px" min={1} max={16384} value={w} off={off} onChange={(v) => ed.sizeLayer(v, null)} />
        <NumberBox label="Height" unit="px" min={1} max={16384} value={h} off={off} onChange={(v) => ed.sizeLayer(null, v)} />
        <NumberBox label="Angle" unit="°" min={-360} max={360} value={Math.round(t.deg * 10) / 10} off={off} onChange={ed.turnLayer} />
      </div>
      <label className="check"><input type="checkbox" checked={ed.keepRatio} onChange={(e) => ed.setKeepRatio(e.target.checked)} /> Keep the proportions</label>
      <div className="tu-grid2">
        <button disabled={off} onClick={() => ed.arrange("fit")} title="As big as fits into the picture, in the middle">Fit</button>
        <button disabled={off} onClick={() => ed.arrange("centre")} title="To the middle of the picture">Centre</button>
        <button disabled={off} onClick={() => ed.arrange("flip_h")} title="Mirror this layer left to right">Flip ↔</button>
        <button disabled={off} onClick={() => ed.arrange("flip_v")} title="Mirror this layer top to bottom">Flip ↕</button>
      </div>
      <button className="link tu-restore" disabled={off || (w === own.w && h === own.h)} onClick={() => ed.arrange("original")}
              title="Back to the size it had before it was resized">Original size ({own.w} × {own.h})</button>
    </>
  );
};

const SECTIONS: Record<Section, Part> = {
  start: Start, background: Background, edges: Edges, cutout: Cutout, selection: Selection, crop: Crop, resize: Resize, rotate: Rotate,
  canvas: Canvas, fill: Fill, replace: Replace, hsb: Hsb, steps: Steps, outline: Outline, shadow: Shadow,
  layer: LayerPart, limits: Limits, baking: Baking, picked: Picked,
};
