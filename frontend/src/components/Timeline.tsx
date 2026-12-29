// The trim timeline: a time ruler, every segment as a range, draggable in/out
// handles on the active segment, and the playhead.
//
//   click / drag on the track    move the playhead (scrub)
//   drag a handle                move that segment's in or out point
//   click another segment        make it the active one
//   mouse wheel                  zoom around the pointer (Shift+wheel pans)
//   the thin bar on top          shows (and drags) the zoomed window over the whole video

import { useCallback, useEffect, useRef, useState, type PointerEvent as RPointerEvent, type WheelEvent as RWheelEvent } from "react";
import type { Segment } from "../types";
import { clamp, formatTimecode } from "../util";

interface Props {
  duration: number;
  time: number;
  segments: Segment[];
  activeId: number;
  onSeek: (t: number) => void;
  onChange: (id: number, patch: Partial<Segment>) => void;
  onSelect: (id: number) => void;
}

type Drag = { kind: "scrub" } | { kind: "in" | "out"; id: number } | { kind: "pan"; startX: number; v0: number };

const NICE_STEPS = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200];

export function Timeline({ duration, time, segments, activeId, onSeek, onChange, onSelect }: Props) {
  const track = useRef<HTMLDivElement>(null);
  const overview = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<[number, number]>([0, duration]);
  const [drag, setDrag] = useState<Drag | null>(null);

  // A new video (or a newly known length) resets the zoom.
  useEffect(() => setView([0, duration]), [duration]);

  const [v0, v1] = view;
  const span = Math.max(0.001, v1 - v0);
  const toX = (t: number) => ((t - v0) / span) * 100; // percent of the track width
  const zoomed = v0 > 0.001 || v1 < duration - 0.001;

  const timeAt = useCallback(
    (clientX: number) => {
      const r = track.current!.getBoundingClientRect();
      return clamp(v0 + ((clientX - r.left) / r.width) * span, 0, duration);
    },
    [v0, span, duration],
  );

  // Keep the playhead in view while playing in a zoomed timeline.
  useEffect(() => {
    if (!zoomed || drag || span >= duration) return;
    if (time > v1 || time < v0) {
      const s = clamp(time - span * 0.1, 0, Math.max(0, duration - span));
      setView([s, s + span]);
    }
  }, [time, zoomed, drag, v0, v1, span, duration]);

  function onPointerDown(e: RPointerEvent, d: Drag) {
    e.preventDefault();
    e.stopPropagation();
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    setDrag(d);
    if (d.kind === "scrub") onSeek(timeAt(e.clientX));
  }

  function onPointerMove(e: RPointerEvent) {
    if (!drag) return;
    if (drag.kind === "scrub") onSeek(timeAt(e.clientX));
    else if (drag.kind === "in" || drag.kind === "out") {
      const seg = segments.find((s) => s.id === drag.id);
      if (!seg) return;
      const t = timeAt(e.clientX);
      const minLen = 0.1;
      if (drag.kind === "in") onChange(seg.id, { start: Math.min(t, (seg.end ?? duration) - minLen) });
      else onChange(seg.id, { end: Math.max(t, seg.start + minLen) });
      onSeek(t); // show the frame at the handle
    } else if (drag.kind === "pan") {
      const r = overview.current!.getBoundingClientRect();
      const dt = ((e.clientX - drag.startX) / r.width) * duration;
      const s = clamp(drag.v0 + dt, 0, Math.max(0, duration - span));
      setView([s, s + span]);
    }
  }

  function onWheel(e: RWheelEvent) {
    if (!duration) return;
    const r = track.current!.getBoundingClientRect();
    if (e.shiftKey) {
      const dt = (e.deltaY / r.width) * span;
      const s = clamp(v0 + dt, 0, Math.max(0, duration - span));
      setView([s, s + span]);
      return;
    }
    const at = timeAt(e.clientX);
    const factor = e.deltaY > 0 ? 1.25 : 0.8;
    const newSpan = clamp(span * factor, Math.min(2, duration), duration);
    const frac = (at - v0) / span;
    const s = clamp(at - frac * newSpan, 0, duration - newSpan);
    setView([s, s + newSpan]);
  }

  // Ruler ticks: a "nice" step giving roughly 10 labels across the track.
  const step = NICE_STEPS.find((s) => span / s <= 12) ?? 7200;
  const ticks: number[] = [];
  for (let t = Math.ceil(v0 / step) * step; t <= v1 + 1e-6 && ticks.length < 40; t += step) ticks.push(t);
  const showMs = step < 1;

  return (
    <div className="timeline" onWheel={onWheel}>
      <div className="tl-overview" hidden={!zoomed} ref={overview} title="Whole video. Drag the bright window to move around when zoomed in.">
        {segments.map((s) => (
          <div key={s.id} className={"tl-ov-seg" + (s.id === activeId ? " active" : "")}
               style={{ left: `${(s.start / duration) * 100}%`, width: `${(((s.end ?? duration) - s.start) / duration) * 100}%` }} />
        ))}
        {zoomed && (
          <div className="tl-ov-window" style={{ left: `${(v0 / duration) * 100}%`, width: `${(span / duration) * 100}%` }}
               onPointerDown={(e) => onPointerDown(e, { kind: "pan", startX: e.clientX, v0 })}
               onPointerMove={onPointerMove} onPointerUp={() => setDrag(null)} />
        )}
        <div className="tl-ov-head" style={{ left: `${(time / duration) * 100}%` }} />
      </div>

      <div className="tl-track" ref={track} title="Click to move the playhead, drag the blue handles to trim, scroll to zoom (Shift+scroll moves sideways)"
           onPointerDown={(e) => onPointerDown(e, { kind: "scrub" })}
           onPointerMove={onPointerMove} onPointerUp={() => setDrag(null)}>
        <div className="tl-ruler">
          {ticks.map((t) => (
            <div key={t} className="tl-tick" style={{ left: `${toX(t)}%` }}>
              <span>{formatTimecode(t, showMs).replace(/\.0+$/, "")}</span>
            </div>
          ))}
        </div>
        {segments.map((s) => {
          const end = s.end ?? duration;
          const active = s.id === activeId;
          if (end < v0 || s.start > v1) return null;
          return (
            <div key={s.id} className={"tl-range" + (active ? " active" : "")}
                 style={{ left: `${toX(s.start)}%`, width: `${toX(end) - toX(s.start)}%` }}
                 onPointerDown={(e) => {
                   if (!active) {
                     e.stopPropagation();
                     onSelect(s.id);
                   }
                 }}>
              {active && (
                <>
                  <div className="tl-handle in" title="In point (I). Drag to move."
                       onPointerDown={(e) => onPointerDown(e, { kind: "in", id: s.id })}
                       onPointerMove={onPointerMove} onPointerUp={() => setDrag(null)} />
                  <div className="tl-handle out" title="Out point (O). Drag to move."
                       onPointerDown={(e) => onPointerDown(e, { kind: "out", id: s.id })}
                       onPointerMove={onPointerMove} onPointerUp={() => setDrag(null)} />
                </>
              )}
            </div>
          );
        })}
        {time >= v0 && time <= v1 && <div className="tl-playhead" style={{ left: `${toX(time)}%` }} />}
      </div>
      {zoomed && <button className="link tl-all" onClick={() => setView([0, duration])}>Show the whole video</button>}
    </div>
  );
}
