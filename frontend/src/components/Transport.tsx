// Under the player, the same in the Downloader and the Trimmer: one quiet toolbar (play, step, the
// clock, sound, set in / out, loop, everything), the timeline, and one row with the marked parts.
//
// One part: just its In and Out times. Several: numbered chips, and the times of the chosen one.

import type { Segment } from "../types";
import { formatDuration, formatTimecode } from "../util";
import { TimeField } from "./TimeField";
import { Volume } from "./Volume";

const ICONS: Record<string, string> = {
  play: "M7 4.5v15l12-7.5z", pause: "M7 5h3.5v14H7z M13.5 5H17v14h-3.5z",
  back: "M15 5v14L6 12z", fwd: "M9 5v14l9-7z",
  toIn: "M6 5h2v14H6z M18 5v14L9 12z", toOut: "M16 5h2v14h-2z M6 5v14l9-7z",
  loop: "M7 7h9V4l5 4.5L16 13v-3H7a2.5 2.5 0 0 0 0 5h2v3H7A5.5 5.5 0 0 1 7 7z",
};

function Icon({ name }: { name: keyof typeof ICONS }) {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d={ICONS[name]} /></svg>;
}

interface TransportProps {
  playing: boolean;
  canPlay: boolean;
  time: number;
  duration: number | null;
  end: number;                       // the timeline's end (a guess while the length is unknown)
  fps: number;
  shuttle: number;
  volume: number;
  muted: boolean;
  looping: boolean;
  whole: boolean;
  wholeLabel: string;                // "Full video" / "Whole clip"
  active: Segment | null;
  onPlay: () => void;
  onSeek: (t: number) => void;
  onSound: (volume: number, muted: boolean) => void;
  onIn: () => void;
  onOut: () => void;
  onLoop: () => void;
  onWhole: () => void;
}

export function Transport(p: TransportProps) {
  const { active } = p;
  const btn = (title: string, icon: string, run: () => void, extra: { cls?: string; disabled?: boolean; on?: boolean } = {}) => (
    <button className={"t-btn " + (extra.cls ?? "") + (extra.on ? " on" : "")} title={title} aria-label={title}
            aria-pressed={extra.on} disabled={extra.disabled} onClick={run}><Icon name={icon} /></button>
  );
  return (
    <div className="transport">
      {btn("Jump to the in point ([)", "toIn", () => active && p.onSeek(active.start))}
      {btn("Back one frame (Shift+←)", "back", () => p.onSeek(p.time - 1 / p.fps))}
      {btn("Play / pause (Space)", p.playing ? "pause" : "play", p.onPlay, { cls: "play", disabled: !p.canPlay })}
      {btn("Forward one frame (Shift+→)", "fwd", () => p.onSeek(p.time + 1 / p.fps))}
      {btn("Jump to the out point (])", "toOut", () => active && p.onSeek(active.end ?? p.end))}
      <span className="clock" title="Playhead">{formatTimecode(p.time)}</span>
      <span className="muted">/ {formatTimecode(p.duration, false)}</span>
      {p.shuttle !== 0 && <span className="chip">{p.shuttle > 0 ? `▶ ${p.shuttle}×` : `◀ ${-p.shuttle}×`}</span>}
      {p.canPlay && <Volume volume={p.volume} muted={p.muted} onChange={p.onSound} />}
      <span className="spacer" />
      <button className="t-text" onClick={p.onIn} title="Start the part at the playhead (I)">Set in <kbd>I</kbd></button>
      <button className="t-text" onClick={p.onOut} title="End the part at the playhead (O)">Set out <kbd>O</kbd></button>
      {btn(p.looping ? "Stop the loop" : "Play the marked part in a loop", "loop", p.onLoop, { disabled: !p.canPlay, on: p.looping })}
      <button className={"t-text" + (p.whole ? " on" : "")} aria-pressed={p.whole} onClick={p.onWhole} title="No trimming: take all of it">{p.wholeLabel}</button>
    </div>
  );
}

interface PartsProps {
  segments: Segment[];
  activeId: number;
  duration: number | null;
  total: number | null;
  whole: boolean;
  onSelect: (id: number) => void;
  onChange: (id: number, patch: Partial<Segment>) => void;
  onRemove: (id: number) => void;
  onAdd: () => void;
}

export function Parts({ segments, activeId, duration, total, whole, onSelect, onChange, onRemove, onAdd }: PartsProps) {
  const active = segments.find((s) => s.id === activeId) ?? segments[0];
  if (!active) return null;
  const n = segments.indexOf(active) + 1;
  const many = segments.length > 1;
  return (
    <div className={"parts" + (many ? " many" : "")}>
      <div className="part-list">
      {many && segments.map((s, i) => (
        <span key={s.id} className={"part-chip" + (s === active ? " on" : "")}>
          <button className="part-pick" aria-pressed={s === active} title={`Part ${i + 1}`} onClick={() => onSelect(s.id)}>
            <b>{i + 1}</b>{formatTimecode(s.start, false)} – {s.end == null && duration == null ? "end" : formatTimecode(s.end ?? duration, false)}
          </button>
          <button className="part-x" title="Remove this part" aria-label={`Remove part ${i + 1}`} onClick={() => onRemove(s.id)}>✕</button>
        </span>
      ))}
      <button className="part-add" onClick={onAdd} title="Mark another part of this video" aria-label="Add another part"><b aria-hidden="true">+</b> Add a part</button>
      </div>
      <div className="part-times">
      <label className="part-time">In <TimeField label={`Part ${n} in`} value={active.start} onChange={(t) => onChange(active.id, { start: t })} /></label>
      <label className="part-time">Out <TimeField label={`Part ${n} out`} value={active.end ?? duration} placeholder="end" onChange={(t) => onChange(active.id, { end: t })} /></label>
      <span className="part-total" title={many ? "All parts together" : "Length"}>{whole ? "Everything" : formatDuration(total)}{many ? " in all" : ""}</span>
      </div>
    </div>
  );
}
