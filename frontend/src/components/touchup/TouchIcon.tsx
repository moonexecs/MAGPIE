// Touch Up's own line icons, in the style of components/ToolIcon.tsx: 24×24 strokes in
// currentColor. No icon package.

import type { Tool } from "../../touchupTools";

export type TouchIconName = Tool | "swap" | "undo" | "redo" | "before" | "export" | "close" | "resize" | "palette" | "minus" | "plus" | "fit"
  | "eye" | "eyeoff" | "copy" | "trash" | "picture";

const PATHS: Record<TouchIconName, string[]> = {
  // an open hand
  hand: ["M7.5 12V6.2a1.4 1.4 0 0 1 2.8 0V11", "M10.3 10.5V4.6a1.4 1.4 0 0 1 2.8 0v5.9", "M13.1 10.7V5.6a1.4 1.4 0 0 1 2.8 0v6",
         "M15.9 11.5V8.2a1.4 1.4 0 0 1 2.8 0V15c0 3.6-2.4 6-5.8 6-2.7 0-4.2-1-5.6-3.3l-2.9-4.8c-.9-1.6 1-2.8 2.1-1.5l1 1.3"],
  // arrows in four directions
  move: ["M12 3v18", "M3 12h18", "M9.5 5.5L12 3l2.5 2.5", "M9.5 18.5L12 21l2.5-2.5", "M5.5 9.5L3 12l2.5 2.5", "M18.5 9.5L21 12l-2.5 2.5"],
  // a person whose surroundings are dashed away
  background: ["M12 9.5m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0", "M6.5 20c0-3.3 2.3-5.2 5.5-5.2s5.5 1.9 5.5 5.2",
               "M3 7V5a2 2 0 0 1 2-2h2", "M10.5 3h3", "M17 3h2a2 2 0 0 1 2 2v2", "M21 10.5v3", "M3 10.5v3", "M3 17v3", "M21 17v3"],
  // a wand with a star
  wand: ["M4 20L14 10", "M17 3v3", "M17 10v3", "M12 8h3", "M19 8h3", "M14 5l1 1", "M20 5l-1 1", "M20 11l-1-1"],
  // a paint brush
  brush: ["M20 4c-4 1.5-8 5-10 8.5l2.5 2.5C16 13 19 8.5 20 4z", "M9.3 13.8c-2.3 0-3.3 1.5-3.5 3.2-.1 1.2-.8 2-2.3 2.5 3.6 1.3 8.3.3 8.3-3.2"],
  // a slanted eraser on its line
  eraser: ["M8 19l-4.3-4.3a1.6 1.6 0 0 1 0-2.3l8.7-8.7a1.6 1.6 0 0 1 2.3 0l5 5a1.6 1.6 0 0 1 0 2.3L12 19", "M8.2 8L16 15.8", "M7 19h13"],
  // a brush inside an arrow that goes back
  restore: ["M4 5v4.5h4.5", "M4.5 9.5a8.5 8.5 0 1 1-1 4", "M16 8c-2 .8-4 2.5-5 4.3l1.4 1.4c1.7-1 3.2-3.2 3.6-5.7z", "M10.4 13c-1.3 0-1.9.9-2 1.9-.1.7-.5 1.1-1.3 1.4 2.1.8 4.7.2 4.7-1.9"],
  // two arrows, one each way
  swap: ["M7 4L4 7l3 3", "M4 7h10a3 3 0 0 1 3 3v3", "M14 17l3 3 3-3", "M17 20v-8"],
  // a fountain pen nib
  pen: ["M4 20l2-8 6.5-4 3.5 3.5-4 6.5-8 2z", "M4 20l6-6", "M11 13m-1.2 0a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0-2.4 0", "M13.5 6.5L16 4l4 4-2.5 2.5"],
  // a loop with a loose end
  lasso: ["M12 4c5 0 8.5 2.5 8.5 5.8S17 15.5 12 15.5 3.5 13 3.5 9.8 7 4 12 4z", "M7.5 14.8c-1.8.6-2.2 2.7-.5 3.4 1.5.6 2.5-.8 1.7-2.3", "M7.5 18.3c.2 1.2-.3 2.2-1.5 2.7"],
  // a loop of straight lines
  polygon: ["M4 14L7 4l8 3 5-2-2 10-7-1z", "M4 14l3 3", "M7.5 18m-1.5 0a1.5 1.5 0 1 0 3 0a1.5 1.5 0 1 0-3 0"],
  // a horseshoe magnet
  magnetic: ["M5 4h4v8a3 3 0 0 0 6 0V4h4v8a7 7 0 0 1-14 0z", "M5 8h4", "M15 8h4"],
  crop: ["M7 2.5V17h14.5", "M2.5 7H17v14.5"],
  // a pipette
  eyedropper: ["M13 7l4 4", "M11.5 8.5l2.5-2.5 1-1.5a2.6 2.6 0 0 1 4.3 0 2.6 2.6 0 0 1-.3 4.3L17.5 10 15 12.5", "M12.5 7.5L5 15l-1 5 5-1 7.5-7.5"],
  undo: ["M8 5L4 9l4 4", "M4 9h10a5.5 5.5 0 0 1 0 11H9"],
  redo: ["M16 5l4 4-4 4", "M20 9H10a5.5 5.5 0 0 0 0 11h5"],
  // a picture split in two
  before: ["M5 5h14a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z", "M12 3v18", "M15 9h2", "M15 12h2", "M15 15h2"],
  export: ["M12 15V4", "M8 8l4-4 4 4", "M5 12v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6"],
  close: ["M6 6l12 12", "M18 6L6 18"],
  resize: ["M4 14v6h6", "M20 10V4h-6", "M4 20l7-7", "M20 4l-7 7"],
  palette: ["M12 3a9 9 0 1 0 0 18c1.1 0 1.6-.8 1.6-1.6 0-.5-.2-.9-.5-1.2-.3-.4-.5-.8-.5-1.2 0-.9.7-1.6 1.6-1.6H16a5 5 0 0 0 5-5c0-4.1-4-7.4-9-7.4z",
            "M7.5 12h.01", "M10 7.5h.01", "M15 8h.01"],
  minus: ["M6 12h12"],
  plus: ["M6 12h12", "M12 6v12"],
  eye: ["M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z", "M12 12m-2.8 0a2.8 2.8 0 1 0 5.6 0a2.8 2.8 0 1 0-5.6 0"],
  eyeoff: ["M4 4l16 16", "M9.5 5.9A9.6 9.6 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-2.7 3.4", "M6.2 7.6A16.5 16.5 0 0 0 2.5 12S6 18.5 12 18.5a9 9 0 0 0 4.2-1"],
  // one sheet behind another
  copy: ["M9 9h11v11H9z", "M15 5.5V4H4v11h1.5"],
  trash: ["M4.5 7h15", "M9.5 7V4.5h5V7", "M6.5 7l1 13h9l1-13", "M10.5 11v5.5", "M13.5 11v5.5"],
  // a picture with a plus
  picture: ["M13 5H4v14h16v-8", "M4 16l4.5-4.5 4 4 2-2 5.5 5", "M18 2.5v6", "M15 5.5h6"],
  fit: ["M4 9V5a1 1 0 0 1 1-1h4", "M15 4h4a1 1 0 0 1 1 1v4", "M20 15v4a1 1 0 0 1-1 1h-4", "M9 20H5a1 1 0 0 1-1-1v-4"],
};

export function TouchIcon({ name, size = 20 }: { name: TouchIconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {PATHS[name].map((d, i) => <path key={i} d={d} />)}
    </svg>
  );
}
