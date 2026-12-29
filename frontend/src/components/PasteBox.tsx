// The big link box: paste (Ctrl+V), drag-and-drop, or type + Enter.
// Shows the detected platform while you type ("Not supported" for other sites), and notices a
// pasted list of links. The text belongs to the Downloader tab, so a link that arrives
// another way (Home, the "Copied link" banner, History) shows here too.

import { useState, type ClipboardEvent, type DragEvent } from "react";
import { barText, linkBadge } from "../linkLogic";
import { splitUrls } from "../util";

interface Props {
  text: string;
  onText: (text: string) => void;
  busy: boolean;
  onLoad: (url: string) => void;
  onMulti: (urls: string[]) => void;
}

export function PasteBox({ text, onText, busy, onLoad, onMulti }: Props) {
  const [over, setOver] = useState(false);
  const badge = linkBadge(splitUrls(text), text);

  function submit(value: string) {
    const urls = splitUrls(value);
    if (urls.length > 1) {
      onMulti(urls);
      return;
    }
    const url = urls[0] ?? value.trim();
    if (url) onLoad(url);
  }

  function onPaste(e: ClipboardEvent<HTMLInputElement>) {
    const pasted = e.clipboardData.getData("text");
    const urls = splitUrls(pasted);
    if (urls.length === 0) return; // not a link: let it paste normally
    e.preventDefault();
    onText(barText(urls));
    submit(pasted); // a pasted link loads straight away
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    const dropped = e.dataTransfer.getData("text/uri-list") || e.dataTransfer.getData("text/plain");
    if (dropped) {
      const urls = splitUrls(dropped);
      onText(barText(urls) || dropped);
      submit(dropped);
    }
  }

  return (
    <div className={"pastebox" + (over ? " over" : "")}
         onDragOver={(e) => {
           e.preventDefault();
           setOver(true);
         }}
         onDragLeave={() => setOver(false)}
         onDrop={onDrop}>
      <span className={"badge platform-" + badge.id} title={badge.title}>{badge.label}</span>
      <input
        className="paste-input"
        type="text"
        spellCheck={false}
        autoFocus
        placeholder="Paste or drop a YouTube, Twitch, TikTok, X, Instagram or SoundCloud link"
        value={text}
        onChange={(e) => onText(e.target.value)}
        onPaste={onPaste}
        onKeyDown={(e) => {
          if (e.key === "Enter") submit(text);
        }}
        aria-label="Video link"
        aria-invalid={badge.id === "unsupported" || undefined}
      />
      <button className="primary" disabled={busy || !text.trim()} onClick={() => submit(text)}>
        {busy ? "Loading…" : "Load"}
      </button>
    </div>
  );
}
