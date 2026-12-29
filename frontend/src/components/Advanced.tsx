// "Advanced options": the full controls of a tool, folded away until someone wants them. Open or
// closed is one remembered choice for every tool (settings.advanced_open).

import type { ReactNode } from "react";

export function Advanced({ open, onOpen, hint, children }: {
  open: boolean;
  onOpen: (open: boolean) => void;
  hint: string;                  // what is inside, in a few words
  children: ReactNode;
}) {
  return (
    <section className={"card advanced" + (open ? " open" : "")}>
      <button type="button" className="advanced-head" aria-expanded={open} onClick={() => onOpen(!open)}>
        <span className="advanced-caret" aria-hidden="true">›</span>
        <span><b>Advanced options</b>{!open && <small>{hint}</small>}</span>
      </button>
      {open && <div className="advanced-body">{children}</div>}
    </section>
  );
}
