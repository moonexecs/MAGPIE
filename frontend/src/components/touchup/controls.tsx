// Small controls shared by Touch Up's panels.

import { useEffect, useState, type RefObject } from "react";
import type { Pick, TouchUpEditor } from "./useTouchUp";
import { ColorPicker, HexBox } from "./ColorPicker";
import { TouchIcon } from "./TouchIcon";

export function Slider({ label, value, min, max, unit = "", onChange }: {
  label: string; value: number; min: number; max: number; unit?: string; onChange: (v: number) => void;
}) {
  return (
    <label className="tu-slider">{label} <input type="range" min={min} max={max} value={value}
      onChange={(e) => onChange(+e.target.value)} /> <span>{value}{unit}</span></label>
  );
}

/** A colour button that opens the picker under it, the hex code, and "pick it from the picture" (with `what`). */
export function ColorField({ ed, value, label, what, onChange }: {
  ed: TouchUpEditor; value: string; label: string; what?: Pick; onChange: (v: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const on = !!what && ed.picking === what;
  return (
    <div className="tu-colorfield">
      <span className="tu-color">
        <button className={"tu-well" + (open ? " on" : "")} style={{ background: value }} aria-expanded={open} aria-label={`${label}: ${value}`}
                title={open ? "Close the colour picker" : "Choose a colour"} onClick={() => setOpen(!open)} />
        <HexBox value={value} label={label} onChange={onChange} />
        {what && <button className={"tu-iconbtn" + (on ? " on" : "")} title="Pick it from the picture" aria-pressed={on}
                aria-label={`Pick ${label.toLowerCase()} from the picture`} onClick={() => ed.pickWith(what)}>
          <TouchIcon name="eyedropper" size={16} /></button>}
      </span>
      {open && <ColorPicker value={value} recent={ed.colour.recent} onChange={onChange} />}
    </div>
  );
}

/** Call `close` on a press anywhere outside `box` while `open`. */
export function useOutside(open: boolean, box: RefObject<HTMLElement | null>, close: () => void) {
  useEffect(() => {
    if (!open) return;
    const h = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) close(); };
    window.addEventListener("pointerdown", h, true);
    return () => window.removeEventListener("pointerdown", h, true);
  });
}
