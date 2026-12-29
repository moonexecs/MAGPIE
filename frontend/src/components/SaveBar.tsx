// The one way to save, the same in every tool (except Touch Up): a name (when there is one file
// to name), the folder, and the big button. It stays at the bottom of the side panel.
//
//   name     what the file will be called, without the extension; empty = the automatic name
//   folder   shown as one line; a click lists the tool's own places ("Next to the original"),
//            the recent folders and Browse…. The choice is remembered by the tool's settings.

import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ApiError } from "../api";
import { chooseFolder } from "../pickers";
import { ToolIcon } from "./ToolIcon";

export interface Place {
  label: string;
  hint?: string;
  on: boolean;
  pick: () => void;
}

interface Props {
  name?: { value: string; auto: string; onChange: (v: string) => void; note?: string };
  folder: string | null;               // the chosen folder; null = one of the places is on
  places?: Place[];
  recent: string[];
  desktop: boolean;
  onFolder: (path: string) => void;
  startAt?: string | null;             // where Browse… opens
  children: ReactNode;                 // problems first, then the button(s)
}

/** "D:\Clips\2026\Funny" -> "Funny", with the whole path kept for the tooltip. */
export function folderName(path: string): string {
  const parts = path.replace(/[\\/]+$/, "").split(/[\\/]/).filter(Boolean);
  return parts.length > 1 ? parts[parts.length - 1] : path;
}

export function SaveBar({ name, folder, places = [], recent, desktop, onFolder, startAt, children }: Props) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    window.addEventListener("pointerdown", away);
    return () => window.removeEventListener("pointerdown", away);
  }, [open]);

  function choose(path: string) {
    setOpen(false);
    setError(null);
    onFolder(path);
  }

  async function browse() {
    setOpen(false);
    try {
      const path = await chooseFolder(startAt ?? folder);
      if (path) choose(path);
    } catch (e) {
      setError((e as ApiError).body?.message ?? String(e));
    }
  }

  const place = places.find((x) => x.on);
  const others = recent.filter((d) => d.toLowerCase() !== (folder ?? "").toLowerCase());

  return (
    <div className="savebar">
      {name && (
        <label className="save-row">
          <span>Name</span>
          <input type="text" spellCheck={false} maxLength={200} value={name.value} placeholder={name.auto || "Automatic"}
                 onChange={(e) => name.onChange(e.target.value)} onFocus={(e) => e.target.select()} />
        </label>
      )}
      {name?.note && <div className="note save-note">{name.note}</div>}
      <div className="save-row" ref={box}
           onKeyDown={(e) => {
             if (e.key !== "Escape" || !open) return;
             e.nativeEvent.stopPropagation();          // Esc closes the list, not the page behind it
             setOpen(false);
           }}>
        <span>Save to</span>
        <button type="button" className="save-folder" aria-haspopup="menu" aria-expanded={open}
                title={place?.hint ?? folder ?? "Choose a folder"} onClick={() => setOpen(!open)}>
          <ToolIcon name="folder" size={16} />
          <span className="save-folder-name">{place?.label ?? (folder ? folderName(folder) : "Choose a folder")}</span>
          <span className="save-caret" aria-hidden="true">▾</span>
        </button>
        {open && (
          <div className="save-menu" role="menu">
            {places.map((x) => (
              <button key={x.label} role="menuitem" className={x.on ? "on" : ""} title={x.hint}
                      onClick={() => { setOpen(false); setError(null); x.pick(); }}>{x.label}</button>
            ))}
            {folder && !place && <button role="menuitem" className="on" title={folder} onClick={() => setOpen(false)}>{folderName(folder)}<small>{folder}</small></button>}
            {others.map((d) => (
              <button key={d} role="menuitem" title={d} onClick={() => choose(d)}>{folderName(d)}<small>{d}</small></button>
            ))}
            {desktop ? <button role="menuitem" className="save-browse" onClick={() => void browse()}>Browse…</button> : (
              <form onSubmit={(e) => { e.preventDefault(); if (typed.trim()) choose(typed.trim()); }}>
                <input type="text" value={typed} placeholder="Type a folder, then Enter" aria-label="Folder to save to"
                       onChange={(e) => setTyped(e.target.value)} spellCheck={false} />
              </form>
            )}
          </div>
        )}
      </div>
      {error && <p className="note warn" role="alert">{error}</p>}
      {children}
    </div>
  );
}
