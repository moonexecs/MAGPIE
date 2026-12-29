// Website Ripper's two sides: Images (the Image Ripper) | Design (the Design Ripper).
// One top-bar tab and one Home card; this switch sits above the link bar of each side. Both sides
// stay mounted, so switching keeps each scan as it was.

import { ToolIcon } from "./ToolIcon";

export type RipperSide = "ripper" | "design";

export function RipperSwitch({ on, onPick }: { on: RipperSide; onPick: (side: RipperSide) => void }) {
  return (
    <div className="rip-switch" role="tablist" aria-label="Website Ripper">
      <button role="tab" aria-selected={on === "ripper"} className={on === "ripper" ? "on" : ""}
              title="Save the images of a web page: logos, banners, photos, icons, backgrounds"
              onClick={() => onPick("ripper")}>
        <ToolIcon name="ripper" size={16} /> Images
      </button>
      <button role="tab" aria-selected={on === "design"} className={on === "design" ? "on" : ""}
              title="The colours, fonts and styles of a web page: hex codes, fonts by role, tokens, exports"
              onClick={() => onPick("design")}>
        <ToolIcon name="design" size={16} /> Design
      </button>
    </div>
  );
}
