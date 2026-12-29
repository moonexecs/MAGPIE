// The automatic file name's pattern, under Advanced options. Saved when the box is left.

import { useEffect, useState } from "react";

export function NamePattern({ value, onSave, fields = "{title} {uploader} {platform} {in} {out} {date} {id} {ext}" }: {
  value: string;
  onSave: (v: string) => void;
  fields?: string;
}) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return (
    <label className="field">
      <span>Automatic name</span>
      <input type="text" className="mono" value={text} spellCheck={false} title={`You can use ${fields}`}
             onChange={(e) => setText(e.target.value)} onBlur={() => text.trim() && text !== value && onSave(text)} />
      <span className="note">You can use {fields}</span>
    </label>
  );
}
