// The top line of every sub-page: one clear way back to the main screen (Esc does the same).

import type { ReactNode } from "react";

export function PageHeader({ title, onBack, children }: { title: string; onBack: () => void; children?: ReactNode }) {
  return (
    <div className="page-head">
      <button className="back" onClick={onBack} title="Back to the main screen (Esc)">← Back</button>
      <h2>{title}</h2>
      <span className="spacer" />
      {children}
    </div>
  );
}
