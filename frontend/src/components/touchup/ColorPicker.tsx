// Touch Up's own colour control: a saturation / brightness square with a hue strip, a hex
// box and recent colours. The Colour panel and every other colour field use it.
// Keyboard: Tab to the square or the strip, arrows change the colour, Shift + arrows in bigger steps.

import { useRef, useState } from "react";
import { hexToHsv, hsvToHex, hueKey, parseHex, squareKey, type Hsv } from "../../colorLogic";

export function ColorPicker({ value: given, recent, onChange }: { value: string; recent: string[]; onChange: (hex: string) => void }) {
  const value = parseHex(given) ?? "#000000";
  const [hsv, setHsv] = useState<Hsv>(() => hexToHsv(value));
  // The colour was changed somewhere else (hex box, swap, picked): follow it.
  let c = hsv;
  if (hsvToHex(hsv) !== value) {
    c = hexToHsv(value, hsv);
    setHsv(c);
  }
  const square = useRef<HTMLDivElement>(null), strip = useRef<HTMLDivElement>(null);

  function set(next: Hsv) {
    setHsv(next);
    onChange(hsvToHex(next));
  }

  function drag(e: React.PointerEvent, box: HTMLDivElement, to: (x: number, y: number) => Hsv) {
    if (e.type === "pointerdown") {
      if (e.button !== 0) return;
      box.setPointerCapture?.(e.pointerId);
    } else if (!(e.buttons & 1)) return;
    const r = box.getBoundingClientRect(), k = (n: number) => Math.max(0, Math.min(1, n));
    set(to(k((e.clientX - r.left) / r.width), k((e.clientY - r.top) / r.height)));
  }
  const onSquare = (e: React.PointerEvent) => drag(e, square.current!, (x, y) => ({ ...c, s: x, v: 1 - y }));
  const onStrip = (e: React.PointerEvent) => drag(e, strip.current!, (_, y) => ({ ...c, h: y * 360 }));

  function onKey(e: React.KeyboardEvent, next: Hsv | null) {
    if (!next || e.ctrlKey || e.altKey) return;
    e.preventDefault();
    set(next);
  }

  const pct = (n: number) => `${Math.round(n * 100)} %`;
  return (
    <div className="tu-picker">
      <div className="tu-picker-main">
        <div ref={square} className="tu-square" tabIndex={0} role="slider" aria-label="Saturation and brightness"
             aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(c.s * 100)}
             aria-valuetext={`Saturation ${pct(c.s)}, brightness ${pct(c.v)}`} title="Drag, or use the arrow keys"
             style={{ backgroundColor: `hsl(${c.h} 100% 50%)` }}
             onPointerDown={onSquare} onPointerMove={onSquare} onKeyDown={(e) => onKey(e, squareKey(c, e.key, e.shiftKey))}>
          <span className="tu-square-dot" style={{ left: `${c.s * 100}%`, top: `${(1 - c.v) * 100}%`, background: value }} />
        </div>
        <div ref={strip} className="tu-hue" tabIndex={0} role="slider" aria-label="Hue" aria-orientation="vertical"
             aria-valuemin={0} aria-valuemax={360} aria-valuenow={Math.round(c.h)} title="Hue"
             onPointerDown={onStrip} onPointerMove={onStrip} onKeyDown={(e) => onKey(e, hueKey(c, e.key, e.shiftKey))}>
          <span style={{ top: `${(c.h / 360) * 100}%` }} />
        </div>
      </div>
      {recent.length > 0 && (
        <div className="tu-recent" role="group" aria-label="Recent colours">
          {recent.map((r) => (
            <button key={r} style={{ background: r }} className={r === value ? "on" : ""} title={r} aria-label={`Recent colour ${r}`} onClick={() => onChange(r)} />
          ))}
        </div>
      )}
    </div>
  );
}

/** A hex code box: anything can be typed, only a finished colour is used, leaving it shows the colour again. */
export function HexBox({ value, label, onChange }: { value: string; label: string; onChange: (hex: string) => void }) {
  const [typed, setDraft] = useState<string | null>(null);
  // a finished code that isn't the colour any more: it was changed somewhere else since
  const draft = typed && typed.replace("#", "").length === 6 && parseHex(typed) && parseHex(typed) !== value ? null : typed;
  return (
    <input type="text" className={"tu-hex" + (draft !== null && !parseHex(draft) ? " bad" : "")} value={draft ?? value} maxLength={7}
           spellCheck={false} aria-label={`${label} (hex)`}
           onFocus={(e) => e.target.select()} 
           onBlur={(e) => { const hex = parseHex(e.target.value); setDraft(null); if (hex && hex !== value) onChange(hex); }}
           onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }}
           onChange={(e) => {
             setDraft(e.target.value);
             // three letters may be the start of six: they count once the box is left with Enter or Tab
             const hex = e.target.value.replace("#", "").length === 6 ? parseHex(e.target.value) : null;
             if (hex) onChange(hex);
           }} />
  );
}
