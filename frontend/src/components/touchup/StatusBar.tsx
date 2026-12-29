// Touch Up: the bottom edge: zoom, picture size, the mouse position, and what shows behind transparency.

import { nextZoom, zoomLabel } from "../../touchupLogic";
import type { TouchUpSettings } from "../../types";
import type { TouchUpEditor } from "./useTouchUp";
import { TouchIcon } from "./TouchIcon";

export function StatusBar({ ed }: { ed: TouchUpEditor }) {
  const { zoom, zoomTo, size, cursor, ts } = ed;
  const over = cursor && cursor[0] >= 0 && cursor[1] >= 0 && cursor[0] < size[0] && cursor[1] < size[1];
  return (
    <div className="tu-status muted">
      <button className="tu-iconbtn" onClick={() => zoomTo(nextZoom(zoom, -1))} title="Zoom out (-)" aria-label="Zoom out"><TouchIcon name="minus" size={15} /></button>
      <button className="tu-zoom" onClick={() => zoomTo(1)} title="Actual size (1)" aria-label={`Zoom ${zoomLabel(zoom)}, go to actual size`}>{zoomLabel(zoom)}</button>
      <button className="tu-iconbtn" onClick={() => zoomTo(nextZoom(zoom, 1))} title="Zoom in (+)" aria-label="Zoom in"><TouchIcon name="plus" size={15} /></button>
      <button className="tu-iconbtn" onClick={ed.fit} title="Fit the picture in the window (0)" aria-label="Fit"><TouchIcon name="fit" size={15} /></button>
      <span className="tu-sep" />
      <span title="The picture's size in pixels">{size[0]} × {size[1]} px</span>
      {over && <span className="tu-pos">{Math.floor(cursor[0])}, {Math.floor(cursor[1])}</span>}
      <span className="spacer" />
      <label className="tu-inline" title="Only how it looks here; the saved picture stays transparent">Transparent parts
        <select value={ts.view_bg} onChange={(e) => ed.setTouch({ view_bg: e.target.value as TouchUpSettings["view_bg"] })}>
          <option value="checker">Checkerboard</option>
          <option value="black">Black</option>
          <option value="white">White</option>
          <option value="grey">Grey</option>
        </select></label>
    </div>
  );
}
