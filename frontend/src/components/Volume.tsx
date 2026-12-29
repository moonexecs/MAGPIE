// Preview volume: a mute button and a slider in the transport bar.
// It only sets how loud the preview plays in this window; downloads always
// keep the original audio level.

import type { CSSProperties } from "react";

interface Props {
  volume: number; // 0..1
  muted: boolean;
  onChange: (volume: number, muted: boolean) => void;
}

/** The mute button and the M key: mute/unmute; at volume 0, come back at 40%. */
export function toggledSound(volume: number, muted: boolean): [number, boolean] {
  return volume === 0 ? [0.4, false] : [volume, !muted];
}

export function Volume({ volume, muted, onChange }: Props) {
  const silent = muted || volume === 0;
  const percent = Math.round(volume * 100);
  return (
    <div className="volume" title="Preview volume (only in this window; downloads keep the original sound)">
      <button className="icon" aria-label={silent ? "Unmute preview (M)" : "Mute preview (M)"}
              title={silent ? "Unmute (M)" : "Mute (M)"}
              onClick={() => onChange(...toggledSound(volume, muted))}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <path d="M4 9.5v5h3.5l4.5 4v-13l-4.5 4z" fill="currentColor" strokeLinejoin="round" />
          {silent ? <path d="M16 9.5l5 5m0-5l-5 5" /> : <path d={volume < 0.5 ? "M15.5 9.5a4 4 0 0 1 0 5" : "M15.5 9.5a4 4 0 0 1 0 5M18 7a7.5 7.5 0 0 1 0 10"} />}
        </svg>
      </button>
      <input type="range" min={0} max={100} step={1} value={muted ? 0 : percent}
             aria-label="Preview volume"
             style={{ "--fill": `${muted ? 0 : percent}%` } as CSSProperties}
             onChange={(e) => onChange(Number(e.target.value) / 100, false)} />
    </div>
  );
}
