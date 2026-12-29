// Touch Up: the top row. Menus (Image, Adjust, Effects), undo / redo, before / after, the picture's
// name, Close and Save & Export.
// Keyboard in a menu: ↑ / ↓ move, ← / → go to the next menu, Enter picks, Esc closes.

import { useEffect, useRef, useState } from "react";
import { menuNote, MENUS, moveFocus, type MenuItem } from "../../touchupTools";
import type { TouchUpEditor } from "./useTouchUp";
import { TouchIcon } from "./TouchIcon";
import { useOutside } from "./controls";

export function MenuBar({ ed }: { ed: TouchUpEditor }) {
  const { busy, source, showOrig, setShowOrig } = ed;
  const [open, setOpen] = useState<number | null>(null);
  const bar = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const byKey = useRef(false);
  useOutside(open !== null, bar, () => setOpen(null));
  useEffect(() => {
    if (open !== null && byKey.current) list.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
  }, [open]);
  useEffect(() => { if (busy) setOpen(null); }, [busy]);

  function pick(it: MenuItem) {
    setOpen(null);
    if (it.panel) ed.openPanel(it.panel);
    else if (it.tool) ed.selectTool(it.tool);
    else if (it.action) ed.runAction(it.action);
  }

  function top(i: number) {
    bar.current?.querySelectorAll<HTMLButtonElement>(".tu-menu-top")[i]?.focus();
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "Escape" && open !== null) {
      e.preventDefault();
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();         // Esc closes only the menu
      top(open);
      setOpen(null);
      return;
    }
    if (e.key === "Tab") {
      setOpen(null);
      return;
    }
    const tops = Array.from(bar.current!.querySelectorAll<HTMLButtonElement>(".tu-menu-top"));
    const here = open ?? tops.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const to = moveFocus(here, e.key, MENUS.length)!;
      e.preventDefault();
      byKey.current = true;
      if (open !== null) setOpen(to);
      else top(to);
      return;
    }
    if (open === null) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        byKey.current = true;
        setOpen(here);
      }
      return;
    }
    const items = Array.from(list.current!.querySelectorAll<HTMLButtonElement>("button:not(:disabled)"));
    const to = moveFocus(items.indexOf(document.activeElement as HTMLButtonElement), e.key, items.length);
    if (to !== null) {
      e.preventDefault();
      items[to].focus();
    }
  }

  return (
    <div className="tu-top">
      <div ref={bar} className="tu-menus" role="menubar" aria-label="Touch Up menus" onKeyDown={onKey}>
        {MENUS.map((m, i) => (
          <div key={m.id} className="tu-slot">
            <button className={"tu-menu-top" + (open === i ? " on" : "")} role="menuitem" aria-haspopup="menu" aria-expanded={open === i} disabled={!!busy}
                    onClick={(e) => { byKey.current = e.detail === 0; setOpen(open === i ? null : i); }}
                    onPointerEnter={() => { if (open !== null && open !== i) { byKey.current = false; setOpen(i); } }}>
              {m.label}
            </button>
            {open === i && (
              <div ref={list} className="tu-menu" role="menu" aria-label={m.label}>
                {(ed.shown?.layers.length ?? 1) > 1 && <div className="tu-menu-note">{menuNote(m.id, ed.layer?.name ?? "")}</div>}
                {m.items.map((it) => {
                  const steps = it.panel === "steps" ? ed.adjustments.length : -1;
                  const noFiles = (it.action === "open" || it.action === "add") && !ed.state.desktop;
                  return (
                    <button key={it.label} role="menuitem" className={it.line ? "line" : ""} disabled={steps === 0 || noFiles}
                            title={steps === 0 ? "No colour changes yet" : noFiles ? "Choosing a file works in the MAGPIE window" : undefined} onClick={() => pick(it)}>
                      <span>{it.label}{steps > 0 ? ` (${steps})` : ""}</span>{it.hint && <kbd>{it.hint}</kbd>}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        ))}
      </div>
      <span className="tu-sep" />
      <button className="tu-iconbtn" disabled={!ed.canUndo || !!busy} onClick={ed.undo} title="Undo (Ctrl+Z)" aria-label="Undo"><TouchIcon name="undo" /></button>
      <button className="tu-iconbtn" disabled={!ed.canRedo || !!busy} onClick={ed.redo} title="Redo (Ctrl+Y)" aria-label="Redo"><TouchIcon name="redo" /></button>
      <button className={"tu-iconbtn" + (showOrig ? " on" : "")} title="Hold to see the original (or hold \)" aria-label="Show the original while held"
              onPointerDown={() => setShowOrig(true)} onPointerUp={() => setShowOrig(false)} onPointerLeave={() => setShowOrig(false)}>
        <TouchIcon name="before" /></button>
      <span className="muted tu-name" title={source?.file ? `${source.file.folder}\\${source.name}` : "Pasted picture"}>{source?.name}</span>
      <button className="ghost" onClick={() => void ed.close()} title="Close this picture">Close</button>
      <button className="primary tu-export" onClick={() => ed.setSaveOpen(true)} title="Save & Export (Ctrl+S)" aria-keyshortcuts="Control+S" aria-haspopup="dialog">
        <TouchIcon name="export" size={17} /> Save &amp; Export</button>
    </div>
  );
}
