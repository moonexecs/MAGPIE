// One export picker for the Downloader (single video and batch) and the Clip Trimmer,
// so both look and behave the same. The parts:
//   ExportCards   the big choice (Watch / Discord ready / Audio only / Custom export… in the
//                 Downloader; Discord ready / Fast export / High quality / Audio only / Original /
//                 Custom export… in the Trimmer)
//   SizeTarget    Discord ready's 10 / 25 / 50 MB / custom
//   ChipChoice    a card's formats as chips (MP3 / WAV / M4A, 1080p / 720p)
//   FormatList    Custom export's formats with their descriptions
// The choices themselves (which card means which preset) are in exportLogic.ts.

import { useState, type ReactNode } from "react";
import { SIZE_NOTE, type ExportCard } from "../exportLogic";

export function ExportCards({ cards, value, onPick, label = "Export as" }: {
  cards: ExportCard[];
  value: string;
  onPick: (id: string) => void;
  label?: string;
}) {
  return (
    <div className="preset-cards" role="radiogroup" aria-label={label}>
      {cards.map((c) => (
        <button key={c.id} role="radio" aria-checked={value === c.id}
                className={"preset-card" + (value === c.id ? " on" : "") + (c.id === "custom" ? " custom" : "")}
                onClick={() => onPick(c.id)}>
          <b>{c.title}</b>
          <span>{c.sub}</span>
        </button>
      ))}
    </div>
  );
}

export function SizeTarget({ sizes, value, limits, onChange, note = false }: {
  sizes: number[];
  value: number;
  limits: [number, number];
  onChange: (mb: number) => void;
  note?: boolean;
}) {
  const [text, setText] = useState("");
  const [min, max] = limits;
  const custom = !sizes.includes(value);
  const commit = (raw: string) => {
    const mb = Number(raw);
    if (raw.trim() && Number.isFinite(mb) && mb >= min && mb <= max) onChange(mb);
    setText("");
  };
  return (
    <div className="field export-detail">
      <span title={SIZE_NOTE}>Size limit</span>
      <div className="row-buttons">
        {sizes.map((mb) => (
          <button key={mb} className={value === mb ? "on" : ""} aria-pressed={value === mb} onClick={() => onChange(mb)}>{mb} MB</button>
        ))}
        <input type="number" min={min} max={max} step={1} aria-label="Custom size in MB" placeholder="custom"
               className={custom ? "on" : ""} style={{ width: 80 }}
               value={text !== "" ? text : custom ? String(value) : ""}
               onChange={(e) => setText(e.target.value)}
               onBlur={() => commit(text)}
               onKeyDown={(e) => { if (e.key === "Enter") commit(text); }} />
        <span className="muted">MB</span>
      </div>
      {note && <span className="note">{SIZE_NOTE}</span>}
    </div>
  );
}

export function ChipChoice({ label, options, value, onChange }: {
  label: string;
  options: { id: string; label: string; title?: string }[];
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <div className="field export-detail">
      <span>{label}</span>
      <div className="row-buttons" role="radiogroup" aria-label={label}>
        {options.map((o) => (
          <button key={o.id} role="radio" aria-checked={value === o.id} className={value === o.id ? "on" : ""}
                  title={o.title} onClick={() => onChange(o.id)}>{o.label}</button>
        ))}
      </div>
    </div>
  );
}

export function FormatList({ options, value, onChange, name }: {
  options: { id: string; label: string; description: string; extra?: ReactNode }[];
  value: string;
  onChange: (id: string) => void;
  name: string;
}) {
  return (
    <div className="formats export-detail" role="radiogroup" aria-label="Format">
      {options.map((o) => (
        <label key={o.id} className={"format" + (o.id === value ? " on" : "")}>
          <input type="radio" name={name} checked={o.id === value} onChange={() => onChange(o.id)} />
          <div>
            <div className="format-title">{o.label}{o.extra}</div>
            <div className="format-desc">{o.description}</div>
          </div>
        </label>
      ))}
    </div>
  );
}
