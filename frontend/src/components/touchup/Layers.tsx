// Touch Up: the Layers panel, below Colour and Properties. With one layer it is a single
// line with the buttons that add one; from the second layer on it lists them, the topmost first.
// Mouse: click a row to work on it, double-click its name to rename, drag it to reorder.
// Keyboard: Tab to the list, up / down pick a layer, Alt + up / down move it, F2 renames, Delete deletes.

import { useEffect, useRef, useState } from "react";
import type { Layer } from "../../layerOps";
import type { TouchUpEditor } from "./useTouchUp";
import { Slider } from "./controls";
import { TouchIcon, type TouchIconName } from "./TouchIcon";

export function Layers({ ed }: { ed: TouchUpEditor }) {
  const p = ed.shown;
  if (!p) return null;
  const only = p.layers.length < 2;
  const adds = (
    <>
      <Btn icon="picture" label="Add a picture as a layer" off={!!ed.busy || !ed.state.desktop} onClick={() => ed.runAction("add")}
           tip={ed.state.desktop ? "Add a picture as a layer (or drop or paste one)" : "Add a picture as a layer: paste one with Ctrl+V. Choosing a file works in the MAGPIE window"} />
      <Btn icon="plus" label="New empty layer" tip="New empty layer, to paint on" off={!!ed.busy} onClick={ed.addEmpty} />
      <Btn icon="copy" label="Duplicate the layer" off={!!ed.busy} onClick={ed.copyLayer} />
    </>
  );
  if (!ed.stacked) {
    return <section className="tu-panel tu-layers" aria-label="Layers"><header><h2>Layers</h2><span className="tu-layer-btns">{adds}</span></header></section>;
  }
  return (
    <section className="tu-panel tu-layers" aria-label="Layers">
      <header><h2>Layers</h2></header>
      <div className="tu-layer-opacity"><Slider label="Opacity" min={0} max={100} unit=" %" value={ed.layer?.opacity ?? 100} onChange={ed.fadeLayer} /></div>
      <Rows ed={ed} layers={p.layers} />
      <footer className="tu-layer-btns">
        {adds}
        <span className="spacer" />
        <Btn icon="trash" label="Delete the layer" off={only || !!ed.busy} tip={only ? "The last layer can't be deleted" : "Delete the layer (Ctrl+Z brings it back)"} onClick={() => ed.dropLayer()} />
      </footer>
    </section>
  );
}

function Btn({ icon, label, tip, off, onClick }: { icon: TouchIconName; label: string; tip?: string; off: boolean; onClick: () => void }) {
  return <button className="tu-iconbtn" title={tip ?? label} aria-label={label} disabled={off} onClick={onClick}><TouchIcon name={icon} size={17} /></button>;
}

function Rows({ ed, layers }: { ed: TouchUpEditor; layers: Layer[] }) {
  const list = useRef<HTMLDivElement>(null);
  const [naming, setNaming] = useState<number | null>(null);
  const [drop, setDrop] = useState<number | null>(null);           // where the dragged row would go: before row n of the list
  const drag = useRef<{ id: number; y: number; on: boolean } | null>(null);
  const top = [...layers].reverse(), n = layers.length, active = ed.layer?.id;

  // The row of the active layer stays in view (a new one may be outside the scrolled part).
  useEffect(() => { list.current?.querySelector(".tu-layer.on")?.scrollIntoView({ block: "nearest" }); }, [active, n]);

  function onMove(e: React.PointerEvent) {
    const g = drag.current;
    if (!g || (!g.on && Math.abs(e.clientY - g.y) < 5)) return;
    g.on = true;
    const rows = Array.from(list.current!.querySelectorAll<HTMLElement>(".tu-layer"));
    const at = rows.findIndex((r) => { const b = r.getBoundingClientRect(); return e.clientY < b.top + b.height / 2; });
    setDrop(at < 0 ? n : at);
  }

  function onUp(cancel = false) {
    const g = drag.current, to = drop;
    drag.current = null;
    setDrop(null);
    if (!g?.on || cancel || to === null) return;
    const from = top.findIndex((l) => l.id === g.id);
    ed.orderLayer(g.id, n - 1 - (to > from ? to - 1 : to));
  }

  function onKey(e: React.KeyboardEvent, l: Layer, i: number) {
    if (e.target !== e.currentTarget) return;                      // the eye button or the name box
    const up = e.key === "ArrowUp", down = e.key === "ArrowDown";
    if (up || down) {
      if (e.altKey) ed.orderLayer(l.id, n - 1 - i + (up ? 1 : -1));
      else {
        const next = top[i + (up ? -1 : 1)];
        if (next) {
          ed.pickLayer(next.id);
          list.current?.querySelector<HTMLElement>(`[data-id="${next.id}"]`)?.focus();
        }
      }
    } else if (e.key === "F2") setNaming(l.id);
    else if (e.key === "Delete") ed.dropLayer(l.id);
    else return;
    e.preventDefault();
    e.stopPropagation();                                           // the arrow keys also nudge with the Move tool
  }

  return (
    <div ref={list} className="tu-layer-list" role="listbox" aria-label="Layers, the topmost first">
      {top.map((l, i) => (
        <div key={l.id} data-id={l.id} role="option" aria-selected={l.id === active} tabIndex={l.id === active ? 0 : -1}
             className={"tu-layer" + (l.id === active ? " on" : "") + (l.visible ? "" : " off") + (drop === i ? " drop" : drop === n && i === n - 1 ? " drop-end" : "")}
             title="Double-click the name to rename. Drag to reorder (Alt + up / down)."
             onKeyDown={(e) => onKey(e, l, i)}
             onPointerDown={(e) => {
               if (e.button !== 0 || naming === l.id || (e.target as HTMLElement).closest("button, input")) return;
               ed.pickLayer(l.id);
               drag.current = { id: l.id, y: e.clientY, on: false };
               e.currentTarget.setPointerCapture?.(e.pointerId);
             }}
             onPointerMove={onMove} onPointerUp={() => onUp()} onPointerCancel={() => onUp(true)}>
          <button className="tu-iconbtn tu-eye" title={l.visible ? "Hide" : "Show"} aria-label={`${l.visible ? "Hide" : "Show"} ${l.name}`} onClick={() => ed.toggleLayer(l)}>
            <TouchIcon name={l.visible ? "eye" : "eyeoff"} size={16} /></button>
          <Thumb ed={ed} layer={l} />
          {naming === l.id ? (
            <input type="text" className="tu-layer-name" defaultValue={l.name} maxLength={60} aria-label="Layer name" autoFocus spellCheck={false}
                   onFocus={(e) => e.target.select()} onBlur={(e) => { ed.renameLayer(l.id, e.target.value); setNaming(null); }}
                   onKeyDown={(e) => {
                     if (e.key === "Escape") e.currentTarget.value = l.name;
                     if (e.key !== "Enter" && e.key !== "Escape") return;
                     e.currentTarget.blur();
                     list.current?.querySelector<HTMLElement>(`[data-id="${l.id}"]`)?.focus();      // the keys go on working on the row
                     e.stopPropagation();
                   }} />
          ) : <span className="tu-layer-name" onDoubleClick={() => setNaming(l.id)}>{l.name}</span>}
        </div>
      ))}
    </div>
  );
}

const THUMB = 34;

/** The layer in small, drawn from its own canvas. */
function Thumb({ ed, layer }: { ed: TouchUpEditor; layer: Layer }) {
  const c = useRef<HTMLCanvasElement>(null);
  const { doc, adj, id } = layer;
  useEffect(() => {
    const from = ed.canvases.current.get(id), g = c.current?.getContext("2d");
    if (!g) return;
    g.clearRect(0, 0, THUMB, THUMB);
    if (!from || !from.width) return;
    const k = Math.min(THUMB / from.width, THUMB / from.height), w = Math.max(1, from.width * k), h = Math.max(1, from.height * k);
    g.imageSmoothingQuality = "high";
    g.drawImage(from, (THUMB - w) / 2, (THUMB - h) / 2, w, h);
  }, [doc, adj, id, ed.version, ed.canvases]);
  return <canvas ref={c} className="tu-thumb" width={THUMB} height={THUMB} aria-hidden="true" />;
}
