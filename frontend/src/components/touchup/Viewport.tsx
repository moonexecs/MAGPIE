// Touch Up: the picture itself, with zoom and pan, paths and selections drawn over it, and what the
// mouse does for each tool.

import { useEffect, useLayoutEffect, useRef } from "react";
import { composeBox, rgbToHex, type Doc, type RGB } from "../../imageOps";
import {
  activeLayer, cornerAt, CORNERS, dragCorner, dragTurn, frameOf, inFrame, isEmpty, knobAt, layerAt, pixelAt, previewMatrix, type Corner, type Pt, type Tf,
} from "../../layerOps";
import { addLassoPoint, dragHandles, flatten, nearStart, polygonToSelection, svgPath, type Anchor } from "../../pathOps";
import { CROP_RATIOS, cropBox } from "../../transformOps";
import { nextZoom } from "../../touchupLogic";
import { STROKES } from "../../touchupTools";
import type { TouchUpEditor } from "./useTouchUp";

/** The picture as it was opened (before / after). */
function Opened({ doc }: { doc: Doc }) {
  const c = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    c.current!.getContext("2d")!.putImageData(new ImageData(composeBox(doc, [], [0, 0, doc.w - 1, doc.h - 1]) as Uint8ClampedArray<ArrayBuffer>, doc.w, doc.h), 0, 0);
  }, [doc]);
  return <canvas ref={c} width={doc.w} height={doc.h} />;
}

/** The two-way arrow that fits a corner, also of a turned or mirrored layer. */
function cornerCursor(t: Tf, c: Corner): string {
  const p = cornerAt(t, c), a = ((Math.atan2(p.y - t.cy, p.x - t.cx) * 180) / Math.PI + 360) % 180;
  return a < 22.5 || a >= 157.5 ? "ew-resize" : a < 67.5 ? "nwse-resize" : a < 112.5 ? "ns-resize" : "nesw-resize";
}

export function Viewport({ ed }: { ed: TouchUpEditor }) {
  const {
    pic, shown, busy, space, tool, ts, pan, setPan, zoom, zoomTo, size, viewport, canvases, cursor, setCursor,
    showOrig, original, picked, picking, setCropRect, cropRect, cropRatio, closedPath, setClosedPath, path, setPathPts, finishPath,
    setSelection, selOutline, magneticTo, brushSize, altPick, fit, fitted,
  } = ed;

  // The Jobs panel opened, a banner came, the window was resized: show the whole picture again if it was.
  useEffect(() => {
    const o = new ResizeObserver(() => { if (fitted.current) fit(); });
    o.observe(viewport.current!);
    return () => o.disconnect();
  }, [fit, fitted, viewport]);

  const drag = useRef<{ mode: "pan" | "brush" | "pen" | "lasso" | "crop" | "anchor" | "move"; x: number; y: number; px: number; py: number;
                         lasso?: Anchor[]; index?: number;
                         corner?: Corner; turning?: boolean; was?: Tf; on?: boolean } | null>(null);

  function toImage(e: { clientX: number; clientY: number }): [number, number] {
    const v = viewport.current!.getBoundingClientRect();
    return [(e.clientX - v.left - pan[0]) / zoom, (e.clientY - v.top - pan[1]) / zoom];
  }

  /** The colour seen there; null outside the picture, and on transparent parts unless `hidden` is fine. */
  function colorAt(x: number, y: number, hidden: boolean): RGB | null {
    const p = pic.current;
    x = Math.floor(x); y = Math.floor(y);
    if (!p || x < 0 || y < 0 || x >= p.w || y >= p.h) return null;
    const [r, g, b, a] = pixelAt(p, x, y);
    if (a) return [r, g, b];
    // the layer's own colour where it was removed (so the eyedropper can still pick a background)
    const l = activeLayer(p), lx = x - l.x, ly = y - l.y;
    if (!hidden || lx < 0 || ly < 0 || lx >= l.doc.w || ly >= l.doc.h) return null;
    const i = (ly * l.doc.w + lx) * 4;
    return [l.doc.pixels[i], l.doc.pixels[i + 1], l.doc.pixels[i + 2]];
  }

  /** The Move tool's turn handle: above the frame, or inside it when there's no room above. */
  function knob(t: Tf): Pt {
    const k = knobAt(t, 24 / zoom), v = viewport.current, sx = pan[0] + k.x * zoom, sy = pan[1] + k.y * zoom;
    return !v || (sx > 8 && sy > 8 && sx < v.clientWidth - 8 && sy < v.clientHeight - 8) ? k : knobAt(t, -24 / zoom);
  }

  /** Which handle of the active layer is there: a corner, the turn handle, or neither. */
  function handleAt(x: number, y: number): Corner | "turn" | null {
    const p = pic.current, l = p && activeLayer(p);
    if (!l || !l.visible || isEmpty(l)) return null;
    const t = frameOf(l), k = knob(t), near = (q: Pt) => Math.hypot(q.x - x, q.y - y) * zoom <= 9;
    if (near(k)) return "turn";
    if (Math.min(t.w, t.h) * zoom < 28 && inFrame(t, x, y)) return null;      // tiny on screen: inside it only moves
    return CORNERS.find((c) => near(cornerAt(t, c))) ?? null;
  }

  function onPointerDown(e: React.PointerEvent) {
    if (!pic.current || busy) return;
    (e.target as Element).setPointerCapture?.(e.pointerId);
    const [ix, iy] = toImage(e);
    if (e.button === 1 || space || tool === "hand" || tool === "background") {
      drag.current = { mode: "pan", x: e.clientX, y: e.clientY, px: pan[0], py: pan[1] };
      return;
    }
    if (e.button !== 0) return;
    if (tool === "move") {
      const h = handleAt(ix, iy);
      drag.current = { mode: "move", x: ix, y: iy, px: e.clientX, py: e.clientY, corner: h && h !== "turn" ? h : undefined, turning: h === "turn" };
      return;
    }
    if (tool === "wand") {
      ed.wandAt(ix, iy, e.altKey);
      return;
    }
    if (tool === "eyedropper" || (tool === "brush" && e.altKey)) {
      const c = colorAt(ix, iy, !!picking && picking !== "paint");
      if (!c) return;
      picked(rgbToHex(c));
      return;
    }
    if (tool === "crop") {
      drag.current = { mode: "crop", x: ix, y: iy, px: 0, py: 0 };
      setCropRect(null);
      return;
    }
    if ((tool === "pen" || tool === "polygon") && closedPath && !path.length) {
      // move a point of the closed path (the selection follows)
      const hit = closedPath.findIndex((a) => Math.hypot(a.x - ix, a.y - iy) * zoom <= 7);
      if (hit >= 0) {
        drag.current = { mode: "anchor", x: ix, y: iy, px: 0, py: 0, index: hit };
        return;
      }
    }
    if (tool === "magnetic") {
      const pt = { x: ix, y: iy };
      if (nearStart(path, pt, zoom)) { finishPath(path); return; }
      setSelection(null);
      if (!path.length) setPathPts([pt]);
      else void magneticTo(pt);
      return;
    }
    if (tool === "pen" || tool === "polygon") {
      const pt = { x: ix, y: iy };
      if (nearStart(path, pt, zoom)) {
        finishPath(path);
        return;
      }
      setSelection(null);
      setPathPts([...path, pt]);
      if (tool === "pen") drag.current = { mode: "pen", x: ix, y: iy, px: 0, py: 0 };
      return;
    }
    if (tool === "lasso") {
      setSelection(null);
      const pts = [{ x: ix, y: iy }];
      drag.current = { mode: "lasso", x: ix, y: iy, px: 0, py: 0, lasso: pts };
      setPathPts(pts);
      return;
    }
    const kind = STROKES[tool];
    if (kind) {
      drag.current = { mode: "brush", x: ix, y: iy, px: 0, py: 0 };
      ed.strokeStart(kind, ix, iy);
    }
  }

  function onPointerMove(e: React.PointerEvent) {
    const [ix, iy] = toImage(e);
    setCursor([ix, iy]);
    const g = drag.current, d = pic.current;
    if (!g || !d) return;
    if (g.mode === "pan") {
      fitted.current = false;
      setPan([g.px + e.clientX - g.x, g.py + e.clientY - g.y]);
    } else if (g.mode === "move") {
      if (!g.on) {
        if (Math.hypot(e.clientX - g.px, e.clientY - g.py) < 3) return;      // still a click
        g.on = true;
        g.was = ed.moveStart() ?? undefined;
      }
      if (!g.was || !ed.moving.current) return;                              // hidden or empty, or Esc was pressed
      const t = g.was, dx = ix - g.x, dy = iy - g.y;
      if (g.turning) ed.moveTo(dragTurn(t, g, { x: ix, y: iy }, e.shiftKey));
      else if (g.corner) {
        const c = cornerAt(t, g.corner);                                     // the corner, not the mouse, is what moves
        ed.moveTo(dragCorner(t, g.corner, c.x + dx, c.y + dy, e.shiftKey));
      } else {
        const one = e.shiftKey ? (Math.abs(dx) > Math.abs(dy) ? [dx, 0] : [0, dy]) : [dx, dy];
        ed.moveTo({ ...t, cx: t.cx + Math.round(one[0]), cy: t.cy + Math.round(one[1]) });
      }
    } else if (g.mode === "crop") {
      const r = cropBox({ x: g.x, y: g.y }, { x: ix, y: iy }, CROP_RATIOS[cropRatio], d.w, d.h);
      setCropRect(r[2] > 0 && r[3] > 0 ? r : null);
    } else if (g.mode === "anchor" && closedPath) {
      const i = g.index!, a = closedPath[i], dx = ix - a.x, dy = iy - a.y;
      const moved: Anchor = { x: ix, y: iy, in: a.in && { x: a.in.x + dx, y: a.in.y + dy }, out: a.out && { x: a.out.x + dx, y: a.out.y + dy } };
      setClosedPath(closedPath.map((b, j) => (j === i ? moved : b)));
    } else if (g.mode === "pen") {
      // dragging out from a new pen point makes it a curve (symmetric handles)
      if (Math.hypot(ix - g.x, iy - g.y) * zoom < 3) return;
      setPathPts((pts) => [...pts.slice(0, -1), dragHandles({ x: g.x, y: g.y }, { x: ix, y: iy })]);
    } else if (g.mode === "lasso") {
      const next = addLassoPoint(g.lasso!, { x: ix, y: iy }, 2 / zoom);
      if (next !== g.lasso) {
        g.lasso = next;
        setPathPts(next);
      }
    } else {
      // every position the mouse reported since the last frame, so a quick curve stays round
      const all = e.nativeEvent.getCoalescedEvents?.() ?? [];
      ed.strokeTo((all.length ? all : [e]).map(toImage));
    }
  }

  function onPointerUp() {
    const g = drag.current;
    drag.current = null;
    if (g?.mode === "move") {
      if (g.on) ed.moveEnd();
      else if (!g.corner && !g.turning && pic.current) {                     // a click: work on the layer that's there
        const l = layerAt(pic.current, g.x, g.y);
        if (l) ed.pickLayer(l.id);
      }
      return;
    }
    if (g?.mode === "anchor" && closedPath && pic.current) {
      const d = pic.current;
      const sel = polygonToSelection(flatten(closedPath, true), d.w, d.h);
      const keep = closedPath;
      setSelection(sel);
      setClosedPath(keep);
      return;
    }
    if (g?.mode === "lasso" && g.lasso) {
      finishPath(g.lasso);
      return;
    }
    if (g?.mode === "brush") ed.strokeEnd();
  }

  function onWheel(e: React.WheelEvent) {
    if (!pic.current) return;
    const v = viewport.current!.getBoundingClientRect();
    zoomTo(nextZoom(zoom, e.deltaY < 0 ? 1 : -1), [e.clientX - v.left, e.clientY - v.top]);
  }

  const mine = tool === "move" && !showOrig && ed.layer && ed.layer.visible && !isEmpty(ed.layer) ? ed.layer : null;
  const frame = ed.frame ? ed.frame.tf : mine ? frameOf(mine) : null, turnAt = frame && tool === "move" ? knob(frame) : null;
  const over = tool === "move" && cursor && !space ? drag.current?.mode === "move" ? (drag.current.turning ? "turn" : drag.current.corner ?? null) : handleAt(...cursor) : null;
  const cursorStyle = tool === "move" && !space ? (over === "turn" ? "grab" : over && frame ? cornerCursor(frame, over) : "move") : space || tool === "hand" || tool === "background" ? (drag.current?.mode === "pan" ? "grabbing" : "grab")
    : STROKES[tool] && !altPick ? "none" : drag.current?.mode === "anchor" ? "move" : "crosshair";
  const paper = showOrig ? original.current : shown;
  const closeHint = path.length >= 3 && cursor && nearStart(path, { x: cursor[0], y: cursor[1] }, zoom);

  return (
    <div ref={viewport} className="tu-viewport" style={{ cursor: cursorStyle }}
         onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp}
         onPointerCancel={onPointerUp} onPointerLeave={() => setCursor(null)} onWheel={onWheel}>
      <div className={`tu-paper tu-bg-${ts.view_bg}`} role="img" aria-label="The picture being edited"
           style={{ width: paper?.w, height: paper?.h, transform: `translate(${pan[0]}px, ${pan[1]}px) scale(${zoom})`,
                    imageRendering: zoom >= 3 ? "pixelated" : "auto" }}>
        {shown?.layers.map((l) => (
          <canvas key={l.id} ref={(c) => { if (c) canvases.current.set(l.id, c); else canvases.current.delete(l.id); }}
                  hidden={showOrig || !l.visible} style={{ transform: (ed.frame?.id === l.id ? `${previewMatrix(ed.frame.was, ed.frame.tf)} ` : "") + `translate(${l.x}px, ${l.y}px)`, opacity: l.opacity / 100 }} />
        ))}
        {showOrig && original.current && <Opened doc={original.current} />}
      </div>
      {(path.length > 0 || selOutline || cropRect || (frame && turnAt)) && (
        <svg className="tu-overlay" width={size[0]} height={size[1]} viewBox={`0 0 ${size[0]} ${size[1]}`}
             style={{ transform: `translate(${pan[0]}px, ${pan[1]}px) scale(${zoom})` }} aria-hidden="true">
          {selOutline && <><path d={selOutline} className="tu-sel-a" /><path d={selOutline} className="tu-sel-b" /></>}
          {cropRect && (
            <>
              <path className="tu-crop-shade" fillRule="evenodd"
                    d={`M0 0H${size[0]}V${size[1]}H0Z M${cropRect[0]} ${cropRect[1]}h${cropRect[2]}v${cropRect[3]}h${-cropRect[2]}Z`} />
              <rect className="tu-crop" x={cropRect[0]} y={cropRect[1]} width={cropRect[2]} height={cropRect[3]} />
            </>
          )}
          {closedPath && !path.length && (tool === "pen" || tool === "polygon") && (
            <>
              <path d={svgPath(closedPath, true)} className="tu-line" />
              {closedPath.map((a, i) => (
                <rect key={i} x={a.x - 3 / zoom} y={a.y - 3 / zoom} width={6 / zoom} height={6 / zoom} className="tu-anchor" />
              ))}
            </>
          )}
          {frame && turnAt && (
            <>
              <path className="tu-frame" d={`M${CORNERS.map((c) => { const q = cornerAt(frame, c); return `${q.x} ${q.y}`; }).join("L")}Z`} />
              <circle className="tu-anchor" cx={turnAt.x} cy={turnAt.y} r={5.5 / zoom} />
              {CORNERS.map((c) => {
                const q = cornerAt(frame, c);
                return <rect key={c.join()} className="tu-anchor" x={q.x - 4.5 / zoom} y={q.y - 4.5 / zoom} width={9 / zoom} height={9 / zoom}
                             transform={`rotate(${frame.deg} ${q.x} ${q.y})`} />;
              })}
            </>
          )}
          {path.length > 0 && (
            <>
              <path d={svgPath(path, false) + (cursor && tool !== "lasso" ? ` L${cursor[0]} ${cursor[1]}` : "")} className="tu-line" />
              {tool !== "lasso" && tool !== "magnetic" && path.map((a, i) => (
                <rect key={i} x={a.x - 3 / zoom} y={a.y - 3 / zoom} width={6 / zoom} height={6 / zoom}
                      className={"tu-anchor" + (i === 0 && closeHint ? " close" : "")} />
              ))}
            </>
          )}
        </svg>
      )}
      {STROKES[tool] && !altPick && cursor && !space && (
        <div className="tu-brush" style={{ left: pan[0] + cursor[0] * zoom, top: pan[1] + cursor[1] * zoom,
                                           width: brushSize * zoom, height: brushSize * zoom }} />
      )}
      {busy && <div className={"tu-busy" + (ed.frame ? " late" : "")} role="status">{busy}…</div>}
    </div>
  );
}
