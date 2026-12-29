// A timestamp box that accepts 83.5, 1:23, 1:23:45.250 (or 1h2m3s).
// Edits are applied on Enter or when the box loses focus; Escape undoes them.

import { useEffect, useState } from "react";
import { formatTimecode, parseTimecode } from "../util";

interface Props {
  value: number | null;
  onChange: (seconds: number) => void;
  label: string;
  placeholder?: string;
}

export function TimeField({ value, onChange, label, placeholder }: Props) {
  const [text, setText] = useState(value == null ? "" : formatTimecode(value));
  const [bad, setBad] = useState(false);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    if (!editing) setText(value == null ? "" : formatTimecode(value));
  }, [value, editing]);

  function commit() {
    setEditing(false);
    const t = parseTimecode(text);
    if (t == null) {
      setBad(text.trim() !== "");
      setText(value == null ? "" : formatTimecode(value));
      return;
    }
    setBad(false);
    onChange(t);
  }

  return (
    <input
      className={"timefield" + (bad ? " bad" : "")}
      aria-label={label}
      title={`${label}: type 83.5, 1:23 or 1:23:45.250`}
      placeholder={placeholder}
      value={text}
      spellCheck={false}
      onFocus={(e) => {
        setEditing(true);
        e.target.select();
      }}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") (e.target as HTMLInputElement).blur();
        if (e.key === "Escape") {
          setText(value == null ? "" : formatTimecode(value));
          setEditing(false);
          setBad(false);
          (e.target as HTMLInputElement).blur();
        }
      }}
    />
  );
}
