// Simple line icons for the five tools (Home cards, recent activity). Drawn here, no icon
// package: 24×24 strokes in currentColor, so CSS sets the colour.

import type { ToolTab } from "../types";

export type IconName = ToolTab | "drop" | "engine" | "jobs" | "folder" | "open" | "again" | "history";

const PATHS: Record<IconName, string[]> = {
  // an arrow into a tray
  downloader: ["M12 3v12", "M7 10l5 5 5-5", "M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"],
  // two arrows going round
  converter: ["M4 9a8 8 0 0 1 14.5-3.5L20 7", "M20 3v4h-4", "M20 15a8 8 0 0 1-14.5 3.5L4 17", "M4 21v-4h4"],
  // scissors
  trimmer: ["M6 6m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0", "M6 18m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0", "M8.1 8.1L20 20",
            "M8.1 15.9L20 4"],
  // a picture with a mountain and a sun
  ripper: ["M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z", "M3 16l5-5 4 4 3-3 6 6",
           "M15.5 9.5m-1.5 0a1.5 1.5 0 1 0 3 0a1.5 1.5 0 1 0-3 0"],
  // a painter's palette with three paint dots (Design Ripper)
  design: ["M12 3a9 9 0 1 0 0 18c1.1 0 1.6-.8 1.6-1.6 0-.5-.2-.9-.5-1.2-.3-.4-.5-.8-.5-1.2 0-.9.7-1.6 1.6-1.6H16a5 5 0 0 0 5-5c0-4.1-4-7.4-9-7.4z",
           "M7.5 12m-1 0a1 1 0 1 0 2 0a1 1 0 1 0-2 0", "M10 7.5m-1 0a1 1 0 1 0 2 0a1 1 0 1 0-2 0",
           "M15 8m-1 0a1 1 0 1 0 2 0a1 1 0 1 0-2 0"],
  // a magic wand with a sparkle (Touch Up)
  touchup: ["M4 20L15 9", "M13 7l4 4", "M18 3v3", "M16.5 4.5h3", "M20 9v2", "M19 10h2", "M9 3v2", "M8 4h2"],
  drop: ["M12 15V4", "M8 8l4-4 4 4", "M4 14v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"],
  engine: ["M12 8m-4 0a4 4 0 1 0 8 0a4 4 0 1 0-8 0", "M12 2v2", "M12 12v2", "M6.5 16h11", "M8 20h8"],
  jobs: ["M4 6h16", "M4 12h10", "M4 18h7"],
  folder: ["M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"],
  open: ["M14 4h6v6", "M20 4l-9 9", "M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"],
  again: ["M4 12a8 8 0 1 0 2.5-5.8", "M4 4v4h4"],
  history: ["M12 7v5l3 2", "M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0"],
};

export function ToolIcon({ name, size = 24 }: { name: IconName; size?: number }) {
  return (
    <svg className="tool-icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
         strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {PATHS[name].map((d, i) => <path key={i} d={d} />)}
    </svg>
  );
}
