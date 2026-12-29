// Touch Up: the icon-only tool strip on the left. A slot with a small corner mark holds several
// tools: click it when it's already on (or right-click, or press → on it) to choose another.
// Keyboard: Tab reaches the strip once, ↑ / ↓ move along it, Enter picks.

import { useEffect, useRef, useState } from "react";
import { moveFocus, SLOTS, TOOLS, toolTip, type Tool } from "../../touchupTools";
import type { TouchUpEditor } from "./useTouchUp";
import { TouchIcon } from "./TouchIcon";
import { useOutside } from "./controls";

export function ToolStrip({ ed }: { ed: TouchUpEditor }) {
  const { tool, selectTool } = ed;
  const [last, setLast] = useState<Record<number, Tool>>({});      // the tool each slot showed last
  const [open, setOpen] = useState<number | null>(null);
  const [focus, setFocus] = useState(0);
  const strip = useRef<HTMLDivElement>(null);
  const fly = useRef<HTMLDivElement>(null);
  useOutside(open !== null, strip, () => setOpen(null));

  const slotOf = SLOTS.findIndex((s) => s.includes(tool));
  useEffect(() => {
    if (slotOf >= 0 && SLOTS[slotOf].length > 1) setLast((l) => (l[slotOf] === tool ? l : { ...l, [slotOf]: tool }));
  }, [slotOf, tool]);
  useEffect(() => {
    if (open !== null) fly.current?.querySelector<HTMLButtonElement>("[aria-checked=true]")?.focus();
  }, [open]);

  function slotButtons() {
    return Array.from(strip.current?.querySelectorAll<HTMLButtonElement>(".tu-tool") ?? []);
  }

  function onKey(e: React.KeyboardEvent, i: number) {
    if (e.key === "ArrowRight" && SLOTS[i].length > 1) {
      e.preventDefault();
      setOpen(i);
      return;
    }
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") return;
    const to = moveFocus(i, e.key, SLOTS.length);
    if (to === null) return;
    e.preventDefault();
    setFocus(to);
    slotButtons()[to]?.focus();
  }

  function onFlyKey(e: React.KeyboardEvent, i: number) {
    if (e.key === "Escape" || e.key === "ArrowLeft" || e.key === "Tab") {
      if (e.key !== "Tab") e.preventDefault();
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();         // Esc closes only this
      setOpen(null);
      slotButtons()[i]?.focus();
      return;
    }
    const items = Array.from(fly.current!.querySelectorAll<HTMLButtonElement>("button"));
    const to = moveFocus(items.indexOf(document.activeElement as HTMLButtonElement), e.key, items.length);
    if (to !== null) {
      e.preventDefault();
      items[to].focus();
    }
  }

  return (
    <div ref={strip} className="tu-strip" role="toolbar" aria-orientation="vertical" aria-label="Touch Up tools">
      {SLOTS.map((slot, i) => {
        const shown = slot.includes(tool) ? tool : last[i] ?? slot[0];
        const on = slot.includes(tool), many = slot.length > 1;
        return (
          <div key={slot[0]} className="tu-slot">
            <button className={"tu-tool" + (on ? " on" : "")} aria-pressed={on} aria-label={TOOLS[shown].label}
                    aria-keyshortcuts={TOOLS[shown].key} aria-haspopup={many ? "menu" : undefined} aria-expanded={many ? open === i : undefined}
                    title={toolTip(shown) + (many ? ". Click again for the other lassos" : "")}
                    tabIndex={focus === i ? 0 : -1} onFocus={() => setFocus(i)} onKeyDown={(e) => onKey(e, i)}
                    onContextMenu={(e) => { e.preventDefault(); if (many) setOpen(i); }}
                    onClick={() => { if (on && many) setOpen(open === i ? null : i); else { setOpen(null); selectTool(shown); } }}>
              <TouchIcon name={shown} />
              {many && <span className="tu-corner" aria-hidden="true" />}
            </button>
            {open === i && (
              <div ref={fly} className="tu-menu tu-fly" role="menu" aria-label="Lassos" onKeyDown={(e) => onFlyKey(e, i)}>
                {slot.map((t) => (
                  <button key={t} role="menuitemradio" aria-checked={t === shown} title={toolTip(t)}
                          onClick={() => { setOpen(null); selectTool(t); slotButtons()[i]?.focus({ preventScroll: true }); slotButtons()[i]?.blur(); }}>
                    <TouchIcon name={t} size={18} /><span>{TOOLS[t].label}</span><kbd>{TOOLS[t].key}</kbd>
                  </button>
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
