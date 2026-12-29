// One video becoming a GIF: play it as the GIF will look, drag the ends to shorten it, drag the
// frame to crop, pick the speed and the width. Everything is stored in the file's own options
// (start, end, crop, speed, width, fps, loop); engine/convert.py turns them into ffmpeg filters.

import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { centredCrop, dragCrop, type Crop, type CropGrip } from "../convertLogic";
import type { ConvOptions, LocalFile } from "../types";
import { clamp, formatTimecode } from "../util";
import { ChipChoice } from "./ExportPicker";
import { TimeField } from "./TimeField";

const SPEEDS = [0.5, 1, 1.5, 2, 4];
const SHAPES: { id: string; label: string; ratio: number | null }[] = [
  { id: "off", label: "Off", ratio: null }, { id: "free", label: "Free", ratio: null },
  { id: "1:1", label: "1:1", ratio: 1 }, { id: "16:9", label: "16:9", ratio: 16 / 9 }, { id: "9:16", label: "9:16", ratio: 9 / 16 },
];
const MIN_LENGTH = 0.1;

export function GifEditor({ file, options: o, onChange }: {
  file: LocalFile;
  options: ConvOptions;
  onChange: (patch: ConvOptions) => void;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const frame = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const dragged = useRef(false);               // the click that ends a drag must not start playing
  const [dur, setDur] = useState(file.info?.duration ?? 0);
  const [aspect, setAspect] = useState(file.info?.video?.width && file.info.video.height ? file.info.video.width / file.info.video.height : 16 / 9);
  const [time, setTime] = useState(o.start ?? 0);
  const [playing, setPlaying] = useState(false);
  const [broken, setBroken] = useState(false);
  const [shape, setShape] = useState(o.crop ? "free" : "off");
  const [draft, setDraft] = useState<Crop | null>(null);      // while dragging: not sent yet
  const [range, setRange] = useState<[number, number] | null>(null);
  const speed = o.speed ?? 1;
  const start = range?.[0] ?? o.start ?? 0;
  const end = range?.[1] ?? o.end ?? dur;
  const crop = draft ?? o.crop ?? null;
  const ratio = SHAPES.find((s) => s.id === shape)?.ratio ?? null;

  // Play only the chosen part, over and over, at the chosen speed.
  useEffect(() => {
    if (!playing) return;
    let frameId = 0;
    const step = () => {
      const v = video.current;
      if (v) {
        if (v.currentTime >= end - 0.02 || v.ended || v.currentTime < start - 0.1) v.currentTime = start;
        if (v.paused) void v.play().catch(() => setPlaying(false));
        setTime(v.currentTime);
      }
      frameId = requestAnimationFrame(step);
    };
    frameId = requestAnimationFrame(step);
    return () => {
      cancelAnimationFrame(frameId);
      video.current?.pause();
    };
  }, [playing, start, end]);
  useEffect(() => {
    if (video.current) video.current.playbackRate = speed;
  }, [speed, playing]);

  function show(t: number) {
    if (video.current) video.current.currentTime = t;
    setTime(t);
  }

  /** Follow the pointer until it is let go. */
  function follow(e: ReactPointerEvent, move: (e: PointerEvent) => void, done: () => void) {
    e.preventDefault();
    e.stopPropagation();
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      dragged.current = true;
      window.setTimeout(() => { dragged.current = false; }, 0);
      done();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  }

  function dragEnd(e: ReactPointerEvent, which: "in" | "out") {
    if (!bar.current || !dur) return;
    const box = bar.current.getBoundingClientRect();
    let next: [number, number] = [start, end];
    setPlaying(false);
    follow(e, (ev) => {
      const t = Math.round(clamp((ev.clientX - box.left) / box.width, 0, 1) * dur * 100) / 100;
      next = which === "in" ? [clamp(t, 0, next[1] - MIN_LENGTH), next[1]] : [next[0], clamp(t, next[0] + MIN_LENGTH, dur)];
      setRange(next);
      show(which === "in" ? next[0] : next[1]);
    }, () => {
      setRange(null);
      onChange({ start: next[0] > 0.005 ? next[0] : null, end: next[1] < dur - 0.005 ? next[1] : null });
    });
  }

  function dragBox(e: ReactPointerEvent, grip: CropGrip) {
    if (!frame.current || !crop) return;
    const box = frame.current.getBoundingClientRect();
    const from = { x: e.clientX, y: e.clientY };
    let next = crop;
    follow(e, (ev) => {
      next = dragCrop(crop, grip, (ev.clientX - from.x) / box.width, (ev.clientY - from.y) / box.height, ratio ? ratio / aspect : null);
      setDraft(next);
    }, () => {
      setDraft(null);
      onChange({ crop: next });
    });
  }

  function pickShape(id: string) {
    const r = SHAPES.find((s) => s.id === id)?.ratio;
    setShape(id);
    onChange({ crop: id === "off" ? null : r ? centredCrop(r / aspect) : o.crop ?? { x: 0.1, y: 0.1, w: 0.8, h: 0.8 } });
  }

  const pct = (t: number) => (dur ? `${(clamp(t, 0, dur) / dur) * 100}%` : "0%");
  return (
    <div className="card gif-editor">
      <div className="gif-frame" ref={frame} style={{ aspectRatio: String(aspect), maxWidth: Math.round(300 * aspect) }}
           onClick={() => !broken && !dragged.current && setPlaying(!playing)} title={playing ? "Pause" : "Play it as the GIF will look"}>
        <video ref={video} src={file.src!} preload="auto" muted playsInline onError={() => setBroken(true)}
               onLoadedMetadata={(e) => {
                 const v = e.currentTarget;
                 if (isFinite(v.duration)) setDur(v.duration);
                 if (v.videoWidth && v.videoHeight) setAspect(v.videoWidth / v.videoHeight);
                 if (o.start) v.currentTime = o.start;
               }} />
        {crop && (
          <div className="gif-crop" style={{ left: `${crop.x * 100}%`, top: `${crop.y * 100}%`, width: `${crop.w * 100}%`, height: `${crop.h * 100}%` }}
               onPointerDown={(e) => dragBox(e, "move")} onClick={(e) => e.stopPropagation()}>
            {(["nw", "ne", "sw", "se"] as const).map((g) => <span key={g} className={"gif-grip " + g} onPointerDown={(e) => dragBox(e, g)} />)}
          </div>
        )}
        {broken && <div className="gif-broken">This window can't play the format. The times still work.</div>}
      </div>
      <div className="gif-bar" ref={bar} onPointerDown={(e) => {
        const box = e.currentTarget.getBoundingClientRect();
        show(clamp((e.clientX - box.left) / box.width, 0, 1) * dur);
      }}>
        <div className="gif-range" style={{ left: pct(start), right: `calc(100% - ${pct(end)})` }}>
          <span className="tl-handle in" title="Drag to change where it starts" onPointerDown={(e) => dragEnd(e, "in")} />
          <span className="tl-handle out" title="Drag to change where it ends" onPointerDown={(e) => dragEnd(e, "out")} />
        </div>
        <div className="tl-playhead" style={{ left: pct(time) }} />
      </div>
      <div className="gif-times">
        <button className="t-btn play" title={playing ? "Pause" : "Play"} aria-label={playing ? "Pause" : "Play"} disabled={broken} onClick={() => setPlaying(!playing)}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d={playing ? "M7 5h3.5v14H7z M13.5 5H17v14h-3.5z" : "M7 4.5v15l12-7.5z"} /></svg>
        </button>
        <TimeField label="In" value={start} onChange={(s) => onChange({ start: Math.max(0, s) })} />
        <TimeField label="Out" value={end || null} placeholder="end" onChange={(s) => onChange({ end: s })} />
        <span className="muted" title="How long the GIF plays">{formatTimecode(Math.max(0, end - start) / speed, false)}</span>
      </div>
      <ChipChoice label="Speed" value={String(speed)} onChange={(v) => onChange({ speed: Number(v) })}
                  options={SPEEDS.map((s) => ({ id: String(s), label: `${s}×` }))} />
      <ChipChoice label="Crop" value={shape} onChange={pickShape} options={SHAPES.map((s) => ({ id: s.id, label: s.label }))} />
      <ChipChoice label="Frames per second" value={String(o.fps ?? 15)} onChange={(v) => onChange({ fps: Number(v) })}
                  options={[10, 15, 20, 24, 30].map((f) => ({ id: String(f), label: String(f), title: "More is smoother, and a bigger file" }))} />
      <label className="field export-detail">
        <span>Width</span>
        <span className="row-buttons">
          <input type="number" min={16} max={3840} step={10} placeholder="original" key={o.width} defaultValue={o.width || (o.width === 0 ? "" : 480)}
                 onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
                 onBlur={(e) => onChange({ width: e.target.value ? Math.round(clamp(Number(e.target.value), 16, 3840)) : 0 })} />
          <span className="muted">px (empty: original size)</span>
        </span>
      </label>
      <label className="check">
        <input type="checkbox" checked={o.loop ?? true} onChange={(e) => onChange({ loop: e.target.checked })} />
        Loop forever
      </label>
    </div>
  );
}
