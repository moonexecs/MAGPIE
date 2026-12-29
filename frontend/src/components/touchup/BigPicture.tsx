// Touch Up: a picture too big to edit comfortably: open it smaller, or at full size anyway?

import type { TouchUpEditor } from "./useTouchUp";

export function BigPicture({ ed }: { ed: TouchUpEditor }) {
  const b = ed.bigPending;
  if (!b) return null;
  return (
    <div className="banner warn inline" role="status">
      <div className="banner-text">This picture is very big ({b.w}×{b.h}). Editing it at full size can run out of memory.</div>
      <button className="primary" onClick={() => ed.openBig(true)}>Open at {b.to[0]}×{b.to[1]}</button>
      <button onClick={() => ed.openBig(false)}>Full size anyway</button>
    </div>
  );
}
