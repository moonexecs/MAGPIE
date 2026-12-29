// The editor keys shared by the Downloader's trimmer and the Clip Trimmer. Pure: tested by frontend/tests/trim.test.ts with Node's test runner.
//
//   I / O        set in / out at the playhead      Space      play / pause
//   J K L        shuttle back / stop / forward     ← / →      1 s (Shift: 1 frame)
//   [ / ]        jump to in / out                  M          mute the preview
// The Clip Trimmer adds N / P (next / previous clip) and Ctrl+Enter (export).

export type TrimAction =
  | "in" | "out" | "play" | "stop" | "forward" | "reverse"
  | "back" | "ahead" | "frameBack" | "frameAhead" | "mute" | "toIn" | "toOut"
  | "nextClip" | "prevClip" | "export";

export interface KeyLike {
  key: string;
  shiftKey?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  target?: unknown;
}

/** True when typing goes into a text box (then the keys are left alone). */
export function inTextBox(target: unknown): boolean {
  const el = target as { closest?: (sel: string) => unknown } | null;
  return !!el && typeof el.closest === "function" && !!el.closest("input, select, textarea, [contenteditable]");
}

/**
 * Which action a key press means, or null. `clips` turns on N / P and Ctrl+Enter
 * (the Clip Trimmer); the Downloader leaves it off.
 */
export function trimKeyAction(e: KeyLike, clips = false): TrimAction | null {
  if (clips && (e.ctrlKey || e.metaKey) && !e.altKey && e.key === "Enter") return "export";
  if (inTextBox(e.target) || e.ctrlKey || e.metaKey || e.altKey) return null;
  switch (e.key) {
    case "i": case "I": return "in";
    case "o": case "O": return "out";
    case " ": return "play";
    case "k": case "K": return "stop";
    case "l": case "L": return "forward";
    case "j": case "J": return "reverse";
    case "ArrowLeft": return e.shiftKey ? "frameBack" : "back";
    case "ArrowRight": return e.shiftKey ? "frameAhead" : "ahead";
    case "m": case "M": return "mute";
    case "[": return "toIn";
    case "]": return "toOut";
    case "n": case "N": return clips ? "nextClip" : null;
    case "p": case "P": return clips ? "prevClip" : null;
    default: return null;
  }
}

/** The next shuttle rate for L (forward) / J (reverse) / K (stop): 1, 2, 4, 8 (negative = backwards). */
export function nextShuttle(current: number, action: "forward" | "reverse" | "stop"): number {
  if (action === "stop") return 0;
  if (action === "forward") return current <= 0 ? 1 : Math.min(8, current * 2);
  return current >= 0 ? -1 : Math.max(-8, current * 2);
}

/** What the player needs to do for one action (the tab supplies these). */
export interface TrimControls {
  now: number;
  fps: number;
  shuttle: number;
  setIn(): void;
  setOut(): void;
  togglePlay(): void;
  shuttleTo(rate: number): void;
  seek(t: number): void;
  pause(): void;
  toggleMute(): void;
  inPoint: number | null;
  outPoint: number | null;
}

/** Run an editor action (not the clip/export ones). Returns false if it isn't one. */
export function runTrimAction(a: TrimAction, c: TrimControls): boolean {
  switch (a) {
    case "in": c.setIn(); return true;
    case "out": c.setOut(); return true;
    case "play": c.togglePlay(); return true;
    case "stop": case "forward": case "reverse": c.shuttleTo(nextShuttle(c.shuttle, a)); return true;
    case "back": c.seek(c.now - 1); return true;
    case "ahead": c.seek(c.now + 1); return true;
    case "frameBack": c.pause(); c.seek(c.now - 1 / c.fps); return true;
    case "frameAhead": c.pause(); c.seek(c.now + 1 / c.fps); return true;
    case "mute": c.toggleMute(); return true;
    case "toIn": if (c.inPoint != null) c.seek(c.inPoint); return true;
    case "toOut": if (c.outPoint != null) c.seek(c.outPoint); return true;
    default: return false;
  }
}
